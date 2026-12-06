# ANALYTICS-006 — v0.7 Governed MCP & DataLab AI Gateway

Status: READY_FOR_REVIEW (lead: Claude, 06/12/2026; Unity Gateway BLOCKED, Model Gateway inference NOT_IMPLEMENTED). Base `f21dddc` on `feat/ai-gateway-mcp` (tree clean at start).
Criteria are frozen before implementation; results go in a separate section, never by editing the criteria.
DONE depends on Matheus. The commerce oracle literals (SEMANTICS §4(b)) remain pending his approval.

## 0. Starting state (verified, not assumed — 06/12/2026 ~06:45)
- Services up: analytics-db 127.0.0.1:55432, `datalab-uc` stack (UC 127.0.0.1:18080, runtime-gateway 127.0.0.1:18090),
  Ollama 127.0.0.1:11434. No API/UI running. Other projects' containers (supabase_*, omniroute) are not touched.
- Free RAM 1.3 GB → the L01 live LLM eval stays below its 4 GB guard (Model Gateway inference = P2, expected BLOCKED).
- Reported test counts from ANALYTICS-005 (984/914+70 backend, 183 vitest, smokes 19/23/10) are re-run as the baseline
  before merging changes (R01), not trusted.

## 1. Research (official docs, 06/12/2026)
- MCP spec: latest revision 2026-07-28 (stateless, per-request `_meta` version, no handshake); 2025-11-25 and earlier
  use the `initialize` handshake with capability + protocolVersion negotiation. Tools: `tools/list`, `tools/call`;
  `inputSchema` required; `structuredContent` (+ serialized JSON text block); tool execution errors are results with
  `isError: true`, protocol errors are JSON-RPC errors. Annotations are untrusted hints. Authorization spec applies to
  HTTP only; stdio servers take credentials from the environment. Streamable HTTP must validate Origin, bind loopback,
  authenticate; HTTP+SSE is deprecated.
- Python SDK: `mcp` 2.3.0 (stable, 02/10/2026); 1.x is maintenance. 2.x serves both handshake versions and 2026-07-28,
  low-level `Server(on_list_tools=, on_call_tool=)`, `Client(StdioServerParameters(...), mode="legacy"|"auto")`.
  Pinned `mcp==2.3.0`; installs and imports under Windows Application Control on this host (verified).
- Databricks Unity Gateway: managed Databricks service (GA; service policies Beta behind an admin preview). External MCP
  servers are registered as a UC HTTP connection + MCP service, must speak **Streamable HTTP** and be **reachable from
  the workspace** (public FQDN allow-listed or Private Link). Permissions EXECUTE/USE CATALOG/USE SCHEMA, rate limits
  (QPM, 429), audit in `system.access.audit` / `system.ai_gateway.usage`. Workspace `/api/2.0/mcp/*` managed endpoints
  are NOT governed by the gateway. Nothing applies to Unity Catalog OSS. Costs: model serving region requirement,
  SQL warehouse / serverless pricing for built-ins.

## 2. Objective
Expose DataLab's governed analytics as a real MCP server whose every call crosses one local **DataLab AI Gateway**
(authentication → principal → tool registry → policy → validation → limits → governed execution → output
validation → audit), and close the bypass surfaces so the gateway's decision is effective. Make it observable in an
AI Gateway area of the Control Plane. Prepare (not fake) the official Unity Gateway path.

## 3. Architecture (decided)
```
MCP client (Claude Code / Codex / python Client)
  └─ stdio ─▶ datalab-mcp (python -m datalab.gateway.mcp_server; holds ONLY its principal token, read from a file)
               └─ HTTP loopback, Bearer ─▶ API /api/gateway/{tools,call}  ── the DataLab AI Gateway (in the FastAPI process)
                                              auth → principal → registry → policy → schema/limits → tool → output guard → audit
                                              └─ RunService.start(...)  (the same LangGraph sql_analytics graph, review included)
                                                   ├─ pg_*: PostgreSQL runtime roles (unchanged)
                                                   └─ uc_commerce: uc-runtime (now requires the API's service token)
Browser UI ──cookie session (operator)──▶ API /api/*  (operator-only; same RunService)
```
- One MCP transport: **stdio** (simplest; no new listening socket). Streamable HTTP evaluated and **not added**: it would
  be a second network surface (Origin/DNS-rebinding/auth) with no local client needing it. It is the transport the
  official Unity Gateway requires (§C), recorded as the PREPARED next step.
