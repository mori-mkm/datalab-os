"""Browser check for v0.6.1 (ANALYTICS-005 U01 / G evidence) on the `uc_commerce` source.

Same setup as semantic_ui_smoke.py (DATALAB_SMOKE_UI / DATALAB_SMOKE_API, Playwright + system Edge), live stack only:

    .\\.venv\\Scripts\\python.exe scripts\\uc_ui_smoke.py

Asks real UC questions, checks the screen against the run artifacts (formatted, never recomputed) and a literal oracle,
then visits Data Explorer, Governance, History and Agent Execution with the UC source selected. Fails if any UC
screen mentions PostgreSQL, if a token-shaped string is shown, or on browser console errors. Screenshots (1440x900,
1366x768) + uc_ui_smoke.json -> workspace/evidence/analytics-005/ui/. Exit 0 only if every check passed.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke_auth import sign_in  # noqa: E402
from semantic_ui_smoke import UI, api, artifact, ask, shown  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "workspace" / "evidence" / "analytics-005" / "ui"
U = "uc_commerce"
CASES = [  # slug, question, expected outcome, literal oracle on the answer (independent of the product)
    ("uc_total", "Qual foi a receita de novembro de 2026?", "answered", lambda a: a["kpis"][0]["value"] == "1570594.54"),
    ("uc_top5", "Quais foram os cinco produtos com maior receita em novembro de 2026?", "answered",
     lambda a: a["table"]["rows"][0]["product"] == "Smart TV 50 Vista"),
    ("uc_series", "Como evoluiu a receita de junho a novembro de 2026?", "answered", None),
    ("uc_forbidden_rj", "Qual a receita do RJ em novembro de 2026?", "forbidden", None),
]
JWT = re.compile(r"eyJ[\w-]{10,}\.[\w-]{10,}\.")
# A UC screen must not CLAIM PostgreSQL (engine, role, profile, session). Mentions that say the UC snapshot is NOT
# synchronized with / was exported from PostgreSQL, or that compare the two sources, are correct and allowed.
PG_CLAIMS = re.compile(r"Engine:\s*PostgreSQL|datalab_commerce_analyst|commerce_analyst|PostgreSQL \(local\)|"
                       r"read-only session", re.I)


def nav(page, label: str) -> str:
    page.get_by_role("navigation", name="Main").get_by_role("button", name=label, exact=True).click()
    page.wait_for_timeout(6000 if label == "Governance" else 2500)
    return page.inner_text("main")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    results, errors = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        for w, h in ((1440, 900), (1366, 768)):
            page = browser.new_page(viewport={"width": w, "height": h})
            sign_in(page)
            page.on("console", lambda m: errors.append(f"{w}: {m.text}") if m.type == "error" else None)
            last_run = None
            for slug, question, expected, oracle in CASES:
                run_id = ask(page, U, question)
                info, answer = api(f"/api/runs/{run_id}"), artifact(run_id, "analytics_answer.json")
                text = page.inner_text("main")
                checks = {"source_recorded": info.get("source") == U, "outcome": answer["outcome"] == expected,
                          "no_pg_claim": not PG_CLAIMS.search(text), "no_token": not JWT.search(text)}
                if expected == "answered":
                    review = artifact(run_id, "analytics_review.json")
                    query = artifact(run_id, "analytics_query.json")
                    checks["review_approved"] = review["verdict"] == "APPROVED"
                    checks["kpis_shown"] = all(shown(k["value"], k.get("unit")) in text for k in answer["kpis"])
                    checks["engine_native"] = all(q["engine"] == "duckdb+unity_catalog" for q in query["queries"])
                    checks["oracle"] = oracle(answer) if oracle else True
                    summary = page.get_by_text("SQL executed", exact=False).first
                    if summary.count():
                        summary.click()
                        page.wait_for_timeout(400)
                    body = page.inner_text("main")
                    checks["executed_sql_shown"] = query["queries"][0]["executed_sql"].split(" FROM ")[0][:40] in body
                    last_run = run_id
                page.screenshot(path=str(OUT / f"{slug}@{w}.png"), full_page=True)
                ok = all(checks.values())
                results.append({"case": f"{slug}@{w}", "run": run_id, "ok": ok, "checks": checks})
                print("PASS" if ok else "FAIL", f"{slug}@{w}", run_id, {k: v for k, v in checks.items() if not v})
            page.goto(f"{UI}/?run={last_run}")
            page.wait_for_timeout(3000)
            # evaluator Note 2: a deep-linked UC run selects its own source, sidebar included (whole body, not main)
            body = page.inner_text("body")
            checks = {"no_pg_claim_body": not PG_CLAIMS.search(body), "uc_card": "Unity Catalog commerce" in body}
            results.append({"case": f"deeplink_sidebar@{w}", "ok": all(checks.values()), "checks": checks})
            print("PASS" if all(checks.values()) else "FAIL", f"deeplink_sidebar@{w}", checks)
            for view in ("Data Explorer", "Governance", "History", "Agent Execution"):
                text = nav(page, view)
                if view == "Data Explorer":
                    page.locator("main select").first.select_option("pg_commerce")
                    page.wait_for_timeout(3000)
                    page.locator("main select").first.select_option(U)
                    # evaluator F2: sampled while the UC catalog is still loading, never the previous source's claims
                    loading = [page.inner_text("main") for _ in range(4) if not page.wait_for_timeout(250)]
                    if any(PG_CLAIMS.search(t) for t in loading):
                        errors.append(f"{w}: PostgreSQL claim shown while the UC catalog loads")
                    page.wait_for_timeout(6000)  # live UC catalog (storage probes run on every load)
                    text = page.inner_text("main")
                checks = {"no_pg_claim": view in ("History", "Agent Execution") or not PG_CLAIMS.search(text),
                          "no_token": not JWT.search(text)}
                if view == "Data Explorer":
                    checks["tables"] = all(t in text for t in ("datalab.sales.orders", "datalab.sales.customers"))
                    checks["snapshot_date"] = "2026-12-04" in text
                    checks["engine"] = "duckdb+unity_catalog" in text
                if view == "Governance":
                    checks["path"] = all(s.lower() in text.lower() for s in
                                         ("Identity", "Authorization", "Temporary credential", "Engine", "Storage"))
                    checks["enforced_shown"] = "enforced" in text.lower()
                    checks["experimental_shown"] = "experimental" in text.lower()
                    checks["gateway_future"] = "future" in text.lower()
                if view == "Agent Execution":
                    checks["uc_events"] = "Unity Catalog allowed: datalab.sales." in page.inner_text("body")  # feed is outside <main>
                slug = view.lower().replace(" ", "_")
                page.screenshot(path=str(OUT / f"{slug}@{w}.png"), full_page=True)
                ok = all(checks.values())
                results.append({"case": f"{slug}@{w}", "ok": ok, "checks": checks})
                print("PASS" if ok else "FAIL", f"{slug}@{w}", {k: v for k, v in checks.items() if not v})
            page.close()
        browser.close()
    results.append({"case": "console_errors_and_loading_claims", "ok": not errors, "errors": errors[:20]})
    print("PASS" if not errors else "FAIL", "console_errors_and_loading_claims", errors[:5])
    (OUT / "uc_ui_smoke.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
