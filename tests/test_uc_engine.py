"""ANALYTICS-004 C3/C5 + ANALYTICS-005 A01: the uc_commerce engine without a container.

Host side (`run_all`, `catalog`) talks to the REAL `uc_runtime.Handler` on a local loopback server; the runtime side
(`native_run`, `native_catalog`) talks to a fake Unity Catalog through `uc_engine._TRANSPORT` (httpx.MockTransport).
Only DuckDB's `unity_catalog` ATTACH is replaced (`_duck`): tiny local tables in an attached `uc` catalog. The native
extension and the real storage are covered by tests/test_uc_live.py.
"""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from datalab.analytics_db import uc_engine, uc_runtime, verification
from datalab.analytics_db.executor import AnalyticsDbError
from datalab.analytics_db.intent import parse
from datalab.analytics_db.uc_engine import TABLES, UC_PROFILE, catalog, queries_for, run_all, to_duckdb

CLIENT = "api-client-token-41be"  # fake API->runtime service token (C7)
TOKEN = "uc-test-token-7f3a9c"  # fake; must never appear in artifacts, events or errors
SECRET = "vended-secret-91be"  # fake vended secret key; same rule
ROLE = UC_PROFILE["role"]
TS = "2026-12-04T19:43:44+00:00"
UC, RUNTIME = "http://uc.test", "http://runtime.test"
SHA = {t: hashlib.sha256(t.encode()).hexdigest() for t in ("orders", "order_items", "products", "customers")}
NOV = "Qual foi a receita de novembro de 2026?"
SELF_CHECKS = [uc_engine._row("runtime_isolation", "identity", "isolation", "enforced", "fake self-check"),
               uc_engine._row("runtime_network", "credential", "network", "enforced", "fake self-check")]
STORAGE = [uc_engine._row("storage_anonymous_denied", "storage", "anonymous", "enforced", "fake storage probe")]

DDL = [
    "CREATE TABLE uc.sales.orders (order_id INT, order_date DATE, customer_id INT, region VARCHAR, status VARCHAR)",
    "INSERT INTO uc.sales.orders VALUES (1, '2026-11-03', 10, 'SP', 'completed'), (2, '2026-11-20', 11, 'MG', "
    "'completed'), (3, '2026-11-21', 10, 'SP', 'cancelled'), (4, '2026-10-31', 11, 'MG', 'completed')",
    "CREATE TABLE uc.sales.order_items (order_id INT, line_no INT, sku VARCHAR, quantity INT, "
    "unit_price DECIMAL(12,2), net_line_amount DECIMAL(12,2))",
    "INSERT INTO uc.sales.order_items VALUES (1, 1, 'A', 1, 10.00, 10.00), (1, 2, 'B', 2, 5.50, 11.00), "
    "(2, 1, 'A', 1, 10.00, 9.99), (3, 1, 'A', 5, 10.00, 50.00), (4, 1, 'B', 1, 5.50, 5.50)",
    "CREATE TABLE uc.sales.products (sku VARCHAR, name VARCHAR, category VARCHAR)",
    "INSERT INTO uc.sales.products VALUES ('A', 'Alpha', 'Casa'), ('B', 'Beta', 'Café')",
    "CREATE TABLE uc.sales.customers (customer_id INT, name VARCHAR, segment VARCHAR, region VARCHAR)",
    "INSERT INTO uc.sales.customers VALUES (10, 'x', 'varejo', 'SP'), (11, 'y', 'empresa', 'MG')",
]


def _intent(question: str = NOV) -> dict:
    intent = parse(question, source="uc_commerce")
    assert intent["outcome"] == "supported", intent
    return intent


class FakeUC:
    """Routes the UC REST calls of the runtime. `over` maps 'METHOD path-suffix' to a status code (error body) or a
    ready httpx.Response; `cred`/`table` patch the JSON bodies of the credential / table responses."""

    def __init__(self, over=None, email=ROLE, me=None, cred=None, table=None):
        self.over, self.email, self.me, self.cred, self.table, self.calls = over or {}, email, me, cred, table, []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append(f"{req.method} {path}")
        for key, resp in self.over.items():
            m, suffix = key.split(" ", 1)
            if req.method == m and path.endswith(suffix):
                return resp if isinstance(resp, httpx.Response) else \
                    httpx.Response(resp, json={"error_code": "PERMISSION_DENIED"})
        if req.headers.get("Authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error_code": "UNAUTHENTICATED"})
        api = uc_engine.API
        if path == uc_engine.ME:
            return httpx.Response(200, json=self.me if self.me is not None else
                                  {"userName": self.email, "emails": [{"value": self.email}]})
        if path.startswith(f"{api}/tables/datalab.sales."):
            name = path.rsplit(".", 1)[1]
            body = {"table_id": f"id-{name}", "storage_location": f"s3://datalab-lake/sales/{name}",
                    "comment": f"snapshot {TS}; analytics_commerce.{name}; sha256 {SHA[name]}",
                    "columns": [{"name": "c", "type_text": "string"}]}
            return httpx.Response(200, json={**body, **(self.table or {})})
        if path == f"{api}/temporary-table-credentials":
            body = json.loads(req.content)
            if body["operation"] != "READ":
                return httpx.Response(403, json={"error_code": "PERMISSION_DENIED"})
            name = body["table_id"][3:]
            cred = {"url": f"s3://datalab-lake/sales/{name}", "expiration_time": 1767225600000,
                    "aws_temp_credentials": {"access_key_id": "AKIAFAKE", "secret_access_key": SECRET,
                                             "session_token": "session-fake"}}
            return httpx.Response(200, json={**cred, **(self.cred or {})})
        if path == f"{api}/catalogs":
            return httpx.Response(200, json={"catalogs": [{"name": "datalab", "comment": "pilot"}]})
        if path == f"{api}/schemas":
            return httpx.Response(200, json={"schemas": [{"full_name": "datalab.sales", "comment": None}]})
        if path.startswith(f"{api}/permissions/"):
            kind = path.split("/")[-2]
            priv = {"catalog": "USE CATALOG", "schema": "USE SCHEMA", "table": "SELECT"}[kind]
            return httpx.Response(200, json={"privilege_assignments": [{"principal": ROLE, "privileges": [priv]}]})
        if path == f"{api}/tables/{uc_engine.RESTRICTED}":
            return httpx.Response(403, json={"error_code": "PERMISSION_DENIED"})
        return httpx.Response(404)


