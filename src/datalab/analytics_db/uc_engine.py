"""`uc_commerce` engine (ANALYTICS-004 C3/C5, ANALYTICS-005): Unity Catalog decides, storage enforces, DuckDB reads.

Two halves, one module (no second implementation):
- **Runtime side** (`native_run`, `native_catalog`), executed only inside the `uc-runtime` container
  (`uc_runtime.py`): the only DataLab process holding a UC token (runtime principal, renewed by the minter, read
  from a read-only file). DuckDB's own `unity_catalog` + `delta` extensions ATTACH the catalog read-only and read
  the Delta objects from RustFS with the per-table, per-operation temporary credentials UC vends. The SQL is always
  rebuilt there from a re-validated intent (`query_builder` / `verification`); no SQL text crosses the boundary.
- **Host side** (`run_all`, `catalog`), in the DataLab API: no UC token, no storage credential. It sends the
  validated intent to the runtime over loopback and strictly validates what comes back (ANALYTICS-005 A01).
Every failure is a typed `AnalyticsDbError`; a 401 (`auth_failed`) is never reported as a denial.
"""

from __future__ import annotations

import base64
import json
import re
import time
from typing import Any, Callable, Literal

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from datalab.analytics_db.executor import AnalyticsDbError, _json, json_params

UC_PROFILE = {
    "id": "uc_runtime",
    "role": "datalab-runtime@datalab.local",
    "scope": "region IN ('SP','MG','PR','RS') (snapshot exported through analytics_commerce views)",
    "excluded": ["commerce.customers.tax_id"],
    "resources": ["datalab.sales.orders", "datalab.sales.order_items", "datalab.sales.products",
                  "datalab.sales.customers"],
}
# The only tables the engine will ever map into DuckDB.
TABLES = {f"analytics_commerce.{t}": f"datalab.sales.{t}" for t in ("orders", "order_items", "products", "customers")}
ENGINE = "duckdb+unity_catalog"
SOURCE = "uc_commerce"
API = "/api/2.1/unity-catalog"
ME = "/api/1.0/unity-control/scim2/Me"
RESTRICTED = "datalab.restricted.orders_all_regions"  # governance probe only; never mapped
BUCKET = "datalab-lake"
TIMEOUT = 10.0
RUNTIME_TIMEOUT = 120.0
_TRANSPORT: httpx.BaseTransport | None = None  # tests inject httpx.MockTransport here


def to_duckdb(sql: str) -> str:
    """The whole PostgreSQL -> DuckDB dialect gap of builder/verification SQL. DuckDB divides DECIMAL into DOUBLE,
    so ROUND(15.495 as double, 2) gives 15.49 where PostgreSQL numeric gives 15.50: ROUND becomes `dl_round`
    (_MACRO), which goes through DECIMAL(38,9) first and returns DECIMAL(38,2) like PostgreSQL."""
    sql = re.sub(r"to_char\(([^,()]+), 'YYYY-MM'\)", r"strftime(\1, '%Y-%m')", sql)
    sql = re.sub(r"\bROUND\(", "dl_round(", sql, flags=re.IGNORECASE)
    return re.sub(r"%\((\w+)\)s", r"$\1", sql)


# ponytail: 9 dp is exact for every half-cent tie (avg_ticket over <= 10^7 orders) and only misrounds a share
# within 5e-10 of a tie (totals > 10^5 BRL, ~1e-7 odds); the review then rejects (fail closed). Exact rational
# division via a UDF if that ever matters.
_MACRO = "CREATE TEMP MACRO dl_round(x, n) AS round(CAST(x AS DECIMAL(38,9)), n)"


def queries_for(intent: dict, kind: Literal["answer", "verify"]) -> list[dict]:
    """The governed SQL for a supported intent: builder (answer) or independent verification. Shared by the graph
    (to record what ran) and the runtime (which rebuilds it; SQL text is never accepted from a caller)."""
    from datalab.analytics_db import query_builder, verification

    if kind == "verify":
        return verification.queries(intent)
    queries = query_builder.build(intent)
    for q in queries:
        if "limit" in q["params"]:
            q["limit"] = intent["limit"]  # SQL fetches limit + 1 as the truncation probe
    return queries


