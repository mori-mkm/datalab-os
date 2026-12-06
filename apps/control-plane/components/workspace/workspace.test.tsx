// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AskData } from "./AskData";
import { DataExplorer } from "./DataExplorer";
import { RunList } from "./RunList";
import { Governance } from "@/components/ops/Governance";
import * as api from "@/lib/api";
import { applyEvent, initialView } from "@/lib/events";
import { analyticsCatalog, analyticsSources, ev, meta, resetSeq, started } from "@/lib/fixtures";
import type { AnalyticsCatalog, AnalyticsSource, RunInfo } from "@/lib/types";

vi.mock("@/lib/api", () => ({ getArtifact: vi.fn(), getPreview: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  resetSeq();
});

const catalog = analyticsCatalog() as AnalyticsCatalog;
const down = analyticsCatalog(false) as AnalyticsCatalog;
const runs: RunInfo[] = [
  { run_id: "r_an", mode: "analytics", project_name: "analytics", status: "completed", question: "fixture question", analytics_outcome: "answered", review_verdict: "APPROVED" },
  { run_id: "r_ds", mode: "real", project_name: "proj", dataset: "d.csv", status: "completed" },
  { run_id: "r_demo", mode: "demo", project_name: "demo proj", status: "error", error: "x" },
];
const noop = () => undefined;
const sources = analyticsSources() as AnalyticsSource[];
const askProps = { meta, catalog, runs, sources, source: "pg_fixture", onSource: noop, now: 0, busy: false, onAsk: noop, onOpen: noop, onNavigate: noop, onNew: noop };

describe("AskData", () => {
  it("landing: suggestion cards submit; typed question is trimmed; recent analyses open", () => {
    const onAsk = vi.fn();
    const onOpen = vi.fn();
    render(<AskData {...askProps} view={initialView(meta)} run={null} onAsk={onAsk} onOpen={onOpen} />);
    expect(screen.getByRole("heading", { name: "What would you like to analyze?" })).toBeTruthy();
    fireEvent.click(screen.getByText("example two"));
    expect(onAsk).toHaveBeenLastCalledWith("example two", "pg_fixture");
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "  my question  " } });
    fireEvent.click(screen.getByRole("button", { name: "Analyze" }));
    expect(onAsk).toHaveBeenLastCalledWith("my question", "pg_fixture");
    fireEvent.click(screen.getByText("fixture question"));
    expect(onOpen).toHaveBeenCalledWith("r_an");
    expect(screen.getByText("Metric fixture")).toBeTruthy();
  });

  it("a non-analytics run open in the shell still shows the landing (no artifact fetch)", () => {
    const view = [ev("run_started", null, { data: { mode: "demo" } })].reduce(applyEvent, initialView(meta, "r_demo", "demo"));
    render(<AskData {...askProps} view={view} run={runs[2]} />);
    expect(screen.getByRole("heading", { name: "What would you like to analyze?" })).toBeTruthy();
    expect(api.getArtifact).not.toHaveBeenCalled();
  });

  it("running: steps are the served graph's executable nodes with live status and message", () => {
    const view = [ev("run_started", null, { data: { mode: "analytics" } }), started("alpha.boss")].reduce(applyEvent, initialView(meta, "r_an", "analytics"));
    render(<AskData {...askProps} view={view} run={{ ...runs[0], status: "running" }} />);
    expect(screen.getByText("Alpha Boss")).toBeTruthy();
    expect(screen.getByText("alpha.boss started")).toBeTruthy();
    expect(screen.getByText("Audit")).toBeTruthy();
    expect(screen.queryByText("Alpha Dept")).toBeNull(); // containers are not steps
    expect(screen.getByText("role_fixture")).toBeTruthy();
  });
});

describe("RunList", () => {
  it("History filters by type and reopens without creating runs", () => {
    const onOpen = vi.fn();
    render(<RunList title="History" description="" runs={runs} onOpen={onOpen} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Data Science" }));
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.getByText("proj · d.csv")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Demo" }));
    expect(screen.getByText("Error")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Analytics" }));
    expect(screen.getByText("Approved")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    expect(onOpen).toHaveBeenLastCalledWith("r_an");
    fireEvent.click(screen.getByRole("button", { name: "Agent execution" }));
    expect(onOpen).toHaveBeenLastCalledWith("r_an", true);
  });

  it("Analyses shows analytics runs only, without filters", () => {
    render(<RunList title="Analyses" description="" runs={runs} analyticsOnly onOpen={noop} />);
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "All" })).toBeNull();
  });
});

describe("DataExplorer", () => {
  it("offers Preview only for preview:true resources and shows the read-only footer", async () => {
    vi.mocked(api.getPreview).mockResolvedValue({
      resource: "s.v1", available: true, error: null, columns: ["code"], rows: [{ code: "K9" }], row_count: 1, truncated: false, sql: "SELECT", current_user: "role_fixture",
    });
    render(<DataExplorer catalog={catalog} onRefresh={noop} />);
    expect(screen.getAllByRole("button", { name: "Preview" })).toHaveLength(1);
    expect(screen.getByText("Preview not enabled for this resource")).toBeTruthy();
    expect(screen.getByText("Used by metric Metric fixture")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("K9")).toBeTruthy();
    expect(api.getPreview).toHaveBeenCalledExactlyOnceWith("s.v1", undefined); // fixture catalog: today's request
    expect(screen.getByText(/20-row limit · read-only · as/)).toBeTruthy();
  });

  it("DB unavailable: clear state, no resources, no preview", () => {
    render(<DataExplorer catalog={down} onRefresh={noop} />);
    expect(screen.getByText("Database unavailable")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
    expect(screen.queryByText("s.v1")).toBeNull();
  });
});

describe("Governance", () => {
  it("renders configured, observed, enforced and not-verified as four groups", () => {
    render(<Governance catalog={catalog} />);
    for (const name of ["Configured policy", "Observed now", "Checked live in the restricted session", "Not verified / limitations"]) {
      expect(screen.getByRole("region", { name })).toBeTruthy();
    }
    expect(screen.getByText("enf_fixture")).toBeTruthy();
    expect(screen.getByText("9s")).toBeTruthy();
  });

  it("never shows anything as enforced or observed when the DB is down", async () => {
    render(<Governance catalog={down} />);
    await waitFor(() => expect(screen.getByText(/nothing is shown as enforced/)).toBeTruthy());
    expect(screen.getByText(/Not observed/)).toBeTruthy();
    expect(screen.queryByText("enf_fixture")).toBeNull();
  });
});
