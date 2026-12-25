"""Apply orchestration: acquire jobs, spawn Claude Code sessions, track results.

This is the main entry point for the apply pipeline. It pulls jobs from
the database, launches Chrome + Claude Code for each one, parses the
result, and updates the database. Supports parallel workers via --workers.
"""

import atexit
import json
import logging
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from rich.console import Console
from rich.live import Live

from applypilot import config
from applypilot.database import get_connection
from applypilot.apply import prompt as prompt_mod
from applypilot.apply.chrome import (
    launch_chrome, cleanup_worker, kill_all_chrome,
    reset_worker_dir, cleanup_on_exit, _kill_process_tree,
    BASE_CDP_PORT,
)
from applypilot.apply.dashboard import (
    init_worker, update_state, add_event, get_state,
    render_full, get_totals,
)
from applypilot.database import job_title

logger = logging.getLogger(__name__)

# Blocked sites loaded from config/sites.yaml
def _load_blocked():
    from applypilot.config import load_blocked_sites
    return load_blocked_sites()

# How often to poll the DB when the queue is empty (seconds)
POLL_INTERVAL = config.DEFAULTS["poll_interval"]

# Thread-safe shutdown coordination
_stop_event = threading.Event()

# Track active Claude Code processes for skip (Ctrl+C) handling
_claude_procs: dict[int, subprocess.Popen] = {}
_claude_lock = threading.Lock()

# Register cleanup on exit
atexit.register(cleanup_on_exit)
# Signal handlers can only be installed from the main thread (the web UI may
# first import this module from a worker thread).
if platform.system() != "Windows" and threading.current_thread() is threading.main_thread():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))


# ---------------------------------------------------------------------------
# MCP config
# ---------------------------------------------------------------------------

def _playwright_mcp(cdp_port: int) -> tuple[str, list[str]]:
    """Command and arguments for Playwright's MCP server on this worker's browser: the copy Setup
    installed on Playwright's own Node.js (no Node.js needed), else npx."""
    from applypilot.agent_setup import MCP_PACKAGE, mcp_command
    command, lead = mcp_command() or ("npx", [MCP_PACKAGE])
    # No --viewport-size: the page is the window's real size (chrome.window_size), so they can't disagree
    return command, [*lead, f"--cdp-endpoint=http://localhost:{cdp_port}"]


def _make_mcp_config(cdp_port: int) -> dict:
    """Build MCP config dict for a specific CDP port."""
    command, args = _playwright_mcp(cdp_port)
    servers = {"playwright": {"command": command, "args": args}}
    config.extend_tool_path()
    if shutil.which("npx"):  # the Gmail helper (email codes) needs Node.js installed; skipped without it
        servers["gmail"] = {"command": "npx", "args": ["-y", "@gongrzhe/server-gmail-autoauth-mcp"]}
    return {"mcpServers": servers}


# ---------------------------------------------------------------------------
# Database operations
# ---------------------------------------------------------------------------

def acquire_job(target_url: str | None = None, min_score: int = 7,
                worker_id: int = 0) -> dict | None:
    """Atomically acquire the next job to apply to.

    Args:
        target_url: Apply to a specific URL instead of picking from queue.
        min_score: Minimum fit_score threshold.
        worker_id: Worker claiming this job (for tracking).

    Returns:
        Job dict or None if the queue is empty.
    """
    conn = get_connection()
    # Never apply twice to one role listed on several sites
    from applypilot.database import mark_duplicates
    mark_duplicates(conn)
    try:
        conn.execute("BEGIN IMMEDIATE")

        if target_url:
            like = f"%{target_url.split('?')[0].rstrip('/')}%"
            row = conn.execute("""
                SELECT url, title, site, application_url, tailored_resume_path,
                       fit_score, location, full_description, cover_letter_path,
                       own_resume_path, own_cover_path
                FROM jobs
                WHERE (url = ? OR application_url = ? OR application_url LIKE ? OR url LIKE ?)
                  AND (tailored_resume_path IS NOT NULL OR own_resume_path IS NOT NULL)
                  AND duplicate_of IS NULL
                  AND COALESCE(apply_status, '') != 'in_progress'
                LIMIT 1
            """, (target_url, target_url, like, like)).fetchone()
        else:
            blocked_sites, blocked_patterns = _load_blocked()
            # Build parameterized filters to avoid SQL injection
            params: list = [min_score]
            site_clause = ""
            if blocked_sites:
                placeholders = ",".join("?" * len(blocked_sites))
                site_clause = f"AND site NOT IN ({placeholders})"
                params.extend(blocked_sites)
            url_clauses = ""
            if blocked_patterns:
                url_clauses = " ".join("AND url NOT LIKE ?" for _ in blocked_patterns)
                params.extend(blocked_patterns)
            row = conn.execute(f"""
                SELECT url, title, site, application_url, tailored_resume_path,
                       fit_score, location, full_description, cover_letter_path,
                       own_resume_path, own_cover_path
                FROM jobs
                WHERE (tailored_resume_path IS NOT NULL OR own_resume_path IS NOT NULL)
                  AND duplicate_of IS NULL
                  AND (apply_status IS NULL OR apply_status = 'failed')
                  AND (apply_attempts IS NULL OR apply_attempts < ?)
                  AND fit_score >= ?
                  {site_clause}
                  {url_clauses}
                ORDER BY fit_score DESC, url
                LIMIT 1
            """, [config.DEFAULTS["max_apply_attempts"]] + params).fetchone()

        if not row:
            conn.rollback()
            return None

        # Skip manual ATS sites (unsolvable CAPTCHAs)
        from applypilot.config import is_manual_ats
        from applypilot.database import apply_link
        apply_url = apply_link(row)
        if is_manual_ats(apply_url):
            conn.execute(
                "UPDATE jobs SET apply_status = 'manual', apply_error = 'manual ATS' WHERE url = ?",
                (row["url"],),
            )
            conn.commit()
            logger.info("Skipping manual ATS: %s", row["url"][:80])
            return None

        now = datetime.now(timezone.utc).isoformat()
        conn.execute("""
            UPDATE jobs SET apply_status = 'in_progress',
                           agent_id = ?,
                           last_attempted_at = ?
            WHERE url = ?
        """, (f"worker-{worker_id}", now, row["url"]))
        conn.commit()

        return dict(row)
    except Exception:
        conn.rollback()
        raise


