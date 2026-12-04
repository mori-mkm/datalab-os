"use client";

import { useState } from "react";
import { sourceStatus, type CatalogState } from "@/components/shell/Sidebar";
import { getPreview } from "@/lib/api";
import type { AnalyticsPreview } from "@/lib/types";
import { DataTable } from "./AnswerView";

type PreviewState = AnalyticsPreview | "loading" | "error";

function Preview({ state }: { state: PreviewState | undefined }) {
  if (!state) return null;
  if (state === "loading") return <p className="muted">Loading preview…</p>;
  if (state === "error" || !state.available) {
    return <p className="state-inline">Preview unavailable{state !== "error" && state.error ? ` (${state.error})` : ""}.</p>;
  }
  return (
    <div className="preview">
      <DataTable columns={state.columns} rows={state.rows} />
      <div className="muted small">
        {state.row_count} rows · 20-row limit · read-only · as <code>{state.current_user ?? "—"}</code>
      </div>
    </div>
  );
}

/** Keyed by the catalog at the call site, so a refresh (e.g. the DB went down) drops every stale preview. */
export function DataExplorer({ catalog, onRefresh }: { catalog: CatalogState; onRefresh: () => void }) {
  const [previews, setPreviews] = useState<Record<string, PreviewState>>({});
  const status = sourceStatus(catalog);
  const ready = catalog && catalog !== "error" ? catalog : null;

  const load = (name: string) => {
    setPreviews((p) => ({ ...p, [name]: "loading" }));
    getPreview(name).then(
      (value) => setPreviews((p) => ({ ...p, [name]: value })),
      () => setPreviews((p) => ({ ...p, [name]: "error" })),
    );
  };

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 className="page-title">Data Explorer</h1>
          <p className="muted">What the analytics profile can read: authorized views only, through a read-only session.</p>
        </div>
        <div className="page-actions"><button onClick={onRefresh}>Refresh</button></div>
      </header>

      <section className="card source-head">
        <div>
          <div className="row"><span className={`dot dot--${status.tone}`} aria-hidden /> <strong>PostgreSQL Demo</strong> · {status.label}</div>
          <div className="muted small">Engine: PostgreSQL (local)</div>
        </div>
        {ready && (
          <dl className="kv kv--inline">
            <dt>Profile</dt><dd>{ready.profile.id}</dd>
            <dt>Role</dt><dd className="mono">{ready.profile.role}</dd>
            <dt>Scope</dt><dd className="mono">{ready.profile.scope}</dd>
          </dl>
        )}
      </section>

      {catalog === null ? (
        <section className="card muted">Reading the catalog…</section>
      ) : !ready || !ready.available ? (
        <section className="card state state--bad">
          <h2 className="state__title">Database unavailable</h2>
          <p>
            The catalog could not be read{ready?.error ? ` (${ready.error})` : ""}. Nothing is shown until the local database
            answers again.
          </p>
        </section>
      ) : (
        <section className="card">
          <h3 className="card__title">Resources ({ready.resources.length})</h3>
          <ul className="plain resources">
            {ready.resources.map((r) => (
              <li key={r.name}>
                <details className="resource">
                  <summary>
                    <code>{r.name}</code>
                    <span className="muted small">{r.columns.length} columns</span>
                    {ready.metric.sources?.includes(r.name) && <span className="pill pill--ok">Used by metric {ready.metric.label}</span>}
                  </summary>
                  <table className="data-table data-table--compact">
                    <thead><tr><th>Column</th><th>Type</th></tr></thead>
                    <tbody>
                      {r.columns.map((c) => <tr key={c.name}><td className="mono">{c.name}</td><td className="muted">{c.type}</td></tr>)}
                    </tbody>
                  </table>
                  {r.preview ? (
                    <>
                      <button onClick={() => load(r.name)} disabled={previews[r.name] === "loading"}>Preview</button>
                      <Preview state={previews[r.name]} />
                    </>
                  ) : (
                    <p className="muted small">Preview not enabled for this resource</p>
                  )}
                </details>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="card">
        <h3 className="card__title">Limitations</h3>
        <ul className="limitations">
          <li>The source catalog has no column descriptions; only names and types are shown.</li>
          <li>Excluded fields ({ready?.profile.excluded.join(", ") || "—"}) are removed by the authorized views.</li>
          <li>There is no SQL editor: questions go through fixed, reviewed query templates.</li>
        </ul>
      </section>
    </div>
  );
}
