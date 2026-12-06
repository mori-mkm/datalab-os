"""Browser smoke for v0.5 Semantic Analytics (ANALYTICS-003 Gate A) and the v0.4 fixture path.

Needs the API and a UI built against it (DATALAB_SMOKE_UI / DATALAB_SMOKE_API, default :3000/:8000) and Playwright
driving the system Microsoft Edge:

    .\\.venv\\Scripts\\python.exe scripts\\semantic_ui_smoke.py

For each case: pick the source in the UI, ask, wait for the backend run, then check that every KPI, table cell and
chart point the API wrote to analytics_answer.json is displayed (formatted only, never recomputed), plus the state
expected for refusals. Also a real CSV download (unmodified) and a second download whose answer artifact is
rewritten in transit to contain formula-like cells, to exercise the spreadsheet-formula guard in the real bundle.
Screenshots + ui_smoke.json go to workspace/evidence/analytics-003/ (git-ignored). Exit 0 only if all passed.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from smoke_auth import sign_in, urlopen  # noqa: E402  operator auth (ANALYTICS-006)
from playwright.sync_api import Page, sync_playwright

UI = os.environ.get("DATALAB_SMOKE_UI", "http://127.0.0.1:3000")
API = os.environ.get("DATALAB_SMOKE_API", "http://127.0.0.1:8000")
OUT = Path(__file__).resolve().parents[1] / "workspace" / "evidence" / "analytics-003"
C = "pg_commerce"
CASES = [  # (slug, source, question, expected outcome, expected chart type or None)
    ("total_revenue", C, "Qual foi a receita de novembro de 2026?", "answered", "bar"),
    ("total_orders", C, "Quantos pedidos foram concluídos em novembro de 2026?", "answered", "bar"),
    ("avg_ticket", C, "Qual foi o ticket médio em novembro de 2026?", "answered", "bar"),
    ("customers", C, "Quantos clientes compraram em novembro de 2026?", "answered", "bar"),
    ("top5_products", C, "Quais foram os cinco produtos com maior receita em novembro de 2026?", "answered", "bar"),
    ("by_category", C, "Mostre a receita por categoria em novembro de 2026.", "answered", "bar"),
    ("timeseries", C, "Como evoluiu a receita de junho a novembro de 2026?", "answered", "line"),
    ("compare_orders", C, "Compare a quantidade de pedidos de outubro e novembro de 2026.", "answered", "bar"),
    ("share_products", C, "Qual foi a participação de cada produto na receita de novembro de 2026?", "answered", "bar"),
    ("by_segment", C, "Receita por segmento em novembro de 2026", "answered", "bar"),
    ("series_with_gap", C, "Evolução mensal da receita da categoria Café em 2025", "answered", "line"),
    ("clarify_cafe", C, "Evolução mensal da receita de Café em 2025", "clarification_needed", None),
    ("forbidden_rj", C, "Qual a receita do RJ em novembro de 2026?", "forbidden", None),
    ("clarify_vendas", C, "Quantas vendas tivemos em novembro de 2026?", "clarification_needed", None),
    ("clarify_relative", C, "Qual foi a receita do mês passado?", "clarification_needed", None),
    ("causal_refused", C, "Por que a receita caiu em janeiro de 2026?", "unsupported", None),
    ("no_data", C, "Qual foi a receita da categoria Café em janeiro de 2025?", "no_data", None),
    ("fixture_v04", "pg_fixture", "Qual foi a receita de novembro de 2026?", "answered", "bar"),
]
# Literal oracle (independent Python oracle / v0.4 fixture; never imported from the product).
ORACLE = {
    "total_revenue": lambda a: a["kpis"][0]["value"] == "1570594.54",
    "by_category": lambda a: [r["category"] for r in a["table"]["rows"][:3]] == ["Eletrônicos", "Casa", "Esportes"],
    "fixture_v04": lambda a: (a["figures"]["revenue"], a["figures"]["orders"]) == ("210.00", 2),
}
MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro"]


def shown(value, unit: str | None = None) -> str:
    """The UI's display of a backend value (lib/analytics.ts formatMoney/formatPct/formatMonth)."""
    if value is None:
        return "sem dados"
    text = str(value)
    if unit == "pct":
        return text.replace(".", ",") + "%"
    m = re.fullmatch(r"(-?)(\d+)\.(\d\d)", text)
    if m and unit in (None, "BRL"):
        return f"{m[1]}R$ {int(m[2]):,}".replace(",", ".") + f",{m[3]}"
    if re.fullmatch(r"\d{4}-\d\d", text):
        return f"{MONTHS[int(text[5:]) - 1]} de {text[:4]}"
    return text


def api(path: str):
    with urlopen(f"{API}{path}", timeout=10) as r:
        return json.loads(r.read())


def artifact(run_id: str, name: str):
    return api(f"/api/runs/{run_id}/artifacts/{name}")


def ask(page: Page, source: str, question: str) -> str:
    page.goto(UI)
    page.get_by_label("Question").wait_for(timeout=15_000)
    page.get_by_label("Data source").select_option(source)
    page.wait_for_timeout(800)  # catalog of the selected source
    page.get_by_label("Question").fill(question)
    before = parse_qs(urlparse(page.url).query).get("run", [None])[0]
    page.get_by_role("button", name="Analyze", exact=True).click()
    page.wait_for_function("(b) => { const r = new URLSearchParams(location.search).get('run'); return r && r !== b; }",
                           arg=before, timeout=15_000)
    run_id = parse_qs(urlparse(page.url).query)["run"][0]
    for _ in range(120):
        if api(f"/api/runs/{run_id}")["status"] in ("completed", "rejected", "error"):
            break
        page.wait_for_timeout(500)
    page.wait_for_timeout(2000)
    return run_id


