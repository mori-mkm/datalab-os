"""ANALYTICS-003 (pure, no DB): query builder (AC09) and the independent review (AC11).

Rows are produced by a tiny in-memory engine below (plain Python over a hand-written sample), shaped like the
builder's and the verification SQL's result sets. Bugs are injected either into that engine (a "wrong SQL" that
still has the builder's text, as a broken fragment would) or into the artifacts; each must be REJECTED by its
named check.
"""

from __future__ import annotations

import copy
import json
import re
from decimal import ROUND_HALF_UP, Decimal

import pytest

from datalab.analytics_db import executor, query_builder, verification
from datalab.analytics_db.executor import COMMERCE_PROFILE, json_params
from datalab.analytics_db.intent import parse
from datalab.analytics_db.semantic import LIMITATION
from datalab.analytics_db.semantic_answer import build_answer
from datalab.analytics_db.semantic_review import review

CHECKS = ["intent_rederived", "intent_valid", "sql_provenance", "identity", "scope", "verification_match",
          "arithmetic", "ranking", "claims", "chart", "limitations", "wording", "truncation"]

# order, customer, month, region, segment, category, product, qty, net, status
LINES = [
    (1, 1, "2026-10", "SP", "Consumidor", "Casa", "Air Fryer Crocante", 1, "499.00", "completed"),
    (1, 1, "2026-10", "SP", "Consumidor", "Moda", "Boné Aba Curva", 2, "139.80", "completed"),
    (2, 2, "2026-10", "MG", "Corporativo", "Eletrônicos", "Tablet Nimbus 10", 2, "2598.00", "completed"),
    (3, 1, "2026-10", "SP", "Consumidor", "Casa", "Organizador Multiuso", 3, "149.70", "completed"),
    (4, 3, "2026-10", "SP", "Corporativo", "Moda", "Calça Jeans Reta", 1, "179.90", "completed"),
    (5, 2, "2026-10", "MG", "Corporativo", "Esportes", "Tapete de Yoga", 1, "99.90", "cancelled"),
    (6, 4, "2026-09", "MG", "Consumidor", "Casa", "Air Fryer Crocante", 1, "449.10", "completed"),
    (7, 1, "2026-09", "SP", "Consumidor", "Eletrônicos", "Fone Bluetooth Pulse", 1, "249.90", "completed"),
    (8, 3, "2026-11", "SP", "Corporativo", "Casa", "Jogo de Cama Casal", 2, "459.80", "completed"),
    (8, 3, "2026-11", "SP", "Corporativo", "Moda", "Calça Jeans Reta", 1, "179.90", "completed"),
    (9, 4, "2026-11", "MG", "Consumidor", "Moda", "Vestido Midi Floral", 1, "199.90", "completed"),
    (10, 2, "2026-11", "MG", "Corporativo", "Esportes", "Halteres 5kg Par", 4, "459.80", "completed"),  # ties Casa
    (11, 5, "2026-11", "SP", "Consumidor", "Eletrônicos", "Carregador Turbo 30W", 1, "89.90", "completed"),
]
FIELD = {"category": 5, "product": 6, "segment": 4, "region": 3, "month": 2}
Q2 = lambda v: str(Decimal(v).quantize(Decimal("0.01"), ROUND_HALF_UP))  # noqa: E731


def _next(month: str) -> str:
    y, m = int(month[:4]), int(month[5:])
    return f"{y + m // 12:04d}-{m % 12 + 1:02d}"


def _select(intent: dict, span: dict, bugs: set[str]) -> list[tuple]:
    end = _next(span["end"]) if "period_shift" in bugs else span["end"]
    out = []
    for ln in LINES:
        if ln[9] != "completed" and "include_cancelled" not in bugs:
            continue
        if not span["start"] <= ln[2] <= end:
            continue
        if "drop_filters" not in bugs and any(ln[FIELD[f["dimension"]]] not in f["values"] for f in intent["filters"]):
            continue
        out.append(ln)
    return out


def _measures(lines: list[tuple], bugs: set[str]) -> dict:
    orders = len(lines) if "lines_as_orders" in bugs else len({ln[0] for ln in lines})
    if "orders_by_customers" in bugs:
        orders = len({ln[1] for ln in lines})
    items = len(lines) if "items_as_lines" in bugs else sum(ln[7] for ln in lines)
    return {"revenue": str(sum(Decimal(ln[8]) for ln in lines)) if lines else None, "orders": orders,
            "customers": len({ln[1] for ln in lines}), "items_sold": items if lines else None}


