"""Offline checks for run archiving and the live-run quality cleanups."""

from datetime import date, datetime, timezone
from pathlib import Path

from leads_analyzer.crews.pain_points_crew.pain_points_crew import (
    BuyerPainProfile,
    PainPoint,
)
from leads_analyzer.evidence import sanitize_pain_profile
from leads_analyzer.paths import (
    archive_run_outputs,
    build_run_meta,
    company_slug,
    unique_run_archive_dir,
)
from leads_analyzer.research_quality import (
    extract_model_conflict_lines,
    extract_person_title_pairs,
    extract_urls,
    merge_model_conflicts,
    review_research,
)
from leads_analyzer.signal_recency import annotate_signal_line, parse_as_of_period


LEAD = {
    "company_name": "Northwind Clinics",
    "company_website": "https://northwindclinics.example",
    "contact_name": "Priya Shah",
    "contact_title": "Managing Director",
    "employee_count": "11-50",
    "location": "Nairobi, Kenya",
    "industry": "Healthcare",
    "notes": "Founded in 2016 according to the lead list.",
    "threshold": 60,
}


def test_archive_run_outputs_copies_artifacts_and_writes_meta(tmp_path):
    output = tmp_path / "output"
    runs = tmp_path / "runs"
    output.mkdir()
    (output / "research_report.md").write_text("report", encoding="utf-8")
    (output / "disqualified.md").write_text("no", encoding="utf-8")
    when = datetime(2026, 12, 25, 9, 30, 0, tzinfo=timezone.utc)
    meta = build_run_meta(
        lead=LEAD,
        qualified=False,
        qualification_score=42,
        qualification_threshold=60,
        timestamp=when,
        commit_sha="abc123",
    )
    archive = archive_run_outputs(
        source_dir=output,
        runs_root=runs,
        company_name=LEAD["company_name"],
        meta=meta,
        now=when,
    )
    assert archive == runs / "20261225_093000_northwind-clinics"
    assert (archive / "research_report.md").read_text(encoding="utf-8") == "report"
    assert (archive / "disqualified.md").exists()
    payload = (archive / "run_meta.json").read_text(encoding="utf-8")
    assert '"qualified": false' in payload
    assert '"qualification_score": 42' in payload
    assert '"qualification_threshold": 60' in payload
    assert '"git_commit": "abc123"' in payload
    assert "research_report.md" in payload
    assert "Northwind Clinics" in payload
    assert (output / "research_report.md").exists()


