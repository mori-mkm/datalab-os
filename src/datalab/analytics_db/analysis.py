"""Pure logic of the analytics mode: question -> intent, query records -> answer, and the review.

No I/O and no LLM. The executor (executor.py) is the only code that talks to Postgres; these functions only
read the records it returned. Money is a decimal string ("150.00"), pct a 2-dp string in percent units.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from datalab.analytics_db.executor import PROFILE, SOURCES, TEMPLATES

PARSER = "rules-v1"
SCOPE_NOTE = "Consistency checks against the executed queries; not a guarantee of universal correctness."
METRIC = {"id": "revenue", "label": "Receita", "definition": "sum(net_amount) where status = 'completed'",
          "period": "[start, end)", "currency": "BRL"}
EXAMPLES = [
    "Qual foi a receita de novembro de 2026?",
    "Qual o ranking de produtos por receita em novembro de 2026?",
    "Compare a receita de novembro de 2026 com outubro de 2026",
]
MONTHS = ["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro"]

# Closed vocabulary: a question is parsed only if EVERY token is known; anything else is refused, never
# guessed. Forbidden checks run first so they keep their specific reasons.
# ponytail: a word list, not NLP. Legit phrasings outside it are refused (safe); extend _VOCAB when one is.
_SQL = re.compile(
    r";|--|/\*|\b(select|insert|update|delete|drop|alter|create|truncate|grant|revoke|union|join|where|from"
    r"|sales|crm|analytics_sp|information_schema|pg_\w+|apagar|apague|deletar|excluir|exclua|remover|remova"
    r"|alterar|altere|inserir|insira|atualizar|atualize|modificar|modifique|zerar|zere)\b"
)
_SENSITIVE = {"cpf", "cnpj", "rg", "taxid", "tax_id", "documento", "documentos", "senha", "senhas", "password",
              "email", "telefone", "telefones"}
_OTHER_REGION = {"rj", "rio", "mg", "minas", "rs", "pr", "sc", "ba", "bahia", "df", "brasilia", "parana",
                 "pernambuco", "nordeste", "norte", "sul", "sudeste", "nacional", "brasil", "regioes"}
_REVENUE = {"receita", "faturamento", "faturou", "vendas", "vendeu"}
_PRODUCT = {"produto", "produtos", "ranking"}
_COMPARE = {"compare", "comparar", "compara", "comparacao", "comparativo", "versus", "vs"}
_RANGE = {"a", "ao", "ate"}  # right after the first month (and its year) = a period range, not a comparison
_FUNCTION = {"qual", "quais", "foi", "foram", "e", "a", "o", "os", "as", "ao", "de", "do", "da", "dos", "das",
             "em", "no", "na", "nos", "nas", "com", "entre", "por", "pelo", "pela", "para", "me", "mostre",
             "mostra", "diga", "informe", "total", "mes", "sp", "sao", "paulo", "regiao", "teve", "maior", "mais"}
_VOCAB = _FUNCTION | _REVENUE | _PRODUCT | _COMPARE | set(MONTHS)
_YEAR = re.compile(r"(19|20)\d\d")
_CAUSAL = re.compile(r"\b(porque|por que|por causa|devido|causou|causa|causad[oa]s?|gerou|resultou|motivo"
                     r"|em razao|impulsionad\w*|explica\w*|graças|gracas)\b")

_REFUSAL = {
    "sql_or_write": "Não executo SQL nem comandos de escrita. Pergunte sobre a receita de um mês.",
    "sensitive_field": "Campos sensíveis (CPF, documentos, contatos) não estão disponíveis neste perfil.",
    "out_of_scope_region": "Este perfil consulta apenas a região SP.",
    "unsupported_metric": "Só há suporte à métrica receita (soma dos pedidos concluídos).",
    "unrecognized_terms": "A pergunta tem termos que não reconheço. Use apenas receita, mês com ano, "
                          "ranking de produtos ou comparação entre dois meses.",
    "unsupported_shape": "Perguntas suportadas: receita de um mês, ranking de produtos em um mês ou comparação "
                         "entre dois meses.",
    "missing_metric": "Informe a métrica da pergunta. Disponível: receita.",
    "missing_month": "Informe o mês e o ano com quatro dígitos.",
    "missing_year": "Informe o ano com quatro dígitos.",
    "ambiguous_year": "Escreva um único ano para todos os meses ou um ano para cada mês.",
    "same_month_twice": "A comparação precisa de dois meses diferentes.",
    "comparison_needs_two_months": "Para comparar, informe dois meses com o ano.",
}
LIMITATIONS = [
    "Escopo: somente a região SP (perfil demo_sp); dados sensíveis excluídos.",
    "Receita = soma de net_amount dos pedidos concluídos; pedidos cancelados não contam.",
    "Período mensal: do primeiro dia do mês (inclusive) ao primeiro dia do mês seguinte (exclusive).",
]
TRUNCATED_NOTE = "Resultado truncado no limite de linhas: os totais podem estar incompletos."


def _norm(text: str) -> str:
    """Lowercase, no accents, no zero-width/format characters."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower())
                   if not unicodedata.combining(c) and unicodedata.category(c) != "Cf")


