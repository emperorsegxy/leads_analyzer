"""An exact day has to be on the page it came from. A real run dated a 10 November advert 4 December. Names are invented."""

import re
from datetime import date

import pytest
from bs4 import BeautifulSoup

from leads_analyzer.page_tool import date_posted
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.research_quality import review_research

TODAY = "2026-12-27"
SITE = "https://harbourhomes.example"
ADVERT = "https://jobs.example/ng/jobs/sales-lead-conversion-executive-harbour-homes"
LEAD = {
    "company_name": "Harbour Homes",
    "company_website": SITE,
    "contact_name": "Kola Adeleke",
    "contact_title": "CEO",
    "location": "Lekki, Lagos, Nigeria",
}
ROLE = "Harbour Homes is looking for a Sales & Lead Conversion Executive (Hybrid)"
PAGE = "Harbour Homes Lekki Sales & Lead Conversion Executive(Hybrid) On-site Full time 10 Nov Key facts. Similar jobs: Sales Executive 4w ago"
UNDATED = "[undated: not confirmed recent]"


def review(signal, *opened, results=(), posted=None, report=""):
    pages = PagesRead()
    pages.add(SITE, "Harbour Homes, Lekki. Kola Adeleke, CEO")
    for address, text in opened:
        pages.add(address, text, posted if address == ADVERT else None)
    pages.add_results({"organic": [{"link": link, "title": text, "date": day} for link, text, day in results]})
    text = "\n".join(
        [
            "## Company Overview",
            f"- Harbour Homes makes furniture. [source: {SITE}]",
            "## Leadership",
            f"- Kola Adeleke, CEO [source: {SITE}]",
            report,
        ]
    )
    return review_research(text, lead=LEAD, recent_signals=signal, today=TODAY, pages=pages)


def signal(*args, **kwargs):
    return review(*args, **kwargs).recent_signals


@pytest.mark.parametrize(
    "written",
    [
        f"- {ROLE} as of 2026-12-04 [source: {ADVERT}]",
        f"- {ROLE} [date: 2026-12-04] [source: {ADVERT}]",
        f"- **4 December 2026:** {ROLE} [source: {ADVERT}]",
        f"- {ROLE}, posted on December 4th, 2026 [source: {ADVERT}]",
    ],
)
def test_the_adverts_own_date_is_used(written):
    # The search engine's date for the page was wrong too.
    results = [(ADVERT, "Sales & Lead Conversion Executive", "Dec 4, 2026")]
    for posted in (date(2026, 11, 10), None):
        kept = signal(written, (ADVERT, PAGE), results=results, posted=posted)
        assert "[recent: dated 2026-11-10 to 2026-11-10" in kept
        assert "2026-12-04" not in kept and "ecember 4" not in kept and "4 December" not in kept


def test_an_old_advert_isnt_made_to_look_new():
    kept = signal(f"- {ROLE} [date: 2026-12-04] [source: {ADVERT}]", (ADVERT, PAGE), posted=date(2025, 3, 2))
    assert "[stale" in kept and "2025-03-02" in kept


def test_the_report_and_its_lines_with_no_link_follow():
    report = f"## Hiring\n- Sales & Lead Conversion Executive [date: 2026-12-04] [source: {ADVERT}]\n- Date posted: 2026-12-04"
    text = review("", (ADVERT, PAGE), posted=date(2026, 11, 10), report=report).report
    assert "2026-12-04" not in text and text.count("2026-11-10") >= 2


@pytest.mark.parametrize(
    "page",
    [
        "4 December 2026", "December 4th, 2026", "4 Dec", "Dec 4", "2026-12-04", "04/12/2026", "12/04/2026",
        "Updated 1 May 2026. Posted 4 Dec 2026", "Posted 23 days ago", "Harbour Homes 3w", "1 month ago",
    ],
)
def test_a_day_the_page_shows_is_kept(page):
    news = f"{SITE}/news/showroom"
    kept = signal(f"- New showroom opened [date: 2026-12-04] [source: {news}]", (news, f"New showroom. {page}"))
    assert "[recent: dated 2026-12-04 to 2026-12-04" in kept


@pytest.mark.parametrize("page", ["New showroom", "New showroom. 6 March 2026 and 9 April 2026", "Posted 5 months ago", "2 days ago"])
def test_a_day_nothing_shows_is_dropped(page):
    news = f"{SITE}/news/showroom"
    kept = signal(f"- New showroom opened [date: 2026-12-04] [source: {news}]", (news, page)).strip()
    kept = re.sub(r"\s*\[owned:[^\]]+\]", "", kept)
    assert kept.lstrip("- ") == f"New showroom opened [source: {news}] {UNDATED}"


def test_a_page_nobody_opened_is_judged_on_the_search_result():
    claim = f"- New showroom opened [date: 2026-12-04] [source: {SITE}/news/showroom]"
    result = (f"{SITE}/news/showroom", "Harbour Homes opens showroom", "Dec 4, 2026")
    assert "[recent: dated 2026-12-04" in signal(claim, results=[result])
    recovered = signal(claim, results=[(*result[:2], "Nov 2, 2026")])
    assert "2026-11-02" in recovered and "2026-12-04" not in recovered
    assert UNDATED in signal(claim)


def test_the_sites_list_of_news_can_give_the_date():
    claim = f"- New showroom opened [date: 2026-12-04] [source: {SITE}/news/showroom]"
    opened = [(f"{SITE}/news/showroom", "New showroom"), (f"{SITE}/news", "Dec 4, 2026 New showroom")]
    assert "[recent: dated 2026-12-04" in signal(claim, *opened)
    assert UNDATED in signal(claim, opened[0], ("https://other.example", "Dec 4, 2026"))


def test_the_address_can_give_the_date():
    link = "https://news.example/2026/12/04/harbour-homes-showroom"
    assert "[recent: dated 2026-12-04" in signal(f"- Harbour Homes opened a showroom [date: 2026-12-04] [source: {link}]", (link, "Harbour Homes opens in Lekki, Lagos"))


def test_months_and_other_periods_are_left_alone():
    kept = signal(f"- About 515 visits [as-of: 2026-11] [source: {SITE}/stats]", (f"{SITE}/stats", "515 visits"))
    assert "[recent: dated 2026-11-01 to 2026-11-30" in kept


JOB = '{"@type": "JobPosting", "datePosted" : "%s", "title": "Sales"}'


@pytest.mark.parametrize(
    ("page", "posted"),
    [
        (f'<script type="application/ld+json">{JOB % "2026-11-10"}</script>', date(2026, 11, 10)),
        (f'<script type="application/ld+json">{JOB % "2026-12-05T00:00:00"}</script>', date(2026, 12, 5)),
        ('<meta itemprop="datePosted" content="2026-11-10">', date(2026, 11, 10)),
        (f'<script type="application/ld+json">[{JOB % "2026-11-10"}, {JOB % "2026-12-01"}]</script>', None),
        (f'<script type="application/ld+json">{JOB % "2026-19-40"}</script>', None),
        ("<p>Posted 10 Nov</p>", None),
    ],
)
def test_the_date_job_sites_keep_out_of_sight_is_found(page, posted):
    assert date_posted(BeautifulSoup(page, "html.parser")) == posted