def test_archive_collision_gets_a_numeric_suffix(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    first = unique_run_archive_dir(runs, "20261225_093000", "northwind-clinics")
    first.mkdir()
    second = unique_run_archive_dir(runs, "20261225_093000", "northwind-clinics")
    assert second.name == "20261225_093000_northwind-clinics_2"


def test_qualified_run_meta_includes_service_and_email_fields():
    meta = build_run_meta(
        lead=LEAD,
        qualified=True,
        qualification_score=78,
        qualification_threshold=60,
        recommended_service="Clinic operations design",
        email_passed=True,
        email_iteration=2,
        commit_sha=None,
    )
    assert meta["recommended_service"] == "Clinic operations design"
    assert meta["email_validation_passed"] is True
    assert meta["email_iteration"] == 2
    assert meta["git_commit"] is None
    assert company_slug("Harbour & Co") == "harbour-co"


def test_runs_directory_is_gitignored():
    text = (Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
    assert "runs/" in text.splitlines() or "runs/" in text


def test_leadership_rejects_place_fragments_and_product_orgs():
    text = "\n".join(
        [
            "Headquarters Location: based in Cedar El-Ridge [source: https://news.example/hq]",
            "Cedar El-Ridge, CEO hosted a summit [source: https://news.example/summit]",
            "Northbridge Mutual, regional mortgage product (HomeSafe®) [source: https://news.example/product]",
            "Amina Okonkwo, Chief Executive Officer [source: https://northwindclinics.example/team]",
        ]
    )
    pairs = extract_person_title_pairs(text, "Northwind Clinics")
    people = {person: title for person, title, _line in pairs}
    assert "Amina Okonkwo" in people
    assert all("Cedar" not in person for person in people)
    assert all("Northbridge" not in person for person in people)
    assert all("HomeSafe" not in title for title in people.values())


def test_leadership_keeps_richest_title_for_the_same_person():
    report = """## Company Overview
Northwind Clinics runs outpatient sites. [source: https://northwindclinics.example/about]

## Leadership
- Amina Okonkwo, Managing Director & Chief Executive Officer [source: https://northwindclinics.example/team]
- Amina Okonkwo, CEO [source: https://news.example/ceo]
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    leadership = body.split("## Leadership", 1)[1].split("## ", 1)[0]
    assert leadership.lower().count("amina okonkwo") == 1
    assert "Managing Director & Chief Executive Officer" in leadership
    assert "Amina Okonkwo, CEO" not in leadership


def test_hyphenated_person_name_is_still_kept():
    pairs = extract_person_title_pairs(
        "Layla El-Sayed, Managing Director [source: https://northwindclinics.example/team]",
        "Northwind Clinics",
    )
    assert pairs
    assert pairs[0][0] == "Layla El-Sayed"
    assert "Managing Director" in pairs[0][1]


def test_conflict_table_header_is_not_merged_as_a_conflict():
    report = """## Company Overview
Harbour clinics opened in 2019. [source: https://registry.example/northwind]

## Lead vs Research Conflicts
| Field | Lead Input | Researched Value | Status |
|---|---|---|---|
| Year Founded | 2016 | 2019 | CONFLICT |
"""
    lines = extract_model_conflict_lines(report)
    assert not any("Lead Input | Researched Value" in line for line in lines)
    merged = merge_model_conflicts([], report)
    rendered = " ".join(item.render() for item in merged)
    assert "see model conflict" not in rendered
    assert "| Field |" not in rendered


def test_founding_year_header_does_not_present_lead_year_as_confirmed():
    report = """## Company Overview
- **Year Founded:** 2016 [source: https://press.example/northwind-profile]
- **Incorporation Year:** 2019 [source: https://registry.example/northwind]
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    header = [line for line in body.splitlines() if "Year Founded" in line][0]
    assert "2016" in reviewed.fact_conflicts
    assert "2019" in reviewed.fact_conflicts
    assert "disputed" in header.lower()
    assert "2016" in header and "2019" in header
    assert "[source: https://press.example/northwind-profile]" not in header


def test_absence_and_ungrounded_operational_pains_are_downgraded():
    report = """## Service-Relevant Signals
- Northwind Clinics relaunched its employer wellness plan in 2026. [source: https://news.example/northwind-relaunch] [date: 2026-09-01]
"""
    profile = BuyerPainProfile(
        buyer_context="The buyer runs clinic operations.",
        operational_pain_points=[
            PainPoint(
                description=(
                    "The employer plan has no standardised employer intake, "
                    "eligibility criteria, or underwriting workflow."
                ),
                urgency="high",
                consequence="slow onboarding",
                evidence_type="observed",
                source_signal="https://news.example/northwind-relaunch",
                catalogue_relevance="outside catalogue",
            ),
            PainPoint(
                description=(
                    "There is no public evidence of a single named corporate "
                    "employer client, and the board-facing KPI is unclear this quarter."
                ),
                urgency="medium",
                consequence="weak proof",
                evidence_type="Observed",
                source_signal="https://news.example/northwind-relaunch",
                catalogue_relevance="outside catalogue",
            ),
        ],
        strategic_pain_points=[],
        primary_trigger="The wellness plan relaunched.",
        messaging_angle="Ask how employers join.",
        discovery_questions=["Who owns employer intake?"],
    )
    cleaned = sanitize_pain_profile(profile, report)
    assert cleaned.operational_pain_points[0].evidence_type == "inferred"
    assert cleaned.operational_pain_points[1].evidence_type == "inferred"


def test_malformed_sources_and_truncated_urls_are_cleaned():
    report = """## Company Overview
Northwind Clinics published an originating underwriting note. [source: https://northwindclinics.example/originating-underwriting/note]
A second line cites a truncated copy https://northwindclinics.example/orig [source: https://northwindclinics.example/originating-underwriting/note]
Hiring is active [source: []]

## Sources
- [
- [ [missing URL]
- https://northwindclinics.example/orig
- https://northwindclinics.example/originating-underwriting/note
"""
    reviewed = review_research(report, lead=LEAD, today="2026-12-25")
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    sources = body.split("## Sources", 1)[1]
    assert "- [" not in sources
    assert "[missing URL]" not in sources or "https://" in sources
    assert "[source: []]" not in reviewed.report
    urls = extract_urls(reviewed.report)
    assert "https://northwindclinics.example/originating-underwriting/note" in urls
    assert "https://northwindclinics.example/orig" not in urls
    assert all("[source:" not in url for url in urls)


def test_iso_date_range_keeps_both_ends_in_stale_label():
    span = parse_as_of_period("[as-of: 2025-01-01 to 2025-12-31]")
    assert span == (date(2025, 1, 1), date(2025, 12, 31))
    annotated = annotate_signal_line(
        "Hiring continued through the year [as-of: 2025-01-01 to 2025-12-31] "
        "[source: https://jobs.example/northwind]",
        date(2026, 12, 25),
    )
    assert "2025-01-01 to 2025-12-31" in annotated
    assert "dated 2025-01-01 to 2025-01-01" not in annotated