- No new microservice: the gateway is a package in the API process; the MCP server is a thin protocol adapter that
  never touches data services or secrets beyond its own token.

## 4. Identities (§12) — kept distinct
| Layer | Identity | How it is proven |
|---|---|---|
| MCP client | `clientInfo.name/version` | self-declared; **audit label only, never authorization** |
| Agent principal | `analyst_agent`, `catalog_reader`, `noaccess_agent` | per-principal random bearer token; API stores only SHA-256 + expiry |
| Operator (UI) | `operator` | separate token, exchanged once for an HttpOnly SameSite=Strict session cookie |
| DataLab OS service | API process → uc-runtime | `DATALAB_UC_RUNTIME_TOKEN` (API `.env`); runtime stores only its SHA-256 |
| SQL identity | `datalab_analyst_sp`, `datalab_commerce_analyst` | PostgreSQL roles (unchanged) |
| UC principal | `datalab-runtime@datalab.local` | UC token held only by uc-runtime (unchanged) |
| Storage | vended per-table temporary credential | only in uc-runtime memory (unchanged) |
Principal, role or scope in a request body or header other than `Authorization`/the session cookie is ignored.
Local service identities are not corporate user authentication.

## 5. Contracts (frozen; both owners build against these)
### C1 Files
- `configs/gateway/policy.yaml` (versioned, no secrets): per principal `kind`, `tools` (explicit allowlist), `sources`,
  `run_scope` (`own`|`all`|`none`), `limits` overrides. Deny by default; unknown principal/tool → deny.
- `infra/gateway/.state/` (git-ignored): `principals.json` {principal: {sha256, expires_at}}, `tokens/<principal>.token`.
  `scripts/gateway_admin.py issue [--principal X] [--ttl-hours N]` (re)issues tokens; prints paths, never values.
- Settings: `gateway_state_dir` (default `infra/gateway/.state`), `gateway_policy` (default `configs/gateway/policy.yaml`),
  `uc_runtime_token` (SecretStr, `DATALAB_UC_RUNTIME_TOKEN`).
### C2 Tool registry (code, `src/datalab/gateway/registry.py`) — source of truth for discovery AND execution
Fields: name, title, description, input_schema (JSON Schema, `additionalProperties: false`), status, operation
(`read_metadata`|`execute_analysis`|`read_result`|`export`), sources, risk (`low`|`medium`|`high`), permission,
timeout_s, limits, version. Tools: `discover_sources`, `list_metrics`, `describe_resource{source,resource}`,
`run_analysis{question≤500,source,wait_seconds 0..20}`, `get_analysis_status{run_id}`, `get_analysis_result{run_id}`,
`get_analysis_review{run_id}`, `list_analyses{limit≤50}`, `export_analysis{run_id,format csv|json}`.
No SQL, shell, Python, file, credential, admin, policy, write or storage tool exists.
### C3 Gateway API (FastAPI, `src/datalab/api/gateway.py`)
- Auth for every `/api/*` except `GET /health`: `Authorization: Bearer <token>` or the operator session cookie. Missing /
  bad / expired → **401** `{"detail":{"code":"unauthenticated"|"token_expired"}}`. Legacy `/api/runs*`, `/api/analytics/*`,
  `/api/graph` → operator only (agent tokens **403** `operator_only`).
- `POST /api/session {token}` → sets cookie `datalab_session` (HttpOnly, SameSite=Strict, Path=/, 12 h, server-side
  random session id); only the `operator` token is accepted. `DELETE /api/session`. `GET /api/session` → `{principal}`.
- `GET /api/gateway/tools` → `[{name,title,description,input_schema,operation,risk,...}]` — **only the tools the caller's
  policy allows**.
- `POST /api/gateway/call {tool, arguments, client?, correlation_id?}` → always HTTP 200 once authenticated:
  `{call_id, correlation_id, principal, tool, decision:"allow"|"deny", ok, status, result|null,
    error:{code,message}|null, run_id|null, duration_ms}`.
  error.code ∈ `access_denied` (tool/source/run not allowed; unknown tool is indistinguishable), `invalid_arguments`,
  `rate_limited`, `limit_exceeded`, `timeout`, `unavailable`, `not_found`, `result_rejected`, `not_ready`,
  `internal_error`. A denied call never reaches RunService / executors (G12).
