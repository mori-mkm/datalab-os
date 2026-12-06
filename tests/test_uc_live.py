"""ANALYTICS-004 against the live local Unity Catalog (C8 + Gate B B04/B06/B07/B08/B09).

Skips unless DATALAB_UC_TOKEN (runtime principal) and DATALAB_UC_ENDPOINT are set in the environment. The no-access
principal's token is read from infra/unity-catalog/.env here, in the test only. Tokens are never printed: they stay
in module constants, never in test ids or messages. The oracle is test_commerce_data's plain-Python oracle over the
generator rows restricted to the AUTHORIZED regions (the snapshot is an export of those rows).
"""

from __future__ import annotations

import os
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr
from test_commerce_data import PINNED_MONTHS, oracle, ranking

from datalab.analytics_db import uc_engine, verification
from datalab.analytics_db.commerce_data import generate
from datalab.analytics_db.executor import AnalyticsDbError
from datalab.analytics_db.intent import parse
from datalab.analytics_db.query_builder import build
from datalab.analytics_db.uc_engine import API, RESTRICTED, UC_PROFILE, catalog, delta_files, run_all
from datalab.config import ROOT

ENDPOINT = os.environ.get("DATALAB_UC_ENDPOINT")
TOKEN = os.environ.get("DATALAB_UC_TOKEN")
SNAPSHOT = Path(os.environ.get("DATALAB_UC_SNAPSHOT_ROOT") or ROOT / "workspace" / "uc" / "delta")

pytestmark = [pytest.mark.uc_live,
              pytest.mark.skipif(not (TOKEN and ENDPOINT),
                                 reason="live UC not configured: set DATALAB_UC_ENDPOINT and DATALAB_UC_TOKEN")]


def _noaccess_token() -> str | None:
    path = ROOT / "infra" / "unity-catalog" / ".env"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "DATALAB_UC_NOACCESS_TOKEN" and value.strip():
            return value.strip()
    return None


def _settings(token: str | None = TOKEN):
    return SimpleNamespace(uc_endpoint=ENDPOINT, uc_token=SecretStr(token) if token else None,
                           uc_snapshot_root=SNAPSHOT)


def _runtime() -> httpx.Client:
    return httpx.Client(base_url=ENDPOINT, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=10)


@pytest.fixture(scope="module")
def data():
    return generate()


def _run(question: str, verify: bool = False) -> dict:
    intent = parse(question)
    assert intent["outcome"] == "supported"
    queries = verification.queries(intent) if verify else build(intent)
    return run_all(_settings(), UC_PROFILE, queries)


def _q(v) -> Decimal:
    return Decimal(v).quantize(Decimal("0.01"), ROUND_HALF_UP)


# ---------- B04 / B06: allowed path equals the oracle ----------

def test_revenue_total_equals_oracle(data):
    out = _run("Qual foi a receita de novembro de 2026?")
    assert out["current_user"] == UC_PROFILE["role"]
    (q,) = out["queries"]
    expected = oracle(data, 2026, 11)
    assert Decimal(q["rows"][0]["revenue"]) == expected["revenue"] == PINNED_MONTHS[(2026, 11)][0]
    assert q["engine"] == "duckdb+delta" and q["uc_tables"] == ["datalab.sales.order_items", "datalab.sales.orders"]
    assert all(d["get_table"] == 200 and d["credentials"] == "READ 200" and d["location_ok"] for d in q["decision"])
    assert q["snapshot"]["exported_at"] and all(q["snapshot"]["sha256"].values())
    (v,) = _run("Qual foi a receita de novembro de 2026?", verify=True)["queries"]
    row = v["rows"][0]
    assert Decimal(row["revenue"]) == expected["revenue"]
    assert (row["orders"], row["customers"], row["items_sold"]) == \
        (expected["orders"], expected["customers"], expected["items_sold"])
    assert Decimal(row["avg_ticket"]) == _q(expected["revenue"] / expected["orders"])  # numeric ROUND, not double


def test_revenue_by_product_equals_oracle(data):
    names = {sku: name for sku, name, _ in data["products"]}
    expected = ranking(data, 2026, 11, lambda i: names[i[2]])
    answer, total = _run("Receita por produto em novembro de 2026")["queries"]
    got = [(r["key"], Decimal(r["revenue"])) for r in answer["rows"]]
    assert got == expected[:len(got)] and len(got) == 11  # limit 10 + truncation probe
    assert Decimal(total["rows"][0]["revenue"]) == oracle(data, 2026, 11)["revenue"]
    full = _run("Receita por produto em novembro de 2026", verify=True)["queries"][0]
    assert {r["key"]: Decimal(r["revenue"]) for r in full["rows"]} == dict(expected)


def test_compare_equals_oracle(data):
    (q,) = _run("Compare a receita de outubro e novembro de 2026")["queries"]
    got = {r["key"]: Decimal(r["revenue"]) for r in q["rows"]}
    assert got == {"earlier": oracle(data, 2026, 10)["revenue"], "later": oracle(data, 2026, 11)["revenue"]}


