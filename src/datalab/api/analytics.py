"""GET /api/analytics/sources, /catalog and /preview/{resource}. Never a 500: unavailable is a field."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from datalab.analytics_db import semantic, sources, uc_engine
from datalab.analytics_db.analysis import EXAMPLES, METRIC
from datalab.analytics_db.executor import (
    COMMERCE_PREVIEWS, COMMERCE_PROFILE, PREVIEWS, PROFILE, SOURCES, AnalyticsDbError, _catalog, _preview_commerce,
    catalog, preview,
)

router = APIRouter(prefix="/api/analytics")

# Suggested pg_commerce questions per operation; every one parses `supported` (tested).
SUGGESTED = {
    "total": ["Qual foi a receita de outubro de 2026?", "Quantos clientes tiveram pedidos concluídos em novembro de 2026?",
              "Qual o ticket médio de janeiro a março de 2026?"],
    "by_dimension": ["Receita por categoria em novembro de 2026", "Top 5 produtos por itens vendidos em 2025",
                     "Ticket médio por segmento em outubro de 2026"],
    "timeseries": ["Evolução mensal da receita em 2025", "Pedidos por mês de janeiro a novembro de 2026"],
    "compare": ["Compare a receita de outubro e novembro de 2026",
                "Compare os pedidos de dezembro de 2025 e janeiro de 2026"],
    "share": ["Participação na receita por categoria em 2025", "Participação na receita por região em novembro de 2026"],
}


def _source(settings, source: str) -> str:
    if source not in sources.SOURCES or sources.status(settings, source) != "available":
        raise HTTPException(status_code=404, detail="unknown source")
    return source


@router.get("/sources")
def get_sources(request: Request) -> list[dict]:
    return sources.public(request.app.state.runs.settings)


@router.get("/catalog")
def get_catalog(request: Request, source: str = sources.DEFAULT) -> dict:
    settings = request.app.state.runs.settings
    return source_catalog(settings, _source(settings, source))


def source_catalog(settings, source: str) -> dict:
    """Catalog of an available source (also used by the gateway's describe_resource)."""
    if source == "pg_commerce":
        return _commerce_catalog(settings)
    if source == "uc_commerce":
        return {**uc_engine.catalog(settings), "semantic": _semantic(), "suggested": SUGGESTED}
    dsn = settings.analytics_dsn
    found, error = {"resources": [], "observed": None, "enforcement": []}, None
    if dsn is None:
        error = "not_configured"
    else:
        try:
            found = catalog(dsn.get_secret_value())
        except AnalyticsDbError as exc:
            error = exc.code
    resources = [{**r, "preview": r["name"] in PREVIEWS} for r in found["resources"]]
    metric = {**METRIC, "sources": sorted({s for names in SOURCES.values() for s in names})}
    return {"available": error is None, "error": error, "profile": PROFILE, "resources": resources,
            "metric": metric, "examples": EXAMPLES, "observed": found["observed"],
            "enforcement": found["enforcement"]}


def _commerce_catalog(settings) -> dict:
    found, error = {"resources": [], "observed": None, "enforcement": []}, None
    try:
        found = _catalog(sources.dsn(settings, "pg_commerce"), COMMERCE_PROFILE)
    except AnalyticsDbError as exc:
        error = exc.code
    resources = [{**r, "preview": r["name"] in COMMERCE_PREVIEWS} for r in found["resources"]]
    return {"available": error is None, "error": error, "source": "pg_commerce", "profile": COMMERCE_PROFILE,
            "resources": resources, "observed": found["observed"], "enforcement": found["enforcement"],
            "semantic": _semantic(), "suggested": SUGGESTED}


def _semantic() -> dict:
    return {"metrics": semantic.METRICS, "dimensions": semantic.DIMENSIONS,
            "filters": semantic.FILTERS, "allowed": semantic.allowed(), "coverage": list(semantic.COVERAGE),
            "ranking": semantic.RANKING}


@router.get("/preview/{resource}")
def get_preview(resource: str, request: Request, source: str = sources.DEFAULT) -> dict:
    settings = request.app.state.runs.settings
    source = _source(settings, source)
    if source == "uc_commerce":  # no UC preview this round (contract C5)
        raise HTTPException(status_code=404, detail="unknown resource")
    commerce = source == "pg_commerce"
    allowed = COMMERCE_PREVIEWS if commerce else PREVIEWS
    if resource not in allowed:  # before any connection; the key never reaches SQL
        raise HTTPException(status_code=404, detail="unknown resource")
    empty = {"resource": resource, "columns": [], "rows": [], "row_count": 0, "truncated": False,
             "sql": allowed[resource], "current_user": None}
    if not commerce and settings.analytics_dsn is None:
        return {**empty, "available": False, "error": "not_configured"}
    try:
        if commerce:
            return {**_preview_commerce(sources.dsn(settings, "pg_commerce"), resource), "available": True,
                    "error": None}
        return {**preview(settings.analytics_dsn.get_secret_value(), resource), "available": True, "error": None}
    except AnalyticsDbError as exc:
        return {**empty, "available": False, "error": exc.code}