- Operator only: `GET /api/gateway/overview` → `{stats:{calls,allowed,denied,errors,p50_ms,p95_ms,principals_observed},
  servers:[...], tools:[registry + allowed_principals], principals:[{id,kind,auth,tools,sources,run_scope,token_state}],
  policies:[...], models:{providers:[...]}, unity_gateway:{state,detail}}`; `GET /api/gateway/audit?limit≤500&principal&tool&decision`.
### C4 Run provenance
`RunInfo.origin: {channel:"mcp"|"ui", principal, client, tool, call_id, correlation_id} | null` (null = pre-v0.7 runs).
Set at creation, persisted with the run, returned by `/api/runs*`. Ownership for `run_scope: own` = `origin.principal`.
### C5 Audit record (`workspace/gateway/audit.jsonl`, append-only by convention, NOT tamper-evident)
`{call_id, ts, correlation_id, principal, client, tool, source, decision, reason, status, error_code, duration_ms,
  run_id, result_rows, args_digest}` — arguments are not stored (only `question` length + sha256 digest of the canonical
  args); never tokens/DSNs/credentials. Unauthenticated attempts are recorded with principal `null`.
### C6 MCP server (`python -m datalab.gateway.mcp_server`)
Env: `DATALAB_GATEWAY_URL` (default `http://127.0.0.1:8000`), `DATALAB_GATEWAY_TOKEN_FILE`. `tools/list` → C3 tools
(inputSchema verbatim); `tools/call` → C3 call; `structuredContent` = the call envelope; `isError` = `not ok`; text
block = the same JSON. Gateway down / 401 → `isError` with `unavailable` / `unauthenticated` (no local fallback).
### C7 Runtime service authentication
uc-runtime `/v1/*` require `Authorization: Bearer` whose SHA-256 equals the mounted
`/run/client-auth/token.sha256` (constant-time compare); `/healthz` stays open; missing hash file → refuse all `/v1`.
The API sends `DATALAB_UC_RUNTIME_TOKEN`.

## 6. Default policy
| Principal | Tools | Sources | Runs |
|---|---|---|---|
| operator | all 9 | pg_fixture, pg_commerce, uc_commerce | all |
| analyst_agent | all 9 | pg_commerce, uc_commerce | own |
| catalog_reader | discover_sources, list_metrics, describe_resource | pg_commerce, uc_commerce | none |
| noaccess_agent | none | none | none |
Limits (agents; backend-enforced): 30 calls/min/principal, 10 calls/min/principal/tool for run_analysis, ≤ 2 concurrent
active runs, ≤ 20 runs/hour, args ≤ 4 KB, result ≤ 200 rows / 256 KB (truncation flagged), wait ≤ 20 s, polling
covered by the per-minute limits. Operator limits are higher but finite.

## 7. Threat model
In scope: a local agent/MCP client that can open loopback TCP connections and holds **one** principal token; it may send
any bytes to any local port (API, UI, runtime-gateway, UC, PostgreSQL, Ollama). Its tool results and the data may
contain adversarial text. Out of scope: the host Windows user / Docker operator (reads `.env`, `.state`, volumes,
workspace files, can `docker exec`). A client that also has shell/file access on the host (e.g. Claude Code with its own
tools) is acting as the operator for those actions; the gateway governs its MCP calls only.

## 8. Invariants
- Analytics semantics, intent parser, builders, review, oracles, PostgreSQL roles, UC isolation unchanged. MCP runs use
  the same `sql_analytics` graph; no second analytics implementation; review cannot be disabled by a caller.
- Rejected / refused / clarification runs are never returned as valid answers.
- Tokens, DSNs, credentials never in results, audit, events, artifacts, logs, UI, subagent prompts.
- No LLM in an authorization decision. Policies are not changeable through any tool or UI.
- Demo mode never claims analytical results. README.md unchanged. No volume deletion.

