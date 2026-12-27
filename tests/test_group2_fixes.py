"""Group 2 fixes: search logs, rewrite loops, empty funding, unread pages, old proof, recovered dates.

Names are invented. Tests use saved pages and mocks only.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from types import SimpleNamespace

import pytest

from leads_analyzer.pages_read import PagesRead, pages
from leads_analyzer.pipeline_logic import MAX_EMAIL_ITERATIONS, NO_DATED_REASON
from leads_analyzer.research_quality import review_research
from leads_analyzer.signal_recency import has_dated_reason, says_nothing_was_found
from leads_analyzer.site_facts import absence_issues, says_missing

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
CLINIC = {
    "company_name": "Northwind Clinics",
    "company_website": "https://northwindclinics.example/",
    "contact_name": "Priya Shah",
    "contact_title": "Managing Director",
    "location": "Nairobi, Kenya",
}
REPORT = f"""# Harbour Homes
## Company Overview
- Harbour Homes makes furniture. [source: {SITE}]
## Service-Relevant Signals
- none observed
"""
UNDATED = "[undated: not confirmed recent]"


def _review(found, report=REPORT, signals="", lead=LEAD):
    return review_research(report, lead=lead, recent_signals=signals, today=TODAY, pages=found)


# ── 2A. Own-search logging and rerun link rechecking ─────────────────


def test_an_error_page_is_an_open_failure_not_page_text():
    from leads_analyzer.own_reading import page_open_failed

    failed, reason = page_open_failed("This page couldn't be opened (error 403). Use another source.")
    assert failed and "couldn't be opened" in reason
    ok, _ = page_open_failed("Harbour Homes opened a showroom in Lekki.")
    assert not ok


def test_own_searches_record_query_results_opens_failures_and_rejections(monkeypatch, caplog):
    from leads_analyzer import own_reading, search_tool
    from leads_analyzer.own_reading import own_search_summary, read_by_code

    pages.clear()
    opened = []

    def search(self, query, kind, kwargs):
        found = {
            "organic": [
                {"link": NEWS, "title": "Harbour Homes opens a showroom", "snippet": "Lekki", "date": "Nov 20, 2026"},
                {"link": "https://boats.example/harbour", "title": "Boats for sale", "snippet": "Harbour views"},
            ]
        }
        pages.add_results(found)
        return found

    def read(self, website_url):
        opened.append(website_url)
        if "couldn't" in website_url or website_url.endswith("/closed"):
            text = "This page couldn't be opened (error 403). Use another source."
            pages.fail_open(website_url, text)
            return text
        if website_url.rstrip("/") == SITE.rstrip("/"):
            pages.add(SITE, "Harbour Homes, Lekki. " * 20)
        else:
            pages.add(website_url, f"Harbour Homes page {website_url}")
        return "Harbour Homes"

    monkeypatch.setattr(search_tool, "RETRY_AFTER", 0)
    monkeypatch.setattr(search_tool.GuardedSerperTool, "_search", search)
    monkeypatch.setattr(own_reading.GuardedScrapeTool, "_run", read)
    with caplog.at_level(logging.INFO):
        read_by_code(LEAD, pages)
    summary = own_search_summary(pages)
    assert summary["queries"], summary
    first = summary["queries"][0]
    assert first["query"]
    assert "results" in first and "opened" in first and "failed_to_open" in first and "rejected" in first
    log_text = " ".join(record.getMessage() for record in caplog.records)
    assert "Harbour Homes" in log_text or first["query"] in log_text
    pages.clear()


def test_recheck_keeps_a_live_recent_owned_page_and_never_reuses_the_saved_date():
    from leads_analyzer.own_reading import recheck_earlier_links

    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki Phase 1, Lagos. " * 8)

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
    assert result["kept"][0]["url"] == NEWS
    assert result["kept"][0]["confirmed_date"] == "2026-03-04"
    assert result["kept"][0]["confirmed_date"] != "2026-11-20"
    assert not result["gone"]


@pytest.mark.parametrize(
    ("page", "reason"),
    [
        ("This page couldn't be opened (error 403). Use another source.", "page wouldn't open"),
        ("This page couldn't be opened (error 404). Use another source.", "not found"),
        ("Bayview Motors opened a showroom. 20 November 2026.", "not about them"),
        ("Harbour Homes opened a showroom. 10 January 2024.", "expired"),
    ],
)
def test_recheck_records_why_earlier_news_is_gone(page, reason):
    from leads_analyzer.own_reading import recheck_earlier_links

    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki Phase 1, Lagos. " * 8)

    def reader(url):
        if "couldn't be opened" in page:
            found.fail_open(url, page)
            return page
        found.add(url, page)
        return page

    result = recheck_earlier_links(
        [{"url": NEWS, "claim": "Opened a showroom", "saved_date": "2026-11-20"}],
        LEAD,
        TODAY,
        pages=found,
        reader=reader,
    )
    assert not result["kept"]
    assert result["gone"][0]["reason"] == reason
    assert result["gone"][0]["url"] == NEWS


def test_recheck_links_can_come_from_the_lead_or_the_environment(monkeypatch):
    from leads_analyzer.own_reading import parse_recheck_links

    payload = parse_recheck_links({"recheck_links": [NEWS]})
    assert payload[0]["url"] == NEWS
    monkeypatch.setenv("RECHECK_LINKS", json.dumps([{"url": NEWS, "saved_date": "2026-01-01"}]))
    from_env = parse_recheck_links({})
    assert from_env[0]["url"] == NEWS
    # A saved date is input only. Rechecking still has to open the page.
    assert from_env[0]["saved_date"] == "2026-01-01"


# ── 2B. Break the 10-iteration rewrite loop ──────────────────────────


def test_max_email_iterations_stays_ten():
    assert MAX_EMAIL_ITERATIONS == 10


def test_the_same_timing_rejection_twice_changes_approach_then_drops_why_now():
    from leads_analyzer.rewrite_loop import next_rewrite_step

    history = []
    first = next_rewrite_step(history, "urgent: invented why now", timing=True, claim="the March showroom")
    history.append(first)
    assert first.action == "retry"
    second = next_rewrite_step(history, "urgent: invented why now", timing=True, claim="the March showroom")
    history.append(second)
    assert second.action == "change_approach"
    assert "stop using" in second.instruction.lower()
    assert "the March showroom" in second.instruction
    third = next_rewrite_step(history, "urgent: invented why now", timing=True, claim="the March showroom")
    assert third.action == "drop_timing"
    assert NO_DATED_REASON in third.instruction or "No dated reason found" in third.instruction


def test_a_repeated_non_timing_rejection_stops_early_and_never_marks_passed():
    from leads_analyzer.rewrite_loop import next_rewrite_step

    history = []
    reason = "grounded: 'Your kitchens cost ₦9M.'"
    history.append(next_rewrite_step(history, reason, timing=False, claim="₦9M"))
    second = next_rewrite_step(history, reason, timing=False, claim="₦9M")
    history.append(second)
    assert second.action == "change_approach"
    third = next_rewrite_step(history, reason, timing=False, claim="₦9M")
    assert third.action == "stop"
    assert third.passed is False


def test_a_rejection_must_quote_the_offending_sentence():
    from leads_analyzer.rewrite_loop import quoted_rejections

    email = "Hi Kola,\n\nYour March showroom opening caught my eye.\n\nBest,\nTobi Ade"
    kept = quoted_rejections(
        ["The email invents urgency: 'Your March showroom opening caught my eye.'"],
        email,
    )
    assert kept and "Your March showroom opening caught my eye." in kept[0]
    dropped = quoted_rejections(["The email is not urgent enough."], email)
    assert dropped == []


# ── 2C. Unfunded / no funding rounds is not news ─────────────────────


@pytest.mark.parametrize(
    "line",
    [
        "noted as unfunded in a report by Harbour Review, indicating no recent funding rounds",
        "Harbour Homes is unfunded",
        "no funding rounds",
        "no recent funding rounds",
        "Northwind Clinics has had no recent funding rounds",
    ],
)
def test_unfunded_and_no_funding_rounds_are_empty_findings(line):
    assert says_nothing_was_found(line)


def test_unfunded_wording_is_not_dated_news_and_does_not_give_a_dated_reason():
    line = (
        "- Harbour Homes is noted as unfunded in a report by Harbour Review, "
        f"indicating no recent funding rounds [as-of: 2026-11] [source: {SITE}about]"
    )
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki. " * 10)
    found.add(f"{SITE}about", "Harbour Homes is noted as unfunded. November 2026.")
    result = _review(found, signals=line)
    assert "unfunded" not in result.recent_signals.lower() or "[recent" not in result.recent_signals
    assert not has_dated_reason(result.recent_signals, result.report, TODAY, LEAD)
    # The background fact can stay in the report.
    assert "unfunded" in result.report.lower() or "no recent funding" in line


def test_real_funding_news_still_counts():
    assert not says_nothing_was_found("Harbour Homes raised a funding round in November 2026")


# ── 2D. Unreadable pages are not evidence ────────────────────────────


def test_a_claim_from_a_page_that_would_not_open_is_removed_from_research_and_pains():
    from leads_analyzer.unreadable import drop_unreadable_claims, drop_unreadable_pains

    linkedin = "https://linkedin.example/company/harbour-homes"
    found = PagesRead()
    found.fail_open(linkedin, "This page couldn't be opened (error 999). Use another source.")
    report = (
        REPORT
        + f"- Harbour Homes has no recent LinkedIn posts [source: {linkedin}]\n"
        + "- Harbour Homes makes furniture. [source: {SITE}]\n"
    )
    kept = drop_unreadable_claims(report, found)
    assert "no recent LinkedIn posts" not in kept
    assert "makes furniture" in kept

    pain = SimpleNamespace(description="Their LinkedIn page couldn't be opened, so they have no recent posts.")
    real = SimpleNamespace(description="Quotes wait because nobody owns the follow-up.")
    profile = SimpleNamespace(
        operational_pain_points=[real],
        strategic_pain_points=[pain],
        primary_trigger="LinkedIn couldn't be opened.",
        messaging_angle="Proof",
        buyer_context="",
    )
    drop_unreadable_pains(profile, found)
    assert profile.operational_pain_points == [real]
    assert profile.strategic_pain_points == []
    assert "couldn't be opened" not in (profile.primary_trigger or "").lower()


def test_research_and_pain_prompts_say_an_unreadable_page_is_not_evidence():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src" / "leads_analyzer" / "crews"
    research = (root / "researcher_crew" / "config" / "tasks.yaml").read_text(encoding="utf-8")
    pains = (root / "pain_points_crew" / "config" / "tasks.yaml").read_text(encoding="utf-8")
    for text in (research, pains):
        assert "couldn't be opened" in text.lower() or "could not be opened" in text.lower()
        assert "says nothing" in text.lower() or "not evidence" in text.lower()


# ── 2E. Missing / old-proof claims in other words ────────────────────


@pytest.mark.parametrize(
    "claim",
    [
        "nothing recent",
        "nothing recent to validate",
        "A buyer has nothing recent to go on.",
        "Your six-year-old proof is all a buyer can see.",
        "Buyers have nothing recent to validate on your site.",
    ],
)
def test_old_or_missing_recent_proof_is_caught(claim):
    assert says_missing(claim) or absence_issues(claim)


@pytest.mark.parametrize(
    "claim",
    [
        "Your homepage has client reviews. We'd turn the corporate one into a short case study you can send with a quote.",
        "Your testimonials are a year or two old.",
        "If your gifting page doesn't show up on Google, a buyer can ask someone else for a quote.",
        "The handoff from quote to dispatch has no visible single owner.",
        "More orders tend to come in May.",
    ],
)
def test_ordinary_sentences_are_not_treated_as_missing_proof(claim):
    assert not says_missing(claim)
    assert not absence_issues(claim)


# ── 2F. Recover real dates instead of dropping ───────────────────────


def test_a_wrong_stated_date_is_replaced_with_the_date_on_the_page():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki. " * 8)
    found.add(NEWS, "Harbour Homes opened a showroom. 2 November 2026.")
    kept = _review(found, signals=f"- New showroom opened [date: 2026-12-04] [source: {NEWS}]").recent_signals
    assert "2026-11-02" in kept
    assert "2026-12-04" not in kept
    assert UNDATED not in kept


def test_a_wrong_stated_date_is_replaced_with_the_search_result_date():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki. " * 8)
    found.add(NEWS, "Harbour Homes opened a showroom in Lekki.")
    found.add_results({"organic": [{"link": NEWS, "title": "Harbour Homes opens showroom", "snippet": "", "date": "Nov 2, 2026"}]})
    kept = _review(found, signals=f"- New showroom opened [date: 2026-12-04] [source: {NEWS}]").recent_signals
    assert "2026-11-02" in kept
    assert UNDATED not in kept


def test_when_only_the_month_is_certain_the_month_is_kept():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki. " * 8)
    found.add(NEWS, "Harbour Homes opened a showroom in November 2026.")
    kept = _review(found, signals=f"- New showroom opened [date: 2026-12-04] [source: {NEWS}]").recent_signals
    assert "2026-11" in kept
    assert "2026-12-04" not in kept
    assert "[recent: dated 2026-11-01 to 2026-11-30" in kept


def test_instagram_blocking_the_reader_keeps_the_item_undated_and_says_so():
    post = "https://instagram.example/p/harbourhomes-showroom"
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki. " * 8)
    found.fail_open(post, "This page couldn't be opened (error 403). Use another source.")
    result = _review(
        found,
        signals=f"- Harbour Homes posted a showroom photo [date: 2026-12-04] [source: {post}]",
    )
    text = f"{result.recent_signals}\n{result.report}"
    assert "showroom photo" in text.lower() or "showroom" in result.recent_signals.lower()
    assert "instagram" in text.lower() or "blocked" in text.lower()
    assert "2026-12-04" not in result.recent_signals
    assert UNDATED in result.recent_signals or "undated" in result.recent_signals.lower()


def test_two_dates_on_a_page_are_not_guessed():
    found = PagesRead()
    found.add(SITE, "Harbour Homes, Lekki. " * 8)
    found.add(NEWS, "New showroom. 6 March 2026 and 9 April 2026")
    kept = _review(found, signals=f"- New showroom opened [date: 2026-12-04] [source: {NEWS}]").recent_signals
    assert UNDATED in kept
    assert "2026-03-06" not in kept and "2026-04-09" not in kept
