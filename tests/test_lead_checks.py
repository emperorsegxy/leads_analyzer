"""Checks added after a real lead went out with the wrong person, story and news date."""

from datetime import date
from types import SimpleNamespace

import pytest
from crewai_tools import SerperDevTool

from leads_analyzer import page_tool
from leads_analyzer.crews.qualification_crew.qualification_crew import CriterionScore, LeadScore
from leads_analyzer.crews.email_validator_crew.email_validator_crew import ValidationResult
from leads_analyzer.evidence import report_for_downstream
from leads_analyzer.pages_read import PagesRead, pages
from leads_analyzer.pipeline_logic import (
    checkers_verdicts,
    email_passes,
    limit_disputed_contact,
    qualification_total,
    settle_verdict,
    use_checkers_verdicts,
)
from leads_analyzer.research_quality import (
    ARTICLE_DATE,
    LEAD_ONLY_CONTACT,
    UNCONFIRMED_COMPANY,
    contact_title_check_notes,
    drop_viewing_dates,
    research_report_citation_guardrail,
    review_research,
    use_source_dates,
)
from leads_analyzer.signal_recency import email_recency_issues, parse_as_of_period
from leads_analyzer.search_tool import GuardedSerperTool

LEAD = {
    "company_name": "Harbour Homes",
    "company_website": "https://harbourhomes.example",
    "contact_name": "Kola Adeleke",
    "contact_title": "CEO",
    "employee_count": "",
}
OTHER = "- **Kola Bamidele-Cole**, Managing Director/CEO [source: https://news.example/interview]"


def report(*leadership, conflicts="- none detected"):
    return "\n".join(
        [
            "## Company Overview",
            "- Harbour Homes builds estates. [source: https://harbourhomes.example/about]",
            "## Leadership",
            *leadership,
            "## Lead vs Research Conflicts",
            conflicts,
        ]
    )


def flagged(text, **lead):
    reviewed = review_research(text, lead={**LEAD, **lead}, today="2026-12-25")
    return [(c.field, c.lead_value, c.research_value) for c in reviewed.conflicts]


# ── The contact ──────────────────────────────────────────────────────


def test_repeating_the_leads_own_contact_isnt_proof_of_it():
    text = report("- **Kola Adeleke**, CEO [unverified]", OTHER)
    assert flagged(text) == [
        ("contact_role", "Kola Adeleke, CEO", "Kola Bamidele-Cole, Managing Director/CEO")
    ]
    # The report now holds that conflict, which repeats the lead's contact again.
    checked = review_research(text, lead=LEAD, today="2026-12-25").report
    assert "disagrees with the lead input" in contact_title_check_notes(LEAD, checked)


def test_a_sourced_contact_is_confirmed():
    text = report("- **Kola Adeleke**, CEO [source: https://harbourhomes.example/team]", OTHER)
    assert flagged(text) == []


def test_a_separate_managing_director_and_ceo_is_normal():
    text = report("- **Ama Mensah**, Chief Executive Officer [source: https://news.example/ama]")
    assert flagged(text, contact_title="Managing Director") == []
    assert flagged(text, contact_title="CEO") != []


# ── Conflicts the compiler writes ────────────────────────────────────


def test_a_conflict_written_on_two_lines_keeps_both_sides():
    conflicts = (
        "- **Headquarters:**\n  - Lead: Lagos, Nigeria\n  - Research: Accra, Ghana (per the registry)"
    )
    [conflict] = flagged(report(conflicts=conflicts), location="Lagos, Nigeria")
    assert conflict == ("location", "Lagos, Nigeria", "Accra, Ghana (per the registry)")


@pytest.mark.parametrize(
    ("given", "conflicts"),
    [
        ("", "- **Employee Count:** 60 (lead) vs 59 (directory, 2026)"),
        ("2 to 10", "- **Company Size:**\n  - Lead: 2 to 10\n  - Research: 2-10 noted in sources"),
    ],
    ids=["the lead gave no figure", "both sides agree"],
)
def test_what_isnt_a_conflict_is_left_out(given, conflicts):
    assert flagged(report(conflicts=conflicts), employee_count=given) == []


