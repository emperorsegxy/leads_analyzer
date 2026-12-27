"""What the engine reads and checks by itself, so two runs of one company find the same facts. Names are invented."""

import json
from datetime import date
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from requests.exceptions import ConnectionError as Dropped

from leads_analyzer import own_reading, search_tool
from leads_analyzer.crews.email_validator_crew.email_validator_crew import CriteriaCheck, ValidationResult
from leads_analyzer.email_dates import email_date_issues
from leads_analyzer.evidence import report_for_downstream
from leads_analyzer.page_tool import job_advert, outline
from leads_analyzer.pages_read import Advert, Outline, PagesRead, pages
from leads_analyzer.pipeline_logic import fail_grounded
from leads_analyzer.research_quality import review_research
from leads_analyzer.site_facts import HEADING, UNREAD, absence_issues, add_site_section, drop_missing_claims, drop_missing_pains

TODAY = "2026-12-27"
SITE = "https://harbourhomes.example/"
JOBS = "https://jobs.example/ng/jobs"
SALES = f"{JOBS}/sales-lead-conversion-executive-hybrid-harbour-homes-lekki"
OLD = f"{JOBS}/door-installer-at-harbour-homes"
LEAD = {
    "company_name": "Harbour Homes",
    "company_website": SITE,
    "contact_name": "Kola Adeleke",
    "contact_title": "CEO",
    "location": "Lekki Phase 1, Lagos, Nigeria",
}
REPORT = f"""# Harbour Homes
## Company Overview
- Harbour Homes makes furniture. [source: {SITE}]
## Hiring
- none found
## Service-Relevant Signals
- none observed
"""


def advert(link=SALES, role="Sales & Lead Conversion Executive (Hybrid)", company="Harbour Homes", posted=date(2026, 11, 10)):
    return Advert(role, company, link, posted)


def seen(*adverts, results=(), site="Harbour Homes, Lekki Phase 1, Lagos. Kola Adeleke, CEO. " * 5, headings=(), links=()):
    found = PagesRead()
    if site:
        found.add(SITE, site, outline=Outline(tuple(headings), tuple(links)))
    for item in adverts:
        found.add(item.link, f"{item.company} {item.role} Lekki, Lagos", item.posted, item)
    found.add_results({"organic": [dict(zip(("link", "title", "snippet", "date"), row, strict=False)) for row in results]})
    return found


def review(found, report=REPORT, signals=""):
    return review_research(report, lead=LEAD, recent_signals=signals, today=TODAY, pages=found)


# ── Job adverts ──────────────────────────────────────────────────────


def test_an_advert_the_agents_missed_becomes_news_with_its_own_date():
    # The search engine gives the page another date.
    result = review(seen(advert(), results=[(SALES, "Sales & Lead Conversion Executive at Harbour Homes", "", "Dec 4, 2026")]))
    assert "[recent: dated 2026-11-10" in result.recent_signals and SALES in result.recent_signals
    hiring = result.report.partition("## Hiring")[2].partition("##")[0]
    assert hiring.count("[date: 2026-11-10]") == 1 and "none found" not in hiring
    assert "2026-12-04" not in result.report
    assert not result.identity_rejections


def test_the_agents_undated_line_about_it_gets_the_date():
    line = f"- Harbour Homes is hiring a Sales & Lead Conversion Executive [source: {SALES}]"
    result = review(seen(advert()), REPORT.replace("- none found", "- Sales & Lead Conversion Executive, date not shown"), line)
    assert result.recent_signals.count("Conversion Executive") == 1 and "2026-11-10" in result.recent_signals
    assert "date not shown" not in result.report


def test_the_agents_own_dated_line_is_kept():
    line = f"- Harbour Homes wants a Sales & Lead Conversion Executive [date: 2026-11-10] [source: {SALES}]"
    assert "posted a job advert" not in review(seen(advert()), signals=line).recent_signals


