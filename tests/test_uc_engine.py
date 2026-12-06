"""ANALYTICS-004 C3/C5 engine against a fake Unity Catalog (httpx.MockTransport) and tiny local Delta tables."""

from __future__ import annotations

import json
from pathlib import Path
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from datalab.analytics_db import uc_engine, verification
from datalab.analytics_db.executor import AnalyticsDbError
from datalab.analytics_db.query_builder import build
from datalab.analytics_db.uc_engine import TABLES, UC_PROFILE, catalog, run_all, to_duckdb

TOKEN = "uc-test-token-7f3a9c"  # fake; must never appear in artifacts, events or errors
ROLE = UC_PROFILE["role"]
TS = "2026-12-04T19:43:44+00:00"


def _intent(**kw) -> dict:
    base = {"source": "uc_commerce", "metric": "revenue", "operation": "total", "dimension": None,
            "period": {"start": "2026-11", "end": "2026-11"}, "comparison": None, "filters": [], "order": None,
            "limit": None}
    return {**base, **kw}


@pytest.fixture(scope="module")
def delta_root(tmp_path_factory):
    pytest.importorskip("deltalake")
    import pyarrow as pa
    from deltalake import write_deltalake

    root = tmp_path_factory.mktemp("uc") / "delta"
    money = pa.decimal128(12, 2)
    tables = {
        "orders": pa.table({"order_id": [1, 2, 3, 4], "order_date": [date(2026, 11, 3), date(2026, 11, 20),
                                                                      date(2026, 11, 21), date(2026, 10, 31)],
                            "customer_id": [10, 11, 10, 11], "region": ["SP", "MG", "SP", "MG"],
                            "status": ["completed", "completed", "cancelled", "completed"]}),
        "order_items": pa.table({"order_id": [1, 1, 2, 3, 4], "line_no": [1, 2, 1, 1, 1],
                                 "sku": ["A", "B", "A", "A", "B"], "quantity": [1, 2, 1, 5, 1],
                                 "unit_price": pa.array([Decimal("10.00"), Decimal("5.50"), Decimal("10.00"),
                                                         Decimal("10.00"), Decimal("5.50")], money),
                                 "net_line_amount": pa.array([Decimal("10.00"), Decimal("11.00"), Decimal("9.99"),
                                                              Decimal("50.00"), Decimal("5.50")], money)}),
        "products": pa.table({"sku": ["A", "B"], "name": ["Alpha", "Beta"], "category": ["Casa", "Café"]}),
        "customers": pa.table({"customer_id": [10, 11], "name": ["x", "y"], "segment": ["varejo", "empresa"],
                               "region": ["SP", "MG"]}),
    }
    for name, table in tables.items():
        write_deltalake(str(root / "sales" / name), table)
    (root / "MANIFEST.json").write_text(json.dumps(
        {"exported_at": TS, "tables": {f"datalab.sales.{t}": {"sha256": f"sha-{t}"} for t in tables}}), "utf-8")
    return root


class FakeUC:
    """Routes the UC calls the engine makes; `deny` maps 'METHOD path-suffix' to a status code."""

    def __init__(self, root, deny=None, url=None, email=ROLE):
        self.root, self.deny, self.url, self.email, self.calls = root, deny or {}, url, email, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append(f"{req.method} {path}")
        for key, code in self.deny.items():
            m, suffix = key.split(" ", 1)
            if req.method == m and path.endswith(suffix):
                return httpx.Response(code, json={"error_code": "PERMISSION_DENIED"})
        if req.headers.get("Authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error_code": "UNAUTHENTICATED"})
        api = uc_engine.API
        if path == uc_engine.ME:
            return httpx.Response(200, json={"userName": self.email, "emails": [{"value": self.email}]})
        if path.startswith(f"{api}/tables/datalab.sales."):
            name = path.rsplit(".", 1)[1]
            return httpx.Response(200, json={
                "table_id": f"id-{name}", "storage_location": (self.root / "sales" / name).as_uri(),
                "comment": f"snapshot {TS}; analytics_commerce.{name}",
                "columns": [{"name": "c", "type_text": "string"}]})
        if path == f"{api}/temporary-table-credentials":
            body = json.loads(req.content)
            if body["operation"] != "READ":
                return httpx.Response(403, json={"error_code": "PERMISSION_DENIED"})
            name = body["table_id"][3:]
            return httpx.Response(200, json={"url": self.url or (self.root / "sales" / name).as_uri()})
        if path == f"{api}/catalogs":
            return httpx.Response(200, json={"catalogs": [{"name": "datalab", "comment": "pilot"}]})
        if path == f"{api}/schemas":
            return httpx.Response(200, json={"schemas": [{"full_name": "datalab.sales", "comment": None}]})
        if path.startswith(f"{api}/permissions/"):
            kind = path.split("/")[-2]
            priv = {"catalog": "USE CATALOG", "schema": "USE SCHEMA", "table": "SELECT"}[kind]
            return httpx.Response(200, json={"privilege_assignments": [{"principal": ROLE, "privileges": [priv]}]})
        if path == f"{api}/tables/{uc_engine.RESTRICTED}":
            return httpx.Response(403, json={"error_code": "PERMISSION_DENIED"})
        return httpx.Response(404)


