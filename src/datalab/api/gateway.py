"""Authentication for every /api/* route and the DataLab AI Gateway endpoints (ANALYTICS-006 C3)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel

from datalab.gateway.core import AuthError, Gateway, read_principals, expired
from datalab.gateway.registry import TOOLS
import httpx

COOKIE = "datalab_session"


def _gateway(request: Request) -> Gateway:
    return request.app.state.gateway


def _unauthenticated(request: Request, code: str) -> HTTPException:
    if request.url.path.startswith("/api/gateway"):
        _gateway(request).audit_unauthenticated(request.url.path, code,
                                                request.client.host if request.client else None)
    return HTTPException(401, detail={"code": code}, headers={"WWW-Authenticate": "Bearer"})


def principal(request: Request) -> str:
    """Bearer token first, else the operator session cookie. Anything else in the request is ignored."""
    gw = _gateway(request)
    header = request.headers.get("authorization")
    if header is not None:
        scheme, _, token = header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise _unauthenticated(request, "unauthenticated")
        try:
            return gw.authenticate(token.strip())
        except AuthError as exc:
            raise _unauthenticated(request, exc.code) from None
    sid = request.cookies.get(COOKIE)
    found = gw.session(sid) if sid else None
    # CSRF: SameSite ignores ports, so another local site is "same-site"; a cookie-authenticated write must come
    # from a listed origin (browsers always send Origin on POST/DELETE).
    origin = request.headers.get("origin")
    if found is not None and request.method not in ("GET", "HEAD", "OPTIONS") and origin is not None \
            and origin not in gw.settings.cors_origins:
        found = None
    if found is None:
        raise _unauthenticated(request, "unauthenticated")
    return found


def operator(request: Request, who: str = Depends(principal)) -> str:
    if _gateway(request).kind(who) != "operator":
        raise HTTPException(403, detail={"code": "operator_only"})
    return who


# ---------- session (no auth dependency: this is the sign-in) ----------

session_router = APIRouter(prefix="/api")


class SessionRequest(BaseModel):
    token: str


@session_router.post("/session")
def open_session(body: SessionRequest, request: Request, response: Response) -> dict:
    gw = _gateway(request)
    try:
        who = gw.authenticate(body.token.strip())
    except AuthError as exc:
        raise HTTPException(401, detail={"code": exc.code}) from None
    if gw.kind(who) != "operator":
        raise HTTPException(403, detail={"code": "operator_only"})
    response.set_cookie(COOKIE, gw.open_session(who, body.token.strip()), max_age=12 * 3600, path="/", httponly=True, samesite="strict")
    return {"principal": who}


@session_router.get("/session")
def get_session(who: str = Depends(principal)) -> dict:
    return {"principal": who}


@session_router.delete("/session")
def close_session(request: Request, response: Response) -> dict:
    sid = request.cookies.get(COOKIE)
    if sid:
        _gateway(request).close_session(sid)
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
    return {"ok": True}


# ---------- gateway ----------

router = APIRouter(prefix="/api/gateway")


class CallRequest(BaseModel):
    tool: Any = None
    arguments: Any = None
    client: Any = None
    correlation_id: Any = None


@router.get("/tools")
def list_tools(request: Request, who: str = Depends(principal)) -> list[dict]:
    return _gateway(request).visible_tools(who)


@router.post("/call")
def call_tool(body: CallRequest, request: Request, who: str = Depends(principal)) -> dict:
    """Always 200 once authenticated; the decision and any error are in the envelope."""
    # provenance label only (never authorization): bearer callers are MCP clients, cookie callers the UI playground
    channel = "mcp" if request.headers.get("authorization") else "playground"
    return _gateway(request).call(who, body.tool, body.arguments, body.client, body.correlation_id, channel)


@router.get("/overview")
def overview(request: Request, _: str = Depends(operator)) -> dict:
    gw = _gateway(request)
    settings = gw.settings
    tokens = read_principals(settings.gateway_state_dir)

    def token_state(pid: str) -> str:
        entry = tokens.get(pid)
        return "missing" if not isinstance(entry, dict) else "expired" if expired(entry) else "active"

    principals = [{"id": pid, "kind": p["kind"], "auth": "bearer+session" if p["kind"] == "operator" else "bearer",
                   "tools": p["tools"], "sources": p["sources"], "run_scope": p["run_scope"],
                   "token_state": token_state(pid), "expires_at": (tokens.get(pid) or {}).get("expires_at")}
                  for pid, p in gw.policy.items()]
    tools = [{**t, "allowed_principals": sorted(pid for pid, p in gw.policy.items() if name in p["tools"])}
             for name, t in TOOLS.items()]
    policies = [{"principal": pid, "kind": p["kind"], "tools": p["tools"], "sources": p["sources"],
                 "run_scope": p["run_scope"], "limits": p["limits"], "file": settings.gateway_policy.name}
                for pid, p in gw.policy.items()]
    servers = [{"id": "datalab-mcp", "name": "DataLab MCP server", "transport": "stdio",
                "command": "python -m datalab.gateway.mcp_server", "gateway": "/api/gateway",
                "auth": "bearer token file (DATALAB_GATEWAY_TOKEN_FILE)", "tools": len(TOOLS),
                "state": "registered"}]
    return {"stats": gw.stats(), "servers": servers, "tools": tools, "principals": principals,
            "policies": policies, "models": {"providers": [_ollama(settings)]},
            "unity_gateway": {"state": "BLOCKED",
                              "detail": "No authorized Databricks workspace on this host. The official Unity Gateway "
                                        "is a managed Databricks service: it needs a Streamable HTTP MCP server "
                                        "reachable from the workspace; DataLab serves stdio on loopback only, and Unity "
                                        "Catalog OSS has no gateway (docs/analytics/UNITY_GATEWAY.md)."}}


def _ollama(settings) -> dict:
    """Model registry: real state only; no inference through the gateway this round (L01 blocked by host RAM).
    state: configured (set, disabled by DATALAB_LLM=off) | available (Ollama answers and lists it) | unavailable.
    verified: an evaluation ran against it (the 48-question L01 set has not run live -> false). experimental: optional
    fallback paths. Availability is per model: Ollama's model list, not only that the daemon answers."""
    up, listed = False, set()
    try:
        r = httpx.get(settings.ollama_url.rstrip("/") + "/api/tags", timeout=2)
        up, listed = r.status_code == 200, {m.get("name") for m in r.json().get("models", [])}
    except (httpx.HTTPError, ValueError, AttributeError):
        pass

    def state(model: str, enabled: bool) -> str:
        if not enabled:
            return "configured"
        return "available" if up and model in listed else "unavailable"

    return {"id": "ollama", "kind": "local (no paid provider)", "state": "available" if up else "unavailable",
            "models": [
                {"id": settings.ollama_model, "role": "head_ds, report", "experimental": False, "verified": False,
                 "state": state(settings.ollama_model, settings.llm_mode != "off")},
                {"id": settings.analytics_parser_model, "role": "analytics intent fallback", "experimental": True,
                 "verified": False,
                 "state": state(settings.analytics_parser_model, settings.analytics_llm_parser == "auto")}]}


@router.get("/audit")
def audit(request: Request, _: str = Depends(operator), limit: int = Query(100, ge=1, le=500),
          principal: str | None = None, tool: str | None = None, decision: str | None = None) -> list[dict]:
    """Newest first."""
    out = []
    for record in reversed(_gateway(request).read_audit()):
        if ((principal is None or record.get("principal") == principal) and (tool is None or record.get("tool") == tool)
                and (decision is None or record.get("decision") == decision)):
            out.append(record)
            if len(out) == limit:
                break
    return out