# =====================================================================================================
# Runtime side (uc-runtime container only)
# =====================================================================================================

def _client(endpoint: str, token: str | None) -> httpx.Client:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.Client(base_url=endpoint, headers=headers, timeout=TIMEOUT, transport=_TRANSPORT)


def _call(c: httpx.Client, method: str, path: str, what: str, **kw) -> tuple[int, dict]:
    """(status, json object) for a 2xx. 401 -> auth_failed (bad/expired token: proves nothing about grants);
    other 4xx -> access_denied; network/timeout/5xx/non-object body -> unavailable. Fixed messages only."""
    try:
        r = c.request(method, path, **kw)
    except httpx.TimeoutException:
        raise AnalyticsDbError("unavailable", "Unity Catalog timed out") from None
    except httpx.HTTPError:
        raise AnalyticsDbError("unavailable", "Unity Catalog is unreachable") from None
    if r.status_code >= 500:
        raise AnalyticsDbError("unavailable", f"Unity Catalog error (HTTP {r.status_code})")
    if r.status_code == 401:
        raise AnalyticsDbError("auth_failed", f"{what}: Unity Catalog rejected the runtime token (HTTP 401)")
    if r.status_code >= 400:
        raise AnalyticsDbError("access_denied", f"{what}: denied by Unity Catalog (HTTP {r.status_code})")
    try:
        body = r.json()
    except (ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        raise AnalyticsDbError("unavailable", "Unity Catalog returned an invalid response")
    return r.status_code, body


def _str(obj: dict, key: str, what: str) -> str:
    v = obj.get(key)
    if not isinstance(v, str) or not v:
        raise AnalyticsDbError("unavailable", f"{what}: Unity Catalog response missing '{key}'")
    return v


def _principal(c: httpx.Client) -> str:
    """The caller's email as UC reports it (never decoded from the token or read from config)."""
    _, me = _call(c, "GET", ME, "principal")
    emails = [e.get("value") for e in me.get("emails") or [] if isinstance(e, dict)] if isinstance(
        me.get("emails"), list) else []
    email = next((e for e in emails if isinstance(e, str) and e), None) or me.get("userName")
    if not isinstance(email, str) or not email:
        raise AnalyticsDbError("unavailable", "principal: Unity Catalog returned no identity")
    return email


def _snapshot(comment: Any) -> tuple[str | None, str | None]:
    """(exported_at, sha256) the admin tool wrote in the table comment: a catalog claim, not re-verified."""
    text = comment if isinstance(comment, str) else ""
    m, h = re.match(r"snapshot (\S+);", text), re.search(r"sha256 ([0-9a-f]{64})", text)
    return (m.group(1) if m else None), (h.group(1) if h else None)


def _authorize(c: httpx.Client, full: str) -> dict:
    """GET table + READ temporary credential as the runtime. The credential itself is discarded (DuckDB asks UC
    for its own, per transaction); only the decision, its scope and expiry are recorded."""
    started = time.perf_counter()
    get_status, table = _call(c, "GET", f"{API}/tables/{full}", full)
    table_id, location = _str(table, "table_id", full), _str(table, "storage_location", full)
    cred_status, cred = _call(c, "POST", f"{API}/temporary-table-credentials", full,
                              json={"table_id": table_id, "operation": "READ"})
    aws = cred.get("aws_temp_credentials")
    expires = cred.get("expiration_time")
    scoped = (isinstance(cred.get("url"), str) and cred["url"].rstrip("/") == location.rstrip("/")
              and location.startswith(f"s3://{BUCKET}/"))
    if not scoped or not isinstance(aws, dict) or not all(
            isinstance(aws.get(k), str) and aws[k] for k in ("access_key_id", "secret_access_key", "session_token")):
        raise AnalyticsDbError("access_denied", f"{full}: vended credential rejected (scope or shape)")
    exported_at, sha = _snapshot(table.get("comment"))
    return {"duration_ms": round((time.perf_counter() - started) * 1000), "exported_at": exported_at, "sha": sha,
            "location": location, "expires": expires if isinstance(expires, int) else None,
            "decision": {"table": full, "get_table": get_status, "credentials": f"READ {cred_status}",
                         "location_ok": True}}


def _duck(token: str, endpoint: str):
    """DuckDB with the UC catalog attached READ_ONLY through the native extension (vended credentials only: no
    S3 secret, no static key is ever created here)."""
    import duckdb

    if not re.fullmatch(r"[A-Za-z0-9._-]+", token) or not re.fullmatch(r"https?://[\w.:-]+", endpoint):
        raise AnalyticsDbError("unavailable", "runtime configuration rejected")
    con = duckdb.connect(":memory:", config={"autoinstall_known_extensions": False,
                                             "autoload_known_extensions": False})
    try:
        for ext in ("httpfs", "delta", "unity_catalog"):
            con.execute(f"LOAD {ext}")
        con.execute(f"CREATE SECRET (TYPE unity_catalog, TOKEN '{token}', ENDPOINT '{endpoint}', "
                    "AWS_REGION 'us-east-1')")  # both values matched the fullmatch above (no quotes possible)
        con.execute("ATTACH 'datalab' AS uc (TYPE unity_catalog, DEFAULT_SCHEMA 'sales', READ_ONLY true)")
    except duckdb.Error:
        con.close()
        raise AnalyticsDbError("unavailable", "DuckDB could not attach the Unity Catalog") from None
    return con


def native_run(token: str, endpoint: str, intent: dict, kind: str,
               on_decision: Callable[[dict], None] | None = None) -> dict:
    """Runtime-side execution of a re-validated intent. Returns {profile, current_user, queries, decisions}."""
    from datalab.analytics_db.intent import validate

    if kind not in ("answer", "verify") or validate(intent) is not intent or intent.get("outcome") != "supported" \
            or intent.get("source") != SOURCE:
        raise AnalyticsDbError("query_failed", "intent rejected by the runtime")
    queries = queries_for(intent, kind)  # type: ignore[arg-type]
    needed = sorted({s for q in queries for s in re.findall(r"analytics_commerce\.\w+", q["sql"])})
    if any(s not in TABLES for s in needed):
        raise AnalyticsDbError("query_failed", "query references a table outside the Unity Catalog mapping")
    grants: dict[str, dict] = {}
    decisions: list[dict] = []
    with _client(endpoint, token) as c:
        user = _principal(c)
        if user != UC_PROFILE["role"]:  # fail closed before any table is read
            raise AnalyticsDbError("unsafe_role", "Unity Catalog principal is not the runtime principal")
        for s in needed:
            full, started = TABLES[s], time.perf_counter()
            try:
                grants[s] = g = _authorize(c, full)
            except AnalyticsDbError as exc:
                if exc.code == "access_denied":
                    decisions.append({"source": SOURCE, "principal": user, "resource": full, "decision": "denied",
                                      "engine": ENGINE, "duration_ms": round((time.perf_counter() - started) * 1000),
                                      "snapshot": None, "credential": None})
                    if on_decision:
                        on_decision(decisions[-1])
                raise
            decisions.append({"source": SOURCE, "principal": user, "resource": full, "decision": "allowed",
                              "engine": ENGINE, "duration_ms": g["duration_ms"],
                              "snapshot": {"exported_at": g["exported_at"], "sha256": g["sha"]},
                              "credential": {"operation": "READ", "scope": g["location"],
                                             "expires_at_ms": g["expires"]}})
            if on_decision:
                on_decision(decisions[-1])
    import duckdb

    con = _duck(token, endpoint)
    try:
        con.execute(_MACRO)
        con.execute("CREATE SCHEMA analytics_commerce")
        for s in grants:
            con.execute(f"CREATE VIEW {s} AS SELECT * FROM uc.sales.{s.split('.')[1]}")  # s is a TABLES key
        records = []
        for q in queries:
            sources = sorted(set(re.findall(r"analytics_commerce\.\w+", q["sql"])))
            limit = q.get("limit", 200)
            sql = to_duckdb(q["sql"])
            names = set(re.findall(r"\$(\w+)", sql))
            params = {k: v for k, v in q["params"].items() if k in names}
            started = time.perf_counter()
            try:
                cur = con.execute(sql, params)
                rows = cur.fetchmany(limit + 1)
            except duckdb.Error as exc:
                denied = "403" in str(exc) or "Forbidden" in str(exc) or "AccessDenied" in str(exc)
                raise AnalyticsDbError("access_denied" if denied else "query_failed",
                                       "storage refused the read" if denied else "analytics query failed") from None
            columns = [d[0] for d in cur.description or []]
            uc_tables = sorted(TABLES[x] for x in sources)
            exported = ",".join(sorted({e for x in sources if (e := grants[x]["exported_at"])})) or None
            records.append({
                "purpose": q["purpose"], "sql": q["sql"], "executed_sql": sql, "params": json_params(q["params"]),
                "sources": sources, "columns": columns,
                "rows": [{k: _json(v) for k, v in zip(columns, r)} for r in rows[:limit]],
                "row_count": min(len(rows), limit), "truncated": len(rows) > limit,
                "duration_ms": round((time.perf_counter() - started) * 1000),
                "engine": ENGINE, "uc_tables": uc_tables,
                "decision": [grants[x]["decision"] for x in sources],
                "snapshot": {"exported_at": exported, "sha256": {TABLES[x]: grants[x]["sha"] for x in sources}},
            })
    finally:
        con.close()
    return {"profile": UC_PROFILE, "current_user": user, "queries": records, "decisions": decisions}


# ---------- runtime-side catalog + governance (C5) ----------

def _row(id_: str, stage: str, label: str, status: str, detail: str) -> dict:
    return {"id": id_, "stage": stage, "label": label, "status": status, "detail": detail}


def _status(c: httpx.Client, method: str, path: str, **kw) -> int | None:
    try:
        return c.request(method, path, **kw).status_code
    except httpx.HTTPError:
        return None


def _denied_row(id_: str, stage: str, label: str, code: int | None, what: str, expected: int) -> dict:
    """Verified only on the exact expected refusal: a 401 on an authenticated probe means a bad or expired token,
    which proves nothing about the grant being denied."""
    if code is None:
        return _row(id_, stage, label, "unavailable", "Unity Catalog unreachable")
    return _row(id_, stage, label, "verified" if code == expected else "not_verified", f"{what} -> HTTP {code}")


_EXPECTED_GRANTS = [("catalog", "datalab", "USE CATALOG"), ("schema", "datalab.sales", "USE SCHEMA")] + \
    [("table", t, "SELECT") for t in UC_PROFILE["resources"]]


def _grants_row(c: httpx.Client, user: str | None) -> dict:
    label = "Runtime grants read back from UC"
    seen = []
    for kind, name, expected in _EXPECTED_GRANTS:
        try:
            _, body = _call(c, "GET", f"{API}/permissions/{kind}/{name}", f"permissions/{kind}/{name}")
        except AnalyticsDbError as exc:
            return _row("uc_grants", "authorization", label,
                        "unavailable" if exc.code == "unavailable" else "not_verified", exc.message)
        assignments = body.get("privilege_assignments")
        assignments = [a for a in assignments if isinstance(a, dict)] if isinstance(assignments, list) else []
        privs = sorted({p for a in assignments if a.get("principal") == user
                        for p in (a.get("privileges") if isinstance(a.get("privileges"), list) else [])
                        if isinstance(p, str)})
        seen.append((name, privs, privs == [expected]))
    detail = "; ".join(f"{n}: {', '.join(p) or 'none'}" for n, p, _ in seen)
    return _row("uc_grants", "authorization", label, "verified" if all(ok for *_, ok in seen) else "not_verified",
                detail)


def _token_expiry(token: str) -> int | None:
    """`exp` of the runtime's own UC token (unverified decode, display only; the token is never returned)."""
    try:
        payload = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))).get("exp")
        return exp if isinstance(exp, int) else None
    except (IndexError, ValueError, AttributeError, RecursionError):
        return None


