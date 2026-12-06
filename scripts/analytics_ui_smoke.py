"""Browser smoke for Ask Data (ANALYTICS-001 Gate C, adapted to the ANALYTICS-002 workspace).

Needs the API and a UI built against it: defaults :8000/:3000; override with DATALAB_SMOKE_UI / DATALAB_SMOKE_API.

    .\\.venv\\Scripts\\python.exe -m pip install playwright   # dev-only; drives the system Microsoft Edge
    .\\.venv\\Scripts\\python.exe scripts\\analytics_ui_smoke.py

Asks real questions in the UI, then checks that what the page shows matches the artifacts the API serves for
the same run (the UI must not compute or invent values). Screenshots + a JSON summary go to
workspace/evidence/analytics-001/ (git-ignored). Exit code 0 only if every check passed.
"""

from __future__ import annotations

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
OUT = Path(__file__).resolve().parents[1] / "workspace" / "evidence" / "analytics-002"
CASES = [  # (slug, question, expected outcome in analytics_answer.json)
    ("october", "Qual foi a receita de outubro de 2026?", "answered"),
    ("by_product", "Qual foi a receita por produto em novembro de 2026?", "answered"),
    ("comparison_suggested", "Compare a receita de outubro e novembro de 2026.", "answered"),
    ("monthly", "Qual foi a receita de novembro de 2026?", "answered"),
    ("ranking", "Qual produto teve maior receita em novembro de 2026?", "answered"),
    ("comparison", "Compare a receita de outubro e novembro de 2026", "answered"),
    ("no_metric", "Compare outubro e novembro de 2026", "clarification_needed"),
    ("forbidden_rj", "Qual foi a receita do RJ em novembro de 2026?", "forbidden"),
    ("no_year", "Qual foi a receita de novembro?", "clarification_needed"),
    ("unsupported", "Quantos pedidos em outubro de 2026?", "unsupported"),
]
# Frozen oracle (literals, never imported from the product), checked against the run's analytics_answer.json.
ORACLE = {
    "october": lambda f: (f["revenue"], f["orders"]) == ("300.00", 2),
    "monthly": lambda f: (f["revenue"], f["orders"]) == ("210.00", 2),
    "comparison": lambda f: (f["delta"], f["pct"]) == ("-90.00", "-30.00"),
    "comparison_suggested": lambda f: (f["delta"], f["pct"], f["earlier"]["revenue"], f["later"]["revenue"])
    == ("-90.00", "-30.00", "300.00", "210.00"),
}


MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
          "novembro", "dezembro"]


def shown(value) -> str:
    """How the UI displays a backend value (it formats, never recomputes): 300.00 -> R$ 300,00, 2026-10 ->
    outubro de 2026. Values here stay < 1000, so no thousands separator is needed."""
    text = str(value)
    if re.fullmatch(r"-?\d+\.\d\d", text):
        sign, number = ("-", text[1:]) if text.startswith("-") else ("", text)
        return f"{sign}R$ {number.replace('.', ',')}"
    if re.fullmatch(r"\d{4}-\d\d", text):
        return f"{MONTHS[int(text[5:]) - 1]} de {text[:4]}"
    return text


def api(path: str):
    with urlopen(f"{API}{path}", timeout=10) as r:
        return json.loads(r.read())


def ask(page: Page, question: str) -> str:
    # v0.5 made pg_commerce the default source; these v0.4 oracle cases are about the frozen fixture.
    page.get_by_label("Data source").select_option("pg_fixture")
    page.wait_for_timeout(800)  # catalog of the selected source
    page.get_by_label("Question").fill(question)
    before = parse_qs(urlparse(page.url).query).get("run", [None])[0]
    page.get_by_role("button", name="Analyze", exact=True).click()
    page.wait_for_function("(b) => { const r = new URLSearchParams(location.search).get('run'); return r && r !== b; }",
                           arg=before, timeout=10_000)
    run_id = parse_qs(urlparse(page.url).query)["run"][0]
    for _ in range(120):  # wait for the backend to finish the run
        if api(f"/api/runs/{run_id}")["status"] in ("completed", "rejected", "error"):
            break
        page.wait_for_timeout(500)
    page.wait_for_timeout(1500)  # let the view fetch the artifacts
    sql = page.locator("summary", has_text="SQL executed")
    if sql.count():
        sql.first.click()  # technical details are collapsed by default
    return run_id


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    results, ok = [], True
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        sign_in(page)
        for slug, question, expected in CASES:
            page.goto(UI)  # landing = Ask Data with no run selected
            page.get_by_label("Question").wait_for(timeout=10_000)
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
                checks["table"] = page.locator("table").count() >= 1
                checks["sql_shown"] = "SELECT" in text.upper() and "analytics_sp.orders_sp" in text
                checks["identity_shown"] = "datalab_analyst_sp" in text
                cells = [shown(v) for row in answer["table"]["rows"] for v in row.values()]
                checks["table_values_match_api"] = all(c in text for c in cells)
                checks["chart_values_match_api"] = all(shown(pt["value"]) in text and shown(pt["label"]) in text
                                                       for pt in answer["chart"]["points"])
                if slug in ORACLE:
                    checks["oracle"] = ORACLE[slug](answer["figures"])
            else:
                checks["no_chart"] = page.locator("svg[role=img]").count() == 0
                checks["no_query_ran"] = "SQL executed" not in text
                checks["no_kpis"] = page.locator(".kpi").count() == 0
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
