"""Restricted query builder for `pg_commerce` (contract §6): SQL only from the fragment dicts below, keyed by
semantic ids; values only as bound params; reads only `analytics_commerce.*`. Formulas = SEMANTICS §2.

Every query starts from order lines joined to their order: every order has >= 1 line, so COUNT(DISTINCT) over the
join is the order/customer count, and a category/product filter or breakdown restricts the lines (SEMANTICS §2 L).
"""

from __future__ import annotations

from datetime import date
from typing import Any

_FROM = ("FROM analytics_commerce.orders o"
         " JOIN analytics_commerce.order_items i ON i.order_id = o.order_id")
_JOIN = {"products": " JOIN analytics_commerce.products p ON p.sku = i.sku",
         "customers": " JOIN analytics_commerce.customers c ON c.customer_id = o.customer_id"}
_KEY = {"month": ("to_char(o.order_date, 'YYYY-MM')", None), "category": ("p.category", "products"),
        "product": ("p.name", "products"), "segment": ("c.segment", "customers"), "region": ("o.region", None)}
_MEASURE = {"revenue": "SUM(i.net_line_amount)", "orders": "COUNT(DISTINCT o.order_id)",
            "customers": "COUNT(DISTINCT o.customer_id)", "items_sold": "SUM(i.quantity)"}
_NEEDS = {"revenue": ["revenue"], "orders": ["orders"], "customers": ["customers"], "items_sold": ["items_sold"],
          "avg_ticket": ["revenue", "orders"], "revenue_share": ["revenue"]}
# Ranking value: the displayed (2 dp) value for avg_ticket; share ranks by its revenue (same denominator).
_RANK = {**_MEASURE, "avg_ticket": "ROUND(SUM(i.net_line_amount) / COUNT(DISTINCT o.order_id), 2)",
         "revenue_share": "SUM(i.net_line_amount)"}
_ELIGIBLE = " WHERE o.status = 'completed'"
_PERIOD = " AND o.order_date >= %(start)s AND o.order_date < %(end)s"
_COMPARE_PERIOD = (" AND ((o.order_date >= %(earlier_start)s AND o.order_date < %(earlier_end)s)"
                   " OR (o.order_date >= %(later_start)s AND o.order_date < %(later_end)s))")
_COMPARE_KEY = "CASE WHEN o.order_date < %(later_start)s THEN 'earlier' ELSE 'later' END"
_FILTER = {"region": (" AND o.region = ANY(%(region)s)", None),
           "segment": (" AND c.segment = ANY(%(segment)s)", "customers"),
           "category": (" AND p.category = ANY(%(category)s)", "products"),
           "product": (" AND p.name = ANY(%(product)s)", "products")}
_ORDER = {"desc": " DESC", "asc": " ASC"}


def month_start(month: str) -> date:
    y, m = map(int, month.split("-"))
    return date(y, m, 1)


def month_end(month: str) -> date:
    """First day of the month after `month` (exclusive bound)."""
    y, m = map(int, month.split("-"))
    return date(y + m // 12, m % 12 + 1, 1)


def _sql(intent: dict, key: str | None, *, ranked: bool) -> str:
    joins = {_KEY[key][1]} if key in _KEY else set()
    joins |= {_FILTER[f["dimension"]][1] for f in intent["filters"]}
    select = [f"{_MEASURE[m]} AS {m}" for m in _NEEDS[intent["metric"]]]
    if key == "compare":
        select.insert(0, f"{_COMPARE_KEY} AS key")
    elif key:
        select.insert(0, f"{_KEY[key][0]} AS key")
    sql = f"SELECT {', '.join(select)} {_FROM}" + "".join(_JOIN[j] for j in ("products", "customers") if j in joins)
    sql += _ELIGIBLE + (_COMPARE_PERIOD if key == "compare" else _PERIOD)
    sql += "".join(_FILTER[f["dimension"]][0] for f in intent["filters"])
    if key:
        sql += " GROUP BY 1"
    if ranked:
        sql += f" ORDER BY {_RANK[intent['metric']]}{_ORDER[intent['order']]}, key ASC LIMIT %(limit)s"
    elif key:
        sql += " ORDER BY key"
    return sql


def build(intent: dict) -> list[dict[str, Any]]:
    """[{purpose: "answer"|"total", sql, params}] for a supported intent v2."""
    op = intent["operation"]
    params: dict[str, Any] = {f["dimension"]: list(f["values"]) for f in intent["filters"]}
    if op == "compare":
        for side in ("earlier", "later"):
            span = intent["comparison"][side]
            params[f"{side}_start"], params[f"{side}_end"] = month_start(span["start"]), month_end(span["end"])
        return [{"purpose": "answer", "sql": _sql(intent, "compare", ranked=False), "params": params}]
    params["start"], params["end"] = month_start(intent["period"]["start"]), month_end(intent["period"]["end"])
    if op == "total":
        return [{"purpose": "answer", "sql": _sql(intent, None, ranked=False), "params": params}]
    ranked = op in ("by_dimension", "share")
    answer_params = {**params, "limit": intent["limit"] + 1} if ranked else params  # +1 = truncation probe
    # Totals (KPI, share denominator, non-additive totals) always come from their own full query.
    return [{"purpose": "answer", "sql": _sql(intent, intent["dimension"], ranked=ranked), "params": answer_params},
            {"purpose": "total", "sql": _sql(intent, None, ranked=False), "params": dict(params)}]
