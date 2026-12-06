import type { AnalyticsCatalog, AnalyticsPreview, AnalyticsSource, GraphMeta, Health, RunInfo, RunMode } from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, init);
  if (!response.ok) throw new Error(`${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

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
  request<RunInfo>("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      mode,
      ...(config ? { config } : {}),
      ...(question !== undefined ? { question } : {}),
      ...(source ? { source } : {}),
    }),
  });
export const streamUrl = (runId: string) => `${API_URL}/api/runs/${runId}/stream`;

// Raw artifact content (JSON pretty-print / Markdown render / plain text is the caller's decision, per
// console-contract.md section 2 -- the endpoint itself does no schema translation).
export async function getArtifact(runId: string, name: string): Promise<string> {
  const response = await fetch(`${API_URL}/api/runs/${runId}/artifacts/${encodeURIComponent(name)}`);
  if (!response.ok) throw new Error(`${name}: ${response.status} ${await response.text()}`);
  return response.text();
}

export interface DatasetPreview {
  available: boolean;
  columns: string[];
  rows: Record<string, unknown>[];
  truncated: boolean;
}
export const getDatasetPreview = (runId: string, limit = 15) =>
  request<DatasetPreview>(`/api/runs/${runId}/dataset-preview?limit=${limit}`);
