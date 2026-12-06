"""Independent review of a `pg_commerce` / `uc_commerce` answer (contract §7, SEMANTICS §3): re-derive the question, re-check
the SQL provenance, and compare every figure, row, rank, chart point and claim with the verification SQL rows.

Must not import the parser (`intent.parse`/rules) nor compute figures with the answer builder: expected values
come from `verification.py` rows only. `validate`, `build` and `narrate` are imported on purpose: the checks are
"the intent is valid", "the SQL is exactly what the builder makes of it" and "the narrative is built from claims".
"""

from __future__ import annotations

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from datalab.analytics_db import sources
from datalab.analytics_db.executor import COMMERCE_PROFILE, json_params
from datalab.analytics_db.intent import SOURCES as COMMERCE_SOURCES, validate
from datalab.analytics_db.query_builder import build
from datalab.analytics_db.semantic import (
    DENIED_REGIONS, DIMENSIONS, FILTERS, LIMITATION, METRICS, RANKING, filter_tag, filters_note,
)
from datalab.analytics_db.semantic_answer import ANSWERED, ANSWERED_UC, narrate
from datalab.analytics_db.uc_engine import ENGINE as UC_ENGINE, TABLES as UC_TABLES, UC_PROFILE

SCOPE_NOTE = ("Consistency checks against independently written verification SQL run as the same restricted role; "
              "the wording check is a lexical heuristic. Not a guarantee of universal correctness.")
_CENT = Decimal("0.01")
_MONTHS = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
           "novembro", "dezembro"]
_WORDING = re.compile(
    r"\b(porque|por que|por causa|devido|causou|causad\w*|impulsionad\w*|gracas a|explica\w*|efeito de|resultou em"
    r"|levou a|tendencia\w*|sazonal\w*|significativ\w*|vai crescer|vai cair|projec\w*|previs\w*|sempre|nunca"
    r"|motivad\w*|impulsion\w*|todo o pais|todo pais|em todo o brasil"
    r"|no brasil|nacional|todas as regioes|em todas as|todas as categorias|todos os produtos)\b")
_COMPARE_WORDS = (r"\b(compare|comparar|compara|comparacao|comparativo|versus|vs|contra|variacao|crescimento|cresceu"
                  r"|queda|caiu|diferenca|subiu|aumentou|diminuiu|recuou)\b")


