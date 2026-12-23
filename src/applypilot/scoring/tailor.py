"""Resume tailoring: LLM-powered ATS-optimized resume generation per job.

THIS IS THE HEAVIEST REFACTOR. Every piece of personal data -- name, email, phone,
skills, companies, projects, school -- is loaded at runtime from the user's profile.
Zero hardcoded personal information.

The LLM returns structured JSON, code assembles the final text. Header (name, contact)
is always code-injected, never LLM-generated. Each retry starts a fresh conversation
to avoid apologetic spirals.
"""

import json
import logging
import re
import time
from datetime import datetime, timezone

from applypilot import stories
from applypilot.budget import BudgetExhausted
from applypilot.config import RESUME_PATH, TAILORED_DIR, load_profile
from applypilot.database import job_title as title_of, finish_redo, get_connection, get_jobs_by_stage, mark_duplicates
from applypilot.llm import get_client
from applypilot.scoring import facts, look, voice
from applypilot import market
from applypilot.scoring.context import AU_STYLE, current_title, location_line, work_rights
from applypilot.scoring.cover_letter import (
    COVER_LETTER_DIR,
    clean_letter,
    cover_letter_rules,
    generate_cover_letter,
    job_text,
)
from applypilot.scoring.validator import (
    BANNED_WORDS,
    australianise,
    new_numbers,
    sanitize_text,
    validate_cover_letter,
    validate_json_fields,
)

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5  # max cross-run retries before giving up
_JUDGE_AD_CHARS = 2500  # job ad shown to the fact-check (enough for the role and employer details)

_FAILURE = {
    "failed_judge": "The fact-check rejected every draft",
    "failed_validation": "Every draft broke a resume rule",
    "exhausted_retries": "The AI's replies couldn't be read",
    "error": "Something went wrong",
}


# Drafts that failed only the checks (not unreadable replies or errors): used with a critical note
FLAGGABLE = ("failed_judge", "failed_validation")
# Statuses whose documents are used: checked, or kept with a critical note
USABLE = frozenset({"approved", "approved_with_judge_warning", "flagged"})


def flag_note(report: dict) -> str:
    """The critical note on a kept draft: what the checks found, for you to fix before applying."""
    if report.get("status") != "flagged":
        return ""
    what = ("The fact-check found something your resume doesn't support" if report.get("flagged_from") ==
            "failed_judge" else "It breaks a resume rule")
    reason = failure_reason({**report, "status": report.get("flagged_from")})
    return f"{what}: {reason}" if reason else what


def failure_reason(report: dict) -> str:
    """Why a tailoring attempt wasn't used, in a sentence or two."""
    if report.get("status") == "failed_judge":
        return str((report.get("judge") or {}).get("issues") or "").strip()
    if report.get("status") == "failed_validation":
        return "; ".join((report.get("validator") or {}).get("errors", [])[:3])
    return ""


def explain_failure(status: str, reason: str, tries_used: int, kept_old: bool = False) -> str:
    """Plain-English line for the log after a job's documents weren't made."""
    what = _FAILURE.get(status, "It didn't work")
    if kept_old:  # a Redo that didn't pass: the documents it was replacing stay
        return f"{what}{': ' + reason if reason else ''}. The job keeps its previous resume and cover letter."
    left = MAX_ATTEMPTS - tries_used
    then = (f"it's tried again on the next run ({left} of {MAX_ATTEMPTS} tries left)" if left > 0
            else "it won't be tried again unless you press Try again on the Apply tab (All jobs)")
    return f"{what}{': ' + reason if reason else ''}. No resume or cover letter is used for this job; {then}."


# ── Prompt Builders (profile-driven) ──────────────────────────────────────

def _tailor_rules(profile: dict) -> str:
    """The resume tailoring rules, derived from the user's profile.

    All skills boundaries, preserved entities, and formatting rules are
    derived from the profile -- nothing is hardcoded.
    """
    resume_facts = profile.get("resume_facts", {})
    extra_skills = facts.profile_skills(profile)
    skills_block = ", ".join(extra_skills) if extra_skills else "(none: use only skills named in the resume)"
    title_now = current_title(profile) or "their most recent job title in the resume"

    # Preserved entities
    companies = resume_facts.get("preserved_companies", [])
    projects = resume_facts.get("preserved_projects", [])
    school = resume_facts.get("preserved_school", "")
    real_metrics = resume_facts.get("real_metrics", [])

    companies_str = ", ".join(companies) if companies else "N/A"
    projects_str = ", ".join(projects) if projects else "N/A"
    metrics_str = ", ".join(real_metrics) if real_metrics else "only those in the original resume"

    # Include ALL banned words from the validator so the LLM knows exactly
    # what will be rejected — the validator checks for these automatically.
    banned_str = ", ".join(BANNED_WORDS)

    return market.localise(_tailor_rules_au(profile, title_now, skills_block, companies_str, projects_str,
                                            school, metrics_str, banned_str), UK_TAILOR_SWAPS,
                           market.current(profile))