def test_old_undated_and_other_companies_adverts_are_not_news():
    others = [
        advert(OLD, "Door Installer", posted=date(2019, 10, 9)),
        advert(f"{JOBS}/architect-harbour-homes", "Architect", posted=None),
        advert(f"{JOBS}/driver-bayview", "Driver", "Bayview Motors"),
    ]
    assert not review(seen(*others)).recent_signals.strip()


def test_an_old_advert_dated_today_gets_its_real_date():
    # A real run dated a 2019 advert the day it was read.
    report = REPORT.replace("- none found", f"- Door Installer [date: {TODAY}] [source: {OLD}]")
    text = review(seen(advert(OLD, "Door Installer", posted=date(2019, 10, 9))), report).report
    assert "[date: 2019-10-09]" in text and f"[date: {TODAY}]" not in text


def test_a_district_without_its_phase_is_the_same_place():
    # The lead says Lekki Phase 1. The advert only says Lekki.
    link = f"{JOBS}/assistant-site-supervisor-harbour-homes"
    found = seen(results=[(link, "Harbour Homes hiring Assistant Site Supervisor Job in Lekki", "A practical supervisor.")])
    claim = f"- Harbour Homes posted a job advert for Assistant Site Supervisor [source: {link}]"
    result = review(found, signals=claim)
    assert not result.doubtful and not result.identity_rejections


def page(*jobs):
    return BeautifulSoup(f'<script type="application/ld+json">{json.dumps(list(jobs))}</script>', "html.parser")


def job(title="Sales Executive(Hybrid)", company="Harbour Homes"):
    return {"@type": "JobPosting", "title": title, "datePosted": "2026-11-10T00:00", "hiringOrganization": {"name": company}}


def test_an_advert_is_read_from_the_pages_data():
    assert job_advert(page({"@graph": [job()]}), SALES) == advert(role="Sales Executive (Hybrid)")
    assert job_advert(page(job(), job()), SALES)  # The same one twice.
    assert job_advert(page(job(), job("Driver")), SALES) is None  # A list of jobs.
    assert job_advert(BeautifulSoup('<script type="application/ld+json">{oops</script>', "html.parser"), SALES) is None


# ── Searches ─────────────────────────────────────────────────────────


@pytest.fixture
def web(monkeypatch):
    """Prepared search results and pages, in place of the real ones."""
    pages.clear()
    monkeypatch.setattr(search_tool, "RETRY_AFTER", 0)
    opened, results, broken = [], {"organic": []}, []

    def search(self, query, kind, kwargs):
        if broken:
            raise broken[0]
        pages.add_results(results)
        return results

    def read(self, website_url):
        opened.append(website_url)
        if website_url == SITE:
            pages.add(SITE, "Harbour Homes, Lekki. " * 20, outline=Outline(("Testimonials",), (("Projects", f"{SITE}projects/"),)))
        elif website_url == SALES:
            pages.add(SALES, "Harbour Homes, Lekki, Lagos", date(2026, 11, 10), advert())
        elif "blocked" in website_url:
            raise Dropped("no")
        return ""

    monkeypatch.setattr(search_tool.GuardedSerperTool, "_search", search)
    monkeypatch.setattr(own_reading.GuardedScrapeTool, "_run", read)
    yield SimpleNamespace(opened=opened, results=results, broken=broken)
    pages.clear()


def test_the_same_searches_and_pages_are_read_every_time(web):
    web.results["organic"] = [
        {"link": f"{JOBS}/list-in-lekki", "title": "90 jobs in Lekki", "snippet": "Harbour Homes. Driver"},
        {"link": SALES, "title": "Sales & Lead Conversion Executive", "snippet": "At Harbour Homes, Lekki"},
        {"link": f"{JOBS}/blocked-harbour-homes", "title": "Harbour Homes hiring", "snippet": ""},
        {"link": "https://boats.example/harbour", "title": "Boats for sale", "snippet": "Harbour views"},
        {"link": "https://social.example/in/someone", "title": "Sales Manager at Harbour Homes jobs", "snippet": ""},
    ]
    assert own_reading.read_by_code(LEAD) == []
    assert [query for query, _ in pages.searches] == [
        "Harbour Homes jobs", "Harbour Homes job Lekki apply", "Harbour Homes hiring sales marketing Lekki",
    ]
    assert set(web.opened) == {SALES, f"{JOBS}/blocked-harbour-homes", f"{JOBS}/list-in-lekki", SITE, f"{SITE}projects/"}
    assert "2026-11-10" in review(pages).recent_signals


