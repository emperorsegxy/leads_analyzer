from datetime import date
from pathlib import Path

import yaml

from leads_analyzer.company_identity import (
    claim_is_about_company,
    lead_identity,
    looks_like_lookalike_claim,
    looks_like_sector_news_claim,
    other_organization_names,
)
from leads_analyzer.research_quality import review_research
from leads_analyzer.signal_recency import format_recency_notes

TODAY = date(2026, 12, 24)

AXP_LEAD = {
    "company_name": "AXP Africa",
    "company_website": "https://axpafrica.example",
    "contact_name": "Judith Eyo",
    "contact_title": "Managing Director",
    "employee_count": "11-50",
    "location": "Lagos, Nigeria",
    "industry": "Real Estate",
}

AXP_REPORT = """# AXP Africa Limited — Company Intelligence Report

**Date Compiled:** December 24, 2026

## 1. Company Overview
- **Full Legal Name:** AXP Africa Limited [source: LinkedIn]
- **Year Founded:** 2020 [source: CAC record]
- **Headquarters Location:** Lagos, Nigeria [source: LinkedIn]
- **Company Size (Employee Count Range):** 11-50 employees [unverified]
- **Description:** AXP Africa is a housing ecosystem platform focusing on connecting real estate advisory, development, and financing services [source: Business Day].

## 4. Revenue Range
**Estimated Revenue Bounds:** [unverified]
- **Low:** ₦40M–₦60M (~$29K–$43K) [unverified]
- **Mid:** ₦150M–₦250M (~$110K–$180K) [unverified]
- **High:** ₦700M–₦900M (~$500K–$645K) [unverified]
**Confidence Level:** LOW. This estimate relies heavily on inferred data, as no direct revenue numbers or financial filings are publicly available [unverified].

## 8. Service-Relevant Signals
1. **Market Entry Observation:** As of 2026-12-24, a focus on developing a housing ecosystem indicates potential growth and future geographic expansion [inference: focused on establishing a strong market position]. [date: 2026-12-24] [unverified]
2. **Brand Repositioning:** AXP Africa announced a formal rebrand on August 21, 2026, to highlight new goals in the mortgage facilitation space [source: https://businessday.ng/axp-africa-rebrand] [date: 2026-08-21]

## 9. Lead vs Research Conflicts
| Item | Lead Input | Researched | Flag |
|---|---|---|---|
| **Year Founded** | 2018 | 2020 [source: CAC record] | **CONFLICT**. Lead year unsupported; 2020 is verifiable. |
| **Employee Count** | 11-50 [unverified] | 2-10 [source: LinkedIn] | **CONFLICT**. Effective range likely between 10-20. |

## 10. Sources
1. BusinessDay [source: https://businessday.ng/axp-africa-rebrand]
2. LinkedIn [source: https://ng.linkedin.com/company/axp-limited]
3. MyJobMag [source: https://www.myjobmag.com/blog/average-salaries-in-nigeria]
4. Paylab Nigeria [source: https://www.paylab.com/ng/salaryinfo/construction-real-estate]
5. Leadership Nigeria [source: https://leadership.ng/fmbn-approves-n208bn-in-housing-loans-funds-6911-homes-in-2025/] [as-of: 2025-01-01 to 2025-12-31]
"""

AXP_RECENT_SIGNALS = """
- AXP Africa announced a strategic rebranding on August 21, 2026, to enhance its identity in the mortgage facilitation sector [as-of: 2026-08-21] [source: https://businessday.ng/axp-africa-rebrand]
- AXP Africa's recent focus on developing a comprehensive housing ecosystem indicates potential growth and geographic expansion [date: 2026-12-24] [unverified]
- Although specific funding details for AXP Africa weren't found, the broader investment landscape in Africa shows positive trends, with companies raising significant amounts in 2026 [as-of: 2026-12-21] [source: https://example.com/africa-funding]
- Active job postings show that American Express, associated with AXP Africa, has 587 postings, reflecting a growth trend [as-of: 2026-12] [source: https://altindex.com/ticker/axp/job-posts]
- AXP Africa rebranded on August 21, 2026, while Nigeria's housing sector expanded mortgage uptake [date: 2026-08-21] [source: https://businessday.ng/axp-africa-rebrand]
"""