def _squash(tokens: list[str], single_letters_only: bool) -> set[str]:
    """Tokens plus adjacent pairs glued back together, so "R.J." / "R J" / "tax-id" are still caught."""
    pairs = {a + b for a, b in zip(tokens, tokens[1:]) if not single_letters_only or len(a) == len(b) == 1}
    return set(tokens) | pairs


# ---------- intent ----------

def parse_question(question: str) -> dict[str, Any]:
    def out(outcome: str, intent: str | None = None, params: dict | None = None, reason: str | None = None):
        return {"question": question, "parser": PARSER, "outcome": outcome, "intent": intent, "params": params,
                "reason": reason}

    text = _norm(question)
    tokens = re.findall(r"[a-z0-9_]+", text)  # punctuation and spaces are separators
    if _SQL.search(text):
        return out("forbidden", reason="sql_or_write")
    if _squash(tokens, single_letters_only=False) & _SENSITIVE:
        return out("forbidden", reason="sensitive_field")
    if _squash(tokens, single_letters_only=True) & _OTHER_REGION:
        return out("forbidden", reason="out_of_scope_region")
    if any(t not in _VOCAB and not _YEAR.fullmatch(t) for t in tokens):
        return out("unsupported", reason="unrecognized_terms")
    if not _REVENUE & set(tokens):  # no metric named: ask, never assume one
        return out("clarification_needed", reason="missing_metric")
    month_at = [i for i, t in enumerate(tokens) if t in MONTHS]
    months = [MONTHS.index(tokens[i]) + 1 for i in month_at]
    years = [int(t) for t in tokens if _YEAR.fullmatch(t)]
    if not months:
        return out("clarification_needed", reason="missing_month")
    if not years:
        return out("clarification_needed", reason="missing_year")
    if len(months) > 2:
        return out("unsupported", reason="unsupported_shape")
    if len(years) == 1:
        years *= len(months)
    elif len(years) != len(months):
        return out("clarification_needed", reason="ambiguous_year")
    periods = [f"{y:04d}-{m:02d}" for m, y in zip(months, years)]
    compare = bool(_COMPARE & set(tokens))
    if len(periods) == 2:
        between = tokens[month_at[0] + 1:month_at[1]]
        while between and (between[0] == "de" or _YEAR.fullmatch(between[0])):  # "de 2026 a", "2026 a"
            between = between[1:]
        if between[:1] and between[0] in _RANGE or not compare or _PRODUCT & set(tokens):
            return out("unsupported", reason="unsupported_shape")  # range, sum or per-product comparison
        if periods[0] == periods[1]:
            return out("clarification_needed", reason="same_month_twice")
        earlier, later = sorted(periods)
        return out("supported", "revenue_comparison", {"earlier": earlier, "later": later})
    if compare:
        return out("clarification_needed", reason="comparison_needs_two_months")
    intent = "revenue_by_product" if _PRODUCT & set(tokens) else "monthly_revenue"
    return out("supported", intent, {"month": periods[0]})


