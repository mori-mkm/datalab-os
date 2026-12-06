"""The `uc-runtime` service (ANALYTICS-005): runs ONLY inside its container (infra/unity-catalog).

    POST /v1/query   {"intent": <intent v2>, "kind": "answer"|"verify"} -> run result, or {"error": {...}}
    GET  /v1/catalog -> catalog + governance rows (self-checks of this container and live storage probes)
    GET  /healthz

Accepts an intent, never SQL. Reads its UC token from a read-only file per request (renewed by the minter).
Responses and logs carry no token and no vended credential; vended keys live only in local variables.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from datalab.analytics_db import uc_engine
from datalab.analytics_db.executor import AnalyticsDbError

ENDPOINT = os.environ.get("UC_ENDPOINT", "http://uc-server:8080")
TOKEN_FILE = Path(os.environ.get("UC_TOKEN_FILE", "/run/token/runtime_token"))
# ANALYTICS-006 C7: SHA-256 of the DataLab API's service token (not a secret); the token itself never enters here
CLIENT_HASH_FILE = Path(os.environ.get("UC_CLIENT_TOKEN_SHA256_FILE", "/run/client-auth/token.sha256"))
S3_HOST = f"{uc_engine.BUCKET}.s3.us-east-1.amazonaws.com"
MAX_BODY = 64 * 1024
# What this container is allowed to have mounted (everything else is a finding).
EXPECTED_MOUNTS = {"/app/src", "/run/token", "/etc/ssl/certs/ca-certificates.crt", "/tmp",
                   "/run/client-auth/token.sha256"}
ADMIN_PATHS = ["/home/unitycatalog/etc/conf/token.txt", "/run/keys/idp_private.pem", "/app/infra",
               "/var/run/docker.sock", "/run/docker.sock", "/data"]
ADMIN_HOSTS = ["sts-shim", "uc-metastore", "uc-idp", "uc-token-minter", "sts-gateway", "rustfs"]
_row = uc_engine._row


def _token() -> str | None:
    try:
        return TOKEN_FILE.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _client_ok(header: str | None) -> bool:
    """The caller's bearer token hashes to the mounted SHA-256 (constant time). No hash file -> nobody passes."""
    try:
        expected = CLIENT_HASH_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return False
    if not expected or not header or not header.startswith("Bearer "):
        return False
    return hmac.compare_digest(hashlib.sha256(header[7:].encode()).hexdigest(), expected)


def _auth_code(code: str | None, token: str | None) -> str | None:
    """T01: a 401 while the runtime's own token is past its `exp` is `auth_expired`; any other 401 stays
    `auth_failed`. Neither is ever an authorization denial."""
    exp = uc_engine._token_expiry(token) if code == "auth_failed" and token else None
    return "auth_expired" if exp is not None and exp <= time.time() else code


# ---------- self-checks (G09/G10): observed from this process, the effective runtime identity ----------

def _mounts() -> set[str]:
    try:
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
    except OSError:
        return set()
    points = {ln.split()[4] for ln in lines}
    return {p for p in points if not p.startswith(("/proc", "/sys", "/dev")) and p not in ("/", "/etc/hosts",
                                                                                          "/etc/hostname",
                                                                                          "/etc/resolv.conf")}


def _cap_eff() -> str | None:
    try:
        return next((ln.split()[1] for ln in Path("/proc/self/status").read_text().splitlines()
                     if ln.startswith("CapEff:")), None)
    except OSError:
        return None


def self_checks() -> list[dict]:
    mounts, cap, uid = _mounts(), _cap_eff(), os.getuid()
    present = [p for p in ADMIN_PATHS if os.path.exists(p)]
    extra = sorted(mounts - EXPECTED_MOUNTS)
    ok = not present and not extra and uid != 0 and cap is not None and int(cap, 16) == 0
    rows = [_row("runtime_isolation", "identity", "Runtime holds no admin secret, protected volume or Docker socket",
                 "enforced" if ok else "not_enforced",
                 f"uid {uid}, CapEff {cap}; mounts {sorted(mounts)}; unexpected mounts {extra or 'none'}; "
                 f"admin/storage paths present {present or 'none'}")]
    rows.append(_network_row())
    return rows


EGRESS_PROBES = [("1.1.1.1", 443), ("host.docker.internal", 8030)]  # internet, host (DataLab API)


def _connects(target: tuple[str, int]) -> bool:
    try:
        with socket.create_connection(target, timeout=3):
            return True
    except OSError:
        return False


def _resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, None)
        return True
    except OSError:
        return False


_NETWORK: dict | None = None  # the network row, measured once per container start (a lookup that fails waits for
_NETWORK_LOCK = threading.Lock()  # the resolver timeout, ~6 s each); the network cannot change while it runs