## 9. Acceptance
MCP (real client over stdio, `mcp.Client`, not direct function calls): **M01**–**M12** as in the prompt §24.
Gateway against the real API + services: **G01**–**G18** as in the prompt §25. Additionally:
| # | Criterion |
|---|---|
| B01 | Without a token/cookie every `/api/*` data endpoint returns 401 (runs, events, stream, artifacts, analytics, gateway) |
| B02 | Agent tokens cannot use legacy `/api/runs*` / `/api/analytics/*` (403) |
| B03 | `127.0.0.1:18090/v1/*` without the API service token → 401 (no data); with it → works |
| B04 | The UI works end to end after operator sign-in (smokes v0.4/v0.5/UC adapted only for sign-in) |
| U01 | AI Gateway area (Overview, MCP Servers, Tools, Identities, Models, Policies, Audit) with real data only |
| U02 | MCP-originated run shows origin (channel, tool, principal, decision, call id) and links audit ↔ run |
| R01 | Regressions: pytest with services / without services, vitest, lint, tsc, build, browser smokes, DS pipeline, replay |
| C01 | Unity Gateway classified DEMONSTRATED / PREPARED / BLOCKED / NOT_IMPLEMENTED with evidence |
| L01 | Model registry states real (configured/available/unavailable/verified/experimental); inference via gateway only if RAM allows (P2) |

## 10. Verification (independent)
- Evaluator (separate agent) operates the MCP server as a real client and the API with raw HTTP; tries every §28 attack.
- Reviewer (separate, read-only) checks diff, contracts, config, tests, evidence.
- Evidence under `workspace/evidence/analytics-006/` (git-ignored).

## 11. Ownership
| Task | Owner | Files |
|---|---|---|
| T1 gateway, auth, MCP server, provenance, tests | langgraph-engineer | `src/datalab/gateway/**`, `src/datalab/api/**`, `schemas/run.py`, `services/run_service.py`, `config.py`, `configs/gateway/`, `scripts/gateway_admin.py`, `tests/test_gateway*.py`, `tests/test_mcp*.py`, test client auth fixtures |
| T2 runtime service auth (C7) | lead | `analytics_db/uc_runtime.py`, `uc_engine.py` (header only), `infra/unity-catalog/{docker-compose.yml,uc_admin.py}` |
| T3 AI Gateway UI, sign-in, origin | control-plane-engineer | `apps/control-plane/**` |
| T4 evaluation / T5 review | evaluator / reviewer | evidence only |
| T6 docs, scripts, client configs, smokes | lead | `docs/**`, `scripts/*.ps1`, `.mcp.json`, smokes |

## Results (06/12/2026 ~08:20, lead; evidence `workspace/evidence/analytics-006/`, git-ignored; final runs in `final/`)

Built as decided in §3, with these additions/deviations (**bold**): run channel `playground` for gateway calls made with
the operator's UI session (reviewer MINOR); **sessions bound to their token's SHA-256** (evaluator M2); unauthenticated
audit throttled 30/min per peer with a suppressed count (M3); 1 MiB body cap and no `/docs`/`/openapi.json` (L2);
every authenticated call counts toward the per-minute limit, denied ones too; `start-local.ps1` issues gateway tokens and
the runtime client hash if missing.