# ── News dates ───────────────────────────────────────────────────────

PROFILE = "https://tv.example/people/kola"
RESEARCH = f"High media profile [sources: journal, 19 Nov 2026; {PROFILE}, 23 Jul 2024]."


def test_a_signal_uses_the_date_of_the_page_it_links_to():
    signal = f"- Trains artisans, reported on November 19, 2026 [date: 2026-11-19] [source: {PROFILE}]"
    fixed = use_source_dates(signal, RESEARCH)
    assert fixed == f"- Trains artisans [date: 2024-07-23] [source: {PROFILE}]"
    reviewed = review_research(
        report(), lead=LEAD, recent_signals=f"- Harbour Homes {signal[2:]}", today="2026-12-25",
        research_corpus=RESEARCH,
    )  # fmt: skip
    assert "[stale" in reviewed.recent_signals


@pytest.mark.parametrize(
    "signal",
    [
        f"- Right date [date: 2024-07-23] [source: {PROFILE}]",
        f"- Right month [date: 2024-07] [source: {PROFILE}/]",
        "- Another page [date: 2026-11-19] [source: https://news.example/a]",
        f"- Two links [date: 2026-11-19] [source: {PROFILE}] [source: https://news.example/a]",
        "- No date [source: https://news.example/a] [undated: not confirmed recent]",
    ],
)
def test_other_signals_are_left_alone(signal):
    assert use_source_dates(signal, RESEARCH) == signal


def test_the_day_a_page_was_read_isnt_its_date():
    signal = f"- News [date: 2026-11-19] [source: {PROFILE}]"
    assert use_source_dates(signal, f"[source: {PROFILE}, read 2026-12-25]") == signal


# ── What the researchers really read ─────────────────────────────────

SITE = "https://harbourhomes.example"
CLAIMED = f"- **Kola Adeleke** - CEO [source: {SITE}]"
DATED_SOURCE = (
    "- **Kola Bamidele-Cole** - Managing Director/CEO according to press sources "
    "[source: The Daily, 28 Jul 2023; confirmed by other press]"
)


def read(*found):
    record = PagesRead()
    for address, text in found:
        record.add(address, text)
    return record


def test_a_comma_inside_a_source_doesnt_delete_the_person():
    kept = review_research(report(CLAIMED, DATED_SOURCE), lead=LEAD, today="2026-12-25").report
    assert "Kola Bamidele-Cole" in kept.split("## Lead vs")[0]


def test_a_contact_no_page_names_isnt_confirmed_by_the_companys_homepage():
    seen = read(
        (SITE, "Homes in three cities."),
        (f"{SITE}/news/handover", "Our Managing Director, Mr Kola Bamidele-Cole, gave out keys."),
        ("https://other.example", "Kola Adeleke is a footballer."),
    )
    found = review_research(report(CLAIMED, DATED_SOURCE), lead=LEAD, today="2026-12-25", pages=seen)
    assert f"- **Kola Adeleke** - CEO {LEAD_ONLY_CONTACT}" in found.report
    assert [(c.lead_value, c.research_value) for c in found.conflicts] == [
        ("Kola Adeleke, CEO", "Kola Bamidele-Cole, Managing Director/CEO")
    ]


def test_a_contact_nobody_disputes_is_still_called_unconfirmed():
    found = review_research(report(CLAIMED), lead=LEAD, today="2026-12-25", pages=read((SITE, "Homes.")))
    assert found.conflicts == []
    assert "no page the researchers read names `Kola Adeleke, CEO`" in contact_title_check_notes(
        LEAD, found.report
    )


@pytest.mark.parametrize(
    "address, text",
    [
        (f"{SITE}/team", "Meet Kola T. Adeleke, who founded the firm."),
        ("https://news.example", "ADELEKE Kola, chief executive of Harbour Homes, said"),
    ],
)
def test_a_contact_a_page_names_stays_as_written(address, text):
    found = review_research(report(CLAIMED), lead=LEAD, today="2026-12-25", pages=read((address, text)))
    assert CLAIMED in found.report


