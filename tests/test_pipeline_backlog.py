"""Offline checks for the general pipeline backlog.

Fixtures use invented companies so the rules stay independent of any one lead.
"""

from pathlib import Path
from types import SimpleNamespace

from crewai import Task

from leads_analyzer.crews.pain_points_crew.pain_points_crew import (
    BuyerPainProfile,
    PainPoint,
    StrategicPainPoint,
)
from leads_analyzer.evidence import (
    report_for_downstream,
    sanitize_pain_profile,
    sender_matches_company_person,
    strip_excluded_claims,
    text_reuses_excluded_claim,
)
from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow, _format_validation_markdown
from leads_analyzer.paths import (
    PROJECT_ROOT,
    clear_run_outputs,
    crew_output_file,
    output_dir,
)
from leads_analyzer.pipeline_logic import extract_research_corpus, research_inputs
from leads_analyzer.research_quality import (
    contact_title_check_notes,
    detect_lead_research_conflicts,
    extract_person_title_pairs,
    review_research,
)
from leads_analyzer.search_tool import (
    GuardedSerperTool,
    query_looks_malformed,
    sanitize_search_query,
    simplify_blocked_query,
)


NORTHWIND_LEAD = {
    "company_name": "Northwind Clinics",
    "company_website": "https://northwindclinics.example",
    "contact_name": "Priya Shah",
    "contact_title": "Managing Director",
    "employee_count": "51-200",
    "annual_revenue": "$5M-$10M",
    "location": "Nairobi, Kenya",
    "industry": "Healthcare",
    "notes": "Founded in 2016 according to the lead list.",
}

NORTHWIND_REPORT = """# Northwind Clinics — Company Intelligence Report

## Company Overview
- **Full Legal Name:** Northwind Clinics Ltd [source: https://northwindclinics.example/about]
- **Year Founded:** 2019 [source: https://northwindclinics.example/about]
- **Website:** https://northwindclinics.example [source: https://northwindclinics.example]
- **Headquarters Location:** Nairobi, Kenya [source: https://northwindclinics.example/about]
- **Employee Count:** 11-50 employees [source: https://linkedin.example/northwind]
- **Managing Director:** Priya Shah [unverified]; also reports indicate Priya Shah as CEO [source: https://news.example/northwind-ceo]
- **Overview:** [unverified]
Northwind Clinics runs outpatient sites in Nairobi. [source: https://northwindclinics.example/about]

## Leadership
- Priya Shah, Head, Clinical Operations [source: https://northwindclinics.example/team]

## Service-Relevant Signals
1. **Clinic expansion:** Northwind Clinics opened a second Nairobi site on 2026-09-01. [source: https://news.example/northwind-expansion] [date: 2026-09-01]
2. **Look-alike hiring:** A similarly named logistics firm is hiring drivers. [source: https://jobs.example/other] [not this company]

## Sources
1. Company site
2. LinkedIn
3. Uncited Directory
"""

NORTHWIND_CORPUS = """
## The team
**Priya Shah**Head, Clinical Operations
**Omar Bekele**Chief Executive Officer
**Lina Okoye**Head, Partnerships
[source: https://northwindclinics.example/team]
"""

HARBOUR_LEAD = {
    "company_name": "Harbour & Co",
    "company_website": "https://harbourco.example",
    "contact_name": "Elena Rossi",
    "contact_title": "CEO",
    "employee_count": "11-50",
    "location": "Lagos, Nigeria",
    "industry": "Logistics",
    "notes": "",
}

HARBOUR_REPORT = """## Company Overview
Harbour & Co is a Lagos freight broker. [source: https://harbourco.example]
Elena Rossi is CEO of Harbour & Co. [source: https://harbourco.example/team]
**Year Founded:** 2014 [source: https://harbourco.example/about]
**Website:** https://harbourco.example
**Employee Count:** 11-50 employees [source: https://harbourco.example/about]
**Headquarters Location:** Lagos, Nigeria [source: https://harbourco.example]

## Leadership
- Elena Rossi, CEO [source: https://harbourco.example/team]
- Jonah Ade, Head, Operations [source: https://harbourco.example/team]
"""


