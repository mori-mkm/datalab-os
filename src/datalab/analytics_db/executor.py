"""The only runtime code that talks to the analytics Postgres: fixed templates, bound date params, read-only.

No public function accepts SQL text. Every call runs in a READ ONLY transaction with a local statement timeout
and fails closed (`unsafe_role`) unless the connected role is the restricted one. Errors are wrapped into
AnalyticsDbError with fixed, sanitized messages (no DSN, password, host or server text).
"""

from __future__ import annotations

import re
import time
from datetime import date
from decimal import Decimal
from typing import Any, Literal

PROFILE = {
    "id": "demo_sp",
    "role": "datalab_analyst_sp",
    "scope": "region = 'SP'",
    "excluded": ["crm.customers.tax_id"],
    "resources": ["analytics_sp.orders_sp", "analytics_sp.products"],
}
COMMERCE_PROFILE = {
    "id": "commerce_analyst",
    "role": "datalab_commerce_analyst",
    "scope": "region IN ('SP','MG','PR','RS')",
    "excluded": ["commerce.customers.tax_id"],
    "resources": ["analytics_commerce.orders", "analytics_commerce.order_items", "analytics_commerce.products",
                  "analytics_commerce.customers"],
}
# Per profile id: the schema the role may read and the base tables it must NOT be able to read.
_GUARD = {
    "demo_sp": ("analytics_sp", ["sales.orders", "sales.products", "crm.customers"]),
    "commerce_analyst": ("analytics_commerce", ["commerce.orders", "commerce.order_items", "commerce.products",
                                                "commerce.customers"]),
}

TEMPLATES: dict[str, str] = {
    "monthly_revenue": (
        "SELECT sum(net_amount) AS revenue, count(*) AS orders FROM analytics_sp.orders_sp"
        " WHERE status = 'completed' AND order_date >= %(start)s AND order_date < %(end)s"
    ),
    "revenue_by_product": (
        "SELECT p.product_code, sum(o.net_amount) AS revenue, count(*) AS orders"
        " FROM analytics_sp.orders_sp o JOIN analytics_sp.products p ON p.product_id = o.product_id"
        " WHERE o.status = 'completed' AND o.order_date >= %(start)s AND o.order_date < %(end)s"
        " GROUP BY p.product_code ORDER BY revenue DESC, p.product_code"
    ),
}
SOURCES = {
    "monthly_revenue": ["analytics_sp.orders_sp"],
    "revenue_by_product": ["analytics_sp.orders_sp", "analytics_sp.products"],
}

ErrorCode = Literal["unavailable", "timeout", "unsafe_role", "query_failed", "not_configured", "access_denied",
                    "auth_failed", "auth_expired"]

# Fails closed if the role is not the profile's role, is privileged, or can read any base table directly.
# By oid: resolving 'sales.orders' by name would itself need USAGE on schema sales.
# A missing base table counts as unsafe too (wrong database): the count must match the profile's list.
_BASE = (
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
    " WHERE n.nspname || '.' || c.relname = ANY(%(base)s)"
)
_ROLE_CHECK = (
    "SELECT current_user, current_user <> %(role)s OR r.rolsuper OR r.rolbypassrls OR ("
    f" SELECT count(*) <> cardinality(%(base)s::text[]) OR bool_or(has_table_privilege(c.oid, 'SELECT')) {_BASE})"
    " FROM pg_roles r WHERE r.rolname = current_user"
)
_DISCOVER = (
    "SELECT table_schema || '.' || table_name, column_name, data_type FROM information_schema.columns"
    " WHERE table_schema = %(schema)s ORDER BY table_name, ordinal_position"
)
# Live observation of the session the catalog was read in (same base tables, by oid, as _ROLE_CHECK).
_OBSERVE = (
    "SELECT current_user, current_setting('transaction_read_only'), current_setting('statement_timeout'),"
    " r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb, ("
    f" SELECT count(*) FILTER (WHERE has_table_privilege(c.oid, 'SELECT')) {_BASE})"
    " FROM pg_roles r WHERE r.rolname = current_user"
)
# Data Explorer previews: the key is the only client input; SQL is fixed. LIMIT 21 = 20 shown + truncation probe.
PREVIEW_LIMIT = 20
PREVIEWS: dict[str, str] = {
    "analytics_sp.orders_sp": (
        "SELECT order_id, order_date, region, product_id, status, net_amount FROM analytics_sp.orders_sp"
        " ORDER BY order_date, order_id LIMIT 21"
    ),
    "analytics_sp.products": (
        "SELECT product_id, product_code, name FROM analytics_sp.products ORDER BY product_code, product_id LIMIT 21"
    ),
}
COMMERCE_PREVIEWS: dict[str, str] = {  # customers is not previewed
    "analytics_commerce.orders": (
        "SELECT order_id, order_date, customer_id, region, status FROM analytics_commerce.orders"
        " ORDER BY order_date, order_id LIMIT 21"
    ),
    "analytics_commerce.order_items": (
        "SELECT order_id, line_no, sku, quantity, unit_price, net_line_amount FROM analytics_commerce.order_items"
        " ORDER BY order_id, line_no LIMIT 21"
    ),
    "analytics_commerce.products": "SELECT sku, name, category FROM analytics_commerce.products ORDER BY sku LIMIT 21",
}