def _settings(root, token=TOKEN):
    return SimpleNamespace(uc_endpoint="http://uc.test", uc_token=SecretStr(token) if token else None,
                           uc_snapshot_root=root)


@pytest.fixture
def fake(monkeypatch, delta_root):
    def install(**kw):
        uc = FakeUC(delta_root, **kw)
        monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(uc))
        return uc
    return install


def _run(root, queries, events=None):
    return run_all(_settings(root), UC_PROFILE, queries, on_decision=(events.append if events is not None else None))


# ---------- allowed path ----------

def test_total_revenue_and_artifact_fields(fake, delta_root):
    fake()
    events: list[dict] = []
    out = _run(delta_root, build(_intent()), events)
    assert out["current_user"] == ROLE and out["profile"] == UC_PROFILE
    (q,) = out["queries"]
    assert q["rows"] == [{"revenue": "30.99"}]  # 10.00 + 11.00 + 9.99; cancelled and October excluded
    assert q["sql"] == build(_intent())[0]["sql"]  # pre-translation SQL kept for sql_provenance
    assert q["engine"] == "duckdb+delta"
    assert q["uc_tables"] == ["datalab.sales.order_items", "datalab.sales.orders"]
    assert q["decision"] == [{"table": t, "get_table": 200, "credentials": "READ 200", "location_ok": True}
                             for t in ("datalab.sales.order_items", "datalab.sales.orders")]
    assert q["snapshot"] == {"exported_at": TS, "sha256": {"datalab.sales.order_items": "sha-order_items",
                                                           "datalab.sales.orders": "sha-orders"}}
    assert q["params"] == {"start": "2026-11-01", "end": "2026-12-01"}
    assert [e["decision"] for e in events] == ["allowed", "allowed"]
    assert {e["resource"] for e in events} == set(q["uc_tables"])
    assert all(e["principal"] == ROLE and e["source"] == "uc_commerce" and e["engine"] == "duckdb+delta"
               for e in events)
    assert TOKEN not in json.dumps(out) + json.dumps(events)


def test_by_product_month_and_verification_types(fake, delta_root):
    fake()
    out = _run(delta_root, build(_intent(operation="by_dimension", dimension="product", order="desc", limit=1)))
    answer, total = out["queries"]
    # LIMIT = limit + 1 is the builder's truncation probe; the executor's own row limit is 200
    assert answer["rows"] == [{"key": "Alpha", "revenue": "19.99"}, {"key": "Beta", "revenue": "11.00"}]
    assert total["rows"] == [{"revenue": "30.99"}]
    ts = _run(delta_root, build(_intent(operation="timeseries", dimension="month", period={"start": "2026-10",
                                                                                            "end": "2026-11"})))
    assert [r["key"] for r in ts["queries"][0]["rows"]] == ["2026-10", "2026-11"]  # to_char -> strftime
    v = _run(delta_root, verification.queries(_intent(metric="avg_ticket")))["queries"][0]["rows"][0]
    assert v["revenue"] == "30.99" and v["orders"] == 2 and v["avg_ticket"] == "15.50"  # half-cent tie: 15.495 -> 15.50 as in PostgreSQL
    assert v["revenue_share"] == "100.00" and isinstance(v["items_sold"], int)


def test_filters_use_list_params(fake, delta_root):
    fake()
    q = build(_intent(filters=[{"dimension": "region", "values": ["MG"]}]))
    assert _run(delta_root, q)["queries"][0]["rows"] == [{"revenue": "9.99"}]


# ---------- denials fail closed ----------

