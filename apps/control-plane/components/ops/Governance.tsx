import type { CatalogState } from "@/components/shell/Sidebar";
import type { GovernanceStatus } from "@/lib/types";

// Fixed, honest statements about what this demo does NOT guarantee. Not derived from the backend on purpose:
// they describe the limits of the design, and must never be rendered as verified.
const NOT_VERIFIED = [
  "The fixed demo profile is not authentication: every browser user queries as the same profile.",
  "Not multi-tenant, and not Unity Catalog: policies live in this PostgreSQL database only.",
  "The role can change its own session defaults; the executor forces READ ONLY and a statement timeout on every transaction.",
  "Built-in functions granted to PUBLIC remain callable; they are bounded by the statement timeout.",
];

// Only `verified` and `observed` are green; everything else must never read as a guarantee.
const STATUS: Record<GovernanceStatus, { label: string; tone: string; meaning: string }> = {
  verified: { label: "Verified", tone: "ok", meaning: "checked live against Unity Catalog just now" },
  observed: { label: "Observed", tone: "ok", meaning: "seen in the live session, not a policy check" },
  configured: { label: "Configured", tone: "neutral", meaning: "set in server configuration, not checked" },
  not_verified: { label: "Not verified", tone: "bad", meaning: "the check ran and did not confirm the policy" },
  not_enforced: { label: "Not enforced", tone: "warn", meaning: "a known gap: nothing enforces this" },
  unavailable: { label: "Unavailable", tone: "neutral", meaning: "not available, not checked or not implemented" },
};

/** uc_commerce: the backend's governance rows as served (never invented), with a status legend. */
function UcGovernance({ rows }: { rows: NonNullable<Exclude<CatalogState, null | "error">["governance"]> }) {
  return (
    <section className="card" aria-labelledby="gov-uc">
      <h3 className="card__title" id="gov-uc">Unity Catalog checks</h3>
      <div className="table-wrap">
        <table className="data-table data-table--compact">
          <thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead>
          <tbody>
            {rows.map((g) => {
              const st = STATUS[g.status] ?? { label: g.status, tone: "bad" };
              return (
                <tr key={g.id} data-gov={g.id}>
                  <td>{g.label} <span className="muted mono small">{g.id}</span></td>
                  <td><span className={`pill pill--${st.tone}`}>{st.label}</span></td>
                  <td>{g.detail}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <h4 className="card__subtitle">Legend</h4>
      <dl className="kv">
        {Object.values(STATUS).map((s) => (
          <div key={s.label} style={{ display: "contents" }}>
            <dt><span className={`pill pill--${s.tone}`}>{s.label}</span></dt><dd className="muted small">{s.meaning}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/** Everything shown is the selected source's catalog (profile, observed session, live checks). */
export function Governance({ catalog, sourceLabel }: { catalog: CatalogState; sourceLabel?: string }) {
  const ready = catalog && catalog !== "error" ? catalog : null;
  const observed = ready?.observed ?? null;
  const enforcement = ready?.enforcement ?? [];
  const uc = ready?.governance ?? null;
  if (catalog === null) return <div className="page"><h1 className="page-title">Governance</h1><div className="card muted">Reading the catalog…</div></div>;
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 className="page-title">Governance</h1>
          <p className="muted">What is configured, what was observed in the live session, what {uc ? "Unity Catalog" : "PostgreSQL"} enforces, and what is not verified.</p>
          {sourceLabel && <p className="muted small">Source: <strong>{sourceLabel}</strong> (switch it in Ask Data or Data Explorer)</p>}
        </div>
      </header>

      <section className="card" aria-labelledby="gov-configured">
        <h3 className="card__title" id="gov-configured">Configured policy</h3>
        {ready ? (
          <dl className="kv">
            {uc && (
              <><dt>Mechanism</dt><dd>Unity Catalog OSS authorization (grants, temporary table credentials); DuckDB reads the authorized Delta snapshot</dd></>
            )}
            <dt>Profile</dt><dd>{ready.profile.id}</dd>
            <dt>Role</dt><dd className="mono">{ready.profile.role}</dd>
            <dt>Scope</dt><dd className="mono">{ready.profile.scope}</dd>
            <dt>{uc ? "Authorized resources" : "Resources"}</dt><dd className="mono">{ready.profile.resources.join(", ") || "—"}</dd>
            <dt>Excluded</dt><dd className="mono">{ready.profile.excluded.join(", ") || "—"}</dd>
            {ready.metric && (
              <><dt>Metric</dt><dd>{ready.metric.label}: <span className="mono">{ready.metric.definition}</span> · {ready.metric.period} · {ready.metric.currency}</dd></>
            )}
            {ready.semantic && (
              <><dt>Metrics</dt><dd>{Object.values(ready.semantic.metrics).map((m) => m.label).join(", ")} (definitions in Data Explorer)</dd></>
            )}
          </dl>
        ) : (
          <p className="muted">Catalog unavailable.</p>
        )}
      </section>

      <section className="card" aria-labelledby="gov-observed">
        <h3 className="card__title" id="gov-observed">Observed now</h3>
        {observed ? (
          <dl className="kv">
            <dt>{uc ? "Effective identity (reported by UC)" : "current_user"}</dt><dd className="mono">{observed.current_user}</dd>
            {observed.read_only !== undefined && <><dt>Read only</dt><dd className="mono">{String(observed.read_only)}</dd></>}
            {observed.statement_timeout !== undefined && <><dt>Statement timeout</dt><dd className="mono">{observed.statement_timeout}</dd></>}
          </dl>
        ) : (
          <p className="muted">Not observed: {uc ? "Unity Catalog" : "the database"} is unavailable{ready?.error ? ` (${ready.error})` : ""}.</p>
        )}
      </section>

      {uc ? <UcGovernance rows={uc} /> : <>
      <section className="card" aria-labelledby="gov-enforced">
        <h3 className="card__title" id="gov-enforced">Checked live in the restricted session</h3>
        <p className="muted small">Role flags and table privileges are enforced by PostgreSQL; the read-only session is set by the executor on every transaction.</p>
        {enforcement.length ? (
          <ul className="checklist">
            {enforcement.map((c) => (
              <li key={c.id} className={`checklist__item ${c.passed ? "checklist__item--pass" : "checklist__item--fail"}`}>
                <span className="checklist__icon" aria-hidden>{c.passed ? "✓" : "✕"}</span>
                <span className="checklist__name">{c.id}</span>
                <span className="checklist__detail">{c.passed ? "" : "FAILED · "}{c.detail}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No live checks available: the database did not answer, so nothing is shown as enforced.</p>
        )}
      </section>

      <section className="card" aria-labelledby="gov-limits">
        <h3 className="card__title" id="gov-limits">Not verified / limitations</h3>
        <ul className="limitations">{NOT_VERIFIED.map((t) => <li key={t}>{t}</li>)}</ul>
      </section>

      <p className="muted small future">Future integrations: Unity Catalog / Unity Gateway — not implemented.</p>
      </>}
    </div>
  );
}
