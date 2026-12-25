"""Your own paid AI keys (OpenAI, Anthropic) and the Codex apply engine."""

import os
import stat
import sys
from types import SimpleNamespace

import pytest

from applypilot import config, llm

KEYS = ("LLM_PROVIDER", "LLM_MODEL", "GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "LLM_URL")


@pytest.fixture
def env(monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)

    def set_env(**values):
        for key, value in values.items():
            monkeypatch.setenv(key, value)
    return set_env


def test_provider_follows_the_choice_and_falls_back_to_the_key_you_have(env):
    assert config.get_llm_provider() is None
    env(ANTHROPIC_API_KEY="sk-ant-1")
    assert config.get_llm_provider() == "anthropic" and config.get_llm_model() == "claude-opus-5-5"
    env(GEMINI_API_KEY="AIza-1")
    assert config.get_llm_provider() == "gemini"  # free key first when nothing is chosen
    env(LLM_PROVIDER="anthropic")
    assert config.get_llm_provider() == "anthropic"
    env(LLM_PROVIDER="openai")  # chosen, but no OpenAI key: use what's there
    assert config.get_llm_provider() == "gemini"


def test_model_setting_only_applies_to_its_own_provider(env):
    env(OPENAI_API_KEY="sk-1", LLM_PROVIDER="openai", LLM_MODEL="gemini-3.5-flash")
    assert config.get_llm_model() == "gpt-5-mini"  # a Gemini name is never sent to OpenAI
    env(LLM_MODEL="gpt-5")
    assert config.get_llm_model() == "gpt-5"
    env(ANTHROPIC_API_KEY="sk-ant", LLM_PROVIDER="anthropic", LLM_MODEL="claude-sonnet-5-5")
    assert config.get_llm_model() == "claude-sonnet-5-5"
    assert llm._detect_provider() == ("https://api.anthropic.com", "claude-sonnet-5-5", "sk-ant")


@pytest.mark.parametrize("model, expected", [
    ("gpt-5-mini", {"max_completion_tokens": 9000, "reasoning_effort": "low"}),
    ("o4-mini", {"max_completion_tokens": 9000, "reasoning_effort": "low"}),
    ("gpt-4.1-mini", {"max_completion_tokens": 1000, "temperature": 0.2}),
])
def test_openai_request_fields(model, expected):
    payload = {"model": model, "messages": [], "temperature": 0.2, "max_tokens": 1000}
    llm._openai_params(payload, model)
    assert {k: v for k, v in payload.items() if k not in ("model", "messages")} == expected


class FakeAnthropic:
    """Stands in for the SDK client: records the request, returns a canned reply."""

    def __init__(self, stop_reason="end_turn", text='{"ok": true}'):
        self.sent = None
        reply = SimpleNamespace(stop_reason=stop_reason,
                                content=[SimpleNamespace(type="thinking", thinking=""),
                                         SimpleNamespace(type="text", text=text)])

        def create(**kwargs):
            self.sent = kwargs
            return reply
        self.messages = SimpleNamespace(create=create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=create))

    def close(self):
        pass


def _claude(model, fake):
    pytest.importorskip("anthropic")
    from applypilot.llm_anthropic import ClaudeChat
    chat = ClaudeChat("sk-ant-test", model)
    chat._client = fake
    return chat


def test_claude_request_shape():
    fake = FakeAnthropic()
    chat = _claude("claude-opus-5-5", fake)
    text = chat.chat([{"role": "system", "content": "You score jobs."}, {"role": "user", "content": "Job..."}],
                     max_tokens=300, json_mode=True)
    assert text == '{"ok": true}'  # thinking blocks skipped
    sent = fake.sent
    assert sent["model"] == "claude-opus-5-5" and sent["max_tokens"] == 16000  # room for thinking
    assert sent["system"].startswith("You score jobs.") and "JSON only" in sent["system"]
    assert sent["messages"] == [{"role": "user", "content": "Job..."}]
    assert sent["output_config"] == {"effort": "medium"}
    assert sent["fallbacks"] == "default" and sent["betas"] == ["server-side-fallback-2026-07-01"]
    assert "temperature" not in sent  # sampling parameters are rejected by current models


def test_claude_older_model_and_refusal():
    from applypilot.llm_anthropic import AnthropicError
    fake = FakeAnthropic()
    _claude("claude-haiku-4-5", fake).chat([{"role": "user", "content": "x"}])
    assert "fallbacks" not in fake.sent and "output_config" not in fake.sent
    with pytest.raises(AnthropicError, match="declined"):
        _claude("claude-opus-5-5", FakeAnthropic(stop_reason="refusal")).chat([{"role": "user", "content": "x"}])


