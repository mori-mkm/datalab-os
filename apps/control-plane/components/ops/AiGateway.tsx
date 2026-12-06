"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { callGatewayTool, getGatewayAudit, getGatewayOverview, getGatewayTools } from "@/lib/api";
import type { AuditRecord, CallEnvelope, GatewayOverview, GatewayTool, JsonSchema, RunInfo } from "@/lib/types";

// Observational only: every value is the backend's (GET /api/gateway/overview, /audit, /tools). Missing = "not reported",
// never a number made up here. Policies cannot be changed from this page (contract ANALYTICS-006 §8).

export const GATEWAY_TABS = ["overview", "servers", "tools", "identities", "models", "policies", "audit", "playground"] as const;
export type GatewayTab = (typeof GATEWAY_TABS)[number];
const TAB_LABEL: Record<GatewayTab, string> = {
  overview: "Overview", servers: "MCP Servers", tools: "Tools", identities: "Identities", models: "Models", policies: "Policies",
  audit: "Audit", playground: "Tool Playground",
};

const NR = "not reported";
const show = (value: unknown): string => {
  if (value === undefined || value === null || value === "") return NR;
  if (Array.isArray(value)) return value.length ? value.map(show).join(", ") : "none";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
};
const ms = (value: number | null | undefined) => (typeof value === "number" ? `${value} ms` : NR);

/** Any object as served: one row per key, no interpretation. */
function Fields({ value, skip = [] }: { value: Record<string, unknown>; skip?: string[] }) {
  const entries = Object.entries(value).filter(([k]) => !skip.includes(k));
  if (!entries.length) return null;
  return (
    <dl className="kv">
      {entries.map(([k, v]) => (
        <div key={k} style={{ display: "contents" }}><dt>{k}</dt><dd className="mono">{show(v)}</dd></div>
      ))}
    </dl>
  );
}

const Card = ({ title, children, id }: { title: ReactNode; children: ReactNode; id: string }) => (
  <section className="card" aria-labelledby={`gw-${id}`}>
    <h3 className="card__title" id={`gw-${id}`}>{title}</h3>
    {children}
  </section>
);

const Table = ({ head, children }: { head: string[]; children: ReactNode }) => (
  <div className="table-wrap">
    <table className="data-table data-table--compact">
      <thead><tr>{head.map((h) => <th key={h}>{h}</th>)}</tr></thead>
      <tbody>{children}</tbody>
    </table>
  </div>
);

function Overview({ data }: { data: GatewayOverview }) {
  const stats = data.stats;
  const observed = stats?.principals_observed;
  const ug = data.unity_gateway;
  return (
    <>
      <Card id="local" title="DataLab AI Gateway (local)">
        {!stats ? (
          <p className="muted">Statistics not reported.</p>
        ) : !stats.calls ? (
          <p className="muted" data-empty="calls">No calls recorded yet.</p>
        ) : (
          <dl className="kv" data-stats>
            <dt>Calls</dt><dd>{show(stats.calls)}</dd>
            <dt>Allowed</dt><dd>{show(stats.allowed)}</dd>
            <dt>Denied</dt><dd>{show(stats.denied)}</dd>
            <dt>Errors</dt><dd>{show(stats.errors)}</dd>
            <dt>Latency p50 / p95</dt><dd>{ms(stats.p50_ms)} / {ms(stats.p95_ms)}</dd>
            <dt>Principals observed</dt><dd className="mono">{show(observed)}</dd>
          </dl>
        )}
        <p className="muted small">Counts cover retained audit records and pending aggregated rate-limit denials, not lifetime totals.</p>
        <h4 className="card__subtitle">Services</h4>
        {data.servers?.length ? (
          <ul className="plain">
            {data.servers.map((s, i) => <li key={s.name ?? i}><strong>{show(s.name)}</strong> · {show(s.availability ?? s.state)}</li>)}
          </ul>
        ) : <p className="muted">No MCP server reported.</p>}
      </Card>
      <Card id="unity" title="Databricks Unity Gateway (official, managed)">
        <dl className="kv">
          <dt>State</dt><dd><span className="pill" data-unity-state>{show(ug?.state)}</span></dd>
          <dt>Detail</dt><dd>{show(ug?.detail)}</dd>
        </dl>
        <p className="muted small">A managed Databricks service, distinct from the local DataLab AI Gateway above.</p>
      </Card>
    </>
  );
}

