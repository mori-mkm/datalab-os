"use client";

import type { ReactNode } from "react";
import { VerdictBanner } from "@/components/VerdictBanner";
import type { View } from "@/components/shell/Sidebar";
import { answerKind, buildCsv, formatCell, formatMoney, headline, KIND_LABEL, KIND_TONE, kpis, type AnswerKind } from "@/lib/analytics";
import { artifactNames, formatDuration, reviewVerdict, type RunView } from "@/lib/events";
import type { AnalyticsAnswer, AnalyticsCatalog, AnalyticsIntent, AnalyticsQuery, AnalyticsReview, RunInfo } from "@/lib/types";
import { useArtifactText } from "@/lib/useArtifact";

interface Props {
  view: RunView;
  run: RunInfo | null;
  catalog: AnalyticsCatalog | null;
  busy: boolean;
  onAsk: (question: string) => void;
  onNavigate: (view: View) => void;
}

function useArtifactJSON<T>(view: RunView, name: string): T | null {
  const present = artifactNames(view).includes(name);
  const { text } = useArtifactText(present ? view.runId : null, name);
  if (!text) return null;
  try {
    return JSON.parse(text) as T;
  } catch {
    return null;
  }
}

export function DataTable({ columns, rows, currency }: { columns: string[]; rows: Record<string, unknown>[]; currency?: string }) {
  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>{columns.map((c) => <td key={c}>{formatCell(c, row[c], currency)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// Horizontal bars from a zero axis: negatives extend left, positives right. Values are the backend's, only formatted.
function BarChart({ chart, currency }: { chart: NonNullable<AnalyticsAnswer["chart"]>; currency?: string }) {
  const values = chart.points.map((p) => Number(p.value));
  const finite = values.map((v) => (Number.isFinite(v) ? v : 0));
  const pos = Math.max(0, ...finite);
  const neg = Math.max(0, ...finite.map((v) => -v));
  const span = pos + neg || 1;
  const [left, width, row] = [130, 250, 32];
  const zero = left + (neg / span) * width;
  const height = chart.points.length * row + 8;
  return (
    <figure className="chart">
      <svg role="img" aria-label={`${chart.y_label} by ${chart.x_label}`} width="100%" height={height} viewBox={`0 0 480 ${height}`}>
        <line x1={zero} x2={zero} y1={0} y2={height} className="chart__axis" />
        {chart.points.map((p, i) => {
          const v = finite[i];
          const w = (Math.abs(v) / span) * width;
          const x = v < 0 ? zero - w : zero;
          return (
            <g key={p.label} transform={`translate(0 ${i * row + 4})`}>
              <text x={left - 12} y={17} textAnchor="end" className="chart__label">{formatCell("", p.label)}</text>
              <rect x={x} y={4} width={w} height={20} rx={3} className={v < 0 ? "chart__bar chart__bar--neg" : "chart__bar"} />
              <text x={v < 0 ? x - 6 : x + w + 6} y={18} textAnchor={v < 0 ? "end" : "start"} className="chart__value">
                {formatMoney(p.value, currency)}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="muted">{chart.y_label} · {chart.x_label}</figcaption>
    </figure>
  );
}

function downloadCsv(table: NonNullable<AnalyticsAnswer["table"]>, runId: string) {
  const url = URL.createObjectURL(new Blob([buildCsv(table)], { type: "text/csv;charset=utf-8" }));
  const link = Object.assign(document.createElement("a"), { href: url, download: `${runId}.csv` });
  link.click();
  URL.revokeObjectURL(url);
}

function Card({ title, children, className = "" }: { title?: string; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {title && <h3 className="card__title">{title}</h3>}
      {children}
    </section>
  );
}

function Checks({ checks }: { checks: AnalyticsReview["checks"] }) {
  return (
    <ul className="checklist">
      {checks.map((c) => (
        <li key={c.id} className={`checklist__item ${c.passed ? "checklist__item--pass" : "checklist__item--fail"}`}>
          <span className="checklist__icon" aria-hidden>{c.passed ? "✓" : "✕"}</span>
          <span className="checklist__name">{c.id}</span>
          <span className="checklist__detail">{c.detail}</span>
        </li>
      ))}
    </ul>
  );
}

function SqlExecuted({ query }: { query: AnalyticsQuery }) {
  return (
    <details className="card disclosure">
      <summary>SQL executed ({query.queries.length} read-only {query.queries.length === 1 ? "query" : "queries"})</summary>
      <div className="muted">Identity: {query.current_user}</div>
      {query.queries.map((q, i) => (
        <div key={i} className="sql">
          <div className="sql__head">{q.purpose} · {q.month} · {q.template_id}</div>
          <pre>{q.sql}</pre>
          <div className="muted">
            params start={q.params.start} end={q.params.end} · {q.row_count} rows{q.truncated ? " (truncated)" : ""} · {q.duration_ms} ms
          </div>
        </div>
      ))}
    </details>
  );
}

const EXCEPTION: Partial<Record<AnswerKind, { title: string; next: string }>> = {
  clarification_needed: { title: "The question needs clarification", next: "Rephrase with the metric and a month with a four-digit year, or try a suggestion." },
  unsupported: { title: "This question is not supported yet", next: "Currently supports: monthly revenue, revenue by product for a month, and comparison between two months." },
  forbidden: { title: "Access denied by the data profile", next: "This profile only reads authorized views. See what it can access in Governance." },
  no_data: { title: "No data for this period", next: "There are no completed orders in the authorized scope for this period. Try another month." },
};

export function AnswerView({ view, run, catalog, busy, onAsk, onNavigate }: Props) {
  const intent = useArtifactJSON<AnalyticsIntent>(view, "analytics_intent.json");
  const query = useArtifactJSON<AnalyticsQuery>(view, "analytics_query.json");
  const answer = useArtifactJSON<AnalyticsAnswer>(view, "analytics_answer.json");
  const review = useArtifactJSON<AnalyticsReview>(view, "analytics_review.json");

  const question = run?.question ?? intent?.question ?? "Analysis";
  const error = run?.error || view.events.find((e) => e.event_type === "run_failed")?.message || null;
  const verdict = reviewVerdict(view) ?? review?.verdict ?? run?.review_verdict ?? null;
  const kind = answerKind({ status: view.status, error, outcome: answer?.outcome ?? run?.analytics_outcome, verdict });
  const currency = catalog?.metric.currency;
  const startedAt = run?.created_at ?? view.startedAt;
  const examples = catalog?.examples ?? [];

  const suggestions = examples.length > 0 && (
    <div className="suggestions suggestions--inline">
      {examples.map((q) => (
        <button key={q} className="suggestion" disabled={busy} onClick={() => onAsk(q)}>{q}</button>
      ))}
    </div>
  );

  let body: ReactNode;
  if (kind === null || (kind === "approved" && !answer)) {
    body = <div className="card muted">Loading the analysis…</div>;
  } else if (kind === "approved" && answer) {
    const line = headline(answer.claims, currency);
    const sources = [...new Set(query?.queries.flatMap((q) => q.sources) ?? [])];
    body = (
      <>
        <Card className="answer">
          <div className="eyebrow">Answer</div>
          <p className="answer__headline">{line || answer.message}</p>
          <div className="kpis">
            {kpis(answer.claims, currency).map((k) => (
              <div key={k.id} className="kpi">
                <div className="kpi__label">{k.label}</div>
                <div className={`kpi__value ${k.negative ? "kpi__value--neg" : ""}`}>{k.value}</div>
                <div className="kpi__sub">{k.subject}</div>
              </div>
            ))}
          </div>
        </Card>
        <div className="grid-2">
          {answer.chart && answer.chart.points.length > 0 && (
            <Card title={answer.chart.y_label}><BarChart chart={answer.chart} currency={currency} /></Card>
          )}
          {answer.table && (
            <Card title="Result table"><DataTable columns={answer.table.columns} rows={answer.table.rows} currency={currency} /></Card>
          )}
        </div>
        {answer.narrative && (
          <Card title="Interpretation">
            <p>{answer.narrative}</p>
            <p className="muted small">{answer.message}</p>
          </Card>
        )}
        <div className="grid-2">
          {review && (
            <Card title="Independent review">
              <VerdictBanner verdict={review.verdict} />
              <details className="disclosure">
                <summary>{review.checks.filter((c) => c.passed).length} of {review.checks.length} checks passed</summary>
                <Checks checks={review.checks} />
              </details>
              <p className="muted small">{review.scope_note}</p>
            </Card>
          )}
          <Card title="Sources">
            {sources.length ? <ul className="plain">{sources.map((s) => <li key={s}><code>{s}</code></li>)}</ul> : <p className="muted">—</p>}
            {answer.limitations.length > 0 && (
              <>
                <h4 className="card__subtitle">Limitations</h4>
                <ul className="limitations">{answer.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
              </>
            )}
          </Card>
        </div>
        {query && <SqlExecuted query={query} />}
      </>
    );
  } else if (kind === "rejected") {
    body = (
      <>
        <Card className="state state--bad">
          <h2 className="state__title">Answer rejected by the independent review</h2>
          <p>The independent review did not approve this answer, so its figures are not shown as a result. Failed checks:</p>
          {review ? <Checks checks={review.checks.filter((c) => !c.passed)} /> : <p className="muted">Loading the review…</p>}
          {review && <VerdictBanner verdict={review.verdict} />}
        </Card>
        {query && <SqlExecuted query={query} />}
      </>
    );
  } else if (kind === "db_unavailable" || kind === "error") {
    const db = kind === "db_unavailable";
    body = (
      <Card className="state state--bad">
        <h2 className="state__title">{db ? "Database unavailable" : "Execution error"}</h2>
        <p className="mono small">{error ?? "Run failed."}</p>
        <p>{db ? "Start the local analytics database, then run the question again." : "Inspect the agent execution to see which step failed."}</p>
        <button className="link" onClick={() => onNavigate(db ? "diagnostics" : "ops")}>{db ? "Open Diagnostics" : "Open Agent Execution"}</button>
      </Card>
    );
  } else {
    const info = EXCEPTION[kind]!;
    body = (
      <Card className={`state state--${KIND_TONE[kind]}`}>
        <h2 className="state__title">{info.title}</h2>
        {answer?.message && <p>{answer.message}</p>}
        <p className="muted">{info.next}</p>
        {kind === "forbidden" ? <button className="link" onClick={() => onNavigate("governance")}>Open Governance</button> : suggestions}
      </Card>
    );
  }

  return (
    <div className="answer-view">
      <header className="page-head">
        <div>
          <h1 className="page-title">{question}</h1>
          <div className="page-meta">
            {startedAt && <span>{new Date(startedAt).toLocaleString()}</span>}
            {view.startedAt && view.endedAt && <span>· {formatDuration(view.startedAt, view.endedAt)}</span>}
            {kind && <span className={`pill pill--${KIND_TONE[kind]}`}>{KIND_LABEL[kind]}</span>}
          </div>
        </div>
        <div className="page-actions">
          <button onClick={() => onNavigate("ops")}>View agent execution</button>
          {kind === "approved" && answer?.table && view.runId && (
            <button onClick={() => downloadCsv(answer.table!, view.runId!)}>Export CSV</button>
          )}
          <button className="primary" disabled={busy || !run?.question} title="Creates a new run and queries current data" onClick={() => run?.question && onAsk(run.question)}>
            Run again
          </button>
        </div>
      </header>
      {body}
    </div>
  );
}