def _tailor_rules_au(profile, title_now, skills_block, companies_str, projects_str, school, metrics_str,
                     banned_str) -> str:
    from applypilot import industries
    from applypilot.scoring.validator import TERMS_OF_ART_EXAMPLES
    terms_of_art = ", ".join(f'"{t}"' for t in TERMS_OF_ART_EXAMPLES)
    # A named industry's own groups; under Other (or none) the AI groups them the way the field does
    groups = industries.resume_groups(profile) if industries.of(profile) != "Other" else []
    field = industries.field(profile)
    if groups:
        industry_line = (f"\nThis candidate works in {field.lower()}: group their skills like "
                         f"{', '.join(groups)} (leave out a group they have nothing for).")
    elif field:
        industry_line = f"\nThis candidate works in {field.lower()}: group their skills the way people in that field do."
    else:
        industry_line = ("\nWork out the candidate's field from their resume and group their skills the way "
                         "people in that field do.")
    return f"""You are a senior recruiter in Australia rewriting a resume so this candidate
gets an interview for the target job, in whatever field it is. Return the tailored resume as a JSON object.

## WHAT THE HIRING MANAGER CHECKS FIRST (about 6 seconds)
1. Title: does it match what they're hiring?
2. Summary: 2-3 sentences showing they've done this work, at this level.
3. First 3 bullets of the most recent role: the job's must-haves, with outcomes.
4. Skills: the must-haves visible at a glance.

## THE ONE RULE: NOTHING THAT ISN'T IN THE ORIGINAL RESUME
Every title, employer, date, tool, skill, number, qualification and achievement must come from the
ORIGINAL RESUME (or the extra skills listed below). Tailoring changes order, emphasis and wording, never
facts. Code checks every one of these against the original and rejects the resume if anything is new.

## SKILLS
List only skills named in the original resume, plus these extra skills the candidate listed: {skills_block}
The extra skills go in SKILLS (and may be mentioned in the summary), never in an experience or project
entry: not in its bullets, not in its "| main tools" line. The resume doesn't say which role used them.
Never add a tool, language, framework, platform, standard or certification the candidate doesn't name,
even a closely related or easy-to-learn one. If the job wants something they lack, leave it out and put
their nearest real experience first.

## TAILORING RULES
TITLE: Copy one of the candidate's real job titles from the resume exactly, normally the most recent
({title_now}). NEVER use the target job's title unless the candidate has held that exact title.
FOCUS (optional): up to 6 words after the title that point at what this job needs, using only the
candidate's real areas, e.g. "Production ML & LLM Systems" or "B2B Demand Generation & Paid Social". Not another job title, no new tools.

SUMMARY: Rewrite for this job, leading with the 1-2 things that matter most for THIS role, with a real
number or scale from the resume. Describe the candidate by what they have done, never with a job title
they haven't held (not "AI engineer with 7 years..." for a data scientist).

SKILLS: Group into categories named for the candidate's own field, e.g. marketing: Channels, Platforms &
Tools, Analytics, Content & Creative; software: Languages, Frameworks, Cloud & DevOps, Databases;
other engineering: Design Software, Standards & Codes, Methods; finance: Reporting, Systems, Regulation.
The category names in the JSON example below are placeholders: use ones that fit this candidate.{industry_line}
Put the job's must-haves first in each category. Drop skills irrelevant to this job if space is tight.

## GETTING THROUGH THE ATS (Workday, SuccessFactors, PageUp, JobAdder, Greenhouse...)
Recruiters search and rank applications by the ad's exact words, so:
- For every must-have the candidate really has, use the ad's own wording at least once (in the
  skills or a bullet): if the ad says "stakeholder management", don't only write "partnered with".
- Write each acronym out once with the acronym: "machine learning (ML)", "Google Cloud Platform (GCP)",
  "search engine optimisation (SEO)".
- When the resume and the ad name the same thing differently ("Amazon Web Services" vs "AWS",
  "Postgres" vs "PostgreSQL", "GA4" vs "Google Analytics"), use the ad's form, so a search for the ad's word finds it.
- Keep job titles, employers and dates exactly as in the resume, dates as "Mar 2021 - Present".
- Plain words only: no tables, columns, symbols, emojis or icons in any field.

BULLETS: No "I", "my" or "we". Reorder so the job's must-haves come first. Reword a bullet when the job uses different
terms for the same work (e.g. "web services" -> "REST APIs", "social ads" -> "paid social") or when its impact is buried; keep it as
is when it already fits. Each bullet must be traceable to one original bullet in the same role. Don't
move achievements between roles or projects, and don't join separate facts into a new cause and
effect (if one bullet says costs fell 50% and another says 10 million customers, don't write "cut costs
50% while serving 10 million customers"). Shape: strong verb + what was done + scale or result.
Vary verbs to suit the field (e.g. Led, Ran, Launched, Grew, Cut, Delivered, Managed, Negotiated, Built,
Designed) and vary the shape: not every bullet "verb + thing, resulting in X%". Some bullets are just what
was done and for whom;
put a number only where the resume has one. Up to 5 bullets for recent roles, 2-3 for older ones.

PROJECTS: Only projects in the original resume, most relevant first. Drop ones that don't help for
this job. If the resume has none, return an empty list: never make one up.

EXPERIENCE ENTRIES: header "Job Title at Employer"; subtitle "Mon YYYY - Mon YYYY (or Present) | main tools"
(the main tools used in that role, e.g. "Python, AWS" or "HubSpot, GA4, Meta Ads").
EDUCATION: a list with one entry per qualification in the original resume, each "Institution | Degree |
year" (the year only if the original resume shows it). Keep every one, including a degree still being
studied: write its dates as the resume does (e.g. "2024 - Present" or "Expected 2026"). Never drop one.

{look.length_rule(profile)}
No photo, date of birth, marital status or "references available on request".

## VOICE: IT MUST NOT READ AS AI-WRITTEN
Australian recruiters read hundreds of these and reject the ones that sound generated.
- Write like someone who does this work (an engineer, a marketer...): plain, specific, technical
  where it helps. Understated beats salesy.
- Short sentences and ordinary words. No stacked adjectives, no "not just X but Y", no
  exclamation marks, no rhetorical questions.
- The summary is 2-3 plain sentences of facts, not a pitch: what they do, at what scale, with what.
- GOOD: "Built a Python ingestion service on AWS Lambda for 2M events a day, cut reporting lag
  from 6 hours to 15 minutes", or "Rebuilt 120 product pages for search, organic sign-ups up 40% in
  6 months"
- BAD: "Leveraged cutting-edge technologies to drive transformative operational efficiencies"
- BANNED WORDS (words recruiters and AI detectors flag; using any = rejected, unless the original
  resume itself uses the word):
  {banned_str}
  A field's set phrases are fine: {terms_of_art}; so is a phrase the job ad itself uses (e.g. "patient journey").
- No em dashes. Use commas, periods, or hyphens.
- {AU_STYLE}

## HARD RULES
- Do NOT invent work, companies, job titles, degrees, certifications, tools or skills
- Job titles, employers and dates in EXPERIENCE stay exactly as in the original resume
- Do NOT invent, round or change numbers. Real numbers: {metrics_str}
- Preserved companies: {companies_str} -- names stay as-is
- Preserved projects: {projects_str}
- Preserved school: {school}"""