def _n(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def _q(v: Any) -> str:
    return str(Decimal(str(v)).quantize(_CENT, ROUND_HALF_UP))


# ---------- (a) independent re-derivation of the question ----------

_METRIC_WORDS = [  # checked in order; each match is blanked so "valor médio por pedido" is not also "pedidos"
    (r"participacao|fatia", "revenue_share"),
    (r"ticket|valor medio por pedido", "avg_ticket"),
    (r"itens|unidades|quantidade vendida", "items_sold"),
    (r"clientes|compradores", "customers"),
    (r"quantas vendas|numero de vendas", "ambiguous"),
    (r"pedidos", "orders"),
    (r"receita|faturamento|faturou|vendas|vendemos|vendeu|valor vendido", "revenue"),
]
_REGION_WORDS = {"sp": "SP", "sao paulo": "SP", "mg": "MG", "minas gerais": "MG", "minas": "MG", "pr": "PR",
                 "parana": "PR", "rs": "RS", "rio grande do sul": "RS"}
_DIM_WORDS = {"category": r"categorias?", "product": r"produtos?", "segment": r"segmentos?",
              "region": r"regiao|regioes|estados?|ufs?"}
_MONTH_DIM = r"\b(mensal\w*|serie|evolucao|evolui\w*|(por|cada|qual|quais|que) mes(es)?|mes a mes)\b"
_COUNT_WORDS = {"dois": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9, "dez": 10,
                "onze": 11, "doze": 12, "treze": 13, "catorze": 14, "quatorze": 14, "quinze": 15, "dezesseis": 16,
                "dezessete": 17, "dezoito": 18, "dezenove": 19, "vinte": 20}


def _rederived(intent: dict) -> bool:
    text = " " + " ".join(re.findall(r"[a-z0-9]+", _n(intent["question"]))) + " "
    # filter members (longest phrase first; a matched phrase is blanked)
    members: dict[str, set[str]] = {}  # phrase -> {"dim:member"} ("cafe" is a category and a product)
    for d in ("category", "product", "segment"):
        for m in FILTERS[d]:
            members.setdefault(" ".join(re.findall(r"[a-z0-9]+", _n(m))), set()).add(f"{d}:{m}")
    for phrase, code in _REGION_WORDS.items():
        members.setdefault(phrase, set()).add(f"region:{code}")
    mentioned: dict[str, set[str]] = {}
    for phrase in sorted(members, key=len, reverse=True):
        if f" {phrase} " in text:
            mentioned[phrase] = members[phrase]
            text = text.replace(f" {phrase} ", " @m ")
    got = {f"{f['dimension']}:{v}" for f in intent["filters"] for v in f["values"]}
    if not all(mentioned[p] & got for p in mentioned) or not all(any(g in s for s in mentioned.values()) for g in got):
        return False
    said_dims = [m.split(":")[0] for s in mentioned.values() for m in s if len(s) == 1]
    compare_said = bool(re.search(_COMPARE_WORDS, text))
    if compare_said and len(said_dims) != len(set(said_dims)):
        return False  # "SP em outubro com MG em novembro": per-side members are not a v0.5 compare
    if compare_said:  # "SP em outubro com Moda em novembro": members must sit before or after BOTH periods
        words = text.split()
        at = [i for i, w in enumerate(words) if w in _MONTHS or re.fullmatch(r"(19|20)\d\d", w)]
        ms = [i for i, w in enumerate(words) if w == "@m"]
        if at and ms and not (max(ms) < at[0] or min(ms) > at[-1]):
            return False
    # metric
    text = text.replace(" pedidos concluidos ", " ")
    metrics = set()
    for pattern, metric in _METRIC_WORDS:
        if re.search(rf"\b({pattern})\b", text):
            metrics.add(metric)
            text = re.sub(rf"\b({pattern})\b", " ", text)
    if intent["metric"] == "orders" and not metrics:
        metrics = {"orders"}  # "quantos pedidos concluídos"
    if not metrics and re.search(r"\b(compraram|comprou|compram)\b", text):
        metrics = {"customers"}  # "quantos compraram"
    allowed_extra = {"revenue"} if intent["metric"] == "revenue_share" else set()
    if intent["metric"] not in metrics or metrics - {intent["metric"]} - allowed_extra:
        return False
    # dimension (a dimension word right before a member is a filter qualifier)
    dims = {d for d, w in _DIM_WORDS.items() if re.search(rf"\b({w})\b(?! @m)", text)}
    if re.search(_MONTH_DIM, text):
        dims.add("month")
    if dims != ({intent["dimension"]} if intent["dimension"] else set()):
        return False
    # operation, from the question's own words
    if compare_said:
        op = "compare"
    elif dims == {"month"}:
        op = "timeseries"
    elif dims:
        op = "share" if intent["metric"] == "revenue_share" else "by_dimension"
    else:
        op = "total"
    if re.search(r"\b(somad\w*|soma|somando)\b", text) and intent["operation"] == "compare":
        return False
    if op != intent["operation"]:
        return False
    # periods: month names and years mentioned == endpoints of the intent
    spans = ([intent["period"]] if intent["period"] else
             [intent["comparison"]["earlier"], intent["comparison"]["later"]])
    ends = {s[k] for s in spans for k in ("start", "end")}
    months_said = {i + 1 for i, m in enumerate(_MONTHS) if re.search(rf"\b{m}\b", text)}
    years_said = {int(y) for y in re.findall(r"\b(20\d\d)\b", text)}
    if {int(e[:4]) for e in ends} != years_said:
        return False
    if months_said:
        if {int(e[5:]) for e in ends} != months_said:
            return False
    elif not all(s["start"][5:] == "01" and s["end"][5:] == "12" for s in spans):
        return False
    # order / limit (numbers left after members and years are blanked)
    if intent["operation"] in ("by_dimension", "share"):
        asc = bool(re.search(r"\b(menor|menores|menos|piores)\b", text))
        numbers = [int(x) for x in re.findall(r"\b(\d{1,2})\b", text)]
        numbers += [n for w, n in _COUNT_WORDS.items() if re.search(rf"\b{w}\b", text)]
        if intent["order"] != ("asc" if asc else "desc"):
            return False
        if intent["limit"] != (numbers[0] if numbers else RANKING["default"]):
            return False
    return True


# ---------- expected answer from the verification rows ----------

def _label(span: dict) -> str:
    return span["start"] if span["start"] == span["end"] else f"{span['start']} a {span['end']}"


def _month_list(span: dict) -> list[str]:
    y, m = int(span["start"][:4]), int(span["start"][5:])
    out = []
    while f"{y:04d}-{m:02d}" <= span["end"]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _val(metric: str, row: dict | None) -> Any:
    """Verification value; None when the population is empty (0 completed orders)."""
    if row is None or not row["orders"]:
        return None
    v = row[metric]
    return None if v is None else (_q(v) if METRICS.get(metric, {}).get("unit") in ("BRL", "pct") else int(v))


def _expected(intent: dict, verification: dict) -> dict[str, Any]:
    metric, op, dim = intent["metric"], intent["operation"], intent["dimension"]
    recs = {q["purpose"]: q for q in verification["queries"]}
    extra = metric == "avg_ticket"

    def trow(first: str, label: str, row: dict | None) -> dict:
        out = {first: label, metric: _val(metric, row)}
        return out | ({"revenue": _val("revenue", row), "orders": _val("orders", row)} if extra else {})

    facts: dict[tuple[str, str], Any] = {}
    exp: dict[str, Any] = {"outcome": "answered", "table": None, "kpis": {}, "points": None, "ranked": None,
                           "all_rows": None}
    if op in ("total", "compare"):
        if op == "total":
            sides = [(_label(intent["period"]), recs["total"]["rows"][0])]
        else:
            by = {r["key"]: r for r in recs["answer"]["rows"]}
            sides = [(_label(intent["comparison"][s]), by.get(s)) for s in ("earlier", "later")]
        rows = [trow("period", label, r) for label, r in sides]
        if all(r[metric] is None for r in rows):
            return {**exp, "outcome": "no_data"}
        exp["table"] = rows
        exp["points"] = [(r["period"], r[metric]) for r in rows]
        for i, r in enumerate(rows):
            exp["kpis"][metric if op == "total" else ("earlier", "later")[i]] = r[metric]
            if r[metric] is not None:
                facts[(metric, r["period"])] = r[metric]
        if op == "compare":
            (le, e), (ll, la) = [(r["period"], r[metric]) for r in rows]
            subject = f"{ll} vs {le}"
            d_abs = d_pct = None
            if e is not None and la is not None:
                diff = Decimal(str(la)) - Decimal(str(e))
                d_abs = _q(diff) if METRICS[metric]["unit"] == "BRL" else int(diff)
                d_pct = None if Decimal(str(e)) == 0 else _q(diff / Decimal(str(e)) * 100)
            exp["delta"] = (d_abs, d_pct, e, la)
            for kind, v in (("delta_abs", d_abs), ("delta_pct", d_pct)):
                if v is not None:
                    facts[(kind, subject)] = v
    else:
        label = _label(intent["period"])
        total_metric = "revenue" if op == "share" else metric
        total = _val(total_metric, recs["total"]["rows"][0])
        if op == "timeseries":
            by = {r["key"]: r for r in recs["answer"]["rows"]}
            rows = [trow("month", m, by.get(m)) for m in _month_list(intent["period"])]
            if total is None or all(r[metric] is None for r in rows):
                return {**exp, "outcome": "no_data"}
            exp["points"] = [(r["month"], r[metric]) for r in rows]
            facts |= {(metric, r["month"]): r[metric] for r in rows if r[metric] is not None}
        else:
            if total is None or (op == "share" and Decimal(total) == 0) or not recs["answer"]["rows"]:
                return {**exp, "outcome": "no_data"}
            rank_by = "revenue" if op == "share" else metric
            desc = intent["order"] == "desc"
            full = sorted((r for r in recs["answer"]["rows"] if r["orders"]),
                          key=lambda r: (-Decimal(str(r[rank_by])) if desc else Decimal(str(r[rank_by])), r["key"]))
            exp["all_rows"] = len(full)
            rows = []
            for rank, r in enumerate(full[:intent["limit"]], start=1):
                subject = f"{label} | {DIMENSIONS[dim]['label']} {r['key']}"
                if op == "share":
                    rows.append({dim: r["key"], "revenue": _val("revenue", r), "revenue_share": _val("revenue_share", r)})
                    facts[("revenue", subject)], facts[("share", subject)] = rows[-1]["revenue"], rows[-1]["revenue_share"]
                else:
                    rows.append(trow(dim, r["key"], r))
                    facts[(metric, subject)] = rows[-1][metric]
                facts[("rank", subject)] = rank
            shown = "revenue_share" if op == "share" else metric
            exp["points"] = [(r[dim], r[shown]) for r in rows]
            exp["ranked"] = rows
        exp["table"] = rows
        exp["kpis"][f"{total_metric}_total"] = total
        facts[(total_metric, label)] = total
    tag = filter_tag(intent)
    exp["facts"] = {(kind, subject + tag): v for (kind, subject), v in facts.items()}
    return exp


def _num(v: Any) -> Any:
    return Decimal(str(v)) if isinstance(v, str) else v


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, str) and isinstance(b, str) and not re.fullmatch(r"-?\d+(\.\d+)?", a):
        return a == b
    return type(a) is type(b) and _num(a) == _num(b)


