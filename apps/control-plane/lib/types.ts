// Mirrors the backend contract (src/datalab/schemas). Keep in sync with schemas/event.py and schemas/run.py.

export type Status = "waiting" | "running" | "completed" | "rejected" | "error";
export type RunMode = "demo" | "real" | "analytics";

export type EventType =
  | "run_started"
  | "run_completed"
  | "run_rejected"
  | "run_failed"
  | "agent_started"
  | "agent_status"
  | "agent_completed"
  | "agent_failed"
  | "handoff_started"
  | "handoff_completed"
  | "artifact_created"
  | "review_started"
  | "review_completed";

export interface ExecutionEvent {
  seq: number;
  event_id: string;
  run_id: string;
  timestamp: string;
  event_type: EventType;
  /** The graph node the event is about: `head_ds`, a department id, or `<department>.<agent>`. Null for run-level events. */
  node_id: string | null;
  /** The top-level unit the node belongs to (department id, or the node's own id). */
  department: string | null;
  agent: string | null;
  /** Status of `node_id` (or of the run for run events) after this event. */
  status: Status | null;
  /** For handoffs: the executable node id receiving control (`node_id` is the sender). */
  target: string | null;
  message: string;
  data: Record<string, unknown>;
}

export type NodeType = "orchestrator" | "department" | "agent" | "review" | "report";

export interface GraphNodeMeta {
  id: string;
  label: string;
  role: string;
  type: NodeType;
  agent: string | null;
  /** Department id for agents inside a department; null for top-level nodes and department containers. */
  parent_id: string | null;
}

export interface GraphEdgeMeta {
  id: string;
  source: string;
  target: string;
  /** internal: between agents of one department · handoff: between top-level units. */
  kind: "internal" | "handoff";
}

export interface GraphMeta {
  nodes: GraphNodeMeta[];
  edges: GraphEdgeMeta[];
}

export interface RunInfo {
  run_id: string;
  mode: RunMode;
  project_name: string;
  status: Status;
  // Persisted-run fields (schemas/run.py). Optional: absent on older payloads.
  created_at?: string | null;
  finished_at?: string | null;
  error?: string | null;
  /** File name of the dataset for real runs; null in demo. */
  dataset?: string | null;
  review_verdict?: string | null;
  current_phase?: string | null;
  /** Artifact name -> path, relative to the run dir. Only populated once the run has ended (see events.ts::artifactNames for the live-safe equivalent). */
  artifacts?: Record<string, string>;
  /** The question asked, for analytics runs; absent/null otherwise. */
  question?: string | null;
  /** analytics_answer.outcome at the end of an analytics run; null/absent for other modes, errors and older runs. */
  analytics_outcome?: string | null;
  /** Analytics source of the run (contract analytics-003 §8); null/absent on older runs = pg_fixture. */
  source?: string | null;
  /** ANALYTICS-006 C4: who started the run; null/absent = a pre-v0.7 run. */
  origin?: RunOrigin | null;
}

export interface RunOrigin {
  channel: "mcp" | "ui" | string;
  principal?: string | null;
  client?: string | null;
  tool?: string | null;
  call_id?: string | null;
  correlation_id?: string | null;
}

export interface Health {
  status: string;
  llm: { mode: string; model: string; available: boolean };
}

// Analytics mode (contract analytics-001, sections 5 and 8). Money and pct are decimal strings.
export interface AnalyticsProfile {
  id: string;
  role: string;
  scope: string;
  excluded: string[];
  resources: string[];
}

// Contract analytics-003 §8: GET /api/analytics/sources. Never carries DSN/host/role/password.
export interface AnalyticsSource {
  id: string;
  label: string;
  status: "available" | "reserved";
  engine: string;
  configured: boolean;
}

export type Unit = "BRL" | "count" | "pct";

/** Commerce semantic layer as served by the catalog (contract analytics-003 §3, §8). */
export interface SemanticCatalog {
  metrics: Record<string, { label: string; definition: string; unit: Unit; ops: string[]; dims: string[] }>;
  dimensions: Record<string, { label: string; kind: "time" | "category"; key?: string }>;
  filters: Record<string, string[]>;
  /** Shape not rendered: the per-metric `ops`/`dims` already state what is allowed. */
  allowed?: unknown;
  coverage: [string, string];
  ranking: { default: number; max: number };
}