def test_pain_observed_without_supporting_url_is_relabelled_inferred():
    profile = BuyerPainProfile(
        buyer_context="The buyer runs clinic operations.",
        operational_pain_points=[
            PainPoint(
                description="Leads sit unworked because nobody owns the inbox.",
                urgency="high",
                consequence="lost bookings",
                evidence_type="observed",
                source_signal="Industry Weekly, 1 Sep 2026",
                catalogue_relevance="outside catalogue",
            )
        ],
        strategic_pain_points=[
            StrategicPainPoint(
                description="Competitors already offer a corporate clinic track.",
                urgency="high",
                driver="market pressure",
                evidence_type="Observed",
                source_signal="Trade press roundup",
                catalogue_relevance="outside catalogue",
            )
        ],
        primary_trigger="Inbox ownership is unclear.",
        messaging_angle="Ask how intake is owned.",
        discovery_questions=["Who owns new enquiries?"],
    )
    cleaned = sanitize_pain_profile(profile, NORTHWIND_REPORT)
    assert cleaned.operational_pain_points[0].evidence_type == "inferred"
    assert cleaned.operational_pain_points[0].source_signal.lower().startswith("inferred")
    assert cleaned.strategic_pain_points[0].evidence_type == "inferred"


def test_pain_observed_with_supporting_research_url_stays_observed():
    report = """## Service-Relevant Signals
- Northwind Clinics opened a second Nairobi site on 2026-09-01. [source: https://news.example/northwind-expansion] [date: 2026-09-01]
"""
    profile = BuyerPainProfile(
        buyer_context="The buyer is opening sites.",
        operational_pain_points=[
            PainPoint(
                description="A second Nairobi site increases coordination load.",
                urgency="medium",
                consequence="handoffs slip",
                evidence_type="observed",
                source_signal="https://news.example/northwind-expansion",
                catalogue_relevance="outside catalogue",
            )
        ],
        strategic_pain_points=[],
        primary_trigger="The second site opened this quarter.",
        messaging_angle="Ask how the new site is staffed.",
        discovery_questions=["How is the new site run?"],
    )
    cleaned = sanitize_pain_profile(profile, report)
    assert cleaned.operational_pain_points[0].evidence_type == "observed"


def test_pain_prompts_forbid_independent_search_and_false_observed_labels():
    text = (
        Path(__file__).resolve().parents[1]
        / "src/leads_analyzer/crews/pain_points_crew/config/tasks.yaml"
    ).read_text(encoding="utf-8").lower()
    assert "do not run independent web searches" in text
    assert "never" in text and "observed" in text
    assert "verifiable url" in text or "supporting url" in text
    crew_src = (
        Path(__file__).resolve().parents[1]
        / "src/leads_analyzer/crews/pain_points_crew/pain_points_crew.py"
    ).read_text(encoding="utf-8")
    assert "SerperDevTool" not in crew_src
    assert "GuardedSerperTool" not in crew_src


def test_scraped_leadership_from_earlier_tasks_is_kept_in_the_report():
    compiled = """## Company Overview
Northwind Clinics runs outpatient sites. [source: https://northwindclinics.example/about]
- **Managing Director:** Priya Shah [source: lead input]
"""
    reviewed = review_research(
        compiled,
        lead=NORTHWIND_LEAD,
        research_corpus=NORTHWIND_CORPUS,
        today="2026-12-24",
    )
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    assert "Leadership" in body
    assert "Omar Bekele" in body
    assert "Chief Executive Officer" in body
    assert "Lina Okoye" in body
    assert "Head, Clinical Operations" in body
    assert "Head, Partnerships" in body


def test_stale_contact_title_is_surfaced_before_email_drafting():
    notes = contact_title_check_notes(NORTHWIND_LEAD, NORTHWIND_REPORT)
    assert "disagrees with the lead input" in notes
    assert "Managing Director" in notes
    assert "Head, Clinical Operations" in notes
    flow = LeadsAnalyzerFlow()
    flow.state.company_name = NORTHWIND_LEAD["company_name"]
    flow.state.contact_name = NORTHWIND_LEAD["contact_name"]
    flow.state.contact_title = NORTHWIND_LEAD["contact_title"]
    flow.state.research_report = NORTHWIND_REPORT
    flow.state.contact_title_check = notes
    email = SimpleNamespace(subject_line="Subject", body="Body", word_count=160)
    for payload in (flow._email_drafter_inputs("", [], []), flow._email_validator_inputs(email, 1)):
        assert payload["contact_title"] == "Managing Director"
        assert "Head, Clinical Operations" in payload["contact_title_check"]