function Servers({ data }: { data: GatewayOverview }) {
  if (!data.servers?.length) return <Card id="servers" title="MCP Servers"><p className="muted">No MCP server reported.</p></Card>;
  return (
    <>
      {data.servers.map((s, i) => {
        const snippet = s.connection ?? s.snippet ?? s.command;
        const text = typeof snippet === "string" ? snippet : snippet ? JSON.stringify(snippet, null, 2) : null;
        return (
          <Card key={s.name ?? i} id={`server-${i}`} title={show(s.name)}>
            <dl className="kv">
              <dt>Protocol</dt><dd className="mono">{show(s.protocol)}</dd>
              <dt>Transport</dt><dd className="mono">{show(s.transport)}</dd>
              <dt>Availability</dt><dd>{show(s.availability ?? s.state)}</dd>
              <dt>Capabilities</dt><dd className="mono">{show(s.capabilities)}</dd>
            </dl>
            <Fields value={s} skip={["name", "protocol", "transport", "availability", "state", "capabilities", "connection", "snippet", "command"]} />
            <h4 className="card__subtitle">Local connection</h4>
            {text ? (
              <>
                <pre className="mono">{text}</pre>
                <button onClick={() => navigator.clipboard?.writeText(text)}>Copy</button>
              </>
            ) : <p className="muted">{NR}</p>}
          </Card>
        );
      })}
    </>
  );
}

function Tools({ data }: { data: GatewayOverview }) {
  return (
    <Card id="tools" title="Tool registry">
      {data.tools?.length ? (
        <Table head={["Tool", "Status", "Operation", "Risk", "Sources", "Limits", "Timeout", "Allowed principals"]}>
          {data.tools.map((t) => (
            <tr key={t.name} data-tool={t.name}>
              <td>{t.title ?? t.name} <span className="muted mono small">{t.name}{t.version ? ` v${t.version}` : ""}</span></td>
              <td>{show(t.status)}</td><td className="mono">{show(t.operation)}</td><td>{show(t.risk)}</td>
              <td className="mono">{show(t.sources)}</td><td className="mono small">{show(t.limits)}</td>
              <td>{typeof t.timeout_s === "number" ? `${t.timeout_s} s` : NR}</td><td className="mono">{show(t.allowed_principals)}</td>
            </tr>
          ))}
        </Table>
      ) : <p className="muted">No tools reported.</p>}
    </Card>
  );
}

/** "Observed" = the principal appears in the audit (the newest 500 records); a list in stats wins when served. */
function Identities({ data }: { data: GatewayOverview }) {
  const [audited, setAudited] = useState<string[] | null>(null);
  useEffect(() => {
    let live = true;
    getGatewayAudit().then((rows) => { if (live) setAudited(rows.map((r) => r.principal).filter((p): p is string => !!p)); }, () => undefined);
    return () => { live = false; };
  }, []);
  const observed = data.stats?.principals_observed;
  const seen = Array.isArray(observed) ? observed : audited;
  return (
    <Card id="identities" title="Principals (local service identities, not corporate users)">
      {data.principals?.length ? (
        <Table head={["Principal", "Kind", "Authentication", "Tools", "Sources", "Run scope", "Token", "Observed"]}>
          {data.principals.map((p) => (
            <tr key={p.id} data-principal={p.id}>
              <td className="mono">{p.id}</td><td>{show(p.kind)}</td><td>{show(p.auth)}</td><td className="mono small">{show(p.tools)}</td>
              <td className="mono">{show(p.sources)}</td><td>{show(p.run_scope)}</td><td>{show(p.token_state)}</td>
              <td>{seen ? (seen.includes(p.id) ? "yes" : "no calls recorded yet") : NR}</td>
            </tr>
          ))}
        </Table>
      ) : <p className="muted">No principals reported.</p>}
      <p className="muted small">Tokens are never shown: only their state as the backend reports it.</p>
    </Card>
  );
}