export interface AnalyticsCatalog {
  available: boolean;
  error: string | null;
  /** Absent on the pg_fixture catalog (byte-identical to v0.4). */
  source?: string;
  profile: AnalyticsProfile;
  // `preview`, `sources`, `observed` and `enforcement` are optional: absent on older servers.
  resources: { name: string; comment?: string | null; columns: { name: string; type: string }[]; preview?: boolean; storage_location?: string }[];
  // v0.4 (pg_fixture) only; the commerce catalog serves `semantic` + `suggested` instead.
  metric?: { id: string; label: string; definition: string; period: string; currency: string; sources?: string[] };
  examples?: string[];
  semantic?: SemanticCatalog;
  /** Suggested questions keyed by operation (total, by_dimension, timeseries, compare, share). */
  suggested?: Record<string, string[]>;
  /** Read in the same restricted session as discovery; null when the DB is unavailable. */
  observed?: { current_user: string; read_only?: boolean; statement_timeout?: string } | null;
  /** Live checks from pg_roles / has_table_privilege; [] when unavailable. */
  enforcement?: { id: string; passed: boolean; detail: string }[];
  /** uc_commerce only (contract analytics-004 C5): what UC lists to the runtime principal. */
  discovered?: { catalogs: { name: string; comment: string | null }[]; schemas: { full_name: string; comment: string | null }[] };
  /** uc_commerce only: fixed rows, each with the status the backend determined. */
  governance?: GovernanceRow[];
  /** uc_commerce only (analytics-005): the read engine as served; `native` null = not checked (catalog unavailable). */
  engine?: { name: string; native: boolean | null };
  /** uc_commerce only: when the data snapshot was exported; null = not available. */
  snapshot?: { exported_at: string | null };
}

/** `enforced` = proven by a live probe; `experimental` = emulated component (e.g. STS). */
export type GovernanceStatus =
  | "configured" | "observed" | "verified" | "enforced" | "not_verified" | "not_enforced" | "unavailable" | "experimental";
export type GovernanceStage = "identity" | "authorization" | "credential" | "engine" | "storage" | "other";
/** `stage` absent on v0.6 servers (rendered under "other"). */
export interface GovernanceRow { id: string; stage?: GovernanceStage; label: string; status: GovernanceStatus; detail: string }

export interface AnalyticsPreview {
  resource: string;
  available: boolean;
  error: string | null;
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  truncated: boolean;
  sql: string;
  current_user: string | null;
}

export interface AnalyticsIntent {
  question: string;
  parser: string;
  outcome: "supported" | "clarification_needed" | "unsupported" | "forbidden";
  intent: "monthly_revenue" | "revenue_by_product" | "revenue_comparison" | null;
  params: Record<string, string> | null;
  reason: string | null;
}

export interface AnalyticsQueryRecord {
  purpose: "answer" | "cross_check";
  month: string;
  template_id: string;
  sql: string;
  params: { start: string; end: string };
  sources: string[];
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  truncated: boolean;
  duration_ms: number;
}

export interface AnalyticsQuery {
  profile: AnalyticsProfile;
  current_user: string;
  queries: AnalyticsQueryRecord[];
}

export interface AnalyticsAnswer {
  outcome: "answered" | "no_data" | "clarification_needed" | "unsupported" | "forbidden";
  intent: string | null;
  params: Record<string, string> | null;
  message: string;
  figures: Record<string, unknown> | null;
  table: { columns: string[]; rows: Record<string, unknown>[] } | null;
  chart: { type: "bar"; x_label: string; y_label: string; points: { label: string; value: string | number }[] } | null;
  claims: { id: string; kind: "revenue" | "orders" | "rank" | "delta" | "pct"; subject: string; value: unknown }[];
  narrative: string;
  limitations: string[];
  truncated: boolean;
}

export interface AnalyticsReview {
  verdict: "APPROVED" | "REJECTED";
  checks: { id: string; passed: boolean; detail: string }[];
  scope_note: string;
}

// ---------- v0.5 semantic analytics (contract analytics-003 §4, §7, §8). Runs with source pg_commerce. ----------

export type Operation = "total" | "by_dimension" | "timeseries" | "compare" | "share";
export interface Period { start: string; end: string }

export interface IntentV2 {
  version: "intent-v2";
  source: string;
  question: string;
  parser: string;
  llm: "off" | "unavailable" | "not_needed" | "used" | "rejected";
  outcome: "supported" | "clarification_needed" | "unsupported" | "forbidden";
  reason: string | null;
  clarification: { field: string; options: string[] } | null;
  metric: string | null;
  operation: Operation | null;
  dimension: string | null;
  period: Period | null;
  comparison: { earlier: Period; later: Period } | null;
  grain: "month" | null;
  filters: { dimension: string; values: string[] }[];
  order: "desc" | "asc" | null;
  limit: number | null;
}

