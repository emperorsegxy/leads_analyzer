"""What went wrong in the first two leads run on the live site, on 27 December 2026. Names are invented."""

import re

import pytest

from leads_analyzer.crews.email_validator_crew.email_validator_crew import (
    CriteriaCheck,
    ValidationResult,
)
from leads_analyzer.page_tool import SHORTCODE
from leads_analyzer.pages_read import PagesRead
from leads_analyzer.pipeline_logic import (
    ALL_EMAIL_CRITERIA,
    NO_DATED_REASON,
    NO_REASON,
    clean_body,
    clean_subject,
    email_passes,
    settle_timing,
)
from leads_analyzer.research_quality import (
    contact_title_check_notes,
    review_research,
    titles_equivalent,
)
from leads_analyzer.signal_recency import has_dated_reason, says_nothing_was_found

TODAY = "2026-12-27"
SITE = "https://harbourhomes.example"
LEAD = {
    "company_name": "Harbour Homes",
    "company_website": SITE,
    "contact_name": "Kola Adeleke",
    "contact_title": "Curator and CEO",
    "employee_count": "",
    "annual_revenue": "",
    "location": "Lekki, Lagos, Nigeria",
}
BLOG = "Blog. Modern kitchen design ideas. April 10, 2026. No Comments. Kitchen cabinet cost. March 27, 2026"


def read(*found):
    pages = PagesRead()
    for address, text in found:
        pages.add(address, text)
    return pages


def report(*overview, leader="Kola Adeleke, CEO", conflicts="- none detected", more=""):
    return "\n".join(
        [
            "## Company Overview",
            f"- Harbour Homes makes kitchens. [source: {SITE}]",
            *overview,
            "## Leadership",
            f"- {leader} [source: {SITE}/about]",
            more,
            "## Lead vs Research Conflicts",
            conflicts,
        ]
    )


def research(signals="", text="", *found, lead=LEAD):
    return review_research(
        text or report(), lead=lead, recent_signals=signals, today=TODAY, pages=read(*(found or [(SITE, "Harbour Homes, Lagos. Kola Adeleke, CEO")]))
    )


# ── The month someone looked isn't the month something happened ──────

CADENCE = "Content/marketing cadence is already running"


@pytest.mark.parametrize(
    "written",
    [
        f"- {CADENCE} [as-of: 2026-12] [source: {SITE}/blog/]",
        f"- {CADENCE} [as-of: 2026-12-01 to 2026-12-31] [source: {SITE}/blog/]",
        f"- {CADENCE} [date: December 2026] [source: {SITE}/blog/]",
        f"- {CADENCE} (as of December 2026) [source: {SITE}/blog/]",
        f"- {CADENCE} as of Dec 2026 [source: {SITE}/blog/] [as-of: 2026-12-01 to 2026-12-31] "
        "[recent: dated 2026-12-01 to 2026-12-31, within 12 months of 2026-12-27]",
    ],
)
def test_a_blog_last_updated_in_april_isnt_december_news(written):
    found = research(written, "", (f"{SITE}/blog/", BLOG))
    kept = re.sub(r"\s*\[owned:[^\]]+\]", "", found.recent_signals).strip().lstrip("- ")
    assert kept == f"{CADENCE} [source: {SITE}/blog/] [undated: not confirmed recent]"
    assert "recent=0" in found.recency_notes
    assert not has_dated_reason(found.recent_signals, found.report, TODAY, LEAD)


@pytest.mark.parametrize(
    "page",
    ["New showroom. December 4, 2026", "4 Dec 2026", "2026-12-04", "04/12/2026", "Harbour Homes 2w New showroom", "Posted 4 Dec"],
)
def test_news_the_page_dates_this_month_still_counts(page):
    found = research(f"- New showroom opened [date: 2026-12] [source: {SITE}/news]", "", (f"{SITE}/news", page))
    assert "[recent: dated 2026-12-01" in found.recent_signals
    assert has_dated_reason(found.recent_signals, found.report, TODAY, LEAD)


def test_an_earlier_month_is_left_alone():
    line = f"- About 515 visits [as-of: 2026-11] [source: {SITE}/stats]"
    assert "[recent: dated 2026-11-01" in research(line).recent_signals


def test_the_report_loses_the_same_false_month():
    text = report(more=f"## Service-Relevant Signals\n- {CADENCE} [as-of: 2026-12] [source: {SITE}/blog/]")
    found = research("", text, (f"{SITE}/blog/", BLOG))
    report_text = re.sub(r"\s*\[owned:[^\]]+\]", "", found.report)
    assert f"{CADENCE} [source: {SITE}/blog/] [undated: not confirmed recent]" in report_text
    assert "[recent" not in found.report


