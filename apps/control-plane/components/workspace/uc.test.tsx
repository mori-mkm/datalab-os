// @vitest-environment jsdom
// Unity Catalog source (contracts analytics-004 C5/C7, analytics-005 U01). Table/catalog names and governance ids are made up.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AnswerView } from "./AnswerView";
import { AskData } from "./AskData";
import { DataExplorer } from "./DataExplorer";
import { byStage, Governance, hasGap, statusBreakdown } from "@/components/ops/Governance";
import { Sidebar } from "@/components/shell/Sidebar";
import * as api from "@/lib/api";
import { applyEvent, initialView } from "@/lib/events";
import { analyticsReview, answerV2, commerceCatalog, ev, intentV2, meta, resetSeq, ucCatalog, ucQueryV2, ucSources } from "@/lib/fixtures";
import type { AnalyticsCatalog, AnalyticsSource, GovernanceRow, RunInfo } from "@/lib/types";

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
    // "SQL executed" is what the engine ran; the governed builder SQL stays available under its own label.
    expect(await screen.findByText("SELECT uc_verify /* engine dialect */")).toBeTruthy();
    expect(screen.getByText("SELECT uc_verify")).toBeTruthy();
    expect(screen.getByText("SELECT uc_sql /* engine dialect */")).toBeTruthy();
    expect(screen.getAllByText("Governed SQL (builder)")).toHaveLength(2);
    expect(screen.getByText("Source: UC Fixture")).toBeTruthy();
    expect(screen.getAllByText(/Source: uc_commerce · Identity: principal@fixture.test/)).toHaveLength(2);
    expect(screen.getAllByText("engine+fx")).toHaveLength(2);
    expect(screen.getAllByText("cx.sx.t1: get_table 200 · credentials READ 200 · location ok")).toHaveLength(2);
    expect(screen.getAllByText(/exported_at 2040-05-01T00:00:00Z/)).toHaveLength(2);
    expect(screen.getAllByText("abcdef012345")).toHaveLength(2);
    expect(screen.queryByText("abcdef0123456789abcdef")).toBeNull();
  });

  it.each([
    ["AnalyticsDbError: access_denied: cx.sx.t1: denied by Unity Catalog (HTTP 403)", "Access denied by Unity Catalog"],
    ["AnalyticsDbError: unsafe_role: connected role is not the restricted analytics role", "Unsafe database role refused"],
    ["AnalyticsDbError: auth_failed: cx.sx.t1: Unity Catalog rejected the runtime token (HTTP 401)", "Unity Catalog rejected the runtime token (expired or invalid)"],
    ["AnalyticsDbError: auth_expired: cx.sx.t1: runtime token expired (HTTP 401)", "Unity Catalog runtime token expired"],
  ])("run error %s has its own title", (error, title) => {
    vi.mocked(api.getArtifact).mockRejectedValue(new Error("absent"));
    render(<AnswerView view={viewWith([], "run_failed")} run={run({ status: "error", error })} {...props} />);
    expect(screen.getByText(title)).toBeTruthy();
    expect(screen.queryByText("Execution error")).toBeNull();
  });

  it("auth_failed is never worded as a denial and names the next action", () => {
    vi.mocked(api.getArtifact).mockRejectedValue(new Error("absent"));
    render(<AnswerView view={viewWith([], "run_failed")} run={run({ status: "error", error: "AnalyticsDbError: auth_failed: x" })} {...props} />);
    expect(screen.queryByText(/access denied/i)).toBeNull();
    expect(screen.getByText(/uc_admin.py tokens/)).toBeTruthy();
    expect(screen.getByText(/uc-token-minter/)).toBeTruthy();
  });
});

const row = (status: string, stage = "storage"): GovernanceRow => ({ id: status, stage, label: status, status, detail: "" }) as GovernanceRow;