@pytest.mark.parametrize("deny,code", [
    ({"GET /tables/datalab.sales.orders": 403}, 403),
    ({"GET /tables/datalab.sales.orders": 401}, 401),
    ({"POST /temporary-table-credentials": 403}, 403),
])
def test_denied_table_fails_closed_with_event(fake, delta_root, deny, code):
    fake(deny=deny)
    events: list[dict] = []
    with pytest.raises(AnalyticsDbError) as exc:
        _run(delta_root, build(_intent()), events)
    assert exc.value.code == "access_denied" and f"HTTP {code}" in str(exc.value)
    assert events[-1]["decision"] == "denied"
    assert TOKEN not in str(exc.value) + json.dumps(events)


def test_wrong_token_is_denied(fake, delta_root):
    fake()
    with pytest.raises(AnalyticsDbError) as exc:
        run_all(_settings(delta_root, token="other"), UC_PROFILE, build(_intent()))
    assert exc.value.code == "access_denied" and "other" not in str(exc.value)


@pytest.mark.parametrize("url", [
    "s3://bucket/sales/orders",
    "file:///C:/Windows/System32",
    "file://evilhost/share/sales/orders",
])
def test_location_rejected(fake, delta_root, url):
    fake(url=url)
    with pytest.raises(AnalyticsDbError) as exc:
        _run(delta_root, build(_intent()))
    assert exc.value.code == "access_denied" and "storage location rejected" in str(exc.value)


def test_location_outside_root_rejected_even_if_uc_agrees(fake, delta_root, tmp_path):
    uc = fake()
    uc.root = tmp_path  # UC's storage_location and credentials both point outside uc_snapshot_root
    (tmp_path / "sales").mkdir()
    with pytest.raises(AnalyticsDbError) as exc:
        _run(delta_root, build(_intent()))
    assert "storage location rejected" in str(exc.value)


def test_unknown_table_name(fake, delta_root):
    uc = fake()
    with pytest.raises(ValueError):
        _run(delta_root, [{"purpose": "answer", "sql": "SELECT 1 FROM analytics_commerce.secret", "params": {}}])
    assert uc.calls == []


def test_other_profile_rejected(fake, delta_root):
    fake()
    with pytest.raises(ValueError):
        run_all(_settings(delta_root), {**UC_PROFILE, "role": "admin"}, build(_intent()))


def test_not_configured(delta_root):
    with pytest.raises(AnalyticsDbError) as exc:
        run_all(_settings(delta_root, token=None), UC_PROFILE, build(_intent()))
    assert exc.value.code == "not_configured"
    with pytest.raises(AnalyticsDbError):
        run_all(SimpleNamespace(), UC_PROFILE, build(_intent()))


@pytest.mark.parametrize("failure", ["connect", "503"])
def test_unavailable(monkeypatch, delta_root, failure):
    def handler(req):
        if failure == "connect":
            raise httpx.ConnectError("boom " + TOKEN)
        return httpx.Response(503, text=TOKEN)
    monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(handler))
    with pytest.raises(AnalyticsDbError) as exc:
        _run(delta_root, build(_intent()))
    assert exc.value.code == "unavailable" and TOKEN not in str(exc.value)
    assert exc.value.__cause__ is None and (exc.value.__context__ is None or exc.value.__suppress_context__)


def test_missing_manifest_gives_null_sha(fake, delta_root, tmp_path, monkeypatch):
    fake()
    manifest = delta_root / "MANIFEST.json"
    saved = manifest.read_text("utf-8")
    manifest.unlink()
    try:
        q = _run(delta_root, build(_intent()))["queries"][0]
    finally:
        manifest.write_text(saved, "utf-8")
    assert q["snapshot"] == {"exported_at": TS, "sha256": None}


def test_dialect_translation():
    assert to_duckdb("SELECT to_char(o.order_date, 'YYYY-MM') AS key WHERE x = ANY(%(region)s) LIMIT %(limit)s") == \
        "SELECT strftime(o.order_date, '%Y-%m') AS key WHERE x = ANY($region) LIMIT $limit"
    assert to_duckdb("ROUND(SUM(a) / NULLIF(COUNT(b), 0), 2)") == "dl_round(SUM(a) / NULLIF(COUNT(b), 0), 2)"
    assert set(TABLES) == {f"analytics_commerce.{t}" for t in ("orders", "order_items", "products", "customers")}
    assert sorted(TABLES.values()) == sorted(UC_PROFILE["resources"])


# ---------- catalog (C5) ----------

