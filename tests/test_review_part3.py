"""Review fixes for Engine PR #50. Names are invented. Tests use saved pages and mocks only."""

from __future__ import annotations

import inspect
from pathlib import Path

from leads_analyzer.flows import leads_flow
from leads_analyzer.own_reading import recheck_earlier_links
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.rewrite_loop import next_rewrite_step, quoted_rejections
from leads_analyzer.signal_recency import says_nothing_was_found
from leads_analyzer.unreadable import drop_unreadable_claims

TODAY = "2026-12-27"
SITE = "https://harbourhomes.example/"
NEWS = f"{SITE}news/showroom"
LEAD = {
    "company_name": "Harbour Homes",
    "company_website": SITE,
    "contact_name": "Kola Adeleke",
    "contact_title": "CEO",
    "location": "Lekki Phase 1, Lagos, Nigeria",
}
GIFTS = {
    "company_name": "Harbour Gifts",
    "company_website": "https://harbourgifts.example/",
    "location": "Accra, Ghana",
}


# ── 3.1 as_judged before settle_timing ───────────────────────────────


def test_as_judged_is_taken_before_settle_timing_and_emitted():
    source = inspect.getsource(leads_flow.LeadsAnalyzerFlow.draft_and_validate_email)
    judged_at = source.find("as_judged = checks_as_judged(validation)")
    settled_at = source.find("validation = settle_timing(validation, False if drop_timing else self._dated_reason())")
    emitted_at = source.find("as_judged=as_judged")
    assert 0 <= judged_at < settled_at
    assert emitted_at > settled_at


# ── 3.2 rewrite loop compares the problem, not the wording ───────────


MARCH_REJECTIONS = [
    "urgent: the March opening is not a current reason to write",
    "URGENT failed because the March showroom opening is old framing",
    "The email treats the March opening as why now, which is not allowed",
    "Timing is invented around the March opening",
    "No dated reason: March opening cannot support urgency",
    "urgent check: March opening used as a current hook",
    "The March opening does not make this email timely",
    "Fail urgent — March opening presented as happening now",
]


def test_reworded_rejections_about_the_same_march_opening_count_as_repeats():
    history = []
    actions = []
    for reason in MARCH_REJECTIONS:
        step = next_rewrite_step(history, reason, timing=True, claim="March opening")
        history.append(step)
        actions.append(step.action)
    assert actions[0] == "retry"
    assert "change_approach" in actions
    assert actions[-1] in {"drop_timing", "stop"}
    assert actions != ["retry"] * len(actions)


def test_two_different_problems_on_the_same_check_are_not_repeats():
    history = []
    first = next_rewrite_step(history, "urgent: the March opening is not a reason to write", timing=True, claim="March opening")
    history.append(first)
    second = next_rewrite_step(
        history,
        "urgent: the November hiring wave is not a reason to write",
        timing=True,
        claim="November hiring",
    )
    assert first.action == "retry"
    assert second.action == "retry"


# ── 3.3 quotes must match in full ────────────────────────────────────


EMAIL = "Hi Kola,\n\nYour March showroom opening caught my eye.\n\nBest,\nTobi Ade"


def test_a_quoted_claim_that_is_not_in_the_email_is_not_kept():
    kept = quoted_rejections(['The claim "you raised two million dollars" is unsourced'], EMAIL)
    assert kept == []


def test_an_unquoted_real_issue_is_kept_for_the_writer():
    kept = quoted_rejections(["Names a competitor's service as ours"], EMAIL)
    assert kept == ["Names a competitor's service as ours"]


# ── 3.4 recheck keeps only supported, clearly dated news ─────────────


def test_recheck_does_not_keep_a_claim_the_page_does_not_support():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki Phase 1, Lagos. " * 8)

    def reader(url):
        text = "Harbour Homes opened a showroom in Lekki. 4 March 2026."
        found.add(url, text)
        return text

    result = recheck_earlier_links(
        [{"url": NEWS, "claim": "Raised $5m", "saved_date": "2026-11-20"}],
        LEAD,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] in {"not supported", "not found"}


