"""Job fit scoring: LLM-powered evaluation of candidate-job match quality.

Scores jobs on a 1-10 scale by comparing the user's resume against each
job description. Titles in searches.yaml `exclude_titles` are skipped
without an LLM call; the rest are scored several per request in JSON mode,
since free LLM tiers limit requests per day.
"""

import logging
import re
import time
from datetime import datetime, timezone

from applypilot import market
from applypilot.budget import BudgetExhausted
from applypilot.config import DEFAULTS, RESUME_PATH, load_profile, load_search_config
from applypilot.database import get_connection, get_jobs_by_stage, mark_duplicates
from applypilot.llm import get_client
from applypilot.scoring.context import candidate_brief

log = logging.getLogger(__name__)


# ── Scoring Prompt ────────────────────────────────────────────────────────

SCORE_PROMPT = """You are an experienced recruiter in Australia. Score how well the
candidate fits each job posting, 1-10, the way you would before deciding who to phone. You hire in
every field (engineering, data, marketing, finance, operations...): judge each role by its own field.

You get the candidate's key facts, their resume, and one or more postings, each with an "id".
Score every posting independently against the candidate, not against each other.

## DEALBREAKERS (score 3 or lower, and name it in the reasoning)
- Work rights: the posting requires citizenship, permanent residency or a visa the candidate
  doesn't have, or offers no sponsorship when the candidate needs it.
- Security clearance: the posting requires a CURRENT clearance (Baseline, NV1, NV2, PV) the candidate
  doesn't hold. A posting that accepts "hold or be able to obtain" a clearance is NOT a dealbreaker
  for an Australian citizen (an employer can sponsor them for one); for a non-citizen it is.
- Location: onsite or hybrid in another city or region than the candidate's, and they won't relocate.
  Their area is the whole metropolitan area around their home, including every suburb, and every place
  they're searching in: a candidate in Wentworthville or Parramatta is local to a job in the Sydney CBD,
  North Sydney or Macquarie Park. Same city is never a location dealbreaker; remote is fine, unless it's
  remote only from another country ("Remote - US", "Remote, Poland"): that's a location dealbreaker. If you
  can't tell whether a place is in their area, don't treat it as a dealbreaker.
- Seniority far off: e.g. Principal/Head of for a 2-year engineer, Marketing Director for a
  marketing coordinator, Graduate for a 10-year one.
- Mandatory registration or licence the resume doesn't show (e.g. CPEng, RPEQ, NER, electrical licence).
- Work type: the role is contract-only (or only full-time) and the candidate facts say they don't
  want that kind of work. Score 4 or lower.

## PAY
If the posting states pay clearly below the candidate's minimum salary, score 5 at most. Compare like
with like: Australian ads often quote a package "including super" (base is about 1/1.12 of it); a day
rate is roughly the annual salary / 230. No pay stated: ignore pay.

## SCALE
- 9-10: They do this job now. Core discipline and stack match (e.g. backend Python services for a
  backend Python role, or B2B paid search and paid social for a B2B performance marketing role), domain and seniority fit, nearly every must-have is shown in the resume.
- 7-8: Most must-haves shown; gaps are learnable in weeks (a second framework, a cloud they
  haven't used, another marketing automation platform, a new domain).
- 5-6: Same discipline but missing a key must-have (core language or platform, years required,
  domain expertise the posting stresses, B2C experience for a B2C-only role).
- 3-4: Adjacent discipline (e.g. QA for a backend role, data analyst for data engineering, PR and
  communications for performance marketing) or several missing must-haves.
- 1-2: Different field.

## HOW TO JUDGE ROLES
- Separate must-haves ("essential", "essential criteria", "required", "you have", "you'll bring") from
  nice-to-haves ("desirable", "highly regarded", "bonus", "a plus"). Missing nice-to-haves barely matter.
- Australian ads: recruitment agency ads often hide the employer; judge the role described. Contract
  roles with a day rate are fine if the candidate takes contract work (see Work type); don't mark
  them down for that alone.
- Core stack and discipline beat tool lists: Java vs Python backend is a real gap; Jenkins vs
  GitHub Actions is not. Software vs civil engineering is a different field.
- Marketing and other business roles: the specialism is the core discipline (brand, performance or
  digital, content and SEO, CRM and lifecycle, product marketing, PR and communications, events),
  then B2B vs B2C and the sector. Tools (HubSpot vs Marketo, GA4, Meta Ads) are learnable unless the
  ad makes one a must-have. Results with numbers (leads, conversion, growth, budget managed) count as
  demonstrated experience; a portfolio is a must-have only if the ad says so.
- Count demonstrated experience (systems built and run, designs delivered, scale, ownership) over
  skills merely listed.
- Compare years of experience honestly; don't round up.
- Keyword overlap alone is not a match.

Return ONLY a JSON object of this shape, with exactly one entry per posting:
{"results": [{"id": "<posting id>", "score": <integer 1-10>,
              "keywords": "<comma-separated must-haves from the posting that the resume shows>",
              "missing": "<comma-separated must-haves from the posting that the resume doesn't show>",
              "reasoning": "<2-3 sentences: the main reason for the score, the biggest gap or dealbreaker>"}]}
In "keywords" and "missing", list each must-have as a short term in the posting's own words (a tool, skill,
method, qualification or certification, 1-4 words, e.g. "Salesforce", "BPMN", "CPA", "paid social"), not a
sentence. Leave out years of experience, location, pay and work rights. Empty string if none."""