def test_a_search_that_didnt_work_is_reported_not_read_as_no_news(web):
    web.broken.append(Dropped("connection reset"))
    assert own_reading.read_by_code(LEAD) == ["The search for job adverts didn’t work, so open roles may be missing."]


def test_some_failed_searches_are_counted(web):
    pages.searches += [("harbour homes news", False), ("harbour homes funding", True)]
    assert own_reading.read_by_code(LEAD) == ["1 of 5 web searches didn’t work, so some news may be missing."]


def test_a_dropped_connection_is_tried_again(web, monkeypatch):
    tries = []

    def search(self, query, kind, kwargs):
        tries.append(query)
        if len(tries) == 1:
            raise Dropped("reset")
        return {"organic": []}

    monkeypatch.setattr(search_tool.GuardedSerperTool, "_search", search)
    search_tool.GuardedSerperTool()._run(search_query="harbour homes")
    assert tries == ["harbour homes"] * 2 and pages.searches == [("harbour homes", True)]


def test_a_site_that_wont_open_is_reported(web):
    lead = {**LEAD, "company_website": "https://blocked.example"}
    assert own_reading.read_by_code(lead) == ["Their website couldn’t be opened, so nobody checked what’s on it."]
    assert UNREAD in add_site_section(REPORT, lead, pages)


def test_a_problem_in_this_reading_doesnt_stop_the_run(web, monkeypatch):
    monkeypatch.setattr(own_reading, "_read_adverts", lambda *_: 1 / 0)
    monkeypatch.setattr(own_reading._read_adverts, "__name__", "adverts", raising=False)
    assert own_reading.read_by_code(LEAD) == []


# ── Stories left out ─────────────────────────────────────────────────


def test_a_left_out_story_doesnt_reach_scoring_from_another_section():
    # A real run left an advert out of the news, then scored it from the Hiring section.
    link = f"{JOBS}/assistant-site-supervisor"
    signal = f"- Harbour Homes is hiring for positions such as Assistant Site Supervisor [date: 2026-12-01] [source: {link}]"
    report = REPORT.replace(
        "- none found",
        f"- Assistant Site Supervisor [date: 2026-12-01] [source: {link}]\n- Driver [source: {JOBS}/driver-lagos-harbour-homes]",
    ) + "- Hiring an Assistant Site Supervisor shows growth\n"
    result = review(seen(results=[(link, "Assistant Site Supervisor", "Harbour Homes")]), report, signal)
    later = report_for_downstream(result.report)
    assert "Supervisor" in result.report and len(result.doubtful) >= 1
    assert "Supervisor" not in later and "Supervisor" not in result.recent_signals
    assert "Driver" in later


# ── Sourced facts ────────────────────────────────────────────────────


def fact(line, *others, **kwargs):
    found = seen(**kwargs)
    for address, text in others:
        found.add_results({"organic": [{"link": address, "title": text}]})
    text = review(found, REPORT.replace(f"- Harbour Homes makes furniture. [source: {SITE}]", line)).report
    return next(item for item in text.splitlines() if item.startswith(line.partition(":")[0]))


