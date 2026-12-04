import type { CatalogState } from "@/components/shell/Sidebar";

// Fixed, honest statements about what this demo does NOT guarantee. Not derived from the backend on purpose:
// they describe the limits of the design, and must never be rendered as verified.
const NOT_VERIFIED = [
  "The fixed demo profile is not authentication: every browser user queries as the same profile.",
  "Not multi-tenant, and not Unity Catalog: policies live in this PostgreSQL database only.",
  "The role can change its own session defaults; the executor forces READ ONLY and a statement timeout on every transaction.",
  "Built-in functions granted to PUBLIC remain callable; they are bounded by the statement timeout.",
];

export function Governance({ catalog }: { catalog: CatalogState }) {
  const ready = catalog && catalog !== "error" ? catalog : null;
  const observed = ready?.observed ?? null;
  const enforcement = ready?.enforcement ?? [];
  if (catalog === null) return <div className="page"><h1 className="page-title">Governance</h1><div className="card muted">Reading the catalog…</div></div>;
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 className="page-title">Governance</h1>
          <p className="muted">What is configured, what was observed in the live session, what PostgreSQL enforces, and what is not verified.</p>
        </div>
      </header>

      <section className="card" aria-labelledby="gov-configured">
        <h3 className="card__title" id="gov-configured">Configured policy</h3>
        {ready ? (
          <dl className="kv">
            <dt>Profile</dt><dd>{ready.profile.id}</dd>
            <dt>Role</dt><dd className="mono">{ready.profile.role}</dd>
            <dt>Scope</dt><dd className="mono">{ready.profile.scope}</dd>
            <dt>Resources</dt><dd className="mono">{ready.profile.resources.join(", ") || "—"}</dd>
            <dt>Excluded</dt><dd className="mono">{ready.profile.excluded.join(", ") || "—"}</dd>
            <dt>Metric</dt><dd>{ready.metric.label}: <span className="mono">{ready.metric.definition}</span> · {ready.metric.period} · {ready.metric.currency}</dd>
          </dl>
        ) : (
          <p className="muted">Catalog unavailable.</p>
        )}
      </section>

      <section className="card" aria-labelledby="gov-observed">
        <h3 className="card__title" id="gov-observed">Observed now</h3>
        {observed ? (
          <dl className="kv">
            <dt>current_user</dt><dd className="mono">{observed.current_user}</dd>
            <dt>Read only</dt><dd className="mono">{String(observed.read_only)}</dd>
            <dt>Statement timeout</dt><dd className="mono">{observed.statement_timeout}</dd>
          </dl>
        ) : (
          <p className="muted">Not observed: the database is unavailable{ready?.error ? ` (${ready.error})` : ""}.</p>
        )}
      </section>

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
    </div>
  );
}
