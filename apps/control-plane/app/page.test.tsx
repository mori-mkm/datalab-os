// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ControlPlane from "./page";
import * as api from "@/lib/api";
import { analyticsCatalog, analyticsSources, commerceCatalog, meta } from "@/lib/fixtures";
import type { RunInfo } from "@/lib/types";
import { reportUnauthorized, UnauthorizedError } from "@/lib/auth";

vi.mock("@/lib/api", () => ({
  API_URL: "http://test", getGraph: vi.fn(), getHealth: vi.fn(), listRuns: vi.fn(),
  getRun: vi.fn(), createRun: vi.fn(), getCatalog: vi.fn(), getSources: vi.fn(), getArtifact: vi.fn(), streamUrl: (id: string) => `/api/runs/${id}/stream`,
  signIn: vi.fn(), signOut: vi.fn(), getGatewayOverview: vi.fn(), getGatewayAudit: vi.fn(), getGatewayTools: vi.fn(), callGatewayTool: vi.fn(),
}));
vi.mock("@/components/graph/ExecutionGraph", () => ({ ExecutionGraph: () => <div>Execution graph</div> }));
vi.mock("@/components/ActivityFeed", () => ({ ActivityFeed: () => null }));
vi.mock("@/components/AgentDetails", () => ({ AgentDetails: () => null }));

const a: RunInfo = { run_id: "run_20260102_120000_ab12", mode: "demo", project_name: "A", status: "completed" };
const b: RunInfo = { run_id: "run_20260101_120000_cd34", mode: "real", project_name: "B", status: "error", dataset: "sales.csv", error: "interrupted", created_at: "2026-01-01T12:00:00Z" };
class FakeSource {
  static instances: FakeSource[] = [];
  onmessage: ((message: { data: string }) => void) | null = null;
  close = vi.fn();
  constructor(public url: string, public init?: EventSourceInit) { FakeSource.instances.push(this); }
  terminal() {
    this.onmessage?.({ data: JSON.stringify({ seq: 1, event_id: "evt_0001", run_id: b.run_id, event_type: "run_failed", status: "error", timestamp: "2026-01-01T12:01:00Z", data: {} }) });
  }
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const ready = () => waitFor(() => expect((screen.getByRole("button", { name: "Run demo" }) as HTMLButtonElement).disabled).toBe(false));
const pick = (run: RunInfo) => fireEvent.change(screen.getByRole("combobox", { name: "Past runs" }), { target: { value: run.run_id } });

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState(null, "", "/?view=ops"); // the run-control tests below live in Agent Execution
  FakeSource.instances = [];
  vi.stubGlobal("EventSource", FakeSource);
  vi.mocked(api.getGraph).mockResolvedValue(meta);
  vi.mocked(api.getHealth).mockResolvedValue({ status: "ok", llm: { available: false, mode: "off", model: "none" } });
  vi.mocked(api.listRuns).mockResolvedValue([a, b]);
  vi.mocked(api.getRun).mockImplementation(async (id) => id === a.run_id ? a : b);
  vi.mocked(api.createRun).mockResolvedValue(a);
  vi.mocked(api.getCatalog).mockImplementation(async (source) => (source === "pg_commerce" ? commerceCatalog() : analyticsCatalog()) as never);
  vi.mocked(api.getSources).mockResolvedValue(analyticsSources() as never);
  vi.mocked(api.getArtifact).mockRejectedValue(new Error("none"));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("history interaction", () => {
  it("preserves newest-first order, labels and tooltip; opens, replays, closes and refreshes", async () => {
    render(<ControlPlane />);
    await ready();
    const options = screen.getAllByRole("option") as HTMLOptionElement[];
    expect(options.slice(1).map((option) => option.value)).toEqual([a.run_id, b.run_id]);
    expect(options[2].textContent).toContain("#cd34 · real sales.csv · error");
    expect(options[2].textContent).toContain(new Date(b.created_at!).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hour12: false }));
    expect(options[2].title).toContain("interrupted");
    pick(a);
    await waitFor(() => expect(FakeSource.instances).toHaveLength(1));
    pick(b);
    await waitFor(() => expect(window.location.search).toBe(`?run=${b.run_id}`));
    expect(FakeSource.instances[0].close).toHaveBeenCalledOnce();
    const stream = FakeSource.instances[1];
    await act(async () => stream.terminal());
    expect(screen.getByText("ERROR")).toBeTruthy();
    expect(stream.close).toHaveBeenCalledOnce();
    expect(api.listRuns).toHaveBeenCalledTimes(2);
    expect(api.createRun).not.toHaveBeenCalled();
  });