def test_catalog_allowed(fake, delta_root):
    fake()
    out = catalog(_settings(delta_root))
    assert out["available"] and out["error"] is None and out["source"] == "uc_commerce"
    assert out["observed"] == {"current_user": ROLE} and out["enforcement"] == []
    assert [r["name"] for r in out["resources"]] == UC_PROFILE["resources"]
    assert out["resources"][0]["columns"] == [{"name": "c", "type": "string"}] and not out["resources"][0]["preview"]
    assert out["discovered"] == {"catalogs": [{"name": "datalab", "comment": "pilot"}],
                                 "schemas": [{"full_name": "datalab.sales", "comment": None}]}
    status = {g["id"]: g["status"] for g in out["governance"]}
    assert status == {"uc_configured": "configured", "uc_authorization": "verified", "uc_principal": "verified",
                      "uc_grants": "verified", "uc_restricted_denied": "verified", "uc_write_denied": "verified",
                      "storage_enforcement": "not_enforced", "row_filters_masks": "unavailable",
                      "admin_credential_isolation": "not_enforced", "snapshot": "configured",
                      "unity_gateway": "unavailable"}
    assert TOKEN not in json.dumps(out)


def test_catalog_wrong_principal_and_denied(fake, delta_root):
    fake(email="someone@else", deny={"GET /tables/datalab.sales.orders": 403})
    out = catalog(_settings(delta_root))
    assert out["error"] == "access_denied" and not out["available"]
    assert {g["id"]: g["status"] for g in out["governance"]}["uc_principal"] == "not_verified"


def test_catalog_not_configured_and_unavailable(monkeypatch, delta_root):
    out = catalog(_settings(delta_root, token=None))
    assert out["error"] == "not_configured" and out["resources"] == []
    assert len(out["governance"]) == 11 and out["governance"][0]["status"] == "not_verified"

    def down(req):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(down))
    out = catalog(_settings(delta_root))
    assert out["error"] == "unavailable" and out["observed"] is None
    assert {g["id"]: g["status"] for g in out["governance"]}["uc_authorization"] == "unavailable"


def test_delta_files_resolves_the_log_inside_the_table(delta_root):
    table = delta_root / "sales" / "orders"
    files = uc_engine.delta_files(table)
    assert files and all(Path(f).is_relative_to(table.resolve()) and f.endswith(".parquet") for f in files)


def test_delta_files_fails_closed_on_partitioned_tables(tmp_path):
    """Plain read_parquet would drop partition columns: refuse instead of answering from a wrong table."""
    pytest.importorskip("deltalake")
    import pyarrow as pa
    from deltalake import write_deltalake

    write_deltalake(str(tmp_path / "p"), pa.table({"region": ["SP", "MG"], "v": [1, 2]}), partition_by=["region"])
    with pytest.raises(AnalyticsDbError) as err:
        uc_engine.delta_files(tmp_path / "p")
    assert err.value.code == "unavailable"


# ---------- end to end through the API (C2/C4/C5/C6) ----------

@pytest.fixture
def uc_client(settings, delta_root):
    from fastapi.testclient import TestClient

    from datalab.api.app import create_app  # lazy: importing the app module loads the root .env

    settings.uc_endpoint, settings.uc_token, settings.uc_snapshot_root = "http://uc.test", SecretStr(TOKEN), delta_root
    with TestClient(create_app(settings)) as client:
        yield client


def _finish(client, question: str) -> tuple[dict, list[dict]]:
    import time

    info = client.post("/api/runs", json={"mode": "analytics", "source": "uc_commerce", "question": question})
    assert info.status_code == 202, info.text
    run_id, deadline = info.json()["run_id"], time.time() + 30
    while time.time() < deadline:
        done = client.get(f"/api/runs/{run_id}").json()
        if done["status"] not in ("waiting", "running"):
            return done, client.get(f"/api/runs/{run_id}/events").json()
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _uc_events(events: list[dict]) -> list[tuple[str, str, str]]:
    return [(e["node_id"], e["data"]["uc"]["resource"], e["data"]["uc"]["decision"])
            for e in events if e["event_type"] == "agent_status" and "uc" in e["data"]]


