import re
from types import SimpleNamespace

from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow
from leads_analyzer.pipeline_logic import research_inputs
from leads_analyzer.research_quality import (
    detect_contradictions,
    detect_lead_research_conflicts,
    employee_spans_conflict,
    extract_person_title_pairs,
    extract_research_location_text,
    parse_employee_span,
    research_report_citation_guardrail,
    review_research,
)


WAKANOW_REPORT = """# Company intelligence report

## Company Overview
Wakanow.com Limited, founded in 2008, based in Lagos. Online travel company, scale-up stage, about 51–200 employees.

## Geographic Presence
Nigeria, plus Ghana, Sierra Leone, Liberia, Gambia, Côte d'Ivoire, Benin, Cameroon, Senegal, UAE, UK, US and Saudi Arabia.

## Industries Served
Online travel.

## Revenue Range
- Low: ~$35M (FY2024, ₦53.54bn)
- Mid: ~$43M (FY2025, ₦65.21bn)
- High: ~$55M (projected FY2026)
Confidence: medium. Figures are self-reported.

## Products & Services
- Consumer travel: flights, stays, holidays, visas, Umrah, Pay Small Small, WakaPoints, Prime Club
- Kalabash54 travel fintech: super-app, prepaid cards, wallets, merchant payment gateway
- B2B: affiliates, corporate travel, channel partnerships

## Key Differentiators
- Uses Lufthansa Group's NDC
- Authorised by Saudi Arabia to issue Umrah visas
- Multi-entity structure and local currency payments

## Research Gaps
- No audited accounts, customer counts, booking volumes or independent analyst estimates

## Service-Relevant Signals
- Expanding into several countries
- Hiring for fintech partnerships
- Negative customer service reviews on third-party sites
- Operations getting more complex as service lines grow
- Explicit need for improved reputation management
- Growing without extra hiring
"""

WAKANOW_LEAD = {
    "company_name": "Wakanow",
    "employee_count": "200-500",
    "annual_revenue": "$10M-$50M",
    "location": "Lagos, Nigeria",
    "industry": "Travels",
}


def test_unsourced_key_claims_are_marked_unverified():
    reviewed = review_research(WAKANOW_REPORT, lead=WAKANOW_LEAD)
    assert "51–200 employees. [unverified]" in reviewed.report
    assert "Founded in 2008" not in reviewed.report or "[unverified]" in reviewed.report
    assert any("51–200 employees" in claim for claim in reviewed.unverified_claims)
    assert "Research Quality Checks" in reviewed.report
    assert "Unverified Claims" in reviewed.report


def test_sourced_claims_keep_their_source_and_are_not_marked_unverified():
    report = """## Company Overview
Wakanow.com Limited, founded in 2008 [source: https://www.wakanow.com/en/about-us].
About 51–200 employees [source: LinkedIn company page].
"""
    reviewed = review_research(report, lead=WAKANOW_LEAD)
    assert "[source: https://www.wakanow.com/en/about-us]" in reviewed.report
    assert "About 51–200 employees [source: LinkedIn company page]" in reviewed.report
    assert "About 51–200 employees [source: LinkedIn company page] [unverified]" not in reviewed.report
    assert "https://www.wakanow.com/en/about-us" in reviewed.sources
    assert "LinkedIn company page" in reviewed.sources


def test_research_gaps_are_not_rewritten_as_unverified_facts():
    reviewed = review_research(WAKANOW_REPORT, lead=WAKANOW_LEAD)
    gaps = reviewed.report.split("## Research Gaps", 1)[1].split("## Service-Relevant Signals", 1)[0]
    assert "[unverified]" not in gaps