def _network_row() -> dict:
    global _NETWORK
    with _NETWORK_LOCK:
        if _NETWORK is None:
            with ThreadPoolExecutor(len(ADMIN_HOSTS) + len(EGRESS_PROBES)) as pool:
                reachable = [h for h, ok in zip(ADMIN_HOSTS, pool.map(_resolves, ADMIN_HOSTS)) if ok]
                reachable += [f"{h}:{p}" for (h, p), ok in zip(EGRESS_PROBES, pool.map(_connects, EGRESS_PROBES))
                              if ok]
            observed = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
            _NETWORK = _row("runtime_network", "credential",
                            "Runtime cannot reach the STS shim, issuer, metastore, the internet or the host",
                            "enforced" if not reachable else "not_enforced",
                            f"observed at container start ({observed}); unresolvable from the runtime network: "
                            f"{', '.join(h for h in ADMIN_HOSTS if h not in reachable)}; no connection to "
                            f"{', '.join(f'{h}:{p}' for h, p in EGRESS_PROBES if f'{h}:{p}' not in reachable)}"
                            + (f"; REACHABLE: {', '.join(reachable)}" if reachable else ""))
        return _NETWORK


# ---------- live storage probes (G04/G05/G06): RustFS decides, observed with real vended credentials ----------

def _vend(c: httpx.Client, full: str) -> dict:
    _, t = uc_engine._call(c, "GET", f"{uc_engine.API}/tables/{full}", full)
    _, cred = uc_engine._call(c, "POST", f"{uc_engine.API}/temporary-table-credentials", full,
                              json={"table_id": uc_engine._str(t, "table_id", full), "operation": "READ"})
    aws = cred.get("aws_temp_credentials")
    if not isinstance(aws, dict) or not all(isinstance(aws.get(k), str) and re.fullmatch(r"[A-Za-z0-9/+=._-]+", aws[k])
                                            for k in ("access_key_id", "secret_access_key", "session_token")):
        raise AnalyticsDbError("unavailable", "vended credential has an unexpected shape")
    return aws


def _probe(aws: dict | None, sql: str) -> str:
    """'ok', 'denied' (HTTP 403 from storage) or 'error: <type>'. Credentials only in this connection's secret.
    The SQL must read object CONTENT: count(*) over read_text() is answered without fetching the object."""
    import duckdb

    con = duckdb.connect(":memory:", config={"autoinstall_known_extensions": False,
                                             "autoload_known_extensions": False})
    try:
        con.execute("LOAD httpfs")
        if aws:
            con.execute(f"CREATE SECRET (TYPE s3, KEY_ID '{aws['access_key_id']}', SECRET '{aws['secret_access_key']}',"
                        f" SESSION_TOKEN '{aws['session_token']}', REGION 'us-east-1')")  # charset-checked in _vend
        else:
            con.execute("CREATE SECRET (TYPE s3, PROVIDER config, REGION 'us-east-1')")  # anonymous
        con.execute(sql).fetchall()
        return "ok"
    except duckdb.Error as exc:
        text = str(exc)
        return "denied" if ("403" in text or "Forbidden" in text or "AccessDenied" in text) else \
            f"error: {type(exc).__name__}"
    finally:
        con.close()


def storage_checks(c: httpx.Client) -> list[dict]:
    log0 = "_delta_log/00000000000000000000.json"
    orders, customers, restricted = (f"s3://{uc_engine.BUCKET}/{p}/{log0}" for p in
                                     ("sales/orders", "sales/customers", "restricted/orders_all_regions"))
    try:
        aws = _vend(c, "datalab.sales.orders")
    except AnalyticsDbError as exc:
        return [_row("storage_checks", "storage", "Storage-level enforcement probes", "not_verified",
                     f"could not obtain a READ credential: {exc.code}")]
    own = _probe(aws, f"SELECT length(content) FROM read_text('{orders}')")
    rows = [_row("credential_scoped_read", "credential", "Vended READ credential reads its own table",
                 "verified" if own == "ok" else "not_verified", f"orders credential -> orders objects: {own}")]

    def refused(id_: str, stage: str, label: str, what: str, result: str) -> dict:
        # Only meaningful next to a working credential: a refusal from a broken credential proves nothing.
        status = "enforced" if result == "denied" and own == "ok" else "not_verified"
        return _row(id_, stage, label, status, f"{what}: {result}")

    rows += [
        refused("storage_anonymous_denied", "storage", "Objects unreadable without a credential",
                "no credential -> orders objects", _probe(None, f"SELECT length(content) FROM read_text('{orders}')")),
        refused("storage_cross_table_denied", "storage", "A table's credential cannot read another table",
                "orders credential -> customers objects",
                _probe(aws, f"SELECT length(content) FROM read_text('{customers}')")),
        refused("storage_restricted_denied", "storage", "Protected table's objects unreadable by the runtime",
                "orders credential -> restricted objects",
                _probe(aws, f"SELECT length(content) FROM read_text('{restricted}')")),
        # the s3-gateway answers 403 to any non-GET/HEAD before RustFS sees it; RustFS's own session-policy write
        # denial is shown by the evaluator's direct test (G06), not by this row
        refused("storage_write_denied", "storage", "Writes refused on the runtime's storage path",
                "orders credential -> PUT under orders/ (refused by the read-only s3-gateway)",
                _probe(aws, f"COPY (SELECT 1 AS probe) TO 's3://{uc_engine.BUCKET}/sales/orders/_datalab_write_probe.csv'")),
    ]
    rows.append(_engine_row())
    return rows


