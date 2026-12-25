"""Tests for the local web UI (applypilot ui)."""

import json
import os
import sys
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from applypilot import config, database  # noqa: E402
from applypilot.apply import local_engine as le  # noqa: E402

from test_local_engine import FORM_HTML, PROFILE, RESUME, _fake_gemini  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    for name, value in {
        "APP_DIR": tmp_path, "ENV_PATH": tmp_path / ".env", "PROFILE_PATH": tmp_path / "profile.json",
        "RESUME_PATH": tmp_path / "resume.txt", "RESUME_PDF_PATH": tmp_path / "resume.pdf",
        "SEARCH_CONFIG_PATH": tmp_path / "searches.yaml", "DB_PATH": tmp_path / "test.db",
        "TAILORED_DIR": tmp_path / "tailored", "COVER_LETTER_DIR": tmp_path / "covers",
        "LOG_DIR": tmp_path / "logs", "CHROME_WORKER_DIR": tmp_path / "cw",
        "APPLY_WORKER_DIR": tmp_path / "aw", "LOCAL_BROWSER_PROFILE_DIR": tmp_path / "browser",
    }.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test.db")
    for key in ("EXECUTION_ENGINE", "GEMINI_API_KEY", "LLM_MODEL", "OPENAI_API_KEY", "LLM_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(config, "load_env", lambda: None)  # don't read the developer's real .env

    from applypilot.ui.server import create_app
    with TestClient(create_app(), base_url="http://localhost") as c:
        yield c
    database.close_connection(tmp_path / "test.db")


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "Jobapplier" in r.text


def test_settings_roundtrip_masks_secrets(client):
    r = client.post("/api/settings", json={"EXECUTION_ENGINE": "local_playwright",
                                           "GEMINI_API_KEY": "AIza-test-key-1234", "LLM_MODEL": ""})
    body = r.json()
    assert body["EXECUTION_ENGINE"] == "local_playwright"
    assert body["GEMINI_API_KEY"] == {"set": True, "hint": "…1234"}
    assert "AIza" not in r.text
    assert os.environ["EXECUTION_ENGINE"] == "local_playwright"
    assert "GEMINI_API_KEY=AIza-test-key-1234" in config.ENV_PATH.read_text()

    # Blank secret keeps the saved one; explicit clear removes it
    client.post("/api/settings", json={"GEMINI_API_KEY": ""})
    assert client.get("/api/settings").json()["GEMINI_API_KEY"]["set"] is True
    client.post("/api/settings", json={"clear": ["GEMINI_API_KEY"]})
    assert client.get("/api/settings").json()["GEMINI_API_KEY"]["set"] is False

    assert client.post("/api/settings", json={"EXECUTION_ENGINE": "nope"}).status_code == 400
    assert client.get("/api/status").json()["engine"] == "local_playwright"


def test_profile_resume_searches(client):
    template = client.get("/api/profile").json()
    assert template["exists"] is False and "personal" in template["profile"]
    # Without name, email and phone it still saves (Setup's skills step saves before Your profile), says
    # what's missing, doesn't count as done, and applying waits for them
    partial = client.post("/api/profile", json={"personal": {"full_name": ""},
                                                "skills_boundary": {"tools": ["Excel"]}})
    assert partial.status_code == 200 and partial.json()["contact_missing"] == ["name", "email", "phone"]
    assert client.get("/api/status").json()["checks"]["profile"] is False
    refused = client.post("/api/apply", json={"url": "https://jobs.example/1"})
    assert refused.status_code == 400 and "name, email, phone" in refused.json()["detail"]
    saved = client.post("/api/profile", json=PROFILE).json()
    assert saved["exists"] and saved["profile"]["personal"]["full_name"] == "Jane Quinn Doe"
    # Missing template keys are filled in for the form
    assert "eeo_voluntary" in saved["profile"]
    # A salary minimum above the expected salary is refused, with the reason
    mixed = {**PROFILE, "compensation": {"salary_expectation": "100000", "salary_range_min": "120000"}}
    r = client.post("/api/profile", json=mixed)
    assert r.status_code == 400 and "minimum is more than your expected salary" in r.json()["detail"]

    r = client.post("/api/resume", data={"text": RESUME},
                    files={"pdf": ("cv.pdf", b"%PDF-1.4 x", "application/pdf")})
    assert r.json() == {"text": RESUME.strip() + "\n", "has_pdf": True, "has_docx": False, "has_style": False,
                        "text_from": "", "text_missing": False}  # text was pasted, so none is read from the PDF
    assert client.post("/api/resume", files={"pdf": ("x.pdf", b"nope", "application/pdf")}).status_code == 400

    s = client.post("/api/searches", json={"location": "Sydney, NSW", "country": "australia",
                                           "include_remote": True, "roles": ["Data Analyst", " "]}).json()
    assert s["simple"] == {"location": "Sydney, NSW", "country": "australia", "include_remote": True,
                           "exclude_titles": [], "roles": ["Data Analyst"], "job_type": ""}
    s = client.post("/api/searches", json={"location": "Sydney, NSW", "roles": ["Data Analyst"],
                                           "job_type": "contract"}).json()
    assert s["simple"]["job_type"] == "contract" and 'job_type: "contract"' in s["yaml"]
    assert client.post("/api/searches", json={"location": "Sydney", "roles": ["x"],
                                              "job_type": "gig"}).status_code == 400
    s = client.post("/api/searches", json={"location": "Sydney, NSW", "roles": ["Data Analyst"],
                                           "job_type": "student"}).json()
    assert s["simple"]["job_type"] == "student" and s["student_visa"] is False
    s = client.post("/api/searches", json={"location": "Sydney, NSW", "roles": ["Data Analyst"],
                                           "exclude_titles": "intern, Senior Director,"}).json()
    assert s["simple"]["exclude_titles"] == ["intern", "Senior Director"]
    assert client.post("/api/searches", json={"location": "", "roles": ["x"]}).status_code == 400
    assert client.post("/api/searches", json={"yaml": "queries: [oops"}).status_code == 400

    checks = client.get("/api/status").json()["checks"]
    assert checks["profile"] and checks["resume_txt"] and checks["resume_pdf"] and checks["searches"]


def test_pipeline_runs_subprocess(client):
    client.post("/api/pipeline", json={"stages": ["bogus-is-dropped", "pdf"]})
    for _ in range(600):  # cold Python start on Windows CI can take a while
        state = client.get("/api/pipeline").json()
        if not state["running"]:
            break
        time.sleep(0.1)
    assert not state["running"], state
    assert state["log"][0] == "$ applypilot run pdf --min-score 7"
    assert state["returncode"] is not None  # never "finished" without an exit code


def _seed_job(tmp_path, url):
    tailored = tmp_path / "tailored"
    tailored.mkdir(exist_ok=True)
    resume = tailored / "acme.txt"
    resume.write_text(RESUME)
    resume.with_suffix(".pdf").write_bytes(b"%PDF-1.4 fake")
    conn = database.get_connection()
    conn.execute("""INSERT INTO jobs (url, title, site, location, fit_score, application_url,
                    tailored_resume_path) VALUES (?, 'Engineer', 'Acme', 'Sydney', 9, ?, ?)""",
                 (url, url, str(resume)))
    conn.commit()


def test_jobs_listing_and_files(client, tmp_path):
    _seed_job(tmp_path, "https://example.com/job/1")
    jobs = client.get("/api/jobs?view=ready").json()
    assert [j["title"] for j in jobs] == ["Engineer"] and jobs[0]["tailored"] == 1
    r = client.get("/api/jobs/file", params={"url": "https://example.com/job/1", "kind": "resume"})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert client.get("/api/jobs?view=applied").json() == []


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="headed browser needs a display (use xvfb-run)")
def test_apply_through_web_gate(client, tmp_path, monkeypatch):
    form = tmp_path / "form.html"
    form.write_text(FORM_HTML)
    url = form.as_uri()
    _seed_job(tmp_path, url)
    client.post("/api/profile", json=PROFILE)
    client.post("/api/settings", json={"EXECUTION_ENGINE": "local_playwright", "GEMINI_API_KEY": "k-12345678"})
    prompts: list[str] = []
    monkeypatch.setattr(le, "_call_ai", _fake_gemini(prompts))

    # Nothing to approve yet
    assert client.post("/api/apply/decision", json={"decision": "applied"}).status_code == 409

    assert client.post("/api/apply", json={"url": url}).json()["mode"] == "local"

    def wait_for(state):
        for _ in range(300):
            s = client.get("/api/apply").json()
            if s["state"] == state:
                return s
            assert s["state"] != "error", s["message"]
            time.sleep(0.1)
        raise AssertionError(f"never reached {state}: {s}")

    s = wait_for("waiting")
    assert s["job"]["title"] == "Engineer"
    # The files to upload by hand, in a visible folder holding only this job's documents
    assert [f["name"] for f in s["files"]] == ["Jane_Quinn_Doe_Resume.pdf"]
    assert s["files"][0]["path"].startswith(s["upload_dir"])
    assert client.post("/api/apply", json={"url": url}).status_code == 409  # one at a time

    # Re-scan goes back to filling, then waits again
    client.post("/api/apply/decision", json={"decision": "rescan"})
    wait_for("waiting")
    assert len(prompts) == 2  # step 2, then step 2 again (step 1 is all standard fields: no AI)

    client.post("/api/apply/decision", json={"decision": "applied"})
    s = wait_for("done")
    assert s["result"] == "applied"

    row = database.get_connection().execute(
        "SELECT apply_status, applied_at FROM jobs WHERE url = ?", (url,)).fetchone()
    assert row["apply_status"] == "applied" and row["applied_at"]
    assert client.get("/api/jobs?view=applied").json()[0]["url"] == url
    assert json.dumps(prompts).count("Jane") == 0


