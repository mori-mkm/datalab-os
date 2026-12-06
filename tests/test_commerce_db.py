"""ANALYTICS-003 commerce DB (AC02, AC03): bootstrap, DB == Python oracle, analyst governance, §4(c) mutations.

Needs DATALAB_COMMERCE_TEST_DSN (commerce analyst, test db) in the environment and the admin DSN from
infra/analytics-db/.env; otherwise skips. Mutations run only against datalab_commerce_test and restore in `finally`.
Never print DSNs: they stay in module constants, never in test ids or messages. The cross-DSN `unsafe_role`
check belongs to the engine suite.
"""

from __future__ import annotations

import copy
import os
from decimal import Decimal

import pytest
from test_commerce_data import (
    AUTHORIZED,
    PINNED_CATEGORY_TOP3_2026_11,
    PINNED_COUNTS,
    PINNED_FINGERPRINT,
    PINNED_MONTHS,
    category_ranking,
    month_bounds,
    oracle,
)

from datalab.analytics_db.bootstrap import bootstrap, load_admin_env, read_commerce
from datalab.analytics_db.commerce_data import CATEGORIES, PRODUCTS, fingerprint, generate

load_admin_env()
TEST_DSN = os.environ.get("DATALAB_COMMERCE_TEST_DSN")
ADMIN_DSN = os.environ.get("DATALAB_ANALYTICS_ADMIN_DSN")
FIXTURE_TEST_DSN = os.environ.get("DATALAB_ANALYTICS_TEST_DSN")  # optional: fixture role must not reach commerce
TEST_DB = "datalab_commerce_test"
ANALYST = "datalab_commerce_analyst"
VIEWS = ["analytics_commerce.customers", "analytics_commerce.order_items", "analytics_commerce.orders",
         "analytics_commerce.products"]

pytestmark = [
    pytest.mark.commerce_db,
    pytest.mark.skipif(
        not (TEST_DSN and ADMIN_DSN),
        reason="commerce DB not configured: set DATALAB_COMMERCE_TEST_DSN and DATALAB_ANALYTICS_ADMIN_DSN",
    ),
]


def _admin(dbname: str = TEST_DB):
    import psycopg
    from psycopg.conninfo import make_conninfo

    return psycopg.connect(make_conninfo(ADMIN_DSN, dbname=dbname), autocommit=True)


def _analyst():
    import psycopg

    return psycopg.connect(TEST_DSN, autocommit=True)


@pytest.fixture(scope="module")
def loaded():
    from psycopg.conninfo import conninfo_to_dict

    assert conninfo_to_dict(TEST_DSN).get("dbname") == TEST_DB, "test DSN must point at the isolated test db"
    result = bootstrap(TEST_DB)
    yield result
    bootstrap(TEST_DB)


@pytest.fixture(scope="module")
def data():
    return generate()


# Test-only SQL over the authorized views, written from SEMANTICS §1/§2 (not the engine's builder/verification).
_MONTH = """
SELECT (SELECT SUM(i.net_line_amount) FROM analytics_commerce.order_items i
          JOIN analytics_commerce.orders o ON o.order_id = i.order_id
         WHERE o.status = 'completed' AND o.order_date >= %(s)s AND o.order_date < %(e)s),
       COUNT(DISTINCT order_id), COUNT(DISTINCT customer_id),
       (SELECT SUM(i.quantity) FROM analytics_commerce.order_items i
          JOIN analytics_commerce.orders o ON o.order_id = i.order_id
         WHERE o.status = 'completed' AND o.order_date >= %(s)s AND o.order_date < %(e)s)
  FROM analytics_commerce.orders WHERE status = 'completed' AND order_date >= %(s)s AND order_date < %(e)s
"""
_BY_CATEGORY = """
SELECT p.category, SUM(i.net_line_amount), COUNT(DISTINCT o.order_id), COUNT(DISTINCT o.customer_id),
       SUM(i.quantity)
  FROM analytics_commerce.order_items i
  JOIN analytics_commerce.orders o ON o.order_id = i.order_id
  JOIN analytics_commerce.products p ON p.sku = i.sku
 WHERE o.status = 'completed' AND o.order_date >= %(s)s AND o.order_date < %(e)s
 GROUP BY p.category ORDER BY 2 DESC, 1
"""
_KEYS = ("revenue", "orders", "customers", "items_sold")


def db_month(y: int, m: int) -> dict:
    s, e = month_bounds(y, m)
    with _analyst() as conn:
        row = conn.execute(_MONTH, {"s": s, "e": e}).fetchone()
    return dict(zip(_KEYS, row))


