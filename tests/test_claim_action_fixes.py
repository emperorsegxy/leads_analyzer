"""Claim actions stay distinct, and a true claim can carry a word before the action. Names are invented."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from leads_analyzer.own_reading import _action_and_object, _company_tokens, _same_action, page_supports_claim

SRC = Path(__file__).resolve().parents[1] / "src" / "leads_analyzer"
PAYSTREAM = "Paystream"
HIRING_PAGE = (
    "Paystream is hiring engineers in Tema. "
    "Paystream hired engineers for the Tema office. "
    "The manager told her the team is ready. "
    "A cat sat by the door."
)
MIRA = "Mira Logistics"
MIRA_PAGE = (
    "Mira Logistics bought 15 vans. 3 December 2026. "
    "Mira Logistics has bought 15 vans for deliveries in Lagos."
)


def test_same_action_does_not_match_unrelated_short_stems():
    assert not _same_action("fired", "for")
    assert not _same_action("hired", "her")
    assert not _same_action("cut", "cat")


def test_same_action_still_matches_win_and_won():
    assert _same_action("win", "won")
    assert _same_action("wins", "won")
    assert _same_action("hiring", "hired")


def test_hiring_page_rejects_a_fired_claim():
    assert page_supports_claim("Paystream is hiring engineers in Tema", HIRING_PAGE, company_name=PAYSTREAM)
    assert not page_supports_claim("Paystream fired engineers in Tema", HIRING_PAGE, company_name=PAYSTREAM)


def test_page_does_not_treat_for_her_or_cat_as_matching_actions():
    # "for", "her" and "cat" appear on the page, but none of them is the action.
    assert not page_supports_claim("Paystream fired engineers in Tema", HIRING_PAGE, company_name=PAYSTREAM)
    assert not page_supports_claim("Paystream cut engineers in Tema", HIRING_PAGE, company_name=PAYSTREAM)
    hired_only = "Paystream hired engineers for the night shift. The manager told her the roster is ready."
    assert page_supports_claim("Paystream hired engineers", hired_only, company_name=PAYSTREAM)
    assert not page_supports_claim("Paystream fired engineers", hired_only, company_name=PAYSTREAM)


@pytest.mark.parametrize(
    "claim",
    [
        "Mira Logistics recently bought vans",
        "Mira Logistics has announced it bought 15 vans",
        "Mira Logistics bought 15 vans",
    ],
)
def test_mira_page_supports_true_claims_with_an_extra_word_before_the_action(claim):
    company = _company_tokens(MIRA, claim)
    parsed = _action_and_object(claim, company)
    assert parsed == ("bought", "vans")
    assert page_supports_claim(claim, MIRA_PAGE, company_name=MIRA)


@pytest.mark.parametrize(
    "claim",
    [
        "Mira Logistics recently sold vans",
        "Mira Logistics has announced it bought 40 vans",
        "Mira Logistics bought 15 vans in Accra",
        "Mira Logistics fired engineers",
    ],
)
def test_mira_page_rejects_a_wrong_action_figure_or_place(claim):
    assert not page_supports_claim(claim, MIRA_PAGE, company_name=MIRA)


def test_src_does_not_hardcode_paystream_or_mira_example_names_or_verb_lists():
    example_names = ("paystream", "mira logistics", "tema office")
    forbidden_lists = ("IRREGULAR_VERBS", "KNOWN_VERBS", "ACTION_VERBS", "EXAMPLE_VERBS")
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        for name in example_names:
            assert not re.search(rf"\b{re.escape(name)}\b", lowered), f"{path.name} still has {name}"
        for label in forbidden_lists:
            assert label not in text, f"{path.name} still has {label}"
