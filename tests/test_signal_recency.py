from datetime import date
from types import SimpleNamespace

import pytest

from leads_analyzer.crews.email_validator_crew.email_validator_crew import (
    CriteriaCheck,
    ValidationResult,
)
from leads_analyzer.pipeline_logic import email_passes
from leads_analyzer.research_quality import review_research
from leads_analyzer.signal_recency import (
    annotate_signals,
    apply_email_recency_gate,
    classify_period,
    email_recency_issues,
    format_recency_notes,
    looks_like_event_line,
    parse_as_of_period,
)

TODAY = date(2026, 12, 24)

WAKANOW_STALE_SIGNALS = """
- Wakanow received a $40M investment from Carlyle [date: 2018-12] [source: https://example.com/carlyle-2018]
- Wakanow planned expansion into the UK, Senegal, and Cote d'Ivoire [as-of: early 2023] [source: https://example.com/expansion-2023]
"""

WAKANOW_EMAIL = (
    "Wakanow's $40M investment from Carlyle is a strong signal, and as you "
    "expand into the UK, Senegal, and Cote d'Ivoire the commercial motion "
    "gets harder to see clearly."
)


def _check(verdict: str, score: int = 8) -> CriteriaCheck:
    return CriteriaCheck(verdict=verdict, score=score, evidence="line", feedback="")


def _passing_validation() -> ValidationResult:
    return ValidationResult(
        iteration=3,
        verdict="passed",
        grounded=_check("pass"),
        warm=_check("pass"),
        genuinely_human=_check("pass"),
        kind=_check("pass"),
        brief=_check("pass"),
        on_business=_check("pass"),
        specific=_check("pass"),
        urgent=_check("pass"),
        style=_check("pass"),
        positive_notes=["specific hook"],
        blocking_issues=[],
        rewrite_direction="",
        residual_issues=[],
    )


def test_parse_month_year_quarter_and_early_period():
    assert parse_as_of_period("December 2018") == (date(2018, 12, 1), date(2018, 12, 31))
    assert parse_as_of_period("[date: 2018-12]") == (date(2018, 12, 1), date(2018, 12, 31))
    assert parse_as_of_period("early 2023") == (date(2023, 1, 1), date(2023, 4, 30))
    assert parse_as_of_period("Q1 2025") == (date(2025, 1, 1), date(2025, 3, 31))


def test_bare_year_and_expansion_stem_are_parsed_as_dates():
    expansion = "planned expansion into the UK, Senegal and Côte d'Ivoire in 2023."
    assert parse_as_of_period(expansion) == (date(2023, 1, 1), date(2023, 12, 31))
    assert parse_as_of_period("in 2023") == (date(2023, 1, 1), date(2023, 12, 31))
    assert parse_as_of_period(
        "Wakanow planned expansion into the UK, Senegal, and Cote d'Ivoire in 2023."
    ) == (date(2023, 1, 1), date(2023, 12, 31))
    assert parse_as_of_period("₦53.54bn") is None
    assert parse_as_of_period("about 51-200 employees") is None


def test_stale_and_undated_signals_are_not_confirmed_recent():
    stale = parse_as_of_period("December 2018")
    recent = parse_as_of_period("October 2026")
    straddling = parse_as_of_period("[date: 2025]")
    assert classify_period(stale, TODAY) == "stale"
    assert classify_period(recent, TODAY) == "recent"
    assert classify_period(straddling, TODAY) == "unconfirmed"
    assert classify_period(None, TODAY) == "undated"


def test_annotate_signals_requires_date_and_source_link():
    annotated = annotate_signals(
        "Wakanow received a $40M investment from Carlyle in December 2018 "
        "[source: https://example.com/carlyle-2018]",
        TODAY,
    )
    assert "[date: 2018-12-01 to 2018-12-31]" in annotated or "[as-of:" in annotated
    assert "[stale:" in annotated
    undated = annotate_signals("Wakanow is expanding into new markets.", TODAY)
    assert "[undated: not confirmed recent]" in undated
    assert "[unverified]" in undated


