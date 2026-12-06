"""Answer v2 for `pg_commerce` (contract §7): figures, table, chart and claims from the executed query rows only.

Money and percentages are 2 dp decimal strings (ROUND_HALF_UP), counts are ints, empty months are null points.
The narrative is built from the claims alone, with SEMANTICS §3 wording (descriptive, no cause, no forecast).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import re

from datalab.analytics_db.semantic import DELTAS, DIMENSIONS, LIMITATION, METRICS, filter_tag, filters_note

VERSION = "answer-v2"
_CENT = Decimal("0.01")
MESSAGES = {
    "sql_or_write": "Não executo SQL nem comandos de escrita. Pergunte sobre uma métrica do catálogo.",
    "sensitive_field": "Campos sensíveis (documentos, contatos) não estão disponíveis neste perfil.",
    "out_of_scope_region": "Este perfil consulta apenas as regiões autorizadas SP, MG, PR e RS.",
    "unsupported_metric": "Essa métrica não existe no catálogo (receita, pedidos, clientes, ticket médio, itens "
                          "vendidos, participação na receita).",
    "unsupported_dimension": "Essa quebra não é suportada (sem dimensão por cliente ou canal).",
    "unsupported_grain": "Só há granularidade mensal (sem média mensal, dia ou semana).",
    "unsupported_combination": "Essa combinação de métrica e dimensão não é permitida no catálogo.",
    "unsupported_shape": "Formato de pergunta não suportado: uma métrica, no máximo uma dimensão e um ou dois "
                         "períodos.",
    "multiple_metrics": "Pergunte uma métrica por vez.",
    "unknown_value": "Valor de filtro desconhecido: use os membros listados no catálogo.",
    "unrecognized_terms": "A pergunta tem termos que não reconheço. Veja as perguntas sugeridas no catálogo.",
    "causal_question": "Perguntas de causa (por que, motivo) não são respondidas: o resultado é só descritivo. "
                       "Pergunte, por exemplo: \"Compare a receita de dezembro de 2025 e janeiro de 2026\".",
    "negation_unsupported": "Exclusões (exceto, sem, fora de) não são suportadas: informe os membros desejados.",
    "compare_members_unsupported": "Na comparação os filtros valem para os dois períodos: escolha um único membro "
                                   "por dimensão (veja as opções).",
    "compare_side_filters": "Na comparação os filtros valem para os dois períodos. Escreva todos os filtros antes "
                            "dos meses ou depois deles, por exemplo: \"Compare a receita de SP na categoria Moda em "
                            "outubro e novembro de 2026\".",
    "llm_suggestion": "O modelo local sugeriu uma reformulação; nada foi calculado. Reenvie a pergunta sugerida "
                      "para responder com o parser determinístico e a revisão completa.",
    "invalid_intent": "A intenção proposta é inválida e foi recusada.",
    "invalid_limit": "O ranking aceita de 1 a 20 linhas.",
    "invalid_comparison": "A comparação precisa de dois períodos disjuntos e de mesmo tamanho.",
    "missing_metric": "Informe a métrica da pergunta.",
    "ambiguous_metric": "\"Vendas\" como contagem é ambíguo: pedidos ou itens vendidos?",
    "missing_period": "Informe o período (mês e ano com quatro dígitos).",
    "missing_year": "Informe o ano com quatro dígitos.",
    "relative_period": "Períodos relativos não são suportados: informe mês e ano.",
    "out_of_coverage": "O período está fora da cobertura dos dados (2025-01 a 2026-11).",
    "series_needs_two_months": "Uma série mensal precisa de pelo menos dois meses.",
    "ambiguous_dimension": "O nome é ao mesmo tempo categoria e produto: qual dos dois?",
    "missing_dimension": "Participação precisa de uma dimensão: categoria, produto, segmento ou região.",
    "comparison_needs_two_periods": "Para comparar, informe dois períodos.",
    "same_period_twice": "A comparação precisa de dois períodos diferentes.",
    "ambiguous_periods": "Dois períodos: comparar um com o outro ou somar o intervalo?",
    "invalid_range": "O início do intervalo vem depois do fim.",
}
ANSWERED = "Resposta calculada com consultas somente leitura no perfil commerce_analyst (regiões autorizadas)."
ANSWERED_UC = ("Resposta calculada pelo DuckDB (extensão unity_catalog) sobre o snapshot Delta do Unity Catalog, lido do "
               "object storage com credenciais temporárias emitidas pelo Unity Catalog para o principal de runtime "
               "(regiões autorizadas).")


def scope_key(intent: dict) -> str:
    return "scope_uc" if intent.get("source") == "uc_commerce" else "scope"
NO_DATA = "Não há pedidos concluídos no período e filtros pedidos, dentro das regiões autorizadas."


def money(value: Any) -> str:
    return str(Decimal(str(value)).quantize(_CENT, ROUND_HALF_UP))


def months(start: str, end: str) -> list[str]:
    y, m = map(int, start.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= end:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def period_label(span: dict) -> str:
    return span["start"] if span["start"] == span["end"] else f"{span['start']} a {span['end']}"


def value(metric: str, row: dict | None) -> Any:
    """Displayed value of `metric` from a builder row; None = no data (never 0 for an empty population)."""
    if row is None:
        return None
    if metric == "avg_ticket":
        return money(Decimal(str(row["revenue"])) / row["orders"]) if row["orders"] else None
    if metric in ("revenue", "revenue_share"):
        return None if row["revenue"] is None else money(row["revenue"])
    return row[metric] or None  # counts: 0 orders/customers or NULL items = empty population


_MONTH_PT = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
             "novembro", "dezembro"]


def _pt_number(v: Decimal, places: int) -> str:
    return f"{v:,.{places}f}".translate(str.maketrans(",.", ".,"))


def fmt(v: Any, unit: str) -> str:
    """pt-BR display: R$ 1.105.895,22 / 12,34% / 12.004."""
    d = Decimal(str(v))
    if unit == "BRL":
        return f"{'-' if d < 0 else ''}R$ {_pt_number(abs(d), 2)}"
    if unit == "pct":
        return f"{_pt_number(d, 2)}%"
    return _pt_number(d, 0)


def _months_pt(text: str) -> str:
    return re.sub(r"\b(\d{4})-(\d{2})\b", lambda m: f"{_MONTH_PT[int(m[2]) - 1]} de {m[1]}", text)


def narrate(claims: list[dict], metric: str) -> str:
    """Deterministic pt-BR text built only from the claims."""
    unit = METRICS[metric]["unit"] if metric in METRICS else "count"
    parts = []
    for c in claims:
        k, s, v = c["kind"], _months_pt(c["subject"]), c["value"]
        if k in METRICS:
            parts.append(f"{METRICS[k]['label']} em {s}: {fmt(v, METRICS[k]['unit'])}.")
        elif k == "share":
            parts.append(f"Participação na receita em {s}: {fmt(v, 'pct')}.")
        elif k == "rank":
            parts.append(f"Posição {v} no ranking: {s}.")
        elif k == "delta_abs":
            parts.append(f"{DELTAS[k]} {s}: {fmt(v, unit)}.")
        elif k == "delta_pct":
            parts.append(f"{DELTAS[k]} {s}: {fmt(v, 'pct')}.")
    return " ".join(parts + ["Valores dentro das regiões autorizadas."]) if parts else ""


def _base_limitations(intent: dict) -> list[str]:
    note = filters_note(intent) if intent["outcome"] == "supported" else None
    return [LIMITATION[k] for k in (scope_key(intent), "eligibility", "period", "sample")] + ([note] if note else [])


def limitations(intent: dict) -> list[str]:
    keys = []
    if intent["metric"] in ("orders", "customers") and intent["dimension"] in ("category", "product"):
        keys.append("non_additive")
    if intent["metric"] == "customers" and intent["operation"] == "timeseries":
        keys.append("non_additive_month")
    if intent["operation"] == "share":
        keys.append("share_rounding")
    return _base_limitations(intent) + [LIMITATION[k] for k in keys]


def _base(intent: dict) -> dict[str, Any]:
    return {"version": VERSION, "source": intent.get("source"), "outcome": intent["outcome"],
            "message": MESSAGES.get(intent["reason"] or "", ""), "clarification": intent["clarification"],
            "metric": intent["metric"], "operation": intent["operation"], "kpis": [], "table": None, "chart": None,
            "claims": [], "narrative": "", "limitations": _base_limitations(intent), "truncated": False}


def _claim(kind: str, subject: str, v: Any) -> dict:
    return {"id": f"{kind}:{subject}", "kind": kind, "subject": subject, "value": v}


def build_answer(intent: dict, query: dict | None) -> dict[str, Any]:
    answer = _base(intent)
    if intent["outcome"] != "supported" or not query:
        return answer
    metric, op, dim = intent["metric"], intent["operation"], intent["dimension"]
    spec = METRICS[metric]
    recs = {q["purpose"]: q for q in query["queries"]}
    rows = recs["answer"]["rows"]
    total_row = recs["total"]["rows"][0] if "total" in recs and recs["total"]["rows"] else None
    truncated = any(q["truncated"] for q in query["queries"])
    extra = metric == "avg_ticket"  # avg_ticket rows also show revenue and orders, so they can be checked

    def table_row(first: str, label: str, row: dict | None) -> dict:
        out = {first: label, metric: value(metric, row)}
        if extra:
            out |= {"revenue": value("revenue", row), "orders": value("orders", row)}
        return out

    cols_extra = ["revenue", "orders"] if extra else []
    kpis: list[dict] = []
    claims: list[dict] = []
    limits = limitations(intent)
    chart_x = "Período"
    if op in ("total", "compare"):
        if op == "total":
            sides = [(period_label(intent["period"]), rows[0] if rows else None)]
        else:
            by_key = {r["key"]: r for r in rows}
            sides = [(period_label(intent["comparison"][s]), by_key.get(s)) for s in ("earlier", "later")]
        table_rows = [table_row("period", label, r) for label, r in sides]
        if all(r[metric] is None for r in table_rows):
            return {**answer, "outcome": "no_data", "message": NO_DATA}
        table = {"columns": ["period", metric, *cols_extra], "rows": table_rows}
        points = [{"label": r["period"], "value": r[metric]} for r in table_rows]
        for r in table_rows:
            if r[metric] is not None:
                kpis.append({"id": metric if op == "total" else ("earlier", "later")[len(kpis)],
                             "label": f"{spec['label']} {r['period']}", "value": r[metric], "unit": spec["unit"]})
                claims.append(_claim(metric, r["period"], r[metric]))
            elif op == "compare":
                kpis.append({"id": ("earlier", "later")[len(kpis)], "label": f"{spec['label']} {r['period']}",
                             "value": None, "unit": spec["unit"]})
        if op == "compare":
            (le, e), (ll, later) = [(r["period"], r[metric]) for r in table_rows]
            subject = f"{ll} vs {le}"
            d_abs = d_pct = None
            if e is None or later is None:
                limits.append(LIMITATION["delta_no_data"])
            else:
                exact = Decimal(str(later)) - Decimal(str(e))
                d_abs = money(exact) if spec["unit"] == "BRL" else int(exact)
                if Decimal(str(e)) == 0:
                    limits.append(LIMITATION["delta_zero"])
                else:
                    d_pct = money(exact / Decimal(str(e)) * 100)
            kpis += [{"id": "delta_abs", "label": f"{DELTAS['delta_abs']} {subject}", "value": d_abs,
                      "unit": spec["unit"]},
                     {"id": "delta_pct", "label": f"{DELTAS['delta_pct']} {subject}", "value": d_pct, "unit": "pct"}]
            claims += [_claim(k, subject, v) for k, v in (("delta_abs", d_abs), ("delta_pct", d_pct)) if v is not None]
    else:
        total = value(metric, total_row)
        label = period_label(intent["period"])
        if op == "timeseries":
            by_key = {r["key"]: r for r in rows}
            table_rows = [table_row("month", m, by_key.get(m)) for m in months(**intent["period"])]
            if total is None or all(r[metric] is None for r in table_rows):
                return {**answer, "outcome": "no_data", "message": NO_DATA}
            table = {"columns": ["month", metric, *cols_extra], "rows": table_rows}
            points = [{"label": r["month"], "value": r[metric]} for r in table_rows]
            claims += [_claim(metric, r["month"], r[metric]) for r in table_rows if r[metric] is not None]
            chart_x = DIMENSIONS["month"]["label"]
        else:
            if not rows or total is None or (op == "share" and Decimal(total) == 0):
                return {**answer, "outcome": "no_data", "message": NO_DATA}
            chart_x = DIMENSIONS[dim]["label"]
            table_rows = []
            for rank, r in enumerate(rows, start=1):
                subject = f"{label} | {chart_x} {r['key']}"
                if op == "share":
                    rev = value("revenue", r)
                    share = money(Decimal(rev) / Decimal(total) * 100)
                    table_rows.append({dim: r["key"], "revenue": rev, "revenue_share": share})
                    claims += [_claim("revenue", subject, rev), _claim("share", subject, share)]
                else:
                    table_rows.append(table_row(dim, r["key"], r))
                    claims.append(_claim(metric, subject, table_rows[-1][metric]))
                claims.append(_claim("rank", subject, rank))
            shown = "revenue_share" if op == "share" else metric
            table = {"columns": [dim, "revenue", "revenue_share"] if op == "share" else [dim, metric, *cols_extra],
                     "rows": table_rows}
            points = [{"label": r[dim], "value": r[shown]} for r in table_rows]
        total_metric = "revenue" if op == "share" else metric
        kpis.append({"id": f"{total_metric}_total", "label": f"{METRICS[total_metric]['label']} {label} (total)",
                     "value": total, "unit": METRICS[total_metric]["unit"]})
        claims.insert(0, _claim(total_metric, label, total))
    if truncated:
        limits.append(LIMITATION["truncated"])
    tag = filter_tag(intent)  # filtered figures never read as unfiltered
    claims = [_claim(c["kind"], c["subject"] + tag, c["value"]) for c in claims]
    kpis = [{**k, "label": k["label"] + tag} for k in kpis]
    y_metric = "revenue_share" if op == "share" else metric
    chart = {"type": "line" if op == "timeseries" else "bar", "x_label": chart_x,
             "y_label": f"{METRICS[y_metric]['label']} ({METRICS[y_metric]['unit']})", "points": points}
    return {**answer, "outcome": "answered",
            "message": ANSWERED_UC if intent.get("source") == "uc_commerce" else ANSWERED, "kpis": kpis, "table": table, "chart": chart,
            "claims": claims, "narrative": narrate(claims, metric), "limitations": limits, "truncated": truncated}
