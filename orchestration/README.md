# Agent orchestration kit: how it works

Claude Code is the orchestrator. Claude subagents draft, revise and validate. OpenAI
Codex, run through its official CLI on your ChatGPT subscription, gives an independent
review. Everything (prompts, findings, decisions, progress) is stored as files in the
repo, so work survives interruptions and is auditable.

There is no framework, database, MCP server or API key: just Claude Code's native
subagents and skills, two small Python scripts (standard library only) and the
`codex` CLI.

## Verified environment (2026-12-03)

| Component | Version / finding |
|---|---|
| Claude Code | 2.1.335. Project subagents in `.claude/agents/*.md` (frontmatter: `model`, `effort`, `tools`); skills in `.claude/skills/*/SKILL.md`. Auth: your Claude subscription (the session's own login). |
| Codex CLI | `@openai/codex` 0.173.0, pinned in `orchestration/bin/setup_codex.sh`. |
| Codex auth | `codex login` (browser) or `codex login --device-auth` (one-time code; works from a phone). `codex login status` reports the mode without printing secrets. |
| Codex non-interactive | `codex exec` with `--sandbox read-only\|workspace-write`, `-m <model>`, `-c model_reasoning_effort="<level>"`, `--output-schema`, `-o`, `--json`, `--ephemeral`. |
| Codex models (built-in catalog) | `gpt-6.2-sol`, `gpt-6.2-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6-sol`, `gpt-6-luna`, `gpt-5.6-*`, `gpt-5.5`, … Which ones your plan allows is decided by the server at run time; `model: null` in config means "your account's default". |
| Codex reasoning effort | `low`, `medium`, `high`, `xhigh`, `max`, and `ultra` on some models. Run `codex debug models` to see each model's levels. |
| Codex sandbox | The Linux sandbox works in Claude Code cloud containers. In read-only mode, writes fail with "Read-only file system". |

## Components

```
CLAUDE.md                              rules every session follows
.claude/agents/{drafter,reviewer,reviser,validator}.md
.claude/skills/gpt-review/SKILL.md     reusable: Codex review of any file
.claude/skills/orchestrate/SKILL.md    the workflow loop
orchestration/config.json              kit defaults (replaced on kit update)
orchestration/config.local.json        your project's overrides (optional; never touched by the installer)
orchestration/RULES.md                 rules imported into CLAUDE.md
orchestration/VERSION, .kit-manifest.json   installed kit version and file hashes
orchestration/bin/codex_exec.py        the only way Codex is called
orchestration/bin/wf.py                workflow state machine (resume, caps, approvals)
orchestration/bin/_config.py           loads config.json + config.local.json
orchestration/bin/setup_codex.sh       install pinned codex + sign-in status
orchestration/prompts/review.md        review prompt template
orchestration/schemas/review.schema.json   structured findings format
orchestration/claude-settings.recommended.json   permission rules to install (see Security)
orchestration/tests/                   offline tests with a fake codex
workflows/<id>/                        one folder per run (committed)
```

### Roles and models

| Role | Who | Default model / effort | Change it in |
|---|---|---|---|
| Orchestrator | main Claude Code session | whatever the session runs | `/model` |
| Drafter | `drafter` subagent | opus / high | agent frontmatter, or `state.json` → `config.claude.drafter` |
| Independent review | Codex via `gpt-review` | account default / high | `config.local.json` → `codex`, or `--model/--effort` |
| Second review (optional) | `reviewer` subagent | sonnet / high | `config.workflow.claude_review: true` |
| Reviser | `reviser` subagent | opus / medium | frontmatter / config |
| Validator | `validator` subagent | sonnet / medium | frontmatter / config |

Note: a newly added agent file may not be usable immediately in the session that
created it (in testing it appeared a few minutes later). Until then the orchestrator
can run a general-purpose subagent with the same instructions and model.

## The workflow

```
brief ─► draft ─► review(R) ─► decide ─► revise ─┐
                    ▲                            │ blocking accepted & R < cap
                    └────────────────────────────┘
                              otherwise ─► validate ─► finalize ─► [human approval] ─► done
```

- **brief**: task and checkable acceptance criteria in `brief.md`. This is the contract
  every other step is judged against.
- **review**: Codex sees only the brief and the artifact (plus the previous round's
  findings and decisions from round 2 on), not Claude's reasoning. That keeps it independent.
- **decide**: Claude records accept / accept-modified / reject / defer, with a reason,
  for every finding in `reviews/round-R.decisions.md`. Feedback is applied only where it
  is justified; factual claims from either model get checked.
- **Limits**: `max_review_rounds` (default 2) is enforced by `wf.py`, which refuses a
  further review. After the last review there is at most one revise → validate pass;
  anything still blocking is **escalated** to you.
- **Checkpoints**: any of `after_brief`, `after_draft`, `after_each_review`,
  `before_finalize` (default: `before_finalize`). The workflow stops with status
  `awaiting_approval` until you answer. Only your own message counts as approval. While waiting, `wf.py advance` refuses every move; "changes requested" keeps the
  workflow at that checkpoint (`changes_requested`) until the changes are made and approval is asked again.

### Files in a workflow folder

| File | Contents |
|---|---|
| `state.json` | phase, status, round, version, config snapshot, approvals, full history |
| `log.md` | readable timeline |
| `brief.md` | task and acceptance criteria |
| `artifact/vN.md` | every version |
| `prompts/review-round-R.md` | exact prompt sent to Codex |
| `reviews/round-R.codex.json` / `.meta.json` | findings / model, effort, timings, attempts, token usage |
| `reviews/round-R.decisions.md` | Claude's adjudication |
| `reviews/validation.md` | per-criterion PASS/FAIL |
| `logs/round-R.codex.events.jsonl` | raw Codex event stream, for debugging |

### Resuming

Say "resume workflow <id>" (or "what workflows are open?"). Claude runs
`wf.py status <id>` and follows `next_action`. Each phase is committed when it
finishes, so an interruption loses at most the phase in progress, which is simply redone.

## Failure handling

`codex_exec.py` sorts every failure into one kind with its own exit code:

| Exit | Kind | Automatic behaviour | Then |
|---|---|---|---|
| 10 | not installed | none | `setup_codex.sh` |
| 11 | auth (signed out, expired token) | never retried | workflow `blocked`; you sign in; resume |
| 12 | rate / usage limit | 2 retries with 30s, 120s backoff | `blocked`; resume later (plan limits can last hours) |
| 13 | timeout (default 900s) | 1 retry | `blocked`; lower effort or raise the timeout |
| 14 | invalid output (not JSON / schema) | 1 retry | `blocked`; inspect the events log |
| 15 | other execution error | 1 retry | `blocked`; error detail shown |
| 16 | policy refusal | never | explained to you |

Retry counts, backoff and timeout live in `config.json`; override them in `config.local.json`. Failed attempts are recorded in
the round's `.meta.json`.

## Security and authentication

- **Subscription auth only.** The wrapper removes `OPENAI_API_KEY`, `CODEX_API_KEY` and
  related variables from Codex's environment, and refuses to run if Codex is signed in
  with an API key (unless you set `codex.allow_api_key_auth: true`). Claude subagents use
  the Claude Code session's own sign-in.
- **No credential handling.** Nothing reads `~/.codex/auth.json` or Claude's credential
  files. Sign-in state is checked only with `codex login status`. Only you sign in.
- **Sandbox.** Reviews run `--sandbox read-only --ephemeral` in an empty temporary
  working directory, with the artifact passed on stdin, shell environment inheritance
  limited to `core`, and Codex's browser, computer-use and apps features turned off. `danger-full-access`
  and the `--dangerously-*` flags are refused by the wrapper. `run --sandbox workspace-write`
  exists for future delegated edits; use it only with `--cd` pointing at a narrow folder.
- **Permission rules.** `orchestration/claude-settings.recommended.json` pre-approves the
  wrapper and state tool and denies dangerous Codex flags and credential reads. Claude
  may not grant itself permissions, so you install it yourself: merge it into
  `.claude/settings.json` (shared) or `.claude/settings.local.json` (just you). These
  rules are guard rails; the real boundary is Codex's sandbox.
- `.gitignore` excludes `.codex/`, `auth.json` and `.credentials.json`.

## Where Codex runs

**Cloud session (e.g. working from a phone).** The cloud environment the repo runs in
must allow `chatgpt.com` and `auth.openai.com`, and should install Codex in its setup
script (`npm install -g @openai/codex@0.173.0 || true`). Once per ChatGPT account,
enable "device code authorization" under ChatGPT → Settings → Security, on chatgpt.com
in a browser (the mobile app does not show it). Then, in each new cloud session that
needs Codex:

1. If `codex` is missing, Claude runs `bash orchestration/bin/setup_codex.sh`.
2. Claude starts `codex login --device-auth` and shows you a link and a one-time code
   (valid 15 minutes).
3. You open the link on your phone, sign in to ChatGPT and enter the code.

The sign-in lasts only as long as that container. Sessions that use only Claude don't need it.

**Your own computer.** Install Codex (`npm i -g @openai/codex` or `setup_codex.sh`),
run `codex login` once, and use Claude Code locally in the repo. Nothing else changes.

If Codex is unavailable, Claude-only steps still run; the workflow blocks at review
and resumes when Codex is back.

## Using it

- **Ad hoc review of any file:** "Get a GPT review of `docs/plan.md`." This uses the
  `gpt-review` skill and writes to `reviews/adhoc/...`.
- **Full workflow:** "Start a workflow to write X, with review." This uses the
  `orchestrate` skill: `wf.py init`, fill in the brief together, then the loop.
- **Tune a run:** `wf.py init <id> --max-rounds 3 --checkpoints after_draft,before_finalize`,
  or edit `config` in that workflow's `state.json` before the relevant phase.
- **Tests:** `python3 -m unittest discover -s orchestration/tests -v`.

## Customising a project

Put overrides in `orchestration/config.local.json`; it is deep-merged over `config.json`.
Example:

```json
{
  "codex": { "model": "gpt-6.2-sol", "reasoning_effort": "xhigh" },
  "workflow": { "max_review_rounds": 3, "checkpoints": ["after_draft", "before_finalize"] }
}
```

Do not edit kit files in place: the installer replaces kit files you have not changed
and skips ones you have, so a local edit stops receiving updates. To change an agent
for one project, add your own agent file under a different name.

## Installing and updating

From a checkout of the kit repository:

```bash
python3 install.py /path/to/repo --dry-run   # preview
python3 install.py /path/to/repo             # install or update
```

The installer records what it installed in `orchestration/.kit-manifest.json`, adds
`@orchestration/RULES.md` to the repo's `CLAUDE.md` and credential-safety lines to
`.gitignore`. It never touches `config.local.json` or `workflows/`. It exits 1 and lists
any file it skipped (changed locally, or a same-named file it does not own); `--force`
overwrites those. Then review the diff and commit.

Optional per repo: install the permission rules from
`orchestration/claude-settings.recommended.json` into `.claude/settings.json` (only you
can do this; Claude may not grant itself permissions).