def test_the_first_check_leaves_the_conflicts_the_compiler_wrote():
    written = "- **Field**: Leadership: lead input `Kola Adeleke as CEO` vs research indicating `Kola Bamidele-Cole as CEO`"
    _, checked = research_report_citation_guardrail(report(CLAIMED, conflicts=written))
    assert written in checked
    found = review_research(checked, lead=LEAD, today="2026-12-25")
    assert [(c.lead_value, c.research_value) for c in found.conflicts] == [
        ("Kola Adeleke as CEO", "Kola Bamidele-Cole as CEO")
    ]


def test_blank_lead_fields_never_become_conflicts():
    found = review_research(
        report(CLAIMED, conflicts="- Annual revenue: lead input was blank vs research not found"),
        lead={**LEAD, "annual_revenue": ""},
        today="2026-12-25",
    )
    assert found.conflicts == [] and "see model conflict" not in found.report


def test_the_day_a_page_was_read_isnt_the_day_of_its_news():
    signals = "\n".join(
        [
            f"- Overseas sales page with video tours [date: 2026-12-25] [source: {SITE}/abroad]",
            f"- New estate launched [date: 2026-12-08] [source: {SITE}/news]",
        ]
    )
    text = report(CLAIMED) + f"\n## Recent Signals\n- Overseas sales [dated 25 Dec 2026; source: {SITE}/abroad]\n"
    found = review_research(text, lead=LEAD, recent_signals=signals, today="2026-12-25", pages=read((f"{SITE}/news", "Dec 8, 2026 New estate")))
    abroad, launch = found.recent_signals.splitlines()
    assert "[undated: not confirmed recent]" in abroad and "2026-12-25" not in abroad
    assert "[recent: dated 2026-12-08" in launch
    assert "dated 25 Dec 2026" not in found.report and f"source: {SITE}/abroad" in found.report


def test_news_really_published_today_still_counts():
    signals = f"- Partnership signed [date: 2026-12-25] [source: {SITE}/news/deal]"
    page = read((f"{SITE}/news/deal", "Posted December 25th, 2026. Partnership signed."))
    found = review_research(report(CLAIMED), lead=LEAD, recent_signals=signals, today="2026-12-25", pages=page)
    assert "[recent: dated 2026-12-25" in found.recent_signals


def test_the_tools_keep_what_they_read(monkeypatch):
    class Page:
        status_code = 200
        headers = {"Content-Type": "text/html"}
        encoding = None

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def iter_content(self, _):
            yield b"<p>Kola Adeleke, founder. 8 December 2026</p>"

    monkeypatch.setattr(page_tool, "validate_url", lambda address: address)
    monkeypatch.setattr(page_tool, "requests", SimpleNamespace(get=lambda *_, **__: Page()))
    result = {
        "searchParameters": {"q": "Ama Mensah Harbour Homes"},
        "organic": [{"title": "Harbour Homes", "snippet": "Tunde Bello, CFO", "link": "https://news.example"}],
    }
    monkeypatch.setattr(SerperDevTool, "_run", lambda self, **_: result)
    pages.clear()
    try:
        page_tool.GuardedScrapeTool().run(website_url=f"{SITE}/team")
        GuardedSerperTool().run(search_query="Ama Mensah Harbour Homes")
        assert pages.name_person("Kola Adeleke", LEAD) and pages.name_person("Tunde Bello", LEAD)
        assert not pages.name_person("Ama Mensah", LEAD)  # Only in the question we asked.
        assert pages.show_day(date(2026, 12, 8)) and not pages.show_day(date(2026, 12, 25))
    finally:
        pages.clear()


# ── The score ────────────────────────────────────────────────────────