def test_api_uc_run_is_approved_with_uc_provenance(fake, uc_client, settings):
    fake()
    sources = uc_client.get("/api/analytics/sources").json()
    assert sources[2] == {"id": "uc_commerce", "label": "Unity Catalog commerce (v0.6)", "status": "available",
                          "engine": "unity-catalog", "configured": True}
    done, events = _finish(uc_client, "Qual foi a receita de novembro de 2026?")
    assert (done["status"], done["source"]) == ("completed", "uc_commerce"), done.get("error")
    get = lambda name: uc_client.get(f"/api/runs/{done['run_id']}/artifacts/{name}").json()  # noqa: E731
    review, query, ver = get("analytics_review.json"), get("analytics_query.json"), get("analytics_verification.json")
    assert review["verdict"] == "APPROVED", [c for c in review["checks"] if not c["passed"]]
    assert get("analytics_intent.json")["source"] == get("analytics_answer.json")["source"] == "uc_commerce"
    for art in (query, ver):
        assert art["source"] == "uc_commerce" and art["current_user"] == ROLE and art["profile"] == UC_PROFILE
        for q in art["queries"]:
            assert q["engine"] == "duckdb+delta" and q["uc_tables"] and q["decision"]
            assert q["snapshot"]["exported_at"] == TS
    assert query["queries"][0]["rows"] == [{"revenue": "30.99"}]
    decided = _uc_events(events)
    assert ("sql_analyst.executor", "datalab.sales.orders", "allowed") in decided
    assert {d for _, _, d in decided} == {"allowed"}
    run_dir = settings.workspace_dir / done["run_id"]
    assert all(TOKEN not in p.read_text("utf-8", errors="ignore") for p in run_dir.rglob("*") if p.is_file())
    assert TOKEN not in json.dumps(events)


def test_uc_review_rejects_wrong_uc_provenance(fake, delta_root):
    """sql_provenance (UC only) fails if a record claims a table its SQL did not read."""
    from datalab.analytics_db import semantic_answer, semantic_review
    from datalab.analytics_db.intent import parse

    fake()
    intent = parse("Qual foi a receita de novembro de 2026?", source="uc_commerce")
    with pytest.raises(ValueError):
        parse("Qual foi a receita de novembro de 2026?", source="pg_fixture")
    query = {"source": "uc_commerce", **_run(delta_root, build(intent))}
    ver = {"source": "uc_commerce", **_run(delta_root, verification.queries(intent))}
    answer = semantic_answer.build_answer(intent, query)
    status = lambda r: {c["id"]: c["passed"] for c in r["checks"]}  # noqa: E731
    assert semantic_review.review(intent, query, answer, ver)["verdict"] == "APPROVED"
    query["queries"][0]["uc_tables"] = ["datalab.sales.customers"]
    assert status(semantic_review.review(intent, query, answer, ver))["sql_provenance"] is False
    query = {"source": "uc_commerce", **_run(delta_root, build(intent))}
    query["queries"][0]["engine"] = "postgres"
    assert status(semantic_review.review(intent, query, answer, ver))["sql_provenance"] is False
    pg = {**query, "profile": {**UC_PROFILE, "id": "commerce_analyst"}}
    assert status(semantic_review.review(intent, pg, answer, ver))["identity"] is False


def test_api_uc_unavailable_fails_closed_without_fallback(monkeypatch, uc_client, settings):
    settings.commerce_dsn = SecretStr("postgresql://u:pw@db.invalid:5999/commerce")  # must never be used

    def down(req):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(down))
    done, events = _finish(uc_client, "Qual foi a receita de novembro de 2026?")
    assert done["status"] == "error" and "unavailable" in done["error"] and done["source"] == "uc_commerce"
    assert "analytics_query.json" not in done["artifacts"] and events[-1]["event_type"] == "run_failed"
    catalog_ = uc_client.get("/api/analytics/catalog?source=uc_commerce").json()
    assert (catalog_["available"], catalog_["error"], catalog_["resources"]) == (False, "unavailable", [])
    assert catalog_["source"] == "uc_commerce" and "db.invalid" not in json.dumps(catalog_)


def test_api_uc_denied_table_fails_with_denied_event(fake, uc_client):
    fake(deny={"GET /tables/datalab.sales.orders": 403})
    done, events = _finish(uc_client, "Qual foi a receita de novembro de 2026?")
    assert done["status"] == "error" and "access_denied" in done["error"] and "HTTP 403" in done["error"]
    assert ("sql_analyst.executor", "datalab.sales.orders", "denied") in _uc_events(events)
    assert TOKEN not in json.dumps(events) + done["error"]


