"""Group 3 fixes: founding years, pain IDs, inline signatures, website quote tracing.

Names are invented. Tests use saved pages and mocks only.
"""

from __future__ import annotations

import inspect

import pytest

from leads_analyzer.crews.email_tracer_crew.email_tracer_crew import EmailTrace
from leads_analyzer.crews.pain_points_crew.pain_points_crew import (
    BuyerPainProfile,
    PainPoint,
    StrategicPainPoint,
)
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import (
    DeferredPain,
    PainPriorityMap,
    PainScores,
    PassedOverPain,
    RatedPain,
)
from leads_analyzer.crews.service_matching_crew.service_matching_crew import ServiceRecommendation
from leads_analyzer.email_trace import collect_evidence, resolve
from leads_analyzer.lead_pain import align, assign_pain_ids, carry_pain_ids, rank_pains
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.email_lines import split_email
from leads_analyzer.pipeline_logic import clean_body, format_pain_lines, strip_inline_signature
from leads_analyzer.research_quality import review_research

TODAY = "2026-12-27"
SITE = "https://harbourhomes.example/"
ABOUT = f"{SITE}about-us/"
DIRECTORY = "https://directory.example/harbour-homes"
LEAD = {
    "company_name": "Harbour Homes",
    "company_website": SITE,
    "contact_name": "Kola Adeleke",
    "contact_title": "CEO",
    "location": "Lekki Phase 1, Lagos, Nigeria",
    "founding_year": "2015",
    "notes": "",
}
CLINIC_SITE = "https://northwindclinics.example/"
CLINIC = {
    "company_name": "Northwind Clinics",
    "company_website": CLINIC_SITE,
    "contact_name": "Priya Shah",
    "contact_title": "Managing Director",
    "location": "Nairobi, Kenya",
    "founding_year": "2012",
    "notes": "",
}


def _pages(*opened: tuple[str, str]) -> PagesRead:
    found = PagesRead()
    for address, text in opened:
        found.add(address, text)
    return found


def _review(report: str, pages: PagesRead, lead: dict = LEAD):
    return review_research(report, lead=lead, recent_signals="", today=TODAY, pages=pages)


def _year_line(report: str) -> str:
    return next(line for line in report.splitlines() if "founded" in line.lower() and "conflict" not in line.lower())


# ── 3A. Founding year ────────────────────────────────────────────────


def test_trusted_by_customers_since_is_a_founding_year():
    pages = _pages((SITE, "Harbour Homes. Trusted By Customers Since 2015. Furniture in Lekki."))
    assert pages.founding_years(LEAD)[0] == ("2015", SITE)


def test_a_clinic_serving_patients_since_is_read_the_same_way():
    pages = _pages((CLINIC_SITE, "Northwind Clinics. Trusted by customers since 2012. Nairobi."))
    assert pages.founding_years(CLINIC)[0][0] == "2012"


def test_for_ten_years_does_not_guess_a_founding_year():
    pages = _pages((SITE, "Harbour Homes. For 10 years we have built furniture in Lekki."))
    assert pages.founding_years(LEAD) == []


def test_the_company_site_wins_over_a_directory_listing():
    pages = _pages(
        (SITE, "Harbour Homes. Trusted By Customers Since 2015. Furniture in Lekki."),
        (DIRECTORY, "Harbour Homes. Founded 2010. Lagos directory listing."),
    )
    found = pages.founding_years(LEAD)
    assert found[0] == ("2015", SITE)
    report = f"""# Harbour Homes
## Company Overview
- Harbour Homes makes furniture. [source: {SITE}]
- **Year founded:** Not found
## Service-Relevant Signals
- none observed
"""
    line = _year_line(_review(report, pages).report)
    assert "2015" in line and SITE.rstrip("/") in line
    assert not line.lower().startswith("- **year founded:** 2010")


