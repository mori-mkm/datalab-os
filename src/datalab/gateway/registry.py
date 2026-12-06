"""Tool registry (contract C2): the single source of truth for MCP discovery AND gateway execution.

No SQL, shell, Python, file, credential, admin, policy, write or storage tool exists here; adding one is a
contract change.
"""

from __future__ import annotations

VERSION = "1"

_RUN_ID = {"type": "string", "pattern": r"^run_\d{8}_\d{6}_[0-9a-f]{4}$", "description": "Run id from run_analysis"}
# A pattern, not an enum: an unknown or not-allowed source is an access decision (access_denied), not a schema error.
_SOURCE = {"type": "string", "pattern": r"^[a-z][a-z0-9_]{0,31}$", "description": "Source id from discover_sources"}


def _schema(properties: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _tool(name, title, description, schema, operation, risk, timeout_s=15, sources=("pg_commerce", "uc_commerce")):
    return {"name": name, "title": title, "description": description, "input_schema": schema, "status": "active",
            "operation": operation, "sources": list(sources), "risk": risk, "permission": f"tool:{name}",
            "timeout_s": timeout_s, "limits": {}, "version": VERSION}


_ALL = ("pg_fixture", "pg_commerce", "uc_commerce")

TOOLS: dict[str, dict] = {t["name"]: t for t in [
    _tool("discover_sources", "Discover sources", "Analytics sources this principal may query, with their status.",
          _schema({}), "read_metadata", "low", sources=_ALL),
    _tool("list_metrics", "List metrics", "Governed semantic layer: metrics, dimensions, filters, coverage.",
          _schema({}), "read_metadata", "low"),
    _tool("describe_resource", "Describe resource", "Columns of one governed resource (view/table) of a source.",
          _schema({"source": _SOURCE, "resource": {"type": "string",  # schema-qualified names, as the catalogs publish them
                                                "pattern": r"^[a-z][a-z0-9_]{0,63}(\.[a-z][a-z0-9_]{0,63}){0,2}$"}},
                  ("source", "resource")), "read_metadata", "low", sources=_ALL),
    _tool("run_analysis", "Run analysis",
          "Ask a business question (pt-BR) against a source. Runs the governed analytics graph, review included; "
          "waits up to wait_seconds for a terminal status.",
          _schema({"question": {"type": "string", "minLength": 1, "maxLength": 500}, "source": _SOURCE,
                   "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20, "default": 10}},
                  ("question", "source")), "execute_analysis", "medium", timeout_s=30, sources=_ALL),
    _tool("get_analysis_status", "Analysis status", "Status, outcome and review verdict of one of your runs.",
          _schema({"run_id": _RUN_ID}, ("run_id",)), "read_result", "low", sources=_ALL),
    _tool("get_analysis_result", "Analysis result",
          "The reviewed answer (KPIs, table, chart). Only an APPROVED answered run returns numbers.",
          _schema({"run_id": _RUN_ID}, ("run_id",)), "read_result", "medium", sources=_ALL),
    _tool("get_analysis_review", "Analysis review", "The review verdict and its checks (pass/fail) for a run.",
          _schema({"run_id": _RUN_ID}, ("run_id",)), "read_result", "low", sources=_ALL),
    _tool("list_analyses", "List analyses", "Your most recent analytics runs, newest first.",
          _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}}), "read_result", "low",
          sources=_ALL),
    _tool("export_analysis", "Export analysis", "The approved result table as CSV text or JSON rows (capped).",
          _schema({"run_id": _RUN_ID, "format": {"type": "string", "enum": ["csv", "json"]}}, ("run_id", "format")),
          "export", "high", sources=_ALL),
]}
