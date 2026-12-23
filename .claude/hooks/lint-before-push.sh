#!/usr/bin/env bash
# PreToolUse hook (Bash): before a `git push`, run the same ruff check CI runs and block the push
# if it fails, so a lint error (a long line has broken CI before) is fixed before it costs a CI round.
# Reads the hook's JSON on stdin; exit 2 blocks the tool call and shows stderr to Claude.
command=$(jq -r '.tool_input.command // ""')
case "$command" in
  *"git push"*) ;;
  *) exit 0 ;;
esac
cd "${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}" || exit 0
command -v ruff >/dev/null 2>&1 || { echo "lint-before-push: ruff isn't installed; push not checked" >&2; exit 0; }
if ! out=$(ruff check --select E,F,W src packaging tests evals 2>&1); then
  printf 'Push blocked: ruff (the check CI runs) failed. Fix these, commit, then push again.\n%s\n' "$out" >&2
  exit 2
fi
exit 0
