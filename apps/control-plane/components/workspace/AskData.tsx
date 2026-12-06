"use client";

import { useState } from "react";
import { StatusBadge } from "@/components/StatusBadge";
import { sourceStatus, type CatalogState, type View } from "@/components/shell/Sidebar";
import { askableSource, catalogSource, FIXTURE_SOURCE, runOutcome, sourceLabel } from "@/lib/analytics";
import { formatDuration, type RunView } from "@/lib/events";
import type { GraphMeta, RunInfo } from "@/lib/types";
import { AnswerView } from "./AnswerView";
import { SourcePicker, type SourcesState } from "./SourcePicker";

interface Props {
  view: RunView;
  run: RunInfo | null;
  meta: GraphMeta | null;
  catalog: CatalogState;
  runs: RunInfo[] | null;
  now: number;
  sources: SourcesState;
  /** The selected source (default pg_commerce); the landing never asks any other one. */
  source: string;
  onSource: (id: string) => void;
  busy: boolean;
  /** No source = backend default (pg_fixture), used when re-asking a v0.4 run. */
  onAsk: (question: string, source?: string) => void;
  onOpen: (runId: string) => void;
  onNavigate: (view: View) => void;
  /** Leaves the open analysis and returns to the landing (no run is deleted or re-run). */
  onNew: () => void;
}

const OPERATION_LABEL: Record<string, string> = {
  total: "Totals",
  by_dimension: "Breakdowns and rankings",
  timeseries: "Monthly series",
  compare: "Period comparisons",
  share: "Revenue share",
};

function Landing({ catalog, sources, source, onSource, runs, busy, onAsk, onOpen, onNavigate }: Omit<Props, "view" | "run" | "meta" | "now" | "onNew">) {
  const [question, setQuestion] = useState("");
  // A catalog still in flight for the previously selected source is never shown under the new one.
  const ready = catalog && catalog !== "error" && catalogSource(catalog) === source ? catalog : null;
  const status = sourceStatus(catalog);
  const askable = askableSource(sources, source);
  const entry = Array.isArray(sources) ? sources.find((s) => s.id === source) : undefined;
  const recent = (runs ?? []).filter((r) => r.mode === "analytics").slice(0, 3);
  const submit = (q: string) => {
    if (q && askable) onAsk(q, askable);
  };
  const ask = () => submit(question.trim());
  const blocked = busy || !askable;
  return (
    <div className="landing">
      <div className="landing__main">
        <h1 className="hero">What would you like to analyze?</h1>
        <p className="lede">
          Ask business questions about your authorized sales data. Agents build safe, read-only SQL and an independent
          reviewer checks every answer.
        </p>
        <form
          className="ask"
          onSubmit={(e) => {
            e.preventDefault();
            ask();
          }}
        >
          <input
            aria-label="Question"
            value={question}
            maxLength={500}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="e.g. What was the revenue in a given month?"
          />
          <button type="submit" className="primary" disabled={blocked || !question.trim()}>Analyze</button>
        </form>
        {Array.isArray(sources) && !askable && (
          <div className="card state state--bad" role="status">
            <h2 className="state__title">{entry?.status === "reserved" ? "Source reserved for v0.6" : entry ? "Source not configured" : "Unknown source"}</h2>
            <p>{sourceLabel(sources, source)} cannot be queried on this server. Nothing is asked, and no other source is used instead.</p>
          </div>
        )}
        {ready?.suggested ? (
          Object.entries(ready.suggested).filter(([, qs]) => qs.length > 0).map(([op, qs]) => (
            <div key={op}>
              <div className="eyebrow">{OPERATION_LABEL[op] ?? op}</div>
              <div className="suggestions">
                {qs.map((q) => (
                  <button key={q} className="suggestion" disabled={blocked} onClick={() => submit(q)}>{q}</button>
                ))}
              </div>
            </div>
          ))
        ) : ready?.examples && ready.examples.length > 0 ? (
          <>
            <div className="eyebrow">Suggested questions</div>
            <div className="suggestions">
              {ready.examples.map((q) => (
                <button key={q} className="suggestion" disabled={blocked} onClick={() => submit(q)}>
                  {q}
                </button>
              ))}
            </div>
          </>
        ) : null}
        <p className="muted small">
          {ready?.semantic
            ? "Currently supports: totals, breakdowns and rankings, monthly series, comparisons between equal-length periods, and revenue share."
            : "Currently supports: monthly revenue, revenue by product for a month, and comparison between two months."}
        </p>
      </div>
      <aside className="landing__side">
        <section className="card">
          <h3 className="card__title">Data source</h3>
          <SourcePicker sources={sources} source={source} onSource={onSource} />
          <div className="row"><span className={`dot dot--${status.tone}`} aria-hidden /> {sourceLabel(sources, source)} · {status.label}</div>
          {ready?.error && <div className="muted small">Code: {ready.error}</div>}
          <button className="link" onClick={() => onNavigate("explorer")}>Open Data Explorer</button>
        </section>
        {ready?.metric && (
          <section className="card">
            <h3 className="card__title">Available metric</h3>
            <div><strong>{ready.metric.label}</strong> · {ready.metric.currency}</div>
            <div className="muted small mono">{ready.metric.definition}</div>
          </section>
        )}
        {ready?.semantic && (
          <section className="card">
            <h3 className="card__title">Available metrics</h3>
            <ul className="plain">
              {Object.entries(ready.semantic.metrics).map(([id, m]) => <li key={id}><strong>{m.label}</strong> <span className="muted small">{m.unit}</span></li>)}
            </ul>
            <button className="link" onClick={() => onNavigate("explorer")}>Definitions in Data Explorer</button>
          </section>
        )}
        {ready && (
          <section className="card">
            <h3 className="card__title">Access scope</h3>
            <dl className="kv">
              <dt>Profile</dt><dd>{ready.profile.id}</dd>
              <dt>Scope</dt><dd className="mono">{ready.profile.scope}</dd>
              <dt>Excluded</dt><dd className="mono">{ready.profile.excluded.join(", ") || "—"}</dd>
            </dl>
            <button className="link" onClick={() => onNavigate("governance")}>See Governance</button>
          </section>
        )}
        <section className="card">
          <h3 className="card__title">Recent analyses</h3>
          {recent.length === 0 ? (
            <p className="muted small">{runs === null ? "History unavailable." : "No analyses yet."}</p>
          ) : (
            <ul className="plain recent">
              {recent.map((r) => (
                <li key={r.run_id}>
                  <button className="link" onClick={() => onOpen(r.run_id)}>{r.question ?? r.run_id}</button>
                  <span className="muted small">{runOutcome(r).label}</span>
                </li>
              ))}
            </ul>
          )}
          <button className="link" onClick={() => onNavigate("history")}>View history</button>
        </section>
      </aside>
    </div>
  );
}

