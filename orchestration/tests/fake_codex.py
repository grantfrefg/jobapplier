#!/usr/bin/env python3
"""Stand-in for the codex CLI used by the offline tests.

Behaviour is selected with FAKE_CODEX_MODE; every exec call is appended to
FAKE_CODEX_LOG (JSON lines) so tests can assert on arguments and environment.
"""
import json
import os
import sys
import time

mode = os.environ.get("FAKE_CODEX_MODE", "ok")
log_path = os.environ.get("FAKE_CODEX_LOG")
args = sys.argv[1:]

GOOD = {
    "summary": "Mostly accurate; one factual error.",
    "verdict": "approve_with_changes",
    "findings": [{
        "id": "F1", "severity": "major", "category": "accuracy", "location": "## Basics",
        "issue": "Claims X.", "suggestion": "Say Y.", "confidence": "high"}],
}


def calls_so_far() -> int:
    if not log_path or not os.path.exists(log_path):
        return 0
    with open(log_path) as f:
        return sum(1 for _ in f)


if args[:1] == ["--version"]:
    print("codex-cli 0.0.0-fake")
    sys.exit(0)

if args[:2] == ["login", "status"]:
    if mode == "auth_missing":
        print("Not logged in", file=sys.stderr)
        sys.exit(1)
    if mode == "apikey":
        print("Logged in using an API key - sk-****")
        sys.exit(0)
    if mode == "unknown_login":
        print("Logged in")
        sys.exit(0)
    print("Logged in using ChatGPT")
    sys.exit(0)

if args[:1] == ["exec"]:
    n = calls_so_far()
    prompt = sys.stdin.read()
    out = args[args.index("-o") + 1]
    if log_path:
        with open(log_path, "a") as f:
            f.write(json.dumps({"args": args, "has_api_key": "OPENAI_API_KEY" in os.environ,
                                "prompt_len": len(prompt)}) + "\n")
    print(json.dumps({"type": "thread.started", "thread_id": "fake"}))

    def fail(msg):
        print(json.dumps({"type": "turn.failed", "error": {"message": msg}}))
        sys.exit(1)

    if mode == "auth_expired":
        fail("401 Unauthorized: token expired, please log in again")
    if mode == "ratelimit_always" or (mode == "ratelimit_once" and n == 0):
        fail("429 Too Many Requests: You've hit your usage limit. Try again in 3 hours.")
    if mode == "timeout":
        time.sleep(5)
    if mode == "crash":
        print("segfault-ish", file=sys.stderr)
        sys.exit(2)
    if mode == "invalid" or (mode == "invalid_once" and n == 0):
        with open(out, "w") as f:
            f.write("Here is my review: looks fine!")
    elif mode == "bad_enum":
        bad = json.loads(json.dumps(GOOD)); bad["findings"][0]["severity"] = "huge"
        with open(out, "w") as f:
            json.dump(bad, f)
    else:
        with open(out, "w") as f:
            json.dump(GOOD, f)
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 50}}))
    sys.exit(0)

print(f"fake codex: unsupported args {args}", file=sys.stderr)
sys.exit(2)
