"""Warnings and dates a person can trust. The wording is from real runs, with invented names."""

from datetime import date

import pytest

from leads_analyzer.page_tool import rough_month
from leads_analyzer.pages_read import Advert, PagesRead
from leads_analyzer.research_quality import review_research

TODAY = "2026-12-27"
SITE = "https://harbourgifts.example"
JOB = "https://jobs.example/ng/jobs/administrative-support-officer-harbour-gifts"
GLASS = "https://www.glassdoor.example/job-listing/site-supervisor-harbour-gifts.htm"
LEAD = {
    "company_name": "Harbour Gifts", "company_website": SITE, "contact_name": "Ada Obi", "contact_title": "CEO",
    "location": "Lekki Phase 1, Lagos, Nigeria", "employee_count": "", "annual_revenue": "", "industry": "Gifts", "notes": "",
}


def review(conflict="", signal="", hiring="- none found", founded="", notes="", pages=None):
    if pages is None:
        pages = PagesRead()
        pages.add(f"{SITE}/about", "Harbour Gifts, Lekki, Lagos. We started off at our store in 2015.")
        pages.add_results({"organic": [{"link": "https://social.example/harbourgifts", "title": "Harbour Gifts", "snippet": "Founded in 2016. Lagos"}]})
    report = f"""## Company Overview
- Harbour Gifts sells gift boxes. [source: {SITE}/about]
{founded}
## Hiring
{hiring}
## Lead vs Research Conflicts
{conflict or "- none detected"}
"""
    return review_research(report, lead={**LEAD, "notes": notes}, recent_signals=signal, today=TODAY, pages=pages)


# ── "You said" ───────────────────────────────────────────────────────


def test_two_sources_are_named_when_nobody_typed_a_year():
    result = review("- Year founded: lead input `2015` vs research `2016`")
    [found] = result.conflicts
    assert found.sources == (f"{SITE}/about", "https://social.example/harbourgifts")
    assert f"one source says `2015` ({SITE}/about), another says `2016`" in result.fact_conflicts
    assert "lead input" not in result.fact_conflicts
    # Reading the report again changes nothing.
    again = review_research(result.report, lead=LEAD, today=TODAY)
    assert again.fact_conflicts == result.fact_conflicts


def test_a_year_somebody_typed_still_warns():
    pages = PagesRead()
    pages.add(f"{SITE}/about", "Harbour Gifts, Lekki, Lagos. We started off at our store in 2018.")
    result = review(
        "- Year founded: lead input `2015` vs research `2018`",
        notes="Trading since 2015",
        pages=pages,
        founded=f"- **Year founded:** 2018 [source: {SITE}/about]",
    )
    assert "lead input `2015` vs research `2018`" in result.fact_conflicts
    assert f"{SITE}/about" in result.fact_conflicts


def test_about_a_year_allows_one_either_side():
    assert not review("- Year founded: lead input `2015` vs research `2015 or 2016`", notes="Trading since about 2015").conflicts


@pytest.mark.parametrize("label", ["Lead vs research", "Location", "Geography"])
def test_cities_they_deliver_to_arent_another_address(label):
    assert not review(f"- {label}: lead input `Lekki, Lagos` vs research `Lagos, Abuja, Port Harcourt`").conflicts


def test_another_address_still_warns():
    [found] = review("- Location: lead input `Lekki Phase 1, Lagos, Nigeria` vs research `Accra, Ghana`").conflicts
    assert (found.field, found.lead_value) == ("location", LEAD["location"])


# ── Job dates ────────────────────────────────────────────────────────


def jobs(*opened, results=()):
    pages = PagesRead()
    pages.add(SITE, "Harbour Gifts, Lekki, Lagos")
    for args in opened:
        pages.add(*args[:2], **args[2])
    pages.add_results({"organic": [dict(zip(("link", "title", "date"), row, strict=True)) for row in results]})
    return pages


