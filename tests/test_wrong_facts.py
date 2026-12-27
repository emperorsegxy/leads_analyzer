"""Wrong facts must not reach qualify, pains, or a passing email. Names are invented."""

from datetime import date
from types import SimpleNamespace

from leads_analyzer.email_dates import ClaimMemory, email_date_issues
from leads_analyzer.event_details import event_detail_issues, strip_event_details
from leads_analyzer.figures import figure_issues
from leads_analyzer.site_facts import absence_issues
from leads_analyzer.evidence import report_for_downstream
from leads_analyzer.pages_read import Outline, PagesRead
from leads_analyzer.pipeline_logic import ALL_EMAIL_CRITERIA, checks_as_judged
from leads_analyzer.research_quality import UNCONFIRMED_COMPANY, review_research
from leads_analyzer.signal_recency import email_recency_issues
from leads_analyzer.source_ownership import OWNED_RE, names_company, posting_account, source_belongs

TODAY = "2026-12-27"
SITE = "https://harbourgifts.example"
OWN_POST = "https://social.example/harbourgifts/p/2"
NAMED_POST = "https://social.example/buyerhamper/p/3"
COMPETITOR_POST = "https://social.example/otherhamper/p/1"
JOB = "https://jobs.example/harbour-gift-sales-officer"
DIRECTORY = "https://directory.example/harbour-gift-company"
OPENING = "https://news.example/harbour-gift-opening"
ABOUT = f"{SITE}/about"
SIMILARWEB = "https://similarweb.example/website/harbourgifts.example"
TRACXN = "https://tracxn.example/harbour-gift-company"

LEAD = {
    "company_name": "Harbour Gift Company",
    "company_website": SITE,
    "contact_name": "Ada Cole",
    "contact_title": "CEO",
    "location": "Harbour",
    "notes": "Instagram @harbourgifts",
}

REPORT = f"""# Harbour Gift Company
## Company Overview
- Harbour Gift Company sells gift boxes. [source: {SITE}]
## Service-Relevant Signals
- none observed
"""


def _pages(*extra, site_links=()):
    seen = PagesRead()
    seen.add(
        SITE,
        "Harbour Gift Company, Harbour. Follow us. Corporate gift boxes. " * 6,
        outline=Outline(("Harbour Gift Company",), tuple(site_links)),
    )
    seen.add(ABOUT, "Harbour Gift Company. Our Westside store opened in 2019. About the company.")
    for address, text in extra:
        seen.add(address, text)
    return seen


def _review(signal, *extra, report=REPORT, lead=LEAD, site_links=()):
    return review_research(
        report if signal in report else report + f"\n## Recent Signals\n{signal}\n",
        lead=lead,
        recent_signals=signal,
        today=TODAY,
        pages=_pages(*extra, site_links=site_links),
    )


def _left_out(found):
    return found.report.split("### May Be Another Company")[1].split("###")[0]


# ── 1A. A source counts only when it belongs to the lead ─────────────


def test_a_competitors_post_in_the_same_area_is_left_out_before_qualify():
    signal = (
        "- Harbour Gift Company held a grand opening in Harbour "
        f"[date: 2026-12-13] [source: {COMPETITOR_POST}]"
    )
    found = _review(
        signal,
        (
            COMPETITOR_POST,
            "@otherhamper 2w Grand opening this weekend in Harbour. Harbour gift hampers now available. "
            "Harbour gift hampers said the stall stays open until Sunday.",
        ),
        site_links=(("Instagram", "https://social.example/harbourgifts"),),
    )
    later = report_for_downstream(found.report)
    assert "grand opening" not in (found.recent_signals or "").lower()
    assert "grand opening" not in later.lower()
    assert "grand opening" not in (found.recency_notes or "").lower()
    assert UNCONFIRMED_COMPANY in _left_out(found)
    assert "otherhamper" in _left_out(found) or COMPETITOR_POST in _left_out(found)


