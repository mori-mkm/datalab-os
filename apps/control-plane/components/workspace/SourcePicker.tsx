"use client";

import type { AnalyticsSource } from "@/lib/types";

export type SourcesState = AnalyticsSource[] | "error" | null;

const suffix = (s: AnalyticsSource) => (s.status === "reserved" ? " · reserved" : s.configured ? "" : " · not configured");

/** Lists the backend's sources as served. Reserved ones are disabled; unconfigured ones stay selectable to show why. */
export function SourcePicker({ sources, source, onSource }: { sources: SourcesState; source: string; onSource: (id: string) => void }) {
  if (sources === null) return <span className="muted small">Reading sources…</span>;
  if (sources === "error") return <span className="state-inline">Source list unavailable (the API did not answer).</span>;
  return (
    <select aria-label="Data source" value={source} onChange={(e) => onSource(e.target.value)}>
      {!sources.some((s) => s.id === source) && <option value={source}>{source} · unknown</option>}
      {sources.map((s) => (
        <option key={s.id} value={s.id} disabled={s.status === "reserved"}>
          {s.label}{suffix(s)}
        </option>
      ))}
    </select>
  );
}
