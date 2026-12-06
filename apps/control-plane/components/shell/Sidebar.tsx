import type { AnalyticsCatalog, Health } from "@/lib/types";

export const VIEWS = ["ask", "explorer", "analyses", "history", "ops", "governance", "gateway", "diagnostics"] as const;
export type View = (typeof VIEWS)[number];
export const isView = (value: string | null): value is View => VIEWS.includes(value as View);

/** null = still loading; "error" = the catalog endpoint itself failed. */
export type CatalogState = AnalyticsCatalog | "error" | null;

// 16px stroke icons, inline so no icon dependency.
const PATHS: Record<View, string> = {
  ask: "M3 4h10v7H7l-3 3v-3H3z",
  explorer: "M2 4c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2zm0 0v8c0 1.1 2.7 2 6 2s6-.9 6-2V4M2 8c0 1.1 2.7 2 6 2s6-.9 6-2",
  analyses: "M3 13V8m4 5V4m4 9v-6m3 6H2",
  history: "M8 4v4l3 2M14 8A6 6 0 1 1 8 2a6 6 0 0 1 6 6z",
  ops: "M4 4h3v3H4zm5 5h3v3H9zM7 5.5h2.5V9",
  governance: "M8 2l5 2v4c0 3-2.2 5.2-5 6-2.8-.8-5-3-5-6V4z",
  gateway: "M2 8h4m4 0h4M6 5h4v6H6z",
  diagnostics: "M2 8h3l2-4 2 8 2-4h3",
};

function Icon({ view }: { view: View }) {
  return (
    <svg className="nav__icon" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      <path d={PATHS[view]} />
    </svg>
  );
}

const GROUPS: { title: string; items: { id: View; label: string }[] }[] = [
  {
    title: "Workspace",
    items: [
      { id: "ask", label: "Ask Data" },
      { id: "explorer", label: "Data Explorer" },
      { id: "analyses", label: "Analyses" },
      { id: "history", label: "History" },
    ],
  },
  {
    title: "Operations",
    items: [
      { id: "ops", label: "Agent Execution" },
      { id: "governance", label: "Governance" },
      { id: "gateway", label: "AI Gateway" },
      { id: "diagnostics", label: "Diagnostics" },
    ],
  },
];

export function sourceStatus(catalog: CatalogState): { label: string; tone: "ok" | "bad" | "neutral" } {
  if (catalog === null) return { label: "Checking…", tone: "neutral" };
  if (catalog === "error") return { label: "Unavailable", tone: "bad" };
  if (catalog.available) return { label: "Connected", tone: "ok" };
  return { label: catalog.error === "not_configured" ? "Not configured" : "Unavailable", tone: "bad" };
}

interface Props {
  active: View | null;
  catalog: CatalogState;
  /** Label of the selected analytics source; the v0.4 name when absent. */
  sourceLabel?: string;
  health: Health | null;
  onNavigate: (view: View) => void;
  /** Ends the operator session; absent = no button. */
  onSignOut?: () => void;
}

export function Sidebar({ active, catalog, sourceLabel = "PostgreSQL Demo", health, onNavigate, onSignOut }: Props) {
  const status = sourceStatus(catalog);
  const profile = catalog && catalog !== "error" ? catalog.profile : null;
  const engine = catalog && catalog !== "error" ? catalog.engine : undefined;
  const llm = health?.llm.available ? `Ollama · ${health.llm.model}` : health ? "LLM off · deterministic text" : "Backend unreachable";
  return (
    <aside className="sidebar">
      <div className="sidebar__brand">
        <strong>DataLab OS</strong>
        <span>Analytics workspace</span>
      </div>
      <nav className="sidebar__nav" aria-label="Main">
        {GROUPS.map((group) => (
          <div key={group.title} className="nav__group">
            <div className="nav__title">{group.title}</div>
            {group.items.map((item) => (
              <button
                key={item.id}
                className={`nav__item ${active === item.id ? "nav__item--active" : ""}`}
                aria-current={active === item.id ? "page" : undefined}
                onClick={() => onNavigate(item.id)}
              >
                <Icon view={item.id} />
                {item.label}
              </button>
            ))}
          </div>
        ))}
        <div className="nav__group">
          <div className="nav__title">Data sources</div>
          <button className="source-card" onClick={() => onNavigate("explorer")} aria-label={`${sourceLabel}: ${status.label}`}>
            <span className="source-card__head">
              <span className={`dot dot--${status.tone}`} aria-hidden />
              {sourceLabel}
            </span>
            <span className="source-card__status">{status.label}</span>
            {profile && (
              <span className="source-card__meta">
                {engine ? <>Principal {profile.role} · Engine {engine.name}</> : <>Profile {profile.id}</>} · Scope {profile.scope} · Read-only
              </span>
            )}
          </button>
        </div>
      </nav>
      <div className="sidebar__foot">
        <span className={`chip ${health?.llm.available ? "chip--ok" : ""}`}>{llm}</span>
        {onSignOut && <button className="link small" onClick={onSignOut}>Sign out</button>}
      </div>
    </aside>
  );
}
