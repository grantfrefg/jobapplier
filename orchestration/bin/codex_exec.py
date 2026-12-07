#!/usr/bin/env python3
"""The single entry point Claude uses to call OpenAI Codex.

Subcommands
  check    Is the codex CLI installed and signed in with a ChatGPT subscription?
  review   Independent review of one artifact; writes structured findings.
  run      Generic non-interactive Codex task (prompt file in, last message out).

Design rules
  * Subscription auth only: the child process never sees OPENAI_API_KEY or
    CODEX_API_KEY, API-key sign-in is refused unless config allows it, and this
    script never reads ~/.codex/auth.json or any other credential file.
  * Sandboxed: read-only by default; danger-full-access and the bypass flags
    are refused outright.
  * Every failure maps to one exit code so callers can react without parsing.

Exit codes
  0 ok | 2 usage/config | 10 codex not installed | 11 auth | 12 rate/usage limit
  13 timeout | 14 invalid output | 15 execution error | 16 refused by policy

Standard library only (Python 3.9+).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ORCH = REPO_ROOT / "orchestration"
DEFAULT_CONFIG = ORCH / "config.json"
REVIEW_SCHEMA = ORCH / "schemas" / "review.schema.json"
REVIEW_PROMPT = ORCH / "prompts" / "review.md"

EXIT = {
    "ok": 0, "usage": 2, "not_installed": 10, "auth": 11, "rate_limit": 12,
    "timeout": 13, "invalid_output": 14, "exec_error": 15, "policy": 16,
}
HINTS = {
    "not_installed": "Install the CLI: npm install -g @openai/codex (or run orchestration/bin/setup_codex.sh).",
    "auth": "Sign in with your ChatGPT subscription: `codex login` (on a headless or cloud machine: `codex login --device-auth`), then resume.",
    "rate_limit": "ChatGPT plan usage or rate limit reached. Pause the workflow and resume later; do not loop.",
    "timeout": "Codex did not finish in time. Resume to retry, or raise codex.timeout_seconds / lower reasoning effort.",
    "invalid_output": "Codex output did not match the schema. Resume to retry; inspect the events log if it repeats.",
    "exec_error": "Codex exited with an error. See the events log and stderr excerpt.",
    "policy": "The request was refused by this wrapper's safety policy.",
}
SECRET_ENV = ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID")
ALLOWED_SANDBOXES = ("read-only", "workspace-write")
EFFORTS = ("minimal", "none", "low", "medium", "high", "xhigh", "max", "ultra")

AUTH_RE = re.compile(
    r"\b401\b|unauthori[sz]ed|not logged in|please (log|sign) ?in|login required|"
    r"token (has )?expired|refresh token|invalid[_ ]grant|authentication (failed|required)",
    re.I)
RATE_RE = re.compile(
    r"\b429\b|rate[ _-]?limit|usage limit|too many requests|quota (reached|exceeded)|"
    r"exceeded .{0,30}quota|limit (reached|exceeded)|try again (in|at|later)", re.I)


class CodexFailure(Exception):
    def __init__(self, kind: str, message: str, detail: str = ""):
        super().__init__(message)
        self.kind, self.message, self.detail = kind, message, detail


# ----------------------------------------------------------------- helpers
def now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_config(path: Path) -> dict:
    """Kit defaults + config.local.json overrides (only for the default config path)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import _config  # noqa: E402
    try:
        local = _config.LOCAL if path.resolve() == DEFAULT_CONFIG.resolve() else None
        cfg = _config.load(path, local)
    except (OSError, json.JSONDecodeError) as e:
        raise CodexFailure("usage", f"cannot read config {path}: {e}")
    return cfg.get("codex", {})


def child_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in SECRET_ENV}
    env.setdefault("NO_COLOR", "1")
    return env


def codex_bin(cfg: dict) -> str:
    name = os.environ.get("CODEX_BIN") or cfg.get("binary") or "codex"
    found = shutil.which(name)
    if not found:
        raise CodexFailure("not_installed", f"`{name}` not found on PATH")
    return found


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def read_text(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError) as e:
        raise CodexFailure("usage", f"cannot read {path} as UTF-8 text: {e}")


def tail(text: str, n: int = 1500) -> str:
    return text[-n:] if text else ""