describe("governance stage logic", () => {
  it("breakdown counts each status present, strongest first; unknown statuses last", () => {
    const rows = ["unavailable", "enforced", "not_verified", "configured", "enforced", "brand_new", "experimental", "not_enforced", "observed", "verified"].map((s) => row(s));
    expect(statusBreakdown(rows)).toEqual([
      ["enforced", 2], ["verified", 1], ["observed", 1], ["configured", 1], ["experimental", 1], ["not_enforced", 1], ["not_verified", 1], ["unavailable", 1], ["brand_new", 1],
    ]);
    expect(statusBreakdown([])).toEqual([]);
  });

  it("a stage has a gap iff a row is not_enforced, not_verified or unknown", () => {
    expect(hasGap([row("enforced"), row("unavailable"), row("configured"), row("experimental")])).toBe(false);
    expect(hasGap([row("enforced"), row("not_enforced")])).toBe(true);
    expect(hasGap([row("not_verified")])).toBe(true);
    expect(hasGap([row("brand_new")])).toBe(true);
  });

  it("groups by stage, unknown/missing stage under other, served order kept", () => {
    const g = byStage([row("verified", "engine"), row("enforced", "nowhere"), { ...row("configured"), stage: undefined }, row("observed", "engine")]);
    expect(g.engine.map((r) => r.id)).toEqual(["verified", "observed"]);
    expect(g.other.map((r) => r.id)).toEqual(["enforced", "configured"]);
    expect(g.identity).toEqual([]);
  });
});