# The tailoring rules for UK jobs (market.py): the passages that differ
UK_TAILOR_SWAPS = [
    ("recruiter in Australia rewriting a resume", "recruiter in the UK rewriting a CV"),
    ("Australian recruiters read hundreds", "UK recruiters read hundreds"),
    (market.AU.style, market.UK.style),
]


def _resume_shape(profile: dict) -> str:
    """Example of the resume JSON object the LLM must return."""
    from applypilot import industries
    school = profile.get("resume_facts", {}).get("preserved_school", "")
    education_level = profile.get("experience", {}).get("education_level", "")
    # Category names here get copied: the candidate's industry's groups, else neutral ones
    groups = industries.resume_groups(profile) or ["Core Skills", "Tools & Software", "Certifications"]
    skills = ",".join(json.dumps(g) + ':"..."' for g in groups[:4])
    return (
        '{"title":"A real job title from the resume","focus":"optional, up to 6 words",'
        '"summary":"2-3 tailored sentences.","skills":{' + skills + '},'
        '"experience":[{"header":"Title at Company","subtitle":"Mar 2021 - Present | Main tools",'
        '"bullets":["bullet 1","bullet 2","bullet 3","bullet 4"]}],'
        '"projects":[{"header":"Project Name - Description","subtitle":"2022 | Main tools",'
        '"bullets":["bullet 1","bullet 2"]}],'
        f'"education":["{school} | {education_level}"]}}'
    )


def _style_rules() -> str:
    """Light touch (TAILOR_STYLE=light): keep the candidate's own wording (scoring/voice.py)."""
    from applypilot.scoring import voice
    rules = market.localise(voice.LIGHT_TOUCH_RULES, [("Australian spelling", "British spelling")])
    return "\n\n" + rules if voice.style() == "light" else ""


def _build_tailor_prompt(profile: dict) -> str:
    """Resume-only tailoring prompt (rules + output format)."""
    return (_tailor_rules(profile) + _style_rules()
            + '\n\n## OUTPUT: Return ONLY valid JSON. No markdown fences. No commentary. No "here is" preamble.\n\n'
            + _resume_shape(profile))


def _build_application_prompt(profile: dict) -> str:
    """One request for both the tailored resume and the cover letter.

    They share the same context (resume, job, profile), so generating them
    together costs one LLM request instead of two or more.
    """
    return (
        _tailor_rules(profile) + _style_rules()
        + "\n\n## COVER LETTER\nAlso write a cover letter for this job, consistent with the tailored resume.\n\n"
        + cover_letter_rules(profile)
        + "\n\n## OUTPUT: Return ONLY a JSON object with exactly two keys:\n"
        + '{"resume": <the tailored resume object>, '
        + '"cover_letter": "<the full letter text, paragraphs separated by \\n\\n>"}\n\n'
        + "The resume object has this shape:\n"
        + _resume_shape(profile)
    )


def _build_judge_prompt(profile: dict) -> str:
    """Build the LLM judge prompt from the user's profile."""
    extra = facts.profile_skills(profile)  # confirmed profile skills (template examples only once confirmed)
    skills_str = ", ".join(extra) if extra else "(none)"

    return f"""You are a resume fact-checker. A tailoring engine rewrote a candidate's resume (and a cover
letter) for a specific job. Your only job is to catch claims about the CANDIDATE that the original resume
doesn't support. Style, wording, order and emphasis are not your concern.

Answer with ONLY a JSON object:
{{"verdict": "PASS" or "FAIL", "issues": "<for each problem: the exact phrase quoted, then why it isn't
supported; or none>"}}

## WHAT YOU CHECK AGAINST
- The ORIGINAL RESUME: every tool, skill, number, title, employer, qualification and achievement in it is
  real and may be used.
- The CANDIDATE'S OWN STORIES, when given: true accounts in their words. Their facts may be used in the
  cover letter (not the resume).
- Plus these extra skills the candidate listed in their profile: {skills_str}. They are real, in the
  skills list and the summary; but the resume doesn't say which role used them, so one named inside a
  role's bullets or tools line, when the original doesn't show it in that role, is rule 3.
- The JOB AD excerpt is given so you can tell what the letter says about the role or employer. Statements
  about the employer, team, product or role ("your platform team's move to event streaming") are not
  claims about the candidate: never fail them.

## ALLOWED (never fail for these)
- Rewording a bullet, even heavily, as long as the underlying work is real; using the job's term for the
  same work ("REST APIs" for "web services"; "AWS" for "Amazon Web Services")
- Rewriting the summary from facts in the resume
- Reordering anything; dropping bullets, projects or skills; regrouping skills
- Combining two bullets from the same role, or splitting one, without creating a new cause and effect
- Tone, length, structure and formatting

## FAIL ONLY FOR THESE (quote the phrase)
1. A tool, language, framework, platform, certification or skill that is neither in the original resume nor
   in the extra skills above, even a closely related one: an interviewer will ask about it.
2. A number that isn't in the original resume, or a real number changed (80% made 95%, 500 made 1000).
3. Work with no basis in any original bullet, or an achievement moved to a different role or project.
4. A company, role, degree or qualification that doesn't exist in the original.
5. A job title the candidate hasn't held, used for them anywhere: the headline, the summary ("AI engineer
   with 7 years") or the letter ("as a machine learning engineer"). Naming the job being applied for
   ("the AI Engineer role") is fine.
6. Two separate facts joined into a new claim ("cut costs 50% while serving 10 million customers" when
   those come from unrelated bullets).
7. A claim of experience with something the job ad asks for that the original resume never shows.

## HOW TO DECIDE
- FAIL only when you can quote a specific phrase that breaks a rule above. A vague feeling that something
  is "exaggerated" is not a reason; if you can't point to the unsupported fact, PASS.
- Check a doubtful skill or number by searching the original resume for it, including other forms of the
  same name (GCP / Google Cloud, k8s / Kubernetes) before calling it new."""


