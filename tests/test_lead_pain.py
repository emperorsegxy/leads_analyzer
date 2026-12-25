"""The sums and rules that decide which pain to lead with."""

import pytest

from leads_analyzer.catalogue import format_catalogue_for_prompt
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainPriorityMap, PainScores
from leads_analyzer.crews.service_matching_crew.service_matching_crew import (
    ServiceRecommendation,
)
from leads_analyzer.lead_pain import align, choose_service, rank_pains

CATALOGUE = format_catalogue_for_prompt()


def pain(name, buyer=(8, 8, 8), ours=(7, 7, 7), services=("Revenue Engine™",), **more):
    severity, urgency, cost = buyer
    fit, reach, edge = ours
    return {
        "pain": name,
        "category": "operational",
        "severity": severity,
        "urgency": urgency,
        "cost_of_inaction": cost,
        "service_fit": fit,
        "addressability": reach,
        "competitive_advantage": edge,
        "matching_services": list(services),
        "opening_case": f"About {name}.",
        "worth_opening_with": True,
        "defer_reason": "",
        "conversation_note": "",
        **more,
    }


def rank(*pains):
    return rank_pains(PainScores(pains=list(pains), strategic_note="Note."), CATALOGUE)


BRAND = pain(
    "Institutional brand authority is trailing the size of the business",
    (7, 6, 7), (8, 7, 6), ("Google My Name™", "Authority Builder™"),
)  # fmt: skip
HANDOFF = pain(
    "Campaign-to-sales handoff is likely breaking when an off-plan enquiry could belong to anyone",
    (8, 8, 8), (5, 5, 4), defer_reason="Not the root cause.",
)  # fmt: skip
CAPITAL = pain("No evidenced capital structure", (8, 7, 8), (4, 4, 4), ["Investor Readiness Program™"])


def test_an_urgent_pain_leads_over_a_higher_priority_one_that_can_wait():
    """A real run led with brand authority here, against its own urgency rule and with wrong sums."""
    result = rank(HANDOFF, CAPITAL, BRAND)
    assert [(p.buyer_impact_score, p.service_opportunity_score) for p in result.ranked_pain_points] == [
        (6.7, 7.0), (8.0, 4.7), (7.7, 4.0),
    ]  # fmt: skip
    assert [round(p.priority_score, 1) for p in result.ranked_pain_points] == [6.8, 6.5, 6.0]
    assert result.lead_pain.pain == HANDOFF["pain"]
    assert result.lead_pain.matching_services == ["Revenue Engine™"]
    assert result.lead_pain_reasoning == HANDOFF["opening_case"]
    [passed] = result.passed_over
    assert passed.pain == BRAND["pain"]
    assert passed.reason == "Its urgency is 6, and a lead pain needs at least 7."
    # It leads now, so it can't also be one to avoid.
    assert result.pains_to_defer == []


def test_the_highest_priority_leads_when_it_meets_the_rules():
    result = rank(pain("b", (7, 7, 7)), pain("a", (9, 9, 9)))
    assert (result.lead_pain.pain, result.passed_over) == ("a", [])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"services": ["none"]}, "No service"),
        ({"services": ["Made Up Service™"]}, "No service"),
        ({"worth_opening_with": False}, "too abstract"),
    ],
)
def test_other_reasons_a_pain_is_passed_over(change, reason):
    result = rank(pain("top", (10, 10, 10), **change), pain("next"))
    assert result.lead_pain.pain == "next"
    assert reason in result.passed_over[0].reason


def test_when_nothing_meets_every_rule_the_last_rules_go_first():
    slow = pain("slow", (9, 5, 9))
    # Nothing is urgent, but one has a service, so that one leads.
    result = rank(pain("unserved", (10, 6, 10), services=[]), slow)
    assert result.lead_pain.pain == "slow"
    assert [p.reason for p in result.passed_over] == ["No service in the catalogue treats it."]
    # An urgent pain that's abstract beats one that isn't urgent.
    assert rank(slow, pain("vague", (7, 7, 7), worth_opening_with=False)).lead_pain.pain == "vague"
    assert rank(pain("x", services=[])).lead_pain.pain == "x"


def test_services_are_spelled_as_in_the_catalogue_and_scores_stay_in_range():
    result = rank(pain("a", (12, 10, 10), (0, 1, 1), ["revenue engine", "Revenue Engine™"]))
    assert result.lead_pain.matching_services == ["Revenue Engine™"]
    assert (result.lead_pain.buyer_impact_score, result.lead_pain.service_opportunity_score) == (10, 1)