def test_review_research_marks_wakanow_old_news_stale():
    reviewed = review_research(
        "## Company Overview\nWakanow is based in Lagos [source: https://www.wakanow.com].\n"
        "## Service-Relevant Signals\n- Expanding into several countries\n",
        recent_signals=WAKANOW_STALE_SIGNALS,
        today=TODAY,
    )
    assert reviewed.today == "2026-12-24"
    assert "[stale:" in reviewed.recent_signals
    assert "2018-12-01" in reviewed.recent_signals
    assert "not confirmed recent" in reviewed.report
    assert "Today is 2026-12-24" in reviewed.recency_notes
    assert "stale=" in reviewed.recency_notes


def test_wakanow_email_presenting_old_news_as_current_is_rejected():
    issues = email_recency_issues(
        WAKANOW_EMAIL,
        recent_signals=WAKANOW_STALE_SIGNALS,
        today=TODAY,
    )
    assert issues
    assert any("Carlyle" in issue or "2018" in issue for issue in issues)
    assert any("2023" in issue or "expansion" in issue.lower() or "UK" in issue for issue in issues)

    validation = apply_email_recency_gate(_passing_validation(), issues)
    assert validation.grounded.verdict == "fail"
    assert validation.urgent.verdict == "fail"
    assert email_passes(validation) is False
    assert validation.blocking_issues


def test_historically_dated_stale_mention_is_not_treated_as_current():
    email = (
        "In December 2018 Carlyle invested $40M in Wakanow. That is background, "
        "not the reason for writing today."
    )
    issues = email_recency_issues(
        email,
        recent_signals=(
            "- Wakanow received a $40M investment from Carlyle [date: 2018-12] "
            "[source: https://example.com/carlyle-2018]"
        ),
        today=TODAY,
    )
    assert issues == []


def test_recent_dated_signal_can_be_used_as_a_current_hook():
    signals = (
        "- Paystack launched business accounts [date: 2026-10] "
        "[source: https://paystack.com/blog]"
    )
    email = "Since the October 2026 launch of business accounts, settlement work has spread across more teams."
    assert email_recency_issues(email, recent_signals=signals, today=TODAY) == []


def test_undated_signal_cannot_support_a_current_hook():
    issues = email_recency_issues(
        "As you expand into Ghana, partner coverage is getting harder to see.",
        recent_signals="- Expanding into Ghana [source: https://example.com/ghana]",
        today=TODAY,
    )
    assert issues
    assert any("not confirmed recent" in issue for issue in issues)


WAKANOW_REPORT_WITH_STALE_FACTS_ELSEWHERE = """# Company intelligence report

## Company Overview
Wakanow.com Limited, founded in 2008, based in Lagos. Online travel company.
Wakanow received a $40M investment from Carlyle in December 2018 [source: https://example.com/carlyle-2018]

## Geographic Presence
Nigeria, plus Ghana, Sierra Leone, Liberia, Gambia, Côte d'Ivoire, Benin, Cameroon, Senegal, UAE, UK, US and Saudi Arabia.
Planned expansion into the UK, Senegal and Côte d'Ivoire in 2023.

## Industries Served
Online travel.

## Revenue Range
- Low: ~$35M (FY2024, ₦53.54bn)
- Mid: ~$43M (FY2025, ₦65.21bn)
- High: ~$55M (projected FY2026)

## Service-Relevant Signals
- Hiring for fintech partnerships [date: 2026-10] [source: https://example.com/hiring]
- Launched a new booking flow [date: 2026-09] [source: https://example.com/launch]
"""

WAKANOW_RECENT_SERVICE_SIGNALS = """
- Hiring for fintech partnerships [date: 2026-10] [source: https://example.com/hiring]
- Launched a new booking flow [date: 2026-09] [source: https://example.com/launch]
"""


