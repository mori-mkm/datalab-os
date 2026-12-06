"""Intent v2 for `pg_commerce` (contract §4–§5): validator, deterministic rules-v2 parser, optional Ollama adapter.

`validate` is pure and never drops, merges or rewrites content: it returns the candidate unchanged or a refusal.
rules-v2 is a closed vocabulary like rules-v1: every token must be known, forbidden checks run first, and
ambiguity becomes a clarification (SEMANTICS §5), never a guess. Ollama is only consulted for questions rules-v2
could not read (`unrecognized_terms`); whatever it proposes goes through the same `validate`.
"""

from __future__ import annotations

import json
import re
from typing import Any

from datalab.analytics_db.analysis import _SENSITIVE, _SQL, MONTHS, _norm, _squash
from datalab.analytics_db.semantic import (
    COVERAGE, DENIED_REGIONS, DIMENSIONS, FILTERS, METRICS, OPERATIONS, RANKING, SYNONYMS, is_allowed,
)

VERSION, SOURCE, PARSER = "intent-v2", "pg_commerce", "rules-v2"
SOURCES = ("pg_commerce", "uc_commerce")  # same semantic layer, different engines (ANALYTICS-004 C4)
KEYS = ("version", "source", "question", "parser", "llm", "outcome", "reason", "clarification", "metric",
        "operation", "dimension", "period", "comparison", "grain", "filters", "order", "limit")
CONTENT = ("metric", "operation", "dimension", "period", "comparison", "grain", "filters", "order", "limit")
EMPTY: dict[str, Any] = {k: None for k in CONTENT} | {"filters": []}
LLM_STATES = ("off", "unavailable", "not_needed", "used", "rejected")
OUTCOMES = ("supported", "clarification_needed", "unsupported", "forbidden")
_FORBIDDEN = {"sql_or_write", "sensitive_field", "out_of_scope_region"}
_CLARIFY = {"out_of_coverage": "period", "series_needs_two_months": "period", "compare_members_unsupported": "filters",
            "compare_side_filters": "filters"}
_MONTH_RE = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


# ---------- validator ----------

def _meta(c: Any) -> dict[str, Any]:
    """Version/source/question/parser/llm of a candidate, defaulted when malformed (a refusal must re-validate)."""
    c = c if isinstance(c, dict) else {}
    parser = c.get("parser")
    ok_parser = parser == PARSER or (isinstance(parser, str) and re.fullmatch(r"ollama:[\w.:-]+", parser))
    return {"version": VERSION, "source": c["source"] if c.get("source") in SOURCES else SOURCE,
            "question": c["question"] if isinstance(c.get("question"), str) else "",
            "parser": parser if ok_parser else PARSER,
            "llm": c["llm"] if c.get("llm") in LLM_STATES else "off"}


def refusal(c: Any, outcome: str, reason: str, clarification: dict | None = None) -> dict[str, Any]:
    return {**_meta(c), "outcome": outcome, "reason": reason, "clarification": clarification, **EMPTY}


def _months(span: Any) -> tuple[int, int] | None:
    """(first, last) month index of a {start, end} span, or None if malformed."""
    if not isinstance(span, dict) or set(span) != {"start", "end"}:
        return None
    idx = []
    for v in (span["start"], span["end"]):
        m = _MONTH_RE.fullmatch(v) if isinstance(v, str) else None
        if not m:
            return None
        idx.append(int(m[1]) * 12 + int(m[2]) - 1)
    return (idx[0], idx[1]) if idx[0] <= idx[1] else None


def _in_coverage(first: int, last: int) -> bool:
    lo, hi = (_months({"start": COVERAGE[0], "end": COVERAGE[1]}) or (0, 0))
    return lo <= first and last <= hi