def mark_result(url: str, status: str, error: str | None = None,
                permanent: bool = False, duration_ms: int | None = None,
                task_id: str | None = None) -> None:
    """Update a job's apply status in the database."""
    conn = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    if status == "applied":
        conn.execute("""
            UPDATE jobs SET apply_status = 'applied', applied_at = ?,
                           apply_error = NULL, agent_id = NULL,
                           apply_duration_ms = ?, apply_task_id = ?
            WHERE url = ?
        """, (now, duration_ms, task_id, url))
    else:
        attempts = 99 if permanent else "COALESCE(apply_attempts, 0) + 1"
        conn.execute(f"""
            UPDATE jobs SET apply_status = ?, apply_error = ?,
                           apply_attempts = {attempts}, agent_id = NULL,
                           apply_duration_ms = ?, apply_task_id = ?
            WHERE url = ?
        """, (status, error or "unknown", duration_ms, task_id, url))
    conn.commit()


def release_lock(url: str) -> None:
    """Release the in_progress lock without changing status."""
    conn = get_connection()
    conn.execute(
        "UPDATE jobs SET apply_status = NULL, agent_id = NULL WHERE url = ? AND apply_status = 'in_progress'",
        (url,),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# Utility modes (--gen, --mark-applied, --mark-failed, --reset-failed)
# ---------------------------------------------------------------------------

def gen_prompt(target_url: str, min_score: int = 7,
               model: str = "sonnet", worker_id: int = 0) -> Path | None:
    """Generate a prompt file and print the Claude CLI command for manual debugging.

    Returns:
        Path to the generated prompt file, or None if no job found.
    """
    job = acquire_job(target_url=target_url, min_score=min_score, worker_id=worker_id)
    if not job:
        return None

    # Read resume text
    from applypilot.own_docs import documents
    resume_text = documents(job)["resume"]["text"]

    prompt = prompt_mod.build_prompt(job=job, tailored_resume=resume_text)

    # Release the lock so the job stays available
    release_lock(job["url"])

    # Write prompt file
    config.ensure_dirs()
    site_slug = (job.get("site") or "unknown")[:20].replace(" ", "_")
    prompt_file = config.LOG_DIR / f"prompt_{site_slug}_{job_title(job)[:30].replace(' ', '_')}.txt"
    prompt_file.write_text(prompt, encoding="utf-8")

    # Write MCP config for reference
    port = BASE_CDP_PORT + worker_id
    mcp_path = config.APP_DIR / f".mcp-apply-{worker_id}.json"
    mcp_path.write_text(json.dumps(_make_mcp_config(port)), encoding="utf-8")

    return prompt_file


def mark_job(url: str, status: str, reason: str | None = None) -> None:
    """Manually mark a job's apply status in the database.

    Args:
        url: Job URL to mark.
        status: Either 'applied' or 'failed'.
        reason: Failure reason (only for status='failed').
    """
    conn = get_connection()
    now = datetime.now(timezone.utc).isoformat()
    if status == "applied":
        conn.execute("""
            UPDATE jobs SET apply_status = 'applied', applied_at = ?,
                           apply_error = NULL, agent_id = NULL
            WHERE url = ?
        """, (now, url))
    else:
        conn.execute("""
            UPDATE jobs SET apply_status = 'failed', apply_error = ?,
                           apply_attempts = 99, agent_id = NULL
            WHERE url = ?
        """, (reason or "manual", url))
    conn.commit()


def reset_failed() -> int:
    """Reset all failed jobs so they can be retried.

    Returns:
        Number of jobs reset.
    """
    conn = get_connection()
    cursor = conn.execute("""
        UPDATE jobs SET apply_status = NULL, apply_error = NULL,
                       apply_attempts = 0, agent_id = NULL
        WHERE apply_status = 'failed'
          OR (apply_status IS NOT NULL AND apply_status != 'applied'
              AND apply_status != 'in_progress')
    """)
    conn.commit()
    return cursor.rowcount


# ---------------------------------------------------------------------------
# Per-job execution
# ---------------------------------------------------------------------------

def run_job(job: dict, port: int, worker_id: int = 0,
            model: str = "sonnet", dry_run: bool = False) -> tuple[str, int]:
    """Apply to one job using the configured EXECUTION_ENGINE.

    "claude_code" (default) spawns a Claude Code session; "local_playwright"
    runs the free local Playwright + Gemini engine, which stops before Submit.

    Returns:
        Tuple of (status_string, duration_ms). Status is one of:
        'applied', 'expired', 'captcha', 'login_issue',
        'failed:reason', or 'skipped'.
    """
    if config.get_execution_engine() == config.ENGINE_LOCAL_PLAYWRIGHT:
        from applypilot.apply import local_engine
        return local_engine.run_job(job, worker_id=worker_id, dry_run=dry_run)
    if config.get_execution_engine() == config.ENGINE_CODEX:
        return _run_codex(job, port, worker_id, dry_run)

    # Read tailored resume text
    from applypilot.own_docs import documents
    resume_text = documents(job)["resume"]["text"]

    # A clean working folder first: the files to upload go in it (the only place Playwright's MCP
    # server lets the agent upload from; they used to go elsewhere and the agent had to copy them)
    worker_dir = reset_worker_dir(worker_id)
    agent_prompt = prompt_mod.build_prompt(
        job=job,
        tailored_resume=resume_text,
        dry_run=dry_run,
        upload_dir=worker_dir,
    )

    # Write per-worker MCP config
    mcp_config_path = config.APP_DIR / f".mcp-apply-{worker_id}.json"
    mcp_config_path.write_text(json.dumps(_make_mcp_config(port)), encoding="utf-8")

    # Build claude command
    cmd = [
        config.agent_cli("claude") or "claude",
        "--model", model,
        "-p",
        "--mcp-config", str(mcp_config_path),
        "--permission-mode", "bypassPermissions",
        "--no-session-persistence",
        "--disallowedTools", (
            "mcp__gmail__draft_email,mcp__gmail__modify_email,"
            "mcp__gmail__delete_email,mcp__gmail__download_attachment,"
            "mcp__gmail__batch_modify_emails,mcp__gmail__batch_delete_emails,"
            "mcp__gmail__create_label,mcp__gmail__update_label,"
            "mcp__gmail__delete_label,mcp__gmail__get_or_create_label,"
            "mcp__gmail__list_email_labels,mcp__gmail__create_filter,"
            "mcp__gmail__list_filters,mcp__gmail__get_filter,"
            "mcp__gmail__delete_filter"
        ),
        "--output-format", "stream-json",
        "--verbose", "-",
    ]

    env = os.environ.copy()
    env.pop("CLAUDECODE", None)
    env.pop("CLAUDE_CODE_ENTRYPOINT", None)

    update_state(worker_id, status="applying", job_title=job_title(job),
                 company=job.get("site", ""), score=job.get("fit_score", 0),
                 start_time=time.time(), actions=0, last_action="starting")
    add_event(f"[W{worker_id}] Starting: {job_title(job)[:40]} @ {job.get('site', '')}")

    worker_log = config.LOG_DIR / f"worker-{worker_id}.log"
    ts_header = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_header = (
        f"\n{'=' * 60}\n"
        f"[{ts_header}] {job_title(job)} @ {job.get('site', '')}\n"
        f"URL: {job.get('application_url') or job['url']}\n"
        f"Score: {job.get('fit_score', 'N/A')}/10\n"
        f"{'=' * 60}\n"
    )

    start = time.time()
    stats: dict = {}
    proc = None

    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            cwd=str(worker_dir),
        )
        with _claude_lock:
            _claude_procs[worker_id] = proc

        proc.stdin.write(agent_prompt)
        proc.stdin.close()

        text_parts: list[str] = []
        with open(worker_log, "a", encoding="utf-8") as lf:
            lf.write(log_header)

            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                    msg_type = msg.get("type")
                    if msg_type == "assistant":
                        for block in msg.get("message", {}).get("content", []):
                            bt = block.get("type")
                            if bt == "text":
                                text_parts.append(block["text"])
                                lf.write(block["text"] + "\n")
                            elif bt == "tool_use":
                                name = (
                                    block.get("name", "")
                                    .replace("mcp__playwright__", "")
                                    .replace("mcp__gmail__", "gmail:")
                                )
                                inp = block.get("input", {})
                                if "url" in inp:
                                    desc = f"{name} {inp['url'][:60]}"
                                elif "ref" in inp:
                                    desc = f"{name} {inp.get('element', inp.get('text', ''))}"[:50]
                                elif "fields" in inp:
                                    desc = f"{name} ({len(inp['fields'])} fields)"
                                elif "paths" in inp:
                                    desc = f"{name} upload"
                                else:
                                    desc = name

                                lf.write(f"  >> {desc}\n")
                                ws = get_state(worker_id)
                                cur_actions = ws.actions if ws else 0
                                update_state(worker_id,
                                             actions=cur_actions + 1,
                                             last_action=desc[:35])
                    elif msg_type == "result":
                        stats = {
                            "input_tokens": msg.get("usage", {}).get("input_tokens", 0),
                            "output_tokens": msg.get("usage", {}).get("output_tokens", 0),
                            "cache_read": msg.get("usage", {}).get("cache_read_input_tokens", 0),
                            "cache_create": msg.get("usage", {}).get("cache_creation_input_tokens", 0),
                            "cost_usd": msg.get("total_cost_usd", 0),
                            "turns": msg.get("num_turns", 0),
                        }
                        result = msg.get("result", "")
                        if result and result.strip() != (text_parts[-1].strip() if text_parts else ""):
                            text_parts.append(result)  # the final message, unless it was just written
                except json.JSONDecodeError:
                    text_parts.append(line)
                    lf.write(line + "\n")

        proc.wait(timeout=300)
        returncode = proc.returncode
        proc = None

        if returncode and returncode < 0:
            return "skipped", int((time.time() - start) * 1000)

        output = "\n".join(text_parts)
        if stats:
            cost = stats.get("cost_usd", 0)
            ws = get_state(worker_id)
            prev_cost = ws.total_cost if ws else 0.0
            update_state(worker_id, total_cost=prev_cost + cost)
        return _outcome(output, job, worker_id, start, "claude")

    except subprocess.TimeoutExpired:
        duration_ms = int((time.time() - start) * 1000)
        elapsed = int(time.time() - start)
        add_event(f"[W{worker_id}] TIMEOUT ({elapsed}s)")
        update_state(worker_id, status="failed", last_action=f"TIMEOUT ({elapsed}s)")
        return "failed:timeout", duration_ms
    except Exception as e:
        duration_ms = int((time.time() - start) * 1000)
        add_event(f"[W{worker_id}] ERROR: {str(e)[:40]}")
        update_state(worker_id, status="failed", last_action=f"ERROR: {str(e)[:25]}")
        return f"failed:{str(e)[:100]}", duration_ms
    finally:
        with _claude_lock:
            _claude_procs.pop(worker_id, None)
        if proc is not None and proc.poll() is None:
            _kill_process_tree(proc.pid)


