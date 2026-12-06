import type { CatalogState } from "@/components/shell/Sidebar";
import type { GovernanceRow, GovernanceStage, GovernanceStatus } from "@/lib/types";

// Fixed, honest statements about what this demo does NOT guarantee. Not derived from the backend on purpose:
// they describe the limits of the design, and must never be rendered as verified.
const NOT_VERIFIED = [
  "The fixed demo profile is not authentication: every browser user queries as the same profile.",
  "Not multi-tenant, and not Unity Catalog: policies live in this PostgreSQL database only.",
  "The role can change its own session defaults; the executor forces READ ONLY and a statement timeout on every transaction.",
  "Built-in functions granted to PUBLIC remain callable; they are bounded by the statement timeout.",
];

// Green only for statuses proven live (`enforced` by a probe, `verified` by a check) or seen (`observed`);
// `enforced` is filled so it reads stronger than `verified`. Everything else must never read as a guarantee.
const STATUS: Record<GovernanceStatus, { label: string; tone: string; meaning: string }> = {
  enforced: { label: "Enforced", tone: "strong", meaning: "a live probe tried to break the control and was refused" },
  verified: { label: "Verified", tone: "ok", meaning: "checked live against Unity Catalog just now" },
  observed: { label: "Observed", tone: "ok", meaning: "seen in the live session, not a policy check" },
  configured: { label: "Configured", tone: "neutral", meaning: "set in server configuration, not checked" },
  experimental: { label: "Experimental", tone: "exp", meaning: "an emulated component, not the production service" },
  not_verified: { label: "Not verified", tone: "bad", meaning: "the check ran and did not confirm the policy" },
  not_enforced: { label: "Not enforced", tone: "warn", meaning: "a known gap: nothing enforces this" },
  unavailable: { label: "Unavailable", tone: "neutral", meaning: "not available, not checked or not implemented" },
};

// Strongest first. An unknown status (newer server) sorts last and renders as "bad": never a guarantee.
const ORDER: GovernanceStatus[] = ["enforced", "verified", "observed", "configured", "experimental", "not_enforced", "not_verified", "unavailable"];
const rank = (s: string) => { const i = ORDER.indexOf(s as GovernanceStatus); return i < 0 ? ORDER.length : i; };

/** A stage is a mix of checks, not one state: [status, count] for each status present, strongest first. */
export function statusBreakdown(rows: GovernanceRow[]): [string, number][] {
  const counts = new Map<string, number>();
  for (const r of rows) counts.set(r.status, (counts.get(r.status) ?? 0) + 1);
  return [...counts].sort(([a], [b]) => rank(a) - rank(b));
}

/** A known gap (or an unknown status) in the stage: its card is flagged so it stays visible next to green checks. */
export const hasGap = (rows: GovernanceRow[]) => rows.some((r) => r.status === "not_enforced" || r.status === "not_verified" || rank(r.status) === ORDER.length);

// The access path a UC read takes; rows without a known stage go to "Other".
const PATH: { id: GovernanceStage; label: string }[] = [
  { id: "identity", label: "Identity" },
  { id: "authorization", label: "Authorization" },
  { id: "credential", label: "Temporary credential" },
  { id: "engine", label: "Engine" },
  { id: "storage", label: "Storage" },
];

export function byStage(rows: GovernanceRow[]): Record<GovernanceStage, GovernanceRow[]> {
  const out: Record<GovernanceStage, GovernanceRow[]> = { identity: [], authorization: [], credential: [], engine: [], storage: [], other: [] };
  for (const r of rows) (out[r.stage && r.stage in out ? r.stage : "other"]).push(r);
  return out;
}

const pill = (s: string | null, count?: number) => {
  const st = s ? STATUS[s as GovernanceStatus] ?? { label: s, tone: "bad" } : { label: "No check served", tone: "neutral" };
  return <span key={s} className={`pill pill--${st.tone}`} data-status={s ?? undefined}>{count !== undefined ? `${count} ${st.label}` : st.label}</span>;
};

/** One small pill per status present ("4 Enforced", "1 Configured"); "No check served" when the stage is empty. */
const Breakdown = ({ rows }: { rows: GovernanceRow[] }) => (
  <span className="gov-breakdown">{rows.length ? statusBreakdown(rows).map(([s, n]) => pill(s, n)) : pill(null)}</span>
);

function RowsTable({ rows }: { rows: GovernanceRow[] }) {
  return (
    <div className="table-wrap">
      <table className="data-table data-table--compact">
        <thead><tr><th>Check</th><th>Status</th><th>Detail</th></tr></thead>
        <tbody>
          {rows.map((g) => (
            <tr key={g.id} data-gov={g.id}>
              <td>{g.label} <span className="muted mono small">{g.id}</span></td>
              <td>{pill(g.status)}</td>
              <td>{g.detail}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** uc_commerce: the backend's governance rows as served (never invented), grouped along the access path. */
function UcGovernance({ rows }: { rows: GovernanceRow[] }) {
  const stages = byStage(rows);
  return (
    <>
      <section className="card" aria-labelledby="gov-uc">
        <h3 className="card__title" id="gov-uc">Access path: Identity → Authorization → Temporary credential → Engine → Storage</h3>
        <p className="muted small">
          Each stage lists how many of its checks are in each state; a stage with a known gap is outlined. v0.6.1 adds storage-level probes (objects read with and without a
          temporary credential) and an isolated runtime; they appear under Storage and Identity with the state the backend measured.
        </p>
        <ol className="gov-path">
          {PATH.map((p) => (
            <li key={p.id} className={`gov-path__stage${hasGap(stages[p.id]) ? " gov-path__stage--gap" : ""}`} data-stage={p.id}>
              <span className="gov-path__name">{p.label}</span>
              <Breakdown rows={stages[p.id]} />
              <span className="muted small">{stages[p.id].length} check{stages[p.id].length === 1 ? "" : "s"}</span>
            </li>
          ))}
        </ol>
      </section>
      {[...PATH, { id: "other" as const, label: "Other" }].filter((p) => stages[p.id].length).map((p) => (
        <section key={p.id} className={`card${hasGap(stages[p.id]) ? " card--gap" : ""}`} aria-labelledby={`gov-${p.id}`}>
          <h3 className="card__title" id={`gov-${p.id}`}>{p.label} <Breakdown rows={stages[p.id]} /></h3>
          <RowsTable rows={stages[p.id]} />
        </section>
      ))}
      <section className="card" aria-labelledby="gov-legend">
        <h3 className="card__title" id="gov-legend">Legend</h3>
        <dl className="kv">
          {Object.values(STATUS).map((s) => (
            <div key={s.label} style={{ display: "contents" }}>
              <dt><span className={`pill pill--${s.tone}`}>{s.label}</span></dt><dd className="muted small">{s.meaning}</dd>
            </div>
          ))}
        </dl>
        <p className="muted small">Tokens and credentials are never shown: only their existence, scope and expiry as the backend reports them.</p>
      </section>
    </>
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
              <>
                <dt>Mechanism</dt><dd>Unity Catalog OSS authorization (grants) and per-table temporary READ credentials, checked again by storage</dd>
                {ready.engine && <><dt>Engine</dt><dd className="mono">{ready.engine.name}{ready.available && ready.engine.native !== null ? (ready.engine.native ? " (native)" : " (mediated)") : " (not checked)"}</dd></>}
              </>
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
