#!/usr/bin/env bash
# Stop the UI launch.sh started and delete its run folder. Evidence (verify-evidence/) is kept.
#   .claude/skills/verify/scripts/cleanup.sh RUN
set -uo pipefail
RUN="$1"
case "$RUN" in *jobapplier-verify.*) ;; *) echo "refusing: $RUN isn't a launch.sh run folder" >&2; exit 1;; esac
if [ -f "$RUN/pid" ]; then
  PID="$(cat "$RUN/pid")"
  kill "$PID" 2>/dev/null && for _ in $(seq 1 20); do kill -0 "$PID" 2>/dev/null || break; sleep 0.25; done
  kill -9 "$PID" 2>/dev/null || true
fi
rm -rf "$RUN"
echo "cleaned up $RUN"
