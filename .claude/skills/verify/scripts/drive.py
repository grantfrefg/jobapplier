"""Drive the Jobapplier UI like a user and record evidence.

    python .claude/skills/verify/scripts/drive.py RUN JOURNEY [JOURNEY ...]
    python .claude/skills/verify/scripts/drive.py RUN all

RUN is the folder launch.sh printed. Journeys are listed in JOURNEYS below and described in
features/*.md. Each journey clicks through the page (never calls internal JS), then checks the
saved files or API as well as the screen. Evidence goes to verify-evidence/<time>-<journey>/:
before/after screenshots, the browser console, and result.json. Exit code 1 if any check fails.
Nothing here presses buttons that call an AI or job boards (Run, Tailor ticked jobs, Apply).
"""

from __future__ import annotations

import json
import shutil
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[4]


class Journey:
    def __init__(self, name: str, page: Page, run: Path, out: Path):
        self.name, self.page, self.run, self.out = name, page, run, out
        self.data = run / "data"
        self.port = (run / "port").read_text().strip()
        self.checks: list[dict] = []
        self.shot_n = 0
        self.accept_dialogs = False  # confirm() answers: dismissed unless a journey says it clicks OK
        self.expected_http: list[tuple[int, str, str]] = []  # (400, "POST", "/api/...") provoked on purpose

    def shot(self, label: str) -> None:
        self.shot_n += 1
        self.page.screenshot(path=str(self.out / f"{self.shot_n:02d}-{label}.png"), full_page=True)

    def check(self, what: str, ok: bool, seen=None) -> None:
        self.checks.append({"check": what, "ok": bool(ok), "seen": seen})
        print(("  PASS " if ok else "  FAIL ") + what + ("" if ok else f" (saw: {seen!r})"))

    def api(self, path: str):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as r:
            return json.loads(r.read())

    def toast_after(self, action) -> str:
        """Run a UI action and return the message it shows. Any toast still up is hidden first (a toast
        stays 3.5 s, so an earlier save's message would otherwise be read as this one's)."""
        self.page.evaluate("() => { const t = document.querySelector('#toast'); if (t) t.style.display = 'none'; }")
        action()
        self.page.wait_for_selector("#toast", state="visible", timeout=10000)
        return self.page.text_content("#toast") or ""

    def reload(self) -> None:
        """Reload and wait for the page's start-up to finish. Not "networkidle": the page polls every 1.5 s."""
        self.page.reload(wait_until="load")
        self.page.wait_for_selector("#setup-steps button.setup-step")

    def setup_step(self, title: str) -> None:
        """Open a Setup step the way a person does: the step list on the left."""
        self.page.click('button[data-tab="setup"]')
        self.page.click(f'#setup-steps button.setup-step:has-text("{title}")')
        self.page.wait_for_selector(f'.setup-panel.active[data-title="{title}"]')


def is_low(job: dict) -> bool:
    """The page's own rule for hidden jobs (isLow in jobs.js): scored 2 or less, not tailored, applied or queued."""
    score = job.get("fit_score")
    return (score is not None and score <= 2 and not job.get("tailored") and not job.get("applied_at")
            and not job.get("redo_requested"))


# ---------- journeys (one per feature file) ----------

def resume(j: Journey) -> None:
    """features/setup-resume.md: paste resume text, save, survives a reload."""
    j.setup_step("Your resume")
    j.shot("before")
    text = (j.data / "resume.txt").read_text(encoding="utf-8") + "\nVERIFY: Tableau certified analyst, 2026\n"
    j.page.fill("#resume-text", text)
    msg = j.toast_after(lambda: j.page.click("#save-resume"))
    j.check("save shows a success message", "saved" in msg.lower() and "couldn" not in msg.lower(), msg)
    j.shot("after-save")
    saved = (j.data / "resume.txt").read_text(encoding="utf-8")
    j.check("resume.txt on disk has the new line", "VERIFY: Tableau certified analyst" in saved, saved[-80:])
    j.reload()
    j.setup_step("Your resume")
    j.check("the text box still has it after a reload",
            "VERIFY: Tableau certified analyst" in j.page.input_value("#resume-text"))