AXP_IDENTITY = lead_identity(AXP_LEAD)

# Lines copied from the saved AXP Africa research report.
SAVED_AXP_DIASPORA_OFFER = (
    "   - Offer: Representation for Nigerians living abroad when purchasing "
    "property in Nigeria [source: LinkedIn]."
)
SAVED_AXP_CHATHAM_GAP = (
    "- **Chatham, Kent Presence:** The UK location cannot be verified or "
    "tied to a respective company entity."
)
SAVED_AXP_REPORT = """# AXP Africa Limited — Company Intelligence Report

**Date Compiled:** December 24, 2026

## 1. Company Overview

- **Full Legal Name:** AXP Africa Limited [source: LinkedIn]
- **Former Name:** AXP Solutions Pro Limited [source: LinkedIn]
- **Year Founded:** 2020 [source: CAC record]
- **Headquarters Location:** Lagos, Nigeria [source: LinkedIn]
- **Company Size (Employee Count Range):** 11-50 employees [unverified]
- **Contact Person:** Judith Eyo, Managing Director [unverified]
- **Description:** AXP Africa is a housing ecosystem platform focusing on connecting real estate advisory, development, and financing services. They serve individuals and organizations seeking housing solutions in Nigeria [source: Business Day].

## 2. Geographic Presence

- **Primary Operations:** [unverified]
  - Nigeria (Lagos, Abeokuta, Akwa Ibom) [source: LinkedIn; unverified]
- **Additional Mentioned Location:** [unverified]
  - Chatham, Kent, UK [unverified: no legal entity found]

## 3. Industries Served

- **Primary Industry:** Real Estate [source: LinkedIn]
- **Secondary Industries:** [unverified]
  - Housing Finance [source: LinkedIn]
  - Real Estate Advisory and Development [source: Business Day]

## 4. Revenue Range

**Estimated Revenue Bounds:** [unverified]
- **Low:** ₦40M–₦60M (~$29K–$43K) [unverified]
- **Mid:** ₦150M–₦250M (~$110K–$180K) [unverified]
- **High:** ₦700M–₦900M (~$500K–$645K) [unverified]

**Confidence Level:** LOW. This estimate relies heavily on inferred data, as no direct revenue numbers or financial filings are publicly available [unverified]. [inference: not directly stated as a public finding]

## 5. Products & Services

### A. Consumer-Facing Pathways (B2C)

1. **Homeownership Advisory & Mortgage Facilitation**
   - Core service: Real estate advisory and mortgage brokerage [source: Business Day].
   - Target segment: Individual buyers, including diaspora Nigerians [source: LinkedIn].

2. **HomeReady™**
   - Product: Readiness training for prospective homeowners [source: AXP Africa].

3. **Home Ownership Opportunities**
   - Description: Curated listings and a marketplace for properties [unverified].

4. **BULB — Buy Land & Build**
   - Service: Guided program for land acquisition and home construction [unverified].

5. **Co-Ownership**
   - Structure: Shared ownership opportunity for diaspora buyers [unverified].

6. **Diaspora Property Service**
   - Offer: Representation for Nigerians living abroad when purchasing property in Nigeria [source: LinkedIn].

### B. B2B / Institutional Lines

7. **Corporate Ownership Programme**
   - Service: Employee benefit distributing partnership for companies [source: LinkedIn].

8. **Partnership Tracks**
   - Description: Ecosystem services for developers and lenders [unverified].

## 6. Key Differentiators

- **Trust-Based Model:** Positions itself as a firm that builds cases rather than just filing applications [source: Business Day].
- **Technology Emphasis:** Focuses on integrating technology to streamline operations [source: Business Day].
- **No Employer Costs:** B2B programs offered at zero cost to employers [source: LinkedIn].

## 7. Research Gaps

- **Employee Count:** Confusion regarding the range of employees (Lead states 11-50; sourced data shows 2-10) [unverified].
- **Revenue Estimates:** Specific revenue figures are undetermined due to lack of public financial data [unverified].
- **Chatham, Kent Presence:** The UK location cannot be verified or tied to a respective company entity.

## 8. Service-Relevant Signals

1. **Market Entry Observation:** As of 2026-12-24, a focus on developing a housing ecosystem indicates potential growth and future geographic expansion [inference: focused on establishing a strong market position]. [date: 2026-12-24] [unverified]
2. **Brand Repositioning:** Announced a formal rebrand on August 21, 2026, to highlight new goals in the mortgage facilitation space [source: BusinessDay]. [as-of: 2026-01-01 to 2026-12-31] [unverified]
3. **Visibility Deficiency:** Despite regular content output, low engagement and visibility on platforms indicate a gap in digital marketing [inference]. [unverified]
4. **B2B Offer Structure:** Advertised services such as the Corporate Ownership Program lacking published pricing could suggest a need for clearer monetization strategies [inference]. [unverified]

## 9. Lead vs Research Conflicts

| Item | Lead Input | Researched | Flag |
|---|---|---|---|
| **Year Founded** | 2018 | 2020 [source: CAC record] | **CONFLICT**. Lead year unsupported; 2020 is verifiable. |
| **Employee Count** | 11-50 [unverified] | 2-10 [source: LinkedIn] | **CONFLICT**. Effective range likely between 10-20. |
| **HQ** | Lagos, Nigeria only | Confirmed Lagos, but also mentions UK locations [unverified] | **PARTIAL CONFLICT**. Broader footprint acknowledged, but UK presence unverified. |

## 10. Sources

1. BusinessDay [source: https://businessday.ng:]
2. LinkedIn [source: https://ng.linkedin.com/company/axp-limited]
3. Instagram [source: https://www.instagram.com/]
4. Companies House UK [source: https://find-and-update.company-information.service.gov.uk]
5. CAC via B2BHint [source: https://b2bhint.com/en/company/ng/axp-africa-limited--RC-1689468]
6. Leadership Nigeria [source: https://leadership.ng/fmbn-approves-n208bn-in-housing-loans-funds-6911-homes-in-2025/] [as-of: 2025-01-01 to 2025-12-31]
7. MyJobMag [source: https://www.myjobmag.com/blog/average-salaries-in-nigeria]
8. Paylab Nigeria [source: https://www.paylab.com/ng/salaryinfo/construction-real-estate]
"""
SAVED_AXP_LEAD = {
    "company_name": "AXP Africa",
    "location": "Lagos, Nigeria",
    "employee_count": "11-50",
}


