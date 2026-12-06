"""Create/reset one analytics database as admin: `python -m datalab.analytics_db.bootstrap --database <name>`.

Reads DATALAB_ANALYTICS_ADMIN_DSN (points at db `postgres`) and the runtime password of the database kind
(DATALAB_ANALYTICS_RUNTIME_PASSWORD for the fixture, DATALAB_COMMERCE_RUNTIME_PASSWORD for commerce) from the
environment or infra/analytics-db/.env. Never used by the API process. Prints counts (and the commerce
fingerprint), never DSNs.
"""

from __future__ import annotations

import argparse
import os

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from datalab.analytics_db import commerce_data
from datalab.config import ROOT, _load_dotenv

INFRA = ROOT / "infra" / "analytics-db"
DATABASES = {  # allowlist: database name -> kind
    "datalab_analytics": "fixture",
    "datalab_analytics_test": "fixture",
    "datalab_commerce": "commerce",
    "datalab_commerce_test": "commerce",
}


def load_admin_env() -> None:
    """Admin credentials live only in infra/analytics-db/.env (git-ignored); the env wins if already set."""
    _load_dotenv(INFRA / ".env")


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is not set (see infra/analytics-db/.env.example)")
    return value


def bootstrap(database: str) -> dict:
    kind = DATABASES.get(database)
    if kind is None:
        raise ValueError("invalid database name")
    load_admin_env()
    admin_dsn = _require("DATALAB_ANALYTICS_ADMIN_DSN")
    password_env = "DATALAB_ANALYTICS_RUNTIME_PASSWORD" if kind == "fixture" else "DATALAB_COMMERCE_RUNTIME_PASSWORD"
    runtime_password = _require(password_env)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [database]).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        # Runtime role may connect only to the analytics dbs (init.sql grants that); admin is superuser.
        for maintenance_db in ("postgres", "template1"):
            conn.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(maintenance_db)))
    if kind == "commerce":
        return _bootstrap_commerce(make_conninfo(admin_dsn, dbname=database), runtime_password)
    with psycopg.connect(make_conninfo(admin_dsn, dbname=database), autocommit=True) as conn:
        with conn.transaction():
            conn.execute((INFRA / "init.sql").read_text(encoding="utf-8"))
            conn.execute(
                sql.SQL("ALTER ROLE datalab_analyst_sp PASSWORD {}").format(sql.Literal(runtime_password))
            )
        return {
            name: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for name, table in [("orders", "sales.orders"), ("products", "sales.products"), ("customers", "crm.customers")]
        }


def _bootstrap_commerce(dsn: str, runtime_password: str) -> dict:
    """DDL + truncate/COPY generator rows + analyst password in one transaction; returns DB counts + DB fingerprint."""
    data = commerce_data.generate()
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.transaction():
            conn.execute((INFRA / "commerce.sql").read_text(encoding="utf-8"))
            conn.execute("TRUNCATE commerce.order_items, commerce.orders, commerce.customers, commerce.products")
            for table, cols in commerce_data.COLUMNS.items():  # parents first (FK order)
                stmt = sql.SQL("COPY {} ({}) FROM STDIN").format(
                    sql.Identifier("commerce", table), sql.SQL(", ").join(map(sql.Identifier, cols))
                )
                with conn.cursor().copy(stmt) as copy:
                    for row in data[table]:
                        copy.write_row(row)
            conn.execute(
                sql.SQL("ALTER ROLE datalab_commerce_analyst PASSWORD {}").format(sql.Literal(runtime_password))
            )
        db = read_commerce(conn)
    return {**{t: len(rows) for t, rows in db.items()}, "fingerprint": commerce_data.fingerprint(db)}


def read_commerce(conn) -> dict[str, list[tuple]]:
    """Base-table rows as the generator shapes them (admin connection), for fingerprinting what is really stored."""
    return {
        table: conn.execute(
            sql.SQL("SELECT {} FROM {} ORDER BY 1, 2").format(
                sql.SQL(", ").join(map(sql.Identifier, cols)), sql.Identifier("commerce", table)
            )
        ).fetchall()
        for table, cols in commerce_data.COLUMNS.items()
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", required=True, help=", ".join(DATABASES))
    args = parser.parse_args()
    counts = bootstrap(args.database)
    print(f"{args.database}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
