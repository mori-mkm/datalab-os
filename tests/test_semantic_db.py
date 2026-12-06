"""ANALYTICS-003 engine against `datalab_commerce_test` (AC03 cross-DSN, AC10 SEMANTICS §4 oracle cases, AC12 e2e).

Each case runs the real graph (builder SQL + answer + verification SQL + review) and is compared with a plain-Python
oracle over `commerce_data.generate()` that applies eligibility, [start, end) months and a LITERAL authorized-region
list; it imports nothing from the semantic layer, builder, verification or answer modules.
Needs DATALAB_COMMERCE_TEST_DSN (and the admin DSN for the mutation/admin cases); otherwise skips.
Never print DSNs.
"""

from __future__ import annotations

import os

TEST_DSN = os.environ.get("DATALAB_COMMERCE_TEST_DSN")  # captured before anything loads the root .env
FIXTURE_TEST_DSN = os.environ.get("DATALAB_ANALYTICS_TEST_DSN")

import json
import time
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest
from pydantic import SecretStr

from datalab.analytics_db import executor
from datalab.analytics_db.bootstrap import load_admin_env
from datalab.analytics_db.commerce_data import generate

load_admin_env()
ADMIN_DSN = os.environ.get("DATALAB_ANALYTICS_ADMIN_DSN")
TEST_DB = "datalab_commerce_test"
AUTHORIZED = ("SP", "MG", "PR", "RS")  # literal on purpose (SEMANTICS §4a)

pytestmark = pytest.mark.skipif(not TEST_DSN, reason="commerce test DB not configured: set DATALAB_COMMERCE_TEST_DSN")
needs_admin = pytest.mark.skipif(not ADMIN_DSN, reason="admin DSN not configured (infra/analytics-db/.env)")

# ---------- independent oracle ----------

_DATA = generate()
_ORDERS = {o[0]: o for o in _DATA["orders"]}
_PRODUCTS = {p[0]: p for p in _DATA["products"]}
_CUSTOMERS = {c[0]: c for c in _DATA["customers"]}
LINES = [
    {"order": oid, "customer": _ORDERS[oid][2], "month": f"{_ORDERS[oid][1]:%Y-%m}", "region": _ORDERS[oid][3],
     "segment": _CUSTOMERS[_ORDERS[oid][2]][2], "category": _PRODUCTS[sku][2], "product": _PRODUCTS[sku][1],
     "qty": qty, "net": net}
    for oid, _line, sku, qty, _price, net in _DATA["order_items"]
    if _ORDERS[oid][4] == "completed" and _ORDERS[oid][3] in AUTHORIZED
]


def q2(v) -> str:
    return str(Decimal(v).quantize(Decimal("0.01"), ROUND_HALF_UP))


def value(metric: str, ls: list[dict]):
    if not ls:
        return None
    rev, orders = sum(x["net"] for x in ls), len({x["order"] for x in ls})
    return {"revenue": q2(rev), "orders": orders, "customers": len({x["customer"] for x in ls}),
            "items_sold": sum(x["qty"] for x in ls), "avg_ticket": q2(rev / orders)}[metric]


def oracle(metric: str, start: str, end: str, by: str | None = None, **filters) -> dict:
    groups: dict[str, list[dict]] = {}
    for x in LINES:
        if start <= x["month"] <= end and all(x[d] in v for d, v in filters.items()):
            groups.setdefault(x[by] if by else "total", []).append(x)
    if metric == "revenue_share":
        total = sum(x["net"] for ls in groups.values() for x in ls)
        return {k: q2(sum(x["net"] for x in ls) / total * 100) for k, ls in groups.items()}
    return {k: value(metric, ls) for k, ls in groups.items()}


def ranked(values: dict, limit: int = 10) -> list:
    return sorted(values, key=lambda k: (-Decimal(str(values[k])), k))[:limit]


# ---------- running the graph ----------

@pytest.fixture(scope="module")
def ask(tmp_path_factory):
    from datalab.config import Settings
    from datalab.services.run_service import RunService

    settings = Settings(workspace_dir=tmp_path_factory.mktemp("ws"), llm_mode="off", handoff_delay=0, demo_delay=0,
                        commerce_dsn=SecretStr(TEST_DSN))
    service = RunService(settings)

    def run(question: str) -> dict:
        info = service.run_sync("analytics", question=question, source="pg_commerce")
        out = {"info": info}
        for name in ("intent", "query", "answer", "verification", "review"):
            path = settings.workspace_dir / info.run_id / f"analytics_{name}.json"
            out[name] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        return out

    return run