@pytest.mark.parametrize("check, points", [("disagrees with the lead input", 10), ("not contradicted", 20)])
def test_a_disputed_contact_cant_score_as_the_decision_maker(check, points):
    mark = CriterionScore(score=20, rationale="CEO.")
    names = ("icp_fit", "budget_signal", "timing_signal", "decision_maker_access", "growth_indicators")
    score = LeadScore(**dict.fromkeys(names, mark), total_score=100, threshold=60, qualified=True, reasoning="")
    limited = limit_disputed_contact(score, f"Contact title check: {check}")
    assert (limited.decision_maker_access.score, qualification_total(limited)) == (points, 80 + points)


# ── Dates written as plain text ──────────────────────────────────────

TODAY = date(2026, 12, 26)


@pytest.mark.parametrize(
    "written, left",
    [
        (f"1. **26 Dec 2026:** Launched a site [source: {SITE}]", f"1. Launched a site [source: {SITE}] [undated: not confirmed recent]"),
        (f"- December 26, 2026 — Launched a site [source: {SITE}]", f"- Launched a site [source: {SITE}] [undated: not confirmed recent]"),
        # The month of the post is the date that counts.
        ("- **2026-12-26:** Launched a site [source: LinkedIn post, Nov 2026]", "- Launched a site [source: LinkedIn post, Nov 2026]"),
        ("- No funding found as of 26 Dec 2026 [source: Tracxn]", "- No funding found when checked [source: Tracxn] [undated: not confirmed recent]"),
        (f"- New estate [date: 2026-12-08] [source: {SITE}, 26 Dec 2026]", f"- New estate [date: 2026-12-08] [source: {SITE}, when checked]"),
    ],
)
def test_the_run_day_in_plain_text_isnt_a_date_either(written, left):
    assert drop_viewing_dates(written, TODAY) == left


@pytest.mark.parametrize(
    "line", ["**Date Compiled:** 26 December 2026", "## Signals, 26 December 2026", "- Opened 25 Dec 2026", ""]
)
def test_other_dates_are_left_alone(line):
    assert drop_viewing_dates(line, TODAY) == line


def test_a_plain_date_the_page_shows_is_kept():
    line = f"- 26 Dec 2026: Deal signed [source: {SITE}/deal]"
    assert drop_viewing_dates(line, TODAY, read((f"{SITE}/deal", "26 December 2026. Deal signed."))) == line


# ── Claims that may be about someone else ────────────────────────────

DOUBT = (
    "- **Complaint list circulating:** posts name \"Harbour homes\" among firms with refund problems. "
    "**Attribution is unconfirmed**. I could not verify that a complaint concerns this firm. "
    "[inference: a reputation risk worth monitoring]"
)
CLAIM = "- **Reputation monitoring needed** due to a complaint list circulating online. [inference: based on posts]"


def test_a_doubt_about_which_company_it_is_stays_with_the_claim():
    text = report(CLAIMED, OTHER) + f"\n## Signals\n{CLAIM}\n- Opened a second office [date: 2026-11-02] [source: {SITE}]\n"
    found = review_research(text, lead=LEAD, recent_signals=CLAIM, today="2026-12-26", research_corpus=DOUBT)
    [marked] = [x for x in found.report.split("## Research Quality Checks")[0].splitlines() if UNCONFIRMED_COMPANY in x]
    assert "Reputation monitoring" in marked and "omplaint" not in found.recent_signals
    later = report_for_downstream(found.report)
    assert "omplaint" not in later and "second office" in later


@pytest.mark.parametrize(
    "note",
    [
        "- Complaint list circulating, reputation monitoring worth it [source: https://news.example]",
        "- I could not confirm their revenue. Complaint list circulating, reputation monitoring needed",
        "- I could not confirm the ZoomInfo profile is the same company",
    ],
)
def test_other_doubts_dont_spread(note):
    found = review_research(report(CLAIMED, OTHER) + f"\n## Signals\n{CLAIM}\n", lead=LEAD, today="2026-12-26", research_corpus=note)
    assert UNCONFIRMED_COMPANY not in found.report


# ── Whose verdict counts ─────────────────────────────────────────────

NAMES = ("grounded", "brief", "on_business", "specific", "urgent", "style", "warm", "genuinely_human", "kind")


