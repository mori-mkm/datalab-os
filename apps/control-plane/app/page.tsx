"use client";

import { useCallback, useEffect, useReducer, useRef, useState, type ReactNode } from "react";
import { ActivityFeed } from "@/components/ActivityFeed";
import { AgentDetails } from "@/components/AgentDetails";
import { ExecutionGraph } from "@/components/graph/ExecutionGraph";
import { HandoffInspector } from "@/components/HandoffInspector";
import { HandoffTimeline } from "@/components/HandoffTimeline";
import { RunHeader } from "@/components/RunHeader";
import { TabNav, type TabId } from "@/components/TabNav";
import { OverviewTab } from "@/components/tabs/OverviewTab";
import { DataTab } from "@/components/tabs/DataTab";
import { ArtifactsTab } from "@/components/tabs/ArtifactsTab";
import { ResultsTab } from "@/components/tabs/ResultsTab";
import { ReviewTab } from "@/components/tabs/ReviewTab";
import { ReportTab } from "@/components/tabs/ReportTab";
import { isView, Sidebar, type CatalogState, type View } from "@/components/shell/Sidebar";
import { AskData } from "@/components/workspace/AskData";
import { DataExplorer } from "@/components/workspace/DataExplorer";
import { RunList } from "@/components/workspace/RunList";
import { Governance } from "@/components/ops/Governance";
import { Diagnostics } from "@/components/ops/Diagnostics";
import { AiGateway, RunOriginBlock, type GatewayTab } from "@/components/ops/AiGateway";
import { SignIn } from "@/components/shell/SignIn";
import type { SourcesState } from "@/components/workspace/SourcePicker";
import { askableSource, catalogSource, DEFAULT_SOURCE, sourceLabel } from "@/lib/analytics";
import { API_URL, createRun, getCatalog, getGraph, getHealth, getRun, getSources, listRuns, signOut, streamUrl } from "@/lib/api";
import { onUnauthorized, UnauthorizedError, type AuthCode } from "@/lib/auth";
import { applyEvent, initialView, type RunView } from "@/lib/events";
import type { ExecutionEvent, GraphMeta, Health, RunInfo, RunMode } from "@/lib/types";

type Action =
  | { type: "reset"; meta: GraphMeta; runId: string | null; mode: RunMode | null }
  | { type: "event"; event: ExecutionEvent };

const reducer = (view: RunView, action: Action): RunView =>
  action.type === "reset" ? initialView(action.meta, action.runId, action.mode) : applyEvent(view, action.event);

const TERMINAL = new Set(["run_completed", "run_rejected", "run_failed"]);

/** Where a run opens when the URL names no view: analyses in Ask Data, everything else in Agent Execution. */
const defaultView = (run: RunInfo | null): View => (run && run.mode !== "analytics" ? "ops" : "ask");

/** Canonical URL: `view` is omitted when it is the run's default, so `?run=<id>` deep links keep working. */
function writeUrl(page: View, run: RunInfo | null) {
  const params = new URLSearchParams();
  if (page !== defaultView(run)) params.set("view", page);
  if (run) params.set("run", run.run_id);
  const search = params.toString();
  window.history.replaceState(null, "", search ? `?${search}` : window.location.pathname);
}

/**
 * Operator session gate (ANALYTICS-006 C3): any 401 opens Sign in over the app; a successful sign-in remounts the app,
 * so every read (graph, runs, catalog, stream) is redone with the session cookie.
 */
export default function Page() {
  const [auth, setAuth] = useState<AuthCode | null>(null);
  const [session, setSession] = useState(0);
  useEffect(() => onUnauthorized(setAuth), []);
  const leave = () => { signOut().then(() => setAuth("signed_out"), () => setAuth("signed_out")); };
  return (
    <>
      <ControlPlane key={session} onSignOut={leave} />
      {auth && <SignIn code={auth} onSignedIn={() => { setAuth(null); setSession((n) => n + 1); }} />}
    </>
  );
}

