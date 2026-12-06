"""Admin-zone one-shot (ANALYTICS-005): copy the Delta snapshot into RustFS, byte for byte.

Runs in the tools image on uc-internal with the RustFS root keys (env), via `uc_admin.py provision`. Source: the
snapshot directory written by `uc_admin.py` (`/snapshot`, read-only mount of workspace/uc/delta). Copies the
`_delta_log` and data files unchanged, so the table versions and file names are the exported ones. Prints table
names and file counts only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from pyarrow import fs

BUCKET = sys.argv[1]
TABLES = sys.argv[2:]  # "schema/table"
SRC = Path("/snapshot")

s3 = fs.S3FileSystem(access_key=os.environ["RUSTFS_ACCESS_KEY"], secret_key=os.environ["RUSTFS_SECRET_KEY"],
                     endpoint_override="rustfs:9000", scheme="http", region="us-east-1",
                     allow_bucket_creation=True)
s3.create_dir(BUCKET)
for table in TABLES:
    dest = f"{BUCKET}/{table}"
    if s3.get_file_info(dest).type != fs.FileType.NotFound:
        s3.delete_dir(dest)  # re-provision = replace this table's objects with the fresh snapshot
    files = [p for p in (SRC / table).rglob("*") if p.is_file()]
    for p in files:
        with p.open("rb") as src, s3.open_output_stream(f"{dest}/{p.relative_to(SRC / table).as_posix()}") as out:
            out.write(src.read())
    print(f"loader: s3://{dest} <- {len(files)} files")