  it("restores the run from the URL and closes the stream on unmount", async () => {
    window.history.replaceState(null, "", `?run=${b.run_id}`);
    const view = render(<ControlPlane />);
    await waitFor(() => expect(FakeSource.instances).toHaveLength(1));
    expect(api.getRun).toHaveBeenCalledWith(b.run_id);
    expect(FakeSource.instances[0].url).toContain(b.run_id);
    view.unmount();
    expect(FakeSource.instances[0].close).toHaveBeenCalledOnce();
  });

  it.each(["empty", "unavailable"])("keeps run buttons usable when history is %s", async (state) => {
    if (state === "empty") vi.mocked(api.listRuns).mockResolvedValue([]);
    else vi.mocked(api.listRuns).mockRejectedValue(new Error("offline"));
    render(<ControlPlane />);
    await ready();
    expect(screen.queryByRole("combobox")).toBeNull();
    if (state === "empty") expect(screen.getByText("No past runs")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Run demo" }));
    await waitFor(() => expect(FakeSource.instances).toHaveLength(1));
  });

  it("reports an unknown run without breaking the buttons", async () => {
    vi.mocked(api.getRun).mockRejectedValue(new Error("404"));
    render(<ControlPlane />);
    await ready();
    pick(b);
    expect(await screen.findByText(`Cannot open ${b.run_id}: run not found`)).toBeTruthy();
    expect(FakeSource.instances).toHaveLength(0);
    await ready();
  });

  it("reports an unavailable backend", async () => {
    vi.mocked(api.getGraph).mockRejectedValue(new Error("offline"));
    render(<ControlPlane />);
    expect(await screen.findByText(/Cannot reach the API/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Run demo" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("latest user action wins", () => {
  it.each(["resolve", "reject"] as const)("a pending start cannot override a later selection on %s", async (outcome) => {
    const post = deferred<RunInfo>();
    vi.mocked(api.createRun).mockReturnValue(post.promise);
    render(<ControlPlane />);
    await ready();
    fireEvent.click(screen.getByRole("button", { name: "Run demo" }));
    pick(b);
    await waitFor(() => expect(window.location.search).toBe(`?run=${b.run_id}`));
    await act(async () => { if (outcome === "resolve") post.resolve(a); else post.reject(new Error("late error")); });
    expect(window.location.search).toBe(`?run=${b.run_id}`);
    expect(FakeSource.instances).toHaveLength(1);
    expect(screen.queryByText("late error")).toBeNull();
    await ready();
  });

  it("a pending historical GET cannot override a later start", async () => {
    const get = deferred<RunInfo>();
    vi.mocked(api.getRun).mockReturnValue(get.promise);
    render(<ControlPlane />);
    await ready();
    pick(b);
    fireEvent.click(screen.getByRole("button", { name: "Run demo" }));
    await waitFor(() => expect(window.location.search).toBe(`?run=${a.run_id}`));
    await act(async () => get.resolve(b));
    expect(window.location.search).toBe(`?run=${a.run_id}`);
    expect(FakeSource.instances).toHaveLength(1);
  });

  it.each(["select", "unmount"])("pending URL restore is invalidated by %s", async (action) => {
    const get = deferred<RunInfo>();
    window.history.replaceState(null, "", `?view=ops&run=${a.run_id}`); // explicit view: the page is known before the run loads
    vi.mocked(api.getRun).mockImplementation((id) => id === a.run_id ? get.promise : Promise.resolve(b));
    const view = render(<ControlPlane />);
    await ready();
    if (action === "unmount") view.unmount();
    else {
      pick(b);
      await waitFor(() => expect(window.location.search).toBe(`?run=${b.run_id}`));
    }
    await act(async () => get.resolve(a));
    expect(FakeSource.instances).toHaveLength(action === "unmount" ? 0 : 1);
    if (action === "select") expect(window.location.search).toBe(`?run=${b.run_id}`);
  });
});

describe("views and deep links", () => {
  const q: RunInfo = { run_id: "run_20260103_120000_ef56", mode: "analytics", project_name: "analytics", status: "completed", question: "fixture question" };
  const heading = (name: string) => screen.findByRole("heading", { name });
  beforeEach(() => {
    vi.mocked(api.listRuns).mockResolvedValue([q, a, b]);
    vi.mocked(api.getRun).mockImplementation(async (id) => [q, a, b].find((r) => r.run_id === id)!);
  });

  it("lands on Ask Data with no URL state", async () => {
    window.history.replaceState(null, "", "/");
    render(<ControlPlane />);
    expect(await heading("What would you like to analyze?")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Ask Data" }).getAttribute("aria-current")).toBe("page");
    expect(screen.queryByRole("button", { name: "Run demo" })).toBeNull();
  });

  it("?run=<analytics> without view opens Ask Data; ?run=<other> opens Agent Execution", async () => {
    window.history.replaceState(null, "", `?run=${q.run_id}`);
    const first = render(<ControlPlane />);
    expect(await heading("fixture question")).toBeTruthy();
    first.unmount();
    window.history.replaceState(null, "", `?run=${a.run_id}`);
    render(<ControlPlane />);
    await ready();
    expect(window.location.search).toBe(`?run=${a.run_id}`);
  });

  it("?view= wins and navigation keeps the URL in sync with the open run", async () => {
    window.history.replaceState(null, "", `?view=governance&run=${a.run_id}`);
    render(<ControlPlane />);
    expect(await heading("Governance")).toBeTruthy();
    await waitFor(() => expect(FakeSource.instances).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Data Explorer" }));
    expect(window.location.search).toBe(`?view=explorer&run=${a.run_id}`);
    fireEvent.click(screen.getByRole("button", { name: "Agent Execution" }));
    expect(window.location.search).toBe(`?run=${a.run_id}`);
    expect(screen.getByRole("button", { name: "Agent Execution" }).getAttribute("aria-current")).toBe("page");
  });

  it("re-reads the data-source status on view change, so a DB that went down is not shown as Connected", async () => {
    window.history.replaceState(null, "", "/");
    render(<ControlPlane />);
    expect(await heading("What would you like to analyze?")).toBeTruthy();
    await waitFor(() => expect(api.getCatalog).toHaveBeenCalledTimes(1));
    vi.mocked(api.getCatalog).mockResolvedValue({ ...commerceCatalog(false), error: "unavailable" } as never); // same source as selected (pg_commerce)
    fireEvent.click(screen.getByRole("button", { name: "Diagnostics" }));
    await waitFor(() => expect(api.getCatalog).toHaveBeenCalledTimes(2));
    expect((await screen.findAllByText(/Unavailable/)).length).toBeGreaterThan(0);
  });

  it("History reopens an analysis in Ask Data by replay, never createRun", async () => {
    window.history.replaceState(null, "", "?view=history");
    render(<ControlPlane />);
    expect(await heading("History")).toBeTruthy();
    const rows = await screen.findAllByRole("button", { name: "Open" });
    fireEvent.click(rows[0]);
    expect(await heading("fixture question")).toBeTruthy();
    expect(window.location.search).toBe(`?run=${q.run_id}`);
    expect(FakeSource.instances).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "View agent execution" }));
    expect(window.location.search).toBe(`?view=ops&run=${q.run_id}`);
    expect(screen.getByText("Open this analysis in Ask Data")).toBeTruthy();
    expect(api.createRun).not.toHaveBeenCalled();
  });

  it("asking from the landing creates one analytics run and stays in Ask Data", async () => {
    window.history.replaceState(null, "", "/");
    vi.mocked(api.createRun).mockResolvedValue(q);
    render(<ControlPlane />);
    expect(api.getCatalog).toHaveBeenCalledWith("pg_commerce"); // default source
    fireEvent.click(await screen.findByText("sq total one"));
    await waitFor(() => expect(api.createRun).toHaveBeenCalledWith("analytics", undefined, "sq total one", "pg_commerce"));
    await waitFor(() => expect(window.location.search).toBe(`?run=${q.run_id}`));
    fireEvent.click(screen.getByRole("button", { name: "← New analysis" }));
    expect(await heading("What would you like to analyze?")).toBeTruthy();
    expect(window.location.search).toBe("");
  });

  it.each([
    ["deep link", (r: RunInfo) => { window.history.replaceState(null, "", `?run=${r.run_id}`); }],
    ["history", () => { window.history.replaceState(null, "", "?view=history"); }],
  ] as const)("opening a run by %s selects its recorded source when listed", async (how, setup) => {
    const u: RunInfo = { ...q, run_id: "run_20260104_120000_aa11", source: "uc_commerce" };
    vi.mocked(api.listRuns).mockResolvedValue([u, q]);
    vi.mocked(api.getRun).mockImplementation(async (id) => [u, q].find((r) => r.run_id === id)!);
    setup(u);
    render(<ControlPlane />);
    if (how === "history") fireEvent.click((await screen.findAllByRole("button", { name: "Open" }))[0]);
    await waitFor(() => expect(api.getCatalog).toHaveBeenLastCalledWith("uc_commerce"));
    expect(await screen.findByRole("button", { name: /^Reserved Catalog \(v0.6\):/ })).toBeTruthy(); // sidebar card follows the run
    expect(screen.queryByText(/Profile p_commerce/)).toBeNull();
  });

  it("a run whose source is not listed keeps the current selection (nothing claimed)", async () => {
    const u: RunInfo = { ...q, source: "unlisted_src" };
    vi.mocked(api.getRun).mockResolvedValue(u);
    window.history.replaceState(null, "", `?run=${u.run_id}`);
    render(<ControlPlane />);
    expect(await heading("fixture question")).toBeTruthy();
    expect(api.getCatalog).not.toHaveBeenCalledWith("unlisted_src");
    expect(api.getCatalog).toHaveBeenLastCalledWith("pg_commerce");
  });

  it("switching the source re-reads that source's catalog and asks with it; an unconfigured one is never sent", async () => {
    window.history.replaceState(null, "", "/");
    vi.mocked(api.getSources).mockResolvedValue(analyticsSources(false) as never);
    vi.mocked(api.createRun).mockResolvedValue(q);
    render(<ControlPlane />);
    expect(await screen.findByText("Source not configured")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "typed" } });
    expect((screen.getByRole("button", { name: "Analyze" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByRole("combobox", { name: "Data source" }), { target: { value: "pg_fixture" } });
    await waitFor(() => expect(api.getCatalog).toHaveBeenLastCalledWith("pg_fixture"));
    fireEvent.click(await screen.findByText("example one"));
    await waitFor(() => expect(api.createRun).toHaveBeenCalledWith("analytics", undefined, "example one", "pg_fixture"));
    expect(api.createRun).toHaveBeenCalledTimes(1);
  });
});

describe("operator session and MCP origin (ANALYTICS-006)", () => {
  it("a 401 opens Sign in; the token is posted once, the field cleared, and the app reloads with the cookie", async () => {
    window.history.replaceState(null, "", "/");
    vi.mocked(api.getGraph).mockImplementationOnce(async () => {
      await null; // like fetch: the 401 arrives after the commit (the shell has subscribed by then)
      reportUnauthorized("token_expired");
      throw new UnauthorizedError("token_expired", "/api/graph");
    });
    vi.mocked(api.signIn).mockResolvedValueOnce("unauthenticated").mockResolvedValueOnce("operator_only").mockResolvedValueOnce(null);
    render(<ControlPlane />);
    expect(await screen.findByRole("dialog", { name: "Sign in" })).toBeTruthy();
    expect(screen.getByText(/session or token expired/)).toBeTruthy();
    expect(screen.queryByText(/Cannot reach the API/)).toBeNull();
    const field = screen.getByLabelText("Operator token") as HTMLInputElement;
    fireEvent.change(field, { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/Token not accepted/)).toBeTruthy();
    expect(field.value).toBe("");
    fireEvent.change(field, { target: { value: "agent-token" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText(/That is an agent token/)).toBeTruthy();
    fireEvent.change(field, { target: { value: "s3cret" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(api.signIn).toHaveBeenLastCalledWith("s3cret");
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
    await waitFor(() => expect(api.getGraph).toHaveBeenCalledTimes(2)); // remounted: every read redone with the session
  });

  it("Sign out ends the session and shows Sign in", async () => {
    vi.mocked(api.signOut).mockResolvedValue(undefined);
    render(<ControlPlane />);
    await ready();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("dialog", { name: "Sign in" })).toBeTruthy();
    expect(api.signOut).toHaveBeenCalledOnce();
  });

  it("the stream is opened with credentials; an MCP run shows its origin and links to its audit, which links back", async () => {
    const m: RunInfo = { ...a, run_id: "run_20260104_120000_mc01", origin: { channel: "mcp", principal: "bot_z", client: "cli", tool: "tool_z", call_id: "call_z", correlation_id: "corr_z" } };
    vi.mocked(api.getRun).mockResolvedValue(m);
    vi.mocked(api.getGatewayOverview).mockResolvedValue({});
    vi.mocked(api.getGatewayAudit).mockResolvedValue([{ call_id: "call_z", principal: "bot_z", tool: "tool_z", decision: "allow", run_id: m.run_id }]);
    window.history.replaceState(null, "", `?run=${m.run_id}`);
    render(<ControlPlane />);
    await waitFor(() => expect(FakeSource.instances).toHaveLength(1));
    expect(FakeSource.instances[0].init).toEqual({ withCredentials: true });
    expect(await screen.findByText("Origin: MCP")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open in Audit" }));
    expect(await screen.findByRole("heading", { name: "AI Gateway" })).toBeTruthy();
    expect(window.location.search).toBe(`?view=gateway&run=${m.run_id}`);
    fireEvent.click(await screen.findByRole("button", { name: m.run_id }));
    await waitFor(() => expect(window.location.search).toBe(`?run=${m.run_id}`)); // back in the run's own view
    expect(api.createRun).not.toHaveBeenCalled();
  });
});
