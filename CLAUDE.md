# Jobapplier: working rules

Jobapplier finds jobs, scores them, writes a tailored resume and cover letter for each, and fills in
application forms in a visible browser. The user always presses Submit. It ships as a desktop app (a
PyInstaller bundle of the FastAPI UI in `src/applypilot/ui/`). `docs/HANDOFF.md` has the code map and
history; read it before a large change. The package, data folder (`~/.applypilot`, or `APPLYPILOT_DIR`)
and env vars keep the old name `applypilot` on purpose: renaming them breaks users' saved data.

## Setup and checks

- Install: `pip install -e ".[dev,ui]" -r packaging/requirements-desktop.txt`
- Tests: `python -m pytest tests -q -p no:cacheprovider`. A few browser tests skip or fail without a
  display; CI runs them under xvfb.
- Lint: `ruff check --select E,F,W src packaging tests evals` (line length 120). The hook in
  `.claude/settings.json` runs it before every `git push` and blocks the push if it fails.
- UI changes: prove them with the `/verify` skill (`.claude/skills/verify/`). It seeds a throwaway
  account, clicks through the real page and checks the saved files. Add a journey when you add a
  user-facing feature.

## Code rules

- Read a job's title with `applypilot.database.job_title(job)`, never `job["title"]`: AI-read listings
  can lack one, and that crashed whole tailoring runs. `tests/test_conventions.py` enforces it.
- The page script is four classic scripts loaded in order (`app.js`, `setup.js`, `jobs.js`,
  `boot.js`) sharing top-level names. A new static file must be added to `STATIC_FILES` in
  `ui/server.py`, to `index.html`, and to the desktop smoke test.
- Never add code that clicks a final Submit, scrapes SEEK (its terms forbid it), or evades bot
  detection or CAPTCHAs.

## Branch, PR and release

1. Work on the session's branch, restarted from `origin/master` (PRs are squash-merged). If a push is
   rejected, `git merge -s ours origin/<branch>` and push again; never force-push.
2. Open the PR with `gh api repos/grantfrefg/jobapplier/pulls` (GraphQL `gh pr` doesn't work here),
   wait for the three CI test jobs, then squash-merge with
   `gh api -X PUT .../pulls/N/merge -f merge_method=squash -f sha=<head>`. Merge only when the user
   has asked for it.
3. A release bumps the version in three places (`pyproject.toml`, `src/applypilot/__init__.py`,
   `CFBundleShortVersionString` in `packaging/Jobapplier.spec`) and moves CHANGELOG's Unreleased notes
   under the new version. Before releasing, review the diff since the last tag hard (`/thermos` where
   available).
4. The user publishes the GitHub release `vX.Y.Z`. That runs `desktop.yml`, which builds and attaches
   three zips (Windows, Mac Apple Silicon, Mac Intel). Check all three are attached. If the Apple
   Silicon job is cancelled for lack of a runner, rerun it with
   `gh api -X POST repos/grantfrefg/jobapplier/actions/runs/<id>/rerun-failed-jobs`.

## Bug reports from testers

Reproduce first: a failing test, or a `/verify` journey, before the fix. Ask for the files in
`~/.applypilot/logs` (`worker-0.log` for applying) when the cause isn't visible. Say plainly what you
could not test (for example a real Claude Code or Codex sign-in, or a Mac-only path).
