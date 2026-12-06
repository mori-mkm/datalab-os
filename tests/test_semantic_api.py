"""ANALYTICS-003 (no DB): source registry, run/source API and commerce catalog/preview (AC04, AC12).

Settings never carry a reachable commerce DSN here: these tests cover the paths that must not touch a database.
"""

from __future__ import annotations

import json
import time

import pytest
from pydantic import SecretStr

from datalab.analytics_db import executor

FAKE = "postgresql://commerce_user:s3cret-pw@db.invalid:5999/commerce"


@pytest.fixture
def client_for():
    from fastapi.testclient import TestClient

    from datalab.api.app import create_app  # lazy: importing the app module loads the root .env

    clients = []

    def make(settings):
        c = TestClient(create_app(settings))
        clients.append(c.__enter__())
        return c

    yield make
    for c in clients:
        c.__exit__(None, None, None)


def _wait(client, run_id: str, timeout: float = 30) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        info = client.get(f"/api/runs/{run_id}").json()
        if info["status"] not in ("waiting", "running"):
            return info
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _no_secret(text: str) -> None:
    for word in ("s3cret", "db.invalid", "5999", "commerce_user", "postgresql://", "password"):
        assert word not in text


def test_sources_registry_public_view(client_for, settings):
    settings.commerce_dsn = SecretStr(FAKE)
    body = client_for(settings).get("/api/analytics/sources").json()
    assert body == [
        {"id": "pg_fixture", "label": "PostgreSQL fixture (v0.4, SP)", "status": "available", "engine": "rules-v1",
         "configured": False},
        {"id": "pg_commerce", "label": "PostgreSQL commerce (semântico)", "status": "available",
         "engine": "semantic-v1", "configured": True},
        {"id": "uc_commerce", "label": "Unity Catalog commerce (v0.6)", "status": "reserved",
         "engine": "unity-catalog", "configured": False},
    ]
    text = json.dumps(body)
    _no_secret(text)
    assert "datalab_" not in text and "role" not in text


@pytest.mark.parametrize(("source", "detail"), [("pg_unknown", "unknown source"), ("uc_commerce", "source reserved"),
                                                ("", "unknown source")])
def test_post_run_rejects_unknown_and_reserved_sources(client_for, settings, source, detail):
    response = client_for(settings).post("/api/runs", json={"mode": "analytics", "question": "Receita",
                                                           "source": source})
    assert response.status_code == 422 and response.json()["detail"] == detail  # "" is not "absent" (F7)


def test_post_without_source_is_a_fixture_run(client_for, settings):
    client = client_for(settings)
    info = client.post("/api/runs", json={"mode": "analytics", "question": "Qual o CPF dos clientes?"}).json()
    assert info["source"] == "pg_fixture"
    done = _wait(client, info["run_id"])
    assert done["status"] == "completed" and done["analytics_outcome"] == "forbidden"
    intent = client.get(f"/api/runs/{info['run_id']}/artifacts/analytics_intent.json").json()
    assert intent["parser"] == "rules-v1" and "version" not in intent  # v0.4 artifact shape, no new keys


def test_unconfigured_commerce_source_fails_closed_without_fallback(client_for, settings):
    settings.analytics_dsn = SecretStr(FAKE)  # a fixture DSN must never be used for pg_commerce
    client = client_for(settings)
    info = client.post("/api/runs", json={"mode": "analytics", "source": "pg_commerce",
                                          "question": "Qual foi a receita de outubro de 2026?"}).json()
    assert info["source"] == "pg_commerce"
    done = _wait(client, info["run_id"])
    assert done["status"] == "error" and "not_configured" in done["error"]
    _no_secret(done["error"])
    assert set(done["artifacts"]) == set()  # run errored before any artifact set was finalized
    events = client.get(f"/api/runs/{info['run_id']}/events").json()
    _no_secret(json.dumps(events))
    assert events[-1]["event_type"] == "run_failed"


