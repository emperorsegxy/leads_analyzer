"""Checks added after a real lead went out with the wrong person, story and news date."""

import pytest

from leads_analyzer.research_quality import (
    contact_title_check_notes,
    review_research,
    use_source_dates,
)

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
