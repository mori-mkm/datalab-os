from __future__ import annotations

from fastapi import APIRouter

from datalab.graphs import organization, sql_analytics
from datalab.schemas.run import RunMode

router = APIRouter(prefix="/api")


@router.get("/graph")
def get_graph_metadata(mode: RunMode | None = None) -> dict:
    return (sql_analytics if mode == "analytics" else organization).graph_metadata()
