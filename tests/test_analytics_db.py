"""Gate A (ANALYTICS-001): real Postgres, runtime role, template-only executor.

DB tests need DATALAB_ANALYTICS_TEST_DSN (runtime role, test db) in the environment and the admin DSN from
infra/analytics-db/.env; otherwise they skip with a reason. Mutating checks run only against
datalab_analytics_test. Never print DSNs: they stay in module constants, never in test ids or messages.
"""

from __future__ import annotations

import os
from datetime import date

import pytest

from datalab.analytics_db import executor
from datalab.analytics_db.bootstrap import bootstrap, load_admin_env
from datalab.analytics_db.executor import AnalyticsDbError, discover, run_template

load_admin_env()
TEST_DSN = os.environ.get("DATALAB_ANALYTICS_TEST_DSN")  # captured at import, before any test loads root .env
ADMIN_DSN = os.environ.get("DATALAB_ANALYTICS_ADMIN_DSN")
TEST_DB = "datalab_analytics_test"

requires_db = pytest.mark.skipif(
    not (TEST_DSN and ADMIN_DSN),
    reason="analytics DB not configured: set DATALAB_ANALYTICS_TEST_DSN and DATALAB_ANALYTICS_ADMIN_DSN",
)

OCT, NOV, DEC, JAN = date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)


def _psycopg():
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    return psycopg, conninfo_to_dict, make_conninfo


def _admin_test_db():
    psycopg, _, make_conninfo = _psycopg()
    return psycopg.connect(make_conninfo(ADMIN_DSN, dbname=TEST_DB), autocommit=True)


def _runtime(**kw):
    psycopg, _, _ = _psycopg()
    return psycopg.connect(TEST_DSN, autocommit=True, **kw)


def _counts() -> dict[str, int]:
    with _admin_test_db() as conn:
        return {
            t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            for t in ("sales.orders", "sales.products", "crm.customers")
        }


def _snapshot() -> list[tuple]:
    with _admin_test_db() as conn:
        return conn.execute("SELECT * FROM sales.orders ORDER BY order_id").fetchall()


@pytest.fixture(scope="module")
def fixture_db():
    _, conninfo_to_dict, _ = _psycopg()
    assert conninfo_to_dict(TEST_DSN).get("dbname") == TEST_DB, "test DSN must point at the isolated test db"
    bootstrap(TEST_DB)
    yield
    bootstrap(TEST_DB)  # leave the fixture exactly as the oracle


# ---------- V04 executor validation: pure, no I/O, always runs ----------

BAD_PARAMS = [
    {"start": OCT},
    {"start": OCT, "end": NOV, "region": "RJ"},
    {"start": "2026-10-01", "end": NOV},
    {"start": OCT, "end": "2026-11-01'; DROP TABLE sales.orders; --"},
    {"start": OCT, "end": 20261101},
    {"start": NOV, "end": NOV},
    {"start": DEC, "end": NOV},
]


@pytest.mark.parametrize("params", BAD_PARAMS)
def test_v04_executor_rejects_bad_params_before_io(params):
    with pytest.raises(ValueError):
        run_template("postgresql://nobody@127.0.0.1:1/none", "monthly_revenue", params)


@pytest.mark.parametrize("template_id", ["unknown", "SELECT * FROM sales.orders", "monthly_revenue; DROP TABLE x"])
def test_v04_executor_rejects_unknown_template(template_id):
    with pytest.raises(ValueError):
        run_template("postgresql://nobody@127.0.0.1:1/none", template_id, {"start": OCT, "end": NOV})


def test_v04_datetime_is_not_a_date_param():
    from datetime import datetime

    with pytest.raises(ValueError):
        run_template("postgresql://nobody@127.0.0.1:1/none", "monthly_revenue", {"start": datetime(2026, 10, 1), "end": NOV})


def test_executor_contract_surface():
    assert set(executor.TEMPLATES) == {"monthly_revenue", "revenue_by_product"}
    assert executor.PROFILE["role"] == "datalab_analyst_sp"
    err = AnalyticsDbError("timeout", "statement timed out")
    assert err.code == "timeout" and str(err) == "timeout: statement timed out"


# ---------- V01 bootstrap ----------

@pytest.mark.analytics_db
@requires_db
@pytest.mark.usefixtures("fixture_db")
def test_v01_bootstrap_is_idempotent():
    first = bootstrap(TEST_DB)
    second = bootstrap(TEST_DB)
    assert first == second == {"orders": 8, "products": 2, "customers": 3}
    with _admin_test_db() as conn:
        ids = [r[0] for r in conn.execute("SELECT order_id FROM sales.orders ORDER BY order_id")]
        assert ids == [f"O0{i}" for i in range(1, 9)]
        assert conn.execute("SELECT count(DISTINCT product_code) FROM sales.products").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM crm.customers WHERE tax_id <> 'SENSITIVE_FIXTURE_ONLY'").fetchone()[0] == 0


