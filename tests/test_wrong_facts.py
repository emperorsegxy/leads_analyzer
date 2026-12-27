"""Wrong facts must not reach qualify, pains, or a passing email. Names are invented."""

from datetime import date
from types import SimpleNamespace

from leads_analyzer.email_dates import ClaimMemory, email_date_issues
from leads_analyzer.event_details import event_detail_issues, strip_event_details
from leads_analyzer.evidence import report_for_downstream
from leads_analyzer.pages_read import Outline, PagesRead
from leads_analyzer.pipeline_logic import ALL_EMAIL_CRITERIA
from leads_analyzer.research_quality import UNCONFIRMED_COMPANY, review_research
from leads_analyzer.signal_recency import email_recency_issues
from leads_analyzer.source_ownership import OWNED_RE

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
        (COMPETITOR_POST, "@otherhamper 2w Grand opening this weekend in Harbour. Harbour gift hampers now available."),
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
        (COMPETITOR_POST, "@otherhamper Harbour Gift Baskets grand opening in Harbour this weekend."),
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