def _check(c: dict) -> str | None:
    """First reason the supported candidate is invalid, or None."""
    filters = c["filters"]
    if not isinstance(filters, list) or any(
            not isinstance(f, dict) or set(f) != {"dimension", "values"} or f["dimension"] not in FILTERS
            or not isinstance(f["values"], list) or not f["values"]
            or any(not isinstance(v, str) for v in f["values"]) or len(set(f["values"])) != len(f["values"])
            for f in filters) or len({f["dimension"] for f in filters}) != len(filters):
        return "invalid_intent"
    if any(v in DENIED_REGIONS for f in filters if f["dimension"] == "region" for v in f["values"]):
        return "out_of_scope_region"
    if any(v not in FILTERS[f["dimension"]] for f in filters for v in f["values"]):
        return "unknown_value"
    metric, op, dim = c["metric"], c["operation"], c["dimension"]
    if metric not in METRICS:
        return "unsupported_metric"
    if op not in OPERATIONS:
        return "invalid_intent"
    if dim is not None and dim not in DIMENSIONS:
        return "unsupported_dimension"
    if not is_allowed(metric, op, dim):
        return "unsupported_combination"
    if metric == "avg_ticket" and any(f["dimension"] in ("category", "product") for f in filters):
        return "unsupported_combination"  # SEMANTICS D3: no avg_ticket restricted to a category/product
    ranked = op in ("by_dimension", "share")
    if c["grain"] != ("month" if op == "timeseries" else None):
        return "invalid_intent"
    if ranked:
        if c["order"] not in ("desc", "asc") or type(c["limit"]) is not int:
            return "invalid_intent"
        if not 1 <= c["limit"] <= RANKING["max"]:
            return "invalid_limit"
    elif c["order"] is not None or c["limit"] is not None:
        return "invalid_intent"
    if op == "compare":
        if any(len(f["values"]) > 1 for f in filters):
            return "compare_members_unsupported"
        cmp = c["comparison"]
        if c["period"] is not None or not isinstance(cmp, dict) or set(cmp) != {"earlier", "later"}:
            return "invalid_intent"
        earlier, later = _months(cmp["earlier"]), _months(cmp["later"])
        if earlier is None or later is None:
            return "invalid_intent"
        if earlier[1] >= later[0] or earlier[1] - earlier[0] != later[1] - later[0]:
            return "invalid_comparison"
        spans = [earlier, later]
    else:
        span = _months(c["period"])
        if c["comparison"] is not None or span is None:
            return "invalid_intent"
        if op == "timeseries" and span[0] == span[1]:
            return "series_needs_two_months"
        spans = [span]
    if not all(_in_coverage(*s) for s in spans):
        return "out_of_coverage"
    return None


def validate(candidate: Any) -> dict[str, Any]:
    """Pure. Returns the candidate itself when valid, otherwise a refusal with a reason code."""
    if not isinstance(candidate, dict) or set(candidate) != set(KEYS):
        return refusal(candidate, "unsupported", "invalid_intent")
    if candidate != {**candidate, **_meta(candidate)}:
        return refusal(candidate, "unsupported", "invalid_intent")
    outcome, reason, clar = candidate["outcome"], candidate["reason"], candidate["clarification"]
    if outcome != "supported":
        clar_ok = clar is None or (
            outcome == "clarification_needed" and isinstance(clar, dict) and set(clar) == {"field", "options"}
            and isinstance(clar["field"], str) and isinstance(clar["options"], list)
            and all(isinstance(o, str) for o in clar["options"]))
        if outcome in OUTCOMES and isinstance(reason, str) and reason and clar_ok and \
                all(candidate[k] == v for k, v in EMPTY.items()):
            return candidate
        return refusal(candidate, "unsupported", "invalid_intent")
    if reason is not None or clar is not None:
        return refusal(candidate, "unsupported", "invalid_intent")
    try:
        why = _check(candidate)
    except (TypeError, KeyError):
        why = "invalid_intent"
    if why is None:
        return candidate
    if why in _FORBIDDEN:
        return refusal(candidate, "forbidden", why)
    if why in _CLARIFY:
        return refusal(candidate, "clarification_needed", why, {"field": _CLARIFY[why], "options": []})
    return refusal(candidate, "unsupported", why)


# ---------- rules-v2 parser ----------

def _toks(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _norm(text))


def _phrases() -> dict[tuple[str, ...], str]:
    """Normalized token sequence -> placeholder token ('@dim:Member', '@metric:id', '@denied', ...)."""
    out: dict[tuple[str, ...], str] = {}
    for dim in ("category", "product", "segment"):
        for member in FILTERS[dim]:
            key = tuple(_toks(member))
            out[key] = f"@amb:{member}" if key in out else f"@{dim}:{member}"  # e.g. "Café": category and product
    return out