def test_lookalike_ticker_job_posts_are_not_about_the_lead_company():
    signal = (
        "Active job postings show that American Express, associated with AXP Africa, "
        "has 587 postings, reflecting a growth trend [as-of: 2026-12] "
        "[source: https://altindex.com/ticker/axp/job-posts]"
    )
    assert looks_like_lookalike_claim(signal, AXP_IDENTITY)
    assert not claim_is_about_company(signal, AXP_IDENTITY)


def test_sector_funding_landscape_is_not_company_news():
    signal = (
        "Although specific funding details for AXP Africa weren't found, the broader "
        "investment landscape in Africa shows positive trends, with companies raising "
        "significant amounts in 2026 [as-of: 2026-12-21] "
        "[source: https://example.com/africa-funding]"
    )
    assert looks_like_sector_news_claim(signal, AXP_IDENTITY)
    assert not claim_is_about_company(signal, AXP_IDENTITY)


def test_company_name_with_short_acronym_still_matches_a_real_rebrand():
    signal = (
        "AXP Africa announced a strategic rebranding on August 21, 2026, to enhance "
        "its identity in the mortgage facilitation sector [as-of: 2026-08-21] "
        "[source: https://businessday.ng/axp-africa-rebrand]"
    )
    assert claim_is_about_company(signal, AXP_IDENTITY)
    assert not looks_like_lookalike_claim(signal, AXP_IDENTITY)


