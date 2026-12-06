"""Tool handlers: thin adapters over the existing source registry, semantic layer, catalogs and RunService.
No second analytics implementation; MCP runs go through the same `sql_analytics` graph, review included.
Every handler has the signature (gateway, principal, args, ctx) and raises ToolError for a typed failure."""

from __future__ import annotations

import csv
import io
import json
import time

from datalab.analytics_db import semantic, sources
from datalab.gateway.core import Gateway, ToolError
from datalab.schemas.run import RunInfo
from datalab.services.run_store import RUN_ID

_NOT_VISIBLE = "run not found or not accessible"  # unknown and foreign run ids answer the same


def check_source(gw: Gateway, principal: str, source: str) -> None:
    """Allowed by policy, known, and available; otherwise access_denied (never reveals why)."""
    if (source not in gw.policy[principal]["sources"] or source not in sources.SOURCES
            or sources.status(gw.settings, source) != "available"):
        raise ToolError("access_denied", "source not allowed")


def _visible(gw: Gateway, principal: str, run_id: str, ctx: dict) -> RunInfo:
    policy = gw.policy[principal]
    info = gw.runs.get(run_id) if RUN_ID.fullmatch(run_id) else None
    if (info is None or info.mode != "analytics" or policy["run_scope"] == "none"
            or info.source not in policy["sources"]
            or (policy["run_scope"] == "own" and (info.origin is None or info.origin.principal != principal))):
        raise ToolError("access_denied", _NOT_VISIBLE)
    ctx["run_id"], ctx["source"] = info.run_id, info.source
    return info


def _summary(info: RunInfo) -> dict:
    return {"run_id": info.run_id, "status": info.status, "source": info.source, "question": info.question,
            "outcome": info.analytics_outcome, "review_verdict": info.review_verdict,
            "created_at": info.created_at.isoformat(),
            "finished_at": info.finished_at.isoformat() if info.finished_at else None,
            "channel": info.origin.channel if info.origin else None}