def test_llm_client_hands_claude_requests_to_the_sdk(monkeypatch):
    pytest.importorskip("anthropic")
    fake = FakeAnthropic(text="hello")
    client = llm.LLMClient("https://api.anthropic.com", "claude-opus-5-5", "sk-ant-test")
    client._claude._client = fake
    assert client.chat([{"role": "user", "content": "hi"}]) == "hello"


def test_form_ai_uses_the_chosen_provider(env, monkeypatch):
    from applypilot.apply import local_engine as le
    env(ANTHROPIC_API_KEY="sk-ant", LLM_PROVIDER="anthropic")
    sent = {}

    class Client:
        def chat(self, messages, **kw):
            sent.update(messages=messages, **kw)
            return '{"actions": [{"id": "f1", "action": "fill", "value": "{{EMAIL}}"}]}'

    monkeypatch.setattr(llm, "get_client", lambda: Client())
    monkeypatch.setattr(le, "_call_gemini_api", lambda *a: pytest.fail("Gemini isn't the provider"))
    result = le._call_ai("FORM FIELDS: ...", "sk-ant", "claude-opus-5-5")
    assert result["actions"][0]["value"] == "{{EMAIL}}"
    assert sent["messages"][0] == {"role": "system", "content": le._SYSTEM_PROMPT} and sent["json_mode"]


# --- Codex engine -------------------------------------------------------------

def test_codex_command_is_browser_only_and_reads_stdin(tmp_path):
    from applypilot.apply import launcher
    cmd = launcher.codex_command(9222, tmp_path / "last.txt", "gpt-5-codex")
    assert cmd[1] == "exec" and cmd[-1] == "-"
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert "--dangerously-bypass-approvals-and-sandbox" not in cmd
    args = [c for c in cmd if c.startswith("mcp_servers.playwright.args=")][0]
    import tomllib
    value = tomllib.loads("v = " + args.split("=", 1)[1])["v"]  # Codex parses -c values as TOML
    assert "--cdp-endpoint=http://localhost:9222" in value and '"' not in " ".join(cmd[1:])  # no " for .cmd shims
    assert cmd[cmd.index("--model") + 1] == "gpt-5-codex"
    # Codex must wait for the browser tools rather than start without them
    assert "mcp_servers.playwright.required=true" in cmd
    timeout = [c for c in cmd if c.startswith("mcp_servers.playwright.startup_timeout_sec=")][0]
    assert int(timeout.split("=")[1]) >= 60


def _fake_codex(tmp_path, events, last_message):
    """A `codex` on PATH that prints these events and writes the last message."""
    script = tmp_path / "bin" / "codex"
    script.parent.mkdir()
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "sys.stdin.read()\n"
        f"for e in {events!r}: print(json.dumps(e))\n"
        "out = sys.argv[sys.argv.index('--output-last-message') + 1]\n"
        f"open(out, 'w').write({last_message!r})\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script.parent


@pytest.mark.skipif(os.name == "nt", reason="shell-script stand-in for the codex CLI")
@pytest.mark.parametrize("events, last, expected", [
    ([{"type": "thread.started"},
      {"type": "item.started", "item": {"type": "mcp_tool_call", "tool": "browser_navigate",
                                        "arguments": {"url": "https://jobs.example/apply"}}},
      {"type": "item.completed", "item": {"type": "agent_message", "text": "Filled in; stopped at Submit."}}],
     "RESULT:READY", "ready"),
    ([{"type": "error", "message": "Reconnecting... 2/5 (unexpected status 401 Unauthorized)"},
      {"type": "turn.failed", "error": {"message": "unexpected status 401 Unauthorized"}}],
     "", "failed:codex_not_signed_in"),
    # Ran but never touched the browser (its tools didn't start): say so, not "no result"
    ([{"type": "thread.started"},
      {"type": "item.completed", "item": {"type": "agent_message", "text": "The browser is unavailable."}}],
     "The browser is unavailable.", "failed:codex_couldnt_use_the_browser"),
    ([{"type": "item.started", "item": {"type": "mcp_tool_call", "tool": "browser_navigate",
                                        "arguments": {"url": "https://jobs.example/apply"}}},
      {"type": "item.completed", "item": {"type": "mcp_tool_call", "tool": "browser_navigate",
                                          "status": "failed", "error": {"message": "connect ECONNREFUSED"}}}],
     "RESULT:FAILED:page_error", "failed:page_error"),
])
def test_codex_run(tmp_path, monkeypatch, events, last, expected):
    from applypilot.apply import launcher
    monkeypatch.setenv("PATH", str(_fake_codex(tmp_path, events, last)) + os.pathsep + os.environ["PATH"])
    for name, value in {"LOG_DIR": tmp_path, "APPLY_WORKER_DIR": tmp_path / "aw",
                        "PROFILE_PATH": tmp_path / "profile.json"}.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(launcher.prompt_mod, "build_prompt", lambda **kw: "apply please")
    launcher.init_worker(0)
    job = {"url": "https://jobs.example/1", "title": "Engineer", "site": "linkedin"}
    status, _ = launcher._run_codex(job, port=9222, worker_id=0, dry_run=False)
    assert status == expected
    if expected == "ready":
        log = (tmp_path / "worker-0.log").read_text()
        assert ">> navigate https://jobs.example/apply" in log and "Reconnecting" not in log
    if expected == "failed:codex_couldnt_use_the_browser":  # the dashboard keeps the reason, not "no result"
        assert launcher.get_state(0).last_action.startswith("Codex couldn't use the browser")
    if expected == "failed:page_error":
        assert "Browser tool browser_navigate failed: connect ECONNREFUSED" in (tmp_path / "worker-0.log").read_text()