def profile(j: Journey) -> None:
    """features/setup-profile.md: change the phone number, save, profile.json changes."""
    j.setup_step("Your profile")
    j.shot("before")
    field = '#profile-form [data-path="personal.phone"]'
    j.page.fill(field, "0411 222 333")
    j.check("the step is marked unsaved after an edit",
            j.page.is_visible('#setup-steps button.setup-step:has-text("Your profile") .step-unsaved'))
    msg = j.toast_after(lambda: j.page.click("#save-profile"))
    j.check("save shows 'Profile saved'", "profile saved" in msg.lower(), msg)
    j.shot("after-save")
    saved = json.loads((j.data / "profile.json").read_text(encoding="utf-8"))
    j.check("profile.json has the new phone", saved["personal"]["phone"] == "0411 222 333", saved["personal"]["phone"])
    j.check("the step is no longer marked unsaved",
            not j.page.is_visible('#setup-steps button.setup-step:has-text("Your profile") .step-unsaved'))


def search(j: Journey) -> None:
    """features/job-search.md: student hint, pick the student job type, save, searches.yaml changes."""
    j.setup_step("Job search")
    j.page.select_option("#s-jobtype", "fulltime")
    j.check("a student-visa profile gets the student hint", j.page.is_visible("#s-student-hint"))
    j.shot("hint")
    j.page.click("#s-student-use")
    j.check("'Use it' picks the student type", j.page.input_value("#s-jobtype") == "student",
            j.page.input_value("#s-jobtype"))
    j.page.fill("#s-roles", "Data Analyst, Graduate Data Scientist")
    msg = j.toast_after(lambda: j.page.click("#save-searches"))
    j.check("save shows 'Job search saved'", "job search saved" in msg.lower(), msg)
    j.shot("after-save")
    saved = (j.data / "searches.yaml").read_text(encoding="utf-8")
    j.check("searches.yaml has the student type and both titles",
            'job_type: "student"' in saved and "Graduate Data Scientist" in saved, saved)


def choose(j: Journey) -> None:
    """features/choose-jobs.md: untailored scored jobs listed, 1-2 scores hidden until 'Show them'."""
    j.page.click('button[data-tab="find"]')
    j.page.wait_for_selector("#choose-jobs tr")
    jobs = j.api("/api/jobs?view=choose")
    low = [x for x in jobs if is_low(x)]
    rows = j.page.locator("#choose-jobs tr").count()
    j.shot("hidden")
    j.check("rows = untailored jobs minus the 1-2 scores", rows == len(jobs) - len(low), (rows, len(jobs), len(low)))
    j.check("the note says how many are hidden", f"{len(low)} job" in (j.page.text_content("#choose-low") or ""),
            j.page.text_content("#choose-low"))
    j.page.click("#choose-low a")
    j.page.wait_for_function(f"document.querySelectorAll('#choose-jobs tr').length === {len(jobs)}")
    j.shot("shown")
    j.check("'Show them' lists every untailored job", j.page.locator("#choose-jobs tr").count() == len(jobs))
    j.page.click("#choose-jobs tr:first-child input[type=checkbox]")
    j.check("ticking a job counts it on the Tailor button", "(1)" in (j.page.text_content("#tailor-chosen") or ""),
            j.page.text_content("#tailor-chosen"))


def apply_list(j: Journey) -> None:
    """features/apply-jobs.md: tailored jobs are ready to apply; All jobs hides the 1-2 scores."""
    j.page.click('button[data-tab="apply"]')
    j.page.wait_for_selector("#jobs tr")
    ready = j.api("/api/jobs?view=ready")
    j.shot("ready")
    j.check("Ready to apply lists the tailored jobs", j.page.locator("#jobs tr").count() == len(ready),
            (j.page.locator("#jobs tr").count(), len(ready)))
    j.page.select_option("#job-view", "all")
    j.page.wait_for_function("document.querySelector('#jobs-low') && document.querySelector('#jobs-low').textContent")
    every = j.api("/api/jobs?view=all")
    low = [x for x in every if is_low(x)]
    j.shot("all")
    j.check("All jobs hides the 1-2 scores", j.page.locator("#jobs tr").count() == len(every) - len(low),
            (j.page.locator("#jobs tr").count(), len(every), len(low)))