def _artifact(gw: Gateway, info: RunInfo, name: str) -> dict | None:
    """Only through the run's own artifact map (server-written), never a client-supplied path."""
    relative = info.artifacts.get(name)
    if relative is None:
        return None
    try:
        return json.loads((gw.settings.workspace_dir / info.run_id / relative).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _gated(gw: Gateway, info: RunInfo) -> dict:
    """Numbers only for completed + APPROVED + answered. Rejected never; refused/clarification: message only."""
    if info.status in ("waiting", "running"):
        raise ToolError("not_ready", "the analysis is still running")
    if info.status == "rejected" or info.review_verdict == "REJECTED":
        raise ToolError("result_rejected", "the review rejected this answer; no result is returned")
    if info.status != "completed":
        raise ToolError("unavailable", "the analysis did not finish")
    answer = _artifact(gw, info, "analytics_answer.json")
    if answer is None:
        raise ToolError("unavailable", "the analysis produced no answer")
    outcome = answer.get("outcome")
    base = {"run_id": info.run_id, "source": info.source, "outcome": outcome, "review_verdict": info.review_verdict,
            "message": answer.get("message"), "clarification": answer.get("clarification")}
    if outcome != "answered":
        return base  # refused / clarification / no_data: never figures
    if info.review_verdict != "APPROVED":
        raise ToolError("result_rejected", "the answer was not approved by the review")
    return {**base, "kpis": answer.get("kpis"), "table": answer.get("table"), "chart": answer.get("chart"),
            "narrative": answer.get("narrative"), "limitations": answer.get("limitations"),
            "truncated": bool(answer.get("truncated"))}


# ---------- tools (names = registry names) ----------

def discover_sources(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    allowed = gw.policy[principal]["sources"]
    return {"sources": [s for s in sources.public(gw.settings) if s["id"] in allowed]}


def list_metrics(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    return {"sources": [s for s in ("pg_commerce", "uc_commerce") if s in gw.policy[principal]["sources"]],
            "metrics": semantic.METRICS, "dimensions": semantic.DIMENSIONS, "filters": semantic.FILTERS,
            "allowed": semantic.allowed(), "coverage": list(semantic.COVERAGE), "ranking": semantic.RANKING}


def describe_resource(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    from datalab.api.analytics import source_catalog  # lazy: api imports would cycle at module load

    found = source_catalog(gw.settings, args["source"])
    if not found.get("available"):
        raise ToolError("unavailable", "the source catalog is unavailable")
    for resource in found.get("resources") or []:
        if resource.get("name") == args["resource"]:
            return {"source": args["source"], "resource": {"name": resource["name"],
                                                           "columns": resource.get("columns", [])}}
    raise ToolError("not_found", "unknown resource")


def run_analysis(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    if gw.policy[principal]["run_scope"] == "none":
        raise ToolError("access_denied", "runs not allowed")
    question = args["question"].strip()
    if not question:
        raise ToolError("invalid_arguments", "question: minLength constraint failed")
    origin = {"channel": ctx.get("channel", "mcp"), "principal": principal, "client": ctx["client"], "tool": "run_analysis",
              "call_id": ctx["call_id"], "correlation_id": ctx["correlation_id"]}
    info = gw.admit_run(principal, lambda: gw.runs.start("analytics", question=question, source=args["source"],
                                                         origin=origin))
    ctx["run_id"] = info.run_id
    wait = min(args.get("wait_seconds", 10), gw.policy[principal]["limits"]["max_wait_s"])
    deadline = time.monotonic() + wait
    while info.status in ("waiting", "running") and time.monotonic() < deadline:
        time.sleep(0.1)
        info = gw.runs.get(info.run_id) or info
    out = _summary(info)
    if info.status not in ("waiting", "running"):
        try:
            out["answer"] = _gated(gw, info)
        except ToolError as exc:  # the run itself is reported; the gate decides whether numbers are shown
            out["answer"], out["answer_error"] = None, {"code": exc.code, "message": exc.message}
    return out


def get_analysis_status(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    return _summary(_visible(gw, principal, args["run_id"], ctx))


def get_analysis_result(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    return _gated(gw, _visible(gw, principal, args["run_id"], ctx))


def get_analysis_review(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    info = _visible(gw, principal, args["run_id"], ctx)
    if info.status in ("waiting", "running"):
        raise ToolError("not_ready", "the analysis is still running")
    review = _artifact(gw, info, "analytics_review.json")
    if review is None:
        return {"run_id": info.run_id, "verdict": None, "checks": [], "note": "no query ran, so nothing was reviewed"}
    checks = [{"id": c.get("id"), "passed": bool(c.get("passed"))} for c in review.get("checks") or []]
    return {"run_id": info.run_id, "verdict": review.get("verdict"), "checks": checks}


def list_analyses(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    policy, limit, out = gw.policy[principal], args.get("limit", 20), []
    if policy["run_scope"] == "none":
        raise ToolError("access_denied", "runs not allowed")
    for info in gw.runs.list_runs(200):  # ponytail: scans the newest 200 runs; index by principal if this grows
        if info.mode == "analytics" and info.source in policy["sources"] and (
                policy["run_scope"] == "all" or (info.origin and info.origin.principal == principal)):
            out.append(_summary(info))
            if len(out) == limit:
                break
    return {"analyses": out}


def export_analysis(gw: Gateway, principal: str, args: dict, ctx: dict) -> dict:
    result = _gated(gw, _visible(gw, principal, args["run_id"], ctx))
    table = result.get("table") or {}
    columns, rows = list(table.get("columns") or []), list(table.get("rows") or [])
    max_rows = gw.policy[principal]["limits"]["max_rows"]
    truncated = len(rows) > max_rows or bool(result.get("truncated"))
    rows = rows[:max_rows]
    if result["outcome"] != "answered":
        raise ToolError("not_found", "this analysis has no table to export")
    if args["format"] == "json":
        return {"run_id": args["run_id"], "format": "json", "columns": columns, "rows": rows, "truncated": truncated}
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        # CSV-injection guard: a cell starting with a formula character is prefixed so spreadsheets show it as text
        writer.writerow({k: f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t\r" else v for k, v in row.items()})
    return {"run_id": args["run_id"], "format": "csv", "content": buf.getvalue(), "row_count": len(rows),
            "truncated": truncated}