def native_catalog(token: str | None, endpoint: str, self_checks: list[dict],
                   storage_checks: Callable[[httpx.Client], list[dict]]) -> dict:
    """Never raises: UC/storage state is reported in `error` and in the governance rows (with `stage`)."""
    error, user, resources, discovered = None, None, [], {"catalogs": [], "schemas": []}
    gov: list[dict] = []
    with _client(endpoint, None) as anon:
        gov.append(_denied_row("uc_authorization", "authorization", "UC authorization enabled (no token -> 401)",
                               _status(anon, "GET", f"{API}/catalogs"), "unauthenticated GET /catalogs", 401))
    exp = _token_expiry(token) if token else None
    gov.append(_row("uc_token", "identity", "Runtime UC token (renewed by the issuer, not by the runtime)",
                    "unavailable" if not token else "configured",
                    "token file missing in the runtime" if not token else
                    f"read-only file written by uc-token-minter; expires "
                    f"{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(exp)) if exp else 'unknown'}"))
    gov += self_checks
    if token:
        with _client(endpoint, token) as c:
            try:
                user = _principal(c)
                for full in UC_PROFILE["resources"]:
                    _, t = _call(c, "GET", f"{API}/tables/{full}", full)
                    cols = t.get("columns") if isinstance(t.get("columns"), list) else []
                    exported_at, sha = _snapshot(t.get("comment"))
                    resources.append({"name": full, "comment": t.get("comment") if isinstance(t.get("comment"), str)
                                      else None, "preview": False,
                                      "storage_location": t.get("storage_location")
                                      if isinstance(t.get("storage_location"), str) else None,
                                      "columns": [{"name": col.get("name"), "type": col.get("type_text")}
                                                  for col in cols if isinstance(col, dict)
                                                  and isinstance(col.get("name"), str)]})
                _, cats = _call(c, "GET", f"{API}/catalogs", "catalogs")
                for cat in cats.get("catalogs") if isinstance(cats.get("catalogs"), list) else []:
                    if not isinstance(cat, dict) or not isinstance(cat.get("name"), str):
                        continue
                    discovered["catalogs"].append({"name": cat["name"], "comment": cat.get("comment")})
                    _, sch = _call(c, "GET", f"{API}/schemas", "schemas", params={"catalog_name": cat["name"]})
                    discovered["schemas"] += [{"full_name": s.get("full_name"), "comment": s.get("comment")}
                                              for s in (sch.get("schemas") if isinstance(sch.get("schemas"), list)
                                                        else []) if isinstance(s, dict)]
            except AnalyticsDbError as exc:
                error = exc.code
            principal_ok = user == UC_PROFILE["role"]
            gov.append(_row("uc_principal", "identity", "Runtime principal reported by UC",
                            "verified" if principal_ok else ("unavailable" if user is None else "not_verified"),
                            f"UC reports {user}; expected {UC_PROFILE['role']}" if user else
                            f"identity not read ({error})"))
            gov.append(_grants_row(c, user))
            gov.append(_denied_row("uc_restricted_denied", "authorization", "Restricted table denied to the runtime",
                                   _status(c, "GET", f"{API}/tables/{RESTRICTED}"), f"GET {RESTRICTED}", 403))
            gov.append(_write_row(c))
            gov += storage_checks(c) if error is None and principal_ok else [
                _row("storage_checks", "storage", "Storage-level enforcement probes", "not_verified",
                     "skipped: runtime identity not established")]
    else:
        error = "not_configured"
    gov += [
        _row("sts_emulated", "credential", "STS is emulated (RustFS + UC docs STS shim)", "experimental",
             "session policies are enforced by RustFS; IAM trust policies and external IDs are NOT checked "
             "(not real AWS IAM)"),
        _row("credential_revocation", "credential", "Revocation of issued credentials", "not_enforced",
             "a vended credential stays valid until it expires (up to 1 h); revoking a grant stops renewals only"),
        _row("row_filters_masks", "engine", "Row filters / column masks", "unavailable",
             "not available in UC OSS; scope comes from the snapshot export through the restricted views"),
        _row("unity_gateway", "other", "Unity Gateway", "unavailable", "future, not implemented"),
        _row("host_operator", "other", "Host administrator / Docker operator", "not_enforced",
             "outside the threat model: the host user can exec into any container and read every volume and secret; "
             "the DataLab API runs as that user, so it is given no UC token or storage credential"),
    ]
    snap = next((r for r in resources if r.get("comment")), None)
    exported_at, _ = _snapshot(snap["comment"]) if snap else (None, None)
    gov.append(_row("snapshot", "storage", "Data snapshot (static copy, not synchronized)",
                    "configured" if exported_at else "unavailable",
                    f"exported {exported_at} from the PostgreSQL analytics_commerce views; NOT synchronized; "
                    "fingerprints are catalog comments, not re-verified at query time" if exported_at else
                    "no snapshot metadata readable"))
    return {"available": error is None, "error": error, "source": SOURCE, "profile": UC_PROFILE,
            "resources": resources, "observed": {"current_user": user} if user else None, "enforcement": [],
            "discovered": discovered, "governance": gov, "engine": {"name": ENGINE, "native": True},
            "snapshot": {"exported_at": exported_at}}