def test_the_leads_own_post_a_named_mention_a_job_advert_and_a_directory_listing_still_count():
    own = f"- Harbour Gift Co posted new corporate gift boxes [date: 2026-12-20] [source: {OWN_POST}]"
    named = f"- A buyer praised Harbour Gift Company hampers [date: 2026-12-18] [source: {NAMED_POST}]"
    job = f"- Harbour Gift Company is hiring a Sales Officer [date: 2026-12-01] [source: {JOB}]"
    listing = f"- Harbour Gift Company is listed with harbourgifts.example [date: 2026-11-04] [source: {DIRECTORY}]"
    similar = f"- Similarweb estimates harbourgifts.example received 515 visits [as-of: 2026-11] [source: {SIMILARWEB}]"
    tracxn = f"- Tracxn lists Harbour Gift Company in Harbour [as-of: 2026-11] [source: {TRACXN}]"
    pages = (
        (OWN_POST, "@harbourgifts 20 December 2026 New corporate gift boxes this week."),
        (NAMED_POST, "@buyerhamper 18 December 2026 Loved the hampers from Harbour Gift Company."),
        (JOB, "Sales Officer at Harbour Gift Company. Apply. Jobs in Harbour. Date posted: 2026-12-01"),
        (DIRECTORY, "Harbour Gift Company. Website harbourgifts.example. Harbour. Listed 4 November 2026."),
        (SIMILARWEB, "harbourgifts.example received 515 visits worldwide in November 2026."),
        (TRACXN, "Harbour Gift Company. Harbour. Profile updated November 2026."),
    )
    links = (("Instagram", "https://social.example/harbourgifts"),)
    for signal in (own, named, job, listing, similar, tracxn):
        found = _review(signal, *pages, site_links=links)
        body = signal.split(" [")[0][2:]
        assert body.split(" posted")[0][:12] in found.recent_signals or body[:20] in found.recent_signals
        assert UNCONFIRMED_COMPANY not in found.recent_signals
        assert OWNED_RE.search(found.recent_signals) or OWNED_RE.search(found.report)
        assert "- none" in _left_out(found) or body[:16] not in _left_out(found)


def test_ordinary_name_variation_counts_and_shared_place_words_do_not():
    variation = f"- Harbour Gift Co opened weekend orders [date: 2026-12-20] [source: {OWN_POST}]"
    found = _review(
        variation,
        (OWN_POST, "@harbourgifts 20 December 2026 Harbour Gift Co opened weekend orders."),
        site_links=(("Instagram", "https://social.example/harbourgifts"),),
    )
    assert "weekend orders" in found.recent_signals

    rival = (
        "- Harbour Gift Baskets held a grand opening in Harbour "
        f"[date: 2026-12-13] [source: {COMPETITOR_POST}]"
    )
    left = _review(
        rival,
        (
            COMPETITOR_POST,
            "@otherhamper Harbour Gift Baskets grand opening in Harbour this weekend. "
            "Harbour Gift Baskets said the doors open on Saturday.",
        ),
    )
    assert "Baskets" not in (left.recent_signals or "")
    assert "Baskets" not in report_for_downstream(left.report)


def test_the_event_date_stays_apart_from_the_post_date():
    post = "https://social.example/harbourgifts/p/8"
    signal = f"- Harbour Gift Company held a grand opening [date: 2026-12-13] [source: {post}]"
    found = _review(
        signal,
        (post, "@harbourgifts Posted 13 December 2026. Throwback: our grand opening was 18 August 2026."),
        site_links=(("Instagram", "https://social.example/harbourgifts"),),
    )
    assert "2026-08-18" in found.recent_signals
    assert "[date: 2026-12-13]" not in found.recent_signals


def test_same_name_in_another_place_is_still_set_aside():
    abroad = "https://citybuilder.example/2026/02/13/harbour-gift-company-loan"
    lead = {**LEAD, "company_website": "https://harbourgifts.com.ng", "location": "Lagos, Nigeria"}
    signal = f"- Harbour Gift Company lands $70M loan in New York [date: 2026-02-13] [source: {abroad}]"
    pages = PagesRead()
    pages.add("https://harbourgifts.com.ng", "Harbour Gift Company, Lagos. Talk to us from Lagos. " * 6)
    pages.add(abroad, "Harbour Gift Company lands $70M loan for a New York tower.")
    found = review_research(REPORT.replace(SITE, "https://harbourgifts.com.ng"), lead=lead, recent_signals=signal, today=TODAY, pages=pages)
    assert "$70M" not in (found.recent_signals or "")
    assert "$70M" in _left_out(found)


