"""Analytics mode: a separate compiled graph (the DS organization graph is untouched).

    START -> [sql_analyst: intent -> executor -> analyst] -> sql_review -> END

Each node branches on `state["source"]`: `pg_fixture` runs the v0.4 rules-v1 path unchanged (fixed templates);
`pg_commerce` runs the semantic path (intent v2 -> builder SQL -> answer v2 -> verification SQL + review), with
an optional Ollama parser fallback. `uc_commerce` runs the same semantic path, but each table is authorized by
Unity Catalog (as the runtime principal) and the SQL runs on DuckDB over the Delta snapshot; no fallback.
All SQL runs as the source's restricted runtime role.
Topology is read back from the compiled graph exactly like `organization.py`.
"""

from __future__ import annotations

from functools import cache
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from datalab.analytics_db import executor, intent as intent_v2, semantic_answer, semantic_review
from datalab.analytics_db import sources, uc_engine
from datalab.analytics_db.analysis import build_answer, month_bounds, parse_question, plan, review
from datalab.graphs.spec import AgentSpec, DepartmentSpec, Unit
from datalab.graphs.steps import build_department, make_step
from datalab.graphs.topology import Topology, build_topology
from datalab.llm import OllamaClient
from datalab.schemas.event import EventType
from datalab.services.context import RunContext
from datalab.state import DataLabState


def _saved(ctx: RunContext, name: str, obj: Any) -> dict[str, str]:
    saved = ctx.save_json(name, obj)
    return {saved: saved}


def _commerce(state: DataLabState) -> bool:
    return state.get("source", sources.DEFAULT) in intent_v2.SOURCES


def _runner(ctx: RunContext, source: str, intent: dict, kind: str) -> Callable[[list[dict]], dict]:
    """The source's executor: PostgreSQL as the commerce role (DSN resolved now, fails closed), or the isolated UC
    runtime (DuckDB unity_catalog, UC-vended credentials), one C6 `agent_status` event per decision. Never another
    source."""
    if source == "uc_commerce":
        def decided(uc: dict) -> None:
            ctx.emit(EventType.agent_status, f"Unity Catalog {uc['decision']}: {uc['resource']}", status="running",
                     uc=uc)
        return lambda queries: uc_engine.run_all(ctx.settings, uc_engine.UC_PROFILE, queries, on_decision=decided,
                                                 intent=intent, kind=kind)
    dsn = sources.dsn(ctx.settings, source)
    return lambda queries: executor._run_all(dsn, executor.COMMERCE_PROFILE, queries)


def _commerce_intent(ctx: RunContext, state: DataLabState) -> dict:
    llm = None
    if ctx.settings.analytics_llm_parser == "auto":
        llm = OllamaClient(ctx.settings.ollama_url, ctx.settings.analytics_parser_model, timeout=60.0)
    ctx.status(f"Parsing the question (rules-v2, LLM fallback {ctx.settings.analytics_llm_parser})")
    intent = intent_v2.parse(state["question"], llm=llm, source=state["source"])
    return {"analytics_intent": intent, "artifacts": _saved(ctx, "analytics_intent.json", intent),
            "_tools": ["parse"] + (["ollama"] if intent["llm"] in ("used", "rejected") else [])}


def _commerce_executor(ctx: RunContext, state: DataLabState) -> dict:
    intent = state["analytics_intent"]
    if intent["outcome"] != "supported":
        ctx.status(f"No query: the question is {intent['outcome']}")
        return {}
    source = state["source"]
    run = _runner(ctx, source, intent, "answer")
    queries = uc_engine.queries_for(intent, "answer")
    ctx.status(f"Running {len(queries)} builder queries as {sources.SOURCES[source]['profile']['role']}")
    query = {"source": source, **run(queries)}
    return {"analytics_query": query, "artifacts": _saved(ctx, "analytics_query.json", query),
            "_tools": ["query_builder", "executor"]}


def _commerce_review(ctx: RunContext, state: DataLabState) -> dict:
    intent = state["analytics_intent"]
    ctx.emit(EventType.review_started, "Reviewing the answer with independent verification SQL", status="running")
    source = state["source"]
    checked = {"source": source, **_runner(ctx, source, intent, "verify")(uc_engine.queries_for(intent, "verify"))}
    saved = _saved(ctx, "analytics_verification.json", checked)
    result = semantic_review.review(intent, state["analytics_query"], state["analytics_answer"], checked)
    update = _verdict(ctx, result, ["verification", "review"])
    return {**update, "artifacts": {**saved, **update["artifacts"]}}


