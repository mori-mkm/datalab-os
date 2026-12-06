"""The reviewer's own SQL for `pg_commerce`, written from docs/analytics/SEMANTICS.md §1–§2, not from the query
builder (this module must never import it). Different shape on purpose: eligible orders first (CTE), then their
lines, every metric computed and rounded in SQL, shares by a window over the full population (no LIMIT).
Runs through the same restricted executor and profile as the answer.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from datalab.analytics_db import executor

_TEMPLATE = (
    "WITH eligible AS ("
    " SELECT o.order_id, o.customer_id, o.region, o.order_date, cu.segment, {side} AS side"
    " FROM analytics_commerce.orders o"
    " JOIN analytics_commerce.customers cu ON cu.customer_id = o.customer_id"
    " WHERE o.status = 'completed' AND ({period}){order_filters}"
    "), lines AS ("
    " SELECT e.order_id, e.customer_id, e.region, e.order_date, e.segment, e.side, pr.category, pr.name AS product,"
    " li.quantity, li.net_line_amount"
    " FROM eligible e"
    " JOIN analytics_commerce.order_items li ON li.order_id = e.order_id"
    " JOIN analytics_commerce.products pr ON pr.sku = li.sku"
    " WHERE TRUE{line_filters}"
    ")"
    " SELECT {key} AS key,"
    " ROUND(SUM(net_line_amount), 2) AS revenue,"
    " COUNT(DISTINCT order_id) AS orders,"
    " COUNT(DISTINCT customer_id) AS customers,"
    " SUM(quantity) AS items_sold,"
    " ROUND(SUM(net_line_amount) / NULLIF(COUNT(DISTINCT order_id), 0), 2) AS avg_ticket,"
    " ROUND(100 * SUM(net_line_amount) / NULLIF(SUM(SUM(net_line_amount)) OVER (), 0), 2) AS revenue_share"
    " FROM lines{group}"
)
_KEY = {"month": "to_char(order_date, 'YYYY-MM')", "category": "category", "product": "product",
        "segment": "segment", "region": "region", "side": "side"}
_ORDER_FILTER = {"region": " AND o.region = ANY(%(f_region)s)", "segment": " AND cu.segment = ANY(%(f_segment)s)"}
_LINE_FILTER = {"category": " AND pr.category = ANY(%(f_category)s)", "product": " AND pr.name = ANY(%(f_product)s)"}


def _first_day(month: str, after: bool = False) -> date:
    y, m = int(month[:4]), int(month[5:])
    if after:
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return date(y, m, 1)


def queries(intent: dict) -> list[dict[str, Any]]:
    """[{purpose, sql, params, limit}] verifying a supported intent v2."""
    filters = {f["dimension"]: list(f["values"]) for f in intent["filters"]}
    params: dict[str, Any] = {f"f_{d}": v for d, v in filters.items()}
    if intent["operation"] == "compare":
        e, la = intent["comparison"]["earlier"], intent["comparison"]["later"]
        params |= {"e0": _first_day(e["start"]), "e1": _first_day(e["end"], True),
                   "l0": _first_day(la["start"]), "l1": _first_day(la["end"], True)}
        period = ("(o.order_date >= %(e0)s AND o.order_date < %(e1)s)"
                  " OR (o.order_date >= %(l0)s AND o.order_date < %(l1)s)")
        side = "CASE WHEN o.order_date >= %(l0)s THEN 'later' ELSE 'earlier' END"
    else:
        params |= {"p0": _first_day(intent["period"]["start"]), "p1": _first_day(intent["period"]["end"], True)}
        period, side = "o.order_date >= %(p0)s AND o.order_date < %(p1)s", "'all'"

    def sql(key: str | None) -> str:
        return _TEMPLATE.format(
            side=side, period=period,
            order_filters="".join(_ORDER_FILTER[d] for d in filters if d in _ORDER_FILTER),
            line_filters="".join(_LINE_FILTER[d] for d in filters if d in _LINE_FILTER),
            key=_KEY[key] if key else "'total'",
            group=f" GROUP BY {_KEY[key]} ORDER BY {_KEY[key]}" if key else "")

    op = intent["operation"]
    if op == "total":
        return [{"purpose": "total", "sql": sql(None), "params": params, "limit": 200}]
    if op == "compare":
        return [{"purpose": "answer", "sql": sql("side"), "params": params, "limit": 200}]
    return [{"purpose": "answer", "sql": sql(intent["dimension"]), "params": params, "limit": 200},
            {"purpose": "total", "sql": sql(None), "params": dict(params), "limit": 200}]


def run(dsn: str, intent: dict, profile: dict) -> dict:
    """Artifact body of `analytics_verification.json` (same shape as `analytics_query.json`)."""
    return {"source": intent["source"], **executor._run_all(dsn, profile, queries(intent))}
