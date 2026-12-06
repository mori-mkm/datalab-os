// Test fixtures only. The graph below is deliberately NOT the real organization: the control plane must work
// for any hierarchy the backend serves, so no test may depend on the real node names.
import type { EventType, ExecutionEvent, GraphMeta, GraphNodeMeta, Status } from "./types";

const node = (id: string, label: string, type: GraphNodeMeta["type"], parent_id: string | null = null): GraphNodeMeta => ({
  id,
  label,
  role: `${label} role`,
  type,
  agent: type === "department" ? null : id.split(".").pop()!,
  parent_id,
});

export const meta: GraphMeta = {
  nodes: [
    node("intake", "Intake", "orchestrator"),
    node("alpha", "Alpha Dept", "department"),
    node("alpha.boss", "Alpha Boss", "agent", "alpha"),
    node("alpha.worker", "Alpha Worker", "agent", "alpha"),
    node("beta", "Beta Dept", "department"),
    node("beta.boss", "Beta Boss", "agent", "beta"),
    node("beta.worker", "Beta Worker", "agent", "beta"),
    node("beta.checker", "Beta Checker", "agent", "beta"),
    node("audit", "Audit", "review"),
  ],
  edges: [
    { id: "intake->alpha.boss", source: "intake", target: "alpha.boss", kind: "handoff" },
    { id: "alpha.boss->alpha.worker", source: "alpha.boss", target: "alpha.worker", kind: "internal" },
    { id: "alpha.worker->beta.boss", source: "alpha.worker", target: "beta.boss", kind: "handoff" },
    { id: "beta.boss->beta.worker", source: "beta.boss", target: "beta.worker", kind: "internal" },
    { id: "beta.boss->beta.checker", source: "beta.boss", target: "beta.checker", kind: "internal" },
    { id: "beta.worker->audit", source: "beta.worker", target: "audit", kind: "handoff" },
    { id: "beta.checker->audit", source: "beta.checker", target: "audit", kind: "handoff" },
  ],
};

let seq = 0;
export const resetSeq = () => {
  seq = 0;
};

export function ev(event_type: EventType, node_id: string | null, extra: Partial<ExecutionEvent> = {}): ExecutionEvent {
  seq += 1;
  return {
    seq,
    event_id: `evt_${seq}`,
    run_id: "r",
    timestamp: `2026-01-01T00:00:${String(seq).padStart(2, "0")}Z`,
    event_type,
    node_id,
    department: node_id ? node_id.split(".")[0] : null,
    agent: null,
    status: null,
    target: null,
    message: "",
    data: {},
    ...extra,
  };
}

export const started = (id: string, status: Status = "running") => ev("agent_started", id, { status, message: `${id} started` });
export const completed = (id: string, status: Status = "completed") => ev("agent_completed", id, { status });

// Analytics artifacts (contract analytics-001 section 5). Values are made up; only the shapes matter.
export const analyticsIntent = {
  question: "q fixture 2030",
  parser: "rules-v1",
  outcome: "supported",
  intent: "revenue_by_product",
  params: { month: "2030-01" },
  reason: null,
};
export const analyticsQuery = {
  profile: { id: "p_fixture", role: "role_fixture", scope: "zone = 'Z'", excluded: ["x.secret"], resources: ["s.v1"] },
  current_user: "role_fixture",
  queries: [
    {
      purpose: "answer", month: "2030-01", template_id: "tpl_fixture", sql: "SELECT fixture_sql",
      params: { start: "2030-01-01", end: "2030-02-01" }, sources: ["s.v1"], columns: ["code", "revenue"],
      rows: [{ code: "K1", revenue: "70.00" }], row_count: 1, truncated: false, duration_ms: 3,
    },
  ],
};
export const analyticsAnswer = (outcome = "answered", message = "fixture message") => ({
  outcome,
  intent: "revenue_by_product",
  params: { month: "2030-01" },
  message,
  figures: null,
  table: { columns: ["code", "revenue"], rows: [{ code: "K1", revenue: "70.00" }, { code: "K2", revenue: "30.00" }] },
  chart: { type: "bar", x_label: "code", y_label: "revenue", points: [{ label: "K1", value: "70.00" }, { label: "K2", value: "30.00" }] },
  claims: [{ id: "c1", kind: "rank", subject: "K1", value: 1 }],
  narrative: "fixture narrative",
  limitations: [],
  truncated: false,
});
export const analyticsReview = (verdict: "APPROVED" | "REJECTED") => ({
  verdict,
  checks: [
    { id: "check_ok", passed: true, detail: "ok detail" },
    { id: "check_bad", passed: verdict === "APPROVED", detail: "bad detail" },
  ],
  scope_note: "fixture scope note",
});
export const analyticsCatalog = (available = true) => ({
  available,
  error: available ? null : "unavailable",
  profile: analyticsQuery.profile,
  resources: available
    ? [
        { name: "s.v1", columns: [{ name: "code", type: "text" }], preview: true },
        { name: "s.v2", columns: [{ name: "zone", type: "text" }], preview: false },
      ]
    : [],
  metric: { id: "revenue", label: "Metric fixture", definition: "sum(x)", period: "[start, end)", currency: "XYZ", sources: ["s.v1"] },
  examples: ["example one", "example two", "example three"],
  observed: available ? { current_user: "role_fixture", read_only: true, statement_timeout: "9s" } : null,
  enforcement: available ? [{ id: "enf_fixture", passed: true, detail: "enforced detail" }] : [],
});

