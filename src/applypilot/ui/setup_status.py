"""Checks behind the Setup checklist and status: what the profile, skills, search and tools still
need. Each reads the saved files, so it is right whichever tab or process changed them."""

from __future__ import annotations

import json
from pathlib import Path

from applypilot import budget, config

def student_visa() -> bool:
    """The profile says Student visa: the search suggests the student job type."""
    from applypilot import student
    try:
        return student.is_student(config.load_profile())
    except Exception:  # no profile yet
        return False


def browser_control_ready() -> bool:
    from applypilot.agent_setup import mcp_command
    return mcp_command() is not None


def industry_chosen() -> str:
    """The profile's industry ("" if none is chosen): it sets the skill boxes, so Setup asks for it."""
    try:
        from applypilot import industries
        return industries.of(json.loads(config.PROFILE_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return ""


def skills_listed() -> bool:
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


def contact_missing(profile: dict | None = None) -> list[str]:
    """Which of name, email and phone the saved profile still lacks (all three, with no profile)."""
    if profile is None:
        try:
            profile = json.loads(config.PROFILE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return list(CONTACT_FIELDS.values())
    personal = profile.get("personal") or {}
    return [label for key, label in CONTACT_FIELDS.items() if not str(personal.get(key, "")).strip()]


def docx_template() -> Path:
    from applypilot.scoring import docx_fill
    return docx_fill.template_path()


def example_skills_left() -> list[str]:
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


def budget_status() -> dict | None:
    """Today's Gemini usage, when Gemini is the provider being used."""
    if config.get_llm_provider() != config.PROVIDER_GEMINI:
        return None
    try:
        return budget.status(config.get_local_engine_model())
    except Exception:  # the database isn't ready yet
        return None


def discover_failed() -> dict:
    """The job-board searches that failed or were blocked last time (Run a step again → Discover)."""
    from applypilot.discovery import retry
    return retry.summary()
