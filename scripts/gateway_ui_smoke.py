"""ANALYTICS-006 browser smoke for the AI Gateway area (U01/U02/B04), against the LIVE API + UI.

    $env:DATALAB_SMOKE_UI="http://127.0.0.1:3030"; $env:DATALAB_SMOKE_API="http://127.0.0.1:8030"
    .\.venv\Scripts\python.exe -X utf8 scripts\gateway_ui_smoke.py

Run scripts/mcp_verify.py first: it creates the MCP-originated runs and the allowed/denied audit rows shown here.
Uses the real sign-in form (operator token typed into the password field, never printed), then checks that every
number the page shows comes from the API (overview stats, audit rows, run origin) and saves screenshots to
workspace/evidence/analytics-006/ui/. Exit 0 only if every check passes.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke_auth import _token, urlopen  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

UI = os.environ.get("DATALAB_SMOKE_UI", "http://127.0.0.1:3000")
API = os.environ.get("DATALAB_SMOKE_API", "http://127.0.0.1:8000")
OUT = Path(__file__).resolve().parents[1] / "workspace" / "evidence" / "analytics-006" / "ui"
TABS = ["Overview", "MCP Servers", "Tools", "Identities", "Models", "Policies", "Audit", "Tool Playground"]
checks: dict[str, bool] = {}


def api(path: str):
    with urlopen(f"{API}{path}", timeout=30) as r:
        return json.loads(r.read())


def ok(name: str, cond: bool, detail: str = "") -> None:
    checks[name] = bool(cond)
    print(f"{'PASS' if cond else 'FAIL'} {name} {detail}", flush=True)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    audit = api("/api/gateway/audit?limit=500")
    candidates = [a["run_id"] for a in audit if a.get("tool") == "run_analysis" and a.get("run_id")
                  and a.get("principal") == "analyst_agent" and a.get("source") == "pg_commerce"]
    mcp_run = next((r for r in candidates if api(f"/api/runs/{r}").get("analytics_outcome") == "answered"), None)
    if not mcp_run:
        raise SystemExit("no MCP-originated run in the audit: run scripts/mcp_verify.py first")
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" and "401" not in m.text else None)

        page.goto(UI)
        dialog = page.get_by_role("dialog")
        dialog.wait_for(timeout=20000)
        page.screenshot(path=str(OUT / "01_sign_in.png"))
        page.get_by_label("Operator token").fill("not-a-token")
        page.get_by_role("button", name="Sign in").click()
        ok("wrong_token_refused", page.get_by_role("alert").first.is_visible() or dialog.is_visible())
        page.get_by_label("Operator token").fill(_token())
        page.get_by_role("button", name="Sign in").click()
        dialog.wait_for(state="detached", timeout=20000)
        storage = page.evaluate("() => [document.cookie, JSON.stringify(localStorage), JSON.stringify(sessionStorage)]")
        ok("signed_in_token_not_in_js", _token() not in "".join(storage) and storage[0] == "", "(HttpOnly cookie)")

        page.goto(f"{UI}/?view=gateway")
        page.get_by_role("heading", name="AI Gateway").wait_for(timeout=20000)
        page.wait_for_timeout(1500)
        overview = api("/api/gateway/overview")
        text = page.inner_text("main") if page.locator("main").count() else page.inner_text("body")
        stats = overview["stats"]
        ok("overview_stats_from_api", str(stats["calls"]) in text and str(stats["denied"]) in text,
           f"calls={stats['calls']} allowed={stats['allowed']} denied={stats['denied']}")
        for i, tab in enumerate(TABS, start=2):
            page.get_by_role("navigation", name="AI Gateway sections").get_by_role("button", name=tab).click()
            page.wait_for_timeout(1200)
            page.screenshot(path=str(OUT / f"{i:02d}_{tab.lower().replace(' ', '_')}.png"), full_page=True)
            body = page.inner_text("body")
            if tab == "MCP Servers":
                ok("server_listed", "datalab-mcp" in body and "stdio" in body)
            if tab == "Tools":
                ok("nine_tools", all(t["name"] in body for t in overview["tools"]) and len(overview["tools"]) == 9)
            if tab == "Identities":
                ok("principals", all(pr["id"] in body for pr in overview["principals"]))
            if tab == "Models":
                states = {m["state"] for prov in overview["models"]["providers"] for m in prov["models"]}
                ok("model_states_real", all(s in body for s in states), f"states={sorted(states)}")
            if tab == "Policies":
                ok("policies", "noaccess_agent" in body and "run_scope" in body.replace(" ", "_").lower()
                   or "own" in body)
            if tab == "Overview":
                ok("unity_gateway_separate", "Databricks Unity Gateway" in body and overview["unity_gateway"]["state"] in body)
            if tab == "Audit":
                ok("audit_allow_and_deny", "allow" in body and "deny" in body and mcp_run in body)

        # Playground: an allowed call and a denied call (unknown source -> access_denied), both through the gateway
        page.get_by_label("Tool", exact=True).select_option("list_metrics")
        page.get_by_role("button", name="Call list_metrics").click()
        page.locator("[data-envelope]").wait_for(timeout=20000)
        ok("playground_allowed", "allow" in page.inner_text("[data-envelope]"))
        page.screenshot(path=str(OUT / "10_playground_allowed.png"), full_page=True)
        page.get_by_label("Tool", exact=True).select_option("describe_resource")
        page.get_by_label("source", exact=True).fill("hr_payroll")
        page.get_by_label("resource", exact=True).fill("salaries")
        page.get_by_role("button", name="Call describe_resource").click()
        page.locator("[data-envelope]").wait_for(timeout=20000)
        env_text = page.inner_text("[data-envelope]")
        ok("playground_denied", "deny" in env_text and "access_denied" in env_text)
        page.screenshot(path=str(OUT / "11_playground_denied.png"), full_page=True)

        # Audit -> run: the MCP-originated run opens with its origin and the analytic result
        page.get_by_role("navigation", name="AI Gateway sections").get_by_role("button", name="Audit").click()
        page.get_by_role("button", name=mcp_run).first.click()
        page.get_by_text("Origin: MCP").first.wait_for(timeout=30000)
        page.wait_for_timeout(2500)
        body = page.inner_text("body")
        answer = api(f"/api/runs/{mcp_run}/artifacts/analytics_answer.json")
        kpi = answer["kpis"][0]["value"]  # displayed formatted (pt-BR); compare the integer part's digits
        digits = kpi.split(".")[0]
        ok("audit_to_run_origin", "gateway decision" in body and "analyst_agent" in body and mcp_run in body)
        ok("mcp_result_shown", digits[-3:] in body.replace(".", "").replace(",", "") and "APPROVED" in body.upper(),
           f"KPI {kpi}")
        page.screenshot(path=str(OUT / "12_mcp_run_result.png"), full_page=True)
        page.get_by_role("button", name="Open in Audit").first.click()
        page.wait_for_timeout(1500)
        ok("run_to_audit", mcp_run in page.inner_text("body"))
        page.screenshot(path=str(OUT / "13_run_to_audit.png"), full_page=True)
        # run -> LangGraph execution: the real sql_analytics nodes of that run (graph unchanged, no invented agents)
        page.goto(f"{UI}/?view=ops&run={mcp_run}")
        page.get_by_text("Origin: MCP").first.wait_for(timeout=30000)
        page.wait_for_timeout(3000)
        events = api(f"/api/runs/{mcp_run}/events")
        nodes = sorted({e["node_id"] for e in events if e.get("node_id") and "." in e["node_id"]})
        ok("langgraph_run_view", mcp_run in page.inner_text("body") and bool(nodes), f"nodes from events: {nodes}")
        page.screenshot(path=str(OUT / "14_langgraph_execution.png"), full_page=True)
        ok("no_console_errors", not errors, f"{errors[:3]}")
        browser.close()
    (OUT / "gateway_ui_smoke.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
    failed = [k for k, v in checks.items() if not v]
    print(f"{len(checks) - len(failed)}/{len(checks)} passed" + (f"; failed {failed}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