def _outcome(output: str, job: dict, worker_id: int, start: float, agent: str,
             no_result: tuple[str, str] = ("no_result_line", "")) -> tuple[str, int]:
    """Read the agent's RESULT:... line (Claude Code and Codex end the same way). `no_result` is the
    (reason, message) to report when there's none, if the caller knows why."""
    elapsed = int(time.time() - start)
    duration_ms = int((time.time() - start) * 1000)

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    job_log = config.LOG_DIR / f"{agent}_{ts}_w{worker_id}_{job.get('site', 'unknown')[:20]}.txt"
    job_log.write_text(output, encoding="utf-8")

    def _clean_reason(s: str) -> str:
        return re.sub(r'[*`"]+$', '', s).strip()

    for result_status in ["READY", "APPLIED", "EXPIRED", "CAPTCHA", "LOGIN_ISSUE"]:
        if f"RESULT:{result_status}" in output:
            add_event(f"[W{worker_id}] {result_status} ({elapsed}s): {job_title(job)[:30]}")
            update_state(worker_id, status=result_status.lower(),
                         last_action=f"{result_status} ({elapsed}s)")
            return result_status.lower(), duration_ms

    if "RESULT:FAILED" in output:
        for out_line in output.split("\n"):
            if "RESULT:FAILED" in out_line:
                reason = (
                    out_line.split("RESULT:FAILED:")[-1].strip()
                    if ":" in out_line[out_line.index("FAILED") + 6:]
                    else "unknown"
                )
                reason = _clean_reason(reason)
                PROMOTE_TO_STATUS = {"captcha", "expired", "login_issue"}
                if reason in PROMOTE_TO_STATUS:
                    add_event(f"[W{worker_id}] {reason.upper()} ({elapsed}s): {job_title(job)[:30]}")
                    update_state(worker_id, status=reason,
                                 last_action=f"{reason.upper()} ({elapsed}s)")
                    return reason, duration_ms
                add_event(f"[W{worker_id}] FAILED ({elapsed}s): {reason[:30]}")
                update_state(worker_id, status="failed",
                             last_action=f"FAILED: {reason[:25]}")
                return f"failed:{reason}", duration_ms
        return "failed:unknown", duration_ms

    reason, message = no_result
    add_event(f"[W{worker_id}] {message or 'NO RESULT'} ({elapsed}s)")
    update_state(worker_id, status="failed", last_action=(message or "no result")[:35] + f" ({elapsed}s)")
    return f"failed:{reason}", duration_ms