def run_intent(ctx: RunContext, state: DataLabState) -> dict:
    if _commerce(state):
        return _commerce_intent(ctx, state)
    ctx.status("Parsing the question (rules-v1, no LLM)")
    intent = parse_question(state["question"])
    return {"analytics_intent": intent, "artifacts": _saved(ctx, "analytics_intent.json", intent),
            "_tools": ["parse_question"]}


def run_executor(ctx: RunContext, state: DataLabState) -> dict:
    if _commerce(state):
        return _commerce_executor(ctx, state)
    intent = state["analytics_intent"]
    if intent["outcome"] != "supported":
        ctx.status(f"No query: the question is {intent['outcome']}")
        return {}
    if ctx.settings.analytics_dsn is None:
        raise executor.AnalyticsDbError("not_configured", "analytics database is not configured")
    dsn = ctx.settings.analytics_dsn.get_secret_value()
    records, users = [], set()
    for purpose, month, template_id in plan(intent):
        start, end = month_bounds(month)
        ctx.status(f"Running template {template_id} ({purpose}) for {month}")
        record = executor.run_template(dsn, template_id, {"start": start, "end": end})
        users.add(record.pop("current_user"))
        records.append({"purpose": purpose, "month": month, **record})
    # One role per run; a mix would be reported as-is and fail the review's identity check.
    query = {"profile": executor.PROFILE, "current_user": ",".join(sorted(users)), "queries": records}
    return {"analytics_query": query, "artifacts": _saved(ctx, "analytics_query.json", query),
            "_tools": ["run_template"]}


def run_analyst(ctx: RunContext, state: DataLabState) -> dict:
    ctx.status("Computing figures and claims from the query rows")
    build = semantic_answer.build_answer if _commerce(state) else build_answer
    answer = build(state["analytics_intent"], state.get("analytics_query") or None)
    return {"analytics_answer": answer, "artifacts": _saved(ctx, "analytics_answer.json", answer)}


def run_review(ctx: RunContext, state: DataLabState) -> dict:
    query = state.get("analytics_query")
    if not query:
        ctx.status("Nothing to review: no query ran for this question")
        return {"status": "completed"}
    if _commerce(state):
        return _commerce_review(ctx, state)
    ctx.emit(EventType.review_started, "Reviewing the answer against the executed queries", status="running")
    return _verdict(ctx, review(state["analytics_intent"], query, state["analytics_answer"]), ["review"])


def _verdict(ctx: RunContext, result: dict, tools: list[str]) -> dict:
    failed = [c["id"] for c in result["checks"] if not c["passed"]]
    rejected = result["verdict"] == "REJECTED"
    ctx.emit(
        EventType.review_completed,
        f"Review {result['verdict']}" + (f": failed {failed}" if failed else ""),
        status="rejected" if rejected else "running",
        verdict=result["verdict"],
    )
    status = "rejected" if rejected else "completed"
    return {"review": result, "status": status, "artifacts": _saved(ctx, "analytics_review.json", result),
            "_node_status": status, "_tools": tools}


SQL_ANALYST = DepartmentSpec(
    "sql_analyst",
    "SQL Analyst",
    "Answers revenue questions with fixed, read-only SQL templates",
    (
        AgentSpec("intent", "Intent Parser", "Turns the question into a supported intent", run_intent),
        AgentSpec("executor", "Query Executor", "Runs fixed templates as the restricted role", run_executor),
        AgentSpec("analyst", "Answer Analyst", "Computes figures and claims from the rows", run_analyst),
    ),
)
SQL_REVIEW = AgentSpec("sql_review", "SQL Review", "Checks the answer against the executed queries", run_review,
                       type="review")

UNITS: tuple[Unit, ...] = (SQL_ANALYST, SQL_REVIEW)


@cache
def get_graph():
    builder = StateGraph(DataLabState)
    for unit in UNITS:
        if isinstance(unit, DepartmentSpec):
            builder.add_node(unit.id, build_department(unit, topology))
        else:
            builder.add_node(unit.id, make_step(unit, unit.id, topology))
    builder.add_edge(START, UNITS[0].id)
    for a, b in zip(UNITS, UNITS[1:]):
        builder.add_edge(a.id, b.id)
    builder.add_edge(UNITS[-1].id, END)
    return builder.compile()


@cache
def topology() -> Topology:
    return build_topology(get_graph(), UNITS)


def graph_metadata() -> dict[str, Any]:
    return topology().metadata()
