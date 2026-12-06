import { authCode, reportUnauthorized, UnauthorizedError } from "./auth";
import type {
  AnalyticsCatalog, AnalyticsPreview, AnalyticsSource, AuditRecord, CallEnvelope, GatewayOverview, GatewayTool, GraphMeta, Health, RunInfo, RunMode,
} from "./types";

// Same host as the page by default: the operator session cookie is SameSite=Strict, so the UI at localhost:3000 must
// call localhost:8000 (and 127.0.0.1:3000 must call 127.0.0.1:8000), or the browser never sends the cookie.
export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? (typeof window !== "undefined" ? `http://${window.location.hostname}:8000` : "http://127.0.0.1:8000");

/** Every call carries the session cookie; a 401 is broadcast (the shell shows Sign in) and thrown as UnauthorizedError. */
async function send(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(`${API_URL}${path}`, { ...init, credentials: "include" });
  if (response.status === 401) {
    const code = authCode(await response.json().catch(() => null));
    reportUnauthorized(code);
    throw new UnauthorizedError(code, path);
  }
  if (!response.ok) throw new Error(`${path}: ${response.status} ${await response.text()}`);
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await (await send(path, init)).json()) as T;
}

const json = (body: unknown): RequestInit => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

/** No mode = the default (DS) graph, exactly today's request. */
export const getGraph = (mode?: RunMode) => request<GraphMeta>(mode ? `/api/graph?mode=${mode}` : "/api/graph");
const sourceQuery = (source?: string) => (source ? `?source=${encodeURIComponent(source)}` : "");
export const getSources = () => request<AnalyticsSource[]>("/api/analytics/sources");
/** No source = the pg_fixture catalog, exactly today's request. */
export const getCatalog = (source?: string) => request<AnalyticsCatalog>(`/api/analytics/catalog${sourceQuery(source)}`);
/** `resource` must be a catalog resource name with `preview: true`; unknown names (or sources) are a 404. */
export const getPreview = (resource: string, source?: string) =>
  request<AnalyticsPreview>(`/api/analytics/preview/${encodeURIComponent(resource)}${sourceQuery(source)}`);
export const getHealth = () => request<Health>("/health");
export const getRun = (runId: string) => request<RunInfo>(`/api/runs/${runId}`);
// 200 = the API maximum: Analyses filters this list client-side, so a small page would hide older analyses.
export const listRuns = (limit = 200) => request<RunInfo[]>(`/api/runs?limit=${limit}`);
/** No source = the backend default (pg_fixture), exactly the v0.4 body. */
export const createRun = (mode: RunMode, config?: string, question?: string, source?: string) =>
  request<RunInfo>("/api/runs", json({
    mode,
    ...(config ? { config } : {}),
    ...(question !== undefined ? { question } : {}),
    ...(source ? { source } : {}),
  }));
export const streamUrl = (runId: string) => `${API_URL}/api/runs/${runId}/stream`;

// Raw artifact content (JSON pretty-print / Markdown render / plain text is the caller's decision, per
// console-contract.md section 2 -- the endpoint itself does no schema translation).
export async function getArtifact(runId: string, name: string): Promise<string> {
  return (await send(`/api/runs/${runId}/artifacts/${encodeURIComponent(name)}`)).text();
}

export interface DatasetPreview {
  available: boolean;
  columns: string[];
  rows: Record<string, unknown>[];
  truncated: boolean;
}
export const getDatasetPreview = (runId: string, limit = 15) =>
  request<DatasetPreview>(`/api/runs/${runId}/dataset-preview?limit=${limit}`);

// ---------- Operator session (C3). The token is sent once and never kept: the API answers with an HttpOnly cookie. ----------

/** null = signed in; otherwise why the token was refused (`token_expired` or `unauthenticated`). */
export async function signIn(token: string): Promise<"unauthenticated" | "token_expired" | "operator_only" | null> {
  const response = await fetch(`${API_URL}/api/session`, { ...json({ token }), credentials: "include" });
  if (response.ok) return null;
  if (response.status === 401) return authCode(await response.json().catch(() => null)) as "unauthenticated" | "token_expired";
  if (response.status === 403) return "operator_only"; // a valid agent token: agents cannot open UI sessions
  throw new Error(`/api/session: ${response.status} ${await response.text()}`);
}
export const signOut = () => send("/api/session", { method: "DELETE" }).then(() => undefined);

// ---------- DataLab AI Gateway (C3, C5). Overview and audit are operator only. ----------

export const getGatewayOverview = () => request<GatewayOverview>("/api/gateway/overview");
export const getGatewayTools = () => request<GatewayTool[]>("/api/gateway/tools");
export function getGatewayAudit(filters: { principal?: string; tool?: string; decision?: string } = {}, limit = 500) {
  const params = new URLSearchParams({ limit: String(limit) });
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value);
  return request<AuditRecord[]>(`/api/gateway/audit?${params}`);
}
/** As the signed-in operator: the body never names a principal (C3 ignores one anyway). */
export const callGatewayTool = (tool: string, args: Record<string, unknown>) =>
  request<CallEnvelope>("/api/gateway/call", json({ tool, arguments: args, client: "control-plane" }));
