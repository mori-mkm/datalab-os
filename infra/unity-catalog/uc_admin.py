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
BUCKET = "datalab-lake"                                          # ANALYTICS-005 object storage (RustFS)
MASTER_ROLE = "arn:aws:iam::123456789012:role/uc-master"         # emulated: the STS shim checks no trust policy
STORAGE_ROLE = "arn:aws:iam::123456789012:role/uc-storage-datalab"
STS_HOSTS = ["sts.amazonaws.com", "sts.us-east-1.amazonaws.com",                  # sts-gateway (uc-internal)
             "s3.amazonaws.com", "s3.us-east-1.amazonaws.com",
             "datalab-lake.s3.amazonaws.com", "datalab-lake.s3.us-east-1.amazonaws.com"]  # s3-gateway (uc-data); last two: virtual-hosted bucket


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
    storage = _storage_keys()
    _certs()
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
        "server.cookie-timeout=P5D\n"
        # ANALYTICS-005: UC's master identity for credential vending (AssumeRole + per-table session policy).
        # RustFS root keys, reachable only by uc-server, rustfs and the STS shim (never the runtime).
        f"aws.accessKey={storage['RUSTFS_ACCESS_KEY']}\n"
        f"aws.secretKey={storage['RUSTFS_SECRET_KEY']}\n"
        "aws.region=us-east-1\n"
        f"aws.masterRoleArn={MASTER_ROLE}\n", encoding="utf-8")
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


def _storage_keys() -> dict:
    """RustFS root keys (random, generated once) in .state/storage/rustfs.env, mounted only into rustfs and the STS
    shim; uc-server gets them through server.properties. The runtime never mounts either."""
    path = STATE / "storage" / "rustfs.env"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        access, secret = "datalab-root-" + secrets.token_hex(6), secrets.token_urlsafe(32)
        path.write_text(f"RUSTFS_ACCESS_KEY={access}\nRUSTFS_SECRET_KEY={secret}\nAWS_ACCESS_KEY_ID={access}\n"
                        f"AWS_SECRET_ACCESS_KEY={secret}\nSTS_ACCESS_KEY={access}\nSTS_SECRET_KEY={secret}\n"
                        "AWS_DEFAULT_REGION=us-east-1\n", encoding="utf-8")
    return {k: _env(path, k) for k in ("RUSTFS_ACCESS_KEY", "RUSTFS_SECRET_KEY")}


def _certs() -> None:
    """Local CA + truststore (created once: uc-server trusts it) and a leaf for the emulated AWS hostnames (as in the
    UC docs environment). The leaf is re-issued, keeping the CA, only when STS_HOSTS changes; the previous leaf is
    moved to .state/certs-backup/<UTC time>/ first, never deleted. keytool comes from the UC image itself."""
    certs = STATE / "certs"
    certs.mkdir(parents=True, exist_ok=True)
    ca_key, ca, key, csr, leaf, ext = (str(certs / n) for n in
                                       ("ca-key.pem", "ca.pem", "leaf-key.pem", "leaf.csr", "leaf.pem", "leaf.ext"))
    # OpenSSL 3 clients (Python, curl inside DuckDB) reject a CA without keyUsage; Java accepted the first one.
    if Path(ca).exists() and "Certificate Sign" not in _openssl("x509", "-in", ca, "-noout", "-ext", "keyUsage").decode():
        backup = STATE / "certs-backup" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup.mkdir(parents=True)
        for f in certs.iterdir():
            f.replace(backup / f.name)
        print(f"certs: CA without keyUsage; whole set moved to .state/certs-backup/{backup.name}/")
    if not (certs / "truststore.p12").exists():
        _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650", "-subj", "/CN=datalab local CA",
                 "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                 "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-keyout", ca_key, "-out", ca)
        subprocess.run(["docker", "run", "--rm", "--user", "0", "-v", f"{certs.resolve()}:/c", "--entrypoint", "sh",
                        IMAGE, "-c", "cp $JAVA_HOME/lib/security/cacerts /c/truststore.p12 && keytool -importcert "
                        "-noprompt -alias datalab-local-ca -file /c/ca.pem -keystore /c/truststore.p12 "
                        "-storepass changeit && chmod 0644 /c/truststore.p12"], check=True, capture_output=True)
    bundle = certs / "runtime-bundle.pem"  # what uc-runtime trusts: the tools image's system bundle + this CA
    if not bundle.exists() or Path(ca).read_text() not in bundle.read_text():
        system = subprocess.run(["docker", "run", "--rm", "--entrypoint", "cat", "datalab-uc-tools:0.1",
                                 "/etc/ssl/certs/ca-certificates.crt"], check=True, capture_output=True).stdout
        bundle.write_bytes(system + bytes([10]) + Path(ca).read_bytes())
    san = ",".join(f"DNS:{h}" for h in STS_HOSTS)
    current = _openssl("x509", "-in", leaf, "-noout", "-ext", "subjectAltName").decode() if Path(leaf).exists() else ""
    if Path(leaf).exists() and all(f"DNS:{h}" in current for h in STS_HOSTS):
        return
    if Path(leaf).exists():
        backup = STATE / "certs-backup" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        backup.mkdir(parents=True)
        for n in ("leaf.pem", "leaf-key.pem"):
            (certs / n).replace(backup / n)
        print(f"certs: previous leaf moved to .state/certs-backup/{backup.name}/ (CA and truststore kept)")
    Path(ext).write_text("basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n"
                         f"extendedKeyUsage=serverAuth\nsubjectAltName={san}\n", encoding="utf-8")
    _openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=datalab aws gateways", "-keyout", key, "-out", csr)
    _openssl("x509", "-req", "-in", csr, "-CA", ca, "-CAkey", ca_key, "-CAcreateserial", "-days", "825",
             "-extfile", ext, "-out", leaf)
    for n in ("leaf.csr", "leaf.ext", "ca.srl"):
        (certs / n).unlink(missing_ok=True)
    print("certs: leaf issued for", ", ".join(STS_HOSTS))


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

