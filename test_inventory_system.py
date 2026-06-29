"""CI grader — consistency-aware inventory must prevent overselling."""

from __future__ import annotations

import inspect
import time

import pytest

from inventory_system import (
    CACHE_TTL,
    LOW_STOCK_THRESHOLD,
    BrokenInventorySystem,
    ConsistencyAwareInventorySystem,
    OrderStatus,
    ProductCache,
    WarehouseService,
    simulate_burst_orders,
)
from inventory_monitor import run_inventory_monitor


def test_stale_cache_detected_after_ttl():
    cache = ProductCache(WarehouseService())
    cache.update_stock("WIDGET-LTD", 5)

    _, is_stale = cache.get_stock("WIDGET-LTD")
    assert is_stale is False

    cache._cache["WIDGET-LTD"]["updated_at"] = time.time() - CACHE_TTL - 1
    _, is_stale = cache.get_stock("WIDGET-LTD")
    assert is_stale is True


def test_warehouse_deducts_stock_atomically():
    warehouse = WarehouseService()
    initial = warehouse.get_stock("WIDGET-LTD")
    result = warehouse.reserve_stock("WIDGET-LTD", 2, "TEST-001")
    after = warehouse.get_stock("WIDGET-LTD")

    assert initial == 5
    assert result["success"] is True
    assert after == 3


def test_burst_orders_confirm_five_reject_five():
    system = ConsistencyAwareInventorySystem()
    summary = simulate_burst_orders(system, customer_count=10)

    assert summary["confirmed"] == 5, (
        f"Expected 5 confirmed orders, got {summary['confirmed']}. "
        "Verify warehouse before charging when stock is low or cache is stale."
    )
    assert summary["rejected"] == 5, (
        f"Expected 5 rejected orders, got {summary['rejected']}."
    )
    assert summary["cancelled"] == 0, (
        "Orders must be rejected before payment — never cancelled after charging."
    )


def test_cache_updated_immediately_after_order():
    system = ConsistencyAwareInventorySystem()
    system.place_order("WIDGET-LTD", 1, "cust_a")
    cache_stock, _ = system.cache.get_stock("WIDGET-LTD")
    assert cache_stock == 4


def test_low_stock_display_when_fresh():
    system = ConsistencyAwareInventorySystem()
    for index in range(3):
        system.place_order("WIDGET-LTD", 1, f"cust_{index}")

    availability = system.check_availability("WIDGET-LTD")
    display = availability.get("display", "")

    assert availability["cache_status"] == "fresh"
    assert availability["stock_level"] <= LOW_STOCK_THRESHOLD
    assert "Only" in display and "Confirm Availability" not in display, (
        f"Fresh low stock should show urgency, got '{display}'."
    )


def test_stale_low_stock_shows_confirm_availability():
    system = ConsistencyAwareInventorySystem()
    system.cache.update_stock("WIDGET-LTD", 2)
    system.cache._cache["WIDGET-LTD"]["updated_at"] = time.time() - CACHE_TTL - 1

    availability = system.check_availability("WIDGET-LTD")
    display = availability.get("display", "")

    assert availability["cache_status"] == "stale"
    assert "Confirm Availability" in display or "Checking stock" in display, (
        f"Stale low stock must warn customers, got '{display}'."
    )


def test_verification_prevents_stale_oversell():
    system = ConsistencyAwareInventorySystem()
    system.cache.update_stock("WIDGET-LTD", 5)
    system.cache._cache["WIDGET-LTD"]["updated_at"] = time.time() - CACHE_TTL - 1

    for index in range(5):
        system.warehouse.reserve_stock("WIDGET-LTD", 1, f"pre_{index}")

    result = system.place_order("WIDGET-LTD", 1, "unlucky_customer")

    assert result.success is False
    assert result.status == OrderStatus.REJECTED
    assert result.verified_against_warehouse is True
    assert system.verification_saves >= 1, (
        "Stale cache showed stock but warehouse was empty — verification_saves must increment."
    )


def test_fresh_zero_stock_rejects_without_cancelled():
    system = ConsistencyAwareInventorySystem()
    for index in range(5):
        system.place_order("WIDGET-LTD", 1, f"cust_{index}")

    result = system.place_order("WIDGET-LTD", 1, "too_late")
    assert result.success is False
    assert result.status == OrderStatus.REJECTED
    assert len(system.orders_cancelled) == 0


def test_place_order_checks_verification_conditions():
    source = inspect.getsource(ConsistencyAwareInventorySystem.place_order)
    assert "needs_verification" in source
    assert "is_stale" in source
    assert "LOW_STOCK_THRESHOLD" in source


def test_broken_system_creates_cancellations_on_stale_cache():
    broken = BrokenInventorySystem()
    broken.cache.update_stock("WIDGET-LTD", 5)
    broken.cache._cache["WIDGET-LTD"]["updated_at"] = time.time() - CACHE_TTL - 1

    for index in range(5):
        broken.warehouse.reserve_stock("WIDGET-LTD", 1, f"pre_{index}")

    summary = simulate_burst_orders(broken, customer_count=3, stale_cache=True)
    assert summary["cancelled"] >= 1, "Broken system should cancel after charging on stale cache."


def test_inventory_monitor_passes():
    report = run_inventory_monitor()
    assert "✅ CONSISTENCY-AWARE INVENTORY" in report
    assert "❌ Fix check_availability()" not in report