def _write_row(c: httpx.Client) -> dict:
    label, what = "Write credentials denied to the runtime", "credentials READ_WRITE"
    try:
        _, t = _call(c, "GET", f"{API}/tables/{UC_PROFILE['resources'][0]}", "table")
        table_id = _str(t, "table_id", "table")
    except AnalyticsDbError as exc:
        return _row("uc_write_denied", "authorization", label,
                    "unavailable" if exc.code == "unavailable" else "not_verified", exc.message)
    code = _status(c, "POST", f"{API}/temporary-table-credentials", json={"table_id": table_id, "operation": "READ_WRITE"})
    return _denied_row("uc_write_denied", "authorization", label, code, what, 403)


# =====================================================================================================
# Host side (DataLab API): no UC token, no storage credential. Talks to the runtime only.
# =====================================================================================================

class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Decision(_Strict):
    table: str
    get_table: Literal[200]
    credentials: Literal["READ 200"]
    location_ok: Literal[True]


class _Snapshot(_Strict):
    exported_at: str | None
    sha256: dict[str, str | None]


class _Record(_Strict):
    purpose: Literal["answer", "total", "verify"]
    sql: str
    executed_sql: str
    params: dict[str, Any]
    sources: list[str]
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: int
    engine: Literal["duckdb+unity_catalog"]
    uc_tables: list[str]
    decision: list[_Decision]
    snapshot: _Snapshot


