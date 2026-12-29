"""Who a page names and what job it gives them, in any trade and country."""

import time

import pytest

from leads_analyzer.evidence import sender_matches_company_person
from leads_analyzer.research_quality import (
    collapse_leadership_duplicates,
    contact_title_check_notes,
    detect_contact_role_conflicts,
    extract_person_title_pairs,
    names_match,
    titles_confusable,
    titles_equivalent,
)

NAMES = [
    "Sarah O'Brien",
    "Sarah O’Brien",
    "Tom McAllister",
    "Chloé Dubois",
    "José García",
    "Ọlá Adébáyò",
    "Tọ́pẹ́ Adéwálé",
    "Pieter van der Berg",
    "Zoë D'Angelo",
    "Łukasz Żółkiewski",
    "Åsa Öberg-Lindström",
    "Omar al-Rashid",
    "Nguyễn Văn An",
    "Élodie de la Fontaine",
    "DeShawn N'Dour",
    "Дарья Петрова",
    "Kola Adeleke",
]


def people(text, company="Northwind"):
    return {person: title for person, title, _line in extract_person_title_pairs(text, company)}


def warnings(name, title, text, company="Northwind"):
    lead = {"company_name": company, "contact_name": name, "contact_title": title}
    return [found.research_value for found in detect_contact_role_conflicts(lead, text)]


# ── Names ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize(
    "line",
    [
        "{}, Head of Sales",
        "- **{}** — Head of Sales [source: https://northwind.example/team]",
        "**{}**Head of Sales",
        "{} is the Head of Sales of Northwind.",
        "Head of Sales {} opened the new clinic",
    ],
)
def test_a_wrong_title_is_noticed_whatever_the_name(name, line):
    text = line.format(name)
    assert people(text) == {name: "Head of Sales"}
    assert warnings(name, "CEO", text) == [f"{name}, Head of Sales"]
    assert warnings(name, "Head of Sales", text) == []


@pytest.mark.parametrize(
    ("given", "found"),
    [
        ("Tope Adewale", "Tọ́pẹ́ Adéwálé"),
        ("Chloe Dubois", "Chloé Dubois"),
        ("Chloe Dubois", "Chloe\u0301 Dubois"),
        ("Sarah OBrien", "Sarah O’Brien"),
        ("Lukasz Zolkiewski", "Łukasz Żółkiewski"),
        ("Juergen Mueller", "Jürgen Müller"),
        ("Jurgen Muller", "Jürgen Müller"),
        ("Layla El Sayed", "Layla El-Sayed"),
        ("Kola Adeleke", "Dr Kola Adeleke"),
        ("Дарья Петрова", "Дарья Петрова"),
    ],
)
def test_one_person_spelled_two_ways(given, found):
    assert names_match(given, found) and names_match(found, given)


@pytest.mark.parametrize(
    ("given", "found"),
    [("Ann Lee", "Joann Leeson"), ("Chloé Dubois", "Chloé Dupont"), ("Sarah O'Brien", "Sarah Bryan"), ("", "Tom Reed")],
)
def test_two_people_stay_two(given, found):
    assert not names_match(given, found)


def test_the_contact_is_found_where_the_line_hides_their_name():
    # In capitals, sharing the company's name, and beside the place they work in.
    assert warnings("Sarah O'Brien", "CEO", "SARAH O’BRIEN, Head of Sales") == ["SARAH O’BRIEN, Head of Sales"]
    assert warnings("Sarah O'Brien", "CEO", "Sarah O'Brien, Head of Sales", "O'Brien Interiors")
    assert warnings("Chloe Dubois", "CEO", "Chloé Dubois, Head of Sales, is based in Lyon.")
    assert not warnings("Sarah Reed", "CEO", "Sarah Reed Interiors, General Manager Tom McAllister", "Sarah Reed Interiors")


def test_a_possessive_isnt_part_of_the_name():
    assert people("Chloé Dubois's deputy, and Sarah O'Brien’s boss, CEO Tom McAllister") == {"Tom McAllister": "CEO"}


@pytest.mark.parametrize(
    "line",
    [
        "Country Manager, São Paulo",
        "Country Manager, Rio de Janeiro",
        "General Manager, Côte d'Ivoire",
        "General Manager, New York",
        "Sales Director, East Midlands",
        "Director, Business Development",
        "LinkedIn Learning, Director",
        "He was CEO of Société Générale until May",
        "General Manager, Universidad de Lima",
        "Our partner Harbour Homes supplied the doors",
        "Geographic presence: São Tomé and Médina Kébir, Country Manager wanted",
        "Now hiring: Creative Director, Marketing Manager and Sales Executive",
    ],
)
def test_places_companies_and_adverts_arent_people(line):
    assert people(line) == {}