# ── 1B. Event details must be in that event's source ─────────────────


def _opening_research():
    report = (
        REPORT
        + f"- About page: our Westside store opened in 2019. [source: {ABOUT}]\n"
        + f"- Harbour Gift Company held a grand opening [date: 2026-08-18] [source: {OPENING}]\n"
    )
    signals = f"- Harbour Gift Company held a grand opening [date: 2026-08-18] [source: {OPENING}]"
    pages = _pages((OPENING, "Harbour Gift Company held a grand opening on 18 August 2026."))
    return report, signals, pages


def test_a_detail_not_in_the_event_source_is_removed_from_pains_and_fails_grounded():
    report, signals, pages = _opening_research()
    pain = SimpleNamespace(
        description="The Westside store held a grand opening on 18 August 2026, so follow-up is stretched.",
        evidence_type="observed",
        source_signal=OPENING,
        urgency="high",
        consequence="Follow-up slips.",
        catalogue_relevance="maps",
    )
    profile = SimpleNamespace(
        operational_pain_points=[pain],
        strategic_pain_points=[],
        primary_trigger="The Westside store grand opening on 18 August 2026.",
        messaging_angle="Opening",
        buyer_context="",
    )
    strip_event_details(profile, report, signals, pages)
    assert "Westside" not in pain.description
    assert "Westside" not in profile.primary_trigger
    assert "grand opening" in pain.description.lower()

    email = "Your Westside store held a grand opening on 18 August 2026, and buyers still wait for a reply."
    issues = event_detail_issues(email, signals, report, pages, date(2026, 12, 27), "Harbour Gift Company")
    assert issues
    assert any("Westside" in issue or "westside" in issue.lower() for issue in issues)


# ── 1C. A rejected claim stays rejected when reworded ────────────────


SHOWROOM_REPORT = (
    "# Harbour Homes\n"
    "- Harbour Homes makes furniture. [source: https://harbourhomes.example]\n"
    "- Opened a showroom [date: 2026-12-04]\n"
)
JOB_SIGNAL = (
    "- Harbour Homes posted a job advert for Sales Executive "
    "[date: 2026-11-10] [source: https://jobs.example/sales]"
)


def test_one_shared_word_does_not_accept_a_wrong_event_date():
    email = "I saw you opened a new branch on 4 December 2026."
    issues = email_date_issues(email, JOB_SIGNAL, SHOWROOM_REPORT, date(2026, 12, 27), "Harbour Homes")
    assert issues
    again = email_date_issues(email, JOB_SIGNAL, SHOWROOM_REPORT, date(2026, 12, 27), "Harbour Homes")
    assert again == issues


def test_a_rejected_claim_stays_blocked_when_reworded():
    memory = ClaimMemory()
    first = "I saw you opened a new branch on 4 December 2026."
    first_issues = memory.check(
        first, JOB_SIGNAL, SHOWROOM_REPORT, date(2026, 12, 27), "Harbour Homes"
    )
    assert first_issues
    later = "Your December branch opening caught my eye this week."
    later_issues = memory.check(
        later, JOB_SIGNAL, SHOWROOM_REPORT, date(2026, 12, 27), "Harbour Homes"
    )
    assert later_issues
    honest = "The new showroom opened on 4 December 2026."
    assert not email_date_issues(honest, JOB_SIGNAL, SHOWROOM_REPORT, date(2026, 12, 27), "Harbour Homes")


def test_all_nine_email_checks_are_unchanged():
    assert ALL_EMAIL_CRITERIA == (
        "grounded", "brief", "on_business", "specific", "urgent", "style",
        "warm", "genuinely_human", "kind",
    )


# ── 1D. Website banners are not dated news ───────────────────────────