# The same prompt for UK jobs (market.py): the passages that differ
UK_SWAPS = [
    ("recruiter in Australia.", "recruiter in the UK."),
    ("""- Security clearance: the posting requires a CURRENT clearance (Baseline, NV1, NV2, PV) the candidate
  doesn't hold. A posting that accepts "hold or be able to obtain" a clearance is NOT a dealbreaker
  for an Australian citizen (an employer can sponsor them for one); for a non-citizen it is.""",
     """- Security clearance: the posting requires a clearance (BPSS, CTC, SC, DV) the candidate doesn't
  hold. "Must be able to obtain" SC or DV usually needs 5+ years' UK residence: fine for British
  citizens and long-term residents, not for recent arrivals."""),
    ("""a candidate in Wentworthville or Parramatta is local to a job in the Sydney CBD,
  North Sydney or Macquarie Park.""",
     """a candidate in Croydon or Stratford is local to a job in the City, Canary Wharf,
  Shoreditch or Westminster: all of Greater London is one area."""),
    ("(e.g. CPEng, RPEQ, NER, electrical licence)", "(e.g. CEng, IEng, chartership, Gas Safe, SIA licence)"),
    ("""Compare like
with like: Australian ads often quote a package "including super" (base is about 1/1.12 of it); a day
rate is roughly the annual salary / 230.""",
     """Compare like
with like: UK ads quote base salary before pension, often as a range or "up to"; London roles may
add a London weighting; a day rate is roughly the annual salary / 225."""),
    ("""- Australian ads: recruitment agency ads often hide the employer; judge the role described. Contract
  roles with a day rate are fine if the candidate takes contract work (see Work type); don't mark
  them down for that alone.""",
     """- UK ads: recruitment agency ads often hide the employer; judge the role described. Contract roles
  quote a day rate and an IR35 status (inside or outside); both are fine if the candidate takes
  contract work (see Work type). "Must have the right to work in the UK" is not a dealbreaker for a
  candidate who has it; "no sponsorship" only matters if they need sponsorship."""),
]


def score_prompt(mk=None) -> str:
    """The scoring prompt for the market in use (Australia unless the search is in the UK)."""
    from applypilot import market
    return market.localise(SCORE_PROMPT, UK_SWAPS, mk)


# Description characters sent per job (most postings are well under this)
_MAX_DESCRIPTION_CHARS = 6000


def title_excluded(title: str | None, patterns: list[str]) -> str | None:
    """The first exclude_titles pattern found in the title (whole words, any case)."""
    t = (title or "").lower()
    for pattern in patterns:
        p = str(pattern).strip().lower()
        if p and re.search(rf"(?<!\w){re.escape(p)}(?!\w)", t):
            return str(pattern).strip()
    return None


def _job_block(job_id: str, job: dict) -> str:
    return (
        f"### POSTING id={job_id}\n"
        f"TITLE: {job.get('title') or '?'}\n"
        f"COMPANY: {job.get('company') or 'unknown'}\n"
        f"LOCATION: {job.get('location') or 'N/A'}\n"
        f"DESCRIPTION:\n{(job.get('full_description') or '')[:_MAX_DESCRIPTION_CHARS]}"
    )


def search_areas(search_cfg: dict | None) -> list[str]:
    """The non-remote places the candidate searches in (searches.yaml), for the scorer's location rule."""
    cfg = search_cfg or {}
    areas = [str(loc.get("location") or "").strip() for loc in cfg.get("locations") or []
             if isinstance(loc, dict) and not loc.get("remote")]
    areas.append(str((cfg.get("defaults") or {}).get("location") or "").strip())
    return list(dict.fromkeys(a for a in areas if a))


