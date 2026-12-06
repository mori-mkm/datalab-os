<div align="center">

# DataLab OS

### The governed analytics workspace for humans and AI agents.

**Ask business questions. Analyze data. Trust the evidence.**

DataLab OS brings business analytics, multi-agent data science, data governance and AI tool access together in one local-first workspace. From a question in natural language to a reviewed analytical result, every execution has a traceable path through data, tools and decisions.

[Explore the workspace](#the-workspace) · [Connect your AI agents](#connect-your-ai-agents) · [Architecture](#architecture) · [Get started](#get-started)

![Local-first](https://img.shields.io/badge/Local--first-18181b?style=flat-square)
![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-5b4fc4?style=flat-square)
![MCP](https://img.shields.io/badge/Protocol-MCP-2563eb?style=flat-square)
![Unity Catalog OSS](https://img.shields.io/badge/Governance-Unity%20Catalog%20OSS-0f766e?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab?style=flat-square&logo=python&logoColor=white)

</div>

---

## Analytics you can inspect, reproduce and govern

An analytical answer should be more than generated text. DataLab OS connects business questions to governed queries, deterministic calculations and independent review. Analysts work in a visual workspace, while AI agents use the same capabilities through the Model Context Protocol (MCP).

- **For analysts:** explore authorized data, ask business questions, compare performance and export reviewed results.
- **For data scientists:** run specialized workflows for profiling, exploratory analysis, baseline classification, evaluation and methodological review.
- **For AI engineers:** connect MCP clients to a policy-controlled analytics service, with execution traces and audit records.
- **For data and platform engineers:** inspect the identities, permissions, data sources and storage controls behind an analysis.

## The workspace

| Experience | What you can do |
| --- | --- |
| **Ask Data** | Ask supported business questions in Portuguese and receive KPIs, charts, tables, interpretations, source details, executed SQL and independent review. |
| **Data Explorer** | Discover authorized tables, views, schemas and column metadata; preview allowlisted PostgreSQL resources. |
| **Analyses & History** | Reopen persisted analyses and inspect their results without re-running the original query. Export approved tables to CSV. |
| **Agent Execution** | Follow the real LangGraph topology, tool calls, handoffs, artifacts, evaluations and final verdicts. |
| **Governance** | Inspect effective identities, catalog permissions, temporary credentials, query engines and storage controls. |
| **AI Gateway** | Explore MCP tools, principals, policies, model availability, usage limits and audit records; test governed calls in the Playground. |
| **Diagnostics** | Inspect the availability of configured services and execution infrastructure. |

### Business analytics, powered by a semantic layer

Analyze a reproducible synthetic commerce dataset with **15,547 orders, 800 customers, 40 products and 23 months of history**. Business definitions are shared across supported queries, so revenue, orders, distinct customers, average order value and other metrics retain consistent semantics.

| Example question | Analytical result |
| --- | --- |
| Qual foi a receita de novembro de 2026? | Revenue, with a reviewed result and source provenance |
| Quais foram os cinco produtos com maior receita em novembro de 2026? | Product ranking, bar chart and table |
| Como evoluiu a receita de junho a novembro de 2026? | Monthly time series |
| Compare a quantidade de pedidos de outubro e novembro de 2026. | Period comparison with absolute and relative change |
| Qual foi a participação de cada produto na receita de novembro de 2026? | Revenue contribution by product |

The commercial dataset is available through PostgreSQL and as a catalog-governed Delta snapshot. Queries use a validated analytical intent and restricted SQL construction, rather than unrestricted model-generated SQL.

### Multi-agent data science

DataLab OS also executes a hierarchical Data Science organization with specialized LangGraph departments for data engineering, analytics, modeling and review. Agents exchange typed state and artifacts, execute real analytical functions and produce inspectable outputs.

The independent Review Lead checks methodological evidence, including train/test separation, reproducibility and target leakage. Try the included clean and deliberately leaky churn datasets to see the difference between an approved and a rejected workflow.

<div align="center">

![DataLab OS — Data Science execution console](docs/assets/demo.gif)

*Recorded walkthrough of the multi-agent Data Science execution console.*

</div>

## Governance by design

DataLab OS separates analytical intent from execution authority. Policy checks happen before a tool runs; the underlying data infrastructure enforces its own access controls.

| Layer | Controls |
| --- | --- |
| **AI Gateway** | Authenticated local principals, deny-by-default tool and source policies, input validation, usage limits and scoped access to results. |
| **PostgreSQL** | Restricted runtime roles, authorized views, parameterized queries and read-only execution. |
| **Unity Catalog OSS** | Catalog and table privileges, authenticated service identities and per-table temporary read credentials. |
| **Query runtime** | Isolated, non-root Linux container running DuckDB with the native Unity Catalog extension. |
| **Object storage** | Local S3-compatible RustFS with credential-scoped reads and storage access controls, using an emulated STS flow. |
| **Independent review** | Separately implemented analytical checks, with explicit approval or rejection of results. |
| **Observability** | Typed execution events, persisted artifacts, historical replay and correlated gateway audit records. |

The Governance workspace distinguishes configured controls from controls verified against running services. This makes the security boundary inspectable rather than relying on a model's instructions or a static architecture diagram.

## Connect your AI agents

DataLab OS exposes its governed analytical capabilities through a real **MCP server** using the official Python SDK and local stdio transport. Claude Code and Codex CLI have both been exercised against the service.

| Discover | Analyze | Inspect and export |
| --- | --- | --- |
| `discover_sources` | `run_analysis` | `get_analysis_result` |
| `list_metrics` | `get_analysis_status` | `get_analysis_review` |
| `describe_resource` | | `list_analyses` |
| | | `export_analysis` |

Every tool call passes through the **DataLab AI Gateway**. An analytics principal can execute authorized analyses and retrieve its own runs; a catalog-reader principal can discover metadata without gaining execution rights. Agents do not receive database or object-storage credentials through MCP.

An example request to a connected agent:

> Use DataLab OS to compare October and November 2026 revenue, identify the top five products in November and retrieve the independent review for each analysis.

Tool calls create real analytical runs, linked to gateway audit records and the execution graph. The same workspace supports both human-driven and agent-driven analysis.

See [MCP integration](docs/analytics/MCP.md) for client configuration, principal policies and protocol verification.

## Architecture

```mermaid
flowchart TD
    UI["Analytics Workspace"] --> GW["DataLab AI Gateway"]
    EXT["Claude Code / Codex / MCP clients"] --> MCP["MCP Server · stdio"]
    MCP --> GW
    GW --> SEM["Semantic Analytics · LangGraph"]
    SEM --> PG["PostgreSQL · restricted views"]
    SEM --> RT["Isolated query runtime"]
    RT --> UC["Unity Catalog OSS"]
    UC -->|"Temporary read credentials"| RT
    RT -->|"DuckDB + Delta"| S3["RustFS · S3 object storage"]
    PG --> REV["Independent analytical review"]
    RT --> REV
    UI --> DS["Multi-agent Data Science"]
    DS --> DSR["Methodological review"]
    REV --> RUN["Run history · artifacts · typed events"]
    DSR --> RUN
    GW --> AUDIT["Gateway audit records"]
    RUN --> OPS["Operations Console"]
    AUDIT --> OPS
```

**One execution model, multiple interfaces.** MCP and the workspace reuse the existing analytical services. LangGraph remains the source of truth for workflow execution; the Control Plane visualizes real topology, events and artifacts. Historical runs survive API restarts and can be replayed without executing the analysis again.

| Layer | Technology |
| --- | --- |
| Application | Next.js, React, React Flow, TypeScript |
| API & orchestration | Python, FastAPI, LangGraph, Pydantic |
| Analytics & ML | pandas, scikit-learn, PostgreSQL, DuckDB |
| Data governance | Unity Catalog OSS, Delta Lake, RustFS, Docker |
| Agent integration | Model Context Protocol, DataLab AI Gateway |
| Verification | pytest, Vitest, browser smoke tests, live service checks |

## Get started

DataLab OS runs locally with Python 3.11+, Node.js compatible with the frontend, Git and Docker Compose. The documented launcher uses Windows PowerShell. The analytical workflows do not require a paid model API.

### 1. Install dependencies

```powershell
git clone https://github.com/mori-mkm/datalab-os.git
cd datalab-os
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Push-Location apps\control-plane
npm install
Pop-Location
```

### 2. Configure local data sources

For a fresh installation, follow the database configuration in [Verification §1.1](docs/analytics/VERIFICATION.md). Use the provided [root environment template](.env.example) and [database environment template](infra/analytics-db/.env.example), with unique local credentials. Set the fixture and commerce runtime DSNs in the root `.env`; keep admin credentials in the database-specific environment file.

Initialize the dedicated synthetic databases (fresh demo environment only):

```powershell
docker compose -f infra/analytics-db/docker-compose.yml up -d --wait
.\.venv\Scripts\python.exe -m datalab.analytics_db.bootstrap --database datalab_analytics
.\.venv\Scripts\python.exe -m datalab.analytics_db.bootstrap --database datalab_commerce
```

To include the Unity Catalog source, provision the dedicated local catalog and object-storage stack using the [administration script](infra/unity-catalog/uc_admin.py), after the PostgreSQL commerce database is initialized. See [live storage verification](docs/analytics/VERIFICATION.md) for the service configuration and checks.

### 3. Open the workspace

```powershell
.\scripts\start-local.ps1
```

Open **[http://127.0.0.1:3000](http://127.0.0.1:3000)** and sign in using the local operator token in `infra/gateway/.state/tokens/operator.token`. The launcher initializes gateway tokens when needed. Keep environment files, generated credentials and tokens private.

Select **PostgreSQL commerce** or the provisioned **Unity Catalog commerce** source, then try a question from the examples above.

### 4. Connect Claude Code

From the repository root, with the API running on its default port:

```powershell
claude --mcp-config configs\mcp\claude.mcp.json --strict-mcp-config --allowedTools "mcp__datalab"
```

For Codex CLI and the standalone MCP verification client, see the [MCP guide](docs/analytics/MCP.md).

## Verified behavior

DataLab OS is developed around repeatable analytical oracles, adversarial checks and independent evaluation. The verification suite exercises analytical correctness, permissions, runtime isolation, MCP calls, browser workflows and historical replay.

The v0.7 development verification recorded:

| Verification | Result |
| --- | ---: |
| Backend tests with configured services | **1,032 passed** |
| Real MCP protocol checks | **27/27** |
| AI Gateway browser smoke checks | **17/17** |
| Existing workspace, semantic analytics and catalog browser checks | **52/52** |

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -X utf8 scripts\mcp_verify.py --api http://127.0.0.1:8000
```

Service-dependent tests require the configured test databases and catalog stack. See the [verification guide](docs/analytics/VERIFICATION.md) and [gateway acceptance record](tasks/ANALYTICS-006.md) for the environment and detailed checks.

## Documentation

- [Semantic metrics and business definitions](docs/analytics/SEMANTICS.md)
- [MCP clients, identity policies and local security model](docs/analytics/MCP.md)
- [Verification and service setup](docs/analytics/VERIFICATION.md)
- [Unity Gateway compatibility assessment](docs/analytics/UNITY_GATEWAY.md)

DataLab OS is designed for local, controlled analytical environments. Its gateway is the **DataLab AI Gateway**, distinct from Databricks' managed Unity Gateway. The included Unity Catalog integration uses Unity Catalog OSS and a local storage environment; the security model is documented in the MCP guide.

---

<div align="center">

**From business questions to reviewable analytical decisions.**

Built by [Matheus Mori](https://github.com/mori-mkm).

</div>
