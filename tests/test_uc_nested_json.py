"""A01 regression (ANALYTICS-005 evaluator F3): deeply nested JSON from the runtime raises RecursionError, not
ValueError; the host must still answer with a typed error, never HTTP 500."""


import httpx
import pytest
from fastapi.testclient import TestClient

from datalab.analytics_db import uc_engine
from datalab.config import Settings

DEEP = b"[" * 200_000 + b"]" * 200_000


@pytest.fixture
def deep_runtime(monkeypatch):
    monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(
        lambda req: httpx.Response(200, content=DEEP, headers={"content-type": "application/json"})))


def test_catalog_never_raises_on_deeply_nested_body(deep_runtime):
    out = uc_engine.catalog(Settings(uc_runtime_url="http://runtime.test"))
    assert out["available"] is False


def test_api_catalog_never_500_on_deeply_nested_body(deep_runtime, tmp_path):
    from datalab.api.app import create_app

    s = Settings(workspace_dir=tmp_path / "ws", llm_mode="off", handoff_delay=0, demo_delay=0,
                 uc_runtime_url="http://runtime.test")
    with TestClient(create_app(s), raise_server_exceptions=False) as client:
        r = client.get("/api/analytics/catalog?source=uc_commerce")
    assert r.status_code == 200, r.status_code