def test_one_leadership_line_for_a_name_with_and_without_accents():
    report = "## Leadership\n- Chloe Dubois, Owner\n- Chloé Dubois, Owner & Head Chef\n- Sarah O'Brien, Owner\n"
    kept = collapse_leadership_duplicates(report)
    assert kept.count("Dubois") == 1 and "Sarah O'Brien, Owner" in kept


def test_the_sender_is_recognised_without_accents():
    assert sender_matches_company_person("Chloe Dubois", "Chloé Dubois joined in May") == "Chloé Dubois"
    assert not sender_matches_company_person("Ann Lee", "Joann Leeson joined in May")


# ── Titles that mean the same ────────────────────────────────────────


@pytest.mark.parametrize(
    ("given", "found"),
    [
        ("CTO", "Chief Technology Officer"),
        ("CTO", "Chief Technical Officer"),
        ("COO", "Chief Operating Officer"),
        ("CFO", "Chief Financial Officer"),
        ("CMO", "Chief Marketing Officer"),
        ("CMO", "Chief Medical Officer"),
        ("CMO", "Chief Sales & Marketing Officer"),
        ("CHRO", "Chief People Officer"),
        ("MD", "Managing Director"),
        ("Group MD", "Group Managing Director"),
        ("MD/CEO", "Managing Director & Chief Executive Officer"),
        ("CEO", "CEO of Northwind"),
        ("VP Marketing", "Vice President, Marketing"),
        ("VP of Sales", "Vice-President Sales"),
        ("Head of HR", "Head, Human Resources"),
        ("Sales Director", "Director of Sales"),
        ("Sales & Marketing Director", "Director, Marketing and Sales"),
        ("Head of Sales", "Head of Sales & Marketing"),
        ("Head of Marketing", "Head of Marketing, Lagos"),
        ("Head of Marketing", "Head of Marketing at Northwind"),
        ("Head of Marketing", "Group Head of Marketing"),
        ("Head of Radiology", "Head, Radiology"),
        ("Director", "Medical Director"),
        ("Cofounder", "Co-Founder"),
        ("Chairman", "Chairperson of the Board"),
        ("Curator of Paintings", "Curator"),
    ],
)
def test_the_same_job_in_other_words(given, found):
    assert titles_equivalent(given, found) and titles_equivalent(found, given)


@pytest.mark.parametrize(
    ("given", "found"),
    [
        ("Head of Marketing", "Head of Finance"),
        ("Head of Business Development", "Head of Business Operations"),
        ("Head of Radiology", "Head of Surgery"),
        ("Head of Retail Sales", "Head of Wholesale Sales"),
        ("CEO", "Deputy CEO"),
        ("CEO", "Group CEO"),
        ("CEO", "Acting Chief Executive"),
        ("CEO", "Former CEO"),
        ("CEO", "Managing Director"),
        ("CEO", "Assistant to the CEO"),
        ("CEO", "CEO's Assistant"),
        ("Managing Director", "Deputy MD"),
        ("Managing Director", "Group Managing Director"),
        ("Managing Director", "Director"),
        ("Head of Marketing", "Adviser to the Head of Marketing"),
        ("CTO", "CFO"),
        ("CTO", "Chief Information Officer"),
        ("CIO", "Chief Information Security Officer"),
        ("Chief Marketing Officer", "Chief Medical Officer"),
        ("Chief", "Chief Financial Officer"),
        ("President", "Vice President"),
        ("Vice President, Sales", "VP Marketing"),
        ("Sales Director", "Creative Director"),
        ("Managing Partner", "Partner"),
        ("Partner", "Partner Manager"),
        ("Principal", "Principal Engineer"),
        ("Founder & CEO", "Founder & CTO"),
    ],
)
def test_different_jobs_stay_different(given, found):
    assert not titles_equivalent(given, found) and not titles_equivalent(found, given)


# ── Titles read from a page ──────────────────────────────────────────


@pytest.mark.parametrize(
    "title",
    [
        "Chief Technology Officer",
        "Chief Operating Officer",
        "Chief Financial Officer",
        "Chief Sustainability Officer",
        "Owner",
        "Co-Owner",
        "Principal",
        "Partner",
        "Managing Partner",
        "Director",
        "Sales Director",
        "Creative Director",
        "Medical Director",
        "Radiography Director",
        "Non-Executive Director",
        "Director of Nursing",
        "Food & Beverage Director",
        "VP Marketing",
        "Senior Vice President, Sales",
        "MD/CEO",
        "CEO/MD",
        "Group MD",
        "Group Managing Director",
        "Founder & CEO",
        "Owner and Head Chef",
        "Head of Nuclear Medicine",
    ],
)
def test_the_title_is_read(title):
    read = "Owner" if title == "Owner and Head Chef" else title
    for line in ("Sarah O'Brien, {}", "- **Sarah O'Brien** ({}) [source: https://northwind.example/team]", "Sarah O'Brien - {}"):
        assert people(line.format(title)) == {"Sarah O'Brien": read}


