import type { AnalyticsCatalog, AnalyticsPreview, GraphMeta, Health, RunInfo, RunMode } from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, init);
  if (!response.ok) throw new Error(`${path}: ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

/** No mode = the default (DS) graph, exactly today's request. */
export const getGraph = (mode?: RunMode) => request<GraphMeta>(mode ? `/api/graph?mode=${mode}` : "/api/graph");
export const getCatalog = () => request<AnalyticsCatalog>("/api/analytics/catalog");
/** `resource` must be a catalog resource name with `preview: true`; unknown names are a 404. */
export const getPreview = (resource: string) =>
  request<AnalyticsPreview>(`/api/analytics/preview/${encodeURIComponent(resource)}`);
export const getHealth = () => request<Health>("/health");
export const getRun = (runId: string) => request<RunInfo>(`/api/runs/${runId}`);
// 200 = the API maximum: Analyses filters this list client-side, so a small page would hide older analyses.
export const listRuns = (limit = 200) => request<RunInfo[]>(`/api/runs?limit=${limit}`);
export const createRun = (mode: RunMode, config?: string, question?: string) =>
  request<RunInfo>("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode, ...(config ? { config } : {}), ...(question !== undefined ? { question } : {}) }),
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
