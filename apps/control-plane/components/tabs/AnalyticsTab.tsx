"use client";

import { useEffect, useState } from "react";
import { VerdictBanner } from "@/components/VerdictBanner";
import { getCatalog } from "@/lib/api";
import { artifactNames, type RunView } from "@/lib/events";
import type { AnalyticsAnswer, AnalyticsCatalog, AnalyticsIntent, AnalyticsQuery, AnalyticsReview, RunInfo } from "@/lib/types";
import { useArtifactText } from "@/lib/useArtifact";

interface Props {
  view: RunView;
  run: RunInfo | null;
  busy: boolean;
  onAsk: (question: string) => void;
}

const REFUSALS = new Set(["clarification_needed", "unsupported", "forbidden"]);

function tryParseJSON<T>(text: string | null): T | null {
  if (!text) return null;
  try {
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

function useArtifactJSON<T>(view: RunView, name: string): T | null {
  const present = artifactNames(view).includes(name);
  return tryParseJSON<T>(useArtifactText(present ? view.runId : null, name).text);
}

const cell = (value: unknown) => (value === null || value === undefined ? "—" : String(value));

function Table({ columns, rows }: { columns: string[]; rows: Record<string, unknown>[] }) {
  return (
    <table>
      <thead>
        <tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i}>{columns.map((c) => <td key={c}>{cell(row[c])}</td>)}</tr>
        ))}
      </tbody>
    </table>
  );
}

// Horizontal bars, values as sent by the backend; negative values draw as empty bars (the label shows the value).
function BarChart({ chart }: { chart: NonNullable<AnalyticsAnswer["chart"]> }) {
  const values = chart.points.map((p) => Number(p.value));
  const max = Math.max(...values.map((v) => (Number.isFinite(v) ? Math.abs(v) : 0)), 0) || 1;
  const row = 26;
  return (
    <figure style={{ margin: "0 0 16px" }}>
      <svg role="img" aria-label={`${chart.y_label} by ${chart.x_label}`} width="100%" height={chart.points.length * row + 4} viewBox={`0 0 600 ${chart.points.length * row + 4}`}>
        {chart.points.map((p, i) => {
          const v = values[i];
          const width = Number.isFinite(v) && v > 0 ? (v / max) * 360 : 0;
          return (
            <g key={p.label} transform={`translate(0 ${i * row})`}>
              <text x={130} y={17} textAnchor="end" fontSize={12} fill="currentColor">{p.label}</text>
              <rect x={140} y={4} width={width} height={18} fill="var(--accent)" />
              <text x={146 + width} y={17} fontSize={12} fill="currentColor">{String(p.value)}</text>
            </g>
          );
        })}
      </svg>
      <figcaption className="muted">{chart.y_label} · {chart.x_label}</figcaption>
    </figure>
  );
}

function CatalogPanel({ catalog, onPick }: { catalog: AnalyticsCatalog | "error" | null; onPick: (q: string) => void }) {
  if (catalog === null) return <div className="muted">Loading catalog…</div>;
  if (catalog === "error") return <div className="muted">Catalog unavailable.</div>;
  return (
    <section>
      <h3>Profile</h3>
      {!catalog.available && <div className="muted">Database unavailable{catalog.error ? ` (${catalog.error})` : ""}.</div>}
      <dl>
        <dt>Profile</dt><dd>{catalog.profile.id}</dd>
        <dt>Role</dt><dd>{catalog.profile.role}</dd>
        <dt>Scope</dt><dd>{catalog.profile.scope}</dd>
        <dt>Excluded</dt><dd>{catalog.profile.excluded.join(", ") || "—"}</dd>
        <dt>Resources</dt><dd>{catalog.resources.map((r) => r.name).join(", ") || "—"}</dd>
        <dt>{catalog.metric.label}</dt><dd>{catalog.metric.definition} · {catalog.metric.period} · {catalog.metric.currency}</dd>
      </dl>
      {catalog.examples.length > 0 && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 16 }}>
          {catalog.examples.map((q) => (
            <button key={q} className="ghost" onClick={() => onPick(q)}>{q}</button>
          ))}
        </div>
      )}
    </section>
  );
}