# --- desktop app: Claude Code and Codex are opt-in -------------------------------

def test_agent_clis_are_found_where_installers_put_them(tmp_path, monkeypatch):
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    # npm installs a .cmd shim on Windows; elsewhere it's an executable file
    fake = bin_dir / ("codex.cmd" if os.name == "nt" else "codex")
    fake.write_text("@echo off\n" if os.name == "nt" else "#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setattr(config.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("PATH", "/usr/bin")  # a double-clicked app's bare PATH
    found = config.agent_cli("codex")
    assert found and os.path.normcase(found) == os.path.normcase(str(fake))  # Windows may say .CMD
    assert str(bin_dir) in os.environ["PATH"].split(os.pathsep)


@pytest.fixture
def desktop_client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from applypilot import database
    for name, value in {"APP_DIR": tmp_path, "ENV_PATH": tmp_path / ".env", "DB_PATH": tmp_path / "t.db",
                        "PROFILE_PATH": tmp_path / "profile.json", "LOG_DIR": tmp_path / "logs"}.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "load_env", lambda: None)
    monkeypatch.setenv("APPLYPILOT_DESKTOP", "1")
    monkeypatch.delenv("EXECUTION_ENGINE", raising=False)

    def make():
        from applypilot.ui.server import create_app
        return TestClient(create_app(), base_url="http://localhost")
    yield make
    database.close_connection(tmp_path / "t.db")


def test_desktop_starts_on_the_engine_where_you_submit(desktop_client):
    config.ENV_PATH.write_text("EXECUTION_ENGINE=claude_code\n")  # e.g. copied from .env.example
    client = desktop_client()
    assert client.get("/api/status").json()["engine"] == "local_playwright"  # not confirmed in this app


def test_desktop_agent_engine_needs_confirming_then_sticks(desktop_client):
    client = desktop_client()
    r = client.post("/api/settings", json={"EXECUTION_ENGINE": "codex"})
    assert r.status_code == 400 and "fills in applications by itself" in r.json()["detail"]
    assert client.get("/api/status").json()["engine"] == "local_playwright"
    assert client.post("/api/settings", json={"EXECUTION_ENGINE": "codex", "confirm_agent": True}).status_code == 200
    assert "AGENT_ENGINE_CONFIRMED=1" in config.ENV_PATH.read_text()
    assert desktop_client().get("/api/status").json()["engine"] == "codex"  # after a restart too
    client.post("/api/settings", json={"EXECUTION_ENGINE": "local_playwright"})  # switching back needs no confirm
    assert client.get("/api/status").json()["engine"] == "local_playwright"


def _openai_client(monkeypatch, responses):
    """An OpenAI LLMClient whose HTTP calls return `responses` in turn; records sleeps."""
    import httpx
    calls, sleeps = [], []

    def handler(request):
        calls.append(request)
        return responses[min(len(calls), len(responses)) - 1]
    client = llm.LLMClient("https://api.openai.com/v1", "gpt-5-mini", "sk-test")
    client._client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    return client, calls, sleeps


