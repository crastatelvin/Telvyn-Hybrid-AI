#!/bin/sh
# Refresh signatures, then run clamd in the foreground. Started by
# docker/supervise.sh on the Fly API machine; the Compose stack uses a
# separate clamav service and never runs this script.
set -eu

CLAMD="$(command -v clamd || echo /usr/sbin/clamd)"
FRESHCLAM="$(command -v freshclam || echo /usr/bin/freshclam)"

mkdir -p /var/lib/clamav /tmp

# One refresh before serving so uploads are scanned with current signatures
# as soon as the process is reachable.
"$FRESHCLAM" --config=/app/docker/freshclam.conf --quiet || true

# Keep signatures current in the background (ClamAV recommends daily updates).
(
  while true; do
    sleep 21600
    "$FRESHCLAM" --config=/app/docker/freshclam.conf --quiet || true
  done
) &

exec "$CLAMD" --foreground --config=/app/docker/clamd.conf
