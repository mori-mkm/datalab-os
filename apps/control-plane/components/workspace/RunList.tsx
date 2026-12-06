"use client";

import { useState } from "react";
import { MODE_LABEL, runOutcome } from "@/lib/analytics";
import type { RunInfo, RunMode } from "@/lib/types";

interface Props {
  title: string;
  description: string;
  runs: RunInfo[] | null;
  /** Analyses = analytics only, no filter; History = all runs with filter chips. */
  analyticsOnly?: boolean;
  /** Replay only: opens the stored run (never creates one). `ops` forces Agent Execution. */
  onOpen: (runId: string, ops?: boolean) => void;
}

type Filter = "all" | RunMode;
const FILTERS: { id: Filter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "analytics", label: "Analytics" },
  { id: "real", label: "Data Science" },
  { id: "demo", label: "Demo" },
];

const titleOf = (run: RunInfo) =>
  run.mode === "analytics" ? run.question ?? "Analytics question" : [run.project_name, run.dataset].filter(Boolean).join(" · ");

export function RunList({ title, description, runs, analyticsOnly, onOpen }: Props) {
  const [filter, setFilter] = useState<Filter>(analyticsOnly ? "analytics" : "all");
  const shown = (runs ?? []).filter((r) => filter === "all" || r.mode === filter);
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 className="page-title">{title}</h1>
          <p className="muted">{description}</p>
        </div>
      </header>
      {!analyticsOnly && (
        <div className="filters" role="group" aria-label="Filter runs">
          {FILTERS.map((f) => (
            <button key={f.id} className={`filter ${filter === f.id ? "filter--active" : ""}`} aria-pressed={filter === f.id} onClick={() => setFilter(f.id)}>
              {f.label}
            </button>
          ))}
        </div>
      )}
      {runs === null ? (
        <div className="card muted">Run history is unavailable (the API did not answer).</div>
      ) : shown.length === 0 ? (
        <div className="card muted">{analyticsOnly ? "No analyses yet. Ask a question in Ask Data." : "No runs match this filter."}</div>
      ) : (
        <ul className="runlist" aria-label={title}>
          {shown.map((run) => {
            const outcome = runOutcome(run);
            return (
              <li key={run.run_id} className="runlist__row">
                <span className="runlist__type">{MODE_LABEL[run.mode] ?? run.mode}</span>
                <span className="runlist__title" title={run.run_id}>
                  <span>{titleOf(run)}</span>
                  {run.source && <> <code className="muted" aria-label={`Source ${run.source}`}>{run.source}</code></>}
                </span>
                <span className="runlist__date muted">{run.created_at ? new Date(run.created_at).toLocaleString() : "—"}</span>
                <span className={`pill pill--${outcome.tone}`}>{outcome.label}</span>
                <span className="runlist__actions">
                  <button onClick={() => onOpen(run.run_id)}>Open</button>
                  {run.mode === "analytics" && (
                    <button className="link" onClick={() => onOpen(run.run_id, true)}>Agent execution</button>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
