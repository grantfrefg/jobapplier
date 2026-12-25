"""Every qualification on the resume reaches the tailored resume, including a degree still being studied."""

import copy

import pytest

from applypilot.scoring import facts, tailor

RESUME = (
    "Mei Chen\nmei@example.com\n\nEXPERIENCE\nMarketing Assistant at Bright Co, 2022 - Present\n"
    "- Ran the monthly newsletter for 4,000 subscribers\n\n"
    "EDUCATION\nMaster of Business Analytics, University of Sydney, 2024 - Present\n"
    "Bachelor of Commerce | Macquarie University | 2021\n\nSKILLS\nExcel, SQL\n"
)
RESUME_DATA = {
    "title": "Marketing Assistant",
    "summary": "Marketing assistant running a newsletter for 4,000 subscribers.",
    "skills": {"Tools": "Excel, SQL"},
    "experience": [{"header": "Marketing Assistant at Bright Co", "subtitle": "2022 - Present | Excel",
                    "bullets": ["Ran the monthly newsletter for 4,000 subscribers"]}],
    "projects": [],
    "education": ["University of Sydney | Master of Business Analytics | 2024 - Present",
                  "Macquarie University | Bachelor of Commerce | 2021"],
}


def test_institutions_come_from_the_education_section_only():
    text = "EXPERIENCE\nTutor at Sydney University Village\n\n" + RESUME.split("\n\n", 2)[2]
    assert facts.resume_institutions(text) == ["University of Sydney", "Macquarie University"]


def test_education_lines_accepts_list_string_and_objects():
    assert facts.education_lines(["A | B", " ", "C | D"]) == ["A | B", "C | D"]
    assert facts.education_lines("UNSW | BSc") == ["UNSW | BSc"]
    assert facts.education_lines([{"institution": "UNSW", "degree": "BSc"}]) == ["UNSW | BSc"]
    assert facts.education_lines(None) == []


def test_dropping_the_current_degree_is_an_error():
    resume = copy.deepcopy(RESUME_DATA)
    resume["education"] = ["Macquarie University | Bachelor of Commerce | 2021"]
    errors = tailor.check_facts(resume, "", RESUME, {})["errors"]
    assert any("leaves out University of Sydney" in e for e in errors)


def test_both_degrees_pass_and_render_on_their_own_lines():
    out = tailor.check_facts(copy.deepcopy(RESUME_DATA), "", RESUME, {})
    assert not any("ducation" in e for e in out["errors"])
    text = tailor.assemble_resume_text(out["resume"], {"personal": {"full_name": "Mei Chen"}})
    assert text.split("EDUCATION", 1)[1].strip().splitlines() == RESUME_DATA["education"]


def test_prompt_asks_for_every_qualification():
    assert '"education":["' in tailor._resume_shape({})


def test_pdf_shows_each_qualification_on_its_own_line():
    from applypilot.scoring import pdf
    text = tailor.assemble_resume_text(copy.deepcopy(RESUME_DATA), {"personal": {"full_name": "Mei Chen"}})
    html = pdf.build_html(pdf.parse_resume(text))
    for line in RESUME_DATA["education"]:
        assert f'<div class="edu">{line}</div>' in html


@pytest.mark.parametrize("line, tailored", [
    ("University of Sydney 2022 - Present", "University of Sydney | Bachelor of Commerce | 2022 - Present"),
    ("Western Sydney University Feb 2023 – Present",
     "Western Sydney University | Bachelor of Nursing | 2023 - Present"),
    ("Bachelor of Information Technology - University of Technology Sydney",
     "University of Technology Sydney | Bachelor of Information Technology"),
    ("Bachelor of Science (Computer Science) at Macquarie University", "Macquarie University | Bachelor of Science"),
    ("University of New South Wales Sydney", "University of New South Wales | Master of Data Science"),
    ("TAFE NSW, Certificate IV in Business, 2019", "TAFE NSW | Certificate IV in Business | 2019"),
])
def test_an_institution_kept_in_its_own_words_isnt_reported_missing(line, tailored):
    resume = f"Mei Chen\n\nEDUCATION\n{line}\n\nSKILLS\nExcel\n"
    assert facts.resume_institutions(resume), line  # it is found...
    assert facts.missing_institutions(resume, [tailored]) == []  # ...and the tailored line counts


def test_a_dropped_institution_is_still_caught():
    resume = "EDUCATION\nUniversity of Sydney 2024 - Present\nWestern Sydney University 2021\n\nSKILLS\nExcel\n"
    assert facts.missing_institutions(resume, ["University of Sydney | Master of Data Science"]) == [
        "Western Sydney University"]


@pytest.mark.parametrize("heading", ["EMPLOYMENT HISTORY", "VOLUNTEER EXPERIENCE", "SKILLS & TOOLS",
                                     "Leadership and Activities", "EXTRACURRICULAR"])
def test_work_after_education_isnt_counted_as_education(heading):
    resume = f"EDUCATION\nUniversity of Sydney 2024 - Present\n\n{heading}\nStudent Ambassador, Macquarie University\n"
    assert facts.resume_institutions(resume) == ["University of Sydney"]
