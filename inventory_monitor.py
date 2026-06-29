"""
Inventory Monitor — compares broken vs consistency-aware order flows.
"""

from __future__ import annotations

import time

from inventory_system import (
    CACHE_TTL,
    BrokenInventorySystem,
    ConsistencyAwareInventorySystem,
    OrderStatus,
    simulate_burst_orders,
)


def run_inventory_monitor(*, customer_count: int = 10) -> str:
    lines: list[str] = [
        "🔍 Inventory Consistency Monitor",
        "",
        "🔴 BROKEN SYSTEM (trusts stale cache, charges before verify):",
    ]

    broken = BrokenInventorySystem()
    broken.cache.update_stock("WIDGET-LTD", 5)
    broken.cache._cache["WIDGET-LTD"]["updated_at"] = time.time() - CACHE_TTL - 1

    broken_summary = simulate_burst_orders(broken, customer_count=customer_count, stale_cache=True)
    lines.append(f"   Cache showed 5 in stock (stale) while warehouse had 5 units")
    lines.append(f"   ✅ Confirmed: {broken_summary['confirmed']}")
    lines.append(f"   ❌ Cancelled after charge: {broken_summary['cancelled']}")
    lines.append(f"   💸 Refunds needed: {broken_summary['cancelled']}")

    if broken_summary["cancelled"] > 0:
        lines.append("   ❌ Customers charged then cancelled — PR nightmare")
    else:
        lines.append("   ⚠️  Broken path did not reproduce cancellations")

    lines.extend(["", "🟢 FIXED SYSTEM (verify warehouse before charging):"])

    fixed = ConsistencyAwareInventorySystem()
    fixed_summary = simulate_burst_orders(fixed, customer_count=customer_count)

    lines.append(f"   ✅ Confirmed: {fixed_summary['confirmed']} (matches actual stock)")
    lines.append(f"   🛡️  Rejected before payment: {fixed_summary['rejected']}")
    lines.append(f"   🛡️  Verification saves: {fixed_summary['verification_saves']}")
    lines.append(f"   💸 Refunds needed: 0")

    if fixed_summary["confirmed"] == 5 and fixed_summary["cancelled"] == 0:
        stale_guard = ConsistencyAwareInventorySystem()
        stale_guard.cache.update_stock("WIDGET-LTD", 5)
        stale_guard.cache._cache["WIDGET-LTD"]["updated_at"] = time.time() - CACHE_TTL - 1
        for index in range(5):
            stale_guard.warehouse.reserve_stock("WIDGET-LTD", 1, f"pre_{index}")
        guard_result = stale_guard.place_order("WIDGET-LTD", 1, "guard_customer")
        stale_ok = (
            guard_result.success is False
            and guard_result.status == OrderStatus.REJECTED
            and stale_guard.verification_saves >= 1
        )
    else:
        stale_ok = False

    if fixed_summary["confirmed"] == 5 and fixed_summary["cancelled"] == 0 and stale_ok:
        lines.extend([
            "",
            "✅ CONSISTENCY-AWARE INVENTORY:",
            "   Verify before charge · update cache on write · honest low-stock UX",
            "   0 refunds · 0 angry cancellation emails",
        ])
    else:
        lines.extend([
            "",
            "❌ Fix check_availability() and place_order() in inventory_system.py",
        ])

    return "\n".join(lines)


if __name__ == "__main__":
    print(run_inventory_monitor())