def unit_of(column: str, metric: str | None) -> str | None:
    if column in ("revenue", "avg_ticket") or (column in ("delta_abs",) and metric in ("revenue", "avg_ticket")):
        return "BRL"
    if column in ("revenue_share", "delta_pct"):
        return "pct"
    return "count" if column in ("orders", "customers", "items_sold", "delta_abs") else None


def check_case(page: Page, slug: str, source: str, expected: str, chart: str | None, run_id: str) -> dict:
    info = api(f"/api/runs/{run_id}")
    answer = artifact(run_id, "analytics_answer.json")
    text = page.inner_text("main") if page.locator("main").count() else page.inner_text("body")
    checks = {"outcome": answer["outcome"] == expected, "source_recorded": info.get("source") == source}
    if source == C:
        checks["source_shown"] = "commerce" in text.lower()
    if expected in ("answered",):
        checks["review_approved"] = info["review_verdict"] == "APPROVED"
        checks["table_shown"] = page.locator("table").count() >= 1
        checks["chart_svg"] = page.locator("svg[role=img]").count() >= 1
        if source == C:
            checks["chart_type"] = (answer["chart"] or {}).get("type") == chart
            checks["line_drawn"] = (page.locator(".chart__line").count() >= 1) == (chart == "line")
            checks["kpis_shown"] = all(shown(k["value"], k["unit"]) in text for k in answer["kpis"])
            cells = [shown(v, unit_of(col, answer["metric"])) for row in answer["table"]["rows"]
                     for col, v in row.items()]
            missing = [c for c in cells if c not in text]
            checks["table_values_match_api"] = not missing
            checks["review_shown"] = "Independent review" in text and "APPROVED" in text
        if slug in ORACLE:
            checks["oracle"] = ORACLE[slug](answer)
    else:
        checks["no_kpi_numbers"] = page.locator(".kpi").count() == 0
        checks["message_shown"] = (answer["message"] or "")[:40] in text
    return {"info": info, "answer": answer, "checks": checks}


def csv_download(page: Page, name: str) -> list[list[str]]:
    with page.expect_download(timeout=10_000) as dl:
        page.get_by_role("button", name="Export CSV").click()
    path = OUT / name
    dl.value.save_as(str(path))
    return list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    results, ok = [], True
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for width, height in ((1440, 900), (1366, 768)):
            page = browser.new_page(viewport={"width": width, "height": height}, accept_downloads=True)
            sign_in(page)
            errors: list[str] = []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            cases = CASES if width == 1440 else [c for c in CASES if c[0] in
                                                 ("timeseries", "top5_products", "forbidden_rj", "share_products")]
            for slug, source, question, expected, chart in cases:
                run_id = ask(page, source, question)
                r = check_case(page, slug, source, expected, chart, run_id)
                page.screenshot(path=str(OUT / f"ui_{slug}_{width}.png"), full_page=True)
                passed = all(r["checks"].values())
                ok &= passed
                results.append({"case": slug, "viewport": width, "question": question, "source": source,
                                "run_id": run_id, "outcome": r["answer"]["outcome"],
                                "verdict": r["info"]["review_verdict"], "checks": r["checks"], "passed": passed})
                print(("PASS " if passed else "FAIL ") + f"{slug}@{width}", run_id,
                      {k: v for k, v in r["checks"].items() if not v})
            if width == 1440:
                # Real download of the real answer (by_category), then the formula guard with a rewritten artifact.
                run_id = ask(page, C, "Mostre a receita por categoria em novembro de 2026.")
                rows = csv_download(page, "export_by_category.csv")
                table = artifact(run_id, "analytics_answer.json")["table"]
                real_ok = rows[0] == table["columns"] and len(rows) == len(table["rows"]) + 1 and \
                    [r[0] for r in rows[1:]] == [str(x[table["columns"][0]]) for x in table["rows"]]

                def poison(route):
                    body = json.loads(route.fetch().text())
                    body["table"]["rows"][0][body["table"]["columns"][0]] = "=1+1"
                    body["table"]["rows"][1][body["table"]["columns"][0]] = "@SUM(A1)"
                    route.fulfill(json=body)

                page.route("**/artifacts/analytics_answer.json", poison)
                page.goto(f"{UI}/?view=ask&run={run_id}")
                page.wait_for_timeout(3000)
                guarded = csv_download(page, "export_formula_guard.csv")
                page.unroute("**/artifacts/analytics_answer.json")
                guard_ok = guarded[1][0] == "'=1+1" and guarded[2][0] == "'@SUM(A1)"
                ok &= real_ok and guard_ok
                results.append({"case": "csv_export", "run_id": run_id, "real_download_matches_table": real_ok,
                                "formula_guard": guard_ok, "passed": real_ok and guard_ok})
                print(("PASS " if real_ok and guard_ok else "FAIL ") + "csv_export", real_ok, guard_ok)
                for view in ("explorer", "governance", "analyses"):
                    page.goto(f"{UI}/?view={view}")
                    page.wait_for_timeout(2500)
                    page.screenshot(path=str(OUT / f"view_{view}_{width}.png"), full_page=True)
            results.append({"case": "console_errors", "viewport": width, "errors": errors[:10],
                            "passed": not errors})
            ok &= not errors
            page.close()
        browser.close()
    (OUT / "ui_smoke.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
