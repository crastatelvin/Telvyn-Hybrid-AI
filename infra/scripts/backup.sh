#!/usr/bin/env bash
# Back up the Telvyn Postgres database and SeaweedFS data.
#
# Usage: infra/scripts/backup.sh [output-directory]
# Environment: BACKUP_DIR (default: .backups), BACKUP_AGE_RECIPIENT (optional),
#              BACKUP_RETENTION_DAYS (default: 14)
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/infra/compose/docker-compose.yml"
ENV_FILE="$ROOT_DIR/.env"

if [[ ! -f "$ENV_FILE" ]]; then
  echo "error: $ENV_FILE is missing; copy .env.example and run generate_secrets.py" >&2
  exit 1
fi

env_value() {
  local key="$1"
  local line
  line="$(grep -E "^${key}=" "$ENV_FILE" | tail -n 1 || true)"
  printf '%s' "${line#*=}"
}

BACKUP_DIR="${1:-${BACKUP_DIR:-$ROOT_DIR/.backups}}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
PROJECT="${COMPOSE_PROJECT_NAME:-$(env_value COMPOSE_PROJECT_NAME)}"
PROJECT="${PROJECT:-telvyn}"
POSTGRES_USER="$(env_value POSTGRES_USER)"
POSTGRES_DB="$(env_value POSTGRES_DB)"
POSTGRES_USER="${POSTGRES_USER:-telvyn}"
POSTGRES_DB="${POSTGRES_DB:-telvyn}"

mkdir -p "$BACKUP_DIR"
WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/telvyn-backup.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="$BACKUP_DIR/telvyn-$STAMP.tar.gz"

echo "dumping postgres"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --no-owner \
  >"$WORK_DIR/postgres.dump"

echo "archiving object storage"
docker run --rm \
  -v "${PROJECT}_seaweedfs_data:/data:ro" \
  -v "$WORK_DIR:/backup" \
  alpine:3.22 \
  tar czf /backup/seaweedfs-data.tar.gz -C /data .

cat >"$WORK_DIR/MANIFEST" <<EOF
created_at=$STAMP
postgres_user=$POSTGRES_USER
postgres_db=$POSTGRES_DB
compose_project=$PROJECT
EOF

tar czf "$ARCHIVE" -C "$WORK_DIR" .

if [[ -n "${BACKUP_AGE_RECIPIENT:-}" ]]; then
  if ! command -v age >/dev/null 2>&1; then
    echo "error: BACKUP_AGE_RECIPIENT is set but age is not installed" >&2
    exit 1
  fi
  age --recipient "$BACKUP_AGE_RECIPIENT" --output "$ARCHIVE.age" "$ARCHIVE"
  shred -u "$ARCHIVE" 2>/dev/null || rm -f "$ARCHIVE"
  ARCHIVE="$ARCHIVE.age"
fi

if [[ "$RETENTION_DAYS" =~ ^[0-9]+$ ]] && (( RETENTION_DAYS > 0 )); then
  find "$BACKUP_DIR" -maxdepth 1 -name 'telvyn-*.tar.gz*' -type f \
    -mtime "+$RETENTION_DAYS" -print -delete
fi

echo "backup written: $ARCHIVE"
du -h "$ARCHIVE" | awk '{print "size: "$1}'