def test_service_run_is_approved_and_equals_oracle(data, tmp_path):
    """One real uc_commerce run through the graph: APPROVED, UC provenance in the artifacts, no token on disk."""
    import json

    from datalab.config import Settings
    from datalab.services.run_service import RunService

    settings = Settings(workspace_dir=tmp_path, llm_mode="off", handoff_delay=0, demo_delay=0, uc_endpoint=ENDPOINT,
                        uc_token=SecretStr(TOKEN), uc_snapshot_root=SNAPSHOT)
    info = RunService(settings).run_sync("analytics", question="Qual foi a receita de novembro de 2026?",
                                         source="uc_commerce")
    run_dir = tmp_path / info.run_id
    load = lambda name: json.loads((run_dir / name).read_text("utf-8"))  # noqa: E731
    review, query = load("analytics_review.json"), load("analytics_query.json")
    assert review["verdict"] == "APPROVED", [c["id"] for c in review["checks"] if not c["passed"]]
    assert query["source"] == "uc_commerce" and query["current_user"] == UC_PROFILE["role"]
    (q,) = query["queries"]
    assert Decimal(q["rows"][0]["revenue"]) == oracle(data, 2026, 11)["revenue"]
    assert q["engine"] == "duckdb+delta" and q["uc_tables"] and q["decision"] and q["snapshot"]["exported_at"]
    assert load("analytics_verification.json")["current_user"] == UC_PROFILE["role"]
    assert all(TOKEN not in f.read_text("utf-8", errors="ignore") for f in run_dir.rglob("*") if f.is_file())


def test_catalog_governance_live():
    out = catalog(_settings())
    assert out["available"] and out["observed"] == {"current_user": UC_PROFILE["role"]}
    assert [r["name"] for r in out["resources"]] == UC_PROFILE["resources"]
    status = {g["id"]: g["status"] for g in out["governance"]}
    assert status == {"uc_configured": "configured", "uc_authorization": "verified", "uc_principal": "verified",
                      "uc_grants": "verified", "uc_restricted_denied": "verified", "uc_write_denied": "verified",
                      "storage_enforcement": "not_enforced", "row_filters_masks": "unavailable",
                      "admin_credential_isolation": "not_enforced", "snapshot": "configured",
                      "unity_gateway": "unavailable"}
    assert TOKEN not in repr(out)


# ---------- B07 / B08: denials as the runtime and as a principal without grants ----------

def test_restricted_table_denied():
    with _runtime() as c:
        assert c.get(f"{API}/tables/{RESTRICTED}").status_code == 403
    with pytest.raises(ValueError):  # and the engine has no mapping that could reach it
        run_all(_settings(), UC_PROFILE, [{"purpose": "answer", "params": {},
                                           "sql": "SELECT count(*) FROM analytics_commerce.orders_all_regions"}])


def test_read_write_credentials_denied():
    with _runtime() as c:
        table_id = c.get(f"{API}/tables/datalab.sales.orders").json()["table_id"]
        r = c.post(f"{API}/temporary-table-credentials", json={"table_id": table_id, "operation": "READ_WRITE"})
    assert r.status_code == 403


def test_noaccess_principal_denied():
    token = _noaccess_token()
    if not token:
        pytest.skip("no-access token not provisioned in infra/unity-catalog/.env")
    queries = build(parse("Qual foi a receita de novembro de 2026?"))
    with pytest.raises(AnalyticsDbError) as exc:  # the product refuses another principal before reading anything
        run_all(_settings(token), UC_PROFILE, queries)
    assert exc.value.code == "unsafe_role" and token not in str(exc.value)
    # and UC itself denies that principal: table metadata and READ credentials are refused at the catalog API
    with httpx.Client(base_url=ENDPOINT, headers={"Authorization": f"Bearer {token}"}, timeout=10) as c:
        assert c.get(f"{API}/tables/datalab.sales.orders").status_code == 403


def test_runtime_cannot_create_table_via_uc_api():
    with _runtime() as c:
        r = c.post(f"{API}/tables", json={
            "name": "pwned", "catalog_name": "datalab", "schema_name": "sales", "table_type": "EXTERNAL",
            "data_source_format": "DELTA", "columns": [], "storage_location": (SNAPSHOT / "pwned").as_uri()})
        if r.status_code < 300:  # must not happen; undo before failing
            c.delete(f"{API}/tables/datalab.sales.pwned")
    assert r.status_code == 403


# ---------- B09: known limitation, asserted so it cannot silently change ----------

def test_known_limitation_direct_delta_read_bypasses_uc():
    """file:// storage: UC enforces at the catalog API only. Any local process (here DuckDB, no UC call, no token)
    reads the restricted table's Delta files directly. Reported as governance `storage_enforcement`=not_enforced."""
    import duckdb

    files = delta_files(SNAPSHOT / "restricted" / RESTRICTED.rsplit(".", 1)[1])  # no UC call, no token
    assert duckdb.connect(":memory:").execute("SELECT count(*) FROM read_parquet(?)", [files]).fetchone()[0] == 15547
    gov = {g["id"]: g for g in catalog(_settings())["governance"]}
    assert gov["storage_enforcement"]["status"] == "not_enforced"
    assert uc_engine.RESTRICTED not in uc_engine.TABLES.values()
