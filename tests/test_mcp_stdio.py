"""ANALYTICS-006 C6 with a real MCP client over stdio: `mcp.Client` spawns `python -m datalab.gateway.mcp_server`,
which talks to a real uvicorn API on a free loopback port (tmp workspace, tmp gateway state). No direct calls."""

from __future__ import annotations

import json
import socket
import sys
import threading
import time

import anyio
import pytest
import uvicorn
from conftest import gateway_token
from mcp import Client, StdioServerParameters
from mcp.types import Implementation

from datalab.gateway.registry import TOOLS


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def api_url(settings):
    from datalab.api.app import create_app  # lazy: importing the app module loads the root .env

    gateway_token(settings)  # moves the gateway state into tmp
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(settings), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not server.started:
        assert time.time() < deadline, "API did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


def _params(settings, url: str, principal: str | None) -> StdioServerParameters:
    if principal is None:
        token_file = settings.workspace_dir.parent / "bad.token"
        token_file.write_text("not-a-token", encoding="utf-8")
    else:
        gateway_token(settings, principal)
        token_file = settings.gateway_state_dir / "tokens" / f"{principal}.token"
    return StdioServerParameters(command=sys.executable, args=["-m", "datalab.gateway.mcp_server"],
                                 env={"DATALAB_GATEWAY_URL": url, "DATALAB_GATEWAY_TOKEN_FILE": str(token_file)})


def _session(params, work):
    async def main():
        async with Client(params, mode="legacy", client_info=Implementation(name="pytest-mcp", version="9")) as c:
            return await work(c)

    return anyio.run(main)


def _envelope(result) -> dict:
    assert json.loads(result.content[0].text) == result.structured_content  # text block = the same JSON
    return result.structured_content


def test_m01_m06_analyst_session(settings, api_url):
    async def work(c):
        listed = await c.list_tools()
        sources = await c.call_tool("discover_sources", {})
        bad = await c.call_tool("run_analysis", {"question": "Receita", "source": "pg_commerce", "sql": "DROP"})
        denied = await c.call_tool("run_analysis", {"question": "Receita", "source": "pg_fixture"})
        run = await c.call_tool("run_analysis", {"question": "Qual o CPF dos clientes?", "source": "pg_commerce",
                                                 "wait_seconds": 20})
        return c.server_info, listed, sources, bad, denied, run

    info, listed, sources, bad, denied, run = _session(_params(settings, api_url, "analyst_agent"), work)
    assert info.name == "datalab-mcp"  # M01 initialize handshake
    assert [t.name for t in listed.tools] == list(TOOLS)  # M02
    assert listed.tools[3].input_schema == TOOLS["run_analysis"]["input_schema"]  # verbatim
    env = _envelope(sources)  # M03
    assert sources.is_error is False and env["ok"] and env["principal"] == "analyst_agent"
    assert [s["id"] for s in env["result"]["sources"]] == ["pg_commerce", "uc_commerce"]
    assert bad.is_error and _envelope(bad)["error"]["code"] == "invalid_arguments"  # M05
    assert denied.is_error and _envelope(denied)["error"]["code"] == "access_denied"  # M04
    env = _envelope(run)  # M06: the same graph, provenance from the token, clientInfo only as a label
    assert run.is_error is False and env["result"]["status"] == "completed" and "kpis" not in env["result"]["answer"]
    run_json = json.loads((settings.workspace_dir / env["run_id"] / "run.json").read_text(encoding="utf-8"))
    assert run_json["origin"]["channel"] == "mcp" and run_json["origin"]["principal"] == "analyst_agent"
    assert run_json["origin"]["client"] == "pytest-mcp/9"
    audit = (settings.workspace_dir / "gateway" / "audit.jsonl").read_text(encoding="utf-8")
    assert audit.count('"client": "pytest-mcp/9"') == 4
    for token in (settings.gateway_state_dir / "tokens").glob("*.token"):
        assert token.read_text(encoding="utf-8") not in audit


def test_m07_catalog_reader_sees_and_gets_only_its_tools(settings, api_url):
    async def work(c):
        return await c.list_tools(), await c.call_tool("export_analysis", {"run_id": "run_20260101_000000_abcd",
                                                                           "format": "csv"})

    listed, denied = _session(_params(settings, api_url, "catalog_reader"), work)
    assert [t.name for t in listed.tools] == ["discover_sources", "list_metrics", "describe_resource"]
    assert denied.is_error and _envelope(denied)["error"]["code"] == "access_denied"


def test_m08_bad_token_and_gateway_down_are_tool_errors(settings, api_url):
    async def work(c):
        return await c.call_tool("list_metrics", {})

    refused = _session(_params(settings, api_url, None), work)
    assert refused.is_error and _envelope(refused)["error"]["code"] == "unauthenticated"
    down = _session(_params(settings, f"http://127.0.0.1:{_free_port()}", "analyst_agent"), work)
    assert down.is_error and _envelope(down)["error"]["code"] == "unavailable"  # no local fallback