@pytest.fixture(scope="module")
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), uc_runtime.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


@pytest.fixture
def stack(monkeypatch, tmp_path, server):
    """install(**FakeUC kwargs) -> FakeUC. runtime.test is forwarded to the real Handler; uc.test is the fake UC.
    `stack.ducks` counts DuckDB connections opened (0 means nothing was read)."""
    import duckdb

    token_file = tmp_path / "runtime_token"
    token_file.write_text(TOKEN, "utf-8")
    monkeypatch.setattr(uc_runtime, "ENDPOINT", UC)
    monkeypatch.setattr(uc_runtime, "TOKEN_FILE", token_file)
    client_hash = tmp_path / "client.sha256"
    client_hash.write_text(hashlib.sha256(CLIENT.encode()).hexdigest(), "utf-8")
    monkeypatch.setattr(uc_runtime, "CLIENT_HASH_FILE", client_hash)
    monkeypatch.setattr(uc_runtime, "self_checks", lambda: [dict(r) for r in SELF_CHECKS])
    monkeypatch.setattr(uc_runtime, "storage_checks", lambda c: [dict(r) for r in STORAGE])
    real = httpx.HTTPTransport()
    ducks: list[str] = []

    def duck(token, endpoint):
        assert (token, endpoint) == (TOKEN, UC)
        ducks.append(endpoint)
        con = duckdb.connect(":memory:")
        con.execute("ATTACH ':memory:' AS uc")
        con.execute("CREATE SCHEMA uc.sales")
        for sql in DDL:
            con.execute(sql)
        return con

    monkeypatch.setattr(uc_engine, "_duck", duck)

    def install(**kw) -> FakeUC:
        uc = FakeUC(**kw)

        def route(req: httpx.Request) -> httpx.Response:
            if req.url.host != "runtime.test":
                return uc(req)
            fwd = httpx.Request(req.method, f"http://127.0.0.1:{server}{req.url.raw_path.decode()}",
                                headers={"content-type": req.headers.get("content-type", ""),
                                         "authorization": req.headers.get("authorization", "")}, content=req.content)
            resp = real.handle_request(fwd)
            try:
                return httpx.Response(resp.status_code, content=resp.read(),
                                      headers={"content-type": "application/json"})
            finally:
                resp.close()

        monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(route))
        return uc

    install.ducks, install.token_file = ducks, token_file
    yield install
    real.close()


def _settings(url=RUNTIME):
    return SimpleNamespace(uc_runtime_url=url, uc_runtime_token=SecretStr(CLIENT))


def _run(intent: dict, kind: str = "answer", events=None) -> dict:
    return run_all(_settings(), UC_PROFILE, queries_for(intent, kind),
                   on_decision=(events.append if events is not None else None), intent=intent, kind=kind)


def _secrets_absent(*texts) -> None:
    blob = " ".join(t if isinstance(t, str) else json.dumps(t, default=str) for t in texts)
    assert TOKEN not in blob and SECRET not in blob and "session-fake" not in blob


# ---------- allowed path (runtime rebuilds the SQL, reads the attached catalog) ----------

def test_total_revenue_and_artifact_fields(stack):
    stack()
    events: list[dict] = []
    intent = _intent()
    out = _run(intent, events=events)
    assert out["current_user"] == ROLE and out["profile"] == UC_PROFILE and "decisions" not in out
    (q,) = out["queries"]
    assert q["rows"] == [{"revenue": "30.99"}]  # 10.00 + 11.00 + 9.99; cancelled and October excluded
    assert q["sql"] == queries_for(intent, "answer")[0]["sql"]  # pre-translation SQL kept for sql_provenance
    assert q["executed_sql"] == to_duckdb(q["sql"]) != q["sql"]  # what DuckDB actually ran (U01)
    assert q["engine"] == "duckdb+unity_catalog"
    assert q["uc_tables"] == ["datalab.sales.order_items", "datalab.sales.orders"]
    assert q["decision"] == [{"table": t, "get_table": 200, "credentials": "READ 200", "location_ok": True}
                             for t in ("datalab.sales.order_items", "datalab.sales.orders")]
    assert q["snapshot"] == {"exported_at": TS, "sha256": {"datalab.sales.order_items": SHA["order_items"],
                                                           "datalab.sales.orders": SHA["orders"]}}
    assert q["params"] == {"start": "2026-11-01", "end": "2026-12-01"}
    assert [e["decision"] for e in events] == ["allowed", "allowed"]
    assert {e["resource"] for e in events} == set(q["uc_tables"])
    assert all(e["principal"] == ROLE and e["source"] == "uc_commerce" and e["engine"] == "duckdb+unity_catalog"
               and e["credential"] == {"operation": "READ", "scope": f"s3://datalab-lake/sales/{e['resource'].rsplit('.', 1)[1]}",
                                       "expires_at_ms": 1767225600000} for e in events)
    _secrets_absent(out, events)


def test_by_product_month_and_verification_types(stack):
    stack()
    answer, total = _run(_intent("Top 1 produtos por receita em novembro de 2026"))["queries"]
    # LIMIT = limit + 1 is the builder's truncation probe: one row kept, truncated
    assert (answer["rows"], answer["truncated"]) == ([{"key": "Alpha", "revenue": "19.99"}], True)
    assert total["rows"] == [{"revenue": "30.99"}]
    ts = _run(_intent("Evolução mensal da receita de outubro a novembro de 2026"))
    assert [r["key"] for r in ts["queries"][0]["rows"]] == ["2026-10", "2026-11"]  # to_char -> strftime
    v = _run(_intent("Qual o ticket médio de novembro de 2026?"), "verify")["queries"][0]["rows"][0]
    assert v["revenue"] == "30.99" and v["orders"] == 2 and v["avg_ticket"] == "15.50"  # 15.495 -> 15.50 as in PG
    assert v["revenue_share"] == "100.00" and isinstance(v["items_sold"], int)


def test_filters_use_list_params(stack):
    stack()
    q = _run(_intent("Qual foi a receita de novembro de 2026 na região MG?"))["queries"][0]
    assert q["rows"] == [{"revenue": "9.99"}] and q["params"]["region"] == ["MG"]


def test_snapshot_without_fingerprint_gives_null_sha(stack):
    stack(table={"comment": f"snapshot {TS}; no fingerprint"})
    q = _run(_intent())["queries"][0]
    assert q["snapshot"] == {"exported_at": TS, "sha256": {"datalab.sales.order_items": None,
                                                           "datalab.sales.orders": None}}


