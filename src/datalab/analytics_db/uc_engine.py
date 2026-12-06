"""`uc_commerce` engine (ANALYTICS-004 contract C3/C5): Unity Catalog decides, DuckDB + Delta executes.

Every UC call is made as the runtime principal (settings `uc_endpoint` + `uc_token`; never an admin token). Per
table: GET table, then temporary-table-credentials READ; any 401/403 fails closed (`access_denied`). DuckDB only
reads the `file://` location UC returned, after checking it equals the table's storage_location and lies inside
`uc_snapshot_root`. Only builder / verification SQL reaches DuckDB; no public function takes SQL text.

Known limitation (stated, not hidden): with `file://` storage UC enforces access at the catalog API only; any local
process can read the Delta files directly (governance row `storage_enforcement` = not_enforced).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.request import url2pathname

import httpx

from datalab.analytics_db.executor import AnalyticsDbError, _json, json_params
from datalab.config import ROOT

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
ENGINE = "duckdb+delta"
SOURCE = "uc_commerce"
API = "/api/2.1/unity-catalog"
ME = "/api/1.0/unity-control/scim2/Me"
RESTRICTED = "datalab.restricted.orders_all_regions"  # governance probe only; never mapped
TIMEOUT = 10.0
DEFAULT_SNAPSHOT_ROOT = ROOT / "workspace" / "uc" / "delta"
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


def _config(settings: Any) -> tuple[str, str, Path]:
    endpoint, token = getattr(settings, "uc_endpoint", None), getattr(settings, "uc_token", None)
    token = token.get_secret_value() if hasattr(token, "get_secret_value") else token
    if not endpoint or not token:
        raise AnalyticsDbError("not_configured", f"source {SOURCE} is not configured")
    return endpoint.rstrip("/"), token, Path(getattr(settings, "uc_snapshot_root", None) or DEFAULT_SNAPSHOT_ROOT)


def _client(endpoint: str, token: str | None) -> httpx.Client:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx.Client(base_url=endpoint, headers=headers, timeout=TIMEOUT, transport=_TRANSPORT)


def _call(c: httpx.Client, method: str, path: str, what: str, **kw) -> tuple[int, dict]:
    """(status, json) for a 2xx; 401/403/other 4xx -> access_denied (fail closed); network/5xx -> unavailable.
    Messages are fixed: never the token, header or server text."""
    try:
        r = c.request(method, path, **kw)
    except httpx.HTTPError:
        raise AnalyticsDbError("unavailable", "Unity Catalog is unreachable") from None
    if r.status_code >= 500:
        raise AnalyticsDbError("unavailable", f"Unity Catalog error (HTTP {r.status_code})")
    if r.status_code >= 400:
        raise AnalyticsDbError("access_denied", f"{what}: denied by Unity Catalog (HTTP {r.status_code})")
    try:
        return r.status_code, r.json()
    except ValueError:
        raise AnalyticsDbError("unavailable", "Unity Catalog returned an invalid response") from None


def _principal(c: httpx.Client) -> str:
    """The caller's email as UC reports it (never decoded from the token or read from config)."""
    _, me = _call(c, "GET", ME, "principal")
    emails = [e.get("value") for e in me.get("emails") or [] if isinstance(e, dict)]
    email = next((e for e in emails if e), None) or me.get("userName")
    if not isinstance(email, str) or not email:
        raise AnalyticsDbError("access_denied", "principal: Unity Catalog returned no identity")
    return email