def test_lead_year_and_own_site_agreeing_raises_no_conflict():
    pages = _pages(
        (SITE, "Harbour Homes. Trusted By Customers Since 2015. Furniture in Lekki."),
        (DIRECTORY, "Harbour Homes. Founded 2010. Lagos directory listing."),
    )
    report = f"""# Harbour Homes
## Company Overview
- Harbour Homes makes furniture. [source: {SITE}]
- **Year founded:** 2010 [source: {DIRECTORY}]
## Lead vs Research Conflicts
- Year founded: lead input `2015` vs research `2010`
## Service-Relevant Signals
- none observed
"""
    result = _review(report, pages)
    assert not any(item.field == "founding_year" for item in result.conflicts)
    assert "lead input `2015` vs research `2010`" not in result.fact_conflicts
    assert "You've checked" not in result.fact_conflicts


def test_each_disputed_year_names_its_source():
    pages = _pages(
        (ABOUT, "Harbour Homes. We started off at our Lekki store in 2018."),
        (DIRECTORY, "Harbour Homes. Founded 2010. Lagos directory listing."),
    )
    lead = {**LEAD, "founding_year": "2015", "notes": "Trading since 2015"}
    report = f"""# Harbour Homes
## Company Overview
- Harbour Homes makes furniture. [source: {ABOUT}]
- **Year founded:** 2018 [source: {ABOUT}]
## Lead vs Research Conflicts
- Year founded: lead input `2015` vs research `2018`
## Service-Relevant Signals
- none observed
"""
    result = _review(report, pages, lead)
    [conflict] = [item for item in result.conflicts if item.field == "founding_year"]
    assert conflict.sources and all(conflict.sources)
    assert ABOUT in result.fact_conflicts or ABOUT.rstrip("/") in result.fact_conflicts
    assert "2015" in result.fact_conflicts and "2018" in result.fact_conflicts


def test_a_founding_year_with_no_source_is_dropped():
    pages = _pages((SITE, "Harbour Homes makes furniture in Lekki."))
    report = f"""# Harbour Homes
## Company Overview
- Harbour Homes makes furniture. [source: {SITE}]
- **Year founded:** 2019
## Service-Relevant Signals
- none observed
"""
    result = _review(report, pages)
    assert not any(item.field == "founding_year" for item in result.conflicts)
    assert "2019" not in result.fact_conflicts
    year_lines = [line for line in result.report.splitlines() if "year founded" in line.lower()]
    assert not any("2019" in line and "unverified" not in line.lower() and "not found" not in line.lower() for line in year_lines)


# ── 3B. Stable pain IDs ──────────────────────────────────────────────


def _pain_point(description: str, extra: str = "lost revenue") -> PainPoint:
    return PainPoint(
        description=description,
        urgency="high",
        consequence=extra,
        evidence_type="inferred",
        source_signal="inferred from hiring",
        catalogue_relevance="maps to Revenue Engine™",
    )


def _strategy(description: str) -> StrategicPainPoint:
    return StrategicPainPoint(
        description=description,
        urgency="medium",
        driver="growth",
        evidence_type="inferred",
        source_signal="inferred from expansion",
        catalogue_relevance="outside catalogue",
    )


def _profile(*operational: str, strategic: tuple[str, ...] = ()) -> BuyerPainProfile:
    return BuyerPainProfile(
        buyer_context="Runs a furniture studio.",
        operational_pain_points=[_pain_point(item) for item in operational],
        strategic_pain_points=[_strategy(item) for item in strategic],
        primary_trigger="Showroom demand",
        messaging_angle="Handoffs",
        discovery_questions=["Who owns the next step?"],
    )


def test_pains_get_stable_ids_in_order():
    profile = _profile("Showroom visits stall after the first call.", strategic=("No clear growth story.",))
    assign_pain_ids(profile)
    assert [pain.id for pain in profile.operational_pain_points] == ["pain_1"]
    assert [pain.id for pain in profile.strategic_pain_points] == ["pain_2"]
    assign_pain_ids(profile)
    assert [pain.id for pain in profile.operational_pain_points] == ["pain_1"]