def test_wakanow_headcount_conflict_is_surfaced():
    conflicts = detect_lead_research_conflicts(WAKANOW_LEAD, WAKANOW_REPORT)
    employee = [item for item in conflicts if item.field == "employee_count"]
    assert employee
    assert employee[0].lead_value == "200-500"
    assert "51" in employee[0].research_value
    reviewed = review_research(WAKANOW_REPORT, lead=WAKANOW_LEAD)
    assert "Employee count" in reviewed.fact_conflicts
    assert "200-500" in reviewed.fact_conflicts
    assert "disputed" in reviewed.fact_conflicts
    assert "Lead vs Research Conflicts" in reviewed.report


def test_overlapping_contained_headcount_is_not_a_conflict():
    assert parse_employee_span("200-500") == (200, 500)
    assert parse_employee_span("about 51–200 employees") == (51, 200)
    assert employee_spans_conflict((200, 500), (51, 200)) is True
    assert employee_spans_conflict((51, 200), (80, 120)) is False
    assert employee_spans_conflict((200, 500), (200, 500)) is False


def test_overlapping_revenue_is_not_flagged_as_a_conflict():
    conflicts = detect_lead_research_conflicts(WAKANOW_LEAD, WAKANOW_REPORT)
    assert all(item.field != "annual_revenue" for item in conflicts)


def test_inferences_are_labelled_and_hiring_contradiction_is_flagged():
    reviewed = review_research(
        WAKANOW_REPORT,
        lead=WAKANOW_LEAD,
        recent_signals="Wakanow is hiring for fintech partnerships.",
    )
    assert "Explicit need for improved reputation management" in reviewed.report
    assert "[inference:" in reviewed.report
    contradictions = detect_contradictions(reviewed.report, reviewed.recent_signals)
    assert any("without extra hiring" in item for item in contradictions)
    assert "Contradiction:" in reviewed.fact_conflicts
    assert "[unverified]" in reviewed.recent_signals
    assert "not confirmed recent" in reviewed.recent_signals


def test_review_research_dates_stale_events_outside_service_relevant_signals():
    report = """## Company Overview
Wakanow received a $40M investment from Carlyle in December 2018 [source: https://example.com/carlyle-2018]
## Geographic Presence
Planned expansion into the UK, Senegal and Côte d'Ivoire in 2023.
## Service-Relevant Signals
- Hiring for fintech partnerships [date: 2026-10] [source: https://example.com/hiring]
"""
    reviewed = review_research(
        report,
        recent_signals="- Hiring for fintech partnerships [date: 2026-10] [source: https://example.com/hiring]",
        today="2026-12-24",
    )
    assert "2018" in reviewed.recency_notes
    assert "stale=" in reviewed.recency_notes
    assert "[stale:" in reviewed.report


def test_citation_guardrail_marks_an_unsourced_report():
    ok, annotated = research_report_citation_guardrail(SimpleNamespace(raw=WAKANOW_REPORT))
    assert ok is True
    assert "[unverified]" in annotated
    empty_ok, message = research_report_citation_guardrail(SimpleNamespace(raw="  "))
    assert empty_ok is False
    assert "empty" in message.lower()


def test_review_research_is_stable_when_run_twice():
    first = review_research(WAKANOW_REPORT, lead=WAKANOW_LEAD)
    second = review_research(first.report, lead=WAKANOW_LEAD)
    assert second.report.count("## Research Quality Checks") == 1
    assert "51–200 employees. [unverified]" in second.report
    assert "51–200 employees. [unverified] [unverified]" not in second.report
    assert "Employee count" in second.fact_conflicts