def _groups(intent: dict, bugs: set[str]) -> dict[str, list[tuple]]:
    if intent["operation"] == "compare":
        return {side: _select(intent, intent["comparison"][side], bugs) for side in ("earlier", "later")}
    lines = _select(intent, intent["period"], bugs)
    out: dict[str, list[tuple]] = {}
    for ln in lines:
        out.setdefault(ln[FIELD[intent["dimension"]]], []).append(ln)
    return out


def _record(q: dict, rows: list[dict], truncated: bool) -> dict:
    return {"purpose": q["purpose"], "sql": q["sql"], "params": json_params(q["params"]),
            "sources": sorted(set(re.findall(r"analytics_commerce\.\w+", q["sql"]))),
            "columns": list(rows[0]) if rows else [], "rows": rows, "row_count": len(rows), "truncated": truncated,
            "duration_ms": 1}


def fake_query(intent: dict, bugs: set[str] = frozenset()) -> dict:
    needs = query_builder._NEEDS[intent["metric"]]
    records = []
    for q in query_builder.build(intent):
        if q["purpose"] == "total" or intent["operation"] == "total":
            m = _measures(_select(intent, intent["period"], bugs), bugs)
            records.append(_record(q, [{k: m[k] for k in needs}], False))
            continue
        rows = [{"key": k, **{n: _measures(v, bugs)[n] for n in needs}} for k, v in _groups(intent, bugs).items() if v]
        truncated = False
        if intent["operation"] in ("by_dimension", "share"):
            def rank(r):
                if intent["metric"] == "avg_ticket":
                    return Decimal(Q2(Decimal(r["revenue"]) / r["orders"]))
                return Decimal(str(r["revenue" if intent["metric"] == "revenue_share" else intent["metric"]]))
            sign = -1 if intent["order"] == "desc" else 1
            rows.sort(key=lambda r: (sign * rank(r), r["key"]))
            truncated, rows = len(rows) > intent["limit"], rows[:intent["limit"]]
        else:
            rows.sort(key=lambda r: r["key"])
        records.append(_record(q, rows, truncated))
    return {"source": "pg_commerce", "profile": COMMERCE_PROFILE, "current_user": COMMERCE_PROFILE["role"],
            "queries": records}


def _vrow(key: str, lines: list[tuple], total_rev: Decimal | None) -> dict:
    m = _measures(lines, set())
    rev = Decimal(m["revenue"]) if lines else None
    return {"key": key, "revenue": Q2(rev) if lines else None, "orders": m["orders"], "customers": m["customers"],
            "items_sold": m["items_sold"], "avg_ticket": Q2(rev / m["orders"]) if lines else None,
            "revenue_share": Q2(100 * rev / total_rev) if lines and total_rev else None}


def fake_verification(intent: dict) -> dict:
    records = []
    for q in verification.queries(intent):
        if q["purpose"] == "total":
            lines = _select(intent, intent["period"], set())
            total = sum(Decimal(ln[8]) for ln in lines) if lines else None
            rows = [_vrow("total", lines, total)]
        else:
            groups = {k: v for k, v in _groups(intent, set()).items() if v}
            total = sum((Decimal(ln[8]) for v in groups.values() for ln in v), Decimal(0))
            rows = [_vrow(k, groups[k], total) for k in sorted(groups)]
        records.append(_record(q, rows, False))
    return {"source": "pg_commerce", "profile": COMMERCE_PROFILE, "current_user": COMMERCE_PROFILE["role"],
            "queries": records}


def run(question: str, bugs: set[str] = frozenset(), intent: dict | None = None):
    intent = intent or parse(question)
    assert intent["outcome"] == "supported", intent["reason"]
    query = fake_query(intent, bugs)
    return intent, query, build_answer(intent, query), fake_verification(intent)


def failed(intent, query, answer, ver) -> set[str]:
    result = review(intent, query, answer, ver)
    assert [c["id"] for c in result["checks"]] == CHECKS
    return {c["id"] for c in result["checks"] if not c["passed"]}