def test_pain_lines_carry_the_id_into_later_prompts():
    pain = _pain_point("Showroom visits stall after the first call.")
    pain.id = "pain_1"
    line = format_pain_lines([pain], "consequence")
    assert "[id: pain_1]" in line
    assert "Showroom visits stall after the first call." in line


def test_rank_and_match_keep_the_same_pain_id_when_wording_is_shortened():
    profile = _profile(
        "Showroom visits stall after the first call and nobody owns the next step.",
        "Quotes sit unanswered for days.",
    )
    assign_pain_ids(profile)
    scores = PainScores(
        pains=[
            {
                "pain": "Showroom visits stall.",
                "category": "operational",
                "severity": 8,
                "urgency": 8,
                "cost_of_inaction": 8,
                "service_fit": 8,
                "addressability": 7,
                "competitive_advantage": 7,
                "matching_services": ["Revenue Engine™"],
                "opening_case": "The first call goes cold.",
                "worth_opening_with": True,
                "defer_reason": "",
                "conversation_note": "",
            },
            {
                "pain": "Quotes sit unanswered.",
                "category": "operational",
                "severity": 7,
                "urgency": 7,
                "cost_of_inaction": 7,
                "service_fit": 7,
                "addressability": 7,
                "competitive_advantage": 6,
                "matching_services": ["Revenue Engine™"],
                "opening_case": "Quotes wait.",
                "worth_opening_with": True,
                "defer_reason": "",
                "conversation_note": "",
            },
        ],
        strategic_note="Handoffs.",
    )
    carry_pain_ids(scores, profile)
    ranking = rank_pains(scores, "")
    assert {item.id for item in ranking.ranked_pain_points} == {"pain_1", "pain_2"}
    assert ranking.lead_pain.id in {"pain_1", "pain_2"}
    advice = ServiceRecommendation(
        headline_service={
            "service_name": "Revenue Engine™",
            "pain_addressed": "Showroom visits stall.",
            "fit_score": 8,
            "impact_score": 8,
            "rationale": "Fits the handoff.",
        },
        shortlist=[
            {
                "service_name": "Revenue Engine™",
                "pain_addressed": "Showroom visits stall.",
                "fit_score": 8,
                "impact_score": 8,
                "rationale": "Fits the handoff.",
            }
        ],
        lead_with_pitch="Own the next step.",
        services_to_avoid=[],
        recommendation_reasoning="Because.",
    )
    carry_pain_ids(advice, ranking)
    assert advice.headline_service.pain_id == ranking.lead_pain.id
    assert advice.shortlist[0].pain_id == ranking.lead_pain.id


def test_old_pain_data_without_ids_still_loads():
    profile = BuyerPainProfile.model_validate(
        {
            "buyer_context": "Runs clinics.",
            "operational_pain_points": [
                {
                    "description": "Slow intake",
                    "urgency": "high",
                    "consequence": "lost visits",
                    "evidence_type": "inferred",
                    "source_signal": "inferred from hiring",
                    "catalogue_relevance": "maps to Revenue Engine™",
                }
            ],
            "strategic_pain_points": [],
            "primary_trigger": "Growth",
            "messaging_angle": "Intake",
            "discovery_questions": [],
        }
    )
    assert profile.operational_pain_points[0].id == ""
    assign_pain_ids(profile)
    assert profile.operational_pain_points[0].id == "pain_1"
    ranking = PainPriorityMap.model_validate(
        {
            "ranked_pain_points": [
                {
                    "pain": "Slow intake",
                    "category": "operational",
                    "buyer_impact_score": 8.0,
                    "service_opportunity_score": 7.0,
                    "priority_score": 7.55,
                    "matching_services": ["Revenue Engine™"],
                }
            ],
            "lead_pain": {
                "pain": "Slow intake",
                "category": "operational",
                "buyer_impact_score": 8.0,
                "service_opportunity_score": 7.0,
                "priority_score": 7.55,
                "matching_services": ["Revenue Engine™"],
            },
            "lead_pain_reasoning": "Because.",
            "pains_to_defer": [],
            "strategic_note": "",
        }
    )
    assert ranking.lead_pain.id == ""
    advice = ServiceRecommendation.model_validate(
        {
            "headline_service": {
                "service_name": "Revenue Engine™",
                "pain_addressed": "Slow intake",
                "fit_score": 8,
                "impact_score": 8,
                "rationale": "Fits.",
            },
            "shortlist": [],
            "lead_with_pitch": "Faster intake.",
            "services_to_avoid": [],
            "recommendation_reasoning": "Fits.",
        }
    )
    assert advice.headline_service.pain_id == ""
    align(ranking, advice)


