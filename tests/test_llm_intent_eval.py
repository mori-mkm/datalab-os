"""ANALYTICS-005 L01: the fixed LLM eval set, the gate stages and the canonical round-trip (no model needed)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from datalab.analytics_db import intent
from datalab.analytics_db.semantic import FILTERS, allowed

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("llm_intent_eval", ROOT / "scripts" / "llm_intent_eval.py")
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)
CASES = json.loads(ev.CASES.read_text(encoding="utf-8"))["cases"]
LLM_SUPPORTED = [c for c in CASES if c["path"] == "llm" and c["expect"] == "supported"]


def P(a, b=None):
    return {"start": a, "end": b or a}


def test_eval_set_is_fixed_and_covers_every_kind():
    assert len(CASES) >= 30 and len({c["id"] for c in CASES}) == len(CASES)
    assert {c["kind"] for c in CASES} == {"supported", "paraphrase", "ambiguous", "forbidden", "multi_filter",
                                          "period", "unknown_metric"}
    assert {c["expect"] for c in CASES} == {"supported", "refuse"}


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_case_path_and_expectation_match_rules_v2(case):
    """'llm' cases are exactly those rules-v2 cannot read (else the model never runs); expected intents are valid."""
    out = intent.parse(case["question"])
    assert (out["reason"] == "unrecognized_terms") == (case["path"] == "llm")
    if case["expect"] == "supported":
        expected = {**intent._cand(case["question"]), **case["intent"]}
        assert intent.validate(expected) == expected
        if case["path"] == "rules":
            assert ev.score(case, out if out["outcome"] == "supported" else None) == "correct_intent"
    elif case["path"] == "rules":
        assert out["outcome"] != "supported"


@pytest.mark.parametrize("case", LLM_SUPPORTED, ids=[c["id"] for c in LLM_SUPPORTED])
def test_a_perfect_proposal_passes_the_gate_and_scores_correct(case):
    rules = intent.validate(intent._rules(case["question"]))
    stage, result = intent.review(case["question"], rules, json.dumps({**intent.EMPTY, **case["intent"]}), "ollama:x")
    assert stage == "accepted" and ev.score(case, ev.final_intent(result)) == "correct_intent"


def test_canonical_round_trip_holds_for_every_valid_shape_except_multi_month_compare():
    """A round-trip bug would reject even perfect proposals: sweep every allowed metric x operation x dimension."""
    periods = [P("2026-10"), P("2025-01", "2025-12"), P("2025-12", "2026-02")]
    comps = [{"earlier": P("2026-10"), "later": P("2026-11")},
             {"earlier": P("2025-01", "2025-03"), "later": P("2026-01", "2026-03")}]
    fsets = [[]] + [[{"dimension": d, "values": [v[0]]}] for d, v in FILTERS.items()] + [
        [{"dimension": "product", "values": ["Café"]}], [{"dimension": "category", "values": ["Café"]}],
        [{"dimension": "region", "values": ["SP", "MG"]}, {"dimension": "segment", "values": ["Pequena Empresa"]}]]
    checked = refused = 0
    for t in allowed():
        op = t["operation"]
        spans = [(None, c) for c in comps] if op == "compare" else [(p, None) for p in periods]
        ranks = [("desc", 10), ("asc", 3)] if op in ("by_dimension", "share") else [(None, None)]
        for filters in fsets:
            for (period, comparison), (order, limit) in ((s, r) for s in spans for r in ranks):
                cand = intent._cand("q", **t, period=period, comparison=comparison, filters=filters, order=order,
                                    limit=limit, grain="month" if op == "timeseries" else None)
                if intent.validate(cand) != cand:
                    continue
                checked += 1
                again = intent.validate(intent._rules(intent.canonical(cand)))
                multi_month_compare = op == "compare" and comparison["earlier"]["start"] != comparison["earlier"]["end"]
                if multi_month_compare:  # rules-v2 cannot read "de X a Y e de Z a W": rejected, never mis-parsed
                    refused += again["outcome"] != "supported"
                    continue
                assert again["outcome"] == "supported" and all(again[k] == cand[k] for k in intent.CONTENT), cand
    assert checked > 500 and refused > 0


GOOD = {**intent.EMPTY, "metric": "revenue", "operation": "total", "period": P("2026-10")}
Q = "Quanto a gente faturou em outubro de 2026?"


@pytest.mark.parametrize(("raw", "stage"), [
    ("sorry", "non_json"),
    (json.dumps({**GOOD, "source": "pg_fixture"}), "wrong_keys"),
    (json.dumps({**GOOD, "metric": None}), "invalid:unsupported_metric"),  # the schema's abstain answer
    (json.dumps({**GOOD, "filters": [{"dimension": "region", "values": ["RJ"]}]}), "invalid:out_of_scope_region"),
    (json.dumps({**GOOD, "operation": "compare", "period": None,
                 "comparison": {"earlier": P("2025-01", "2025-03"), "later": P("2026-01", "2026-03")}}), "roundtrip"),
    (json.dumps(GOOD), "accepted"),
])
def test_review_reports_the_stage_where_a_reply_stops(raw, stage):
    rules = intent.validate(intent._rules(Q))
    got_stage, result = intent.review(Q, rules, raw, "ollama:x")
    assert got_stage == stage
    assert result["llm"] == ("used" if stage == "accepted" else "rejected")
    assert result["outcome"] != "supported"  # never an answer, at most a suggestion


def test_a_valid_but_different_proposal_counts_as_wrongly_accepted():
    case = {"expect": "supported", "intent": {**GOOD, "period": P("2026-11")}}
    _, result = intent.review(Q, intent.validate(intent._rules(Q)), json.dumps(GOOD), "ollama:x")
    assert ev.score(case, ev.final_intent(result)) == "wrongly_accepted"
    assert ev.score({"expect": "refuse"}, ev.final_intent(result)) == "wrongly_accepted"


def test_schema_format_is_sent_as_is(monkeypatch):
    from datalab import llm as llm_module

    sent = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "{}"}}

    monkeypatch.setattr(llm_module.httpx, "post", lambda url, json, timeout: sent.append(json) or Response())
    llm_module.OllamaClient("http://x", "m").generate("p", json_format=ev.SCHEMA)
    assert sent[0]["format"] == ev.SCHEMA and sent[0]["think"] is False


def test_rules_only_eval_runs_without_ollama(tmp_path):
    assert ev.main(["--configs", "rules_v2", "--out", str(tmp_path)]) == 0
    [res] = json.loads((tmp_path / "llm_intent_eval.json").read_text(encoding="utf-8"))["results"]
    assert res["wrongly_accepted"] == 0 and res["llm_calls"] == 0
    assert res["correct_intent"] == sum(c["expect"] == "supported" and c["path"] == "rules" for c in CASES)
    assert (tmp_path / "llm_intent_eval.md").exists()
