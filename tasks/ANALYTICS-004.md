# ANALYTICS-004 — v0.6 Unity Catalog OSS (experimental governed source)

**Status:** PARTIAL (05/12/2026; see Gate B result below) · base `feat/semantic-analytics-unity-catalog` @ `8ff2fd1` + ANALYTICS-003 diff
**Owner:** lead (pilot, infra and admin tooling, which handle admin tokens and stay out of subagents) →
architect (integration contract) → langgraph-engineer / control-plane-engineer → evaluator → reviewer.
Criteria below were written **before** implementation (04/12/2026) and are not relaxed after seeing results.
ANALYTICS-003 (v0.5) does not depend on this task. README.md is not changed.

## Research (official sources, 04/12/2026)
- UC OSS latest **v0.7.0**; image `unitycatalog/unitycatalog:v0.7.0` (linux/amd64+arm64); port 8080;
  config `etc/conf/server.properties`; metastore via `etc/conf/hibernate.properties` (PostgreSQL JDBC bundled).
- Auth: `server.authorization=enable`; on first start an `admin` principal + non-expiring token in
  `etc/conf/token.txt`. Users are created via SCIM (`bin/uc user create`). Non-admin tokens only through token
  exchange (`/api/1.0/unity-control/auth/tokens`) of a JWT from an issuer in `server.allowed-issuers`
  (exact match, OIDC discovery + JWKS, http accepted), audience in `server.audiences`; user must exist and be
  enabled; `admin` cannot be exchanged. Token lifetime `server.access-token-timeout`.
- Privileges: USE CATALOG, USE SCHEMA, SELECT, MODIFY, CREATE … (no ALL PRIVILEGES); read = SELECT + USE SCHEMA +
  USE CATALOG; temporary table credentials require them (READ) or + MODIFY (READ_WRITE).
- Credential vending: real temporary credentials only for S3/ADLS/GCS; for `file://` the server checks privileges
  but returns **only the location** — the engine then reads the filesystem directly. UC has no S3 endpoint
  override (MinIO not supported); real vending would need a paid cloud bucket → out of scope.
- Row filters / column masks: not enforced by the catalog ("need an engine you trust"). Not claimed.
- DuckDB `unity_catalog` extension (DuckDB 2.0.x; windows_amd64 supported): `CREATE SECRET (TYPE unity_catalog,
  TOKEN, ENDPOINT)` unnamed, `ATTACH 'catalog' AS x (TYPE unity_catalog)`; Delta only; SELECT/INSERT/CREATE TABLE;
  `READ_ONLY` attach option.

## Target architecture (local, isolated, no cost)
`infra/unity-catalog/` compose: UC server `127.0.0.1:18080`, its own PostgreSQL metastore container + volume (not
the business DB), a static local OIDC issuer (discovery + JWKS only, internal network). Admin-only tooling
(`uc_admin`) mints a short-lived identity for the runtime principal, exchanges it for a UC token, creates
catalog `datalab`, schemas, Delta tables and grants. The API process receives only the runtime principal's UC
token. Data: Delta snapshot exported through the **restricted commerce analyst views** (authorized scope, no
sensitive column), with recorded source/method/date/fingerprint; plus one protected table without runtime grants.
DataLab: source `uc_commerce` (reserved in ANALYTICS-003) executed by DuckDB through UC; same semantic layer,
review and UI; no fallback to PostgreSQL.

## Pilot results (lead, 04/12/2026, live services; probes in the session scratchpad, re-run in tests later)
- Stack `infra/unity-catalog/` up: UC v0.7.0 with authorization enabled; metastore = dedicated PostgreSQL
  (19 UC tables, volume `datalab_uc_metastore`); local issuer = busybox httpd serving discovery + JWKS only.
  `uc_admin.py init|provision` (admin only). No token → 401; admin → 200.