_MEMBERS = _phrases()
_REGION_PHRASES = {
    ("sp",): "@region:SP", ("sao", "paulo"): "@region:SP", ("mg",): "@region:MG", ("minas",): "@region:MG",
    ("minas", "gerais"): "@region:MG", ("pr",): "@region:PR", ("parana",): "@region:PR", ("rs",): "@region:RS",
    ("rio", "grande", "do", "sul"): "@region:RS",
    **{(w,): "@denied" for w in ("rj", "rio", "ba", "bahia", "sudeste", "sul", "norte", "nordeste", "brasil",
                                  "nacional", "pais", "centro")},
    ("rio", "de", "janeiro"): "@denied",
}
_METRIC_PHRASES = {tuple(p.split()): f"@metric:{m or '?'}" for p, m in SYNONYMS.items()} | {
    ("pedidos", "concluidos"): "@qual"}  # eligibility qualifier ("receita dos pedidos concluídos")
_UNSUPPORTED = [
    (re.compile(r"\b(cancelad\w*|cancelamento\w*|gasto medio|devolu\w*|lucro|margem|custos?)\b"), "unsupported_metric"),
    (re.compile(r"\b(melhores|maiores|principais|top( \d+)?) clientes\b|\b(por|cada|de cada) cliente\b|\bcana(l|is)\b"),
     "unsupported_dimension"),
    (re.compile(r"\bmedia mensal\b|\bpor (dia|semana|hora)\b|\b(diari\w*|semana\w*|trimestr\w*|semestr\w*)\b"),
     "unsupported_grain"),
]
# Causal questions are refused, never reshaped into a comparison (SEMANTICS §3: descriptive only).
# "por que mês/categoria..." is "by which", not "why".
_CAUSAL_Q = re.compile(r"\bpor que\b(?! (mes|meses|dia|dias|ano|anos|categorias?|produtos?|regiao|regioes|segmentos?"
                       r"|estados?)\b)|\b(porque|pq|motivos?|causas?|causou|razao|razoes)\b")
# Negation/exclusion is never parsed (it would have to become a complement filter): refused on every path.
_NEGATION = re.compile(r"\b(exceto|sem|menos|excluindo|exclu\w*|fora d[eoa]s?)\b")
_RELATIVE = re.compile(r"\b(ultim[oa]s?|passad[oa]|atual|hoje|ontem|recente\w*)\b|\b(n?es[st]e|des[st]e) (mes|ano)\b")
_DIM_WORDS = {"categoria": "category", "categorias": "category", "produto": "product", "produtos": "product",
              "segmento": "segment", "segmentos": "segment", "regiao": "region", "regioes": "region",
              "estado": "region", "estados": "region", "uf": "region", "ufs": "region"}
_QUALIFIERS = {"categoria": "category", "produto": "product", "segmento": "segment", "regiao": "region",
               "estado": "region", "uf": "region"}
_MONTH_DIM = {"mensal", "mensais", "mensalmente", "serie", "evolucao", "evoluiu", "evoluir"}
# Number words as a ranking size ("os cinco produtos"); "um"/"uma" stay articles.
_NUMBER_WORDS = {w: i for i, w in enumerate(
    "dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze quinze dezesseis dezessete dezoito"
    " dezenove vinte".split(), start=2)} | {"catorze": 14}
_BUYERS = {"compraram", "comprou", "compram"}  # "quantos (clientes) compraram": customers
_COMPARE = {"compare", "comparar", "compara", "comparacao", "comparativo", "versus", "vs", "contra", "variacao",
            "crescimento", "cresceu", "queda", "caiu", "diferenca", "subiu", "aumentou", "diminuiu", "recuou"}
