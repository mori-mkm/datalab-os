"""DataLab AI Gateway (ANALYTICS-006 §3): auth -> principal -> registry -> policy -> schema/limits -> tool ->
output guard -> audit. Lives in the API process; the MCP server is only a protocol adapter in front of it.

Identity comes only from the bearer token / operator session; nothing in a request body can name a principal.
No LLM takes part in any decision here.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import statistics
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from datalab.config import Settings
from datalab.gateway.registry import TOOLS
from datalab.gateway.hardening import BoundedAuditLog, BoundedExecutor, ExecutorSaturated
from datalab.services.run_service import RunService

DEFAULT_LIMITS = {"calls_per_min": 30, "run_analysis_per_min": 10, "concurrent_runs": 2, "runs_per_hour": 20,
                  "max_args_bytes": 4096, "max_rows": 200, "max_result_bytes": 262144, "max_wait_s": 20}
DENY_CODES = {"access_denied", "invalid_arguments", "rate_limited", "limit_exceeded"}
SESSION_TTL_S = 12 * 3600
PRINCIPAL_ID = re.compile(r"[a-z][a-z0-9_]{0,63}")


class AuthError(Exception):
    def __init__(self, code: str) -> None:  # unauthenticated | token_expired; never says which token exists
        super().__init__(code)
        self.code = code


class ToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


# ---------- token state (C1) ----------

def _sha(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def read_principals(state_dir: Path) -> dict[str, dict]:
    try:
        data = json.loads((state_dir / "principals.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def issue(state_dir: Path, principal: str, ttl_hours: float = 24 * 30) -> Path:
    """(Re)issue a random token: the file gets the value, principals.json only its SHA-256 + expiry."""
    if not PRINCIPAL_ID.fullmatch(principal):
        raise ValueError("invalid principal id")
    token = secrets.token_urlsafe(32)
    (state_dir / "tokens").mkdir(parents=True, exist_ok=True)
    path = state_dir / "tokens" / f"{principal}.token"
    path.write_text(token, encoding="utf-8")
    entries = read_principals(state_dir)
    expires = datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
    entries[principal] = {"sha256": _sha(token), "expires_at": expires.isoformat()}
    (state_dir / "principals.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")
    return path


def expired(entry: dict) -> bool:
    try:
        return datetime.fromisoformat(entry["expires_at"]) <= datetime.now(timezone.utc)
    except (KeyError, TypeError, ValueError):
        return True  # no valid expiry = not usable


# ---------- policy ----------

def load_policy(path: Path) -> dict[str, dict]:
    """principal -> {kind, tools, sources, run_scope, limits}. Missing/invalid file = empty policy (deny all)."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    defaults = {**DEFAULT_LIMITS, **((raw.get("defaults") or {}).get("limits") or {})}
    out = {}
    for pid, p in (raw.get("principals") or {}).items():
        p = p or {}
        out[str(pid)] = {"kind": p.get("kind", "agent"), "tools": [t for t in p.get("tools") or [] if t in TOOLS],
                         "sources": list(p.get("sources") or []),
                         "run_scope": p.get("run_scope") if p.get("run_scope") in ("own", "all") else "none",
                         "limits": {**defaults, **(p.get("limits") or {})}}
    return out


# ---------- output guard ----------

_SECRET_KEY = re.compile(r"token|passw|dsn|secret|credential|aws_|api_?key|authorization|private_key", re.I)
_SECRET_VALUE = re.compile(
    r"(postgres(ql)?|mysql|mongodb(\+srv)?)://[^\s@/]*:[^\s@/]*@|bearer\s+[a-z0-9._~+/=-]{8,}|AKIA[0-9A-Z]{16}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY", re.I)
REDACTED = "[redacted]"