# ---------------------------------------------------------------------------
# Codex engine: OpenAI's Codex CLI drives the same Chrome through Playwright MCP
# ---------------------------------------------------------------------------

def codex_command(port: int, last_message: Path, model: str = "") -> list[str]:
    """`codex exec` reading the prompt from stdin, with the Playwright MCP server
    attached to this worker's Chrome (the same browser Claude Code would drive).

    Codex works only through the browser: its own shell runs in a read-only
    sandbox (it can't change files or run anything that writes), and it never
    stops to ask for approval, since nobody is watching the terminal.
    """
    # TOML literal strings ('...'): no double quotes to survive npm's .cmd wrapper on Windows
    mcp_command, mcp_list = _playwright_mcp(port)
    mcp_args = "[" + ", ".join(f"'{a}'" for a in mcp_list) + "]"
    cmd = [
        config.agent_cli("codex") or "codex", "exec",
        "--json",                     # one JSON event per line
        "--skip-git-repo-check",      # it runs in a scratch folder, not a repository
        "--ephemeral",                # no saved session files
        "--sandbox", "read-only",
        "-c", "approval_policy='never'",
        "-c", f"mcp_servers.playwright.command='{mcp_command}'",
        "-c", f"mcp_servers.playwright.args={mcp_args}",
        # Codex waits about a second for an optional MCP server, then starts without its tools. The
        # first start of the app's Node.js on a Mac (and the first npx download) takes longer, and
        # Codex then sat with no way to drive Chrome. Required: it waits for the browser, or stops
        # with an error rather than running blind.
        "-c", "mcp_servers.playwright.required=true",
        "-c", "mcp_servers.playwright.startup_timeout_sec=90",
        "-c", "mcp_servers.playwright.tool_timeout_sec=120",  # a slow page load isn't a failed tool
        "--output-last-message", str(last_message),
    ]
    if model:
        cmd += ["--model", model]
    return cmd + ["-"]