def _verified(run: dict, metric: str, purpose: str = "answer") -> dict:
    rows = [q for q in run["verification"]["queries"] if q["purpose"] == purpose][0]["rows"]
    pick = lambda r: (q2(r[metric]) if isinstance(r[metric], str) else r[metric])  # noqa: E731
    return {r["key"]: pick(r) for r in rows if r["orders"]}


def _approved(run: dict) -> None:
    failed = [c["id"] for c in run["review"]["checks"] if not c["passed"]]
    assert (run["info"].status, run["review"]["verdict"], failed) == ("completed", "APPROVED", [])


VALUE_CASES = [  # (question, metric, start, end, filters)
    ("Qual foi a receita de outubro de 2026?", "revenue", "2026-10", "2026-10", {}),
    ("Quantos pedidos em novembro de 2026?", "orders", "2026-11", "2026-11", {}),
    ("Quantos clientes em janeiro de 2025?", "customers", "2025-01", "2025-01", {}),
    ("Qual o ticket médio de outubro de 2026?", "avg_ticket", "2026-10", "2026-10", {}),
    ("Itens vendidos em março de 2025", "items_sold", "2025-03", "2025-03", {}),
    ("Ticket médio em SP e MG de janeiro a março de 2026", "avg_ticket", "2026-01", "2026-03",
     {"region": ["SP", "MG"]}),
    ("Receita do segmento Corporativo na categoria Casa em 2025", "revenue", "2025-01", "2025-12",
     {"segment": ["Corporativo"], "category": ["Casa"]}),
]


@pytest.mark.parametrize(("question", "metric", "start", "end", "filters"), VALUE_CASES, ids=[c[0] for c in VALUE_CASES])
def test_value_matches_oracle_and_verification(ask, question, metric, start, end, filters):
    run = ask(question)
    _approved(run)
    expected = oracle(metric, start, end, **filters)["total"]
    assert run["answer"]["table"]["rows"][0][metric] == expected
    assert _verified(run, metric, "total") == {"total": expected}


BREAKDOWN_CASES = [  # (question, metric, dimension, start, end, limit)
    ("Receita por categoria em novembro de 2026", "revenue", "category", "2026-11", "2026-11", 10),
    ("Top 20 produtos por receita em 2025", "revenue", "product", "2025-01", "2025-12", 20),
    ("Receita por segmento em outubro de 2026", "revenue", "segment", "2026-10", "2026-10", 10),
    ("Receita por região em outubro de 2026", "revenue", "region", "2026-10", "2026-10", 10),
    ("Pedidos por categoria em novembro de 2026", "orders", "category", "2026-11", "2026-11", 10),
    ("Pedidos por segmento em 2025", "orders", "segment", "2025-01", "2025-12", 10),
    ("Pedidos por região em 2025", "orders", "region", "2025-01", "2025-12", 10),
    ("Clientes por categoria em novembro de 2026", "customers", "category", "2026-11", "2026-11", 10),
    ("Clientes por segmento em 2025", "customers", "segment", "2025-01", "2025-12", 10),
    ("Clientes por região em 2025", "customers", "region", "2025-01", "2025-12", 10),
    ("Ticket médio por segmento em 2025", "avg_ticket", "segment", "2025-01", "2025-12", 10),
    ("Ticket médio por região em outubro de 2026", "avg_ticket", "region", "2026-10", "2026-10", 10),
    ("Itens vendidos por categoria em 2025", "items_sold", "category", "2025-01", "2025-12", 10),
    ("Top 5 produtos por itens vendidos em novembro de 2026", "items_sold", "product", "2026-11", "2026-11", 5),
    ("Top 10 produtos por receita em junho de 2026", "revenue", "product", "2026-06", "2026-06", 10),  # planted tie
]


@pytest.mark.parametrize(("question", "metric", "dim", "start", "end", "limit"), BREAKDOWN_CASES,
                         ids=[c[0] for c in BREAKDOWN_CASES])
def test_breakdown_matches_oracle_and_verification(ask, question, metric, dim, start, end, limit):
    run = ask(question)
    _approved(run)
    expected = oracle(metric, start, end, by=dim)
    rows = run["answer"]["table"]["rows"]
    assert [r[dim] for r in rows] == ranked(expected, limit)
    assert {r[dim]: r[metric] for r in rows} == {k: expected[k] for k in ranked(expected, limit)}
    assert _verified(run, metric) == expected
    assert run["answer"]["truncated"] == (len(expected) > limit)
    total = oracle(metric, start, end)["total"]
    assert {k["id"]: k["value"] for k in run["answer"]["kpis"]}[f"{metric}_total"] == total
    if metric in ("orders", "customers") and dim == "category":  # non-additive: parts sum to more than the total
        assert sum(expected.values()) > total


