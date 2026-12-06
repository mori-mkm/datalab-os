"""Resource exhaustion regressions; no database or paid service required."""
import asyncio
import json
import threading
from concurrent.futures import TimeoutError

import pytest

from datalab.gateway.hardening import BodyLimitMiddleware, BoundedAuditLog, BoundedExecutor, ExecutorSaturated


def invoke_body(chunks, headers=(), cap=16):
    seen, sent = [], []

    async def app(scope, receive, send):
        seen.append(await receive())
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})
        seen.append(await receive())

    messages = iter([{"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
                     for i, chunk in enumerate(chunks)] + [{"type": "http.disconnect"}])

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    asyncio.run(BodyLimitMiddleware(app, cap)({"type": "http", "headers": list(headers)}, receive, send))
    return seen, sent


@pytest.mark.parametrize("headers", [(), ((b"transfer-encoding", b"chunked"),), ((b"content-length", b"1"),)])
def test_actual_body_limit_rejects_oversized_stream(headers):
    seen, sent = invoke_body([b"a" * 10, b"b" * 7], headers)
    assert not seen
    assert sent[0]["status"] == 413


def test_actual_body_limit_preserves_valid_body_and_disconnect():
    seen, sent = invoke_body([b"a" * 10, b"b" * 6])
    assert sent[0]["status"] == 200
    assert seen == [{"type": "http.request", "body": b"a" * 10 + b"b" * 6, "more_body": False},
                    {"type": "http.disconnect"}]


def test_timeout_keeps_slot_and_recovery():
    pool = BoundedExecutor(1)
    entered, release, available = threading.Event(), threading.Event(), threading.Event()

    def slow():
        entered.set()
        release.wait(5)
        return 42

    try:
        future = pool.submit(slow)
        assert entered.wait(2)
        future.add_done_callback(lambda _: available.set())
        with pytest.raises(TimeoutError):
            future.result(timeout=0.01)
        assert not future.cancel()
        for _ in range(10):
            with pytest.raises(ExecutorSaturated):
                pool.submit(lambda: "must not run")
        release.set()
        assert future.result(timeout=2) == 42
        assert available.wait(2)
        assert pool.submit(lambda: "recovered").result(timeout=2) == "recovered"
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_audit_aggregates_excess_by_principal(tmp_path):
    now = [0.0]
    log = BoundedAuditLog(tmp_path / "audit.jsonl", clock=lambda: now[0])
    limited = {"principal": "agent", "error_code": "rate_limited", "decision": "deny"}
    log.append(limited)
    for _ in range(100):
        log.append(limited)
    assert len(list(log.records())) == 1
    assert log.pending_count() == 100
    log.append({**limited, "principal": "other"})
    assert len(list(log.records())) == 2
    now[0] = 61
    log.append(limited)
    assert list(log.records())[-1]["rate_limited_suppressed_before"] == 100
    assert log.pending_count() == 0


def test_audit_rotation_preserves_order_and_bounded_files(tmp_path):
    path = tmp_path / "audit.jsonl"
    # Include legacy, oversized logs and malformed records.
    path.write_bytes(b"invalid\n" * 500)
    log = BoundedAuditLog(path, max_bytes=256)
    for i in range(60):
        log.append({"call_id": i, "principal": "agent", "decision": "allow"})
    assert len(list(tmp_path.glob("audit.jsonl*"))) == 3
    assert all(p.stat().st_size <= 256 for p in tmp_path.glob("audit.jsonl*"))
    rows = list(log.records())
    ids = [r["call_id"] for r in rows]
    assert ids == sorted(ids)
    assert ids[-1] == 59 and len(ids) < 60
    assert len(rows) > 1


def test_live_gateway_saturation_and_audit_aggregation(settings, monkeypatch):
    from conftest import operator_client
    from datalab.gateway import tools
    from datalab.gateway.registry import TOOLS

    with operator_client(settings, "analyst_agent") as client:
        gw = client.app.state.gateway
        gw._pool.shutdown(wait=True)
        gw._pool = BoundedExecutor(1)
        entered, release = threading.Event(), threading.Event()

        def slow(*args):
            entered.set()
            release.wait(5)
            return {}

        monkeypatch.setitem(TOOLS["list_metrics"], "timeout_s", 0.05)
        monkeypatch.setattr(tools, "list_metrics", slow)
        payload = {"tool": "list_metrics", "arguments": {}}
        try:
            assert client.post("/api/gateway/call", json=payload).json()["error"]["code"] == "timeout"
            assert entered.is_set()
            assert client.post("/api/gateway/call", json=payload).json()["error"]["code"] == "limit_exceeded"
            gw.policy["analyst_agent"]["limits"]["calls_per_min"] = 2
            for _ in range(12):
                assert client.post("/api/gateway/call", json=payload).json()["error"]["code"] == "rate_limited"
            assert len(gw.read_audit()) == 3
            assert gw.stats()["denied"] == 13  # saturation plus all 12 rate-limited calls
            assert gw._audit_log.pending_count() == 11
        finally:
            release.set()
            gw._pool.shutdown(wait=True)


def test_api_rejects_chunked_body_before_parsing(settings):
    from conftest import operator_client
    from datalab.api.app import MAX_BODY

    with operator_client(settings) as client:
        chunks = (chunk for chunk in (b"x" * (MAX_BODY // 2), b"y" * (MAX_BODY // 2 + 1)))
        response = client.post("/api/gateway/call", content=chunks, headers={"content-type": "application/json"})
        assert response.status_code == 413
        assert response.json()["detail"]["code"] == "limit_exceeded"