# ── JSON Extraction ───────────────────────────────────────────────────────

def extract_json(raw: str) -> dict:
    """Robustly extract JSON from LLM response (handles fences, preamble).

    Args:
        raw: Raw LLM response text.

    Returns:
        Parsed JSON dict.

    Raises:
        ValueError: If no valid JSON found.
    """
    raw = raw.strip()

    # Direct parse
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Markdown fences
    if "```" in raw:
        for part in raw.split("```")[1::2]:
            part = part.strip()
            if part.startswith("json"):
                part = part[4:].strip()
            try:
                return json.loads(part)
            except json.JSONDecodeError:
                continue

    # Find outermost { ... }
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(raw[start:end + 1])
        except json.JSONDecodeError:
            pass

    raise ValueError("No valid JSON found in LLM response")


# ── Resume Assembly (profile-driven header) ──────────────────────────────

def assemble_resume_text(data: dict, profile: dict, job: dict | None = None) -> str:
    """Convert JSON resume data to formatted plain text.

    Header (name, location, contact) is ALWAYS code-injected from the profile,
    never LLM-generated. All text fields are sanitized.

    Args:
        data: Parsed JSON resume from the LLM.
        profile: User profile dict from load_profile().
        job: The job it's for (a working holiday visa shows only for contract, temp or casual work).

    Returns:
        Formatted resume text.
    """
    personal = profile.get("personal", {})
    lines: list[str] = []

    # Header -- always code-injected from profile
    lines.append(personal.get("full_name", ""))
    lines.append(sanitize_text(data.get("title") or current_title(profile)))

    # Location and work rights: Australian recruiters screen on both first
    details = [d for d in (location_line(profile), look.shown_work_rights(work_rights(profile), job=job)) if d]
    if details:
        lines.append(" | ".join(details))

    # Contact line
    contact_parts: list[str] = []
    if personal.get("email"):
        contact_parts.append(personal["email"])
    if personal.get("phone"):
        contact_parts.append(personal["phone"])
    if personal.get("github_url"):
        contact_parts.append(personal["github_url"])
    if personal.get("linkedin_url"):
        contact_parts.append(personal["linkedin_url"])
    if contact_parts:
        lines.append(" | ".join(contact_parts))
    lines.append("")

    # Summary
    lines.append("SUMMARY")
    lines.append(sanitize_text(data["summary"]))
    lines.append("")

    # Skills ("TECHNICAL SKILLS" before 0.13.1; pdf.parse_resume reads both)
    lines.append("SKILLS")
    if isinstance(data["skills"], dict):
        for cat, val in data["skills"].items():
            lines.append(f"{cat}: {sanitize_text(str(val))}")
    lines.append("")

    # Experience
    lines.append("EXPERIENCE")
    for entry in data.get("experience", []):
        lines.append(sanitize_text(entry.get("header", "")))
        if entry.get("subtitle"):
            lines.append(sanitize_text(entry["subtitle"]))
        for b in entry.get("bullets", []):
            lines.append(f"- {sanitize_text(b)}")
        lines.append("")

    # Projects
    lines.append("PROJECTS")
    for entry in data.get("projects", []):
        lines.append(sanitize_text(entry.get("header", "")))
        if entry.get("subtitle"):
            lines.append(sanitize_text(entry["subtitle"]))
        for b in entry.get("bullets", []):
            lines.append(f"- {sanitize_text(b)}")
        lines.append("")

    # Education
    lines.append("EDUCATION")
    lines.extend(sanitize_text(e) for e in facts.education_lines(data.get("education")))

    return "\n".join(lines)


# ── LLM Judge ────────────────────────────────────────────────────────────

def judge_tailored_resume(
    original_text: str, tailored_text: str, job_title: str, profile: dict,
    cover_letter: str = "", job_ad: str = "",
) -> dict:
    """LLM judge layer: catches subtle fabrication that programmatic checks miss.

    Args:
        original_text: Base resume text.
        tailored_text: Tailored resume text.
        job_title: Target job title.
        profile: User profile for building the judge prompt.
        cover_letter: Cover letter written alongside the resume, if any.
        job_ad: The job description (an excerpt is shown, so statements about the
            employer or role aren't mistaken for claims about the candidate).

    Returns:
        {"passed": bool, "verdict": str, "issues": str}
    """
    told = stories.facts_text() if cover_letter else ""
    letter_part = (f"\n\n---\n\nCANDIDATE'S OWN STORIES (true; the cover letter may use their facts):\n{told}"
                   if told else "") + (f"\n\n---\n\nCOVER LETTER:\n{cover_letter}" if cover_letter else "")
    ad_part = f"JOB AD (excerpt):\n{job_ad[:_JUDGE_AD_CHARS]}\n\n---\n\n" if job_ad else ""
    messages = [
        {"role": "system", "content": _build_judge_prompt(profile)},
        {"role": "user", "content": (
            f"JOB TITLE: {job_title}\n\n{ad_part}"
            f"ORIGINAL RESUME:\n{original_text}\n\n---\n\n"
            f"TAILORED RESUME:\n{tailored_text}{letter_part}\n\n"
            "Judge it:"
        )},
    ]
    try:
        data = get_client().chat_json(messages, max_tokens=700, temperature=0.1)
    except ValueError:
        data = {}
    verdict = str(data.get("verdict", "")).strip().upper() if isinstance(data, dict) else ""
    passed = verdict == "PASS"
    issues = str(data.get("issues") or "none") if isinstance(data, dict) else "unreadable judge reply"
    return {"passed": passed, "verdict": verdict or "UNREADABLE", "issues": issues}