def db_by_category(y: int, m: int) -> dict:
    s, e = month_bounds(y, m)
    with _analyst() as conn:
        rows = conn.execute(_BY_CATEGORY, {"s": s, "e": e}).fetchall()
    return {r[0]: dict(zip(_KEYS, r[1:])) for r in rows}


def py_by_category(data, y: int, m: int) -> dict:
    out = {c: oracle(data, y, m, category=c) for c in CATEGORIES}
    return {c: v for c, v in out.items() if v["orders"]}


# ---------- AC02 bootstrap, counts, fingerprint, invariants in DB ----------

def test_bootstrap_idempotent_and_pinned(loaded):
    again = bootstrap(TEST_DB)
    assert loaded == again == {**PINNED_COUNTS, "fingerprint": PINNED_FINGERPRINT}
    with _admin() as conn:
        assert fingerprint(read_commerce(conn)) == PINNED_FINGERPRINT


def test_invariants_hold_in_db(loaded):
    with _admin() as conn:
        q = lambda s: conn.execute(s).fetchone()[0]  # noqa: E731
        assert q("SELECT count(*) FROM commerce.orders o WHERE NOT EXISTS"
                 " (SELECT 1 FROM commerce.order_items i WHERE i.order_id = o.order_id)") == 0
        assert q("SELECT count(*) FROM commerce.orders o JOIN commerce.customers c USING (customer_id)"
                 " WHERE o.region <> c.region") == 0
        import psycopg

        for stmt, state in [
            ("UPDATE commerce.orders SET status = 'pending' WHERE order_id = 1", "23514"),
            ("UPDATE commerce.order_items SET quantity = 0 WHERE order_id = 1", "23514"),
            ("UPDATE commerce.order_items SET net_line_amount = -1 WHERE order_id = 1", "23514"),
            ("UPDATE commerce.orders SET region = 'RJ' WHERE order_id = 1 AND region <> 'RJ'", "23503"),
            ("UPDATE commerce.order_items SET sku = 'SKU-999' WHERE order_id = 1", "23503"),
            ("UPDATE commerce.customers SET tax_id = NULL WHERE customer_id = 1", "23502"),
        ]:
            with pytest.raises(psycopg.Error) as exc:
                conn.execute(stmt)
            assert exc.value.sqlstate == state, stmt


# ---------- DB aggregates == Python oracle (SEMANTICS §4(b) literals) ----------

@pytest.mark.parametrize("ym", sorted(PINNED_MONTHS), ids=lambda ym: f"{ym[0]}-{ym[1]:02d}")
def test_db_month_equals_oracle(loaded, data, ym):
    got = db_month(*ym)
    assert (got["revenue"], got["orders"], got["customers"]) == PINNED_MONTHS[ym]
    assert got == oracle(data, *ym)


def test_db_category_ranking_equals_oracle(loaded, data):
    db = db_by_category(2026, 11)
    assert [(c, v["revenue"]) for c, v in db.items()][:3] == PINNED_CATEGORY_TOP3_2026_11
    assert db == py_by_category(data, 2026, 11)
    assert [c for c, _ in category_ranking(data, 2026, 11)] == list(db)


# ---------- AC03 governance as the analyst (raw psycopg, never admin) ----------

def test_analyst_identity_and_flags(loaded):
    with _analyst() as conn:
        assert conn.execute("SELECT current_user").fetchone()[0] == ANALYST
        assert conn.execute(
            "SELECT rolsuper, rolbypassrls, rolinherit, rolcreatedb, rolcreaterole, rolreplication"
            " FROM pg_roles WHERE rolname = current_user"
        ).fetchone() == (False, False, False, False, False, False)
        assert conn.execute(
            "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member WHERE r.rolname = current_user"
        ).fetchone()[0] == 0
        assert conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"
        assert conn.execute("SHOW statement_timeout").fetchone()[0] == "5s"
        assert conn.execute(
            "SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE c.relkind IN ('r', 'v', 'm', 'p', 'f') AND n.nspname NOT IN ('pg_catalog', 'information_schema')"
            " AND has_table_privilege(c.oid, 'SELECT') ORDER BY 1"
        ).fetchall() == [(v,) for v in VIEWS]
        cols = conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_schema = 'analytics_commerce' AND table_name = 'customers' ORDER BY ordinal_position"
        ).fetchall()
        assert [c for c, in cols] == ["customer_id", "name", "segment", "region"]
        assert conn.execute(
            "SELECT bool_and(c.reloptions @> '{security_barrier=true}') FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'analytics_commerce'"
        ).fetchone()[0] is True


