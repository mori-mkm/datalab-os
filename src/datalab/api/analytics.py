"""GET /api/analytics/catalog: what the analytics profile can see. Never a 500: unavailable is a field."""

from __future__ import annotations

from fastapi import APIRouter, Request

from datalab.analytics_db.analysis import EXAMPLES, METRIC
from datalab.analytics_db.executor import PROFILE, AnalyticsDbError, discover

router = APIRouter(prefix="/api/analytics")


@router.get("/catalog")
def get_catalog(request: Request) -> dict:
    dsn = request.app.state.runs.settings.analytics_dsn
    resources, error = [], None
    if dsn is None:
        error = "not_configured"
    else:
        try:
            resources = discover(dsn.get_secret_value())
        except AnalyticsDbError as exc:
            error = exc.code
    return {"available": error is None, "error": error, "profile": PROFILE, "resources": resources,
            "metric": METRIC, "examples": EXAMPLES}
