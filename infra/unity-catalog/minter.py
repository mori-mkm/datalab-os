"""UC token minter (ANALYTICS-005 T01): the identity-issuance zone, separate from the runtime.

Holds the local IdP private key (mounted read-only, only here and in the admin tool). Every RENEW seconds it signs
a 5-minute id_token for the RUNTIME principal only (hard-coded: it cannot be asked for another identity, it has no
listener), exchanges it at UC /auth/tokens and atomically replaces /run/token/runtime_token, which the runtime
mounts read-only. Never prints the token.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

RUNTIME = "datalab-runtime@datalab.local"
ISSUER, AUDIENCE = "http://uc-idp:8080", "datalab-uc-local"
ENDPOINT = os.environ.get("UC_ENDPOINT", "http://uc-server:8080")
KEY, JWKS = Path("/run/keys/idp_private.pem"), Path("/run/keys/jwks.json")
OUT = Path("/run/token/runtime_token")
RENEW = int(os.environ.get("RENEW_SECONDS", "14400"))  # 4 h; UC access tokens last 8 h (server.properties)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def id_token() -> str:
    key = serialization.load_pem_private_key(KEY.read_bytes(), password=None)
    kid = json.loads(JWKS.read_text())["keys"][0]["kid"]
    now = int(time.time())
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT", "kid": kid}).encode())
    body = _b64(json.dumps({"iss": ISSUER, "aud": AUDIENCE, "sub": RUNTIME, "email": RUNTIME,
                            "iat": now, "exp": now + 300}).encode())
    sig = key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{head}.{body}.{_b64(sig)}"


def mint() -> None:
    r = httpx.post(f"{ENDPOINT}/api/1.0/unity-control/auth/tokens", timeout=30, data={
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "subject_token_type": "urn:ietf:params:oauth:token-type:id_token",
        "subject_token": id_token()})
    if r.status_code != 200:
        raise RuntimeError(f"token exchange failed: HTTP {r.status_code}")
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(r.json()["access_token"], encoding="utf-8")
    tmp.replace(OUT)


if __name__ == "__main__":
    while True:
        try:
            mint()
            print(f"minter: runtime token renewed (next in {RENEW}s)", flush=True)
            time.sleep(RENEW)
        except Exception as exc:  # noqa: BLE001 - keep retrying; message never contains the token
            print(f"minter: {type(exc).__name__}: {str(exc)[:120]}", file=sys.stderr, flush=True)
            time.sleep(15)