# ── 3C. Inline sender name and company ───────────────────────────────


def test_an_inline_sender_name_and_company_are_stripped_before_the_real_signature():
    body = (
        "Hi Kola,\n\n"
        "Your showroom in Lekki is easy to miss.\n"
        "Sam Okafor 3GS Network\n\n"
        "Best,\n"
        "Sam Okafor\n"
        "3GS Network"
    )
    cleaned = strip_inline_signature(clean_body(body), "Sam Okafor", "3GS Network")
    assert "Your showroom in Lekki is easy to miss." in cleaned
    assert cleaned.count("Sam Okafor") == 1
    assert cleaned.strip().endswith("3GS Network")
    assert "easy to miss.\nSam Okafor 3GS Network" not in cleaned


def test_a_two_line_inline_signature_is_stripped_the_same_way():
    body = (
        "Hi Priya,\n\n"
        "Intake still waits on a callback.\n"
        "Sam Okafor\n"
        "3GS Network\n\n"
        "Best,\n"
        "Sam Okafor\n"
        "Partnerships Lead\n"
        "3GS Network"
    )
    cleaned = strip_inline_signature(clean_body(body), "Sam Okafor", "3GS Network", "Partnerships Lead")
    assert "Intake still waits on a callback." in cleaned
    assert cleaned.count("Sam Okafor") == 1
    assert "callback.\nSam Okafor\n3GS Network" not in cleaned


@pytest.mark.parametrize("signed", ["Sam Okafor 3GS Network", "Sam Okafor\n3GS Network", "Best,\nSam Okafor", "Sam Okafor, Partnerships Lead"])
def test_a_signature_right_under_the_last_sentence_is_not_part_of_the_message(signed):
    """A real email showed the sender's name in its last paragraph and again as the signature."""
    body = f"Hi Kola,\n\nYour quote form is clear.\n\nWould a call help?\n{signed}"
    parts = split_email(strip_inline_signature(body, "Sam Okafor", "3GS Network"), "Sam Okafor")
    assert ([line.text for line in parts.lines], parts.sign_off) == (["Your quote form is clear.", "Would a call help?"], signed)


def test_a_last_sentence_that_starts_with_the_senders_name_is_kept():
    body = "Hi Kola,\n\nI can set it up.\nSam Okafor from our team can join too."
    assert strip_inline_signature(body, "Sam Okafor", "3GS Network") == body


def test_a_body_sentence_that_names_the_sender_company_is_kept():
    body = "Hi Kola,\n\nAt 3GS Network we map handoffs after a showroom visit.\n\nBest,\nSam Okafor"
    cleaned = strip_inline_signature(clean_body(body), "Sam Okafor", "3GS Network")
    assert "At 3GS Network we map handoffs after a showroom visit." in cleaned


# ── 3D. Website quote tracing ────────────────────────────────────────


QUOTE = "kitchens made to measure in Lekki"
PAGE = f"{SITE}kitchens/"
REPORT = f"""# Harbour Homes
## Company Overview
- **Full Legal Name:** Harbour Homes Limited [source: {ABOUT}]
- Headquarters: Lekki [source: {ABOUT}]
"""


