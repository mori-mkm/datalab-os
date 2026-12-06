"""Semantic layer of the `pg_commerce` source: plain dicts, no classes (contract §3, docs/analytics/SEMANTICS.md §2).

Metric, dimension and filter ids are the only identifiers the intent, the query builder and the review share.
Members come from the generator's constants; nothing here invents a metric or a member.
"""

from __future__ import annotations

from datalab.analytics_db.commerce_data import CATEGORIES, PRODUCTS, REGIONS_AUTHORIZED, REGIONS_DENIED, SEGMENTS

_BREAKDOWN = ["category", "product", "segment", "region"]

METRICS: dict[str, dict] = {
    "revenue": {"label": "Receita (pedidos concluídos)", "unit": "BRL",
                "definition": "SUM(net_line_amount) das linhas dos pedidos concluídos no período e filtros.",
                "ops": ["total", "by_dimension", "timeseries", "compare"], "dims": ["month", *_BREAKDOWN]},
    "orders": {"label": "Pedidos", "unit": "count",
               "definition": "COUNT(DISTINCT order_id) dos pedidos concluídos (com linha na categoria/produto da "
                             "linha, quando houver).",
               "ops": ["total", "by_dimension", "timeseries", "compare"], "dims": ["month", *_BREAKDOWN]},
    "customers": {"label": "Clientes", "unit": "count",
                  "definition": "COUNT(DISTINCT customer_id) dos mesmos pedidos concluídos.",
                  "ops": ["total", "by_dimension", "timeseries", "compare"], "dims": ["month", *_BREAKDOWN]},
    "avg_ticket": {"label": "Ticket médio", "unit": "BRL",
                   "definition": "Receita / COUNT(DISTINCT pedidos concluídos), mesma população; arredondado uma vez.",
                   "ops": ["total", "by_dimension", "timeseries", "compare"], "dims": ["month", "segment", "region"]},
    "items_sold": {"label": "Itens vendidos", "unit": "count",
                   "definition": "SUM(quantity) das linhas dos pedidos concluídos (unidades, não linhas).",
                   "ops": ["total", "by_dimension", "timeseries", "compare"], "dims": ["month", *_BREAKDOWN]},
    "revenue_share": {"label": "Participação na receita", "unit": "pct",
                      "definition": "Receita da linha / receita total do mesmo período e filtros, sem a dimensão, "
                                    "× 100.",
                      "ops": ["share"], "dims": _BREAKDOWN},
}
# Comparison operations over a metric (claims and KPIs of `compare`), not standalone metrics.
DELTAS = {"delta_abs": "Variação absoluta", "delta_pct": "Variação %"}

DIMENSIONS: dict[str, dict] = {
    "month": {"label": "Mês", "kind": "time", "key": "orders.order_date"},
    "category": {"label": "Categoria", "kind": "category", "key": "products.category"},
    "product": {"label": "Produto", "kind": "category", "key": "products.name"},
    "segment": {"label": "Segmento", "kind": "category", "key": "customers.segment"},
    "region": {"label": "Região", "kind": "category", "key": "orders.region"},
}
FILTERS: dict[str, list[str]] = {
    "category": list(CATEGORIES),
    "segment": list(SEGMENTS),
    "region": list(REGIONS_AUTHORIZED),
    "product": sorted({name for name, _ in PRODUCTS.values()}),
}
DENIED_REGIONS: list[str] = list(REGIONS_DENIED)