APPROVED = [
    "Qual foi a receita de outubro de 2026?",
    "Ticket médio em SP em outubro de 2026",
    "Receita por categoria em novembro de 2026",
    "Top 2 produtos por receita em outubro de 2026",  # truncated, disclosed
    "Quais as 2 categorias com menor receita em outubro de 2026?",
    "Clientes por categoria em novembro de 2026",
    "Ticket médio por segmento em outubro de 2026",
    "Itens vendidos por produto na categoria Moda em outubro de 2026",
    "Evolução mensal da receita de setembro a novembro de 2026",
    "Clientes por mês de setembro a novembro de 2026",
    "Compare a receita de outubro e novembro de 2026",
    "Compare o ticket médio de setembro e outubro de 2026 em MG",
    "Participação na receita por região em outubro de 2026",
    "Participação na receita por categoria em novembro de 2026",
    "Receita da categoria Esportes em outubro de 2026",  # only a cancelled line: no_data
    "Compare a receita da categoria Esportes em outubro e novembro de 2026",  # one side no_data
]


@pytest.mark.parametrize("question", APPROVED)
def test_golden_questions_are_approved(question):
    assert failed(*run(question)) == set()


def test_truncation_and_ties_in_the_golden_sample():
    _, query, answer, _ = run("Top 2 produtos por receita em outubro de 2026")
    assert answer["truncated"] and LIMITATION["truncated"] in answer["limitations"]
    _, _, answer, _ = run("Receita por categoria em novembro de 2026")
    assert [r["category"] for r in answer["table"]["rows"][:2]] == ["Casa", "Esportes"]  # tie -> key asc
    _, _, answer, _ = run("Receita da categoria Esportes em outubro de 2026")
    assert answer["outcome"] == "no_data" and answer["claims"] == [] and answer["table"] is None


def test_answer_v2_shape_line_vs_bar_and_null_points():
    _, _, answer, _ = run("Evolução mensal da receita de setembro a novembro de 2026")
    assert set(answer) == {"version", "source", "outcome", "message", "clarification", "metric", "operation", "kpis",
                           "table", "chart", "claims", "narrative", "limitations", "truncated"}
    assert answer["chart"]["type"] == "line"
    _, _, answer, _ = run("Receita mensal de setembro a novembro de 2026 em MG")
    assert [p["value"] for p in answer["chart"]["points"]] == ["449.10", "2598.00", "659.70"]
    _, _, answer, _ = run("Compare a receita da categoria Esportes em outubro e novembro de 2026")
    assert answer["chart"]["type"] == "bar" and answer["chart"]["points"][0]["value"] is None
    assert {k["id"]: k["value"] for k in answer["kpis"]}["delta_pct"] is None
    assert LIMITATION["delta_no_data"] in answer["limitations"]


def _tamper(question: str, fn=None, bugs: set[str] = frozenset(), intent_fn=None):
    intent = parse(question)
    if intent_fn:
        intent = intent_fn(copy.deepcopy(intent))
    intent, query, answer, ver = run(question, bugs, intent)
    if fn:
        fn(intent, query, answer, ver)
    return failed(intent, query, answer, ver)


def _rebuild(intent, query, answer, _ver):
    answer.clear()
    answer.update(build_answer(intent, query))


def _set_rows(purpose: str, edit):
    def fn(intent, query, answer, ver):
        for q in query["queries"]:
            if q["purpose"] == purpose:
                edit(q)
        _rebuild(intent, query, answer, ver)
    return fn


def _share_over_top_n(intent, query, answer, ver):
    shown = sum(Decimal(r["revenue"]) for r in answer["table"]["rows"])
    for r in answer["table"]["rows"]:
        r["revenue_share"] = Q2(Decimal(r["revenue"]) / shown * 100)


def _sum_of_parts(intent, query, answer, ver):
    answer["kpis"][0]["value"] = sum(r["customers"] for r in answer["table"]["rows"])


def _reverse(intent, query, answer, ver):
    answer["table"]["rows"].reverse()


def _swap_tie(intent, query, answer, ver):
    rows = answer["table"]["rows"]
    rows[0], rows[1] = rows[1], rows[0]