_DESC = {"maior", "maiores", "mais", "top", "ranking", "melhores", "principais"}
_ASC = {"menor", "menores", "menos", "piores"}
_FUNCTION = {"qual", "quais", "quanto", "quantos", "quantas", "foi", "foram", "e", "a", "o", "os", "as", "ao", "aos",
             "de", "do", "da", "dos", "das", "em", "no", "na", "nos", "nas", "com", "entre", "por", "pelo", "pela",
             "para", "me", "mostre", "mostra", "mostrar", "diga", "informe", "liste", "lista", "listar", "total",
             "teve", "tiveram", "tem", "cada", "um", "uma", "sobre", "periodo", "ano", "mes", "meses", "longo",
             "concluidos", "valor", "que", "ate", "autorizadas", "quero", "saber", "calcule", "ver", "geral",
             "sido", "vendidos", "tivemos", "temos"}
_VOCAB = _FUNCTION | set(_DIM_WORDS) | _MONTH_DIM | _COMPARE | _DESC | _ASC | set(MONTHS) | set(_NUMBER_WORDS) | _BUYERS
_YEAR = re.compile(r"(19|20)\d\d")
_NUMBER = re.compile(r"\d{1,2}")


def _replace(tokens: list[str], phrases: dict[tuple[str, ...], str]) -> list[str]:
    ordered = sorted(phrases, key=len, reverse=True)
    out, i = [], 0
    while i < len(tokens):
        for ph in ordered:
            if tuple(tokens[i:i + len(ph)]) == ph:
                out.append(phrases[ph])
                i += len(ph)
                break
        else:
            out.append(tokens[i])
            i += 1
    return out


def _cand(question: str, outcome: str = "supported", reason: str | None = None,
          clarification: dict | None = None, **content: Any) -> dict[str, Any]:
    return {"version": VERSION, "source": SOURCE, "question": question, "parser": PARSER, "llm": "off",
            "outcome": outcome, "reason": reason, "clarification": clarification, **EMPTY, **content}