class AnalyticsDbError(Exception):
    def __init__(self, code: ErrorCode, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _validate(template_id: str, params: dict[str, date], limit: int, timeout_ms: int) -> None:
    if template_id not in TEMPLATES:
        raise ValueError("unknown template id")
    if not isinstance(params, dict) or set(params) != {"start", "end"}:
        raise ValueError("params must be exactly {start, end}")
    # datetime is a date subclass; only plain dates are accepted.
    if any(type(v) is not date for v in params.values()):
        raise ValueError("params must be dates")
    if params["start"] >= params["end"]:
        raise ValueError("start must be before end")
    if type(limit) is not int or limit < 1 or type(timeout_ms) is not int or timeout_ms < 1:
        raise ValueError("limit and timeout_ms must be positive integers")


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _session(dsn: str, timeout_ms: int, fn, profile: dict = PROFILE):
    """Connect, BEGIN READ ONLY, SET LOCAL statement_timeout, check the role against `profile`, then run
    fn(cursor, user)."""
    guard = {"role": profile["role"], "base": _GUARD[profile["id"]][1]}
    import psycopg
    from psycopg import errors

    try:
        conn = psycopg.connect(dsn, connect_timeout=5)
    except psycopg.Error:
        raise AnalyticsDbError("unavailable", "analytics database is unreachable") from None
    try:
        with conn:
            conn.read_only = True
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('statement_timeout', %s, true)", [f"{timeout_ms}ms"])
                row = cur.execute(_ROLE_CHECK, guard).fetchone()
                if row is None or row[1]:
                    raise AnalyticsDbError("unsafe_role", "connected role is not the restricted analytics role")
                result = fn(cur, row[0])
            conn.rollback()  # read-only work; nothing to commit
            return result
    except errors.QueryCanceled:
        raise AnalyticsDbError("timeout", f"query exceeded {timeout_ms} ms") from None
    except psycopg.OperationalError:
        raise AnalyticsDbError("unavailable", "analytics database connection failed") from None
    except psycopg.Error:
        raise AnalyticsDbError("query_failed", "analytics query failed") from None


def _execute(dsn: str, query: str, params: dict, *, limit: int, timeout_ms: int, profile: dict = PROFILE) -> dict:
    """Internal: run a trusted query string. Only TEMPLATES, PREVIEWS (and tests) reach this; never exposed publicly."""

    def work(cur, user):
        started = time.perf_counter()
        cur.execute(query, params)
        rows = cur.fetchmany(limit + 1)
        duration_ms = round((time.perf_counter() - started) * 1000)
        columns = [d.name for d in cur.description or []]
        return {
            "current_user": user,
            "columns": columns,
            "rows": [{c: _json(v) for c, v in zip(columns, r)} for r in rows[:limit]],
            "row_count": min(len(rows), limit),
            "truncated": len(rows) > limit,
            "duration_ms": duration_ms,
        }

    return _session(dsn, timeout_ms, work, profile)


def _run(dsn: str, profile: dict, sql: str, params: dict, *, limit: int = 200, timeout_ms: int = 5000) -> dict:
    """Package-private: run builder/verification SQL (module-level fragments only) as `profile`'s role."""
    if profile["id"] not in _GUARD:
        raise ValueError("unknown profile")
    if type(limit) is not int or limit < 1 or type(timeout_ms) is not int or timeout_ms < 1:
        raise ValueError("limit and timeout_ms must be positive integers")
    return _execute(dsn, sql, params, limit=limit, timeout_ms=timeout_ms, profile=profile)


def _run_all(dsn: str, profile: dict, queries: list[dict]) -> dict:
    """Run [{purpose, sql, params, limit?}] (builder or verification output) and return the artifact body
    {profile, current_user, queries: [{purpose, sql, params, sources, columns, rows, row_count, truncated,
    duration_ms}]}. A mix of session users is reported as-is (the review's identity check fails on it)."""
    records, users = [], set()
    for q in queries:
        result = _run(dsn, profile, q["sql"], q["params"], limit=q.get("limit", 200))
        users.add(result.pop("current_user"))
        records.append({"purpose": q["purpose"], "sql": q["sql"], "params": json_params(q["params"]),
                        "sources": sorted(set(re.findall(r"analytics_commerce\.\w+", q["sql"]))), **result})
    return {"profile": profile, "current_user": ",".join(sorted(users)), "queries": records}


def json_params(params: dict) -> dict:
    return {k: [_json(x) for x in v] if isinstance(v, list) else _json(v) for k, v in params.items()}


def run_template(dsn: str, template_id: str, params: dict[str, date], *, limit: int = 200,
                 timeout_ms: int = 5000) -> dict:
    _validate(template_id, params, limit, timeout_ms)
    sql = TEMPLATES[template_id]
    result = _execute(dsn, sql, dict(params), limit=limit, timeout_ms=timeout_ms)
    return {
        "template_id": template_id,
        "sql": sql,
        "params": {"start": params["start"].isoformat(), "end": params["end"].isoformat()},
        "sources": list(SOURCES[template_id]),
        **result,
    }


def _resources(cur, profile: dict = PROFILE) -> list[dict]:
    resources: dict[str, list[dict]] = {}
    for table, column, dtype in cur.execute(_DISCOVER, {"schema": _GUARD[profile["id"]][0]}).fetchall():
        resources.setdefault(table, []).append({"name": column, "type": dtype})
    return [{"name": name, "columns": cols} for name, cols in resources.items()]


def discover(dsn: str) -> list[dict]:
    return _session(dsn, 5000, lambda cur, _user: _resources(cur))


def catalog(dsn: str) -> dict:
    """Resources plus what the same restricted session observed about itself (role flags, privileges, settings)."""
    return _catalog(dsn, PROFILE)


def _catalog(dsn: str, profile: dict) -> dict:
    base = _GUARD[profile["id"]][1]

    def work(cur, _user):
        resources = _resources(cur, profile)
        user, read_only, timeout, sup, bypass, createrole, createdb, readable = cur.execute(
            _OBSERVE, {"base": base}).fetchone()
        enforcement = [
            {"id": "not_superuser", "passed": not sup, "detail": f"rolsuper = {str(sup).lower()}"},
            {"id": "no_bypassrls", "passed": not bypass, "detail": f"rolbypassrls = {str(bypass).lower()}"},
            {"id": "no_createrole", "passed": not createrole, "detail": f"rolcreaterole = {str(createrole).lower()}"},
            {"id": "no_createdb", "passed": not createdb, "detail": f"rolcreatedb = {str(createdb).lower()}"},
            {"id": "no_base_table_select", "passed": readable == 0,
             "detail": f"SELECT on {readable} of {len(base)} base tables ({', '.join(base)})"},
            {"id": "read_only_session", "passed": read_only == "on", "detail": f"transaction_read_only = {read_only} (set by the executor per transaction, not a grant)"},
        ]
        observed = {"current_user": user, "read_only": read_only == "on", "statement_timeout": timeout}
        return {"resources": resources, "observed": observed, "enforcement": enforcement}

    return _session(dsn, 5000, work, profile)


def preview(dsn: str, resource: str) -> dict:
    """First rows of an allowlisted view. `resource` is only a dict key; unknown keys raise before any I/O."""
    sql = PREVIEWS[resource]
    return {"resource": resource, "sql": sql, **_execute(dsn, sql, {}, limit=PREVIEW_LIMIT, timeout_ms=5000)}


def _preview_commerce(dsn: str, resource: str) -> dict:
    sql = COMMERCE_PREVIEWS[resource]
    return {"resource": resource, "sql": sql, **_execute(dsn, sql, {}, limit=PREVIEW_LIMIT, timeout_ms=5000,
                                                          profile=COMMERCE_PROFILE)}
