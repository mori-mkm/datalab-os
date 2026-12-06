// @vitest-environment jsdom
// v0.6 Unity Catalog source (contract analytics-004 C5, C7). Table/catalog names are made up; only the 9 governance ids are fixed.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnswerView } from "./AnswerView";
import { AskData } from "./AskData";
import { DataExplorer } from "./DataExplorer";
import { Governance } from "@/components/ops/Governance";
import * as api from "@/lib/api";
import { applyEvent, initialView } from "@/lib/events";
import { analyticsReview, answerV2, ev, intentV2, meta, resetSeq, ucCatalog, ucQueryV2, ucSources } from "@/lib/fixtures";
import type { AnalyticsCatalog, AnalyticsSource, RunInfo } from "@/lib/types";

vi.mock("@/lib/api", () => ({ getArtifact: vi.fn(), getPreview: vi.fn() }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  resetSeq();
});

const catalog = ucCatalog() as AnalyticsCatalog;
const sources = ucSources() as AnalyticsSource[];
const run = (extra: Partial<RunInfo> = {}): RunInfo => ({
  run_id: "run_uc", mode: "analytics", project_name: "analytics", status: "completed", question: "q uc", source: "uc_commerce", ...extra,
});
const ALL = ["analytics_intent.json", "analytics_query.json", "analytics_answer.json", "analytics_review.json", "analytics_verification.json"];
const viewWith = (names: string[], end: "run_completed" | "run_failed" = "run_completed") =>
  [
    ev("run_started", null, { data: { mode: "analytics" } }),
    ...names.map((name) => ev("artifact_created", "alpha.boss", { data: { artifact: name } })),
    ...(end === "run_completed" ? [ev("review_completed", "audit", { data: { verdict: "APPROVED" } })] : []),
    ev(end, null, { status: end === "run_failed" ? "error" : "completed" }),
  ].reduce(applyEvent, initialView(meta, "run_uc", "analytics"));
const props = { catalog, sources, busy: false, onAsk: () => undefined, onNavigate: () => undefined };

describe("UC answer", () => {
  it("technical details show source, principal, engine, UC tables, decision and snapshot (short sha)", async () => {
    const files: Record<string, unknown> = {
      "analytics_intent.json": intentV2({ source: "uc_commerce" }),
      "analytics_query.json": ucQueryV2(),
      "analytics_answer.json": answerV2({ source: "uc_commerce" }),
      "analytics_review.json": analyticsReview("APPROVED"),
      "analytics_verification.json": ucQueryV2("verify", "SELECT uc_verify"),
    };
    vi.mocked(api.getArtifact).mockImplementation(async (_r, name) => JSON.stringify(files[name]));
    render(<AnswerView view={viewWith(ALL)} run={run()} {...props} />);
    expect(await screen.findByText("SELECT uc_verify")).toBeTruthy();
    expect(screen.getByText("Source: UC Fixture")).toBeTruthy();
    expect(screen.getAllByText(/Source: uc_commerce · Identity: principal@fixture.test/)).toHaveLength(2);
    expect(screen.getAllByText("duckdb+delta")).toHaveLength(2);
    expect(screen.getAllByText("cx.sx.t1: get_table 200 · credentials READ 200 · location ok")).toHaveLength(2);
    expect(screen.getAllByText(/exported_at 2040-05-01T00:00:00Z/)).toHaveLength(2);
    expect(screen.getAllByText("abcdef012345")).toHaveLength(2);
    expect(screen.queryByText("abcdef0123456789abcdef")).toBeNull();
  });

  it.each([
    ["AnalyticsDbError: access_denied: cx.sx.t1: denied by Unity Catalog (HTTP 403)", "Access denied by Unity Catalog"],
    ["AnalyticsDbError: unsafe_role: connected role is not the restricted analytics role", "Unsafe database role refused"],
  ])("run error %s has its own title", (error, title) => {
    vi.mocked(api.getArtifact).mockRejectedValue(new Error("absent"));
    render(<AnswerView view={viewWith([], "run_failed")} run={run({ status: "error", error })} {...props} />);
    expect(screen.getByText(title)).toBeTruthy();
    expect(screen.queryByText("Execution error")).toBeNull();
  });
});