def _admin() -> httpx.Client:
    admin = {"Authorization": f"Bearer {(STATE / 'conf' / 'token.txt').read_text().strip()}"}
    return httpx.Client(base_url=ENDPOINT, headers=admin, timeout=30)


API_UC = "/api/2.1/unity-catalog"


def _ok(r: httpx.Response, what: str, allow_conflict: bool = True) -> None:
    # SCIM reports "already exists" as HTTP 500 with status 409 in the body (UC 0.7.0)
    exists = r.status_code == 409 or "already exists" in r.text
    if r.status_code >= 300 and not (allow_conflict and exists):
        raise SystemExit(f"{what}: HTTP {r.status_code} {r.text[:200]}")
    print(f"{what}: HTTP {r.status_code}")


def provision() -> None:
    """Users, fresh snapshot export, catalog/schemas, then `storage()` (objects, tables on s3://, grants)."""
    c = _admin()
    for email, name in ((RUNTIME, "DataLab runtime"), (NOACCESS, "DataLab no-access probe")):
        _ok(c.post("/api/1.0/unity-control/scim2/Users",
                   json={"displayName": name, "emails": [{"value": email, "primary": True}]}), f"user {email}")
    _export()
    _ok(c.post(f"{API_UC}/catalogs", json={"name": CATALOG, "comment": "DataLab OS pilot (ANALYTICS-004)"}), "catalog")
    for schema in ("sales", "restricted"):
        _ok(c.post(f"{API_UC}/schemas", json={"name": schema, "catalog_name": CATALOG}), f"schema {schema}")
    storage()
    tokens()