def look(j: Journey) -> None:
    """features/resume-look.md: changes save at once (no Save button), and Next moves on."""
    j.setup_step("Resume look")
    j.check("the step says what's in use and that it saves by itself",
            "In use:" in (j.page.text_content("#look-saved") or ""), j.page.text_content("#look-saved"))
    j.shot("before")
    msg = j.toast_after(lambda: j.page.select_option("#look-accent", "teal"))
    j.check("changing the colour shows 'Resume look saved'", "resume look saved" in msg.lower(), msg)
    env = (j.data / ".env").read_text(encoding="utf-8")
    j.check(".env has RESUME_ACCENT=teal", "RESUME_ACCENT=teal" in env, env)
    note = j.page.text_content("#look-saved") or ""
    j.check("the note says Saved and the new colour", "Saved" in note and "teal" in note, note)
    j.page.wait_for_function("document.querySelector('#look-preview').contentDocument?.body?.innerText.length > 50")
    name = next(ln.strip() for ln in (j.data / "resume.txt").read_text(encoding="utf-8").splitlines() if ln.strip())
    shown = j.page.frame_locator("#look-preview").locator("body").inner_text()
    j.check("the preview is this account's newest tailored resume, not the sample", name in shown, shown[:80])
    j.shot("after-change")
    j.page.click("#step-next")
    j.page.wait_for_selector('.setup-panel.active[data-title="Optional extras"]', timeout=5000)
    j.check("Next moves to Optional extras",
            j.page.is_visible('.setup-panel.active[data-title="Optional extras"]'))
    j.shot("after-next")


def more_menu(j: Journey) -> None:
    """features/apply-jobs.md (More… menus): cancel a waiting rewrite, mark a job applied."""
    j.page.click('button[data-tab="apply"]')
    j.page.wait_for_selector("#jobs tr")
    waiting = [x for x in j.api("/api/jobs?view=ready") if x.get("redo_requested")]
    j.check("the seed has a job waiting for a rewrite", len(waiting) == 1, len(waiting))
    row = j.page.locator("#jobs tr", has=j.page.locator("option", has_text="Cancel the rewrite"))
    j.shot("before")
    msg = j.toast_after(lambda: row.locator("select.more-menu").select_option(label="Cancel the rewrite"))
    j.check("'Cancel the rewrite' shows 'Rewrite cancelled'", "rewrite cancelled" in msg.lower(), msg)
    still = [x for x in j.api("/api/jobs?view=ready") if x.get("redo_requested")]
    j.check("no job waits for a rewrite any more", not still, still)

    ready = j.api("/api/jobs?view=ready")
    first = j.page.locator("#jobs tr").first
    title = first.locator("td:nth-child(2) a").text_content()
    j.accept_dialogs = True  # "Mark … as applied?" → OK
    msg = j.toast_after(lambda: first.locator("select.more-menu").select_option(label="I applied myself"))
    j.accept_dialogs = False
    j.check("'I applied myself' shows 'Marked as applied'", "marked as applied" in msg.lower(), msg)
    applied = j.api("/api/jobs?view=applied")
    j.check("the job is in the Applied view", any(x["title"] == title for x in applied), [x["title"] for x in applied])
    j.page.wait_for_function(f"document.querySelectorAll('#jobs tr').length === {len(ready) - 1}")
    j.check("Ready to apply has one row fewer", j.page.locator("#jobs tr").count() == len(ready) - 1)
    j.shot("after")


