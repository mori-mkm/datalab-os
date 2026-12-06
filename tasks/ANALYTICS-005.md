# ANALYTICS-005 — v0.6.1 Governed Storage, Runtime Isolation & Local Intelligence

Status: READY_FOR_REVIEW (lead: Claude, 06/12/2026; L01 PARTIAL, optional P2). DONE depends on Matheus. Base: `913c6a5` on `feat/semantic-analytics-unity-catalog`.
Criteria below are frozen before implementation; results are recorded in a separate section, never by editing them.

## Objective
Close the v0.6 gaps that kept ANALYTICS-004 at PARTIAL (B03 native engine, B09 storage + admin-credential bypass),
harden UC response handling, fix the UI's PostgreSQL wording on UC, and diagnose the local LLM — without changing
v0.5 semantics, oracles or the PostgreSQL sources.

## Scope
- Object storage: RustFS (S3-compatible) + the official STS shim + an Envoy gateway, pinned, in the `datalab-uc`
  compose project, no host port for storage. UC 0.7.0 vends per-table, per-operation temporary credentials
  (AssumeRole + session policy) with **authorization enabled** and the existing separate principals.
- Runtime isolation: a dedicated `uc-runtime` container (non-root) is the only DataLab process holding a UC token.
  It receives a validated intent, builds the governed SQL itself (same `query_builder` / `verification` code), and
  reads with vended credentials. The Windows API holds **no** UC token or storage credential and calls it on loopback.
- Identity issuance: a `uc-token-minter` container holds the IdP signing key and renews the runtime UC token into a
  volume the runtime mounts read-only. Admin token, signing key and storage root keys are never mounted in the runtime.
- Engine: DuckDB `unity_catalog` + `delta` extensions natively in the Linux runtime container, if they work with the
  vended credentials; otherwise delta-rs with the vended credentials, labelled as mediated (not native).
- UC response schema validation (no 500 on malformed / unexpected / timeout / 401 / 403 / down).
- UI: UC wording (Explorer subtitle, sidebar profile, "SQL executed" = SQL actually run), Governance path
  Identity → Authorization → Temporary credential → Engine → Storage with honest states.
- LLM (P2): root-cause qwen3:4b-8k failure, fixed eval set, compare deterministic vs current vs alternative config.

## Non-scope
Unity Gateway, MCP, real AWS IAM, cloud, new models download, README.md, changes to metrics/oracles/v0.5 semantics,
RunStore migration, containerising the whole API, protection against the host administrator / Docker operator.

## Threat model (explicit)
The host Windows user is the Docker operator: it can `docker exec` into any container and read any volume. Nothing
here protects against it. The Windows API runs as that user, so it is placed in the operator zone and therefore
carries **no** UC or storage credential. The enforced boundary is the `uc-runtime` container: its effective identity
is what the governance tests probe. The STS shim does not verify callers' signatures (documented upstream) and
does not check trust policies/external IDs: it must be unreachable from the runtime network.

## Invariants
- PostgreSQL `pg_fixture` / `pg_commerce`, all oracles, metrics, regional/sensitive protections unchanged.
- No silent fallback between sources; no privileged/permanent credential fallback for UC reads.
- Tokens, vended credentials, root keys never in artifacts, events, logs, API responses, UI, history, reports,
  subagent prompts. Vended credentials only in memory.
- An auth failure (401/expired token) is never shown as an authorization denial.
- Old `datalab_uc_metastore` volume and `workspace/uc/delta` kept (no deletion of volumes).

## Acceptance — governance tests against real services (G01–G12, from §8 of the prompt)
Executed from inside `uc-runtime` (its real identity), not mocks.
| # | Criterion |
|---|---|
| G01 | Authorized table read succeeds with a vended READ credential |
| G02 | Credential request for the protected table is denied (403) |
| G03 | Runtime write denied (READ_WRITE credential request 403; table create 403) |
| G04 | Direct read of a protected object without credentials is denied by storage |
| G05 | Valid credential of table A cannot read table B's objects |
| G06 | Write (PUT/DELETE) with a READ credential is denied by storage |
| G07 | Expired credential is refused by storage |
| G08 | Principal without grants is refused |
| G09 | Runtime cannot read admin token, signing key, metastore password, storage root keys |
| G10 | Runtime has no protected volume mounted, no Docker socket, cannot reach the STS shim |
| G11 | No privileged fallback: with vending failing, the query fails closed (no root/permanent creds tried) |
| G12 | Catalog unavailable → query fails closed `unavailable`, UI says so, never PostgreSQL data |

