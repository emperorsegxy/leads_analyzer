"""Round 3 review fixes for Engine PR #50. Names are invented. Tests use saved pages only."""

from __future__ import annotations

from leads_analyzer.own_reading import page_supports_claim, recheck_earlier_links
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.rewrite_loop import next_rewrite_step

TODAY = "2026-12-27"
GIFTS_PAGE = (
    "Harbour Gifts opens Lekki showroom / 12 December 2026 / "
    "The gift company Harbour Gifts has opened a new showroom on Admiralty Way, Lekki."
)
GIFTS = {
    "company_name": "Harbour Gifts",
    "company_website": "https://harbourgifts.example/",
    "location": "Lekki, Lagos, Nigeria",
}
GIFTS_NEWS = "https://harbourgifts.example/news/showroom"


def _actions(reasons, *, timing=False, claim=""):
    history = []
    actions = []
    for reason in reasons:
        step = next_rewrite_step(history, reason, timing=timing, claim=claim or reason)
        history.append(step)
        actions.append(step.action)
    return actions


# ── 2.1 one shared ordinary word is not the same problem ─────────────


def test_opened_in_different_claims_each_retry():
    actions = _actions(
        [
            "'You opened a showroom in March' has no source",
            "'Your Westside store opened to big crowds' has no source",
            "'You opened a warehouse in Abuja' has no source",
        ]
    )
    assert actions == ["retry", "retry", "retry"]


def test_orders_in_different_claims_each_retry():
    actions = _actions(
        [
            "'Your team packs orders by hand' has no source",
            "'Your orders doubled this year' has no source",
            "'You lose orders at weekends' has no source",
        ]
    )
    assert actions == ["retry", "retry", "retry"]


def test_the_same_march_opening_reworded_still_breaks_the_loop():
    actions = _actions(
        [
            "'You opened a showroom in March' has no source",
            "'Your March showroom opening' is unsourced",
            "'As you opened in March' isn't in the research",
        ]
    )
    assert actions[0] == "retry"
    assert actions[1] == "change_approach"
    assert actions[2] == "stop"


def test_the_same_ghana_claim_reworded_still_breaks_the_loop_in_round_3():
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


def test_northwind_clinics_shared_opened_word_each_retry():
    actions = _actions(
        [
            "'You opened a clinic in March' has no source",
            "'Your Westside ward opened to visitors' has no source",
            "'You opened a lab in Nairobi' has no source",
        ]
    )
    assert actions == ["retry", "retry", "retry"]


def test_harbour_homes_same_march_opening_reworded_still_breaks_the_loop():
    actions = _actions(
        [
            "'You opened a showroom in March' has no source",
            "'Your March showroom opening' is unsourced",
            "'As you opened in March' isn't in the research",
        ]
    )
    assert actions == ["retry", "change_approach", "stop"]


# ── 2.2 page support allows word forms and minor extra words ─────────


def test_page_supports_true_showroom_claims_with_word_forms_and_extra_words():
    assert page_supports_claim("Harbour Gifts opened a new retail showroom in Lekki, Lagos", GIFTS_PAGE)
    assert page_supports_claim("Harbour Gifts announced the opening of its Lekki showroom", GIFTS_PAGE)


def test_page_rejects_a_different_action_place_or_figure():
    assert not page_supports_claim("Harbour Gifts closed a new retail showroom in Lekki, Lagos", GIFTS_PAGE)
    assert not page_supports_claim("Harbour Gifts opened a new retail showroom in Abuja", GIFTS_PAGE)
    assert not page_supports_claim("Harbour Gifts raised $5m", GIFTS_PAGE)


def test_recheck_keeps_a_true_showroom_claim_with_extra_words():
    found = PagesRead()
    found.add(GIFTS["company_website"], "Harbour Gifts, Lekki, Lagos. " * 8)

    def reader(url):
        found.add(url, GIFTS_PAGE)
        return GIFTS_PAGE

    result = recheck_earlier_links(
        [{"url": GIFTS_NEWS, "claim": "Harbour Gifts opened a new retail showroom in Lekki, Lagos"}],
        GIFTS,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert result["kept"] and result["kept"][0]["confirmed_date"] == "2026-12-12"
    assert not result["gone"]


def test_northwind_page_supports_opening_word_forms_and_rejects_closed():
    page = (
        "Northwind Clinics opens Nairobi ward / 8 November 2026 / "
        "Northwind Clinics has opened a new ward on Hospital Road, Nairobi."
    )
    assert page_supports_claim("Northwind Clinics opened a new outpatient ward in Nairobi, Kenya", page)
    assert page_supports_claim("Northwind Clinics announced the opening of its Nairobi ward", page)
    assert not page_supports_claim("Northwind Clinics closed a new outpatient ward in Nairobi, Kenya", page)
    assert not page_supports_claim("Northwind Clinics opened a new outpatient ward in Mombasa", page)
