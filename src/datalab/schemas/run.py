"""Run-level types shared by the state, the events and the API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

# One vocabulary for both a node's status and a run's status.
Status = Literal["waiting", "running", "completed", "rejected", "error"]
RunMode = Literal["demo", "real", "analytics"]


class RunInfo(BaseModel):
    run_id: str
    mode: RunMode
    project_name: str
    status: Status = "waiting"
    current_phase: str | None = None
    review_verdict: str | None = None
    artifacts: dict[str, str] = {}
    error: str | None = None
    created_at: datetime
    finished_at: datetime | None = None
    dataset: str | None = None  # file name of the dataset (real runs only)
    question: str | None = None  # analytics runs only
    analytics_outcome: str | None = None  # analytics_answer.outcome of a finished analytics run
    source: str | None = None  # analytics source id (null on runs created before v0.5)