def test_recheck_takes_the_story_date_not_the_page_header_date():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki Phase 1, Lagos. " * 8)

    def reader(url):
        text = "Today is 24 December 2026. Harbour Homes opened a showroom. Published 3 May 2023."
        found.add(url, text)
        return text

    result = recheck_earlier_links(
        [{"url": NEWS, "claim": "Opened a showroom", "saved_date": "2023-05-03"}],
        LEAD,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] == "expired"
    assert "2026-12-24" not in str(result)


def test_recheck_does_not_keep_a_story_whose_date_is_unclear():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki Phase 1, Lagos. " * 8)

    def reader(url):
        text = "Harbour Homes opened a showroom. Also in the archive: 6 March 2024 and 9 April 2025."
        found.add(url, text)
        return text

    result = recheck_earlier_links(
        [{"url": NEWS, "claim": "Opened a showroom", "saved_date": "2026-11-20"}],
        LEAD,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] in {"date unclear", "expired"}


def test_kept_recheck_lines_are_deduplicated_against_existing_signals():
    from leads_analyzer.own_reading import merge_rechecked_signals

    existing = f"- Opened a showroom [date: 2026-03-04] [source: {NEWS}]"
    kept = [{"url": NEWS, "claim": "Opened a showroom", "confirmed_date": "2026-03-04", "status": "kept"}]
    merged = merge_rechecked_signals(existing, kept)
    assert merged.count(NEWS) == 1


# ── 3.5 a later successful open clears the failure ───────────────────


def test_a_page_that_opens_later_is_no_longer_treated_as_failed():
    found = PagesRead()
    found.fail_open(NEWS, "This page couldn't be opened (error 403). Use another source.")
    found.add(NEWS, "Harbour Homes opened a showroom. 4 March 2026.")
    assert found.opened(NEWS)
    assert not found.open_failed(NEWS)
    kept = drop_unreadable_claims(f"- Harbour Homes opened a showroom [source: {NEWS}]\n", found)
    assert "opened a showroom" in kept


def test_a_search_result_does_not_count_as_opening_a_failed_page():
    found = PagesRead()
    found.fail_open(NEWS, "This page couldn't be opened (error 403). Use another source.")
    found.add_results({"organic": [{"link": NEWS, "title": "Harbour Homes opened a showroom", "snippet": "", "date": ""}]})
    assert not found.opened(NEWS)
    assert found.open_failed(NEWS)


def test_recheck_retries_a_page_that_failed_earlier_and_now_opens():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki Phase 1, Lagos. " * 8)
    found.fail_open(NEWS, "This page couldn't be opened (error 403). Use another source.")

    def reader(url):
        text = "Harbour Homes opened a showroom in Lekki. 4 March 2026."
        found.add(url, text)
        return text

    result = recheck_earlier_links(
        [{"url": NEWS, "claim": "Opened a showroom", "saved_date": "2026-11-20"}],
        LEAD,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert result["kept"] and result["kept"][0]["confirmed_date"] == "2026-03-04"


# ── 3.6 real news is not "no funding" ────────────────────────────────


def test_real_news_that_mentions_being_unfunded_is_kept():
    assert not says_nothing_was_found("Harbour Gifts, unfunded until now, bags $2m from Ventures Platform")
    assert not says_nothing_was_found("Grew to 40 staff without funding and opened a second branch in Abuja")
    assert not says_nothing_was_found("Northwind Clinics, unfunded until now, bags $2m from a local investor")


def test_unfunded_on_its_own_is_still_background():
    assert says_nothing_was_found("Harbour Homes is unfunded")
    assert says_nothing_was_found("No recent funding rounds")
    assert says_nothing_was_found("Harbour Gifts is unfunded")