def test_industry_mention_alongside_company_news_is_kept():
    signal = (
        "AXP Africa rebranded on August 21, 2026, while Nigeria's housing sector "
        "expanded mortgage uptake [date: 2026-08-21] "
        "[source: https://businessday.ng/axp-africa-rebrand]"
    )
    assert claim_is_about_company(signal, AXP_IDENTITY)
    assert not looks_like_sector_news_claim(signal, AXP_IDENTITY)


def test_axp_review_drops_lookalike_and_sector_signals_but_keeps_the_rebrand():
    reviewed = review_research(
        AXP_REPORT,
        lead=AXP_LEAD,
        recent_signals=AXP_RECENT_SIGNALS,
        today=TODAY,
    )
    signals = reviewed.recent_signals.lower()
    notes = reviewed.recency_notes.lower()
    assert "american express" not in signals
    assert "altindex.com/ticker/axp" not in signals
    assert "investment landscape" not in signals
    assert "rebrand" in signals
    assert "american express" not in notes
    assert "investment landscape" not in notes
    assert "rebrand" in notes
    assert any("american express" in item.lower() for item in reviewed.identity_rejections)
    assert any("landscape" in item.lower() for item in reviewed.identity_rejections)


def test_axp_revenue_without_company_financials_is_unknown():
    reviewed = review_research(AXP_REPORT, lead=AXP_LEAD, today=TODAY)
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    revenue = body.split("## 4. Revenue Range", 1)[1].split("## 8.", 1)[0]
    assert "not found" in revenue.lower()
    assert "unknown" in revenue.lower()
    assert "40M" not in revenue
    assert "₦40" not in revenue
    assert "Low:" not in revenue


def test_axp_employee_conflict_keeps_both_values_without_a_guessed_range():
    reviewed = review_research(AXP_REPORT, lead=AXP_LEAD, today=TODAY)
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    assert "11-50" in body
    assert "2-10" in body
    assert "likely between 10-20" not in body.lower()
    assert "effective range" not in body.lower()
    employee = [item for item in reviewed.conflicts if item.field == "employee_count"]
    assert employee
    assert employee[0].lead_value == "11-50"
    assert "2-10" in employee[0].research_value
    assert "both values" in body.lower() or "disputed" in reviewed.fact_conflicts.lower()


def test_compile_date_year_founded_and_inferences_are_not_recent_signals():
    reviewed = review_research(
        AXP_REPORT,
        lead=AXP_LEAD,
        recent_signals=AXP_RECENT_SIGNALS,
        today=TODAY,
    )
    notes = reviewed.recency_notes
    assert "Date Compiled" not in notes
    assert "Year Founded" not in notes
    assert "indicates potential growth" not in notes.lower()
    inference_lines = [
        line
        for line in reviewed.report.splitlines()
        if "indicates potential growth" in line.lower()
    ]
    assert inference_lines
    assert all("[recent:" not in line for line in inference_lines)
    recent_signal_lines = [
        line
        for line in reviewed.recent_signals.splitlines()
        if "indicates potential growth" in line.lower()
    ]
    assert recent_signal_lines
    assert all("[recent:" not in line for line in recent_signal_lines)
    assert "rebrand" in notes.lower()
    assert "[recent]" in notes.lower() or "recent=" in notes.lower()
    twice = review_research(
        reviewed.report,
        lead=AXP_LEAD,
        recent_signals=reviewed.recent_signals,
        today=TODAY,
    )
    assert twice.report == reviewed.report
    assert twice.recent_signals == reviewed.recent_signals


