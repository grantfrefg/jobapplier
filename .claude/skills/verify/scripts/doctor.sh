#!/usr/bin/env bash
# Read-only: is the instance launch.sh started worth driving?
#   .claude/skills/verify/scripts/doctor.sh RUN
set -uo pipefail
cd "$(dirname "$0")/../../../.."
RUN="$1"; PORT="$(cat "$RUN/port")"; PID="$(cat "$RUN/pid")"
ok=1
kill -0 "$PID" 2>/dev/null && echo "process $PID: up" || { echo "process $PID: GONE (see $RUN/ui.log)"; ok=0; }
STATUS="$(curl -sf "http://127.0.0.1:$PORT/api/status")" || { echo "status API on $PORT: no answer"; exit 1; }
python - "$STATUS" "$RUN" <<'EOF' || ok=0
import json, sys
s, run = json.loads(sys.argv[1]), sys.argv[2]
from applypilot import __version__
checks = s["checks"]
print(f"version {s['version']} (checkout {__version__}): " + ("ok" if s["version"] == __version__ else "MISMATCH"))
print(f"data folder {s['data_dir']}: " + ("ours" if s["data_dir"].startswith(run) else "NOT OURS"))
print("setup checks:", ", ".join(f"{k}={'ok' if v else 'missing'}" for k, v in checks.items()))
sys.exit(0 if s["version"] == __version__ and s["data_dir"].startswith(run) else 1)
EOF
[ "$ok" = 1 ] && echo "doctor: OK" || { echo "doctor: NOT OK"; exit 1; }
