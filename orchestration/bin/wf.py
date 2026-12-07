#!/usr/bin/env python3
"""Workflow state for resumable draft -> review -> revise -> validate runs.

State lives in workflows/<id>/state.json (committed to the repo). Every change
is atomic and appended to the state's history and to log.md, so any session can
pick up where the last one stopped.

  wf.py init <id> --title "..." [--artifact NAME] [--max-rounds N] [--checkpoints a,b]
  wf.py status <id>            # state plus the next action to take
  wf.py list
  wf.py advance <id> --phase P [--status S] [--note ...] [--artifact-version N]
                     [--blocked-reason R] [--checkpoint NAME]
  wf.py approve <id> [--decision approved|changes_requested] [--note ...]
  wf.py log <id> "message"

Phases:   brief -> draft -> review -> decide -> revise -> (review ...) -> validate -> finalize -> done
Statuses: in_progress | awaiting_approval | changes_requested | blocked | escalated | done

Exit codes: 0 ok | 2 usage | 3 refused (illegal transition or round cap)
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = Path(os.environ.get("WF_ROOT", REPO_ROOT / "workflows"))

PHASES = ["brief", "draft", "review", "decide", "revise", "validate", "finalize", "done"]
STATUSES = ["in_progress", "awaiting_approval", "changes_requested", "blocked", "escalated", "done"]
NEXT = {
    "brief": {"draft"},
    "draft": {"review", "validate"},
    "review": {"decide"},
    "decide": {"revise", "validate"},
    "revise": {"review", "validate"},
    "validate": {"revise", "finalize"},
    "finalize": {"done", "revise"},
    "done": set(),
}
CHECKPOINTS = ["after_brief", "after_draft", "after_each_review", "before_finalize"]

NEXT_ACTION = {
    "brief": "Fill in brief.md (task + acceptance criteria), then advance to draft.",
    "draft": "Run the drafter subagent to write artifact/v{v}.md, then advance to review.",
    "review": "Run round {r} reviews: Codex via the gpt-review skill (and the Claude reviewer if enabled).",
    "decide": "Write reviews/round-{r}.decisions.md: accept/reject each finding with a reason.",
    "revise": "Run the reviser subagent on accepted findings to produce artifact/v{v1}.md.",
    "validate": "Run the validator subagent against brief.md; write reviews/validation.md.",
    "finalize": "Copy the final version to the deliverable path and ask the human for final approval.",
    "done": "Nothing to do.",
}


class Refused(Exception):
    pass


def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def wf_dir(wid: str) -> Path:
    if not wid or "/" in wid or wid.startswith("."):
        raise SystemExit(f"invalid workflow id: {wid!r}")
    return WORKFLOWS / wid


def load(wid: str) -> dict:
    p = wf_dir(wid) / "state.json"
    if not p.exists():
        raise SystemExit(f"no workflow '{wid}' (expected {p})")
    return json.loads(p.read_text())


def save(wid: str, state: dict, log_line: str | None = None) -> None:
    d = wf_dir(wid)
    state["updated_at"] = now()
    tmp = d / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2) + "\n")
    os.replace(tmp, d / "state.json")
    if log_line:
        with open(d / "log.md", "a") as f:
            f.write(f"- {state['updated_at']} — {log_line}\n")


def next_action(s: dict) -> str:
    if s["status"] == "awaiting_approval":
        return (f"WAIT for human approval at checkpoint '{s.get('pending_checkpoint')}'. "
                "Show the human what to review, then record it with `wf.py approve`.")
    if s["status"] == "changes_requested":
        return (f"The human requested changes at checkpoint '{s.get('pending_checkpoint')}'. Make them "
                f"(go to `revise` if allowed, otherwise redo this phase), then ask again with "
                f"`wf.py advance {s['id']} --phase {s['phase']} --status awaiting_approval "
                f"--checkpoint {s.get('pending_checkpoint')}`.")
    if s["status"] == "blocked":
        return (f"BLOCKED ({s.get('blocked_reason')}). Fix the cause (see log.md), then "
                f"`wf.py advance {s['id']} --phase {s['phase']} --status in_progress` and redo this phase.")
    if s["status"] == "escalated":
        return "ESCALATED to the human: round cap reached with blocking findings. Ask how to proceed."
    v = s.get("artifact_version", 0)
    return NEXT_ACTION[s["phase"]].format(v=max(v, 1), v1=v + 1, r=s.get("round", 0))


def cmd_init(a) -> dict:
    d = wf_dir(a.id)
    if (d / "state.json").exists():
        raise Refused(f"workflow '{a.id}' already exists; use `status` to resume it")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _config  # noqa: E402
    cfg = _config.load()
    wcfg = dict(cfg.get("workflow", {}))
    if a.max_rounds is not None:
        wcfg["max_review_rounds"] = a.max_rounds
    if a.checkpoints is not None:
        cps = [c for c in a.checkpoints.split(",") if c]
        bad = [c for c in cps if c not in CHECKPOINTS]
        if bad:
            raise SystemExit(f"unknown checkpoints {bad}; choose from {CHECKPOINTS}")
        wcfg["checkpoints"] = cps
    for sub in ("artifact", "prompts", "reviews", "logs"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    (d / "brief.md").write_text(
        f"# Brief: {a.title}\n\n## Task\n\n(Describe what to produce, for whom, and why.)\n\n"
        "## Acceptance criteria\n\n- [ ] (Concrete, checkable criterion)\n\n"
        "## Constraints\n\n- (Length, format, tone, sources, things to avoid)\n")
    (d / "log.md").write_text(f"# Log: {a.title}\n\n")
    state = {
        "id": a.id, "title": a.title, "artifact_name": a.artifact,
        "phase": "brief", "status": "in_progress", "round": 0, "artifact_version": 0,
        "pending_checkpoint": None, "blocked_reason": None,
        "config": {"workflow": wcfg, "claude": cfg.get("claude", {}),
                   "codex": {k: cfg.get("codex", {}).get(k) for k in ("model", "reasoning_effort")}},
        "approvals": [], "history": [], "created_at": now(),
    }
    save(a.id, state, f"workflow created ({a.title})")
    return state


def cmd_advance(a) -> dict:
    s = load(a.id)
    phase = a.phase or s["phase"]
    status = a.status or ("done" if phase == "done" else "in_progress")
    if phase not in PHASES or status not in STATUSES:
        raise SystemExit("invalid phase or status")
    if s["status"] == "awaiting_approval":
        # Any advance, even within the same phase, would clear the gate without the human.
        raise Refused(f"checkpoint '{s['pending_checkpoint']}' is awaiting human approval; "
                      "record it with `wf.py approve` first")
    if s["status"] == "changes_requested":
        reask = phase == s["phase"] and status == "awaiting_approval"
        if not (reask or (phase == "revise" and status == "in_progress")):
            raise Refused(f"the human requested changes at '{s['pending_checkpoint']}'; move to "
                          "`revise` (if allowed) or make the changes and re-request approval "
                          "with --status awaiting_approval")
    if (status == "done") != (phase == "done"):
        raise Refused("status 'done' goes with phase 'done' only")
    if phase != s["phase"] and phase not in NEXT[s["phase"]]:
        raise Refused(f"cannot go from {s['phase']} to {phase} (allowed: {sorted(NEXT[s['phase']])})")
    maxr = int(s["config"]["workflow"].get("max_review_rounds", 2))
    if phase == "review" and s["phase"] != "review":
        if s["round"] + 1 > maxr:
            raise Refused(f"review round cap reached ({maxr}). Validate the current version, or "
                          "escalate to the human (`--status escalated`) instead of reviewing again.")
        s["round"] += 1
    if status == "awaiting_approval":
        if not a.checkpoint:
            raise SystemExit("--checkpoint is required with --status awaiting_approval")
        s["pending_checkpoint"] = a.checkpoint
    if status == "blocked":
        s["blocked_reason"] = a.blocked_reason or "unspecified"
    elif status != "awaiting_approval":
        s["blocked_reason"] = None
    if status == "in_progress":
        s["pending_checkpoint"] = None
    if a.artifact_version is not None:
        s["artifact_version"] = a.artifact_version
    entry = {"at": now(), "from": [s["phase"], s["status"]], "to": [phase, status],
             "round": s["round"], "note": a.note}
    s["history"].append(entry)
    s["phase"], s["status"] = phase, status
    msg = f"{entry['from'][0]}/{entry['from'][1]} → {phase}/{status}"
    if s.get("blocked_reason") and status == "blocked":
        msg += f" ({s['blocked_reason']})"
    if a.note:
        msg += f": {a.note}"
    save(a.id, s, msg)
    return s


def cmd_approve(a) -> dict:
    s = load(a.id)
    if s["status"] != "awaiting_approval":
        raise Refused("no checkpoint is awaiting approval")
    rec = {"at": now(), "checkpoint": s["pending_checkpoint"], "decision": a.decision, "note": a.note}
    s["approvals"].append(rec)
    if a.decision == "approved":
        s["status"], s["pending_checkpoint"] = "in_progress", None
    else:  # keep the checkpoint name so the follow-up request is tied to it
        s["status"] = "changes_requested"
    s["history"].append({"at": rec["at"], "approval": rec})
    save(a.id, s, f"human {a.decision} at {rec['checkpoint']}" + (f": {a.note}" if a.note else ""))
    return s


def summary(s: dict) -> dict:
    return {k: s.get(k) for k in ("id", "title", "phase", "status", "round", "artifact_version",
                                   "pending_checkpoint", "blocked_reason")} | {
        "max_review_rounds": s["config"]["workflow"].get("max_review_rounds"),
        "checkpoints": s["config"]["workflow"].get("checkpoints"),
        "next_action": next_action(s)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("id"); p.add_argument("--title", required=True)
    p.add_argument("--artifact", default="artifact.md")
    p.add_argument("--max-rounds", type=int); p.add_argument("--checkpoints")
    p = sub.add_parser("status"); p.add_argument("id")
    sub.add_parser("list")
    p = sub.add_parser("advance"); p.add_argument("id"); p.add_argument("--phase", choices=PHASES)
    p.add_argument("--status", choices=STATUSES); p.add_argument("--note")
    p.add_argument("--artifact-version", type=int); p.add_argument("--blocked-reason")
    p.add_argument("--checkpoint", choices=CHECKPOINTS)
    p = sub.add_parser("approve"); p.add_argument("id")
    p.add_argument("--decision", default="approved", choices=["approved", "changes_requested"])
    p.add_argument("--note")
    p = sub.add_parser("log"); p.add_argument("id"); p.add_argument("message")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "init":
            out = summary(cmd_init(a))
        elif a.cmd == "status":
            out = summary(load(a.id))
        elif a.cmd == "list":
            out = []
            for p in sorted(WORKFLOWS.glob("*/state.json")):
                try:
                    out.append(summary(json.loads(p.read_text())))
                except (OSError, ValueError, KeyError) as e:
                    out.append({"id": p.parent.name, "error": f"unreadable state.json: {e}"})
        elif a.cmd == "advance":
            out = summary(cmd_advance(a))
        elif a.cmd == "approve":
            out = summary(cmd_approve(a))
        else:
            s = load(a.id); save(a.id, s, a.message); out = {"logged": a.message}
    except Refused as e:
        print(json.dumps({"status": "refused", "reason": str(e)}, indent=2))
        return 3
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