def test_a_website_quote_traces_to_the_page_and_passage_that_contain_it():
    pages = _pages(
        (ABOUT, "Full Legal Name: Harbour Homes Limited. Headquarters: Lekki."),
        (PAGE, f"Harbour Homes builds {QUOTE}. Book a visit."),
    )
    evidence = collect_evidence("", REPORT, pages=pages, website=SITE)
    line = f"Your site says “{QUOTE}”."
    trace = EmailTrace(lines=[{"line": 1, "evidence": 1, "pain": 0}])
    [found] = resolve(trace, [line], [], evidence, pages=pages, website=SITE)
    assert found["evidence"] is not None
    assert found["evidence"]["source"] == PAGE
    assert QUOTE in found["evidence"]["text"]
    assert "Full Legal Name" not in found["evidence"]["text"]


def test_a_quoted_line_with_no_supporting_page_has_no_source():
    pages = _pages((ABOUT, "Full Legal Name: Harbour Homes Limited. Headquarters: Lekki."))
    evidence = collect_evidence("", REPORT, pages=pages, website=SITE)
    line = "Your site says “same-week delivery across Lagos”."
    trace = EmailTrace(lines=[{"line": 1, "evidence": 1, "pain": 0}])
    [found] = resolve(trace, [line], [], evidence, pages=pages, website=SITE)
    assert found["evidence"] is None


def test_apostrophes_are_not_read_as_website_quotes():
    from leads_analyzer.email_trace import quotes_in

    line = "You've said orders are packed by hand, and that's hard to scale."
    assert quotes_in(line) == []
    report = f"- Orders are packed by hand [source: {ABOUT}]\n- Full Legal Name: Harbour Homes Limited [source: {ABOUT}]\n"
    evidence = collect_evidence("", report)
    trace = EmailTrace(lines=[{"line": 1, "evidence": 1, "pain": 0}])
    [found] = resolve(trace, [line], [], evidence, pages=_pages(), website=SITE)
    assert found["evidence"] is not None
    assert found["evidence"]["text"] == "Orders are packed by hand"


def test_a_real_website_quote_is_still_found_beside_apostrophes():
    from leads_analyzer.email_trace import quotes_in

    line = f"You've said “{QUOTE}” on the kitchens page."
    assert quotes_in(line) == [QUOTE]


def test_a_later_step_keeps_saved_evidence_that_contains_the_quote():
    report = f"- Orders are packed by hand [source: {ABOUT}]\n"
    evidence = collect_evidence("", report)
    line = 'Your site says "orders are packed by hand".'
    trace = EmailTrace(lines=[{"line": 1, "evidence": 1, "pain": 0}])
    [found] = resolve(trace, [line], [], evidence, pages=_pages(), website=SITE)
    assert found["evidence"] is not None
    assert found["evidence"]["text"] == "Orders are packed by hand"
    assert found["evidence"]["source"] == ABOUT


def test_a_quote_missing_from_pages_and_saved_evidence_still_has_no_source():
    report = f"- Full Legal Name: Harbour Homes Limited [source: {ABOUT}]\n"
    evidence = collect_evidence("", report)
    line = 'Your site says "same-week delivery across Lagos".'
    trace = EmailTrace(lines=[{"line": 1, "evidence": 1, "pain": 0}])
    [found] = resolve(trace, [line], [], evidence, pages=_pages(), website=SITE)
    assert found["evidence"] is None


def test_new_pains_ignore_ids_the_model_filled_in():
    profile = _profile("Showroom visits stall after the first call.", "Quotes sit unanswered for days.")
    profile.operational_pain_points[0].id = "pain_1"
    profile.operational_pain_points[1].id = "pain_1"
    assign_pain_ids(profile)
    assert [pain.id for pain in profile.operational_pain_points] == ["pain_1", "pain_2"]


