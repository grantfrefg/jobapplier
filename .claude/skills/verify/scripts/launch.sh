#!/usr/bin/env bash
# Start a Jobapplier UI for verification on its own data folder and port.
#   .claude/skills/verify/scripts/launch.sh [PORT] [CASE]
# Prints the RUN folder (data, pid, log) on the last line; pass it to doctor.sh and cleanup.sh.
set -euo pipefail
cd "$(dirname "$0")/../../../.."   # repo root
PORT="${1:-8790}"
CASE="${2:-student_data_au}"
if curl -s -o /dev/null "http://127.0.0.1:$PORT/"; then
  echo "port $PORT is already in use: pick another (never drive someone else's instance)" >&2; exit 1
fi
RUN="$(mktemp -d "${TMPDIR:-/tmp}/jobapplier-verify.XXXXXX")"
python .claude/skills/verify/scripts/seed.py "$RUN/data" "$CASE" >&2
APPLYPILOT_DIR="$RUN/data" nohup python -m applypilot ui --port "$PORT" >"$RUN/ui.log" 2>&1 &
echo $! >"$RUN/pid"
echo "$PORT" >"$RUN/port"
for _ in $(seq 1 60); do
  # Ready = the status API answers with our version, not just an open port
  if curl -sf "http://127.0.0.1:$PORT/api/status" | grep -q '"app":"applypilot"'; then
    echo "ready: http://127.0.0.1:$PORT (log $RUN/ui.log)" >&2; echo "$RUN"; exit 0
  fi
  if ! kill -0 "$(cat "$RUN/pid")" 2>/dev/null; then echo "UI exited; see $RUN/ui.log" >&2; tail -20 "$RUN/ui.log" >&2; exit 1; fi
  sleep 0.5
done
echo "UI didn't answer in 30s; see $RUN/ui.log" >&2; exit 1
