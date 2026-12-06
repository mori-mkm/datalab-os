"""T01: a 401 with the runtime's own token past `exp` is `auth_expired`; otherwise `auth_failed`; never a denial."""

import base64
import json
import time

from datalab.analytics_db import uc_engine, uc_runtime


def _jwt(exp: int) -> str:
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{part({'alg': 'none'})}.{part({'exp': exp})}.sig"


def test_auth_code_maps_expired_token():
    now = int(time.time())
    assert uc_runtime._auth_code("auth_failed", _jwt(now - 60)) == "auth_expired"
    assert uc_runtime._auth_code("auth_failed", _jwt(now + 3600)) == "auth_failed"
    assert uc_runtime._auth_code("auth_failed", "not-a-jwt") == "auth_failed"
    assert uc_runtime._auth_code("access_denied", _jwt(now - 60)) == "access_denied"  # a denial stays a denial
    assert uc_runtime._auth_code(None, _jwt(now - 60)) is None


def test_host_accepts_auth_expired_error():
    err = uc_engine._Error.model_validate({"code": "auth_expired", "message": "x"})
    assert err.code == "auth_expired"
