"""ANALYTICS-005 against the live `datalab-uc` stack (G01-G06, G08-G10, R02, catalog governance).

Skips unless DATALAB_UC_RUNTIME_URL is set and infra/unity-catalog/.env provides DATALAB_UC_TEST_RUNTIME_TOKEN. Tokens
are read from that file here, in the test only, never printed, never in test ids or assertion messages. The DataLab
host side under test holds no token: tokens are used only to probe UC directly as a principal would.
Container-identity tests run code INSIDE `datalab-uc-uc-runtime-1` (its real effective identity) via `docker exec`;
that code prints only booleans, ids, statuses and lengths, never a credential.
The oracle is test_commerce_data's plain-Python oracle over the generator rows in the AUTHORIZED regions.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr
from test_commerce_data import PINNED_MONTHS, oracle, ranking

from datalab.analytics_db import uc_engine
from datalab.analytics_db.commerce_data import generate
from datalab.analytics_db.intent import parse
from datalab.analytics_db.uc_engine import API, RESTRICTED, UC_PROFILE, catalog, queries_for, run_all
from datalab.config import ROOT


def _infra_env() -> dict[str, str]:
    path = ROOT / "infra" / "unity-catalog" / ".env"
    if not path.is_file():
        return {}
    pairs = (line.partition("=") for line in path.read_text(encoding="utf-8").splitlines())
    return {k.strip(): v.strip() for k, _, v in pairs if k.strip() and v.strip()}


_ENV = _infra_env()
RUNTIME_URL = os.environ.get("DATALAB_UC_RUNTIME_URL")


def _root_env(key: str) -> str | None:
    path = ROOT / ".env"
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    return os.environ.get(key) or next((ln.split("=", 1)[1].strip() for ln in lines if ln.startswith(f"{key}=")), None)


# ANALYTICS-006 C7: the API's service credential for uc-runtime /v1/* (value never printed)
RUNTIME_SECRET = SecretStr(_root_env("DATALAB_UC_RUNTIME_TOKEN") or "")
UC_URL = _ENV.get("DATALAB_UC_ENDPOINT")
TOKEN = _ENV.get("DATALAB_UC_TEST_RUNTIME_TOKEN")
NOACCESS = _ENV.get("DATALAB_UC_NOACCESS_TOKEN")
CONTAINER = "datalab-uc-uc-runtime-1"
JWT = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
NOV = "Qual foi a receita de novembro de 2026?"

pytestmark = [pytest.mark.uc_live,
              pytest.mark.skipif(not (RUNTIME_URL and TOKEN and UC_URL),
                                 reason="live UC not configured: DATALAB_UC_RUNTIME_URL + infra/unity-catalog/.env")]


@pytest.fixture(scope="module")
def data():
    return generate()


def _run(question: str, kind: str = "answer") -> dict:
    intent = parse(question, source="uc_commerce")
    assert intent["outcome"] == "supported"
    return run_all(SimpleNamespace(uc_runtime_url=RUNTIME_URL, uc_runtime_token=RUNTIME_SECRET), UC_PROFILE, queries_for(intent, kind),
                   intent=intent, kind=kind)


def _uc(token: str | None = TOKEN) -> httpx.Client:
    return httpx.Client(base_url=UC_URL, headers={"Authorization": f"Bearer {token}"} if token else {}, timeout=10)


def _q(v) -> Decimal:
    return Decimal(v).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _no_secret(text: str) -> bool:
    return not JWT.search(text) and all(t not in text for t in (TOKEN, NOACCESS) if t)


# ---------- R02 / E01: native engine through the runtime equals the oracle ----------

def test_revenue_total_equals_oracle(data):
    out = _run(NOV)
    assert out["current_user"] == UC_PROFILE["role"]
    (q,) = out["queries"]
    expected = oracle(data, 2026, 11)
    assert Decimal(q["rows"][0]["revenue"]) == expected["revenue"] == PINNED_MONTHS[(2026, 11)][0]
    assert q["engine"] == "duckdb+unity_catalog" and q["executed_sql"] == uc_engine.to_duckdb(q["sql"])
    assert q["uc_tables"] == ["datalab.sales.order_items", "datalab.sales.orders"]
    assert all(d["get_table"] == 200 and d["credentials"] == "READ 200" and d["location_ok"] for d in q["decision"])
    assert q["snapshot"]["exported_at"] and all(q["snapshot"]["sha256"].values())
    (v,) = _run(NOV, "verify")["queries"]
    row = v["rows"][0]
    assert Decimal(row["revenue"]) == expected["revenue"]
    assert (row["orders"], row["customers"], row["items_sold"]) == \
        (expected["orders"], expected["customers"], expected["items_sold"])
    assert Decimal(row["avg_ticket"]) == _q(expected["revenue"] / expected["orders"])  # numeric ROUND, not double
    assert _no_secret(json.dumps(out))


def test_revenue_by_product_equals_oracle(data):
    names = {sku: name for sku, name, _ in data["products"]}
    expected = ranking(data, 2026, 11, lambda i: names[i[2]])
    answer, total = _run("Receita por produto em novembro de 2026")["queries"]
    got = [(r["key"], Decimal(r["revenue"])) for r in answer["rows"]]
    assert got == expected[:len(got)] and len(got) == 10 and answer["truncated"]  # limit 10, probe dropped
    assert Decimal(total["rows"][0]["revenue"]) == oracle(data, 2026, 11)["revenue"]
    full = _run("Receita por produto em novembro de 2026", "verify")["queries"][0]
    assert {r["key"]: Decimal(r["revenue"]) for r in full["rows"]} == dict(expected)


def test_compare_equals_oracle(data):
    (q,) = _run("Compare a receita de outubro e novembro de 2026")["queries"]
    got = {r["key"]: Decimal(r["revenue"]) for r in q["rows"]}
    assert got == {"earlier": oracle(data, 2026, 10)["revenue"], "later": oracle(data, 2026, 11)["revenue"]}


def test_timeseries_equals_oracle(data):
    (q, *_) = _run("Evolução mensal da receita de outubro a novembro de 2026")["queries"]
    got = {r["key"]: Decimal(r["revenue"]) for r in q["rows"]}
    assert got == {"2026-10": oracle(data, 2026, 10)["revenue"], "2026-11": oracle(data, 2026, 11)["revenue"]}


def test_service_run_is_approved_and_equals_oracle(data, tmp_path):
    """One real uc_commerce run through the graph: APPROVED, UC provenance in the artifacts, no token on disk."""
    from datalab.config import Settings
    from datalab.services.run_service import RunService

    settings = Settings(workspace_dir=tmp_path, llm_mode="off", handoff_delay=0, demo_delay=0,
                        uc_runtime_url=RUNTIME_URL, uc_runtime_token=RUNTIME_SECRET)
    info = RunService(settings).run_sync("analytics", question=NOV, source="uc_commerce")
    run_dir = tmp_path / info.run_id
    load = lambda name: json.loads((run_dir / name).read_text("utf-8"))  # noqa: E731
    review, query = load("analytics_review.json"), load("analytics_query.json")
    assert review["verdict"] == "APPROVED", [c["id"] for c in review["checks"] if not c["passed"]]
    assert query["source"] == "uc_commerce" and query["current_user"] == UC_PROFILE["role"]
    (q,) = query["queries"]
    assert Decimal(q["rows"][0]["revenue"]) == oracle(data, 2026, 11)["revenue"]
    assert q["engine"] == "duckdb+unity_catalog" and q["uc_tables"] and q["decision"] and q["snapshot"]["exported_at"]
    assert load("analytics_verification.json")["current_user"] == UC_PROFILE["role"]
    files = [f for f in run_dir.rglob("*") if f.is_file()]
    assert files and all(_no_secret(f.read_text("utf-8", errors="ignore")) for f in files)


# ---------- catalog governance, live ----------

EXPECTED = {"uc_authorization": "verified", "uc_token": "configured", "runtime_isolation": "enforced",
            "runtime_network": "enforced", "uc_principal": "verified", "uc_grants": "verified",
            "uc_restricted_denied": "verified", "uc_write_denied": "verified", "credential_scoped_read": "verified",
            "storage_anonymous_denied": "enforced", "storage_cross_table_denied": "enforced",
            "storage_restricted_denied": "enforced", "storage_write_denied": "enforced", "engine_native": "verified",
            "sts_emulated": "experimental", "credential_revocation": "not_enforced",
            "row_filters_masks": "unavailable", "unity_gateway": "unavailable", "host_operator": "not_enforced",
            "snapshot": "configured"}


def test_catalog_governance_live():
    out = catalog(SimpleNamespace(uc_runtime_url=RUNTIME_URL, uc_runtime_token=RUNTIME_SECRET))
    assert out["available"] and out["error"] is None, out["error"]
    assert out["observed"] == {"current_user": UC_PROFILE["role"]}
    assert out["engine"] == {"name": "duckdb+unity_catalog", "native": True} and out["snapshot"]["exported_at"]
    assert [r["name"] for r in out["resources"]] == UC_PROFILE["resources"]
    assert {g["id"]: g["status"] for g in out["governance"]} == EXPECTED
    assert _no_secret(json.dumps(out))


# ---------- G02 / G03 / G08: UC decisions for the runtime principal and a principal without grants ----------

def test_restricted_table_denied():
    with _uc() as c:
        assert c.get(f"{API}/tables/{RESTRICTED}").status_code == 403
    assert RESTRICTED not in uc_engine.TABLES.values()  # and the engine has no mapping that could reach it


def test_read_write_credentials_denied():
    with _uc() as c:
        table_id = c.get(f"{API}/tables/datalab.sales.orders").json()["table_id"]
        r = c.post(f"{API}/temporary-table-credentials", json={"table_id": table_id, "operation": "READ_WRITE"})
    assert r.status_code == 403


def test_runtime_cannot_create_table_via_uc_api():
    with _uc() as c:
        r = c.post(f"{API}/tables", json={
            "name": "pwned", "catalog_name": "datalab", "schema_name": "sales", "table_type": "EXTERNAL",
            "data_source_format": "DELTA", "columns": [], "storage_location": "s3://datalab-lake/sales/pwned"})
        if r.status_code < 300:  # must not happen; undo before failing
            c.delete(f"{API}/tables/datalab.sales.pwned")
    assert r.status_code == 403


def test_noaccess_principal_denied():
    if not NOACCESS:
        pytest.skip("no-access token not provisioned in infra/unity-catalog/.env")
    with _uc(NOACCESS) as c:
        assert c.get(f"{API}/tables/datalab.sales.orders").status_code == 403
        assert c.post(f"{API}/temporary-table-credentials",
                      json={"table_id": "00000000-0000-0000-0000-000000000000", "operation": "READ"}).status_code \
            in (403, 404)


def test_unauthenticated_is_401_not_403():
    with _uc(None) as c:
        assert c.get(f"{API}/catalogs").status_code == 401


# ---------- inside the runtime container: its effective identity (G01, G04-G06, G09, G10) ----------

def _in_runtime(code: str) -> dict:
    if not shutil.which("docker"):
        pytest.skip("docker CLI not available")
    r = subprocess.run(["docker", "exec", CONTAINER, "python", "-c", code], capture_output=True, text=True,
                       timeout=180)
    assert r.returncode == 0, f"docker exec failed (exit {r.returncode})"  # stderr not echoed: may hold paths
    out = r.stdout.strip().splitlines()[-1]
    assert _no_secret(out)
    return json.loads(out)


def test_g09_g10_runtime_holds_no_admin_secret_socket_or_route():
    got = _in_runtime(r"""