def _codex_event(event: dict) -> tuple[str | None, str | None]:
    """(text the agent wrote, short description of a browser action) from one event."""
    item = event.get("item") if isinstance(event.get("item"), dict) else {}
    kind = event.get("type", "")
    if kind == "item.completed" and item.get("type") == "agent_message":
        return item.get("text") or "", None
    if kind == "item.completed" and item.get("type") == "mcp_tool_call" and item.get("status") == "failed":
        err = item.get("error") if isinstance(item.get("error"), dict) else {}
        return f"Browser tool {item.get('tool') or ''} failed: {err.get('message') or 'no details'}", None
    if kind == "item.started" and item.get("type") == "mcp_tool_call":
        tool = str(item.get("tool") or "tool").replace("browser_", "")
        args = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
        detail = args.get("url") or args.get("element") or ""
        return None, f"{tool} {str(detail)[:50]}".strip()
    if kind in ("turn.failed", "error"):
        err = event.get("error") if isinstance(event.get("error"), dict) else {}
        message = str(err.get("message") or event.get("message") or event)
        if message.startswith("Reconnecting"):  # Codex retries by itself; only the final error matters
            return None, None
        return f"Codex error: {message}", None
    return None, None


def _run_codex(job: dict, port: int, worker_id: int, dry_run: bool) -> tuple[str, int]:
    from applypilot.own_docs import documents  # your own resume when you gave one
    worker_dir = reset_worker_dir(worker_id)  # first: the files to upload go in it
    agent_prompt = prompt_mod.build_prompt(job=job, tailored_resume=documents(job)["resume"]["text"],
                                           dry_run=dry_run, upload_dir=worker_dir)
    last_message = worker_dir / "codex-last-message.txt"
    cmd = codex_command(port, last_message, os.environ.get("CODEX_MODEL", "").strip())

    update_state(worker_id, status="applying", job_title=job_title(job),
                 company=job.get("site", ""), score=job.get("fit_score", 0),
                 start_time=time.time(), actions=0, last_action="starting")
    add_event(f"[W{worker_id}] Starting (Codex): {job_title(job)[:40]} @ {job.get('site', '')}")
    worker_log = config.LOG_DIR / f"worker-{worker_id}.log"
    start = time.time()
    proc = None
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", cwd=str(worker_dir))
        with _claude_lock:
            _claude_procs[worker_id] = proc
        proc.stdin.write(agent_prompt)
        proc.stdin.close()

        text_parts: list[str] = []
        browser_calls = 0
        with open(worker_log, "a", encoding="utf-8") as lf:
            lf.write(f"\n{'=' * 60}\n[{datetime.now():%Y-%m-%d %H:%M:%S}] {job_title(job)} @ {job.get('site', '')}"
                     f" (Codex)\nURL: {job.get('application_url') or job['url']}\n{'=' * 60}\n")
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    text_parts.append(line)
                    lf.write(line + "\n")
                    continue
                text, action = _codex_event(event) if isinstance(event, dict) else (None, None)
                if text:
                    text_parts.append(text)
                    lf.write(text + "\n")
                if action:
                    browser_calls += 1
                    lf.write(f"  >> {action}\n")
                    ws = get_state(worker_id)
                    update_state(worker_id, actions=(ws.actions if ws else 0) + 1, last_action=action[:35])
        proc.wait(timeout=300)
        if proc.returncode and proc.returncode < 0:
            return "skipped", int((time.time() - start) * 1000)
        proc = None
        if last_message.exists():
            text_parts.append(last_message.read_text(encoding="utf-8", errors="replace"))
        output = "\n".join(text_parts)
        if "RESULT:" not in output and "401 Unauthorized" in output:
            add_event(f"[W{worker_id}] Codex isn't signed in: press Sign in under Setup → AI and applying "
                      "(or run 'codex login')")
            update_state(worker_id, status="failed", last_action="Codex not signed in")
            return "failed:codex_not_signed_in", int((time.time() - start) * 1000)
        if "RESULT:" not in output and not browser_calls:
            # Codex ran but never touched the browser: its browser tools didn't start
            last = next((ln for ln in reversed(output.splitlines()) if ln.strip()), "")
            add_event(f"[W{worker_id}] Codex's last words: {last[:120] or 'none'}. Check Setup → Set up "
                      f"browser control; details in {worker_log.name}")
            return _outcome(output, job, worker_id, start, "codex",
                            no_result=("codex_couldnt_use_the_browser", "Codex couldn't use the browser"))
        return _outcome(output, job, worker_id, start, "codex")
    except FileNotFoundError:
        add_event(f"[W{worker_id}] Codex CLI not found")
        return "failed:codex_cli_not_found", int((time.time() - start) * 1000)
    except subprocess.TimeoutExpired:
        add_event(f"[W{worker_id}] TIMEOUT ({int(time.time() - start)}s)")
        update_state(worker_id, status="failed", last_action="TIMEOUT")
        return "failed:timeout", int((time.time() - start) * 1000)
    except Exception as e:
        add_event(f"[W{worker_id}] ERROR: {str(e)[:40]}")
        update_state(worker_id, status="failed", last_action=f"ERROR: {str(e)[:25]}")
        return f"failed:{str(e)[:100]}", int((time.time() - start) * 1000)
    finally:
        with _claude_lock:
            _claude_procs.pop(worker_id, None)
        if proc is not None and proc.poll() is None:
            _kill_process_tree(proc.pid)


