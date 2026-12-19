#!/usr/bin/env bash
# Verify a Telvyn backup archive without restoring it.
#
# Usage: infra/scripts/verify_backup.sh <backup.tar.gz|backup.tar.gz.age> [--identity IDENTITY]
#
# For encrypted backups, pass the age private key identity with --identity.
# Checks the archive structure, the pg_dump custom-format magic, the object
# storage archive, and the manifest. If pg_restore is installed it also lists
# the dump to confirm it is a valid Postgres archive.
set -Eeuo pipefail

usage() {
  echo "usage: $0 <backup.tar.gz|backup.tar.gz.age> [--identity IDENTITY]" >&2
  exit 2
}

ARCHIVE="${1:-}"
shift || true
IDENTITY=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --identity)
      IDENTITY="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      ;;
    *)
      usage
      ;;
  esac
done

if [[ -z "$ARCHIVE" || ! -f "$ARCHIVE" ]]; then
  echo "error: backup file not found: ${ARCHIVE:-<none>}" >&2
  exit 1
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/telvyn-verify.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

SOURCE="$ARCHIVE"
if [[ "$ARCHIVE" == *.age ]]; then
  if ! command -v age >/dev/null 2>&1; then
    echo "error: age is not installed; cannot decrypt $ARCHIVE" >&2
    exit 1
  fi
  if [[ -z "$IDENTITY" ]]; then
    echo "error: encrypted backup requires --identity <age-private-key>" >&2
    exit 1
  fi
  if [[ ! -f "$IDENTITY" ]]; then
    echo "error: age identity not found: $IDENTITY" >&2
    exit 1
  fi
  age --decrypt --identity "$IDENTITY" --output "$WORK_DIR/backup.tar.gz" "$ARCHIVE"
  SOURCE="$WORK_DIR/backup.tar.gz"
fi

tar xzf "$SOURCE" -C "$WORK_DIR"

missing=0
for required in postgres.dump seaweedfs-data.tar.gz MANIFEST; do
  if [[ ! -s "$WORK_DIR/$required" ]]; then
    echo "error: archive is missing or empty: $required" >&2
    missing=1
  fi
done
if [[ "$missing" -ne 0 ]]; then
  exit 1
fi

if [[ ! "$(head -c 5 "$WORK_DIR/postgres.dump")" == "PGDMP" ]]; then
  echo "error: postgres.dump is not a pg_dump custom-format archive" >&2
  exit 1
fi

if command -v pg_restore >/dev/null 2>&1; then
  if ! pg_restore -l "$WORK_DIR/postgres.dump" >/dev/null; then
    echo "error: pg_restore could not read the dump" >&2
    exit 1
  fi
  echo "pg_restore: dump listing OK"
else
  echo "pg_restore: not installed; skipped format listing (magic checked)"
fi

if ! tar tzf "$WORK_DIR/seaweedfs-data.tar.gz" >/dev/null; then
  echo "error: seaweedfs-data.tar.gz is not a valid tar archive" >&2
  exit 1
fi

for required_key in created_at postgres_db; do
  if ! grep -q "^${required_key}=" "$WORK_DIR/MANIFEST"; then
    echo "error: MANIFEST is missing ${required_key}" >&2
    exit 1
  fi
done

echo "backup OK: $ARCHIVE"
echo "  created_at: $(grep '^created_at=' "$WORK_DIR/MANIFEST" | cut -d= -f2-)"
echo "  postgres_db: $(grep '^postgres_db=' "$WORK_DIR/MANIFEST" | cut -d= -f2-)"
du -h "$ARCHIVE" | awk '{print "  size: "$1}'