# ---------- V02 runtime identity and positive reads ----------

@pytest.mark.analytics_db
@requires_db
@pytest.mark.usefixtures("fixture_db")
class TestRuntimeRole:
    def test_v02_identity_and_session_defaults(self):
        with _runtime() as conn:
            user, = conn.execute("SELECT current_user").fetchone()
            assert user == "datalab_analyst_sp"
            sup, bypass, inherit, createdb, createrole = conn.execute(
                "SELECT rolsuper, rolbypassrls, rolinherit, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = current_user"
            ).fetchone()
            assert (sup, bypass, inherit, createdb, createrole) == (False, False, False, False, False)
            assert conn.execute(
                "SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member WHERE r.rolname = current_user"
            ).fetchone()[0] == 0
            assert conn.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"
            assert conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"
            assert conn.execute("SHOW statement_timeout").fetchone()[0] == "5s"
            assert conn.execute(
                "SELECT n.nspname, c.relname, has_table_privilege(c.oid, 'SELECT') FROM pg_class c"
                " JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname IN ('sales', 'crm') AND c.relkind = 'r'"
                " ORDER BY 1, 2"
            ).fetchall() == [("crm", "customers", False), ("sales", "orders", False), ("sales", "products", False)]

    def test_v02_discover_lists_only_authorized_views(self):
        resources = discover(TEST_DSN)
        names = [r["name"] for r in resources]
        assert names == ["analytics_sp.customers_sp", "analytics_sp.orders_sp", "analytics_sp.products"]
        cols = {r["name"]: [c["name"] for c in r["columns"]] for r in resources}
        assert cols["analytics_sp.orders_sp"] == ["order_id", "order_date", "region", "product_id", "status", "net_amount"]
        assert cols["analytics_sp.customers_sp"] == ["customer_id", "name", "region"]
        assert all("type" in c for r in resources for c in r["columns"])
        assert "tax_id" not in str(resources)

    @pytest.mark.parametrize(
        ("start", "end", "revenue", "orders"),
        [(OCT, NOV, "300.00", 2), (NOV, DEC, "210.00", 2), (DEC, JAN, "50.00", 1)],
        ids=["oct", "nov", "dec"],
    )
    def test_v02_oracle_monthly_revenue(self, start, end, revenue, orders):
        rec = run_template(TEST_DSN, "monthly_revenue", {"start": start, "end": end})
        assert rec["rows"] == [{"revenue": revenue, "orders": orders}]
        assert rec["current_user"] == "datalab_analyst_sp"
        assert rec["truncated"] is False and rec["row_count"] == 1
        assert rec["params"] == {"start": start.isoformat(), "end": end.isoformat()}
        assert rec["sources"] == ["analytics_sp.orders_sp"]
        assert rec["sql"] == executor.TEMPLATES["monthly_revenue"]

    def test_v02_oracle_ranking_november(self):
        rec = run_template(TEST_DSN, "revenue_by_product", {"start": NOV, "end": DEC})
        assert rec["rows"] == [
            {"product_code": "B", "revenue": "150.00", "orders": 1},
            {"product_code": "A", "revenue": "60.00", "orders": 1},
        ]
        assert rec["sources"] == ["analytics_sp.orders_sp", "analytics_sp.products"]

    def test_empty_month_returns_null_revenue(self):
        rec = run_template(TEST_DSN, "monthly_revenue", {"start": date(2026, 9, 1), "end": OCT})
        assert rec["rows"] == [{"revenue": None, "orders": 0}]

    # ---------- V03 denials as the runtime role (never admin) ----------

    FORBIDDEN = [
        "SELECT * FROM sales.orders",
        "SELECT * FROM sales.products",
        "SELECT * FROM crm.customers",
        "SELECT tax_id FROM crm.customers",
        "INSERT INTO analytics_sp.orders_sp VALUES ('X1', '2026-11-01', 'SP', 1, 'completed', 1.00)",
        "UPDATE analytics_sp.orders_sp SET net_amount = 0",
        "DELETE FROM analytics_sp.orders_sp",
        "INSERT INTO analytics_sp.products VALUES (9, 'Z', 'z')",
        "UPDATE analytics_sp.customers_sp SET name = 'x'",
        "DELETE FROM analytics_sp.customers_sp",
        "INSERT INTO sales.orders VALUES ('X1', '2026-11-01', 'SP', 1, 1, 'completed', 1.00)",
        "UPDATE sales.orders SET net_amount = 0",
        "DELETE FROM sales.orders",
        "CREATE TABLE public.pwned (i int)",
        "CREATE TABLE analytics_sp.pwned (i int)",
        "CREATE VIEW analytics_sp.pwned AS SELECT 1",
        "CREATE SCHEMA pwned",
        "DROP VIEW analytics_sp.orders_sp",
        "ALTER VIEW analytics_sp.orders_sp RENAME TO x",
        "ALTER VIEW analytics_sp.products OWNER TO datalab_analyst_sp",
        "DROP TABLE sales.orders",
        "CREATE TEMP TABLE pwned (i int)",
        "SET ROLE datalab_analytics_owner",
        # multi-statement and writing CTEs sent directly (no executor/validator in the way)
        "SELECT 1; DELETE FROM analytics_sp.orders_sp",
        "SELECT 1; UPDATE sales.orders SET net_amount = 0",
        "WITH d AS (DELETE FROM analytics_sp.orders_sp RETURNING *) SELECT count(*) FROM d",
        "WITH d AS (UPDATE sales.orders SET net_amount = 0 RETURNING *) SELECT count(*) FROM d",
        # large objects bypass table privileges: every create/write/open/delete entry point is revoked
        "SELECT lo_create(0)",
        "SELECT lo_creat(-1)",
        "SELECT lo_from_bytea(0, decode('00', 'hex'))",
        "SELECT lo_put(1, 0, decode('00', 'hex'))",
        "SELECT lo_open(1, 131072)",
        "SELECT lowrite(0, decode('00', 'hex'))",
        "SELECT lo_truncate(0, 0)",
        "SELECT lo_unlink(1)",
        "SELECT lo_import('/etc/hostname')",
    ]

    @pytest.mark.parametrize("stmt", FORBIDDEN)
    def test_v03_privileges_deny_even_in_read_write_transaction(self, stmt):
        """Read-only is only a session default the role can turn off; privileges must deny on their own."""
        psycopg, _, _ = _psycopg()
        before = _snapshot()
        with _runtime() as conn:
            conn.execute("SET default_transaction_read_only = off")
            assert conn.execute("SHOW transaction_read_only").fetchone()[0] == "off"
            with pytest.raises(psycopg.Error) as exc:
                conn.execute(stmt)
        assert exc.value.sqlstate in ("42501", "22023"), exc.value.sqlstate  # 22023: SET ROLE w/o membership
        if not stmt.startswith("SET ROLE"):
            assert exc.value.sqlstate == "42501"
        assert _snapshot() == before
        assert _counts() == {"sales.orders": 8, "sales.products": 2, "crm.customers": 3}

    @pytest.mark.parametrize("stmt", ["DELETE FROM analytics_sp.orders_sp", "SELECT 1; DELETE FROM analytics_sp.orders_sp"])
    def test_v03_default_session_is_also_read_only(self, stmt):
        psycopg, _, _ = _psycopg()
        with _runtime() as conn, pytest.raises(psycopg.Error) as exc:
            conn.execute(stmt)
        assert exc.value.sqlstate in ("25006", "42501")

    def test_v03_view_filter_rj_returns_nothing(self):
        with _runtime() as conn:
            assert conn.execute("SELECT count(*) FROM analytics_sp.orders_sp WHERE region = 'RJ'").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM analytics_sp.customers_sp WHERE region <> 'SP'").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM analytics_sp.orders_sp").fetchone()[0] == 6

    def test_v03_public_has_no_database_privileges(self):
        with _runtime() as conn:
            assert conn.execute(
                "SELECT has_database_privilege('public', current_database(), 'CONNECT'),"
                " has_database_privilege('public', current_database(), 'TEMP'),"
                " has_schema_privilege('public', 'public', 'CREATE'),"
                " has_schema_privilege(current_user, 'public', 'CREATE')"
            ).fetchone() == (False, False, False, False)

    @pytest.mark.parametrize("dbname", ["postgres", "template1"])
    def test_v03_runtime_role_cannot_connect_to_maintenance_databases(self, dbname):
        psycopg, _, make_conninfo = _psycopg()
        with pytest.raises(psycopg.OperationalError) as exc:
            psycopg.connect(make_conninfo(TEST_DSN, dbname=dbname, connect_timeout="5")).close()
        assert "CONNECT privilege" in str(exc.value) or "permission denied" in str(exc.value)

    def test_v03_executor_forces_read_only_and_timeout_even_without_role_defaults(self):
        """A role can ALTER its own defaults (no Postgres mechanism stops that); the executor must not rely on them."""
        try:
            with _admin_test_db() as conn:
                conn.execute("ALTER ROLE datalab_analyst_sp RESET default_transaction_read_only")
                conn.execute("ALTER ROLE datalab_analyst_sp RESET statement_timeout")
            with _runtime() as conn:
                assert conn.execute("SHOW transaction_read_only").fetchone()[0] == "off"  # defaults really gone
            rec = executor._execute(
                TEST_DSN, "SELECT current_setting('transaction_read_only') AS ro, current_setting('statement_timeout') AS t",
                {}, limit=1, timeout_ms=1234,
            )
            assert rec["rows"] == [{"ro": "on", "t": "1234ms"}]
            with pytest.raises(AnalyticsDbError) as exc:
                executor._execute(TEST_DSN, "CREATE TEMP TABLE pwned (i int)", {}, limit=1, timeout_ms=1000)
            assert exc.value.code == "query_failed"
        finally:
            bootstrap(TEST_DB)  # init.sql restores the role defaults
        with _runtime() as conn:
            assert conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"

    # ---------- V04 database keeps defending without the validator ----------

    def test_v04_bound_param_sql_text_is_data_not_code(self):
        """Even if SQL text reaches a bound date param, Postgres treats it as data (and rejects the cast)."""
        psycopg, _, _ = _psycopg()
        before = _snapshot()
        with _runtime() as conn, pytest.raises(psycopg.Error) as exc:
            conn.execute(executor.TEMPLATES["monthly_revenue"], {"start": "2026-10-01'; DELETE FROM sales.orders; --", "end": "2026-11-01"})
        assert exc.value.sqlstate == "22007"
        assert _snapshot() == before

    # ---------- V07 failure modes ----------

    def test_v07_unavailable_database_is_sanitized(self):
        _, conninfo_to_dict, make_conninfo = _psycopg()
        dead = make_conninfo(TEST_DSN, port="1", connect_timeout="2")
        with pytest.raises(AnalyticsDbError) as exc:
            run_template(dead, "monthly_revenue", {"start": OCT, "end": NOV})
        assert exc.value.code == "unavailable"
        _assert_sanitized(str(exc.value), conninfo_to_dict(TEST_DSN))
        assert exc.value.__cause__ is None and exc.value.__suppress_context__
        with pytest.raises(AnalyticsDbError) as exc2:
            discover(dead)
        assert exc2.value.code == "unavailable"

    def test_v07_timeout_maps_to_code_timeout(self):
        _, conninfo_to_dict, _ = _psycopg()
        with pytest.raises(AnalyticsDbError) as exc:
            executor._execute(TEST_DSN, "SELECT pg_sleep(2)", {}, limit=1, timeout_ms=100)
        assert exc.value.code == "timeout"
        _assert_sanitized(str(exc.value), conninfo_to_dict(TEST_DSN))

    def test_v07_limit_truncates(self):
        rec = run_template(TEST_DSN, "revenue_by_product", {"start": NOV, "end": DEC}, limit=1)
        assert rec["row_count"] == 1 and rec["truncated"] is True
        assert rec["rows"] == [{"product_code": "B", "revenue": "150.00", "orders": 1}]

    def test_v07_admin_dsn_fails_closed_as_unsafe_role(self):
        _, conninfo_to_dict, make_conninfo = _psycopg()
        admin = make_conninfo(ADMIN_DSN, dbname=TEST_DB)
        with pytest.raises(AnalyticsDbError) as exc:
            run_template(admin, "monthly_revenue", {"start": OCT, "end": NOV})
        assert exc.value.code == "unsafe_role"
        _assert_sanitized(str(exc.value), conninfo_to_dict(ADMIN_DSN))
        with pytest.raises(AnalyticsDbError) as exc2:
            discover(admin)
        assert exc2.value.code == "unsafe_role"

    def test_v07_query_failure_is_wrapped_without_server_text(self):
        with pytest.raises(AnalyticsDbError) as exc:
            executor._execute(TEST_DSN, "SELECT * FROM sales.orders", {}, limit=1, timeout_ms=1000)
        assert exc.value.code == "query_failed"
        assert "permission" not in str(exc.value) and "sales" not in str(exc.value)

    # ---------- mutation: answers come from the database, not hardcoded ----------

    def test_controlled_mutation_changes_answer(self):
        try:
            with _admin_test_db() as conn:
                conn.execute("UPDATE sales.orders SET net_amount = net_amount + 10 WHERE order_id = 'O04'")
            rec = run_template(TEST_DSN, "monthly_revenue", {"start": NOV, "end": DEC})
            assert rec["rows"] == [{"revenue": "220.00", "orders": 2}]
        finally:
            bootstrap(TEST_DB)
        rec = run_template(TEST_DSN, "monthly_revenue", {"start": NOV, "end": DEC})
        assert rec["rows"] == [{"revenue": "210.00", "orders": 2}]


def _assert_sanitized(text: str, parts: dict) -> None:
    for key in ("password", "host", "user"):
        if parts.get(key):
            assert parts[key] not in text, f"error message leaks the DSN {key}"
    assert "55432" not in text and "postgresql://" not in text