def _renumber(intent, query, answer, ver):
    for c in answer["claims"]:
        if c["kind"] == "rank":
            c["value"] += 1
    answer["narrative"] = __import__("datalab.analytics_db.semantic_answer", fromlist=["x"]).narrate(
        answer["claims"], intent["metric"])


def _add_claim(subject: str, kind: str = "revenue", value="1.00"):
    def fn(intent, query, answer, ver):
        from datalab.analytics_db.semantic_answer import narrate

        answer["claims"].append({"id": f"{kind}:{subject}", "kind": kind, "subject": subject, "value": value})
        answer["narrative"] = narrate(answer["claims"], intent["metric"])
    return fn


def _narrative(extra: str):
    def fn(intent, query, answer, ver):
        answer["narrative"] += extra
    return fn


def _sql(old: str, new: str):
    def fn(intent, query, answer, ver):
        query["queries"][0]["sql"] = query["queries"][0]["sql"].replace(old, new)
    return fn


def _param(key: str, value):
    def fn(intent, query, answer, ver):
        query["queries"][0]["params"][key] = value
    return fn


def _hide_truncation(intent, query, answer, ver):
    answer["truncated"] = False
    answer["limitations"].remove(LIMITATION["truncated"])


def _line_chart(intent, query, answer, ver):
    answer["chart"]["type"] = "line"


def _bar_chart(intent, query, answer, ver):
    answer["chart"]["type"] = "bar"


def _drop_limitation(key: str):
    def fn(intent, query, answer, ver):
        answer["limitations"].remove(LIMITATION[key])
    return fn


def _user(intent, query, answer, ver):
    query["current_user"] = "datalab_analyst_sp"


def _filter(values: list[str] | None):
    def fn(intent):
        intent["filters"] = [] if values is None else [{"dimension": "region", "values": values}]
        return intent
    return fn


def _period(month: str):
    def fn(intent):
        intent["period"] = {"start": month, "end": month}
        return intent
    return fn


def _metric(metric: str):
    def fn(intent):
        intent["metric"] = metric
        return intent
    return fn


