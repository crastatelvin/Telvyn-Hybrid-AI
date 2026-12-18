#!/usr/bin/env bash
# Deploy Telvyn to Fly.io: Managed or external Neon Postgres + Redis (sin),
# Tigris storage, telvyn-api (API + worker processes) and telvyn-web.
#
# Prerequisites: flyctl authenticated (`fly auth login`). Builds run on Fly's
# remote builders (--remote-only), so no local Docker/Kiri is required.
# Set NEON_OWNER_URL to use an external Neon database instead of Fly Managed
# Postgres. Usage: infra/scripts/fly-deploy.sh [--skip-resources]
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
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
NEON_OWNER_URL="${NEON_OWNER_URL:-}"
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
    "$FLY_BIN" apps create "$app"
  else
    echo "==> app $app exists"
  fi
}

# Strip Neon's pooled suffix so both URLs use the direct compute endpoint.
normalize_direct_url() {
  OWNER_URL="$1" python3 - <<'PY'
import os
from urllib.parse import urlsplit, urlunsplit

url = os.environ["OWNER_URL"]
if url.startswith("postgres://"):
    url = "postgresql://" + url[len("postgres://"):]
elif url.startswith("postgresql+asyncpg://"):
    url = "postgresql://" + url[len("postgresql+asyncpg://"):]
parts = urlsplit(url)
host = parts.hostname or ""
if "-pooler" in host:
    direct = host.replace("-pooler", "", 1)
    netloc = parts.netloc.replace(parts.hostname, direct, 1)
    url = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
print(url)
PY
}

# Derive the limited runtime role URL from the admin URL (same host/database,
# generated password, telvyn_app user).
derive_runtime_url() {
  OWNER_URL="$1" python3 - <<'PY'
import os
from secrets import token_urlsafe
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

owner = os.environ["OWNER_URL"]
if owner.startswith("postgres://"):
    owner = "postgresql://" + owner[len("postgres://"):]
elif owner.startswith("postgresql+asyncpg://"):
    owner = "postgresql://" + owner[len("postgresql+asyncpg://"):]
parts = urlsplit(owner)
password = token_urlsafe(32)
network = f"telvyn_app:{quote(password, safe='')}@{parts.hostname}"
if parts.port:
    network += f":{parts.port}"
pairs = parse_qsl(parts.query, keep_blank_values=True)
sslmode = dict(pairs).get("sslmode")
pairs = [(key, value) for key, value in pairs if key not in ("sslmode", "channel_binding")]
if sslmode is not None and not any(key == "ssl" for key, _ in pairs):
    pairs.append(("ssl", sslmode))
query = urlencode(pairs)
print(urlunsplit(("postgresql+asyncpg", network, parts.path, query, parts.fragment)))
PY
}

if [[ "$SKIP_RESOURCES" -ne 1 ]]; then
  ensure_app "$API_APP"
  ensure_app "$WEB_APP"

  if [[ -n "${NEON_OWNER_URL:-}" ]]; then
    echo "==> External Neon Postgres (direct endpoint)"
    owner_url="$(normalize_direct_url "$NEON_OWNER_URL")"
    runtime_url="$(derive_runtime_url "$owner_url")"
    if ! DATABASE_URL="$runtime_url" MIGRATION_DATABASE_URL="$owner_url" python3 - <<'PY'
import os
from urllib.parse import urlsplit

runtime = urlsplit(os.environ["DATABASE_URL"])
owner = urlsplit(os.environ["MIGRATION_DATABASE_URL"])
same = (
    runtime.hostname == owner.hostname
    and (runtime.port or 5432) == (owner.port or 5432)
    and runtime.path.lstrip("/") == owner.path.lstrip("/")
)
raise SystemExit(0 if same else 1)
PY
    then
      echo "error: external database URLs must share a host and database" >&2
      exit 1
    fi
    printf 'DATABASE_URL=%s\nMIGRATION_DATABASE_URL=%s\n' \
      "$runtime_url" "$owner_url" | "$FLY_BIN" secrets import -a "$API_APP" >/dev/null
    echo "    database roles configured (owner for migrations, telvyn_app for the API/worker)"
  else
    echo "==> Managed Postgres ($DB_NAME, $REGION)"
    MPG_ORG="${FLY_ORG:-personal}"
    resolve_cluster_id() {
      "$FLY_BIN" mpg list --org "$MPG_ORG" --json 2>/dev/null |
        CLUSTER_NAME="$DB_NAME" python3 -c '
import json, os, sys
try:
    data = json.load(sys.stdin)
except Exception:
    raise SystemExit(1)
rows = data if isinstance(data, list) else data.get("clusters", [])
for row in rows:
    if row.get("name") == os.environ["CLUSTER_NAME"]:
        print(row.get("id", ""))
        break
'
    }
    cluster_id="$(resolve_cluster_id)"
    if [[ -z "$cluster_id" ]]; then
      "$FLY_BIN" mpg create --name "$DB_NAME" --region "$REGION" --plan Developer --org "$MPG_ORG" >/dev/null
      cluster_id="$(resolve_cluster_id)"
    fi
    if [[ -z "$cluster_id" ]]; then
      echo "error: could not resolve Managed Postgres cluster $DB_NAME in $MPG_ORG" >&2
      exit 1
    fi
    # mpg attach prints the cluster connection string but refuses to overwrite
    # an existing secret. Attach under a temporary variable, capture the owner
    # URL, then remove the temporary secret. The runtime URL uses a separate
    # limited role; the release command provisions/grants it after migrations.
    owner_var="MIGRATION_DATABASE_URL_TMP_$(date +%s)_$$"
    cleanup_tmp() {
      "$FLY_BIN" secrets unset -a "$API_APP" "$owner_var" >/dev/null 2>&1 || true
    }
    trap cleanup_tmp EXIT
    attach_log="$(mktemp)"
    if ! "$FLY_BIN" mpg attach "$cluster_id" --app "$API_APP" \
        --variable-name "$owner_var" >"$attach_log" 2>&1; then
      echo "    mpg attach failed:"
      tail -n 3 "$attach_log" >&2 || true
      rm -f "$attach_log"
      exit 1
    fi
    owner_url="$(
      OWNER_ATTACH_LOG="$attach_log" python3 - <<'PY'
