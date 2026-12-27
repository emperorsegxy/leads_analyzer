"""Round 2 review fixes for Engine PR #50. Names are invented. Tests use saved pages only."""

from __future__ import annotations

import pytest

from leads_analyzer.own_reading import recheck_earlier_links
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.rewrite_loop import next_rewrite_step, quoted_rejections

TODAY = "2026-12-27"


def _actions(reasons, *, timing=False, claim=""):
    history = []
    actions = []
    for reason in reasons:
        step = next_rewrite_step(history, reason, timing=timing, claim=claim or reason)
        history.append(step)
        actions.append(step.action)
    return actions


# ── 3.1 rewrite loop must not stop on different problems ─────────────


def test_three_different_grounded_claims_each_retry():
    actions = _actions(
        [
            "'You serve 900 customers' has no source in the research",
            "'You ship to Ghana' has no source in the research",
            "'You use Cartloom' has no source in the research",
        ]
    )
    assert actions == ["retry", "retry", "retry"]


def test_three_different_code_date_messages_each_retry():
    actions = _actions(
        [
            "The email gives a date the research doesn't: '4 December 2026' in 'Your showroom opened on 4 December 2026.'",
            "The email gives a wrong name the research doesn't: 'Harbour Store' in 'Your Harbour Store opening caught my eye.'",
            "The email gives a date the research doesn't: '10 November 2026' in 'Your hire was posted on 10 November 2026.'",
        ]
    )
    assert actions == ["retry", "retry", "retry"]


def test_the_same_ghana_claim_reworded_still_breaks_the_loop():
    actions = _actions(
        [
            "'You ship to Ghana' has no source",
            "'Your Ghana deliveries' is unsourced",
            "'As you deliver across Ghana' isn't in the research",
        ]
    )
    # Round 4: a shared place may change approach, but it must never stop.
    assert actions[0] == "retry"
    assert actions[1] == "change_approach"
    assert actions[2] != "stop"


def test_northwind_clinics_different_grounded_claims_each_retry():
    actions = _actions(
        [
            "'You treat 400 patients' has no source in the research",
            "'You opened a clinic in Nairobi' has no source in the research",
            "'You use Cartloom for bookings' has no source in the research",
        ]
    )
    assert actions == ["retry", "retry", "retry"]


def test_harbour_homes_same_lekki_claim_reworded_still_breaks_the_loop():
    actions = _actions(
        [
            "'You opened a showroom in Lekki' has no source",
            "'Your Lekki showroom opening' is unsourced",
            "'As you open in Lekki' isn't in the research",
        ]
    )
    assert actions[0] == "retry"
    assert actions[1] == "change_approach"
    assert actions[2] == "stop"


# ── 3.2 real feedback must reach the writer ──────────────────────────


EMAIL = "Hi Ada,\n\nYou run a gift shop in Lekki. Your March showroom opening caught my eye.\n\nBest,\nTobi Ade"


@pytest.mark.parametrize(
    "issue",
    [
        "Assumes they have a stock problem without hedging",
        "Claims a pain that does not match the lead pain",
        "The research doesn't say they've a branch, so it's unsourced",
        'Unhedged: "you run a gift shop in Lekki"',
        "Unhedged: “You run a gift shop in Lekki”",
    ],
)
def test_real_unquoted_or_case_different_feedback_is_kept(issue):
    assert quoted_rejections([issue], EMAIL) == [issue]


def test_a_quote_that_is_really_absent_is_still_dropped():
    assert quoted_rejections(['The claim "you raised two million dollars" is unsourced'], EMAIL) == []


def test_northwind_feedback_with_apostrophes_and_case_is_kept():
    email = "Hi Priya,\n\nYou run a clinic in Nairobi.\n\nBest,\nTobi Ade"
    kept = quoted_rejections(
        [
            "The research doesn't say they've a ward, so it's unsourced",
            'Unhedged: "you run a clinic in Nairobi"',
        ],
        email,
    )
    assert kept == [
        "The research doesn't say they've a ward, so it's unsourced",
        'Unhedged: "you run a clinic in Nairobi"',
    ]


def test_harbour_homes_vague_urgency_feedback_is_still_dropped():
    email = "Hi Kola,\n\nYour March showroom opening caught my eye.\n\nBest,\nTobi Ade"
    assert quoted_rejections(["The email is not urgent enough."], email) == []


# ── 3.3 recheck action and story date ────────────────────────────────


GIFTS = {
    "company_name": "Harbour Gifts",
    "company_website": "https://harbourgifts.example/",
    "location": "Lekki, Lagos, Nigeria",
}
GIFTS_NEWS = "https://harbourgifts.example/news/showroom"


def _recheck(lead, url, claim, page, site):
    found = PagesRead()
    found.add(site, f"{lead['company_name']}, {lead['location']}. " * 8)

    def reader(address):
        found.add(address, page)
        return page

    return recheck_earlier_links([{"url": url, "claim": claim}], lead, TODAY, pages=found, reader=reader)


def test_recheck_does_not_keep_a_closed_showroom_when_the_page_says_opened():
    result = _recheck(
        GIFTS,
        GIFTS_NEWS,
        "Closed a showroom in Lekki",
        "Harbour Gifts opened a showroom in Lekki on 12 December 2026.",
        GIFTS["company_website"],
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] in {"not supported", "date unclear"}


def test_recheck_does_not_take_a_related_storys_date():
    result = _recheck(
        GIFTS,
        GIFTS_NEWS,
        "Opened a showroom",
        "Harbour Gifts opened a showroom. / Related: Rival opens store 26 December 2026. / Published 3 May 2023.",
        GIFTS["company_website"],
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] in {"expired", "date unclear"}
    assert "2026-12-26" not in str(result)


def test_northwind_recheck_does_not_keep_a_closed_clinic_when_the_page_says_opened():
    lead = {
        "company_name": "Northwind Clinics",
        "company_website": "https://northwindclinics.example/",
        "location": "Nairobi, Kenya",
    }
    result = _recheck(
        lead,
        "https://northwindclinics.example/news/clinic",
        "Closed a clinic in Nairobi",
        "Northwind Clinics opened a clinic in Nairobi on 8 November 2026.",
        lead["company_website"],
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] in {"not supported", "date unclear"}


def test_harbour_homes_recheck_does_not_take_a_related_hire_date():
    lead = {
        "company_name": "Harbour Homes",
        "company_website": "https://harbourhomes.example/",
        "location": "Lekki, Lagos, Nigeria",
    }
    result = _recheck(
        lead,
        "https://harbourhomes.example/news/showroom",
        "Opened a showroom",
        "Harbour Homes opened a showroom. / Related: Rival hired a manager 20 December 2026. / Published 4 April 2023.",
        lead["company_website"],
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] in {"expired", "date unclear"}
    assert "2026-12-20" not in str(result)