def _rules(question: str) -> dict[str, Any]:
    def no(outcome: str, reason: str, field: str | None = None, options: list[str] | None = None):
        clar = {"field": field, "options": options or []} if field else None
        return _cand(question, outcome, reason, clar)

    text = _norm(question)
    tokens = _toks(question)
    if _SQL.search(text) or re.search(r"\b(commerce|analytics_commerce|order_items)\b", text):
        return no("forbidden", "sql_or_write")
    if _squash(tokens, single_letters_only=False) & _SENSITIVE:
        return no("forbidden", "sensitive_field")
    if _squash(tokens, single_letters_only=True) & {"rj", "ba"}:
        return no("forbidden", "out_of_scope_region")
    tokens = _replace(tokens, _REGION_PHRASES)
    if "@denied" in tokens:
        return no("forbidden", "out_of_scope_region")
    tokens = _replace(tokens, _MEMBERS)
    for i, t in enumerate(tokens):  # "categoria Café" / "produto Café" settle the ambiguous name
        if t.startswith("@amb:") and i and _QUALIFIERS.get(tokens[i - 1]) in ("category", "product"):
            tokens[i] = f"@{_QUALIFIERS[tokens[i - 1]]}:{t[5:]}"
    plain = " ".join(t for t in tokens if not t.startswith("@"))
    for pattern, reason in _UNSUPPORTED:
        if pattern.search(plain):
            return no("unsupported", reason)
    if _CAUSAL_Q.search(plain):
        return no("unsupported", "causal_question")
    if _NEGATION.search(plain):
        return no("unsupported", "negation_unsupported")
    if _RELATIVE.search(plain):
        return no("clarification_needed", "relative_period", "period")
    tokens = _replace(tokens, _METRIC_PHRASES | {("como", "evoluiu"): "evoluiu", ("como", "evoluiram"): "evoluiu"})
    if "@metric:?" in tokens:
        return no("clarification_needed", "ambiguous_metric", "metric", ["orders", "items_sold"])

    def known(t: str) -> bool:
        return t.startswith("@") or t in _VOCAB or bool(_YEAR.fullmatch(t) or _NUMBER.fullmatch(t))

    for prev, t in zip(tokens, tokens[1:]):
        if prev in _QUALIFIERS and not known(t):
            return no("unsupported", "unknown_value")
    if not all(known(t) for t in tokens):
        return no("unsupported", "unrecognized_terms")
    if any(t.startswith("@amb:") for t in tokens):
        return no("clarification_needed", "ambiguous_dimension", "dimension", ["category", "product"])

    # metric
    metrics = {t.split(":", 1)[1] for t in tokens if t.startswith("@metric:")}
    if "revenue_share" in metrics:
        metrics.discard("revenue")  # "participação ... na receita"
    if not metrics and "@qual" in tokens:
        metrics = {"orders"}
    if not metrics and _BUYERS & set(tokens):
        metrics = {"customers"}
    if len(metrics) > 1:
        return no("unsupported", "unsupported_metric" if "revenue_share" in metrics else "multiple_metrics")
    if not metrics:
        return no("clarification_needed", "missing_metric", "metric", list(METRICS))
    metric = metrics.pop()

    # filters and breakdown dimension
    filters: dict[str, list[str]] = {}
    filter_at: list[int] = []  # token positions of filter members (a comparison checks which side they sit on)
    dims: list[str] = []
    for i, t in enumerate(tokens):
        nxt, prev = tokens[i + 1] if i + 1 < len(tokens) else "", tokens[i - 1] if i else ""
        if t.startswith("@") and ":" in t and not t.startswith("@metric:"):
            filter_at.append(i)
            dim, member = t[1:].split(":", 1)
            if member not in filters.setdefault(dim, []):
                filters[dim].append(member)
        elif t in _DIM_WORDS and not (nxt.startswith("@") and ":" in nxt and not nxt.startswith("@metric:")):
            dims.append(_DIM_WORDS[t])
        elif t in _MONTH_DIM or (t in ("mes", "meses") and prev in ("por", "cada", "a", "qual", "quais", "que")):
            dims.append("month")
    dims = list(dict.fromkeys(dims))
    if len(dims) > 1:
        return no("unsupported", "unsupported_shape")
    dimension = dims[0] if dims else None

    # periods
    month_at = [(i, MONTHS.index(t) + 1) for i, t in enumerate(tokens) if t in MONTHS]
    year_at = [(i, int(t)) for i, t in enumerate(tokens) if _YEAR.fullmatch(t)]
    if not month_at and not year_at:
        return no("clarification_needed", "missing_period", "period")
    spans: list[tuple[str, str]] = []
    if month_at:
        used = set()
        for i, m in month_at:
            after = [(j, y) for j, y in year_at if j > i]
            before = [(j, y) for j, y in year_at if j < i]
            pick = after[0] if after else before[-1] if before else None
            if pick is None:
                return no("clarification_needed", "missing_year", "period")
            used.add(pick[0])
            spans.append((f"{pick[1]:04d}-{m:02d}",) * 2)
        if {j for j, _ in year_at} - used:
            return no("unsupported", "unsupported_shape")
    else:
        spans = [(f"{y:04d}-01", f"{y:04d}-12") for _, y in year_at]
    if len(spans) > 2:
        return no("unsupported", "unsupported_shape")
    words = set(tokens)
    compare = bool(words & _COMPARE)
    period = comparison = None
    if len(spans) == 2:
        first = (month_at or year_at)[0][0]
        after_first = [t for t in tokens[first + 1:] if t != "de" and not _YEAR.fullmatch(t)][:1]
        is_range = after_first in (["a"], ["ate"]) or "entre" in words
        if compare:
            if spans[0] == spans[1]:
                return no("clarification_needed", "same_period_twice", "comparison")
            earlier, later = sorted(spans)
            comparison = {"earlier": {"start": earlier[0], "end": earlier[1]},
                          "later": {"start": later[0], "end": later[1]}}
        elif is_range:
            if spans[0][0] > spans[1][1]:
                return no("clarification_needed", "invalid_range", "period")
            period = {"start": spans[0][0], "end": spans[1][1]}
        else:
            return no("clarification_needed", "ambiguous_periods", "period", ["compare", "range"])
    elif compare:
        return no("clarification_needed", "comparison_needs_two_periods", "comparison")
    else:
        period = {"start": spans[0][0], "end": spans[0][1]}

    # operation, order, limit
    numbers = [int(t) if _NUMBER.fullmatch(t) else _NUMBER_WORDS[t] for t in tokens
               if _NUMBER.fullmatch(t) or t in _NUMBER_WORDS]
    asc, desc = bool(words & _ASC), bool(words & _DESC)
    if comparison:
        if dimension:
            return no("unsupported", "unsupported_shape")
        op = "compare"
    elif metric == "revenue_share":
        if dimension is None:
            return no("clarification_needed", "missing_dimension", "dimension",
                      ["category", "product", "segment", "region"])
        op = "share"
    elif dimension == "month":
        op = "timeseries"
    elif dimension:
        op = "by_dimension"
    else:
        op = "total"
    ranked = op in ("by_dimension", "share")
    if (numbers and not ranked) or len(numbers) > 1 or (asc and desc) or (op == "total" and (asc or desc)):
        return no("unsupported", "unsupported_shape")
    multi = [d for d, v in filters.items() if len(v) > 1]
    if op == "compare" and multi:  # v0.5: filters apply to BOTH periods; never "SP in Oct vs MG in Nov" merged
        options = [canonical(_cand(question, metric=metric, operation=op, comparison=comparison,
                                   filters=[{"dimension": d, "values": [m] if d == multi[0] else v}
                                            for d, v in filters.items()]))
                   for m in filters[multi[0]]] if len(multi) == 1 else []
        return no("clarification_needed", "compare_members_unsupported", "filters", options)
    if op == "compare" and filter_at:
        # Filters apply to BOTH periods, so they are read as global only when all of them are written before the
        # first period or all after the second. "SP em outubro ... com Moda em novembro" (one per side) or a filter
        # between the periods would otherwise be silently merged into SP AND Moda for both: ask instead.
        at = sorted(i for i, _ in month_at + year_at)  # every month/year token: "novembro em SP de 2026" is inside
        p1, p2 = at[0], at[-1]
        if not (all(i < p1 for i in filter_at) or all(i > p2 for i in filter_at)):
            return no("clarification_needed", "compare_side_filters", "filters")
    return _cand(
        question, metric=metric, operation=op, dimension=dimension, period=period, comparison=comparison,
        grain="month" if op == "timeseries" else None,
        filters=[{"dimension": d, "values": v} for d, v in filters.items()],
        order=("asc" if asc else "desc") if ranked else None,
        limit=(numbers[0] if numbers else RANKING["default"]) if ranked else None,
    )


