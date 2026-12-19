#!/usr/bin/env bash
# Check the local stack the way a browser would: through Caddy.
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BASE_URL="${TELVYN_HEALTH_URL:-http://localhost}"
COMPOSE_FILE="$ROOT_DIR/infra/compose/docker-compose.yml"
ENV_FILE="$ROOT_DIR/.env"

failures=0

check() {
  local name="$1"
  local url="$2"
  local code
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "$url" || true)"
  if [[ "$code" =~ ^2 ]]; then
    printf 'ok   %-12s %s\n' "$name" "$url"
  else
    printf 'FAIL %-12s %s (HTTP %s)\n' "$name" "$url" "${code:-no response}"
    failures=$((failures + 1))
  fi
}

check api-health "$BASE_URL/api/v1/health"
check api-ready "$BASE_URL/api/v1/ready"
check web-login "$BASE_URL/login"

echo
if [[ -f "$ENV_FILE" ]]; then
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps
else
  echo "warning: .env missing; skipped docker compose ps" >&2
fi

if (( failures > 0 )); then
  echo "$failures check(s) failed" >&2
  exit 1
fi
echo "all checks passed"
