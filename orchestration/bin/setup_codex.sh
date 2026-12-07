#!/usr/bin/env bash
# Install the pinned Codex CLI if missing, then report sign-in status.
# Safe to re-run. Never reads or prints credentials.
set -euo pipefail

CODEX_VERSION="${CODEX_VERSION:-0.173.0}"

if command -v codex >/dev/null 2>&1 && codex --version 2>/dev/null | grep -q "$CODEX_VERSION"; then
  echo "codex $CODEX_VERSION already installed"
else
  echo "installing @openai/codex@$CODEX_VERSION"
  npm install -g "@openai/codex@$CODEX_VERSION" >/dev/null
fi
codex --version

if codex login status >/dev/null 2>&1; then
  codex login status 2>&1 | head -1
else
  cat <<'EOF'
Codex is not signed in. Sign in with your ChatGPT subscription:
  - On your own computer:        codex login
  - Headless / cloud / phone:    codex login --device-auth
    (open the printed URL on any device and enter the one-time code)
EOF
fi