# ---------------------------------------------------------------------------
# Permanent failure classification
# ---------------------------------------------------------------------------

PERMANENT_FAILURES: set[str] = {
    "expired", "captcha", "login_issue",
    "not_eligible_location", "not_eligible_salary",
    "already_applied", "account_required",
    "not_a_job_application", "unsafe_permissions",
    "unsafe_verification", "sso_required",
    "site_blocked", "cloudflare_blocked", "blocked_by_cloudflare",
    "user_declined",  # local engine: user chose "never apply to this job"
}

PERMANENT_PREFIXES: tuple[str, ...] = ("site_blocked", "cloudflare", "blocked_by")


def _is_permanent_failure(result: str) -> bool:
    """Determine if a failure should never be retried."""
    reason = result.split(":", 1)[-1] if ":" in result else result
    return (
        result in PERMANENT_FAILURES
        or reason in PERMANENT_FAILURES
        or any(reason.startswith(p) for p in PERMANENT_PREFIXES)
    )


REVIEW_TIMEOUT = 3600  # seconds the filled-in form stays open for you to check and submit


def wait_for_review(port: int, worker_id: int = 0, timeout: int = REVIEW_TIMEOUT) -> None:
    """Keep the agent's Chrome open until you close its window (or the timeout).

    Claude Code and Codex stop at the final Submit button; you check the form and
    submit it yourself. Watches Chrome's debugging port, since closing the last
    window doesn't quit Chrome on a Mac.
    """
    import urllib.request
    msg = ("Ready for you: the application is filled in, in the Chrome window that's open. Check every page, "
           "click Submit yourself if you're happy, then close that window. Then press Mark applied on the Apply "
           "tab (or `applypilot apply --mark-applied URL`).")
    add_event(f"[W{worker_id}] Ready: check and submit it yourself, then close the window")
    update_state(worker_id, status="waiting", last_action="waiting for you to submit")
    logger.info(msg)
    print(msg, flush=True)
    end = time.time() + timeout
    while time.time() < end and not _stop_event.is_set():
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=3) as resp:
                targets = json.loads(resp.read().decode("utf-8"))
        except (OSError, ValueError):
            return  # Chrome quit
        if not [t for t in targets if t.get("type") == "page" and not str(t.get("url", "")).startswith(
                ("chrome://", "devtools://", "edge://"))]:
            return  # every window closed
        if _stop_event.wait(timeout=2):
            return
    logger.info("Stopped waiting after %d minutes; the job is saved for later.", timeout // 60)


def record_result(job: dict, result: str, duration_ms: int | None = None) -> None:
    """Persist a run_job result (anything but 'skipped') to the database."""
    if result == "ready":
        # Claude Code / Codex filled it in and stopped before Submit: you submit it
        mark_result(job["url"], "manual", "filled in by the agent: check it, submit it yourself, then Mark applied",
                    duration_ms=duration_ms)
    elif result == "manual":
        # Local engine: user reviewed but did not submit — park it
        # so the queue moves on (--reset-failed brings it back).
        mark_result(job["url"], "manual", "left for manual submission",
                    duration_ms=duration_ms)
    elif result == "applied":
        mark_result(job["url"], "applied", duration_ms=duration_ms)
    else:
        reason = result.split(":", 1)[-1] if ":" in result else result
        mark_result(job["url"], "failed", reason,
                    permanent=_is_permanent_failure(result),
                    duration_ms=duration_ms)


# ---------------------------------------------------------------------------
# Worker loop
# ---------------------------------------------------------------------------

def worker_loop(worker_id: int = 0, limit: int = 1,
                target_url: str | None = None,
                min_score: int = 7, headless: bool = False,
                model: str = "sonnet", dry_run: bool = False) -> tuple[int, int]:
    """Run jobs sequentially until limit is reached or queue is empty.

    Args:
        worker_id: Numeric worker identifier.
        limit: Max jobs to process (0 = continuous).
        target_url: Apply to a specific URL.
        min_score: Minimum fit_score threshold.
        headless: Run Chrome headless.
        model: Claude model name.
        dry_run: Don't click Submit.

    Returns:
        Tuple of (applied_count, failed_count).
    """
    applied = 0
    failed = 0
    continuous = limit == 0
    jobs_done = 0
    empty_polls = 0
    port = BASE_CDP_PORT + worker_id
    # The local engine launches its own Playwright browser
    local_engine = config.get_execution_engine() == config.ENGINE_LOCAL_PLAYWRIGHT

    while not _stop_event.is_set():
        if not continuous and jobs_done >= limit:
            break

        update_state(worker_id, status="idle", job_title="", company="",
                     last_action="waiting for job", actions=0)

        job = acquire_job(target_url=target_url, min_score=min_score,
                          worker_id=worker_id)
        if not job:
            if not continuous:
                add_event(f"[W{worker_id}] Queue empty")
                update_state(worker_id, status="done", last_action="queue empty")
                break
            empty_polls += 1
            update_state(worker_id, status="idle",
                         last_action=f"polling ({empty_polls})")
            if empty_polls == 1:
                add_event(f"[W{worker_id}] Queue empty, polling every {POLL_INTERVAL}s...")
            # Use Event.wait for interruptible sleep
            if _stop_event.wait(timeout=POLL_INTERVAL):
                break  # Stop was requested during wait
            continue

        empty_polls = 0

        chrome_proc = None
        try:
            if not local_engine:
                add_event(f"[W{worker_id}] Launching Chrome...")
                chrome_proc = launch_chrome(worker_id, port=port, headless=headless)

            result, duration_ms = run_job(job, port=port, worker_id=worker_id,
                                            model=model, dry_run=dry_run)

            if result == "skipped":
                release_lock(job["url"])
                add_event(f"[W{worker_id}] Skipped: {job_title(job)[:30]}")
                continue
            record_result(job, result, duration_ms)
            if result == "ready" and chrome_proc and not headless:
                # Recorded first, so stopping the run while you're checking loses nothing
                wait_for_review(port, worker_id)  # you check and submit in the open window
            if result == "applied":
                applied += 1
                update_state(worker_id, jobs_applied=applied,
                             jobs_done=applied + failed)
            elif result not in ("manual", "ready"):
                failed += 1
                update_state(worker_id, jobs_failed=failed,
                             jobs_done=applied + failed)

        except KeyboardInterrupt:
            release_lock(job["url"])
            if _stop_event.is_set():
                break
            add_event(f"[W{worker_id}] Job skipped (Ctrl+C)")
            continue
        except Exception as e:
            logger.exception("Worker %d launcher error", worker_id)
            add_event(f"[W{worker_id}] Launcher error: {str(e)[:40]}")
            release_lock(job["url"])
            failed += 1
            update_state(worker_id, jobs_failed=failed)
        finally:
            if chrome_proc:
                cleanup_worker(worker_id, chrome_proc)

        jobs_done += 1
        if target_url:
            break

    update_state(worker_id, status="done", last_action="finished")
    return applied, failed


# ---------------------------------------------------------------------------
# Main entry point (called from cli.py)
# ---------------------------------------------------------------------------

def main(limit: int = 1, target_url: str | None = None,
         min_score: int = 7, headless: bool = False, model: str = "sonnet",
         dry_run: bool = False, continuous: bool = False,
         poll_interval: int = 60, workers: int = 1) -> None:
    """Launch the apply pipeline.

    Args:
        limit: Max jobs to apply to (0 or with continuous=True means run forever).
        target_url: Apply to a specific URL.
        min_score: Minimum fit_score threshold.
        headless: Run Chrome in headless mode.
        model: Claude model name.
        dry_run: Don't click Submit.
        continuous: Run forever, polling for new jobs.
        poll_interval: Seconds between DB polls when queue is empty.
        workers: Number of parallel workers (default 1).
    """
    global POLL_INTERVAL
    POLL_INTERVAL = poll_interval
    _stop_event.clear()

    config.ensure_dirs()
    console = Console()

    local_engine = config.get_execution_engine() == config.ENGINE_LOCAL_PLAYWRIGHT
    if local_engine:
        # One visible browser at a time: each job blocks on a human approval prompt.
        if workers > 1 or headless:
            console.print("[yellow]local_playwright engine: forcing --workers 1 and a visible browser.[/yellow]")
        workers = 1
        headless = False

    if continuous:
        effective_limit = 0
        mode_label = "continuous"
    else:
        effective_limit = limit
        mode_label = f"{limit} jobs"

    # Initialize dashboard for all workers
    for i in range(workers):
        init_worker(i)

    worker_label = f"{workers} worker{'s' if workers > 1 else ''}"
    console.print(f"Launching apply pipeline ({mode_label}, {worker_label}, poll every {POLL_INTERVAL}s)...")
    console.print("[dim]Ctrl+C = skip current job(s) | Ctrl+C x2 = stop[/dim]")

    # Double Ctrl+C handler
    _ctrl_c_count = 0

    def _sigint_handler(sig, frame):
        nonlocal _ctrl_c_count
        _ctrl_c_count += 1
        if _ctrl_c_count == 1:
            console.print("\n[yellow]Skipping current job(s)... (Ctrl+C again to STOP)[/yellow]")
            # Kill all active Claude processes to skip current jobs
            with _claude_lock:
                for wid, cproc in list(_claude_procs.items()):
                    if cproc.poll() is None:
                        _kill_process_tree(cproc.pid)
        else:
            console.print("\n[red bold]STOPPING[/red bold]")
            _stop_event.set()
            with _claude_lock:
                for wid, cproc in list(_claude_procs.items()):
                    if cproc.poll() is None:
                        _kill_process_tree(cproc.pid)
            kill_all_chrome()
            raise KeyboardInterrupt

    signal.signal(signal.SIGINT, _sigint_handler)

    if local_engine:
        # No Live dashboard: it would redraw over the terminal approval prompt.
        try:
            total_applied, total_failed = worker_loop(
                worker_id=0,
                limit=effective_limit,
                target_url=target_url,
                min_score=min_score,
                headless=False,
                model=model,
                dry_run=dry_run,
            )
            console.print(f"\n[bold]Done: {total_applied} applied, {total_failed} failed ($0.000)[/bold]")
            console.print(f"Logs: {config.LOG_DIR}")
        except KeyboardInterrupt:
            pass
        finally:
            _stop_event.set()
        return

    try:
        with Live(render_full(), console=console, refresh_per_second=2) as live:
            # Daemon thread for display refresh only (no business logic)
            _dashboard_running = True

            def _refresh():
                while _dashboard_running:
                    live.update(render_full())
                    time.sleep(0.5)

            refresh_thread = threading.Thread(target=_refresh, daemon=True)
            refresh_thread.start()

            if workers == 1:
                # Single worker — run directly in main thread
                total_applied, total_failed = worker_loop(
                    worker_id=0,
                    limit=effective_limit,
                    target_url=target_url,
                    min_score=min_score,
                    headless=headless,
                    model=model,
                    dry_run=dry_run,
                )
            else:
                # Multi-worker — distribute limit across workers
                if effective_limit:
                    base = effective_limit // workers
                    extra = effective_limit % workers
                    limits = [base + (1 if i < extra else 0)
                              for i in range(workers)]
                else:
                    limits = [0] * workers  # continuous mode

                with ThreadPoolExecutor(max_workers=workers,
                                        thread_name_prefix="apply-worker") as executor:
                    futures = {
                        executor.submit(
                            worker_loop,
                            worker_id=i,
                            limit=limits[i],
                            target_url=target_url,
                            min_score=min_score,
                            headless=headless,
                            model=model,
                            dry_run=dry_run,
                        ): i
                        for i in range(workers)
                    }

                    results: list[tuple[int, int]] = []
                    for future in as_completed(futures):
                        wid = futures[future]
                        try:
                            results.append(future.result())
                        except Exception:
                            logger.exception("Worker %d crashed", wid)
                            results.append((0, 0))

                total_applied = sum(r[0] for r in results)
                total_failed = sum(r[1] for r in results)

            _dashboard_running = False
            refresh_thread.join(timeout=2)
            live.update(render_full())

        totals = get_totals()
        console.print(
            f"\n[bold]Done: {total_applied} applied, {total_failed} failed "
            f"(${totals['cost']:.3f})[/bold]"
        )
        console.print(f"Logs: {config.LOG_DIR}")

    except KeyboardInterrupt:
        pass
    finally:
        _stop_event.set()
        kill_all_chrome()
