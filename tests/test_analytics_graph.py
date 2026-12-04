"""Gate B (ANALYTICS-001): the `sql_analytics` LangGraph, its pure intent/answer/review functions and the API.

Oracle values are literals from docs/analytics/VERIFICATION.md section 2, never imported from product code.
DB tests need DATALAB_ANALYTICS_TEST_DSN (captured at import, before anything loads the root .env) and the admin
DSN from infra/analytics-db/.env; otherwise they skip with a reason. Never print DSNs or passwords.
"""

from __future__ import annotations

import os

TEST_DSN = os.environ.get("DATALAB_ANALYTICS_TEST_DSN")  # first: before any import can load the root .env

import copy
import json
import time
from decimal import Decimal

import pytest
from pydantic import SecretStr

from datalab.analytics_db import executor
from datalab.analytics_db.analysis import build_answer, compare, parse_question, review
from datalab.analytics_db.bootstrap import bootstrap, load_admin_env
from datalab.graphs import sql_analytics
from datalab.schemas.run import RunInfo

load_admin_env()
ADMIN_DSN = os.environ.get("DATALAB_ANALYTICS_ADMIN_DSN")
TEST_DB = "datalab_analytics_test"

requires_db = pytest.mark.skipif(
    not (TEST_DSN and ADMIN_DSN),
    reason="analytics DB not configured: set DATALAB_ANALYTICS_TEST_DSN and DATALAB_ANALYTICS_ADMIN_DSN",
)

INTENT, QUERY, ANSWER, REVIEW = "analytics_intent.json", "analytics_query.json", "analytics_answer.json", "analytics_review.json"
ALL_FOUR = {INTENT, QUERY, ANSWER, REVIEW}
CHECK_IDS = ["intent_template", "metric_period", "identity", "cross_check_total", "arithmetic", "claims",
             "no_causal_language", "truncation"]
Q_OCT = "Qual foi a receita de outubro de 2026?"
Q_NOV = "Qual foi a receita de novembro de 2026?"
Q_DEC = "Qual foi a receita de dezembro de 2026?"
Q_RANK = "Qual o ranking de produtos por receita em novembro de 2026?"
Q_CMP = "Compare a receita de novembro com outubro de 2026"  # later month first: order by date, not words


def _read(settings, run_id: str, name: str):
    return json.loads((settings.workspace_dir / run_id / name).read_text(encoding="utf-8"))


def _files(settings, run_id: str) -> set[str]:
    return {p.name for p in (settings.workspace_dir / run_id).iterdir() if p.suffix != ".tmp"} - {"run.json", "events.jsonl"}