import os
import re
from urllib.parse import urlsplit

text = open(os.environ["OWNER_ATTACH_LOG"], encoding="utf-8").read()
for match in re.finditer(r"postgres(?:ql)?(?:\+asyncpg)?://\S+", text):
    candidate = match.group(0).rstrip("`),.;,")
    parts = urlsplit(candidate)
    if parts.hostname and parts.path not in ("", "/"):
        print(candidate)
        break
PY
    )"
    rm -f "$attach_log"
    cleanup_tmp
    trap - EXIT
    if [[ -z "$owner_url" ]]; then
      echo "error: could not read the Managed Postgres connection string from 'fly mpg attach'." >&2
      echo "       Set MIGRATION_DATABASE_URL on $API_APP manually, then re-run." >&2
      exit 1
    fi

    # Build the runtime URL with a generated password for the limited role.
    runtime_url="$(derive_runtime_url "$owner_url")"

    # Import both URLs in one secret update (values are not printed).
    printf 'DATABASE_URL=%s\nMIGRATION_DATABASE_URL=%s\n' \
      "$runtime_url" "$owner_url" | "$FLY_BIN" secrets import -a "$API_APP" >/dev/null
    echo "    database roles configured (owner for migrations, telvyn_app for the API/worker)"
  fi

  echo "==> Redis"
  if [[ -n "${REDIS_URL:-}" ]]; then
    # External Redis (for example Upstash) supplied by the operator; skip
    # Fly-managed Redis, which requires a payment method on small accounts.
    "$FLY_BIN" secrets set -a "$API_APP" "REDIS_URL=$REDIS_URL" >/dev/null
    echo "    REDIS_URL secret set (external Redis)"
  else
    echo "==> Redis ($REDIS_NAME)"
    if ! "$FLY_BIN" redis list 2>/dev/null | grep -q "$REDIS_NAME"; then
      "$FLY_BIN" redis create --name "$REDIS_NAME" --region "$REGION" --disable-eviction --no-replicas
    fi
    # Redis belongs to the org; apps connect via its URL secret. Capture the
    # URL (it contains a password) without printing it, then set the secret.
    redis_url="$("$FLY_BIN" redis status "$REDIS_NAME" 2>/dev/null | grep -oE 'rediss?://[^[:space:]"]+' | head -n 1 || true)"
    if [[ -n "$redis_url" ]]; then
      "$FLY_BIN" secrets set -a "$API_APP" "REDIS_URL=$redis_url" >/dev/null
      echo "    REDIS_URL secret set"
    else
      echo "    WARNING: could not read the Redis URL; set the REDIS_URL secret manually (fly redis status $REDIS_NAME)"
    fi
    unset redis_url
  fi

  if [[ -n "${S3_ENDPOINT:-}" && -n "${S3_ACCESS_KEY:-}" ]]; then
    echo "==> Object storage ($S3_ENDPOINT, bucket ${S3_BUCKET:-telvyn})"
    echo "    external S3-compatible endpoint configured"
  else
    echo "==> Tigris object storage for $API_APP"
    storage_log="$(mktemp)"
    if ! "$FLY_BIN" storage create --app "$API_APP" --name "${FLY_BUCKET_NAME:-telvyn}" --yes >"$storage_log" 2>&1; then
      echo "    storage create failed (bucket may already exist for this app):"
      tail -n 3 "$storage_log" || true
    fi
    rm -f "$storage_log"
  fi

  echo "==> uploading secrets (values never printed)"
  python3 infra/scripts/fly_secrets.py --app "$API_APP" --flyctl "$FLY_BIN"
else
  echo "==> skipping resource provisioning (--skip-resources)"
fi

echo "==> deploying API (+ worker process group)"
# The free trial is capped at 3 machines total; HA needs a payment method.
# Set FLY_HA=true on accounts that allow it.
(cd apps/api && "$FLY_BIN" deploy -a "$API_APP" --remote-only --ha="${FLY_HA:-false}")

echo "==> deploying web"
(cd apps/web && "$FLY_BIN" deploy -a "$WEB_APP" --remote-only --ha="${FLY_HA:-false}")

echo "==> verifying"
curl -fsS "https://$API_APP.fly.dev/api/v1/health" && echo " api health ok"
curl -fsS -o /dev/null -w '%{http_code}\n' "https://$WEB_APP.fly.dev/login"
echo "done: https://$WEB_APP.fly.dev (register the first account, then add BYOK keys in Settings > Providers)"
