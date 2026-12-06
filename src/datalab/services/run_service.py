"""Creates and executes runs. Used by the API (background thread) and the CLI (synchronous)."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from datalab.config import Settings
from datalab.graphs import organization, sql_analytics
from datalab.schemas.event import EventType, ExecutionEvent
from datalab.schemas.problem import DEMO_PROBLEM, ProblemConfig
from datalab.schemas.run import RunInfo, RunMode, RunOrigin
from datalab.services.context import RunContext
from datalab.services.event_bus import EventBus
from datalab.services.run_store import RunStore
from datalab.state import DataLabState, new_analytics_state, new_state


class RunService:
    def __init__(self, settings: Settings, bus: EventBus | None = None) -> None:
        self.settings = settings
        self.store = RunStore(settings.workspace_dir)
        self.bus = bus if bus is not None else EventBus()
        self.bus.bind_store(self.store)
        self._runs: dict[str, RunInfo] = {}

    # Memory wins whenever this process knows the run; disk is only consulted on a miss (nothing is hydrated).

    def in_memory(self, run_id: str) -> bool:
        return run_id in self._runs

    def get(self, run_id: str) -> RunInfo | None:
        info = self._runs.get(run_id)
        return info if info is not None else self.store.load_info(run_id)

    def events(self, run_id: str) -> list[ExecutionEvent] | None:
        if run_id in self._runs:
            return self.bus.history(run_id)
        loaded = self.store.load_run(run_id)
        return None if loaded is None else loaded[1]

    def active(self) -> list[RunInfo]:
        """Runs this process is executing (waiting/running); used for per-principal concurrency limits."""
        return [i for i in list(self._runs.values()) if i.status in ("waiting", "running")]

    def list_runs(self, limit: int = 50) -> list[RunInfo]:
        """Newest first (run ids sort by creation time): memory runs union disk runs."""
        runs: list[RunInfo] = []
        for run_id in sorted(set(self._runs) | set(self.store.run_ids()), reverse=True):
            info = self.get(run_id)
            if info is not None:  # unreadable run.json is skipped
                runs.append(info)
                if len(runs) == limit:
                    break
        return runs

    def create(
        self, mode: RunMode, problem: ProblemConfig | None = None, question: str | None = None,
        source: str = "pg_fixture", origin: RunOrigin | dict | None = None,
    ) -> tuple[RunInfo, DataLabState]:
        problem = DEMO_PROBLEM if mode == "demo" else problem
        if mode == "analytics" and not question:
            raise ValueError("an analytics run needs a question")
        if problem is None and mode != "analytics":
            raise ValueError("a real run needs a problem definition")
        run_id = f"run_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:4]}"
        (self.settings.workspace_dir / run_id).mkdir(parents=True, exist_ok=True)
        if mode == "analytics":
            info = RunInfo(
                run_id=run_id, mode=mode, project_name="analytics", created_at=datetime.now(timezone.utc),
                question=question, source=source, origin=origin,
            )
            self._runs[run_id] = info
            self.store.save_info(info)
            return info, new_analytics_state(run_id, question, source)
        dataset = "" if mode == "demo" else str(problem.resolved_dataset(self.settings.root))
        info = RunInfo(
            run_id=run_id,
            mode=mode,
            project_name=problem.project_name,
            created_at=datetime.now(timezone.utc),
            dataset=Path(dataset).name if dataset else None,
            origin=origin,
        )
        self._runs[run_id] = info
        self.store.save_info(info)
        return info, new_state(run_id, problem, dataset, mode)

    def start(self, mode: RunMode, problem: ProblemConfig | None = None, question: str | None = None,
              source: str = "pg_fixture", origin: RunOrigin | dict | None = None) -> RunInfo:
        """Create a run and execute it in a background thread (API)."""
        info, state = self.create(mode, problem, question, source, origin)
        threading.Thread(target=self.execute, args=(info.run_id, state), daemon=True, name=info.run_id).start()
        return info

    def run_sync(self, mode: RunMode, problem: ProblemConfig | None = None, question: str | None = None,
                 source: str = "pg_fixture") -> RunInfo:
        """Create a run and execute it in the calling thread (CLI / tests)."""
        info, state = self.create(mode, problem, question, source)
        self.execute(info.run_id, state)
        return info

    def execute(self, run_id: str, state: DataLabState) -> None:
        info = self._runs[run_id]
        ctx = RunContext(
            run_id=run_id,
            run_dir=self.settings.workspace_dir / run_id,
            mode=info.mode,
            bus=self.bus,
            settings=self.settings,
        )
        info.status = "running"
        self.store.save_info(info)
        ctx.emit(EventType.run_started, f"Run started ({info.mode} workflow)", status="running", mode=info.mode)
        try:
            graph = (sql_analytics if info.mode == "analytics" else organization).get_graph()
            final = graph.invoke(state, config={"configurable": {"ctx": ctx}})
        except Exception as exc:
            info.status, info.error = "error", f"{type(exc).__name__}: {exc}"
            info.finished_at = datetime.now(timezone.utc)
            ctx.emit(EventType.run_failed, info.error, status="error")
            self.store.save_info(info)  # after the terminal event
            return
        info.status = final["status"]
        info.current_phase = final["current_phase"]
        info.artifacts = final["artifacts"]
        info.review_verdict = final.get("review", {}).get("verdict")
        if info.mode == "analytics":
            info.analytics_outcome = final.get("analytics_answer", {}).get("outcome")
        info.finished_at = datetime.now(timezone.utc)
        if info.status == "rejected":
            ctx.emit(EventType.run_rejected, "Run rejected by the review", status="rejected")
        else:
            ctx.emit(EventType.run_completed, "Run completed", status="completed")
        self.store.save_info(info)  # after the terminal event