def test_genuine_recent_company_signal_is_not_dropped():
    notes = format_recency_notes(
        "- AXP Africa announced a strategic rebranding on August 21, 2026 "
        "[as-of: 2026-08-21] [source: https://businessday.ng/axp-africa-rebrand]",
        TODAY,
        AXP_REPORT,
        lead=AXP_LEAD,
    )
    assert "rebrand" in notes.lower()
    assert "[recent]" in notes


def test_saved_axp_diaspora_offer_line_is_not_a_lookalike():
    identity = lead_identity(SAVED_AXP_LEAD)
    others = other_organization_names(SAVED_AXP_DIASPORA_OFFER, identity)
    assert "Offer" not in others
    assert "Nigerians" not in others
    assert others == []
    assert not looks_like_lookalike_claim(SAVED_AXP_DIASPORA_OFFER, identity)
    assert claim_is_about_company(SAVED_AXP_DIASPORA_OFFER, identity)


def test_saved_axp_chatham_gap_line_is_not_a_lookalike():
    identity = lead_identity(SAVED_AXP_LEAD)
    others = other_organization_names(SAVED_AXP_CHATHAM_GAP, identity)
    assert "Chatham" not in others
    assert "Kent" not in others
    assert "Kent Presence" not in others
    assert "The UK" not in others
    assert others == []
    assert not looks_like_lookalike_claim(SAVED_AXP_CHATHAM_GAP, identity)
    assert claim_is_about_company(SAVED_AXP_CHATHAM_GAP, identity)


def test_saved_axp_report_does_not_tag_genuine_company_lines():
    reviewed = review_research(
        SAVED_AXP_REPORT,
        lead=SAVED_AXP_LEAD,
        recent_signals=AXP_RECENT_SIGNALS,
        today=TODAY,
    )
    body = reviewed.report.split("## Research Quality Checks", 1)[0]
    tagged = [
        line for line in body.splitlines() if "[not this company]" in line.lower()
    ]
    assert tagged == []
    assert "Representation for Nigerians living abroad" in body
    assert "Chatham, Kent Presence" in body
    assert "american express" not in reviewed.recent_signals.lower()
    assert "investment landscape" not in reviewed.recent_signals.lower()
    assert "rebrand" in reviewed.recent_signals.lower()
    assert "rebrand" in reviewed.recency_notes.lower()
    revenue = body.split("## 4. Revenue Range", 1)[1].split("## 5.", 1)[0]
    assert "not found" in revenue.lower()
    assert "unknown" in revenue.lower()
    assert "likely between 10-20" not in body.lower()
    assert "Date Compiled" not in reviewed.recency_notes
    assert "Year Founded" not in reviewed.recency_notes
    assert "indicates potential growth" not in reviewed.recency_notes.lower()


def test_researcher_prompts_require_identity_unknown_revenue_and_visible_conflicts():
    root = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "leads_analyzer"
        / "crews"
        / "researcher_crew"
        / "config"
    )
    text = (
        (root / "tasks.yaml").read_text(encoding="utf-8")
        + (root / "agents.yaml").read_text(encoding="utf-8")
    ).lower()
    for phrase in (
        "look-alike",
        "shared ticker",
        "sector news",
        "not found",
        "revenue is unknown",
        "guessed middle",
        "date compiled",
        "year founded",
    ):
        assert phrase in text, f"missing research prompt language: {phrase}"
    tasks = yaml.safe_load((root / "tasks.yaml").read_text(encoding="utf-8"))
    financial = tasks["financial_research_task"]["description"].lower()
    assert "salary" in financial
    assert "do not invent" in financial or "do not invent a" in financial
    recent = tasks["recent_signals_task"]["description"].lower()
    assert "{company_website}" in tasks["recent_signals_task"]["description"]
    assert "look-alike" in recent