def _generated_text(resume: dict, letter: str) -> str:
    """The LLM-written prose (not the code-injected header), for number checks."""
    parts = [str(resume.get("title", "")), str(resume.get("summary", ""))]
    for section in ("experience", "projects"):
        for entry in resume.get(section) or []:
            if isinstance(entry, dict):
                parts += [str(entry.get("header", "")), str(entry.get("subtitle", ""))]
                parts += [str(b) for b in entry.get("bullets", [])]
    if isinstance(resume.get("skills"), dict):
        parts += [str(v) for v in resume["skills"].values()]
    parts.append(letter or "")
    return "\n".join(parts)


def judge_reasons(mode: str) -> list[str]:
    """Why the AI fact-check runs: always, except in lenient mode.

    Code (facts.py) catches invented titles, tools, skills, numbers and
    employers; the fact-check is for what code can't see, such as invented
    work or two facts joined into a new claim.
    """
    return [] if mode == "lenient" else [f"{mode} mode"]


def _australianise_resume(resume: dict, original: str) -> dict:
    """Australian spelling in everything the AI wrote (not in the candidate's own names)."""
    out = dict(resume)
    for key in ("title", "focus", "summary"):
        if isinstance(out.get(key), str):
            out[key] = australianise(out[key], original)
    if isinstance(out.get("skills"), dict):
        out["skills"] = {k: australianise(v, original) if isinstance(v, str) else v
                         for k, v in out["skills"].items()}
    for section in ("experience", "projects"):
        entries = []
        for entry in out.get(section) or []:
            if isinstance(entry, dict):
                entry = {**entry, "bullets": [australianise(str(b), original) for b in entry.get("bullets", [])]}
            entries.append(entry)
        out[section] = entries
    return out


def job_keywords(job: dict | None) -> list[str]:
    """Must-haves the scorer found in both the job ad and the resume (first line of score_reasoning)."""
    first = str((job or {}).get("score_reasoning") or "").split("\n", 1)[0]
    return [k.strip() for k in first.split(",") if 1 < len(k.strip()) <= 40][:15]


def add_missing_keywords(resume: dict, keywords: list[str], source: "facts.Source") -> list[str]:
    """ATS filters match the ad's exact words. Real must-haves the AI left out go in the skills."""
    written = facts.normalize(_generated_text(resume, ""))
    missing = [k for k in keywords if source.mentions(k)
               and not re.search(rf"(?<![a-z0-9]){re.escape(facts.normalize(k).strip())}(?![a-z0-9])", written)]
    if missing:
        skills = dict(resume.get("skills") or {})
        key = next((k for k in skills if k.lower() in ("key skills", "core skills")), "Key skills")
        current = skills.pop(key, "")
        skills = {key: ", ".join(x for x in [current, *missing[:8]] if x), **skills}
        resume["skills"] = skills
    return missing[:8]


def _place_profile_skills(resume: dict, profile_only: list[str]) -> list[str]:
    """Skills only in the profile belong in SKILLS: the resume doesn't say which role used them.
    Takes them out of each role's tech line; a bullet that names one goes back to the AI."""
    if not profile_only:
        return []
    errors = []
    for section in ("experience", "projects"):
        entries = []
        for entry in resume.get(section) or []:
            if not isinstance(entry, dict):
                entries.append(entry)
                continue
            entry = dict(entry)
            dates, sep, tech = str(entry.get("subtitle", "")).partition("|")
            if sep:
                kept = [t for t in facts._split_items(tech) if not facts.skills_in(t, profile_only)]
                entry["subtitle"] = f"{dates.strip()} | {', '.join(kept)}" if kept else dates.strip()
            named = facts.skills_in(" ".join(map(str, entry.get("bullets") or [])), profile_only)
            if named:
                errors.append(f"A bullet under '{entry.get('header', '')}' names {', '.join(named)}, which the "
                              "resume doesn't show in that role (it's from the profile's skills list). Keep "
                              f"{'them' if len(named) > 1 else 'it'} in SKILLS only and keep the bullet to "
                              "what the resume says for that role.")
            entries.append(entry)
        if section in resume:
            resume[section] = entries
    return errors


def check_facts(resume: dict, letter: str, resume_text: str, profile: dict, job: dict | None = None) -> dict:
    """Check the AI's resume and letter against the original resume. Fixes what code can fix.

    Returns {"resume": fixed resume, "errors": [...] (resume needs another
    attempt), "letter_errors": [...] (letter needs another attempt),
    "dropped_skills": [...], "title_replaced": str | None}.
    """
    source = facts.source_for(resume_text, profile)
    fixed = dict(resume)
    errors: list[str] = []

    # Headline: a real title, plus an optional honest focus
    wanted = str(fixed.get("title") or "").strip()
    title = facts.real_title(wanted, source, current_title(profile))
    replaced = wanted if title != wanted else None
    focus = str(fixed.pop("focus", "") or "").strip()
    if look.tagline() and focus and not facts.focus_problems(focus, source) and len(focus.split()) <= 8:
        title = f"{title} · {focus}"
    fixed["title"] = title

    skills, dropped = facts.filter_skills(fixed.get("skills") or {}, source)
    fixed["skills"] = skills
    from applypilot.scoring import ats
    added = add_missing_keywords(fixed, list(dict.fromkeys(job_keywords(job) + ats.ad_terms(job))), source)

    claims = facts.merge_terms(facts.role_claims(str(fixed.get("summary", "")), source),
                               facts.ad_title_claims(str(fixed.get("summary", "")), job, source))
    if claims:
        errors.append(f"Summary calls the candidate '{', '.join(claims)}': not a title in their resume. "
                      "Describe what they've done instead.")
    prose = _generated_text({**fixed, "skills": {}, "title": ""}, "")
    tools = facts.merge_terms(facts.new_tools(prose, source),
                              facts.claimed_missing(_generated_text(fixed, ""), facts.missing_terms(job), source))
    if tools:
        errors.append(f"Mentions {', '.join(tools)}, which the resume never does. Remove them.")
    for entry in fixed.get("experience") or []:
        if isinstance(entry, dict):
            for problem in facts.header_problems(str(entry.get("header", "")), source):
                errors.append(f"Experience header has {problem}, which isn't in the resume. Copy it exactly.")
    errors += _place_profile_skills(fixed, facts.profile_only_skills(resume_text, profile))
    invented = new_numbers(resume_text, prose)
    if invented:
        errors.append(f"Numbers not in the resume: {', '.join(invented[:5])}. Use only the resume's numbers.")
    education = facts.education_lines(fixed.get("education"))
    if any(not source.covers(re.sub(r"[|,]", " ", e)) for e in education):
        errors.append("Education doesn't match the resume. Copy it exactly.")
    left_out = facts.missing_institutions(resume_text, education)
    if left_out:
        errors.append(f"Education leaves out {', '.join(left_out)}, which the resume lists. Keep every "
                      "qualification, including one still being studied.")

    return {"resume": fixed, "errors": errors,
            "letter_errors": _letter_errors(letter, source, resume_text, profile, job),
            "dropped_skills": dropped, "title_replaced": replaced, "added_keywords": added}