class _Credential(_Strict):
    operation: Literal["READ"]
    scope: str
    expires_at_ms: int | None


class _Event(_Strict):
    source: Literal["uc_commerce"]
    principal: str
    resource: str
    decision: Literal["allowed", "denied"]
    engine: Literal["duckdb+unity_catalog"]
    duration_ms: int
    snapshot: dict[str, Any] | None
    credential: _Credential | None


class _RunResult(_Strict):
    profile: dict[str, Any]
    current_user: str
    queries: list[_Record]
    decisions: list[_Event]


class _Error(_Strict):
    code: Literal["unavailable", "timeout", "unsafe_role", "query_failed", "not_configured", "access_denied",
                  "auth_failed", "auth_expired"]
    message: str
    decisions: list[_Event] = []


def _runtime(settings: Any) -> str:
    url = getattr(settings, "uc_runtime_url", None)
    if not url:
        raise AnalyticsDbError("not_configured", f"source {SOURCE} is not configured")
    return url.rstrip("/")


def _runtime_headers(settings: Any) -> dict:
    """ANALYTICS-006 C7: the API's service credential for uc-runtime (the runtime stores only its SHA-256)."""
    secret = getattr(settings, "uc_runtime_token", None)
    return {"authorization": f"Bearer {secret.get_secret_value()}"} if secret is not None else {}