def test_wakanow_email_fails_when_stale_facts_sit_outside_service_relevant_signals():
    issues = email_recency_issues(
        WAKANOW_EMAIL,
        recent_signals=WAKANOW_RECENT_SERVICE_SIGNALS,
        report=WAKANOW_REPORT_WITH_STALE_FACTS_ELSEWHERE,
        today=TODAY,
        company_name="Wakanow",
    )
    assert issues
    assert any("Carlyle" in issue or "2018" in issue for issue in issues)
    assert any("2023" in issue or "expansion" in issue.lower() or "UK" in issue for issue in issues)


def test_generic_email_is_not_rejected_for_unrelated_undated_signals():
    undated = """
- Wakanow received a $40M investment from Carlyle
- Wakanow planned expansion into the UK, Senegal, and Cote d'Ivoire
- Expanding into several countries
- Hiring for fintech partnerships
"""
    generic = (
        "As you expand into new markets, the commercial motion gets harder to "
        "see clearly across countries."
    )
    branded_generic = (
        "Wakanow's expansion into new markets is a strong signal, and as you "
        "launch products the commercial motion gets harder to see clearly."
    )
    report = """## Company Overview
Wakanow.com Limited, founded in 2008, based in Lagos.
## Geographic Presence
Nigeria, plus Ghana, Senegal, UK
## Service-Relevant Signals
- Expanding into several countries
- Hiring for fintech partnerships
"""
    assert email_recency_issues(
        generic,
        recent_signals=undated,
        report=report,
        today=TODAY,
        company_name="Wakanow",
    ) == []
    assert email_recency_issues(
        branded_generic,
        recent_signals=undated,
        report=report,
        today=TODAY,
        company_name="Wakanow",
    ) == []

    specific = email_recency_issues(
        WAKANOW_EMAIL,
        recent_signals=undated,
        report=report,
        today=TODAY,
        company_name="Wakanow",
    )
    assert specific
    assert any("Carlyle" in issue or "not confirmed recent" in issue for issue in specific)


WAKANOW_FINTECH_UNDATED_SIGNAL = (
    "Growth in fintech services, with active recruitment for partnerships, "
    "pointing toward a focus on merchant acquisition."
)


def test_ordinary_word_overlap_does_not_match_an_undated_signal():
    email = (
        WAKANOW_EMAIL
        + " I wanted to focus on how that shows up in the pipeline."
    )
    issues = email_recency_issues(
        email,
        recent_signals=f"- {WAKANOW_FINTECH_UNDATED_SIGNAL}",
        today=TODAY,
        company_name="Wakanow",
    )
    assert issues == []
    assert all("merchant acquisition" not in issue.lower() for issue in issues)
    assert all("focus" not in issue.lower() for issue in issues)


def test_wakanow_stale_email_is_not_flagged_against_unrelated_fintech_signal():
    issues = email_recency_issues(
        WAKANOW_EMAIL,
        recent_signals=(
            WAKANOW_STALE_SIGNALS
            + f"- {WAKANOW_FINTECH_UNDATED_SIGNAL}\n"
        ),
        today=TODAY,
        company_name="Wakanow",
    )
    assert issues
    assert any("Carlyle" in issue or "2018" in issue for issue in issues)
    assert any("2023" in issue or "expansion" in issue.lower() or "UK" in issue for issue in issues)
    assert all("merchant acquisition" not in issue.lower() for issue in issues)
    assert all("fintech services" not in issue.lower() for issue in issues)


def test_passing_validation_stays_passed_when_recency_gate_finds_nothing():
    validation = apply_email_recency_gate(_passing_validation(), [])
    assert email_passes(validation) is True
    assert validation.verdict == "passed"


def test_apply_recency_gate_works_on_simple_namespace():
    validation = SimpleNamespace(
        grounded=SimpleNamespace(verdict="pass", score=8, evidence="ok", feedback=""),
        urgent=SimpleNamespace(verdict="pass", score=8, evidence="ok", feedback=""),
        blocking_issues=[],
        rewrite_direction="",
        verdict="passed",
    )
    gated = apply_email_recency_gate(validation, ["old news"])
    assert gated.grounded.verdict == "fail"
    assert gated.urgent.verdict == "fail"
    assert gated.verdict == "failed"