describe("UC governance", () => {
  it("one row per served governance entry; only verified/observed are green; legend present", () => {
    const { container } = render(<Governance catalog={catalog} sourceLabel="UC Fixture" />);
    const rows = container.querySelectorAll("tr[data-gov]");
    expect([...rows].map((r) => r.getAttribute("data-gov"))).toEqual(catalog.governance!.map((g) => g.id));
    const pill = (id: string) => container.querySelector(`tr[data-gov="${id}"] .pill`)!;
    expect(pill("storage_enforcement").textContent).toBe("Not enforced");
    expect(pill("storage_enforcement").className).toContain("pill--warn");
    expect(pill("unity_gateway").textContent).toBe("Unavailable");
    expect(pill("uc_write_denied").textContent).toBe("Not verified");
    expect(pill("uc_configured").textContent).toBe("Configured");
    for (const g of catalog.governance!) {
      expect(pill(g.id).className.includes("pill--ok")).toBe(g.status === "verified" || g.status === "observed");
    }
    expect(screen.getByText("Legend")).toBeTruthy();
    expect(screen.getByText("Effective identity (reported by UC)").nextElementSibling?.textContent).toBe("principal@fixture.test");
    expect(screen.getByText(/Unity Catalog OSS authorization/)).toBeTruthy();
    expect(screen.queryByText(/Checked live in the restricted session/)).toBeNull(); // PG-only card
  });
});

describe("UC explorer and ask", () => {
  it("shows discovered catalogs/schemas, tables with comments and types, and no preview", () => {
    render(<DataExplorer catalog={catalog} onRefresh={() => undefined} sources={sources} source="uc_commerce" onSource={() => undefined} />);
    expect(screen.getByText("cx catalog comment")).toBeTruthy();
    expect(screen.getByText("sx schema comment")).toBeTruthy();
    expect(screen.getByText("t1 comment fixture")).toBeTruthy();
    expect(screen.getByText("DECIMAL(12,2)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Preview" })).toBeNull();
  });

  it("catalog error: explicit UC unavailable state, source stays uc_commerce", () => {
    const onSource = vi.fn();
    render(<DataExplorer catalog={ucCatalog(false) as AnalyticsCatalog} onRefresh={() => undefined} sources={sources} source="uc_commerce" onSource={onSource} />);
    expect(screen.getByText("Unity Catalog unavailable")).toBeTruthy();
    expect((screen.getByRole("combobox", { name: "Data source" }) as HTMLSelectElement).value).toBe("uc_commerce");
    expect(onSource).not.toHaveBeenCalled();
  });

  it("available + configured UC is asked with its own id", () => {
    const onAsk = vi.fn();
    const noop = () => undefined;
    render(
      <AskData meta={meta} runs={[]} now={0} busy={false} onOpen={noop} onNavigate={noop} onNew={noop} onSource={noop} view={initialView(meta)} run={null}
        catalog={catalog} sources={sources} source="uc_commerce" onAsk={onAsk} />,
    );
    fireEvent.click(screen.getByText("sq series one"));
    expect(onAsk).toHaveBeenCalledWith("sq series one", "uc_commerce");
  });
});

describe("UC unavailable (evaluator L4)", () => {
  it("names Unity Catalog, not the PostgreSQL database, and says no other source was used", () => {
    vi.mocked(api.getArtifact).mockRejectedValue(new Error("404"));
    render(<AnswerView view={viewWith([], "run_failed")} run={run({ status: "error", error: "AnalyticsDbError: unavailable: uc down" })} {...props} />);
    expect(screen.getByText("Unity Catalog unavailable")).toBeTruthy();
    expect(screen.getByText(/Start the local Unity Catalog stack/)).toBeTruthy();
    expect(screen.queryByText("Database unavailable")).toBeNull();
  });
});