def test_saved_pains_keep_unique_ids_and_replace_duplicates():
    saved = _profile("Showroom visits stall after the first call.", "Quotes sit unanswered for days.")
    saved.operational_pain_points[0].id = "pain_2"
    saved.operational_pain_points[1].id = "pain_1"
    assign_pain_ids(saved, keep_existing=True)
    assert [pain.id for pain in saved.operational_pain_points] == ["pain_2", "pain_1"]

    broken = _profile("Showroom visits stall after the first call.", "Quotes sit unanswered for days.")
    broken.operational_pain_points[0].id = "pain_1"
    broken.operational_pain_points[1].id = "pain_1"
    assign_pain_ids(broken, keep_existing=True)
    assert [pain.id for pain in broken.operational_pain_points] == ["pain_1", "pain_2"]


def test_a_ranking_does_not_keep_the_same_id_on_two_different_pains():
    profile = _profile(
        "Showroom visits stall after the first call and nobody owns the next step.",
        "Quotes sit unanswered for days.",
    )
    assign_pain_ids(profile)
    ranking = rank_pains(
        PainScores(
            pains=[
                {
                    "id": "pain_1",
                    "pain": "Showroom visits stall.",
                    "category": "operational",
                    "severity": 8,
                    "urgency": 8,
                    "cost_of_inaction": 8,
                    "service_fit": 8,
                    "addressability": 7,
                    "competitive_advantage": 7,
                    "matching_services": ["Revenue Engine™"],
                    "opening_case": "The first call goes cold.",
                    "worth_opening_with": True,
                    "defer_reason": "",
                    "conversation_note": "",
                },
                {
                    "id": "pain_1",
                    "pain": "Quotes sit unanswered.",
                    "category": "operational",
                    "severity": 7,
                    "urgency": 7,
                    "cost_of_inaction": 7,
                    "service_fit": 7,
                    "addressability": 7,
                    "competitive_advantage": 6,
                    "matching_services": ["Revenue Engine™"],
                    "opening_case": "Quotes wait.",
                    "worth_opening_with": True,
                    "defer_reason": "",
                    "conversation_note": "",
                },
            ],
            strategic_note="Handoffs.",
        ),
        "",
    )
    carry_pain_ids(ranking, profile)
    ids = [item.id for item in ranking.ranked_pain_points]
    assert sorted(ids) == ["pain_1", "pain_2"]
    by_wording = {item.pain: item.id for item in ranking.ranked_pain_points}
    assert by_wording["Showroom visits stall."] == "pain_1"
    assert by_wording["Quotes sit unanswered."] == "pain_2"


def _rated(ident: str, text: str, score: float = 7.0) -> RatedPain:
    return RatedPain(
        id=ident,
        pain=text,
        category="operational",
        buyer_impact_score=8.0,
        service_opportunity_score=7.0,
        priority_score=score,
        matching_services=["Revenue Engine™"],
    )


def _ranking(*items: RatedPain, lead: RatedPain | None = None, passed: list[PassedOverPain] | None = None, deferred: list[DeferredPain] | None = None) -> PainPriorityMap:
    ranked = list(items)
    return PainPriorityMap(
        ranked_pain_points=ranked,
        lead_pain=lead or ranked[0],
        lead_pain_reasoning="Because.",
        pains_to_defer=deferred or [],
        passed_over=passed or [],
        strategic_note="",
    )


def _three_pains() -> BuyerPainProfile:
    profile = _profile(
        "Orders tracked by hand",
        "Stock counts are late",
        strategic=("Slow expansion to Abuja",),
    )
    assign_pain_ids(profile)
    return profile


def test_ranking_ids_follow_wording_when_the_model_puts_the_wrong_id_first():
    profile = _three_pains()
    ranking = _ranking(
        _rated("pain_1", "Slow expansion to Abuja", 8.0),
        _rated("pain_1", "Orders tracked by hand", 7.5),
        _rated("pain_2", "Stock counts are late", 7.0),
        lead=_rated("pain_1", "Slow expansion to Abuja", 8.0),
    )
    carry_pain_ids(ranking, profile)
    assert [item.id for item in ranking.ranked_pain_points] == ["pain_3", "pain_1", "pain_2"]
    assert ranking.lead_pain.id == "pain_3"