def storage() -> None:
    """ANALYTICS-005: copy the existing snapshot (workspace/uc/delta + MANIFEST) into RustFS, register the storage
    credential + external location, re-register the tables at s3:// and re-grant the runtime. No re-export."""
    manifest = json.loads((DELTA / "MANIFEST.json").read_text(encoding="utf-8"))
    tables = [("sales", t) for t in SALES] + [("restricted", RESTRICTED)]
    out = subprocess.run(
        ["docker", "run", "--rm", "--network", "datalab-uc_uc-internal", "--user", "10001",
         "--env-file", str(STATE / "storage" / "rustfs.env"), "-v", f"{DELTA.resolve()}:/snapshot:ro",
         "-v", f"{(HERE / 'loader.py').resolve()}:/loader.py:ro", "datalab-uc-tools:0.1",
         "python", "/loader.py", BUCKET, *[f"{s}/{t}" for s, t in tables]], capture_output=True, text=True)
    print(out.stdout.strip())
    if out.returncode:
        raise SystemExit(f"loader failed (exit {out.returncode}): {out.stderr.strip()[-300:]}")
    c = _admin()
    _ok(c.post(f"{API_UC}/credentials", json={"name": "datalab_lake", "purpose": "STORAGE",
                                              "aws_iam_role": {"role_arn": STORAGE_ROLE},
                                              "comment": f"RustFS bucket {BUCKET} (emulated STS)"}),
        "storage credential datalab_lake")
    _ok(c.post(f"{API_UC}/external-locations", json={"name": "datalab_lake", "url": f"s3://{BUCKET}",
                                                     "credential_name": "datalab_lake"}),
        "external location datalab_lake")
    for schema, table in tables:
        full = f"{CATALOG}.{schema}.{table}"
        c.delete(f"{API_UC}/tables/{full}")  # re-register = point the table at the object-storage copy
        meta = manifest["tables"][full]
        sha = f"; sha256 {meta['sha256']}" if meta.get("sha256") else ""
        _ok(c.post(f"{API_UC}/tables", json={
            "name": table, "catalog_name": CATALOG, "schema_name": schema, "table_type": "EXTERNAL",
            "data_source_format": "DELTA", "columns": _columns(DELTA / schema / table),
            "storage_location": f"s3://{BUCKET}/{schema}/{table}",
            "comment": f"snapshot {manifest['exported_at']}; {meta['from']}{sha}"},
        ), f"table {full} -> s3://{BUCKET}/{schema}/{table}", allow_conflict=False)
    grants = [("catalog", CATALOG, "USE CATALOG"), ("schema", f"{CATALOG}.sales", "USE SCHEMA")] + \
        [("table", f"{CATALOG}.sales.{t}", "SELECT") for t in SALES]
    for securable, full, privilege in grants:
        _ok(c.patch(f"{API_UC}/permissions/{securable}/{full}",
                    json={"changes": [{"principal": RUNTIME, "add": [privilege]}]}),
            f"grant {privilege} on {securable} {full} to runtime")
    print("tables:", {k: v["rows"] for k, v in manifest["tables"].items()})


def _unset_env(path: Path, key: str) -> None:
    if path.exists():
        lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith(f"{key}=")]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def tokens() -> None:
    """ANALYTICS-005: the API holds NO UC token. Root .env gets only the runtime URL (the uc-runtime container gets
    its token from uc-token-minter). Live tests (operator zone, like this tool) get a runtime and a no-access token
    in infra/unity-catalog/.env. No catalog, grant or snapshot change."""
    for key in ("DATALAB_UC_TOKEN", "DATALAB_UC_ENDPOINT", "DATALAB_UC_SNAPSHOT_ROOT"):
        _unset_env(ENV_ROOT, key)
    _set_env(ENV_ROOT, "DATALAB_UC_RUNTIME_URL", "http://127.0.0.1:18090")
    _set_env(ENV_UC, "DATALAB_UC_ENDPOINT", ENDPOINT)
    _set_env(ENV_UC, "DATALAB_UC_TEST_RUNTIME_TOKEN", exchange(RUNTIME))
    _set_env(ENV_UC, "DATALAB_UC_NOACCESS_TOKEN", exchange(NOACCESS))
    print("tokens: root .env -> DATALAB_UC_RUNTIME_URL only (no token); test tokens -> infra/unity-catalog/.env; "
          "values not printed")


def runtime_client() -> None:
    """ANALYTICS-006 C7: (re)issue the DataLab API's service credential for uc-runtime /v1/*. The API's root .env gets
    the token; the runtime gets only its SHA-256 (mounted read-only). Restart uc-runtime is not needed: it re-reads the
    hash file per request. Values not printed."""
    token = secrets.token_urlsafe(32)
    STATE.mkdir(exist_ok=True)
    (STATE / "runtime-client.sha256").write_text(hashlib.sha256(token.encode()).hexdigest() + "\n", encoding="utf-8")
    _set_env(ENV_ROOT, "DATALAB_UC_RUNTIME_TOKEN", token)
    print("runtime-client: token -> root .env (DATALAB_UC_RUNTIME_TOKEN); sha256 -> .state/runtime-client.sha256; "
          "restart the API to pick it up; values not printed")


if __name__ == "__main__":
    {"init": init, "provision": provision, "storage": storage, "tokens": tokens, "runtime-client": runtime_client}[sys.argv[1] if len(sys.argv) > 1 else "init"]()