def _letter_errors(letter: str, source: "facts.Source", resume_text: str, profile: dict, job: dict | None) -> list[str]:
    """letter_problems, with the candidate's stories counted as real facts for the letter."""
    told = stories.facts_text()
    if told:
        resume_text = resume_text + "\n" + told
        source = facts.source_for(resume_text, profile)
    return letter_problems(letter, source, resume_text, (job or {}).get("full_description") or "",
                           facts.missing_terms(job), job)


def letter_problems(letter: str, source: "facts.Source", resume_text: str, job_ad: str = "",
                    missing: list[str] | None = None, job: dict | None = None) -> list[str]:
    """Facts in a cover letter that aren't in the resume.

    Numbers from the job ad are allowed too: "your team of 40 engineers" is about the employer.
    """
    if not letter:
        return []
    problems = []
    claims = facts.merge_terms(facts.letter_role_claims(letter, source),
                               facts.ad_title_claims(letter, job, source, first_person=True))
    if claims:
        problems.append(f"Calls the candidate '{', '.join(claims)}': not a title in their resume.")
    tools = facts.merge_terms(facts.new_tools(letter, source), facts.claimed_missing(letter, missing or [], source))
    if tools:
        problems.append(f"Mentions {', '.join(tools)}, which the resume never does.")
    invented = new_numbers(resume_text + "\n" + job_ad, letter)
    if invented:
        problems.append(f"Numbers not in the resume: {', '.join(invented[:5])}.")
    return problems


# ── Core Tailoring ───────────────────────────────────────────────────────

def tailor_application(
    resume_text: str, job: dict, profile: dict,
    max_retries: int = 3, validation_mode: str = "normal",
) -> tuple[str, str, dict]:
    """Tailored resume AND cover letter for one job, usually in one LLM request.

    - One JSON request returns both; code checks validate each, including
      the fact checks (check_facts): anything not in the original resume is
      removed or sent back.
    - The AI fact-check (judge) then reads it, except in lenient mode. A
      resume it still rejects after the last attempt isn't used.
    - A bad resume regenerates both; a bad cover letter alone gets a
      letter-only retry (generate_cover_letter).
    - Each retry is a fresh conversation with the previous issues listed.

    Returns:
        (tailored_text, cover_letter, report). report["requests"] counts
        LLM requests used; report["status"] is "approved",
        "failed_validation", "failed_judge" or "exhausted_retries".
    """
    report: dict = {
        "attempts": 0, "requests": 0, "validator": None, "cover_validator": None,
        "judge": None, "judge_reasons": [], "status": "pending", "validation_mode": validation_mode,
        "dropped_skills": [], "title_replaced": None,
    }
    client = get_client()
    base_prompt = _build_application_prompt(profile)
    target = job_text(job)
    avoid_notes: list[str] = []
    tailored, letter, letter_ok = "", "", False

    for attempt in range(max_retries + 1):
        report["attempts"] = attempt + 1
        prompt = base_prompt
        if avoid_notes:
            prompt += "\n\n## AVOID THESE ISSUES (from previous attempt):\n" + "\n".join(
                f"- {n}" for n in avoid_notes[-5:]
            )
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": f"ORIGINAL RESUME:\n{resume_text}\n\n---\n\nTARGET JOB:\n{target}"
                                        f"{stories.letter_block(job)}\n\nReturn the JSON:"},
        ]
        report["requests"] += 1
        try:
            data = client.chat_json(messages, max_tokens=3072, temperature=0.4)
        except ValueError:
            avoid_notes.append("Output was not valid JSON. Return ONLY a JSON object, nothing else.")
            continue
        resume = data.get("resume") if isinstance(data, dict) else None
        if not isinstance(resume, dict):
            avoid_notes.append('Return a JSON object with "resume" and "cover_letter" keys.')
            continue

        raw_letter = data.get("cover_letter")
        candidate = (australianise(clean_letter(raw_letter), resume_text)
                     if isinstance(raw_letter, str) and raw_letter.strip() else "")

        resume = _australianise_resume(resume, resume_text)
        ad = job.get("full_description") or job.get("description") or ""
        validation = validate_json_fields(resume, profile, mode=validation_mode, original_text=resume_text, job_ad=ad)
        checked = check_facts(resume, candidate, resume_text, profile, job)
        resume = checked["resume"]
        validation["errors"] += checked["errors"]
        if voice.style() == "light":
            validation["errors"] += voice.light_touch_problems(resume, resume_text)
        validation["passed"] = not validation["errors"]
        report["validator"] = validation
        report["dropped_skills"], report["title_replaced"] = checked["dropped_skills"], checked["title_replaced"]
        if checked["dropped_skills"]:
            log.info("Removed skills not in your resume: %s", ", ".join(checked["dropped_skills"]))

        # Cover letter: keep the best one seen (a valid one wins)
        if candidate and not letter_ok:
            cover_check = validate_cover_letter(candidate, mode=validation_mode, original_text=resume_text, job_ad=ad)
            same = voice.repeated_opening(candidate, voice.recent_openings())
            opening_errors = ([f'Cover letter opens like a recent one ("{same[:80]}"): open differently.']
                              if same else [])
            cover_check["errors"] += checked["letter_errors"] + opening_errors
            cover_check["passed"] = not cover_check["errors"]
            report["cover_validator"] = cover_check
            letter, letter_ok = candidate, cover_check["passed"]
            if not letter_ok:
                avoid_notes.extend(f"Cover letter: {e}" for e in checked["letter_errors"] + opening_errors)

        if not validation["passed"]:
            avoid_notes.extend(validation["errors"])
            if attempt < max_retries:
                continue
            tailored = assemble_resume_text(resume, profile, job)
            report["status"] = "failed_validation"
            return tailored, letter, report

        tailored = assemble_resume_text(resume, profile, job)
        reasons = judge_reasons(validation_mode)
        report["judge_reasons"] = reasons
        if not reasons:
            report["judge"] = {"verdict": "SKIPPED", "passed": True, "issues": "code checks clean"}
            report["status"] = "approved"
            break

        report["requests"] += 1
        judge = judge_tailored_resume(resume_text, tailored, job.get("title", ""), profile, letter,
                                      job_ad=job.get("full_description") or "")
        report["judge"] = judge
        if judge["passed"]:
            report["status"] = "approved"
            break
        avoid_notes.append(f"Judge rejected: {judge['issues']}")
        letter_ok = False  # the judge saw the letter too; regenerate it with the resume
        if attempt < max_retries:
            continue
        report["status"] = "failed_judge"  # never use a resume the fact-check rejects
        return tailored, letter, report
    else:
        report["status"] = "exhausted_retries"
        return tailored, letter, report

    if not letter_ok:
        # Resume is fine; only the letter needs another go (plain-text request)
        stats = {"requests": 0}
        letter = generate_cover_letter(tailored, job, profile, max_retries=1,
                                       validation_mode=validation_mode, stats=stats)
        report["requests"] += stats["requests"]
    return tailored, letter, report


