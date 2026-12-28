"""A page that blocks the reader says nothing about the company, so it can't be "not about them"."""

import pytest

from leads_analyzer.own_reading import merge_rechecked_signals, page_supports_claim, recheck_earlier_links, without_comment
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.research_quality import review_research

TODAY = "2026-12-28"
LEAD = {
    "company_name": "Harbour Homes",
    "company_website": "https://harbourhomes.example",
    "contact_name": "Amina Cole",
    "location": "Lekki Phase 1, Lagos, Nigeria",
}
HEADING = "The following text is scraped website content:\n\n"  # GuardedScrapeTool puts this first.
TRAFFIC = "https://www.similarweb.com/website/harbourhomes.example/"
POST = "https://www.instagram.com/reel/Abc123/"
NEWS = "https://news.example/harbour-showroom"
VISITS = (
    "Reports from November 2026 indicate that Harbour Homes had approximately 640 website visits "
    "during that month, highlighting a low organic search visibility"
)
SNIPPET = "In November 2026, harbourhomes.example received an estimated 640 visits worldwide."
FORBIDDEN = "This page couldn't be opened (error 403). Use another source."


def recheck(url, claim, page, snippet="", title="", lead=LEAD):
    seen = PagesRead()
    seen.add(lead["company_website"], f"{lead['company_name']}, Lekki Phase 1, Lagos. " * 8)
    asked = []

    def reader(address):
        if "couldn't be opened" in page:
            seen.fail_open(address, page)
            return page
        seen.add(address, page)
        return HEADING + page

    def searcher(address):
        asked.append(address)
        results = [{"link": address, "title": title, "snippet": snippet, "date": "Dec 20, 2026"}] if snippet else []
        seen.add_results({"organic": results})
        seen.record_search(address, {"organic": results})

    result = recheck_earlier_links([{"url": url, "claim": claim}], lead, TODAY, pages=seen, reader=reader, searcher=searcher)
    return result, seen, asked


@pytest.mark.parametrize(
    "page",
    [
        "",
        "Instagram",
        "Just a moment... Enable JavaScript and cookies to continue",
        "Please verify you are a human. Reference 18f2",
        "Instagram\nLog in\nSign up\nSee photos from your friends.",
        "Access to this page has been denied.",
    ],
)
def test_a_blank_page_a_robot_check_or_a_sign_in_is_not_called_someone_elses(page):
    result, _, _ = recheck(POST, "Harbour Homes opened a showroom", page)
    assert not result["kept"]
    assert result["gone"][0]["reason"] == "page wouldn't open"
    assert "couldn't be checked" in result["gone"][0]["detail"]


def test_an_address_that_names_their_website_is_not_someone_elses_page():
    page = "Discover how the leading digital intelligence service measures traffic for every business. " * 30
    result, _, _ = recheck(TRAFFIC, VISITS, page)
    assert result["gone"][0]["reason"] == "page wouldn't open"


def test_a_real_page_about_another_company_is_still_not_about_them():
    page = "Bayview Hampers made the news! Our Bayview Hampers Lekki grand opening was amazing. 18 August 2026."
    result, _, asked = recheck(POST, "Harbour Homes celebrated its grand opening", page)
    assert result["gone"][0]["reason"] == "not about them"
    assert not asked


def test_a_blocked_post_from_another_company_is_not_kept_from_its_search_result():
    snippet = "Our Bayview Hampers Lekki grand opening made the news. 18 August 2026."
    result, _, _ = recheck(POST, "Harbour Homes celebrated its grand opening", "Log in Sign up", snippet, "Bayview Hampers")
    assert not result["kept"]
    assert result["gone"][0]["reason"] == "page wouldn't open"


