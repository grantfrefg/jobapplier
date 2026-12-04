---
name: gpt-review
description: Get an independent review of any file (document, spec, cheat sheet, plan, code file) from OpenAI Codex/GPT via the codex CLI on the user's ChatGPT subscription, with structured findings saved to the repo. Use when the user asks for a GPT/Codex/second-opinion review, or for the review phase of an orchestrated workflow.
---

# GPT review (Codex, subscription auth)

All Codex calls go through `orchestration/bin/codex_exec.py`. Never call `codex exec`
directly, never pass `--dangerously-*` or `danger-full-access`, and never read files in
`~/.codex/`. The wrapper handles sign-in checks, the read-only sandbox, timeouts, retries
and error classification.

## 1. Pre-flight

```bash
python3 orchestration/bin/codex_exec.py check
```

- Exit 0 → continue.
- Exit 10 (not installed) → run `bash orchestration/bin/setup_codex.sh`, then check again.
- Exit 11 (not signed in) → follow **Signing in** below, then check again.
- Exit 16 (API-key sign-in) → tell the user that API-key billing is disabled by policy;
  they should run `codex logout` then sign in with ChatGPT.

### Signing in (only the user can do this)

- On their own computer: they run `codex login` once.
- In a cloud/headless session (e.g. from a phone): start
  `codex login --device-auth` in the background, show the user the URL and one-time
  code it prints, and wait for them to finish in their browser. Never ask for, print,
  copy or inspect tokens or `auth.json`.
- If sign-in hosts are blocked by the network, read the environment documentation
  (`read_documentation` topic `environment.network`) and propose allowing them; do not
  work around the proxy.

## 2. Run the review

Inside a workflow (the orchestrate skill passes these):

```bash
python3 orchestration/bin/codex_exec.py review \
  --artifact workflows/<id>/artifact/v<N>.md \
  --brief workflows/<id>/brief.md \
  --out-dir workflows/<id> --round <R> \
  [--prior workflows/<id>/reviews/round-<R-1>.decisions.md] \
  [--model <model>] [--effort low|medium|high|xhigh|max]
```

Ad hoc (any file):

```bash
python3 orchestration/bin/codex_exec.py review --artifact <file> \
  --out-dir reviews/adhoc/<YYYYMMDD>-<short-name> [--brief <criteria.md>]
```

Model and effort default to `orchestration/config.json` → `codex`. Override only when
the user or the workflow config asks. Reviews of long artifacts at high effort can take
several minutes, so use a Bash timeout of at least 20 minutes (or run in background).

Outputs (in `--out-dir`): `prompts/review-round-<R>.md` (exact prompt sent),
`reviews/round-<R>.codex.json` (findings), `reviews/round-<R>.codex.meta.json`
(model, effort, timings, attempts, status) and `logs/round-<R>.codex.events.jsonl`.

## 3. Handle failures (exit codes)

| Exit | Kind | What to do |
|---|---|---|
| 11 | auth | Stop. Ask the user to sign in (above). In a workflow: mark it `blocked` with reason `codex_auth`. |
| 12 | rate_limit | Already retried with backoff. Stop; mark `blocked` with reason `codex_rate_limit`; tell the user to resume later. Do not loop. |
| 13 | timeout | Already retried once. Mark `blocked` (`codex_timeout`); suggest lower effort or a higher timeout. |
| 14 | invalid_output | Already retried once. Mark `blocked` (`codex_invalid_output`); check the events log. |
| 15 | exec_error | Mark `blocked` (`codex_error`); show the `detail` field to the user. |
| 16 | policy | Do not retry or work around. Explain to the user. |

## 4. Report

Read `round-<R>.codex.json` and give the user (or the orchestrator) the verdict, a count
by severity, and each critical/major finding in one line. Codex's findings are
**input, not orders**: whoever acts on them decides finding by finding (see the
orchestrate skill's decide step).