def test_no_pains_is_an_error():
    with pytest.raises(ValueError, match="No pains"):
        rank()


def service(name, about, fit=7, impact=8):
    return {
        "service_name": name, "pain_addressed": about, "fit_score": fit,
        "impact_score": impact, "rationale": f"Why {name}.",
    }  # fmt: skip


def test_choosing_a_service_works_on_runs_from_before_urgency_was_kept():
    old = rank(BRAND, HANDOFF, CAPITAL)
    old.lead_pain = old.ranked_pain_points[0]
    data = old.model_dump(exclude={"passed_over"})
    for item in [*data["ranked_pain_points"], data["lead_pain"]]:
        del item["urgency"]
    data["pains_to_defer"] = [
        {"pain": "Campaign-to-sales handoff is likely breaking.", "reason": "r", "conversation_note": "n"},
        {"pain": "Capital structure.", "reason": "r", "conversation_note": "n"},
    ]
    match = {
        "headline_service": service("Google My Name™", "Institutional brand authority is trailing."),
        "shortlist": [
            service("Revenue Engine™", "Campaign-to-sales handoff is likely breaking.", 8, 9),
            service("Authority Builder™", "Institutional brand authority is trailing."),
        ],
        "lead_with_pitch": "Google My Name can help.",
        "services_to_avoid": ["Revenue Engine: too big", "Market Mapper: no need"],
        "recommendation_reasoning": "Because.",
    }
    new_rank, new_match = choose_service("Revenue Engine", data, match)
    assert new_rank["lead_pain"]["pain"] == HANDOFF["pain"]
    assert [p["pain"] for p in new_rank["pains_to_defer"]] == ["Capital structure."]
    assert PainPriorityMap.model_validate(new_rank)
    assert new_match["headline_service"]["fit_score"] == 8
    assert [s["service_name"] for s in new_match["shortlist"]] == ["Google My Name™", "Authority Builder™"]
    assert "Google" not in new_match["lead_with_pitch"]
    assert new_match["services_to_avoid"] == ["Market Mapper: no need"]


# ── The service has to treat the lead pain ───────────────────────────


def advice(headline, *shortlist):
    return ServiceRecommendation(
        headline_service=headline,
        shortlist=[headline, *shortlist],
        lead_with_pitch=f"{headline['service_name']} can help.",
        services_to_avoid=["Authority Builder™: slow", "Market Mapper™: no need"],
        recommendation_reasoning="Because.",
    )


ROUTING = service("Revenue Engine™", "The campaign-to-sales handoff is likely breaking.")
AUTHORITY = "Institutional brand authority is trailing."


def test_a_service_for_another_pain_gives_way_to_one_for_the_lead_pain():
    """A real rerun led with brand authority and offered a sales service, so the email matched neither."""
    ranking = rank(BRAND)
    ranking.ranked_pain_points += rank(HANDOFF).ranked_pain_points
    pick = advice(
        ROUTING,
        service("Google My Name™", AUTHORITY, 6, 6),
        service("Authority Builder™", AUTHORITY, 7, 6),
    )
    assert align(ranking, pick) is False
    assert pick.headline_service.service_name == "Authority Builder™"
    assert [s.service_name for s in pick.shortlist] == ["Revenue Engine™", "Google My Name™"]
    assert "Revenue Engine™ can help" not in pick.lead_with_pitch
    assert pick.services_to_avoid == ["Market Mapper™: no need"]
    assert ranking.lead_pain.pain == BRAND["pain"]


def test_the_pain_gives_way_when_nothing_on_the_shortlist_treats_it():
    ranking = rank(pain("Old lead", (9, 9, 9), services=["Market Mapper™"]), HANDOFF, BRAND)
    assert ranking.lead_pain.pain == "Old lead"
    pick = advice(ROUTING)
    assert align(ranking, pick) is True
    assert pick.headline_service.service_name == "Revenue Engine™"
    assert ranking.lead_pain.pain == HANDOFF["pain"]
    assert [(p.pain, p.reason) for p in ranking.passed_over] == [
        ("Old lead", "No service that treats it made the shortlist.")
    ]
    assert ranking.pains_to_defer == []


def test_a_matching_pick_is_left_alone():
    ranking, pick = rank(HANDOFF, BRAND), advice(ROUTING)
    before = (ranking.model_copy(deep=True), pick.model_copy(deep=True))
    assert align(ranking, pick) is False
    assert (ranking, pick) == before