def test_each_person_keeps_their_own_title():
    line = "Sarah O'Brien, Owner, Chloé Dubois, Medical Director, and CEO Tom McAllister"
    assert people(line) == {"Sarah O'Brien": "Owner", "Chloé Dubois": "Medical Director", "Tom McAllister": "CEO"}
    line = "Head of Marketing Sarah O'Brien, Head of Finance Chloé Dubois"
    assert people(line) == {"Sarah O'Brien": "Head of Marketing", "Chloé Dubois": "Head of Finance"}


@pytest.mark.parametrize(
    "line",
    [
        "Sarah O'Brien helps every business owner",
        "Sarah O'Brien met the principal investor",
        "Sarah O'Brien, principal engineer",
        "Sarah O'Brien works with a delivery partner",
        "Sarah O'Brien spoke to the sales director",
        "Sarah O'Brien, MD",  # As likely a doctor as a managing director.
    ],
)
def test_an_everyday_word_isnt_a_title(line):
    assert people(line) == {}


@pytest.mark.parametrize(
    ("line", "title"),
    [
        ("Sarah O'Brien was appointed Medical Director of the clinic", "Medical Director"),
        ("Sarah O'Brien joined Northwind as Creative Director in 2021", "Creative Director"),
        ("“We’re growing,” said director Sarah O'Brien.", "director"),
        ("Owner Sarah O'Brien opened the bakery in 2011", "Owner"),
        ("Sarah O'Brien is Head of Marketing and has led the team since 2019", "Head of Marketing"),
        ("Sarah O'Brien, President & Owner", "President & Owner"),
        ("Director General Sarah O'Brien", "Director General"),
        ("Our CEO reports to owner Sarah O'Brien", "owner"),
    ],
)
def test_a_title_in_a_sentence(line, title):
    assert people(line) == {"Sarah O'Brien": title}


def test_a_company_someone_joined_doesnt_get_their_title():
    assert "Harbour Homes" not in people("She joined Harbour Homes as CEO")
    assert "Harbour Homes" not in people("Sarah O'Brien, Principal, came from Harbour Homes as Director of Learning")


def test_a_very_long_line_is_read_quickly():
    started = time.perf_counter()
    for words in ("Sales and Marketing and ", "Aa van der de ", "O'Aa-", "Head of Aaa ", "chief a "):
        people(words * 1000)
    assert time.perf_counter() - started < 10


def test_joined_titles_are_read_whole():
    assert warnings("Kola Adeleke", "CEO", "Kola Adeleke, Founder & CEO") == []
    assert warnings("Kola Adeleke", "CEO", "Kola Adeleke, Owner and Chief Executive") == []
    assert warnings("Kola Adeleke", "CFO", "Kola Adeleke, Founder & CEO") == ["Kola Adeleke, Founder & CEO"]


def test_a_register_or_an_old_job_doesnt_replace_the_main_title():
    register = "Sarah O'Brien, Director [source: https://register.example/1]"
    assert warnings("Sarah O'Brien", "CEO", register) == []
    assert warnings("Sarah O'Brien", "Head of Sales", register) == ["Sarah O'Brien, Director"]
    past = "Sarah O'Brien, CEO\nSarah O'Brien, former Sales Director at Harbour Homes"
    assert warnings("Sarah O'Brien", "CEO", past) == []
    # The plain "Director" doesn't confirm a CEO either, so another one is still noticed.
    assert warnings("Sarah O'Brien", "CEO", f"{register}\nTom McAllister, CEO") == ["Tom McAllister, CEO"]


def test_someone_elses_title_warns_only_when_one_person_holds_it():
    assert titles_confusable("CTO", "Chief Technology Officer")
    assert titles_confusable("Head of Sales", "Head, Sales")
    assert not titles_confusable("Head of Marketing", "Head of Finance")
    assert not titles_confusable("Partner", "Partner")
    assert not titles_confusable("Director", "Director")


def test_the_check_the_email_writer_reads():
    lead = {"company_name": "Harbour Homes", "contact_name": "Chloe Dubois", "contact_title": "Owner"}
    team = "## Leadership\n- Chloé Dubois, {} [source: https://harbourhomes.example/team]\n"
    assert "disagrees with the lead input" in contact_title_check_notes(lead, team.format("Head of Finance"))
    assert "was not contradicted" in contact_title_check_notes(lead, team.format("Owner"))
