"""Fill an empty Jobapplier data folder with a ready-to-drive account.

    python .claude/skills/verify/scripts/seed.py DATA_DIR [CASE]

CASE is an eval case in evals/scoring/cases/ (default student_data_au: a data-science
Master's student on a student visa in Sydney, 10 scored jobs, scores 1-9). The data has a
profile, resume, search, a fake Gemini key and scored jobs; jobs scoring 8+ are tailored, so
both "Choose jobs to tailor" and Apply have rows; one tailored job waits for a rewrite a
stopped run didn't finish (redo_requested). Nothing here calls an AI or the network.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]
data = Path(sys.argv[1]).resolve()
case_name = sys.argv[2] if len(sys.argv) > 2 else "student_data_au"
if data.exists() and any(data.iterdir()):
    sys.exit(f"{data} isn't empty: seed only a new folder")
data.mkdir(parents=True, exist_ok=True)
os.environ["APPLYPILOT_DIR"] = str(data)  # before importing applypilot: config reads it once

from applypilot import database  # noqa: E402
from applypilot.wizard.init import build_search_yaml  # noqa: E402

case = yaml.safe_load((ROOT / "evals/scoring/cases" / f"{case_name}.yaml").read_text(encoding="utf-8"))
profile = json.loads((ROOT / "src/applypilot/ui/profile_template.json").read_text(encoding="utf-8"))


def merge(into: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(into.get(k), dict):
            merge(into[k], v)
        else:
            into[k] = v
    return into


merge(profile, case["profile"])
profile["personal"].update(email="verify@example.com", phone="0400 000 000")
profile["skills_confirmed"] = True
(data / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
(data / "resume.txt").write_text(case["resume"], encoding="utf-8")
(data / ".env").write_text("LLM_PROVIDER=gemini\nGEMINI_API_KEY=verify-key-not-real\n", encoding="utf-8")
# Written by the app's own writer, as Setup → Job search would
(data / "searches.yaml").write_text(build_search_yaml("Sydney, NSW", ["Data Analyst", "Data Science Intern"]),
                                    encoding="utf-8")

conn = database.init_db(data / "applypilot.db")
now = datetime.now(timezone.utc)
(data / "tailored_resumes").mkdir(exist_ok=True)  # config.TAILORED_DIR
for i, job in enumerate(case["jobs"]):
    label, url = job["label"], f"https://www.linkedin.com/jobs/view/{9000 + i}"
    when = (now - timedelta(hours=i * 5)).isoformat()
    row = dict(url=url, title=job["title"], company=job["company"], location=job["location"],
               site="linkedin", description=job["description"], full_description=job["description"],
               discovered_at=when, detail_scraped_at=when, application_url=url,
               fit_score=label["score"], score_reasoning=label["why"], scored_at=when)
    if label["score"] >= 8:
        path = data / "tailored_resumes" / f"job{i}.txt"
        path.write_text(case["resume"], encoding="utf-8")
        row.update(tailored_resume_path=str(path), tailored_at=when, tailor_status="approved")
        if i == 5:  # a run stopped before rewriting this one: More… offers "Cancel the rewrite"
            row["redo_requested"] = 1
    conn.execute(f"INSERT INTO jobs ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
conn.commit()
print(f"seeded {data} with {case_name}: {len(case['jobs'])} jobs")