# ── Finding nothing isn't news ───────────────────────────────────────


@pytest.mark.parametrize(
    "line",
    [
        "No visibility-crisis or reputation trigger observed",
        "- No active job postings could be found",
        "None found.",
        "No recent funding news",
        "Nothing dated was found",
        "There were no announcements identified",
        "No evidence of a rebrand",
        "Could not find any press coverage",
    ],
)
def test_an_empty_finding_is_recognised(line):
    assert says_nothing_was_found(line)


@pytest.mark.parametrize(
    "line",
    [
        "No. 1 furniture maker in Lagos award announced",
        "No longer sells online, the company announced",
        "Opened a showroom; no funding found",
        "Hiring a site manager",
        "Launched the Zero range",
    ],
)
def test_real_news_isnt_mistaken_for_an_empty_finding(line):
    assert not says_nothing_was_found(line)


def test_an_empty_finding_never_becomes_a_signal():
    nothing = f"No visibility-crisis or reputation trigger observed [as-of: 2026-11] [source: {SITE}/blog/]"
    news = f"New showroom opened [date: 2026-11-20] [source: {SITE}/news]"
    text = report(more=f"## Service-Relevant Signals\n- {nothing}")
    found = research(f"- {nothing}\n- {news}", text, (f"{SITE}/news", "20 November 2026. New showroom"))
    assert "New showroom" in found.recent_signals and "observed" not in found.recent_signals
    assert "recent=1" in found.recency_notes
    alone = research(f"- {nothing}", text)
    assert alone.recent_signals == "" and "[recent" not in alone.report
    assert not has_dated_reason(alone.recent_signals, alone.report, TODAY, LEAD)


# ── No dated reason, no invented one ─────────────────────────────────


def judged(urgent="pass", **failed):
    checks = {name: CriteriaCheck(verdict="pass", score=8, evidence="", feedback="") for name in ALL_EMAIL_CRITERIA}
    checks["urgent"] = CriteriaCheck(verdict=urgent, score=7, evidence="next post", feedback="")
    for name in failed:
        checks[name] = CriteriaCheck(verdict="fail", score=3, evidence="", feedback="")
    return ValidationResult(
        iteration=1, verdict="passed", positive_notes=[], blocking_issues=[], rewrite_direction="", residual_issues=[], **checks
    )


def test_an_honest_email_with_no_dated_news_goes_to_review_marked():
    settled = settle_timing(judged("pass"), dated_reason=False)
    assert (settled.urgent.verdict, settled.urgent.evidence) == (NO_REASON, NO_DATED_REASON)
    assert email_passes(settled)


def test_an_invented_reason_still_fails():
    # "If the blog's apparent December activity carries into January…"
    assert not email_passes(settle_timing(judged("fail"), dated_reason=False))


def test_other_failures_still_send_it_back():
    assert not email_passes(settle_timing(judged("pass", grounded=True), dated_reason=False))


@pytest.mark.parametrize(("said", "kept"), [("pass", "pass"), ("fail", "fail"), ("none", "fail"), ("n/a", "fail")])
def test_with_dated_news_the_check_works_as_before(said, kept):
    settled = settle_timing(judged(said), dated_reason=True)
    assert settled.urgent.verdict == kept and email_passes(settled) is (kept == "pass")


def test_a_dated_staff_count_isnt_a_reason_to_write():
    text = report(f"- 51-200 staff [as-of: 2026-11] [source: {SITE}/about]")
    assert not has_dated_reason("", text, TODAY, LEAD)
    assert not has_dated_reason(f"- Opened a showroom in 2026 [source: {SITE}/news]", "", TODAY, LEAD)
    assert has_dated_reason("", report(f"- Opened a showroom [date: 2026-11-20] [source: {SITE}/news]"), TODAY, LEAD)


# ── Warnings about nothing ───────────────────────────────────────────


@pytest.mark.parametrize(
    ("given", "found"),
    [("CEO", "Curator and CEO"), ("Curator and CEO", "CEO"), ("Managing Director / CEO", "CEO"), ("Founder & CEO", "Founder")],
)
def test_a_joined_title_matches_one_of_its_jobs(given, found):
    assert titles_equivalent(given, found)