def test_a_website_banner_does_not_reject_a_good_email():
    report = f"""# Harbour Gift Company
## Company Overview
- Harbour Gift Company sells gift boxes. [source: {SITE}]
## What Their Website Shows
- Grand opening: corporate gift boxes [source: {SITE}]
- A way to book or ask for a quote: on the homepage ("Request a corporate quote") [source: {SITE}]
- This lists only what was found. Never say or hint that something is missing from their site.
"""
    signals = (
        "- Similarweb estimates harbourgifts.example received 515 visits worldwide "
        f"[as-of: 2026-11] [source: {SIMILARWEB}]"
    )
    email = (
        "Similarweb estimates that harbourgifts.example received 515 visits worldwide in November 2026. "
        "That's an estimate for the whole site, not a count of visits from Google. But it raises a question worth checking: "
        "what does a buyer see when they search for 'corporate gift boxes' without already knowing your name?"
    )
    assert email_recency_issues(email, signals, report, TODAY, company_name="Harbour Gift Company") == []
    assert email_date_issues(email, signals, report, date(2026, 12, 27), "Harbour Gift Company") == []


# ── Review fixes ─────────────────────────────────────────────────────


GIFTS = {
    "company_name": "Harbour Gifts",
    "company_website": "https://harbourgifts.example",
    "contact_name": "Ada Obi",
}


def _gifts_review(headline, url="https://news.example/story", page=None):
    pages = PagesRead()
    pages.add("https://harbourgifts.example", "Harbour Gifts sells gift boxes. " * 8)
    pages.add(url, page or headline)
    signal = f"- {headline} [date: 2026-12-10] [source: {url}]"
    report = (
        "# Harbour Gifts\n## Company Overview\n"
        "- Harbour Gifts sells gift boxes. [source: https://harbourgifts.example]\n"
        f"## Service-Relevant Signals\n{signal}\n"
    )
    return review_research(report, lead=GIFTS, recent_signals=signal, today=TODAY, pages=pages)


def test_news_headlines_that_name_the_lead_are_kept():
    headlines = [
        "Harbour Gifts raises $2m seed round",
        "Harbour Gifts appoints Ada Obi as chief executive",
        "Harbour Gifts expands to Abuja",
        "Harbour Gifts opens showroom in Lekki",
        "harbour gifts raises $2m seed round",
        "Harbour Gifts Raises $2m Seed Round",
    ]
    for headline in headlines:
        found = _gifts_review(headline, f"https://news.example/{abs(hash(headline))}")
        assert headline in found.recent_signals, headline
        assert UNCONFIRMED_COMPANY not in found.recent_signals
        assert names_company(headline, "Harbour Gifts")


def test_a_longer_company_name_is_still_left_out():
    pages = {
        "Harbour Gift Baskets raises $2m seed round": (
            "Harbour Gift Baskets raises $2m seed round. Harbour Gift Baskets said the round closed on Monday."
        ),
        "Harbour Gifts Baskets Ltd raises $2m seed round": "Harbour Gifts Baskets Ltd raises $2m seed round.",
        "harbour gifts baskets ltd expands to Abuja": "harbour gifts baskets ltd expands to Abuja.",
    }
    for headline, page in pages.items():
        found = _gifts_review(headline, f"https://news.example/{abs(hash(headline))}", page=page)
        assert headline not in (found.recent_signals or "")
        assert UNCONFIRMED_COMPANY in _left_out(found)


def test_posting_account_keeps_names_that_start_with_p_and_reads_linkedin_companies():
    assert posting_account("https://facebook.com/pearlgifts") == "pearlgifts"
    assert posting_account("https://facebook.com/pearlgifts/posts/12") == "pearlgifts"
    assert posting_account("https://www.linkedin.com/company/harbourgifts") == "harbourgifts"
    assert posting_account("https://linkedin.com/company/harbour-gifts") == "harbour-gifts"
    assert posting_account("https://instagram.com/p/abc123") == ""