def test_api_uc_catalog_and_no_preview(fake, uc_client):
    fake()
    body = uc_client.get("/api/analytics/catalog?source=uc_commerce").json()
    assert body["available"] and body["source"] == "uc_commerce" and body["observed"] == {"current_user": ROLE}
    assert {"semantic", "suggested", "discovered", "governance"} <= set(body)
    assert TOKEN not in json.dumps(body)
    for resource in ("analytics_commerce.orders", "datalab.sales.orders"):
        assert uc_client.get(f"/api/analytics/preview/{resource}?source=uc_commerce").status_code == 404


# ---------- Gate B evaluator findings (05/12) ----------

def test_h1_uc_answer_names_its_own_source_not_the_pg_profile(fake, delta_root):
    from datalab.analytics_db import semantic_answer, semantic_review
    from datalab.analytics_db.intent import parse

    fake()
    intent = parse("Qual foi a receita de novembro de 2026?", source="uc_commerce")
    query = {"source": "uc_commerce", **_run(delta_root, build(intent))}
    ver = {"source": "uc_commerce", **_run(delta_root, verification.queries(intent))}
    answer = semantic_answer.build_answer(intent, query)
    text = answer["message"] + " ".join(answer["limitations"])
    assert "commerce_analyst" not in text and "Unity Catalog" in text and "NÃO sincronizado" in text
    assert semantic_review.review(intent, query, answer, ver)["verdict"] == "APPROVED"
    pg_scoped = {**answer, "limitations": [semantic_answer.LIMITATION["scope"]] + answer["limitations"][1:]}
    assert semantic_review.review(intent, query, pg_scoped, ver)["verdict"] == "REJECTED"


@pytest.mark.parametrize("tamper", [
    lambda q: q["decision"][0].update(credentials="READ 403"),
    lambda q: q["decision"][0].update(get_table=403),
    lambda q: q["decision"][0].update(location_ok=False),
    lambda q: q.update(decision=[]),
    lambda q: q["decision"].append({"table": uc_engine.RESTRICTED, "get_table": 200, "credentials": "READ 200",
                                    "location_ok": True}),
    lambda q: q.update(snapshot=None),
    lambda q: q["snapshot"].update(sha256={}),
    lambda q: q["snapshot"].update(exported_at=None),
])
def test_m1_review_rejects_tampered_uc_decision_or_snapshot(fake, delta_root, tamper):
    from datalab.analytics_db import semantic_answer, semantic_review
    from datalab.analytics_db.intent import parse

    fake()
    intent = parse("Qual foi a receita de novembro de 2026?", source="uc_commerce")
    query = {"source": "uc_commerce", **_run(delta_root, build(intent))}
    ver = {"source": "uc_commerce", **_run(delta_root, verification.queries(intent))}
    answer = semantic_answer.build_answer(intent, query)
    tamper(query["queries"][0])
    checks = {c["id"]: c["passed"] for c in semantic_review.review(intent, query, answer, ver)["checks"]}
    assert checks["sql_provenance"] is False


def test_l1_bad_token_is_not_a_verified_denial(fake, delta_root):
    fake(deny={f"GET /tables/{uc_engine.RESTRICTED}": 401})
    status = {g["id"]: g["status"] for g in catalog(_settings(delta_root))["governance"]}
    assert status["uc_restricted_denied"] == "not_verified"


def test_reviewer_wrong_principal_fails_closed_before_reading(fake, delta_root):
    """A token of another principal (e.g. admin) must not execute anything (reviewer MINOR, 05/12)."""
    fake(email="admin")
    with pytest.raises(AnalyticsDbError) as err:
        _run(delta_root, build(__import__("datalab.analytics_db.intent", fromlist=["parse"]).parse(
            "Qual foi a receita de novembro de 2026?", source="uc_commerce")))
    assert err.value.code == "unsafe_role"


def test_reviewer_wording_guard_is_two_sided(fake, delta_root):
    from datalab.analytics_db import semantic_answer, semantic_review
    from datalab.analytics_db.intent import parse
    from datalab.analytics_db.semantic import LIMITATION

    fake()
    intent = parse("Qual foi a receita de novembro de 2026?", source="uc_commerce")
    query = {"source": "uc_commerce", **_run(delta_root, build(intent))}
    ver = {"source": "uc_commerce", **_run(delta_root, verification.queries(intent))}
    answer = semantic_answer.build_answer(intent, query)
    for bad in ({**answer, "message": semantic_answer.ANSWERED},
                {**answer, "limitations": answer["limitations"] + [LIMITATION["scope"]]}):
        assert semantic_review.review(intent, query, bad, ver)["verdict"] == "REJECTED"