@pytest.mark.parametrize(
    "pages",
    [
        # Nobody could open the page, so only the search engine gives a day.
        jobs(results=[(GLASS, "Harbour Gifts hiring Site Supervisor in Lekki", "Dec 4, 2026")]),
        # This kind of site changes the date when a job is renewed.
        jobs((GLASS, "Harbour Gifts Site Supervisor Lekki", {"posted": date(2026, 12, 4)})),
    ],
)
def test_a_day_nobody_can_be_sure_of_becomes_a_month(pages):
    signal = f"- Harbour Gifts is hiring a Site Supervisor, posted on 2026-12-04 [date: 2026-12-04] [source: {GLASS}]"
    kept = review(signal=signal, pages=pages).recent_signals
    assert "2026-12-04" not in kept and "[recent: dated 2026-12-01 to 2026-12-31" in kept


def test_a_day_the_adverts_own_page_gives_stays():
    pages = jobs((JOB, "Harbour Gifts, Lekki", {"posted": date(2026, 11, 10)}))
    signal = f"- Harbour Gifts is hiring an officer [date: 2026-11-10] [source: {JOB}]"
    assert "[recent: dated 2026-11-10 to 2026-11-10" in review(signal=signal, pages=pages).recent_signals


def test_two_months_ago_is_used_as_a_rough_date():
    # The real advert said "2 months ago", and the agents wrote 15 August.
    text = "Administrative Support Officer - Harbour Gifts (Lagos)\nLagos, Nigeria 2 months ago Full time\nExplore more jobs\nDriver 3 days ago"
    about = rough_month(text, date(2026, 12, 27))
    assert about == date(2026, 10, 1)
    pages = jobs((JOB, text, {"about": about}))
    for written in ("[date: 2026-08-15]", "[undated: not confirmed recent]"):
        kept = review(signal=f"- Harbour Gifts is hiring an Administrative Support Officer {written} [source: {JOB}]", pages=pages).recent_signals
        assert "[recent: dated 2026-10-01 to 2026-10-31" in kept and "2026-08" not in kept
        assert kept.count("Administrative") == 1
    assert "2026-10" in review(pages=pages).recent_signals  # Also when the agents miss it.


def test_a_list_of_jobs_has_no_age_of_its_own():
    assert rough_month("Driver 2 days ago\nCook 3 weeks ago", date(2026, 12, 27)) is None


# ── Hiring and sources ───────────────────────────────────────────────


def test_an_entry_over_several_lines_is_replaced_whole():
    advert = Advert("Sales Officer (Hybrid)", "Harbour Gifts", JOB, date(2026, 11, 10))
    pages = jobs((JOB, "Harbour Gifts Sales Officer (Hybrid) Lekki", {"posted": advert.posted, "advert": advert}))
    hiring = f"1. **Role:** Cook\n   **Date Posted:** 2026-05-02\n2. **Role:** Sales Officer\n   **Date Posted:** not shown\n   **Link:** {JOB}"
    section = review(hiring=hiring, pages=pages).report.partition("## Hiring")[2].partition("##")[0]
    assert "Sales Officer (Hybrid) (job advert) [date: 2026-11-10]" in section and "not shown" not in section
    assert "Cook" in section and "2026-05-02" in section


def test_a_role_doesnt_run_over_from_the_line_above():
    page = "Harbour Gifts Lekki jobs\nCook at Harbour Gifts\nAdministrative Group\nBusiness Officer at Harbour Gifts"
    section = review(pages=jobs(("https://jobs.example/companies/harbour-gifts", page, {}))).report
    assert "- Business Officer (job advert" in section and "Group\nBusiness" not in section


def test_a_page_of_search_results_isnt_a_source():
    pages = jobs(("https://www.google.com/goto?url=abc", "Harbour Gifts. 11-50 employees", {}))
    line = "- **Company size:** 11-50 employees [source: https://www.google.com/goto?url=abc]"
    assert "11-50 employees [unverified" in review(founded=line, pages=pages).report
