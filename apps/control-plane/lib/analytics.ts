// Pure helpers for the analytics workspace: outcome -> UI state, value formatting, CSV. No I/O.
// The frontend only formats what the backend computed; it never recomputes a figure or decides a permission.
import type { AnalyticsAnswer, AnalyticsCatalog, AnalyticsSource, RunInfo, RunMode, SemanticCatalog, Status } from "./types";

/** The eight distinct result states of an analytics run. */
export type AnswerKind =
  | "approved"
  | "rejected"
  | "clarification_needed"
  | "unsupported"
  | "forbidden"
  | "no_data"
  | "db_unavailable"
  | "error";

interface KindInput {
  status: Status;
  error?: string | null;
  outcome?: string | null;
  verdict?: string | null;
}

const PASSTHROUGH = new Set(["clarification_needed", "unsupported", "forbidden", "no_data"]);

/** null = not determinable yet (still running, or artifacts not loaded): a loading state, never an error. */
export function answerKind({ status, error, outcome, verdict }: KindInput): AnswerKind | null {
  if (status === "error") return /unavailable|not_configured/.test(error ?? "") ? "db_unavailable" : "error";
  if (status === "rejected" || verdict === "REJECTED") return "rejected";
  if (outcome && PASSTHROUGH.has(outcome)) return outcome as AnswerKind;
  if (outcome === "answered" && verdict === "APPROVED") return "approved";
  return null;
}

export const KIND_LABEL: Record<AnswerKind, string> = {
  approved: "Approved",
  rejected: "Rejected",
  clarification_needed: "Needs clarification",
  unsupported: "Unsupported",
  forbidden: "Access denied",
  no_data: "No data",
  db_unavailable: "Error",
  error: "Error",
};

/** Chip tone per kind: ok / warn / bad / neutral. */
export const KIND_TONE: Record<AnswerKind, "ok" | "warn" | "bad" | "neutral"> = {
  approved: "ok",
  rejected: "bad",
  clarification_needed: "warn",
  unsupported: "neutral",
  forbidden: "bad",
  no_data: "neutral",
  db_unavailable: "bad",
  error: "bad",
};

/** Outcome chip for a run list row, from the persisted RunInfo only. */
export function runOutcome(run: RunInfo): { label: string; tone: "ok" | "warn" | "bad" | "neutral" } {
  if (run.status === "running" || run.status === "waiting") return { label: "Running", tone: "neutral" };
  const kind = answerKind({ status: run.status, error: run.error, outcome: run.analytics_outcome, verdict: run.review_verdict });
  if (kind) return { label: KIND_LABEL[kind], tone: KIND_TONE[kind] };
  if (run.review_verdict === "APPROVED") return { label: "Approved", tone: "ok" };
  return { label: "Completed", tone: "neutral" };
}

export const MODE_LABEL: Record<RunMode, string> = { analytics: "Analytics", real: "Data Science", demo: "Demo" };

// ---------- formatting ----------

const SYMBOL: Record<string, string> = { BRL: "R$" };

/** "-90.00" -> "-R$ 90,00" (BRL); decimal strings are formatted textually, never through a float. */
export function formatMoney(value: unknown, currency = "BRL"): string {
  if (value === null || value === undefined || value === "") return "—";
  const text = String(value);
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(text);
  if (!match) return text;
  const [, sign, int, dec = ""] = match;
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${sign}${SYMBOL[currency] ?? currency} ${grouped},${dec.padEnd(2, "0")}`;
}

/** "-30.00" -> "-30,00%". */
export function formatPct(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  return `${String(value).replace(".", ",")}%`;
}

const MONTH_NAMES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"];

/** "2026-10" -> "outubro de 2026"; anything else unchanged. */
export function formatMonth(value: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(value);
  const name = match ? MONTH_NAMES[Number(match[2]) - 1] : undefined;
  return match && name ? `${name} de ${match[1]}` : value;
}

/** Replaces every YYYY-MM inside a claim subject ("2026-11 vs 2026-10"). */
export const formatSubject = (subject: string) => subject.replace(/\b\d{4}-\d{2}\b/g, formatMonth);

// ponytail: money columns are recognised by name (the only metric today is revenue); add to the set with new metrics.
const MONEY_COLUMNS = new Set(["revenue", "delta"]);

export function formatCell(column: string, value: unknown, currency?: string): string {
  if (value === null || value === undefined) return "—";
  if (MONEY_COLUMNS.has(column)) return formatMoney(value, currency);
  return typeof value === "string" ? formatMonth(value) : String(value);
}

type Claim = AnalyticsAnswer["claims"][number];

export function formatClaim(claim: Claim, currency?: string): string {
  if (claim.kind === "revenue" || claim.kind === "delta") return formatMoney(claim.value, currency);
  if (claim.kind === "pct") return formatPct(claim.value);
  if (claim.kind === "rank") return `#${String(claim.value)}`;
  return String(claim.value ?? "—");
}