// ---------- v0.5 semantic analytics (contract analytics-003 §7, §8). Made-up metrics/members; only shapes matter. ----------
export const analyticsSources = (commerceConfigured = true) => [
  { id: "pg_fixture", label: "Fixture DB", status: "available", engine: "rules-v1", configured: true },
  { id: "pg_commerce", label: "Commerce DB", status: "available", engine: "semantic-v1", configured: commerceConfigured },
  { id: "uc_commerce", label: "Reserved Catalog (v0.6)", status: "reserved", engine: "semantic-v1", configured: false },
];

export const commerceCatalog = (available = true) => ({
  available,
  error: available ? null : "not_configured",
  source: "pg_commerce",
  profile: { id: "p_commerce", role: "role_commerce", scope: "zone IN ('Z1')", excluded: ["c.secret"], resources: ["c.v1", "c.v2"] },
  resources: available
    ? [
        { name: "c.v1", columns: [{ name: "day", type: "date" }], preview: true },
        { name: "c.v2", columns: [{ name: "kind", type: "text" }], preview: false },
      ]
    : [],
  observed: available ? { current_user: "role_commerce", read_only: true, statement_timeout: "7s" } : null,
  enforcement: available ? [{ id: "enf_commerce", passed: true, detail: "commerce enforced" }] : [],
  semantic: {
    metrics: {
      m_money: { label: "Money metric", definition: "sum(money) over done", unit: "BRL", ops: ["total", "by_dimension", "timeseries", "compare"], dims: ["d_kind", "month"] },
      m_count: { label: "Count metric", definition: "count(distinct id)", unit: "count", ops: ["total"], dims: [] },
      m_share: { label: "Share metric", definition: "part / whole * 100", unit: "pct", ops: ["share"], dims: ["d_kind"] },
    },
    dimensions: { month: { label: "Month", kind: "time", key: "c.day" }, d_kind: { label: "Kind", kind: "category", key: "c.kind" } },
    filters: { d_kind: ["K-A", "K-B"] },
    allowed: [],
    coverage: ["2040-01", "2040-12"] as [string, string],
    ranking: { default: 10, max: 20 },
  },
  suggested: { total: ["sq total one"], by_dimension: ["sq rank one"], timeseries: ["sq series one"], compare: [], share: ["sq share one"] },
});

export const intentV2 = (extra: Record<string, unknown> = {}) => ({
  version: "intent-v2", source: "pg_commerce", question: "q commerce", parser: "rules-v2", llm: "off", outcome: "supported",
  reason: null, clarification: null, metric: "m_money", operation: "timeseries", dimension: "month",
  period: { start: "2040-01", end: "2040-04" }, comparison: null, grain: "month", filters: [], order: null, limit: null, ...extra,
});

export const queryV2 = (purpose = "answer", sql = "SELECT commerce_sql") => ({
  source: "pg_commerce",
  profile: commerceCatalog().profile,
  current_user: "role_commerce",
  queries: [
    { purpose, sql, params: { start: "2040-01-01", members: ["K-A"] }, sources: ["c.v1"], columns: ["month", "m_money"], rows: [], row_count: 4, truncated: false, duration_ms: 2 },
  ],
});