COMPANY = "Wakanow"
CONTACT = "Adebayo Adedeji"
SENDER_NAME = "Segun Adewale"
SENDER_COMPANY = "3GS Network"
HEADLINE_SERVICE = "Revenue operations review"


def _gate(email: str, **kwargs):
    return email_recency_issues(
        email,
        today=TODAY,
        company_name=COMPANY,
        contact_name=CONTACT,
        sender_name=SENDER_NAME,
        sender_company=SENDER_COMPANY,
        headline_service=HEADLINE_SERVICE,
        **kwargs,
    )


def test_contact_greeting_does_not_match_stale_appointment():
    email = (
        "Adebayo,\n\n"
        "I work with commercial teams on coverage gaps. "
        "Would you be open to a 20-minute call?"
    )
    report = (
        "Adebayo Adedeji was appointed Group CEO in January 2023 "
        "[source: https://a.com/n]"
    )
    assert _gate(email, report=report) == []


def test_recent_ghana_launch_does_not_flag_stale_ghana_office():
    email = (
        "Adebayo,\n\n"
        "The Ghana launch in October looks like a useful hook for partner coverage. "
        "Would you be open to a 20-minute call?"
    )
    signals = """
- Wakanow launched flights in Ghana [date: 2026-10-01] [source: https://a.com/x]
- Wakanow opened a Ghana office in 2023 [source: https://a.com/y]
"""
    assert _gate(email, recent_signals=signals) == []


def test_open_to_a_call_does_not_match_undated_open_roles():
    email = "Would you be open to a 20-minute call?"
    signals = "- Wakanow has open finance roles [source: https://a.com/jobs]"
    assert _gate(email, recent_signals=signals) == []


def test_sentence_start_once_does_not_match_undated_signal():
    email = (
        "Once we have a clearer picture of the booking flow, I can share a short plan. "
        "Would you be open to a 20-minute call?"
    )
    signals = "- Once the new desk is staffed, coverage should improve [source: https://a.com/z]"
    assert _gate(email, recent_signals=signals) == []


def test_partnership_word_does_not_match_undated_hiring_line():
    email = (
        "A partnership on settlement coverage could help the commercial team. "
        "Would you be open to a 20-minute call?"
    )
    signals = "- Seeking a partnership manager [source: https://a.com/j]"
    assert _gate(email, recent_signals=signals) == []


def test_stale_carlyle_investment_still_flags_current_hook():
    email = "Your recent $40M investment from Carlyle is a strong signal."
    signals = "- Raised $40M from Carlyle in December 2018 [source: https://a.com/c]"
    issues = _gate(email, recent_signals=signals)
    assert issues
    assert any("Carlyle" in issue or "2018" in issue for issue in issues)


def test_stale_expansion_places_still_flag_current_hook():
    email = (
        "As you expand into the UK, Senegal, and Côte d'Ivoire, "
        "partner coverage gets harder to see."
    )
    signals = (
        "- Planned expansion into the UK, Senegal, and Côte d'Ivoire "
        "[as-of: early 2023] [source: https://a.com/e]"
    )
    issues = _gate(email, recent_signals=signals)
    assert issues
    assert any(
        "2023" in issue or "expansion" in issue.lower() or "UK" in issue
        for issue in issues
    )


def test_unrelated_recent_signal_does_not_hide_stale_carlyle_hook():
    email = "Your recent $40M investment from Carlyle is a strong signal."
    signals = """
- Raised $40M from Carlyle in December 2018 [source: https://a.com/c]
- Launched a new booking flow [date: 2026-09] [source: https://example.com/launch]
"""
    issues = _gate(email, recent_signals=signals)
    assert issues
    assert any("Carlyle" in issue or "2018" in issue for issue in issues)