def test_a_fact_is_only_sourced_when_the_page_says_it():
    line = f"- **Employee count:** 11-50 employees [source: {SITE}]"
    assert "[unverified" in fact(line) and "[source" not in fact(line)
    assert f"[source: {SITE}]" in fact(line, site="Harbour Homes. A team of 11 to 50 people in Lekki")
    # The same number for something else isn't a staff count.
    assert "[unverified" in fact(line, site="Harbour Homes. Doors 11-50 mm thick")


def test_the_link_moves_to_the_page_that_says_it():
    profile = "https://social.example/company/harbour-homes"
    got = fact(f"- Company size: 11–50 employees [source: {SITE}]", (profile, "Harbour Homes. Furniture. 11-50 employees. Lekki"))
    assert got.endswith(f"[source: {profile}]")
    got = fact(f"- Company size: 11–50 employees [source: {SITE}]", (profile, "Bayview Motors. 11-50 employees"))
    assert "[unverified" in got


def test_place_and_year_are_checked_too():
    assert "[source" in fact(f"- Headquarters: Lekki Phase 1, Lagos [source: {SITE}]")
    assert "[unverified" in fact(f"- Headquarters: Abuja [source: {SITE}]")
    assert "not found" in fact(f"- Employees: not found [source: {SITE}]")


# ── What their website shows ─────────────────────────────────────────

SHOWN = add_site_section(
    REPORT, LEAD, seen(headings=["Testimonials", "Recent Work We Have Done"], links=[("Projects", f"{SITE}projects/")])
)
CLAIM = (
    "Your design page shows a room in 3D. The other half seems less visible on the site: "
    "a finished room beside its render, with a few words from the client."
)


def test_the_report_says_what_the_site_shows():
    section = SHOWN.partition(HEADING)[2]
    assert '- Client testimonials or reviews: on the homepage ("Testimonials")' in section
    assert '- Finished work: on the homepage ("Recent Work We Have Done")' in section
    assert "Prices" not in section and "Never say or hint that something is missing" in section


@pytest.mark.parametrize(
    "words",
    ["Loved by Our Customers", "What people say about us", 'Customer Reviews\nMore\n"\nMy hampers came on time.\n— Ada O.\n"\nLovely'],
)
def test_reviews_are_found_under_other_names(words):
    # A real site called them "Loved by Our Customers", and the email said there weren't any.
    as_heading = add_site_section(REPORT, LEAD, seen(headings=[words]))
    as_text = add_site_section(REPORT, LEAD, seen(site=f"Harbour Homes, Lekki. {'Doors. ' * 40}\n{words}\n"))
    assert "Client testimonials or reviews: on the homepage" in (as_text if "\n" in words else as_heading)


@pytest.mark.parametrize(
    "claim",
    [
        CLAIM,
        "I couldn't find client testimonials on your website.",
        "Buyers can't see finished kitchens or hear from a client on your site.",
        "Reviews are hard to find on the homepage.",
        "From the outside, client voices on your site look thin.",
        "I read 15 pages, and none of them had a review.",
        "A review of 15 pages, including that one, didn’t turn up a client testimonial or example of a completed order.",
        "I couldn't see any prices on your site.",
        "Your website has no case studies.",
        "Your homepage doesn't say who the founder is.",
        "Your homepage has testimonials. They're not shown beside the finished rooms on the projects page online.",
        "Do buyers ask for reviews they can't find on your site?",
    ],
)
def test_an_email_cant_say_something_is_missing(claim):
    assert absence_issues(claim)


@pytest.mark.parametrize(
    "claim",
    [
        "Your homepage has client reviews. We'd turn the corporate one into a short case study you can send with a quote.",
        "If your gifting page doesn't show up on Google, a buyer can ask someone else for a quote.",
        "If nobody owns the next follow-up, a customer can leave with no agreed next step toward a quote.",
        "Your site teams have no spare week in December.",
        "The handoff from quote to dispatch has no visible single owner.",
        "Are your site teams missing handover dates on projects?",
        "Your testimonials are a year or two old.",
    ],
)
def test_an_honest_line_about_their_site_is_fine(claim):
    assert not absence_issues(claim)


