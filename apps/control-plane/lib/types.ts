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

export interface AnalyticsCatalog {
  available: boolean;
  error: string | null;
  profile: AnalyticsProfile;
  // `preview`, `sources`, `observed` and `enforcement` are optional: absent on older servers.
  resources: { name: string; columns: { name: string; type: string }[]; preview?: boolean }[];
  metric: { id: string; label: string; definition: string; period: string; currency: string; sources?: string[] };
  examples: string[];
  /** Read in the same restricted session as discovery; null when the DB is unavailable. */
  observed?: { current_user: string; read_only: boolean; statement_timeout: string } | null;
  /** Live checks from pg_roles / has_table_privilege; [] when unavailable. */
  enforcement?: { id: string; passed: boolean; detail: string }[];
}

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