function Models({ data }: { data: GatewayOverview }) {
  const providers = data.models?.providers;
  if (!providers?.length) return <Card id="models" title="Models"><p className="muted">No model provider reported.</p></Card>;
  return (
    <>
      {providers.map((p, i) => (
        <Card key={i} id={`provider-${i}`} title={<>{show(p.name ?? p.id)} {p.state !== undefined && <span className="pill" data-state>{show(p.state)}</span>}</>}>
          <Fields value={p} skip={["name", "id", "state", "models"]} />
          {p.models?.length ? (
            <Table head={["Model", "State", "Detail"]}>
              {p.models.map((m, j) => (
                <tr key={j}><td className="mono">{show(m.name ?? m.id)}</td><td><span className="pill" data-state>{show(m.state)}</span></td><td>{[m.role, m.detail].filter(Boolean).map(String).join(" · ")}</td></tr>
              ))}
            </Table>
          ) : <p className="muted">No models reported.</p>}
        </Card>
      ))}
    </>
  );
}

function Policies({ data }: { data: GatewayOverview }) {
  return (
    <Card id="policies" title="Policies (read only; deny by default)">
      {data.policies?.length ? data.policies.map((p, i) => (
        <div key={i} className="card" style={{ marginBottom: 8 }}><Fields value={p} /></div>
      )) : <p className="muted">No policies reported.</p>}
    </Card>
  );
}

function Audit({ data, focusCall, onClearFocus, onOpenRun }: { data: GatewayOverview | null; focusCall: string | null; onClearFocus: () => void; onOpenRun: (runId: string) => void }) {
  const [filters, setFilters] = useState({ principal: "", tool: "", decision: "" });
  const [rows, setRows] = useState<AuditRecord[] | "error" | null>(null);
  useEffect(() => {
    let live = true;
    getGatewayAudit(filters).then((r) => { if (live) setRows(r); }, () => { if (live) setRows("error"); });
    return () => { live = false; };
  }, [filters]);
  const shown = Array.isArray(rows) ? rows.filter((r) => !focusCall || r.call_id === focusCall) : [];
  const select = (key: keyof typeof filters, label: string, options: string[]) => (
    <label className="row small">{label}
      <select aria-label={label} value={filters[key]} onChange={(e) => setFilters({ ...filters, [key]: e.target.value })}>
        <option value="">all</option>
        {options.map((o) => <option key={o} value={o}>{o}</option>)}
      </select>
    </label>
  );
  return (
    <Card id="audit" title="Audit (rolling local records, not tamper-evident; arguments are not stored)">
      <div className="row" style={{ flexWrap: "wrap", marginBottom: 8 }}>
        {select("principal", "Principal", (data?.principals ?? []).map((p) => p.id))}
        {select("tool", "Tool", (data?.tools ?? []).map((t) => t.name))}
        {select("decision", "Decision", ["allow", "deny"])}
        {focusCall && <span className="pill" data-focus>Call {focusCall} <button className="link" onClick={onClearFocus}>show all</button></span>}
      </div>
      {rows === null ? <p className="muted">Reading the audit…</p>
        : rows === "error" ? <p className="muted">Audit unavailable.</p>
        : !shown.length ? <p className="muted" data-empty="audit">No calls recorded yet{focusCall || filters.principal || filters.tool || filters.decision ? " for this filter" : ""}.</p>
        : (
          <Table head={["Time", "Principal", "Client", "Tool", "Decision", "Reason", "Status", "Duration", "Correlation id", "Run"]}>
            {shown.map((r) => (
              <tr key={r.call_id} data-call={r.call_id}>
                <td className="small">{r.ts ? new Date(r.ts).toLocaleString() : NR}</td>
                <td className="mono">{r.principal ?? "unauthenticated"}</td>
                <td className="small">{show(r.client)}</td>
                <td className="mono">{show(r.tool)}</td>
                <td><span className={`pill pill--${r.decision === "allow" ? "ok" : "bad"}`}>{show(r.decision)}</span></td>
                <td className="small">{show(r.reason)}{r.error_code ? ` (${r.error_code})` : ""}{r.rate_limited_suppressed_before ? ` · ${r.rate_limited_suppressed_before} earlier rate-limited calls aggregated` : ""}{r.suppressed_before ? ` · ${r.suppressed_before} earlier unauthenticated calls aggregated` : ""}</td>
                <td>{show(r.status)}</td>
                <td>{ms(r.duration_ms)}</td>
                <td className="mono small">{show(r.correlation_id)}</td>
                <td>{r.run_id ? <button className="link mono" onClick={() => onOpenRun(r.run_id!)}>{r.run_id}</button> : "—"}</td>
              </tr>
            ))}
          </Table>
        )}
    </Card>
  );
}

