"""FastAPI app. Run with: uvicorn datalab.api.app:app --reload"""

from __future__ import annotations

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from datalab.api import analytics, gateway, graph, runs
from datalab.config import Settings, load_settings
from datalab.gateway.core import Gateway
from datalab.llm import OllamaClient
from datalab.services.run_service import RunService


MAX_BODY = 1024 * 1024


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    # No /docs, /redoc or /openapi.json: the API surface is not advertised to unauthenticated callers.
    app = FastAPI(title="DataLab OS", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def body_limit(request: Request, call_next):
        """1 MiB request bodies at most (the largest legitimate body is a 4 KB tool call), before any parsing.
        ponytail: checks Content-Length only; a chunked body without it is still read by the route."""
        size = request.headers.get("content-length")
        if size is not None and (not size.isdigit() or int(size) > MAX_BODY):
            return JSONResponse({"detail": {"code": "limit_exceeded"}}, status_code=413)
        return await call_next(request)
    app.state.runs = RunService(settings)
    app.state.gateway = Gateway(settings, app.state.runs)
    # Credentials (the session cookie) only for the explicit origin list; never "*".
    app.add_middleware(CORSMiddleware, allow_origins=[o for o in settings.cors_origins if o != "*"],
                       allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
    # Every /api/* route needs a verified principal (only /health is open); legacy routers are operator-only.
    operator_only = [Depends(gateway.operator)]
    app.include_router(graph.router, dependencies=operator_only)
    app.include_router(runs.router, dependencies=operator_only)
    app.include_router(analytics.router, dependencies=operator_only)
    app.include_router(gateway.session_router)
    app.include_router(gateway.router)

    @app.get("/health")
    def health() -> dict:
        client = OllamaClient(settings.ollama_url, settings.ollama_model)
        return {
            "status": "ok",
            "llm": {
                "mode": settings.llm_mode,
                "model": settings.ollama_model,
                "available": settings.llm_mode != "off" and client.available(),
            },
        }

    return app


app = create_app()