def test_views_expose_only_authorized_regions(loaded):
    with _analyst() as conn:
        assert {r for r, in conn.execute("SELECT DISTINCT region FROM analytics_commerce.orders")} == set(AUTHORIZED)
        assert {r for r, in conn.execute("SELECT DISTINCT region FROM analytics_commerce.customers")} == set(AUTHORIZED)
        assert conn.execute(
            "SELECT count(*) FROM analytics_commerce.order_items i"
            " WHERE NOT EXISTS (SELECT 1 FROM analytics_commerce.orders o WHERE o.order_id = i.order_id)"
        ).fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM analytics_commerce.products").fetchone()[0] == len(PRODUCTS)


FORBIDDEN = [
    "SELECT * FROM commerce.orders",
    "SELECT * FROM commerce.order_items",
    "SELECT * FROM commerce.products",
    "SELECT * FROM commerce.customers",
    "SELECT tax_id FROM commerce.customers",
    "INSERT INTO analytics_commerce.orders VALUES (999999, '2026-11-01', 1, 'SP', 'completed')",
    "UPDATE analytics_commerce.order_items SET quantity = 99",
    "DELETE FROM analytics_commerce.orders",
    "UPDATE analytics_commerce.products SET name = 'x'",
    "DELETE FROM analytics_commerce.customers",
    "UPDATE commerce.orders SET status = 'cancelled'",
    "DELETE FROM commerce.order_items",
    "TRUNCATE commerce.orders",
    "CREATE TABLE public.pwned (i int)",
    "CREATE TABLE analytics_commerce.pwned (i int)",
    "CREATE VIEW analytics_commerce.pwned AS SELECT 1",
    "CREATE SCHEMA pwned",
    "CREATE TEMP TABLE pwned (i int)",
    "DROP VIEW analytics_commerce.orders",
    "ALTER VIEW analytics_commerce.orders RENAME TO x",
    "DROP TABLE commerce.orders",
    "SET ROLE datalab_commerce_owner",
    "SELECT 1; DELETE FROM analytics_commerce.orders",
    "WITH d AS (DELETE FROM commerce.orders RETURNING *) SELECT count(*) FROM d",
    "SELECT lo_create(0)",
    "SELECT lo_from_bytea(0, decode('00', 'hex'))",
    "SELECT lo_import('/etc/hostname')",
]


@pytest.mark.parametrize("stmt", FORBIDDEN)
def test_privileges_deny_even_in_read_write_transaction(loaded, stmt):
    import psycopg

    with _analyst() as conn:
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.Error) as exc:
            conn.execute(stmt)
    assert exc.value.sqlstate in ("42501", "22023"), exc.value.sqlstate  # 22023: SET ROLE without membership
    with _admin() as conn:
        assert fingerprint(read_commerce(conn)) == PINNED_FINGERPRINT


def test_tax_id_absent_from_view(loaded):
    import psycopg

    with _analyst() as conn, pytest.raises(psycopg.Error) as exc:
        conn.execute("SELECT tax_id FROM analytics_commerce.customers")
    assert exc.value.sqlstate == "42703"


@pytest.mark.parametrize("dbname", ["datalab_analytics", "datalab_analytics_test", "postgres", "template1"])
def test_analyst_cannot_connect_to_other_databases(loaded, dbname):
    import psycopg
    from psycopg.conninfo import make_conninfo

    with _admin("postgres") as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [dbname]).fetchone():
            pytest.skip("database not bootstrapped")
        assert conn.execute("SELECT has_database_privilege(%s, %s, 'CONNECT')", [ANALYST, dbname]).fetchone()[0] is False
    with pytest.raises(psycopg.OperationalError) as exc:
        psycopg.connect(make_conninfo(TEST_DSN, dbname=dbname, connect_timeout="5")).close()
    assert "CONNECT privilege" in str(exc.value) or "permission denied" in str(exc.value)


@pytest.mark.parametrize("dbname", ["datalab_commerce", "datalab_commerce_test"])
def test_fixture_role_cannot_connect_to_commerce(loaded, dbname):
    import psycopg
    from psycopg.conninfo import make_conninfo

    with _admin("postgres") as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [dbname]).fetchone():
            pytest.skip("database not bootstrapped")
        roles = ["public"] + [r for r, in conn.execute("SELECT rolname FROM pg_roles WHERE rolname = 'datalab_analyst_sp'")]
        for role in roles:
            assert conn.execute(
                "SELECT has_database_privilege(%s, %s, 'CONNECT') OR has_database_privilege(%s, %s, 'TEMP')",
                [role, dbname, role, dbname],
            ).fetchone()[0] is False, role
    if FIXTURE_TEST_DSN:
        with pytest.raises(psycopg.OperationalError) as exc:
            psycopg.connect(make_conninfo(FIXTURE_TEST_DSN, dbname=dbname, connect_timeout="5")).close()
        assert "CONNECT privilege" in str(exc.value) or "permission denied" in str(exc.value)


