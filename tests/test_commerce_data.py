"""ANALYTICS-003 commerce generator: determinism, pinned literals and patterns (no DB).

The oracle here is plain Python over the raw generator rows, written from docs/analytics/SEMANTICS.md §1/§2 with a
LITERAL authorized-region list. It imports nothing from the semantic layer, query builder, verification or answer
modules. Pinned literals (SEMANTICS §4(b)) change only with human approval.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal

import pytest

from datalab.analytics_db.commerce_data import (
    CATEGORIES,
    PRODUCTS,
    REGIONS_AUTHORIZED,
    REGIONS_DENIED,
    SEED,
    SEGMENTS,
    generate,
    fingerprint,
)

AUTHORIZED = ("SP", "MG", "PR", "RS")  # literal on purpose (SEMANTICS §4(a))

# ---- §4(b) pinned literals (pending Matheus' approval, Gate A) ----
PINNED_COUNTS = {"orders": 15547, "order_items": 26863, "products": 40, "customers": 800}
PINNED_FINGERPRINT = "e3860cb44dfd43d42bc17a6d52fd6202d11d077fec2149856cd57e7ebb83ba5d"
PINNED_MONTHS = {  # in-scope completed: revenue, orders, customers
    (2025, 1): (Decimal("756259.74"), 314, 158),
    (2026, 11): (Decimal("1570594.54"), 768, 300),
}
PINNED_CATEGORY_TOP3_2026_11 = [
    ("Eletrônicos", Decimal("789769.60")),
    ("Casa", Decimal("305178.17")),
    ("Esportes", Decimal("191989.19")),
]


@pytest.fixture(scope="module")
def data():
    return generate()


def month_bounds(y: int, m: int) -> tuple[date, date]:
    return date(y, m, 1), (date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1))


def oracle(data, y: int, m: int, *, category: str | None = None) -> dict:
    """revenue/orders/customers/items_sold for one month, in scope, completed only (SEMANTICS §2)."""
    start, end = month_bounds(y, m)
    cat = {sku: c for sku, _, c in data["products"]}
    orders = {
        o[0]: o for o in data["orders"] if o[4] == "completed" and o[3] in AUTHORIZED and start <= o[1] < end
    }
    lines = [i for i in data["order_items"] if i[0] in orders and (category is None or cat[i[2]] == category)]
    if category is not None:
        orders = {k: o for k, o in orders.items() if k in {i[0] for i in lines}}
    return {
        "revenue": sum((i[5] for i in lines), Decimal("0.00")),
        "orders": len(orders),
        "customers": len({o[2] for o in orders.values()}),
        "items_sold": sum(i[3] for i in lines),
    }


def ranking(data, y: int, m: int, key) -> list[tuple[str, Decimal]]:
    """Revenue by key(line), desc, tie-break key asc."""
    start, end = month_bounds(y, m)
    eligible = {o[0] for o in data["orders"] if o[4] == "completed" and o[3] in AUTHORIZED and start <= o[1] < end}
    rev: dict[str, Decimal] = {}
    for i in data["order_items"]:
        if i[0] in eligible:
            rev[key(i)] = rev.get(key(i), Decimal("0.00")) + i[5]
    return sorted(rev.items(), key=lambda kv: (-kv[1], kv[0]))


def category_ranking(data, y: int, m: int):
    cat = {sku: c for sku, _, c in data["products"]}
    return ranking(data, y, m, lambda i: cat[i[2]])


# ---------- determinism and pinned literals ----------

def test_generate_is_deterministic(data):
    assert SEED == 20250101
    again = generate(SEED)
    assert again == data and fingerprint(again) == fingerprint(data)
    assert fingerprint(generate(SEED + 1)) != fingerprint(data)


def test_pinned_counts_and_fingerprint(data):
    assert {t: len(rows) for t, rows in data.items()} == PINNED_COUNTS
    assert fingerprint(data) == PINNED_FINGERPRINT


def test_counts_in_contract_ranges(data):
    assert 10_000 <= len(data["orders"]) <= 20_000
    assert 700 <= len(data["customers"]) <= 900 and 35 <= len(data["products"]) <= 45


@pytest.mark.parametrize("ym", sorted(PINNED_MONTHS), ids=lambda ym: f"{ym[0]}-{ym[1]:02d}")
def test_pinned_month_literals(data, ym):
    got = oracle(data, *ym)
    assert (got["revenue"], got["orders"], got["customers"]) == PINNED_MONTHS[ym]


def test_pinned_category_top3(data):
    assert category_ranking(data, 2026, 11)[:3] == PINNED_CATEGORY_TOP3_2026_11


# ---------- SEMANTICS §1 invariants ----------

def test_invariants(data):
    for table, rows in data.items():
        assert all(v is not None for row in rows for v in row), table
    assert len({o[0] for o in data["orders"]}) == len(data["orders"])
    assert len({(i[0], i[1]) for i in data["order_items"]}) == len(data["order_items"])
    assert len({p[0] for p in data["products"]}) == len(data["products"])
    assert {o[0] for o in data["orders"]} == {i[0] for i in data["order_items"]}  # every order has >= 1 line
    assert {i[2] for i in data["order_items"]} <= {p[0] for p in data["products"]}
    assert {o[4] for o in data["orders"]} == {"completed", "cancelled"}
    region = {c[0]: c[3] for c in data["customers"]}
    assert all(region[o[2]] == o[3] for o in data["orders"])  # orders.region = customers.region
    assert all(i[3] > 0 and i[5] >= 0 and i[4] >= 0 for i in data["order_items"])
    money = [v for i in data["order_items"] for v in (i[4], i[5])]
    assert all(isinstance(v, Decimal) and v == v.quantize(Decimal("0.01")) and v.as_tuple().exponent == -2 for v in money)
    assert {c[4] for c in data["customers"]} == {"SENSITIVE_FIXTURE_ONLY"}
    assert {c[3] for c in data["customers"]} == set(AUTHORIZED) | {"RJ", "BA"}
    assert {c[2] for c in data["customers"]} == set(SEGMENTS)


def test_member_constants(data):
    assert REGIONS_AUTHORIZED == AUTHORIZED and REGIONS_DENIED == ("RJ", "BA")
    assert {p[0]: (p[1], p[2]) for p in data["products"]} == PRODUCTS
    assert set(CATEGORIES) == {p[2] for p in data["products"]}
    names = {n for n, _ in PRODUCTS.values()}
    assert len(names) == len(PRODUCTS)
    assert names & set(CATEGORIES) == {"Café"}  # deliberate SEMANTICS §5 "clarify which dimension" case
    assert dict(Counter(c for _, c in PRODUCTS.values()))["Café"] == 5


# ---------- encoded patterns ----------

def test_coverage_is_23_complete_months(data):
    dates = [o[1] for o in data["orders"]]
    assert min(dates) == date(2025, 1, 1) and max(dates) == date(2026, 11, 30)
    months = {(d.year, d.month) for d in dates}
    assert len(months) == 23
    for y, m in months:
        assert oracle(data, y, m)["orders"] > 0


def test_declining_pair_and_year_boundary(data):
    assert oracle(data, 2026, 1)["revenue"] < oracle(data, 2025, 12)["revenue"]
    assert oracle(data, 2026, 11)["revenue"] > oracle(data, 2025, 11)["revenue"]  # growth year over year


def test_cancellations_repeat_customers_and_denied_rows(data):
    assert any(o[4] == "cancelled" and o[3] in AUTHORIZED for o in data["orders"])
    per_customer = Counter(o[2] for o in data["orders"] if o[4] == "completed" and o[3] in AUTHORIZED)
    assert sum(1 for n in per_customer.values() if n >= 2) > 100
    assert {o[3] for o in data["orders"]} >= {"RJ", "BA"}


def test_category_and_ticket_differences(data):
    ranked = category_ranking(data, 2026, 11)
    assert ranked[0][1] > 10 * ranked[-1][1]
    tickets = {}
    for seg in SEGMENTS:
        ids = {c[0] for c in data["customers"] if c[2] == seg}
        orders = {o[0] for o in data["orders"] if o[4] == "completed" and o[3] in AUTHORIZED and o[2] in ids}
        rev = sum(i[5] for i in data["order_items"] if i[0] in orders)
        tickets[seg] = rev / len(orders)
    assert tickets["Corporativo"] > tickets["Pequena Empresa"] > tickets["Consumidor"]


def test_empty_filtered_month_and_zero_baseline(data):
    for m in (1, 2):
        assert oracle(data, 2025, m, category="Café")["orders"] == 0  # no_data
    march = oracle(data, 2025, 3, category="Café")
    assert march["orders"] > 0 and march["revenue"] == Decimal("0.00")  # zero_denominator for delta_pct
    assert oracle(data, 2025, 4, category="Café")["revenue"] > 0


def test_planted_product_revenue_tie(data):
    top = ranking(data, 2026, 6, lambda i: i[2])[:10]
    assert top[6:8] == [("SKU-008", Decimal("43063.70")), ("SKU-015", Decimal("43063.70"))]


def test_month_end_orders_exist_for_boundary_mutation(data):
    assert any(o[1] == date(2026, 10, 31) and o[4] == "completed" and o[3] in AUTHORIZED for o in data["orders"])


def test_non_additive_category_breakdown(data):
    total = oracle(data, 2026, 11)
    parts = [oracle(data, 2026, 11, category=c) for c in CATEGORIES]
    assert sum(p["orders"] for p in parts) > total["orders"]
    assert sum(p["customers"] for p in parts) > total["customers"]
    assert sum(p["revenue"] for p in parts) == total["revenue"]