def test_matching_contact_title_is_not_flagged_for_harbour():
    notes = contact_title_check_notes(HARBOUR_LEAD, HARBOUR_REPORT)
    assert "was not contradicted" in notes


def test_sender_name_overlap_is_a_non_blocking_reviewer_warning():
    match = sender_matches_company_person("Jonah Ade", HARBOUR_REPORT)
    assert match == "Jonah Ade"
    markdown = _format_validation_markdown(
        1,
        SimpleNamespace(subject_line="Hello", body="Body"),
        SimpleNamespace(
            verdict="passed",
            grounded=None,
            warm=None,
            genuinely_human=None,
            kind=None,
            brief=None,
            on_business=None,
            specific=None,
            urgent=None,
            style=None,
            blocking_issues=[],
        ),
        True,
        warnings=[
            "Reviewer warning: the configured sender name matches Jonah Ade at the lead company."
        ],
        contact_title_check="Contact title check: lead input was not contradicted.",
    )
    assert "Reviewer warnings" in markdown
    assert "Jonah Ade" in markdown
    assert "Computed pass:** True" in markdown


def test_founding_year_website_headcount_location_and_title_conflicts_are_detected():
    lead = dict(NORTHWIND_LEAD)
    lead["location"] = "Kampala, Uganda"
    lead["company_website"] = "https://old-northwind.example"
    report = NORTHWIND_REPORT.replace(
        "**Website:** https://northwindclinics.example",
        "**Website:** https://northwindclinics.example",
    )
    conflicts = detect_lead_research_conflicts(lead, report)
    fields = {item.field for item in conflicts}
    assert "founding_year" in fields
    assert "employee_count" in fields
    assert "location" in fields
    assert "website" in fields
    assert "contact_role" in fields
    reviewed = review_research(report, lead=lead, today="2026-12-24")
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    assert "Lead vs Research Conflicts" in body
    assert "2016" in reviewed.fact_conflicts
    assert "2019" in reviewed.fact_conflicts
    assert "Kampala" in reviewed.fact_conflicts
    assert "old-northwind.example" in reviewed.fact_conflicts


def test_harbour_matching_fields_do_not_create_false_conflicts():
    conflicts = detect_lead_research_conflicts(HARBOUR_LEAD, HARBOUR_REPORT)
    fields = {item.field for item in conflicts}
    assert "founding_year" not in fields
    assert "website" not in fields
    assert "location" not in fields
    assert "employee_count" not in fields
    assert "contact_role" not in fields


def test_sourced_claim_is_not_left_unverified_and_sources_keep_urls():
    reviewed = review_research(NORTHWIND_REPORT, lead=NORTHWIND_LEAD, today="2026-12-24")
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    ceo_line = [line for line in body.splitlines() if "reports indicate Priya Shah as CEO" in line][0]
    assert "[source: https://news.example/northwind-ceo]" in ceo_line
    assert "[unverified]" not in ceo_line
    sources = body.split("## Sources", 1)[1]
    assert "https://northwindclinics.example/about" in sources
    assert "Uncited Directory" not in sources
    assert "[missing URL]" in reviewed.report or "https://" in sources


def test_named_source_without_url_is_flagged_missing_url():
    report = """## Company Overview
Harbour & Co opened a bonded warehouse. [source: Harbour Gazette]
## Sources
- Harbour Gazette
"""
    reviewed = review_research(report, lead=HARBOUR_LEAD, today="2026-12-24")
    assert "Harbour Gazette" in reviewed.report
    assert "[missing URL]" in reviewed.report
    line = [item for item in reviewed.report.splitlines() if "bonded warehouse" in item][0]
    assert "[unverified]" not in line


def test_not_this_company_claims_are_stripped_from_downstream_evidence():
    reviewed = review_research(NORTHWIND_REPORT, lead=NORTHWIND_LEAD, today="2026-12-24")
    downstream = report_for_downstream(reviewed.report)
    assert "[not this company]" not in downstream.lower() or "excluded" in downstream.lower()
    assert "similarly named logistics firm is hiring drivers" not in downstream
    reuse = (
        "Name searches yield the similarly named logistics firm hiring drivers, "
        "so verification is weak."
    )
    assert text_reuses_excluded_claim(reuse, reviewed.report)
    stripped = strip_excluded_claims(reviewed.report)
    assert "hiring drivers" not in stripped