def test_ranking_tie_is_broken_by_key(ask):
    expected = oracle("revenue", "2026-06", "2026-06", by="product")
    top = ranked(expected, 10)
    ties = [(a, b) for a, b in zip(top, top[1:]) if expected[a] == expected[b]]
    assert ties and all(a < b for a, b in ties)


SHARE_CASES = [("Participação na receita por categoria em 2025", "category", "2025-01", "2025-12"),
               ("Participação na receita por região em novembro de 2026", "region", "2026-11", "2026-11")]


@pytest.mark.parametrize(("question", "dim", "start", "end"), SHARE_CASES, ids=[c[0] for c in SHARE_CASES])
def test_share_matches_oracle_and_verification(ask, question, dim, start, end):
    run = ask(question)
    _approved(run)
    expected = oracle("revenue_share", start, end, by=dim)
    assert {r[dim]: r["revenue_share"] for r in run["answer"]["table"]["rows"]} == expected
    assert _verified(run, "revenue_share") == expected
    assert {k["id"]: k["value"] for k in run["answer"]["kpis"]}["revenue_total"] == oracle("revenue", start, end)["total"]


SERIES_CASES = [("Evolução mensal da receita em 2025", "revenue"), ("Pedidos por mês em 2025", "orders"),
                ("Clientes por mês em 2025", "customers"), ("Ticket médio por mês em 2025", "avg_ticket"),
                ("Itens vendidos por mês em 2025", "items_sold")]


@pytest.mark.parametrize(("question", "metric"), SERIES_CASES, ids=[c[0] for c in SERIES_CASES])
def test_series_matches_oracle_and_verification(ask, question, metric):
    run = ask(question)
    _approved(run)
    expected = oracle(metric, "2025-01", "2025-12", by="month")
    points = run["answer"]["chart"]["points"]
    assert run["answer"]["chart"]["type"] == "line" and len(points) == 12
    assert {p["label"]: p["value"] for p in points} == expected
    assert _verified(run, metric) == expected


COMPARE_CASES = [  # (question, metric, earlier, later); 2025-12 -> 2026-01 is a declining pair across the year
    ("Compare a receita de dezembro de 2025 e janeiro de 2026", "revenue", "2025-12", "2026-01"),
    ("Compare os pedidos de outubro e novembro de 2026", "orders", "2026-10", "2026-11"),
    ("Compare os clientes de dezembro de 2025 e janeiro de 2026", "customers", "2025-12", "2026-01"),
    ("Compare o ticket médio de outubro e novembro de 2026", "avg_ticket", "2026-10", "2026-11"),
    ("Compare os itens vendidos de outubro e novembro de 2026", "items_sold", "2026-10", "2026-11"),
]


@pytest.mark.parametrize(("question", "metric", "earlier", "later"), COMPARE_CASES, ids=[c[0] for c in COMPARE_CASES])
def test_compare_matches_oracle_and_verification(ask, question, metric, earlier, later):
    run = ask(question)
    _approved(run)
    e, la = oracle(metric, earlier, earlier)["total"], oracle(metric, later, later)["total"]
    kpis = {k["id"]: k["value"] for k in run["answer"]["kpis"]}
    diff = Decimal(str(la)) - Decimal(str(e))
    assert (kpis["earlier"], kpis["later"]) == (e, la)
    assert Decimal(str(kpis["delta_abs"])) == diff and kpis["delta_pct"] == q2(diff / Decimal(str(e)) * 100)
    assert _verified(run, metric) == {"earlier": e, "later": la}
    if metric == "revenue":
        assert diff < 0  # the declining pair


def test_edge_empty_filtered_month_is_no_data(ask):
    assert oracle("revenue", "2025-02", "2025-02", category=["Café"]) == {}
    run = ask("Receita da categoria Café em fevereiro de 2025")
    _approved(run)
    assert run["answer"]["outcome"] == "no_data" and run["answer"]["claims"] == [] and run["answer"]["kpis"] == []


def test_edge_zero_baseline_is_zero_denominator(ask):
    assert oracle("revenue", "2025-03", "2025-03", category=["Café"]) == {"total": "0.00"}
    run = ask("Compare a receita da categoria Café em março e abril de 2025")
    _approved(run)
    kpis = {k["id"]: k["value"] for k in run["answer"]["kpis"]}
    assert kpis["earlier"] == "0.00" and kpis["delta_pct"] is None and kpis["delta_abs"] == kpis["later"]
    assert any("zero_denominator" in text for text in run["answer"]["limitations"])