def _manifest(root: Path) -> dict | None:
    try:
        return json.loads((root / "MANIFEST.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _location(url: Any, storage_location: Any, root: Path, full: str) -> Path:
    """The local path DuckDB may read, or access_denied."""
    reject = AnalyticsDbError("access_denied", f"{full}: storage location rejected")
    if not isinstance(url, str) or not isinstance(storage_location, str):
        raise reject
    parsed = urlparse(url)
    if parsed.scheme != "file" or parsed.netloc not in ("", "localhost") or url.rstrip("/") != storage_location.rstrip("/"):
        raise reject
    path, base = Path(url2pathname(parsed.path)).resolve(), root.resolve()
    if path == base or not path.is_relative_to(base):
        raise reject
    return path


def _authorize(c: httpx.Client, full: str, root: Path) -> dict:
    """GET table + credentials READ as the runtime; returns path, decision and snapshot of one table."""
    started = time.perf_counter()
    get_status, table = _call(c, "GET", f"{API}/tables/{full}", full)
    cred_status, cred = _call(c, "POST", f"{API}/temporary-table-credentials", full,
                              json={"table_id": table.get("table_id"), "operation": "READ"})
    path = _location(cred.get("url"), table.get("storage_location"), root, full)
    m = re.match(r"snapshot (\S+);", table.get("comment") or "")
    return {"path": path, "duration_ms": round((time.perf_counter() - started) * 1000),
            "exported_at": m.group(1) if m else None,
            "decision": {"table": full, "get_table": get_status, "credentials": f"READ {cred_status}",
                         "location_ok": True}}


def delta_files(table: Path) -> list[str]:
    """Active data files of the Delta table at `table` (a UC-validated location), resolved from its transaction log
    by delta-rs. DuckDB's own `delta` extension is blocked on this machine by Windows Application Control, so DuckDB
    reads these files with its built-in `read_parquet`. Fails closed on anything plain parquet reading would get
    wrong: reader features (deletion vectors, column mapping, ...), partition columns, files outside the table."""
    try:
        from deltalake import DeltaTable
    except ImportError:
        raise AnalyticsDbError("unavailable", "Delta reader (deltalake) is not available") from None
    try:
        dt = DeltaTable(str(table))
        protocol, partitions, uris = dt.protocol(), dt.metadata().partition_columns, dt.file_uris()
    except Exception:
        raise AnalyticsDbError("unavailable", "Delta table could not be read") from None
    if protocol.min_reader_version > 1 or protocol.reader_features or partitions:
        raise AnalyticsDbError("unavailable", "Delta table uses features this reader does not support")
    base = table.resolve()
    files = []
    for uri in uris:
        path = Path(url2pathname(urlparse(uri).path) if uri.startswith("file:") else uri).resolve()
        if not path.is_relative_to(base) or path.suffix != ".parquet":
            raise AnalyticsDbError("access_denied", "Delta data file outside the authorized location")
        files.append(str(path))
    if not files:
        raise AnalyticsDbError("unavailable", "Delta table has no data files")
    return files


def run_all(settings: Any, profile: dict, queries: list[dict],
            on_decision: Callable[[dict], None] | None = None) -> dict:
    """Drop-in for executor._run_all for `uc_commerce`. `on_decision(uc)` is called per table with the C6 event
    payload {source, principal, resource, decision, engine, duration_ms, snapshot}, including "denied" before the
    error is raised."""
    if profile != UC_PROFILE:
        raise ValueError("unknown profile")
    needed = sorted({s for q in queries for s in re.findall(r"analytics_commerce\.\w+", q["sql"])})
    if any(s not in TABLES for s in needed):
        raise ValueError("query references a table outside the Unity Catalog mapping")
    endpoint, token, root = _config(settings)
    manifest = _manifest(root)
    shas = None if manifest is None else {k: v.get("sha256") for k, v in (manifest.get("tables") or {}).items()}
    grants: dict[str, dict] = {}
    with _client(endpoint, token) as c:
        user = _principal(c)
        if user != profile["role"]:  # fail closed before any table is read (PG path: executor `unsafe_role`)
            raise AnalyticsDbError("unsafe_role", "Unity Catalog principal is not the runtime principal")
        for s in needed:
            full, started = TABLES[s], time.perf_counter()
            try:
                grants[s] = _authorize(c, full, root)
            except AnalyticsDbError as exc:
                if on_decision and exc.code == "access_denied":
                    on_decision({"source": SOURCE, "principal": user, "resource": full, "decision": "denied",
                                 "engine": ENGINE, "duration_ms": round((time.perf_counter() - started) * 1000),
                                 "snapshot": None})
                raise
            if on_decision:
                on_decision({"source": SOURCE, "principal": user, "resource": full, "decision": "allowed",
                             "engine": ENGINE, "duration_ms": grants[s]["duration_ms"],
                             "snapshot": {"exported_at": grants[s]["exported_at"],
                                          "sha256": None if shas is None else shas.get(full)}})

    import duckdb

    con = duckdb.connect(":memory:")
    try:
        con.execute(_MACRO)
        con.execute("CREATE SCHEMA analytics_commerce")
        for s, g in grants.items():
            files = ", ".join("'" + f.replace("'", "''") + "'" for f in delta_files(g["path"]))
            con.execute(f"CREATE VIEW {s} AS SELECT * FROM read_parquet([{files}])")  # s is a TABLES key
        records = []
        for q in queries:
            sources = sorted(set(re.findall(r"analytics_commerce\.\w+", q["sql"])))
            limit = q.get("limit", 200)
            if type(limit) is not int or limit < 1:
                raise ValueError("limit must be a positive integer")
            sql = to_duckdb(q["sql"])
            names = set(re.findall(r"\$(\w+)", sql))
            params = {k: v for k, v in q["params"].items() if k in names}
            started = time.perf_counter()
            try:
                cur = con.execute(sql, params)
                rows = cur.fetchmany(limit + 1)
            except duckdb.Error:
                raise AnalyticsDbError("query_failed", "analytics query failed") from None
            columns = [d[0] for d in cur.description or []]
            uc_tables = sorted(TABLES[x] for x in sources)
            exported = ",".join(sorted({e for x in sources if (e := grants[x]["exported_at"])})) or None
            records.append({
                "purpose": q["purpose"], "sql": q["sql"], "params": json_params(q["params"]), "sources": sources,
                "columns": columns, "rows": [{k: _json(v) for k, v in zip(columns, r)} for r in rows[:limit]],
                "row_count": min(len(rows), limit), "truncated": len(rows) > limit,
                "duration_ms": round((time.perf_counter() - started) * 1000),
                "engine": ENGINE, "uc_tables": uc_tables,
                "decision": [grants[x]["decision"] for x in sources],
                "snapshot": {"exported_at": exported,
                             "sha256": None if shas is None else {t: shas.get(t) for t in uc_tables}},
            })
    finally:
        con.close()
    return {"profile": profile, "current_user": user, "queries": records}


# ---------- catalog (C5) ----------

def _row(id_: str, label: str, status: str, detail: str) -> dict:
    return {"id": id_, "label": label, "status": status, "detail": detail}


def _status(c: httpx.Client, method: str, path: str, **kw) -> int | None:
    try:
        return c.request(method, path, **kw).status_code
    except httpx.HTTPError:
        return None


def _denied_row(id_: str, label: str, code: int | None, what: str, expected: int) -> dict:
    """Verified only on the exact expected refusal: a 401 on an authenticated probe means a bad or expired token,
    which proves nothing about the grant being denied."""
    if code is None:
        return _row(id_, label, "unavailable", "Unity Catalog unreachable")
    return _row(id_, label, "verified" if code == expected else "not_verified", f"{what} -> HTTP {code}")


_EXPECTED_GRANTS = [("catalog", "datalab", "USE CATALOG"), ("schema", "datalab.sales", "USE SCHEMA")] + \
    [("table", t, "SELECT") for t in UC_PROFILE["resources"]]


def _grants_row(c: httpx.Client, user: str | None) -> dict:
    label = "Runtime grants read back from UC"
    seen = []
    for kind, name, expected in _EXPECTED_GRANTS:
        try:
            r = c.get(f"{API}/permissions/{kind}/{name}")
        except httpx.HTTPError:
            return _row("uc_grants", label, "unavailable", "Unity Catalog unreachable")
        if r.status_code != 200:
            return _row("uc_grants", label, "not_verified", f"permissions/{kind}/{name} -> HTTP {r.status_code}")
        try:
            assignments = r.json().get("privilege_assignments") or []
        except ValueError:
            return _row("uc_grants", label, "not_verified", f"permissions/{kind}/{name}: invalid response")
        privs = sorted({p for a in assignments if a.get("principal") == user for p in a.get("privileges") or []})
        seen.append((name, privs, privs == [expected]))
    detail = "; ".join(f"{n}: {', '.join(p) or 'none'}" for n, p, _ in seen)
    return _row("uc_grants", label, "verified" if all(ok for *_, ok in seen) else "not_verified", detail)


def _snapshot_row(settings: Any) -> dict:
    label = "Data snapshot (static copy, not synchronized)"
    root = Path(getattr(settings, "uc_snapshot_root", None) or DEFAULT_SNAPSHOT_ROOT)
    m = _manifest(root)
    if not m:
        return _row("snapshot", label, "unavailable", "MANIFEST.json not readable")
    return _row("snapshot", label, "configured",  # a manifest claim, not a live check
                f"exported {m.get('exported_at')} from the PostgreSQL analytics_commerce views; NOT synchronized; "
                "fingerprints come from MANIFEST.json and are not re-verified at query time")


def catalog(settings: Any) -> dict:
    """C5 body minus `semantic`/`suggested` (added by the API). Never raises for UC state: `error` is a field."""
    error, user, resources, discovered = None, None, [], {"catalogs": [], "schemas": []}
    configured = bool(getattr(settings, "uc_endpoint", None) and getattr(settings, "uc_token", None))
    governance = [_row("uc_configured", "UC endpoint and runtime token configured",
                       "configured" if configured else "not_verified",
                       "endpoint and runtime token set (values not shown)" if configured else
                       "DATALAB_UC_ENDPOINT / DATALAB_UC_TOKEN not set")]
    try:
        endpoint, token, _root = _config(settings)
        with _client(endpoint, None) as anon:
            governance.append(_denied_row("uc_authorization", "UC authorization enabled (no token -> 401)",
                                          _status(anon, "GET", f"{API}/catalogs"), "unauthenticated GET /catalogs", 401))
        with _client(endpoint, token) as c:
            try:
                user = _principal(c)
                for full in UC_PROFILE["resources"]:
                    _, t = _call(c, "GET", f"{API}/tables/{full}", full)
                    resources.append({"name": full, "comment": t.get("comment"), "preview": False,
                                      "columns": [{"name": col.get("name"), "type": col.get("type_text")}
                                                  for col in t.get("columns") or []]})
                _, cats = _call(c, "GET", f"{API}/catalogs", "catalogs")
                for cat in cats.get("catalogs") or []:
                    discovered["catalogs"].append({"name": cat.get("name"), "comment": cat.get("comment")})
                    _, sch = _call(c, "GET", f"{API}/schemas", "schemas", params={"catalog_name": cat.get("name")})
                    discovered["schemas"] += [{"full_name": s.get("full_name"), "comment": s.get("comment")}
                                              for s in sch.get("schemas") or []]
            except AnalyticsDbError as exc:
                error = exc.code
            principal_ok = user == UC_PROFILE["role"]
            governance.append(_row("uc_principal", "Runtime principal reported by UC",
                                   "verified" if principal_ok else ("unavailable" if user is None else "not_verified"),
                                   f"UC reports {user}; expected {UC_PROFILE['role']}" if user else "identity not read"))
            governance.append(_grants_row(c, user))
            governance.append(_denied_row("uc_restricted_denied", "Restricted table denied to the runtime",
                                          _status(c, "GET", f"{API}/tables/{RESTRICTED}"), f"GET {RESTRICTED}", 403))
            governance.append(_write_row(c))
    except AnalyticsDbError as exc:  # not configured
        error = exc.code
    have = {g["id"] for g in governance}
    governance += [_row(i, label, "unavailable", "not checked: Unity Catalog not configured")
                   for i, label in [("uc_authorization", "UC authorization enabled (no token -> 401)"),
                                    ("uc_principal", "Runtime principal reported by UC"),
                                    ("uc_grants", "Runtime grants read back from UC"),
                                    ("uc_restricted_denied", "Restricted table denied to the runtime"),
                                    ("uc_write_denied", "Write credentials denied to the runtime")] if i not in have]
    governance += [
        _row("storage_enforcement", "Storage-level enforcement", "not_enforced",
             "file:// storage: DuckDB reads the Delta files directly; any local process can read them without UC"),
        _row("admin_credential_isolation", "Admin credentials isolated from the runtime", "not_enforced",
             "local demo: the UC admin token and the local IdP signing key live under infra/unity-catalog/.state, "
             "readable by the same OS user that runs the API; the API never loads them, but nothing prevents it"),
        _snapshot_row(settings),
        _row("row_filters_masks", "Row filters / column masks", "unavailable",
             "not available in UC OSS; scope comes from the snapshot export through the restricted views"),
        _row("unity_gateway", "Unity Gateway", "unavailable", "future, not implemented"),
    ]
    return {"available": error is None, "error": error, "source": SOURCE, "profile": UC_PROFILE,
            "resources": resources, "observed": {"current_user": user} if user else None, "enforcement": [],
            "discovered": discovered, "governance": governance}


def _write_row(c: httpx.Client) -> dict:
    label, what = "Write credentials denied to the runtime", "credentials READ_WRITE"
    try:
        r = c.get(f"{API}/tables/{UC_PROFILE['resources'][0]}")
        table_id = r.json().get("table_id") if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return _row("uc_write_denied", label, "unavailable", "Unity Catalog unreachable")
    if table_id is None:
        return _row("uc_write_denied", label, "not_verified", f"table id not readable (HTTP {r.status_code})")
    code = _status(c, "POST", f"{API}/temporary-table-credentials", json={"table_id": table_id, "operation": "READ_WRITE"})
    return _denied_row("uc_write_denied", label, code, what, 403)