def _post_runtime(url: str, path: str, body: dict | None = None, headers: dict | None = None) -> Any:
    try:
        with httpx.Client(timeout=RUNTIME_TIMEOUT, transport=_TRANSPORT, headers=headers or {}) as c:
            r = c.post(url + path, json=body) if body is not None else c.get(url + path)
    except httpx.TimeoutException:
        raise AnalyticsDbError("timeout", "Unity Catalog runtime timed out") from None
    except httpx.HTTPError:
        raise AnalyticsDbError("unavailable", "Unity Catalog runtime is unreachable") from None
    try:
        return r.status_code, r.json()
    except (ValueError, RecursionError):
        raise AnalyticsDbError("unavailable", "Unity Catalog runtime returned an invalid response") from None


def run_all(settings: Any, profile: dict, queries: list[dict],
            on_decision: Callable[[dict], None] | None = None, *, intent: dict | None = None,
            kind: Literal["answer", "verify"] = "answer") -> dict:
    """Drop-in for executor._run_all for `uc_commerce`: the runtime rebuilds and runs `queries` from `intent`.
    `queries` (what the graph recorded) must equal that rebuild, so the artifact can never describe other SQL."""
    if profile != UC_PROFILE:
        raise ValueError("unknown profile")
    if intent is None or [(q["purpose"], q["sql"], json_params(q["params"])) for q in queries] != \
            [(q["purpose"], q["sql"], json_params(q["params"])) for q in queries_for(intent, kind)]:
        raise ValueError("queries do not match the governed builder for this intent")
    url = _runtime(settings)
    status, body = _post_runtime(url, "/v1/query", {"intent": intent, "kind": kind}, _runtime_headers(settings))
    try:
        if status != 200:
            err = _Error.model_validate(body.get("error") if isinstance(body, dict) else None)
            for d in err.decisions:
                if on_decision:
                    on_decision(d.model_dump())
            raise AnalyticsDbError(err.code, err.message[:200])
        result = _RunResult.model_validate(body)
    except ValidationError:
        raise AnalyticsDbError("unavailable", "Unity Catalog runtime returned an unexpected response") from None
    if result.profile != UC_PROFILE or result.current_user != UC_PROFILE["role"]:
        raise AnalyticsDbError("unsafe_role", "Unity Catalog runtime ran as an unexpected principal")
    # params and executed_sql too: the artifact (and the UI's "SQL executed") must describe what the builder built
    if [(r.purpose, r.sql, r.params, r.executed_sql) for r in result.queries] != \
            [(q["purpose"], q["sql"], json_params(q["params"]), to_duckdb(q["sql"])) for q in queries]:
        raise AnalyticsDbError("unavailable", "Unity Catalog runtime ran different queries")
    for d in result.decisions:
        if on_decision:
            on_decision(d.model_dump())
    out = result.model_dump()
    out.pop("decisions")
    return out