ADVERSARIAL = [  # (SEMANTICS §4 case, question, tamper kwargs, named check)
    ("wrong denominator: avg_ticket = revenue / customers", "Ticket médio em SP em outubro de 2026",
     {"bugs": {"orders_by_customers"}}, "verification_match"),
    ("wrong denominator: share over the top-N sum", "Top 2 produtos por receita em outubro de 2026",
     {"fn": None}, None),  # placeholder replaced below (share needs a share question)
    ("join duplication: COUNT(order_id) after joining items", "Quantos pedidos em outubro de 2026?",
     {"bugs": {"lines_as_orders"}}, "verification_match"),
    ("cancelled included (wrong SQL rows)", "Qual foi a receita de outubro de 2026?",
     {"bugs": {"include_cancelled"}}, "verification_match"),
    ("cancelled included (status filter edited in SQL)", "Qual foi a receita de outubro de 2026?",
     {"fn": _sql("o.status = 'completed'", "o.status IN ('completed', 'cancelled')")}, "sql_provenance"),
    ("period off-by-one: end bound shifted", "Qual foi a receita de outubro de 2026?",
     {"fn": _param("end", "2026-12-01")}, "sql_provenance"),
    ("period off-by-one: <= end (wrong rows)", "Qual foi a receita de outubro de 2026?",
     {"bugs": {"period_shift"}}, "verification_match"),
    ("period off-by-one: month shifted in the intent", "Qual foi a receita de outubro de 2026?",
     {"intent_fn": _period("2026-09")}, "intent_rederived"),
    ("inverted ranking: ascending order", "Receita por categoria em novembro de 2026", {"fn": _reverse}, "ranking"),
    ("inverted ranking: tie broken differently", "Receita por categoria em novembro de 2026", {"fn": _swap_tie},
     "ranking"),
    ("inverted ranking: ranks renumbered", "Receita por categoria em novembro de 2026", {"fn": _renumber}, "ranking"),
    ("duplicated customers: total = sum of per-category counts", "Clientes por categoria em novembro de 2026",
     {"fn": _sum_of_parts}, "verification_match"),
    ("wrong metric: items_sold = count of lines", "Itens vendidos em outubro de 2026",
     {"bugs": {"items_as_lines"}}, "verification_match"),
    ("wrong metric: revenue answered for an items question", "Itens vendidos em outubro de 2026",
     {"intent_fn": _metric("revenue")}, "intent_rederived"),
    ("ignored filter: absent from the intent", "Qual foi a receita em SP em outubro de 2026?",
     {"intent_fn": _filter(None)}, "intent_rederived"),
    ("ignored filter: absent from the SQL", "Qual foi a receita em SP em outubro de 2026?",
     {"fn": _sql(" AND o.region = ANY(%(region)s)", "")}, "sql_provenance"),
    ("ignored filter: wrong SQL rows", "Qual foi a receita em SP em outubro de 2026?",
     {"bugs": {"drop_filters"}}, "verification_match"),
    ("unauthorized region in the intent filter", "Qual foi a receita em SP em outubro de 2026?",
     {"intent_fn": _filter(["SP", "RJ"])}, "scope"),
    ("unauthorized region in a claim", "Receita por região em outubro de 2026",
     {"fn": _add_claim("2026-10 | Região RJ")}, "scope"),
    ("unsupported claim: member not in rows", "Top 2 produtos por receita em outubro de 2026",
     {"fn": _add_claim("2026-10 | Produto Corda de Pular")}, "claims"),
    ("unsupported claim: 'todas as categorias cresceram'", "Receita por categoria em novembro de 2026",
     {"fn": _narrative(" Todas as categorias cresceram.")}, "claims"),
    ("causal claim", "Compare a receita de outubro e novembro de 2026",
     {"fn": _narrative(" A receita caiu devido à sazonalidade.")}, "wording"),
    ("undisclosed truncation", "Top 2 produtos por receita em outubro de 2026", {"fn": _hide_truncation},
     "truncation"),
    ("line chart for a ranking", "Receita por categoria em novembro de 2026", {"fn": _line_chart}, "chart"),
    ("bar chart for a time series", "Evolução mensal da receita de setembro a novembro de 2026", {"fn": _bar_chart},
     "chart"),
    ("non-additivity not disclosed", "Clientes por categoria em novembro de 2026",
     {"fn": _drop_limitation("non_additive")}, "limitations"),
    ("another role ran the query", "Qual foi a receita de outubro de 2026?", {"fn": _user}, "identity"),
]
ADVERSARIAL[1] = ("wrong denominator: share over the top-N sum",
                  "Top 2 categorias por participação na receita em outubro de 2026", {"fn": _share_over_top_n},
                  "arithmetic")


@pytest.mark.parametrize(("case", "question", "tamper", "check"), ADVERSARIAL, ids=[a[0] for a in ADVERSARIAL])
def test_adversarial_case_is_rejected_by_its_named_check(case, question, tamper, check):
    assert check in _tamper(question, **tamper)


def test_llm_intent_never_reaches_the_review_and_a_dropped_filter_is_caught_anyway():
    question = "Me fala a receita que entrou em SP em outubro de 2026"
    good = {"metric": "revenue", "operation": "total", "dimension": None,
            "period": {"start": "2026-10", "end": "2026-10"}, "comparison": None, "grain": None,
            "filters": [{"dimension": "region", "values": ["SP"]}], "order": None, "limit": None}

    class Fake:
        name = "ollama:fake"

        def available(self):
            return True

        def generate(self, _prompt, json_format=False):
            return json.dumps({**good, "filters": []})

    suggested = parse(question, llm=Fake())
    assert (suggested["outcome"], suggested["reason"]) == ("clarification_needed", "llm_suggestion")
    assert "SP" not in suggested["clarification"]["options"][0]  # the drop is visible in the suggestion
    # defence in depth: had such an intent been attached to the original question, the review rejects it
    forged = {**parse("Qual foi a receita de outubro de 2026?"), "question": question}
    assert "intent_rederived" in failed(*run(question, intent=forged))


def test_malformed_artifacts_fail_closed():
    intent, query, answer, ver = run("Qual foi a receita de outubro de 2026?")
    del answer["table"]
    assert review(intent, query, answer, ver)["verdict"] == "REJECTED"


# ---------- AC09 builder ----------

def _fragment_words() -> set[str]:
    text = " ".join(str(v) for name, v in vars(query_builder).items()
                    if name.startswith("_") and not name.startswith("__") and isinstance(v, (str, dict)))
    # + the fixed skeleton _sql() writes around the fragments
    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_.]*", text)) | {"SELECT", "AS", "GROUP", "BY", "ORDER", "LIMIT", "key"}