export interface QueryRecordV2 {
  purpose: string; // "answer" | "total" (query); the verification artifact uses its own purposes
  /** Governed builder SQL. */
  sql: string;
  /** uc_commerce only (analytics-005): the DuckDB SQL actually run, after dialect translation. */
  executed_sql?: string;
  params: Record<string, unknown>;
  sources: string[];
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  truncated: boolean;
  duration_ms: number;
  // uc_commerce only (contract analytics-004 C3).
  engine?: string;
  uc_tables?: string[];
  decision?: { table: string; get_table: number; credentials: string; location_ok: boolean }[];
  snapshot?: { exported_at: string | null; sha256: Record<string, string | null> | null };
}

/** analytics_query.json and analytics_verification.json (same shape). */
export interface QueryV2 {
  source: string;
  profile: AnalyticsProfile;
  current_user: string;
  queries: QueryRecordV2[];
}

export interface AnswerV2 {
  version: "answer-v2";
  source: string;
  outcome: AnalyticsAnswer["outcome"];
  message: string;
  clarification: { field: string; options: string[] } | null;
  metric: string | null;
  operation: Operation | null;
  kpis: { id: string; label: string; value: string | number | null; unit: Unit }[];
  table: { columns: string[]; rows: Record<string, unknown>[] } | null;
  chart: { type: "line" | "bar"; x_label: string; y_label: string; points: { label: string; value: string | number | null }[] } | null;
  claims: { id: string; kind: string; subject: string; value: unknown }[];
  narrative: string;
  limitations: string[];
  truncated: boolean;
}

// ---------- v0.7 DataLab AI Gateway (contract ANALYTICS-006 C3, C5). Every field optional: absent = "not reported". ----------

export interface JsonSchema {
  type?: string;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  enum?: unknown[];
  minimum?: number;
  maximum?: number;
  maxLength?: number;
  description?: string;
}

export interface GatewayTool {
  name: string;
  title?: string;
  description?: string;
  input_schema?: JsonSchema;
  status?: string;
  operation?: string;
  sources?: string[];
  risk?: string;
  permission?: string;
  timeout_s?: number;
  limits?: Record<string, unknown>;
  version?: string;
  /** Overview only. */
  allowed_principals?: string[];
}

export interface GatewayPrincipal {
  id: string;
  kind?: string;
  auth?: string;
  tools?: string[];
  sources?: string[];
  run_scope?: string;
  token_state?: string;
}

/** C3 leaves the server, policy and model shapes open: known fields are named, the rest is shown as served. */
export type GatewayServer = Record<string, unknown> & { name?: string };
export type GatewayPolicy = Record<string, unknown>;
export type ModelProvider = Record<string, unknown> & { models?: Record<string, unknown>[] };

export interface GatewayOverview {
  stats?: {
    calls?: number;
    allowed?: number;
    denied?: number;
    errors?: number;
    p50_ms?: number | null;
    p95_ms?: number | null;
    principals_observed?: number | string[];
  };
  servers?: GatewayServer[];
  tools?: GatewayTool[];
  principals?: GatewayPrincipal[];
  policies?: GatewayPolicy[];
  models?: { providers?: ModelProvider[] };
  unity_gateway?: { state?: string; detail?: string };
}

/** C5 audit record (arguments are never stored, only a digest). */
export interface AuditRecord {
  call_id: string;
  ts?: string;
  correlation_id?: string | null;
  principal?: string | null;
  client?: string | null;
  tool?: string | null;
  source?: string | null;
  decision?: "allow" | "deny" | string;
  reason?: string | null;
  status?: string | null;
  error_code?: string | null;
  duration_ms?: number | null;
  run_id?: string | null;
  result_rows?: number | null;
  args_digest?: string | null;
  suppressed_before?: number;
  rate_limited_suppressed_before?: number;
}

/** C3 POST /api/gateway/call envelope. */
export interface CallEnvelope {
  call_id: string;
  correlation_id?: string | null;
  principal?: string | null;
  tool?: string;
  decision: "allow" | "deny" | string;
  ok: boolean;
  status?: string;
  result?: unknown;
  error?: { code: string; message: string } | null;
  run_id?: string | null;
  duration_ms?: number | null;
}