function ControlPlane({ onSignOut }: { onSignOut: () => void }) {
  const [meta, setMeta] = useState<GraphMeta | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [backendError, setBackendError] = useState<string | null>(null);
  const [view, dispatch] = useReducer(reducer, null, () => initialView(null));
  const [selected, setSelected] = useState<string | null>(null);
  const [now, setNow] = useState(0);
  const [busy, setBusy] = useState(false);
  const [runs, setRuns] = useState<RunInfo[] | null>(null); // null: history unavailable, picker hidden
  const [runInfo, setRunInfo] = useState<RunInfo | null>(null); // the static fields (project, dataset) for the open run
  const [tab, setTab] = useState<TabId>("execution"); // Execution is today's unchanged default view
  const [page, setPage] = useState<View | null>(null); // null until the URL (and its run) has been read
  const [catalog, setCatalog] = useState<CatalogState>(null); // always the selected source's catalog
  const [sources, setSources] = useState<SourcesState>(null);
  // Switched by the user, or by opening a run recorded with a listed source; never to a source the server does not list.
  const [selectedSource, setSelectedSource] = useState(DEFAULT_SOURCE);
  const [gatewayTab, setGatewayTab] = useState<GatewayTab>("overview");
  const [focusCall, setFocusCall] = useState<string | null>(null); // Audit narrowed to one call (from a run's origin)
  const sourceRef = useRef(DEFAULT_SOURCE);
  const sourcesRef = useRef<SourcesState>(null);
  const runSourceRef = useRef<string | null>(null); // the open run's recorded source, applied once the source list is known
  const source = useRef<EventSource | null>(null);
  const opening = useRef(0); // latest open/start wins over a slower earlier getRun
  const mounted = useRef(false);
  const listing = useRef(0);
  // Graph metadata per graph kind, each read from /api/graph once; the analytics one only when first needed.
  const graphs = useRef<{ default?: GraphMeta; analytics?: GraphMeta }>({});

  const graphFor = useCallback(async (mode: RunMode | null | undefined): Promise<GraphMeta> => {
    if (mode === "analytics") return (graphs.current.analytics ??= await getGraph("analytics"));
    return (graphs.current.default ??= await getGraph());
  }, []);

  const refreshRuns = useCallback(() => {
    const ticket = ++listing.current;
    listRuns().then(
      (items) => { if (mounted.current && ticket === listing.current) setRuns(items); },
      () => { if (mounted.current && ticket === listing.current) setRuns(null); },
    );
  }, []);

  // Reads the selected source from a ref so this stays stable; a response for a source no longer selected is dropped.
  const refreshCatalog = useCallback(() => {
    const id = sourceRef.current;
    getCatalog(id).then(
      (value) => { if (mounted.current && sourceRef.current === id) setCatalog(value); },
      () => { if (mounted.current && sourceRef.current === id) setCatalog("error"); },
    );
  }, []);

  const selectSource = useCallback((id: string) => {
    sourceRef.current = id;
    setSelectedSource(id);
    setCatalog(null);
    refreshCatalog();
  }, [refreshCatalog]);

  // The open run's source, if the server lists it; otherwise the current selection stays (nothing is claimed).
  const followRunSource = useCallback(() => {
    const recorded = runSourceRef.current;
    const listed = Array.isArray(sourcesRef.current) && sourcesRef.current.some((s) => s.id === recorded);
    if (recorded && listed && recorded !== sourceRef.current) selectSource(recorded);
  }, [selectSource]);

  // Re-read the data-source status on every view change (the first view is covered by the mount effect).
  const seenPage = useRef<View | null>(null);
  useEffect(() => {
    if (page === null) return;
    if (seenPage.current !== null && seenPage.current !== page) refreshCatalog();
    seenPage.current = page;
  }, [page, refreshCatalog]);

  const attach = useCallback((runId: string) => {
    source.current?.close();
    const es = new EventSource(streamUrl(runId), { withCredentials: true }); // the browser reconnects with Last-Event-ID; the reducer dedupes by seq
    source.current = es;
    es.onmessage = (message) => {
      if (!mounted.current || source.current !== es) return;
      const event = JSON.parse(message.data) as ExecutionEvent;
      dispatch({ type: "event", event });
      if (TERMINAL.has(event.event_type)) {
        es.close();
        refreshRuns();
        refreshCatalog(); // a run that just failed on the DB (or worked again) changes the source status
      }
    };
  }, [refreshRuns, refreshCatalog]);

  // Same steps for a page-load restore, a new run and a history pick: reset the view, then replay + follow the stream.
  const show = useCallback(
    (graph: GraphMeta, run: RunInfo | null) => {
      runSourceRef.current = run?.source ?? null;
      followRunSource();
      dispatch({ type: "reset", meta: graph, runId: run?.run_id ?? null, mode: run?.mode ?? null });
      setMeta(graph);
      setRunInfo(run);
      if (run) attach(run.run_id);
    },
    [attach, followRunSource],
  );

  useEffect(() => {
    let cancelled = false;
    mounted.current = true;
    const ticket = ++opening.current;
    refreshRuns();
    refreshCatalog();
    getSources().then(
      (value) => { if (!cancelled) { sourcesRef.current = value; setSources(value); followRunSource(); } },
      () => { if (!cancelled) { sourcesRef.current = "error"; setSources("error"); } },
    );
    const params = new URLSearchParams(window.location.search);
    const urlView = params.get("view");
    const asked = isView(urlView) ? urlView : null;
    (async () => {
      try {
        const [graph, healthInfo] = await Promise.all([graphFor(null), getHealth()]);
        if (cancelled) return;
        setMeta(graph);
        setHealth(healthInfo);
        const runId = params.get("run");
        if (asked || !runId) setPage(asked ?? "ask"); // known without the run: don't wait for its restore
        const run = runId ? await getRun(runId).catch(() => null) : null; // survives a page refresh
        const runGraph = run ? await graphFor(run.mode) : graph;
        if (cancelled || ticket !== opening.current) return;
        if (runId && !run) setBackendError(`Cannot open ${runId}: run not found`);
        show(runGraph, run);
        setPage((current) => current ?? asked ?? defaultView(run)); // a view the user picked meanwhile wins
      } catch (error) {
        if (cancelled) return;
        // A 401 opens Sign in (the shell listens); it is not an unreachable API.
        setBackendError(error instanceof UnauthorizedError ? "Sign in to continue." : `Cannot reach the API at ${API_URL}. Start it: uvicorn datalab.api.app:app`);
        setPage((current) => current ?? asked ?? "ask");
      }
    })();
    return () => {
      cancelled = true;
      mounted.current = false;
      opening.current += 1;
      listing.current += 1;
      source.current?.close();
      source.current = null;
    };
  }, [show, refreshRuns, refreshCatalog, graphFor, followRunSource]);

  useEffect(() => {
    if (view.status !== "running") return;
    const tick = () => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const timer = setInterval(tick, 1000);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [view.status]);

  const start = async (mode: RunMode, config?: string, question?: string, analyticsSource?: string) => {
    if (!meta) return;
    setBusy(true);
    setSelected(null);
    const ticket = ++opening.current;
    try {
      const run = await createRun(mode, config, question, analyticsSource);
      if (!mounted.current) return;
      refreshRuns(); // a superseded POST still created a run, so keep history current
      const graph = await graphFor(run.mode);
      if (!mounted.current || ticket !== opening.current) return;
      show(graph, run);
      writeUrl(page ?? "ask", run);
      setBackendError(null);
      getHealth().then((value) => { if (mounted.current && ticket === opening.current) setHealth(value); }, () => undefined);
    } catch (error) {
      if (mounted.current && ticket === opening.current) setBackendError(error instanceof Error ? error.message : String(error));
    } finally {
      if (mounted.current) setBusy(false);
    }
  };

  /** Replay of a stored run (never createRun). `target` = the view to show it in; default: stay where we are; null: the run's own default view. */
  const openRun = async (runId: string, target?: View | null) => {
    if (!meta) return;
    const ticket = ++opening.current;
    try {
      const run = await getRun(runId);
      const graph = await graphFor(run.mode);
      if (!mounted.current || ticket !== opening.current) return;
      setSelected(null);
      show(graph, run);
      const next = target === null ? defaultView(run) : target ?? page ?? defaultView(run);
      setPage(next);
      writeUrl(next, run);
      setBackendError(null);
    } catch {
      if (mounted.current && ticket === opening.current) setBackendError(`Cannot open ${runId}: run not found`);
    }
  };

  const navigate = (next: View) => {
    setPage(next);
    writeUrl(next, runInfo);
  };

  const auditCall = (callId: string) => {
    setFocusCall(callId);
    setGatewayTab("audit");
    navigate("gateway");
  };
  const origin = <RunOriginBlock run={runInfo} onAudit={auditCall} />;

  // Back to the Ask Data landing: detaches from the open run (nothing is cancelled, deleted or re-run).
  const closeRun = () => {
    opening.current += 1;
    source.current?.close();
    source.current = null;
    show(graphs.current.default ?? meta!, null);
    setPage("ask");
    writeUrl("ask", null);
  };

  // No source = backend default (pg_fixture): only a v0.4 run's "Run again" asks that way. A source the server
  // reports as reserved or unconfigured is never sent.
  const ask = (question: string, analyticsSource?: string) => {
    if (analyticsSource !== undefined && Array.isArray(sources) && sources.some((s) => s.id === analyticsSource) && !askableSource(sources, analyticsSource)) return;
    return start("analytics", undefined, question, analyticsSource);
  };
  const currentSourceLabel = sourceLabel(sources, selectedSource);
  // Defence in depth: a catalog of another source is never shown under the selected one (it reads as loading).
  const shown: CatalogState = catalog && catalog !== "error" && catalogSource(catalog) !== selectedSource ? null : catalog;
  const analyticsRun = (runInfo?.mode ?? view.mode) === "analytics";
  const workspace = (content: ReactNode) => (
    <main className="workspace">
      <div className="workspace__inner">
        {backendError && <div className="banner banner--bad" role="alert">{backendError}</div>}
        {content}
      </div>
    </main>
  );

  return (
    <div className="shell">
      <Sidebar active={page} catalog={shown} sourceLabel={currentSourceLabel} health={health} onNavigate={navigate} onSignOut={onSignOut} />
      {page === null && workspace(<div className="muted">Loading…</div>)}
      {page === "ask" &&
        workspace(
          <>
          {origin}
          <AskData
            view={view}
            run={runInfo}
            meta={meta}
            catalog={shown}
            sources={sources}
            source={selectedSource}
            onSource={selectSource}
            runs={runs}
            now={now}
            busy={busy || !health}
            onAsk={ask}
            onOpen={(id) => openRun(id, "ask")}
            onNavigate={navigate}
            onNew={closeRun}
          />
          </>,
        )}
      {page === "explorer" && workspace(
          <DataExplorer
            key={`${selectedSource}:${JSON.stringify(shown)}`}
            catalog={shown}
            onRefresh={refreshCatalog}
            sources={sources}
            source={selectedSource}
            onSource={selectSource}
          />,
        )}
      {page === "analyses" &&
        workspace(
          <RunList
            key="analyses"
            title="Analyses"
            description="Questions answered by the analytics agents. Opening one replays it; nothing is re-run."
            runs={runs}
            analyticsOnly
            onOpen={(id, ops) => openRun(id, ops ? "ops" : "ask")}
          />,
        )}
      {page === "history" &&
        workspace(
          <RunList
            key="history"
            title="History"
            description="Every run, newest first. Opening one replays its stored events; nothing is re-run."
            runs={runs}
            onOpen={(id, ops) => {
              const run = runs?.find((r) => r.run_id === id);
              openRun(id, ops || run?.mode !== "analytics" ? "ops" : "ask");
            }}
          />,
        )}
      {page === "governance" && workspace(<Governance catalog={shown} sourceLabel={currentSourceLabel} />)}
      {page === "gateway" &&
        workspace(
          <AiGateway
            tab={gatewayTab}
            onTab={(t) => { setGatewayTab(t); if (t !== "audit") setFocusCall(null); }}
            focusCall={focusCall}
            onClearFocus={() => setFocusCall(null)}
            onOpenRun={(id) => openRun(id, null)}
          />,
        )}
      {page === "diagnostics" && workspace(<Diagnostics catalog={shown} onRefreshCatalog={refreshCatalog} />)}
      {page === "ops" && (
        <div className="app">
          <RunHeader
            view={view}
            now={now}
            health={health}
            backendError={backendError}
            busy={busy}
            runs={runs}
            onStart={start}
            onOpen={openRun}
          />
          {analyticsRun && view.runId && (
            <div className="banner">
              This run is an analysis.{" "}
              <button className="link" onClick={() => navigate("ask")}>Open this analysis in Ask Data</button>
            </div>
          )}
          {origin}
          <TabNav active={tab} onSelect={setTab} />
          {tab === "execution" && (
            <>
              <main className="main">
                <div className="canvas">
                  {meta ? (
                    <ExecutionGraph meta={meta} view={view} now={now} selected={selected} onSelect={setSelected} />
                  ) : (
                    <div className="muted center">{backendError ? "Graph unavailable" : "Loading graph…"}</div>
                  )}
                </div>
                {meta && selected && (meta.edges.some((e) => e.id === selected) ? (
                  <HandoffInspector
                    edgeId={selected}
                    meta={meta}
                    view={view}
                    onSelect={setSelected}
                    onClose={() => setSelected(null)}
                  />
                ) : (
                  <AgentDetails
                    nodeId={selected}
                    meta={meta}
                    view={view}
                    now={now}
                    onSelect={setSelected}
                    onClose={() => setSelected(null)}
                  />
                ))}
              </main>
              {meta && <ActivityFeed events={view.events} meta={meta} />}
            </>
          )}
          {tab === "overview" && meta && <OverviewTab key={view.runId ?? "none"} meta={meta} view={view} run={runInfo} now={now} />}
          {tab === "data" && <DataTab key={view.runId ?? "none"} view={view} run={runInfo} />}
          {tab === "collaboration" && meta && <HandoffTimeline key={view.runId ?? "none"} view={view} meta={meta} />}
          {tab === "artifacts" && <ArtifactsTab key={view.runId ?? "none"} view={view} />}
          {tab === "results" && <ResultsTab key={view.runId ?? "none"} view={view} run={runInfo} now={now} />}
          {tab === "review" && <ReviewTab key={view.runId ?? "none"} view={view} />}
          {tab === "report" && <ReportTab key={view.runId ?? "none"} view={view} />}
        </div>
      )}
    </div>
  );
}
