"""Round 4 review fixes for Engine PR #50. Names are invented. Tests use saved pages only."""

from __future__ import annotations

from pathlib import Path

from leads_analyzer.own_reading import page_supports_claim, recheck_earlier_links
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.rewrite_loop import next_rewrite_step

TODAY = "2026-12-27"
SRC = Path(__file__).resolve().parents[1] / "src" / "leads_analyzer"
KORA_PAGE = (
    "Kora Foods opens Bodija depot. 12 December 2026. "
    "Kora Foods has opened a cold-storage depot in Bodija."
)
KORA = {
    "company_name": "Kora Foods",
    "company_website": "https://korafoods.example/",
    "location": "Bodija, Nigeria",
}
KORA_NEWS = "https://korafoods.example/news/depot"
PALM_PAGE = (
    "Palmwright Mills opens Sunvale mill. 8 November 2026. "
    "Palmwright Mills has opened a grain mill in Sunvale."
)


def _actions(reasons, *, timing=False, claim="", company_name="", sender_company=""):
    history = []
    actions = []
    for reason in reasons:
        step = next_rewrite_step(
            history,
            reason,
            timing=timing,
            claim=claim or reason,
            company_name=company_name,
            sender_company=sender_company,
        )
        history.append(step)
        actions.append(step.action)
    return actions


def test_src_has_no_round_3_review_fitting_word_lists():
    forbidden = ("LOCAL_PLACES", "PARENT_PLACES", "MINOR_EXTRA")
    example_names = (
        "kora foods",
        "shopify",
        "ibadan",
        "bodija",
        "kigali",
        "palmwright",
        "sunvale",
        "redhill",
    )
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for name in forbidden:
            assert name not in text, f"{path.name} still has {name}"
        lowered = text.lower()
        for name in example_names:
            assert name not in lowered, f"{path.name} still has {name}"


# ── 1. rewrite loop stop rule ────────────────────────────────────────


def test_kora_foods_different_grounded_claims_do_not_stop():
    actions = _actions(
        [
            '"Kora Foods ships to Rwanda every week" has no source',
            '"Kora Foods uses Shopify for its shop" has no source',
            '"Kora Foods lost its warehouse manager" has no source',
        ],
        company_name="Kora Foods",
        sender_company="Northwind Clinics",
    )
    assert actions == ["retry", "retry", "retry"]
    assert "stop" not in actions


def test_ibadan_shared_place_never_stops_after_three_different_claims():
    actions = _actions(
        [
            '"Your Ibadan shop lost its manager" has no source',
            '"You deliver across Ibadan by bike" has no source',
            '"Ibadan customers wait days for replies" has no source',
        ],
        company_name="Kora Foods",
    )
    assert actions[0] == "retry"
    assert actions[1] == "change_approach"
    assert actions[2] != "stop"
    assert "stop" not in actions


def test_ghana_shared_place_may_change_approach_but_never_stops():
    actions = _actions(
        [
            "'You ship to Ghana' has no source",
            "'Your Ghana deliveries' is unsourced",
            "'As you deliver across Ghana' isn't in the research",
        ]
    )
    assert actions[0] == "retry"
    assert actions[1] == "change_approach"
    assert actions[2] != "stop"


def test_same_late_invoice_claim_reworded_stops_after_change_of_approach():
    actions = _actions(
        [
            "'Your invoices go out late' has no source",
            "'Your late invoices slow you down' has no source",
            "'Invoices that go out late' has no source",
        ]
    )
    assert actions == ["retry", "change_approach", "stop"]


def test_same_check_five_drafts_in_a_row_stops_whatever_the_wording():
    actions = _actions(
        [
            'grounded: "Kora Foods ships to Rwanda every week" has no source',
            'grounded: "Kora Foods uses Shopify for its shop" has no source',
            'grounded: "Kora Foods lost its warehouse manager" has no source',
            'grounded: "Kora Foods packs hampers by hand" has no source',
            'grounded: "Kora Foods answers shop mail overnight" has no source',
        ],
        company_name="Kora Foods",
    )
    assert actions[:4] == ["retry", "retry", "retry", "retry"]
    assert actions[4] == "stop"


