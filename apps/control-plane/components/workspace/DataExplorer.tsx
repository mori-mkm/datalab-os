"use client";

import { useState } from "react";
import { sourceStatus, type CatalogState } from "@/components/shell/Sidebar";
import { catalogSource, sourceLabel } from "@/lib/analytics";
import { getPreview } from "@/lib/api";
import type { AnalyticsPreview, SemanticCatalog } from "@/lib/types";
import { DataTable } from "./AnswerView";
import { SourcePicker, type SourcesState } from "./SourcePicker";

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

// The commerce semantic layer exactly as served: definitions, units, allowed operations/dimensions, members, coverage.
function MetricCatalog({ semantic }: { semantic: SemanticCatalog }) {
  const dims = semantic.dimensions;
  const dimLabel = (id: string) => dims[id]?.label ?? id;
  return (
    <section className="card" aria-labelledby="metric-catalog">
      <h3 className="card__title" id="metric-catalog">Metric catalog</h3>
      <div className="table-wrap">
        <table className="data-table data-table--compact">
          <thead><tr><th>Metric</th><th>Definition</th><th>Unit</th><th>Operations</th><th>Dimensions</th></tr></thead>
          <tbody>
            {Object.entries(semantic.metrics).map(([id, m]) => (
              <tr key={id}>
                <td><strong>{m.label}</strong> <span className="muted mono">{id}</span></td>
                <td>{m.definition}</td>
                <td className="mono">{m.unit}</td>
                <td className="mono">{m.ops.join(", ")}</td>
                <td>{m.dims.map(dimLabel).join(", ") || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <h4 className="card__subtitle">Dimensions and filter members</h4>
      <dl className="kv">
        {Object.entries(dims).map(([id, d]) => (
          <div key={id} style={{ display: "contents" }}>
            <dt>{d.label} <span className="muted small">({d.kind})</span></dt>
            <dd className="mono">{semantic.filters[id]?.join(", ") ?? (d.kind === "time" ? "months in coverage" : "—")}</dd>
          </div>
        ))}
      </dl>
      <p className="muted small">
        Coverage {semantic.coverage[0]} to {semantic.coverage[1]} · ranking default {semantic.ranking.default}, max {semantic.ranking.max}
      </p>
    </section>
  );
}

interface Props {
  catalog: CatalogState;
  onRefresh: () => void;
  sources?: SourcesState;
  source?: string;
  onSource?: (id: string) => void;
}

/** Keyed by the catalog at the call site, so a refresh (e.g. the DB went down) or a source switch drops every stale preview. */
export function DataExplorer({ catalog: given, onRefresh, sources = null, source, onSource }: Props) {
  const [previews, setPreviews] = useState<Record<string, PreviewState>>({});
  // Another source's catalog is never rendered under this source: it reads as still loading.
  const catalog = given && given !== "error" && source && catalogSource(given) !== source ? null : given;
  const status = sourceStatus(catalog);
  const ready = catalog && catalog !== "error" ? catalog : null;
  // Only the uc_commerce catalog carries `discovered` (contract analytics-004 C5), even when UC is down.
  const uc = ready?.discovered ? ready : null;

  const load = (name: string) => {
    setPreviews((p) => ({ ...p, [name]: "loading" }));
    getPreview(name, ready?.source).then(
      (value) => setPreviews((p) => ({ ...p, [name]: value })),
      () => setPreviews((p) => ({ ...p, [name]: "error" })),
    );
  };

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 className="page-title">Data Explorer</h1>
          <p className="muted">
            {uc
              ? "What the runtime principal can read: tables Unity Catalog lists and grants to it, read with per-table temporary READ credentials."
              : ready
                ? "What the analytics profile can read: authorized views only, through a read-only session."
                : catalog === null ? "Loading catalog…" : "The catalog endpoint did not answer."}
          </p>
        </div>
        <div className="page-actions"><button onClick={onRefresh}>Refresh</button></div>
      </header>

      <section className="card source-head">
        <div>
          {source && onSource && <SourcePicker sources={sources} source={source} onSource={onSource} />}
          <div className="row"><span className={`dot dot--${status.tone}`} aria-hidden /> <strong>{source ? sourceLabel(sources, source) : "PostgreSQL Demo"}</strong> · {status.label}</div>
          {ready && <div className="muted small">
            Engine:{" "}
            {uc
              ? <>Unity Catalog OSS (metadata, authorization) · <code>{uc.engine?.name ?? "—"}</code>{uc.available && uc.engine && uc.engine.native !== null ? (uc.engine.native ? " (native)" : " (mediated)") : " (not checked)"} (reads)</>
              : "PostgreSQL (local)"}
          </div>}
          {uc && <div className="muted small">Snapshot date: {uc.snapshot?.exported_at ?? "not available"}</div>}
          {uc?.observed && <div className="muted small">Effective identity (reported by UC): <code>{uc.observed.current_user}</code></div>}
          {ready?.available && ready.semantic && <div className="muted small">Available period: {ready.semantic.coverage[0]} to {ready.semantic.coverage[1]}</div>}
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
        <section className="card muted">Loading catalog…</section>
      ) : !ready || !ready.available ? (
        <section className="card state state--bad">
          <h2 className="state__title">
            {ready?.error === "not_configured" ? "Source not configured" : ready?.error === "auth_expired" ? "Unity Catalog runtime token expired" : ready?.error === "auth_failed" ? "Unity Catalog rejected the runtime token (expired or invalid)" : ready?.error === "access_denied" ? "Access denied by Unity Catalog" : uc ? "Unity Catalog unavailable" : ready ? "Database unavailable" : "Catalog unavailable"}
          </h2>
          <p>
            The catalog could not be read{ready?.error ? ` (${ready.error})` : ""}. Nothing is shown until {uc ? "Unity Catalog" : ready ? "the local database" : "the catalog"}{" "}
            answers again, and no other source is used instead.
          </p>
          {ready?.error === "auth_expired" && <p>The token issuer renews it automatically; retry shortly.</p>}
        </section>
      ) : (
        <>
        {uc && (
          <section className="card" aria-labelledby="uc-discovered">
            <h3 className="card__title" id="uc-discovered">Discovered in Unity Catalog</h3>
            <p className="muted small">As listed by Unity Catalog to the runtime principal.</p>
            <dl className="kv">
              {uc.discovered!.catalogs.map((c) => (
                <div key={c.name} style={{ display: "contents" }}><dt>Catalog <code>{c.name}</code></dt><dd>{c.comment || "—"}</dd></div>
              ))}
              {uc.discovered!.schemas.map((s) => (
                <div key={s.full_name} style={{ display: "contents" }}><dt>Schema <code>{s.full_name}</code></dt><dd>{s.comment || "—"}</dd></div>
              ))}
            </dl>
          </section>
        )}
        <section className="card">
          <h3 className="card__title">{uc ? "Tables" : "Resources"} ({ready.resources.length})</h3>
          <ul className="plain resources">
            {ready.resources.map((r) => (
              <li key={r.name}>
                <details className="resource">
                  <summary>
                    <code>{r.name}</code>
                    <span className="muted small">{r.columns.length} columns</span>
                    {ready.metric?.sources?.includes(r.name) && <span className="pill pill--ok">Used by metric {ready.metric.label}</span>}
                  </summary>
                  {r.comment && <p className="muted small">{r.comment}</p>}
                  {r.storage_location && <p className="muted small">Storage location <code>{r.storage_location}</code> (readable only with this table&apos;s temporary credential)</p>}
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
        </>
      )}

      {ready?.available && ready.semantic && <MetricCatalog semantic={ready.semantic} />}

      <section className="card">
        <h3 className="card__title">Limitations</h3>
        <ul className="limitations">
          <li>{uc ? "Names, types and comments are shown as Unity Catalog serves them." : "The source catalog has no column descriptions; only names and types are shown."}</li>
          <li>Excluded fields ({ready?.profile.excluded.join(", ") || "—"}) are removed by the authorized views{uc ? " before the snapshot is exported" : ""}.</li>
          <li>There is no SQL editor: questions go through fixed, reviewed query templates.</li>
        </ul>
        {uc && (
          <>
            <h4 className="card__subtitle">PostgreSQL vs Unity Catalog</h4>
            <p className="muted small">
              PostgreSQL sources query live views through a restricted read-only role. Unity Catalog reads a static snapshot of the same
              authorized views (exported once, not synchronized; snapshot date in each table comment): an isolated runtime asks Unity Catalog
              for a temporary READ credential per table, and storage is meant to refuse anything outside it (Governance shows what was proven live).
            </p>
          </>
        )}
      </section>
    </div>
  );
}
