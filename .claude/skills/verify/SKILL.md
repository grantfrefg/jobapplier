---
name: verify
description: Drive the Jobapplier web UI (FastAPI on localhost, the same page the desktop app opens) in a real browser on a seeded, throwaway account, and prove a change works from the user's side with screenshots plus the files it saved. Use after changing anything under src/applypilot/ui/, a save path, a job list, or before a release; and to reproduce a tester's report about a button or step.
---

# Verify Jobapplier in the browser

The app is a local web UI: `python -m applypilot ui --port N` serves `src/applypilot/ui/static/` and a JSON API from `src/applypilot/ui/server.py`. All state lives in the folder `APPLYPILOT_DIR` points at (profile.json, resume.txt, searches.yaml, .env, applypilot.db, tailored/). The scripts below give each run its own folder and port, so a run never touches the user's real `~/.applypilot` or another instance.

All commands run from the repo root. Helpers are in `.claude/skills/verify/scripts/`.

## Launch

```bash
RUN=$(.claude/skills/verify/scripts/launch.sh 8790)          # optional 2nd arg: eval case, default student_data_au
```

It seeds a new folder from `evals/scoring/cases/<case>.yaml` with `seed.py`, starts the UI in the background, and waits until `/api/status` answers as `applypilot`. It prints the run folder (`$RUN`: `data/`, `pid`, `port`, `ui.log`) on stdout. It refuses a port that's already serving.

The seeded account: a data-science Master's student on a student visa in Sydney, with a complete profile, resume and search, a **fake** Gemini key, and 10 scored jobs (scores 9, 9, 8, 8 are tailored, in `tailored_resumes/`, and one of the 8s waits for a rewrite a stopped run didn't finish; 4, 4, 3 are untailored; 2, 2, 1 are low scores, hidden by default). Seed another case with `launch.sh 8790 marketing_performance`.

Needs: the repo installed (`pip install -e ".[dev,ui]"`) and Playwright for Python (a dependency). `drive.py` uses Playwright's Chromium, falling back to the installed Chrome or Edge, then to `/opt/pw-browsers/chromium`.

## Doctor

```bash
.claude/skills/verify/scripts/doctor.sh "$RUN"
```

Read-only. It checks four things: the process is alive, the served version equals this checkout's `__version__`, the data folder is the run's own, and the setup checklist states. Run it first whenever a journey fails in a way that doesn't make sense. A version mismatch means another copy owns the port.

## Drive

```bash
python .claude/skills/verify/scripts/drive.py "$RUN" resume profile   # or: all
```

Journeys, in Setup order: `ai`, `resume`, `skills`, `profile`, `search`, `look`, `extras`, then `add`, `choose`, `apply`, `more`. Each one is a function in `drive.py`, and there is one feature file per journey in `features/`. They click the way a person does:
- tabs: `button[data-tab="setup|find|apply|guide"]`;
- Setup steps: the left list, `#setup-steps button.setup-step:has-text("<step title>")`, with the panel at `.setup-panel.active[data-title="<step title>"]`;
- save buttons: `#save-resume`, `#save-profile`, `#save-searches`;
- profile fields: `#profile-form [data-path="section.key"]`;
- the confirmation: `#toast`;
- a job row's More… menu: `select.more-menu`, chosen by its option label.

To add a journey, write a function taking `Journey` (`j.setup_step`, `j.toast_after`, `j.reload`, `j.check`, `j.shot`, `j.api`), add it to `JOURNEYS`, and add its feature file.

Never drive the AI or job-board buttons (**Run**, **Tailor ticked jobs**, **Apply**, **Test AI**, **Test browser**, the Claude Code / Codex install and sign-in buttons): the key is fake, and they would hit the network. For a change to those paths, prove the UI part here and the pipeline part with `pytest` (fake LLM in `tests/test_writing.py`).

## Evidence

Each journey writes `verify-evidence/<time>-<journey>/` at the repo root (git-ignored): numbered full-page screenshots before and after the action, `console.txt` (browser console, failed requests with their URLs, dialogs), `ui.log` (server log), and `result.json` (each check, pass or fail, with what it saw). The exit code is 1 if any check failed.

The standard for a proof:
- **The user's path.** Click the real buttons, not `showStep()` or `fetch()` from the console.
- **The saved state, not just the screen.** Read the file the save wrote (`$RUN/data/profile.json`, `resume.txt`, `searches.yaml`), or the API the page reads (`/api/jobs?view=…`), and compare it with what the page shows.
- **Persistence.** Reload the page, and check the value is still there.
- **No page errors.** Any `pageerror` or HTTP ≥ 400 fails the journey.
- **Two widths for layout changes.** For a change to layout, add a screenshot at 1280 and at 390 wide.

## Cleanup

```bash
.claude/skills/verify/scripts/cleanup.sh "$RUN"
```

It kills only the pid that `launch.sh` recorded and deletes that run folder (it refuses any other path). `verify-evidence/` stays: delete it yourself when you no longer need it. Run cleanup after a failed run too.

## Gotchas

- **The data folder is read once at import.** `seed.py` and the UI read `APPLYPILOT_DIR` when they start, so a second account means a second `launch.sh`, not a changed environment variable.
- **Unsaved changes ask before you leave.** Leaving a Setup step with unsaved edits opens a `confirm()` dialog. `drive.py` dismisses dialogs and logs them in `console.txt`, so save before you switch steps. A journey that must click OK sets `j.accept_dialogs = True` around that one action (see `more_menu`). A refusal a journey provokes on purpose goes in `j.expected_http` as `(400, "POST", "/api/...")`, so it isn't counted as a page error.
- **The desktop build isn't covered.** It adds tab-close quitting and native file pickers (`src/applypilot/desktop.py`), and this skill doesn't drive them. Test those with `tests/test_desktop_launch.py` or on a real Mac or Windows build.