def test_carlyle_at_start_of_stale_signal_still_matches():
    email = "Your recent $40M investment from Carlyle is a strong signal."
    signals = "- Carlyle invested $40M in December 2018 [source: https://a.com/c]"
    issues = _gate(email, recent_signals=signals)
    assert issues
    assert any("Carlyle" in issue or "2018" in issue for issue in issues)


def test_event_stems_match_at_the_start_of_a_word():
    assert looks_like_event_line("The company raised a funding round")
    assert looks_like_event_line("They are hiring analysts")
    assert not looks_like_event_line("Customer refund requests rose")
    assert not looks_like_event_line("Reviews on third-party sites")


def test_recency_notes_do_not_repeat_the_same_stale_signal():
    email = "Your recent $40M investment from Carlyle is a strong signal."
    signals = "- Raised $40M from Carlyle in December 2018 [source: https://a.com/c]"
    notes = format_recency_notes(signals, TODAY)
    issues = _gate(email, recent_signals=signals, extra_context=notes)
    assert len(issues) == 1
    assert any("Carlyle" in issue or "2018" in issue for issue in issues)


ZENVORA_COMPANY = "Zenvora Logistics"
ZENVORA_CONTACT = "Folake Adeniran"
ZENVORA_SIGNALS = """
- Zenvora Logistics launched a fulfilment hub in Accra [date: 2026-10-12] [source: https://news.example/zenvora-accra]
- Zenvora Logistics announced a Jumia partnership for last-mile delivery [date: 2026-09-03] [source: https://news.example/zenvora-jumia]
- Zenvora Logistics opened a Lagos sorting centre [date: 2026-08-18] [source: https://news.example/zenvora-lagos]
- Zenvora Logistics raised a Series B in 2021 [source: https://news.example/zenvora-series-b]
- Zenvora Logistics opened a Nairobi hub in 2022 [source: https://news.example/zenvora-nairobi]
- Zenvora Logistics is hiring warehouse supervisors [source: https://jobs.example/zenvora-warehouse]
- Zenvora Logistics offers open API access for merchants [source: https://docs.example/zenvora-api]
"""
ZENVORA_REPORT = """# Company intelligence report

## Company Overview
Zenvora Logistics is a West African fulfilment company based in Lagos.

## Leadership
Folake Adeniran was appointed Chief Operating Officer in May 2023 [source: https://news.example/zenvora-coo]

## Service-Relevant Signals
- Zenvora Logistics launched a fulfilment hub in Accra [date: 2026-10-12] [source: https://news.example/zenvora-accra]
- Zenvora Logistics announced a Jumia partnership for last-mile delivery [date: 2026-09-03] [source: https://news.example/zenvora-jumia]
- Zenvora Logistics opened a Lagos sorting centre [date: 2026-08-18] [source: https://news.example/zenvora-lagos]
"""
ZENVORA_B3 = (
    "Hi Folake,\n\n"
    "I noticed Zenvora is currently hiring warehouse supervisors, which suggests "
    "fulfilment volumes are rising.\n\n"
    "Would you be open to a 20-minute call?"
)


def _zenvora_gate(email: str, **kwargs):
    payload = {
        "recent_signals": ZENVORA_SIGNALS,
        "report": ZENVORA_REPORT,
        "today": TODAY,
        "company_name": ZENVORA_COMPANY,
        "contact_name": ZENVORA_CONTACT,
        "sender_name": SENDER_NAME,
        "sender_company": SENDER_COMPANY,
    }
    payload.update(kwargs)
    return email_recency_issues(email, **payload)


def test_undated_hiring_hook_with_role_terms_is_rejected():
    issues = _zenvora_gate(ZENVORA_B3)
    assert issues
    assert any("warehouse supervisors" in issue.lower() or "hiring" in issue.lower() for issue in issues)


ZENVORA_GOOD_WAREHOUSE_PROBE = (
    "Hi Folake,\n\n"
    "Congratulations on the same-day delivery launch in Accra in October. "
    "Warehouse teams often feel that pressure first.\n\n"
    "Would you be open to a 20-minute call?"
)
ZENVORA_GOOD_SUPERVISORS_PROBE = (
    "Hi Folake,\n\n"
    "Since the Jumia partnership went live in August, supervisors may be "
    "juggling more shifts.\n\n"
    "Would you be open to a 20-minute call?"
)