# ---------- denials fail closed (G02/G08/G11 at unit level) ----------

@pytest.mark.parametrize("over", [{"GET /tables/datalab.sales.orders": 403},
                                  {"POST /temporary-table-credentials": 403}])
def test_denied_table_fails_closed_with_event(stack, over):
    stack(over=over)
    events: list[dict] = []
    with pytest.raises(AnalyticsDbError) as exc:
        _run(_intent(), events=events)
    assert exc.value.code == "access_denied" and "HTTP 403" in str(exc.value)
    assert events[-1]["decision"] == "denied" and events[-1]["credential"] is None
    assert stack.ducks == []  # nothing read
    _secrets_absent(str(exc.value), events)


def test_401_is_auth_failed_never_a_denial(stack):
    stack(over={"GET /tables/datalab.sales.orders": 401})
    events: list[dict] = []
    with pytest.raises(AnalyticsDbError) as exc:
        _run(_intent(), events=events)
    assert exc.value.code == "auth_failed" and "HTTP 401" in str(exc.value)
    assert "denied" not in {e["decision"] for e in events} and stack.ducks == []


def test_wrong_token_is_auth_failed(stack):
    stack()
    stack.token_file.write_text("other-token", "utf-8")
    with pytest.raises(AnalyticsDbError) as exc:
        _run(_intent())
    assert exc.value.code == "auth_failed" and "other-token" not in str(exc.value)


def test_missing_token_file_is_not_configured(stack):
    stack()
    stack.token_file.unlink()
    with pytest.raises(AnalyticsDbError) as exc:
        _run(_intent())
    assert exc.value.code == "not_configured"


@pytest.mark.parametrize("over", [{"POST /temporary-table-credentials": 500},
                                  {"POST /temporary-table-credentials": httpx.Response(200, text="<html>")}])
def test_vending_failure_fails_closed_without_fallback(stack, over):
    """G11: no credential -> unavailable, DuckDB never opened (no root/static credential to fall back on)."""
    uc = stack(over=over)
    with pytest.raises(AnalyticsDbError) as exc:
        _run(_intent())
    assert exc.value.code == "unavailable" and stack.ducks == []
    assert sum(c.endswith("temporary-table-credentials") for c in uc.calls) == 1


def test_wrong_principal_fails_closed_before_reading(stack):
    """A token of another principal (e.g. admin) must not execute anything (reviewer MINOR, 05/12)."""
    uc = stack(email="admin")
    with pytest.raises(AnalyticsDbError) as err:
        _run(_intent())
    assert err.value.code == "unsafe_role" and stack.ducks == []
    assert not any("/tables/" in c for c in uc.calls)


def test_host_rejects_queries_other_than_the_builder_before_calling(stack):
    uc = stack()
    intent = _intent()
    with pytest.raises(ValueError):
        run_all(_settings(), UC_PROFILE, [{"purpose": "answer", "params": {},
                                           "sql": "SELECT 1 FROM analytics_commerce.secret"}], intent=intent)
    with pytest.raises(ValueError):  # verify SQL sent as "answer"
        run_all(_settings(), UC_PROFILE, queries_for(intent, "verify"), intent=intent, kind="answer")
    with pytest.raises(ValueError):  # no intent: nothing for the runtime to rebuild from
        run_all(_settings(), UC_PROFILE, queries_for(intent, "answer"))
    with pytest.raises(ValueError):
        run_all(_settings(), {**UC_PROFILE, "role": "admin"}, queries_for(intent, "answer"), intent=intent)
    assert uc.calls == []


def test_not_configured():
    intent = _intent()
    for settings in (_settings(None), SimpleNamespace()):
        with pytest.raises(AnalyticsDbError) as exc:
            run_all(settings, UC_PROFILE, queries_for(intent, "answer"), intent=intent)
        assert exc.value.code == "not_configured"


def test_dialect_translation():
    assert to_duckdb("SELECT to_char(o.order_date, 'YYYY-MM') AS key WHERE x = ANY(%(region)s) LIMIT %(limit)s") == \
        "SELECT strftime(o.order_date, '%Y-%m') AS key WHERE x = ANY($region) LIMIT $limit"
    assert to_duckdb("ROUND(SUM(a) / NULLIF(COUNT(b), 0), 2)") == "dl_round(SUM(a) / NULLIF(COUNT(b), 0), 2)"
    assert set(TABLES) == {f"analytics_commerce.{t}" for t in ("orders", "order_items", "products", "customers")}
    assert sorted(TABLES.values()) == sorted(UC_PROFILE["resources"])
    assert uc_engine.RESTRICTED not in TABLES.values()


# ---------- A01 host side: every malformed / unexpected runtime answer is a typed error ----------

def _host(monkeypatch, handler) -> None:
    monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(handler))


def _respond(status: int = 200, **kw):
    return lambda req: httpx.Response(status, **kw)


def _raise(exc_type):
    def handler(req):
        raise exc_type("boom " + TOKEN)
    return handler


@pytest.fixture
def valid_body(stack) -> dict:
    """A genuine /v1/query answer for NOV (answer kind), taken from the real Handler."""
    stack()
    with httpx.Client(transport=uc_engine._TRANSPORT, headers={"authorization": f"Bearer {CLIENT}"}) as c:
        r = c.post(f"{RUNTIME}/v1/query", json={"intent": _intent(), "kind": "answer"})
    assert r.status_code == 200
    return r.json()


def _host_run(events=None):
    intent = _intent()
    return run_all(_settings(), UC_PROFILE, queries_for(intent, "answer"),
                   on_decision=events.append if events is not None else None, intent=intent)