def judged(**failed):
    checks = {
        n: {"verdict": "fail" if n in failed else "pass", "score": 8, "evidence": "e", "feedback": failed.get(n, "")}
        for n in NAMES
    }
    return ValidationResult(
        iteration=1, verdict="failed" if failed else "passed", **checks, positive_notes=["Clear"],
        blocking_issues=list(failed.values()), rewrite_direction="Again." if failed else "", residual_issues=[],
    )  # fmt: skip


def checked(layout, **failed):
    return "\n\n".join(
        layout.format(name=n.replace("_", " ").upper(), verdict="fail" if n in failed else "pass", score=failed.get(n, 9))
        for n in NAMES
    )


LAYOUTS = [
    "{name}\nVerdict: {verdict}\nScore: {score}/10\nEvidence: \"urgent, kind\"",
    "**{name}** Verdict: **{verdict}** Score: {score}/10\nEvidence: x",
    "**{name} Verdict: {verdict} Score: {score}/10** Evidence: x",
    "3. **{name}** — {verdict} ({score}/10)",
]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_judge_cant_fail_what_the_checker_passed(layout):
    text = checked(layout)
    assert checkers_verdicts(text) == dict.fromkeys(NAMES, ("pass", 9))
    result = use_checkers_verdicts(judged(urgent="Not urgent enough."), text)
    assert email_passes(result) and (result.verdict, result.blocking_issues) == ("passed", [])
    assert (result.urgent.verdict, result.urgent.score, result.urgent.feedback) == ("pass", 9, "")


@pytest.mark.parametrize("layout", LAYOUTS)
def test_the_judge_cant_pass_what_the_checker_failed(layout):
    result = use_checkers_verdicts(judged(), checked(layout, grounded=3))
    assert not email_passes(result) and (result.grounded.verdict, result.grounded.score) == ("fail", 3)


def test_the_judges_result_stands_when_the_checker_cant_be_read():
    result = judged(urgent="Not urgent enough.")
    assert use_checkers_verdicts(result, "All good, nine out of nine.") is result


# ── Dates written month first ────────────────────────────────────────


@pytest.mark.parametrize(
    "written", ["Dec 8, 2026", "**Dec 8, 2026**: Launch", "8 Dec 2026", "December 8th, 2026", "8th December 2026", "Dec. 8 2026"]
)
def test_a_day_reads_the_same_in_either_order(written):
    assert parse_as_of_period(written) == (date(2026, 12, 8), date(2026, 12, 8))


def test_the_first_day_on_the_line_wins_in_either_order():
    assert parse_as_of_period("Jan 3, 2025, then 4 March 2026")[0] == date(2025, 1, 3)
    assert parse_as_of_period("4 March 2026, then Jan 3, 2025")[0] == date(2026, 3, 4)


# ── A company with the same name ─────────────────────────────────────

BUILDER = {**LEAD, "company_website": "https://harbourhomes.com.ng"}
HOME = ("https://harbourhomes.com.ng", "Quay Heights is selling now. Talk to us from Lagos, New York or Dubai. Real Estate.")
ABROAD = "https://citybuilder.example/2026/02/13/harbour-homes-loan"


def signals_kept(line, *seen, lead=BUILDER):
    found = review_research(report(CLAIMED, OTHER), lead=lead, recent_signals=line, today="2026-12-26", pages=read(HOME, *seen))
    set_aside = found.report.split("### May Be Another Company")[1].split("###")[0]
    return found, set_aside


def test_news_about_a_same_named_company_is_set_aside():
    line = f"- **Feb 13, 2026**: Harbour Homes lands $70M loan in New York [source: {ABROAD}]"
    found, set_aside = signals_kept(line, (ABROAD, "Harbour Homes lands $70M loan for a New York tower. Real Estate."))
    assert found.recent_signals == "" and "$70M" in set_aside and UNCONFIRMED_COMPANY in set_aside
    # It stays where a person can read it, and out of everything the later steps are given.
    assert "$70M" not in report_for_downstream(found.report) and "$70M" not in found.recency_notes


