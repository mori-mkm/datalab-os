// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AiGateway, RunOriginBlock, type GatewayTab } from "./AiGateway";
import * as api from "@/lib/api";
import type { AuditRecord, GatewayOverview } from "@/lib/types";

vi.mock("@/lib/api", () => ({ getGatewayOverview: vi.fn(), getGatewayAudit: vi.fn(), getGatewayTools: vi.fn(), callGatewayTool: vi.fn() }));

// Invented names on purpose: nothing about the real principals, tools or servers is hardcoded in the UI.
const overview: GatewayOverview = {
  stats: { calls: 7, allowed: 5, denied: 2, errors: 1, p50_ms: 12, p95_ms: null, principals_observed: ["bot_a"] },
  servers: [{ name: "srv-x", protocol: "proto-9", transport: "pipe", availability: "up-ish", capabilities: ["tools"], connection: '{"cmd":"run-x"}' }],
  tools: [{ name: "tool_q", title: "Tool Q", status: "active", operation: "read_metadata", risk: "low", sources: ["src_1"], limits: { rpm: 3 }, timeout_s: 4, allowed_principals: ["bot_a", "bot_b"] }],
  principals: [
    { id: "bot_a", kind: "agent", auth: "bearer", tools: ["tool_q"], sources: ["src_1"], run_scope: "own", token_state: "valid" },
    { id: "bot_b", kind: "agent", auth: "bearer", tools: [], sources: [], run_scope: "none", token_state: "missing" },
  ],
  policies: [{ principal: "bot_a", rule: "allowlist", allowed: 5, denied: 2 }],
  models: { providers: [{ name: "prov-1", state: "configured", models: [{ name: "m-1", state: "experimental" }, { name: "m-2", state: "unavailable" }] }] },
  unity_gateway: { state: "PREPARED", detail: "needs a reachable endpoint" },
};
const audit: AuditRecord[] = [
  { call_id: "call_1", ts: "2026-01-01T00:00:00Z", correlation_id: "corr_1", principal: "bot_a", client: "cli-z", tool: "tool_q", decision: "allow", reason: "policy", status: "ok", duration_ms: 9, run_id: "run_x1" },
  { call_id: "call_2", ts: "2026-01-01T00:01:00Z", correlation_id: "corr_2", principal: null, client: null, tool: "tool_q", decision: "deny", reason: "unauthenticated", status: "denied", duration_ms: 1, run_id: null },
];

const mount = (tab: GatewayTab, extra: Partial<Parameters<typeof AiGateway>[0]> = {}) => {
  const props = { tab, onTab: vi.fn(), focusCall: null, onClearFocus: vi.fn(), onOpenRun: vi.fn(), ...extra };
  render(<AiGateway {...props} />);
  return props;
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.mocked(api.getGatewayOverview).mockResolvedValue(overview);
  vi.mocked(api.getGatewayAudit).mockResolvedValue(audit);
  vi.mocked(api.getGatewayTools).mockResolvedValue(overview.tools!);
});
afterEach(cleanup);