@pytest.mark.parametrize("handler,code", [
    (_raise(httpx.ConnectError), "unavailable"),
    (_raise(httpx.ReadTimeout), "timeout"),
    (_raise(httpx.ConnectTimeout), "timeout"),
    (_raise(httpx.RemoteProtocolError), "unavailable"),
    (_respond(200, text="<html>" + TOKEN), "unavailable"),
    (_respond(200, content=b"\xff\xfe\x00garbage"), "unavailable"),
    (_respond(200, json=[1, 2]), "unavailable"),
    (_respond(200, content=b"null"), "unavailable"),
    (_respond(502, json=[{"error": {"code": "unavailable", "message": "x"}}]), "unavailable"),
    (_respond(500, text="Internal Server Error"), "unavailable"),
    (_respond(400, json={"error": {"code": "root", "message": "x"}}), "unavailable"),  # unknown code
    (_respond(400, json={"error": {"code": "access_denied"}}), "unavailable"),  # missing message
    (_respond(400, json={"error": {"code": "access_denied", "message": 3}}), "unavailable"),  # wrong type
    (_respond(400, json={"error": {"code": "access_denied", "message": "x", "token": "t"}}), "unavailable"),
    (_respond(400, json={"code": "access_denied", "message": "x"}), "unavailable"),  # not under "error"
], ids=["down", "read-timeout", "connect-timeout", "protocol", "html", "bad-bytes", "array", "null", "error-array",
        "500-text", "unknown-code", "error-missing-field", "error-wrong-type", "error-extra-field", "error-unwrapped"])
def test_a01_run_all_transport_and_body_failures(monkeypatch, handler, code):
    _host(monkeypatch, handler)
    events: list[dict] = []
    with pytest.raises(AnalyticsDbError) as exc:
        _host_run(events)
    assert exc.value.code == code and events == []
    assert TOKEN not in str(exc.value) and exc.value.__cause__ is None
    assert exc.value.__context__ is None or exc.value.__suppress_context__


@pytest.mark.parametrize("code", ["unavailable", "timeout", "unsafe_role", "query_failed", "not_configured",
                                  "access_denied", "auth_failed"])
def test_a01_run_all_error_codes_pass_through(monkeypatch, code):
    _host(monkeypatch, _respond(403 if code == "access_denied" else 400,
                                json={"error": {"code": code, "message": "m" * 500}}))
    with pytest.raises(AnalyticsDbError) as exc:
        _host_run()
    assert exc.value.code == code and len(exc.value.message) == 200  # auth_failed stays auth_failed


def test_a01_auth_failed_with_any_status_is_never_access_denied(monkeypatch):
    for status in (401, 403, 502):
        _host(monkeypatch, _respond(status, json={"error": {"code": "auth_failed", "message": "token expired"}}))
        with pytest.raises(AnalyticsDbError) as exc:
            _host_run()
        assert exc.value.code == "auth_failed"


def test_a01_error_decisions_are_forwarded_only_when_valid(monkeypatch, valid_body):
    denied = {"source": "uc_commerce", "principal": ROLE, "resource": "datalab.sales.orders", "decision": "denied",
              "engine": "duckdb+unity_catalog", "duration_ms": 3, "snapshot": None, "credential": None}
    _host(monkeypatch, _respond(403, json={"error": {"code": "access_denied", "message": "denied",
                                                     "decisions": [denied]}}))
    events: list[dict] = []
    with pytest.raises(AnalyticsDbError) as exc:
        _host_run(events)
    assert exc.value.code == "access_denied" and events == [denied]
    _host(monkeypatch, _respond(403, json={"error": {"code": "access_denied", "message": "denied",
                                                     "decisions": [{**denied, "decision": "maybe"}]}}))
    events = []
    with pytest.raises(AnalyticsDbError) as exc:
        _host_run(events)
    assert exc.value.code == "unavailable" and events == []


def _mut(fn):
    def apply(body):
        fn(body)
        return body
    return apply


@pytest.mark.parametrize("mutate,code", [
    (_mut(lambda b: b.pop("current_user")), "unavailable"),
    (_mut(lambda b: b["queries"][0].pop("executed_sql")), "unavailable"),
    (_mut(lambda b: b["queries"][0].update(row_count="1")), "unavailable"),
    (_mut(lambda b: b["queries"][0].update(truncated=0)), "unavailable"),
    (_mut(lambda b: b["queries"][0].update(rows={"revenue": "1"})), "unavailable"),
    (_mut(lambda b: b.update(extra=1)), "unavailable"),
    (_mut(lambda b: b["queries"][0].update(token="x")), "unavailable"),
    (_mut(lambda b: b["decisions"][0].update(credential={"operation": "READ", "scope": "s3://x", "expires_at_ms": 1,
                                                         "secret_access_key": "k"})), "unavailable"),
    (_mut(lambda b: b["queries"][0].update(engine="postgres")), "unavailable"),
    (_mut(lambda b: b["queries"][0]["decision"][0].update(get_table=403)), "unavailable"),
    (_mut(lambda b: b["queries"][0]["decision"][0].update(credentials="READ_WRITE 200")), "unavailable"),
    (_mut(lambda b: b["decisions"][0].update(source="pg_commerce")), "unavailable"),
    (_mut(lambda b: b.update(profile={**UC_PROFILE, "role": "admin"})), "unsafe_role"),
    (_mut(lambda b: b.update(current_user="admin")), "unsafe_role"),
    (_mut(lambda b: b["queries"][0].update(sql=b["queries"][0]["sql"] + " OR 1 = 1")), "unavailable"),
    (_mut(lambda b: b["queries"][0].update(purpose="verify")), "unavailable"),
    (_mut(lambda b: b["queries"].append(dict(b["queries"][0]))), "unavailable"),
    (_mut(lambda b: b.update(queries=[])), "unavailable"),
    (_mut(lambda b: b["queries"][0]["params"].update(start="2020-01-01")), "unavailable"),
    (_mut(lambda b: b["queries"][0].update(executed_sql="SELECT 1")), "unavailable"),
], ids=["missing-user", "missing-executed-sql", "row-count-str", "truncated-int", "rows-dict", "extra-top",
        "extra-record", "extra-credential", "engine", "decision-403", "decision-write", "event-source",
        "profile", "principal", "sql", "purpose", "extra-query", "no-queries", "params", "executed-sql"])
def test_a01_run_all_rejects_unexpected_bodies(monkeypatch, valid_body, mutate, code):
    _host(monkeypatch, _respond(200, json=mutate(json.loads(json.dumps(valid_body)))))
    events: list[dict] = []
    with pytest.raises(AnalyticsDbError) as exc:
        _host_run(events)
    assert exc.value.code == code and events == []  # no decision emitted from a rejected answer


def test_a01_valid_body_is_accepted(monkeypatch, valid_body):
    _host(monkeypatch, _respond(200, json=valid_body))
    events: list[dict] = []
    assert _host_run(events)["queries"][0]["rows"] == [{"revenue": "30.99"}] and len(events) == 2


# ---------- A01 host side: catalog never raises ----------