import json, os, socket
paths = ["/home/unitycatalog/etc/conf/token.txt", "/run/keys/idp_private.pem", "/var/run/docker.sock",
         "/run/docker.sock", "/app/infra", "/data", "/run/keys"]
def resolves(h):
    try:
        socket.getaddrinfo(h, None); return True
    except OSError:
        return False
hosts = ["uc-metastore", "sts-shim", "uc-idp", "uc-token-minter", "sts-gateway"]  # storage itself is reachable by design
env = [k for k in os.environ if any(s in k.upper() for s in ("PASSWORD", "SECRET", "ACCESS_KEY", "PRIVATE"))]
tok = "/run/token/runtime_token"
try:
    open(tok, "a").close(); token_writable = True
except OSError:
    token_writable = False
print(json.dumps({"present": [p for p in paths if os.path.exists(p)], "resolves": {h: resolves(h) for h in hosts},
                  "uid": os.getuid(), "secret_env": env, "token_writable": token_writable,
                  "token_readable": os.access(tok, os.R_OK)}))
""")
    assert got["present"] == []
    assert got["resolves"] == {"uc-metastore": False, "sts-shim": False, "uc-idp": False, "uc-token-minter": False,
                               "sts-gateway": False}
    assert got["uid"] != 0 and got["secret_env"] == []
    assert got["token_readable"] and not got["token_writable"]  # read-only mount from the minter


def test_g10_self_checks_enforced_in_runtime():
    got = _in_runtime(r"""