def test_swapped_ranking_ids_are_corrected_by_wording():
    profile = _three_pains()
    ranking = _ranking(
        _rated("pain_2", "Orders tracked by hand"),
        _rated("pain_1", "Stock counts are late"),
        _rated("pain_3", "Slow expansion to Abuja"),
        lead=_rated("pain_2", "Orders tracked by hand"),
    )
    carry_pain_ids(ranking, profile)
    assert [item.id for item in ranking.ranked_pain_points] == ["pain_1", "pain_2", "pain_3"]
    assert ranking.lead_pain.id == "pain_1"


def test_passed_over_keeps_the_ranked_pain_id_and_does_not_take_a_leftover_id():
    profile = _three_pains()
    ranking = _ranking(
        _rated("pain_1", "Orders tracked by hand", 8.0),
        _rated("pain_2", "Stock counts are late", 7.0),
        lead=_rated("pain_2", "Stock counts are late", 7.0),
        passed=[PassedOverPain(id="pain_1", pain="Orders tracked by hand", reason="Higher priority.")],
    )
    carry_pain_ids(ranking, profile)
    assert [item.id for item in ranking.ranked_pain_points] == ["pain_1", "pain_2"]
    assert ranking.passed_over[0].id == "pain_1"
    assert ranking.lead_pain.id == "pain_2"


def test_harbour_gifts_ranking_ids_follow_wording_and_leave_unmatched_ids_empty():
    profile = _profile(
        "Gift wrapping is done by hand",
        "Delivery slots fill up late",
        strategic=("No clear story for wholesale buyers",),
    )
    assign_pain_ids(profile)
    ranking = _ranking(
        _rated("pain_1", "No clear story for wholesale buyers", 8.2),
        _rated("pain_2", "Gift wrapping is done by hand", 7.4),
        _rated("pain_3", "A warehouse fire last Tuesday", 6.1),
        lead=_rated("pain_1", "No clear story for wholesale buyers", 8.2),
        deferred=[DeferredPain(id="pain_2", pain="Gift wrapping is done by hand", reason="Not urgent.", conversation_note="")],
        passed=[PassedOverPain(id="pain_1", pain="No clear story for wholesale buyers", reason="Higher priority.")],
    )
    carry_pain_ids(ranking, profile)
    assert [item.id for item in ranking.ranked_pain_points] == ["pain_3", "pain_1", ""]
    assert ranking.lead_pain.id == "pain_3"
    assert ranking.pains_to_defer[0].id == "pain_1"
    assert ranking.passed_over[0].id == "pain_3"


def test_as_judged_recheck_review_and_pain_ids_stay_together_after_the_group_2_merge():
    """Updated PR #50 and Group 3 must both survive in the flow."""
    from leads_analyzer.flows import leads_flow

    research = inspect.getsource(leads_flow.LeadsAnalyzerFlow.research_lead)
    first = research.find("quality = review_research(")
    recheck = research.find("recheck = recheck_earlier_links(")
    second = research.find("quality = review_research(", first + 1)
    assert 0 <= first < recheck < second
    assert "merge_rechecked_signals" in research

    check = inspect.getsource(leads_flow.LeadsAnalyzerFlow.draft_and_validate_email)
    judged_at = check.find("as_judged = checks_as_judged(validation)")
    settled_at = check.find("validation = settle_timing(validation, False if drop_timing else self._dated_reason())")
    emitted_at = check.find("as_judged=as_judged")
    assert 0 <= judged_at < settled_at < emitted_at

    pains = inspect.getsource(leads_flow.LeadsAnalyzerFlow.analyze_pain_points)
    rank = inspect.getsource(leads_flow.LeadsAnalyzerFlow.rate_pain_points)
    match = inspect.getsource(leads_flow.LeadsAnalyzerFlow.match_services)
    assert "assign_pain_ids(profile)" in pains
    assert "carry_pain_ids(scores, self.pain_profile)" in rank
    assert "carry_pain_ids(priority_map, self.pain_profile)" in rank
    assert "carry_pain_ids(recommendation, self.ranking)" in match
