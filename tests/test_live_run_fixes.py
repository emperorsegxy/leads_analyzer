"""Generic fixtures for the live-run defects found on PR #14."""

from datetime import date

from leads_analyzer.evidence import avoid_disputed_contact_title, sanitize_pain_profile
from leads_analyzer.crews.pain_points_crew.pain_points_crew import BuyerPainProfile
from leads_analyzer.research_quality import (
    detect_lead_research_conflicts,
    extract_person_title_pairs,
    review_research,
)
from leads_analyzer.signal_recency import looks_like_report_metadata


LEAD = {
    "company_name": "Northwind Clinics",
    "company_website": "https://northwindclinics.example",
    "contact_name": "Priya Shah",
    "contact_title": "Managing Director",
    "employee_count": "11-50",
    "location": "Nairobi, Kenya",
    "industry": "Healthcare",
    "notes": "Founded in 2016 according to the lead list.",
}


def test_multi_person_line_does_not_smear_one_title_across_other_names():
    line = (
        "Omar Bekele, Chief Executive Officer, joined by Priya Shah and "
        "Lina Okoye [source: https://northwindclinics.example/team]"
    )
    pairs = extract_person_title_pairs(line, "Northwind Clinics")
    by_person = {person: title for person, title, _line in pairs}
    assert by_person == {"Omar Bekele": "Chief Executive Officer"}
    assert "Priya Shah" not in by_person
    assert "Lina Okoye" not in by_person


def test_two_people_keep_their_own_titles_on_one_line():
    line = "Omar Bekele (Chief Executive Officer), Priya Shah (Head, Clinical Operations)"
    pairs = extract_person_title_pairs(line, "Northwind Clinics")
    by_person = {person: title for person, title, _line in pairs}
    assert by_person["Omar Bekele"] == "Chief Executive Officer"
    assert "Head" in by_person["Priya Shah"]


def test_leadership_carry_forward_dedupes_the_same_person():
    report = """## Company Overview
Northwind Clinics runs outpatient sites. [source: https://northwindclinics.example/about]
"""
    corpus = """
**Omar Bekele**Chief Executive Officer
Omar Bekele, Chief Executive Officer [source: https://northwindclinics.example/team]
Omar Bekele, Chief Executive Officer, joined by Priya Shah and Lina Okoye
"""
    reviewed = review_research(
        report,
        lead=LEAD,
        research_corpus=corpus,
        today="2026-12-25",
    )
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    leadership = body.split("## Leadership", 1)[1]
    assert leadership.lower().count("omar bekele") == 1
    assert "Priya Shah, Chief Executive Officer" not in leadership
    role = [
        item
        for item in detect_lead_research_conflicts(LEAD, reviewed.report)
        if item.field == "contact_role"
    ]
    assert all("Chief Executive Officer" not in item.research_value or "Priya Shah" not in item.research_value for item in role)


def test_incorporation_year_conflict_survives_checked_report():
    report = """## Company Overview
- **Incorporation Year:** 2019 [source: https://registry.example/northwind]
- Founded in 2016 per lead notes [unverified]

## Lead vs Research Conflicts
- Year founded: lead notes 2016 vs researched incorporation year 2019. Both values kept.
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    assert "2016" in reviewed.fact_conflicts
    assert "2019" in reviewed.fact_conflicts
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    assert "2016" in body and "2019" in body
    assert "none detected" not in body.split("## Lead vs Research Conflicts", 1)[1].lower()


def test_dual_headcount_line_detects_researched_range():
    report = """## Company Overview
- **Company Size:** Lead: 11-50 | LinkedIn: 2-10, conflict noted [source: https://linkedin.example/northwind]
"""
    conflicts = detect_lead_research_conflicts(LEAD, report)
    employee = [item for item in conflicts if item.field == "employee_count"]
    assert employee
    assert employee[0].lead_value == "11-50"
    assert "2-10" in employee[0].research_value
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    assert "Employee count" in reviewed.fact_conflicts
    assert "2-10" in reviewed.fact_conflicts


def test_model_founding_conflict_is_preserved_when_labels_are_unusual():
    report = """## Company Overview
The registry lists a 2019 start. [source: https://registry.example/northwind]

## Lead vs Research Conflicts
- Year founded: lead input 2016 vs researched incorporation year 2019.
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    assert "2016" in reviewed.fact_conflicts
    assert "2019" in reviewed.fact_conflicts


def test_official_site_overview_is_not_tagged_not_this_company():
    report = """## Company Overview
**Overview:**
The firm serves the wider healthcare market and provides outpatient visits. [source: https://northwindclinics.example/about, unverified]
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    overview = [line for line in body.splitlines() if "wider healthcare market" in line][0]
    assert "[not this company]" not in overview.lower()
    assert "[source: https://northwindclinics.example/about, unverified]" not in overview
    assert "[source: https://northwindclinics.example/about]" in overview
    assert "[unverified]" not in overview


def test_product_heading_uses_source_on_the_following_line():
    report = """## Products & Services
1. **HomeReady intake**
   Guided preparation for new patients. [source: https://northwindclinics.example/homeready]
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    heading = [
        line for line in reviewed.report.splitlines() if "HomeReady intake" in line
    ][0]
    assert "[unverified]" not in heading


def test_disputed_contact_title_is_removed_from_buyer_context():
    text = "Priya Shah, Managing Director, owns clinic operations this quarter."
    cleaned = avoid_disputed_contact_title(
        text,
        "Priya Shah",
        "Managing Director",
        True,
    )
    assert "Managing Director" not in cleaned
    assert "Priya Shah" in cleaned
    profile = BuyerPainProfile(
        buyer_context=text,
        operational_pain_points=[],
        strategic_pain_points=[],
        primary_trigger="Clinic load is rising.",
        messaging_angle="Ask how sites are staffed.",
        discovery_questions=["Who owns intake?"],
    )
    sanitized = sanitize_pain_profile(
        profile,
        "## Leadership\n- Priya Shah, Head, Clinical Operations\nContact title is disputed.",
        lead={"contact_name": "Priya Shah", "contact_title": "Managing Director"},
        title_check="Contact title check: researched leadership disagrees with the lead input.",
    )
    assert "Managing Director" not in sanitized.buyer_context


def test_compiled_date_header_is_not_a_recent_signal():
    assert looks_like_report_metadata("**Compiled Date:** 2026-12-25")
    report = """# Northwind Clinics
**Compiled Date:** 2026-12-25

## Company Overview
Northwind Clinics runs outpatient sites. [source: https://northwindclinics.example/about]

## Service-Relevant Signals
- Opened a second clinic [date: 2026-09-01] [source: https://news.example/clinic]
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    assert "Compiled Date" not in reviewed.recency_notes
    assert "2026-09-01" in reviewed.recency_notes


def test_month_heading_is_kept_instead_of_run_date():
    report = """## Service-Relevant Signals
### July 2026
- Hired a clinic operations lead [date: 2026-12-25] [source: https://news.example/hire]
"""
    reviewed = review_research(
        report,
        lead=LEAD,
        recent_signals="- July 2026 hiring: clinic operations lead [source: https://news.example/hire]",
        today="2026-12-25",
    )
    signal_line = [
        line for line in reviewed.report.splitlines() if "clinic operations lead" in line
    ][0]
    assert "[date: 2026-12-25]" not in signal_line
    assert "2026-07-01" in signal_line
    assert "2026-07-01" in reviewed.recency_notes
    assert date(2026, 7, 1).isoformat() in reviewed.recent_signals