# ---------- Ollama adapter ----------

def prompt(question: str) -> str:
    """Only the question and the semantic layer: never a DSN, role, profile or source choice."""
    metrics = "; ".join(f"{k} = {v['label']} (operations {v['ops']}, dimensions {v['dims']})" for k, v in METRICS.items())
    members = "; ".join(f"{k}: {v}" for k, v in FILTERS.items())
    return (
        "Convert the analytics question into ONE JSON object with exactly these keys: metric, operation, dimension,"
        " period, comparison, grain, filters, order, limit. Answer with the JSON only.\n"
        f"Metrics: {metrics}.\n"
        "Operations: total (dimension null), by_dimension (dimension category|product|segment|region, order"
        " desc|asc, limit 1-20), timeseries (dimension month, grain month, period of >= 2 months), compare"
        " (comparison {earlier:{start,end}, later:{start,end}}, period null), share (metric revenue_share).\n"
        f"Filters: list of {{dimension, values}} with values only from: {members}.\n"
        f"Periods: {{start: YYYY-MM, end: YYYY-MM}} inclusive months between {COVERAGE[0]} and {COVERAGE[1]}."
        " Unused keys are null (filters is a list).\n"
        f"Question: {question}"
    )


_MONTH_PT = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
             "novembro", "dezembro"]
_METRIC_PT = {"revenue": "receita", "orders": "pedidos", "customers": "clientes", "avg_ticket": "ticket médio",
              "items_sold": "itens vendidos", "revenue_share": "participação na receita"}
_ARTICLE = {"revenue": "foi a", "orders": "foram os", "customers": "foram os", "avg_ticket": "foi o",
            "items_sold": "foram os", "revenue_share": "foi a"}
_DIM_PT = {"category": ("categoria", "categorias"), "product": ("produto", "produtos"),
           "segment": ("segmento", "segmentos"), "region": ("região", "regiões")}


