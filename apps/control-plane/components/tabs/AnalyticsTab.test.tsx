// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnalyticsTab } from "./AnalyticsTab";
import * as api from "@/lib/api";
import { applyEvent, initialView } from "@/lib/events";
import { analyticsAnswer, analyticsCatalog, analyticsIntent, analyticsQuery, analyticsReview, ev, meta, resetSeq } from "@/lib/fixtures";
import type { RunInfo } from "@/lib/types";

vi.mock("@/lib/api", () => ({ getArtifact: vi.fn(), getCatalog: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  resetSeq();
});

const run = (extra: Partial<RunInfo> = {}): RunInfo => ({
  run_id: "run_1", mode: "analytics", project_name: "analytics", status: "completed", question: "q fixture 2030", ...extra,
});

const viewWith = (names: string[], end?: "run_failed") =>
  [
    ev("run_started", null, { data: { mode: "analytics" } }),
    ...names.map((name) => ev("artifact_created", "alpha.boss", { data: { artifact: name } })),
    ...(end ? [ev(end, null, { status: "error", message: "from event" })] : []),
  ].reduce(applyEvent, initialView(meta, "run_1", "analytics"));

const serve = (files: Record<string, unknown>, catalog = analyticsCatalog()) => {
  vi.mocked(api.getCatalog).mockResolvedValue(catalog as never);
  vi.mocked(api.getArtifact).mockImplementation(async (_run, name) => JSON.stringify(files[name]));
};

const ALL = ["analytics_intent.json", "analytics_query.json", "analytics_answer.json", "analytics_review.json"];

describe("AnalyticsTab", () => {
  it("APPROVED: renders answer, chart, table, narrative, claims, SQL and params from the artifacts", async () => {
    serve({
      "analytics_intent.json": analyticsIntent,
      "analytics_query.json": analyticsQuery,
      "analytics_answer.json": analyticsAnswer(),
      "analytics_review.json": analyticsReview("APPROVED"),
    });
    const { container } = render(<AnalyticsTab view={viewWith(ALL)} run={run()} busy={false} onAsk={() => undefined} />);
    expect(await screen.findByText("fixture narrative")).toBeTruthy();
    expect(screen.getByText("APPROVED")).toBeTruthy();
    expect(screen.getByText("fixture message")).toBeTruthy();
    expect(screen.getByText("rank · K1: 1")).toBeTruthy();
    expect(await screen.findByText("SELECT fixture_sql")).toBeTruthy();
    expect(screen.getByText(/start=2030-01-01 end=2030-02-01/)).toBeTruthy();
    expect(container.querySelectorAll("svg rect")).toHaveLength(2);
    expect(container.querySelector("table")?.textContent).toContain("30.00");
    expect(await screen.findByText("Metric fixture")).toBeTruthy();
  });

  it("REJECTED: shows failing checks, never the narrative, claims or answer", async () => {
    serve({
      "analytics_intent.json": analyticsIntent,
      "analytics_query.json": analyticsQuery,
      "analytics_answer.json": analyticsAnswer(),
      "analytics_review.json": analyticsReview("REJECTED"),
    });
    render(<AnalyticsTab view={viewWith(ALL)} run={run({ status: "rejected" })} busy={false} onAsk={() => undefined} />);
    expect(await screen.findByText("REJECTED")).toBeTruthy();
    expect(await screen.findByText("bad detail")).toBeTruthy();
    await screen.findByText("SELECT fixture_sql"); // all artifacts loaded
    expect(screen.queryByText("check_ok")).toBeNull();
    expect(screen.queryByText("fixture narrative")).toBeNull();
    expect(screen.queryByText("fixture message")).toBeNull();
    expect(screen.queryByText(/rank · K1/)).toBeNull();
  });

  it("refusal: shows the backend message, no verdict and no figures", async () => {
    serve({
      "analytics_intent.json": { ...analyticsIntent, outcome: "forbidden", intent: null, params: null, reason: "r" },
      "analytics_answer.json": { ...analyticsAnswer("forbidden", "refusal text"), table: null, chart: null, claims: [], narrative: "" },
    });
    const { container } = render(
      <AnalyticsTab view={viewWith(["analytics_intent.json", "analytics_answer.json"])} run={run()} busy={false} onAsk={() => undefined} />,
    );
    expect(await screen.findByText("refusal text")).toBeTruthy();
    expect(screen.getByText("forbidden")).toBeTruthy();
    expect(container.querySelector("svg")).toBeNull();
    expect(screen.queryByText("APPROVED")).toBeNull();
  });

  it("error: shows RunInfo.error and no answer", async () => {
    serve({ "analytics_intent.json": analyticsIntent }, analyticsCatalog(false));
    render(
      <AnalyticsTab
        view={viewWith(["analytics_intent.json"], "run_failed")}
        run={run({ status: "error", error: "AnalyticsDbError: unavailable: fixture" })}
        busy={false}
        onAsk={() => undefined}
      />,
    );
    expect(screen.getByText("AnalyticsDbError: unavailable: fixture")).toBeTruthy();
    expect(await screen.findByText("Database unavailable (unavailable).")).toBeTruthy();
  });

  it("old / non-analytics run: 'Not available for this run', no artifact fetch", async () => {
    serve({});
    const view = [ev("run_started", null, { data: { mode: "demo" } })].reduce(applyEvent, initialView(meta, "run_old", "demo"));
    render(<AnalyticsTab view={view} run={{ run_id: "run_old", mode: "demo", project_name: "p", status: "completed" }} busy={false} onAsk={() => undefined} />);
    expect(screen.getByText("Not available for this run.")).toBeTruthy();
    await screen.findByText("Metric fixture");
    expect(api.getArtifact).not.toHaveBeenCalled();
  });

  it("asks with the trimmed question; an example fills the input", async () => {
    serve({});
    const onAsk = vi.fn();
    render(<AnalyticsTab view={initialView(meta)} run={null} busy={false} onAsk={onAsk} />);
    fireEvent.click(await screen.findByText("example two"));
    expect((screen.getByLabelText("Question") as HTMLInputElement).value).toBe("example two");
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "  my question  " } });
    fireEvent.click(screen.getByText("Ask"));
    expect(onAsk).toHaveBeenCalledWith("my question");
  });
});