def score_batch(resume_text: str, jobs: list[dict], profile: dict | None = None,
                local_areas: list[str] | None = None) -> dict[str, dict]:
    """Score several jobs in one LLM request.

    Returns {url: {"score", "keywords", "reasoning"}} for every job the model
    scored validly. Jobs missing from the reply are left out (and stay
    unscored, so the next run retries them). Raises on request failure.
    """
    ids = {f"j{i}": job for i, job in enumerate(jobs, 1)}
    postings = "\n\n".join(_job_block(job_id, job) for job_id, job in ids.items())
    messages = [
        {"role": "system", "content": score_prompt(market.current(profile))},
        {"role": "user", "content": (f"CANDIDATE FACTS:\n{candidate_brief(profile or {}, local_areas)}\n\n"
                                     f"RESUME:\n{resume_text}\n\n---\n\nJOB POSTINGS ({len(ids)}):\n\n{postings}")},
    ]
    # ~200 output tokens per job is plenty for score + keywords + missing + reasoning
    data = get_client().chat_json(messages, temperature=0.2, max_tokens=300 + 320 * len(ids))
    entries = data.get("results", data) if isinstance(data, dict) else data

    scored: dict[str, dict] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        job = ids.get(str(entry.get("id", "")).strip())
        try:
            score = int(entry.get("score"))
        except (TypeError, ValueError):
            continue
        if job is None or not 1 <= score <= 10:
            continue
        score = min(score, _dealbreaker_cap(str(entry.get("reasoning", ""))))
        scored[job["url"]] = {"score": score, "keywords": _terms(entry.get("keywords")),
                              "missing": _terms(entry.get("missing")),
                              "reasoning": str(entry.get("reasoning", ""))}
    return scored


_DEALBREAKER = re.compile(r"(?<!not a )(?<!n't a )(?<!no )(?<!any )(?<!never a )\bdeal-?breakers?\b", re.I)
_WORK_TYPE = re.compile(r"\bwork type\b|\bcontract(?:-only| only)\b|\bfull-time only\b", re.I)


def _dealbreaker_cap(reasoning: str) -> int:
    """The prompt's own rule, kept in code: a reply that names a dealbreaker scores 3 or lower (4 for
    work type). The AI sometimes names one and still gives a 4 (seen in the scoring eval)."""
    if not _DEALBREAKER.search(reasoning):
        return 10
    return 4 if _WORK_TYPE.search(reasoning) else 3


def _terms(value) -> str:
    """A reply's list of must-haves (a list or a comma-separated string) as "a, b, c"."""
    if isinstance(value, list):
        value = ", ".join(map(str, value))
    return ", ".join(t.strip() for t in str(value or "").split(",") if t.strip())


def score_job(resume_text: str, job: dict) -> dict:
    """Score a single job (kept for callers that score one at a time)."""
    try:
        result = score_batch(resume_text, [job]).get(job["url"])
    except Exception as e:
        log.error("LLM error scoring job '%s': %s", job.get("title", "?"), e)
        return {"score": 0, "keywords": "", "reasoning": f"LLM error: {e}"}
    return result or {"score": 0, "keywords": "", "reasoning": "LLM returned no score"}