def test_an_unread_page_does_not_borrow_another_story_on_the_same_host():
    pages = PagesRead()
    pages.add("https://harbourgifts.example", "Harbour Gifts sells gift boxes. " * 8)
    pages.add("https://news.example/ours", "Harbour Gifts opens showroom in Lekki")
    owned, _, _ = source_belongs(["https://news.example/rival"], GIFTS, pages)
    assert not owned
    signal = "- Harbour Gifts opens a studio [date: 2026-12-10] [source: https://news.example/rival]"
    report = (
        "# Harbour Gifts\n## Company Overview\n"
        "- Harbour Gifts sells gift boxes. [source: https://harbourgifts.example]\n"
        f"## Service-Relevant Signals\n{signal}\n"
    )
    found = review_research(report, lead=GIFTS, recent_signals=signal, today=TODAY, pages=pages)
    assert "studio" not in (found.recent_signals or "")
    assert UNCONFIRMED_COMPANY in _left_out(found)


def test_only_the_rejected_sentence_stays_blocked_on_later_drafts():
    report = (
        "# Harbour Homes\n"
        "- Harbour Homes makes furniture. [source: https://harbourhomes.example]\n"
        "- Opened a showroom [date: 2026-12-12]\n"
    )
    signal = "- Harbour Homes opened a showroom [date: 2026-12-12] [source: https://harbourhomes.example/news]"
    draft1 = (
        "Hi Ada,\n\n"
        "You opened a showroom on 3 March 2026.\n"
        "That gives buyers a clearer place to visit.\n"
        "We help teams follow up after the first enquiry.\n"
        "Would you be open to a short call next week?\n"
    )
    draft2 = (
        "Hi Ada,\n\n"
        "You opened a showroom on 12 December 2026.\n"
        "That gives buyers a clearer place to visit.\n"
        "We help teams follow up after the first enquiry.\n"
        "Would you be open to a short call next week?\n"
    )
    assert email_date_issues(draft2, signal, report, date(2026, 12, 27), "Harbour Homes") == []
    memory = ClaimMemory()
    assert memory.check(draft1, signal, report, date(2026, 12, 27), "Harbour Homes")
    later = memory.check(draft2, signal, report, date(2026, 12, 27), "Harbour Homes")
    assert later == []
    reworded = memory.check(
        "Your March showroom opening caught my eye this week.",
        signal, report, date(2026, 12, 27), "Harbour Homes",
    )
    assert reworded


def test_event_dates_match_across_written_forms():
    report = (
        "# Harbour Homes\n"
        "- Harbour Homes opened a showroom on December 12, 2026 "
        "[date: 2026-12-12] [source: https://news.example/showroom]\n"
    )
    signal = "- Harbour Homes opened a showroom [date: 2026-12-12] [source: https://news.example/showroom]"
    pages = PagesRead()
    pages.add("https://news.example/showroom", "Harbour Homes opened a showroom. December 12, 2026")
    for email in (
        "You opened a showroom on 12 December.",
        "You opened a showroom on 12 December 2026.",
        "You opened a showroom on December 12, 2026.",
    ):
        assert event_detail_issues(email, signal, report, pages, date(2026, 12, 27), "Harbour Homes") == []
    reverse = PagesRead()
    reverse.add("https://news.example/showroom", "Harbour Homes opened a showroom on 12 December 2026.")
    reverse_report = (
        "# Harbour Homes\n"
        "- Harbour Homes opened a showroom on 12 December 2026 "
        "[date: 2026-12-12] [source: https://news.example/showroom]\n"
    )
    assert event_detail_issues(
        "You opened a showroom on December 12, 2026.",
        signal, reverse_report, reverse, date(2026, 12, 27), "Harbour Homes",
    ) == []
    wrong = event_detail_issues(
        "You opened a showroom on 3 March 2026.",
        signal, report, pages, date(2026, 12, 27), "Harbour Homes",
    )
    assert wrong


