import { describe, expect, it } from "vitest";
import { answerKind, askableSource, buildCsv, csvCell, formatCell, formatMoney, formatMonth, formatPct, formatUnit, headline, isSemanticRun, kpis, runOutcome } from "./analytics";
import { analyticsSources, answerV2 } from "./fixtures";
import type { AnalyticsSource } from "./types";

describe("answerKind: outcome -> state", () => {
  it.each([
    [{ status: "completed", outcome: "answered", verdict: "APPROVED" }, "approved"],
    [{ status: "rejected", outcome: "answered", verdict: null }, "rejected"],
    [{ status: "completed", outcome: "answered", verdict: "REJECTED" }, "rejected"],
    [{ status: "completed", outcome: "clarification_needed" }, "clarification_needed"],
    [{ status: "completed", outcome: "unsupported" }, "unsupported"],
    [{ status: "completed", outcome: "forbidden" }, "forbidden"],
    [{ status: "completed", outcome: "no_data" }, "no_data"],
    [{ status: "error", error: "AnalyticsDbError: unavailable: x" }, "db_unavailable"],
    [{ status: "error", error: "AnalyticsDbError: not_configured" }, "db_unavailable"],
    [{ status: "error", error: "boom" }, "error"],
  ] as const)("%o -> %s", (input, kind) => {
    expect(answerKind(input)).toBe(kind);
  });

  it("is null (loading) while not determinable", () => {
    expect(answerKind({ status: "running" })).toBeNull();
    expect(answerKind({ status: "completed", outcome: "answered", verdict: null })).toBeNull();
    expect(answerKind({ status: "completed" })).toBeNull();
  });

  it("labels run list rows from RunInfo only", () => {
    const base = { run_id: "r", project_name: "p" };
    expect(runOutcome({ ...base, mode: "analytics", status: "completed", analytics_outcome: "answered", review_verdict: "APPROVED" }).label).toBe("Approved");
    expect(runOutcome({ ...base, mode: "analytics", status: "completed", analytics_outcome: "forbidden" }).label).toBe("Access denied");
    expect(runOutcome({ ...base, mode: "analytics", status: "running" }).label).toBe("Running");
    expect(runOutcome({ ...base, mode: "demo", status: "completed" }).label).toBe("Completed");
    expect(runOutcome({ ...base, mode: "real", status: "error", error: "x" }).label).toBe("Error");
  });
});

describe("formatting", () => {
  it("formats decimal strings textually", () => {
    expect(formatMoney("300.00", "BRL")).toBe("R$ 300,00");
    expect(formatMoney("-90.00", "BRL")).toBe("-R$ 90,00");
    expect(formatMoney("1234567.5", "BRL")).toBe("R$ 1.234.567,50");
    expect(formatMoney("7.00", "XYZ")).toBe("XYZ 7,00");
    expect(formatMoney(null)).toBe("—");
    expect(formatPct("-30.00")).toBe("-30,00%");
    expect(formatMonth("2030-01")).toBe("janeiro de 2030");
    expect(formatMonth("K1")).toBe("K1");
    expect(formatCell("revenue", "70.00", "XYZ")).toBe("XYZ 70,00");
    expect(formatCell("orders", 2)).toBe("2");
  });

  const claims = [
    { id: "a", kind: "revenue", subject: "2030-01", value: "100.00" },
    { id: "b", kind: "orders", subject: "2030-01", value: 4 },
    { id: "c", kind: "revenue", subject: "2030-02", value: "75.00" },
    { id: "d", kind: "delta", subject: "2030-02 vs 2030-01", value: "-25.00" },
    { id: "e", kind: "pct", subject: "2030-02 vs 2030-01", value: "-25.00" },
  ] as const;

  it("builds the headline and KPIs from the claims only", () => {
    const list = claims.map((c) => ({ ...c }));
    expect(headline(list, "BRL")).toBe("Revenue went from R$ 100,00 in janeiro de 2030 to R$ 75,00 in fevereiro de 2030: -R$ 25,00 (-25,00%).");
    const cards = kpis(list, "BRL");
    expect(cards.map((k) => k.value)).toEqual(["R$ 100,00", "4", "R$ 75,00", "-R$ 25,00", "-25,00%"]);
    expect(cards.filter((k) => k.negative)).toHaveLength(2);
  });

  it("keeps per-item (ranked) claims out of the KPIs and names the top item", () => {
    const list = [
      { id: "t", kind: "revenue" as const, subject: "2030-01", value: "100.00" },
      { id: "p1", kind: "revenue" as const, subject: "2030-01 item Q", value: "60.00" },
      { id: "r1", kind: "rank" as const, subject: "2030-01 item Q", value: 1 },
    ];
    expect(kpis(list).map((k) => k.id)).toEqual(["t"]);
    expect(headline(list, "BRL")).toBe("Revenue in janeiro de 2030 was R$ 100,00. Top: item Q (R$ 60,00).");
  });
});