# ------------------------------------------------------------------- auth
def check_auth(binary: str, cfg: dict) -> dict:
    """Uses `codex login status`, which reports the mode without printing secrets."""
    try:
        p = subprocess.run([binary, "login", "status"], capture_output=True, text=True,
                           timeout=60, env=child_env())
    except subprocess.TimeoutExpired:
        raise CodexFailure("timeout", "`codex login status` timed out")
    except OSError as e:
        raise CodexFailure("not_installed", f"cannot run codex: {e}")
    out = (p.stdout + "\n" + p.stderr).strip()
    if p.returncode != 0 or re.search(r"not logged in", out, re.I):
        raise CodexFailure("auth", "Codex is not signed in", tail(out, 300))
    if re.search(r"api[ _-]?key", out, re.I):
        mode = "api_key"
    elif re.search(r"chatgpt", out, re.I):
        mode = "chatgpt"
    else:
        mode = "unknown"
    if mode != "chatgpt" and not cfg.get("allow_api_key_auth", False):
        # Fail closed: anything not clearly a ChatGPT sign-in could be separately billed.
        raise CodexFailure("policy",
                           ("Codex is signed in with an API key (separately billed). "
                            if mode == "api_key" else
                            "Cannot confirm Codex is signed in with ChatGPT (unrecognised `codex login status` output). ")
                           + "Run `codex logout` then `codex login` with ChatGPT, or set "
                           "codex.allow_api_key_auth=true if you really want API billing.",
                           tail(out, 300))
    return {"signed_in": True, "mode": mode, "status_text": out.splitlines()[0] if out else ""}


def codex_version(binary: str) -> str:
    try:
        return subprocess.run([binary, "--version"], capture_output=True, text=True,
                              timeout=30).stdout.strip()
    except Exception:  # noqa: BLE001 - informational only
        return "unknown"


# -------------------------------------------------------------- execution
def classify(returncode: int, stderr: str, events: list[dict]) -> tuple[str, str]:
    msgs = []
    for ev in events:
        t = str(ev.get("type", ""))
        if "error" in t or "failed" in t:
            err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            msgs.append(str(err.get("message") or ev.get("message") or ev))
    # Prefer the structured error events; stderr is only a fallback, so unrelated
    # chatter (e.g. a log line mentioning a quota) is not mistaken for a failure cause.
    blob = "\n".join(msgs) if msgs else stderr
    if AUTH_RE.search(blob):
        return "auth", tail(blob, 600)
    if RATE_RE.search(blob):
        return "rate_limit", tail(blob, 600)
    return "exec_error", tail(blob, 600) or f"codex exited with {returncode}"