const KPI_LABEL: Record<Claim["kind"], string> = {
  revenue: "Revenue",
  orders: "Completed orders",
  delta: "Change",
  pct: "Change %",
  rank: "Rank",
};

/** KPI cards: the aggregate claims. Per-item claims (those that share a subject with a rank) stay in the table. */
export function kpis(claims: Claim[], currency?: string): { id: string; label: string; subject: string; value: string; negative: boolean }[] {
  const ranked = new Set(claims.filter((c) => c.kind === "rank").map((c) => c.subject));
  return claims
    .filter((c) => c.kind !== "rank" && !ranked.has(c.subject))
    .map((c) => ({
      id: c.id,
      label: KPI_LABEL[c.kind],
      subject: formatSubject(c.subject),
      value: formatClaim(c, currency),
      negative: (c.kind === "delta" || c.kind === "pct") && String(c.value).startsWith("-"),
    }));
}

/** One-sentence answer assembled from the claims only. */
export function headline(claims: Claim[], currency?: string): string {
  const find = (kind: Claim["kind"], subject?: string) => claims.find((c) => c.kind === kind && (subject === undefined || c.subject === subject));
  const money = (c?: Claim) => formatMoney(c?.value, currency);
  const delta = find("delta");
  if (delta) {
    const [later, earlier] = delta.subject.split(" vs ");
    const pct = find("pct", delta.subject);
    return `Revenue went from ${money(find("revenue", earlier))} in ${formatMonth(earlier)} to ${money(find("revenue", later))} in ${formatMonth(later)}: ${money(delta)}${pct ? ` (${formatPct(pct.value)})` : ""}.`;
  }
  const total = claims.find((c) => c.kind === "revenue" && /^\d{4}-\d{2}$/.test(c.subject));
  if (!total) return "";
  const orders = find("orders", total.subject);
  const top = claims.find((c) => c.kind === "rank" && Number(c.value) === 1);
  const topRevenue = top && find("revenue", top.subject);
  return [
    `Revenue in ${formatMonth(total.subject)} was ${money(total)}${orders ? ` from ${String(orders.value)} completed orders` : ""}.`,
    top ? `Top: ${top.subject.replace(/^\d{4}-\d{2}\s*/, "")}${topRevenue ? ` (${money(topRevenue)})` : ""}.` : "",
  ].filter(Boolean).join(" ");
}

// ---------- sources (contract analytics-003 §1, §8) ----------

export const FIXTURE_SOURCE = "pg_fixture";
export const DEFAULT_SOURCE = "pg_commerce";

/** The id to send on POST /api/runs, or null when that source must not be asked (unknown, reserved, not configured). */
export function askableSource(sources: AnalyticsSource[] | null | "error", id: string): string | null {
  const found = Array.isArray(sources) ? sources.find((s) => s.id === id) : undefined;
  return found && found.status === "available" && found.configured ? found.id : null;
}

export const sourceLabel = (sources: AnalyticsSource[] | null | "error", id: string) =>
  (Array.isArray(sources) ? sources.find((s) => s.id === id)?.label : undefined) ?? id;

/** The pg_fixture catalog carries no `source` (it is byte-identical to v0.4). */
export const catalogSource = (catalog: AnalyticsCatalog) => catalog.source ?? FIXTURE_SOURCE;

/** Runs without a source (older runs) and pg_fixture runs keep the v0.4 renderer. */
export const isSemanticRun = (run: RunInfo | null, answerVersion?: string) =>
  answerVersion === "answer-v2" || (run?.source ?? FIXTURE_SOURCE) !== FIXTURE_SOURCE;

/** Formats a backend value by its declared unit; text only, never through arithmetic. null = "sem dados". */
export function formatUnit(value: unknown, unit?: string): string {
  if (value === null || value === undefined) return "sem dados";
  if (unit === "BRL") return formatMoney(value, "BRL");
  if (unit === "pct") return formatPct(value);
  return typeof value === "string" ? formatMonth(value) : String(value);
}

// ponytail: a v2 table column is matched to a unit by metric id (plus the delta columns); unknown columns are shown verbatim.
export function columnUnit(column: string, metric: string | null, metrics?: SemanticCatalog["metrics"]): string | undefined {
  if (metrics?.[column]) return metrics[column].unit;
  if (column === "delta_pct") return "pct";
  if (column === "delta_abs" && metric) return metrics?.[metric]?.unit;
  return undefined;
}

// ---------- CSV (RFC 4180 + formula-injection guard) ----------

const FORMULA = /^[=+\-@\t\r]/;
const PLAIN_NUMBER = /^-?\d+(\.\d+)?$/;

export function csvCell(value: unknown): string {
  let text = value === null || value === undefined ? "" : String(value);
  if (FORMULA.test(text) && !PLAIN_NUMBER.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

export function buildCsv(table: { columns: string[]; rows: Record<string, unknown>[] }): string {
  const lines = [table.columns, ...table.rows.map((row) => table.columns.map((c) => row[c]))];
  return lines.map((line) => line.map(csvCell).join(",")).join("\r\n") + "\r\n";
}