def test_openai_without_credit_stops_at_once_with_the_reason(monkeypatch, caplog):
    """A new OpenAI key with no credit answers 429 insufficient_quota: not a rate limit to wait out."""
    import httpx

    from applypilot import budget
    body = {"error": {"message": "You exceeded your current quota, please check your plan and billing details.",
                      "type": "insufficient_quota", "code": "insufficient_quota"}}
    client, calls, sleeps = _openai_client(monkeypatch, [httpx.Response(429, json=body)])
    with pytest.raises(budget.BudgetExhausted, match="no credit left") as err:
        client.chat([{"role": "user", "content": "hi"}])
    assert "platform.openai.com/settings/organization/billing" in str(err.value)
    assert len(calls) == 1 and sleeps == []
    assert "Gemini" not in caplog.text


def test_openai_rate_limit_waits_for_its_reset_and_names_openai(monkeypatch, caplog):
    import logging

    import httpx
    limited = httpx.Response(429, headers={"x-ratelimit-reset-requests": "1.5s", "x-ratelimit-reset-tokens": "6m0s"},
                             json={"error": {"message": "Rate limit reached for gpt-5-mini", "type": "requests",
                                             "code": "rate_limit_exceeded"}})
    ok = httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
    client, calls, sleeps = _openai_client(monkeypatch, [limited, ok])
    with caplog.at_level(logging.WARNING):
        assert client.chat([{"role": "user", "content": "hi"}]) == "OK"
    assert sleeps == [60] and len(calls) == 2  # the longer reset (6 minutes), capped at a minute
    assert "OpenAI rate limit (HTTP 429)" in caplog.text and "Gemini" not in caplog.text
    assert llm._duration_seconds("20ms") == 0.02 and llm._duration_seconds("2") == 2.0
    assert llm._duration_seconds("1m30s") == 90 and llm._duration_seconds("soon") is None


# --- Claude Code / Codex never click the final Submit --------------------------------

def test_agent_prompt_stops_before_the_final_submit(monkeypatch, tmp_path):
    from applypilot.apply import prompt as apply_prompt
    profile = {"personal": {"full_name": "Jane Doe", "email": "jane@example.com", "phone": "0412 345 678",
                            "city": "Sydney", "province_state": "NSW", "password": ""},
               "work_authorization": {"legally_authorized_to_work": "Yes", "require_sponsorship": "No"},
               "compensation": {"salary_expectation": "120000", "salary_range_min": "110000"},
               "experience": {}, "availability": {}, "eeo_voluntary": {}}
    monkeypatch.setattr(config, "load_profile", lambda: profile)
    monkeypatch.setattr(config, "load_search_config", lambda: {})
    resume = tmp_path / "r.txt"
    resume.write_text("Jane Doe", encoding="utf-8")
    resume.with_suffix(".pdf").write_bytes(b"%PDF-1.4")
    job = {"url": "https://jobs.example/1", "title": "Engineer", "site": "linkedin", "fit_score": 8,
           "application_url": "https://jobs.example/apply", "tailored_resume_path": str(resume)}
    text = apply_prompt.build_prompt(job=job, tailored_resume="Jane Doe")
    assert "NEVER click the final Submit" in text and "RESULT:READY" in text
    assert "RESULT:APPLIED" not in text and "send_email" not in text  # not even an emailed application
    assert "The Apply button that opens the form" in text  # opening the form is still fine


def test_ready_waits_for_you_then_is_saved_for_later(monkeypatch):
    import io
    import json as json_mod

    from applypilot import database
    from applypilot.apply import launcher
    pages = [[{"type": "page", "url": "https://jobs.example/apply/review"}],
             [{"type": "page", "url": "https://jobs.example/apply/review"}, {"type": "service_worker"}],
             [{"type": "page", "url": "chrome://newtab/"}]]  # you closed the application window
    seen = []

    def urlopen(url, timeout=0):
        seen.append(url)
        return io.BytesIO(json_mod.dumps(pages[min(len(seen), len(pages)) - 1]).encode())
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(launcher._stop_event, "wait", lambda timeout=None: False)
    launcher.wait_for_review(9333)
    assert len(seen) == 3 and seen[0] == "http://127.0.0.1:9333/json"

    def gone(url, timeout=0):
        raise ConnectionRefusedError
    monkeypatch.setattr("urllib.request.urlopen", gone)
    launcher.wait_for_review(9333)  # Chrome quit: returns at once

    conn = database.init_db()
    conn.execute("INSERT INTO jobs (url, title, site) VALUES ('https://jobs.example/1', 'Engineer', 'linkedin')")
    conn.commit()
    launcher.record_result({"url": "https://jobs.example/1"}, "ready", 1000)
    status, note, applied = conn.execute("SELECT apply_status, apply_error, applied_at FROM jobs").fetchone()
    assert status == "manual" and "submit it yourself" in note and applied is None
