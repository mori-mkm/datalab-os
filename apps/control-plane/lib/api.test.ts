import { afterEach, describe, expect, it, vi } from "vitest";
import { createRun, getArtifact, getCatalog, getDatasetPreview, getGraph, getPreview, getSources, listRuns } from "./api";

afterEach(() => vi.unstubAllGlobals());

const stub = (response: Partial<Response>) => {
  const fetchMock = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
};

describe("listRuns", () => {
  it("asks for the newest runs with a limit and returns the payload as sent", async () => {
    const runs = [{ run_id: "run_20260101_000000_abcd", mode: "demo", project_name: "p", status: "completed" }];
    const fetchMock = stub({ ok: true, json: async () => runs });
    expect(await listRuns(20)).toEqual(runs);
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/api\/runs\?limit=20$/);
  });

  it("rejects when the endpoint is down, so the caller can hide the picker", async () => {
    stub({ ok: false, status: 404, text: async () => "nope" });
    await expect(listRuns()).rejects.toThrow("404");
  });
});

describe("getArtifact", () => {
  it("returns the raw text, whatever the content type", async () => {
    const fetchMock = stub({ ok: true, text: async () => "# Report\n" });
    expect(await getArtifact("run_1", "report.md")).toBe("# Report\n");
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/api\/runs\/run_1\/artifacts\/report\.md$/);
  });

  it("rejects on a name not in that run's artifacts (backend 404), so the caller shows 'unavailable'", async () => {
    stub({ ok: false, status: 404, text: async () => "not found" });
    await expect(getArtifact("run_1", "ghost.json")).rejects.toThrow("404");
  });
});

describe("getDatasetPreview", () => {
  it("asks for a bounded sample and returns the payload as sent", async () => {
    const preview = { available: true, columns: ["a"], rows: [{ a: 1 }], truncated: false };
    const fetchMock = stub({ ok: true, json: async () => preview });
    expect(await getDatasetPreview("run_1", 10)).toEqual(preview);
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/api\/runs\/run_1\/dataset-preview\?limit=10$/);
  });
});

describe("getGraph", () => {
  it("without a mode sends today's request; with a mode asks for that graph", async () => {
    const fetchMock = stub({ ok: true, json: async () => ({ nodes: [], edges: [] }) });
    await getGraph();
    await getGraph("analytics");
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/api\/graph$/);
    expect(String(fetchMock.mock.calls[1][0])).toMatch(/\/api\/graph\?mode=analytics$/);
  });
});

describe("createRun", () => {
  it("sends the question for analytics runs and keeps the old body otherwise", async () => {
    const fetchMock = stub({ ok: true, json: async () => ({}) });
    await createRun("analytics", undefined, "q?");
    await createRun("real", "problem.example");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ mode: "analytics", question: "q?" });
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ mode: "real", config: "problem.example" });
  });
});

describe("analytics sources (v0.5)", () => {
  it("createRun sends source only when given; v0.4 body otherwise unchanged", async () => {
    const fetchMock = stub({ ok: true, json: async () => ({}) });
    await createRun("analytics", undefined, "q?", "pg_commerce");
    await createRun("analytics", undefined, "q?");
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ mode: "analytics", question: "q?", source: "pg_commerce" });
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ mode: "analytics", question: "q?" });
  });

  it("sources, catalog and preview carry ?source= only when given", async () => {
    const fetchMock = stub({ ok: true, json: async () => ({}) });
    await getSources();
    await getCatalog();
    await getCatalog("pg_commerce");
    await getPreview("a.b", "pg_commerce");
    await getPreview("a.b");
    const urls = fetchMock.mock.calls.map((c) => String(c[0]));
    expect(urls[0]).toMatch(/\/api\/analytics\/sources$/);
    expect(urls[1]).toMatch(/\/api\/analytics\/catalog$/);
    expect(urls[2]).toMatch(/\/api\/analytics\/catalog\?source=pg_commerce$/);
    expect(urls[3]).toMatch(/\/api\/analytics\/preview\/a\.b\?source=pg_commerce$/);
    expect(urls[4]).toMatch(/\/api\/analytics\/preview\/a\.b$/);
  });
});
