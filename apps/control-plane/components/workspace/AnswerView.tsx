"use client";

import { useState, type ReactNode } from "react";
import { VerdictBanner } from "@/components/VerdictBanner";
import type { View } from "@/components/shell/Sidebar";
import {
  answerKind, buildCsv, catalogSource, columnUnit, formatCell, formatMoney, formatMonth, formatUnit, headline, isSemanticRun,
  KIND_LABEL, KIND_TONE, kpis, sourceLabel, type AnswerKind,
} from "@/lib/analytics";
import { artifactNames, formatDuration, reviewVerdict, type RunView } from "@/lib/events";
import type {
  AnalyticsAnswer, AnalyticsCatalog, AnalyticsIntent, AnalyticsQuery, AnalyticsReview, AnalyticsSource, AnswerV2, IntentV2, QueryV2, RunInfo,
} from "@/lib/types";
import { useArtifactText } from "@/lib/useArtifact";

interface Props {
  view: RunView;
  run: RunInfo | null;
  catalog: AnalyticsCatalog | null;
  /** Source list, for the label shown on v0.5 answers; optional (the id is shown otherwise). */
  sources?: AnalyticsSource[] | "error" | null;
  busy: boolean;
  /** No source = the backend default (pg_fixture): what v0.4 runs re-ask with. */
  onAsk: (question: string, source?: string) => void;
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

type CellFormat = (column: string, value: unknown) => string;

export function DataTable({ columns, rows, currency, format }: { columns: string[]; rows: Record<string, unknown>[]; currency?: string; format?: CellFormat }) {
  const cell = format ?? ((c: string, v: unknown) => formatCell(c, v, currency));
  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>{columns.map((c) => <th key={c}>{c}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>{columns.map((c) => <td key={c}>{cell(c, row[c])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// Horizontal bars from a zero axis: negatives extend left, positives right. Values are the backend's, only formatted.
// Geometry only: Number() positions a bar; the label is the backend's value, formatted. A null value draws no bar.
type ChartData = { x_label: string; y_label: string; points: { label: string; value: string | number | null }[] };

function BarChart({ chart, currency, format }: { chart: ChartData; currency?: string; format?: (value: unknown) => string }) {
  const label = format ?? ((v: unknown) => formatMoney(v, currency));
  const values = chart.points.map((p) => (p.value === null ? NaN : Number(p.value)));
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
              {p.value !== null && <rect x={x} y={4} width={w} height={20} rx={3} className={v < 0 ? "chart__bar chart__bar--neg" : "chart__bar"} />}
              <text x={v < 0 ? x - 6 : x + w + 6} y={18} textAnchor={v < 0 ? "end" : "start"} className="chart__value">
                {p.value === null ? "sem dados" : label(p.value)}
              </text>
            </g>
          );
        })}
      </svg>
      <figcaption className="muted">{chart.y_label} · {chart.x_label}</figcaption>
    </figure>
  );
}

// Inline SVG line for a time series. A null point is a gap (the line breaks), never 0, and is listed as "sem dados".
export function LineChart({ chart, format }: { chart: ChartData; format: (value: unknown) => string }) {
  const n = chart.points.length;
  const nums = chart.points.map((p) => (p.value === null ? NaN : Number(p.value)));
  const known = nums.filter(Number.isFinite);
  const hi = Math.max(0, ...known);
  const lo = Math.min(0, ...known);
  const [left, right, top, plot] = [16, 464, 12, 160];
  const x = (i: number) => (n < 2 ? (left + right) / 2 : left + (i * (right - left)) / (n - 1));
  const y = (v: number) => top + ((hi - v) / (hi - lo || 1)) * plot;
  const segments: string[][] = [[]];
  nums.forEach((v, i) => {
    if (Number.isFinite(v)) segments[segments.length - 1].push(`${x(i)},${y(v)}`);
    else if (segments[segments.length - 1].length) segments.push([]);
  });
  const gaps = chart.points.filter((_, i) => !Number.isFinite(nums[i]));
  const height = top + plot + 28;
  return (
    <figure className="chart">
      <svg role="img" aria-label={`${chart.y_label} by ${chart.x_label}`} width="100%" height={height} viewBox={`0 0 480 ${height}`}>
        <line x1={left} x2={right} y1={y(lo)} y2={y(lo)} className="chart__axis" />
        {segments.filter((s) => s.length).map((s, i) => <polyline key={i} points={s.join(" ")} className="chart__line" />)}
        {chart.points.map((p, i) =>
          Number.isFinite(nums[i]) ? (
            <circle key={p.label} cx={x(i)} cy={y(nums[i])} r={3} className="chart__dot">
              <title>{`${formatMonth(p.label)}: ${format(p.value)}`}</title>
            </circle>
          ) : null,
        )}
        {n > 0 && <text x={left} y={height - 6} className="chart__label">{formatMonth(chart.points[0].label)}</text>}
        {n > 1 && <text x={right} y={height - 6} textAnchor="end" className="chart__label">{formatMonth(chart.points[n - 1].label)}</text>}
      </svg>
      {gaps.length > 0 && <p className="muted small">Sem dados: {gaps.map((p) => formatMonth(p.label)).join(", ")}</p>}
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

const paramText = (params: Record<string, unknown>) =>
  Object.entries(params).map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(" ");

// uc_commerce records only (contract analytics-004 C3): shown as given, sha256 shortened for display.
function UcRecord({ q }: { q: QueryV2["queries"][number] }) {
  const sha = Object.entries(q.snapshot?.sha256 ?? {});
  return (
    <dl className="kv small">
      <dt>Engine</dt><dd className="mono">{q.engine}</dd>
      <dt>UC tables</dt><dd className="mono">{q.uc_tables?.join(", ") || "—"}</dd>
      <dt>Decision</dt>
      <dd className="mono">
        {q.decision?.map((d) => <div key={d.table}>{d.table}: get_table {d.get_table} · credentials {d.credentials} · location {d.location_ok ? "ok" : "rejected"}</div>) ?? "—"}
      </dd>
      <dt>Snapshot</dt>
      <dd className="mono">
        exported_at {q.snapshot?.exported_at ?? "—"}
        {sha.length ? sha.map(([t, h]) => <div key={t}>{t} sha256 <span title={h ?? undefined}>{(h ?? "—").slice(0, 12)}</span></div>) : <div>sha256 not available</div>}
      </dd>
    </dl>
  );
}

function SqlExecuted({ query, title = "SQL executed" }: { query: AnalyticsQuery | QueryV2; title?: string }) {
  return (
    <details className="card disclosure">
      <summary>{title} ({query.queries.length} read-only {query.queries.length === 1 ? "query" : "queries"})</summary>
      <div className="muted">{"source" in query && <>Source: {query.source} · </>}Identity: {query.current_user}</div>
      {query.queries.map((q, i) => (
        <div key={i} className="sql">
          <div className="sql__head">{[q.purpose, "month" in q && q.month, "template_id" in q && q.template_id].filter(Boolean).join(" · ")}</div>
          {"executed_sql" in q && q.executed_sql ? (
            <>
              <pre>{q.executed_sql}</pre>
              <details className="disclosure">
                <summary>Governed SQL (builder)</summary>
                <p className="muted small">Built and validated by the governed builder; the engine ran the translation above.</p>
                <pre>{q.sql}</pre>
              </details>
            </>
          ) : (
            <pre>{q.sql}</pre>
          )}
          <div className="muted">
            params {paramText(q.params)} · {q.row_count} rows{q.truncated ? " (truncated)" : ""} · {q.duration_ms} ms
          </div>
          {"engine" in q && q.engine && <UcRecord q={q} />}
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

// v0.5 (semantic) wording for the exception states; the v0.4 texts above stay for fixture runs.
const NEXT_V2: Partial<Record<AnswerKind, string>> = {
  clarification_needed: "Pick an option to fill the question, adjust it, and ask again.",
  unsupported: "The metric catalog in Data Explorer lists the metrics, dimensions and periods this source supports.",
  no_data: "There are no completed orders in the authorized scope for this period and filters.",
};

function Clarify({ question, options, busy, onAsk }: { question: string; options: string[]; busy: boolean; onAsk: (q: string) => void }) {
  const [text, setText] = useState(question);
  return (
    <>
      <div className="suggestions suggestions--inline">
        {options.map((o) => <button key={o} type="button" className="suggestion" onClick={() => setText(o)}>{o}</button>)}
      </div>
      <form className="ask" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onAsk(text.trim()); }}>
        <input aria-label="Clarified question" value={text} maxLength={500} onChange={(e) => setText(e.target.value)} />
        <button type="submit" className="primary" disabled={busy || !text.trim()}>Ask</button>
      </form>
    </>
  );
}

export function AnswerView({ view, run, catalog, sources = null, busy, onAsk, onNavigate }: Props) {
  const intent = useArtifactJSON<AnalyticsIntent & Partial<IntentV2>>(view, "analytics_intent.json");
  const query = useArtifactJSON<AnalyticsQuery | QueryV2>(view, "analytics_query.json");
  const loaded = useArtifactJSON<AnalyticsAnswer | AnswerV2>(view, "analytics_answer.json");
  const review = useArtifactJSON<AnalyticsReview>(view, "analytics_review.json");
  const verification = useArtifactJSON<QueryV2>(view, "analytics_verification.json");
  const semantic = isSemanticRun(run, (loaded as Partial<AnswerV2> | null)?.version);
  const answer = semantic ? null : (loaded as AnalyticsAnswer | null);
  const v2 = semantic ? (loaded as AnswerV2 | null) : null;
  const source = run?.source ?? v2?.source ?? intent?.source ?? null;
  // Units come from this source's catalog only; another source's catalog never formats this answer.
  const own = catalog && semantic && source && catalogSource(catalog) === source ? catalog : null;
  const metrics = own?.semantic?.metrics;
  const ask = (q: string) => (semantic && source ? onAsk(q, source) : onAsk(q));

  const question = run?.question ?? intent?.question ?? "Analysis";
  const error = run?.error || view.events.find((e) => e.event_type === "run_failed")?.message || null;
  const verdict = reviewVerdict(view) ?? review?.verdict ?? run?.review_verdict ?? null;
  const kind = answerKind({ status: view.status, error, outcome: loaded?.outcome ?? run?.analytics_outcome, verdict });
  const currency = catalog?.metric?.currency;
  const startedAt = run?.created_at ?? view.startedAt;
  const examples = semantic ? Object.values(own?.suggested ?? {}).flat() : catalog?.examples ?? [];
  const table = answer?.table ?? v2?.table ?? null;

  const suggestions = examples.length > 0 && (
    <div className="suggestions suggestions--inline">
      {examples.map((q) => (
        <button key={q} className="suggestion" disabled={busy} onClick={() => ask(q)}>{q}</button>
      ))}
    </div>
  );
  const reviewCard = review && (
    <Card title="Independent review">
      <VerdictBanner verdict={review.verdict} />
      <details className="disclosure">
        <summary>{review.checks.filter((c) => c.passed).length} of {review.checks.length} checks passed</summary>
        <Checks checks={review.checks} />
      </details>
      <p className="muted small">{review.scope_note}</p>
    </Card>
  );
  const sqlCards = (
    <>
      {query && <SqlExecuted query={query} />}
      {semantic && verification && <SqlExecuted query={verification} title="Verification SQL (independent review)" />}
    </>
  );

  let body: ReactNode;
  if (kind === null || (kind === "approved" && !loaded)) {
    body = <div className="card muted">Loading the analysis…</div>;
  } else if (kind === "approved" && v2) {
    const unit = v2.metric ? metrics?.[v2.metric]?.unit : undefined;
    const value = (v: unknown) => formatUnit(v, unit);
    const sourcesRead = [...new Set(query?.queries.flatMap((q) => q.sources) ?? [])];
    body = (
      <>
        <Card className="answer">
          <div className="eyebrow">Answer</div>
          <p className="answer__headline">{v2.narrative || v2.message}</p>
          {v2.narrative && v2.message && <p className="muted small">{v2.message}</p>}
          <div className="kpis">
            {v2.kpis.map((k) => (
              <div key={k.id} className="kpi">
                <div className="kpi__label">{k.label}</div>
                <div className={`kpi__value ${String(k.value ?? "").startsWith("-") ? "kpi__value--neg" : ""}`}>{formatUnit(k.value, k.unit)}</div>
              </div>
            ))}
          </div>
        </Card>
        <div className="grid-2">
          {v2.chart && v2.chart.points.length > 0 && (
            <Card title={v2.chart.y_label}>
              {v2.chart.type === "line" ? <LineChart chart={v2.chart} format={value} /> : <BarChart chart={v2.chart} format={value} />}
            </Card>
          )}
          {v2.table && (
            <Card title="Result table">
              <DataTable columns={v2.table.columns} rows={v2.table.rows} format={(c, v) => formatUnit(v, columnUnit(c, v2.metric, metrics))} />
              {v2.truncated && <p className="muted small">Truncated: only the returned rows are shown.</p>}
            </Card>
          )}
        </div>
        <div className="grid-2">
          {reviewCard}
          <Card title="Sources">
            {sourcesRead.length ? <ul className="plain">{sourcesRead.map((s) => <li key={s}><code>{s}</code></li>)}</ul> : <p className="muted">—</p>}
            {v2.limitations.length > 0 && (
              <>
                <h4 className="card__subtitle">Limitations</h4>
                <ul className="limitations">{v2.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
              </>
            )}
          </Card>
        </div>
        {sqlCards}
      </>
    );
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
          {reviewCard}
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
        {sqlCards}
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
        {sqlCards}
      </>
    );
  } else if (kind === "db_unavailable" || kind === "error") {
    const db = kind === "db_unavailable";
    const unconfigured = /not_configured/.test(error ?? "");
    const denied = /access_denied/.test(error ?? "");
    // 401: the token, not a grant, was refused. Never worded as an access denial.
    const authExpired = /auth_expired/.test(error ?? "");
    const authFailed = !authExpired && /auth_failed/.test(error ?? "");
    const unsafe = /unsafe_role/.test(error ?? "");
    const uc = source === "uc_commerce";
    body = (
      <Card className="state state--bad">
        <h2 className="state__title">
          {unconfigured ? "Source not configured" : authExpired ? "Unity Catalog runtime token expired" : authFailed ? "Unity Catalog rejected the runtime token (expired or invalid)" : denied ? "Access denied by Unity Catalog" : unsafe ? "Unsafe database role refused" : db ? (uc ? "Unity Catalog unavailable" : "Database unavailable") : "Execution error"}
        </h2>
        <p className="mono small">{error ?? "Run failed."}</p>
        <p>
          {unconfigured
            ? "This source is not configured on the server. No other source was used instead."
            : authExpired ? "The token issuer renews it automatically; retry shortly. No other source was used."
            : authFailed ? "Nothing was read and no other source was used instead. The token is renewed by the issuer (uc-token-minter): retry in a moment; if it persists, run uc_admin.py tokens or check the uc-token-minter container."
            : denied ? "Unity Catalog refused the runtime principal; nothing was read and no other source was used instead."
            : unsafe ? "The connection was not the restricted analytics role, so the executor refused to query (fail closed)."
            : db ? (uc ? "Start the local Unity Catalog stack (infra/unity-catalog), then run the question again. No other source was used instead." : "Start the local analytics database, then run the question again.") : "Inspect the agent execution to see which step failed."}
        </p>
        <button className="link" onClick={() => onNavigate(db ? "diagnostics" : "ops")}>{db ? "Open Diagnostics" : "Open Agent Execution"}</button>
      </Card>
    );
  } else {
    const info = EXCEPTION[kind]!;
    const clarification = v2?.clarification ?? intent?.clarification ?? null;
    body = (
      <Card className={`state state--${KIND_TONE[kind]}`}>
        <h2 className="state__title">{info.title}</h2>
        {loaded?.message && <p>{loaded.message}</p>}
        <p className="muted">{(semantic && NEXT_V2[kind]) || info.next}</p>
        {semantic && clarification && clarification.options.length > 0 ? (
          <Clarify question={run?.question ?? intent?.question ?? ""} options={clarification.options} busy={busy} onAsk={ask} />
        ) : kind === "forbidden" ? (
          <button className="link" onClick={() => onNavigate("governance")}>Open Governance</button>
        ) : (
          suggestions
        )}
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
            {semantic && source && <span className="pill" title={source}>Source: {sourceLabel(sources, source)}</span>}
            {semantic && intent?.parser && <span className="pill">Parser {intent.parser}{intent.llm ? ` · LLM ${intent.llm}` : ""}</span>}
          </div>
        </div>
        <div className="page-actions">
          <button onClick={() => onNavigate("ops")}>View agent execution</button>
          {kind === "approved" && table && view.runId && (
            <button onClick={() => downloadCsv(table, view.runId!)}>Export CSV</button>
          )}
          <button className="primary" disabled={busy || !run?.question} title="Creates a new run and queries current data" onClick={() => run?.question && ask(run.question)}>
            Run again
          </button>
        </div>
      </header>
      {body}
    </div>
  );
}