def _engine_row() -> dict:
    """Measured through the engine itself (reviewer note): ATTACH via the unity_catalog extension and read one row of
    an authorized table, exactly as queries do. No storage secret is created here; DuckDB asks UC per table."""
    try:
        con = uc_engine._duck(_token() or "", ENDPOINT)
        try:
            n = con.execute("SELECT count(*) FROM (SELECT 1 FROM uc.sales.orders LIMIT 1)").fetchone()[0]
        finally:
            con.close()
        result = "ok" if n == 1 else "empty"
    except Exception as exc:  # noqa: BLE001 - reported as not_verified, never a secret
        result = f"error ({getattr(exc, 'code', type(exc).__name__)})"
    return _row("engine_native", "engine", "DuckDB unity_catalog + delta extensions (native, Linux runtime)",
                "verified" if result == "ok" else "not_verified",
                f"ATTACH (TYPE unity_catalog, READ_ONLY) + 1 row of uc.sales.orders: {result}; DuckDB asks UC for a "
                "READ credential per table and transaction; no static storage key exists in the runtime")


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "datalab-uc-runtime"

    def _send(self, status: int, obj: dict) -> None:
        data = json.dumps(obj, default=str).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _unauthenticated(self) -> bool:
        """C7: /v1/* only for the DataLab API's service credential; answered before any UC/storage work."""
        if _client_ok(self.headers.get("authorization")):
            return False
        self._send(401, {"error": {"code": "auth_failed", "message": "runtime client not authenticated"}})
        return True

    def do_GET(self):  # noqa: N802
        if self.path == "/healthz":
            return self._send(200, {"ok": True})
        if self.path == "/v1/catalog":
            if self._unauthenticated():
                return None
            token = _token()
            out = uc_engine.native_catalog(token, ENDPOINT, self_checks(), storage_checks)
            out["error"] = _auth_code(out.get("error"), token)
            return self._send(200, out)
        self._send(404, {"error": {"code": "query_failed", "message": "not found"}})

    def do_POST(self):  # noqa: N802
        try:
            size = int(self.headers.get("content-length") or 0)
        except ValueError:
            size = -1
        # drained before any reply: an unread body makes the close a TCP reset, so the client never sees the 4xx
        raw = self.rfile.read(size) if 0 < size <= MAX_BODY else b""
        if self.path != "/v1/query":
            return self._send(404, {"error": {"code": "query_failed", "message": "not found"}})
        if self._unauthenticated():
            return None
        if not raw or not (self.headers.get("content-type") or "").startswith("application/json"):
            return self._send(400, {"error": {"code": "query_failed", "message": "bad request"}})
        try:
            body = json.loads(raw)
            intent, kind = body["intent"], body["kind"]
        except (ValueError, KeyError, TypeError, RecursionError):
            return self._send(400, {"error": {"code": "query_failed", "message": "bad request"}})
        token = _token()
        if not token:
            return self._send(503, {"error": {"code": "not_configured", "message": "runtime token not available"}})
        decisions: list[dict] = []
        try:
            return self._send(200, uc_engine.native_run(token, ENDPOINT, intent, kind, decisions.append))
        except AnalyticsDbError as exc:
            code = _auth_code(exc.code, token)
            return self._send(502 if code == "unavailable" else 403 if code == "access_denied" else 400,
                              {"error": {"code": code, "message": exc.message, "decisions": decisions}})
        except Exception as exc:  # noqa: BLE001 - never a stack trace or a secret over the wire
            return self._send(500, {"error": {"code": "query_failed", "message": f"runtime error ({type(exc).__name__})"}})

    def log_message(self, fmt, *args):  # request line only; bodies are never logged
        print(f"uc-runtime: {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}", flush=True)


if __name__ == "__main__":
    threading.Thread(target=_network_row, daemon=True).start()  # measured before the first catalog request
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
