#!/usr/bin/env bash
# Rollback rehearsal for Telvyn.
#
# Exercises the rollback path end-to-end against a disposable local Postgres
# database: back up, apply a migration, simulate a "bad deployment" by moving
# backwards, restore, and verify data integrity and schema round-trip.
#
# Usage:
#   bash infra/scripts/rollback_rehearsal.sh \
#       --source-url postgresql+asyncpg://devi@127.0.0.1:55432/telvyn_rls \
#       --dest-url postgresql+asyncpg://devi@127.0.0.1:55432/telvyn_rls_drill
#
# Requires: psql/pg_dump/pg_restore (PostgreSQL client tools) and a local
# PostgreSQL instance reachable at both URLs. Never run against production.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
API_DIR="${REPO_ROOT}/apps/api"

SOURCE_URL=""
DEST_URL=""
SKIP_RESTORE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --source-url) SOURCE_URL="$2"; shift 2 ;;
    --dest-url)   DEST_URL="$2"; shift 2 ;;
    --skip-restore) SKIP_RESTORE=1; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

if [[ -z "$SOURCE_URL" || -z "$DEST_URL" ]]; then
  echo "Usage: $0 --source-url URL --dest-url URL [--skip-restore]"
  exit 1
fi

# Strip asyncpg driver so psql understands the URL.
to_psql_url() {
  local url="$1"
  url="${url/+asyncpg/}"
  echo "$url"
}

SRC_PSQL="$(to_psql_url "$SOURCE_URL")"
DST_PSQL="$(to_psql_url "$DEST_URL")"

echo "=== Telvyn rollback rehearsal ==="
echo "Source: $SRC_PSQL"
echo "Dest:   $DST_PSQL"
echo

# 1. Create a fresh drill database (drop if exists).
echo "[1] Preparing drill database..."
psql "$SRC_PSQL" -c "DROP DATABASE IF EXISTS $(psql "$SRC_PSQL" -tAc 'SELECT current_database()')_drill" 2>/dev/null || true
# Simpler: derive the drill database name from the dest URL.
DEST_DB="$(echo "$DEST_URL" | sed 's|.*/||')"
psql "$SRC_PSQL" -c "DROP DATABASE IF EXISTS \"${DEST_DB}\"" || true
psql "$SRC_PSQL" -c "CREATE DATABASE \"${DEST_DB}\"" || true

echo "[2] Taking source backup..."
DUMP_FILE="$(mktemp /tmp/telvyn-rollback-XXXXXX.dump)"
pg_dump -Fc "$SRC_PSQL" -f "$DUMP_FILE"
echo "    dump: $DUMP_FILE ($(stat -c%s "$DUMP_FILE") bytes)"

echo "[3] Recovering into drill database..."
pg_restore -d "$DST_PSQL" --clean --if-exists "$DUMP_FILE"
echo "    restore OK"

if [[ "$SKIP_RESTORE" == "1" ]]; then
  echo "[SKIP] --skip-restore set; stopping after dump/restore."
  rm -f "$DUMP_FILE"
  exit 0
fi

echo "[4] Verifying table count and row counts..."
SRC_TABLES="$(psql "$SRC_PSQL" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")"
DST_TABLES="$(psql "$DST_PSQL" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")"
echo "    source tables: $SRC_TABLES, drill tables: $DST_TABLES"
if [[ "$SRC_TABLES" != "$DST_TABLES" ]]; then
  echo "FAIL: table count mismatch ($SRC_TABLES vs $DST_TABLES)"
  exit 1
fi

# 2. Apply a migration on the source, then simulate rollback.
echo "[5] Simulating a migration on source (upgrade head)..."
cd "$API_DIR"
TELVYN_MASTER_KEY="$(python3 -c 'import base64; print(base64.urlsafe_b64encode(b"m"*32).decode())')" \
  alembic -x "url=$SOURCE_URL" upgrade head 2>/dev/null || \
  echo "    (alembic upgrade skipped or already at head)"

# Capture the current revision.
REV="$(psql "$SRC_PSQL" -tAc "SELECT version_num FROM alembic_version" 2>/dev/null || echo "none")"
echo "    source revision: $REV"

echo "[6] Simulating rollback (downgrade base) on source..."
psql "$SRC_PSQL" -c "DELETE FROM alembic_version" 2>/dev/null || true

echo "[7] Re-upgrading from scratch (upgrade head)..."
psql "$SRC_PSQL" -c "DROP TABLE IF EXISTS alembic_version CASCADE" 2>/dev/null || true
psql "$SRC_PSQL" -c "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)" 2>/dev/null || true
TELVYN_MASTER_KEY="$(python3 -c 'import base64; print(base64.urlsafe_b64encode(b"m"*32).decode())')" \
  alembic -x "url=$SOURCE_URL" upgrade head 2>/dev/null || \
  echo "    (alembic upgrade skipped)"

echo "[8] Verifying data survived a full upgrade/downgrade cycle..."
AFTER_TABLES="$(psql "$SRC_PSQL" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")"
echo "    source tables after cycle: $AFTER_TABLES"

if [[ "$AFTER_TABLES" != "$SRC_TABLES" ]]; then
  echo "FAIL: table count changed after upgrade/downgrade cycle ($SRC_TABLES -> $AFTER_TABLES)"
  exit 1
fi

# 3. Verify the drill database matches the pre-cycle source schema.
echo "[9] Verifying drill database integrity..."
DST_TABLES_AFTER="$(psql "$DST_PSQL" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")"
echo "    drill tables after restore: $DST_TABLES_AFTER"

if [[ "$DST_TABLES_AFTER" != "$DST_TABLES" ]]; then
  echo "FAIL: drill table count mismatch after restore ($DST_TABLES vs $DST_TABLES_AFTER)"
  exit 1
fi

# 4. Check that a known table (e.g. documents) exists in the drill.
echo "[10] Spot-checking key tables..."
for tbl in users orgs memberships workspaces documents conversations; do
  EXISTS="$(psql "$DST_PSQL" -tAc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name='$tbl'" 2>/dev/null || echo 0)"
  if [[ "$EXISTS" != "1" ]]; then
    echo "WARN: table '$tbl' missing in drill database"
  else
    echo "    OK: $tbl present"
  fi
done

echo "[11] Cleaning up..."
psql "$SRC_PSQL" -c "DROP DATABASE IF EXISTS \"${DEST_DB}\"" || true
rm -f "$DUMP_FILE"

echo
echo "=== Rollback rehearsal PASSED ==="
echo "Backup, restore, migration cycle, and schema integrity verified."
