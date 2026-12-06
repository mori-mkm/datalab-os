"""ANALYTICS-006 evaluator regressions (T4): gaps found by attacking the gateway, not by the implementers' tests.
Both failed when written (MEDIUM-1/MEDIUM-2) and pass after the lead's fixes; kept as regressions."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from conftest import gateway_token, operator_client

from datalab.gateway.core import issue


def test_describe_resource_accepts_a_real_governed_resource_name(settings, monkeypatch):
    """Every resource the catalogs publish is schema-qualified (`analytics_commerce.orders`,
    `datalab.sales.orders`), but the registry pattern ^[a-z][a-z0-9_]{0,63}$ forbids the dot: describe_resource
    can never succeed (bare names -> not_found, qualified names -> invalid_arguments)."""
    import datalab.api.analytics as analytics

    catalog = {"available": True, "resources": [
        {"name": "analytics_commerce.orders", "columns": [{"name": "order_id", "type": "bigint"}]}]}
    monkeypatch.setattr(analytics, "source_catalog", lambda settings_, source: catalog)
    token = gateway_token(settings, "catalog_reader")
    with operator_client(settings) as client:
        env = client.post("/api/gateway/call", headers={"Authorization": f"Bearer {token}"},
                          json={"tool": "describe_resource",
                                "arguments": {"source": "pg_commerce", "resource": "analytics_commerce.orders"}}).json()
    assert env["ok"], env["error"]
    assert env["result"]["resource"]["columns"] == [{"name": "order_id", "type": "bigint"}]


def test_operator_session_dies_with_its_token(settings):
    """A session cookie must not outlive the operator token it was exchanged for (rotation, expiry, revocation).
    Today the in-memory session stays valid for 12 h whatever happens to principals.json."""
    with operator_client(settings) as client:
        sid = client.post("/api/session", json={"token": gateway_token(settings, "operator")}).cookies["datalab_session"]
        client.headers.pop("Authorization")
        client.cookies.set("datalab_session", sid)
        assert client.get("/api/runs").status_code == 200

        path = settings.gateway_state_dir / "principals.json"
        entries = json.loads(path.read_text(encoding="utf-8"))
        entries["operator"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        path.write_text(json.dumps(entries), encoding="utf-8")
        assert client.get("/api/runs").status_code == 401  # expired token -> its session is gone

        issue(settings.gateway_state_dir, "operator")  # rotation also revokes
        assert client.get("/api/runs").status_code == 401
