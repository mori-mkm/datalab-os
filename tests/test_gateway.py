"""ANALYTICS-006 DataLab AI Gateway at API level (C1-C5, §6 policy, B01/B02), with the real RunService and graph.

Runs without services: pg_commerce without a DSN still parses and refuses (forbidden) or fails (not_configured);
answered/rejected results are persisted runs written through the RunStore. The `commerce_db` case needs
DATALAB_COMMERCE_TEST_DSN. Never prints tokens or DSNs.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from conftest import gateway_token, operator_client
from pydantic import SecretStr

from datalab.gateway import core, tools
from datalab.gateway.registry import TOOLS
from datalab.schemas.run import RunInfo
from datalab.services.run_service import RunService

COMMERCE_DSN = os.environ.get("DATALAB_COMMERCE_TEST_DSN")
AGENTS = ("analyst_agent", "catalog_reader", "noaccess_agent")
REFUSED = "Qual o CPF dos clientes?"


@pytest.fixture
def api(settings):
    """Operator client plus bearer headers for every agent principal of the default policy."""
    with operator_client(settings) as client:
        client.agent = {p: {"Authorization": f"Bearer {gateway_token(settings, p)}"} for p in AGENTS}
        yield client


def call(api_, tool, arguments=None, as_="analyst_agent", **extra):
    headers = api_.agent[as_] if as_ != "operator" else None
    r = api_.post("/api/gateway/call", json={"tool": tool, "arguments": arguments or {}, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _gw(client) -> core.Gateway:
    return client.app.state.gateway


def _wait(client, run_id, timeout=60):
    deadline = time.time() + timeout
    while (info := client.get(f"/api/runs/{run_id}").json())["status"] in ("waiting", "running"):
        assert time.time() < deadline
        time.sleep(0.05)
    return info


def _persisted(settings, run_id, *, status="completed", verdict="APPROVED", outcome="answered", principal="analyst_agent",
               rows=3, source="pg_commerce"):
    """A finished analytics run on disk, as an earlier process would have left it."""
    run_dir = settings.workspace_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    table = {"columns": ["category", "revenue"], "rows": [{"category": f"c{i}", "revenue": i} for i in range(rows)]}
    if rows:
        table["rows"][0]["category"] = "=HYPERLINK(1)"
    answer = {"outcome": outcome, "message": "ok", "kpis": [{"id": "revenue_total", "value": 42}], "table": table,
              "chart": {"points": [{"label": r["category"], "value": r["revenue"]} for r in table["rows"]]},
              "narrative": "n", "limitations": [], "truncated": False}
    (run_dir / "analytics_answer.json").write_text(json.dumps(answer), encoding="utf-8")
    (run_dir / "analytics_review.json").write_text(json.dumps(
        {"verdict": verdict, "checks": [{"id": "c1", "passed": verdict == "APPROVED", "detail": "x"}]}), encoding="utf-8")
    RunService(settings).store.save_info(RunInfo(
        run_id=run_id, mode="analytics", project_name="analytics", status=status, review_verdict=verdict,
        analytics_outcome=outcome, source=source, question="q", created_at=datetime.now(timezone.utc),
        finished_at=datetime.now(timezone.utc),
        artifacts={"analytics_answer.json": "analytics_answer.json", "analytics_review.json": "analytics_review.json"},
        origin={"channel": "mcp", "principal": principal, "tool": "run_analysis", "call_id": "call_x"}))
    return run_id


# ---------- G01 discovery is filtered by policy ----------

def test_g01_tools_listed_are_only_the_allowed_ones(api):
    names = lambda h: [t["name"] for t in api.get("/api/gateway/tools", headers=h).json()]  # noqa: E731
    assert names(None) == list(TOOLS) and names(api.agent["analyst_agent"]) == list(TOOLS)
    assert names(api.agent["catalog_reader"]) == ["discover_sources", "list_metrics", "describe_resource"]
    assert names(api.agent["noaccess_agent"]) == []
    tool = api.get("/api/gateway/tools").json()[3]
    assert tool["input_schema"]["additionalProperties"] is False and tool["operation"] == "execute_analysis"


def test_g01_registry_has_no_dangerous_tool():
    assert set(TOOLS) == {"discover_sources", "list_metrics", "describe_resource", "run_analysis",
                          "get_analysis_status", "get_analysis_result", "get_analysis_review", "list_analyses",
                          "export_analysis"}
    for t in TOOLS.values():
        assert t["input_schema"]["additionalProperties"] is False and t["operation"] in (
            "read_metadata", "execute_analysis", "read_result", "export")


# ---------- G02 deny by default; unknown tool indistinguishable from a forbidden one ----------

def test_g02_unknown_and_forbidden_tools_look_the_same(api):
    unknown = call(api, "drop_database", as_="catalog_reader")
    forbidden = call(api, "run_analysis", {"question": "x", "source": "pg_commerce"}, as_="catalog_reader")
    for env in (unknown, forbidden):
        assert env["decision"] == "deny" and env["ok"] is False and env["result"] is None
        assert env["error"] == {"code": "access_denied", "message": "tool not allowed"}
    for tool in TOOLS:
        assert call(api, tool, as_="noaccess_agent")["error"]["code"] == "access_denied"
    assert call(api, None)["error"]["code"] == "access_denied"


# ---------- G03 schema and size ----------

@pytest.mark.parametrize("arguments", [
    {"question": "Receita", "source": "pg_commerce", "principal": "operator"},  # extra field
    {"question": "x" * 501, "source": "pg_commerce"},
    {"question": "Receita", "source": "pg_commerce", "wait_seconds": 21},
    {"question": "Receita"},
    {"question": 5, "source": "pg_commerce"},
])
def test_g03_invalid_arguments_are_denied_before_any_run(api, arguments, monkeypatch):
    monkeypatch.setattr(RunService, "start", lambda *a, **k: pytest.fail("RunService reached"))
    env = call(api, "run_analysis", arguments)
    assert env["decision"] == "deny" and env["error"]["code"] == "invalid_arguments"


def test_g03_oversized_arguments(api):
    env = call(api, "get_analysis_status", {"run_id": "run_20260101_000000_abcd", "pad": "x" * 5000})
    assert env["error"]["code"] == "limit_exceeded" and env["decision"] == "deny"


# ---------- G04 / G12 sources: denied before RunService ----------

@pytest.mark.parametrize("source", ["pg_fixture", "pg_unknown", "uc_commerce"])  # not allowed / unknown / reserved
def test_g04_source_not_allowed_never_reaches_run_service(api, source, monkeypatch):
    monkeypatch.setattr(RunService, "start", lambda *a, **k: pytest.fail("RunService reached"))
    env = call(api, "run_analysis", {"question": "Receita de outubro de 2026", "source": source})
    assert env["decision"] == "deny" and env["error"] == {"code": "access_denied", "message": "source not allowed"}
    assert call(api, "describe_resource", {"source": source, "resource": "orders"})["error"]["code"] == "access_denied"


def test_g04_discover_sources_shows_only_allowed(api, settings):
    settings.commerce_dsn = SecretStr("postgresql://u:s3cret@db.invalid:5999/c")
    ids = [s["id"] for s in call(api, "discover_sources")["result"]["sources"]]
    assert ids == ["pg_commerce", "uc_commerce"]
    assert "s3cret" not in json.dumps(call(api, "discover_sources", as_="operator"))


# ---------- G05 run_analysis: same graph, provenance, refused answers carry no data ----------

def test_g05_run_analysis_runs_the_graph_with_origin(api, settings):
    env = call(api, "run_analysis", {"question": REFUSED, "source": "pg_commerce", "wait_seconds": 20},
               client={"name": "pytest", "version": "1"}, correlation_id="corr-1")
    assert env["ok"] and env["decision"] == "allow" and env["run_id"] == env["result"]["run_id"]
    result = env["result"]
    assert result["status"] == "completed" and result["outcome"] not in (None, "answered")
    assert result["answer"]["outcome"] == result["outcome"] and "kpis" not in result["answer"]
    run = api.get(f"/api/runs/{env['run_id']}").json()  # the UI sees the provenance (C4)
    assert run["origin"] == {"channel": "mcp", "principal": "analyst_agent", "client": "pytest/1",
                             "tool": "run_analysis", "call_id": env["call_id"], "correlation_id": "corr-1"}
    events = api.get(f"/api/runs/{env['run_id']}/events").json()
    assert {e["node_id"] for e in events if e.get("node_id")} >= {"sql_analyst.intent", "sql_review"}


def test_g05_failed_run_is_not_an_answer(api):
    env = call(api, "run_analysis", {"question": "Receita de outubro de 2026", "source": "pg_commerce",
                                     "wait_seconds": 20})  # no DSN in tests: the executor fails
    assert env["ok"] and env["result"]["status"] == "error" and env["result"]["answer"] is None
    assert env["result"]["answer_error"]["code"] == "unavailable"
    assert call(api, "get_analysis_result", {"run_id": env["run_id"]})["error"]["code"] == "unavailable"


def test_g05_ui_runs_get_ui_origin(api):
    info = api.post("/api/runs", json={"mode": "analytics", "question": REFUSED, "source": "pg_commerce",
                                       "principal": "analyst_agent"}).json()
    assert info["origin"]["channel"] == "ui" and info["origin"]["principal"] == "operator"


# ---------- G06 run scope ----------

def test_g06_foreign_and_unknown_runs_answer_the_same(api, settings):
    foreign = _persisted(settings, "run_20260101_000000_aaaa", principal="operator")
    own = _persisted(settings, "run_20260101_000000_bbbb")
    for tool in ("get_analysis_status", "get_analysis_result", "get_analysis_review", "export_analysis"):
        args = {"format": "csv"} if tool == "export_analysis" else {}
        a = call(api, tool, {"run_id": foreign, **args})
        b = call(api, tool, {"run_id": "run_20990101_000000_ffff", **args})
        assert a["error"] == b["error"] == {"code": "access_denied", "message": tools._NOT_VISIBLE}
        assert a["run_id"] is None and b["run_id"] is None
        assert call(api, tool, {"run_id": own, **args})["ok"]
    assert call(api, "get_analysis_status", {"run_id": own}, as_="operator")["ok"]  # run_scope all
    listed = [r["run_id"] for r in call(api, "list_analyses")["result"]["analyses"]]
    assert listed == [own]
    assert call(api, "list_analyses", as_="catalog_reader")["error"]["code"] == "access_denied"


# ---------- G07 result gate ----------

def test_g07_only_approved_answers_return_numbers(api, settings):
    ok = _persisted(settings, "run_20260101_000001_0001")
    rejected = _persisted(settings, "run_20260101_000001_0002", status="rejected", verdict="REJECTED")
    refused = _persisted(settings, "run_20260101_000001_0003", verdict=None, outcome="clarification")
    running = _persisted(settings, "run_20260101_000001_0004", status="running", verdict=None, outcome=None)
    live = RunService(settings).store.load_info(running).model_copy(update={"status": "running"})
    _gw(api).runs._runs[running] = live  # live in this process (a persisted orphan reads as interrupted/error)
    got = call(api, "get_analysis_result", {"run_id": ok})
    assert got["ok"] and got["result"]["kpis"][0]["value"] == 42 and got["run_id"] == ok
    env = call(api, "get_analysis_result", {"run_id": rejected})
    # only the payload fields: random call ids are hex and can contain "42"
    assert env["error"]["code"] == "result_rejected" and env["result"] is None \
        and "42" not in json.dumps({"result": env["result"], "error": env["error"]})
    assert call(api, "export_analysis", {"run_id": rejected, "format": "json"})["error"]["code"] == "result_rejected"
    clar = call(api, "get_analysis_result", {"run_id": refused})
    assert clar["ok"] and clar["result"]["outcome"] == "clarification" and "kpis" not in clar["result"]
    assert call(api, "get_analysis_result", {"run_id": running})["error"]["code"] == "not_ready"
    review = call(api, "get_analysis_review", {"run_id": rejected})["result"]
    assert review == {"run_id": rejected, "verdict": "REJECTED", "checks": [{"id": "c1", "passed": False}]}


# ---------- G08 export and output caps ----------

def test_g08_export_caps_rows_and_neutralizes_formulas(api, settings):
    big = _persisted(settings, "run_20260101_000002_0001", rows=250)
    rows = call(api, "export_analysis", {"run_id": big, "format": "json"})["result"]
    assert len(rows["rows"]) == 200 and rows["truncated"] is True
    csv_ = call(api, "export_analysis", {"run_id": big, "format": "csv"})["result"]
    lines = csv_["content"].splitlines()
    assert lines[0] == "category,revenue" and len(lines) == 201 and lines[1].startswith("'=HYPERLINK")
    result = call(api, "get_analysis_result", {"run_id": big})["result"]
    assert len(result["table"]["rows"]) == 200 and len(result["chart"]["points"]) == 200 and result["truncated"]


def test_g08_guard_scrubs_secrets_and_caps_bytes():
    out, rows = core.guard({"dsn": "x", "nested": [{"password": "p", "ok": "postgresql://u:pw@h:1/d"}],
                            "rows": [{"v": "a" * 1000}] * 100}, {**core.DEFAULT_LIMITS, "max_result_bytes": 20_000})
    assert "dsn" not in out and out["nested"] == [{"ok": core.REDACTED}]
    assert out["truncated"] is True and rows == len(out["rows"]) < 100 and len(json.dumps(out)) <= 20_000


# ---------- G09 / G10 / G11 limits ----------

def test_g09_rate_limit_per_principal(api):
    codes = [call(api, "list_metrics", as_="catalog_reader")["error"] for _ in range(31)]
    assert codes[:30] == [None] * 30 and codes[30]["code"] == "rate_limited"
    assert call(api, "list_metrics")["ok"]  # another principal is unaffected


def test_g10_concurrency_and_hourly_run_limits(api, monkeypatch):
    gw = _gw(api)
    busy = RunInfo(run_id="run_20260101_000000_cccc", mode="analytics", project_name="a", status="running",
                   created_at=datetime.now(timezone.utc), origin={"channel": "mcp", "principal": "analyst_agent"})
    monkeypatch.setattr(gw.runs, "active", lambda: [busy, busy])
    monkeypatch.setattr(RunService, "start", lambda *a, **k: pytest.fail("RunService reached"))
    args = {"question": REFUSED, "source": "pg_commerce", "wait_seconds": 0}
    assert call(api, "run_analysis", args)["error"]["code"] == "limit_exceeded"
    monkeypatch.setattr(gw.runs, "active", lambda: [])
    gw.policy["analyst_agent"]["limits"]["runs_per_hour"] = 0
    assert call(api, "run_analysis", args)["error"]["code"] == "limit_exceeded"


def test_g11_tool_timeout(api, monkeypatch):
    monkeypatch.setitem(TOOLS["list_metrics"], "timeout_s", 0.1)
    monkeypatch.setattr(tools, "list_metrics", lambda *a: time.sleep(1) or {})
    env = call(api, "list_metrics")
    assert env["error"]["code"] == "timeout" and env["decision"] == "allow" and env["ok"] is False


def test_g11_internal_errors_do_not_leak(api, monkeypatch):
    def boom(*a):
        raise RuntimeError("postgresql://u:s3cret@h/db exploded")

    monkeypatch.setattr(tools, "list_metrics", boom)
    env = call(api, "list_metrics")
    assert env["error"] == {"code": "internal_error", "message": "internal error"} and "s3cret" not in json.dumps(env)


# ---------- G13 / G14 audit ----------

def test_g14_audit_records_every_call_without_arguments_or_tokens(api, settings):
    call(api, "run_analysis", {"question": REFUSED, "source": "pg_commerce", "wait_seconds": 20})
    call(api, "drop_database", as_="noaccess_agent")
    api.post("/api/gateway/call", json={"tool": "list_metrics"}, headers={"Authorization": "Bearer nope"})
    records = _gw(api).read_audit()
    assert [r["decision"] for r in records] == ["allow", "deny", "deny"]
    first = records[0]
    assert set(first) >= {"call_id", "ts", "correlation_id", "principal", "client", "tool", "source", "decision",
                          "reason", "status", "error_code", "duration_ms", "run_id", "result_rows", "args_digest"}
    assert first["run_id"] and first["source"] == "pg_commerce" and first["question_len"] == len(REFUSED)
    assert records[2]["principal"] is None and records[2]["error_code"] == "unauthenticated"
    text = (settings.workspace_dir / "gateway" / "audit.jsonl").read_text(encoding="utf-8")
    assert "CPF" not in text  # the question itself is never stored
    _assert_no_tokens(settings, text)


def _assert_no_tokens(settings, *texts):
    secrets_ = [p.read_text(encoding="utf-8") for p in (settings.gateway_state_dir / "tokens").glob("*.token")]
    assert secrets_
    run_files = [p.read_text(encoding="utf-8", errors="ignore") for p in settings.workspace_dir.rglob("*") if p.is_file()]
    for token in secrets_:
        for text in (*texts, *run_files):
            assert token not in text


# ---------- G15 / B01 / B02 authentication ----------

PROTECTED = ["/api/runs", "/api/runs/run_20260101_000000_abcd", "/api/runs/run_20260101_000000_abcd/events",
             "/api/runs/run_20260101_000000_abcd/stream", "/api/runs/run_20260101_000000_abcd/artifacts/x.json",
             "/api/analytics/sources", "/api/analytics/catalog", "/api/graph", "/api/gateway/tools",
             "/api/gateway/overview", "/api/gateway/audit", "/api/session"]


def test_b01_every_api_route_needs_a_principal(api, settings):
    from fastapi.testclient import TestClient

    anon = TestClient(api.app)
    for path in PROTECTED:
        r = anon.get(path)
        assert r.status_code == 401 and r.json() == {"detail": {"code": "unauthenticated"}}, path
    assert anon.post("/api/runs", json={"mode": "demo"}).status_code == 401
    assert anon.post("/api/gateway/call", json={"tool": "list_metrics"}).status_code == 401
    for bad in ("Bearer nope", "Basic abc", "Bearer ", gateway_token(settings)):  # raw token without scheme too
        assert anon.get("/api/gateway/tools", headers={"Authorization": bad}).status_code == 401
    assert anon.get("/health").status_code == 200
    # an agent token never works on the legacy routes (B02)
    for path in ("/api/runs", "/api/analytics/sources", "/api/graph", "/api/gateway/overview", "/api/gateway/audit"):
        r = anon.get(path, headers=api.agent["analyst_agent"])
        assert r.status_code == 403 and r.json() == {"detail": {"code": "operator_only"}}, path
    assert anon.post("/api/runs", json={"mode": "demo"}, headers=api.agent["analyst_agent"]).status_code == 403


def test_g15_expired_token_and_identity_from_token_only(api, settings):
    path = settings.gateway_state_dir / "principals.json"
    entries = json.loads(path.read_text(encoding="utf-8"))
    entries["catalog_reader"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    path.write_text(json.dumps(entries), encoding="utf-8")
    r = api.get("/api/gateway/tools", headers=api.agent["catalog_reader"])
    assert r.status_code == 401 and r.json() == {"detail": {"code": "token_expired"}}
    env = api.post("/api/gateway/call", json={"tool": "list_metrics", "arguments": {}, "principal": "operator"},
                   headers={**api.agent["analyst_agent"], "X-Principal": "operator"}).json()
    assert env["principal"] == "analyst_agent"


def test_g15_token_of_a_principal_missing_from_policy_is_refused(api, settings):
    token = gateway_token(settings, "ghost_agent")
    assert api.get("/api/gateway/tools", headers={"Authorization": f"Bearer {token}"}).status_code == 401


# ---------- G17 operator session ----------

def test_g17_session_cookie(api, settings):
    from fastapi.testclient import TestClient

    browser = TestClient(api.app)
    assert browser.post("/api/session", json={"token": "nope"}).status_code == 401
    agent = gateway_token(settings, "analyst_agent")
    assert browser.post("/api/session", json={"token": agent}).json() == {"detail": {"code": "operator_only"}}
    r = browser.post("/api/session", json={"token": gateway_token(settings)})
    assert r.status_code == 200 and r.json() == {"principal": "operator"}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie and "max-age=43200" in cookie
    assert gateway_token(settings) not in r.headers["set-cookie"]
    assert browser.get("/api/session").json() == {"principal": "operator"}
    assert browser.get("/api/runs").status_code == 200
    demo = {"mode": "demo"}
    assert browser.post("/api/runs", json=demo, headers={"Origin": "http://localhost:4000"}).status_code == 401
    assert browser.post("/api/runs", json=demo, headers={"Origin": "http://localhost:3000"}).status_code == 202
    assert browser.delete("/api/session").status_code == 200
    browser.cookies.set("datalab_session", r.cookies["datalab_session"])  # a closed session id is dead server-side
    assert browser.get("/api/runs").status_code == 401


def test_g17_cors_credentials_only_for_listed_origins(api):
    ok = api.options("/api/runs", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"})
    assert ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert ok.headers["access-control-allow-credentials"] == "true"
    evil = api.options("/api/runs", headers={"Origin": "http://evil.test", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in evil.headers


# ---------- G18 operator views ----------

def test_g18_overview_and_audit(api):
    call(api, "list_metrics")
    call(api, "list_metrics", as_="noaccess_agent")
    body = api.get("/api/gateway/overview").json()
    assert set(body) == {"stats", "servers", "tools", "principals", "policies", "models", "unity_gateway"}
    assert body["stats"]["calls"] == 2 and body["stats"]["allowed"] == 1 and body["stats"]["denied"] == 1
    assert body["stats"]["principals_observed"] == 2
    by_tool = {t["name"]: t for t in body["tools"]}
    assert by_tool["run_analysis"]["allowed_principals"] == ["analyst_agent", "operator"]
    by_id = {p["id"]: p for p in body["principals"]}
    assert by_id["analyst_agent"]["token_state"] == "active" and by_id["analyst_agent"]["run_scope"] == "own"
    models = body["models"]["providers"][0]["models"]
    assert [m["state"] for m in models] == ["configured", "configured"]  # llm_mode=off, parser off in tests
    assert not any(m["verified"] for m in models) and models[1]["experimental"]
    assert body["unity_gateway"]["state"] == "BLOCKED"
    audit = api.get("/api/gateway/audit?decision=deny").json()
    assert len(audit) == 1 and audit[0]["principal"] == "noaccess_agent"
    assert [r["principal"] for r in api.get("/api/gateway/audit?limit=5").json()] == ["noaccess_agent", "analyst_agent"]
    assert api.get("/api/gateway/audit?limit=501").status_code == 422
    assert "sha256" not in json.dumps(body)


def test_policy_file_is_deny_by_default(tmp_path):
    assert core.load_policy(tmp_path / "missing.yaml") == {}
    p = tmp_path / "p.yaml"
    p.write_text("principals:\n  x: {tools: [list_metrics, shell_exec], run_scope: root}\n", encoding="utf-8")
    assert core.load_policy(p)["x"]["tools"] == ["list_metrics"] and core.load_policy(p)["x"]["run_scope"] == "none"


# ---------- live: an approved answer end to end (needs the commerce test DB) ----------

@pytest.mark.commerce_db
@pytest.mark.skipif(not COMMERCE_DSN, reason="commerce test DB not configured: set DATALAB_COMMERCE_TEST_DSN")
def test_live_answered_run_through_the_gateway(api, settings):
    settings.commerce_dsn = SecretStr(COMMERCE_DSN)
    env = call(api, "run_analysis", {"question": "Receita por categoria em novembro de 2026", "source": "pg_commerce",
                                     "wait_seconds": 20})
    run_id = env["run_id"]
    if env["result"]["status"] == "running":
        _wait(api, run_id)
    result = call(api, "get_analysis_result", {"run_id": run_id})
    assert result["ok"] and result["result"]["review_verdict"] == "APPROVED" and result["result"]["table"]["rows"]
    csv_ = call(api, "export_analysis", {"run_id": run_id, "format": "csv"})["result"]["content"]
    assert csv_.splitlines()[0].startswith("category")
    text = json.dumps(result) + csv_
    assert "postgresql://" not in text and COMMERCE_DSN not in text
    _assert_no_tokens(settings, text)


def test_denied_calls_count_toward_the_rate_limit(settings):
    """Lead fix: probing forbidden tools is rate limited too (no free enumeration / audit flooding)."""
    from conftest import gateway_token

    from datalab.api.app import create_app
    from fastapi.testclient import TestClient

    with TestClient(create_app(settings)) as c:
        h = {"authorization": f"Bearer {gateway_token(settings, 'noaccess_agent')}"}
        codes = [c.post("/api/gateway/call", headers=h, json={"tool": "discover_sources", "arguments": {}})
                 .json()["error"]["code"] for _ in range(31)]
    assert codes[:30] == ["access_denied"] * 30 and codes[30] == "rate_limited"


def test_unauthenticated_audit_is_throttled_and_counted(settings):
    """Evaluator MEDIUM-3: unauthenticated attempts write at most 30 records/min per peer; the rest are counted."""
    from conftest import operator_client

    with operator_client(settings) as c:
        for _ in range(40):
            assert c.get("/api/gateway/tools", headers={"Authorization": "Bearer nope"}).status_code == 401
        rows = [r for r in c.app.state.gateway.read_audit() if r.get("principal") is None]
        assert len(rows) == 30
        c.app.state.gateway._windows.clear()  # next minute
        c.get("/api/gateway/tools", headers={"Authorization": "Bearer nope"})
        assert c.app.state.gateway.read_audit()[-1]["suppressed_before"] == 10


def test_body_limit_and_no_public_api_docs(settings):
    """Evaluator LOW-2 + note: bodies over 1 MiB are refused before parsing; no /docs or /openapi.json."""
    from conftest import operator_client

    with operator_client(settings) as c:
        big = c.post("/api/gateway/call", content=b"x" * (1024 * 1024 + 1), headers={"content-type": "application/json"})
        assert big.status_code == 413
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert c.get(path).status_code == 404


def test_playground_runs_are_labelled_playground_not_mcp(settings):
    """Reviewer MINOR: a run_analysis made with the operator's UI session (Tool Playground) is not an MCP run."""
    from conftest import gateway_token, operator_client

    with operator_client(settings) as c:
        sid = c.post("/api/session", json={"token": gateway_token(settings, "operator")}).cookies["datalab_session"]
        c.headers.pop("Authorization")
        c.cookies.set("datalab_session", sid)
        env = c.post("/api/gateway/call", headers={"origin": settings.cors_origins[0]},
                     json={"tool": "run_analysis", "arguments": {"question": "Por que a receita caiu?",
                                                                 "source": "pg_commerce", "wait_seconds": 0}}).json()
        assert env["ok"], env["error"]
        assert c.get(f"/api/runs/{env['run_id']}").json()["origin"]["channel"] == "playground"
        # an agent token cannot open a UI session at all
        r = c.post("/api/session", json={"token": gateway_token(settings, "analyst_agent")})
        assert r.status_code == 403 and r.json()["detail"]["code"] == "operator_only"