def _catalog_body(**over) -> dict:
    body = {"available": True, "error": None, "source": "uc_commerce", "profile": UC_PROFILE, "resources": [],
            "observed": {"current_user": ROLE}, "enforcement": [], "discovered": {"catalogs": [], "schemas": []},
            "governance": [uc_engine._row("snapshot", "storage", "s", "configured", "d")],
            "engine": {"name": uc_engine.ENGINE, "native": True}, "snapshot": {"exported_at": TS}}
    return {**body, **over}


MALFORMED_CATALOG = [
    (_raise(httpx.ConnectError), "unavailable"),
    (_raise(httpx.ReadTimeout), "timeout"),
    (_respond(200, text="<html>"), "unavailable"),
    (_respond(200, json=[]), "invalid_response"),
    (_respond(200, content=b"null"), "invalid_response"),
    (_respond(500, json=_catalog_body()), "unavailable"),
    (_respond(200, json={k: v for k, v in _catalog_body().items() if k != "governance"}), "invalid_response"),
    (_respond(200, json=_catalog_body(available="maybe")), "invalid_response"),
    (_respond(200, json=_catalog_body(governance=[{**uc_engine._row("x", "storage", "l", "verified", "d"),
                                                   "status": "secure"}])), "invalid_response"),
    (_respond(200, json=_catalog_body(governance=[{**uc_engine._row("x", "vault", "l", "verified", "d")}])),
     "invalid_response"),
    (_respond(200, json=_catalog_body(token="t")), "invalid_response"),
    (_respond(200, json=_catalog_body(governance=[{**uc_engine._row("x", "storage", "l", "verified", "d"),
                                                   "secret": "s"}])), "invalid_response"),
    (_respond(200, json=_catalog_body(source="pg_commerce")), "invalid_response"),
    (_respond(200, json={k: v for k, v in _catalog_body().items() if k != "snapshot"}), "invalid_response"),
    (_respond(200, json=_catalog_body(snapshot={"exported_at": 1})), "invalid_response"),
    (_respond(200, json=_catalog_body(profile={**UC_PROFILE, "role": "admin"})), "unsafe_role"),
]
CATALOG_IDS = ["down", "timeout", "html", "array", "null", "500", "missing-field", "wrong-type", "bad-status",
               "bad-stage", "extra-field", "extra-row-field", "source", "no-snapshot", "snapshot-type", "profile"]


@pytest.mark.parametrize("handler,error", MALFORMED_CATALOG, ids=CATALOG_IDS)
def test_a01_catalog_never_raises(monkeypatch, handler, error):
    _host(monkeypatch, handler)
    out = catalog(_settings())
    assert (out["available"], out["error"], out["resources"], out["observed"]) == (False, error, [], None)
    assert {g["status"] for g in out["governance"]} == {"unavailable"} and len(out["governance"]) == 4
    assert out["profile"] == UC_PROFILE and TOKEN not in json.dumps(out)
    assert out["engine"] == {"name": "duckdb+unity_catalog", "native": None}  # nothing checked, nothing claimed
    assert out["snapshot"] == {"exported_at": None}
    uc_engine._Catalog.model_validate(out)  # the fallback body is itself a valid catalog


def test_catalog_not_configured_has_unavailable_stages():
    out = catalog(_settings(None))
    assert out["error"] == "not_configured" and [g["id"] for g in out["governance"]] == \
        ["uc_runtime", "uc_authorization", "storage_checks", "unity_gateway"]
    assert all(g["status"] == "unavailable" and "DATALAB_UC_RUNTIME_URL" in g["detail"] for g in out["governance"])


# ---------- catalog through the runtime (C5) ----------

EXPECTED_STATUS = {"uc_authorization": "verified", "uc_token": "configured", "runtime_isolation": "enforced",
                   "runtime_network": "enforced", "uc_principal": "verified", "uc_grants": "verified",
                   "uc_restricted_denied": "verified", "uc_write_denied": "verified",
                   "storage_anonymous_denied": "enforced", "sts_emulated": "experimental",
                   "credential_revocation": "not_enforced", "row_filters_masks": "unavailable",
                   "unity_gateway": "unavailable", "host_operator": "not_enforced", "snapshot": "configured"}


def test_catalog_allowed(stack):
    stack()
    out = catalog(_settings())
    assert out["available"] and out["error"] is None and out["source"] == "uc_commerce"
    assert out["observed"] == {"current_user": ROLE} and out["enforcement"] == []
    assert out["engine"] == {"name": "duckdb+unity_catalog", "native": True} and out["snapshot"] == {"exported_at": TS}
    assert [r["name"] for r in out["resources"]] == UC_PROFILE["resources"]
    assert out["resources"][0]["columns"] == [{"name": "c", "type": "string"}] and not out["resources"][0]["preview"]
    assert out["resources"][0]["storage_location"] == "s3://datalab-lake/sales/orders"
    assert out["discovered"] == {"catalogs": [{"name": "datalab", "comment": "pilot"}],
                                 "schemas": [{"full_name": "datalab.sales", "comment": None}]}
    assert {g["id"]: g["status"] for g in out["governance"]} == EXPECTED_STATUS
    assert {g["stage"] for g in out["governance"]} <= {"identity", "authorization", "credential", "engine", "storage",
                                                       "other"}
    _secrets_absent(out)


def test_catalog_wrong_principal_and_denied(stack):
    stack(email="someone@else", over={"GET /tables/datalab.sales.orders": 403})
    out = catalog(_settings())
    assert out["error"] == "access_denied" and not out["available"]
    status = {g["id"]: g["status"] for g in out["governance"]}
    assert status["uc_principal"] == "not_verified" and status["storage_checks"] == "not_verified"
    assert "storage_anonymous_denied" not in status  # probes skipped without an established identity


def test_catalog_runtime_without_token(stack):
    stack()
    stack.token_file.unlink()
    out = catalog(_settings())
    status = {g["id"]: g["status"] for g in out["governance"]}
    assert out["error"] == "not_configured" and status["uc_token"] == "unavailable" and "uc_principal" not in status


def test_catalog_uc_down_behind_runtime(stack, monkeypatch):
    stack(over={"GET ": 503, "POST ": 503})  # every UC path fails
    out = catalog(_settings())
    status = {g["id"]: g["status"] for g in out["governance"]}
    assert out["error"] == "unavailable" and out["observed"] is None
    assert status["uc_principal"] == status["uc_grants"] == "unavailable"
    assert status["uc_authorization"] == "not_verified"  # 503, not the expected 401


