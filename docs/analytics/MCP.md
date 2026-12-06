# DataLab MCP server and the DataLab AI Gateway (ANALYTICS-006, v0.7)

The MCP server is `python -m datalab.gateway.mcp_server` (official `mcp` Python SDK 2.3.0, **stdio** transport,
handshake protocol 2025-11-25 and stateless 2026-07-28). It is only a protocol adapter: it holds one principal token
(read from `DATALAB_GATEWAY_TOKEN_FILE`) and forwards `tools/list` / `tools/call` to the API's
`/api/gateway/{tools,call}`, where the **DataLab AI Gateway** authenticates, applies the policy, validates, limits,
executes the existing analytics flow (same LangGraph graph, same independent review), guards the output and audits.
It is not Databricks Unity Gateway (see `UNITY_GATEWAY.md`).

## Tools
`discover_sources`, `list_metrics`, `describe_resource`, `run_analysis`, `get_analysis_status`, `get_analysis_result`,
`get_analysis_review`, `list_analyses`, `export_analysis`. Each principal discovers only what its policy allows, and
calling an undiscovered tool is denied the same way. There is no tool for SQL, shell, Python, files, credentials,
administration, policy changes, writes or storage.

## Principals (`configs/gateway/policy.yaml`; tokens in git-ignored `infra/gateway/.state/`)
| Principal | Tools | Sources | Runs |
|---|---|---|---|
| operator (UI) | all 9 | pg_fixture, pg_commerce, uc_commerce | all |
| analyst_agent | all 9 | pg_commerce, uc_commerce | its own |
| catalog_reader | discover_sources, list_metrics, describe_resource | pg_commerce, uc_commerce | none |
| noaccess_agent | none | none | none |

Re-issue tokens with `.\.venv\Scripts\python.exe scripts\gateway_admin.py issue [--principal X] [--ttl-hours N]`
(prints paths only). These are local service identities, not corporate user authentication.

## Claude Code (opt-in, per invocation; nothing global is changed)
`configs/mcp/claude.mcp.json` points at `http://127.0.0.1:8000` with the `analyst_agent` token file (relative paths:
run from the repo root). Use another port by copying the file and editing `DATALAB_GATEWAY_URL`.
```powershell
claude --mcp-config configs\mcp\claude.mcp.json --strict-mcp-config --allowedTools "mcp__datalab"
```
To make it permanent for this project only, review the file and copy it to `.mcp.json` yourself
(Claude Code asks for approval of project servers).

## Codex CLI (per invocation with `-c`; `~/.codex/config.toml` untouched)
```powershell
$root = (Get-Location).Path -replace '\\','/'
codex exec -c "mcp_servers.datalab.command='$root/.venv/Scripts/python.exe'" `
  -c "mcp_servers.datalab.args=['-m','datalab.gateway.mcp_server']" -c "mcp_servers.datalab.cwd='$root'" `
  -c "mcp_servers.datalab.env={DATALAB_GATEWAY_URL='http://127.0.0.1:8000',DATALAB_GATEWAY_TOKEN_FILE='$root/infra/gateway/.state/tokens/analyst_agent.token'}" `
  "Use the datalab tools to ..."
```
Permanent registration (edits your global Codex config — review first, not done by DataLab):
`codex mcp add datalab --env DATALAB_GATEWAY_URL=http://127.0.0.1:8000 --env DATALAB_GATEWAY_TOKEN_FILE=<abs path> -- <abs path>\.venv\Scripts\python.exe -m datalab.gateway.mcp_server`

## Python (protocol verification)
`scripts/mcp_verify.py` uses `mcp.Client(StdioServerParameters(...), mode="legacy")` per principal.

## Threat model (short)
In scope: a local client holding one principal token that can open loopback connections to any local port.
Out of scope: the host user / Docker operator (reads `.env`, `.state`, volumes). A client that also has shell or file
access on the host (Claude Code, Codex with their own tools) acts as the operator for those actions; the gateway governs
its MCP calls. Ollama (127.0.0.1:11434) has no authentication of its own: direct model access is not governed.
The audit log (`workspace/gateway/audit.jsonl`, plus two rolling backups) is local, not tamper-evident. Each file is bounded to 1 MiB for new writes. Older records expire with rotation; overview counts cover retained records, not lifetime totals. Repeated authenticated rate-limit denials are aggregated per principal (not per tool), with pending counts flushed on the next retained record; pending counters are lost on restart. Audit queries stream retained records and cap returned rows. A tool timeout cancels pending work only; running work retains its worker slot until it finishes, and saturation is rejected without an unbounded queue. The request body limit checks actual bytes, including chunked bodies.