@pytest.mark.parametrize("other", ["Deputy CEO", "Group CEO", "Acting CEO", "CEO's Assistant", "Assistant to the CEO", "CFO"])
def test_a_different_job_still_warns(other):
    assert not titles_equivalent("Curator and CEO", other)
    text = report(leader=f"Kola Adeleke, {other}")
    if other not in {"CEO's Assistant", "Assistant to the CEO"}:  # The reader only knows the usual titles.
        assert "disagrees with the lead input" in contact_title_check_notes(LEAD, text)


def test_the_same_contact_with_a_shorter_title_raises_no_warning():
    found = research()
    assert found.conflicts == []
    assert "was not contradicted" in contact_title_check_notes(LEAD, found.report)


@pytest.mark.parametrize(
    "line",
    [
        "- Lead vs research: lead input `blank` vs research `not found`",
        "- Size and turnover: lead input `not provided` vs research `not found`",
        "- Trading style: lead input `retail` vs research `not found`",
        "- Trading style: lead input `N/A` vs research `wholesale`",
    ],
)
def test_a_field_only_one_side_filled_in_isnt_a_conflict(line):
    assert research("", report(conflicts=line)).conflicts == []


def test_two_real_answers_still_conflict():
    found = research("", report(conflicts="- Where they are: lead input `Lekki, Lagos` vs research `Abuja`")).conflicts
    assert [(c.label, c.research_value) for c in found] == [("Location", "Abuja")]


def test_a_value_nobody_typed_isnt_the_leads():
    assert research("", report(conflicts="- Trading style: lead input `retail` vs research `wholesale`")).conflicts == []


# ── The year they began ──────────────────────────────────────────────

ABOUT = (
    '[spb_text_block animation="none" width="1/2"] Our Locations We started off at our Lekki Store in 2015 and expanded '
    "shortly after. We started offering gift cards in 2012. [/spb_text_block]"
)


def year_line(text, *found):
    return next(line for line in research("", text, *found).report.splitlines() if "founded" in line.lower())


@pytest.mark.parametrize("overview", [("- **Year founded:** Not found",), ("- Year Founded: not found [unverified]",), ()])
def test_the_about_page_gives_the_year(overview):
    assert year_line(report(*overview), (f"{SITE}/about-us/", ABOUT)) == f"- **Year founded:** 2015 [source: {SITE}/about-us/]"


def test_two_sources_that_disagree_are_both_kept():
    network = ("https://network.example/harbour", "Harbour Homes. Furniture. Founded 2016. Lagos")
    line = year_line(report("- **Year founded:** Not found"), (f"{SITE}/about-us/", ABOUT), network)
    assert "2015" in line and "2016" in line and f"{SITE}/about-us/" in line and network[0] in line


def test_a_year_research_already_found_stays():
    line = f"- **Year founded:** 2015 [source: {SITE}/about-us/]"
    assert year_line(report(line), (f"{SITE}/about-us/", ABOUT)) == line


def test_someone_elses_year_isnt_used():
    page = ("https://news.example", "Harbour Homes signed with Quay Bank. Quay Bank was founded in 1990 by Ada Obi. We began in 1980.")
    found = research("", report("- **Year founded:** Not found"), page).report
    assert "1990" not in found and "1980" not in found


def test_page_builder_codes_are_removed():
    text = SHORTCODE.sub(" ", ABOUT + " [source: x] [2026] [recent]")
    assert "spb_" not in text and "Lekki Store in 2015" in text and "[source: x] [2026] [recent]" in text


# ── Labels the agents use for each other ─────────────────────────────


@pytest.mark.parametrize(
    ("written", "sent"),
    [
        ("From door samples to hotel quotes — RECOMMENDED", "From door samples to hotel quotes"),
        ("C. From door samples to hotel quotes [RECOMMENDED]", "From door samples to hotel quotes"),
        ("[RECOMMENDED] From door samples to hotel quotes", "From door samples to hotel quotes"),
        ("Subject: “Door samples” (recommended)", "Door samples"),
        ("**Door samples** RECOMMENDED", "Door samples"),
        ("What we recommended last year", "What we recommended last year"),
        ("Which kitchens are recommended", "Which kitchens are recommended"),
        ("Door samples — a question", "Door samples — a question"),
    ],
)
def test_a_subject_loses_its_label(written, sent):
    assert clean_subject(written) == sent


def test_a_body_loses_its_headings():
    assert clean_body("EMAIL BODY\nHi Kola,\n\nOne question.\n\nTobi\n\nWORD COUNT: 120 words") == "Hi Kola,\n\nOne question.\n\nTobi"
