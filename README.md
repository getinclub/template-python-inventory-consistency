# Challenge: The Inventory That Lied to Customers

Welcome to your GetIn Club Sandbox!

## P0 INCIDENT — 47 orders, 5 units in stock

**Support:** Customers received order confirmations and charges, then cancellation emails. The product page showed "In Stock — Order Now!" while the warehouse had zero units.

**Root cause:** Product page reads from a **60-second stale Redis cache**. Warehouse deducted stock correctly, but the cache still showed "5 in stock" for a full minute. Orders were **charged before warehouse verification**.

---

## The trap

```python
# ❌ Trust cache → charge payment → reserve in warehouse → cancel if empty
cache_stock, is_stale = self.cache.get_stock(product_id)
# ... charge customer ...
result = self.warehouse.reserve_stock(...)  # too late
```

Eventual consistency is a **performance trade-off**, not a bug. The bug is building UX that assumes immediate consistency on top of a stale cache.

---

## Your task

Fix **`ConsistencyAwareInventorySystem`** in **`inventory_system.py`**:

1. **`check_availability()`** — show honest messaging when cache is stale or stock is low
2. **`place_order()`** — set **`needs_verification`** when cache is unreliable
3. **Verify warehouse BEFORE charging** — reject upfront, never cancel after payment

Do **not** modify `WarehouseService`, `ProductCache`, or `BrokenInventorySystem`.

**Hint:**

```python
needs_verification = (
    is_stale
    or cache_stock <= LOW_STOCK_THRESHOLD
    or quantity > cache_stock * 0.5
)

if cache_stock <= 0 and not is_stale:
    return OrderResult(..., status=OrderStatus.REJECTED, message="Out of stock")
```

---

## Expected monitor output (after fix)

```text
🟢 FIXED SYSTEM:
   ✅ Confirmed: 5 (matches actual stock)
   🛡️  Rejected before payment: 5
   💸 Refunds needed: 0

✅ CONSISTENCY-AWARE INVENTORY:
   Verify before charge · update cache on write · honest low-stock UX
```

---

## Local setup

```bash
pip install -r requirements.txt
pytest -v
python inventory_monitor.py
```

---

## Workflow

1. Fix `check_availability()` and `place_order()` in `inventory_system.py`.
2. Run `pytest -v`.
3. Commit, push, open a PR against `main`.

## Push as GitHub template

Repo name: **`template-python-inventory-consistency`**

Enable **Settings → Template repository** after pushing to your org.

---

## Book vs Prod

| Book | Prod |
|------|------|
| Cache "just works" | 60-second lag on hot items |
| Eventual consistency is abstract | 42 customers charged then cancelled |
| Read from cache for speed | Must verify source of truth near zero stock |

---

## Interview Tip

When asked about eventual consistency or caching, say: *"Eventual consistency isn't a bug — it's a trade-off for performance. The danger is when you build UX that assumes immediate consistency on top of an eventually consistent system. I fixed an inventory overselling problem where the product page read from a 60-second stale cache. Customers saw '5 in stock' when the warehouse had 0. The fix was threefold: show honest stock levels when the cache is stale ('Low Stock — Confirm Availability'), verify against the source of truth before charging payment for low-stock items, and update the cache immediately after each order instead of waiting for the TTL. The key principle: the closer stock gets to zero, the more you should bypass the cache and check the source of truth. This is called a 'read-through with freshness check' pattern."*

---

## Key concepts

1. **Eventual consistency** — replicas lag; stale reads are expected.
2. **Staleness near zero** — low stock magnifies cache errors into overselling.
3. **Verify before charge** — reserve/confirm pattern, not charge-then-cancel.
4. **Write-through cache updates** — refresh cache immediately after each order.
5. **CAP trade-off** — AP systems need application-level consistency guards.
