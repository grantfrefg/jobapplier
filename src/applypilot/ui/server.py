"""Local web UI: setup, pipeline runs, and human-approved applying.

Run with ``applypilot ui`` and open http://localhost:8000. Everything the
terminal flow does is available here:

  * Setup     - .env keys and engine, resume, profile.json, searches.yaml
  * Find jobs - runs ``applypilot run <stages>`` as a subprocess, streams its log
  * Apply     - lists tailored jobs; with EXECUTION_ENGINE=local_playwright the
                local engine fills the form and the approval gate becomes
                buttons on this page instead of a terminal prompt.

The server is meant to listen on localhost only: it can read and write your
API keys and drive a browser.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from applypilot import budget, config

STATIC_DIR = Path(__file__).parent / "static"
PROFILE_TEMPLATE_PATH = Path(__file__).parent / "profile_template.json"
# The page's script and styles (index.html links them); nothing else in static/ is served
_JS = "text/javascript; charset=utf-8"
STATIC_FILES = {"app.js": _JS, "setup.js": _JS, "jobs.js": _JS, "boot.js": _JS, "app.css": "text/css; charset=utf-8"}

# Names this server answers to. Anything else is refused, so a web page can't
# reach it through a DNS name pointed at 127.0.0.1 ("DNS rebinding").
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

ENV_KEYS = ("EXECUTION_ENGINE", "LLM_PROVIDER", "GEMINI_API_KEY", "LLM_MODEL", "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY", "CODEX_MODEL", "CAPSOLVER_API_KEY", "GEMINI_DAILY_LIMIT", "GEMINI_APPLY_RESERVE",
            "GEMINI_RPM",
            "TAILOR_STYLE", "RECRUITER_SCREEN", "RESUME_LAYOUT", "RESUME_ACCENT", "RESUME_TAGLINE", "RESUME_TECH_LINE",
            "SHOW_WORK_RIGHTS", "RESUME_PAGES", "REED_API_KEY")
NUMBER_KEYS = {"GEMINI_DAILY_LIMIT", "GEMINI_APPLY_RESERVE", "GEMINI_RPM"}
SECRET_KEYS = {"GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CAPSOLVER_API_KEY", "REED_API_KEY"}
VALID_STAGES = ("discover", "enrich", "score", "tailor", "cover", "pdf", "screen")
GATE_DECISIONS = ("applied", "manual", "rescan", "declined")


# ---------------------------------------------------------------------------
# Background work: subprocess tasks and the local apply session
# ---------------------------------------------------------------------------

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


def _student_visa() -> bool:
    """The profile says Student visa: the search suggests the student job type."""
    from applypilot import student
    try:
        return student.is_student(config.load_profile())
    except Exception:  # no profile yet
        return False


def _browser_control_ready() -> bool:
    from applypilot.agent_setup import mcp_command
    return mcp_command() is not None


class TabWatch:
    """Which browser tabs have the app open, so the desktop app can quit when the last one closes
    (most people close the tab rather than press Quit).

    Each tab says hello every few seconds and sends a goodbye as it closes. A goodbye isn't final at
    once: a reload sends one too, then the new page says hello within a second or two. A tab that just
    goes quiet (the browser crashed, the laptop lid closed) counts as closed after TIMEOUT; browsers
    slow a hidden tab's timers to about once a minute, so that's generous."""

    GRACE = 10       # seconds after the last goodbye before quitting, so a reload doesn't quit
    TIMEOUT = 180    # seconds without a hello before a tab counts as gone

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
        self.returncode: int | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        # Running until the log pump has drained the output and set returncode,
        # so callers never see running=False with returncode=None.
        return self.proc is not None and self.returncode is None

    def start(self, label: str, args: list[str], cmd: list[str] | None = None,
              env: dict | None = None) -> None:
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
            self.label, self.returncode, self.proc = label, None, None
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
        return {"label": self.label, "running": self.running,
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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fill_ats(job: dict) -> None:
    """ATS check (no AI, a few milliseconds) for a resume tailored before the check existed.

    Not saved: writing from the job list could wait on a busy database
    (tailoring runs in another process). New resumes get theirs at tailoring.
    """
    from applypilot.scoring import ats
    try:
        path = Path(job["tailored_resume_path"])
        text = path.read_text(encoding="utf-8")
        original = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
        pdf = path.with_suffix(".pdf")
        report = ats.check(text, job, original, pdf_path=pdf if pdf.exists() else None)
    except Exception:
        return
    job["ats_score"], job["ats_report"] = report["score"], json.dumps(report)


def _resume_text(job: dict) -> str:
    """The text of the resume this job uses (your own file, else the generated one); "" if unreadable."""
    from applypilot.own_docs import extract_text
    try:
        own = job.get("own_resume_path")
        if own and Path(own).exists():
            return extract_text(Path(own))
        base = job.get("tailored_resume_path")
        for suffix in (".md", ".txt") if base else ():
            if Path(base).with_suffix(suffix).exists():
                return Path(base).with_suffix(suffix).read_text(encoding="utf-8")
    except Exception:
        pass
    return ""


def _screen_summary(raw: str | None, job: dict, current_text: str | None = None) -> dict | None:
    """The stored recruiter screen for the job list, with "stale" when the resume changed since."""
    try:
        report = json.loads(raw or "null")
    except ValueError:
        return None
    if not isinstance(report, dict) or not report.get("tailored"):
        return None
    if current_text is None:
        current_text = _resume_text(job)
    from applypilot.scoring.screen import dropped, fingerprint, lost_in_tailoring
    stale = bool(current_text) and fingerprint(current_text) != report.get("resume_hash")
    return {k: report.get(k) for k in ("base", "tailored", "when", "own")} | {
        "stale": stale, "dropped": dropped(report), "lost": lost_in_tailoring(report)}


def _letter_openings() -> dict[str, str]:
    """First sentence of every generated cover letter, by file (for "opens like another letter")."""
    from applypilot.scoring import voice
    out = {}
    for f in sorted(config.COVER_LETTER_DIR.glob("*_CL.txt")) if config.COVER_LETTER_DIR.exists() else []:
        try:
            out[str(f.resolve())] = voice.opening(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return out


def _human_check(job: dict, original: str, openings: dict[str, str]) -> dict | None:
    """The "reads human" report for a job's generated documents (no AI; a few milliseconds)."""
    from applypilot.scoring import voice
    try:
        resume = Path(job["tailored_resume_path"]).read_text(encoding="utf-8")
    except (OSError, TypeError, ValueError):  # missing, or not UTF-8 (e.g. edited in another program)
        return None
    letter, mine = "", ""
    if job.get("cover_letter_path"):
        try:
            mine = str(Path(job["cover_letter_path"]).resolve())
            letter = Path(job["cover_letter_path"]).read_text(encoding="utf-8")
        except (OSError, ValueError):
            pass
    others = [o for path, o in openings.items() if path != mine and o]
    return voice.check(resume, letter, job.get("full_description") or "", original, others)