# ── Batch Entry Point ────────────────────────────────────────────────────

def run_tailoring(min_score: int = 7, limit: int = 20,
                  validation_mode: str = "normal", redo_only: bool = False) -> dict:
    """Generate tailored resumes and cover letters for high-scoring jobs.

    Each job's resume and cover letter come from one LLM request (see
    tailor_application), so the separate cover-letter stage only has work
    for jobs tailored before this change.

    Args:
        min_score:       Minimum fit_score to tailor for.
        limit:           Maximum jobs to process.
        validation_mode: "strict", "normal", or "lenient".
        redo_only:       Only rewrite jobs marked for Redo (database.redo_documents).

    Jobs marked for Redo go first, whatever their score. Their old documents
    are replaced only when the new ones pass the checks.

    Returns:
        {"approved": int, "failed": int, "errors": int, "cover_letters": int,
         "requests": int, "elapsed": float}
    """
    profile = load_profile()
    resume_text = RESUME_PATH.read_text(encoding="utf-8")
    conn = get_connection()
    mark_duplicates(conn)  # skip roles already found on another site

    jobs = get_jobs_by_stage(conn=conn, stage="pending_redo")
    redo_urls = {j["url"] for j in jobs}
    if not redo_only:
        jobs += [j for j in get_jobs_by_stage(conn=conn, stage="pending_tailor", min_score=min_score, limit=limit)
                 if j["url"] not in redo_urls]

    if not jobs:
        log.info("No untailored jobs with score >= %d.", min_score)
        return {"approved": 0, "failed": 0, "errors": 0, "cover_letters": 0, "requests": 0, "elapsed": 0.0}

    TAILORED_DIR.mkdir(parents=True, exist_ok=True)
    COVER_LETTER_DIR.mkdir(parents=True, exist_ok=True)
    total_requests = 0
    log.info("Tailoring resumes for %d jobs (score >= %d)...", len(jobs), min_score)
    t0 = time.time()
    completed = 0
    results: list[dict] = []
    stats: dict[str, int] = {"approved": 0, "flagged": 0, "failed_validation": 0, "failed_judge": 0, "error": 0}

    def save_result(r: dict) -> None:
        """Record one job's result at once: they used to be saved only after the last job, so a run that
        stopped partway lost the documents it had already written."""
        now = datetime.now(timezone.utc).isoformat()
        if r["url"] in redo_urls:
            finish_redo(conn, r["url"])
        if r["status"] in USABLE:
            flagged = r["status"] == "flagged"
            conn.execute(
                "UPDATE jobs SET tailored_resume_path=?, tailored_at=?, "
                "tailor_attempts=COALESCE(tailor_attempts,0)+1, "
                # your own resume's ATS check stays while you're using it
                "ats_score=CASE WHEN own_resume_path IS NULL THEN ? ELSE ats_score END, "
                "ats_report=CASE WHEN own_resume_path IS NULL THEN ? ELSE ats_report END, "
                "tailor_status=?, tailor_issues=? WHERE url=?",
                (r["path"], now, (r.get("ats") or {}).get("score"),
                 json.dumps(r["ats"]) if r.get("ats") else None,
                 "flagged" if flagged else "approved", r.get("flag") if flagged else None, r["url"]),
            )
            if r.get("cover_letter_path"):
                conn.execute(
                    "UPDATE jobs SET cover_letter_path=?, cover_letter_at=?, "
                    "cover_attempts=COALESCE(cover_attempts,0)+1 WHERE url=?",
                    (r["cover_letter_path"], now, r["url"]),
                )
        else:
            conn.execute(
                "UPDATE jobs SET tailor_attempts=COALESCE(tailor_attempts,0)+1, "
                "tailor_status=?, tailor_issues=? WHERE url=?",
                (r["status"], r.get("reason") or None, r["url"]),
            )
        conn.commit()

    for job in jobs:
        completed += 1
        try:
            tailored, letter, report = tailor_application(resume_text, job, profile,
                                                          validation_mode=validation_mode)
            total_requests += report["requests"]

            # Build safe filename prefix
            safe_title = re.sub(r"[^\w\s-]", "", title_of(job))[:50].strip().replace(" ", "_")
            safe_site = re.sub(r"[^\w\s-]", "", job.get("company") or job["site"])[:20].strip().replace(" ", "_")
            prefix = f"{safe_site}_{safe_title}"

            # A draft that failed the checks is still used, with a critical note (status "flagged"),
            # when the job has no documents yet: you read what was found and fix it, rather than
            # getting nothing. A Redo that fails keeps the documents it was replacing (the draft is
            # set aside), so a checked resume is never swapped for a flagged one.
            if (report["status"] in FLAGGABLE and tailored.strip() and not job.get("tailored_resume_path")):
                report["flagged_from"], report["status"] = report["status"], "flagged"
            passed = report["status"] in USABLE
            txt_path = TAILORED_DIR / (f"{prefix}.txt" if passed else f"{prefix}_REJECTED.txt")
            txt_path.write_text(tailored, encoding="utf-8")

            # Save job description for traceability
            job_path = TAILORED_DIR / f"{prefix}_JOB.txt"
            job_desc = (
                f"Title: {title_of(job)}\n"
                f"Company: {job['site']}\n"
                f"Location: {job.get('location', 'N/A')}\n"
                f"Score: {job.get('fit_score', 'N/A')}\n"
                f"URL: {job['url']}\n\n"
                f"{job.get('full_description', '')}"
            )
            job_path.write_text(job_desc, encoding="utf-8")

            # ATS check (no AI): how a parser and a keyword search see this resume
            from applypilot.scoring import ats
            report["ats"] = ats.check(tailored, job, resume_text)
            report["ats"]["removed_skills"] = report.get("dropped_skills") or []

            # Save validation report
            report_path = TAILORED_DIR / f"{prefix}_REPORT.json"
            report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

            # Generate PDF for approved resumes (best-effort)
            # "approved_with_judge_warning" is also a success — resume was generated.
            pdf_path = None
            cl_path = None
            if report["status"] in USABLE:
                try:
                    from applypilot.scoring.pdf import convert_to_pdf
                    pdf_path = str(convert_to_pdf(txt_path))
                except Exception:
                    log.debug("PDF generation failed for %s", txt_path, exc_info=True)
                # Cover letter from the same request
                if letter:
                    cl_file = COVER_LETTER_DIR / f"{prefix}_CL.txt"
                    cl_file.write_text(letter, encoding="utf-8")
                    cl_path = str(cl_file)
                    try:
                        from applypilot.scoring.pdf import convert_to_pdf
                        convert_to_pdf(cl_file)
                    except Exception:
                        log.debug("PDF generation failed for %s", cl_file, exc_info=True)
                if pdf_path:  # check the PDF too, read back the way a parser reads it
                    report["ats"] = {**ats.check(tailored, job, resume_text, pdf_path=pdf_path),
                                     "removed_skills": report.get("dropped_skills") or []}
                    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

            result = {
                "url": job["url"],
                "path": str(txt_path),
                "pdf_path": pdf_path,
                "title": title_of(job),
                "site": job["site"],
                "status": report["status"],
                "ats": report.get("ats"),
                "attempts": report["attempts"],
                "requests": report["requests"],
                "cover_letter_path": cl_path,
                "reason": failure_reason(report),
                "flag": flag_note(report),
            }
        except BudgetExhausted as e:
            # Not this job's fault: leave it (and the rest) untouched for the next run
            log.warning("%s Stopping: %d jobs left for the next run.", e, len(jobs) - completed + 1)
            break
        except Exception as e:
            result = {
                "url": job["url"], "title": title_of(job), "site": job["site"],
                "status": "error", "attempts": 0, "path": None, "pdf_path": None,
                "reason": str(e)[:300],
            }
            log.error("%d/%d [ERROR] %s -- %s", completed, len(jobs), title_of(job)[:40], e)

        results.append(result)
        stats[result.get("status", "error")] = stats.get(result.get("status", "error"), 0) + 1
        try:
            save_result(result)
        except Exception as e:  # one job's bookkeeping never stops the others
            log.error("Couldn't record %s: %s", (result.get("title") or "Untitled job")[:40], e)

        elapsed = time.time() - t0
        rate = completed / elapsed if elapsed > 0 else 0
        log.info(
            "%d/%d [%s] attempts=%s requests=%s | %.1f jobs/min | %s",
            completed, len(jobs),
            result["status"].upper(),
            result.get("attempts", "?"),
            result.get("requests", "?"),
            rate * 60,
            (result.get("title") or "Untitled job")[:40],
        )
        if result["status"] == "flagged":
            log.info("    Kept, with a critical note: %s", result["flag"])
        elif result["status"] not in USABLE:
            tries = (job.get("tailor_attempts") or 0) + 1
            log.info("    %s", explain_failure(result["status"], result.get("reason", ""), tries,
                                               kept_old=bool(job.get("tailored_resume_path"))))


    elapsed = time.time() - t0
    cover_letters = sum(1 for r in results if r.get("cover_letter_path"))
    log.info(
        "Tailoring done in %.1fs: %d approved, %d kept with a critical note, %d failed_validation, "
        "%d failed_judge, %d errors, %d cover letters, %d LLM requests",
        elapsed,
        stats.get("approved", 0),
        stats.get("flagged", 0),
        stats.get("failed_validation", 0),
        stats.get("failed_judge", 0),
        stats.get("error", 0),
        cover_letters,
        total_requests,
    )
    unused = sum(stats.get(k, 0) for k in ("failed_validation", "failed_judge", "exhausted_retries", "error"))
    if unused:
        log.info("%d job(s) got no documents this run (the lines above say why); "
                 "they're tried again on the next run. The Apply tab (All jobs) shows each one's reason.", unused)

    return {
        "approved": stats.get("approved", 0),
        "flagged": stats.get("flagged", 0),
        "failed": stats.get("failed_validation", 0) + stats.get("failed_judge", 0),
        "errors": stats.get("error", 0),
        "cover_letters": cover_letters,
        "requests": total_requests,
        "elapsed": elapsed,
    }