def test_title_case_news_that_names_the_lead_is_kept():
    headlines = [
        "Harbour Gifts Expands to Abuja",
        "Harbour Gifts Opens in Abuja",
        "Harbour Gifts Partners with Quayline",
        "Harbour Gifts Raises $2m seed round",
        "Harbour Gifts CEO joins trade panel",
        "Harbour Gifts acquires Rosewood Ltd",
        "Harbour Gifts is a company growing fast",
        "Northwind Clinics Expands to Mombasa",
        "Northwind Clinics acquires Cedar Ltd",
    ]
    for headline in headlines[:7]:
        found = _gifts_review(headline, f"https://news.example/{abs(hash(headline))}")
        assert headline in found.recent_signals, headline
        assert UNCONFIRMED_COMPANY not in found.recent_signals
    clinic = {
        "company_name": "Northwind Clinics",
        "company_website": "https://northwindclinics.example",
    }
    for headline in headlines[7:]:
        url = f"https://news.example/{abs(hash(headline))}"
        pages = PagesRead()
        pages.add("https://northwindclinics.example", "Northwind Clinics runs outpatient sites. " * 8)
        pages.add(url, headline)
        signal = f"- {headline} [date: 2026-12-10] [source: {url}]"
        report = (
            "# Northwind Clinics\n## Company Overview\n"
            "- Northwind Clinics runs outpatient sites. [source: https://northwindclinics.example]\n"
            f"## Service-Relevant Signals\n{signal}\n"
        )
        found = review_research(report, lead=clinic, recent_signals=signal, today=TODAY, pages=pages)
        assert headline in found.recent_signals, headline


def test_rival_headlines_are_left_out_only_when_the_page_shows_another_company():
    cases = [
        (
            "harbour gifts baskets raises $2m",
            "harbour gifts baskets raises $2m. harbour gifts baskets said the money will open a warehouse.",
            "https://news.example/harbour-gifts-baskets-raise",
        ),
        (
            "Harbour Gifts Baskets Raises $2m",
            "Harbour Gifts Baskets Raises $2m. See more at https://harbourgiftsbaskets.example/news.",
            "https://news.example/baskets-raise",
        ),
        (
            "Northwind Clinics Annex Opens in Mombasa",
            "Northwind Clinics Annex Opens in Mombasa. Northwind Clinics Annex hired two nurses.",
            "https://news.example/annex-opens",
        ),
    ]
    gifts = _gifts_review(cases[0][0], cases[0][2], page=cases[0][1])
    assert cases[0][0] not in (gifts.recent_signals or "")
    gifts = _gifts_review(cases[1][0], cases[1][2], page=cases[1][1])
    assert cases[1][0] not in (gifts.recent_signals or "")
    clinic = {"company_name": "Northwind Clinics", "company_website": "https://northwindclinics.example"}
    pages = PagesRead()
    pages.add("https://northwindclinics.example", "Northwind Clinics runs outpatient sites. " * 8)
    pages.add(cases[2][2], cases[2][1])
    signal = f"- {cases[2][0]} [date: 2026-12-10] [source: {cases[2][2]}]"
    report = (
        "# Northwind Clinics\n## Company Overview\n"
        "- Northwind Clinics runs outpatient sites. [source: https://northwindclinics.example]\n"
        f"## Service-Relevant Signals\n{signal}\n"
    )
    found = review_research(report, lead=clinic, recent_signals=signal, today=TODAY, pages=pages)
    assert cases[2][0] not in (found.recent_signals or "")


