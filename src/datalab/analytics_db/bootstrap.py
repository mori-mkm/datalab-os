"""Create/reset one analytics database as admin: `python -m datalab.analytics_db.bootstrap --database <name>`.

Reads DATALAB_ANALYTICS_ADMIN_DSN (points at db `postgres`) and DATALAB_ANALYTICS_RUNTIME_PASSWORD from the
environment or infra/analytics-db/.env. Never used by the API process. Prints counts, never DSNs.
"""

from __future__ import annotations

import argparse
import os
import re

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from datalab.config import ROOT, _load_dotenv

INFRA = ROOT / "infra" / "analytics-db"
_DB_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def load_admin_env() -> None:
    """Admin credentials live only in infra/analytics-db/.env (git-ignored); the env wins if already set."""
    _load_dotenv(INFRA / ".env")


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"{name} is not set (see infra/analytics-db/.env.example)")
    return value


def bootstrap(database: str) -> dict[str, int]:
    if not _DB_NAME.match(database):
        raise ValueError("invalid database name")
    load_admin_env()
    admin_dsn = _require("DATALAB_ANALYTICS_ADMIN_DSN")
    runtime_password = _require("DATALAB_ANALYTICS_RUNTIME_PASSWORD")
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [database]).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        # Runtime role may connect only to the analytics dbs (init.sql grants that); admin is superuser.
        for maintenance_db in ("postgres", "template1"):
            conn.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(maintenance_db)))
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", required=True, help="datalab_analytics (demo) or datalab_analytics_test")
    args = parser.parse_args()
    counts = bootstrap(args.database)
    print(f"{args.database}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))


if __name__ == "__main__":
    main()