def test_the_same_news_written_in_the_report_is_set_aside_once():
    line = f"- **Feb 13, 2026**: Harbour Homes lands $70M loan in New York [source: {ABROAD}]"
    text = report(CLAIMED, OTHER) + f"\n## Service-Relevant Signals\n{line}\n"
    found = review_research(text, lead=BUILDER, recent_signals=line, today="2026-12-26", pages=read(HOME, (ABROAD, "A New York tower.")))
    assert found.report.split("### May Be Another Company")[1].split("###")[0].count("$70M") == 1
    assert "$70M" not in report_for_downstream(found.report)


@pytest.mark.parametrize(
    "address, page, claim, lead",
    [
        # Its country, in the page or in the page's address.
        ("https://news.example/a", "Harbour Homes, a Nigerian developer, wins an award.", "Won an award", {}),
        ("https://news.example.ng/a", "Harbour Homes wins an award.", "Won an award", {}),
        ("https://ng.network.example/a", "Harbour Homes wins an award.", "Won an award", {}),
        # Its contact, or something named on its own site.
        ("https://news.example/a", "Harbour Homes is led by Kola Adeleke.", "Won an award", {}),
        ("https://news.example/a", "Harbour Homes cuts deposits.", "Deposit cut at Quay Heights", {}),
        # The person typed the place in the lead.
        ("https://news.example/a", "Harbour Homes buys in New York.", "Bought a site", {"location": "Lagos and New York"}),
    ],
)
def test_news_with_a_sign_of_the_company_is_kept(address, page, claim, lead):
    line = f"- {claim} [date: 2026-11-02] [source: {address}]"
    found, set_aside = signals_kept(line, (address, page), lead={**BUILDER, **lead})
    assert claim in found.recent_signals and "- none" in set_aside


def test_without_a_place_to_compare_nothing_is_set_aside():
    line = "- Won an award [date: 2026-11-02] [source: https://news.example/a]"
    lead = {**LEAD, "company_website": "https://harbourhomes.example"}
    found, _ = signals_kept(line, ("https://news.example/a", "Harbour Homes wins."), lead=lead)
    assert "Won an award" in found.recent_signals


# ── The day of an article isn't the day of a launch ──────────────────

POST = "https://harbourhomes.com.ng/journal/inside-quay-heights"
LAUNCHED = f"- **Dec 8, 2026**: Launch of Quay Heights, a waterfront estate [source: {POST}]"
EMAIL = "Quay Heights launched 18 days ago, with its own jetty."


def test_a_blog_post_isnt_a_launch():
    found, _ = signals_kept(LAUNCHED, (POST, "Dec 8, 2026 Inside Quay Heights: island living, reimagined. Now selling."))
    assert ARTICLE_DATE in found.recent_signals and "[date: 2026-12-08]" in found.recent_signals
    assert "written about then" in found.recency_notes
    [issue] = email_recency_issues(EMAIL, found.recent_signals, found.report, "2026-12-26", company_name="Harbour Homes")
    assert "launched 18 days ago" in issue


@pytest.mark.parametrize(
    "text",
    ["The first weeks after launch are a good time for Quay Heights.", "Since the Quay Heights launch, enquiries grew.",
     "You just launched Quay Heights.", "Your recent Quay Heights launch caught my eye.", "Quay Heights launched in December."],
)
def test_hints_about_when_it_launched_are_caught_too(text):
    signal = f"{LAUNCHED} [date: 2026-12-08] {ARTICLE_DATE}"
    assert any("launched" in issue for issue in email_recency_issues(text, signal, "", "2026-12-26"))


@pytest.mark.parametrize("text", ["Quay Heights is now selling, with its own jetty.", "Our review launches in January."])
def test_other_wording_is_fine(text):
    signal = f"{LAUNCHED} [date: 2026-12-08] {ARTICLE_DATE}"
    assert email_recency_issues(text, signal, "", "2026-12-26") == []