# ---------- checks ----------

def _source_wording_ok(intent: dict, answer: dict) -> bool:
    """The answer names its own source only: a UC answer never carries the PostgreSQL profile sentences, and vice versa."""
    uc = intent.get("source") == "uc_commerce"
    own, other = (("scope_uc", ANSWERED_UC), ("scope", ANSWERED)) if uc else (("scope", ANSWERED), ("scope_uc", ANSWERED_UC))
    wrong = LIMITATION[other[0]] in answer["limitations"] or answer.get("message") == other[1]
    return not wrong and (answer["outcome"] != "answered" or answer.get("message") == own[1])


def _required_limitations(intent: dict, answer: dict, exp: dict) -> list[str]:
    # the scope sentence names where the numbers come from; a UC answer must not claim the PostgreSQL profile
    keys = ["scope_uc" if intent.get("source") == "uc_commerce" else "scope", "eligibility", "period", "sample"]
    if exp["outcome"] == "answered":
        if intent["metric"] in ("orders", "customers") and intent["dimension"] in ("category", "product"):
            keys.append("non_additive")
        if intent["metric"] == "customers" and intent["operation"] == "timeseries":
            keys.append("non_additive_month")
        if intent["operation"] == "share":
            keys.append("share_rounding")
        if intent["operation"] == "compare":
            d_abs, _, e, _ = exp["delta"]
            if d_abs is None:
                keys.append("delta_no_data")
            elif Decimal(str(e)) == 0:
                keys.append("delta_zero")
        if answer["truncated"]:
            keys.append("truncated")
    note = filters_note(intent)  # applied filters are always disclosed
    return [LIMITATION[k] for k in keys] + ([note] if note else [])


