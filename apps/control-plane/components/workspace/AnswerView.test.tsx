// @vitest-environment jsdom
// Ported from the former AnalyticsTab tests: same behavioural guarantees, now on the Ask Data result view.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnswerView } from "./AnswerView";
import * as api from "@/lib/api";
import { applyEvent, initialView } from "@/lib/events";
import { analyticsAnswer, analyticsCatalog, analyticsIntent, analyticsQuery, analyticsReview, ev, meta, resetSeq } from "@/lib/fixtures";
import type { AnalyticsCatalog, RunInfo } from "@/lib/types";

vi.mock("@/lib/api", () => ({ getArtifact: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  resetSeq();
});

const run = (extra: Partial<RunInfo> = {}): RunInfo => ({
  run_id: "run_1", mode: "analytics", project_name: "analytics", status: "completed", question: "q fixture 2030", ...extra,
});
const catalog = analyticsCatalog() as AnalyticsCatalog;

type End = "run_completed" | "run_rejected" | "run_failed";
const viewWith = (names: string[], end: End = "run_completed", verdict?: string) =>
  [
    ev("run_started", null, { data: { mode: "analytics" } }),
    ...names.map((name) => ev("artifact_created", "alpha.boss", { data: { artifact: name } })),
    ...(verdict ? [ev("review_completed", "audit", { data: { verdict } })] : []),
    ev(end, null, { status: end === "run_failed" ? "error" : end === "run_rejected" ? "rejected" : "completed", message: "from event" }),
  ].reduce(applyEvent, initialView(meta, "run_1", "analytics"));

const serve = (files: Record<string, unknown>) =>
  vi.mocked(api.getArtifact).mockImplementation(async (_run, name) => JSON.stringify(files[name]));

const ALL = ["analytics_intent.json", "analytics_query.json", "analytics_answer.json", "analytics_review.json"];
const props = { catalog, busy: false, onAsk: () => undefined, onNavigate: () => undefined };

describe("AnswerView", () => {
  it("APPROVED: answer, KPIs, chart, table, interpretation, review, sources and SQL", async () => {
    serve({
      "analytics_intent.json": analyticsIntent,
      "analytics_query.json": analyticsQuery,
      "analytics_answer.json": { ...analyticsAnswer(), claims: [{ id: "c0", kind: "revenue", subject: "2030-01", value: "100.00" }, ...analyticsAnswer().claims] },
      "analytics_review.json": analyticsReview("APPROVED"),
    });
    const { container } = render(<AnswerView view={viewWith(ALL, "run_completed", "APPROVED")} run={run()} {...props} />);
    expect(await screen.findByText("fixture narrative")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "q fixture 2030" })).toBeTruthy();
    expect(screen.getByText("Approved")).toBeTruthy();
    expect(screen.getByText("APPROVED")).toBeTruthy();
    expect(screen.getByText("Revenue in janeiro de 2030 was XYZ 100,00. Top: K1.")).toBeTruthy();
    expect(container.querySelectorAll(".kpi")).toHaveLength(1);
    expect(await screen.findByText("SELECT fixture_sql")).toBeTruthy();
    expect(screen.getByText(/start=2030-01-01 end=2030-02-01/)).toBeTruthy();
    expect(screen.getByText("Identity: role_fixture")).toBeTruthy();
    expect(container.querySelectorAll("svg rect")).toHaveLength(2);
    expect(container.querySelector(".data-table")?.textContent).toContain("XYZ 30,00");
    expect(screen.getByText("s.v1")).toBeTruthy();
    expect(screen.getByText("2 of 2 checks passed")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeTruthy();
  });

  it("REJECTED: warning with failed checks only; no headline, KPIs, chart, table or narrative", async () => {
    serve({
      "analytics_intent.json": analyticsIntent,
      "analytics_query.json": analyticsQuery,
      "analytics_answer.json": analyticsAnswer(),
      "analytics_review.json": analyticsReview("REJECTED"),
    });
    const { container } = render(<AnswerView view={viewWith(ALL, "run_rejected", "REJECTED")} run={run({ status: "rejected" })} {...props} />);
    expect(screen.getByText("Answer rejected by the independent review")).toBeTruthy();
    expect(await screen.findByText("bad detail")).toBeTruthy();
    await screen.findByText("SELECT fixture_sql"); // all artifacts loaded
    expect(screen.queryByText("check_ok")).toBeNull();
    expect(screen.queryByText("fixture narrative")).toBeNull();
    expect(screen.queryByText("fixture message")).toBeNull();
    expect(container.querySelector(".kpi, .answer__headline, .chart, .data-table")).toBeNull();
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
  });

  it("forbidden: backend message, Governance as next action, no verdict or figures", async () => {
    serve({
      "analytics_intent.json": { ...analyticsIntent, outcome: "forbidden", intent: null, params: null, reason: "r" },
      "analytics_answer.json": { ...analyticsAnswer("forbidden", "refusal text"), table: null, chart: null, claims: [], narrative: "" },
    });
    const onNavigate = vi.fn();
    const { container } = render(
      <AnswerView view={viewWith(["analytics_intent.json", "analytics_answer.json"])} run={run()} {...props} onNavigate={onNavigate} />,
    );
    expect(await screen.findByText("refusal text")).toBeTruthy();
    expect(screen.getByText("Access denied by the data profile")).toBeTruthy();
    fireEvent.click(screen.getByText("Open Governance"));
    expect(onNavigate).toHaveBeenCalledWith("governance");
    expect(container.querySelector("svg")).toBeNull();
    expect(screen.queryByText("APPROVED")).toBeNull();
  });

  it.each([
    ["clarification_needed", "The question needs clarification"],
    ["unsupported", "This question is not supported yet"],
    ["no_data", "No data for this period"],
  ])("%s: distinct card with suggestions that ask again", async (outcome, title) => {
    serve({ "analytics_answer.json": { ...analyticsAnswer(outcome, "backend says"), table: null, chart: null, claims: [] } });
    const onAsk = vi.fn();
    render(<AnswerView view={viewWith(["analytics_answer.json"])} run={run()} {...props} onAsk={onAsk} />);
    expect(await screen.findByText(title)).toBeTruthy();
    expect(screen.getByText("backend says")).toBeTruthy();
    fireEvent.click(screen.getByText("example one"));
    expect(onAsk).toHaveBeenCalledWith("example one");
  });

  it("DB unavailable: its own state, links Diagnostics", () => {
    serve({});
    render(<AnswerView view={viewWith([], "run_failed")} run={run({ status: "error", error: "AnalyticsDbError: unavailable: fixture" })} {...props} />);
    expect(screen.getByText("Database unavailable")).toBeTruthy();
    expect(screen.getByText("AnalyticsDbError: unavailable: fixture")).toBeTruthy();
    expect(screen.getByText("Open Diagnostics")).toBeTruthy();
  });

  it("execution error: uses the run_failed message for a live run, links Agent Execution", () => {
    serve({});
    render(<AnswerView view={viewWith([], "run_failed")} run={run({ status: "running" })} {...props} />);
    expect(screen.getByText("Execution error")).toBeTruthy();
    expect(screen.getByText("from event")).toBeTruthy();
    expect(screen.getByText("Open Agent Execution")).toBeTruthy();
  });

  it("artifacts not loaded yet: loading, not an error", () => {
    serve({});
    render(<AnswerView view={viewWith([])} run={run()} {...props} />);
    expect(screen.getByText("Loading the analysis…")).toBeTruthy();
  });

  it("Run again re-asks the same question (a new run)", async () => {
    serve({});
    const onAsk = vi.fn();
    render(<AnswerView view={viewWith([])} run={run()} {...props} onAsk={onAsk} />);
    const again = screen.getByRole("button", { name: "Run again" });
    expect(again.getAttribute("title")).toBe("Creates a new run and queries current data");
    fireEvent.click(again);
    expect(onAsk).toHaveBeenCalledWith("q fixture 2030");
  });
});