@pytest.mark.parametrize(
    "address, page",
    [
        ("https://photos.example/p/1", "Exclusive launch of Quay Heights, December 8, 2026"),
        ("https://news.example.ng/2026/12/08/harbour-homes-launches-quay-heights/", "Harbour Homes grows."),
    ],
)
def test_a_launch_date_on_a_page_counts(address, page):
    found, _ = signals_kept(LAUNCHED, (POST, "Dec 8, 2026 Inside Quay Heights."), (address, page))
    assert ARTICLE_DATE not in found.recent_signals
    assert email_recency_issues(EMAIL, found.recent_signals, found.report, "2026-12-26", company_name="Harbour Homes") == []


# ── Leadership is people ─────────────────────────────────────────────


def test_advertised_jobs_dont_become_leaders():
    adverts = (
        "- Named past roles: Sales Associate (x4, 2024), Head of Legal & Corporate Services, Digital Marketing\n"
        "- Also: Video Editor, General Manager Sales & Marketing, Quantity Surveyor"
    )
    text = report("- Kola Adeleke, Managing Director [source: https://harbourhomes.example]", "- Head of Sales")
    found = review_research(text, lead=LEAD, today="2026-12-26", research_corpus=adverts).report
    leaders = found.split("## Leadership")[1].split("##")[0]
    assert "Kola Adeleke" in leaders
    assert not any(job in leaders for job in ("Associate", "Editor", "Head of"))


def test_a_name_that_is_also_a_job_word_stays():
    text = report("- Ada Sales, Managing Director [source: https://harbourhomes.example]")
    assert "Ada Sales" in review_research(text, lead=LEAD, today="2026-12-26").report


def test_an_advert_for_a_general_manager_of_marketing_isnt_market_news():
    advert = "- General Manager Sales and Marketing [date: 2024-05-06] [source: https://jobs.example/harbour-homes]"
    found = review_research(report() + f"\n## Hiring\n{advert}\n", lead=LEAD, today="2026-12-26").report
    assert "General Manager Sales and Marketing" in report_for_downstream(found)


# ── Job adverts the agents read but left out ─────────────────────────

JOBS = "https://jobs.example.ng/harbour-homes"


def hiring(text, *seen, lead=BUILDER):
    found = review_research(text, lead=lead, today="2026-12-26", pages=read(HOME, *seen)).report
    return found.split("Hiring")[1].split("\n## ")[0].split("\n---")[0] if "Hiring" in found else ""


def test_adverts_that_were_read_reach_the_report_with_their_dates():
    listed = hiring(
        report() + "\n## 8. Hiring\n- **None found**\n## 9. Research Gaps\n- Revenue\n",
        (JOBS, "Sales Associate at Harbour Homes Limited - Lagos Posted on Thu 14th Aug, 2025. Apply"),
        (JOBS + "/2", "Junior Facility Manager at Harbour Homes July, 2023 | Jobs"),
        (JOBS + "/3", "Harbour Homes Ltd hiring Project Manager in Lagos. Full-time role."),
    )
    assert "None found" not in listed and "Research Gaps" not in listed
    assert "Sales Associate (job advert) [date: 2025-08-14]" in listed
    assert "Junior Facility Manager (job advert) [date: 2023-07]" in listed
    assert "Project Manager (job advert, date not shown)" in listed


def test_an_advert_already_listed_isnt_repeated():
    listed = hiring(
        report() + f"\n## Hiring\n- Sales Associate [date: 2025-08-14] [source: {JOBS}]\n",
        (JOBS, "Sales Associate at Harbour Homes. Job posted 14 Aug 2025"),
    )
    assert listed.count("Sales Associate") == 1


@pytest.mark.parametrize(
    "address, text",
    [
        # A person's profile, a page about its people, and a page listing jobs without naming one.
        ("https://ng.network.example/in/ada", "Ada Obi. Sales Manager at Harbour Homes. Find jobs"),
        ("https://people.example.ng/harbour", "Ada Obi, General Manager at Harbour Homes. Lagos"),
        (JOBS, "Browse Job Vacancies at Harbour Homes and apply today"),
        # The company of the same name in New York.
        ("https://jobs.example/ny", "Sales Associate at Harbour Homes, Brooklyn. Apply for this job"),
    ],
)
def test_other_mentions_of_a_role_arent_adverts(address, text):
    assert "job advert" not in hiring(report(), (address, text))


