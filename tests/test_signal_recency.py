from datetime import date
from types import SimpleNamespace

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