def test_a_corrected_sentence_is_not_blocked_as_a_repeat():
    report = "# Harbour Gifts\n- Harbour Gifts opened a showroom in Lekki [date: 2026-12-12]\n"
    signal = "- Harbour Gifts opened a showroom in Lekki [date: 2026-12-12] [source: https://news.example/showroom]"
    memory = ClaimMemory()
    assert memory.check(
        "You opened a showroom in Lekki on 3 March 2026.",
        signal, report, date(2026, 12, 27), "Harbour Gifts",
    )
    assert memory.check("You opened a showroom in Lekki.", signal, report, date(2026, 12, 27), "Harbour Gifts") == []
    assert memory.check(
        "Your new Lekki showroom will bring more walk-in orders.",
        signal, report, date(2026, 12, 27), "Harbour Gifts",
    ) == []
    still_wrong = memory.check(
        "Since your Lekki showroom opened in March 2026, orders grew.",
        signal, report, date(2026, 12, 27), "Harbour Gifts",
    )
    assert still_wrong

    passages = [{"source": "https://harbourgifts.example", "text": "The showroom serves 90 customers."}]
    figures = ClaimMemory()
    wrong_figure = "Your showroom in Lekki serves 900 customers."
    right_figure = "Your showroom in Lekki serves 90 customers."
    assert figures.check(
        wrong_figure, signal, report, date(2026, 12, 27), "Harbour Gifts",
        extra=figure_issues(wrong_figure, passages, report),
    )
    assert figures.check(
        right_figure, signal, report, date(2026, 12, 27), "Harbour Gifts",
        extra=figure_issues(right_figure, passages, report),
    ) == []

    missing = ClaimMemory()
    first = "Your website has no client reviews."
    assert missing.check(first, signal, report, date(2026, 12, 27), "Harbour Gifts", extra=absence_issues(first))
    reworded = "Your site does not show client reviews."
    assert absence_issues(reworded)
    assert missing.check(reworded, signal, report, date(2026, 12, 27), "Harbour Gifts", extra=absence_issues(reworded))

    clinic_report = "# Northwind Clinics\n- Northwind Clinics opened a ward [date: 2026-11-04]\n"
    clinic_signal = "- Northwind Clinics opened a ward [date: 2026-11-04] [source: https://news.example/ward]"
    clinic = ClaimMemory()
    assert clinic.check(
        "You opened a ward on 2 February 2026.",
        clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics",
    )
    assert clinic.check(
        "You opened a ward.",
        clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics",
    ) == []
    homes_report = "# Harbour Homes\n- Harbour Homes opened a showroom [date: 2026-12-12]\n"
    homes_signal = "- Harbour Homes opened a showroom [date: 2026-12-12] [source: https://news.example/homes]"
    homes = ClaimMemory()
    assert homes.check(
        "You opened a showroom on 8 January 2026.",
        homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes",
    )
    assert homes.check(
        "The showroom gives buyers a place to visit.",
        homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes",
    ) == []


