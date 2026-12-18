#!/usr/bin/env bash
# Run uvicorn, the Arq worker, and embedded clamd on one Fly machine.
#
# Fly gives each process group its own machine, and the free trial is capped
# at three machines organization-wide (the release machine counts too).
# Colocating the three processes keeps the API at one machine while preserving
# the separate roles. If any process exits, tear the rest down and exit
# non-zero so Fly restarts the machine.
set -u

APP_PID=""
WORKER_PID=""
CLAM_PID=""

teardown() {
  kill "$APP_PID" "$WORKER_PID" "$CLAM_PID" 2>/dev/null || true
  wait 2>/dev/null || true
}

trap 'teardown; exit 0' TERM INT

/app/docker/run-clamd.sh &
CLAM_PID=$!
arq app.workers.settings.WorkerSettings &
WORKER_PID=$!
uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips '*' &
APP_PID=$!

if wait -n; then
  :
else
  status=$?
  echo "supervise: a process exited ($status); restarting the machine" >&2
  teardown
  exit 1
fi

teardown
exit 1