def _industry_chosen() -> str:
    """The profile's industry ("" if none is chosen): it sets the skill boxes, so Setup asks for it."""
    try:
        from applypilot import industries
        return industries.of(json.loads(config.PROFILE_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return ""


def _skills_listed() -> bool:
    """True when the skills list has any skill in it, or you've ticked "My skills list is accurate"
    (Setup's skills step used to tick itself with every box empty)."""
    try:
        profile = json.loads(config.PROFILE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    boxes = profile.get("skills_boundary") or {}
    return bool(profile.get("skills_confirmed")) or any(
        v for v in boxes.values() if isinstance(v, list) and any(str(x).strip() for x in v))


CONTACT_FIELDS = {"full_name": "name", "email": "email", "phone": "phone"}


def _contact_missing(profile: dict | None = None) -> list[str]:
    """Which of name, email and phone the saved profile still lacks (all three, with no profile)."""
    if profile is None:
        try:
            profile = json.loads(config.PROFILE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return list(CONTACT_FIELDS.values())
    personal = profile.get("personal") or {}
    return [label for key, label in CONTACT_FIELDS.items() if not str(personal.get(key, "")).strip()]


def _docx_template() -> Path:
    from applypilot.scoring import docx_fill
    return docx_fill.template_path()


def _example_skills_left() -> list[str]:
    """Example skills from the profile template that the user never replaced (and doesn't
    mention in their resume). Tailoring ignores them; Setup asks the user to fix the list."""
    if not config.PROFILE_PATH.exists():
        return []
    try:
        from applypilot.scoring.facts import Source, template_skills_left
        profile = json.loads(config.PROFILE_PATH.read_text(encoding="utf-8"))
        resume = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
    except Exception:
        return []
    source = Source(resume)
    return sorted({s for s in template_skills_left(profile) if not source.mentions(s)})


def _budget_status() -> dict | None:
    """Today's Gemini usage, when Gemini is the provider being used."""
    if config.get_llm_provider() != config.PROVIDER_GEMINI:
        return None
    try:
        return budget.status(config.get_local_engine_model())
    except Exception:  # the database isn't ready yet
        return None

def _discover_failed() -> dict:
    """The job-board searches that failed or were blocked last time (Run a step again → Discover)."""
    from applypilot.discovery import retry
    return retry.summary()


def _min_score(body: dict, default: int) -> int:
    """The request's "min_score" as a whole number from 0 to 10, or a 400 that says so."""
    value = body.get("min_score", default)
    try:  # 7.5 from the page's number box counts as 7, as before
        score = int(value) if isinstance(value, (int, float)) else int(str(value).strip())
    except (TypeError, ValueError, OverflowError):
        score = -1
    if not 0 <= score <= 10 or isinstance(value, bool):
        raise HTTPException(400, "Minimum score must be a whole number from 0 to 10")
    return score


def _host_name(netloc: str) -> str:
    """'localhost:8000' -> 'localhost', '[::1]:8000' -> '[::1]' (lower case)."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc.split("]", 1)[0] + "]"
    return netloc.rsplit(":", 1)[0] if netloc.count(":") == 1 else netloc


def _env_hosts() -> set[str]:
    """Extra host names from APPLYPILOT_ALLOWED_HOSTS (comma-separated), e.g. a Codespaces address."""
    raw = os.environ.get("APPLYPILOT_ALLOWED_HOSTS", "")
    return {_host_name(h) for h in raw.split(",") if h.strip()}


def _refusal(request: Request, allowed_hosts: set[str]) -> str | None:
    """Why a request must be refused, or None.

    The server can read your resume and profile, change settings and drive a
    browser, and it has no login. Any web page you visit can send requests to
    http://localhost, so: only answer to local host names, and only accept
    changes (POST etc.) from this app's own page, not from another site.
    """
    host = request.headers.get("host", "")
    if _host_name(host) not in allowed_hosts:
        return "This address isn't allowed. Open the app at http://localhost (see APPLYPILOT_ALLOWED_HOSTS)."
    if request.method not in UNSAFE_METHODS:
        return None
    origin = request.headers.get("origin")
    if origin is not None:
        from urllib.parse import urlsplit
        if origin == "null" or urlsplit(origin).netloc.lower() != host.lower():
            return "Request from another site refused"
    elif request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return "Request from another site refused"
    return None


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        out[k] = _deep_merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def _read_env_file() -> dict[str, str]:
    from dotenv import dotenv_values
    if not config.ENV_PATH.exists():
        return {}
    return {k: v or "" for k, v in dotenv_values(config.ENV_PATH).items()}


def _write_env(updates: dict[str, str]) -> None:
    """Merge updates into ~/.applypilot/.env and this process's environment."""
    from dotenv import set_key, unset_key
    config.ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.ENV_PATH.touch(exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(config.ENV_PATH, 0o600)  # it holds API keys: readable by you only
        except OSError:
            pass
    for key, value in updates.items():
        if value:
            set_key(str(config.ENV_PATH), key, value, quote_mode="never")
            os.environ[key] = value
        else:
            unset_key(str(config.ENV_PATH), key, quote_mode="never")
            os.environ.pop(key, None)


def _job_file(url: str, kind: str) -> Path:
    """The document a job uses: your own file if you gave one, else the generated PDF."""
    from applypilot.database import get_connection
    from applypilot.own_docs import documents
    if kind not in ("resume", "cover"):
        raise HTTPException(400, "kind must be resume or cover")
    row = get_connection().execute("SELECT * FROM jobs WHERE url = ?", (url,)).fetchone()
    if not row:
        raise HTTPException(404, "No such job")
    path = documents(dict(row))[kind]["file"]
    if not path:
        raise HTTPException(404, "No file for that job yet (run the pdf stage)")
    return path


_MEDIA = {".pdf": "application/pdf",
          ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

def create_app(extra_hosts: list[str] | None = None) -> FastAPI:
    """The app. `extra_hosts`: host names to answer to besides localhost (see `_refusal`)."""
    from applypilot.database import HAS_RESUME, apply_link, get_connection, get_stats, init_db

    config.load_env()
    config.ensure_dirs()
    config.fix_resume_file()
    init_db()
    desktop = config.is_desktop_app()
    if desktop:
        # The desktop app starts on the engine where you click Submit; Claude Code
        # and Codex (which drive a browser by themselves) are opt-in in Setup.
        saved = _read_env_file()
        if saved.get("EXECUTION_ENGINE") not in config.EXECUTION_ENGINES or (
                saved["EXECUTION_ENGINE"] in config.AGENT_ENGINES and saved.get("AGENT_ENGINE_CONFIRMED") != "1"):
            # Only an engine chosen (and confirmed) in this app's Setup page counts,
            # not one left in a .env copied from elsewhere
            os.environ["EXECUTION_ENGINE"] = config.ENGINE_LOCAL_PLAYWRIGHT
        config.extend_tool_path()  # a double-clicked app doesn't get the terminal's PATH

    app = FastAPI(title="Jobapplier", docs_url=None, redoc_url=None)
    task = SubprocessTask()
    session = ApplySession()
    login: dict = {"proc": None}  # the normal (non-automated) login window, if open

    def login_open() -> bool:
        proc = login["proc"]
        return proc is not None and proc.poll() is None

    def require_profile_free() -> None:
        """The login window and the automated browser share one profile."""
        if login_open():
            raise HTTPException(409, "Close the login window first (its X button saves your logins): "
                                     "it uses the same browser profile")
    app.state.task, app.state.session = task, session
    app.state.last_request = time.time()
    app.state.shutdown = None  # set by applypilot.desktop

    allowed_hosts = LOCAL_HOSTS | set(extra_hosts or ()) | _env_hosts()

    @app.middleware("http")
    async def _local_only(request: Request, call_next):
        reason = _refusal(request, allowed_hosts)
        if reason:
            return JSONResponse({"detail": reason}, status_code=403)
        app.state.last_request = time.time()
        return await call_next(request)

    def busy() -> bool:
        return task.running or session.busy

    app.state.busy = busy
    tabs = TabWatch()
    app.state.tabs = tabs

    @app.post("/api/tab")
    async def tab_hello(request: Request) -> dict:
        body = await request.json()
        tabs.hello(str(body.get("id") or ""))
        return {"ok": True}

    @app.post("/api/tab/bye")
    async def tab_bye(request: Request) -> dict:
        try:  # sent by navigator.sendBeacon as the tab closes
            body = json.loads((await request.body()) or b"{}")
        except ValueError:
            body = {}
        tabs.bye(str(body.get("id") or ""))
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        from applypilot import __version__
        page = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        # The version in the script/style links makes a new release load its own files, not cached ones
        return HTMLResponse(page.replace("__VERSION__", __version__), headers={"Cache-Control": "no-cache"})

    @app.get("/static/{name}")
    def static_file(name: str) -> FileResponse:
        if name not in STATIC_FILES:
            raise HTTPException(404, "Not found")
        return FileResponse(STATIC_DIR / name, media_type=STATIC_FILES[name], headers={"Cache-Control": "no-cache"})

    # -- status ------------------------------------------------------------

    @app.get("/api/status")
    def status() -> dict:
        tier = config.get_tier()
        stats = get_stats()
        provider = config.get_llm_provider()
        engine = config.get_execution_engine()
        from applypilot import __version__
        return {
            "app": "applypilot",
            "version": __version__,  # the desktop launcher replaces a running copy of another version
            "desktop": desktop,
            "engine": engine,
            "local_model": config.get_local_engine_model(),
            "provider": provider,
            "provider_name": config.PROVIDERS[provider][2] if provider else "",
            "tier": tier,
            "tier_label": config.TIER_LABELS.get(tier, ""),
            "checks": {
                "profile": config.PROFILE_PATH.exists() and not _contact_missing(),
                "resume_txt": config.RESUME_PATH.exists(),
                "resume_pdf": config.RESUME_PDF_PATH.exists(),
                "searches": config.SEARCH_CONFIG_PATH.exists(),
                "gemini_key": bool(os.environ.get("GEMINI_API_KEY")),
                "llm_key": provider is not None,
                "playwright": config.has_playwright(),
                "claude_cli": config.agent_cli("claude") is not None,
                "codex_cli": config.agent_cli("codex") is not None,
                "agent_cli": config.agent_cli(config.AGENT_ENGINES.get(engine, "claude")) is not None,
                "browser_control": _browser_control_ready(),
                "browser": bool(config.find_system_browsers()) or config.has_playwright_chromium(),
            },
            "example_skills": _example_skills_left(),
            "skills_listed": _skills_listed(),
            "industry": _industry_chosen(),
            "stats": {k: stats.get(k, 0) for k in
                      ("total", "scored", "tailored", "with_cover_letter", "applied", "ready_to_apply")},
            "budget": _budget_status(),
            "discover_failed": _discover_failed(),
            "vnc_url": os.environ.get("APPLYPILOT_VNC_URL", ""),
            "data_dir": str(config.APP_DIR),
        }

    # -- settings (.env) ------------------------------------------------------

    @app.get("/api/settings")
    def get_settings() -> dict:
        file_values = _read_env_file()
        out: dict = {}
        for key in ENV_KEYS:
            value = file_values.get(key) or os.environ.get(key, "")
            if key in SECRET_KEYS:
                out[key] = {"set": bool(value), "hint": f"…{value[-4:]}" if len(value) > 8 else ""}
            else:
                out[key] = value
        out["EXECUTION_ENGINE"] = out["EXECUTION_ENGINE"] or config.get_execution_engine()
        return out

    @app.post("/api/settings")
    def save_settings(body: dict) -> dict:
        updates: dict[str, str] = {}
        for key in ENV_KEYS:
            if key not in body:
                continue
            value = str(body[key] or "").strip()
            if any(c in value for c in "\r\n\0"):
                # One setting per line in .env: a line break would add other settings
                raise HTTPException(400, f"{key} can't contain a line break")
            if key in SECRET_KEYS and not value:
                continue  # blank secret field = keep the saved one
            if key in NUMBER_KEYS and value and not value.isdigit():
                raise HTTPException(400, f"{key} must be a whole number")
            if key == "EXECUTION_ENGINE" and value not in config.EXECUTION_ENGINES:
                raise HTTPException(400, f"EXECUTION_ENGINE must be one of {config.EXECUTION_ENGINES}")
            if key == "EXECUTION_ENGINE" and value in config.AGENT_ENGINES:
                # Drives a browser by itself (it still stops at the final Submit): the page asks first
                if value != config.get_execution_engine() and not body.get("confirm_agent"):
                    raise HTTPException(400, "Confirm first: this engine fills in applications by itself in its "
                                             "own browser window")
                updates["AGENT_ENGINE_CONFIRMED"] = "1"
            if key == "TAILOR_STYLE" and value not in ("", "full", "light"):
                raise HTTPException(400, "TAILOR_STYLE must be full or light")
            if key == "RECRUITER_SCREEN" and value not in ("", "auto", "manual"):
                raise HTTPException(400, "RECRUITER_SCREEN must be auto or manual")
            from applypilot.scoring import look
            allowed = {"RESUME_LAYOUT": tuple(look.LAYOUTS), "RESUME_ACCENT": tuple(look.ACCENTS),
                       "RESUME_TAGLINE": ("on", "off"), "RESUME_TECH_LINE": ("on", "off"),
                       "SHOW_WORK_RIGHTS": look.WORK_RIGHTS_MODES, "RESUME_PAGES": look.PAGE_MODES}
            if key in allowed and value and value not in allowed[key]:
                raise HTTPException(400, f"{key} must be one of {', '.join(allowed[key])}")
            if key == "LLM_PROVIDER" and value and value not in config.PROVIDERS:
                raise HTTPException(400, f"LLM_PROVIDER must be one of {tuple(config.PROVIDERS)}")
            updates[key] = value
        for key in body.get("clear", []):
            if key in SECRET_KEYS:
                updates[key] = ""
        _write_env(updates)
        from applypilot import llm
        llm._instance = None  # the next request uses the new provider, key and model
        return get_settings()

    @app.post("/api/settings/test-ai")
    @app.post("/api/settings/test-gemini")  # older pages
    def test_ai() -> dict:
        """One tiny request with the saved key and the model the pipeline uses."""
        import httpx
        from applypilot import llm
        provider = config.get_llm_provider()
        if provider is None:
            chosen = os.environ.get("LLM_PROVIDER", "").strip().lower()
            if chosen in config.SUBSCRIPTION_CLIS:
                raise HTTPException(400, f"The {config.SUBSCRIPTION_CLIS[chosen]} CLI wasn't found on this computer: "
                                         "install it (see the steps above), then try again")
            raise HTTPException(400, "No AI key saved yet")
        name = config.PROVIDERS[provider][2]
        try:
            client = llm.LLMClient(*llm._detect_provider())
            try:
                client.chat([{"role": "user", "content": "Reply with OK"}], max_tokens=20)
            finally:
                client.close()
        except httpx.HTTPStatusError as e:
            raise HTTPException(400, f"{name} said: {llm.error_detail(e.response) or e.response.status_code} "
                                     f"(model: {client.model})") from e
        except httpx.HTTPError as e:
            raise HTTPException(502, f"Couldn't reach {name}: {e}") from e
        except Exception as e:  # Claude errors, budget, ...
            raise HTTPException(400, f"{name}: {e}") from e
        return {"ok": True, "model": client.model, "provider": provider, "provider_name": name}

    # -- resume ------------------------------------------------------------

    @app.get("/api/resume")
    def get_resume() -> dict:
        from applypilot.scoring import docx_fill, style_match
        text = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
        return {"text": text, "has_pdf": config.RESUME_PDF_PATH.exists(),
                "has_docx": docx_fill.template_path().exists(), "has_style": bool(style_match.load())}

    @app.post("/api/resume")
    async def save_resume(text: str = Form(""), pdf: UploadFile | None = File(None),
                          docx: UploadFile | None = File(None)) -> dict:
        from applypilot.scoring.facts import unspace
        if text.strip():
            config.RESUME_PATH.write_text(unspace(text).strip() + "\n", encoding="utf-8")
        if docx is not None and docx.filename:
            from applypilot.scoring import docx_fill
            data = await docx.read()
            try:
                docx_fill.check_docx(data)
            except docx_fill.FillError as e:
                raise HTTPException(400, str(e)) from e
            config.APP_DIR.mkdir(parents=True, exist_ok=True)
            docx_fill.template_path().write_bytes(data)
        if pdf is not None and pdf.filename:
            data = await pdf.read()
            if not data.startswith(b"%PDF"):
                raise HTTPException(400, "That file isn't a PDF")
            config.RESUME_PDF_PATH.write_bytes(data)
            from applypilot.scoring import style_match
            style_match.save_from(config.RESUME_PDF_PATH)  # for the "Match my resume" layout
        # Only a PDF or Word file and no pasted text: read the text out of the file. The AI works from the
        # text, and saving just the file used to say "Resume saved" with the resume text still empty.
        text_from, text_missing = "", False
        uploaded = [(name, path) for name, path, f in (
            ("your PDF", config.RESUME_PDF_PATH, pdf), ("your Word file", _docx_template(), docx))
            if f is not None and f.filename]
        if not text.strip() and uploaded:
            from applypilot.own_docs import extract_text
            for name, path in uploaded:
                found = unspace(extract_text(path))
                if len(found.split()) >= 40:  # a real resume, not a scanned image's few stray words
                    config.RESUME_PATH.write_text(found + "\n", encoding="utf-8")
                    text_from = name
                    break
            else:
                text_missing = not config.RESUME_PATH.exists()
        if not text.strip() and not uploaded and not config.RESUME_PATH.exists():
            raise HTTPException(400, "Paste your resume's text, or choose your resume as a PDF or Word file")
        return {**get_resume(), "text_from": text_from, "text_missing": text_missing}

    # -- your stories (cover letters and "tell us about a time" answers) -----

    @app.get("/api/stories")
    def get_stories() -> dict:
        from applypilot import stories
        return {"stories": stories.load(), "questions": stories.QUESTIONS, "max": stories.MAX_STORIES}

    @app.post("/api/stories")
    def save_stories(body: dict) -> dict:
        from applypilot import stories
        items = body.get("stories")
        if not isinstance(items, list):
            raise HTTPException(400, "stories must be a list")
        if len([s for s in items if str((s or {}).get("answer") or "").strip()]) > stories.MAX_STORIES:
            raise HTTPException(400, f"At most {stories.MAX_STORIES} stories")
        stories.save([s for s in items if isinstance(s, dict)])
        return get_stories()

    # -- your own writing (cover letters follow its voice) --------------------

    @app.get("/api/writing-sample")
    def get_writing_sample() -> dict:
        from applypilot.scoring import voice
        return {"text": voice.writing_sample(), "max": voice.MAX_SAMPLE_CHARS}

    @app.post("/api/writing-sample")
    def save_writing_sample(body: dict) -> dict:
        from applypilot.scoring import voice
        voice.save_writing_sample(str(body.get("text") or ""))
        return get_writing_sample()

    # -- profile -----------------------------------------------------------

    @app.get("/api/profile")
    def get_profile() -> dict:
        from applypilot import profile_options as po
        template = json.loads(PROFILE_TEMPLATE_PATH.read_text(encoding="utf-8"))
        saved = json.loads(config.PROFILE_PATH.read_text(encoding="utf-8")) if config.PROFILE_PATH.exists() else None
        if saved and isinstance(saved.get("skills_boundary"), dict) and saved["skills_boundary"]:
            # Your own skill categories, as saved: the template's are only a start for new profiles
            template = {**template, "skills_boundary": {}}
        profile = po.normalise_profile(_deep_merge(template, saved or {}))
        # The template's example values (YOUR_PREFERRED_NAME, Company A, 123 Main St...) are shown as grey
        # hints in empty boxes, never as values: saving refused them until each was deleted by hand
        hints = po.example_hints(template)
        profile = po.without_placeholders(profile)
        if saved is None:
            profile = po.without_new_profile_examples(profile)
        from applypilot import market
        shown = po.options_for(market.current(profile))
        for path, values in shown.items():  # a saved value from the other market stays selectable
            section, key = path.split(".", 1)
            saved_value = (profile.get(section) or {}).get(key)
            if saved_value in po.OPTIONS[path] and saved_value not in values:
                values.append(saved_value)
        options = {path: [{"value": v, "label": v or po.EMPTY_LABELS.get(path, "Not set")} for v in values]
                   for path, values in shown.items()}
        confirmed = bool(profile.pop("skills_confirmed", False))
        from applypilot import industries
        from applypilot.scoring.facts import _template_skills
        return {"exists": saved is not None, "profile": profile, "template": template, "hints": hints,
                "options": options, "numbers": sorted(po.NUMBERS), "skills_confirmed": confirmed,
                "skill_layouts": industries.skill_layouts(),
                # Example skills from the profile template (now or before): a box holding only these
                # isn't yours, so Setup drops it when you change industry
                "template_skills": sorted(_template_skills())}

    @app.post("/api/profile")
    def save_profile(body: dict) -> dict:
        # Name, email and phone aren't required to save: Setup's Industry and skills step saves the profile
        # before you reach Your profile, and refusing it ("Required: full_name, email, phone") lost the skills.
        # The profile counts as done, and applying works, once they're filled in.
        from applypilot import profile_options as po
        confirmed = bool(body.pop("skills_confirmed", False))
        body = po.normalise_profile(body)
        body["skills_confirmed"] = confirmed
        examples = po.placeholder_fields(body)
        if examples:
            raise HTTPException(400, "Replace or clear the example values in: "
                                + ", ".join(f.split(".", 1)[1].replace("_", " ") for f in examples))
        salary = po.salary_problems(body)
        if salary:
            raise HTTPException(400, "Check your salary: " + "; ".join(salary)
                                + " (all base salary, excluding super)")
        bad = po.invalid_choices(body)
        if bad:
            raise HTTPException(400, "Pick one of the listed options for: "
                                + ", ".join(b.split(".", 1)[1].replace("_", " ") for b in bad))
        config.PROFILE_PATH.write_text(json.dumps(body, indent=2, ensure_ascii=False), encoding="utf-8")
        return {**get_profile(), "contact_missing": _contact_missing(body)}

    # -- searches ----------------------------------------------------------

    @app.get("/api/searches")
    def get_searches() -> dict:
        if config.SEARCH_CONFIG_PATH.exists():
            import yaml
            text = config.SEARCH_CONFIG_PATH.read_text(encoding="utf-8")
            try:
                parsed = yaml.safe_load(text) or {}
                defaults = parsed.get("defaults") or {}
                locs = [loc for loc in parsed.get("locations") or [] if isinstance(loc, dict)]
                simple = {
                    "location": str(defaults.get("location", "")),
                    "country": str(parsed.get("country") or "australia").lower(),
                    "include_remote": any(loc.get("remote") for loc in locs),
                    "exclude_titles": [str(t) for t in parsed.get("exclude_titles") or []],
                    "roles": [str(q.get("query", "")) for q in parsed.get("queries") or [] if isinstance(q, dict)],
                    "job_type": str(defaults.get("job_type") or ""),
                }
            except (yaml.YAMLError, AttributeError, TypeError, ValueError):
                simple = None
            return {"exists": True, "yaml": text, "simple": simple, "student_visa": _student_visa()}
        return {"exists": False, "student_visa": _student_visa(),
                "yaml": "# Fill in What jobs to look for above and save: this file is written for you.\n"}

    @app.post("/api/searches")
    def save_searches(body: dict) -> dict:
        import yaml
        if "yaml" in body:
            text = str(body["yaml"])
        else:
            from applypilot.wizard.init import build_search_yaml
            roles = [r.strip() for r in body.get("roles", []) if str(r).strip()]
            if not roles:
                raise HTTPException(400, "Add at least one job title")
            location = str(body.get("location") or "").strip()
            if not location:
                raise HTTPException(400, "Add a city or region, e.g. Sydney, NSW")
            excludes = body.get("exclude_titles") or []
            if isinstance(excludes, str):
                excludes = excludes.split(",")
            job_type = str(body.get("job_type") or "")
            if job_type not in ("", "fulltime", "parttime", "contract", "student"):
                raise HTTPException(400, "job_type must be fulltime, parttime, contract or student "
                                         "(or empty for any)")
            text = build_search_yaml(location, roles, str(body.get("country") or "australia"),
                                     bool(body.get("include_remote")), [str(t) for t in excludes], job_type)
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError as e:
            raise HTTPException(400, f"Invalid YAML: {e}") from e
        if not isinstance(parsed, dict) or not parsed.get("queries"):
            raise HTTPException(400, "searches.yaml needs a 'queries' list")
        config.SEARCH_CONFIG_PATH.write_text(text, encoding="utf-8")
        return get_searches()

    # -- pipeline (subprocess) ---------------------------------------------

    @app.post("/api/pipeline")
    def run_pipeline(body: dict) -> dict:
        stages = [s for s in body.get("stages", []) if s in VALID_STAGES] or ["all"]
        args = ["run", *stages, "--min-score", str(_min_score(body, 7))]
        if body.get("validation") in ("strict", "normal", "lenient"):
            args += ["--validation", body["validation"]]
        task.start("Find jobs: " + ", ".join(stages), args)
        return task.snapshot()

    @app.get("/api/pipeline")
    def pipeline_state() -> dict:
        return task.snapshot()

    @app.post("/api/pipeline/stop")
    def stop_pipeline() -> dict:
        task.stop()
        return task.snapshot()

    # -- jobs --------------------------------------------------------------

    @app.get("/api/jobs")
    def list_jobs(view: str = "ready", quick: bool = False) -> list[dict]:
        from applypilot.database import mark_duplicates
        from applypilot.scoring import look
        mark_duplicates(get_connection())
        where = {
            "ready": f"{HAS_RESUME} AND applied_at IS NULL AND duplicate_of IS NULL "
                     "AND COALESCE(apply_status, '') NOT IN ('applied', 'in_progress')",
            "applied": "applied_at IS NOT NULL",
            "all": "1 = 1",
            # Find jobs → Choose jobs to tailor: scored, no documents yet
            "choose": f"NOT {HAS_RESUME} AND fit_score IS NOT NULL AND applied_at IS NULL "
                      "AND duplicate_of IS NULL AND COALESCE(tailor_skipped, 0) = 0 "
                      "AND COALESCE(apply_status, '') NOT IN ('applied', 'in_progress')",
            "skipped": "COALESCE(tailor_skipped, 0) = 1 AND applied_at IS NULL AND duplicate_of IS NULL",
        }.get(view)
        if view == "ready" and quick:
            where += " AND apply_account IN ('no', 'board')"
        if where is None:
            raise HTTPException(400, "view must be ready, applied, all, choose or skipped")
        rows = get_connection().execute(f"""
            SELECT url, title, company, site, location, salary, applicants, applicants_count, fit_score, board_job_type,
                   application_url, apply_status, description, discovered_at,
                   apply_error, applied_at, duplicate_of, redo_requested, tailor_status, tailor_issues,
                   COALESCE(tailor_attempts, 0) AS tailor_attempts,
                   apply_site, apply_site_name, apply_account, apply_site_url, ats_score, ats_report, screen_report,
                   tailored_resume_path, cover_letter_path, own_resume_path, score_reasoning, full_description,
                   tailored_resume_path IS NOT NULL AS generated_resume,
                   full_description IS NOT NULL AS has_description,
                   cover_letter_path IS NOT NULL AS generated_cover,
                   {HAS_RESUME} AS tailored,
                   (cover_letter_path IS NOT NULL OR own_cover_path IS NOT NULL) AS has_cover,
                   own_resume_path IS NOT NULL AS own_resume, own_cover_path IS NOT NULL AS own_cover,
                   (SELECT site FROM jobs c WHERE c.url = jobs.duplicate_of) AS duplicate_site,
                   (SELECT group_concat(DISTINCT d.site) FROM jobs d WHERE d.duplicate_of = jobs.url) AS also_on
            FROM jobs WHERE {where}
            ORDER BY fit_score IS NULL, fit_score DESC, discovered_at DESC
            LIMIT 500
        """).fetchall()
        out = []
        original = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
        openings = _letter_openings()
        for r in rows:
            job = dict(r)
            if job["tailored_resume_path"] and job["ats_score"] is None and not job["own_resume"]:
                _fill_ats(job)  # resumes written before the ATS check existed
            job["human"] = _human_check(job, original, openings) if job["generated_resume"] else None
            report = json.loads(job.pop("ats_report") or "null")
            job["ats"] = report and {k: report.get(k) for k in ("score", "keyword_match", "missing_have",
                                                                "missing_gap", "issues", "removed_skills",
                                                                "unreadable", "other_form")}
            job["screen"] = _screen_summary(job.pop("screen_report", None), job)
            # Why it scored what it did (stored as "<matched must-haves>\n<reasoning>")
            keywords, _, reason = (job.pop("score_reasoning", None) or "").partition("\n")
            job["score_reason"] = (reason or keywords).strip()
            job["score_keywords"] = keywords.strip() if reason else ""
            job["kind"] = look.job_kind(job)
            for k in ("tailored_resume_path", "cover_letter_path", "own_resume_path", "full_description",
                      "description"):
                job.pop(k, None)
            out.append({**job, "link": apply_link(r)})
        return out

    @app.post("/api/jobs/locate")
    def locate_jobs(body: dict) -> dict:
        """Check where each ready job applies (opens the visible browser; no AI)."""
        if session.busy:
            raise HTTPException(409, "Finish the application that's open first (they share the browser)")
        require_profile_free()
        args = ["locate", "--min-score", str(_min_score(body, 7))]
        if body.get("recheck"):
            args.append("--recheck")
        task.start("Check where to apply", args)
        return task.snapshot()

    @app.post("/api/jobs/reset")
    def reset_job(body: dict) -> dict:
        conn = get_connection()
        conn.execute("""UPDATE jobs SET apply_status = NULL, apply_error = NULL, apply_attempts = 0,
                        agent_id = NULL WHERE url = ? AND applied_at IS NULL""", (body.get("url"),))
        conn.commit()
        return {"ok": True}

    @app.post("/api/jobs/mark-applied")
    def mark_applied(body: dict) -> dict:
        """For a job the user applied to themselves, outside the app's browser."""
        from applypilot.apply.launcher import mark_job
        url = body.get("url")
        if not url or not get_connection().execute("SELECT 1 FROM jobs WHERE url = ?", (url,)).fetchone():
            raise HTTPException(404, "No such job")
        if session.busy and (session.job or {}).get("url") == url:
            raise HTTPException(409, "This job is open in the app's browser; use I submitted it there")
        mark_job(url, "applied")
        return {"ok": True}

    @app.post("/api/jobs/redo")
    def redo_jobs(body: dict) -> dict:
        """Rewrite the resume and cover letter for one job (url) or all jobs not yet applied to.

        Only the marked jobs are rewritten, whatever their score, and each
        keeps its old documents until the new ones pass the checks.
        """
        from applypilot.database import redo_documents
        if task.running:
            raise HTTPException(409, f"'{task.label}' is still running; try again when it finishes")
        applying_now = (session.job or {}).get("url") if session.busy else None
        if applying_now and body.get("url") == applying_now:
            raise HTTPException(409, "You're applying to this job right now; finish that first")
        marked = redo_documents(get_connection(), body.get("url") or None, applying_now=applying_now)
        if marked:
            args = ["redo", "--pending"]
            if body.get("validation") in ("strict", "normal", "lenient"):
                args += ["--validation", body["validation"]]  # the Strictness picked on Find jobs
            task.start("Redo resumes and cover letters", args)
        return {"cleared": marked, "marked": marked, **task.snapshot()}

    @app.post("/api/jobs/rerun")
    def rerun_step(body: dict) -> dict:
        """Run one step again: for one job (url) or every job not applied to yet.

        dry_run only counts the jobs, for the confirmation the page shows.
        """
        from applypilot import rerun
        step = body.get("step")
        if step not in rerun.STEPS:
            raise HTTPException(400, f"step must be one of {', '.join(rerun.STEPS)}")
        url = body.get("url") or None
        min_score = None if url else _min_score(body, 7)
        if step == "discover":  # the searches that failed last time, not jobs
            from applypilot.discovery import retry
            failed = retry.summary()
            info = {"step": step, "count": failed["searches"], "boards": failed["boards"],
                    "what": rerun.STEPS[step][0], "cost": rerun.STEPS[step][1]}
            if body.get("dry_run"):
                return info
            if not failed["searches"]:
                raise HTTPException(400, "No failed searches to retry: the last search finished on every board")
            task.start("Retry failed searches", ["rerun", "discover"])
            return {**info, **task.snapshot()}
        jobs = rerun.targets(get_connection(), step, [url] if url else None, min_score)
        info = {"step": step, "count": len(jobs), "what": rerun.STEPS[step][0], "cost": rerun.STEPS[step][1]}
        if body.get("dry_run"):
            return info
        if not jobs:
            raise HTTPException(400, "No jobs to run that step for" + ("" if url else " yet"))
        if task.running:
            raise HTTPException(409, f"'{task.label}' is still running; try again when it finishes")
        applying_now = (session.job or {}).get("url") if session.busy else None
        if applying_now and url == applying_now:
            raise HTTPException(409, "You're applying to this job right now; finish that first")
        if step == "tailor":  # marked here, so the list shows "Rewriting documents…" straight away
            from applypilot.database import redo_documents
            for job in jobs:
                redo_documents(get_connection(), job["url"], applying_now=applying_now)
            args = ["redo", "--pending"]
        else:
            args = ["rerun", step] + (["--url", url] if url else ["--min-score", str(min_score)])
        if body.get("validation") in ("strict", "normal", "lenient"):
            args += ["--validation", body["validation"]]
        task.start("Run again: " + step + ("" if url else f" ({len(jobs)} jobs)"), args)
        return {**info, **task.snapshot()}

    @app.post("/api/jobs/tailor")
    def tailor_chosen(body: dict) -> dict:
        """Tailor the jobs ticked in Find jobs → Choose jobs to tailor (and only those)."""
        from applypilot.database import choose_for_tailoring
        urls = [str(u) for u in body.get("urls") or [] if u]
        if not urls:
            raise HTTPException(400, "Tick at least one job")
        if task.running:
            raise HTTPException(409, f"'{task.label}' is still running; try again when it finishes")
        applying_now = (session.job or {}).get("url") if session.busy else None
        marked = choose_for_tailoring(get_connection(), urls, applying_now=applying_now)
        if marked:
            args = ["redo", "--pending"]
            if body.get("validation") in ("strict", "normal", "lenient"):
                args += ["--validation", body["validation"]]
            task.start("Tailor chosen jobs", args)
        return {"marked": marked, **task.snapshot()}

    @app.post("/api/jobs/skip")
    def skip_jobs(body: dict) -> dict:
        """Leave jobs out of tailoring (skip: true) or put them back (skip: false)."""
        from applypilot.database import skip_tailoring
        urls = [str(u) for u in body.get("urls") or [] if u]
        skip_tailoring(get_connection(), urls, skip=body.get("skip", True) is not False)
        return {"ok": True, "count": len(urls)}

    @app.post("/api/jobs/cancel-redo")
    def cancel_redo_jobs(body: dict) -> dict:
        """Drop pending rewrites: one job's (url) or every job's (no url). Refused while a run is writing them."""
        from applypilot.database import cancel_redo
        if task.running:
            raise HTTPException(409, "A run is still going: press Stop first")
        url = str(body.get("url") or "").strip()
        return {"cancelled": cancel_redo(get_connection(), [url] if url else None)}

    def _generated_text_path(url: str, kind: str) -> Path:
        if kind not in ("resume", "cover"):
            raise HTTPException(400, "kind must be resume or cover")
        row = get_connection().execute("SELECT tailored_resume_path, cover_letter_path FROM jobs WHERE url = ?",
                                       (url,)).fetchone()
        if not row:
            raise HTTPException(404, "No such job")
        path = row[0] if kind == "resume" else row[1]
        if not path or not Path(path).exists():
            raise HTTPException(404, "This job has no generated " + ("resume" if kind == "resume" else "cover letter"))
        return Path(path)

    @app.get("/api/resume-preview", response_class=HTMLResponse)
    def resume_preview(layout: str = "", accent: str = "") -> str:
        """Your newest tailored resume (or a sample) in the chosen Resume look, or in `layout` /
        `accent` for the layout thumbnails."""
        from applypilot.scoring import look, pdf
        layout = layout if layout in look.LAYOUTS else ""
        accent = look.ACCENTS.get(accent, "") if accent else ""
        newest = sorted((p for p in config.TAILORED_DIR.glob("*.txt")
                         if not p.name.endswith(("_CL.txt", "_JOB.txt", ".edit.txt"))),
                        key=lambda p: p.stat().st_mtime, reverse=True) if config.TAILORED_DIR.exists() else []
        try:
            profile = json.loads(config.PROFILE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # no profile yet
            profile = {}
        text = look.sample_for(profile)
        for path in newest[:5]:
            candidate = path.read_text(encoding="utf-8", errors="replace")
            if not pdf.is_cover_letter(candidate):
                text = candidate
                break
        return pdf.build_html(pdf.parse_resume(text), layout=layout or None, accent=accent or None)

    @app.post("/api/jobs/flag-checked")
    def flag_checked(body: dict) -> dict:
        """You've read a flagged job's documents (the fact-check's note is true, or you fixed it)."""
        url = str(body.get("url") or "")
        conn = get_connection()
        cur = conn.execute("UPDATE jobs SET tailor_status = 'approved', tailor_issues = NULL "
                           "WHERE url = ? AND tailor_status IN ('flagged', 'review_failed')", (url,))
        conn.commit()
        if not cur.rowcount:
            raise HTTPException(404, "That job has no warning to clear")
        return {"ok": True}

    @app.post("/api/jobs/screen")
    def screen_job(body: dict) -> dict:
        """Recruiter screen (simulated): the base resume and this job's resume, two AI requests.

        Only reports: nothing it finds goes back into tailoring.
        """
        from applypilot.own_docs import documents
        from applypilot.scoring import screen
        url = str(body.get("url") or "")
        row = get_connection().execute("SELECT * FROM jobs WHERE url = ?", (url,)).fetchone()
        if not row:
            raise HTTPException(404, "No such job")
        job = dict(row)
        doc = documents(job)["resume"]
        if not doc["file"] and not doc["text"]:
            raise HTTPException(400, "This job has no resume yet: tailor it first")
        base = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
        try:
            report = screen.run(job, base, doc["text"], own=doc["own"])
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except Exception as e:  # the AI request failed, the day's budget is spent, ...
            raise HTTPException(502, f"The screen couldn't run: {e}") from e
        conn = get_connection()
        conn.execute("UPDATE jobs SET screen_report = ? WHERE url = ?", (json.dumps(report), url))
        conn.commit()
        return _screen_summary(json.dumps(report), {**job, "own_resume": doc["own"]}, doc["text"])

    @app.get("/api/jobs/text")
    def job_text(url: str, kind: str = "resume") -> dict:
        """The text of a generated resume or cover letter, for editing."""
        path = _generated_text_path(url, kind)
        return {"text": path.read_text(encoding="utf-8"), "name": path.name}

    @app.post("/api/jobs/text")
    def save_job_text(body: dict) -> dict:
        """Save your edits to a generated resume or cover letter and make its PDF again.

        The edit is yours: it isn't fact-checked again (the ATS and reads-human checks are).
        """
        url, kind, text = body.get("url") or "", body.get("kind") or "", str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "The text is empty")
        if session.busy and (session.job or {}).get("url") == url:
            raise HTTPException(409, "You're applying to this job right now; finish that first")
        path = _generated_text_path(url, kind)
        from applypilot.scoring.pdf import convert_to_pdf
        draft = path.with_name(path.stem + ".edit.txt")
        draft.write_text(text + "\n", encoding="utf-8")
        try:  # make the PDF from the edit first, so a failure leaves the old documents as they were
            convert_to_pdf(draft, output_path=draft.with_suffix(".pdf"))
        except Exception as e:
            draft.unlink(missing_ok=True)
            raise HTTPException(400, f"Couldn't make the PDF from that text: {e}") from e
        draft.replace(path)
        draft.with_suffix(".pdf").replace(path.with_suffix(".pdf"))
        if draft.with_suffix(".docx").exists():  # "My Word file": the filled copy follows the edit
            draft.with_suffix(".docx").replace(path.with_suffix(".docx"))
        if kind == "resume":
            job = dict(get_connection().execute("SELECT * FROM jobs WHERE url = ?", (url,)).fetchone())
            if not job.get("own_resume_path"):
                _fill_ats(job)
                conn = get_connection()
                conn.execute("UPDATE jobs SET ats_score = ?, ats_report = ? WHERE url = ?",
                             (job["ats_score"], job["ats_report"], url))
                conn.commit()
        return {"ok": True}

    @app.get("/api/jobs/file")
    def job_file(url: str, kind: str = "resume") -> FileResponse:
        path = _job_file(url, kind)
        return FileResponse(path, media_type=_MEDIA.get(path.suffix.lower(), "application/octet-stream"),
                            filename=path.name if path.suffix.lower() == ".docx" else None)

    @app.post("/api/jobs/own-document")
    async def own_document(url: str = Form(...), kind: str = Form(...), file: UploadFile = File(...)) -> dict:
        """Use your own resume or cover letter for this job instead of the generated one."""
        from applypilot import own_docs
        data = await file.read(own_docs.MAX_BYTES + 1)
        try:
            own_docs.save(get_connection(), url, kind, file.filename or "", data)
        except own_docs.BadDocument as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/jobs/own-document/clear")
    def own_document_clear(body: dict) -> dict:
        """Go back to the generated document for this job."""
        from applypilot import own_docs
        try:
            own_docs.clear(get_connection(), body.get("url") or "", body.get("kind") or "")
        except own_docs.BadDocument as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    # -- answer bank ---------------------------------------------------------

    @app.get("/api/answers")
    def list_answers() -> list[dict]:
        from applypilot.apply.answers import ensure_table
        conn = get_connection()
        ensure_table(conn)
        rows = conn.execute("SELECT question_key, question, answer, source, uses, updated_at FROM answers "
                            "ORDER BY source = 'user' DESC, question").fetchall()
        return [dict(r) for r in rows]

    @app.post("/api/answers/delete")
    def delete_answer(body: dict) -> dict:
        conn = get_connection()
        conn.execute("DELETE FROM answers WHERE question_key = ?", (body.get("question_key"),))
        conn.commit()
        return {"ok": True}

    # -- browser -----------------------------------------------------------

    @app.get("/api/browser")
    def browser_state() -> dict:
        return {"system": config.find_system_browsers(),
                "playwright_chromium": config.has_playwright_chromium(),
                "login_open": login_open(),
                "install": task.snapshot() if task.label == "Install browser" else None}

    @app.post("/api/browser/install")
    def install_browser() -> dict:
        cmd, env = browser_install_command()
        task.start("Install browser", [], cmd=cmd, env=env)
        return browser_state()

    @app.post("/api/browser/login")
    def open_login(body: dict | None = None) -> dict:
        """Open the app's browser profile as a normal window to log in to Google, LinkedIn, SEEK..."""
        from applypilot.apply.login_browser import open_login_browser
        if session.busy:
            raise HTTPException(409, "Finish the current application first (they share the browser)")
        if task.running and task.label == "Check where to apply":
            raise HTTPException(409, "Wait for 'Check where to apply' to finish (they share the browser)")
        if login_open():
            return browser_state()
        url = str((body or {}).get("url") or "").strip()
        try:
            login["proc"] = open_login_browser([url] if url.startswith(("http://", "https://")) else None)
        except Exception as e:
            raise HTTPException(500, str(e)[:300]) from e
        return browser_state()

    @app.post("/api/browser/login/close")
    def close_login() -> dict:
        """Fallback when the user can't close it: logins from the last ~30 s may not be saved
        (the browser writes cookies to disk periodically and when its window is closed)."""
        proc = login["proc"]
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        login["proc"] = None
        return browser_state()

    # -- Claude Code / Codex: install, sign in and browser control from buttons (agent_setup.py) ----

    agent_logins: dict[str, dict] = {}  # cli -> {"proc", "log"}: the sign-in started from Setup
    SIGN_IN = {"claude": ["auth", "login"], "codex": ["login"]}
    STATUS = {"claude": ["auth", "status"], "codex": ["login", "status"]}
    SETUP_STEPS = {"claude": "Install Claude Code", "codex": "Install Codex",
                   "browser-control": "Set up browser control"}

    def _signed_in(cli: str, path: str | None) -> bool | None:
        """True / False from the CLI's own status command; None when it can't tell."""
        if not path:
            return None
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            r = subprocess.run([path, *STATUS[cli]], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=20, stdin=subprocess.DEVNULL, creationflags=flags)
        except (OSError, subprocess.SubprocessError):
            return None
        out = (r.stdout + r.stderr).lower()
        if r.returncode != 0 or "not logged in" in out or '"authmethod": "none"' in out.replace("'", '"'):
            return False
        return True

    def _login_state(cli: str) -> dict:
        entry = agent_logins.get(cli)
        if not entry:
            return {"running": False, "url": "", "log": ""}
        try:
            text = Path(entry["log"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        import re as _re
        url = next(iter(_re.findall(r"https://[^\s\"'<>]+", text)), "")
        return {"running": entry["proc"].poll() is None, "url": url, "log": text[-2000:],
                "exit": entry["proc"].poll()}

    @app.get("/api/agent-setup")
    def agent_setup_state() -> dict:
        from applypilot import agent_setup
        out = {}
        for cli in ("claude", "codex"):
            path = config.agent_cli(cli)
            out[cli] = {"path": path, "signed_in": _signed_in(cli, path), "login": _login_state(cli)}
        return {**out, "browser_control": agent_setup.mcp_command() is not None,
                "task": task.snapshot() if task.label in SETUP_STEPS.values() else None}

    @app.post("/api/agent-setup/install")
    def agent_setup_install(body: dict) -> dict:
        step = body.get("step")
        if step not in SETUP_STEPS:
            raise HTTPException(400, "Unknown step")
        task.start(SETUP_STEPS[step], ["agent-setup", step])
        return agent_setup_state()

    @app.post("/api/agent-setup/login")
    def agent_setup_login(body: dict) -> dict:
        """Start the CLI's own sign-in: it opens the browser on the Claude / ChatGPT login page."""
        cli = body.get("cli")
        if cli not in SIGN_IN:
            raise HTTPException(400, "Unknown program")
        path = config.agent_cli(cli)
        if not path:
            raise HTTPException(400, "Install it first")
        old = agent_logins.get(cli)
        if old and old["proc"].poll() is None:
            old["proc"].terminate()
        log_path = config.LOG_DIR / f"{cli}-sign-in.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        with open(log_path, "w", encoding="utf-8") as out:
            proc = subprocess.Popen([path, *SIGN_IN[cli]], stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, creationflags=flags, env={**os.environ, "NO_COLOR": "1"})
        agent_logins[cli] = {"proc": proc, "log": str(log_path)}
        return {"login": _login_state(cli)}

    @app.post("/api/agent-setup/terminal")
    def agent_setup_terminal(body: dict) -> dict:
        """Fallback: a terminal window with the sign-in command already running."""
        cli = body.get("cli")
        path = config.agent_cli(cli) if cli in SIGN_IN else None
        if not path:
            raise HTTPException(400, "Install it first")
        command = [path, *SIGN_IN[cli]]
        try:
            if sys.platform == "darwin":
                script = " ".join("'" + c.replace("'", "'\\''") + "'" for c in command)
                subprocess.Popen(["osascript", "-e", 'tell application "Terminal" to activate',
                                  "-e", f'tell application "Terminal" to do script "{script}"'])
            elif sys.platform == "win32":
                subprocess.Popen(["cmd", "/c", "start", "Sign in", "cmd", "/k", *command])
            else:
                terminal = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal")
                if not terminal:
                    raise HTTPException(400, "No terminal app found: run " + " ".join(command) + " yourself")
                subprocess.Popen([terminal, "--", *command] if "gnome" in terminal else [terminal, "-e", *command])
        except OSError as e:
            raise HTTPException(500, f"Couldn't open a terminal: {e}") from e
        return {"ok": True}

    @app.post("/api/browser/test")
    def test_browser() -> dict:
        """Open the browser for a few seconds to prove automation works."""
        if session.busy:
            raise HTTPException(409, "Finish the current application first")
        require_profile_free()
        from playwright.sync_api import sync_playwright
        from applypilot.apply.local_engine import launch_browser
        try:
            with sync_playwright() as p:
                context = launch_browser(p)
                page = context.pages[0] if context.pages else context.new_page()
                page.set_content(
                    "<body style='font:24px system-ui;display:grid;place-items:center;height:90vh'>"
                    "<div>&#10003; Jobapplier can control this browser.<br>"
                    "<small>This window closes by itself.</small></div></body>")
                page.wait_for_timeout(3000)
                context.close()
        except Exception as e:
            raise HTTPException(500, str(e)[:600]) from e
        return {"ok": True}

    # -- app lifecycle -----------------------------------------------------

    @app.post("/api/shutdown")
    def shutdown() -> dict:
        if app.state.shutdown is None:
            raise HTTPException(404, "Quit is only available in the desktop app")
        task.stop()
        app.state.shutdown()
        return {"ok": True}

    # -- apply -------------------------------------------------------------

    @app.post("/api/apply")
    def start_apply(body: dict) -> dict:
        url = str(body.get("url") or "").strip()
        if not url:
            raise HTTPException(400, "Pick a job to apply to")
        missing = _contact_missing()
        if missing:
            raise HTTPException(400, "Add your " + ", ".join(missing) + " first (Setup → Your profile): "
                                     "application forms need them")
        engine = config.get_execution_engine()
        if engine == config.ENGINE_LOCAL_PLAYWRIGHT:
            if not config.get_llm_provider():
                raise HTTPException(400, "Add an AI key first (Setup tab): Gemini is free")
            if task.running and task.label == "Check where to apply":
                raise HTTPException(409, "Wait for 'Check where to apply' to finish (they share the browser)")
            require_profile_free()
            session.start(url, _min_score(body, 0))
            return {"mode": "local", **session.snapshot()}
        # Claude Code and Codex are autonomous: run the normal CLI as a subprocess
        name = "Codex" if engine == config.ENGINE_CODEX else "Claude Code"
        task.start(f"Apply ({name}): {url}", ["apply", "--url", url])
        return {"mode": engine, **task.snapshot()}

    @app.get("/api/apply")
    def apply_state() -> dict:
        return session.snapshot()

    @app.post("/api/apply/decision")
    def apply_decision(body: dict) -> dict:
        decision = body.get("decision")
        if decision not in GATE_DECISIONS:
            raise HTTPException(400, f"decision must be one of {GATE_DECISIONS}")
        session.decide(decision)
        return session.snapshot()

    return app


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    import uvicorn
    extra = [] if host in ("0.0.0.0", "::") else [_host_name(host)]  # e.g. --host 192.168.1.5
    uvicorn.run(create_app(extra_hosts=extra), host=host, port=port, log_level="warning")