function Running({ view, run, meta, catalog, sources, now, onNavigate }: Pick<Props, "view" | "run" | "meta" | "catalog" | "sources" | "now" | "onNavigate">) {
  // The analytics graph's executable nodes, in the order the backend serves them; statuses come from the reducer.
  const steps = (meta?.nodes ?? []).filter((n) => n.type !== "department");
  const runSource = run?.source ?? FIXTURE_SOURCE;
  // The role is shown only from this run's own source catalog.
  const role = catalog && catalog !== "error" && catalogSource(catalog) === runSource ? catalog.profile.role : null;
  return (
    <div className="answer-view">
      <header className="page-head">
        <div>
          <h1 className="page-title">{run?.question ?? "Analysis"}</h1>
          <div className="page-meta">
            <StatusBadge status={view.status} />
            {view.startedAt && <span>{formatDuration(view.startedAt, view.endedAt ?? now)}</span>}
          </div>
        </div>
        <div className="page-actions">
          <button onClick={() => onNavigate("ops")}>View agent execution</button>
        </div>
      </header>
      <section className="card">
        <p className="muted">
          Querying {run?.source ? sourceLabel(sources, run.source) : "PostgreSQL Demo"}
          {role && <> as <code>{role}</code></>}
        </p>
        <ol className="steps">
          {steps.map((n) => {
            const node = view.nodes[n.id];
            return (
              <li key={n.id} className={`step step--${node?.status ?? "waiting"}`}>
                <span className="step__dot" aria-hidden />
                <span className="step__label">{n.label}</span>
                <span className="step__task muted">{node?.task ?? n.role}</span>
                <StatusBadge status={node?.status ?? "waiting"} />
              </li>
            );
          })}
        </ol>
      </section>
    </div>
  );
}

export function AskData(props: Props) {
  const { view, run, catalog, busy, onAsk, onNavigate } = props;
  const analytics = (run?.mode ?? view.mode) === "analytics" && view.runId;
  if (!analytics) return <Landing {...props} />;
  return (
    <>
      <button className="back" onClick={props.onNew}>← New analysis</button>
      {view.status === "running" ? (
        <Running {...props} />
      ) : (
        <AnswerView
          key={view.runId}
          view={view}
          run={run}
          catalog={catalog && catalog !== "error" ? catalog : null}
          sources={props.sources}
          busy={busy}
          onAsk={onAsk}
          onNavigate={onNavigate}
        />
      )}
    </>
  );
}
