// @vitest-environment jsdom
// v0.5 semantic answers (contract analytics-003 §9, AC13). Fixture metric ids/members are made up on purpose.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnswerView } from "./AnswerView";
import { AskData } from "./AskData";
import { DataExplorer } from "./DataExplorer";
import { RunList } from "./RunList";
import * as api from "@/lib/api";
import { applyEvent, initialView } from "@/lib/events";
import {
  analyticsAnswer, analyticsCatalog, analyticsIntent, analyticsQuery, analyticsReview, analyticsSources, answerV2, commerceCatalog, ev,
  intentV2, meta, queryV2, resetSeq,
} from "@/lib/fixtures";
import type { AnalyticsCatalog, AnalyticsSource, RunInfo } from "@/lib/types";

vi.mock("@/lib/api", () => ({ getArtifact: vi.fn(), getPreview: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  resetSeq();
});

const catalog = commerceCatalog() as AnalyticsCatalog;
const sources = analyticsSources() as AnalyticsSource[];
const run = (extra: Partial<RunInfo> = {}): RunInfo => ({
  run_id: "run_v2", mode: "analytics", project_name: "analytics", status: "completed", question: "q commerce", source: "pg_commerce", ...extra,
});
const ALL = ["analytics_intent.json", "analytics_query.json", "analytics_answer.json", "analytics_review.json", "analytics_verification.json"];
const viewWith = (names: string[], verdict?: "APPROVED" | "REJECTED") =>
  [
    ev("run_started", null, { data: { mode: "analytics" } }),
    ...names.map((name) => ev("artifact_created", "alpha.boss", { data: { artifact: name } })),
    ...(verdict ? [ev("review_completed", "audit", { data: { verdict } })] : []),
    ev(verdict === "REJECTED" ? "run_rejected" : "run_completed", null, { status: verdict === "REJECTED" ? "rejected" : "completed" }),
  ].reduce(applyEvent, initialView(meta, "run_v2", "analytics"));
const serve = (files: Record<string, unknown>) =>
  vi.mocked(api.getArtifact).mockImplementation(async (_run, name) => {
    if (!(name in files)) throw new Error("absent");
    return JSON.stringify(files[name]);
  });
const approved = (answer: unknown) =>
  serve({
    "analytics_intent.json": intentV2(),
    "analytics_query.json": queryV2(),
    "analytics_answer.json": answer,
    "analytics_review.json": analyticsReview("APPROVED"),
    "analytics_verification.json": queryV2("verify", "SELECT verify_sql"),
  });
const props = { catalog, sources, busy: false, onAsk: () => undefined, onNavigate: () => undefined };

describe("AnswerView v2", () => {
  it("timeseries: line chart with a gap at the null point (never drawn as 0), source and parser shown", async () => {
    approved(answerV2());
    const { container } = render(<AnswerView view={viewWith(ALL, "APPROVED")} run={run()} {...props} />);
    expect(await screen.findByText("v2 narrative")).toBeTruthy();
    expect(screen.getByText("Source: Commerce DB")).toBeTruthy();
    expect(await screen.findByText("Parser rules-v2 · LLM off")).toBeTruthy();
    const lines = container.querySelectorAll("polyline");
    expect(lines).toHaveLength(2); // broken at the null point
    expect(lines[0].getAttribute("points")!.split(" ")).toHaveLength(1);
    expect(lines[1].getAttribute("points")!.split(" ")).toHaveLength(2);
    expect(container.querySelectorAll("circle")).toHaveLength(3);
    expect(container.querySelector("svg rect")).toBeNull();
    expect(screen.getByText("Sem dados: fevereiro de 2040")).toBeTruthy();
    expect(container.querySelector(".data-table")?.textContent).toContain("sem dados");
    expect(screen.getByText("um pedido pode aparecer em mais de uma categoria (fixture)")).toBeTruthy();
    expect(await screen.findByText("SELECT verify_sql")).toBeTruthy();
    expect(screen.getByText("SELECT commerce_sql")).toBeTruthy();
    expect(screen.getAllByText(/members=\["K-A"\]/, { selector: "div" })).toHaveLength(2); // answer + verification
  });

  it("non-timeseries: bar chart, no polyline", async () => {
    approved(answerV2({ operation: "by_dimension", chart: { type: "bar", x_label: "Kind", y_label: "Money", points: [{ label: "K-A", value: "5.00" }, { label: "K-B", value: "2.00" }] } }));
    const { container } = render(<AnswerView view={viewWith(ALL, "APPROVED")} run={run()} {...props} />);
    await screen.findByText("v2 narrative");
    expect(container.querySelectorAll("svg rect")).toHaveLength(2);
    expect(container.querySelector("polyline")).toBeNull();
    expect(screen.getByText("R$ 5,00")).toBeTruthy();
  });

  it("renders values verbatim: no rounding, summing or recomputation", async () => {
    approved(answerV2());
    const { container } = render(<AnswerView view={viewWith(ALL, "APPROVED")} run={run()} {...props} />);
    await screen.findByText("v2 narrative");
    const kpis = [...container.querySelectorAll(".kpi__value")].map((k) => k.textContent);
    expect(kpis).toEqual(["R$ 1.234,565", "-3,10%"]); // 3 decimals kept as sent
    expect(container.querySelector(".data-table")?.textContent).toContain("=7.5"); // non-decimal string untouched
    expect(container.textContent).not.toContain("47"); // 10 + 7.5 + 30 never summed
  });

  it("REJECTED hides every figure but keeps the SQL", async () => {
    serve({
      "analytics_query.json": queryV2(),
      "analytics_answer.json": answerV2(),
      "analytics_review.json": analyticsReview("REJECTED"),
    });
    const { container } = render(<AnswerView view={viewWith(ALL, "REJECTED")} run={run({ status: "rejected" })} {...props} />);
    expect(await screen.findByText("bad detail")).toBeTruthy();
    await screen.findByText("SELECT commerce_sql");
    expect(container.querySelector(".kpi, .chart, .data-table, .answer__headline")).toBeNull();
    expect(screen.queryByRole("button", { name: "Export CSV" })).toBeNull();
  });

  it("clarification: an option fills the input; asking sends the run's source", async () => {
    serve({
      "analytics_answer.json": { ...answerV2({ outcome: "clarification_needed", kpis: [], table: null, chart: null }), clarification: { field: "metric", options: ["opt one", "opt two"] } },
    });
    const onAsk = vi.fn();
    render(<AnswerView view={viewWith(["analytics_answer.json"])} run={run()} {...props} onAsk={onAsk} />);
    fireEvent.click(await screen.findByText("opt two"));
    expect((screen.getByLabelText("Clarified question") as HTMLInputElement).value).toBe("opt two");
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(onAsk).toHaveBeenCalledWith("opt two", "pg_commerce");
  });

  it("a pg_fixture run keeps the v0.4 renderer (claims headline, no source/parser pills)", async () => {
    serve({
      "analytics_intent.json": analyticsIntent,
      "analytics_query.json": analyticsQuery,
      "analytics_answer.json": { ...analyticsAnswer(), claims: [{ id: "c0", kind: "revenue", subject: "2030-01", value: "100.00" }, ...analyticsAnswer().claims] },
      "analytics_review.json": analyticsReview("APPROVED"),
    });
    const onAsk = vi.fn();
    render(<AnswerView view={viewWith(ALL.slice(0, 4), "APPROVED")} run={run({ source: "pg_fixture", question: "q fixture" })} {...props} catalog={analyticsCatalog() as AnalyticsCatalog} onAsk={onAsk} />);
    expect(await screen.findByText("Revenue in janeiro de 2030 was XYZ 100,00. Top: K1.")).toBeTruthy();
    expect(screen.queryByText(/^Source:/)).toBeNull();
    expect(screen.queryByText(/^Parser/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Run again" }));
    expect(onAsk).toHaveBeenCalledWith("q fixture"); // no source: backend default, as in v0.4
  });
});

describe("AskData source selector", () => {
  const noop = () => undefined;
  const base = { meta, runs: [], now: 0, busy: false, onOpen: noop, onNavigate: noop, onNew: noop, onSource: noop, view: initialView(meta), run: null };

  it("default commerce: suggestions grouped by operation, asked with the selected source", () => {
    const onAsk = vi.fn();
    render(<AskData {...base} catalog={catalog} sources={sources} source="pg_commerce" onAsk={onAsk} />);
    expect(screen.getByText("Monthly series")).toBeTruthy();
    expect(screen.queryByText("Period comparisons")).toBeNull(); // empty group hidden
    fireEvent.click(screen.getByText("sq series one"));
    expect(onAsk).toHaveBeenCalledWith("sq series one", "pg_commerce");
    expect((screen.getByRole("option", { name: "Reserved Catalog (v0.6) · reserved" }) as HTMLOptionElement).disabled).toBe(true);
  });

  it("unconfigured source: explicit unavailable state and nothing is ever sent", () => {
    const onAsk = vi.fn();
    render(<AskData {...base} catalog={commerceCatalog(false) as AnalyticsCatalog} sources={analyticsSources(false) as AnalyticsSource[]} source="pg_commerce" onAsk={onAsk} />);
    expect(screen.getByText("Source not configured")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "anything" } });
    fireEvent.submit(screen.getByLabelText("Question").closest("form")!);
    expect(onAsk).not.toHaveBeenCalled();
    expect((screen.getByRole("combobox", { name: "Data source" }) as HTMLSelectElement).value).toBe("pg_commerce"); // no auto-switch
  });

  it("reserved source selected (e.g. stale state): never sent", () => {
    const onAsk = vi.fn();
    render(<AskData {...base} catalog={null} sources={sources} source="uc_commerce" onAsk={onAsk} />);
    expect(screen.getByText("Source reserved for v0.6")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Question"), { target: { value: "anything" } });
    fireEvent.submit(screen.getByLabelText("Question").closest("form")!);
    expect(onAsk).not.toHaveBeenCalled();
  });
});

describe("Explorer and history per source", () => {
  it("Explorer: metric catalog, filter members, coverage; preview asks the selected source", async () => {
    vi.mocked(api.getPreview).mockResolvedValue({
      resource: "c.v1", available: true, error: null, columns: ["day"], rows: [{ day: "2040-01-05" }], row_count: 1, truncated: false, sql: "SELECT", current_user: "role_commerce",
    });
    render(<DataExplorer catalog={catalog} onRefresh={() => undefined} sources={sources} source="pg_commerce" onSource={() => undefined} />);
    expect(screen.getByText("Money metric")).toBeTruthy();
    expect(screen.getByText("sum(money) over done")).toBeTruthy();
    expect(screen.getByText("K-A, K-B")).toBeTruthy();
    expect(screen.getByText(/Coverage 2040-01 to 2040-12/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("2040-01-05")).toBeTruthy();
    expect(api.getPreview).toHaveBeenCalledWith("c.v1", "pg_commerce");
  });

  it("RunList shows the source badge per run", () => {
    render(<RunList title="Analyses" description="" analyticsOnly onOpen={() => undefined} runs={[run(), { ...run({ run_id: "old", question: "old q" }), source: null }]} />);
    expect(screen.getByText("pg_commerce")).toBeTruthy();
    expect(screen.getByText("old q")).toBeTruthy();
    expect(screen.getAllByText(/^pg_/)).toHaveLength(1);
  });
});
