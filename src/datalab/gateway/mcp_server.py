"""DataLab MCP server (contract C6): a thin stdio adapter in front of the DataLab AI Gateway.

It holds only its own principal token (read from DATALAB_GATEWAY_TOKEN_FILE) and never touches data services:
tools/list and tools/call are forwarded to the API's /api/gateway endpoints, which decide everything.
Run: python -m datalab.gateway.mcp_server
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import anyio
import httpx
import mcp.server.stdio
from mcp import types
from mcp.server.lowlevel import Server

URL = os.environ.get("DATALAB_GATEWAY_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = httpx.Timeout(45.0, connect=5.0)  # above the longest tool timeout (run_analysis 30 s)


def _token() -> str:
    path = os.environ.get("DATALAB_GATEWAY_TOKEN_FILE")
    try:
        return Path(path).read_text(encoding="utf-8").strip() if path else ""
    except OSError:
        return ""


def _headers() -> dict:
    return {"Authorization": f"Bearer {_token()}"}


def _failure(tool: str, code: str, message: str) -> dict:
    return {"call_id": None, "correlation_id": None, "principal": None, "tool": tool, "decision": "deny"
            if code == "unauthenticated" else "allow", "ok": False, "status": "error", "result": None,
            "error": {"code": code, "message": message}, "run_id": None, "duration_ms": None}


async def list_tools(ctx, params) -> types.ListToolsResult:
    async with httpx.AsyncClient(timeout=TIMEOUT) as http:
        r = await http.get(f"{URL}/api/gateway/tools", headers=_headers())
    r.raise_for_status()  # a protocol error: the client sees the listing failed (no local fallback)
    return types.ListToolsResult(tools=[
        types.Tool(name=t["name"], title=t.get("title"), description=t.get("description"),
                   input_schema=t["input_schema"]) for t in r.json()])


async def call_tool(ctx, params) -> types.CallToolResult:
    info = getattr(ctx.session.client_params, "client_info", None) if ctx.session.client_params else None
    client = {"name": info.name, "version": info.version} if info else None
    body = {"tool": params.name, "arguments": params.arguments or {}, "client": client}
    if not _token():  # missing/empty token file: say so (httpx would refuse an empty Bearer header locally)
        envelope = _failure(params.name, "unauthenticated", "no token: DATALAB_GATEWAY_TOKEN_FILE is missing or empty")
        return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(envelope))],
                                    structured_content=envelope, is_error=True)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as http:
            r = await http.post(f"{URL}/api/gateway/call", json=body, headers=_headers())
        if r.status_code == 401:
            envelope = _failure(params.name, (r.json().get("detail") or {}).get("code", "unauthenticated"),
                                "the gateway refused this server's token")
        elif r.status_code != 200:
            envelope = _failure(params.name, "unavailable", f"gateway answered HTTP {r.status_code}")
        else:
            envelope = r.json()
    except (httpx.HTTPError, ValueError):
        envelope = _failure(params.name, "unavailable", "the DataLab gateway is unreachable")
    return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(envelope, ensure_ascii=False))],
                                structured_content=envelope, is_error=not envelope.get("ok"))


server = Server("datalab-mcp", version="0.7.0", on_list_tools=list_tools, on_call_tool=call_tool)


async def main() -> None:
    async with mcp.server.stdio.stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
