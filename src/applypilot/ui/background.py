"""Work the UI runs in the background and the state it tracks: the pipeline subprocess (one at a
time), the local apply session (the approval gate as buttons), and which browser tabs have the
page open (the desktop app quits when the last one closes)."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from fastapi import HTTPException

from applypilot import config

def applypilot_command(*args: str) -> list[str]:
    """Command line that runs the Jobapplier CLI in a child process.

    A packaged desktop app has no `python -m`; its executable dispatches
    CLI arguments itself (see packaging/desktop_entry.py).
    """
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, "-m", "applypilot", *args]


def browser_install_command() -> tuple[list[str], dict]:
    """Playwright's own installer for Chromium (works inside a packaged app too)."""
    from playwright._impl._driver import compute_driver_executable, get_driver_env
    node, cli = compute_driver_executable()
    return [node, cli, "install", "--no-shell", "chromium"], get_driver_env()


class TabWatch:
    """Which browser tabs have the app open, so the desktop app can quit when the last one closes
    (most people close the tab rather than press Quit).

    Each tab says hello every few seconds and sends a goodbye as it closes. A goodbye isn't final at
    once: a reload sends one too, then the new page says hello within a second or two. A tab that just
    goes quiet (the browser crashed) counts as closed after TIMEOUT. That's long on purpose: browsers
    slow, freeze or discard background tabs (Chrome's Memory Saver, Safari on a Mac), and a tab that's
    still open must not lose its app; closing a tab sends a goodbye, so it doesn't wait for this."""

    GRACE = 10       # seconds after the last goodbye before quitting, so a reload doesn't quit
    TIMEOUT = 1800   # seconds without a hello before a quiet tab counts as gone

    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.tabs: dict[str, float] = {}
        self.last_bye: float | None = None
        self.ever_open = False
        self._lock = threading.Lock()

    def hello(self, tab: str) -> None:
        with self._lock:
            self.tabs[tab[:64]] = self.clock()
            self.ever_open = True

    def bye(self, tab: str) -> None:
        with self._lock:
            self.tabs.pop(tab[:64], None)
            self.last_bye = self.clock()

    def woke(self) -> None:
        """The computer was asleep: the tabs couldn't say hello either, so don't count that time."""
        with self._lock:
            now = self.clock()
            self.tabs = {t: now for t in self.tabs}

    def all_closed(self) -> bool:
        """True once tabs were open and none is now (after the grace period)."""
        with self._lock:
            if not self.ever_open:
                return False  # the page never opened: the idle timer handles that
            now = self.clock()
            self.tabs = {t: seen for t, seen in self.tabs.items() if now - seen < self.TIMEOUT}
            if self.tabs:
                return False
            return self.last_bye is None or now - self.last_bye >= self.GRACE


class SubprocessTask:
    """One child process (CLI run or browser install) with a rolling log.

    Output goes through a log file rather than a pipe: a windowed desktop
    app has no console, and the child re-opens the file itself via
    APPLYPILOT_CHILD_LOG (see applypilot/__main__.py).
    """

    def __init__(self) -> None:
        self.lines: deque[str] = deque(maxlen=3000)
        self.proc: subprocess.Popen | None = None
        self.label = ""
        self.writes = False  # this run writes resumes or cover letters (so jobs queued for it are busy)
        self.returncode: int | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        # Running until the log pump has drained the output and set returncode,
        # so callers never see running=False with returncode=None.
        return self.proc is not None and self.returncode is None

    def start(self, label: str, args: list[str], cmd: list[str] | None = None,
              env: dict | None = None, writes: bool = False) -> None:
        with self._lock:
            if self.running:
                raise HTTPException(409, f"'{self.label}' is still running")
            env = dict(env or os.environ)
            log_path = config.LOG_DIR / "ui-task.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text("", encoding="utf-8")
            env.update(NO_COLOR="1", TERM="dumb", COLUMNS="120", PYTHONUNBUFFERED="1",
                       PYTHONIOENCODING="utf-8", APPLYPILOT_CHILD_LOG=str(log_path))
            self.lines.clear()
            self.lines.append(f"$ applypilot {' '.join(args)}" if cmd is None else f"$ {label}")
            self.label, self.returncode, self.proc, self.writes = label, None, None, writes
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            with open(log_path, "a", encoding="utf-8") as out:
                self.proc = subprocess.Popen(
                    cmd or applypilot_command(*args),
                    stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                    env=env, creationflags=flags,
                )
            threading.Thread(target=self._pump, args=(self.proc, log_path), daemon=True).start()

    def _pump(self, proc: subprocess.Popen, log_path: Path) -> None:
        pending = ""
        with open(log_path, encoding="utf-8", errors="replace") as f:
            while True:
                chunk = f.read()
                if chunk:
                    pending += chunk.replace("\r\n", "\n").replace("\r", "\n")
                    *done, pending = pending.split("\n")
                    self.lines.extend(done)
                elif proc.poll() is not None:
                    break
                else:
                    time.sleep(0.2)
        if pending:
            self.lines.append(pending)
        self.returncode = proc.returncode
        self.lines.append(f"[finished with exit code {self.returncode}]")

    def stop(self) -> None:
        if self.running and self.proc.poll() is None:
            self.proc.terminate()

    def snapshot(self) -> dict:
        return {"label": self.label, "running": self.running, "writes": self.running and self.writes,
                "returncode": self.returncode, "log": list(self.lines)[-400:]}