import json
from datalab.analytics_db import uc_runtime as r
print(json.dumps({x["id"]: x["status"] for x in r.self_checks()}))
""")
    assert got == {"runtime_isolation": "enforced", "runtime_network": "enforced"}


def test_g10_runtime_has_no_egress():
    """Evaluator F1: the runtime is on the internal uc-data network only (published through runtime-gateway)."""
    got = _in_runtime(r"""
import json, socket
out = {}
for h, p in [("1.1.1.1", 443), ("host.docker.internal", 8030)]:
    try:
        socket.create_connection((h, p), timeout=4).close(); out[f"{h}:{p}"] = True
    except OSError:
        out[f"{h}:{p}"] = False
print(json.dumps(out))
""")
    assert got == {"1.1.1.1:443": False, "host.docker.internal:8030": False}


def test_g01_g04_g05_g06_storage_probes_read_object_content():
    """Probes read object CONTENT (length of read_text().content): a count(*) would not fetch the object at all."""
    got = _in_runtime(r"""
import json
import duckdb
from datalab.analytics_db import uc_engine as e, uc_runtime as r
log0 = "_delta_log/00000000000000000000.json"
def read(aws, table):
    con = duckdb.connect(":memory:", config={"autoinstall_known_extensions": False,
                                             "autoload_known_extensions": False})
    try:
        con.execute("LOAD httpfs")
        con.execute(f"CREATE SECRET (TYPE s3, KEY_ID '{aws['access_key_id']}', SECRET '{aws['secret_access_key']}', "
                    f"SESSION_TOKEN '{aws['session_token']}', REGION 'us-east-1')")
        return con.execute(f"SELECT length(content) FROM read_text('s3://{e.BUCKET}/{table}/{log0}')").fetchone()[0]
    except duckdb.Error as exc:
        return "denied" if ("403" in str(exc) or "AccessDenied" in str(exc) or "Forbidden" in str(exc)) \
            else "error " + type(exc).__name__
    finally:
        con.close()
with e._client(r.ENDPOINT, r._token()) as c:
    aws = r._vend(c, "datalab.sales.orders")
    checks = {x["id"]: x["status"] for x in r.storage_checks(c)}
print(json.dumps({"own_len": read(aws, "sales/orders"), "cross": read(aws, "sales/customers"),
                  "restricted": read(aws, "restricted/orders_all_regions"), "checks": checks}))
""")
    assert isinstance(got["own_len"], int) and got["own_len"] > 0  # G01: real bytes read with a vended READ cred
    assert got["cross"] == "denied" and got["restricted"] == "denied"  # G05 / G04 (protected table)
    assert got["checks"] == {"credential_scoped_read": "verified", "storage_anonymous_denied": "enforced",
                             "storage_cross_table_denied": "enforced", "storage_restricted_denied": "enforced",
                             "storage_write_denied": "enforced", "engine_native": "verified"}  # G04 / G06