def _scope_ok(intent: dict, query: dict, verification: dict, answer: dict) -> bool:
    authorized = set(FILTERS["region"])
    if any(f["dimension"] == "region" and not set(f["values"]) <= authorized for f in intent["filters"]):
        return False
    if intent["dimension"] == "region":
        keys = {r["key"] for rec in (query, verification) for q in rec["queries"] if q["purpose"] == "answer"
                for r in q["rows"]}
        if not keys <= authorized:
            return False
    denied = re.compile(r"\b(" + "|".join(DENIED_REGIONS) + r")\b|rio de janeiro|bahia", re.I)
    texts = [c["subject"] for c in answer["claims"]] + [str(c["value"]) for c in answer["claims"]]
    texts += [str(v) for r in (answer["table"] or {}).get("rows", []) for v in r.values()]
    texts += [str(p["label"]) for p in (answer["chart"] or {}).get("points", [])]
    texts += [answer["message"], answer["narrative"]]
    return not any(denied.search(t) for t in texts)


def _arithmetic_ok(intent: dict, answer: dict) -> bool:
    if answer["outcome"] != "answered":
        return True
    rows = answer["table"]["rows"]
    if intent["metric"] == "avg_ticket":
        for r in rows:
            if (r["avg_ticket"] is None) != (r["orders"] is None):
                return False
            if r["orders"] is not None and _q(Decimal(r["revenue"]) / r["orders"]) != r["avg_ticket"]:
                return False
    kpis = {k["id"]: k["value"] for k in answer["kpis"]}
    if intent["operation"] == "share":
        total = Decimal(kpis["revenue_total"])
        if any(_q(Decimal(r["revenue"]) / total * 100) != r["revenue_share"] for r in rows):
            return False
    if intent["operation"] == "compare":
        e, la = kpis["earlier"], kpis["later"]
        if e is None or la is None:
            return kpis["delta_abs"] is None and kpis["delta_pct"] is None
        diff = Decimal(str(la)) - Decimal(str(e))
        if _num(kpis["delta_abs"]) != diff:
            return False
        expected_pct = None if Decimal(str(e)) == 0 else _q(diff / Decimal(str(e)) * 100)
        return kpis["delta_pct"] == expected_pct
    return True