describe("AI Gateway sections", () => {
  it("Overview: stats as served, missing values 'not reported', Unity Gateway distinct and verbatim", async () => {
    mount("overview");
    expect(await screen.findByText("DataLab AI Gateway (local)")).toBeTruthy();
    expect(screen.getByText("12 ms / not reported")).toBeTruthy();
    expect(screen.getByText("Databricks Unity Gateway (official, managed)")).toBeTruthy();
    expect(screen.getByText("PREPARED")).toBeTruthy();
    expect(screen.getByText("needs a reachable endpoint")).toBeTruthy();
  });

  it("Overview: zero calls is an empty state, never zeros shown as activity; missing Unity state is 'not reported'", async () => {
    vi.mocked(api.getGatewayOverview).mockResolvedValue({ stats: { calls: 0, allowed: 0, denied: 0 } });
    const { container } = render(<AiGateway tab="overview" onTab={vi.fn()} focusCall={null} onClearFocus={vi.fn()} onOpenRun={vi.fn()} />);
    expect(await screen.findByText("No calls recorded yet.")).toBeTruthy();
    expect(container.querySelector("[data-stats]")).toBeNull();
    expect(container.querySelector("[data-unity-state]")!.textContent).toBe("not reported");
  });

  it("MCP Servers, Tools, Identities, Models and Policies render the served values", async () => {
    mount("servers");
    expect(await screen.findByText("srv-x")).toBeTruthy();
    expect(screen.getByText('{"cmd":"run-x"}')).toBeTruthy();
    expect(screen.getByText("proto-9")).toBeTruthy();
    cleanup();
    mount("tools");
    expect(await screen.findByText("bot_a, bot_b")).toBeTruthy();
    cleanup();
    mount("identities");
    expect(await screen.findByText("missing")).toBeTruthy();
    expect(screen.getByText("yes")).toBeTruthy(); // bot_a observed
    expect(screen.getByText("no calls recorded yet")).toBeTruthy(); // bot_b not
    cleanup();
    const { container } = render(<AiGateway tab="models" onTab={vi.fn()} focusCall={null} onClearFocus={vi.fn()} onOpenRun={vi.fn()} />);
    await screen.findByText("m-1");
    expect([...container.querySelectorAll("[data-state]")].map((n) => n.textContent)).toEqual(["configured", "experimental", "unavailable"]);
    cleanup();
    mount("policies");
    expect(await screen.findByText("allowlist")).toBeTruthy();
  });

  it("tolerates the other served shapes: server state/command, principals_observed as a count (observed from the audit)", async () => {
    vi.mocked(api.getGatewayOverview).mockResolvedValue({
      ...overview, stats: { ...overview.stats, principals_observed: 1 }, servers: [{ name: "srv-y", state: "registered", command: "run-y --stdio" }],
    });
    mount("servers");
    expect(await screen.findByText("run-y --stdio")).toBeTruthy();
    expect(screen.getByText("registered")).toBeTruthy();
    cleanup();
    const { container } = render(<AiGateway tab="identities" onTab={vi.fn()} focusCall={null} onClearFocus={vi.fn()} onOpenRun={vi.fn()} />);
    await waitFor(() => expect(container.querySelector('[data-principal="bot_a"] td:last-child')!.textContent).toBe("yes"));
    expect(container.querySelector('[data-principal="bot_b"] td:last-child')!.textContent).toBe("no calls recorded yet");
  });

  it("empty overview lists say so", async () => {
    vi.mocked(api.getGatewayOverview).mockResolvedValue({});
    mount("servers");
    expect(await screen.findByText("No MCP server reported.")).toBeTruthy();
  });

  it("Audit: rows as served, unauthenticated principal, run link opens the run; filters re-query", async () => {
    const props = mount("audit");
    expect(await screen.findByText("corr_1")).toBeTruthy();
    expect(screen.getByText("unauthenticated", { selector: "td.mono" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "run_x1" }));
    expect(props.onOpenRun).toHaveBeenCalledWith("run_x1");
    fireEvent.change(screen.getByRole("combobox", { name: "Decision" }), { target: { value: "deny" } });
    await waitFor(() => expect(api.getGatewayAudit).toHaveBeenLastCalledWith({ principal: "", tool: "", decision: "deny" }));
  });

  it("Audit: focused on one call, and an empty audit says 'no calls recorded yet'", async () => {
    const { container } = render(<AiGateway tab="audit" onTab={vi.fn()} focusCall="call_2" onClearFocus={vi.fn()} onOpenRun={vi.fn()} />);
    await screen.findByText("corr_2");
    expect(container.querySelectorAll("[data-call]")).toHaveLength(1);
    cleanup();
    vi.mocked(api.getGatewayAudit).mockResolvedValue([]);
    mount("audit");
    expect(await screen.findByText("No calls recorded yet.")).toBeTruthy();
  });

  it("Tool Playground: form from input_schema, typed arguments, envelope with run link", async () => {
    vi.mocked(api.getGatewayTools).mockResolvedValue([{
      name: "tool_r", input_schema: { type: "object", properties: { q: { type: "string" }, n: { type: "integer" }, f: { enum: ["a", "b"] } }, required: ["q"] },
    }]);
    vi.mocked(api.callGatewayTool).mockResolvedValue({ call_id: "call_9", decision: "deny", ok: false, status: "denied", error: { code: "access_denied", message: "no" }, run_id: "run_y" });
    const props = mount("playground");
    fireEvent.change(await screen.findByRole("combobox", { name: "Tool" }), { target: { value: "tool_r" } });
    fireEvent.change(screen.getByRole("textbox", { name: "q" }), { target: { value: "hello" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "n" }), { target: { value: "3" } });
    fireEvent.change(screen.getByRole("combobox", { name: "f" }), { target: { value: "b" } });
    fireEvent.click(screen.getByRole("button", { name: "Call tool_r" }));
    expect(await screen.findByText("access_denied: no")).toBeTruthy();
    expect(api.callGatewayTool).toHaveBeenCalledWith("tool_r", { q: "hello", n: 3, f: "b" });
    fireEvent.click(screen.getByRole("button", { name: "run_y" }));
    expect(props.onOpenRun).toHaveBeenCalledWith("run_y");
  });
});

describe("RunOriginBlock", () => {
  it("shows MCP origin and links to the audit of that call; nothing for UI or pre-v0.7 runs", () => {
    const onAudit = vi.fn();
    const base = { run_id: "run_1", mode: "analytics" as const, project_name: "p", status: "completed" as const };
    const { container } = render(<RunOriginBlock run={{ ...base, origin: { channel: "mcp", principal: "bot_a", client: "cli-z", tool: "tool_q", call_id: "call_1", correlation_id: "corr_1" } }} onAudit={onAudit} />);
    expect(container.textContent).toContain("Origin: MCP");
    expect(container.textContent).toContain("bot_a");
    expect(container.textContent).toContain("corr_1");
    expect(container.textContent).toContain("gateway decision allow");
    expect(container.textContent).toContain("run run_1");
    cleanup();
    const pg = render(<RunOriginBlock run={{ ...base, origin: { channel: "playground", principal: "op_x", tool: "tool_q", call_id: "call_2" } }} onAudit={onAudit} />);
    expect(pg.container.textContent).toContain("Origin: Tool Playground (gateway)");
    expect(pg.container.textContent).not.toContain("Origin: MCP");
    cleanup();
    render(<RunOriginBlock run={{ ...base, origin: { channel: "mcp", principal: "bot_a", client: "cli-z", tool: "tool_q", call_id: "call_1", correlation_id: "corr_1" } }} onAudit={onAudit} />);
    fireEvent.click(screen.getByRole("button", { name: "Open in Audit" }));
    expect(onAudit).toHaveBeenCalledWith("call_1");
    cleanup();
    for (const run of [{ ...base, origin: { channel: "ui" } }, { ...base, origin: null }, base]) {
      const view = render(<RunOriginBlock run={run} onAudit={onAudit} />);
      expect(view.container.innerHTML).toBe("");
      view.unmount();
    }
  });
});