class ApplySession:
    """Runs the local engine for one job in a thread; the gate waits on the UI."""

    def __init__(self) -> None:
        self.state = "idle"   # idle | filling | waiting | done | error
        self.job: dict | None = None
        self.needs: list[str] = []
        self.result: str | None = None
        self.message = ""
        self._decisions: queue.Queue[str] = queue.Queue()
        self._thread: threading.Thread | None = None

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, url: str, min_score: int) -> None:
        if self.busy:
            raise HTTPException(409, "An application is already in progress")
        self.state, self.job, self.needs, self.result, self.message = "filling", None, [], None, ""
        self._decisions = queue.Queue()
        self._thread = threading.Thread(target=self._run, args=(url, min_score), daemon=True)
        self._thread.start()

    def _run(self, url: str, min_score: int) -> None:
        try:
            self._apply(url, min_score)
        except Exception as e:  # never leave the page spinning on "filling"
            self.state, self.message = "error", str(e)[:300]

    def _apply(self, url: str, min_score: int) -> None:
        from applypilot.apply import launcher, local_engine

        from applypilot.database import get_connection, mark_duplicates
        conn = get_connection()
        mark_duplicates(conn)
        dup = conn.execute(
            "SELECT c.site, c.applied_at FROM jobs j JOIN jobs c ON c.url = j.duplicate_of WHERE j.url = ?",
            (url,)).fetchone()
        if dup:
            self.state = "error"
            self.message = (f"This is the same role as a listing on {dup['site']}"
                            + (", which you've already applied to." if dup["applied_at"]
                               else ". Apply to that one instead."))
            return
        job = launcher.acquire_job(target_url=url, min_score=min_score, worker_id=0)
        if not job:
            self.state = "error"
            self.message = "That job isn't ready to apply (no tailored resume, already in progress, or manual ATS)."
            return
        self.job = {k: job.get(k) for k in ("url", "title", "site", "location", "fit_score", "application_url")}
        try:
            result, duration_ms = local_engine.run_job(job, gate=self._gate)
        except Exception as e:  # browser failed to launch, profile missing, ...
            launcher.release_lock(job["url"])
            self.state, self.message = "error", str(e)[:300]
            return
        launcher.record_result(job, result, duration_ms)
        self.state, self.result = "done", result

    def _gate(self, page, needs_attention: list[str], dry_run: bool, snapshot=None) -> str:
        """Same contract as local_engine._approval_gate, answered from the UI.

        `snapshot()` records the answers on the page for the answer bank; it's
        called every few seconds so your edits are kept even after Submit.
        """
        self.needs, self.state = needs_attention, "waiting"
        ticks = 0
        while True:
            try:
                decision = self._decisions.get(timeout=1)
                break
            except queue.Empty:
                if page.is_closed():  # user closed the browser window
                    decision = "manual"
                    break
                ticks += 1
                if snapshot and ticks % 3 == 0:
                    snapshot()
        self.state = "filling" if decision == "rescan" else "closing"
        return decision

    def decide(self, decision: str) -> None:
        if self.state != "waiting":
            raise HTTPException(409, "Nothing is waiting for your approval")
        # Leave "waiting" now, so a status poll right after can't see the old state
        self.state = "filling" if decision == "rescan" else "closing"
        self._decisions.put(decision)

    def snapshot(self) -> dict:
        from applypilot.apply.local_engine import staged_uploads
        files = [{"kind": "cover" if p.name.endswith("_Cover_Letter.pdf") else "resume", "name": p.name,
                  "path": str(p)} for p in staged_uploads()] if self.state == "waiting" else []
        return {"state": self.state, "busy": self.busy, "job": self.job, "needs_attention": self.needs,
                "result": self.result, "message": self.message, "files": files,
                "upload_dir": str(config.UPLOAD_DIR)}
