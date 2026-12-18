#!/usr/bin/env bash
# Deploy Telvyn to Fly.io: Managed Postgres + Redis (sin), Tigris storage,
# telvyn-api (API + worker processes) and telvyn-web.
#
# Prerequisites: flyctl authenticated (`fly auth login`). Builds run on Fly's
# remote builders (--remote-only), so no local Docker/Kiri is required.
# Usage: infra/scripts/fly-deploy.sh [--skip-resources]
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}/../..")" && pwd)"
cd "$ROOT_DIR"

FLY_BIN="${FLYCTL:-$HOME/.fly/bin/flyctl}"
[[ -x "$FLY_BIN" ]] || FLY_BIN="$(command -v flyctl || true)"
if [[ -z "${FLY_BIN:-}" ]]; then
  echo "error: flyctl not found (looked in ~/.fly/bin and PATH)" >&2
  exit 1
fi

REGION="${FLY_REGION:-sin}"
API_APP="${FLY_API_APP:-telvyn-api}"
WEB_APP="${FLY_WEB_APP:-telvyn-web}"
DB_NAME="${FLY_DB_NAME:-telvyn-db}"
REDIS_NAME="${FLY_REDIS_NAME:-telvyn-redis}"
SKIP_RESOURCES=0
[[ "${1:-}" == "--skip-resources" ]] && SKIP_RESOURCES=1

echo "==> checking Fly authentication"
"$FLY_BIN" auth whoami >/dev/null

if [[ ! -f .env ]]; then
  cp .env.example .env
  python3 infra/scripts/generate_secrets.py
fi

ensure_app() {
  local app="$1"
  if ! "$FLY_BIN" status -a "$app" >/dev/null 2>&1; then
    echo "==> creating app $app ($REGION)"
    "$FLY_BIN" apps create "$app" --region "$REGION"
  else
    echo "==> app $app exists"
  fi
}

if [[ "$SKIP_RESOURCES" -ne 1 ]]; then
  ensure_app "$API_APP"
  ensure_app "$WEB_APP"

  echo "==> Managed Postgres ($DB_NAME, $REGION)"
  if ! "$FLY_BIN" mpg list 2>/dev/null | grep -q "$DB_NAME"; then
    "$FLY_BIN" mpg create --name "$DB_NAME" --region "$REGION" --plan Developer
  fi
  # attach sets DATABASE_URL as a secret on the API app (idempotent enough; tolerate re-attach)
  "$FLY_BIN" mpg attach "$DB_NAME" --app "$API_APP" || true

  echo "==> Redis ($REDIS_NAME)"
  if ! "$FLY_BIN" redis list 2>/dev/null | grep -q "$REDIS_NAME"; then
    "$FLY_BIN" redis create --name "$REDIS_NAME" --app "$API_APP" || \
      "$FLY_BIN" redis create --name "$REDIS_NAME"
  fi

  echo "==> Tigris object storage for $API_APP"
  "$FLY_BIN" storage create --app "$API_APP" || \
    echo "    (storage may already exist; continuing)"

  echo "==> uploading secrets (values never printed)"
  python3 infra/scripts/fly_secrets.py --app "$API_APP" --flyctl "$FLY_BIN"
else
  echo "==> skipping resource provisioning (--skip-resources)"
fi

echo "==> deploying API (+ worker process group)"
(cd apps/api && "$FLY_BIN" deploy -a "$API_APP" --remote-only)

echo "==> deploying web"
(cd apps/web && "$FLY_BIN" deploy -a "$WEB_APP" --remote-only)

echo "==> verifying"
curl -fsS "https://$API_APP.fly.dev/api/v1/health" && echo " api health ok"
curl -fsS -o /dev/null -w '%{http_code}\n' "https://$WEB_APP.fly.dev/login"
echo "done: https://$WEB_APP.fly.dev (register the first account, then add BYOK keys in Settings > Providers)"