def test_crew_output_file_is_relative_and_survives_crewai_slash_stripping():
    relative = crew_output_file("research_report.md")
    assert relative == "output/research_report.md"
    assert not relative.startswith("/")
    task = Task(description="compile", expected_output="report", output_file=relative)
    assert task.output_file == "output/research_report.md"
    absolute = str(PROJECT_ROOT / "output" / "research_report.md")
    stripped = Task(description="compile", expected_output="report", output_file=absolute)
    assert not stripped.output_file.startswith("/")
    for crew_file in (
        "src/leads_analyzer/crews/researcher_crew/research_crew.py",
        "src/leads_analyzer/crews/pain_points_crew/pain_points_crew.py",
        "src/leads_analyzer/crews/qualification_crew/qualification_crew.py",
        "src/leads_analyzer/crews/pain_rating_crew/pain_rating_crew.py",
        "src/leads_analyzer/crews/service_matching_crew/service_matching_crew.py",
        "src/leads_analyzer/crews/email_drafter_crew/email_drafter_crew.py",
    ):
        text = (PROJECT_ROOT / crew_file).read_text(encoding="utf-8")
        assert "crew_output_file(" in text
        assert "str(output_dir()" not in text


def test_clear_run_outputs_removes_stale_disqualified_and_prior_artifacts(tmp_path, monkeypatch):
    out = output_dir()
    stale = out / "disqualified.md"
    prior = out / "outreach_email.md"
    stale.write_text("old disqualified", encoding="utf-8")
    prior.write_text("old email", encoding="utf-8")
    removed = clear_run_outputs()
    assert stale in removed or not stale.exists()
    assert not stale.exists()
    assert not prior.exists()


def test_search_query_sanitizer_retries_blocked_quoted_patterns():
    quoted = '"northwindclinics.example" "clinic ops" OR intake'
    assert '"' in quoted
    simplified = simplify_blocked_query(quoted)
    assert '"' not in simplified
    assert "OR" not in simplified.split()
    assert "northwindclinics.example" in simplified
    assert sanitize_search_query("  site:https://harbourco.example/jobs  ") == "site:harbourco.example/jobs"
    assert query_looks_malformed("")
    assert query_looks_malformed("site:")
    tool = GuardedSerperTool()
    empty = tool._run(search_query="  ")
    assert empty["organic"] == []
    assert "malformed" in empty["error"]


def test_research_corpus_keeps_earlier_task_text():
    result = SimpleNamespace(
        raw="final",
        tasks_output=[
            SimpleNamespace(name="company_profile_task", raw=NORTHWIND_CORPUS),
            SimpleNamespace(name="research_report_task", raw="## Company Overview\nshort"),
        ],
    )
    corpus = extract_research_corpus(result)
    assert "Omar Bekele" in corpus
    assert "short" in corpus


def test_flow_research_inputs_include_contact_title_check():
    flow = LeadsAnalyzerFlow()
    flow.state.contact_title_check = "Contact title check: disputed."
    inputs = research_inputs(flow.state)
    assert inputs["contact_title_check"] == "Contact title check: disputed."


def test_markdown_team_lines_yield_person_and_title():
    pairs = extract_person_title_pairs(
        "**Priya Shah**Head, Clinical Operations\n**Omar Bekele**Chief Executive Officer",
        "Northwind Clinics",
    )
    people = {person: title for person, title, _line in pairs}
    assert people["Priya Shah"].startswith("Head")
    assert "Chief Executive Officer" in people["Omar Bekele"]


def test_src_does_not_hardcode_diagnostic_lead_names():
    root = Path(__file__).resolve().parents[1] / "src"
    banned = ("AXP Africa", "axpafrica", "Judith Eyo", "Hakeem Sadiku", "Joy Coker")
    for path in root.rglob("*"):
        if path.suffix not in {".py", ".yaml", ".yml"}:
            continue
        text = path.read_text(encoding="utf-8")
        for token in banned:
            assert token not in text, f"{path} contains diagnostic lead token {token}"