def test_change_approach_does_not_stop_an_unrelated_later_problem():
    history = []
    reasons = [
        "'Your invoices go out late' has no source",
        "'Your late invoices slow you down' has no source",
        '"Kora Foods uses Shopify for its shop" has no source',
        '"Kora Foods uses Shopify for its shop" has no source',
    ]
    actions = []
    for reason in reasons:
        step = next_rewrite_step(
            history,
            reason,
            timing=False,
            claim=reason,
            company_name="Kora Foods",
        )
        history.append(step)
        actions.append(step.action)
    assert actions[0] == "retry"
    assert actions[1] == "change_approach"
    assert actions[2] == "retry"
    assert actions[3] == "change_approach"
    assert "stop" not in actions


def test_timing_problems_still_drop_timing_after_a_repeated_hook():
    actions = _actions(
        [
            "urgent: the March opening is not a reason to write",
            "urgent: the March opening is still not a reason to write",
            "urgent: March opening cannot support urgency",
        ],
        timing=True,
        claim="March opening",
    )
    assert actions[0] == "retry"
    assert actions[1] == "change_approach"
    assert actions[2] == "drop_timing"


def test_palmwright_shared_company_name_alone_does_not_stop():
    actions = _actions(
        [
            '"Palmwright Mills ships to Tamale every week" has no source',
            '"Palmwright Mills uses Cartloom for its shop" has no source',
            '"Palmwright Mills lost its mill manager" has no source',
        ],
        company_name="Palmwright Mills",
        sender_company="Harbour Homes",
    )
    assert actions == ["retry", "retry", "retry"]


# ── 2. page support without place or extra word lists ────────────────


def test_kora_page_supports_true_depot_claims_with_extra_describing_words():
    assert page_supports_claim(
        "Kora Foods opened a new depot in Bodija, Ibadan",
        KORA_PAGE,
        company_name="Kora Foods",
    )
    assert page_supports_claim(
        "Kora Foods opened a flagship depot in Bodija",
        KORA_PAGE,
        company_name="Kora Foods",
    )
    assert page_supports_claim(
        "Kora Foods confirmed the opening of its Bodija depot",
        KORA_PAGE,
        company_name="Kora Foods",
    )


def test_kora_page_rejects_a_different_place_action_or_thing():
    assert not page_supports_claim("Kora Foods opened a depot in Kigali", KORA_PAGE, company_name="Kora Foods")
    assert not page_supports_claim("Kora Foods sold its Bodija depot", KORA_PAGE, company_name="Kora Foods")
    assert not page_supports_claim("Kora Foods shut its Bodija depot", KORA_PAGE, company_name="Kora Foods")
    assert not page_supports_claim(
        "Kora Foods opened a retail store in Bodija",
        KORA_PAGE,
        company_name="Kora Foods",
    )


def test_recheck_keeps_a_true_kora_depot_claim_and_says_unconfirmed_when_it_cannot():
    found = PagesRead()
    found.add(KORA["company_website"], "Kora Foods, Bodija. " * 8)

    def reader(url):
        found.add(url, KORA_PAGE)
        return KORA_PAGE

    kept = recheck_earlier_links(
        [{"url": KORA_NEWS, "claim": "Kora Foods opened a new depot in Bodija, Ibadan"}],
        KORA,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert kept["kept"] and kept["kept"][0]["confirmed_date"] == "2026-12-12"

    gone = recheck_earlier_links(
        [{"url": KORA_NEWS, "claim": "Kora Foods opened a depot in Kigali"}],
        KORA,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert not gone["kept"]
    assert gone["gone"][0]["reason"] == "not supported"
    detail = gone["gone"][0]["detail"].lower()
    assert "could not confirm" in detail
    assert "contradict" not in detail


def test_palmwright_page_supports_opening_forms_and_rejects_a_sold_mill():
    assert page_supports_claim(
        "Palmwright Mills opened a new mill in Sunvale, Redhill",
        PALM_PAGE,
        company_name="Palmwright Mills",
    )
    assert page_supports_claim(
        "Palmwright Mills announced the opening of its Sunvale mill",
        PALM_PAGE,
        company_name="Palmwright Mills",
    )
    assert not page_supports_claim(
        "Palmwright Mills sold its Sunvale mill",
        PALM_PAGE,
        company_name="Palmwright Mills",
    )
    assert not page_supports_claim(
        "Palmwright Mills opened a retail shop in Sunvale",
        PALM_PAGE,
        company_name="Palmwright Mills",
    )