def test_a_bare_year_near_an_advert_isnt_its_date():
    listed = hiring(report(), (JOBS, "Hiring: Personal Assistant at Harbour Homes Limited - Salary. Jobs in Lagos 2026"))
    assert "Personal Assistant (job advert, date not shown)" in listed


# ── Problems from the first real runs, kept from coming back ─────────


def test_products_under_a_heading_with_the_word_revenue_are_kept():
    text = report() + (
        "\n### Development Products (Core Revenue Lines)\n"
        "- Quay Heights [source: https://harbourhomes.example/quay]\n"
        "- Palm Court [source: https://harbourhomes.example/palm]\n"
    )
    found = review_research(text, lead=LEAD, today="2026-12-26").report
    assert "Quay Heights" in found and "Palm Court" in found


@pytest.mark.parametrize(
    "line",
    [
        "LinkedIn shows 51-200 staff [as-of: 2026-12-26] [source: https://network.example/harbour]",
        "New website relaunched [date: 2026-12-26]",
        "The story page describes 13 communities [date: 2026-12-26] [source: https://harbourhomes.example/about]",
    ],
)
def test_the_day_of_the_run_doesnt_make_something_recent(line):
    found = review_research(report(CLAIMED), lead=LEAD, recent_signals=f"- {line}", today="2026-12-26")
    assert "not confirmed recent" in found.recent_signals
    assert "recent=0" in found.recency_notes


@pytest.mark.parametrize(
    "title",
    ["General Manager, Sales & Marketing", "General Manager Sales and Marketing", "General Manager – Legal and Corporate Services"],
)
def test_a_general_manager_keeps_the_rest_of_the_title(title):
    said = f"Femi Bello, {title}, opened the event [source: https://harbourhomes.example/journal]"
    found = review_research(report(CLAIMED), lead=LEAD, today="2026-12-26", research_corpus=said).report
    assert f"Femi Bello, {title} [" in found.split("## Leadership")[1].split("##")[0]


def test_a_fuller_general_manager_title_isnt_a_conflict():
    lead = {**LEAD, "contact_name": "Femi Bello", "contact_title": "General Manager"}
    text = report("- Femi Bello, General Manager, Sales & Marketing [source: https://harbourhomes.example/journal]")
    assert review_research(text, lead=lead, today="2026-12-26").conflicts == []


SITE_LIVE = "- New website launched [date: 2026-12-12] [source: https://network.example/harbour]"


@pytest.mark.parametrize(("age", "undated"), [("2w", False), ("2 weeks ago", False), ("5mo", True), ("", True)])
def test_the_companys_own_launch_post_counts(age, undated):
    post = f"Harbour Homes, Nigeria {age} Report this post. Our new website is officially LIVE!"
    found, _ = signals_kept(SITE_LIVE, ("https://network.example/harbour", post))
    assert "New website launched" in found.recent_signals
    # The page doesn't show 12 December, so it can't be the date.
    assert ("[undated: not confirmed recent]" in found.recent_signals) is undated


def test_a_neighbouring_posts_age_isnt_used():
    page = "Harbour Homes 5mo Our new website is officially LIVE! Harbour Homes 2w Happy holidays, Nigeria."
    found, _ = signals_kept(SITE_LIVE, ("https://network.example/harbour", page))
    assert ARTICLE_DATE in found.recent_signals


@pytest.mark.parametrize(("said", "passed", "settled"), [
    ("max_iterations_reached", True, "passed"), ("passed", False, "failed"),
    ("max_iterations_reached", False, "max_iterations_reached"), ("passed", True, "passed"),
])  # fmt: skip
def test_the_verdict_agrees_with_the_rules(said, passed, settled):
    assert settle_verdict(judged().model_copy(update={"verdict": said}), passed).verdict == settled