| # | Result | Evidence |
|---|---|---|
| M01 | PASS | initialize handshake 2025-11-25, server `datalab-mcp`, tools capability (`final/mcp_verify.log`) |
| M02 | PASS | discovery 9 / 3 / 0 tools for analyst_agent / catalog_reader / noaccess_agent |
| M03 | PASS | list_metrics: 6 metrics |
| M04 | PASS | pg_commerce run via MCP, KPI 1570594.54 |
| M05 | PASS | uc_commerce run via MCP (uc-runtime with service credential), KPI 1570594.54 |
| M06 | PASS | = oracle (SEMANTICS §4(b), literals still pending Matheus's approval) |
| M07 | PASS | review APPROVED via get_analysis_review; review cannot be disabled (only question+source reach RunService) |
| M08 | PASS | `/api/runs/{id}` origin channel mcp, principal, tool, call id; audit row links call ↔ run |
| M09 | PASS | oversized question / extra `sql` argument → invalid_arguments |
| M10 | PASS | catalog_reader run_analysis, noaccess_agent discover_sources → access_denied |
| M11 | PASS | refused (causal) run returns outcome, no numbers; REJECTED run → result_rejected (unit, `test_g07_*`; not reproducible live without breaking the review) |
| M12 | PASS | gateway unreachable → isError `unavailable`; empty token → `unauthenticated` (no local fallback) |
| G01–G04 | PASS | allowed tool works; reader cannot start runs; noaccess sees nothing; undiscovered tool denied the same as unknown |
| G05 | PASS | `principal` argument refused; identity headers/body/query/cookies ignored (evaluator `http_attacks_part1.json`) |
| G06 | PASS | invalid / expired / malformed token → 401; session dies with its token (`test_operator_session_dies_with_its_token`) |
| G07 | PASS | pg_fixture / unknown / case / newline sources → access_denied, no run; RJ/BA refused by the PG/UC layer |
| G08 | PASS | schema + size validation before any handler |
| G09 | PASS | 30 calls/min (denied included), 10 run_analysis/min, 2 concurrent runs, 20 runs/hour (evaluator 8040 instance) |
| G10 | PASS | per-tool timeout → `timeout` (unit); timed-out worker thread cannot be killed (pool of 8, documented) |
| G11 | PASS | 200 rows / 256 KB caps with `truncated` (unit); CSV formula neutralised |
| G12 | PASS | denied call never reaches RunService (unit with RunService patched to fail; live: no run created) |
| G13 | PASS | allowed and denied calls in `workspace/gateway/audit.jsonl` and the UI Audit tab |
| G14 | PASS | no token/DSN/credential in results, audit, events, artifacts, evidence (lead scan + evaluator 2955 files) |
| G15 | PASS | operator / other runs: status, result, review, export denied; list_analyses only own runs |
| G16 | PASS | B01–B03 below; UC 18080 → 401 and Postgres without password refused (evaluator `bypass_ports.log`) |
| G17 | PASS | injected instructions in the question stay data (run stays pg_commerce/analyst_agent, outcome forbidden) |
| G18 | PASS | API down → unavailable; missing/corrupt policy or principals → deny/401 (evaluator `failsafe_8040_*.log`) |
| B01 | PASS | no credential → 401 on every `/api/*` data route |
| B02 | PASS | agent tokens → 403 on legacy routes, overview, audit; cannot open a UI session |
| B03 | PASS | 18090 `/v1/*` without the API service credential → 401 (`b03/live.log`); `uc_live` 15/15 with it |
| B04 | PASS | browser smokes after sign-in: v0.4 10/10, v0.5 23/23, UC 19/19 (assertions unchanged) |
| U01 | PASS | `gateway_ui_smoke.py` 17/17, screenshots `ui/` (real stats, audit, models, Unity Gateway BLOCKED card) |
| U02 | PASS | MCP run shows origin, tool, principal, decision, run, source, review; audit ↔ run ↔ LangGraph execution |
| R01 | PASS | pytest with services 1032 passed (0 skipped); without services 823 passed + 209 skipped (same 1032 collected); vitest 199; lint 0; tsc 0; build 0; DS demo + real APPROVED via API; replay after API restart (events + origin) |
| C01 | BLOCKED | no authorized Databricks workspace (`docs/analytics/UNITY_GATEWAY.md`) |
| L01 | PARTIAL | model registry real (qwen3:8b available, parser configured/experimental, verified=false); gateway inference NOT_IMPLEMENTED: ~1.3 GB free RAM < 4 GB guard |

Clients: Claude Code 2.1.337 (`claude_code_demo.txt`: run + result + pg_fixture denied, audit client `claude-code/2.1.337`)
and Codex 0.159.2 as catalog_reader (`codex_demo.txt`: only 3 tools visible) — DEMONSTRATED, no global config changed.

Evaluator (independent): PARTIAL, 0 CRITICAL/HIGH; M1 describe_resource pattern, M2 session outlived token, M3 audit
flooding, L1 empty token message, L2 body size → all fixed with tests and re-verified; L3 decision pill = allow by
construction (documented). Reviewer (independent, read-only): APPROVE_WITH_NOTES; MINOR channel label and agent-token
sign-in message fixed with tests; NOTEs: unauthenticated attempts audited only under `/api/gateway/*`; registry
`sources/limits/status` are descriptive (policy.yaml enforces); chunked bodies skip the 1 MiB cap.
Baseline correction: the previous "no services" count was inflated by `.env` leaking during collection (see HANDOFF).

| Area | State |
|---|---|
| Governed MCP Server | READY_FOR_REVIEW |
| DataLab AI Gateway | READY_FOR_REVIEW |
| Security (within §7) | READY_FOR_REVIEW — residuals: host operator out of scope, Ollama unauthenticated, audit not tamper-evident, in-memory sessions/limits |
| Interface | READY_FOR_REVIEW |
| Model Gateway | PARTIAL (registry only; inference NOT_IMPLEMENTED, RAM) |
| Unity Gateway oficial | BLOCKED |