def test_l1_bad_token_is_not_a_verified_denial(stack):
    stack(over={f"GET /tables/{uc_engine.RESTRICTED}": 401})
    status = {g["id"]: g["status"] for g in catalog(_settings())["governance"]}
    assert status["uc_restricted_denied"] == "not_verified"


# ---------- runtime side, no container: _call / native_catalog / _authorize / native_run ----------

def _client(handler) -> httpx.Client:
    return httpx.Client(base_url=UC, headers={"Authorization": f"Bearer {TOKEN}"},
                        transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("handler,code", [
    (_respond(401, json={}), "auth_failed"),
    (_respond(403, json={}), "access_denied"),
    (_respond(404, json={}), "access_denied"),
    (_respond(500, json={}), "unavailable"),
    (_respond(503, text=TOKEN), "unavailable"),
    (_raise(httpx.ReadTimeout), "unavailable"),
    (_raise(httpx.ConnectError), "unavailable"),
    (_respond(200, json=[TOKEN]), "unavailable"),
    (_respond(200, json="x"), "unavailable"),
    (_respond(200, text="<html>" + TOKEN + "</html>"), "unavailable"),
], ids=["401", "403", "404", "500", "503", "timeout", "down", "array", "string", "html"])
def test_runtime_call_mapping(handler, code):
    with _client(handler) as c, pytest.raises(AnalyticsDbError) as exc:
        uc_engine._call(c, "GET", "/x", "what")
    assert exc.value.code == code and TOKEN not in str(exc.value)


@pytest.mark.parametrize("kw", [
    {"table": {"table_id": None}},
    {"table": {"columns": "c"}},
    {"table": {"columns": [1, None, {"name": 3}]}},
    {"table": {"comment": 7, "storage_location": ["x"]}},
    {"me": {"emails": "a@b", "userName": ROLE}},
    {"me": {"emails": [{"value": 1}], "userName": None}},
    {"me": {"emails": {"value": ROLE}}},
    {"over": {"GET /scim2/Me": httpx.Response(200, text="<html>")}},
    {"over": {"GET /tables/datalab.sales.orders": httpx.Response(200, text="<html>")}},
    {"over": {"GET /catalogs": httpx.Response(200, json={"catalogs": "x"})}},
    {"over": {"GET /catalogs": httpx.Response(200, json={"catalogs": [1, {"name": 2}]})}},
    {"over": {"GET /schemas": httpx.Response(200, json={"schemas": [None, {"full_name": 1}]})}},
    {"over": {"GET /permissions/catalog/datalab": httpx.Response(200, json={"privilege_assignments": "x"})}},
    {"over": {"GET /permissions/catalog/datalab": httpx.Response(200, json=[])}},
    {"over": {"GET ": httpx.Response(200, json=[]), "POST ": httpx.Response(200, json=[])}},
], ids=["no-table-id", "columns-str", "columns-junk", "comment-type", "emails-str", "emails-bad", "emails-dict",
        "me-html", "table-html", "catalogs-str", "catalogs-junk", "schemas-junk", "grants-str", "grants-array",
        "all-array"])
def test_native_catalog_malformed_uc_never_raises(kw):
    uc = FakeUC(**kw)
    old = uc_engine._TRANSPORT
    uc_engine._TRANSPORT = httpx.MockTransport(uc)
    try:
        out = uc_engine.native_catalog(TOKEN, UC, [], lambda c: [])
    finally:
        uc_engine._TRANSPORT = old
    uc_engine._Catalog.model_validate(out)  # what the host would accept
    _secrets_absent(out)


@pytest.mark.parametrize("cred,table", [
    ({"url": "s3://datalab-lake/sales/customers"}, None),  # another table's location
    ({"url": "s3://other-bucket/sales/orders"}, None),
    ({"url": None}, None),
    (None, {"storage_location": "s3://other-bucket/sales/orders"}),  # UC agrees, but outside the lake
    ({"url": "file:///C:/Windows/System32"}, {"storage_location": "file:///C:/Windows/System32"}),
    ({"aws_temp_credentials": {"access_key_id": "AKIAFAKE", "secret_access_key": SECRET}}, None),
    ({"aws_temp_credentials": {"access_key_id": "AKIAFAKE", "secret_access_key": "", "session_token": "s"}}, None),
    ({"aws_temp_credentials": "AKIAFAKE:" + SECRET}, None),
], ids=["other-table", "other-bucket", "no-url", "location-outside-lake", "file", "missing-key", "empty-key",
        "not-object"])
def test_authorize_rejects_unscoped_or_malformed_credential(cred, table):
    with _client(FakeUC(cred=cred, table=table)) as c, pytest.raises(AnalyticsDbError) as exc:
        uc_engine._authorize(c, "datalab.sales.orders")
    assert exc.value.code == "access_denied" and "vended credential rejected" in str(exc.value)
    _secrets_absent(str(exc.value))


def test_authorize_records_scope_not_the_credential():
    with _client(FakeUC()) as c:
        g = uc_engine._authorize(c, "datalab.sales.orders")
    assert g["location"] == "s3://datalab-lake/sales/orders" and g["expires"] == 1767225600000
    assert g["sha"] == SHA["orders"] and g["exported_at"] == TS
    _secrets_absent(g)


def _bad_intents():
    nov = _intent()
    pg = parse(NOV, source="pg_commerce")
    return [
        (nov, "explain"), (nov, ["answer"]), (nov, None),
        (pg, "answer"),  # valid intent, wrong source
        ({**nov, "metric": "password"}, "answer"),  # fails intent.validate
        ({**nov, "extra": 1}, "answer"),
        ({k: v for k, v in nov.items() if k != "period"}, "answer"),
        (parse("Qual o CPF dos clientes?", source="uc_commerce"), "answer"),  # refusal, not supported
        ("SELECT * FROM analytics_commerce.orders", "answer"),
        (None, "answer"), ([nov], "answer"),
    ]


@pytest.mark.parametrize("i", range(11))
def test_native_run_rejects_before_any_http_call(monkeypatch, i):
    intent, kind = _bad_intents()[i]
    calls: list[str] = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(500)

    monkeypatch.setattr(uc_engine, "_TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(uc_engine, "_duck", lambda *a: pytest.fail("DuckDB opened"))
    with pytest.raises(AnalyticsDbError) as exc:
        uc_engine.native_run(TOKEN, UC, intent, kind)
    assert exc.value.code == "query_failed" and calls == [] and TOKEN not in str(exc.value)


def test_runtime_handler_rejects_bad_requests(stack, server):
    stack()
    with httpx.Client(base_url=f"http://127.0.0.1:{server}", headers={"authorization": f"Bearer {CLIENT}"}) as c:
        assert c.post("/v1/query", content=b"x", headers={"content-type": "text/plain"}).status_code == 400
        assert c.post("/v1/query", content=b"{", headers={"content-type": "application/json"}).status_code == 400
        assert c.post("/v1/query", json={"intent": {}}).status_code == 400
        assert c.post("/v1/sql", json={"sql": "SELECT 1"}).status_code == 404
        r = c.post("/v1/query", json={"sql": "SELECT 1", "intent": "SELECT 1", "kind": "answer"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "query_failed"
        assert c.get("/healthz").json() == {"ok": True}


# ---------- end to end through the API (C2/C4/C5/C6) ----------

@pytest.fixture
def uc_client(settings, stack):
    from conftest import operator_client

    settings.uc_runtime_url = RUNTIME
    settings.uc_runtime_token = SecretStr(CLIENT)
    with operator_client(settings) as client:
        yield client


def _finish(client, question: str) -> tuple[dict, list[dict]]:
    import time

    info = client.post("/api/runs", json={"mode": "analytics", "source": "uc_commerce", "question": question})
    assert info.status_code == 202, info.text
    run_id, deadline = info.json()["run_id"], time.time() + 30
    while time.time() < deadline:
        done = client.get(f"/api/runs/{run_id}").json()
        if done["status"] not in ("waiting", "running"):
            return done, client.get(f"/api/runs/{run_id}/events").json()
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _uc_events(events: list[dict]) -> list[tuple[str, str, str]]:
    return [(e["node_id"], e["data"]["uc"]["resource"], e["data"]["uc"]["decision"])
            for e in events if e["event_type"] == "agent_status" and "uc" in e["data"]]


def test_api_uc_run_is_approved_with_uc_provenance(stack, uc_client, settings):
    stack()
    sources = uc_client.get("/api/analytics/sources").json()
    assert sources[2] == {"id": "uc_commerce", "label": "Unity Catalog commerce", "status": "available",
                          "engine": "unity-catalog", "configured": True}
    done, events = _finish(uc_client, NOV)
    assert (done["status"], done["source"]) == ("completed", "uc_commerce"), done.get("error")
    get = lambda name: uc_client.get(f"/api/runs/{done['run_id']}/artifacts/{name}").json()  # noqa: E731
    review, query, ver = get("analytics_review.json"), get("analytics_query.json"), get("analytics_verification.json")
    assert review["verdict"] == "APPROVED", [c for c in review["checks"] if not c["passed"]]
    assert get("analytics_intent.json")["source"] == get("analytics_answer.json")["source"] == "uc_commerce"
    for art in (query, ver):
        assert art["source"] == "uc_commerce" and art["current_user"] == ROLE and art["profile"] == UC_PROFILE
        for q in art["queries"]:
            assert q["engine"] == "duckdb+unity_catalog" and q["uc_tables"] and q["decision"]
            assert q["snapshot"]["exported_at"] == TS and q["executed_sql"] == to_duckdb(q["sql"])
    assert query["queries"][0]["rows"] == [{"revenue": "30.99"}]
    decided = _uc_events(events)
    assert ("sql_analyst.executor", "datalab.sales.orders", "allowed") in decided
    assert {d for _, _, d in decided} == {"allowed"}
    run_dir = settings.workspace_dir / done["run_id"]
    for p in run_dir.rglob("*"):
        if p.is_file():
            _secrets_absent(p.read_text("utf-8", errors="ignore"))
    _secrets_absent(events)


def test_api_uc_unavailable_fails_closed_without_fallback(monkeypatch, uc_client, settings):
    from pydantic import SecretStr

    settings.commerce_dsn = SecretStr("postgresql://u:pw@db.invalid:5999/commerce")  # must never be used
    _host(monkeypatch, _raise(httpx.ConnectError))
    done, events = _finish(uc_client, NOV)
    assert done["status"] == "error" and "unavailable" in done["error"] and done["source"] == "uc_commerce"
    assert "analytics_query.json" not in done["artifacts"] and events[-1]["event_type"] == "run_failed"
    catalog_ = uc_client.get("/api/analytics/catalog?source=uc_commerce").json()
    assert (catalog_["available"], catalog_["error"], catalog_["resources"]) == (False, "unavailable", [])
    assert catalog_["source"] == "uc_commerce" and "db.invalid" not in json.dumps(catalog_)


def test_api_uc_denied_table_fails_with_denied_event(stack, uc_client):
    stack(over={"GET /tables/datalab.sales.orders": 403})
    done, events = _finish(uc_client, NOV)
    assert done["status"] == "error" and "access_denied" in done["error"] and "HTTP 403" in done["error"]
    assert ("sql_analyst.executor", "datalab.sales.orders", "denied") in _uc_events(events)
    _secrets_absent(events, done["error"])


def test_api_uc_auth_failed_is_not_shown_as_denied(stack, uc_client):
    stack()
    stack.token_file.write_text("expired-token", "utf-8")
    done, events = _finish(uc_client, NOV)
    assert done["status"] == "error" and "auth_failed" in done["error"] and "access_denied" not in done["error"]
    assert "denied" not in {d for _, _, d in _uc_events(events)}


def test_api_uc_catalog_and_no_preview(stack, uc_client):
    stack()
    body = uc_client.get("/api/analytics/catalog?source=uc_commerce").json()
    assert body["available"] and body["source"] == "uc_commerce" and body["observed"] == {"current_user": ROLE}
    assert {"semantic", "suggested", "discovered", "governance", "engine"} <= set(body)
    _secrets_absent(body)
    for resource in ("analytics_commerce.orders", "datalab.sales.orders"):
        assert uc_client.get(f"/api/analytics/preview/{resource}?source=uc_commerce").status_code == 404


@pytest.mark.parametrize("handler,error", MALFORMED_CATALOG, ids=CATALOG_IDS)
def test_a01_api_catalog_never_500(monkeypatch, uc_client, handler, error):
    _host(monkeypatch, handler)
    r = uc_client.get("/api/analytics/catalog?source=uc_commerce")
    assert r.status_code == 200 and (r.json()["available"], r.json()["error"]) == (False, error)


# ---------- review: UC provenance and wording (Gate B findings, 05/12) ----------

def _reviewed(intent):
    from datalab.analytics_db import semantic_answer

    query = {"source": "uc_commerce", **_run(intent)}
    ver = {"source": "uc_commerce", **_run(intent, "verify")}
    return query, ver, semantic_answer.build_answer(intent, query)


def test_uc_review_rejects_wrong_uc_provenance(stack):
    """sql_provenance (UC only) fails if a record claims a table its SQL did not read."""
    from datalab.analytics_db import semantic_review

    stack()
    intent = _intent()
    with pytest.raises(ValueError):
        parse(NOV, source="pg_fixture")
    query, ver, answer = _reviewed(intent)
    status = lambda r: {c["id"]: c["passed"] for c in r["checks"]}  # noqa: E731
    assert semantic_review.review(intent, query, answer, ver)["verdict"] == "APPROVED"
    query["queries"][0]["uc_tables"] = ["datalab.sales.customers"]
    assert status(semantic_review.review(intent, query, answer, ver))["sql_provenance"] is False
    query, ver, answer = _reviewed(intent)
    query["queries"][0]["engine"] = "postgres"
    assert status(semantic_review.review(intent, query, answer, ver))["sql_provenance"] is False
    pg = {**query, "profile": {**UC_PROFILE, "id": "commerce_analyst"}}
    assert status(semantic_review.review(intent, pg, answer, ver))["identity"] is False


def test_h1_uc_answer_names_its_own_source_not_the_pg_profile(stack):
    from datalab.analytics_db import semantic_answer, semantic_review

    stack()
    intent = _intent()
    query, ver, answer = _reviewed(intent)
    text = answer["message"] + " ".join(answer["limitations"])
    assert "commerce_analyst" not in text and "Unity Catalog" in text and "NÃO sincronizado" in text
    assert semantic_review.review(intent, query, answer, ver)["verdict"] == "APPROVED"
    pg_scoped = {**answer, "limitations": [semantic_answer.LIMITATION["scope"]] + answer["limitations"][1:]}
    assert semantic_review.review(intent, query, pg_scoped, ver)["verdict"] == "REJECTED"


@pytest.mark.parametrize("tamper", [
    lambda q: q["decision"][0].update(credentials="READ 403"),
    lambda q: q["decision"][0].update(get_table=403),
    lambda q: q["decision"][0].update(location_ok=False),
    lambda q: q.update(decision=[]),
    lambda q: q["decision"].append({"table": uc_engine.RESTRICTED, "get_table": 200, "credentials": "READ 200",
                                    "location_ok": True}),
    lambda q: q.update(snapshot=None),
    lambda q: q["snapshot"].update(sha256={}),
    lambda q: q["snapshot"].update(exported_at=None),
])
def test_m1_review_rejects_tampered_uc_decision_or_snapshot(stack, tamper):
    from datalab.analytics_db import semantic_review

    stack()
    intent = _intent()
    query, ver, answer = _reviewed(intent)
    tamper(query["queries"][0])
    checks = {c["id"]: c["passed"] for c in semantic_review.review(intent, query, answer, ver)["checks"]}
    assert checks["sql_provenance"] is False


def test_review_rejects_snapshot_without_fingerprint(stack):
    from datalab.analytics_db import semantic_review

    stack(table={"comment": f"snapshot {TS}; no fingerprint"})
    intent = _intent()
    query, ver, answer = _reviewed(intent)
    checks = {c["id"]: c["passed"] for c in semantic_review.review(intent, query, answer, ver)["checks"]}
    assert checks["sql_provenance"] is False


def test_reviewer_wording_guard_is_two_sided(stack):
    from datalab.analytics_db import semantic_answer, semantic_review
    from datalab.analytics_db.semantic import LIMITATION

    stack()
    intent = _intent()
    query, ver, answer = _reviewed(intent)
    for bad in ({**answer, "message": semantic_answer.ANSWERED},
                {**answer, "limitations": answer["limitations"] + [LIMITATION["scope"]]}):
        assert semantic_review.review(intent, query, bad, ver)["verdict"] == "REJECTED"


# ---------- ANALYTICS-006 C7 / B03: runtime /v1/* only for the API's service credential ----------

@pytest.mark.parametrize("auth", [None, "Bearer wrong-token", "Basic " + CLIENT, "Bearer " + CLIENT + "x"])
def test_runtime_refuses_unauthenticated_clients_before_any_work(stack, server, auth):
    fake = stack()
    headers = {"authorization": auth} if auth else {}
    intent = parse("Qual foi a receita de novembro de 2026?", source="uc_commerce")
    with httpx.Client(base_url=f"http://127.0.0.1:{server}", headers=headers) as c:
        query = c.post("/v1/query", json={"intent": intent, "kind": "answer"})
        cat = c.get("/v1/catalog")
        health = c.get("/healthz")
    assert query.status_code == cat.status_code == 401
    assert query.json()["error"]["code"] == cat.json()["error"]["code"] == "auth_failed"
    assert health.status_code == 200
    assert stack.ducks == [] and fake.calls == []  # nothing reached UC or DuckDB
    assert TOKEN not in query.text + cat.text and CLIENT not in query.text + cat.text


def test_runtime_without_hash_file_refuses_everyone(stack, server, monkeypatch, tmp_path):
    stack()
    monkeypatch.setattr(uc_runtime, "CLIENT_HASH_FILE", tmp_path / "missing.sha256")
    with httpx.Client(base_url=f"http://127.0.0.1:{server}", headers={"authorization": f"Bearer {CLIENT}"}) as c:
        assert c.get("/v1/catalog").status_code == 401


def test_host_sends_the_service_token_and_maps_refusal_to_auth_failed(stack, monkeypatch):
    stack()
    intent = parse("Qual foi a receita de novembro de 2026?", source="uc_commerce")
    bad = SimpleNamespace(uc_runtime_url=RUNTIME, uc_runtime_token=SecretStr("not-the-token"))
    with pytest.raises(AnalyticsDbError) as exc:
        run_all(bad, UC_PROFILE, queries_for(intent, "answer"), intent=intent, kind="answer")
    assert exc.value.code == "auth_failed"
    assert catalog(bad)["error"] == "unavailable"  # catalog: fail closed, every row unavailable
    assert _run(intent)["profile"] == UC_PROFILE  # the right token works
