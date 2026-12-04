"""GET /api/analytics/catalog and /preview/{resource}. Never a 500: unavailable is a field."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from datalab.analytics_db.analysis import EXAMPLES, METRIC
from datalab.analytics_db.executor import PREVIEWS, PROFILE, SOURCES, AnalyticsDbError, catalog, preview

router = APIRouter(prefix="/api/analytics")


@router.get("/catalog")
def get_catalog(request: Request) -> dict:
    dsn = request.app.state.runs.settings.analytics_dsn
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


@router.get("/preview/{resource}")
def get_preview(resource: str, request: Request) -> dict:
    if resource not in PREVIEWS:  # before any connection; the key never reaches SQL
        raise HTTPException(status_code=404, detail="unknown resource")
    dsn = request.app.state.runs.settings.analytics_dsn
    empty = {"resource": resource, "columns": [], "rows": [], "row_count": 0, "truncated": False,
             "sql": PREVIEWS[resource], "current_user": None}
    if dsn is None:
        return {**empty, "available": False, "error": "not_configured"}
    try:
        return {**preview(dsn.get_secret_value(), resource), "available": True, "error": None}
    except AnalyticsDbError as exc:
        return {**empty, "available": False, "error": exc.code}
