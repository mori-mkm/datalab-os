"""(Re)issue DataLab AI Gateway principal tokens (ANALYTICS-006 C1). Prints file paths, never token values.

    .\\.venv\\Scripts\\python.exe scripts\\gateway_admin.py issue                      # every principal in the policy
    .\\.venv\\Scripts\\python.exe scripts\\gateway_admin.py issue --principal analyst_agent --ttl-hours 24
"""

from __future__ import annotations

import argparse

from datalab.config import load_settings
from datalab.gateway.core import issue, load_policy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("issue", help="write a new random token per principal (old tokens stop working)")
    cmd.add_argument("--principal", help="one principal id from the policy (default: all)")
    cmd.add_argument("--ttl-hours", type=float, default=24 * 30)
    args = parser.parse_args()
    settings = load_settings()
    known = list(load_policy(settings.gateway_policy))
    targets = [args.principal] if args.principal else known
    for pid in targets:
        if pid not in known:
            parser.error(f"principal {pid!r} is not in {settings.gateway_policy}")
        print(f"{pid}: {issue(settings.gateway_state_dir, pid, args.ttl_hours)}")
    print(f"hashes + expiry: {settings.gateway_state_dir / 'principals.json'}")


if __name__ == "__main__":
    main()