export const answerV2 = (extra: Record<string, unknown> = {}) => ({
  version: "answer-v2", source: "pg_commerce", outcome: "answered", message: "v2 message", clarification: null,
  metric: "m_money", operation: "timeseries",
  kpis: [{ id: "k1", label: "Money total", value: "1234.565", unit: "BRL" }, { id: "k2", label: "Delta pct", value: "-3.10", unit: "pct" }],
  table: {
    columns: ["month", "m_money"],
    rows: [{ month: "2040-01", m_money: "10.00" }, { month: "2040-02", m_money: null }, { month: "2040-03", m_money: "=7.5" }, { month: "2040-04", m_money: "30.00" }],
  },
  chart: {
    type: "line", x_label: "Month", y_label: "Money metric",
    points: [{ label: "2040-01", value: "10.00" }, { label: "2040-02", value: null }, { label: "2040-03", value: "7.50" }, { label: "2040-04", value: "30.00" }],
  },
  claims: [], narrative: "v2 narrative", limitations: ["um pedido pode aparecer em mais de uma categoria (fixture)"], truncated: false,
  ...extra,
});

// ---------- v0.6 Unity Catalog source (contract analytics-004 C3, C5). Made-up names; only shapes and the 9 ids matter. ----------
export const ucSources = () => analyticsSources().map((s) => (s.id === "uc_commerce" ? { ...s, label: "UC Fixture", status: "available", configured: true } : s));

// Shape of the live analytics-005 catalog (stage + status per row), with made-up ids: no id is special to the UI.
const GOV: [string, string, string][] = [
  ["g_authz", "authorization", "verified"], ["g_token", "identity", "configured"], ["g_isolated", "identity", "enforced"],
  ["g_net", "credential", "enforced"], ["g_principal", "identity", "verified"], ["g_grants", "authorization", "verified"],
  ["g_denied", "authorization", "verified"], ["g_write", "authorization", "verified"], ["g_scoped", "credential", "verified"],
  ["g_anon", "storage", "enforced"], ["g_cross", "storage", "enforced"], ["g_restricted", "storage", "enforced"],
  ["g_put", "storage", "enforced"], ["g_native", "engine", "verified"], ["g_sts", "credential", "experimental"],
  ["g_revoke", "credential", "not_enforced"], ["g_masks", "engine", "unavailable"], ["g_gateway", "other", "unavailable"],
  ["g_snapshot", "storage", "configured"],
];
// The catalog the backend serves when the runtime is down: a handful of rows, every one `unavailable`.
const GOV_DOWN: [string, string, string][] = [
  ["g_runtime", "identity", "unavailable"], ["g_authz", "authorization", "unavailable"], ["g_storage", "storage", "unavailable"], ["g_gateway", "other", "unavailable"],
];

export const ucCatalog = (available = true) => ({
  ...commerceCatalog(),
  available,
  error: available ? null : "unavailable",
  source: "uc_commerce",
  profile: { id: "p_uc", role: "principal@fixture.test", scope: "zone IN ('Z1')", excluded: ["c.secret"], resources: ["cx.sx.t1", "cx.sx.t2"] },
  resources: available
    ? [
        { name: "cx.sx.t1", comment: "t1 comment fixture", columns: [{ name: "col_a", type: "DATE" }], preview: false, storage_location: "s3://lake-fx/sx/t1" },
        { name: "cx.sx.t2", comment: null, columns: [{ name: "col_b", type: "DECIMAL(12,2)" }], preview: false, storage_location: "s3://lake-fx/sx/t2" },
      ]
    : [],
  observed: available ? { current_user: "principal@fixture.test" } : null,
  enforcement: [],
  discovered: available
    ? { catalogs: [{ name: "cx", comment: "cx catalog comment" }], schemas: [{ full_name: "cx.sx", comment: "sx schema comment" }] }
    : { catalogs: [], schemas: [] },
  governance: (available ? GOV : GOV_DOWN).map(([id, stage, status]) => ({ id, stage, label: `label ${id}`, status, detail: `detail ${id}` })),
  engine: { name: "engine+fx", native: available ? true : null },
  snapshot: { exported_at: available ? "2040-05-01T00:00:00+00:00" : null },
});

export const ucQueryV2 = (purpose = "answer", sql = "SELECT uc_sql", executed = `${sql} /* engine dialect */`) => ({
  ...queryV2(purpose, sql),
  source: "uc_commerce",
  profile: ucCatalog().profile,
  current_user: "principal@fixture.test",
  queries: queryV2(purpose, sql).queries.map((q) => ({
    ...q,
    executed_sql: executed,
    engine: "engine+fx",
    uc_tables: ["cx.sx.t1"],
    decision: [{ table: "cx.sx.t1", get_table: 200, credentials: "READ 200", location_ok: true }],
    snapshot: { exported_at: "2040-05-01T00:00:00Z", sha256: { "cx.sx.t1": "abcdef0123456789abcdef" } },
  })),
});
