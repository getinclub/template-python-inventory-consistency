"""
Eventual Consistency — inventory overselling from stale cache.

Fix check_availability() and place_order() in ConsistencyAwareInventorySystem.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Tuple

# ── Configuration ─────────────────────────────────────────────────────────────

CACHE_TTL = 60
LOW_STOCK_THRESHOLD = 3
WAREHOUSE_QUERY_TIME = 0.01
CACHE_QUERY_TIME = 0.001


# ── Warehouse Service — source of truth ───────────────────────────────────────

class WarehouseService:
    """Authoritative inventory database. Slow but always correct."""

    def __init__(self) -> None:
        self._inventory: Dict[str, int] = {
            "WIDGET-LTD": 5,
            "WIDGET-PRO": 100,
            "GADGET-X": 3,
        }
        self._reservations: Dict[str, List[str]] = {}
        self._query_count = 0
        self._lock = __import__("threading").Lock()

    def get_stock(self, product_id: str) -> int:
        time.sleep(WAREHOUSE_QUERY_TIME)
        self._query_count += 1
        with self._lock:
            return self._inventory.get(product_id, 0)

    def reserve_stock(self, product_id: str, quantity: int, order_id: str) -> Dict:
        time.sleep(0.005)

        with self._lock:
            current = self._inventory.get(product_id, 0)

            if current < quantity:
                return {
                    "success": False,
                    "error": "INSUFFICIENT_STOCK",
                    "requested": quantity,
                    "available": current,
                    "order_id": order_id,
                    "message": f"Only {current} available, requested {quantity}",
                }

            self._inventory[product_id] = current - quantity

            if product_id not in self._reservations:
                self._reservations[product_id] = []
            self._reservations[product_id].append(order_id)

            return {
                "success": True,
                "order_id": order_id,
                "product_id": product_id,
                "quantity": quantity,
                "remaining_stock": self._inventory[product_id],
            }

    def release_reservation(self, product_id: str, order_id: str, quantity: int) -> None:
        with self._lock:
            self._inventory[product_id] = self._inventory.get(product_id, 0) + quantity
            if product_id in self._reservations:
                try:
                    self._reservations[product_id].remove(order_id)
                except ValueError:
                    pass

    def get_stats(self) -> Dict:
        with self._lock:
            return {
                "inventory": dict(self._inventory),
                "reservations": {k: len(v) for k, v in self._reservations.items()},
                "query_count": self._query_count,
            }


# ── Product Cache — fast but eventually consistent ────────────────────────────

class ProductCache:
    """Redis-like cache. Fast but may lag the warehouse by up to CACHE_TTL seconds."""

    def __init__(self, warehouse: WarehouseService) -> None:
        self.warehouse = warehouse
        self._cache: Dict[str, Dict] = {}
        self._lock = __import__("threading").Lock()
        self.cache_hits = 0
        self.cache_misses = 0
        self.stale_reads = 0

    def get_stock(self, product_id: str) -> Tuple[int, bool]:
        time.sleep(CACHE_QUERY_TIME)

        with self._lock:
            if product_id in self._cache:
                entry = self._cache[product_id]
                age = time.time() - entry["updated_at"]
                is_stale = age > CACHE_TTL

                self.cache_hits += 1
                if is_stale:
                    self.stale_reads += 1

                return entry["stock"], is_stale

            self.cache_misses += 1
            return 0, True

    def update_stock(self, product_id: str, stock: int) -> None:
        with self._lock:
            self._cache[product_id] = {
                "stock": stock,
                "updated_at": time.time(),
            }

    def refresh_from_warehouse(self, product_id: str) -> None:
        actual_stock = self.warehouse.get_stock(product_id)
        self.update_stock(product_id, actual_stock)

    def get_stats(self) -> Dict:
        with self._lock:
            return {
                "cached_products": list(self._cache.keys()),
                "cache_hits": self.cache_hits,
                "cache_misses": self.cache_misses,
                "stale_reads": self.stale_reads,
            }


# ── Order result ──────────────────────────────────────────────────────────────

class OrderStatus(Enum):
    CONFIRMED = "confirmed"
    PENDING_VERIFICATION = "pending_verification"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


@dataclass
class OrderResult:
    success: bool
    status: OrderStatus
    order_id: str
    product_id: str
    quantity: int
    message: str
    cache_was_stale: bool = False
    verified_against_warehouse: bool = False
    details: Dict = field(default_factory=dict)


# ── Broken system — charges before verifying warehouse ────────────────────────

class BrokenInventorySystem:
    """Trusts cache, charges payment, then discovers warehouse is empty."""

    def __init__(self) -> None:
        self.warehouse = WarehouseService()
        self.cache = ProductCache(self.warehouse)
        self.orders_placed: List[str] = []
        self.orders_cancelled: List[str] = []

        for product_id in ("WIDGET-LTD", "WIDGET-PRO", "GADGET-X"):
            self.cache.refresh_from_warehouse(product_id)

    def check_availability(self, product_id: str) -> Dict:
        stock, is_stale = self.cache.get_stock(product_id)
        return {
            "product_id": product_id,
            "in_stock": stock > 0,
            "stock_level": stock,
            "cache_status": "stale" if is_stale else "fresh",
            "message": f"{stock} in stock" if stock > 0 else "Out of stock",
        }

    def place_order(self, product_id: str, quantity: int, customer_id: str) -> OrderResult:
        order_id = f"ORD-{random.randint(1000, 9999)}"
        cache_stock, is_stale = self.cache.get_stock(product_id)

        if cache_stock < quantity:
            return OrderResult(
                success=False,
                status=OrderStatus.REJECTED,
                order_id=order_id,
                product_id=product_id,
                quantity=quantity,
                message=f"Cache shows only {cache_stock} available",
                cache_was_stale=is_stale,
            )

        result = self.warehouse.reserve_stock(product_id, quantity, order_id)

        if not result["success"]:
            self.orders_cancelled.append(order_id)
            return OrderResult(
                success=False,
                status=OrderStatus.CANCELLED,
                order_id=order_id,
                product_id=product_id,
                quantity=quantity,
                message=f"Order cancelled — only {result['available']} actually available",
                cache_was_stale=True,
                verified_against_warehouse=True,
                details=result,
            )

        self.orders_placed.append(order_id)
        return OrderResult(
            success=True,
            status=OrderStatus.CONFIRMED,
            order_id=order_id,
            product_id=product_id,
            quantity=quantity,
            message="Order confirmed",
            cache_was_stale=is_stale,
            verified_against_warehouse=True,
        )


# ── YOUR FIX ──────────────────────────────────────────────────────────────────

class ConsistencyAwareInventorySystem:
    """
    Consistency-aware inventory — verify warehouse before charging when cache is unreliable.
    """

    def __init__(self) -> None:
        self.warehouse = WarehouseService()
        self.cache = ProductCache(self.warehouse)
        self.orders_placed: List[str] = []
        self.orders_cancelled: List[str] = []
        self.verification_saves = 0

        for product_id in ("WIDGET-LTD", "WIDGET-PRO", "GADGET-X"):
            self.cache.refresh_from_warehouse(product_id)

    def check_availability(self, product_id: str) -> Dict:
        """Product page display with staleness awareness."""
        stock, is_stale = self.cache.get_stock(product_id)

        # TODO: Handle fresh out-of-stock, stale low-stock warnings, and normal display.
        if stock <= 0 and not is_stale:
            return {
                "product_id": product_id,
                "in_stock": False,
                "stock_level": 0,
                "display": "Out of Stock",
                "cache_status": "fresh",
            }

        return {
            "product_id": product_id,
            "in_stock": stock > 0,
            "stock_level": stock,
            "display": f"{stock} in stock" if stock > LOW_STOCK_THRESHOLD else f"Only {stock} left!",
            "cache_status": "stale" if is_stale else "fresh",
        }

    def place_order(self, product_id: str, quantity: int, customer_id: str) -> OrderResult:
        """Reserve in warehouse before charging payment."""
        order_id = f"ORD-{random.randint(1000, 9999)}"
        cache_stock, is_stale = self.cache.get_stock(product_id)

        # TODO: Reject immediately when cache is fresh and shows zero stock.
        # TODO: Set needs_verification when cache is stale, stock is low, or quantity is large.

        needs_verification = False

        if needs_verification:
            actual_stock = self.warehouse.get_stock(product_id)
            self.cache.update_stock(product_id, actual_stock)

            if actual_stock < quantity:
                self.verification_saves += 1
                return OrderResult(
                    success=False,
                    status=OrderStatus.REJECTED,
                    order_id=order_id,
                    product_id=product_id,
                    quantity=quantity,
                    message=f"Sorry, only {actual_stock} available (just verified)",
                    cache_was_stale=is_stale,
                    verified_against_warehouse=True,
                )

        result = self.warehouse.reserve_stock(product_id, quantity, order_id)

        if not result["success"]:
            return OrderResult(
                success=False,
                status=OrderStatus.REJECTED,
                order_id=order_id,
                product_id=product_id,
                quantity=quantity,
                message=result["message"],
                verified_against_warehouse=True,
                details=result,
            )

        remaining = result["remaining_stock"]
        self.cache.update_stock(product_id, remaining)
        self.orders_placed.append(order_id)

        return OrderResult(
            success=True,
            status=OrderStatus.CONFIRMED,
            order_id=order_id,
            product_id=product_id,
            quantity=quantity,
            message=f"Order confirmed! {remaining} remaining in stock.",
            cache_was_stale=is_stale,
            verified_against_warehouse=needs_verification,
        )

    def get_stats(self) -> Dict:
        return {
            "orders_placed": len(self.orders_placed),
            "orders_cancelled": len(self.orders_cancelled),
            "verification_saves": self.verification_saves,
            "warehouse": self.warehouse.get_stats(),
            "cache": self.cache.get_stats(),
        }


def simulate_burst_orders(
    system: BrokenInventorySystem | ConsistencyAwareInventorySystem,
    *,
    product_id: str = "WIDGET-LTD",
    customer_count: int = 10,
    stale_cache: bool = False,
) -> Dict:
    """Run sequential orders and return summary stats for monitors/tests."""
    if stale_cache and product_id in system.cache._cache:
        system.cache._cache[product_id]["updated_at"] = time.time() - CACHE_TTL - 1

    results: List[OrderResult] = []
    for index in range(customer_count):
        results.append(system.place_order(product_id, 1, f"cust_{index}"))

    confirmed = [r for r in results if r.status == OrderStatus.CONFIRMED]
    rejected = [r for r in results if r.status == OrderStatus.REJECTED]
    cancelled = [r for r in results if r.status == OrderStatus.CANCELLED]

    return {
        "confirmed": len(confirmed),
        "rejected": len(rejected),
        "cancelled": len(cancelled),
        "verification_saves": getattr(system, "verification_saves", 0),
        "results": results,
    }
