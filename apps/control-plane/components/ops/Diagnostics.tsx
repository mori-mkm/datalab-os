"use client";

import { useCallback, useEffect, useState } from "react";
import { sourceStatus, type CatalogState } from "@/components/shell/Sidebar";
import { API_URL, getGraph, getHealth } from "@/lib/api";
import type { GraphMeta, Health } from "@/lib/types";

type Probe<T> = T | "error" | null;

const counts = (g: Probe<GraphMeta>) =>
  g === null ? "…" : g === "error" ? "unavailable" : `${g.nodes.length} nodes · ${g.edges.length} edges`;

export function Diagnostics({ catalog, onRefreshCatalog }: { catalog: CatalogState; onRefreshCatalog: () => void }) {
  const [health, setHealth] = useState<Probe<Health>>(null);
  const [graphs, setGraphs] = useState<{ default: Probe<GraphMeta>; analytics: Probe<GraphMeta> }>({ default: null, analytics: null });
  const [checkedAt, setCheckedAt] = useState<string | null>(null);

  // Read-only probes; every setState happens in a promise callback.
  const probe = useCallback(() => {
    const settle = <T,>(p: Promise<T>, set: (v: Probe<T>) => void) => p.then(set, () => set("error"));
    return Promise.all([
      settle(getHealth(), setHealth),
      settle(getGraph(), (v) => setGraphs((g) => ({ ...g, default: v }))),
      settle(getGraph("analytics"), (v) => setGraphs((g) => ({ ...g, analytics: v }))),
    ]).then(() => setCheckedAt(new Date().toLocaleTimeString()));
  }, []);

  useEffect(() => {
    probe();
  }, [probe]);

  const ready = catalog && catalog !== "error" ? catalog : null;
  const reachable = health === null ? "checking…" : health === "error" ? "unreachable" : `reachable (${health.status})`;
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 className="page-title">Diagnostics</h1>
          <p className="muted">Local services this workspace depends on.{checkedAt && ` Checked at ${checkedAt}.`}</p>
        </div>
        <div className="page-actions">
          <button onClick={() => { probe(); onRefreshCatalog(); }}>Refresh</button>
        </div>
      </header>
      <section className="card">
        <dl className="kv">
          <dt>API</dt><dd><span className="mono">{API_URL}</span> · {reachable}</dd>
          <dt>LLM</dt>
          <dd>{health && health !== "error" ? `${health.llm.mode} · ${health.llm.model} · ${health.llm.available ? "available" : "not available"}` : "—"}</dd>
          <dt>Analytics DB</dt>
          <dd>{sourceStatus(catalog).label}{ready?.error ? <> · code <span className="mono">{ready.error}</span></> : null}</dd>
          <dt>Default graph</dt><dd>{counts(graphs.default)}</dd>
          <dt>Analytics graph</dt><dd>{counts(graphs.analytics)}</dd>
        </dl>
      </section>
    </div>
  );
}
