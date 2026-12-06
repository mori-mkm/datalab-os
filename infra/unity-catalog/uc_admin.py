"""Unity Catalog pilot administration (ANALYTICS-004). ADMIN ONLY: never imported by the API process.

    python infra/unity-catalog/uc_admin.py init        # generate .state/ (config, issuer keys) + metastore password
    docker compose -f infra/unity-catalog/docker-compose.yml --env-file infra/unity-catalog/.env up -d --wait
    python infra/unity-catalog/uc_admin.py provision   # users, Delta snapshot, catalog, tables, grants, tokens
    python infra/unity-catalog/uc_admin.py tokens      # only re-mint the runtime / no-access tokens (8 h lifetime)

Identity model (no external IdP, nothing leaves the machine):
- `admin` is created by UC itself; its token stays in .state/conf/token.txt (read only here).
- A local issuer (`uc-idp`, static OIDC discovery + JWKS) is the only allowed issuer. This script holds its
  private key, signs a 5-minute id_token for a principal and exchanges it at UC `/auth/tokens`; UC verifies it
  against the JWKS and issues ITS OWN access token for that user. Only the runtime principal's UC token is
  written to the root .env (read by the API). The no-grant principal's token goes to infra/unity-catalog/.env
  (tests only).
Prints names, counts and statuses only; never tokens, passwords or DSNs.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STATE = HERE / ".state"
ENV_UC = HERE / ".env"
ENV_ROOT = ROOT / ".env"
IMAGE = "unitycatalog/unitycatalog:v0.7.0"
ENDPOINT = "http://127.0.0.1:18080"
ISSUER = "http://uc-idp:8080"           # as seen from the UC container (internal network)
AUDIENCE = "datalab-uc-local"
DELTA = ROOT / "workspace" / "uc" / "delta"  # git-ignored (workspace/*)
# openssl CLI (Git for Windows ships one) instead of the `cryptography` wheel, whose DLL Windows App Control blocks.
OPENSSL = os.environ.get("OPENSSL") or shutil.which("openssl") or r"C:\Program Files\Git\usr\bin\openssl.exe"

CATALOG = "datalab"
RUNTIME = "datalab-runtime@datalab.local"
NOACCESS = "datalab-noaccess@datalab.local"
SALES = ["orders", "order_items", "products", "customers"]       # exported through the restricted PG views
RESTRICTED = "orders_all_regions"                                # protected: no runtime grant


# ---------- small helpers ----------

def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _set_env(path: Path, key: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines = [ln for ln in lines if not ln.startswith(f"{key}=")] + [f"{key}={value}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _env(path: Path, key: str) -> str:
    for ln in path.read_text(encoding="utf-8").splitlines():
        if ln.startswith(f"{key}="):
            return ln.split("=", 1)[1].strip()
    raise SystemExit(f"{key} missing in {path.name}")


# ---------- init ----------

def _openssl(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run([OPENSSL, *args], input=data, check=True, capture_output=True).stdout


def init() -> None:
    conf, idp, keys = STATE / "conf", STATE / "idp", STATE / "keys"
    for d in (conf, idp / ".well-known", keys):
        d.mkdir(parents=True, exist_ok=True)
    if not (ENV_UC.exists() and "UC_METASTORE_PASSWORD=" in ENV_UC.read_text()):
        _set_env(ENV_UC, "UC_METASTORE_PASSWORD", secrets.token_urlsafe(24))
    for name in ("server.log4j2.properties", "cli.log4j2.properties"):  # image defaults, unchanged
        out = subprocess.run(["docker", "run", "--rm", "--entrypoint", "cat", IMAGE, f"etc/conf/{name}"],
                             check=True, capture_output=True).stdout
        (conf / name).write_bytes(out)
    (conf / "server.properties").write_text(
        "server.env=dev\n"
        "server.authorization=enable\n"
        f"server.allowed-issuers={ISSUER}\n"
        f"server.audiences={AUDIENCE}\n"
        "server.access-token-timeout=PT8H\n"
        "server.cookie-timeout=P5D\n", encoding="utf-8")
    (conf / "hibernate.properties").write_text(
        "hibernate.connection.driver_class=org.postgresql.Driver\n"
        "hibernate.connection.url=jdbc:postgresql://uc-metastore:5432/unitycatalog\n"
        "hibernate.connection.username=uc_metastore\n"
        f"hibernate.connection.password={_env(ENV_UC, 'UC_METASTORE_PASSWORD')}\n"
        "hibernate.hbm2ddl.auto=update\nhibernate.show_sql=false\nhibernate.archive.autodetection=class\n",
        encoding="utf-8")
    pem = keys / "idp_private.pem"
    if not pem.exists():
        _openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(pem))
    n = bytes.fromhex(_openssl("rsa", "-in", str(pem), "-noout", "-modulus").decode().strip().split("=", 1)[1])
    kid = hashlib.sha256(n).hexdigest()[:16]
    jwk = {"kty": "RSA", "use": "sig", "alg": "RS256", "kid": kid, "n": _b64(n),
           "e": _b64((65537).to_bytes(3, "big"))}
    (idp / "jwks.json").write_text(json.dumps({"keys": [jwk]}), encoding="utf-8")
    (idp / ".well-known" / "openid-configuration").write_text(json.dumps({
        "issuer": ISSUER, "jwks_uri": f"{ISSUER}/jwks.json", "id_token_signing_alg_values_supported": ["RS256"],
        "subject_types_supported": ["public"], "response_types_supported": ["id_token"]}), encoding="utf-8")
    print("init: .state/ written (authorization enabled, issuer", ISSUER + ")")


# ---------- identity ----------

def _id_token(email: str) -> str:
    kid = json.loads((STATE / "idp" / "jwks.json").read_text())["keys"][0]["kid"]
    now = int(time.time())
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT", "kid": kid}).encode())
    claims = _b64(json.dumps({"iss": ISSUER, "aud": AUDIENCE, "sub": email, "email": email,
                              "iat": now, "exp": now + 300}).encode())
    signature = _openssl("dgst", "-sha256", "-sign", str(STATE / "keys" / "idp_private.pem"),
                         data=f"{header}.{claims}".encode())
    return f"{header}.{claims}.{_b64(signature)}"


def exchange(email: str) -> str:
    r = httpx.post(f"{ENDPOINT}/api/1.0/unity-control/auth/tokens", data={
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "subject_token_type": "urn:ietf:params:oauth:token-type:id_token",
        "subject_token": _id_token(email)}, timeout=30)
    if r.status_code != 200:
        raise SystemExit(f"token exchange for {email} failed: HTTP {r.status_code}")
    return r.json()["access_token"]


# ---------- data snapshot ----------

def _export() -> dict:
    """Snapshot via the RESTRICTED commerce role (authorized views only) + a protected generator table."""
    import psycopg
    import pyarrow as pa
    from deltalake import write_deltalake

    sys.path.insert(0, str(ROOT / "src"))
    from datalab.analytics_db import commerce_data

    dsn = _env(ENV_ROOT, "DATALAB_COMMERCE_DSN")
    views = {t: f"analytics_commerce.{t}" for t in SALES}
    manifest = {"exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "source": "PostgreSQL datalab_commerce, views analytics_commerce.* (authorized scope)",
                "method": "SELECT as datalab_commerce_analyst (restricted runtime role, READ ONLY) -> Delta"
                          " (deltalake), full overwrite; static snapshot, NOT synchronized",
                "scope": "regions SP, MG, PR, RS; customers without tax_id",
                "tables": {}}
    with psycopg.connect(dsn) as conn:
        conn.read_only = True
        user = conn.execute("SELECT current_user").fetchone()[0]
        if user != "datalab_commerce_analyst":
            raise SystemExit("export must run as the restricted commerce role")
        for t, view in views.items():
            cur = conn.execute(f"SELECT * FROM {view} ORDER BY 1")  # view names are constants above
            cols = [d.name for d in cur.description]
            rows = cur.fetchall()
            table = pa.table({c: [r[i] for r in rows] for i, c in enumerate(cols)})
            write_deltalake(str(DELTA / "sales" / t), table, mode="overwrite")
            digest = hashlib.sha256("\n".join(map(repr, rows)).encode()).hexdigest()
            manifest["tables"][f"{CATALOG}.sales.{t}"] = {"rows": len(rows), "sha256": digest, "from": view}
    data = commerce_data.generate()
    cols = commerce_data.COLUMNS["orders"]
    rows = data["orders"]
    table = pa.table({c: [r[i] for r in rows] for i, c in enumerate(cols)})
    write_deltalake(str(DELTA / "restricted" / RESTRICTED), table, mode="overwrite")
    manifest["tables"][f"{CATALOG}.restricted.{RESTRICTED}"] = {
        "rows": len(rows), "from": "commerce_data.generate(SEED) by the admin tool (synthetic, all regions)"}
    (DELTA / "MANIFEST.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    return manifest


_TYPES = {"long": "LONG", "integer": "INT", "double": "DOUBLE", "string": "STRING", "date": "DATE",
          "boolean": "BOOLEAN"}  # Delta primitive type -> UC ColumnTypeName


def _columns(path: Path) -> list[dict]:
    from deltalake import DeltaTable

    cols = []
    for i, f in enumerate(DeltaTable(str(path)).schema().fields):
        spark = f.type.type  # e.g. "long", "date", "decimal(12,2)" (money stays exact)
        col = {"name": f.name, "type_name": _TYPES.get(spark, "DECIMAL" if spark.startswith("decimal") else None),
               "type_text": spark, "position": i, "nullable": True,
               "type_json": json.dumps({"name": f.name, "type": spark, "nullable": True, "metadata": {}})}
        if col["type_name"] is None:
            raise SystemExit(f"unmapped Delta type {spark}")
        if spark.startswith("decimal"):
            col["type_precision"], col["type_scale"] = map(int, spark[8:-1].split(","))
        cols.append(col)
    return cols


# ---------- provision ----------

def provision() -> None:
    admin = {"Authorization": f"Bearer {(STATE / 'conf' / 'token.txt').read_text().strip()}"}
    c = httpx.Client(base_url=ENDPOINT, headers=admin, timeout=30)
    api = "/api/2.1/unity-catalog"

    def ok(r: httpx.Response, what: str, allow_conflict: bool = True) -> None:
        # SCIM reports "already exists" as HTTP 500 with status 409 in the body (UC 0.7.0)
        exists = r.status_code == 409 or "already exists" in r.text
        if r.status_code >= 300 and not (allow_conflict and exists):
            raise SystemExit(f"{what}: HTTP {r.status_code} {r.text[:200]}")
        print(f"{what}: HTTP {r.status_code}")

    for email, name in ((RUNTIME, "DataLab runtime"), (NOACCESS, "DataLab no-access probe")):
        ok(c.post("/api/1.0/unity-control/scim2/Users",
                  json={"displayName": name, "emails": [{"value": email, "primary": True}]}), f"user {email}")
    manifest = _export()
    ok(c.post(f"{api}/catalogs", json={"name": CATALOG, "comment": "DataLab OS pilot (ANALYTICS-004)"}), "catalog")
    for schema in ("sales", "restricted"):
        ok(c.post(f"{api}/schemas", json={"name": schema, "catalog_name": CATALOG}), f"schema {schema}")
    for schema, table in [("sales", t) for t in SALES] + [("restricted", RESTRICTED)]:
        path = DELTA / schema / table
        full = f"{CATALOG}.{schema}.{table}"
        c.delete(f"{api}/tables/{full}")  # re-provision = re-register the fresh snapshot
        ok(c.post(f"{api}/tables", json={
            "name": table, "catalog_name": CATALOG, "schema_name": schema, "table_type": "EXTERNAL",
            "data_source_format": "DELTA", "columns": _columns(path), "storage_location": path.as_uri(),
            "comment": f"snapshot {manifest['exported_at']}; {manifest['tables'][full]['from']}"},
        ), f"table {full}", allow_conflict=False)
    grants = [("catalog", CATALOG, "USE CATALOG"), ("schema", f"{CATALOG}.sales", "USE SCHEMA")] + \
             [("table", f"{CATALOG}.sales.{t}", "SELECT") for t in SALES]
    for securable, full, privilege in grants:
        ok(c.patch(f"{api}/permissions/{securable}/{full}",
                   json={"changes": [{"principal": RUNTIME, "add": [privilege]}]}),
           f"grant {privilege} on {securable} {full} to runtime")
    tokens()
    print("tables:", {k: v["rows"] for k, v in manifest["tables"].items()})


def tokens() -> None:
    """Re-mint only the principals' UC tokens (they expire after server.access-token-timeout, 8 h).
    No catalog, grant or snapshot change."""
    _set_env(ENV_ROOT, "DATALAB_UC_ENDPOINT", ENDPOINT)
    _set_env(ENV_ROOT, "DATALAB_UC_TOKEN", exchange(RUNTIME))
    _set_env(ENV_UC, "DATALAB_UC_NOACCESS_TOKEN", exchange(NOACCESS))
    print("tokens: runtime -> .env (DATALAB_UC_TOKEN), no-access -> infra/unity-catalog/.env; values not printed")


if __name__ == "__main__":
    {"init": init, "provision": provision, "tokens": tokens}[sys.argv[1] if len(sys.argv) > 1 else "init"]()