/** Builds arguments from the tool's input_schema: string, integer/number and enum fields only. */
function Playground({ onOpenRun }: { onOpenRun: (runId: string) => void }) {
  const [tools, setTools] = useState<GatewayTool[] | "error" | null>(null);
  const [name, setName] = useState("");
  const [result, setResult] = useState<CallEnvelope | string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    getGatewayTools().then((t) => { if (live) setTools(t); }, () => { if (live) setTools("error"); });
    return () => { live = false; };
  }, []);
  if (tools === null) return <Card id="playground" title="Tool Playground"><p className="muted">Reading the tools…</p></Card>;
  if (tools === "error" || !tools.length) return <Card id="playground" title="Tool Playground"><p className="muted">No tools available to the signed-in operator.</p></Card>;
  const tool = tools.find((t) => t.name === name) ?? null;
  const props = Object.entries(tool?.input_schema?.properties ?? {});
  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!tool) return;
    const form = new FormData(e.currentTarget);
    const args: Record<string, unknown> = {};
    for (const [key, schema] of props) {
      const raw = form.get(key);
      if (raw === null || raw === "") continue;
      args[key] = schema.type === "integer" || schema.type === "number" ? Number(raw) : raw;
    }
    setBusy(true);
    try { setResult(await callGatewayTool(tool.name, args)); } catch (error) { setResult(error instanceof Error ? error.message : String(error)); } finally { setBusy(false); }
  };
  const field = (key: string, s: JsonSchema) => {
    const required = tool?.input_schema?.required?.includes(key);
    const label = <span>{key}{required ? " *" : ""}</span>;
    if (s.enum) return <label key={key} className="row">{label}<select name={key} aria-label={key} required={required}><option value="">—</option>{s.enum.map((o) => <option key={String(o)} value={String(o)}>{String(o)}</option>)}</select></label>;
    if (s.type === "integer" || s.type === "number") return <label key={key} className="row">{label}<input name={key} aria-label={key} type="number" step={s.type === "integer" ? 1 : "any"} min={s.minimum} max={s.maximum} required={required} /></label>;
    if (s.type === "string") return <label key={key} className="row">{label}<input name={key} aria-label={key} maxLength={s.maxLength} required={required} /></label>;
    return <p key={key} className="muted small">{key}: type {show(s.type)} is not editable here.</p>;
  };
  return (
    <Card id="playground" title="Tool Playground (as the signed-in operator, through the same gateway)">
      <label className="row">Tool
        <select aria-label="Tool" value={name} onChange={(e) => { setName(e.target.value); setResult(null); }}>
          <option value="">Choose a tool</option>
          {tools.map((t) => <option key={t.name} value={t.name}>{t.title ?? t.name}</option>)}
        </select>
      </label>
      {tool && (
        <form key={tool.name} onSubmit={submit} style={{ display: "grid", gap: 8, marginTop: 8 }}>
          {tool.description && <p className="muted small">{tool.description}</p>}
          {props.map(([key, s]) => field(key, s))}
          <button className="primary" type="submit" disabled={busy}>Call {tool.name}</button>
        </form>
      )}
      {typeof result === "string" && <div className="banner banner--bad" role="alert">{result}</div>}
      {result && typeof result === "object" && (
        <div data-envelope>
          <dl className="kv">
            <dt>Decision</dt><dd><span className={`pill pill--${result.decision === "allow" ? "ok" : "bad"}`}>{result.decision}</span> {result.ok ? "ok" : "not ok"} · {show(result.status)}</dd>
            {result.error && <><dt>Error</dt><dd className="mono">{result.error.code}: {result.error.message}</dd></>}
            <dt>Call id</dt><dd className="mono">{result.call_id}</dd>
            <dt>Duration</dt><dd>{ms(result.duration_ms)}</dd>
            {result.run_id && <><dt>Run</dt><dd><button className="link mono" onClick={() => onOpenRun(result.run_id!)}>{result.run_id}</button></dd></>}
          </dl>
          {result.result !== null && result.result !== undefined && <pre className="mono small">{JSON.stringify(result.result, null, 2)}</pre>}
        </div>
      )}
    </Card>
  );
}

