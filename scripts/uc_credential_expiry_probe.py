"""ANALYTICS-005 G07: a UC-vended storage credential is refused by storage once it expires.

Runs inside a throwaway container on the runtime network (same mounts as uc-runtime: runtime token volume read-only,
CA bundle, src read-only), as the runtime principal:

    docker run --rm --network datalab-uc_uc-data --user 10001 -v datalab_uc_runtime_token:/run/token:ro
      -v <repo>/infra/unity-catalog/.state/certs/runtime-bundle.pem:/etc/ssl/certs/ca-certificates.crt:ro
      -v <repo>/src:/app/src:ro -v <repo>/scripts:/scripts:ro datalab-uc-tools:0.1
      python /scripts/uc_credential_expiry_probe.py

Gets one READ credential for datalab.sales.orders from UC, reads an orders object with it (expect ok), sleeps until
`expiration_time` + 90 s, reads again with the SAME credential (expect denied). Prints outcomes and times only; the
credential stays in memory and is never printed.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from datalab.analytics_db import uc_engine, uc_runtime


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


with uc_engine._client(uc_runtime.ENDPOINT, uc_runtime._token()) as c:
    _, cred = uc_engine._call(c, "POST", f"{uc_engine.API}/temporary-table-credentials", "orders", json={
        "table_id": uc_engine._call(c, "GET", f"{uc_engine.API}/tables/datalab.sales.orders", "orders")[1]["table_id"],
        "operation": "READ"})
aws, expires_ms = cred["aws_temp_credentials"], cred["expiration_time"]
obj = f"s3://{uc_engine.BUCKET}/sales/orders/_delta_log/00000000000000000000.json"
sql = f"SELECT length(content) FROM read_text('{obj}')"
print(f"{now()} vended READ credential, expires {datetime.fromtimestamp(expires_ms / 1000, timezone.utc).isoformat()}",
      flush=True)
print(f"{now()} read before expiry: {uc_runtime._probe(aws, sql)}", flush=True)
wait = max(0, expires_ms / 1000 - time.time()) + 90
print(f"{now()} sleeping {round(wait)} s past expiry", flush=True)
time.sleep(wait)
print(f"{now()} read after expiry with the same credential: {uc_runtime._probe(aws, sql)}", flush=True)