def test_research_and_later_crew_placeholders_are_supplied():
    import re
    from pathlib import Path

    def placeholders(crew_name: str) -> set[str]:
        found: set[str] = set()
        root = Path(__file__).resolve().parents[1] / "src" / "leads_analyzer" / "crews" / crew_name / "config"
        for filename in ("tasks.yaml", "agents.yaml"):
            text = (root / filename).read_text(encoding="utf-8")
            found.update(re.findall(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}", text))
        return found

    research_inputs_supplied = {
        "company_name",
        "company_website",
        "service_catalogue",
        "contact_name",
        "contact_title",
        "employee_count",
        "annual_revenue",
        "location",
        "industry",
        "funding_stage",
        "notes",
        "today",
    }
    assert placeholders("researcher_crew") <= research_inputs_supplied

    flow = LeadsAnalyzerFlow()
    later = set(research_inputs(flow.state))
    later.update({
        "buyer_context",
        "primary_trigger",
        "operational_pain_points",
        "strategic_pain_points",
        "lead_pain",
        "lead_pain_reasoning",
        "messaging_angle",
        "service_catalogue",
    })
    for crew_name in (
        "qualification_crew",
        "pain_points_crew",
        "pain_rating_crew",
        "service_matching_crew",
    ):
        missing = placeholders(crew_name) - later
        assert missing == set(), f"{crew_name} missing inputs: {missing}"


def test_downstream_inputs_include_citation_and_conflict_notes():
    flow = LeadsAnalyzerFlow()
    flow.state.company_name = "Wakanow"
    flow.state.employee_count = "200-500"
    flow.state.research_report = "report"
    flow.state.citation_notes = "Unverified claims are marked [unverified]."
    flow.state.fact_conflicts = "Employee count is disputed."
    flow.state.today = "2026-12-24"
    flow.state.recency_notes = "Undated signals are not confirmed recent."
    inputs = research_inputs(flow.state)
    assert inputs["citation_notes"] == flow.state.citation_notes
    assert inputs["fact_conflicts"] == flow.state.fact_conflicts
    assert inputs["today"] == "2026-12-24"
    assert inputs["recency_notes"] == flow.state.recency_notes
    assert inputs["employee_count"] == "200-500"

    email = SimpleNamespace(subject_line="Subject", body="Body", word_count=160)
    drafter = flow._email_drafter_inputs("", [], [])
    validator = flow._email_validator_inputs(email, 1)
    for payload in (drafter, validator):
        assert payload["citation_notes"] == flow.state.citation_notes
        assert payload["fact_conflicts"] == flow.state.fact_conflicts
        assert payload["today"] == "2026-12-24"
        assert payload["recency_notes"] == flow.state.recency_notes


WAKANOW_LEADERSHIP_REPORT = """# Company intelligence report

## Company Overview
Wakanow.com Limited, founded in 2008, based in Lagos. Online travel company.
Adebayo Adedeji is Group CEO of Wakanow [source: https://example.com/group-ceo].
Adenike Macaulay became CEO of Wakanow Nigeria in January 2023 [source: https://example.com/nigeria-ceo].

## Geographic Presence
Nigeria, plus Ghana.

## Service-Relevant Signals
- Hiring for fintech partnerships [date: 2026-10] [source: https://example.com/hiring]
"""

WAKANOW_CONTACT_LEAD = {
    "company_name": "Wakanow",
    "contact_name": "Adebayo Adedeji",
    "contact_title": "CEO",
    "employee_count": "200-500",
    "annual_revenue": "$10M-$50M",
    "location": "Lagos, Nigeria",
    "industry": "Travels",
}


def test_sample_lead_uses_group_ceo_title():
    from leads_analyzer.main import SAMPLE_LEAD

    assert SAMPLE_LEAD["contact_name"] == "Adebayo Adedeji"
    assert SAMPLE_LEAD["contact_title"] == "Group CEO"


def test_wakanow_ceo_title_conflicts_with_nigeria_ceo_research():
    conflicts = detect_lead_research_conflicts(
        WAKANOW_CONTACT_LEAD,
        WAKANOW_LEADERSHIP_REPORT,
    )
    role = [item for item in conflicts if item.field == "contact_role"]
    assert role
    rendered = " ".join(item.render() for item in role)
    assert "Adebayo Adedeji" in rendered
    assert "CEO" in rendered
    assert "Adenike Macaulay" in rendered
    assert "Group CEO" in rendered
    reviewed = review_research(WAKANOW_LEADERSHIP_REPORT, lead=WAKANOW_CONTACT_LEAD)
    assert "Contact title" in reviewed.fact_conflicts
    assert "Adenike Macaulay" in reviewed.fact_conflicts
    assert "do not overwrite" in reviewed.fact_conflicts
    assert "Lead vs Research Conflicts" in reviewed.report
    # The lead input itself is not rewritten.
    assert WAKANOW_CONTACT_LEAD["contact_title"] == "CEO"


def test_group_ceo_lead_still_flags_a_different_ceo_in_research():
    # Research confirms Adebayo Adedeji is Group CEO. Adenike Macaulay holding
    # a different CEO role is a separate job, so the lead title is not disputed.
    lead = dict(WAKANOW_CONTACT_LEAD)
    lead["contact_title"] = "Group CEO"
    reviewed = review_research(WAKANOW_LEADERSHIP_REPORT, lead=lead)
    role = [
        item
        for item in detect_lead_research_conflicts(lead, WAKANOW_LEADERSHIP_REPORT)
        if item.field == "contact_role"
    ]
    assert role == []
    assert "Contact title" not in reviewed.fact_conflicts
    assert lead["contact_title"] == "Group CEO"


def test_matching_contact_title_is_not_a_conflict():
    report = """## Company Overview
Adebayo Adedeji is Group CEO of Wakanow [source: https://example.com/group-ceo].
"""
    lead = {
        "company_name": "Wakanow",
        "contact_name": "Adebayo Adedeji",
        "contact_title": "Group CEO",
    }
    conflicts = detect_lead_research_conflicts(lead, report)
    assert all(item.field != "contact_role" for item in conflicts)


def test_email_stages_receive_contact_role_conflict_notes():
    flow = LeadsAnalyzerFlow()
    flow.state.company_name = "Wakanow"
    flow.state.contact_name = "Adebayo Adedeji"
    flow.state.contact_title = "Group CEO"
    reviewed = review_research(
        """## Company Overview
Adenike Macaulay became CEO of Wakanow Nigeria in January 2023 [source: https://example.com/nigeria-ceo].
""",
        lead={
            "company_name": "Wakanow",
            "contact_name": "Adebayo Adedeji",
            "contact_title": "Group CEO",
        },
    )
    flow.state.fact_conflicts = reviewed.fact_conflicts
    email = SimpleNamespace(subject_line="Subject", body="Body", word_count=160)
    drafter = flow._email_drafter_inputs("", [], [])
    validator = flow._email_validator_inputs(email, 1)
    for payload in (drafter, validator):
        assert payload["contact_title"] == "Group CEO"
        assert "Contact title" in payload["fact_conflicts"]
        assert "Adenike Macaulay" in payload["fact_conflicts"]
        assert payload["contact_title"] != "CEO"


GROUP_CEO_LEAD = {
    "company_name": "Wakanow",
    "contact_name": "Adebayo Adedeji",
    "contact_title": "Group CEO",
    "location": "Lagos, Nigeria",
}


def _location_conflicts(report: str, location: str = "Lagos, Nigeria"):
    return [
        item
        for item in detect_lead_research_conflicts({"location": location}, report)
        if item.field == "location"
    ]


def test_headquarters_location_label_does_not_conflict_with_matching_lead():
    report = """## Company Overview
- **Headquarters Location:** Lagos, Nigeria
"""
    assert extract_research_location_text(report) == "Lagos, Nigeria"
    assert _location_conflicts(report) == []


def test_hq_and_headquarters_labels_parse_with_or_without_markdown():
    reports = [
        "## Company Overview\nHeadquarters: Lagos, Nigeria\n",
        "## Company Overview\n**Headquarters:** Lagos, Nigeria\n",
        "## Company Overview\nHQ: Lagos, Nigeria\n",
        "## Company Overview\n**HQ:** Lagos, Nigeria\n",
        "## Company Overview\nHeadquarters Location: Lagos, Nigeria\n",
        "## Company Overview\n**Headquarters Location:** Lagos, Nigeria\n",
        "## Company Overview\nHQ Location: Lagos, Nigeria\n",
        "## Company Overview\n- **HQ Location:** Lagos, Nigeria\n",
    ]
    for report in reports:
        assert extract_research_location_text(report) == "Lagos, Nigeria", report
        assert _location_conflicts(report) == [], report


def test_unparsed_location_does_not_create_a_conflict():
    report = """## Company Overview
Online travel company with no labelled headquarters.
"""
    assert extract_research_location_text(report) == ""
    assert _location_conflicts(report) == []


def test_real_location_mismatch_is_still_flagged():
    report = """## Company Overview
- **Headquarters Location:** Nairobi, Kenya
"""
    conflicts = _location_conflicts(report)
    assert len(conflicts) == 1
    assert conflicts[0].lead_value == "Lagos, Nigeria"
    assert "Nairobi" in conflicts[0].research_value


def test_job_title_text_is_not_extracted_as_a_person():
    pairs = extract_person_title_pairs(
        "Chief Executive Officer Adebayo Adedeji",
        "Wakanow",
    )
    people = [person for person, _title, _line in pairs]
    assert people == ["Adebayo Adedeji"]
    assert all(person != "Chief Executive Officer" for person in people)


def test_group_chief_executive_officer_matches_group_ceo_lead():
    report = "Adebayo Adedeji is Group Chief Executive Officer"
    conflicts = [
        item
        for item in detect_lead_research_conflicts(GROUP_CEO_LEAD, report)
        if item.field == "contact_role"
    ]
    assert conflicts == []


def test_bayo_adedeji_ceo_line_gives_exactly_one_title_conflict():
    report = "Bayo Adedeji, Chief Executive Officer"
    pairs = extract_person_title_pairs(report, "Wakanow")
    assert [person for person, _title, _line in pairs] == ["Bayo Adedeji"]
    conflicts = [
        item
        for item in detect_lead_research_conflicts(GROUP_CEO_LEAD, report)
        if item.field == "contact_role"
    ]
    assert len(conflicts) == 1
    assert "Bayo Adedeji" in conflicts[0].research_value
    assert "Chief Executive Officer" in conflicts[0].research_value
    assert conflicts[0].research_value != "Chief Executive Officer, Chief Executive Officer"


def test_confirmed_group_ceo_is_not_disputed_by_another_persons_role():
    report = "Adebayo Adedeji (Group CEO), Adenike Macaulay (CEO, Wakanow Nigeria)"
    conflicts = [
        item
        for item in detect_lead_research_conflicts(GROUP_CEO_LEAD, report)
        if item.field == "contact_role"
    ]
    assert conflicts == []


def test_unconfirmed_contact_title_still_flags_the_other_person():
    lead = dict(GROUP_CEO_LEAD)
    lead["contact_title"] = "CEO"
    report = "Adebayo Adedeji (Group CEO), Adenike Macaulay (CEO, Wakanow Nigeria)"
    conflicts = [
        item
        for item in detect_lead_research_conflicts(lead, report)
        if item.field == "contact_role"
    ]
    rendered = " ".join(item.research_value for item in conflicts)
    assert "Adenike Macaulay" in rendered
    assert conflicts


PAYSTACK_LEAD = {
    "company_name": "Paystack",
    "contact_name": "Shola Akinlade",
    "contact_title": "Co-founder & CEO",
    "employee_count": "250-300",
    "location": "Lagos, Nigeria",
    "industry": "Fintech / Payments",
}

PAYSTACK_REPORT = """```markdown
# Paystack Company Intelligence Report

## 1. Company Overview
- **Full Legal Name:** Paystack Technology Limited [source: unverified]
- **Headquarters Location:** Lagos, Nigeria [source: unverified]
- **Employee Count Range:** 250-300 [source: unverified]

## 5. Products & Services
- Description: SaaS payment infrastructure [source: verified as part of product offerings].

## 8. Service-Relevant Signals
- **20 Jan 2026:** Holding-company restructure under The Stack Group [source: https://techcabal.com/2026/01/20/paystack-restructure-tsg/] [date: 2026-01-20]
-

## 9. Lead vs Research Conflicts
1. **Employee Count:**
   - Lead Input: 250-300 employees
   - Research: 209 employees as of January 2026 [source: https://www.semafor.com/article/01/20/2026/paystack — 20 Jan 2026].
```
"""


def test_sourced_headcount_elsewhere_in_report_conflicts_with_lead():
    result = review_research(PAYSTACK_REPORT, lead=PAYSTACK_LEAD, today="2026-12-24")
    employee = [c for c in result.conflicts if c.field == "employee_count"]
    assert len(employee) == 1
    assert "209 employees" in employee[0].research_value
    assert "semafor.com" in employee[0].research_value
    assert "none detected" not in result.fact_conflicts.split("\n")[0]


def test_matching_sourced_headcount_is_not_a_conflict():
    report = (
        "## Company Overview\n"
        "- Paystack has about 280 employees [source: https://example.com/team]\n"
    )
    conflicts = detect_lead_research_conflicts(PAYSTACK_LEAD, report)
    assert not [c for c in conflicts if c.field == "employee_count"]


def test_placeholder_sources_are_treated_as_unverified():
    result = review_research(PAYSTACK_REPORT, lead=PAYSTACK_LEAD, today="2026-12-24")
    assert "unverified" not in [s.lower() for s in result.sources]
    assert not any(s.lower().startswith("verified") for s in result.sources)
    assert "[source: unverified]" not in result.report
    assert "- **Employee Count Range:** 250-300 [unverified]" in result.report
    assert any("Employee Count Range" in claim for claim in result.unverified_claims)


def test_sources_list_one_entry_per_url():
    result = review_research(PAYSTACK_REPORT, lead=PAYSTACK_LEAD, today="2026-12-24")
    semafor = [s for s in result.sources if "semafor.com" in s]
    assert semafor == ["https://www.semafor.com/article/01/20/2026/paystack"]


def test_report_has_no_code_fence_blank_bullets_or_orphan_tag_lines():
    result = review_research(PAYSTACK_REPORT, lead=PAYSTACK_LEAD, today="2026-12-24")
    lines = result.report.split("## Research Quality Checks", 1)[0].splitlines()
    assert not [line for line in lines if line.strip().startswith("```")]
    assert not [line for line in lines if line.strip() in {"-", "*"}]
    assert not [line for line in lines if re.match(r"^\s*-\s*\[(?:date|as-of):", line)]
    signal = [line for line in lines if "Holding-company restructure" in line]
    assert len(signal) == 1
    assert "[date: 2026-01-20]" in signal[0]
    assert "[recent:" in signal[0]


def test_orphan_tag_lines_are_dropped_but_source_list_entries_stay():
    report = (
        "## Service-Relevant Signals\n"
        "- [date: 2026-01-20] [unverified] [recent: dated 2026-01-20 to 2026-01-20]\n"
        "## Sources\n"
        "- [source: https://en.wikipedia.org/wiki/Paystack]\n"
    )
    result = review_research(report, today="2026-12-24")
    body = result.report.split("## Research Quality Checks", 1)[0]
    assert "[date: 2026-01-20]" not in body
    # Intentional: Sources now keep the cited URL itself, not a leftover tag-only line.
    assert "https://en.wikipedia.org/wiki/Paystack" in body


def test_paystack_shaped_report_is_stable_when_reviewed_twice():
    once = review_research(PAYSTACK_REPORT, lead=PAYSTACK_LEAD, today="2026-12-24")
    twice = review_research(once.report, lead=PAYSTACK_LEAD, today="2026-12-24")
    assert twice.report == once.report