def test_commerce_refusal_run_needs_no_database(client_for, settings):
    client = client_for(settings)
    info = client.post("/api/runs", json={"mode": "analytics", "source": "pg_commerce",
                                          "question": "Receita do RJ em outubro de 2026"}).json()
    done = _wait(client, info["run_id"])
    assert (done["status"], done["analytics_outcome"], done["source"]) == ("completed", "forbidden", "pg_commerce")
    assert set(done["artifacts"]) == {"analytics_intent.json", "analytics_answer.json"}
    intent = client.get(f"/api/runs/{info['run_id']}/artifacts/analytics_intent.json").json()
    answer = client.get(f"/api/runs/{info['run_id']}/artifacts/analytics_answer.json").json()
    assert (intent["version"], intent["reason"], answer["version"], answer["source"]) == (
        "intent-v2", "out_of_scope_region", "answer-v2", "pg_commerce")
    assert answer["claims"] == [] and answer["table"] is None


def test_default_catalog_is_unchanged(client_for, settings):
    body = client_for(settings).get("/api/analytics/catalog").json()
    assert set(body) == {"available", "error", "profile", "resources", "metric", "examples", "observed",
                         "enforcement"}
    assert body["profile"] == executor.PROFILE and body["error"] == "not_configured"
    assert body == client_for(settings).get("/api/analytics/catalog?source=pg_fixture").json()


def test_commerce_catalog_without_database(client_for, settings):
    body = client_for(settings).get("/api/analytics/catalog?source=pg_commerce").json()
    assert set(body) == {"available", "error", "source", "profile", "resources", "observed", "enforcement",
                         "semantic", "suggested"}
    assert (body["available"], body["error"], body["source"]) == (False, "not_configured", "pg_commerce")
    assert body["profile"] == executor.COMMERCE_PROFILE
    assert set(body["semantic"]) >= {"metrics", "dimensions", "filters", "allowed", "coverage", "ranking"}
    assert body["semantic"]["filters"]["region"] == ["SP", "MG", "PR", "RS"]
    assert set(body["suggested"]) == {"total", "by_dimension", "timeseries", "compare", "share"}


def test_commerce_catalog_db_down_is_unavailable_and_sanitized(client_for, settings):
    settings.commerce_dsn = SecretStr("postgresql://u:s3cret-pw@127.0.0.1:1/x?connect_timeout=2")
    response = client_for(settings).get("/api/analytics/catalog?source=pg_commerce")
    assert response.status_code == 200 and response.json()["error"] == "unavailable"
    assert "s3cret" not in response.text


@pytest.mark.parametrize("url", [
    "/api/analytics/catalog?source=pg_unknown", "/api/analytics/catalog?source=uc_commerce",
    "/api/analytics/preview/analytics_commerce.orders?source=uc_commerce",
    "/api/analytics/preview/analytics_commerce.orders?source=nope",
    "/api/analytics/preview/analytics_commerce.customers?source=pg_commerce",
    "/api/analytics/preview/commerce.orders?source=pg_commerce",
    "/api/analytics/preview/analytics_sp.products?source=pg_commerce",
    "/api/analytics/preview/analytics_commerce.orders",  # a commerce view is not a fixture resource
])
def test_unknown_source_or_resource_is_404_without_io(client_for, settings, monkeypatch, url):
    def no_io(*_a, **_k):
        raise AssertionError("must not connect")

    monkeypatch.setattr(executor, "_session", no_io)
    settings.commerce_dsn = SecretStr(FAKE)
    settings.analytics_dsn = SecretStr(FAKE)
    assert client_for(settings).get(url).status_code == 404


def test_commerce_preview_not_configured(client_for, settings):
    body = client_for(settings).get("/api/analytics/preview/analytics_commerce.products?source=pg_commerce").json()
    assert (body["available"], body["error"], body["rows"]) == (False, "not_configured", [])
    assert body["sql"] == executor.COMMERCE_PREVIEWS["analytics_commerce.products"]