# pt-BR phrase (normalized: lowercase, no accents) -> metric id (SEMANTICS §5). Phrases mapped to None are
# ambiguous ("quantas vendas": orders or items_sold) and always need a clarification.
SYNONYMS: dict[str, str | None] = {
    "receita": "revenue", "faturamento": "revenue", "faturou": "revenue", "vendas": "revenue",
    "quanto vendemos": "revenue", "vendemos": "revenue", "vendeu": "revenue", "valor vendido": "revenue",
    "pedidos": "orders", "numero de pedidos": "orders", "quantidade de pedidos": "orders",
    "clientes": "customers", "numero de clientes": "customers", "compradores": "customers",
    "ticket": "avg_ticket", "ticket medio": "avg_ticket", "valor medio por pedido": "avg_ticket",
    "itens vendidos": "items_sold", "itens": "items_sold", "unidades": "items_sold", "unidades vendidas": "items_sold",
    "quantidade vendida": "items_sold", "quantidade de itens": "items_sold",
    "participacao": "revenue_share", "participacao na receita": "revenue_share", "fatia da receita": "revenue_share",
    "quantas vendas": None, "numero de vendas": None, "total de vendas": None,
}

COVERAGE = ("2025-01", "2026-11")
GRAIN = "month"
RANKING = {"default": 10, "max": 20}
OPERATIONS = ["total", "by_dimension", "timeseries", "compare", "share"]


def allowed() -> list[dict]:
    """Every allowed metric × operation × dimension triple (SEMANTICS §2 hard rules)."""
    out = []
    for metric, spec in METRICS.items():
        for op in spec["ops"]:
            if op in ("total", "compare"):
                out.append({"metric": metric, "operation": op, "dimension": None})
            elif op == "timeseries":
                out.append({"metric": metric, "operation": op, "dimension": "month"})
            else:
                out += [{"metric": metric, "operation": op, "dimension": d} for d in spec["dims"] if d != "month"]
    return out


def is_allowed(metric: str, operation: str, dimension: str | None) -> bool:
    return {"metric": metric, "operation": operation, "dimension": dimension} in allowed()


# Limitations shared by the answer (which adds them) and the review (which requires them by its own rules).
LIMITATION = {
    "scope": "Escopo: somente as regiões autorizadas (SP, MG, PR, RS) do perfil commerce_analyst; dados sensíveis "
             "excluídos. Totais e participações são dentro das regiões autorizadas.",
    "scope_uc": "Escopo: snapshot Delta estático registrado no Unity Catalog (exportado das views autorizadas: regiões SP, "
                "MG, PR, RS; dados sensíveis excluídos), NÃO sincronizado com o PostgreSQL; acesso decidido pelo Unity "
                "Catalog para o principal de runtime e imposto pelo storage (credenciais temporárias por tabela). Totais e participações são dentro das regiões autorizadas.",
    "eligibility": "Somente pedidos concluídos; pedidos cancelados não entram em nenhuma métrica.",
    "period": "Período mensal: do primeiro dia do mês (inclusive) ao primeiro dia do mês seguinte (exclusive).",
    "sample": "Amostra sintética; resultado descritivo, sem inferência ou previsão.",
    "non_additive": "Um pedido/cliente pode aparecer em mais de uma categoria ou produto: as partes não somam o total.",
    "non_additive_month": "Clientes por mês não somam: o mesmo cliente pode comprar em vários meses.",
    "share_rounding": "Participações arredondadas independentemente; a soma pode diferir de 100,00%.",
    "truncated": "Resultado truncado no limite de linhas: só as primeiras linhas aparecem; totais vêm de consulta "
                 "separada completa.",
    "delta_no_data": "Variação indisponível (no_data): um dos períodos não tem pedidos concluídos.",
    "delta_zero": "Variação % indisponível (zero_denominator): o valor do período anterior é zero.",
}


def _filters_text(filters: list[dict]) -> str:
    return "; ".join(f"{DIMENSIONS[f['dimension']]['label']} = {', '.join(f['values'])}" for f in filters)


def filters_note(intent: dict) -> str | None:
    """Disclosure of the applied filters (a limitation of every filtered answer)."""
    if not intent["filters"]:
        return None
    both = " (aplicados aos dois períodos)" if intent["operation"] == "compare" else ""
    return f"Filtros aplicados{both}: {_filters_text(intent['filters'])}."


def filter_tag(intent: dict) -> str:
    """Suffix of every claim subject and KPI label, so a filtered figure never reads as unfiltered."""
    return f" [{_filters_text(intent['filters'])}]" if intent["filters"] else ""