def test_good_warehouse_mention_does_not_match_undated_hiring_signal():
    assert _zenvora_gate(ZENVORA_GOOD_WAREHOUSE_PROBE) == []


def test_good_supervisors_mention_does_not_match_undated_hiring_signal():
    assert _zenvora_gate(ZENVORA_GOOD_SUPERVISORS_PROBE) == []


def test_good_zenvora_emails_using_recent_signals_are_not_rejected():
    goods = [
        (
            "Hi Folake,\n\n"
            "The Accra fulfilment hub launch in October looks like a useful moment "
            "to compare notes on coverage.\n\n"
            "Would you be open to a 20-minute call?"
        ),
        (
            "Hi Folake,\n\n"
            "The Jumia partnership announced in September is a strong operational hook.\n\n"
            "Would you be open to a 20-minute call?"
        ),
        (
            "Hi Folake,\n\n"
            "Since the Lagos sorting centre opened in August, volumes may be spreading "
            "across more sites.\n\n"
            "Would you be open to a 20-minute call?"
        ),
        ZENVORA_GOOD_WAREHOUSE_PROBE,
        ZENVORA_GOOD_SUPERVISORS_PROBE,
        (
            "Hi Folake,\n\n"
            "The October Accra launch and the August Lagos sorting centre both look "
            "like current operating hooks.\n\n"
            "Would you be open to a 20-minute call?"
        ),
    ]
    for email in goods:
        assert _zenvora_gate(email) == []


def test_bad_zenvora_emails_still_return_issues():
    bads = {
        "series": (
            "Hi Folake,\n\n"
            "Your recent Series B gives Zenvora room to invest in coverage tooling.\n\n"
            "Would you be open to a 20-minute call?"
        ),
        "nairobi": (
            "Hi Folake,\n\n"
            "As you expand the Nairobi hub, partner coverage is getting harder to see.\n\n"
            "Would you be open to a 20-minute call?"
        ),
        "api": (
            "Hi Folake,\n\n"
            "I saw Zenvora just launched open API access for merchants.\n\n"
            "Would you be open to a 20-minute call?"
        ),
        "appointment": (
            "Hi Folake,\n\n"
            "Congratulations on your recent appointment as Chief Operating Officer.\n\n"
            "Would you be open to a 20-minute call?"
        ),
        "series_with_recent": (
            "Hi Folake,\n\n"
            "The Accra launch is timely, and your recent Series B should help fund "
            "the next stage.\n\n"
            "Would you be open to a 20-minute call?"
        ),
    }
    for email in bads.values():
        assert _zenvora_gate(email)


KENYA_RECENT_AND_UNDATED_SIGNALS = """
- Launched road freight in Kenya [date: 2026-10-05] [source: https://n.com/ke]
- Launched a customer portal for local delivery teams [source: https://z.com/portal]
"""


def test_kenya_launch_email_does_not_match_undated_customer_portal():
    email = (
        "Your Kenya launch in October puts pressure on customer promises "
        "when a delivery date slips."
    )
    assert email_recency_issues(
        email,
        recent_signals=KENYA_RECENT_AND_UNDATED_SIGNALS,
        today=TODAY,
    ) == []


def test_kenya_launch_followup_does_not_match_undated_customer_portal():
    email = (
        "After your Kenya launch in October, local teams may be waiting on "
        "Lagos for approvals"
    )
    assert email_recency_issues(
        email,
        recent_signals=KENYA_RECENT_AND_UNDATED_SIGNALS,
        today=TODAY,
    ) == []


def test_undated_customer_portal_launch_is_still_rejected():
    email = "You just launched a customer portal for local delivery teams"
    issues = email_recency_issues(
        email,
        recent_signals=KENYA_RECENT_AND_UNDATED_SIGNALS,
        today=TODAY,
    )
    assert issues
    assert any(
        "customer portal" in issue.lower() or "not confirmed recent" in issue
        for issue in issues
    )