class _GovRow(_Strict):
    id: str
    stage: Literal["identity", "authorization", "credential", "engine", "storage", "other"]
    label: str
    status: Literal["configured", "observed", "verified", "enforced", "not_verified", "not_enforced", "unavailable",
                    "experimental"]
    detail: str


class _Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid")
    available: bool
    error: str | None
    source: Literal["uc_commerce"]
    profile: dict[str, Any]
    resources: list[dict[str, Any]]
    observed: dict[str, str] | None
    enforcement: list[Any]
    discovered: dict[str, list[dict[str, Any]]]
    governance: list[_GovRow]
    engine: dict[str, Any]
    snapshot: dict[str, str | None]


_STAGES = [("uc_runtime", "identity", "DataLab UC runtime (isolated container)"),
           ("uc_authorization", "authorization", "UC authorization enabled (no token -> 401)"),
           ("storage_checks", "storage", "Storage-level enforcement probes"),
           ("unity_gateway", "other", "Unity Gateway")]


def catalog(settings: Any) -> dict:
    """C5 body minus `semantic`/`suggested` (added by the API). Never raises: any runtime/UC failure, malformed or
    unexpected response is an `error` code with every governance row `unavailable` (no fabricated state)."""
    try:
        url = _runtime(settings)
        status, body = _post_runtime(url, "/v1/catalog", headers=_runtime_headers(settings))
        if status != 200:
            raise AnalyticsDbError("unavailable", "Unity Catalog runtime error")
        out = _Catalog.model_validate(body).model_dump()
        if out["profile"] != UC_PROFILE:
            raise AnalyticsDbError("unsafe_role", "Unity Catalog runtime reported another profile")
        return out
    except ValidationError:
        error = "invalid_response"
    except AnalyticsDbError as exc:
        error = exc.code
    detail = {"not_configured": "DATALAB_UC_RUNTIME_URL not set", "invalid_response":
              "the runtime returned an unexpected response"}.get(error, "the Unity Catalog runtime is unreachable")
    return {"available": False, "error": error, "source": SOURCE, "profile": UC_PROFILE, "resources": [],
            "observed": None, "enforcement": [], "discovered": {"catalogs": [], "schemas": []},
            "governance": [_row(i, s, label, "unavailable", detail) for i, s, label in _STAGES],
            "engine": {"name": ENGINE, "native": None}, "snapshot": {"exported_at": None}}  # nothing checked