BUILDER_QUESTIONS = [q for q in APPROVED] + [
    "Itens vendidos do produto Café em maio de 2026", "Pedidos por segmento no segmento Corporativo em 2025",
    "Top 20 produtos por receita em 2025", "Ticket médio por região de janeiro a março de 2026",
]


@pytest.mark.parametrize("question", BUILDER_QUESTIONS)
def test_builder_sql_is_only_fragments_and_values_only_params(question):
    intent = parse(question)
    words = _fragment_words()
    for q in query_builder.build(intent):
        sql = q["sql"]
        assert set(re.findall(r"[A-Za-z_][A-Za-z0-9_.]*", re.sub(r"'[^']*'|%\(\w+\)s", "", sql))) <= words
        assert set(re.findall(r"'[^']*'", sql)) <= {"'completed'", "'YYYY-MM'", "'earlier'", "'later'"}
        assert set(re.findall(r"%\((\w+)\)s", sql)) == set(q["params"])
        assert set(re.findall(r"analytics_commerce\.\w+", sql)) <= set(COMMERCE_PROFILE["resources"])
        assert ";" not in sql and "--" not in sql
        for f in intent["filters"]:
            for v in f["values"]:
                assert v not in sql and q["params"][f["dimension"]] == f["values"]
        if "LIMIT" in sql:
            assert q["params"]["limit"] == intent["limit"] + 1  # truncation probe


def test_builder_needs_a_separate_full_total_for_breakdowns():
    for question in ("Receita por categoria em novembro de 2026", "Participação na receita por região em 2025",
                     "Clientes por mês em 2025"):
        purposes = [q["purpose"] for q in query_builder.build(parse(question))]
        assert purposes == ["answer", "total"]
        total = query_builder.build(parse(question))[1]["sql"]
        assert "LIMIT" not in total and "GROUP BY" not in total
    assert "COUNT(DISTINCT o.order_id)" in query_builder._MEASURE["orders"]
    assert "COUNT(DISTINCT o.customer_id)" in query_builder._MEASURE["customers"]


def test_verification_does_not_import_the_builder_and_review_not_the_parser_rules():
    import ast
    import inspect

    from datalab.analytics_db import semantic_review

    def imported(module) -> set[str]:
        tree = ast.parse(inspect.getsource(module))
        return {f"{n.module}.{a.name}" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names} | {
            a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}

    assert not any("query_builder" in name for name in imported(verification))
    names = imported(semantic_review)
    assert "datalab.analytics_db.intent.validate" in names
    assert not {"datalab.analytics_db.intent.parse", "datalab.analytics_db.intent._rules"} & names
    assert "parse(" not in inspect.getsource(semantic_review)


def test_executor_surface_and_profile_guard():
    assert executor.PROFILE == {"id": "demo_sp", "role": "datalab_analyst_sp", "scope": "region = 'SP'",
                                "excluded": ["crm.customers.tax_id"],
                                "resources": ["analytics_sp.orders_sp", "analytics_sp.products"]}
    assert set(COMMERCE_PROFILE) == set(executor.PROFILE)
    assert COMMERCE_PROFILE["role"] == "datalab_commerce_analyst"
    assert set(executor.COMMERCE_PREVIEWS) == {"analytics_commerce.orders", "analytics_commerce.order_items",
                                               "analytics_commerce.products"}
    assert "current_user <> %(role)s" in executor._ROLE_CHECK and "cardinality" in executor._ROLE_CHECK
    with pytest.raises(ValueError):
        executor._run("postgresql://nobody@127.0.0.1:1/x", {**COMMERCE_PROFILE, "id": "other"}, "SELECT 1", {})
    with pytest.raises(ValueError):
        executor._run("postgresql://nobody@127.0.0.1:1/x", COMMERCE_PROFILE, "SELECT 1", {}, limit=0)


def _lead_questions() -> list[str]:
    from test_semantic_intent import LEAD

    return [q for q, _ in LEAD]


@pytest.mark.parametrize("question", _lead_questions())
def test_lead_example_questions_pass_the_independent_rederivation(question):
    assert failed(*run(question)) == set()


# ---------- evaluator findings (regressions) ----------