def _ranking_ok(intent: dict, answer: dict, exp: dict) -> bool:
    if intent["operation"] not in ("by_dimension", "share") or answer["outcome"] != "answered":
        return True
    dim, rows = intent["dimension"], answer["table"]["rows"]
    by = "revenue" if intent["operation"] == "share" else intent["metric"]
    sign = -1 if intent["order"] == "desc" else 1
    if rows != sorted(rows, key=lambda r: (sign * Decimal(str(r[by])), r[dim])):
        return False
    if [r[dim] for r in rows] != [r[dim] for r in exp["ranked"]]:
        return False
    ranks = [(c["subject"], c["value"]) for c in answer["claims"] if c["kind"] == "rank"]
    label = _label(intent["period"])
    tag = filter_tag(intent)
    return ranks == [(f"{label} | {DIMENSIONS[dim]['label']} {r[dim]}{tag}", i) for i, r in enumerate(rows, start=1)]


def _claims_ok(intent: dict, answer: dict, exp: dict) -> bool:
    facts = exp.get("facts", {})
    seen = set()
    for c in answer["claims"]:
        key = (c["kind"], c["subject"])
        if key in seen or c["id"] != f"{c['kind']}:{c['subject']}" or key not in facts \
                or not _same(c["value"], facts[key]):
            return False
        seen.add(key)
    if exp["outcome"] == "no_data" and answer["claims"]:
        return False
    return answer["narrative"] == narrate(answer["claims"], intent["metric"])