def test_ordinary_words_are_not_treated_as_rejected_months():
    report = "# Harbour Gifts\n- Harbour Gifts opened a showroom in Lekki [date: 2026-12-12]\n"
    signal = "- Harbour Gifts opened a showroom in Lekki [date: 2026-12-12] [source: https://news.example/showroom]"
    march = ClaimMemory()
    assert march.check(
        "You opened a showroom in Lekki on 3 March 2026.",
        signal, report, date(2026, 12, 27), "Harbour Gifts",
    )
    for sentence in (
        "Our marketing service brings repeat buyers.",
        "Most shops in your market lose repeat buyers.",
        "Better margins start with stock you can see.",
    ):
        assert march.check(sentence, signal, report, date(2026, 12, 27), "Harbour Gifts") == [], sentence
    assert march.check(
        "Since your Lekki showroom opened in March 2026, orders grew.",
        signal, report, date(2026, 12, 27), "Harbour Gifts",
    )

    homes_report = "# Harbour Homes\n- Harbour Homes opened a showroom [date: 2026-12-12]\n"
    homes_signal = "- Harbour Homes opened a showroom [date: 2026-12-12] [source: https://news.example/homes]"
    may = ClaimMemory()
    assert may.check("You opened a showroom on 9 May 2026.", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes")
    assert may.check("You may be tracking orders by hand.", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes") == []
    assert may.check("Maybe a short call would help?", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes") == []
    assert may.check("You opened a showroom in May 2026.", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes")

    june = ClaimMemory()
    assert june.check("You opened a showroom on 4 June 2026.", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes")
    assert june.check("A junior buyer asked for a quote.", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes") == []

    september = ClaimMemory()
    assert september.check(
        "You opened a showroom on 4 September 2026.", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes"
    )
    assert september.check(
        "Keep the quotes separate from the invoices.", homes_signal, homes_report, date(2026, 12, 27), "Harbour Homes"
    ) == []

    clinic_report = "# Northwind Clinics\n- Northwind Clinics opened a ward [date: 2026-11-04]\n"
    clinic_signal = "- Northwind Clinics opened a ward [date: 2026-11-04] [source: https://news.example/ward]"
    clinic = ClaimMemory()
    assert clinic.check("You opened a ward on 8 April 2026.", clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics")
    assert clinic.check("An apricot display is not a date.", clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics") == []
    assert clinic.check("The ward opened in April 2026.", clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics")


def test_a_repeated_figure_must_be_the_same_whole_figure():
    report = "# Harbour Gifts\n- Harbour Gifts opened a showroom in Lekki [date: 2026-12-12]\n"
    signal = "- Harbour Gifts opened a showroom in Lekki [date: 2026-12-12] [source: https://news.example/showroom]"
    passages = [{"source": "https://harbourgifts.example", "text": "The showroom serves 900 customers. Prices run from ₦5,000 to ₦15,000."}]
    customers = ClaimMemory()
    wrong = "Your showroom serves 90 customers."
    assert customers.check(
        wrong, signal, report, date(2026, 12, 27), "Harbour Gifts", extra=figure_issues(wrong, passages, report)
    )
    right = "900 customers in Lagos"
    assert figure_issues(right, passages, report) == []
    assert customers.check(right, signal, report, date(2026, 12, 27), "Harbour Gifts", extra=figure_issues(right, passages, report)) == []
    again = "The showroom serves 90 customers."
    assert customers.check(
        again, signal, report, date(2026, 12, 27), "Harbour Gifts", extra=figure_issues(again, passages, report)
    )

    prices = ClaimMemory()
    wrong_price = "A hamper costs ₦15."
    assert prices.check(
        wrong_price, signal, report, date(2026, 12, 27), "Harbour Gifts", extra=figure_issues(wrong_price, passages, report)
    )
    price_range = "Prices run from ₦5,000 to ₦15,000."
    assert figure_issues(price_range, passages, report) == []
    assert prices.check(
        price_range, signal, report, date(2026, 12, 27), "Harbour Gifts", extra=figure_issues(price_range, passages, report)
    ) == []
    assert prices.check(
        "A hamper costs ₦15.", signal, report, date(2026, 12, 27), "Harbour Gifts",
        extra=figure_issues("A hamper costs ₦15.", passages, report),
    )

    clinic_passages = [{"source": "https://northwindclinics.example", "text": "The clinic sees 40 patients."}]
    clinic_report = "# Northwind Clinics\n- Northwind Clinics opened a ward [date: 2026-11-04]\n"
    clinic_signal = "- Northwind Clinics opened a ward [date: 2026-11-04] [source: https://news.example/ward]"
    clinic = ClaimMemory()
    wrong_count = "The clinic sees 12 patients."
    assert clinic.check(
        wrong_count, clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics",
        extra=figure_issues(wrong_count, clinic_passages, clinic_report),
    )
    right_count = "The clinic sees 40 patients."
    assert clinic.check(
        right_count, clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics",
        extra=figure_issues(right_count, clinic_passages, clinic_report),
    ) == []
    assert clinic.check(
        "The clinic sees 12 patients.", clinic_signal, clinic_report, date(2026, 12, 27), "Northwind Clinics",
        extra=figure_issues("The clinic sees 12 patients.", clinic_passages, clinic_report),
    )


def test_checks_as_judged_is_kept_on_the_check_event():
    from leads_analyzer.crews.email_validator_crew.email_validator_crew import CriteriaCheck, ValidationResult

    good = CriteriaCheck(verdict="pass", score=8, evidence="e", feedback="")
    names = [name for name, field in ValidationResult.model_fields.items() if field.annotation is CriteriaCheck]
    validation = ValidationResult.model_construct(
        **dict.fromkeys(names, good), verdict="passed", blocking_issues=[], rewrite_direction=""
    )
    judged = checks_as_judged(validation)
    assert set(judged) == set(ALL_EMAIL_CRITERIA)
    assert judged["grounded"]["verdict"] == "pass" and len(judged) == 9
