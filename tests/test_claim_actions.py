"""Claim support finds the action by position, so irregular verbs and plural objects still count."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from leads_analyzer.own_reading import page_supports_claim

SRC = Path(__file__).resolve().parents[1] / "src" / "leads_analyzer"
TARKA_PAGE = (
    "Tarka Clinics wins national award. 4 November 2026. "
    "Tarka Clinics has won the National Dental Award in Kano. "
    "It also built a new laboratory, sold its Jos branch and hired 12 nurses."
)
TARKA = "Tarka Clinics"


@pytest.mark.parametrize(
    "claim",
    [
        "Tarka Clinics won the National Dental Award",
        "Tarka Clinics hired 12 nurses",
        "Tarka Clinics built a new laboratory in Kano",
        "Tarka Clinics sold its Jos branch",
        "Tarka Clinics is hiring nurses",
    ],
)
def test_tarka_page_supports_true_award_hiring_building_and_sale_claims(claim):
    assert page_supports_claim(claim, TARKA_PAGE, company_name=TARKA)


@pytest.mark.parametrize(
    "claim",
    [
        "Tarka Clinics hired 40 nurses",
        "Tarka Clinics opened a laboratory in Kano",
        "Tarka Clinics closed its Jos branch",
        "Tarka Clinics bought a laboratory in Enugu",
    ],
)
def test_tarka_page_rejects_a_wrong_figure_action_or_place(claim):
    assert not page_supports_claim(claim, TARKA_PAGE, company_name=TARKA)


def test_claim_action_matches_page_across_wins_won_and_hiring_hired():
    wins_page = "Tarka Clinics wins the National Dental Award in Kano."
    hired_page = "Tarka Clinics hired nurses for the new laboratory in Kano."
    assert page_supports_claim("Tarka Clinics won the National Dental Award", wins_page, company_name=TARKA)
    assert page_supports_claim("Tarka Clinics is hiring nurses", hired_page, company_name=TARKA)
    assert not page_supports_claim("Tarka Clinics opened a laboratory in Kano", hired_page, company_name=TARKA)


def test_src_does_not_hardcode_tarka_example_names_or_verb_lists():
    example_names = ("tarka", "kano", "enugu", "jos branch", "national dental")
    forbidden_lists = ("IRREGULAR_VERBS", "KNOWN_VERBS", "ACTION_VERBS", "EXAMPLE_VERBS")
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        for name in example_names:
            assert not re.search(rf"\b{re.escape(name)}\b", lowered), f"{path.name} still has {name}"
        for label in forbidden_lists:
            assert label not in text, f"{path.name} still has {label}"