def parse_events(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return events


def usage_from(events: list[dict]) -> dict | None:
    for ev in reversed(events):
        if isinstance(ev.get("usage"), dict):
            return ev["usage"]
    return None


def build_cmd(binary: str, cfg: dict, *, model, effort, sandbox, cd: Path,
              last_msg: Path, schema: Path | None) -> list[str]:
    if sandbox not in ALLOWED_SANDBOXES:
        raise CodexFailure("policy", f"sandbox '{sandbox}' is not allowed (use read-only or workspace-write)")
    cmd = [binary, "exec", "--ephemeral", "--json", "--skip-git-repo-check",
           "--sandbox", sandbox, "-C", str(cd), "-o", str(last_msg),
           "-c", "shell_environment_policy.inherit=core"]
    if model:
        cmd += ["-m", model]
    if effort:
        if effort not in EFFORTS:
            raise CodexFailure("usage", f"unknown reasoning effort '{effort}'")
        cmd += ["-c", f'model_reasoning_effort="{effort}"']
    for feat in cfg.get("disable_features", []) or []:
        cmd += ["--disable", feat]
    if schema:
        cmd += ["--output-schema", str(schema)]
    cmd.append("-")  # prompt from stdin
    return cmd


def run_once(cmd: list[str], prompt: str, timeout: int, last_msg: Path) -> dict:
    start = time.monotonic()
    try:
        p = subprocess.run(cmd, input=prompt, capture_output=True, text=True,
                           timeout=timeout, env=child_env())
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        raise CodexFailure("timeout", f"codex exceeded {timeout}s", tail(out, 600))
    events = parse_events(p.stdout)
    result = {"returncode": p.returncode, "events": events, "stdout": p.stdout,
              "stderr": p.stderr, "seconds": round(time.monotonic() - start, 1)}
    if p.returncode != 0:
        kind, detail = classify(p.returncode, p.stderr, events)
        f = CodexFailure(kind, f"codex exited with {p.returncode}", detail)
        f.result = result  # type: ignore[attr-defined]
        raise f
    if not last_msg.exists() or not last_msg.read_text().strip():
        kind, detail = classify(p.returncode, p.stderr, events)
        if kind == "exec_error":
            kind, detail = "invalid_output", "codex produced no final message"
        raise CodexFailure(kind, "no final message", detail)
    result["last_message"] = last_msg.read_text()
    return result


def validate_review(text: str, schema: dict) -> dict:
    """Minimal structural validation against review.schema.json (no third-party libs)."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise CodexFailure("invalid_output", f"final message is not JSON: {e}", text[:300])

    def check(obj, sch, where):
        if sch.get("type") == "object":
            if not isinstance(obj, dict):
                raise CodexFailure("invalid_output", f"{where}: expected object")
            for k in sch.get("required", []):
                if k not in obj:
                    raise CodexFailure("invalid_output", f"{where}: missing '{k}'")
            if sch.get("additionalProperties") is False:
                extra = sorted(set(obj) - set(sch.get("properties", {})))
                if extra:
                    raise CodexFailure("invalid_output", f"{where}: unexpected {extra}")
            for k, sub in sch.get("properties", {}).items():
                if k in obj:
                    check(obj[k], sub, f"{where}.{k}")
        elif sch.get("type") == "array":
            if not isinstance(obj, list):
                raise CodexFailure("invalid_output", f"{where}: expected array")
            for i, item in enumerate(obj):
                check(item, sch.get("items", {}), f"{where}[{i}]")
        elif sch.get("type") in ("number", "integer", "boolean"):
            ok = {"number": (int, float), "integer": (int,), "boolean": (bool,)}[sch["type"]]
            if not isinstance(obj, ok) or (sch["type"] != "boolean" and isinstance(obj, bool)):
                raise CodexFailure("invalid_output", f"{where}: expected {sch['type']}")
        elif sch.get("type") == "string":
            if not isinstance(obj, str):
                raise CodexFailure("invalid_output", f"{where}: expected string")
            if "enum" in sch and obj not in sch["enum"]:
                raise CodexFailure("invalid_output", f"{where}: '{obj}' not in {sch['enum']}")
    check(data, schema, "$")
    return data


def execute(cfg: dict, prompt: str, *, model, effort, sandbox, timeout, schema_path,
            cd: Path | None, events_log: Path | None, validator=None) -> dict:
    binary = codex_bin(cfg)
    auth = check_auth(binary, cfg)
    retries = {"rate_limit": 2, "timeout": 1, "invalid_output": 1, "exec_error": 1}
    retries.update(cfg.get("retries", {}) or {})
    backoff = cfg.get("backoff_seconds") or [30, 120]
    used = {k: 0 for k in retries}
    attempts = []
    with tempfile.TemporaryDirectory(prefix="codex-run-") as tmp:
        workdir = cd or Path(tmp) / "work"
        workdir.mkdir(parents=True, exist_ok=True)
        while True:
            last_msg = Path(tmp) / f"last-{len(attempts)}.txt"
            cmd = build_cmd(binary, cfg, model=model, effort=effort, sandbox=sandbox,
                            cd=workdir, last_msg=last_msg, schema=schema_path)
            try:
                res = run_once(cmd, prompt, timeout, last_msg)
                parsed = validator(res["last_message"]) if validator else None
                attempts.append({"at": now(), "status": "ok", "seconds": res["seconds"]})
                if events_log:
                    write_atomic(events_log, res["stdout"])
                return {"auth": auth, "attempts": attempts, "result": res, "parsed": parsed,
                        "usage": usage_from(res["events"])}
            except CodexFailure as f:
                attempts.append({"at": now(), "status": f.kind, "message": f.message})
                r = getattr(f, "result", None)
                if events_log and r:
                    write_atomic(events_log, r["stdout"] + "\n# stderr\n" + tail(r["stderr"], 4000))
                if f.kind not in used or used[f.kind] >= int(retries.get(f.kind, 0)):
                    f.attempts = attempts  # type: ignore[attr-defined]
                    raise
                if f.kind == "rate_limit":
                    wait = backoff[min(used[f.kind], len(backoff) - 1)]
                    print(f"[codex_exec] rate limited; waiting {wait}s before retry", file=sys.stderr)
                    time.sleep(wait)
                used[f.kind] += 1


# ----------------------------------------------------------- subcommands
def render(template: str, values: dict) -> str:
    # One pass, so a value that itself contains "{{NAME}}" is never expanded again.
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), template)


def prior_section(path: Path | None) -> str:
    if not path:
        return ""
    return ("## Previous review round (context only)\n\n"
            "Below are the findings from the previous round and how the author responded "
            "to each. Verify independently whether accepted findings were actually fixed. "
            "You may re-raise a rejected finding only if you have a strong, specific reason, "
            "and say why the author's rationale is wrong.\n\n" + read_text(path))


def cmd_check(args, cfg) -> dict:
    binary = codex_bin(cfg)
    auth = check_auth(binary, cfg)
    return {"status": "ok", "codex": binary, "version": codex_version(binary), **auth,
            "default_model": cfg.get("model"), "default_effort": cfg.get("reasoning_effort")}


def cmd_review(args, cfg) -> dict:
    artifact = Path(args.artifact)
    if not artifact.is_file():
        raise CodexFailure("usage", f"artifact not found: {artifact}")
    out_dir = Path(args.out_dir)
    rnd = args.round
    brief = read_text(Path(args.brief)) if args.brief else "(No brief supplied. Judge the artifact on accuracy, clarity and internal consistency.)"
    prompt = render(REVIEW_PROMPT.read_text(), {
        "ROUND": str(rnd), "BRIEF": brief.strip(), "ARTIFACT_NAME": artifact.name,
        "ARTIFACT": read_text(artifact), "PRIOR": prior_section(Path(args.prior) if args.prior else None),
    })
    prompt_path = out_dir / "prompts" / f"review-round-{rnd}.md"
    review_path = out_dir / "reviews" / f"round-{rnd}.codex.json"
    meta_path = out_dir / "reviews" / f"round-{rnd}.codex.meta.json"
    events_log = out_dir / "logs" / f"round-{rnd}.codex.events.jsonl"
    write_atomic(prompt_path, prompt)
    schema = json.loads(REVIEW_SCHEMA.read_text())
    model = args.model or cfg.get("model")
    effort = args.effort or cfg.get("reasoning_effort")
    timeout = args.timeout or int(cfg.get("timeout_seconds", 900))
    meta = {"started_at": now(), "artifact": str(artifact), "round": rnd, "model": model or "(codex default)",
            "reasoning_effort": effort, "sandbox": "read-only", "timeout_seconds": timeout,
            "prompt_file": str(prompt_path)}
    try:
        res = execute(cfg, prompt, model=model, effort=effort, sandbox="read-only",
                      timeout=timeout, schema_path=REVIEW_SCHEMA, cd=None,
                      events_log=events_log, validator=lambda t: validate_review(t, schema))
    except CodexFailure as f:
        meta.update({"finished_at": now(), "status": f.kind, "error": f.message,
                     "detail": f.detail, "attempts": getattr(f, "attempts", [])})
        write_atomic(meta_path, json.dumps(meta, indent=2) + "\n")
        raise
    write_atomic(review_path, json.dumps(res["parsed"], indent=2) + "\n")
    meta.update({"finished_at": now(), "status": "ok", "attempts": res["attempts"],
                 "usage": res["usage"], "auth_mode": res["auth"]["mode"],
                 "codex_version": codex_version(codex_bin(cfg))})
    write_atomic(meta_path, json.dumps(meta, indent=2) + "\n")
    findings = res["parsed"]["findings"]
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in ("critical", "major", "minor", "nit")}
    return {"status": "ok", "review_file": str(review_path), "meta_file": str(meta_path),
            "verdict": res["parsed"]["verdict"], "counts": counts}


def cmd_run(args, cfg) -> dict:
    prompt = read_text(Path(args.prompt_file))
    sandbox = args.sandbox or cfg.get("sandbox", "read-only")
    schema = Path(args.schema) if args.schema else None
    validator = None
    if schema:
        sch = json.loads(schema.read_text())
        validator = lambda t: validate_review(t, sch)  # noqa: E731 - generic structural check
    res = execute(cfg, prompt, model=args.model or cfg.get("model"),
                  effort=args.effort or cfg.get("reasoning_effort"), sandbox=sandbox,
                  timeout=args.timeout or int(cfg.get("timeout_seconds", 900)),
                  schema_path=schema, cd=Path(args.cd).resolve() if args.cd else None,
                  events_log=Path(args.events_log) if args.events_log else None,
                  validator=validator)
    write_atomic(Path(args.output), res["result"]["last_message"])
    return {"status": "ok", "output": args.output, "attempts": res["attempts"], "usage": res["usage"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")

    def common(p):
        p.add_argument("--model")
        p.add_argument("--effort", choices=EFFORTS)
        p.add_argument("--timeout", type=int)

    r = sub.add_parser("review")
    r.add_argument("--artifact", required=True)
    r.add_argument("--out-dir", required=True, help="workflow directory (or any output folder)")
    r.add_argument("--round", type=int, default=1)
    r.add_argument("--brief")
    r.add_argument("--prior", help="previous round's decisions file")
    common(r)

    x = sub.add_parser("run")
    x.add_argument("--prompt-file", required=True)
    x.add_argument("--output", required=True)
    x.add_argument("--schema")
    x.add_argument("--sandbox", choices=ALLOWED_SANDBOXES)
    x.add_argument("--cd", help="working root for workspace-write tasks")
    x.add_argument("--events-log")
    common(x)

    args = ap.parse_args(argv)
    try:
        cfg = load_config(Path(args.config))
        out = {"check": cmd_check, "review": cmd_review, "run": cmd_run}[args.cmd](args, cfg)
        print(json.dumps(out, indent=2))
        return 0
    except CodexFailure as f:
        print(json.dumps({"status": "error", "kind": f.kind, "message": f.message,
                          "detail": f.detail, "hint": HINTS.get(f.kind, ""),
                          "exit_code": EXIT[f.kind]}, indent=2))
        return EXIT[f.kind]


if __name__ == "__main__":
    sys.exit(main())