describe("UC governance", () => {
  it("5-stage path from the rows' stage; each stage shows a per-status breakdown; gaps outlined; every served row shown once", () => {
    const { container } = render(<Governance catalog={catalog} sourceLabel="UC Fixture" />);
    const stages = [...container.querySelectorAll(".gov-path__stage")];
    expect(stages.map((s) => s.getAttribute("data-stage"))).toEqual(["identity", "authorization", "credential", "engine", "storage"]);
    const stage = (id: string) => container.querySelector(`.gov-path__stage[data-stage="${id}"]`)!;
    const pills = (id: string) => [...stage(id).querySelectorAll(".pill")].map((p) => p.textContent);
    expect(pills("identity")).toEqual(["1 Enforced", "1 Verified", "1 Configured"]);
    expect(pills("authorization")).toEqual(["4 Verified"]);
    expect(pills("credential")).toEqual(["1 Enforced", "1 Verified", "1 Experimental", "1 Not enforced"]);
    expect(pills("engine")).toEqual(["1 Verified", "1 Unavailable"]); // a missing feature does not hide the verified engine
    expect(pills("storage")).toEqual(["4 Enforced", "1 Configured"]);
    expect(stages.filter((s) => s.className.includes("gov-path__stage--gap")).map((s) => s.getAttribute("data-stage"))).toEqual(["credential"]);
    expect(container.querySelector(".card--gap #gov-credential")).toBeTruthy();
    expect(container.querySelectorAll(".card--gap")).toHaveLength(1);
    const rows = [...container.querySelectorAll("tr[data-gov]")].map((r) => r.getAttribute("data-gov"));
    expect([...rows].sort()).toEqual(catalog.governance!.map((g) => g.id).sort());
    const pill = (id: string) => container.querySelector(`tr[data-gov="${id}"] .pill`)!;
    expect(pill("g_anon").textContent).toBe("Enforced");
    expect(pill("g_anon").className).toContain("pill--strong");
    expect(pill("g_sts").textContent).toBe("Experimental");
    expect(pill("g_sts").className).toContain("pill--exp");
    expect(pill("g_revoke").className).toContain("pill--warn");
    expect(pill("g_gateway").textContent).toBe("Unavailable");
    expect(screen.getByText("detail g_gateway")).toBeTruthy();
    for (const g of catalog.governance!) {
      const green = /pill--(ok|strong)/.test(pill(g.id).className);
      expect(green).toBe(["verified", "observed", "enforced"].includes(g.status));
    }
    expect(screen.getByText("Legend")).toBeTruthy();
    expect(screen.getByText("Effective identity (reported by UC)").nextElementSibling?.textContent).toBe("principal@fixture.test");
    expect(screen.getByText(/Unity Catalog OSS authorization/)).toBeTruthy();
    expect(screen.getByText("engine+fx (native)")).toBeTruthy();
    expect(screen.queryByText(/Checked live in the restricted session/)).toBeNull(); // PG-only card
    expect(screen.queryByText(/PostgreSQL/)).toBeNull();
  });

  it("unavailable catalog: nothing green anywhere, engine not claimed", () => {
    const { container } = render(<Governance catalog={ucCatalog(false) as AnalyticsCatalog} sourceLabel="UC Fixture" />);
    const legend = container.querySelector("#gov-legend")!.parentElement!;
    const green = [...container.querySelectorAll(".pill--ok, .pill--strong")].filter((p) => !legend.contains(p));
    expect(green).toHaveLength(0);
    expect(container.querySelectorAll(".dot--ok")).toHaveLength(0);
    expect(screen.queryByText(/\(native\)/)).toBeNull();
    expect(screen.getByText("engine+fx (not checked)")).toBeTruthy();
    expect([...container.querySelectorAll(".gov-path__stage .pill")].map((p) => p.textContent)).toEqual(["1 Unavailable", "1 Unavailable", "No check served", "No check served", "1 Unavailable"]);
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
    expect(screen.getByText(/tables Unity Catalog lists and grants/)).toBeTruthy();
    expect(screen.queryByText(/authorized views only/)).toBeNull();
    expect(screen.getByText("engine+fx")).toBeTruthy();
    expect(screen.getByText("s3://lake-fx/sx/t1")).toBeTruthy();
    expect(screen.getByText(/Available period: 2040-01 to 2040-12/)).toBeTruthy();
    expect(screen.getByText("PostgreSQL vs Unity Catalog")).toBeTruthy();
    expect(screen.getByText("Snapshot date: 2040-05-01T00:00:00+00:00")).toBeTruthy();
  });

  it.each([
    ["loading", null],
    ["another source's catalog still in hand", { ...commerceCatalog() }],
  ])("%s: neutral loading state for uc_commerce, no PostgreSQL copy", (_name, given) => {
    render(<DataExplorer catalog={given as AnalyticsCatalog | null} onRefresh={() => undefined} sources={sources} source="uc_commerce" onSource={() => undefined} />);
    expect(screen.getAllByText("Loading catalog…").length).toBeGreaterThan(0);
    expect(screen.getAllByText("UC Fixture").length).toBeGreaterThan(0);
    expect(screen.queryByText(/PostgreSQL|authorized views only|read-only session/)).toBeNull();
    expect(screen.queryByText(/p_commerce|role_commerce/)).toBeNull();
    expect(screen.queryByText(/Engine:/)).toBeNull();
  });

  it("auth_expired run: its own wording and next action, never access denied", () => {
    vi.mocked(api.getArtifact).mockRejectedValue(new Error("absent"));
    render(<AnswerView view={viewWith([], "run_failed")} run={run({ status: "error", error: "AnalyticsDbError: auth_expired: x" })} {...props} />);
    expect(screen.getByText("Unity Catalog runtime token expired")).toBeTruthy();
    expect(screen.getByText(/renews it automatically; retry shortly. No other source was used./)).toBeTruthy();
    expect(screen.queryByText(/access denied/i)).toBeNull();
    expect(screen.queryByText(/rejected the runtime token/)).toBeNull();
  });

  it("catalog auth_expired: own wording, never access denied", () => {
    render(<DataExplorer catalog={{ ...ucCatalog(false), error: "auth_expired" } as AnalyticsCatalog} onRefresh={() => undefined} sources={sources} source="uc_commerce" />);
    expect(screen.getByText("Unity Catalog runtime token expired")).toBeTruthy();
    expect(screen.getByText(/retry shortly/)).toBeTruthy();
    expect(screen.queryByText(/access denied/i)).toBeNull();
  });

  it("catalog auth_failed: token wording, never access denied", () => {
    render(<DataExplorer catalog={{ ...ucCatalog(false), error: "auth_failed" } as AnalyticsCatalog} onRefresh={() => undefined} sources={sources} source="uc_commerce" />);
    expect(screen.getByText("Unity Catalog rejected the runtime token (expired or invalid)")).toBeTruthy();
    expect(screen.queryByText(/access denied/i)).toBeNull();
  });

  it("catalog error: explicit UC unavailable state, source stays uc_commerce", () => {
    const onSource = vi.fn();
    render(<DataExplorer catalog={ucCatalog(false) as AnalyticsCatalog} onRefresh={() => undefined} sources={sources} source="uc_commerce" onSource={onSource} />);
    expect(screen.getByText("Unity Catalog unavailable")).toBeTruthy();
    expect(screen.getByText("Snapshot date: not available")).toBeTruthy();
    expect(screen.getByText(/\(not checked\)/)).toBeTruthy();
    expect(screen.queryByText(/\((native|mediated)\)/)).toBeNull();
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

describe("UC sidebar", () => {
  it("shows the principal and engine, no PostgreSQL text", () => {
    render(<Sidebar active="explorer" catalog={catalog} sourceLabel="UC Fixture" health={null} onNavigate={() => undefined} />);
    expect(screen.getByText(/Principal principal@fixture.test · Engine engine\+fx/)).toBeTruthy();
    expect(screen.queryByText(/PostgreSQL/)).toBeNull();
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