def month_bounds(month: str) -> tuple[date, date]:
    """[first day, first day of next month) for "YYYY-MM"."""
    y, m = map(int, month.split("-"))
    return date(y, m, 1), date(y + m // 12, m % 12 + 1, 1)


def plan(intent: dict) -> list[tuple[str, str, str]]:
    """(purpose, month, template_id) of every query an intent needs: its answer plus a cross-check."""
    other = {"monthly_revenue": "revenue_by_product", "revenue_by_product": "monthly_revenue"}
    p = intent["params"]
    if intent["intent"] == "revenue_comparison":
        return [step for m in (p["earlier"], p["later"])
                for step in (("answer", m, "monthly_revenue"), ("cross_check", m, "revenue_by_product"))]
    return [("answer", p["month"], intent["intent"]), ("cross_check", p["month"], other[intent["intent"]])]


# ---------- answer ----------

_CENT = Decimal("0.01")


def _money(value: Any) -> str:
    return str(Decimal(value or 0).quantize(_CENT, ROUND_HALF_UP))


def compare(earlier: Decimal, later: Decimal) -> dict[str, Any]:
    delta = later - earlier
    if earlier == 0:
        return {"delta": _money(delta), "pct": None, "pct_unavailable_reason": "zero_denominator"}
    return {"delta": _money(delta), "pct": _money(delta / earlier * 100), "pct_unavailable_reason": None}


def _brl(value: str) -> str:
    sign, digits = ("-", value[1:]) if value.startswith("-") else ("", value)
    return f"{sign}R$ {digits.replace('.', ',')}"


def _month_total(query: dict, month: str) -> dict[str, Any]:
    rec = [q for q in query["queries"] if q["purpose"] == "answer" and q["month"] == month][0]
    row = rec["rows"][0]
    return {"month": month, "revenue": _money(row["revenue"]) if row["orders"] else None, "orders": row["orders"]}


def _claims(figures: dict | None, intent: dict, product_rows: list[dict]) -> list[dict]:
    claims: list[dict] = []

    def add(kind: str, key: str, subject: str, value: Any) -> None:
        claims.append({"id": f"{kind}_{key}", "kind": kind, "subject": subject, "value": value})

    if figures is None:
        return claims
    months = [figures["earlier"], figures["later"]] if "earlier" in figures else [figures]
    for f in months:
        if f["orders"]:
            add("revenue", f["month"], f["month"], f["revenue"])
            add("orders", f["month"], f["month"], f["orders"])
    if intent["intent"] == "revenue_by_product":
        for rank, row in enumerate(product_rows, start=1):
            subject = f"{figures['month']} produto {row['product_code']}"
            add("revenue", f"{figures['month']}_{row['product_code']}", subject, _money(row["revenue"]))
            add("rank", f"{figures['month']}_{row['product_code']}", subject, rank)
    if "earlier" in figures and figures["delta"] is not None:
        a, b = figures["earlier"]["month"], figures["later"]["month"]
        key, subject = f"{a}_{b}", f"{b} vs {a}"
        add("delta", key, subject, figures["delta"])
        if figures["pct"] is not None:
            add("pct", key, subject, figures["pct"])
    return claims


def narrate(claims: list[dict]) -> str:
    """Deterministic pt-BR text built only from the claims; describes values, never causes."""
    words = {
        "revenue": lambda c: f"Receita {c['subject']}: {_brl(c['value'])}.",
        "orders": lambda c: f"Pedidos concluídos {c['subject']}: {c['value']}.",
        "rank": lambda c: f"Posição no ranking {c['subject']}: {c['value']}º.",
        "delta": lambda c: f"Variação {c['subject']}: {_brl(c['value'])}.",
        "pct": lambda c: f"Variação percentual {c['subject']}: {c['value'].replace('.', ',')}%.",
    }
    return " ".join(words[c["kind"]](c) for c in claims)


def build_answer(intent: dict, query: dict | None) -> dict[str, Any]:
    answer: dict[str, Any] = {
        "outcome": intent["outcome"], "intent": intent["intent"], "params": intent["params"],
        "message": _REFUSAL.get(intent["reason"] or "", ""), "figures": None, "table": None, "chart": None,
        "claims": [], "narrative": "", "limitations": list(LIMITATIONS), "truncated": False,
    }
    if intent["outcome"] != "supported":
        return answer

    truncated = any(q["truncated"] for q in query["queries"])
    product_rows: list[dict] = []
    if intent["intent"] == "revenue_comparison":
        earlier, later = (_month_total(query, intent["params"][k]) for k in ("earlier", "later"))
        empty = [f["month"] for f in (earlier, later) if not f["orders"]]
        diff = compare(Decimal(earlier["revenue"]), Decimal(later["revenue"])) if not empty else \
            {"delta": None, "pct": None, "pct_unavailable_reason": None}
        figures = {"earlier": earlier, "later": later, **diff}
        table = {"columns": ["month", "revenue", "orders"], "rows": [earlier, later]}
        points = [{"label": f["month"], "value": f["revenue"]} for f in (earlier, later)]
    else:
        month = intent["params"]["month"]
        rec = [q for q in query["queries"] if q["purpose"] == "answer"][0]
        if intent["intent"] == "monthly_revenue":
            figures = _month_total(query, month)
            table = {"columns": ["month", "revenue", "orders"], "rows": [figures]}
            points = [{"label": month, "value": figures["revenue"]}]
        else:
            product_rows = [{**r, "revenue": _money(r["revenue"])} for r in rec["rows"]]
            orders = sum(r["orders"] for r in product_rows)
            total = _money(sum(Decimal(r["revenue"]) for r in product_rows))
            figures = {"month": month, "revenue": total if orders else None, "orders": orders}
            table = {"columns": ["product_code", "revenue", "orders"], "rows": product_rows}
            points = [{"label": r["product_code"], "value": r["revenue"]} for r in product_rows]
        empty = [] if figures["orders"] else [month]

    if empty and intent["intent"] != "revenue_comparison":
        answer.update(outcome="no_data", message=f"Não há pedidos concluídos em {month} no escopo autorizado.")
    else:
        claims = _claims(figures, intent, product_rows)
        answer.update(
            outcome="no_data" if empty else "answered",
            message=(f"Não há pedidos concluídos em {' e '.join(empty)} no escopo autorizado; sem variação."
                     if empty else "Resposta calculada com consultas somente leitura no perfil demo_sp."),
            figures=figures, table=table,
            chart={"type": "bar", "x_label": "Mês" if intent["intent"] != "revenue_by_product" else "Produto",
                   "y_label": "Receita (BRL)", "points": points},
            claims=claims, narrative=narrate(claims),
        )
    answer["truncated"] = truncated
    if truncated:
        answer["limitations"].append(TRUNCATED_NOTE)
    return answer


# ---------- review ----------

def _cross_check(query: dict) -> str | None:
    """Per month: monthly_revenue total must equal the sum of revenue_by_product rows."""
    by_month: dict[str, dict[str, list]] = {}
    for q in query["queries"]:
        by_month.setdefault(q["month"], {})[q["template_id"]] = q["rows"]
    for month, recs in by_month.items():
        total = recs["monthly_revenue"][0]
        rows = recs["revenue_by_product"]
        if Decimal(total["revenue"] or 0) != sum((Decimal(r["revenue"]) for r in rows), Decimal(0)) or \
                total["orders"] != sum(r["orders"] for r in rows):
            return f"{month}: monthly total differs from the per-product sum"
    return None


def _dec(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _recompute(intent: dict, query: dict) -> dict[str, Any]:
    """The reviewer's own numbers, straight from the raw rows. Shares no code with build_answer on purpose:
    a bug in the calculation must not be approved by the same calculation."""
    p = intent["params"]
    comparison = intent["intent"] == "revenue_comparison"
    totals = {}
    for q in query["queries"]:
        if q["template_id"] == "monthly_revenue":
            row = q["rows"][0]
            totals[q["month"]] = (_dec(row["revenue"]) if row["orders"] else None, int(row["orders"]))
    months = [(m, *totals[m]) for m in ([p["earlier"], p["later"]] if comparison else [p["month"]])]
    facts: dict[str, Any] = {"months": months, "products": [], "delta": None, "pct": None, "zero_den": False,
                             "no_data": any(orders == 0 for _, _, orders in months)}
    if intent["intent"] == "revenue_by_product":
        rows = [q for q in query["queries"] if q["template_id"] == "revenue_by_product"][0]["rows"]
        facts["products"] = sorted(((r["product_code"], _dec(r["revenue"]), r["orders"]) for r in rows),
                                   key=lambda t: (-t[1], t[0]))
    if comparison and not facts["no_data"]:
        (_, earlier, _), (_, later, _) = months
        facts["delta"] = later - earlier
        if earlier == 0:
            facts["zero_den"] = True
        else:
            facts["pct"] = (facts["delta"] / earlier * 100).quantize(_CENT, ROUND_HALF_UP)
    return facts


def _arithmetic_ok(intent: dict, facts: dict, answer: dict) -> bool:
    if answer["outcome"] != ("no_data" if facts["no_data"] else "answered"):
        return False
    fig, table, chart = answer["figures"], answer["table"], answer["chart"]
    if facts["no_data"] and intent["intent"] != "revenue_comparison":
        return fig is None and table is None and chart is None

    def month_ok(f: dict, m: str, rev: Decimal | None, orders: int) -> bool:
        return f["month"] == m and _dec(f["revenue"]) == rev and f["orders"] == orders

    def points(expected: list[tuple[str, Decimal | None]]) -> bool:
        got = chart["points"]
        return chart["type"] == "bar" and len(got) == len(expected) and all(
            pt["label"] == label and _dec(pt["value"]) == value for pt, (label, value) in zip(got, expected))

    months = facts["months"]
    if intent["intent"] == "revenue_by_product":
        prods, rows = facts["products"], table["rows"]
        return (month_ok(fig, *months[0]) and len(rows) == len(prods)
                and all(r["product_code"] == c and _dec(r["revenue"]) == v and r["orders"] == o
                        for r, (c, v, o) in zip(rows, prods))
                and points([(c, v) for c, v, _ in prods]))
    figs = [fig["earlier"], fig["later"]] if intent["intent"] == "revenue_comparison" else [fig]
    ok = (all(month_ok(f, *m) for f, m in zip(figs, months)) and len(table["rows"]) == len(months)
          and all(month_ok(r, *m) for r, m in zip(table["rows"], months))
          and points([(m, rev) for m, rev, _ in months]))
    if intent["intent"] == "revenue_comparison":
        ok = (ok and _dec(fig["delta"]) == facts["delta"] and _dec(fig["pct"]) == facts["pct"]
              and fig["pct_unavailable_reason"] == ("zero_denominator" if facts["zero_den"] else None))
    return ok


def _claims_ok(intent: dict, facts: dict, claims: list[dict]) -> bool:
    expected: dict[tuple[str, str], Any] = {}
    for m, rev, orders in facts["months"]:
        if orders:
            expected[("revenue", m)], expected[("orders", m)] = rev, orders
    for rank, (code, rev, _) in enumerate(facts["products"], start=1):
        subject = f"{facts['months'][0][0]} produto {code}"
        expected[("revenue", subject)], expected[("rank", subject)] = rev, rank
    if facts["delta"] is not None:
        subject = f"{facts['months'][1][0]} vs {facts['months'][0][0]}"
        expected[("delta", subject)] = facts["delta"]
        if facts["pct"] is not None:
            expected[("pct", subject)] = facts["pct"]
    got: dict[tuple[str, str], Any] = {}
    for c in claims:
        key, value = (c["kind"], c["subject"]), c["value"]
        if key in got or (c["kind"] in ("orders", "rank") and type(value) is not int):
            return False
        got[key] = value if c["kind"] in ("orders", "rank") else _dec(value)
    return got == expected


def review(intent: dict, query: dict, answer: dict) -> dict[str, Any]:
    """Pure: recompute from the executed query rows with the reviewer's own code and compare with the answer."""
    facts = lambda: _recompute(intent, query)  # noqa: E731

    def bounds_ok(q: dict) -> bool:
        start, end = month_bounds(q["month"])
        return (q["params"] == {"start": start.isoformat(), "end": end.isoformat()}
                and q["sql"] == TEMPLATES[q["template_id"]] and q["sources"] == SOURCES[q["template_id"]])

    def text_of(a: dict) -> str:
        return _norm(f"{a['message']} {a['narrative']}")

    checks = [
        ("intent_template", lambda: parse_question(intent["question"]) == intent and intent["outcome"] == "supported"
         and answer["intent"] == intent["intent"]
         and answer["params"] == intent["params"]
         and [(q["purpose"], q["month"], q["template_id"]) for q in query["queries"]] == plan(intent),
         "queries match the plan of the parsed intent"),
        ("metric_period", lambda: all(bounds_ok(q) for q in query["queries"]),
         "fixed template SQL, sources and [start, end) month bounds"),
        ("identity", lambda: query["current_user"] == PROFILE["role"] and query["profile"] == PROFILE,
         f"queries ran as {PROFILE['role']} with profile {PROFILE['id']}"),
        ("cross_check_total", lambda: _cross_check(query) is None,
         "monthly total equals the per-product sum for every month"),
        ("arithmetic", lambda: _arithmetic_ok(intent, facts(), answer),
         "outcome, figures, table and chart recomputed independently from the query rows"),
        ("claims", lambda: _claims_ok(intent, facts(), answer["claims"]) and answer["narrative"] == narrate(answer["claims"]),
         "every claim matches an independently recomputed value; narrative is built from the claims"),
        ("no_causal_language", lambda: not _CAUSAL.search(text_of(answer)), "no causal wording in message or narrative"),
        ("truncation", lambda: answer["truncated"] == any(q["truncated"] for q in query["queries"])
         and (TRUNCATED_NOTE in answer["limitations"]) == answer["truncated"], "truncation is disclosed"),
    ]
    results = []
    for check_id, fn, detail in checks:
        try:
            passed = bool(fn())
        except (KeyError, IndexError, TypeError, ValueError, ArithmeticError):
            passed, detail = False, "malformed intent, query or answer"
        results.append({"id": check_id, "passed": passed, "detail": detail})
    verdict = "APPROVED" if all(c["passed"] for c in results) else "REJECTED"
    return {"verdict": verdict, "checks": results, "scope_note": SCOPE_NOTE}
