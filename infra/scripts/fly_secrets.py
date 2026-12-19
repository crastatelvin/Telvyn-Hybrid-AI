#!/usr/bin/env python3
"""Upload Telvyn production secrets to a Fly app without printing values.

Reads TELVYN_SECRET_KEY / TELVYN_MASTER_KEY from the repo .env (create it with
generate_secrets.py first) and sets them, plus the fixed production values,
on the Fly app via `flyctl secrets set`. AWS_* credentials provisioned by
`fly storage create` (Tigris) are already secrets on the app and are not
touched, except S3_BUCKET/S3_ENDPOINT which our settings also understand.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"


def parse_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*([A-Z0-9_]+)=(.*)$", line)
        if match:
            values[match.group(1)] = match.group(2).strip()
    return values


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", default="telvyn-api")
    parser.add_argument("--flyctl", default=os.path.expanduser("~/.fly/bin/flyctl"))
    parser.add_argument("--s3-endpoint", default="https://t3.storage.dev")
    parser.add_argument("--s3-bucket", default="telvyn")
    args = parser.parse_args()

    flyctl = args.flyctl if Path(args.flyctl).exists() else "flyctl"
    values = parse_env(ENV_PATH)
    for required in ("TELVYN_SECRET_KEY", "TELVYN_MASTER_KEY"):
        if not values.get(required) or "change-me" in values[required]:
            print(
                f"error: {required} missing in {ENV_PATH}; run python3 infra/scripts/generate_secrets.py",
                file=sys.stderr,
            )
            return 1

    secrets = {
        "TELVYN_SECRET_KEY": values["TELVYN_SECRET_KEY"],
        "TELVYN_MASTER_KEY": values["TELVYN_MASTER_KEY"],
        "TELVYN_ENV": "production",
        "TELVYN_COOKIE_SECURE": "true",
        "TELVYN_AUTO_CREATE_TABLES": "false",
        "TELVYN_WEB_ORIGIN": os.environ.get(
            "TELVYN_WEB_ORIGIN",
            "https://telvyn-web.vercel.app,https://telvyn-web.fly.dev",
        ),
        "TELVYN_STORAGE_BACKEND": "s3",
        "S3_BUCKET": args.s3_bucket,
        # External S3-compatible endpoints (for example Neon Object Storage)
        # can override the defaults; leave them unset for Tigris.
        "S3_ENDPOINT": os.environ.get("S3_ENDPOINT", args.s3_endpoint),
        "S3_REGION": os.environ.get("S3_REGION", "auto"),
        "S3_USE_SSL": os.environ.get("S3_USE_SSL", "true"),
        "TELVYN_EMBEDDING_PROVIDER": "ollama",
        "TELVYN_EMBEDDING_FALLBACK": "hash",
        "TELVYN_RATE_LIMIT_BACKEND": "redis",
        "TELVYN_MALWARE_SCANNER": "clamav",
        "TELVYN_CLAMAV_HOST": "127.0.0.1",
        "TELVYN_CLAMAV_PORT": "3310",
    }
    if os.environ.get("S3_ACCESS_KEY"):
        secrets["S3_ACCESS_KEY"] = os.environ["S3_ACCESS_KEY"]
    if os.environ.get("S3_SECRET_KEY"):
        secrets["S3_SECRET_KEY"] = os.environ["S3_SECRET_KEY"]
    assignments = [f"{key}={value}" for key, value in secrets.items()]
    print(f"setting {len(assignments)} secrets on {args.app} (values not printed)")
    result = subprocess.run(
        [flyctl, "secrets", "set", "-a", args.app, *assignments],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(result.stdout[-2000:])
        print(result.stderr[-2000:], file=sys.stderr)
        return result.returncode
    print("secrets set successfully")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