- Identity: users `datalab-runtime@datalab.local` (grants: USE CATALOG datalab, USE SCHEMA datalab.sales,
  SELECT on 4 sales tables) and `datalab-noaccess@datalab.local` (no grants). Their UC tokens come from a real
  token exchange (UC verified the issuer's JWKS). Admin token never written outside `.state/conf`.
- Snapshot: 4 Delta tables exported as `datalab_commerce_analyst` through `analytics_commerce.*` views
  (orders 12004, order_items 20765, products 40, customers 564; sha256 per table in
  `workspace/uc/delta/MANIFEST.json`), money kept as decimal(12,2); protected `datalab.restricted.orders_all_regions`
  (15547 rows from the generator, all regions).
- Observed UC decisions (REST): runtime GET sales table 200 / restricted table 403; list restricted schema → [];
  no-access lists no catalogs, GET table 403; temporary-table-credentials READ runtime 200 (location only,
  no keys: `file://`), READ_WRITE runtime 403, READ no-access 403; runtime create table / delete table /
  self-grant / create schema → 403.
- **Deviation:** DuckDB's `unity_catalog` extension cannot be used on this machine: it auto-loads `httpfs`, whose
  DLL is blocked by Windows Application Control (same block hit the `cryptography` wheel). Protections are not
  disabled. The `delta` extension loads. Chosen path: DataLab's UC connector makes the same UC calls the
  extension makes (get table + temporary-table-credentials READ, as the runtime principal) and DuckDB
  `delta_scan` reads only the location UC returned. The engine is DuckDB; UC remains the decision point.
- **Correction (05/12/2026, evaluator L2):** the 04/12 diagnosis above did not hold the next day. Probed on 05/12: the
  `unity_catalog` and `httpfs` extensions **load** (`unity_catalog` even ATTACHes as the runtime), while the `delta`
  extension DLL is **blocked** by Windows Application Control (it loaded on 04/12; the verdict changed). Final path:
  delta-rs (`deltalake`) resolves the active files of the UC-authorized location and DuckDB reads them with built-in
  `read_parquet` (`uc_engine.delta_files`, fails closed on reader features, partitions, files outside the location).
  UC stays the decision point; the `unity_catalog` extension still cannot be used end to end, because reading Delta
  through it needs the blocked `delta` extension.
- Feasibility: semantic builder + independent verification SQL run unchanged on DuckDB views named
  `analytics_commerce.*` (2 dialect substitutions) and equal the PostgreSQL oracle (2026-11 1570594.54,
  2025-01 756259.74, category ranking).

## Gate B acceptance (B01–B12, from the milestone prompt)
| ID | Criterion | Evidence |
| --- | --- | --- |
| B01 | UC OSS runs locally, pinned version, authorization **enabled** | compose up, `/api/2.1/unity-catalog/catalogs` 401 without token |
| B02 | Tables registered and discovered by DataLab (catalog/schemas/tables/columns from UC API as runtime) | API + Explorer |
| B03 | Real query through DuckDB `unity_catalog` | run artifact with engine + UC table names |
| B04 | Result equals an independent oracle (Python oracle on generator rows restricted to authorized scope) | test |
| B05 | Runtime identity is a separate non-admin principal with only USE CATALOG/USE SCHEMA/SELECT on allowed tables | UC permissions read back |
| B06 | Allowed access succeeds as runtime | test against live UC |
| B07 | Access to protected table denied as runtime (and to everything for a principal without grants) | 403/denied from UC, via API and DuckDB |
| B08 | Unauthorized write blocked (DuckDB INSERT / CREATE TABLE / UC API create) as runtime | denied |
| B09 | Bypass paths checked and documented: filesystem/storage, admin token reachability from API, broad persistent creds, engine, alternate endpoints, catalog config. Unmitigated paths are stated as limitations, not hidden | test + Governance "not enforced" rows |
| B10 | Source and governance mechanism visible in UI (configured / observed / verified / not verified / unavailable) | screenshots |
| B11 | PostgreSQL sources (`pg_fixture`, `pg_commerce`) unchanged; all prior tests pass | pytest/vitest |
| B12 | History, events (source, principal, resource, decision, engine, duration, snapshot; no secrets) and review work for UC runs | artifacts + screenshots |

**Known in advance (must be reported honestly):** with `file://` storage, authorization is enforced at the
catalog API (metadata, credential requests), **not** at storage: any process with filesystem access reads Delta
files directly. If B09 cannot be closed locally without paid cloud storage, the maximum state is **PARTIAL**,
with that limitation shown in Governance. Unity Gateway is shown as future, not implemented.


### Gate B result (05/12/2026), checked against B01–B12 as frozen above
Evaluator (`workspace/evidence/analytics-004/evaluator/VERDICT.md`): PARTIAL. Reviewer: APPROVE_WITH_NOTES, agrees PARTIAL.
| ID | Result | Note |
| --- | --- | --- |
| B01 UC OSS local | PASS | v0.7.0 pinned, authorization on (no token → 401) |
| B02 tables discovered | PASS | catalog/schema/4 tables with columns read as the runtime; restricted schema hidden |
| B03 query through supported engine | **PARTIAL** | DuckDB reads the UC-authorized Delta files through delta-rs + `read_parquet`, not through the `unity_catalog` extension (the `delta` extension is blocked by Windows Application Control) |
| B04 oracle | PASS | 5 questions equal an independent oracle; snapshot equals the authorized generator rows; MANIFEST sha recomputes |
| B05 restricted runtime identity | PASS | grants exactly USE CATALOG/SCHEMA + SELECT ×4; wrong principal now fails closed `unsafe_role` before reading |
| B06 allowed access | PASS | live runs APPROVED as `datalab-runtime@datalab.local` |
| B07 denied access | PASS | restricted table/schema/path 403; no-access principal 403 (live tests) |
| B08 write blocked | PASS | READ_WRITE credentials, create, self-grant → 403 |
| B09 bypass paths | **PARTIAL** | disclosed, not mitigated: `file://` storage readable by any local process; UC admin token + IdP key readable by the API's OS user (governance rows `not_enforced`) |
| B10 UI shows source/governance | PASS | 11 honest rows; UC answers name their source and the non-synchronized snapshot (H1 fixed) |
| B11 PostgreSQL preserved | PASS | pg_fixture/pg_commerce unchanged; smokes 23/23 and 10/10 |
| B12 history, events, review | PASS | `data.uc` events; review checks UC provenance, decisions, snapshot and source wording |

Findings fixed after the evaluator:
- H1: UC answer text, enforced in the review on both sides.
- H2: disclosed, plus the reviewer's fail-closed principal check.
- M1: review checks UC decisions and snapshot.
- M2: disclosed in the `snapshot` row, now `configured`, not green.
- L1: exact denial codes. L2: docs. L3: null-safe sha.
- L4 (partial): UC-unavailable copy.

Open, recorded:
- L4 rest (copy only): the Explorer subtitle and the sidebar profile label assume PostgreSQL, and "SQL executed" shows PG SQL before DuckDB translation.
- Malformed UC JSON can 500 the catalog endpoint.
- The UC review is independent at the SQL level only: same reader, mitigated by the live oracle tests.
- UC tokens last 8 h: re-mint with `uc_admin.py tokens`.

Tests: pytest with all services **777 passed, exit 0**; UC live 10/10; vitest 167; lint/tsc/build exit 0. Commit, then Matheus acceptance.