describe("CSV", () => {
  it("quotes per RFC 4180 and neutralises formulas, but not plain numbers", () => {
    expect(csvCell('a "b", c')).toBe('"a ""b"", c"');
    expect(csvCell("line\nbreak")).toBe('"line\nbreak"');
    expect(csvCell("=SUM(A1)")).toBe("'=SUM(A1)");
    expect(csvCell("+1+1")).toBe("'+1+1");
    expect(csvCell("@cmd")).toBe("'@cmd");
    expect(csvCell("\tx")).toBe("'\tx");
    expect(csvCell("\rx")).toBe("\"'\rx\"");
    expect(csvCell("-1+2")).toBe("'-1+2");
    expect(csvCell("-90.00")).toBe("-90.00");
    expect(csvCell("-90")).toBe("-90");
    expect(csvCell(null)).toBe("");
    expect(csvCell(3)).toBe("3");
  });

  it("exports exactly the table columns and rows", () => {
    expect(buildCsv({ columns: ["code", "revenue"], rows: [{ code: "K1", revenue: "70.00", extra: "no" }, { code: "=K2", revenue: null }] }))
      .toBe("code,revenue\r\nK1,70.00\r\n'=K2,\r\n");
  });
});

describe("v0.5 sources and units", () => {
  const sources = analyticsSources(false) as AnalyticsSource[];
  it("askableSource only returns an available, configured, known source", () => {
    expect(askableSource(sources, "pg_fixture")).toBe("pg_fixture");
    expect(askableSource(sources, "pg_commerce")).toBeNull(); // not configured
    expect(askableSource(sources, "uc_commerce")).toBeNull(); // reserved
    expect(askableSource(sources, "nope")).toBeNull();
    expect(askableSource("error", "pg_fixture")).toBeNull();
    expect(askableSource(null, "pg_fixture")).toBeNull();
  });

  it("formatUnit is textual: no rounding; null is 'sem dados', never 0", () => {
    expect(formatUnit("1234.565", "BRL")).toBe("R$ 1.234,565");
    expect(formatUnit("12.5", "pct")).toBe("12,5%");
    expect(formatUnit(7, "count")).toBe("7");
    expect(formatUnit(null, "BRL")).toBe("sem dados");
  });

  it("CSV of a v2 table: values as sent, null empty, formula guarded", () => {
    expect(buildCsv(answerV2().table)).toBe("month,m_money\r\n2040-01,10.00\r\n2040-02,\r\n2040-03,'=7.5\r\n2040-04,30.00\r\n");
  });

  it("only non-fixture sources (or an answer-v2) use the v0.5 renderer", () => {
    const base = { run_id: "r", mode: "analytics" as const, project_name: "p", status: "completed" as const };
    expect(isSemanticRun({ ...base, source: null })).toBe(false);
    expect(isSemanticRun({ ...base, source: "pg_fixture" })).toBe(false);
    expect(isSemanticRun({ ...base, source: "pg_commerce" })).toBe(true);
    expect(isSemanticRun(null, "answer-v2")).toBe(true);
  });
});