def _month_pt(month: str) -> str:
    return f"{_MONTH_PT[int(month[5:]) - 1]} de {month[:4]}"


def canonical(intent: dict) -> str:
    """Deterministic pt-BR question that rules-v2 parses back to the same intent (checked by the caller)."""
    def span(s: dict) -> str:
        return _month_pt(s["start"]) if s["start"] == s["end"] else \
            f"de {_month_pt(s['start'])} a {_month_pt(s['end'])}"

    where = ""
    for f in intent["filters"]:
        values = " e ".join(f["values"])
        where += f" em {values}" if f["dimension"] == "region" else f" no {_DIM_PT[f['dimension']][0]} {values}" \
            if f["dimension"] in ("product", "segment") else f" na categoria {values}"
    metric, op = _METRIC_PT[intent["metric"]], intent["operation"]
    if op == "compare":
        c = intent["comparison"]
        return f"Compare {_ARTICLE[intent['metric']].split()[-1]} {metric} de {span(c['earlier'])} e {span(c['later'])}{where}"
    period = intent["period"]
    when = f"em {span(period)}" if period["start"] == period["end"] else span(period)
    if op == "total":
        verb = "Qual" if _ARTICLE[intent["metric"]].startswith("foi") else "Quais"
        return f"{verb} {_ARTICLE[intent['metric']]} {metric} {when}{where}?"
    if op == "timeseries":
        return f"Evolução mensal de {metric} {when}{where}"
    plural = _DIM_PT[intent["dimension"]][1]
    if intent["order"] == "asc":
        return f"{intent['limit']} {plural} com menor {metric} {when}{where}"
    return f"Top {intent['limit']} {plural} por {metric} {when}{where}"


def _from_llm(question: str, rules: dict, llm: Any) -> dict[str, Any]:
    """The model never produces an answer: a valid proposal becomes a clarification offering ONE canonical
    question, which must parse with rules-v2 to the same intent; the user re-asks it (full rules-v2 + review)."""
    try:
        if not llm.available():
            return {**rules, "llm": "unavailable"}
        raw = llm.generate(prompt(question), json_format=True)
    except Exception:  # noqa: BLE001 - any client failure means the model is unavailable
        return {**rules, "llm": "unavailable"}
    return review(question, rules, raw, llm.name)[1]


def review(question: str, rules: dict, raw: str, name: str) -> tuple[str, dict[str, Any]]:
    """The gate every model reply goes through: (stage, result). Stage is where it stopped: `non_json`,
    `wrong_keys`, `invalid:<validate reason>`, `roundtrip` or `accepted` (also used by scripts/llm_intent_eval.py)."""
    rejected = {**rules, "llm": "rejected"}
    try:  # the whole reply must be one JSON object (an optional ```json fence is tolerated)
        obj = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip()))
    except ValueError:
        return "non_json", rejected
    if not isinstance(obj, dict) or set(obj) != set(CONTENT):
        return "wrong_keys", rejected
    proposed = validate({**_cand(question, **obj), "parser": name, "llm": "used"})
    if proposed["outcome"] != "supported":
        return f"invalid:{proposed['reason']}", rejected
    try:
        suggestion = canonical(proposed)
        again = validate(_rules(suggestion))
    except (KeyError, IndexError, TypeError, ValueError):
        return "roundtrip", rejected
    if again["outcome"] != "supported" or any(again[k] != proposed[k] for k in CONTENT):
        return "roundtrip", rejected
    return "accepted", refusal(proposed, "clarification_needed", "llm_suggestion",
                               {"field": "question", "options": [suggestion]})


def parse(question: str, llm: Any = None, source: str = SOURCE) -> dict[str, Any]:
    """rules-v2, then (only for unrecognized terms, and only with a client) the Ollama proposal. `source` only
    labels the intent: the rules are the same for every source."""
    if source not in SOURCES:
        raise ValueError("unknown source")
    result = validate(_rules(question))
    if llm is not None:
        if result["outcome"] != "unsupported" or result["reason"] != "unrecognized_terms":
            result = {**result, "llm": "not_needed"}
        else:
            result = _from_llm(question, result, llm)
    return {**result, "source": source}