def run_scoring(limit: int = 0, rescore: bool = False, batch_size: int | None = None,
                urls: list[str] | None = None) -> dict:
    """Score unscored jobs that have full descriptions.

    Jobs whose title matches searches.yaml `exclude_titles` get score 0
    without an LLM call. The rest are scored `batch_size` at a time (default
    config.DEFAULTS["score_batch_size"]) in one request per batch. Jobs that
    fail to score stay unscored and are retried on the next run.

    Args:
        limit: Maximum number of jobs to score in this run.
        rescore: If True, re-score all jobs (not just unscored ones).
        batch_size: Jobs per LLM request.
        urls: Score just these jobs again (scored or not); their old score stays
              until the new one is saved.

    Returns:
        {"scored": int, "skipped": int, "errors": int, "requests": int,
         "elapsed": float, "distribution": list}
    """
    resume_text = RESUME_PATH.read_text(encoding="utf-8")
    try:
        profile = load_profile()
    except Exception:  # scoring still works without the profile, just without dealbreakers
        profile = {}
    search_cfg = load_search_config() or {}
    exclude = [str(t) for t in search_cfg.get("exclude_titles") or []]
    batch_size = max(1, int(batch_size or search_cfg.get("score_batch_size")
                            or DEFAULTS["score_batch_size"]))

    conn = get_connection()
    # Older versions stored score 0 when the LLM call failed (e.g. a bad API
    # key), which meant those jobs were never scored. Give them another go.
    conn.execute(
        "UPDATE jobs SET fit_score = NULL, score_reasoning = NULL, scored_at = NULL "
        "WHERE fit_score = 0 AND score_reasoning LIKE '%LLM error:%'"
    )
    conn.commit()
    mark_duplicates(conn)  # skip roles already found on another site

    if urls:
        marks = ",".join("?" * len(urls))
        jobs = conn.execute(f"SELECT * FROM jobs WHERE full_description IS NOT NULL AND url IN ({marks})",
                            list(urls)).fetchall()
    elif rescore:
        query = "SELECT * FROM jobs WHERE full_description IS NOT NULL"
        if limit > 0:
            query += f" LIMIT {limit}"
        jobs = conn.execute(query).fetchall()
    else:
        jobs = get_jobs_by_stage(conn=conn, stage="pending_score", limit=limit)

    if not jobs:
        log.info("No unscored jobs with descriptions found.")
        return {"scored": 0, "skipped": 0, "errors": 0, "requests": 0, "elapsed": 0.0, "distribution": []}

    # Convert sqlite3.Row to dicts if needed
    if jobs and not isinstance(jobs[0], dict):
        columns = jobs[0].keys()
        jobs = [dict(zip(columns, row)) for row in jobs]

    t0 = time.time()
    now = datetime.now(timezone.utc).isoformat()

    # 1. Free filter: excluded titles never reach the LLM
    to_score: list[dict] = []
    skipped = 0
    for job in jobs:
        hit = title_excluded(job.get("title"), exclude)
        if hit:
            conn.execute(
                "UPDATE jobs SET fit_score = 0, score_reasoning = ?, scored_at = ? WHERE url = ?",
                (f"\nSkipped: title contains '{hit}' (exclude_titles)", now, job["url"]),
            )
            skipped += 1
        else:
            to_score.append(job)
    conn.commit()
    if skipped:
        log.info("Skipped %d jobs by title (exclude_titles), no LLM requests used.", skipped)

    # 2. Batched LLM scoring
    batches = [to_score[i:i + batch_size] for i in range(0, len(to_score), batch_size)]
    log.info("Scoring %d jobs in %d request(s) of up to %d...", len(to_score), len(batches), batch_size)
    scored = errors = 0
    for n, batch in enumerate(batches, 1):
        try:
            results = score_batch(resume_text, batch, profile, search_areas(search_cfg))
        except BudgetExhausted as e:
            left = sum(len(b) for b in batches[n - 1:])
            log.warning("%s Stopping: %d jobs left unscored for the next run.", e, left)
            errors += left
            break
        except Exception as e:
            log.error("Batch %d/%d failed (%d jobs left unscored for next run): %s", n, len(batches), len(batch), e)
            errors += len(batch)
            continue
        for job in batch:
            r = results.get(job["url"])
            if r is None:
                errors += 1
                log.warning("No score returned for '%s'; will retry next run.", job.get("title", "?")[:60])
                continue
            conn.execute(
                "UPDATE jobs SET fit_score = ?, score_reasoning = ?, missing_must_haves = ?, scored_at = ? "
                "WHERE url = ?",
                (r["score"], f"{r['keywords']}\n{r['reasoning']}", r.get("missing", ""), now, job["url"]),
            )
            scored += 1
            log.info("score=%d  %s", r["score"], job.get("title", "?")[:60])
        conn.commit()

    elapsed = time.time() - t0
    log.info("Done: %d scored, %d skipped by title, %d unscored, %d LLM request(s), %.1fs",
             scored, skipped, errors, len(batches), elapsed)

    # Score distribution
    dist = conn.execute("""
        SELECT fit_score, COUNT(*) FROM jobs
        WHERE fit_score IS NOT NULL
        GROUP BY fit_score ORDER BY fit_score DESC
    """).fetchall()
    distribution = [(row[0], row[1]) for row in dist]

    return {
        "scored": scored,
        "skipped": skipped,
        "errors": errors,
        "requests": len(batches),
        "elapsed": elapsed,
        "distribution": distribution,
    }