def scrub(obj: Any) -> Any:
    """Recursive: drop secret-looking keys, redact secret-looking string values."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items() if not _SECRET_KEY.search(str(k))}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    if isinstance(obj, str) and _SECRET_VALUE.search(obj):
        return REDACTED
    return obj


def _row_lists(obj: Any, out: list) -> list:
    """(container, key) of every `rows`/`points` list, so caps apply wherever a tool put tabular data."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("rows", "points") and isinstance(v, list):
                out.append((obj, k))
            else:
                _row_lists(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _row_lists(v, out)
    return out


def guard(result: dict, limits: dict) -> tuple[dict, int]:
    """Scrub, cap rows, then cap bytes by halving the longest row list. Returns (result, rows returned)."""
    result = scrub(result)
    truncated = False
    for container, key in _row_lists(result, []):
        if len(container[key]) > limits["max_rows"]:
            container[key], truncated = container[key][: limits["max_rows"]], True
    while len(json.dumps(result, default=str)) > limits["max_result_bytes"]:
        lists = [(c, k) for c, k in _row_lists(result, []) if c[k]]
        if not lists:
            raise ToolError("limit_exceeded", "result exceeds the size limit")
        c, k = max(lists, key=lambda ck: len(ck[0][ck[1]]))
        c[k], truncated = c[k][: len(c[k]) // 2], True
    if truncated:
        result["truncated"] = True
    rows = [c[k] for c, k in _row_lists(result, []) if k == "rows"]
    return result, sum(len(r) for r in rows)


def _client_label(client: Any) -> str | None:
    """Self-declared MCP clientInfo: an audit label only, never authorization."""
    if isinstance(client, dict):
        client = "/".join(str(client[k]) for k in ("name", "version") if client.get(k))
    if not isinstance(client, str) or not client:
        return None
    return re.sub(r"[^\w .:/@+-]", "", client)[:100] or None


class Gateway:
    def __init__(self, settings: Settings, runs: RunService) -> None:
        self.settings, self.runs = settings, runs
        self.policy = load_policy(settings.gateway_policy)
        self.audit_path = settings.workspace_dir / "gateway" / "audit.jsonl"
        self.lock = threading.Lock()  # rate windows, run admission
        self._audit_log = BoundedAuditLog(self.audit_path)
        self._windows: dict[tuple, deque] = defaultdict(deque)
        self._sessions: dict[str, tuple[str, float, str]] = {}  # sid -> (principal, expiry, token sha256)
        self._suppressed = 0  # unauthenticated attempts not written (throttled)
        # Running Python threads cannot be killed safely; their admission slot stays occupied until completion.
        self._pool = BoundedExecutor(max_workers=8)

    # ---------- authentication ----------

    def authenticate(self, token: str) -> str:
        """Constant-time compare against every stored hash; the answer never says which principal was close."""
        digest, found = _sha(token or ""), None
        for pid, entry in read_principals(self.settings.gateway_state_dir).items():
            if isinstance(entry, dict) and hmac.compare_digest(digest, str(entry.get("sha256", ""))):
                found = (pid, entry)
        if found is None or found[0] not in self.policy:
            raise AuthError("unauthenticated")
        if expired(found[1]):
            raise AuthError("token_expired")
        return found[0]

    def kind(self, principal: str) -> str | None:
        return self.policy.get(principal, {}).get("kind")

    def open_session(self, principal: str, token: str) -> str:
        """The session is bound to the token it was exchanged for: rotation, expiry or revocation ends it."""
        sid = secrets.token_urlsafe(32)
        with self.lock:
            self._sessions[sid] = (principal, time.time() + SESSION_TTL_S, _sha(token))
        return sid

    def session(self, sid: str) -> str | None:
        with self.lock:
            entry = self._sessions.get(sid)
        if entry is not None and entry[1] >= time.time():
            current = read_principals(self.settings.gateway_state_dir).get(entry[0])
            if (isinstance(current, dict) and entry[0] in self.policy and not expired(current)
                    and hmac.compare_digest(entry[2], str(current.get("sha256", "")))):
                return entry[0]
        with self.lock:
            self._sessions.pop(sid, None)
        return None

    def close_session(self, sid: str) -> None:
        with self.lock:
            self._sessions.pop(sid, None)

    # ---------- limits ----------

    def _hit(self, key: tuple, limit: int, window_s: float) -> bool:
        """Sliding window: record a hit and say whether it is within `limit` (caller holds the lock)."""
        now, q = time.monotonic(), self._windows[key]
        while q and q[0] <= now - window_s:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def admit_run(self, principal: str, start):
        """Concurrency + runs/hour checked and the run started under one lock (no check-then-act race)."""
        limits = self.policy[principal]["limits"]
        with self.lock:
            active = [i for i in self.runs.active() if i.origin and i.origin.principal == principal]
            if len(active) >= limits["concurrent_runs"]:
                raise ToolError("limit_exceeded", "too many active runs for this principal")
            if not self._hit((principal, "runs/hour"), limits["runs_per_hour"], 3600):
                raise ToolError("limit_exceeded", "hourly run limit reached")
            return start()

    # ---------- the call pipeline ----------

    def visible_tools(self, principal: str) -> list[dict]:
        allowed = set(self.policy.get(principal, {}).get("tools", []))
        return [t for name, t in TOOLS.items() if name in allowed]

    def call(self, principal: str, tool: str, arguments: Any, client: Any = None,
             correlation_id: Any = None, channel: str = "mcp") -> dict:
        from datalab.gateway import tools as handlers  # handlers import the API's catalog helpers

        started = time.monotonic()
        call_id = f"call_{uuid.uuid4().hex[:16]}"
        if not (isinstance(correlation_id, str) and re.fullmatch(r"[\w.:-]{1,100}", correlation_id)):
            correlation_id = call_id
        args = arguments if isinstance(arguments, dict) else {}
        ctx: dict[str, Any] = {"call_id": call_id, "correlation_id": correlation_id, "client": _client_label(client),
                               "source": None, "run_id": None, "principal": principal, "tool": tool, "channel": channel}
        result, error, rows = None, None, None
        try:
            policy = self.policy.get(principal)
            limits = policy["limits"] if policy else DEFAULT_LIMITS
            with self.lock:  # every authenticated call counts, denied ones too (no free probing / audit flooding)
                if not self._hit((principal, "calls"), limits["calls_per_min"], 60):
                    raise ToolError("rate_limited", "rate limit reached; retry later")
            spec = TOOLS.get(tool) if isinstance(tool, str) else None
            if policy is None or spec is None or tool not in policy["tools"]:
                raise ToolError("access_denied", "tool not allowed")  # unknown tool looks the same
            if not isinstance(arguments, dict):
                raise ToolError("invalid_arguments", "arguments must be an object")
            if len(json.dumps(arguments, default=str)) > limits["max_args_bytes"]:
                raise ToolError("limit_exceeded", "arguments exceed the size limit")
            try:
                jsonschema.validate(arguments, spec["input_schema"])
            except jsonschema.ValidationError as exc:
                path = "/".join(str(p) for p in exc.absolute_path) or "(root)"
                raise ToolError("invalid_arguments", f"{path}: {exc.validator} constraint failed") from None
            if tool == "run_analysis":
                with self.lock:
                    ok = self._hit((principal, "run_analysis"), limits["run_analysis_per_min"], 60)
                if not ok:
                    raise ToolError("rate_limited", "rate limit reached; retry later")
            if "source" in args:
                ctx["source"] = args["source"]
                handlers.check_source(self, principal, args["source"])  # before any executor or RunService
            try:
                future = self._pool.submit(getattr(handlers, tool), self, principal, args, ctx)
            except ExecutorSaturated:
                raise ToolError("limit_exceeded", "gateway workers busy; retry later") from None
            try:
                raw = future.result(timeout=spec["timeout_s"])
            except FutureTimeout:
                future.cancel()  # only pending work can be cancelled; running work retains its slot
                raise ToolError("timeout", f"tool exceeded {spec['timeout_s']} s") from None
            result, rows = guard(raw, limits)
        except ToolError as exc:
            error = {"code": exc.code, "message": exc.message}
        except Exception:  # never leak internals (messages may carry connection details)
            error = {"code": "internal_error", "message": "internal error"}
        duration_ms = round((time.monotonic() - started) * 1000, 1)
        decision = "deny" if error and error["code"] in DENY_CODES else "allow"
        envelope = {"call_id": call_id, "correlation_id": correlation_id, "principal": principal, "tool": tool,
                    "decision": decision, "ok": error is None, "status": "ok" if error is None else "error",
                    "result": result, "error": error, "run_id": ctx["run_id"], "duration_ms": duration_ms}
        self.audit({"call_id": call_id, "correlation_id": correlation_id, "principal": principal,
                    "client": ctx["client"], "tool": tool if isinstance(tool, str) else None,
                    "source": ctx["source"] if isinstance(ctx["source"], str) else None, "decision": decision,
                    "reason": error["message"] if error else None, "status": envelope["status"],
                    "error_code": error["code"] if error else None, "duration_ms": duration_ms,
                    "run_id": ctx["run_id"], "result_rows": rows, **_digest(arguments)})
        return envelope

    # ---------- audit (C5): append-only by convention, NOT tamper-evident ----------

    def audit(self, record: dict) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(), **record}
        if isinstance(record.get("tool"), str):
            record["tool"] = record["tool"][:64]
        self._audit_log.append(scrub(record))

    def audit_unauthenticated(self, path: str, code: str, peer: str | None = None) -> None:
        """At most 30 records/min per peer; the rest are counted and reported on the next record (no flooding)."""
        with self.lock:
            if not self._hit(("unauthenticated", peer), 30, 60):
                self._suppressed += 1
                return
            suppressed, self._suppressed = self._suppressed, 0
        self.audit({"suppressed_before": suppressed,"call_id": f"call_{uuid.uuid4().hex[:16]}", "correlation_id": None, "principal": None,
                    "client": None, "tool": None, "source": None, "decision": "deny", "reason": f"{code} on {path}"[:200],
                    "status": "error", "error_code": code, "duration_ms": None, "run_id": None, "result_rows": None,
                    "args_digest": None, "question_len": None})

    def iter_audit(self):
        yield from self._audit_log.records()

    def read_audit(self) -> list[dict]:
        return list(self.iter_audit())

    def stats(self) -> dict:
        calls = allowed = denied = errors = 0
        principals, durations = set(), []
        for record in self.iter_audit():
            aggregated = record.get("rate_limited_suppressed_before", 0) + record.get("suppressed_before", 0)
            calls += 1 + aggregated
            allowed += record.get("decision") == "allow"
            denied += (record.get("decision") == "deny") + aggregated
            errors += record.get("decision") == "allow" and record.get("status") == "error"
            if isinstance(record.get("duration_ms"), (int, float)):
                durations.append(record["duration_ms"])
            if record.get("principal"):
                principals.add(record["principal"])
        # Pending aggregated denials have no individual latency sample.
        pending = self._audit_log.pending_count()
        calls += pending
        denied += pending

        def pct(q: float) -> float | None:
            if not durations:
                return None
            if len(durations) == 1:
                return durations[0]
            return round(statistics.quantiles(durations, n=100, method="inclusive")[int(q) - 1], 1)

        return {"calls": calls, "allowed": allowed, "denied": denied, "errors": errors,
                "p50_ms": pct(50), "p95_ms": pct(95), "principals_observed": len(principals)}


def _digest(arguments: Any) -> dict:
    """Arguments are never stored: only a digest of the canonical form and the question length."""
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)
    question = arguments.get("question") if isinstance(arguments, dict) else None
    return {"args_digest": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            "question_len": len(question) if isinstance(question, str) else None}
