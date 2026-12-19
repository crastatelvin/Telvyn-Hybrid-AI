#!/usr/bin/env bash
# Run uvicorn and embedded clamd on one Fly machine, keeping the Arq worker
# alive in a restart loop.
#
# Fly gives each process group its own machine, and the free trial is capped
# at three machines organization-wide (the release machine counts too).
# Colocating the processes keeps the API at one machine while preserving the
# separate roles. A worker crash (for example a transient Redis/TLS failure)
# must not take the API down; only an API or clamd exit restarts the machine.
set -u

APP_PID=""
CLAM_PID=""
WORKER_PID=""
WORKER_LOOP_PID=""

teardown() {
  [[ -n "${WORKER_LOOP_PID:-}" ]] && kill "$WORKER_LOOP_PID" 2>/dev/null || true
  [[ -n "${WORKER_PID:-}" ]] && kill "$WORKER_PID" 2>/dev/null || true
  [[ -n "${APP_PID:-}" ]] && kill "$APP_PID" 2>/dev/null || true
  [[ -n "${CLAM_PID:-}" ]] && kill "$CLAM_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}

trap 'teardown; exit 0' TERM INT

/app/docker/run-clamd.sh &
CLAM_PID=$!

uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*' &
APP_PID=$!

# Worker loop: restart only the Arq worker if it exits, keeping the API and
# scanner online. Back off exponentially so a persistent configuration error
# cannot spin the CPU.
(
  backoff=2
  while kill -0 "$APP_PID" 2>/dev/null && kill -0 "$CLAM_PID" 2>/dev/null; do
    arq app.workers.settings.WorkerSettings &
    WORKER_PID=$!
    wait "$WORKER_PID"
    status=$?
    echo "supervise: worker exited ($status); restarting in ${backoff}s" >&2
    sleep "$backoff"
    if (( backoff * 2 <= 30 )); then
      backoff=$(( backoff * 2 ))
    fi
  done
) &
WORKER_LOOP_PID=$!

# Restart the machine if the API or clamd dies; the worker is handled above.
while kill -0 "$APP_PID" 2>/dev/null && kill -0 "$CLAM_PID" 2>/dev/null; do
  sleep 5
done

echo "supervise: api or clamd exited; restarting the machine" >&2
teardown
exit 1