#!/usr/bin/env python3
"""Generate the secrets used by the self-hosted Telvyn stack.

The script edits .env in place. Existing values are preserved unless they are
empty or still contain an example marker, so it is safe to run more than once.
Rotating TELVYN_MASTER_KEY invalidates every stored provider credential; this
script never rotates an existing key on its own.
"""

from __future__ import annotations

import argparse
import base64
import re
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"
EXAMPLE_PATH = ROOT / ".env.example"

MARKERS = ("change-me", "changeme", "example", "ultrasecretkey")

# Keys that are generated only when absent or still set to an example value.
# DATABASE_URL and NEO4J_AUTH are derived, and handled separately below.
DIRECT_KEYS = {
    "TELVYN_SECRET_KEY": lambda: secrets.token_urlsafe(48),
    "TELVYN_MASTER_KEY": lambda: base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
    "POSTGRES_PASSWORD": lambda: secrets.token_urlsafe(24),
    "S3_ACCESS_KEY": lambda: "TELVYN" + secrets.token_hex(8).upper(),
    "S3_SECRET_KEY": lambda: secrets.token_urlsafe(32),
    "SEARXNG_SECRET": lambda: secrets.token_hex(32),
    "NEO4J_PASSWORD": lambda: secrets.token_urlsafe(24),
    "GRAFANA_ADMIN_PASSWORD": lambda: secrets.token_urlsafe(24),
}


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\s*([A-Z0-9_]+)=(.*)$", line)
        if match:
            values[match.group(1)] = match.group(2).strip()
    return values


def set_value(text: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^{re.escape(key)}=.*$", re.MULTILINE)
    replacement = f"{key}={value}"
    if pattern.search(text):
        return pattern.sub(lambda _: replacement, text, count=1)
    suffix = "" if text.endswith("\n") else "\n"
    return f"{text}{suffix}{replacement}\n"


def is_placeholder(value: str | None) -> bool:
    if value is None or value == "":
        return True
    lowered = value.lower()
    return any(marker in lowered for marker in MARKERS)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="report missing or placeholder secrets without changing .env",
    )
    args = parser.parse_args()

    if not ENV_PATH.exists():
        if not EXAMPLE_PATH.exists():
            print("error: .env and .env.example are both missing", file=sys.stderr)
            return 1
        ENV_PATH.write_text(EXAMPLE_PATH.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"created {ENV_PATH.name} from {EXAMPLE_PATH.name}")

    text = ENV_PATH.read_text(encoding="utf-8")
    values = parse_env(text)
    generated: list[str] = []
    kept: list[str] = []

    if args.check:
        pending = [key for key in DIRECT_KEYS if is_placeholder(values.get(key))]
        for key in ("DATABASE_URL", "NEO4J_AUTH"):
            if is_placeholder(values.get(key)):
                pending.append(key)
        if pending:
            print("secrets needing generation: " + ", ".join(pending))
            return 2
        print("all required secrets are set")
        return 0

    for key, generator in DIRECT_KEYS.items():
        current = values.get(key)
        if is_placeholder(current):
            value = generator()
            text = set_value(text, key, value)
            values[key] = value
            generated.append(key)
        else:
            kept.append(key)

    user = values.get("POSTGRES_USER") or "telvyn"
    database = values.get("POSTGRES_DB") or "telvyn"
    password = values["POSTGRES_PASSWORD"]
    if is_placeholder(values.get("DATABASE_URL")) or not values.get("DATABASE_URL"):
        text = set_value(
            text,
            "DATABASE_URL",
            f"postgresql+asyncpg://{user}:{password}@postgres:5432/{database}",
        )
        generated.append("DATABASE_URL")
    else:
        kept.append("DATABASE_URL")

    neo4j_user = values.get("NEO4J_USER") or "neo4j"
    if is_placeholder(values.get("NEO4J_AUTH")):
        text = set_value(text, "NEO4J_AUTH", f"{neo4j_user}/{values['NEO4J_PASSWORD']}")
        generated.append("NEO4J_AUTH")
    else:
        kept.append("NEO4J_AUTH")

    ENV_PATH.write_text(text, encoding="utf-8")
    try:
        ENV_PATH.chmod(0o600)
    except OSError:
        pass

    print(f"updated {ENV_PATH}")
    if generated:
        print("generated: " + ", ".join(generated))
    if kept:
        print("kept existing: " + ", ".join(kept))
    print("back up TELVYN_MASTER_KEY and POSTGRES_PASSWORD; losing them breaks stored credentials and data access")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