def test_f1_merged_per_side_members_are_rejected_by_rederivation():
    question = "compare receita de SP em outubro de 2026 com MG em novembro de 2026"
    forged = {**parse("Compare a receita de outubro e novembro de 2026 em SP"), "question": question,
              "filters": [{"dimension": "region", "values": ["SP", "MG"]}]}
    assert "intent_rederived" in failed(*run(question, intent=forged))


def test_f1_applied_filters_are_disclosed_everywhere():
    from datalab.analytics_db.semantic import filters_note

    intent, _, answer, _ = run("Receita por categoria em SP em novembro de 2026")
    tag = " [Região = SP]"
    assert filters_note(intent) == "Filtros aplicados: Região = SP." and filters_note(intent) in answer["limitations"]
    assert all(c["subject"].endswith(tag) for c in answer["claims"])
    assert all(k["label"].endswith(tag) for k in answer["kpis"])
    intent, _, answer, _ = run("Compare a receita de outubro e novembro de 2026 em MG")
    assert "Filtros aplicados (aplicados aos dois períodos): Região = MG." in answer["limitations"]


def test_f1_hidden_filter_disclosure_is_rejected():
    def drop(intent, query, answer, ver):
        answer["limitations"] = [x for x in answer["limitations"] if not x.startswith("Filtros")]
    assert "limitations" in _tamper("Qual foi a receita em SP em outubro de 2026?", fn=drop)

    def untag(intent, query, answer, ver):
        from datalab.analytics_db.semantic_answer import narrate
        for c in answer["claims"]:
            c["subject"] = c["subject"].replace(" [Região = SP]", "")
            c["id"] = f"{c['kind']}:{c['subject']}"
        answer["narrative"] = narrate(answer["claims"], intent["metric"])
    assert "claims" in _tamper("Qual foi a receita em SP em outubro de 2026?", fn=untag)


@pytest.mark.parametrize(("question", "shape_of"), [
    ("Receita de outubro a novembro de 2026", "Compare a receita de outubro e novembro de 2026"),
    ("Receita somada de outubro e novembro de 2026", "Compare a receita de outubro e novembro de 2026"),
    ("Compare a receita de outubro e novembro de 2026", "Receita de outubro a novembro de 2026"),
    ("Evolução mensal da receita de setembro a novembro de 2026", "Receita de setembro a novembro de 2026"),
])
def test_f4_operation_is_rederived(question, shape_of):
    forged = {**parse(shape_of), "question": question}
    assert "intent_rederived" in failed(*run(question, intent=forged))


@pytest.mark.parametrize("extra", [" A receita foi motivada pela Black Friday.", " Resultado em todo o país.",
                                   " A queda foi impulsionada pelo frete."])
def test_f5_wording_list(extra):
    assert "wording" in _tamper("Compare a receita de outubro e novembro de 2026", fn=_narrative(extra))


def test_f6_narrative_uses_pt_br_money_and_month_names():
    from datalab.analytics_db.semantic_answer import narrate

    claims = [{"id": "revenue:2026-10", "kind": "revenue", "subject": "2026-10", "value": "1105895.22"},
              {"id": "orders:2026-10", "kind": "orders", "subject": "2026-10", "value": 12004}]
    text = narrate(claims, "revenue")
    assert "outubro de 2026: R$ 1.105.895,22" in text and "12.004" in text and "2026-10" not in text


@pytest.mark.parametrize("question", [  # reviewer MINOR (05/12): the review must catch a merged cross-side compare
    "compare receita de SP em outubro de 2026 com Moda em novembro de 2026",
    "compare receita de outubro de 2026 em SP com novembro de 2026 na categoria Moda",
])
def test_rederivation_rejects_filters_written_on_different_sides_of_a_compare(question):
    from datalab.analytics_db.semantic_review import _rederived

    merged = parse("Compare a receita de SP na categoria Moda em outubro e novembro de 2026")
    assert merged["outcome"] == "supported" and _rederived(merged)
    assert not _rederived({**merged, "question": question})


def test_parser_reads_a_filter_between_a_month_and_its_year_as_side_specific():
    out = parse("compare receita de outubro de 2026 com novembro em SP de 2026")
    assert (out["outcome"], out["reason"]) == ("clarification_needed", "compare_side_filters")
