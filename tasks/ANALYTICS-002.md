# ANALYTICS-002 — Analytics Workspace & Product Experience

**Status:** READY_FOR_REVIEW (human acceptance pending) · base `feat/analytics-workspace` @ `d415fec` + uncommitted diff (04/12/2026)
**Outcome:** P0 + P1 done and shown in a real browser; P2 CSV export done (unit-tested); P2 larger dataset and new metrics
not started (deliberately). Evaluator PASS; reviewer APPROVE_WITH_NOTES; findings in `docs/analytics/HANDOFF.md`.
**Baseline:** pytest with DSNs 265 passed (exit 0); "before" screenshots `workspace/evidence/analytics-002/before/`.
**Architect role:** played by the lead session (contract below); backend = `langgraph-engineer`,
frontend = `control-plane-engineer`, then `evaluator` and `reviewer` (independent).

## Objective
Turn the Control Plane from a pipeline-debugging console into an **analyst workspace assisted by agents**:
Analytics Workspace (Ask Data, Data Explorer, Analyses, History) as the landing experience, and the existing
observability kept as the **Operations Console** (Agent Execution, Governance, Diagnostics).

## Scope
- P0: application shell with sidebar; Ask Data landing (no run selected); result as a business answer
  (KPIs, chart, table, interpretation, limitations, review, sources, SQL); Governance; Operations Console
  preserving graph/tabs/run controls (Run demo / Run real / Run real (leaky)) and `?run=` deep links.
- P1: Data Explorer (catalog + allowlisted preview); Analyses/History with reopen (replay, never re-run);
  distinct exception states; links workspace ↔ agent execution; real-browser verification.
- P2 (only after P0/P1 shown): CSV export of the already-visible, approved result table.

## Non-scope
New metrics, larger synthetic dataset, Text-to-SQL, SQL editor, auth, multi-tenancy, Unity Catalog/Gateway,
RunStore migration, new frontend framework or design system, deploy.

## Contract (frozen)

### Backend (additive only; `langgraph-engineer`)
1. `GET /api/analytics/catalog` keeps every current field and adds:
   - `observed`: `{current_user, read_only, statement_timeout}` read in the same restricted session as
     discovery, or `null` when the DB is unavailable.
   - `enforcement`: `[{id, passed, detail}]` observed live in that session from `pg_roles` /
     `has_table_privilege` (not superuser, no BYPASSRLS, no CREATEROLE/CREATEDB, no SELECT on the base tables
     `sales.orders`, `sales.products`, `crm.customers`); `[]` when unavailable.
   - `resources[].preview: bool` (true only for the preview allowlist) and `metric.sources: [view names]`.
   - `examples` = the three phrases below (each verified `supported` by `parse_question`).
2. `GET /api/analytics/preview/{resource}`: `resource` is only a key into a server-side dict of fixed SQL
   (explicit column lists, `ORDER BY`, `LIMIT 20`) for `analytics_sp.orders_sp` and `analytics_sp.products`
   (the profile's resources; `customers_sp` is not previewed). Unknown key → 404 without touching the DB.
   Runs through the executor session (restricted role check, READ ONLY, timeout). DB down → 200
   `{available:false, error:<code>}`. Response: `{resource, available, error, columns, rows, row_count,
   truncated, sql, current_user}`.
3. `RunInfo.analytics_outcome: str | null` = `analytics_answer.outcome` at the end of an analytics run;
   `null` for other modes, errors and older runs.
- Unchanged: `POST /api/runs` (the browser never sends role, profile or SQL), executor templates, review,
  oracle, DS graph and `/api/graph` default.

Examples: `Qual foi a receita de outubro de 2026?` · `Qual foi a receita por produto em novembro de 2026?` ·
`Compare a receita de outubro e novembro de 2026.`

### Frontend (`control-plane-engineer`)
- One page, URL state `?view=ask|explorer|analyses|history|ops|governance|diagnostics&run=<id>`.
  No `view` + `run` → analytics run opens in Ask Data, other runs in Agent Execution. One run lifecycle
  (reducer + SSE + `graphFor`) shared by all views; no second implementation.
- The frontend formats values only; it never recomputes figures or decides permissions. REJECTED results do
  not show figures as reliable. Refusal, clarification, forbidden, no_data, DB unavailable, execution error
  and review rejection are distinct states with a next action.
- The old Analytics tab is replaced by Ask Data (not duplicated); Operations shows a link back to it.

## Acceptance (AC01–AC12, from the milestone prompt)
AC01 landing = workspace · AC02 workspace vs operations, nothing lost · AC03 suggested/typed question → real
result · AC04 KPIs/chart/table/interpretation/sources/review · AC05 explorer without admin credentials or
forbidden data · AC06 governance: configured vs observed vs enforced vs not verified · AC07 reopen without
re-running · AC08 analysis → graph/events/artifacts/review · AC09 exception states · AC10 no protection
weakened · AC11 DS + Analytics pipelines still work · AC12 material visual/UX change.

## Verification
- pytest with and without DSNs (sequential; one suite per DB at a time); vitest; lint; build.
- Real browser (Playwright + Edge) at 1440x900 and 1366x768 on dedicated ports; screenshots to
  `workspace/evidence/analytics-002/` (git-ignored): before, workspace, explorer, governance, approved,
  refused, history, SQL graph, DS graph, DB unavailable.
- Oracle: Oct R$ 300,00 / 2; Nov R$ 210,00 / 2; Nov by product B > A; Nov vs Oct −R$ 90,00 / −30%;
  RJ refused; ambiguous question clarified; preview unknown resource 404; no `tax_id`/base table exposure.
- Evaluator (adversarial, browser) then reviewer (diff + evidence). Max state: READY_FOR_REVIEW.