def test_undated_customer_support_hiring_is_still_rejected():
    email = "You are currently hiring customer support managers"
    issues = email_recency_issues(
        email,
        recent_signals="- Hiring customer support managers [source: https://z.com/jobs]",
        today=TODAY,
    )
    assert issues
    assert any(
        "customer support" in issue.lower() or "not confirmed recent" in issue
        for issue in issues
    )


# ── Names on their own site aren't news ──────────────────────────────

SHOP_EMAIL = (
    "Hi Foluke,\n\nOn your Corporate Gift Shop page, a buyer can add Everyday Executive straight to their basket. "
    "If most quotes come in around Christmas, a buyer who passes on one can drop out of view.\n\n"
    "Would you be open to a 20-minute call?\n\nBest,\nTobi"
)
SHOP_REPORT = (
    "## Company\n- The Corporate Gift Shop sells the Everyday Executive box [source: https://lekkigift.example/corporate]\n"
    "## Signals\n- The company opened its Corporate Gift Shop with the Everyday Executive box [source: https://blog.example/a]\n"
)


def _shop(email=SHOP_EMAIL, report=SHOP_REPORT, website="https://www.lekkigift.example/", **more):
    return email_recency_issues(
        email, report=report, today=TODAY, company_name="The Lekki Gift Company",
        contact_name="Foluke Ajayi", sender_name="Tobi Ade", company_website=website, **more,
    )  # fmt: skip


def test_naming_a_shop_on_their_site_isnt_using_old_news_about_it():
    """Every draft of a real email failed this way, though the last one mentioned no news."""
    assert _shop() == []
    # Without their site there's nothing to say the name is a standing one.
    assert "not confirmed recent" in _shop(website="")[0]
    # A page that was read counts too, even when the report doesn't quote it.
    signals_only = "## Signals\n" + SHOP_REPORT.split("## Signals\n")[1]
    assert _shop(report=signals_only)
    assert _shop(report=signals_only, own_pages="Corporate Gift Shop / Everyday Executive / ₦25,000") == []


@pytest.mark.parametrize(
    "opening",
    ["Congrats on the Corporate Gift Shop.", "You opened the Corporate Gift Shop online.", "Your new Corporate Gift Shop stood out."],
)
def test_presenting_a_shop_on_their_site_as_news_still_fails(opening):
    assert "not confirmed recent" in _shop(f"Hi Foluke,\n\n{opening}\n\nWould you be open to a call?")[0]


def test_old_news_on_their_own_site_doesnt_become_a_standing_name():
    old = "In 2018 Carlyle invested in the company [source: https://lekkigift.example/news]"
    [issue] = _shop("Hi,\n\nCarlyle has backed you.", report=f"## Company\n- {old}\n", own_pages=old)
    assert "Carlyle" in issue


def test_one_shared_holiday_isnt_old_news():
    report = "## Signals\n- A Christmas hamper guide listed the company in 2024 [source: https://blog.example/b]\n"
    assert _shop(report=report) == []


def test_a_title_case_banner_is_not_a_list_of_names():
    """The real line that rejected four drafts. All they shared with it was "Corporate" and "Christmas"."""
    banner = "## Signals\n- **Corporate Christmas Orders Now Open** circular noted [source: https://lekkigift.example/]\n"
    email = SHOP_EMAIL + "\n\nWe'd turn past corporate quotes into a list."
    assert _shop(email, report=banner) == []
    assert "Now Open" in _shop("Hi,\n\nYou opened corporate orders for the Corporate season.", report=banner)[0]


def test_a_name_never_written_in_lower_case_is_still_a_name():
    report = "## Signals\n- Carlyle Group Invested In Corporate Gifting [source: https://news.example/carlyle-group]\n"
    assert "Carlyle" in _shop("Hi,\n\nCarlyle stands behind your corporate gifting.", report=report)[0]
