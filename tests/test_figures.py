"""Figures in an email are compared with the page, not with a note about it. Names and prices are invented."""

import pytest

from leads_analyzer.figures import count_issues, figure_issues, figures, page_passages, passages_note
from leads_analyzer.pages_read import PagesRead

SITE = "https://harbourhomes.example"
GUIDE = f"{SITE}/kitchen-prices"
LEAD = {"company_name": "Harbour Homes", "company_website": SITE}
PAGE = """How much does a kitchen cost?
In Lagos, kitchens can range from ₦2M to ₦20M+ , depending on size.
Basic Kitchens
₦2M – ₦4M
Good hinges
This is functional, but not luxury.
Mid-Range Kitchens
₦4M – ₦9M
Luxury Kitchens
₦9M – ₦20M+
Every kitchen has a 5-year warranty
Doors start from ₦150,000 each
Delivery takes up to 45 days
"""
# As in the real run: the note keeps the level, and the writer drops it.
REPORT = f"""## Pricing
- Top-tier pricing at ₦9M–₦20M+ for kitchens [source: {GUIDE}]
- Mid-range kitchens at ₦4M–₦9M, and basic ones at ₦2M–₦4M [source: {GUIDE}]
- Doors from ₦150,000, with a 5-year warranty [source: {GUIDE}]
- About 23.9K Instagram followers [source: https://social.example/harbourhomes]
"""


@pytest.fixture(scope="module")
def passages():
    seen = PagesRead()
    seen.add(GUIDE, PAGE)
    seen.add_results({"organic": [{"link": "https://social.example/harbourhomes", "title": "Harbour Homes", "snippet": "23.9K Followers"}]})
    seen.add("https://other.example/prices", "Kitchens ₦9M – ₦20M+ for everyone")
    return page_passages(REPORT, "", LEAD, seen)


def test_the_pages_own_words_are_kept_with_their_heading(passages):
    texts = [item["text"] for item in passages]
    assert any(text.endswith("Luxury Kitchens / ₦9M – ₦20M+") for text in texts)
    assert any("from ₦2M to ₦20M+" in text for text in texts)  # The whole range comes too.
    assert {item["source"] for item in passages} == {GUIDE, "https://social.example/harbourhomes"}
    assert "Luxury Kitchens" in passages_note(passages) and passages_note([]) == ""


@pytest.mark.parametrize(
    ("claim", "why"),
    [
        ("Your pricing guide puts projects at ₦9M–₦20M+.", "only the top level"),
        ("Your kitchens cost ₦4–9 million.", "only the middle level"),
        ("Kitchens on your site are ₦2M – ₦4M.", "only the entry level"),
        ("Your doors cost ₦150,000.", "only a starting figure"),
        ("Your guide puts luxury kitchens at ₦9M–₦25M.", "No page that was read gives"),
        ("Your 31K followers see new kitchens first.", "No page that was read gives"),
        ("Orders grew 40% last year.", "No page that was read gives"),
        ("Every kitchen has a 10-year warranty.", "No page that was read gives"),
    ],
)
def test_a_wrong_or_shortened_figure_is_caught(passages, claim, why):
    [issue] = figure_issues(claim, passages, REPORT)
    assert why in issue


@pytest.mark.parametrize(
    "claim",
    [
        "Your guide puts luxury kitchens at ₦9M–₦20M+.",
        "Your guide runs from ₦2M to ₦20M+.",
        "Mid-range kitchens are ₦4M to ₦9M on your guide.",
        "Doors start at ₦150,000, with a 5-year warranty.",
        "Almost 24,000 people follow you on Instagram.",
        "Your 10 November 2026 advert caught my eye. Could we talk for 20 minutes in January?",
        "We'd have two ideas ready in 14 days.",
        "Growth Partner starts at £500 a month.",
    ],
)
def test_a_right_figure_is_fine(passages, claim):
    assert figure_issues(claim, passages, REPORT, known="Growth Partner: from £500 a month") == []


def test_the_level_can_come_from_the_note_when_the_page_doesnt_say(passages):
    bare = [{"source": GUIDE, "text": "₦9M – ₦20M+"}]
    assert "only the top level" in figure_issues("Your kitchens are ₦9M–₦20M+.", bare, REPORT)[0]


def test_research_from_before_the_words_were_kept_is_left_alone():
    assert figure_issues("Your guide puts projects at ₦9M–₦20M+.", None, REPORT) == []


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("₦7–15M", [(7e6, 15e6)]),
        ("NGN 7,000,000 and 40%", [(7e6,), (40,)]),
        ("23.9k followers", [(23900,)]),
        ("open 24/7 since 2015, on 4 December 2026", []),
        ("https://x.example/2026/500", []),
    ],
)
def test_figures_are_read_from_text(text, values):
    assert [item.values for item in figures(text)] == values


# ── How many things their shop lists ─────────────────────────────────

SHOP_PAGE = "Corporate Gift Shop\nShowing 24 of 40 results\nThe Executive Box\n₦55,000\n"


@pytest.fixture(scope="module")
def shop():
    seen = PagesRead()
    seen.add(f"{SITE}/shop", SHOP_PAGE)
    seen.add("https://other.example/shop", "Showing 9 of 90 results")
    # Kept though the research never mentions the total, and only from their own site.
    kept = page_passages("## Shop\n- Sells gift boxes\n", "", LEAD, seen)
    assert [item["source"] for item in kept] == [f"{SITE}/shop"]
    return kept


@pytest.mark.parametrize(
    "claim",
    [
        "Your Corporate Gift Shop lists seven selections.",
        "Your shop has seven named gift boxes, each with a price.",
        "The shop page shows 24 products.",
    ],
)
def test_a_count_that_isnt_the_shops_own_total_is_caught(shop, claim):
    [issue] = count_issues(claim, shop)
    assert "Showing 24 of 40 results" in issue


@pytest.mark.parametrize(
    "claim",
    [
        "Your Corporate Gift Shop lists 40 selections.",
        "On your shop page, buyers ordering 10+ gifts can request a quote.",
        "Your shop takes quotes from anyone who orders 20 boxes.",
        "Your page asks buyers for 10 or more gifts.",
        "From your shop, we'd start with three boxes.",
        "Your blog published two posts in May.",
        "Your shop lets a buyer pick two boxes and compare them.",
        "Your site makes it easy to add three hampers to one basket.",
        "One of your corporate gift boxes would do.",
    ],
)
def test_other_counts_are_left_alone(shop, claim):
    assert count_issues(claim, shop) == []


def test_a_count_is_left_alone_when_no_page_gives_a_total():
    assert count_issues("Your shop lists seven selections.", [{"source": SITE, "text": "Gift boxes"}]) == []
    assert count_issues("Your shop lists seven selections.", None) == []


@pytest.mark.parametrize(
    ("line", "total"),
    [("Showing 1–12 of 1,240 results", 1240), ("Showing all 12 results", 12), ("Showing 24 of 40 products", 40)],
)
def test_shops_give_their_total_in_different_ways(line, total):
    assert count_issues(f"Your shop lists {total:,} products.", [{"source": SITE, "text": line}]) == []
    assert count_issues("Your shop lists seven products.", [{"source": SITE, "text": line}])