# ---------- SEMANTICS §4(c) mutations on the test db, restored in finally ----------

def _first(data, pred):
    return next(x for x in data if pred(x))


def _in_scope_completed(o, y, m):
    return o[4] == "completed" and o[3] in AUTHORIZED and (o[1].year, o[1].month) == (y, m)


def _cancel_order(data):
    oid = _first(data["orders"], lambda o: _in_scope_completed(o, 2026, 11))[0]
    data["orders"] = [(*o[:4], "cancelled") if o[0] == oid else o for o in data["orders"]]
    return [("UPDATE commerce.orders SET status = 'cancelled' WHERE order_id = %s", [oid])]


def _add_line_other_category(data):
    cat = {sku: c for sku, (_, c) in PRODUCTS.items()}
    lines: dict[int, list] = {}
    for i in data["order_items"]:
        lines.setdefault(i[0], []).append(i)
    order = _first(data["orders"], lambda o: _in_scope_completed(o, 2026, 11) and len(lines[o[0]]) == 1)
    only = lines[order[0]][0]
    sku = _first(sorted(PRODUCTS), lambda s: cat[s] not in (cat[only[2]], "Café"))
    price = Decimal("49.90")
    row = (order[0], 2, sku, 1, price, price)
    data["order_items"] = [*data["order_items"], row]
    return [("INSERT INTO commerce.order_items VALUES (%s, %s, %s, %s, %s, %s)", list(row))]


def _move_customer_to_denied(data):
    cid = _first(data["orders"], lambda o: _in_scope_completed(o, 2026, 11))[2]
    data["customers"] = [(*c[:3], "RJ", c[4]) if c[0] == cid else c for c in data["customers"]]
    data["orders"] = [(*o[:3], "RJ", o[4]) if o[2] == cid else o for o in data["orders"]]
    return [("UPDATE commerce.customers SET region = 'RJ' WHERE customer_id = %s", [cid])]  # FK cascades to orders


def _shift_month_end_order(data):
    from datetime import date

    oid = _first(data["orders"], lambda o: o[1] == date(2026, 10, 31) and _in_scope_completed(o, 2026, 10))[0]
    data["orders"] = [(o[0], date(2026, 11, 1), *o[2:]) if o[0] == oid else o for o in data["orders"]]
    return [("UPDATE commerce.orders SET order_date = '2026-11-01' WHERE order_id = %s", [oid])]


def _quantity_plus_one(data):
    oid = _first(data["orders"], lambda o: _in_scope_completed(o, 2026, 11))[0]
    data["order_items"] = [
        (*i[:3], i[3] + 1, *i[4:]) if (i[0], i[1]) == (oid, 1) else i for i in data["order_items"]
    ]
    return [("UPDATE commerce.order_items SET quantity = quantity + 1 WHERE order_id = %s AND line_no = 1", [oid])]


MUTATIONS = {
    "cancel_completed_order": _cancel_order,
    "add_line_other_category": _add_line_other_category,
    "move_customer_to_denied_region": _move_customer_to_denied,
    "shift_month_end_to_next_month": _shift_month_end_order,
    "quantity_plus_one": _quantity_plus_one,
}


@pytest.mark.parametrize("name", list(MUTATIONS))
def test_mutation_changes_db_answer_like_the_oracle(loaded, data, name):
    mutated = copy.deepcopy(data)
    statements = MUTATIONS[name](mutated)
    try:
        with _admin() as conn, conn.transaction():
            for stmt, params in statements:
                assert conn.execute(stmt, params).rowcount == 1
        changed = False
        for ym in ((2026, 10), (2026, 11)):
            expected, before = oracle(mutated, *ym), oracle(data, *ym)
            assert db_month(*ym) == expected
            assert db_by_category(*ym) == py_by_category(mutated, *ym)
            changed |= expected != before or py_by_category(mutated, *ym) != py_by_category(data, *ym)
        assert changed, "mutation must be visible in the oracle"
    finally:
        restored = bootstrap(TEST_DB)
    assert restored["fingerprint"] == PINNED_FINGERPRINT
    assert db_month(2026, 11) == oracle(data, 2026, 11)