def test_launcher_importable_from_worker_thread():
    """The UI first imports launcher from a worker thread; that must not crash."""
    import subprocess
    import sys
    code = (
        "import threading, traceback\n"
        "err = []\n"
        "def go():\n"
        "    try:\n"
        "        import applypilot.apply.launcher\n"
        "    except Exception:\n"
        "        err.append(traceback.format_exc())\n"
        "t = threading.Thread(target=go); t.start(); t.join()\n"
        "print(err[0] if err else 'OK')\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip().endswith("OK"), out.stdout + out.stderr


def test_duplicate_listing_hidden_and_refused(client, tmp_path):
    _seed_job(tmp_path, "https://linkedin.com/jobs/view/1")
    _seed_job(tmp_path, "https://au.jora.com/job/1")
    conn = database.get_connection()
    conn.execute("UPDATE jobs SET company = 'Acme', site = 'linkedin' WHERE url LIKE '%linkedin%'")
    conn.execute("UPDATE jobs SET company = 'Acme Pty Ltd', site = 'Jora' WHERE url LIKE '%jora%'")
    conn.commit()

    ready = client.get("/api/jobs?view=ready").json()
    assert [j["url"] for j in ready] == ["https://linkedin.com/jobs/view/1"]
    assert ready[0]["also_on"] == "Jora"
    everything = {j["url"]: j for j in client.get("/api/jobs?view=all").json()}
    assert everything["https://au.jora.com/job/1"]["duplicate_site"] == "linkedin"

    client.post("/api/profile", json=PROFILE)
    client.post("/api/settings", json={"EXECUTION_ENGINE": "local_playwright", "GEMINI_API_KEY": "k-12345678"})
    client.post("/api/apply", json={"url": "https://au.jora.com/job/1"})
    for _ in range(50):
        s = client.get("/api/apply").json()
        if s["state"] == "error":
            break
        time.sleep(0.1)
    assert "same role as a listing on linkedin" in s["message"]


def test_ai_key_check(client, monkeypatch):
    import httpx
    from applypilot import llm
    assert client.post("/api/settings/test-ai").status_code == 400  # no key yet
    client.post("/api/settings", json={"GEMINI_API_KEY": "AIza-bad-key-0000"})
    seen = []

    def fake_chat(self, messages, **kw):
        seen.append((self.base_url, self.model, self.api_key))
        if self.api_key.endswith("bad-key-0000"):
            req = httpx.Request("POST", self.base_url)
            raise httpx.HTTPStatusError("400", request=req, response=httpx.Response(
                400, json=[{"error": {"message": "Please pass a valid API key"}}], request=req))
        return "OK"

    monkeypatch.setattr(llm.LLMClient, "chat", fake_chat)
    r = client.post("/api/settings/test-ai")
    assert r.status_code == 400 and "Please pass a valid API key" in r.json()["detail"]
    assert seen[-1][1] == "gemini-3.5-flash-lite"  # same default as the pipeline

    client.post("/api/settings", json={"GEMINI_API_KEY": "AIza-good-key-111", "LLM_MODEL": "gemini-3.5-flash"})
    assert client.post("/api/settings/test-gemini").json() == {  # the old route still works
        "ok": True, "model": "gemini-3.5-flash", "provider": "gemini", "provider_name": "Google Gemini"}

    # A paid key: choosing the provider switches every stage to it, with its own default model
    client.post("/api/settings", json={"LLM_PROVIDER": "openai", "OPENAI_API_KEY": "sk-good-1234567"})
    r = client.post("/api/settings/test-ai").json()
    assert (r["provider"], r["model"]) == ("openai", "gpt-5-mini")  # not the Gemini model name
    assert seen[-1][0] == "https://api.openai.com/v1"
    status = client.get("/api/status").json()
    assert status["provider"] == "openai" and status["budget"] is None  # no Gemini daily budget for paid keys
    assert client.post("/api/settings", json={"LLM_PROVIDER": "nonsense"}).status_code == 400


def test_job_list_links_to_listing_when_no_application_link(client, tmp_path):
    """Regression: a stored 'None' link made the job title open /None on the UI ({"detail":"Not Found"})."""
    _seed_job(tmp_path, "https://linkedin.com/jobs/view/1")
    database.get_connection().execute(
        "UPDATE jobs SET application_url = 'None' WHERE url = 'https://linkedin.com/jobs/view/1'")
    jobs = client.get("/api/jobs?view=all").json()
    assert jobs[0]["link"] == "https://linkedin.com/jobs/view/1"


def test_saved_answers_list_and_delete(client):
    from applypilot.apply.answers import save_answer
    conn = database.get_connection()
    save_answer(conn, "Notice period", "2 weeks", "user")
    save_answer(conn, "Expected salary", "110000", "ai")
    rows = client.get("/api/answers").json()
    assert [(r["question"], r["source"]) for r in rows] == [("Notice period", "user"), ("Expected salary", "ai")]
    client.post("/api/answers/delete", json={"question_key": "notice period"})
    assert [r["question"] for r in client.get("/api/answers").json()] == ["Expected salary"]


def test_status_shows_gemini_budget(client, monkeypatch):
    from applypilot import budget
    assert client.get("/api/status").json()["budget"] is None  # no Gemini key yet
    client.post("/api/settings", json={"GEMINI_API_KEY": "k-12345678", "GEMINI_DAILY_LIMIT": "200"})
    monkeypatch.setenv("GEMINI_API_KEY", "k-12345678")
    monkeypatch.setenv("GEMINI_DAILY_LIMIT", "200")
    budget.record(config.get_local_engine_model(), 20)
    b = client.get("/api/status").json()["budget"]
    assert (b["used"], b["limit"], b["left"], b["pipeline_left"]) == (20, 200, 180, 130)
    assert client.post("/api/settings", json={"GEMINI_DAILY_LIMIT": "lots"}).status_code == 400


def test_redo_marks_and_starts_rewriting(client, tmp_path, monkeypatch):
    _seed_job(tmp_path, "https://example.com/job/1")
    started = []
    from applypilot.ui import server
    monkeypatch.setattr(server.SubprocessTask, "start", lambda self, label, args, **kw: started.append(args))
    r = client.post("/api/jobs/redo", json={"url": "https://example.com/job/1"})
    assert r.status_code == 200 and r.json()["marked"] == 1
    assert started == [["redo", "--pending"]]  # only the marked jobs, whatever their score
    [job] = client.get("/api/jobs?view=ready").json()  # still ready: old documents kept until replaced
    assert job["redo_requested"] == 1
    # Try again / Redo use the Strictness picked on Find jobs
    client.post("/api/jobs/redo", json={"url": "https://example.com/job/1", "validation": "lenient"})
    assert started[-1] == ["redo", "--pending", "--validation", "lenient"]


def test_quick_view_and_locate(client, tmp_path, monkeypatch):
    _seed_job(tmp_path, "https://example.com/job/1")
    _seed_job(tmp_path, "https://example.com/job/2")
    conn = database.get_connection()
    conn.execute("UPDATE jobs SET apply_site = 'greenhouse', apply_site_name = 'Greenhouse', apply_account = 'no' "
                 "WHERE url LIKE '%/1'")
    conn.execute("UPDATE jobs SET apply_site = 'workday', apply_site_name = 'Workday', apply_account = 'yes' "
                 "WHERE url LIKE '%/2'")
    conn.commit()
    quick = client.get("/api/jobs?view=ready&quick=true").json()
    assert [j["url"] for j in quick] == ["https://example.com/job/1"]
    assert quick[0]["apply_site_name"] == "Greenhouse" and quick[0]["apply_account"] == "no"
    assert len(client.get("/api/jobs?view=ready").json()) == 2

    started = []
    from applypilot.ui import server
    monkeypatch.setattr(server.SubprocessTask, "start", lambda self, label, args, **kw: started.append((label, args)))
    assert client.post("/api/jobs/locate", json={"min_score": 8}).status_code == 200
    assert started == [("Check where to apply", ["locate", "--min-score", "8"])]


def test_profile_choices_are_drop_downs_and_old_wording_is_mapped(client):
    from applypilot import profile_options as po
    profile = {"personal": {"full_name": "Jane Doe", "email": "j@x.com", "phone": "0412 345 678",
                            "province_state": "New South Wales"},
               "work_authorization": {"legally_authorized_to_work": True, "require_sponsorship": "false",
                                      "work_permit_type": "citizen", "security_clearance": "None"},
               "experience": {"education_level": "Masters"},
               "eeo_voluntary": {"gender": "Decline to self-identify"}}
    assert client.post("/api/profile", json=profile).status_code == 200
    data = client.get("/api/profile").json()
    p = data["profile"]
    assert (p["personal"]["province_state"], p["work_authorization"]["legally_authorized_to_work"],
            p["work_authorization"]["require_sponsorship"], p["work_authorization"]["work_permit_type"],
            p["work_authorization"]["security_clearance"], p["experience"]["education_level"],
            p["eeo_voluntary"]["gender"]) == ("NSW", "Yes", "No", "Australian citizen", "", "Master's degree",
                                             "Prefer not to say")
    assert {o["label"] for o in data["options"]["work_authorization.security_clearance"]} >= {"None", "NV1"}
    assert "experience.years_of_experience_total" in data["numbers"]
    # Saved in the canonical wording, and a made-up value is refused
    saved = json.loads(config.PROFILE_PATH.read_text())
    assert saved["work_authorization"]["work_permit_type"] == "Australian citizen"
    bad = {**profile, "work_authorization": {"security_clearance": "Top secret-ish"}}
    r = client.post("/api/profile", json=bad)
    assert r.status_code == 400 and "security clearance" in r.json()["detail"]
    assert po.normalise("availability.notice_period", "Immediate") == "Immediately"


def test_skills_confirmation_round_trip(client):
    profile = {"personal": {"full_name": "Jane Doe", "email": "j@x.com", "phone": "0412 345 678"},
               "skills_boundary": {"tools": ["Git", "CI/CD"]}}
    client.post("/api/profile", json={**profile, "skills_confirmed": True})
    data = client.get("/api/profile").json()
    assert data["skills_confirmed"] is True and "skills_confirmed" not in data["profile"]
    assert json.loads(config.PROFILE_PATH.read_text())["skills_confirmed"] is True
    client.post("/api/profile", json=profile)  # unticked
    assert client.get("/api/profile").json()["skills_confirmed"] is False


def test_template_examples_are_never_saved_or_used(client):
    from applypilot import config
    leftover = {**PROFILE, "personal": {**PROFILE["personal"], "city": "Your City"},
                "resume_facts": {"preserved_companies": ["Company A"]}}
    r = client.post("/api/profile", json=leftover)
    assert r.status_code == 400 and "city" in r.json()["detail"] and "preserved companies" in r.json()["detail"]
    # A profile saved before this check: the examples are blanked when it's used
    config.PROFILE_PATH.write_text(json.dumps(leftover))
    used = config.load_profile()
    assert used["personal"]["city"] == "" and used["resume_facts"]["preserved_companies"] == []
    assert used["personal"]["full_name"] == PROFILE["personal"]["full_name"]


def test_mark_applied_for_jobs_applied_to_outside_the_app(client, tmp_path):
    _seed_job(tmp_path, "https://example.com/job/1")
    assert client.post("/api/jobs/mark-applied", json={"url": "https://example.com/nope"}).status_code == 404
    assert client.post("/api/jobs/mark-applied", json={"url": "https://example.com/job/1"}).json() == {"ok": True}
    assert client.get("/api/jobs?view=ready").json() == []
    assert [j["url"] for j in client.get("/api/jobs?view=applied").json()] == ["https://example.com/job/1"]


def test_own_documents_through_the_api(client, tmp_path):
    from test_own_docs import make_docx
    _seed_job(tmp_path, "https://example.com/job/1")
    url = "https://example.com/job/1"
    bad = client.post("/api/jobs/own-document", data={"url": url, "kind": "resume"},
                      files={"file": ("cv.doc", b"\xd0\xcf", "application/msword")})
    assert bad.status_code == 400 and ".docx" in bad.json()["detail"]
    r = client.post("/api/jobs/own-document", data={"url": url, "kind": "resume"},
                    files={"file": ("My CV.docx", make_docx("Jane Doe\nEngineer"), "application/octet-stream")})
    assert r.json() == {"ok": True}
    [job] = client.get("/api/jobs?view=ready").json()
    assert job["own_resume"] == 1 and job["tailored"] == 1 and job["own_cover"] == 0
    f = client.get("/api/jobs/file", params={"url": url, "kind": "resume"})
    assert f.headers["content-type"].startswith("application/vnd.openxmlformats") and f.content.startswith(b"PK")
    assert client.post("/api/jobs/own-document/clear", json={"url": url, "kind": "resume"}).json() == {"ok": True}
    [job] = client.get("/api/jobs?view=ready").json()
    assert job["own_resume"] == 0
    assert client.get("/api/jobs/file", params={"url": url, "kind": "resume"}).content.startswith(b"%PDF")


def _seed_scored(url, score, reason="Good match"):
    conn = database.get_connection()
    conn.execute("""INSERT INTO jobs (url, title, site, location, fit_score, score_reasoning, full_description,
                    application_url) VALUES (?, 'Analyst', 'linkedin', 'Sydney', ?, ?, 'Python SQL', ?)""",
                 (url, score, reason, url))
    conn.commit()


def test_choose_which_jobs_get_tailored(client, tmp_path, monkeypatch):
    _seed_job(tmp_path, "https://example.com/tailored")  # already has documents: not offered
    _seed_scored("https://example.com/good", 8)
    _seed_scored("https://example.com/low", 4, "Too senior")
    _seed_scored("https://example.com/meh", 6)
    started = []
    from applypilot.ui import server
    monkeypatch.setattr(server.SubprocessTask, "start", lambda self, label, args, **kw: started.append(args))

    jobs = client.get("/api/jobs?view=choose").json()
    assert [j["url"].rsplit("/", 1)[1] for j in jobs] == ["good", "meh", "low"]
    assert jobs[2]["score_reason"] == "Too senior"
    # The reason is sent whole, apart from the matched must-haves (stored on the first line)
    long_reason = "Strong match on Python and SQL. " * 30
    database.get_connection().execute("UPDATE jobs SET score_reasoning = ? WHERE url = ?",
                                      ("Python, SQL\n" + long_reason, "https://example.com/good"))
    database.get_connection().commit()
    good = next(j for j in client.get("/api/jobs?view=choose").json() if j["url"].endswith("/good"))
    assert good["score_reason"] == long_reason.strip() and good["score_keywords"] == "Python, SQL"

    # Only the ticked jobs are marked and written, whatever their score
    r = client.post("/api/jobs/tailor", json={"urls": ["https://example.com/low"], "validation": "lenient"})
    assert r.status_code == 200 and r.json()["marked"] == 1
    assert started == [["redo", "--pending", "--validation", "lenient"]]
    marked = {row[0] for row in database.get_connection().execute("SELECT url FROM jobs WHERE redo_requested = 1")}
    assert marked == {"https://example.com/low"}
    assert client.post("/api/jobs/tailor", json={"urls": []}).status_code == 400

    # Skipped jobs leave the list and automatic tailoring, and can be put back
    client.post("/api/jobs/skip", json={"urls": ["https://example.com/good"]})
    assert "https://example.com/good" not in {j["url"] for j in client.get("/api/jobs?view=choose").json()}
    assert [j["url"] for j in client.get("/api/jobs?view=skipped").json()] == ["https://example.com/good"]
    pending = {j["url"] for j in database.get_jobs_by_stage(database.get_connection(), "pending_tailor", min_score=5)}
    assert pending == {"https://example.com/meh"}
    client.post("/api/jobs/skip", json={"urls": ["https://example.com/good"], "skip": False})
    assert client.get("/api/jobs?view=skipped").json() == []


def test_choosing_a_skipped_job_unskips_it(client):
    _seed_scored("https://example.com/good", 8)
    conn = database.get_connection()
    database.skip_tailoring(conn, ["https://example.com/good"])
    assert database.choose_for_tailoring(conn, ["https://example.com/good"]) == 1
    row = conn.execute("SELECT tailor_skipped, redo_requested FROM jobs").fetchone()
    assert tuple(row) == (0, 1)


def test_run_a_step_again(client, tmp_path, monkeypatch):
    _seed_job(tmp_path, "https://example.com/job/1")
    _seed_scored("https://example.com/low", 4)
    started = []
    from applypilot.ui import server
    monkeypatch.setattr(server.SubprocessTask, "start", lambda self, label, args, **kw: started.append(args))

    # The page asks how many jobs first (steps after scoring: only those at or above the minimum)
    info = client.post("/api/jobs/rerun", json={"step": "review", "min_score": 7, "dry_run": True}).json()
    assert info["count"] == 1 and info["cost"] == "1 request per job" and not started
    assert client.post("/api/jobs/rerun", json={"step": "score", "dry_run": True}).json()["count"] == 1

    client.post("/api/jobs/rerun", json={"step": "score", "url": "https://example.com/low", "validation": "strict"})
    assert started[-1] == ["rerun", "score", "--url", "https://example.com/low", "--validation", "strict"]
    client.post("/api/jobs/rerun", json={"step": "ats", "min_score": 8})
    assert started[-1] == ["rerun", "ats", "--min-score", "8"]
    # Rewriting the documents is marked here, so the list shows it at once
    database.get_connection().execute("UPDATE jobs SET full_description = 'Python' WHERE url LIKE '%/job/1'")
    database.get_connection().commit()
    client.post("/api/jobs/rerun", json={"step": "tailor", "url": "https://example.com/job/1"})
    assert started[-1] == ["redo", "--pending"]
    [job] = client.get("/api/jobs?view=ready").json()
    assert job["redo_requested"] == 1

    assert client.post("/api/jobs/rerun", json={"step": "review", "url": "https://example.com/low"}).status_code == 400
    assert client.post("/api/jobs/rerun", json={"step": "nope"}).status_code == 400


def test_retry_failed_searches(client, monkeypatch):
    from applypilot.discovery import retry
    started = []
    from applypilot.ui import server
    monkeypatch.setattr(server.SubprocessTask, "start", lambda self, label, args, **kw: started.append(args))
    assert client.get("/api/status").json()["discover_failed"] == {"searches": 0, "boards": []}
    assert client.post("/api/jobs/rerun", json={"step": "discover"}).status_code == 400

    retry.save("jobspy", [{"query": "A", "location": "Sydney", "sites": ["linkedin"]}])
    retry.save("smartextract", [{"name": "Jora", "url": "https://au.jora.com/j?q=A", "query": "A"}])
    assert client.get("/api/status").json()["discover_failed"] == {"searches": 2, "boards": ["Jora", "linkedin"]}
    info = client.post("/api/jobs/rerun", json={"step": "discover", "dry_run": True}).json()
    assert info["count"] == 2 and not started
    client.post("/api/jobs/rerun", json={"step": "discover"})
    assert started == [["rerun", "discover"]]


def test_guide_tab_links_all_lead_somewhere(client):
    import re
    html = client.get("/").text
    assert 'data-tab="guide"' in html and 'id="tab-guide"' in html
    guide = html[html.index('id="tab-guide"'):html.index("</section>", html.index('id="tab-guide"'))]
    anchors = re.findall(r'href="#(g-[\w-]+)"', guide)
    assert len(anchors) >= 14 and all(f'id="{a}"' in guide for a in anchors)
    tabs = set(re.findall(r'data-goto="(\w+)"', html))
    assert tabs <= {"setup", "find", "apply", "guide"} and all(f'id="tab-{t}"' in html for t in tabs)
    assert all(f'id="{f}"' in html for f in re.findall(r'data-focus="([\w-]+)"', html))
    # Every Setup card is closed (an unclosed one nested the next cards inside it)
    setup = html[html.index('id="tab-setup"'):html.index('id="tab-find"')]
    assert len(re.findall(r"<div\b", setup)) == setup.count("</div>")


def test_tailoring_style_writing_sample_reads_human_and_edit(client, tmp_path, monkeypatch):
    # Tailoring style is a saved setting; anything but full / light is refused
    assert client.post("/api/settings", json={"TAILOR_STYLE": "light"}).json()["TAILOR_STYLE"] == "light"
    assert os.environ["TAILOR_STYLE"] == "light"
    assert client.post("/api/settings", json={"TAILOR_STYLE": "loud"}).status_code == 400
    client.post("/api/settings", json={"TAILOR_STYLE": ""})

    # Your writing: saved, read back, cleared
    assert client.post("/api/writing-sample", json={"text": "Hi Sam, short and plain."}).json()["text"] == \
        "Hi Sam, short and plain."
    assert client.post("/api/writing-sample", json={"text": ""}).json()["text"] == ""

    # The job list carries the reads-human report for generated documents
    _seed_job(tmp_path, "https://example.com/job/1")
    resume_txt = tmp_path / "tailored" / "acme.txt"
    resume_txt.write_text(RESUME + "\n- Spearheaded robust synergy — not just code but culture\n", encoding="utf-8")
    [job] = client.get("/api/jobs?view=ready").json()
    assert any("Stock phrases" in i for i in job["human"]["issues"])
    resume_txt.write_bytes(RESUME.encode() + b"\n- Built it \x97 fast\n")  # Windows-1252, not UTF-8
    [job] = client.get("/api/jobs?view=ready").json()
    assert job["human"] is None
    resume_txt.write_text(RESUME, encoding="utf-8")

    # Edit: the text is saved and the PDF made again; a failed PDF leaves the old documents alone
    from applypilot.scoring import pdf
    made = []
    monkeypatch.setattr(pdf, "convert_to_pdf", lambda path, output_path=None: (
        made.append(path.name), output_path.write_bytes(b"%PDF-1.4 edited")))
    url = "https://example.com/job/1"
    assert client.get("/api/jobs/text", params={"url": url, "kind": "resume"}).json()["text"].startswith(RESUME[:10])
    r = client.post("/api/jobs/text", json={"url": url, "kind": "resume", "text": RESUME})
    assert r.status_code == 200 and made == ["acme.edit.txt"]
    assert resume_txt.read_text(encoding="utf-8").strip() == RESUME.strip()
    assert resume_txt.with_suffix(".pdf").read_bytes() == b"%PDF-1.4 edited"
    assert not (tmp_path / "tailored" / "acme.edit.txt").exists()

    def broken(path, output_path=None):
        raise ValueError("no sections")
    monkeypatch.setattr(pdf, "convert_to_pdf", broken)
    r = client.post("/api/jobs/text", json={"url": url, "kind": "resume", "text": "just one line"})
    assert r.status_code == 400 and resume_txt.read_text(encoding="utf-8").strip() == RESUME.strip()
    assert client.post("/api/jobs/text", json={"url": url, "kind": "cover", "text": "x"}).status_code == 404
    assert client.post("/api/jobs/text", json={"url": url, "kind": "resume", "text": " "}).status_code == 400


def test_resume_look_settings_and_preview(client):
    saved = client.post("/api/settings", json={"RESUME_LAYOUT": "classic", "RESUME_ACCENT": "green",
                                               "RESUME_TAGLINE": "off", "SHOW_WORK_RIGHTS": "never"}).json()
    assert saved["RESUME_LAYOUT"] == "classic" and saved["SHOW_WORK_RIGHTS"] == "never"
    for bad in ({"RESUME_LAYOUT": "fancy"}, {"RESUME_ACCENT": "pink"}, {"SHOW_WORK_RIGHTS": "maybe"}):
        assert client.post("/api/settings", json=bad).status_code == 400
    page = client.get("/api/resume-preview").text  # the sample, as no resume has been tailored yet
    assert "Jane Morgan" in page and "serif" in page and "#2f5d3a" in page and "Australian Citizen" not in page


def test_word_resume_upload(client):
    from pathlib import Path
    word = (Path(__file__).parent / "fixtures" / "word_resume.docx").read_bytes()
    bad = client.post("/api/resume", data={"text": ""}, files={"docx": ("cv.docx", b"%PDF-1.4", "application/pdf")})
    assert bad.status_code == 400 and "Word" in bad.json()["detail"]
    r = client.post("/api/resume", data={"text": ""}, files={"docx": ("cv.docx", word, "application/octet-stream")})
    assert r.json()["has_docx"] is True


def test_stories_api(client):
    r = client.get("/api/stories").json()
    assert r["stories"] == [] and "problem" in r["questions"]
    saved = client.post("/api/stories", json={"stories": [
        {"role": "Acme", "question": "problem", "answer": "Fixed the weekly report."}]}).json()
    assert saved["stories"][0]["answer"] == "Fixed the weekly report."
    assert client.post("/api/stories", json={"stories": "nope"}).status_code == 400


def test_layout_thumbnails_render_each_layout(client):
    classic = client.get("/api/resume-preview?layout=classic&accent=green").text
    assert "serif" in classic and "#2f5d3a" in classic
    modern = client.get("/api/resume-preview?layout=modern&accent=green").text
    style = lambda page: page.split("<style>")[1].split("</style>")[0]  # noqa: E731
    assert style(modern) != style(classic)
    assert client.get("/api/resume-preview?layout=bogus").status_code == 200  # falls back to the saved look


def test_jobs_list_says_each_jobs_type(client):
    _seed_scored("https://example.com/perm", 8)
    conn = database.get_connection()
    conn.execute("""INSERT INTO jobs (url, title, site, location, fit_score, full_description, application_url)
                    VALUES ('https://example.com/c', 'Analyst (Contract)', 'linkedin', 'Sydney', 7,
                            'Six month contract, day rate', 'https://example.com/c')""")
    conn.commit()
    kinds = {j["url"].rsplit("/", 1)[1]: j["kind"] for j in client.get("/api/jobs?view=all").json()}
    assert kinds == {"perm": "Not stated", "c": "Contract"}
    assert all("description" not in j for j in client.get("/api/jobs?view=all").json())


# -- the server only answers its own page ------------------------------------

def test_other_sites_cannot_change_anything(client):
    """Any web page can send a form to http://localhost; it must not replace your resume."""
    r = client.post("/api/resume", data={"text": "ATTACKER RESUME"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/api/resume", data={"text": "x"}, headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    r = client.post("/api/resume", data={"text": "x"}, headers={"Origin": "null"})
    assert r.status_code == 403
    assert "ATTACKER" not in client.get("/api/resume").json().get("text", "")


def test_own_page_and_scripts_can_change_things(client):
    r = client.post("/api/resume", data={"text": "My resume"},
                    headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 200
    assert client.post("/api/resume", data={"text": "My resume"}).status_code == 200  # curl: no Origin


def test_unknown_host_names_are_refused(client):
    """A DNS name pointed at 127.0.0.1 (DNS rebinding) mustn't be able to read your data."""
    assert client.get("/api/profile", headers={"Host": "evil.example:8000"}).status_code == 403
    for host in ("localhost:8000", "127.0.0.1:8001", "[::1]:8000"):
        assert client.get("/api/status", headers={"Host": host}).status_code == 200


def test_allowed_hosts_setting(client, monkeypatch):
    from applypilot.ui.server import create_app
    monkeypatch.setenv("APPLYPILOT_ALLOWED_HOSTS", "my-space-8000.app.github.dev")
    c = TestClient(create_app(), base_url="https://my-space-8000.app.github.dev")
    assert c.get("/api/status").status_code == 200
    assert TestClient(create_app(extra_hosts=["192.168.1.5"]),
                      base_url="http://192.168.1.5:8000").get("/api/status").status_code == 200


def test_settings_refuse_line_breaks(client, tmp_path):
    """A line break would write extra settings into .env (e.g. switch engine without confirming)."""
    r = client.post("/api/settings", json={"LLM_MODEL": "gemini-x\nEXECUTION_ENGINE=claude\nAGENT_ENGINE_CONFIRMED=1"})
    assert r.status_code == 400
    env = tmp_path / ".env"
    assert not env.exists() or "EXECUTION_ENGINE" not in env.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX")
def test_env_file_is_private(client, tmp_path):
    client.post("/api/settings", json={"LLM_MODEL": "gemini-x"})
    assert (tmp_path / ".env").stat().st_mode & 0o077 == 0


def test_bad_minimum_score_is_a_clear_400(client):
    """A score that isn't a whole number from 0 to 10 used to crash with a 500."""
    bodies = [b'{"min_score": "abc"}', b'{"min_score": null}', b'{"min_score": 11}', b'{"min_score": -1}',
              b'{"min_score": true}', b'{"min_score": 1e999}']
    for body in bodies:
        r = client.post("/api/pipeline", content=body, headers={"Content-Type": "application/json"})
        assert r.status_code == 400 and "Minimum score" in r.json()["detail"], body
    for path in ("/api/jobs/locate", "/api/apply"):
        assert client.post(path, json={"min_score": "x", "url": "https://example.com/j"}).status_code == 400


def test_minimum_score_from_the_page(client, monkeypatch):
    from applypilot.ui import server
    seen = []
    monkeypatch.setattr(server.SubprocessTask, "start", lambda self, label, args, *a, **k: seen.append(args))
    for value in (7, "7", 7.5):
        client.post("/api/pipeline", json={"stages": ["score"], "min_score": value})
    assert [a[a.index("--min-score") + 1] for a in seen] == ["7", "7", "7"]


def test_page_loads_its_script_and_styles(client):
    from applypilot import __version__
    html = client.get("/").text
    assert f"/static/app.js?v={__version__}" in html and f"/static/app.css?v={__version__}" in html
    assert "__VERSION__" not in html
    js = client.get(f"/static/app.js?v={__version__}")
    assert js.status_code == 200 and js.headers["content-type"].startswith("text/javascript")
    assert "async function api(" in js.text
    # The page script is split in four, loaded in order: each is linked and served
    marks = {"app.js": "async function api(", "setup.js": "async function loadSettings(",
             "jobs.js": "async function loadJobs(", "boot.js": "await refreshStatus();"}
    links = [html.index(f"/static/{name}?v={__version__}") for name in marks]
    assert links == sorted(links)
    for name, mark in marks.items():
        assert mark in client.get(f"/static/{name}").text
    assert client.get("/static/app.css").headers["content-type"].startswith("text/css")
    for name in ("index.html", "../server.py", "..%2Fserver.py", "nope.js"):
        assert client.get("/static/" + name).status_code == 404


def test_job_type_in_the_list_uses_the_boards_type(client, tmp_path):
    url = "https://example.com/job/7"
    _seed_job(tmp_path, url)
    assert client.get("/api/jobs?view=ready").json()[0]["kind"] == "Not stated"
    conn = database.get_connection()
    conn.execute("UPDATE jobs SET board_job_type = 'fulltime,contract' WHERE url = ?", (url,))
    conn.commit()
    assert client.get("/api/jobs?view=ready").json()[0]["kind"] == "Contract"


def test_setup_asks_for_the_industry_and_knows_the_old_example_skills(client):
    profile = client.get("/api/profile").json()
    # The pre-0.13.1 engineer's examples: a box holding only these is dropped when the industry changes
    assert {"python", "react", "docker"} <= set(profile["template_skills"])
    assert "Marketing and communications" in profile["skill_layouts"]
    assert client.get("/api/status").json()["industry"] == ""
    from applypilot import profile_options as po
    body = json.loads(json.dumps(profile["profile"]))
    for path in po.placeholder_fields(body):  # clear the template's example values
        section, key = path.split(".", 1)
        body[section][key] = [] if isinstance(body[section][key], list) else ""
    body["skills_confirmed"] = False
    body["personal"] = {**body["personal"], "full_name": "Jo Smith", "email": "jo@example.com",
                        "phone": "0412 000 000"}
    body["experience"] = {**body["experience"], "industry": "Marketing and communications"}
    body["skills_boundary"] = {"platforms_and_tools": ["HubSpot", "Canva"]}
    r = client.post("/api/profile", json=body)
    assert r.status_code == 200, r.text
    assert client.get("/api/status").json()["industry"] == "Marketing and communications"
    # Boxes removed in the form are gone after saving (the profile is written as sent)
    assert r.json()["profile"]["skills_boundary"] == {"platforms_and_tools": ["HubSpot", "Canva"]}


def test_a_flagged_job_shows_its_note_and_can_be_cleared(client, tmp_path):
    url = "https://example.com/job/1"
    _seed_job(tmp_path, url)
    conn = database.get_connection()
    conn.execute("UPDATE jobs SET tailor_status = 'flagged', tailor_issues = ? WHERE url = ?",
                 ("The fact-check found something your resume doesn't support: invented Tableau", url))
    conn.commit()
    [job] = client.get("/api/jobs?view=ready").json()
    assert job["tailored"] and job["tailor_status"] == "flagged" and "Tableau" in job["tailor_issues"]
    assert client.post("/api/jobs/flag-checked", json={"url": url}).json() == {"ok": True}
    [job] = client.get("/api/jobs?view=ready").json()
    assert job["tailor_status"] == "approved" and job["tailor_issues"] is None
    assert client.post("/api/jobs/flag-checked", json={"url": url}).status_code == 404


def test_new_profile_shows_examples_as_hints_and_saves(client):
    """The template's examples (YOUR_PREFERRED_NAME, Company A, 123 Main St...) used to fill a new profile as
    values, and saving refused them until each was deleted by hand. They're now empty boxes with hints."""
    data = client.get("/api/profile").json()
    p = data["profile"]
    assert p["personal"]["preferred_name"] == "" and p["personal"]["address"] == ""
    assert p["resume_facts"]["preserved_companies"] == [] and p["resume_facts"]["preserved_school"] == ""
    assert p["compensation"]["salary_range_min"] == "" and p["personal"]["postal_code"] == ""
    assert data["hints"]["personal.address"] == "123 Main St"
    assert data["hints"]["resume_facts.preserved_companies"] == "Company A, Company B"
    assert "personal.password" not in data["hints"]
    assert data["hints"]["personal.preferred_name"] == "Sam"  # not the template's YOUR_PREFERRED_NAME token
    p["personal"].update(full_name="Sam Taylor", email="sam@example.com", phone="0400 000 000")
    assert client.post("/api/profile", json=p).status_code == 200
    # a saved profile keeps its own numbers
    p["compensation"]["salary_range_min"] = "110000"
    client.post("/api/profile", json=p)
    assert client.get("/api/profile").json()["profile"]["compensation"]["salary_range_min"] == "110000"


@pytest.mark.skipif(sys.platform == "win32", reason="the fake CLI is a shell script")
def test_agent_setup_sign_in_with_buttons(client, tmp_path, monkeypatch):
    """Setup's Sign in starts the CLI's own sign-in and shows its link; status comes from the CLI."""
    fake = tmp_path / "codex"
    state = tmp_path / "signed-in"
    fake.write_text(f"""#!/bin/sh
if [ "$1 $2" = "login status" ]; then
  if [ -f "{state}" ]; then echo "Logged in using ChatGPT"; exit 0; fi
  echo "Not logged in"; exit 1
fi
if [ "$1" = "login" ]; then
  echo "Starting local login server on http://localhost:1455."
  echo "If your browser did not open, navigate to this URL to authenticate:"
  echo "https://auth.openai.com/oauth/authorize?client_id=abc&state=xyz"
  touch "{state}"; sleep 1; exit 0
fi
""")
    fake.chmod(0o755)
    monkeypatch.setattr(config, "agent_cli", lambda name: str(fake) if name == "codex" else None)
    s = client.get("/api/agent-setup").json()
    assert s["codex"]["path"] == str(fake) and s["codex"]["signed_in"] is False
    assert s["claude"]["path"] is None and s["claude"]["signed_in"] is None
    r = client.post("/api/agent-setup/login", json={"cli": "codex"}).json()
    assert r["login"]["running"] is True
    for _ in range(50):
        login = client.get("/api/agent-setup").json()["codex"]["login"]
        if login["url"]:
            break
        time.sleep(0.1)
    assert login["url"].startswith("https://auth.openai.com/oauth/authorize")
    time.sleep(1.2)
    s = client.get("/api/agent-setup").json()
    assert s["codex"]["signed_in"] is True and s["codex"]["login"]["running"] is False
    assert client.post("/api/agent-setup/login", json={"cli": "claude"}).status_code == 400  # not installed
    assert client.post("/api/agent-setup/install", json={"step": "rm -rf"}).status_code == 400


def test_skills_step_needs_some_skills(client):
    """Setup's skills step ticked itself with every skills box empty."""
    p = client.get("/api/profile").json()["profile"]
    p["personal"].update(full_name="Sam Taylor", email="sam@example.com", phone="0400 000 000")
    p["experience"]["industry"] = "Marketing and communications"
    p["skills_boundary"] = {"platforms_and_tools": []}
    client.post("/api/profile", json=p)
    assert client.get("/api/status").json()["skills_listed"] is False
    p["skills_boundary"] = {"platforms_and_tools": ["Google Ads"]}
    client.post("/api/profile", json=p)
    assert client.get("/api/status").json()["skills_listed"] is True


def test_resume_text_is_read_from_an_uploaded_pdf(client, tmp_path):
    """Saving only a PDF said "Resume saved" with the resume text (what the AI reads) still empty."""
    from pathlib import Path
    pdf = (Path(__file__).parent / "fixtures" / "styled_resume.pdf").read_bytes()
    r = client.post("/api/resume", data={"text": ""}, files={"pdf": ("cv.pdf", pdf, "application/pdf")}).json()
    assert r["text_from"] == "your PDF" and len(r["text"].split()) >= 40 and r["text_missing"] is False
    assert client.get("/api/status").json()["checks"]["resume_txt"] is True


def test_a_scanned_pdf_says_the_text_is_still_needed(client, tmp_path):
    import io
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=595, height=842)  # an image-only scan has no text to read either
    buf = io.BytesIO()
    w.write(buf)
    r = client.post("/api/resume", data={"text": ""},
                    files={"pdf": ("scan.pdf", buf.getvalue(), "application/pdf")}).json()
    assert r["text_from"] == "" and r["text_missing"] is True and r["has_pdf"] is True
    # Save with nothing new and still no text: say what's needed rather than "Resume saved"
    empty = client.post("/api/resume", data={"text": ""})
    assert empty.status_code == 400 and "Paste your resume" in empty.json()["detail"]


def test_a_job_left_marked_by_a_stopped_run_can_be_skipped_or_cancelled(client):
    """A run that crashed left jobs marked "Being tailored", and they couldn't be ticked, skipped or changed."""
    conn = database.get_connection()
    for url in ("https://ex.com/a", "https://ex.com/b"):
        conn.execute("INSERT INTO jobs (url, title, fit_score, redo_requested) VALUES (?, 'Analyst', 8, 1)", (url,))
    conn.commit()
    client.post("/api/jobs/skip", json={"urls": ["https://ex.com/a"], "skip": True})
    assert conn.execute("SELECT redo_requested FROM jobs WHERE url = 'https://ex.com/a'").fetchone()[0] == 0
    assert client.post("/api/jobs/cancel-redo", json={"url": "https://ex.com/b"}).json()["cancelled"] == 1
    assert conn.execute("SELECT redo_requested FROM jobs WHERE url = 'https://ex.com/b'").fetchone()[0] == 0


def test_searches_say_when_the_profile_is_on_a_student_visa(client):
    assert client.get("/api/searches").json()["student_visa"] is False
    config.PROFILE_PATH.write_text(json.dumps({"work_authorization": {"work_permit_type": "Student visa"}}),
                                   encoding="utf-8")
    assert client.get("/api/searches").json()["student_visa"] is True


def test_add_a_job_from_its_link(client):
    from applypilot import database
    ad = "Graduate Data Analyst at Harbour Health. " * 10
    seek = "https://www.seek.com.au/job/81234567"
    # SEEK pages are never opened by the app, so its ad text must be pasted
    r = client.post("/api/jobs/add", json={"url": seek, "title": "Graduate Data Analyst"})
    assert r.status_code == 400 and "SEEK" in r.json()["detail"]
    r = client.post("/api/jobs/add", json={"url": seek, "title": " Graduate  Data Analyst ",
                                           "company": "Harbour Health", "description": ad})
    assert r.json() == {"ok": True, "url": seek, "site": "seek", "stages": ["score"]}
    row = dict(database.get_connection().execute("SELECT * FROM jobs WHERE url = ?", (seek,)).fetchone())
    assert row["title"] == "Graduate Data Analyst" and row["full_description"] == ad.strip()
    assert row["detail_scraped_at"] and row["strategy"] == "added_by_hand"  # enrich won't fetch it
    assert client.post("/api/jobs/add", json={"url": seek, "title": "x", "description": ad}).status_code == 409
    # Elsewhere the ad can be read by the Enrich step
    r = client.post("/api/jobs/add", json={"url": "https://careers.example.com/jobs/42", "title": "Analyst"})
    assert r.json()["site"] == "careers.example.com" and r.json()["stages"] == ["enrich", "score"]
    for bad in ({"url": "seek.com.au/job/1", "title": "x"}, {"url": "https://example.com/j", "title": " "}):
        assert client.post("/api/jobs/add", json=bad).status_code == 400


def test_only_runs_that_write_documents_lock_queued_jobs(client, monkeypatch):
    from applypilot.ui import server
    seen = []
    monkeypatch.setattr(server.SubprocessTask, "start",
                        lambda self, label, args, *a, writes=False, **k: seen.append((label, writes)))
    for stages in (["discover"], ["score"], ["tailor"], []):
        client.post("/api/pipeline", json={"stages": stages})
    assert [w for _, w in seen] == [False, False, True, True]  # [] runs every step, tailoring included