def ai_settings(j: Journey) -> None:
    """features/ai-settings.md: pick the browser engine, change the daily limit, save; .env changes.
    Never presses Test AI or Test browser (the key is fake) or the Claude Code / Codex set-up buttons."""
    j.setup_step("AI and applying")
    j.shot("before")
    j.page.check('input[name="engine"][value="local_playwright"]')
    j.page.click('details[data-provider="gemini"] > summary:has-text("Request limits")')  # collapsed by default
    j.page.fill("#daily-limit", "321")
    msg = j.toast_after(lambda: j.page.click("#save-settings"))
    j.check("save shows 'Settings saved'", "settings saved" in msg.lower(), msg)
    env = (j.data / ".env").read_text(encoding="utf-8")
    j.check(".env has the engine and the limit",
            "EXECUTION_ENGINE=local_playwright" in env and "GEMINI_DAILY_LIMIT=321" in env, env)
    j.check("the header badge names the browser engine",
            "browser" in (j.page.text_content("#engine-badge") or "").lower(), j.page.text_content("#engine-badge"))
    j.check("the saved key is masked, not shown", "verify-key-not-real" not in j.page.input_value("#gemini"),
            j.page.input_value("#gemini"))
    j.shot("after-save")


def skills(j: Journey) -> None:
    """features/setup-skills.md: the skills step saves even while contact details are missing
    (a tester couldn't save it: it demanded her name, email and phone first)."""
    prof = json.loads((j.data / "profile.json").read_text(encoding="utf-8"))
    prof["personal"]["phone"] = ""  # her state: contact details not filled in yet
    (j.data / "profile.json").write_text(json.dumps(prof, indent=2), encoding="utf-8")
    j.reload()
    j.setup_step("Industry and skills")
    box = j.page.locator('#skills-slot input[data-path^="skills_boundary."]').first
    key = (box.get_attribute("data-path") or "").split(".")[1]
    box.fill((box.input_value() + ", Tableau").lstrip(", "))
    j.shot("before-save")
    msg = j.toast_after(lambda: j.page.click('.setup-panel.active .save-profile'))
    j.check("save works and names what's still needed", msg.lower().startswith("saved") and "phone" in msg.lower(), msg)
    saved = json.loads((j.data / "profile.json").read_text(encoding="utf-8"))
    j.check(f"profile.json skills_boundary.{key} has Tableau", "Tableau" in saved["skills_boundary"].get(key, []),
            saved["skills_boundary"].get(key))
    j.shot("after-save")


def extras(j: Journey) -> None:
    """features/optional-extras.md: save a writing sample and a story; both files change."""
    j.setup_step("Optional extras")
    j.page.fill("#writing-sample", "Dear team, I keep reports short and lead with the number that matters.")
    msg = j.toast_after(lambda: j.page.click("#save-writing"))
    j.check("writing sample save shows 'Saved'", msg.strip().lower().startswith("saved"), msg)
    sample_file = j.data / "writing_sample.txt"
    sample = sample_file.read_text(encoding="utf-8") if sample_file.exists() else ""
    j.check("writing_sample.txt has the text", "lead with the number" in sample, sample[:80])
    j.page.click("#add-story")
    story = j.page.locator("#stories .story").last
    story.locator(".story-role").fill("Harbour Analytics (Data Analyst intern)")
    story.locator(".story-answer").fill("Rebuilt the weekly churn report in Python: 4 hours down to 20 minutes.")
    msg = j.toast_after(lambda: j.page.click("#save-stories"))
    j.check("save shows 'Stories saved'", "stories saved" in msg.lower(), msg)
    path = j.data / "stories.json"
    saved = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    j.check("stories.json has the story", any("churn report" in str(x) for x in saved), saved)
    j.reload()
    j.setup_step("Optional extras")
    answers = j.page.locator("#stories .story-answer").evaluate_all("e => e.map(x => x.value)")
    j.check("the story is still listed after a reload", any("churn report" in v for v in answers), answers)
    j.shot("after-reload")


