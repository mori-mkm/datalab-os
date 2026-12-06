# Official Databricks Unity Gateway — compatibility assessment (ANALYTICS-006 Front C)

State: **BLOCKED** (no authorized Databricks workspace on this host: no `~/.databrickscfg`, no `DATABRICKS_*`
variables, no CLI; creating an account, workspace, warehouse or enabling previews was not authorized).
Nothing in DataLab OS is called "Unity Gateway": the local layer is the **DataLab AI Gateway**.

Sources (read 06/12/2026): docs.databricks.com `/aws/en/unity-gateway`, `/agents/mcp-tools`,
`/agents/mcp-tools/databricks-sql`, `/ai-gateway/govern-mcp-service`, `/ai-gateway/register-mcp-service`,
`/agents/mcp-tools/networking`, `/agents/mcp-tools/authentication-networking`.

## What the official product is
- A managed Databricks service (Unity Gateway is GA; MCP service policies are Beta behind the "Unity Gateway Service
  Policies" workspace preview; `system.ai.dbsql`/`sandbox`/`web_search` need the account-level "Enhanced Unity Gateway"
  preview). It is not part of Unity Catalog OSS; nothing in those pages applies to the local UC OSS 0.7.0 used here.
- External MCP servers are registered as an HTTP **Unity Catalog connection** + an **MCP service**
  `<catalog>.<schema>.<service>`; clients call `https://<workspace>/ai-gateway/mcp-services/<catalog>.<schema>.<service>`
  with OAuth scope `ai-gateway`.
- Governance there: `EXECUTE` on the MCP service (+ `USE CATALOG`/`USE SCHEMA`), tool selection (allowlist/patterns),
  service policies ON CALL / ON RESULT (allow, deny, require approval; PII detection, SQL-function and partner
  guardrails), per-service QPM rate limits (HTTP 429), audit (`system.access.audit` `mcpCall`),
  usage (`system.ai_gateway.usage`, `service_type = 'MCP_SERVICE'`), optional unified trace table.
- Workspace-managed endpoints `/api/2.0/mcp/{sql,genie,functions,ai-search}` are **not** governed by the gateway
  (no gateway tracing, MCP grants, policies or guardrails). They are not equivalent.

## Requirements DataLab OS does not meet locally (by design this round)
| Requirement | Local state | Why not now |
|---|---|---|
| Streamable HTTP transport | stdio only (decision, ANALYTICS-006 §3) | a second network surface without a client that needs it |
| Server reachable from the workspace (public FQDN allow-listed, or Private Link) | loopback only | exposing the service to the internet is forbidden (§30) |
| UC-managed (Databricks) catalog, connection, MCP service objects | UC OSS only | needs a workspace |
| Upstream auth (bearer / OAuth M2M / U2M) | per-principal bearer tokens at the local gateway | would map to "bearer token (shared)" or OAuth M2M |
| Costs | none locally | workspace in a Model Serving region; built-in MCPs bill SQL warehouse / serverless |

## Mapping (what would carry over)
| DataLab AI Gateway (local) | Unity Gateway concept |
|---|---|
| Tool registry + per-principal allowlist (`configs/gateway/policy.yaml`) | MCP service tool selection + `EXECUTE` grants |
| Deterministic pre-execution policy (tool, source, run scope, limits) | service policies ON CALL (deny) |
| Output guard (row/byte caps, secret scrub), review gate on results | service policies ON RESULT |
| Per-principal / per-tool rate limits | per-MCP QPM rate limits (429) |
| `workspace/gateway/audit.jsonl` | `system.access.audit` / `system.ai_gateway.usage` |

The two layers would be complementary (Databricks governs who reaches the MCP service; DataLab still governs sources,
semantics, review and run scope inside it), never a replacement for each other.

## Next steps when a workspace is authorized (not done)
1. Add a Streamable HTTP transport to `datalab.gateway.mcp_server` behind the same gateway (bearer auth, Origin check).
2. Reach it via Private Link / an authenticated tunnel approved by the owner (never a public unauthenticated endpoint).
3. Register the UC HTTP connection + MCP service; grant `EXECUTE` to a test group; select the 9 tools.
4. Prove: allowed call, tool not selected → "Tool not allowed by MCP service configuration", 429 at the QPM limit,
   `mcpCall` rows in `system.access.audit`. Only then may the state become DEMONSTRATED.
