#!/usr/bin/env bash
# Restore a Telvyn backup created by backup.sh.
#
# Usage: infra/scripts/restore.sh <backup.tar.gz|backup.tar.gz.age>
#
# This replaces the current database and object storage. The script requires
# an explicit "restore" confirmation unless RESTORE_YES=1 is set.
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/infra/compose/docker-compose.yml"
ENV_FILE="$ROOT_DIR/.env"
ARCHIVE="${1:-}"

if [[ -z "$ARCHIVE" || ! -f "$ARCHIVE" ]]; then
  echo "usage: $0 <backup.tar.gz|backup.tar.gz.age>" >&2
  exit 1
fi
if [[ ! -f "$ENV_FILE" ]]; then
  echo "error: $ENV_FILE is missing" >&2
  exit 1
fi

env_value() {
  local key="$1"
  local line
  line="$(grep -E "^${key}=" "$ENV_FILE" | tail -n 1 || true)"
  printf '%s' "${line#*=}"
}

PROJECT="${COMPOSE_PROJECT_NAME:-$(env_value COMPOSE_PROJECT_NAME)}"
PROJECT="${PROJECT:-telvyn}"
POSTGRES_USER="$(env_value POSTGRES_USER)"
POSTGRES_DB="$(env_value POSTGRES_DB)"
POSTGRES_USER="${POSTGRES_USER:-telvyn}"
POSTGRES_DB="${POSTGRES_DB:-telvyn}"

if [[ "${RESTORE_YES:-0}" != "1" ]]; then
  echo "This replaces the current Postgres database and object storage for project '$PROJECT'."
  read -r -p "Type 'restore' to continue: " answer
  if [[ "$answer" != "restore" ]]; then
    echo "aborted"
    exit 1
  fi
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/telvyn-restore.XXXXXX")"
trap 'rm -rf "$WORK_DIR"' EXIT

SOURCE="$ARCHIVE"
case "$ARCHIVE" in
  *.age)
    if ! command -v age >/dev/null 2>&1; then
      echo "error: this backup is encrypted and age is not installed" >&2
      exit 1
    fi
    age --decrypt --output "$WORK_DIR/backup.tar.gz" "$ARCHIVE"
    SOURCE="$WORK_DIR/backup.tar.gz"
    ;;
esac

tar xzf "$SOURCE" -C "$WORK_DIR"
if [[ ! -f "$WORK_DIR/postgres.dump" ]]; then
  echo "error: archive does not contain postgres.dump" >&2
  exit 1
fi

echo "stopping application containers"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" stop api worker web caddy

echo "restoring postgres"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" up -d postgres
until docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T postgres \
  pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB" >/dev/null 2>&1; do
  sleep 1
done
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" exec -T postgres \
  pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner \
  <"$WORK_DIR/postgres.dump"

if [[ -f "$WORK_DIR/seaweedfs-data.tar.gz" ]]; then
  echo "restoring object storage"
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" stop seaweedfs
  docker run --rm \
    -v "${PROJECT}_seaweedfs_data:/data" \
    -v "$WORK_DIR:/backup:ro" \
    alpine:3.22 \
    sh -c 'rm -rf /data/* /data/.[!.]* /data/..?* 2>/dev/null || true; tar xzf /backup/seaweedfs-data.tar.gz -C /data'
fi

echo "starting the stack"
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" up -d
echo "restore complete; verify /api/v1/ready and sign in with a known account"