def test_edge_denied_region_is_refused_before_any_query(ask):
    run = ask("Receita do RJ em outubro de 2026")
    assert run["intent"]["outcome"] == "forbidden" and run["query"] is None and run["verification"] is None


# ---------- AC03 cross-DSN: wrong role for the profile fails closed ----------

def _sanitized(message: str, dsn: str) -> None:
    from psycopg.conninfo import conninfo_to_dict

    for part in conninfo_to_dict(dsn).values():
        if part and len(str(part)) > 3:
            assert str(part) not in message


def test_commerce_dsn_with_fixture_profile_is_unsafe_role():
    for call in (lambda: executor._run(TEST_DSN, executor.PROFILE, "SELECT 1", {}),
                 lambda: executor.run_template(TEST_DSN, "monthly_revenue",
                                               {"start": date(2026, 10, 1), "end": date(2026, 11, 1)}),
                 lambda: executor.catalog(TEST_DSN)):
        with pytest.raises(executor.AnalyticsDbError) as exc:
            call()
        assert exc.value.code == "unsafe_role"
        _sanitized(str(exc.value), TEST_DSN)


@pytest.mark.skipif(not FIXTURE_TEST_DSN, reason="fixture test DSN not configured")
def test_fixture_dsn_with_commerce_profile_is_unsafe_role():
    with pytest.raises(executor.AnalyticsDbError) as exc:
        executor._run(FIXTURE_TEST_DSN, executor.COMMERCE_PROFILE, "SELECT 1", {})
    assert exc.value.code == "unsafe_role"
    _sanitized(str(exc.value), FIXTURE_TEST_DSN)


@needs_admin
def test_admin_dsn_on_commerce_is_unsafe_role():
    from psycopg.conninfo import make_conninfo

    admin = make_conninfo(ADMIN_DSN, dbname=TEST_DB)
    with pytest.raises(executor.AnalyticsDbError) as exc:
        executor._run(admin, executor.COMMERCE_PROFILE, "SELECT 1", {})
    assert exc.value.code == "unsafe_role"
    _sanitized(str(exc.value), admin)


def test_commerce_session_is_read_only_with_timeout():
    rec = executor._run(TEST_DSN, executor.COMMERCE_PROFILE,
                        "SELECT current_setting('transaction_read_only') AS ro,"
                        " current_setting('statement_timeout') AS t", {}, timeout_ms=1500)
    assert rec["rows"] == [{"ro": "on", "t": "1500ms"}] and rec["current_user"] == "datalab_commerce_analyst"
    for sql in ("SELECT * FROM commerce.orders", "SELECT tax_id FROM analytics_commerce.customers"):
        with pytest.raises(executor.AnalyticsDbError) as exc:
            executor._run(TEST_DSN, executor.COMMERCE_PROFILE, sql, {}, limit=1)
        assert exc.value.code == "query_failed"


# ---------- §4(c) mutation through the whole run (test DB only, restored) ----------

@needs_admin
def test_mutation_cancel_one_order_changes_the_answer(ask):
    import psycopg
    from psycopg.conninfo import make_conninfo

    oid = next(x["order"] for x in LINES if x["month"] == "2026-10")
    order_revenue = sum(x["net"] for x in LINES if x["order"] == oid)
    before = Decimal(oracle("revenue", "2026-10", "2026-10")["total"])
    with psycopg.connect(make_conninfo(ADMIN_DSN, dbname=TEST_DB), autocommit=True) as admin:
        try:
            admin.execute("UPDATE commerce.orders SET status = 'cancelled' WHERE order_id = %s", [oid])
            run = ask("Qual foi a receita de outubro de 2026?")
            _approved(run)
            assert Decimal(run["answer"]["table"]["rows"][0]["revenue"]) == before - order_revenue
        finally:
            admin.execute("UPDATE commerce.orders SET status = 'completed' WHERE order_id = %s", [oid])
    assert ask("Qual foi a receita de outubro de 2026?")["answer"]["table"]["rows"][0]["revenue"] == q2(before)


# ---------- AC12 API end to end ----------