def test_a_missing_claim_never_leaves_the_research():
    line = "- Their website has no client testimonials [inference: based on the pages opened]"
    report = f"{REPORT}{line}\n- Hiring page has no dates\n## Research Gaps\n- No reviews were found on their website\n"
    kept = drop_missing_claims(report)
    assert line not in kept and "Hiring page has no dates" in kept and "No reviews were found" in kept
    # The section the engine adds afterwards isn't one of these claims.
    assert drop_missing_claims(SHOWN) == SHOWN


def test_problems_built_on_a_missing_claim_are_dropped():
    def pain(text):
        return SimpleNamespace(description=text)

    missing = pain("The site audit did not see client testimonials on the 15 pages opened, so buyers have little proof.")
    real = pain("Quotes wait because nobody owns the follow-up.")
    profile = SimpleNamespace(
        operational_pain_points=[real], strategic_pain_points=[missing],
        primary_trigger="They sell to companies. Their website has no case studies.", messaging_angle="Proof", buyer_context="",
    )
    drop_missing_pains(profile)
    assert (profile.operational_pain_points, profile.strategic_pain_points) == ([real], [])
    assert profile.primary_trigger == "They sell to companies."
    only = SimpleNamespace(operational_pain_points=[], strategic_pain_points=[missing], primary_trigger="", messaging_angle="", buyer_context="")
    assert len(drop_missing_pains(only).strategic_pain_points) == 1  # Ranking needs one. The email check still stops the claim.


def test_headings_and_links_are_read_from_a_page():
    html = '<h1>Hi</h1><h5> What  clients say </h5><a href="/projects#top">Our <b>work</b></a><a href="tel:1">Call</a>'
    assert outline(BeautifulSoup(html, "html.parser"), SITE) == Outline(("What clients say",), (("Our work", f"{SITE}projects"),))


# ── Dates in the email ───────────────────────────────────────────────

SIGNAL = f"- Harbour Homes posted a job advert for Sales & Lead Conversion Executive [date: 2026-11-10] [source: {SALES}]"


def dates(text, signal=SIGNAL):
    return email_date_issues(text, signal, REPORT + "- Date Compiled: 2026-12-27\n- Opened a showroom [date: 2026-12-04]\n", date(2026, 12, 27), "Harbour Homes")


@pytest.mark.parametrize(
    "text",
    [
        "Your 4 December listing for a Sales & Lead Conversion Executive caught my eye.",  # The showroom's date.
        "I saw the Lead Conversion advert, posted December 4th, 2026.",
        "You advertised for a Sales Executive in October 2026.",
        "I read your site on 27 December 2026.",
    ],
)
def test_a_date_the_research_doesnt_give_is_caught(text):
    assert dates(text)


@pytest.mark.parametrize(
    "text",
    [
        "Your 10 November listing for a Sales & Lead Conversion Executive caught my eye.",
        "You advertised for a Sales Executive in November 2026.",
        "The new showroom opened on 4 December.",
        "Could we talk for 20 minutes on 6 January, or later in January 2027?",
        "More orders tend to come in May.",
        f"The advert is here: {SALES}/2026/12/04",
    ],
)
def test_a_right_date_or_one_still_to_come_is_fine(text):
    assert not dates(text)


def test_a_failed_check_beats_a_high_score():
    good = CriteriaCheck(verdict="pass", score=9, evidence="", feedback="")
    names = [name for name, field in ValidationResult.model_fields.items() if field.annotation is CriteriaCheck]
    passed = ValidationResult.model_construct(**dict.fromkeys(names, good), verdict="passed", blocking_issues=[], rewrite_direction="Shorter.")
    failed = fail_grounded(passed, ["Wrong date."])
    assert (failed.grounded.verdict, failed.grounded.score, failed.verdict) == ("fail", 3, "failed")
    assert failed.rewrite_direction == "Shorter.\nWrong date." and fail_grounded(passed, []) is passed
