"""Repo rules that a test enforces, so a past bug can't come back unnoticed."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "applypilot"

# job["title"] crashes on a job with no title ("'NoneType' object is not subscriptable" stopped a
# whole tailoring run in 0.20.5): AI-read listings can lack one
DIRECT_TITLE = re.compile(r"""\b(?:job|j|row)\[(['"])title\1\]""")


def test_job_titles_go_through_job_title():
    found = [f"{path.relative_to(SRC.parent)}:{n}: {line.strip()}"
             for path in sorted(SRC.rglob("*.py"))
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if DIRECT_TITLE.search(line)]
    assert not found, ("A job's title is read directly, which crashes when a job has none. Use "
                       "applypilot.database.job_title(job) instead:\n" + "\n".join(found))


def test_the_title_rule_catches_the_crash_pattern():
    for line in ('f"{job[\'title\'][:40]}"', 'j["title"]', 'row["title"] or ""'):
        assert DIRECT_TITLE.search(line), line
    for line in ('job_title(job)', 'e["title"]', 'resume["title"]', 'job.get("title")'):
        assert not DIRECT_TITLE.search(line), line