@pytest.mark.parametrize("page", ["", "Just a moment...", FORBIDDEN])
def test_a_blocked_page_is_kept_when_its_search_result_confirms_everything(page):
    result, seen, _ = recheck(TRAFFIC, VISITS, page, SNIPPET, "harbourhomes.example traffic")
    kept = result["kept"][0]
    assert kept["confirmed_date"] == "2026-11-01 to 2026-11-30"
    assert kept["checked_from"] == "search result"
    # It also has to survive the review that comes next.
    reviewed = review_research(
        report=f"Harbour Homes builds homes [source: {LEAD['company_website']}]",
        recent_signals=merge_rechecked_signals("", result["kept"]),
        lead=LEAD,
        today=TODAY,
        research_corpus="",
        pages=seen,
    )
    assert "640 website visits" in reviewed.recent_signals
    assert "[recent:" in reviewed.recent_signals


@pytest.mark.parametrize(
    "snippet",
    [
        "In November 2026, harbourhomes.example received an estimated 910 visits worldwide.",
        "harbourhomes.example received an estimated 640 visits worldwide.",  # No date, and the search's own isn't used.
        "In November 2023, harbourhomes.example received an estimated 640 visits worldwide.",
    ],
)
def test_a_search_result_must_give_the_number_and_a_recent_date(snippet):
    result, _, _ = recheck(TRAFFIC, VISITS, "", snippet)
    assert not result["kept"]
    assert result["gone"][0]["reason"] == "page wouldn't open"


def test_a_missing_page_is_not_kept_from_an_old_search_result():
    page = "This page couldn't be opened (error 404). Use another source."
    result, _, asked = recheck(TRAFFIC, VISITS, page, SNIPPET)
    assert result["gone"][0]["reason"] == "not found"
    assert not asked


def test_only_the_confirmed_claim_may_cite_a_page_that_would_not_open():
    from leads_analyzer.unreadable import cites_unreadable

    result, seen, _ = recheck(TRAFFIC, VISITS, FORBIDDEN, SNIPPET)
    assert not cites_unreadable(f"- {result['kept'][0]['claim']} [source: {TRAFFIC}]", seen)
    assert cites_unreadable(f"Their site has no search traffic [source: {TRAFFIC}]", seen)


def test_a_failed_search_leaves_the_item_unchecked():
    seen = PagesRead()
    seen.add(LEAD["company_website"], "Harbour Homes, Lekki Phase 1, Lagos. " * 8)

    def searcher(address):
        raise RuntimeError("no connection")

    result = recheck_earlier_links(
        [{"url": TRAFFIC, "claim": VISITS}], LEAD, TODAY, pages=seen, reader=lambda url: HEADING, searcher=searcher
    )
    assert result["gone"][0]["reason"] == "page wouldn't open"


def test_the_agents_own_comment_is_not_kept_with_the_fact():
    result, _, _ = recheck(TRAFFIC, VISITS, SNIPPET)
    assert result["kept"][0]["claim"].endswith("640 website visits during that month")
    assert "checked_from" not in result["kept"][0]
    assert without_comment("Opened a shop in Yaba, a busy area") == "Opened a shop in Yaba, a busy area"


@pytest.mark.parametrize(
    ("claim", "page", "supported"),
    [
        ("Kora Foods had 12 stores", "Kora Foods now runs 12 busy stores.", True),
        ("Kora Foods has about 1,200 customers", "Kora Foods serves 1,200 happy customers.", True),
        ("Kora Foods had 40 stores", "Kora Foods has 40 staff, 12 stores.", False),
        ("Kora Foods had 40 stores", "Kora Foods has 40 staff and 12 stores.", False),
        ("Kora Foods had 12 new stores", "Kora Foods made 12 new hires for its stores.", False),
        ("Kora Foods had 12 stores", "Kora Foods has 112 stores.", False),
        ("Kora Foods has opened 12 stores", "Kora Foods closed 12 stores.", False),
    ],
)
def test_a_number_is_checked_against_the_thing_it_counts(claim, page, supported):
    assert page_supports_claim(claim, page, company_name="Kora Foods") is supported