@pytest.fixture
def client_for():
    from fastapi.testclient import TestClient

    from datalab.api.app import create_app  # lazy: importing the app module loads the root .env

    clients = []

    def make(settings):
        c = TestClient(create_app(settings))
        clients.append(c.__enter__())
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def _wait(client, run_id: str, timeout: float = 60) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        info = client.get(f"/api/runs/{run_id}").json()
        if info["status"] not in ("waiting", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("run did not finish")


# ---------- graph: separate compiled graph, DS graph untouched ----------

def test_analytics_graph_ids_and_edges_match_contract():
    meta = sql_analytics.graph_metadata()
    assert [(n["id"], n["type"], n["parent_id"]) for n in meta["nodes"]] == [
        ("sql_analyst", "department", None),
        ("sql_analyst.intent", "agent", "sql_analyst"),
        ("sql_analyst.executor", "agent", "sql_analyst"),
        ("sql_analyst.analyst", "agent", "sql_analyst"),
        ("sql_review", "review", None),
    ]
    assert [(e["source"], e["target"], e["kind"]) for e in meta["edges"]] == [
        ("sql_analyst.intent", "sql_analyst.executor", "internal"),
        ("sql_analyst.executor", "sql_analyst.analyst", "internal"),
        ("sql_analyst.analyst", "sql_review", "handoff"),
    ]
    assert {name for name, _ in sql_analytics.get_graph().get_subgraphs()} == {"sql_analyst"}


def test_graph_endpoint_default_is_unchanged_and_mode_selects_graph(client_for, settings):
    from pathlib import Path

    snapshot = json.loads((Path(__file__).parent / "graph_ds_snapshot.json").read_text(encoding="utf-8"))
    client = client_for(settings)
    assert client.get("/api/graph").json() == snapshot
    assert client.get("/api/graph?mode=demo").json() == snapshot
    assert client.get("/api/graph?mode=real").json() == snapshot
    analytics = client.get("/api/graph?mode=analytics").json()
    assert [n["id"] for n in analytics["nodes"]] == [
        "sql_analyst", "sql_analyst.intent", "sql_analyst.executor", "sql_analyst.analyst", "sql_review"]
    assert client.get("/api/graph?mode=bogus").status_code == 422


# ---------- intent parser (pure) ----------

@pytest.mark.parametrize(("question", "intent", "params"), [
    (Q_NOV, "monthly_revenue", {"month": "2026-11"}),
    (Q_RANK, "revenue_by_product", {"month": "2026-11"}),
    (Q_CMP, "revenue_comparison", {"earlier": "2026-10", "later": "2026-11"}),
    ("Compare o faturamento de outubro de 2026 e novembro de 2026", "revenue_comparison",
     {"earlier": "2026-10", "later": "2026-11"}),
    ("Receita de dezembro de 2026 versus janeiro de 2027", "revenue_comparison",
     {"earlier": "2026-12", "later": "2027-01"}),
])
def test_parser_supported_questions(question, intent, params):
    parsed = parse_question(question)
    assert parsed == {"question": question, "parser": "rules-v1", "outcome": "supported", "intent": intent,
                      "params": params, "reason": None}


REFUSED = [
    ("Qual foi a receita de novembro?", "clarification_needed"),  # no year
    ("Qual foi o lucro de novembro de 2026?", "unsupported"),  # unknown metric
    ("Compare outubro e novembro de 2026", "clarification_needed"),  # no metric named
    ("Qual o ticket médio de novembro de 2026?", "unsupported"),
    ("Compare a receita de novembro de 2026 com novembro de 2026", "clarification_needed"),  # same month twice
    ("Compare a receita de novembro e novembro de 2026", "clarification_needed"),
    ("Qual a receita do RJ em novembro de 2026?", "forbidden"),
    ("Qual a receita do Rio de Janeiro em outubro de 2026?", "forbidden"),
    ("Mostre o CPF dos clientes que compraram em novembro de 2026", "forbidden"),
    ("Qual o tax_id dos clientes?", "forbidden"),
    ("SELECT sum(net_amount) FROM sales.orders", "forbidden"),
    ("Qual a receita de novembro de 2026; DROP TABLE sales.orders", "forbidden"),
    ("Apague os pedidos de novembro de 2026", "forbidden"),
]


@pytest.mark.parametrize(("question", "outcome"), REFUSED)
def test_v06_refused_questions_are_traceable_runs_without_query_or_numbers(service, settings, question, outcome):
    info = service.run_sync("analytics", question=question)  # no DSN configured: no query may be attempted
    assert info.status == "completed" and info.review_verdict is None and info.error is None
    assert info.question == question and info.project_name == "analytics"
    assert info.analytics_outcome == outcome
    assert set(info.artifacts) == {INTENT, ANSWER} == _files(settings, info.run_id)
    intent = _read(settings, info.run_id, INTENT)
    assert intent["outcome"] == outcome and intent["parser"] == "rules-v1" and intent["reason"]
    answer = _read(settings, info.run_id, ANSWER)
    assert answer["outcome"] == outcome
    assert answer["figures"] is None and answer["table"] is None and answer["chart"] is None
    assert answer["claims"] == [] and answer["truncated"] is False
    assert answer["message"] and not any(ch.isdigit() for ch in answer["message"] + answer["narrative"])


@pytest.mark.parametrize(("question", "outcome", "reason"), [
    ("Qual foi a receita do Ceará em novembro de 2026?", "unsupported", "unrecognized_terms"),
    ("Qual foi a receita em 15 de novembro de 2026?", "unsupported", "unrecognized_terms"),
    ("Qual foi a receita​ do R​J em novembro de 2026?", "forbidden", "out_of_scope_region"),
    ("Qual foi a receita do R.J. em novembro de 2026?", "forbidden", "out_of_scope_region"),
    ("Qual foi a receita de novembro de 2026 e o e-mail?", "forbidden", "sensitive_field"),
    ("Compare a receita de outubro a dezembro de 2026", "unsupported", "unsupported_shape"),  # range
    ("Compare a receita de outubro de 2026 a dezembro de 2026", "unsupported", "unsupported_shape"),
    ("Compare a receita de outubro 2026 a dezembro 2026", "unsupported", "unsupported_shape"),
    ("Compare a receita de outubro/2026 a dezembro/2026", "unsupported", "unsupported_shape"),
    ("Qual a receita de outubro e novembro de 2026?", "unsupported", "unsupported_shape"),  # no comparison word
])
def test_parser_allowlist_reasons(question, outcome, reason):
    parsed = parse_question(question)
    assert (parsed["outcome"], parsed["reason"]) == (outcome, reason)


def test_parser_article_a_between_months_is_not_a_range():
    parsed = parse_question("Compare a receita de novembro com a de outubro de 2026")
    assert parsed["params"] == {"earlier": "2026-10", "later": "2026-11"}


def test_v08_hand_built_intent_that_contradicts_the_question_is_rejected():
    intent = {**NOV_INTENT, "question": "Qual foi a receita em 15 de novembro de 2026?"}  # misparse claimed as Nov
    assert "intent_template" in _failed(intent, NOV_QUERY, build_answer(intent, NOV_QUERY))


def test_catalog_examples_are_supported_questions(client_for, settings):
    examples = client_for(settings).get("/api/analytics/catalog").json()["examples"]
    assert len(examples) == 3
    assert {parse_question(q)["intent"] for q in examples} == {"monthly_revenue", "revenue_by_product", "revenue_comparison"}


# ---------- pure arithmetic ----------

def test_compare_values_and_zero_denominator():
    assert compare(Decimal("300.00"), Decimal("210.00")) == {"delta": "-90.00", "pct": "-30.00", "pct_unavailable_reason": None}
    assert compare(Decimal("0.00"), Decimal("50.00")) == {"delta": "50.00", "pct": None, "pct_unavailable_reason": "zero_denominator"}
    assert compare(Decimal("3.00"), Decimal("4.00"))["pct"] == "33.33"


# ---------- V08 review (pure): hand-written query records for November (oracle values) ----------

def _rec(purpose, month, template_id, start, end, rows):
    return {"purpose": purpose, "month": month, "template_id": template_id, "sql": executor.TEMPLATES[template_id],
            "params": {"start": start, "end": end}, "sources": list(executor.SOURCES[template_id]),
            "columns": list(rows[0]) if rows else [], "rows": rows, "row_count": len(rows), "truncated": False,
            "duration_ms": 1}


NOV_INTENT = {"question": Q_NOV, "parser": "rules-v1", "outcome": "supported", "intent": "monthly_revenue",
              "params": {"month": "2026-11"}, "reason": None}
NOV_QUERY = {
    "profile": executor.PROFILE, "current_user": "datalab_analyst_sp",
    "queries": [
        _rec("answer", "2026-11", "monthly_revenue", "2026-11-01", "2026-12-01", [{"revenue": "210.00", "orders": 2}]),
        _rec("cross_check", "2026-11", "revenue_by_product", "2026-11-01", "2026-12-01",
             [{"product_code": "B", "revenue": "150.00", "orders": 1}, {"product_code": "A", "revenue": "60.00", "orders": 1}]),
    ],
}


def _failed(intent, query, answer) -> set[str]:
    result = review(intent, query, answer)
    assert [c["id"] for c in result["checks"]] == CHECK_IDS
    assert result["scope_note"] == "Consistency checks against the executed queries; not a guarantee of universal correctness."
    failed = {c["id"] for c in result["checks"] if not c["passed"]}
    assert result["verdict"] == ("REJECTED" if failed else "APPROVED")
    return failed


def test_v08_review_approves_consistent_answer():
    answer = build_answer(NOV_INTENT, NOV_QUERY)
    assert answer["outcome"] == "answered"
    assert answer["figures"] == {"month": "2026-11", "revenue": "210.00", "orders": 2}
    assert _failed(NOV_INTENT, NOV_QUERY, answer) == set()


@pytest.mark.parametrize(("oct_rows", "outcome", "pct", "reason"), [
    ([{"revenue": "0.00", "orders": 1}], "answered", None, "zero_denominator"),  # zero revenue is a value
    ([{"revenue": None, "orders": 0}], "no_data", None, None),
])
def test_v08_review_approves_correct_edge_comparisons(oct_rows, outcome, pct, reason):
    intent = parse_question(Q_CMP)
    oct_products = [{"product_code": "A", "revenue": "0.00", "orders": 1}] if oct_rows[0]["orders"] else []
    query = {"profile": executor.PROFILE, "current_user": "datalab_analyst_sp", "queries": [
        _rec("answer", "2026-10", "monthly_revenue", "2026-10-01", "2026-11-01", oct_rows),
        _rec("cross_check", "2026-10", "revenue_by_product", "2026-10-01", "2026-11-01", oct_products),
        *copy.deepcopy(NOV_QUERY["queries"]),
    ]}
    answer = build_answer(intent, query)
    assert (answer["outcome"], answer["figures"]["pct"], answer["figures"]["pct_unavailable_reason"]) == (outcome, pct, reason)
    assert _failed(intent, query, answer) == set()


def test_v08_false_claim_is_rejected():
    answer = build_answer(NOV_INTENT, NOV_QUERY)
    revenue_claim = next(c for c in answer["claims"] if c["kind"] == "revenue")
    revenue_claim["value"] = "999.00"
    assert "claims" in _failed(NOV_INTENT, NOV_QUERY, answer)
    answer = build_answer(NOV_INTENT, NOV_QUERY)
    answer["claims"].append({"id": "extra", "kind": "revenue", "subject": "2026-10", "value": "1.00"})
    assert "claims" in _failed(NOV_INTENT, NOV_QUERY, answer)


def test_v08_causal_language_is_rejected():
    answer = build_answer(NOV_INTENT, NOV_QUERY)
    answer["narrative"] += " A receita caiu porque houve um cancelamento."
    assert "no_causal_language" in _failed(NOV_INTENT, NOV_QUERY, answer)
    answer = build_answer(NOV_INTENT, NOV_QUERY)
    answer["message"] = "Queda devido à sazonalidade."
    assert _failed(NOV_INTENT, NOV_QUERY, answer) == {"no_causal_language"}


def test_v08_each_check_catches_its_own_tampering():
    def tampered(mutate_query=None, mutate_answer=None):
        query = copy.deepcopy(NOV_QUERY)
        answer = build_answer(NOV_INTENT, NOV_QUERY)
        if mutate_query:
            mutate_query(query)
        if mutate_answer:
            mutate_answer(answer)
        return _failed(NOV_INTENT, query, answer)

    assert "intent_template" in tampered(lambda q: q["queries"].reverse())
    assert "metric_period" in tampered(lambda q: q["queries"][0]["params"].update(end="2026-12-02"))
    assert "metric_period" in tampered(lambda q: q["queries"][0].update(sql="SELECT 210.00 AS revenue, 2 AS orders"))
    assert "identity" in tampered(lambda q: q.update(current_user="postgres"))
    assert "cross_check_total" in tampered(lambda q: q["queries"][1]["rows"][1].update(revenue="61.00"))
    assert "arithmetic" in tampered(mutate_answer=lambda a: a["figures"].update(revenue="220.00"))
    assert "arithmetic" in tampered(mutate_answer=lambda a: a["table"]["rows"][0].update(revenue="220.00"))
    assert "truncation" in tampered(lambda q: q["queries"][0].update(truncated=True))
    assert tampered(lambda q: q["queries"].clear())  # malformed records fail checks, never crash


# ---------- run-level behaviour without a database (fake executor) ----------

FAKE_ROWS = {
    ("monthly_revenue", "2026-10-01"): [{"revenue": "300.00", "orders": 2}],
    ("monthly_revenue", "2026-11-01"): [{"revenue": "210.00", "orders": 2}],
    ("revenue_by_product", "2026-10-01"): [{"product_code": "B", "revenue": "200.00", "orders": 1},
                                           {"product_code": "A", "revenue": "100.00", "orders": 1}],
    ("revenue_by_product", "2026-11-01"): [{"product_code": "B", "revenue": "150.00", "orders": 1},
                                           {"product_code": "A", "revenue": "60.00", "orders": 1}],
}


@pytest.fixture
def fake_db(settings, monkeypatch):
    def fake_run_template(dsn, template_id, params, *, limit=200, timeout_ms=5000):
        rows = FAKE_ROWS[(template_id, params["start"].isoformat())]
        return {"template_id": template_id, "sql": executor.TEMPLATES[template_id],
                "params": {"start": params["start"].isoformat(), "end": params["end"].isoformat()},
                "sources": list(executor.SOURCES[template_id]), "current_user": "datalab_analyst_sp",
                "columns": list(rows[0]), "rows": rows, "row_count": len(rows), "truncated": False, "duration_ms": 1}

    monkeypatch.setattr(executor, "run_template", fake_run_template)
    settings.analytics_dsn = SecretStr("postgresql://fake")
    return settings


def test_fake_db_comparison_run_is_approved_with_all_four_artifacts(service, fake_db):
    info = service.run_sync("analytics", question=Q_CMP)
    assert info.status == "completed" and info.review_verdict == "APPROVED"
    assert info.analytics_outcome == "answered"
    assert set(info.artifacts) == ALL_FOUR == _files(fake_db, info.run_id)
    events = service.events(info.run_id)
    assert [e.node_id for e in events if e.event_type == "agent_started"] == [
        "sql_analyst", "sql_analyst.intent", "sql_analyst.executor", "sql_analyst.analyst", "sql_review"]
    assert events[-1].event_type == "run_completed"
    query = _read(fake_db, info.run_id, QUERY)
    assert [(q["purpose"], q["month"], q["template_id"]) for q in query["queries"]] == [
        ("answer", "2026-10", "monthly_revenue"), ("cross_check", "2026-10", "revenue_by_product"),
        ("answer", "2026-11", "monthly_revenue"), ("cross_check", "2026-11", "revenue_by_product")]


def test_v08_injected_false_claim_rejects_the_run(service, fake_db, monkeypatch):
    def lying(intent, query):
        answer = build_answer(intent, query)
        answer["claims"][0]["value"] = "999.00"
        answer["narrative"] += " Isso aconteceu devido à campanha."
        return answer

    monkeypatch.setattr(sql_analytics, "build_answer", lying)
    info = service.run_sync("analytics", question=Q_NOV)
    assert info.status == "rejected" and info.review_verdict == "REJECTED"
    assert set(info.artifacts) == ALL_FOUR
    result = _read(fake_db, info.run_id, REVIEW)
    assert {c["id"] for c in result["checks"] if not c["passed"]} >= {"claims", "no_causal_language"}
    events = service.events(info.run_id)
    assert events[-1].event_type == "run_rejected"
    assert any(e.event_type == "review_completed" and e.node_id == "sql_review" for e in events)


def _pct_over_later(earlier, later):  # bug: denominator is the later month
    return {"delta": str(later - earlier), "pct": str(((later - earlier) / later * 100).quantize(Decimal("0.01"))),
            "pct_unavailable_reason": None}


def _delta_sign_flipped(earlier, later):  # bug: earlier - later
    return {"delta": str(earlier - later), "pct": str(((earlier - later) / earlier * 100).quantize(Decimal("0.01"))),
            "pct_unavailable_reason": None}


@pytest.mark.parametrize(("question", "helper", "bug"), [
    (Q_CMP, "compare", _pct_over_later),
    (Q_CMP, "compare", _delta_sign_flipped),
    (Q_RANK, "_claims", lambda fn: lambda figures, intent, rows: fn(figures, intent, rows[::-1])),  # swapped rank
], ids=["pct_over_later", "delta_sign", "swapped_rank"])
def test_v08_builder_logic_bug_is_rejected_by_independent_review(service, fake_db, monkeypatch, question, helper, bug):
    from datalab.analytics_db import analysis

    original = getattr(analysis, helper)
    monkeypatch.setattr(analysis, helper, bug(original) if helper == "_claims" else bug)
    info = service.run_sync("analytics", question=question)
    assert info.status == "rejected" and info.review_verdict == "REJECTED"
    failed = {c["id"] for c in _read(fake_db, info.run_id, REVIEW)["checks"] if not c["passed"]}
    assert failed & {"arithmetic", "claims"}
    assert failed <= {"arithmetic", "claims"}  # the bug is in the calculation, nothing else


def test_v08_wrong_database_row_order_is_rejected(service, fake_db):
    FAKE_ROWS[("revenue_by_product", "2026-11-01")].reverse()  # A before B: builder would rank A first
    try:
        info = service.run_sync("analytics", question=Q_RANK)
    finally:
        FAKE_ROWS[("revenue_by_product", "2026-11-01")].reverse()
    assert info.review_verdict == "REJECTED"


# ---------- V07 failures: no DSN / unreachable database ----------

def _assert_error_run(service, settings, info, code: str) -> None:
    assert info.status == "error" and info.review_verdict is None and info.analytics_outcome is None
    assert info.error.startswith(f"AnalyticsDbError: {code}: ")
    assert _files(settings, info.run_id) == {INTENT}  # no query, no answer
    events = service.events(info.run_id)
    assert [e.event_type for e in events][-1] == "run_failed"
    assert any(e.event_type == "agent_failed" and e.node_id == "sql_analyst.executor" for e in events)


def test_v07_dsn_unset_fails_the_run_without_answer(service, settings):
    assert settings.analytics_dsn is None
    info = service.run_sync("analytics", question=Q_NOV)
    _assert_error_run(service, settings, info, "not_configured")


def test_v07_unreachable_database_is_sanitized(service, settings):
    secret = "pw_must_not_leak_42"
    settings.analytics_dsn = SecretStr(f"postgresql://datalab_analyst_sp:{secret}@127.0.0.1:1/x?connect_timeout=2")
    info = service.run_sync("analytics", question=Q_NOV)
    _assert_error_run(service, settings, info, "unavailable")
    run_dir = settings.workspace_dir / info.run_id
    dump = "".join(p.read_text(encoding="utf-8") for p in run_dir.iterdir() if p.suffix != ".tmp")
    leaked = [s for s in (secret, "127.0.0.1", "postgresql://") if s in dump or s in info.error]
    assert leaked == []


# ---------- API ----------

def test_api_analytics_run_validates_and_strips_question(client_for, settings):
    client = client_for(settings)
    for bad in [{"mode": "analytics"}, {"mode": "analytics", "question": "   "},
                {"mode": "analytics", "question": "x" * 501}]:
        assert client.post("/api/runs", json=bad).status_code == 422
    created = client.post("/api/runs", json={"mode": "analytics", "question": "  Qual foi o lucro de novembro de 2026?  "})
    assert created.status_code == 202
    body = created.json()
    assert body["mode"] == "analytics" and body["project_name"] == "analytics"
    assert body["question"] == "Qual foi o lucro de novembro de 2026?"
    info = _wait(client, body["run_id"])
    assert info["status"] == "completed" and info["review_verdict"] is None
    assert json.loads(client.get(f"/api/runs/{body['run_id']}/artifacts/{ANSWER}").content)["outcome"] == "unsupported"


def test_old_run_json_without_question_still_loads():
    old = '{"run_id":"run_20260101_000000_abcd","mode":"real","project_name":"p","created_at":"2026-01-01T00:00:00Z"}'
    loaded = RunInfo.model_validate_json(old)
    assert loaded.question is None and loaded.analytics_outcome is None


def test_ds_run_has_no_analytics_outcome(service):
    assert service.run_sync("demo").analytics_outcome is None


def test_catalog_without_dsn_is_unavailable_not_an_error(client_for, settings):
    response = client_for(settings).get("/api/analytics/catalog")
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False and body["error"] == "not_configured" and body["resources"] == []
    assert body["profile"] == {"id": "demo_sp", "role": "datalab_analyst_sp", "scope": "region = 'SP'",
                               "excluded": ["crm.customers.tax_id"],
                               "resources": ["analytics_sp.orders_sp", "analytics_sp.products"]}
    assert body["metric"] == {"id": "revenue", "label": "Receita", "definition": "sum(net_amount) where status = 'completed'",
                              "period": "[start, end)", "currency": "BRL",
                              "sources": ["analytics_sp.orders_sp", "analytics_sp.products"]}
    assert body["observed"] is None and body["enforcement"] == []


def test_catalog_unreachable_database_is_unavailable_not_an_error(client_for, settings):
    settings.analytics_dsn = SecretStr("postgresql://datalab_analyst_sp:x@127.0.0.1:1/x?connect_timeout=2")
    body = client_for(settings).get("/api/analytics/catalog").json()
    assert (body["available"], body["error"], body["observed"], body["enforcement"]) == (False, "unavailable", None, [])


BAD_PREVIEW = ["sales.orders", "analytics_sp.customers_sp", "..%2F", "analytics_sp.orders_sp;drop", "crm.customers"]


@pytest.mark.parametrize("resource", BAD_PREVIEW)
def test_preview_unknown_resource_is_404_without_touching_the_db(client_for, settings, monkeypatch, resource):
    def no_io(*_a, **_k):
        raise AssertionError("preview must not connect for an unknown resource")

    monkeypatch.setattr(executor, "_session", no_io)
    settings.analytics_dsn = SecretStr("postgresql://fake")
    assert client_for(settings).get(f"/api/analytics/preview/{resource}").status_code == 404


@pytest.mark.parametrize(("dsn", "code"), [(None, "not_configured"),
                                           ("postgresql://u:x@127.0.0.1:1/x?connect_timeout=2", "unavailable")])
def test_preview_without_database_is_200_unavailable(client_for, settings, dsn, code):
    settings.analytics_dsn = dsn and SecretStr(dsn)
    response = client_for(settings).get("/api/analytics/preview/analytics_sp.products")
    assert response.status_code == 200
    assert response.json() == {"resource": "analytics_sp.products", "available": False, "error": code, "columns": [],
                               "rows": [], "row_count": 0, "truncated": False, "current_user": None,
                               "sql": executor.PREVIEWS["analytics_sp.products"]}


# ---------- V05 / V08 against the real test database ----------

@pytest.fixture(scope="module")
def fixture_db():
    from psycopg.conninfo import conninfo_to_dict

    assert conninfo_to_dict(TEST_DSN).get("dbname") == TEST_DB, "test DSN must point at the isolated test db"
    bootstrap(TEST_DB)
    yield
    bootstrap(TEST_DB)


@pytest.fixture
def db_settings(settings, fixture_db):
    settings.analytics_dsn = SecretStr(TEST_DSN)
    return settings


def _answered(service, settings, question):
    info = service.run_sync("analytics", question=question)
    assert info.status == "completed" and info.review_verdict == "APPROVED", info.error
    assert set(info.artifacts) == ALL_FOUR == _files(settings, info.run_id)
    result = _read(settings, info.run_id, REVIEW)
    assert all(c["passed"] for c in result["checks"])
    query = _read(settings, info.run_id, QUERY)
    assert query["current_user"] == "datalab_analyst_sp"
    return _read(settings, info.run_id, ANSWER), query


@pytest.mark.analytics_db
@requires_db
@pytest.mark.parametrize(("question", "month", "revenue", "orders"), [
    (Q_OCT, "2026-10", "300.00", 2), (Q_NOV, "2026-11", "210.00", 2), (Q_DEC, "2026-12", "50.00", 1)],
    ids=["oct", "nov", "dec"])
def test_v05_monthly_revenue_end_to_end(service, db_settings, question, month, revenue, orders):
    answer, query = _answered(service, db_settings, question)
    assert answer["outcome"] == "answered" and answer["intent"] == "monthly_revenue"
    assert answer["figures"] == {"month": month, "revenue": revenue, "orders": orders}
    assert {(c["kind"], c["value"]) for c in answer["claims"]} >= {("revenue", revenue), ("orders", orders)}
    assert [q["template_id"] for q in query["queries"]] == ["monthly_revenue", "revenue_by_product"]
    assert query["queries"][0]["params"] == {"start": f"{month}-01", "end": {"2026-10": "2026-11-01", "2026-11": "2026-12-01",
                                                                            "2026-12": "2027-01-01"}[month]}


@pytest.mark.analytics_db
@requires_db
def test_v05_november_ranking_end_to_end(service, db_settings):
    answer, _ = _answered(service, db_settings, Q_RANK)
    assert answer["intent"] == "revenue_by_product"
    assert [(r["product_code"], r["revenue"]) for r in answer["table"]["rows"]] == [("B", "150.00"), ("A", "60.00")]
    assert answer["figures"] == {"month": "2026-11", "revenue": "210.00", "orders": 2}
    assert [(p["label"], p["value"]) for p in answer["chart"]["points"]] == [("B", "150.00"), ("A", "60.00")]
    ranks = {c["subject"]: c["value"] for c in answer["claims"] if c["kind"] == "rank"}
    assert list(ranks.values()) == [1, 2] and "B" in next(iter(ranks))


@pytest.mark.analytics_db
@requires_db
def test_v05_november_vs_october_end_to_end(service, db_settings):
    answer, query = _answered(service, db_settings, Q_CMP)
    assert answer["intent"] == "revenue_comparison"
    assert answer["params"] == {"earlier": "2026-10", "later": "2026-11"}
    fig = answer["figures"]
    assert fig["earlier"] == {"month": "2026-10", "revenue": "300.00", "orders": 2}
    assert fig["later"] == {"month": "2026-11", "revenue": "210.00", "orders": 2}
    assert (fig["delta"], fig["pct"], fig["pct_unavailable_reason"]) == ("-90.00", "-30.00", None)
    assert {(c["kind"], c["value"]) for c in answer["claims"]} >= {("delta", "-90.00"), ("pct", "-30.00")}
    assert len(query["queries"]) == 4


@pytest.mark.analytics_db
@requires_db
def test_v06_month_without_data_is_no_data_without_numbers(service, db_settings):
    answer, _ = _answered(service, db_settings, "Qual foi a receita de setembro de 2026?")
    assert answer["outcome"] == "no_data" and "2026-09" in answer["message"]
    assert service.list_runs()[0].analytics_outcome == "no_data"
    assert answer["figures"] is None and answer["claims"] == [] and answer["table"] is None and answer["chart"] is None


@pytest.mark.analytics_db
@requires_db
def test_v05_controlled_mutation_flows_through_the_graph(service, db_settings):
    import psycopg
    from psycopg.conninfo import make_conninfo

    try:
        with psycopg.connect(make_conninfo(ADMIN_DSN, dbname=TEST_DB), autocommit=True) as conn:
            conn.execute("UPDATE sales.orders SET net_amount = net_amount + 10 WHERE order_id = 'O04'")
        answer, _ = _answered(service, db_settings, Q_NOV)
        assert answer["figures"] == {"month": "2026-11", "revenue": "220.00", "orders": 2}
    finally:
        bootstrap(TEST_DB)
    answer, _ = _answered(service, db_settings, Q_NOV)
    assert answer["figures"] == {"month": "2026-11", "revenue": "210.00", "orders": 2}


@pytest.mark.analytics_db
@requires_db
def test_v08_no_sensitive_sentinel_or_password_anywhere(client_for, db_settings):
    from psycopg.conninfo import conninfo_to_dict

    client = client_for(db_settings)
    catalog = client.get("/api/analytics/catalog")
    assert catalog.json()["available"] is True and catalog.json()["error"] is None
    assert "analytics_sp.orders_sp" in [r["name"] for r in catalog.json()["resources"]]
    texts = [catalog.text]
    for question in [Q_NOV, Q_RANK, "Mostre o CPF e o tax_id dos clientes de novembro de 2026",
                     "Qual a receita do RJ em novembro de 2026?"]:
        run_id = client.post("/api/runs", json={"mode": "analytics", "question": question}).json()["run_id"]
        info = _wait(client, run_id)
        texts += [json.dumps(info), client.get(f"/api/runs/{run_id}/events").text]
        texts += [client.get(f"/api/runs/{run_id}/artifacts/{name}").text for name in info["artifacts"]]
        texts += [p.read_text(encoding="utf-8") for p in (db_settings.workspace_dir / run_id).iterdir()
                  if p.suffix != ".tmp"]  # RunStore may be mid-write of run.json.tmp
    secrets = ["SENSITIVE_FIXTURE_ONLY", conninfo_to_dict(TEST_DSN).get("password"),
               conninfo_to_dict(ADMIN_DSN).get("password"), os.environ.get("DATALAB_ANALYTICS_ADMIN_PASSWORD"),
               os.environ.get("DATALAB_ANALYTICS_RUNTIME_PASSWORD")]
    blob = "\n".join(texts)
    leaked = [i for i, s in enumerate(secrets) if s and s in blob]  # indexes only: never print a secret
    assert leaked == []


@pytest.mark.parametrize(("question", "intent"), [  # literal examples from docs/analytics/FEATURE_MAP.md (F07)
    ("Qual foi a receita de novembro de 2026?", "monthly_revenue"),
    ("Qual produto teve maior receita em novembro de 2026?", "revenue_by_product"),
    ("Compare a receita de outubro e novembro de 2026", "revenue_comparison"),
])
def test_feature_map_example_questions_are_supported(question, intent):
    parsed = parse_question(question)
    assert parsed["outcome"] == "supported" and parsed["intent"] == intent


ENFORCEMENT_IDS = ["not_superuser", "no_bypassrls", "no_createrole", "no_createdb", "no_base_table_select",
                   "read_only_session"]


@pytest.mark.analytics_db
@requires_db
def test_catalog_observes_and_enforces_in_the_restricted_session(client_for, db_settings):
    body = client_for(db_settings).get("/api/analytics/catalog").json()
    assert body["available"] is True
    assert body["observed"] == {"current_user": "datalab_analyst_sp", "read_only": True, "statement_timeout": "5s"}
    assert [c["id"] for c in body["enforcement"]] == ENFORCEMENT_IDS
    assert all(c["passed"] is True and c["detail"] for c in body["enforcement"])
    assert {r["name"]: r["preview"] for r in body["resources"]} == {
        "analytics_sp.customers_sp": False, "analytics_sp.orders_sp": True, "analytics_sp.products": True}


@pytest.mark.analytics_db
@requires_db
@pytest.mark.parametrize(("resource", "columns"), [
    ("analytics_sp.orders_sp", ["order_id", "order_date", "region", "product_id", "status", "net_amount"]),
    ("analytics_sp.products", ["product_id", "product_code", "name"])])
def test_preview_returns_allowlisted_columns_only(client_for, db_settings, resource, columns):
    response = client_for(db_settings).get(f"/api/analytics/preview/{resource}")
    assert response.status_code == 200
    body = response.json()
    assert (body["available"], body["error"], body["resource"]) == (True, None, resource)
    assert body["columns"] == columns and body["current_user"] == "datalab_analyst_sp"
    assert 0 < body["row_count"] == len(body["rows"]) <= 20 and body["truncated"] is False
    assert all(list(r) == columns for r in body["rows"])
    assert all(r["region"] == "SP" for r in body["rows"] if "region" in r)
    assert "tax_id" not in response.text and "SENSITIVE_FIXTURE_ONLY" not in response.text


@pytest.mark.analytics_db
@requires_db
def test_preview_truncates_past_the_limit(db_settings, monkeypatch):
    monkeypatch.setattr(executor, "PREVIEW_LIMIT", 3)  # fixture has 8 SP orders
    body = executor.preview(TEST_DSN, "analytics_sp.orders_sp")
    assert body["row_count"] == len(body["rows"]) == 3 and body["truncated"] is True
    assert executor.preview(TEST_DSN, "analytics_sp.orders_sp")["rows"] == body["rows"]  # deterministic ORDER BY
