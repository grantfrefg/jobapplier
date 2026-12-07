"""Offline tests for codex_exec.py and wf.py. Run from the repo root:

    python3 -m unittest discover -s orchestration/tests -v
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODEX_EXEC = ROOT / "orchestration" / "bin" / "codex_exec.py"
WF = ROOT / "orchestration" / "bin" / "wf.py"
FAKE = Path(__file__).resolve().parent / "fake_codex.py"


class CodexExecTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        shim = self.bin / "codex"
        shim.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} \"$@\"\n")
        shim.chmod(shim.stat().st_mode | stat.S_IEXEC)
        self.log = self.tmp / "calls.jsonl"
        cfg = json.loads((ROOT / "orchestration" / "config.json").read_text())
        cfg["codex"]["backoff_seconds"] = [0]
        self.cfg = self.tmp / "config.json"
        self.cfg.write_text(json.dumps(cfg))
        self.artifact = self.tmp / "doc.md"
        self.artifact.write_text("# Doc\n\n## Basics\n\nX is true.\n")
        self.out = self.tmp / "wf"

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_cli(self, mode, *args, extra_env=None):
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", FAKE_CODEX_MODE=mode,
                   FAKE_CODEX_LOG=str(self.log), OPENAI_API_KEY="sk-should-not-leak")
        env.pop("CODEX_BIN", None)
        env.update(extra_env or {})
        p = subprocess.run([sys.executable, str(CODEX_EXEC), "--config", str(self.cfg), *args],
                           capture_output=True, text=True, env=env, timeout=60)
        return p.returncode, json.loads(p.stdout)

    def review(self, mode, *extra):
        return self.run_cli(mode, "review", "--artifact", str(self.artifact),
                            "--out-dir", str(self.out), "--round", "1", *extra)

    def calls(self):
        return [json.loads(l) for l in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_check_ok(self):
        code, out = self.run_cli("ok", "check")
        self.assertEqual(code, 0)
        self.assertEqual(out["mode"], "chatgpt")

    def test_review_success_writes_files_and_scrubs_env(self):
        code, out = self.review("ok", "--effort", "medium", "--model", "gpt-test")
        self.assertEqual(code, 0, out)
        self.assertEqual(out["counts"]["major"], 1)
        data = json.loads((self.out / "reviews" / "round-1.codex.json").read_text())
        self.assertEqual(data["findings"][0]["id"], "F1")
        meta = json.loads((self.out / "reviews" / "round-1.codex.meta.json").read_text())
        self.assertEqual(meta["status"], "ok")
        self.assertTrue((self.out / "prompts" / "review-round-1.md").read_text().count("X is true."))
        call = self.calls()[0]
        self.assertFalse(call["has_api_key"], "OPENAI_API_KEY leaked to codex")
        a = call["args"]
        self.assertIn("read-only", a)
        self.assertIn("--ephemeral", a)
        self.assertIn('model_reasoning_effort="medium"', a)
        self.assertEqual(a[a.index("-m") + 1], "gpt-test")
        self.assertIn("--output-schema", a)
        self.assertFalse(any("danger" in x for x in a))

    def test_not_signed_in(self):
        code, out = self.review("auth_missing")
        self.assertEqual((code, out["kind"]), (11, "auth"))
        self.assertIn("codex login", out["hint"])
        self.assertEqual(self.calls(), [], "must not call exec when signed out")

    def test_api_key_auth_refused(self):
        code, out = self.review("apikey")
        self.assertEqual((code, out["kind"]), (16, "policy"))

    def test_unrecognised_login_status_refused(self):
        code, out = self.review("unknown_login")
        self.assertEqual((code, out["kind"]), (16, "policy"))
        self.assertEqual(self.calls(), [])

    def test_placeholders_in_brief_not_expanded(self):
        brief = self.tmp / "brief.md"
        brief.write_text("Check {{ARTIFACT}} carefully")
        code, out = self.review("ok", "--brief", str(brief))
        self.assertEqual(code, 0, out)
        prompt = (self.out / "prompts" / "review-round-1.md").read_text()
        self.assertIn("Check {{ARTIFACT}} carefully", prompt)
        self.assertEqual(prompt.count("X is true."), 1)

    def test_binary_artifact_is_usage_error(self):
        self.artifact.write_bytes(b"\xff\xfe\x00bad")
        code, out = self.review("ok")
        self.assertEqual((code, out["kind"]), (2, "usage"))

    def test_expired_token_mid_run_not_retried(self):
        code, out = self.review("auth_expired")
        self.assertEqual((code, out["kind"]), (11, "auth"))
        self.assertEqual(len(self.calls()), 1)

    def test_rate_limit_retried_then_succeeds(self):
        code, out = self.review("ratelimit_once")
        self.assertEqual(code, 0, out)
        self.assertEqual(len(self.calls()), 2)

    def test_rate_limit_persistent_gives_up(self):
        code, out = self.review("ratelimit_always")
        self.assertEqual((code, out["kind"]), (12, "rate_limit"))
        self.assertEqual(len(self.calls()), 3)  # 1 + 2 retries
        meta = json.loads((self.out / "reviews" / "round-1.codex.meta.json").read_text())
        self.assertEqual(meta["status"], "rate_limit")

    def test_timeout(self):
        code, out = self.review("timeout", "--timeout", "1")
        self.assertEqual((code, out["kind"]), (13, "timeout"))
        self.assertEqual(len(self.calls()), 2)  # 1 + 1 retry

    def test_invalid_output_retried(self):
        code, out = self.review("invalid_once")
        self.assertEqual(code, 0, out)
        code, out = self.review("bad_enum")
        self.assertEqual((code, out["kind"]), (14, "invalid_output"))

    def test_exec_error(self):
        code, out = self.review("crash")
        self.assertEqual((code, out["kind"]), (15, "exec_error"))

    def test_not_installed(self):
        code, out = self.run_cli("ok", "check", extra_env={"CODEX_BIN": "definitely-not-codex"})
        self.assertEqual((code, out["kind"]), (10, "not_installed"))

    def test_dangerous_sandbox_rejected_by_cli(self):
        prompt = self.tmp / "p.md"; prompt.write_text("hi")
        p = subprocess.run([sys.executable, str(CODEX_EXEC), "run", "--prompt-file", str(prompt),
                            "--output", str(self.tmp / "o"), "--sandbox", "danger-full-access"],
                           capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.env = dict(os.environ, WF_ROOT=str(self.tmp))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def wf(self, *args):
        p = subprocess.run([sys.executable, str(WF), *args], capture_output=True, text=True, env=self.env)
        return p.returncode, json.loads(p.stdout) if p.stdout.strip() else None

    def test_full_cycle_with_cap_and_checkpoint(self):
        self.assertEqual(self.wf("init", "t1", "--title", "T", "--max-rounds", "2")[0], 0)
        self.assertEqual(self.wf("init", "t1", "--title", "T")[0], 3)  # no clobber
        code, s = self.wf("advance", "t1", "--phase", "review")
        self.assertEqual(code, 3)  # brief -> review is illegal
        for step in [("draft", "1"), ("review", None), ("decide", None), ("revise", "2"),
                     ("review", None), ("decide", None), ("revise", "3")]:
            args = ["advance", "t1", "--phase", step[0]]
            if step[1]:
                args += ["--artifact-version", step[1]]
            code, s = self.wf(*args)
            self.assertEqual(code, 0, s)
        self.assertEqual(s["round"], 2)
        code, s = self.wf("advance", "t1", "--phase", "review")
        self.assertEqual(code, 3)
        self.assertIn("cap", s["reason"])
        self.wf("advance", "t1", "--phase", "validate")
        code, s = self.wf("advance", "t1", "--phase", "finalize", "--status", "awaiting_approval",
                          "--checkpoint", "before_finalize")
        self.assertIn("WAIT", s["next_action"])
        self.assertEqual(self.wf("advance", "t1", "--phase", "done")[0], 3)
        self.wf("approve", "t1", "--note", "ship it")
        code, s = self.wf("advance", "t1", "--phase", "done")
        self.assertEqual((code, s["status"]), (0, "done"))
        log = (self.tmp / "t1" / "log.md").read_text()
        self.assertIn("human approved at before_finalize", log)

    def test_approval_gate_cannot_be_bypassed(self):
        self.wf("init", "g", "--title", "T")
        self.wf("advance", "g", "--phase", "brief", "--status", "awaiting_approval",
                "--checkpoint", "after_brief")
        for args in (["--phase", "brief", "--status", "in_progress"], ["--phase", "draft"], []):
            code, s = self.wf("advance", "g", *args)
            self.assertEqual(code, 3, args)
        code, s = self.wf("status", "g")
        self.assertEqual((s["status"], s["pending_checkpoint"]), ("awaiting_approval", "after_brief"))

    def test_changes_requested_blocks_until_addressed(self):
        self.wf("init", "c", "--title", "T")
        self.wf("advance", "c", "--phase", "draft", "--artifact-version", "1")
        self.wf("advance", "c", "--phase", "validate")
        self.wf("advance", "c", "--phase", "finalize", "--status", "awaiting_approval",
                "--checkpoint", "before_finalize")
        code, s = self.wf("approve", "c", "--decision", "changes_requested", "--note", "fix intro")
        self.assertEqual(s["status"], "changes_requested")
        self.assertEqual(self.wf("advance", "c", "--phase", "done")[0], 3)
        self.assertEqual(self.wf("advance", "c", "--phase", "finalize", "--status", "in_progress")[0], 3)
        code, s = self.wf("advance", "c", "--phase", "revise", "--artifact-version", "2")
        self.assertEqual((code, s["status"], s["pending_checkpoint"]), (0, "in_progress", None))

    def test_done_status_only_with_done_phase(self):
        self.wf("init", "d", "--title", "T")
        self.assertEqual(self.wf("advance", "d", "--phase", "draft", "--status", "done")[0], 3)

    def test_blocked_and_resume(self):
        self.wf("init", "t2", "--title", "T")
        self.wf("advance", "t2", "--phase", "draft", "--artifact-version", "1")
        self.wf("advance", "t2", "--phase", "review")
        code, s = self.wf("advance", "t2", "--status", "blocked", "--blocked-reason", "codex_auth")
        self.assertIn("BLOCKED", s["next_action"])
        code, s = self.wf("status", "t2")
        self.assertEqual((s["phase"], s["status"], s["round"]), ("review", "blocked", 1))
        code, s = self.wf("advance", "t2", "--status", "in_progress")
        self.assertEqual((s["round"], s["blocked_reason"]), (1, None))  # same round, not re-counted


if __name__ == "__main__":
    unittest.main()
