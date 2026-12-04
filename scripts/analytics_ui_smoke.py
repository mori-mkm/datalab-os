"""Gate C (V09) browser smoke for the Analytics tab. Needs the API on :8000 and the UI on :3000.

    .\\.venv\\Scripts\\python.exe -m pip install playwright   # dev-only; drives the system Microsoft Edge
    .\\.venv\\Scripts\\python.exe scripts\\analytics_ui_smoke.py

Asks real questions in the UI, then checks that what the page shows matches the artifacts the API serves for
the same run (the UI must not compute or invent values). Screenshots + a JSON summary go to
workspace/evidence/analytics-001/ (git-ignored). Exit code 0 only if every check passed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen

from playwright.sync_api import Page, sync_playwright

UI, API = "http://127.0.0.1:3000", "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parents[1] / "workspace" / "evidence" / "analytics-001"
CASES = [  # (slug, question, expected outcome in analytics_answer.json)
    ("monthly", "Qual foi a receita de novembro de 2026?", "answered"),
    ("ranking", "Qual produto teve maior receita em novembro de 2026?", "answered"),
    ("comparison", "Compare a receita de outubro e novembro de 2026", "answered"),
    ("no_metric", "Compare outubro e novembro de 2026", "clarification_needed"),
    ("forbidden_rj", "Qual foi a receita do RJ em novembro de 2026?", "forbidden"),
    ("no_year", "Qual foi a receita de novembro?", "clarification_needed"),
]


def api(path: str):
    with urlopen(f"{API}{path}", timeout=10) as r:
        return json.loads(r.read())


def ask(page: Page, question: str) -> str:
    page.get_by_label("Question").fill(question)
    before = parse_qs(urlparse(page.url).query).get("run", [None])[0]
    page.get_by_role("button", name="Ask", exact=True).click()
    page.wait_for_function("(b) => { const r = new URLSearchParams(location.search).get('run'); return r && r !== b; }",
                           arg=before, timeout=10_000)
    run_id = parse_qs(urlparse(page.url).query)["run"][0]
    for _ in range(120):  # wait for the backend to finish the run
        if api(f"/api/runs/{run_id}")["status"] in ("completed", "rejected", "error"):
            break
        page.wait_for_timeout(500)
    page.wait_for_timeout(1500)  # let the tab fetch the artifacts
    return run_id


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    results, ok = [], True
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(UI)
        page.get_by_role("button", name="Analytics", exact=True).click()
        page.get_by_role("heading", name="Profile").wait_for(timeout=10_000)
        for slug, question, expected in CASES:
            run_id = ask(page, question)
            info = api(f"/api/runs/{run_id}")
            answer = json.loads(urlopen(f"{API}/api/runs/{run_id}/artifacts/analytics_answer.json").read())
            text = page.inner_text("body")
            checks = {
                "run_mode_analytics": info["mode"] == "analytics",
                "outcome": answer["outcome"] == expected,
                "message_shown": answer["message"] in text,
            }
            if expected == "answered":
                checks["verdict_approved"] = info["review_verdict"] == "APPROVED"
                checks["chart_svg"] = page.locator("svg[role=img]").count() == 1
                checks["table"] = page.locator(".tabpane table").count() >= 1
                checks["sql_shown"] = "SELECT" in text.upper() and "analytics_sp.orders_sp" in text
                checks["identity_shown"] = "datalab_analyst_sp" in text
                cells = [str(v) for row in answer["table"]["rows"] for v in row.values()]
                checks["table_values_match_api"] = all(c in text for c in cells)
                checks["chart_values_match_api"] = all(pt["value"] in text for pt in answer["chart"]["points"])
            else:
                checks["no_chart"] = page.locator("svg[role=img]").count() == 0
                checks["no_query_ran"] = "Executed queries" not in text
            page.screenshot(path=str(OUT / f"ui_{slug}.png"), full_page=True)
            passed = all(checks.values())
            ok &= passed
            results.append({"case": slug, "question": question, "run_id": run_id, "status": info["status"],
                            "verdict": info["review_verdict"], "outcome": answer["outcome"],
                            "figures": answer.get("figures"), "checks": checks, "passed": passed})
            print(("PASS " if passed else "FAIL ") + slug, run_id, {k: v for k, v in checks.items() if not v})
        browser.close()
    (OUT / "ui_smoke.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