def test_api_commerce_run_catalog_and_preview(tmp_path):
    from fastapi.testclient import TestClient

    from datalab.api.app import create_app
    from datalab.config import Settings

    settings = Settings(workspace_dir=tmp_path / "ws", llm_mode="off", handoff_delay=0, demo_delay=0,
                        commerce_dsn=SecretStr(TEST_DSN))
    with TestClient(create_app(settings)) as client:
        info = client.post("/api/runs", json={"mode": "analytics", "source": "pg_commerce",
                                              "question": "Receita por categoria em novembro de 2026"}).json()
        deadline = time.time() + 60
        while client.get(f"/api/runs/{info['run_id']}").json()["status"] in ("waiting", "running"):
            assert time.time() < deadline
            time.sleep(0.05)
        done = client.get(f"/api/runs/{info['run_id']}").json()
        assert (done["status"], done["review_verdict"], done["source"]) == ("completed", "APPROVED", "pg_commerce")
        assert set(done["artifacts"]) == {"analytics_intent.json", "analytics_query.json", "analytics_answer.json",
                                          "analytics_verification.json", "analytics_review.json"}
        query = client.get(f"/api/runs/{info['run_id']}/artifacts/analytics_query.json").json()
        ver = client.get(f"/api/runs/{info['run_id']}/artifacts/analytics_verification.json").json()
        for body in (query, ver):
            assert set(body) == {"source", "profile", "current_user", "queries"}
            assert body["current_user"] == "datalab_commerce_analyst"
            assert set(body["queries"][0]) == {"purpose", "sql", "params", "sources", "columns", "rows", "row_count",
                                               "truncated", "duration_ms"}
        assert query["queries"][0]["sql"] != ver["queries"][0]["sql"]

        cat = client.get("/api/analytics/catalog?source=pg_commerce").json()
        assert cat["available"] and cat["observed"]["current_user"] == "datalab_commerce_analyst"
        assert sorted(r["name"] for r in cat["resources"]) == sorted(executor.COMMERCE_PROFILE["resources"])
        assert all(e["passed"] for e in cat["enforcement"])
        assert not any(c["name"] == "tax_id" for r in cat["resources"] for c in r["columns"])
        preview = client.get("/api/analytics/preview/analytics_commerce.orders?source=pg_commerce").json()
        assert preview["available"] and preview["row_count"] == 20 and preview["truncated"]
        assert {r["region"] for r in preview["rows"]} <= set(AUTHORIZED)


@pytest.mark.parametrize(("fragment", "bad", "question"), [
    ("orders", "COUNT(o.order_id)", "Qual o ticket médio de outubro de 2026?"),  # join duplication / denominator
    ("revenue", "SUM(i.unit_price)", "Qual foi a receita de outubro de 2026?"),  # wrong metric formula
])
def test_broken_builder_fragment_is_rejected_by_verification(ask, monkeypatch, fragment, bad, question):
    from datalab.analytics_db import query_builder

    monkeypatch.setitem(query_builder._MEASURE, fragment, bad)
    run = ask(question)
    failed = {c["id"] for c in run["review"]["checks"] if not c["passed"]}
    assert run["info"].status == "rejected" and "verification_match" in failed and "sql_provenance" not in failed


def test_broken_status_fragment_is_rejected_by_verification(ask, monkeypatch):
    from datalab.analytics_db import query_builder

    monkeypatch.setattr(query_builder, "_ELIGIBLE", " WHERE o.status IN ('completed', 'cancelled')")
    run = ask("Quantos pedidos em outubro de 2026?")
    assert run["info"].status == "rejected"
    assert "verification_match" in {c["id"] for c in run["review"]["checks"] if not c["passed"]}


def _lead_questions() -> list[str]:
    from test_semantic_intent import LEAD

    return [q for q, _ in LEAD]


@pytest.mark.parametrize("question", _lead_questions())
def test_lead_example_questions_are_approved_on_real_data(ask, question):
    run = ask(question)
    _approved(run)
    assert run["answer"]["outcome"] == "answered"


@pytest.mark.parametrize("question", ["Por que a receita caiu em janeiro de 2026?",
                                      "Qual o motivo da queda da receita em janeiro de 2026?"])
def test_causal_questions_are_refused_before_any_query(ask, question):
    run = ask(question)
    assert (run["intent"]["outcome"], run["intent"]["reason"]) == ("unsupported", "causal_question")
    assert run["query"] is None and run["answer"]["outcome"] == "unsupported"



def test_f1_compare_per_side_members_never_runs_a_query(ask):
    run = ask("compare receita de SP em outubro de 2026 com MG em novembro de 2026")
    assert run["intent"]["reason"] == "compare_members_unsupported" and run["query"] is None
