"""Operator authentication for the browser smokes (ANALYTICS-006): every /api/* call needs a principal.

`urlopen` is a drop-in that adds the operator bearer token; `sign_in(page)` gives the browser context the operator
session cookie (Playwright's request context shares cookies with the page). The token is read from the git-ignored
infra/gateway/.state/tokens/operator.token and never printed. The real sign-in form is exercised by
scripts/gateway_ui_smoke.py; these smokes only need an authenticated session to keep testing what they tested before.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.request import Request
from urllib.request import urlopen as _urlopen

TOKEN_FILE = Path(__file__).resolve().parents[1] / "infra" / "gateway" / ".state" / "tokens" / "operator.token"
API = os.environ.get("DATALAB_SMOKE_API", "http://127.0.0.1:8000")


def _token() -> str:
    return TOKEN_FILE.read_text(encoding="utf-8").strip()


def urlopen(url: str, timeout: float = 10):
    return _urlopen(Request(url, headers={"Authorization": f"Bearer {_token()}"}), timeout=timeout)


def sign_in(page) -> None:
    r = page.request.post(f"{API}/api/session", data={"token": _token()})
    if r.status != 200:
        raise SystemExit(f"operator sign-in failed: HTTP {r.status}")