def review(intent: dict, query: dict, answer: dict, verification: dict) -> dict[str, Any]:
    """Pure: compares the answer with the verification rows (both ran as the same restricted role)."""
    cache: dict[str, Any] = {}
    source = intent.get("source") if isinstance(intent, dict) else None
    source = source if source in COMMERCE_SOURCES else "pg_commerce"  # an unknown source fails `identity` below
    profile = sources.SOURCES[source]["profile"]

    def uc_provenance() -> bool:
        """UC only: every executed record names the UC tables its SQL read, all inside the runtime's grants, with an
        allowed UC decision per table (GET 200, READ credentials 200, vended credential scoped to the table's location) and the
        snapshot it read (export date + one fingerprint per table)."""
        records = query["queries"] + verification["queries"]

        def ok(q: dict) -> bool:
            tables = [UC_TABLES[s] for s in q["sources"]]
            snap = q.get("snapshot") or {}
            shas = snap.get("sha256")
            return (q["engine"] == UC_ENGINE and q["uc_tables"] == sorted(tables)
                    and set(tables) <= set(UC_PROFILE["resources"])
                    and q.get("decision") == [{"table": t, "get_table": 200, "credentials": "READ 200",
                                               "location_ok": True} for t in tables]
                    and isinstance(snap.get("exported_at"), str) and bool(snap["exported_at"])
                    and isinstance(shas, dict) and set(shas) == set(tables)
                    and all(isinstance(v, str) and v for v in shas.values()))

        return all(ok(q) for q in records)

    def exp() -> dict:
        if "exp" not in cache:
            cache["exp"] = _expected(intent, verification)
        return cache["exp"]

    def provenance() -> bool:
        built = [(b["purpose"], b["sql"], json_params(b["params"])) for b in build(intent)]
        ran = [(q["purpose"], q["sql"], q["params"]) for q in query["queries"]]
        allowed = set(COMMERCE_PROFILE["resources"])
        return (built == ran and all(set(q["sources"]) <= allowed and q["sources"] for q in query["queries"])
                and (source != "uc_commerce" or uc_provenance()))

    def identity() -> bool:
        return (query["current_user"] == verification["current_user"] == profile["role"]
                and query["profile"] == verification["profile"] == profile
                and query["source"] == verification["source"] == intent["source"] == answer["source"]
                and intent["source"] in COMMERCE_SOURCES)

    def matches() -> bool:
        e = exp()
        if any(q["truncated"] for q in verification["queries"]) or answer["outcome"] != e["outcome"]:
            return False
        if e["outcome"] == "no_data":
            return answer["table"] is None and answer["chart"] is None and not answer["kpis"]
        kpis = {k["id"]: k["value"] for k in answer["kpis"]}
        return (_same(answer["table"]["rows"], e["table"])
                and all(k in kpis and _same(kpis[k], v) for k, v in e["kpis"].items()))

    def chart() -> bool:
        e, c = exp(), answer["chart"]
        if e["outcome"] == "no_data":
            return c is None
        want = "line" if intent["operation"] == "timeseries" else "bar"
        return c["type"] == want and _same([(p["label"], p["value"]) for p in c["points"]], e["points"])

    def truncation() -> bool:
        ran = any(q["truncated"] for q in query["queries"])
        if answer["truncated"] != ran or (LIMITATION["truncated"] in answer["limitations"]) != ran:
            return False
        e = exp()
        if e.get("all_rows") is not None:
            return ran == (e["all_rows"] > intent["limit"])
        return True

    def wording() -> bool:
        return not _WORDING.search(_n(f"{answer['message']} {answer['narrative']}"))

    checks = [
        ("intent_rederived", lambda: _rederived(intent), "metric, period, filters, dimension, order and limit "
         "re-derived from the question match the intent"),
        ("intent_valid", lambda: intent["outcome"] == "supported" and validate(intent) == intent,
         "the intent passes the validator unchanged"),
        ("sql_provenance", provenance, "executed SQL and params are exactly the builder's output for the intent"),
        ("identity", identity, f"answer and verification ran as {profile['role']} with profile "
         f"{profile['id']} on source {source}"),
        ("scope", lambda: _scope_ok(intent, query, verification, answer),
         "no denied region in intent, rows or claims"),
        ("verification_match", matches, "outcome, KPIs and every table row equal the verification SQL"),
        ("arithmetic", lambda: _arithmetic_ok(intent, answer),
         "avg_ticket, share and deltas recomputed from the displayed 2 dp values"),
        ("ranking", lambda: _ranking_ok(intent, answer, exp()),
         "rows ordered by value then key; ranks numbered in row order"),
        ("claims", lambda: _claims_ok(intent, answer, exp()),
         "every claim is a verified fact; narrative is built from the claims"),
        ("chart", chart, "line only for a time series, bars otherwise; points equal the verification"),
        ("limitations", lambda: set(_required_limitations(intent, answer, exp())) <= set(answer["limitations"])
         and _source_wording_ok(intent, answer),
         "scope, eligibility, period, sample, non-additivity, share rounding, delta and truncation notes"),
        ("wording", wording, "no causal, predictive or completeness wording (lexical heuristic)"),
        ("truncation", truncation, "truncation matches the executed rows and is disclosed"),
    ]
    results = []
    for check_id, fn, detail in checks:
        try:
            passed = bool(fn())
        except (KeyError, IndexError, TypeError, ValueError, ArithmeticError, AttributeError):
            passed, detail = False, "malformed intent, query, answer or verification"
        results.append({"id": check_id, "passed": passed, "detail": detail})
    verdict = "APPROVED" if all(c["passed"] for c in results) else "REJECTED"
    return {"verdict": verdict, "checks": results, "scope_note": SCOPE_NOTE}