interface Props {
  tab: GatewayTab;
  onTab: (tab: GatewayTab) => void;
  /** Audit filtered to one call (from a run's origin block); null = all calls. */
  focusCall: string | null;
  onClearFocus: () => void;
  onOpenRun: (runId: string) => void;
}

export function AiGateway({ tab, onTab, focusCall, onClearFocus, onOpenRun }: Props) {
  const [data, setData] = useState<GatewayOverview | "error" | null>(null);
  useEffect(() => {
    let live = true;
    getGatewayOverview().then((d) => { if (live) setData(d); }, () => { if (live) setData("error"); });
    return () => { live = false; };
  }, []);
  const ready = data && data !== "error" ? data : null;
  const needsOverview = tab !== "audit" && tab !== "playground";
  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1 className="page-title">AI Gateway</h1>
          <p className="muted">The DataLab AI Gateway every MCP call crosses: who called, which tool, what policy decided. Observed only; nothing here changes a policy.</p>
        </div>
      </header>
      <nav className="tabs" aria-label="AI Gateway sections">
        {GATEWAY_TABS.map((id) => (
          <button key={id} className={`tabs__item ghost ${tab === id ? "tabs__item--active" : ""}`} aria-current={tab === id} onClick={() => onTab(id)}>
            {TAB_LABEL[id]}
          </button>
        ))}
      </nav>
      {needsOverview && data === null && <div className="card muted">Reading the gateway…</div>}
      {needsOverview && data === "error" && <div className="card muted">Gateway overview unavailable.</div>}
      {ready && tab === "overview" && <Overview data={ready} />}
      {ready && tab === "servers" && <Servers data={ready} />}
      {ready && tab === "tools" && <Tools data={ready} />}
      {ready && tab === "identities" && <Identities data={ready} />}
      {ready && tab === "models" && <Models data={ready} />}
      {ready && tab === "policies" && <Policies data={ready} />}
      {tab === "audit" && <Audit data={ready} focusCall={focusCall} onClearFocus={onClearFocus} onOpenRun={onOpenRun} />}
      {tab === "playground" && <Playground onOpenRun={onOpenRun} />}
    </div>
  );
}

/** C4: shown on a run started through MCP; nothing for UI or pre-v0.7 runs. The decision is "allow" by
 * construction: the gateway creates a run only after an allowed run_analysis call (denied calls never reach
 * RunService); the audit row behind "Open in Audit" carries the recorded decision. */
export function RunOriginBlock({ run, onAudit }: { run: RunInfo | null; onAudit: (callId: string) => void }) {
  const origin = run?.origin;
  if (origin?.channel !== "mcp" && origin?.channel !== "playground") return null;
  return (
    <div className="banner" data-origin>
      <strong>{origin.channel === "mcp" ? "Origin: MCP" : "Origin: Tool Playground (gateway)"}</strong> · tool <span className="mono">{show(origin.tool)}</span> · principal <span className="mono">{show(origin.principal)}</span> (verified credential)
      {" "}· gateway decision <span className="pill pill--ok">allow</span>{" "}
      · run <span className="mono">{show(run?.run_id)}</span> · source <span className="mono">{show(run?.source)}</span>
      {" "}· review {show(run?.review_verdict ?? (run?.status === "completed" ? "none (no query ran)" : run?.status))}
      {" "}· client {show(origin.client)} · call <span className="mono">{show(origin.call_id)}</span> · correlation <span className="mono">{show(origin.correlation_id)}</span>
      {origin.call_id && <> · <button className="link" onClick={() => onAudit(origin.call_id!)}>Open in Audit</button></>}
    </div>
  );
}