## Acceptance — other areas
| # | Area | Criterion |
|---|---|---|
| E01 | Native engine | B03 as frozen in ANALYTICS-004: a real query through DuckDB `unity_catalog` (ATTACH + vended creds) with result = oracle. Mediated delta-rs read does **not** satisfy it |
| T01 | Token stability | Runtime UC token renewed by the minter without restarting the runtime; expiry surfaces as `auth_expired`, not denial |
| A01 | API safety | Malformed / missing-field / wrong-type / timeout / 401 / 403 / down UC responses → sanitized typed errors, never 500 (tests per case) |
| U01 | Interface | UC source shows UC wording in Explorer subtitle, sidebar, "SQL executed" (actual engine SQL); Governance shows the 5-stage path with only proven states |
| L01 | LLM | Fixed eval set (supported, paraphrase, ambiguous, forbidden, multi-filter, multi-period, unknown metric); deterministic vs qwen3 current vs ≥1 alternative config; metrics: correct intents, correct refusals, wrongly accepted, coverage, latency, memory. Validation never relaxed |
| R01 | Regression | pytest (with/without services), vitest, lint, tsc, build, smokes v0.4/v0.5, original fixture oracle, pg_commerce oracle |
| R02 | Oracle parity | UC results equal the pg_commerce oracle restricted to the authorized scope; divergences investigated |

## State rules
- READY_FOR_REVIEW only if G01–G12, A01, U01, R01, R02 pass in the real environment and no open CRITICAL/HIGH.
- ANALYTICS-004 may leave PARTIAL only if B03 (E01) and B09 (G04–G11) are resolved as written.
- Anything not enforceable locally is recorded NOT_ENFORCED and keeps the affected item PARTIAL.
- DONE depends on Matheus. The commerce oracle literals (SEMANTICS §4(b)) remain pending his approval.

## Verification commands
See `docs/analytics/VERIFICATION.md` §1.4 (added with the results).

## Results (06/12/2026, lead; evidence under `workspace/evidence/analytics-005/`, git-ignored)