def add_job(j: Journey) -> None:
    """features/add-job.md: add a SEEK job by its link and pasted ad (SEEK pages are never opened)."""
    j.page.click('button[data-tab="find"]')
    j.page.click("#add-job > summary")
    url = "https://www.seek.com.au/job/81234567"
    j.page.fill("#add-url", url)
    j.page.fill("#add-title", "Graduate Data Analyst")
    j.expected_http.append((400, "POST", "/api/jobs/add"))
    msg = j.toast_after(lambda: j.page.click("#add-only"))
    j.check("SEEK without the ad text is refused, naming why", "SEEK" in msg and "paste" in msg.lower(), msg)
    j.page.fill("#add-company", "Harbour Health")
    j.page.fill("#add-text", "Graduate Data Analyst, Harbour Health, Sydney. SQL, Python and Power BI. " * 5)
    j.shot("before-add")
    msg = j.toast_after(lambda: j.page.click("#add-only"))
    j.check("adding shows 'Added' and how to score it", msg.startswith("Added") and "Score" in msg, msg)
    added = [x for x in j.api("/api/jobs?view=all") if x.get("url") == url]
    j.check("the job is in All jobs, from SEEK", len(added) == 1 and added[0].get("site") == "seek",
            added[:1])
    j.check("the form is cleared for the next one", j.page.input_value("#add-url") == "")
    j.shot("after-add")


JOURNEYS = {"ai": ai_settings, "resume": resume, "skills": skills, "profile": profile, "search": search,
            "look": look, "extras": extras, "add": add_job, "choose": choose, "apply": apply_list,
            "more": more_menu}


def launch_browser(p):
    """Playwright's own Chromium, else an installed Chrome/Edge (the app's own finder), else the
    preinstalled cloud-container copy."""
    try:
        return p.chromium.launch()
    except Exception as first:
        from applypilot import config
        for exe in [*config.find_system_browsers(), "/opt/pw-browsers/chromium"]:
            if exe and Path(exe).exists():
                return p.chromium.launch(executable_path=exe)
        raise first


def main() -> int:
    run, names = Path(sys.argv[1]).resolve(), sys.argv[2:]
    if names == ["all"]:
        names = list(JOURNEYS)
    unknown = [n for n in names if n not in JOURNEYS]
    if not names or unknown:
        print(f"usage: drive.py RUN {{{'|'.join(JOURNEYS)}|all}} ...  (unknown: {unknown})")
        return 2
    port = (run / "port").read_text().strip()
    failed = []
    with sync_playwright() as p:
        browser = launch_browser(p)
        for name in names:
            out = ROOT / "verify-evidence" / f"{datetime.now():%Y%m%d-%H%M%S}-{name}"
            out.mkdir(parents=True, exist_ok=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            console: list[str] = []
            page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
            page.on("pageerror", lambda e: console.append(f"pageerror: {e}"))
            page.on("response", lambda r: r.status >= 400
                    and console.append(f"http {r.status}: {r.request.method} {r.url}"))
            j = Journey(name, page, run, out)
            page.on("dialog", lambda d, j=j: (console.append(f"dialog: {d.message}"),
                                               d.accept() if j.accept_dialogs else d.dismiss()))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            print(f"{name}:")
            started = time.time()
            try:
                JOURNEYS[name](j)
            except Exception as e:  # a missing element or timeout is a failed journey, with a picture
                j.check(f"journey ran to the end ({type(e).__name__})", False, str(e).splitlines()[0])
                j.shot("error")
            # "error: Failed to load resource" repeats an http line without its URL
            expected = [(f"http {code}: {method} ", path) for code, method, path in j.expected_http]
            errors = [c for c in console if c.startswith(("pageerror", "http "))
                      and not any(c.startswith(head) and path in c for head, path in expected)]
            j.check("no page errors in the console", not errors, errors)
            (out / "console.txt").write_text("\n".join(console), encoding="utf-8")
            ok = all(c["ok"] for c in j.checks)
            (out / "result.json").write_text(json.dumps(
                {"journey": name, "ok": ok, "seconds": round(time.time() - started, 1), "checks": j.checks},
                indent=2), encoding="utf-8")
            shutil.copy(run / "ui.log", out / "ui.log")
            print(f"  {'OK' if ok else 'FAILED'}: evidence in {out.relative_to(ROOT)}")
            if not ok:
                failed.append(name)
            page.close()
        browser.close()
    print("all journeys passed" if not failed else f"FAILED: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