function Result({ view, run }: { view: RunView; run: RunInfo | null }) {
  const intent = useArtifactJSON<AnalyticsIntent>(view, "analytics_intent.json");
  const query = useArtifactJSON<AnalyticsQuery>(view, "analytics_query.json");
  const answer = useArtifactJSON<AnalyticsAnswer>(view, "analytics_answer.json");
  const review = useArtifactJSON<AnalyticsReview>(view, "analytics_review.json");

  const question = run?.question ?? intent?.question;
  const failure = view.events.find((e) => e.event_type === "run_failed");
  const verdict = review?.verdict ?? run?.review_verdict ?? null;
  const approved = verdict === "APPROVED";
  const refused = answer && REFUSALS.has(answer.outcome);

  return (
    <section>
      {question && <p><strong>Question:</strong> {question}</p>}
      {view.status === "error" && <div className="header__error">{run?.error ?? failure?.message ?? "Run failed."}</div>}
      {refused && <p><strong>{answer.outcome}</strong> <span>{answer.message}</span></p>}
      {verdict && <VerdictBanner verdict={verdict} />}
      {answer && approved && (
        <>
          <p>{answer.message}</p>
          {answer.chart && answer.chart.points.length > 0 && <BarChart chart={answer.chart} />}
          {answer.table && <Table columns={answer.table.columns} rows={answer.table.rows} />}
          {answer.narrative && <p>{answer.narrative}</p>}
          {answer.claims.length > 0 && (
            <ul>
              {answer.claims.map((c) => <li key={c.id}>{c.kind} · {c.subject}: {cell(c.value)}</li>)}
            </ul>
          )}
          {answer.limitations.length > 0 && (
            <ul className="muted">{answer.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
          )}
        </>
      )}
      {review && (
        <>
          <ul className="checklist">
            {review.checks.filter((c) => approved || !c.passed).map((c) => (
              <li key={c.id} className={`checklist__item ${c.passed ? "checklist__item--pass" : "checklist__item--fail"}`}>
                <span className="checklist__icon" aria-hidden>{c.passed ? "✓" : "✕"}</span>
                <span className="checklist__name">{c.id}</span>
                <span className="checklist__detail">{c.detail}</span>
              </li>
            ))}
          </ul>
          <p className="muted">{review.scope_note}</p>
        </>
      )}
      {query && (
        <section>
          <h3>Executed queries</h3>
          <div className="muted">as {query.current_user}</div>
          {query.queries.map((q, i) => (
            <div key={i}>
              <h4>{q.purpose} · {q.month} · {q.template_id}</h4>
              <pre>{q.sql}</pre>
              <div className="muted">
                params start={q.params.start} end={q.params.end} · sources {q.sources.join(", ")} · {q.row_count} rows
                {q.truncated ? " (truncated)" : ""} · {q.duration_ms} ms
              </div>
            </div>
          ))}
        </section>
      )}
      {!answer && view.status === "running" && <div className="muted">Running…</div>}
    </section>
  );
}

export function AnalyticsTab({ view, run, busy, onAsk }: Props) {
  const [question, setQuestion] = useState("");
  const [catalog, setCatalog] = useState<AnalyticsCatalog | "error" | null>(null);
  useEffect(() => {
    let live = true;
    getCatalog().then(
      (value) => { if (live) setCatalog(value); },
      () => { if (live) setCatalog("error"); },
    );
    return () => { live = false; };
  }, []);

  const mode = run?.mode ?? view.mode;
  const ask = () => {
    const q = question.trim();
    if (q) onAsk(q);
  };

  return (
    <div className="tabpane">
      <form
        style={{ display: "flex", gap: 8, marginBottom: 16 }}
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
          placeholder="Ask a question about the data"
          style={{ flex: 1 }}
        />
        <button type="submit" disabled={busy || !question.trim()}>Ask</button>
      </form>
      <CatalogPanel catalog={catalog} onPick={setQuestion} />
      {!view.runId ? null : mode === "analytics" ? (
        <Result view={view} run={run} />
      ) : (
        <div className="muted">Not available for this run.</div>
      )}
    </div>
  );
}