Architecture actually built (deviations from Scope in **bold**): RustFS 1.0.1 + upstream STS shim + Envoy `sts-gateway`
(uc-internal) and **`s3-gateway` (GET/HEAD only, the runtime's only path to storage; rustfs is not on uc-data)**;
`uc-token-minter` (runtime token only, every 4 h); `uc-runtime` (uid 10001, read-only fs, cap_drop ALL,
no-new-privileges, **internal network only — published through a secret-less `runtime-gateway`**, evaluator F1).
DuckDB `unity_catalog` extension (native ATTACH, credentials vended per table per transaction).

| # | Result | Evidence |
|---|---|---|
| G01 | PASS | `test_uc_live` (15/15), evaluator `eval/runtime_attacks.log` |
| G02 | PASS | evaluator: restricted table / path credential 403 |
| G03 | PASS | READ_WRITE, PATH_READ_WRITE, CREATE TABLE, grant-to-self → 403 |
| G04 | PASS (enforced by RustFS) | anonymous GET 403; runtime probe `storage_anonymous_denied` enforced |
| G05 | PASS | cross-table incl. `../`, `%2E%2E`, `//`, virtual-host variants → 403 (`eval/runtime_traversal.log`) |
| G06 | PASS | READ credential COPY/PUT denied; gateway 403 on PUT/POST/DELETE |
| G07 | PASS | `g07/probe.log`: same credential ok before expiry, denied 90 s after |
| G08 | PASS | no-access principal 403 on the real orders table_id (`eval/g08_noaccess.log`) |
| G09 | PASS | runtime: uid 10001, CapEff 0, no admin token / IdP key / root keys / metastore password mounted or in env |
| G10 | PASS | no Docker socket, no protected volume; STS shim/metastore/IdP/minter/rustfs unresolvable; **no egress / no host route** (`test_g10_runtime_has_no_egress`) |
| G11 | PASS | sts-gateway stopped → `unavailable`, no rows, no decisions, no PG (`g11-g12/live.log`, `eval/failclosed_g11.log`) |
| G12 | PASS | uc-server stopped → `unavailable`, catalog `available=false`, UI "Unavailable" (`g11-g12/live.log`, `eval/failclosed_g12.log`) |
| E01 | PASS | engine `duckdb+unity_catalog` (ATTACH, no static S3 secret); Nov 2026 revenue 1570594.54 = oracle, APPROVED |
| T01 | PASS | renewal: minter restart → token exp 09:55→13:54 UTC, runtime not restarted, next query APPROVED (`t01/renewal.log`); expired-token 401 → `auth_expired` (`tests/test_uc_auth_expired.py`), other 401 → `auth_failed`, never `access_denied` |
| A01 | PASS after fix | evaluator F3 (deeply nested JSON → RecursionError → HTTP 500) fixed; `tests/test_uc_nested_json.py` + 161 `test_uc_engine` cases |
| U01 | PASS | `scripts/uc_ui_smoke.py` 19/19 at 1440×900 and 1366×768 (incl. no PG text while the UC catalog loads and on a deep-linked UC run — evaluator F2/Note 2, fixed); vitest 183; Governance stages show a count per state, measured rows only |
| L01 | PARTIAL | eval set (48 cases) + harness + diagnosis done; live model runs not executed: host free RAM ≤ 2.8 GB < 4 GB guard. Deterministic: 10 correct intents, 20 correct refusals, 0 wrongly accepted, 18 missed (paraphrases). Production LLM config unchanged, optional |
| R01 | PASS | pytest with services 984 passed, without 914 passed + 70 skipped (15 uc_live + 55 DB-marked; same 984 collected); vitest 183; lint 0; tsc 0; build 0; browser v0.5 23/23 (fixture + pg_commerce oracles) and v0.4 10/10; all exit 0 |
| R02 | PASS | evaluator `eval/parity.json`: 8 questions identical pg_commerce vs uc_commerce, all APPROVED |

Evaluator findings: F1 MEDIUM runtime egress → fixed (runtime-gateway); F2 MEDIUM PG wording while UC catalog loads →
frontend fix; F3 LOW nested JSON 500 → fixed; F4 LOW `auth_expired` absent → implemented; Note 1 (UC lexical prefix check
vends a credential for an `%2E%2E` path; RustFS refuses it) recorded as upstream limitation; Note 2 (sidebar on deep-linked
UC run) → frontend fix.

Limits that stay (not enforceable locally, shown in Governance): STS is an emulator (no trust-policy / external-ID checks)
→ `experimental`; vended credentials cannot be revoked before expiry (≤ 1 h) → `not_enforced`; the host user / Docker
operator can read everything → `not_enforced` (out of the threat model); row filters / column masks not in UC OSS.

Reviewer (independent, read-only): APPROVE_WITH_NOTES, no blocking finding. Notes handled: `engine_native` row now
measured through a real `ATTACH (TYPE unity_catalog)` + 1-row read (was an httpfs probe); `storage_write_denied` detail
now credits the read-only s3-gateway (RustFS write denial = evaluator G06); this Results section, FEATURE_MAP token
configuration and `uc_admin.py` formatting fixed. Reviewer question "AssumeRole via GET through the gateway": probed by
the lead with a vended credential → 403 for sts and s3 signing scopes (`eval/lead_sts_get_probe.log`).
Accepted within the threat model: runtime-gateway on 127.0.0.1:18090 is unauthenticated (same exposure as the API).

| Area | State |
|---|---|
| Storage governance | ENFORCED locally (RustFS session policies + read-only gateway); STS emulated → experimental |
| Admin isolation | ENFORCED for the runtime container; NOT_ENFORCED against the host user / Docker operator (out of scope) |
| Credential vending | ENFORCED (per table, per operation, 1 h, expiry verified); revocation before expiry NOT_ENFORCED |
| Native DuckDB (B03) | RESOLVED: DuckDB `unity_catalog` ATTACH in the Linux runtime |
| Token stability | PASS (renewal without runtime restart; `auth_expired` distinct from `auth_failed`) |
| API safety | PASS (typed errors, strict models, no 500; host re-checks builder SQL/params) |
| Interface | PASS |
| Local LLM | PARTIAL (no live run: RAM guard) |

ANALYTICS-004 B03 and B09 (storage bypass G04–G06, admin credentials G09–G11) are resolved as written, within the stated
threat model; ANALYTICS-004 may leave PARTIAL subject to Matheus's acceptance.
