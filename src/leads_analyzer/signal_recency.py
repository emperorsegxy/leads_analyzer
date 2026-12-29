"""Date and recency checks for research signals and outreach emails.

Researchers must date every recent trigger. This module then:
- parses a date or as-of period from each signal
- marks signals older than 12 months as stale
- treats undated signals as not confirmed recent
- rejects emails that present stale or undated news as current

The 12-month window matches the outer bound of the recent-signals prompt.
The email gate reads dated facts from recent signals, the full research
report, and other dated context the email stage receives.
"""

from __future__ import annotations

import calendar
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Iterable

RECENT_WINDOW_MONTHS = 12

DATE_TAG_RE = re.compile(r"\[date:\s*([^\]]+)\]", re.IGNORECASE)
AS_OF_TAG_RE = re.compile(r"\[as[- ]of:\s*([^\]]+)\]", re.IGNORECASE)
RECENCY_TAG_RE = re.compile(
    r"\[(?:recent|stale|undated|unconfirmed)(?::[^\]]*)?\]",
    re.IGNORECASE,
)
SOURCE_TAG_RE = re.compile(r"\[source:\s*([^\]]+)\]", re.IGNORECASE)
INFERENCE_TAG_RE = re.compile(r"\[inference(?::[^\]]*)?\]", re.IGNORECASE)
NOT_THIS_COMPANY_RE = re.compile(r"\[(?:not this company|may be about another company)\]", re.IGNORECASE)
ARTICLE_DATE_RE = re.compile(r"\[article date:[^\]]*\]", re.IGNORECASE)
METADATA_LINE_RE = re.compile(
    r"(?:\*\*)?(?:date compiled|compiled date|compiled on|report date|year founded|"
    r"founded(?:\s+in)?|headquarters location)(?:\*\*)?\s*:",
    re.IGNORECASE,
)
FOUNDED_BACKGROUND_RE = re.compile(
    r"\b(?:year founded|founded in|date compiled|compiled date)\b",
    re.IGNORECASE,
)
TABLE_ROW_RE = re.compile(r"^\s*\|.+\|\s*$")
# Being unfunded, or having no funding rounds, is a background fact, not news.
FUNDING_ABSENCE_RE = re.compile(
    r"\b(?:unfunded|no (?:recent |new |public |known )?(?:funding|investment) rounds?|"
    r"no recent funding|without (?:a |any )?(?:recent )?funding(?: rounds?)?)\b",
    re.IGNORECASE,
)
REAL_FUNDING_NEWS_RE = re.compile(
    r"\b(?:raised|raises|raising|secured|closed|announced)\b.{0,40}\b(?:funding|round|investment)\b"
    r"|\b(?:funding|investment) round\b.{0,20}\b(?:raised|closed|announced)\b",
    re.IGNORECASE,
)
# "No reputation trigger observed", "None found". Looking and finding nothing isn't news.
FOUND_NOTHING_RE = re.compile(
    r"^\W*(?:there (?:is|are|was|were|has been|have been) )?(?:"
    r"(?:none|nothing)\b"
    r"|(?:no|zero|lack of|absence of)\b(?!\.? ?\d| longer\b| one\b)[^.;]*?\b(?:observed|found|identified|detected|"
    r"reported|surfaced|seen|located|visible|evident|confirmed|announced|disclosed|recorded|available|returned|noted)\b"
    r"|no (?:clear |confirmed |credible |current |dated |new |public |recent |verified )*(?:\w+ ){0,2}?"
    r"(?:evidence|signs?|indications?|signals?|triggers?|news|mentions?|records?|coverage|announcements?|updates?)\b"
    r"|(?:could not|couldn['’]t|unable to|did not|didn['’]t) (?:find|identify|locate|confirm|verify|see)\b"
    r"|not found\b)",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://[^\s\]\)>\"']+", re.IGNORECASE)
HEADING_RE = re.compile(r"^#{1,6}\s+")
QUALITY_HEADING = "## Research Quality Checks"

ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})-(\d{2})(?:-(\d{2}))?\b")
ISO_DATE_RANGE_RE = re.compile(
    r"\b((?:19|20)\d{2}-\d{2}-\d{2})\s*(?:to|through|–|—)\s*"
    r"((?:19|20)\d{2}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
MONTH_YEAR_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|"
    r"October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|"
    r"Oct|Nov|Dec)\.?,?\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
DAY_MONTH_YEAR_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(January|February|March|April|May|June|July|August|"
    r"September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|"
    r"Sep|Sept|Oct|Nov|Dec)\.?,?\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
# "Dec 8, 2026", the usual American order.
MONTH_DAY_YEAR_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|"
    r"September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|"
    r"Sep|Sept|Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
QUARTER_RE = re.compile(r"\bQ([1-4])\s*((?:19|20)\d{2})\b", re.IGNORECASE)
PART_YEAR_RE = re.compile(
    r"\b(early|mid|late|beginning of|end of)\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
IN_YEAR_RE = re.compile(
    r"\b(?:in|during|since|as[- ]of|from|by|circa|around)\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
FY_RE = re.compile(r"\bFY\s*((?:19|20)\d{2})\b", re.IGNORECASE)
FINANCIAL_TABLE_RE = re.compile(
    r"^\s*[-*]?\s*(?:low|mid|high)\s*:|"
    r"\b(?:revenue|arr|ebitda|projected)\b|"
    r"[₦$€£]\s*\d",
    re.IGNORECASE,
)

CURRENT_FRAMING_RE = re.compile(
    r"\b("
    r"recent(?:ly)?|just announced|just raised|just launched|"
    r"this (?:week|month|quarter|year)|"
    r"as you (?:expand|scale|grow|launch|enter)|"
    r"you(?:'re| are) (?:expanding|scaling|growing|launching)|"
    r"currently|right now|ongoing|underway"
    r")\b",
    re.IGNORECASE,
)

MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

SHORT_TOKENS = {"uk", "us", "uae", "eu", "un"}
STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "over",
    "about", "after", "before", "their", "they", "have", "has", "been",
    "were", "was", "are", "its", "company", "signals", "signal", "source",
    "recent", "news", "said", "says", "will", "also", "than", "then",
    "into", "onto", "across", "plus", "more", "most", "year", "years",
    "https", "http", "www", "example", "date", "com", "org", "gets",
    "limited", "ltd", "inc", "plc", "llc", "group", "holdings",
}
GENERIC_TOKENS = {
    "expand", "expanding", "expansion", "planned", "received", "investment",
    "launch", "launched", "launching", "hiring", "partner", "partners",
    "partnerships", "coverage", "getting", "harder", "clearly", "strong",
    "commercial", "motion", "several", "countries", "country", "markets",
    "market", "growth", "growing", "business", "products", "product",
    "makes", "signal", "online", "travel",
}
# Ordinary wording is not a distinctive hook. A stale or undated signal
# matches an email only through entities, amounts, places, or event terms.
ORDINARY_TOKENS = {
    "focus", "focused", "focusing", "pointing", "toward", "towards",
    "active", "actively", "services", "service", "merchant", "merchants",
    "acquisition", "acquisitions", "recruitment", "recruiting", "fintech",
    "pipeline", "wanted", "shows",
    "christmas", "easter", "ramadan", "valentine", "valentines", "festive",
}
PLACE_TOKENS = {
    "ghana", "senegal", "nigeria", "lagos", "cameroon", "liberia",
    "gambia", "benin", "kenya", "accra", "london", "dubai", "ivoire",
    "cote", "cairo", "nairobi", "johannesburg", "paris", "berlin",
}
# Current-framing words are not distinctive subject terms.
FRAMING_TOKENS = {
    "currently", "recently", "ongoing", "underway", "today",
}
# Capitalised only because they start a sentence or are ordinary titles.
# They are not entities, amounts, or places.
SENTENCE_WORDS = {
    "once", "would", "could", "should", "shall", "will", "might", "must",
    "seeking", "looking", "following", "regarding", "please", "thanks",
    "thank", "hello", "dear", "hi", "hey", "good", "great", "just",
    "also", "however", "therefore", "meanwhile", "although", "because",
    "since", "while", "when", "where", "what", "which", "who", "whom",
    "whose", "why", "how", "after", "before", "during", "until",
    "unless", "whether", "though", "even", "still", "already", "always",
    "never", "often", "sometimes", "usually", "here", "there", "these",
    "those", "they", "them", "their", "our", "your", "you", "we",
    "his", "her", "she", "him", "but", "nor", "yet", "both", "either",
    "neither", "each", "every", "some", "any", "many", "few", "less",
    "such", "same", "other", "another", "next", "last", "first",
    "second", "new", "old", "group", "ceo", "cfo", "cto", "coo",
}

COUNTRY_ALIASES = {
    "cote d ivoire": ("cote d ivoire", "côte d ivoire", "ivory coast", "cote divoire"),
    "united kingdom": ("united kingdom", "uk"),
    "united states": ("united states", "usa", "us"),
}

EVENT_STEMS = (
    "invest", "fund", "rais", "launch", "expan", "hir", "appoint",
    "open", "partner", "acqui", "announc", "merger", "planned",
)
EVENT_STEM_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(stem) for stem in EVENT_STEMS) + r")",
    re.IGNORECASE,
)
RECENCY_NOTE_PREFIX_RE = re.compile(
    r"^(?:\[(?:recent|stale|undated|unconfirmed)\]\s+)?"
    r"(?:no date|\d{4}-\d{2}-\d{2}(?:\s+to\s+\d{4}-\d{2}-\d{2})?):\s+",
    re.IGNORECASE,
)
RECENCY_NOTE_HEADER_RE = re.compile(
    r"^(?:today is |undated signals are not|signal recency:|counts:|"
    r"no dated signals were recorded)",
    re.IGNORECASE,
)


def utc_today(now: date | datetime | None = None) -> date:
    if isinstance(now, datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc).date()
    if isinstance(now, date):
        return now
    return datetime.now(timezone.utc).date()


def today_iso(now: date | datetime | str | None = None) -> str:
    if isinstance(now, str) and now.strip():
        return parse_iso_date(now).isoformat()
    return utc_today(now if not isinstance(now, str) else None).isoformat()


def parse_iso_date(value: str) -> date:
    text = (value or "").strip()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        parsed = parse_as_of_period(text)
        if parsed:
            return parsed[1]
        raise ValueError(f"Unrecognised date: {value}") from None


def months_ago(today: date, months: int) -> date:
    month = today.month - months
    year = today.year
    while month <= 0:
        month += 12
        year -= 1
    day = min(today.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def parse_as_of_period(text: str) -> tuple[date, date] | None:
    """Return the inclusive [start, end] span of the first date or as-of period."""
    raw = text or ""
    tagged = DATE_TAG_RE.search(raw) or AS_OF_TAG_RE.search(raw)
    haystack = tagged.group(1) if tagged else raw

    iso_range = ISO_DATE_RANGE_RE.search(haystack)
    if iso_range:
        start = date.fromisoformat(iso_range.group(1))
        end = date.fromisoformat(iso_range.group(2))
        return (min(start, end), max(start, end))

    iso = ISO_DATE_RE.search(haystack)
    if iso:
        year, month, day = int(iso.group(1)), int(iso.group(2)), iso.group(3)
        if day:
            point = date(year, month, int(day))
            return point, point
        return date(year, month, 1), _month_end(year, month)

    written = [
        (found.start(), found[day], found[month], found[3])
        for pattern, day, month in ((DAY_MONTH_YEAR_RE, 1, 2), (MONTH_DAY_YEAR_RE, 2, 1))
        if (found := pattern.search(haystack))
    ]
    if written:
        _, day, month_name, year = min(written)
        month = MONTHS[month_name.lower()]
        last = calendar.monthrange(int(year), month)[1]
        point = date(int(year), month, min(max(int(day), 1), last))
        return point, point

    month_year = MONTH_YEAR_RE.search(haystack)
    if month_year:
        month = MONTHS[month_year.group(1).lower().rstrip(".")]
        year = int(month_year.group(2))
        return date(year, month, 1), _month_end(year, month)

    quarter = QUARTER_RE.search(haystack)
    if quarter:
        q = int(quarter.group(1))
        year = int(quarter.group(2))
        start_month = (q - 1) * 3 + 1
        end_month = start_month + 2
        return date(year, start_month, 1), _month_end(year, end_month)

    part = PART_YEAR_RE.search(haystack)
    if part:
        label = part.group(1).lower()
        year = int(part.group(2))
        if label in {"early", "beginning of"}:
            return date(year, 1, 1), date(year, 4, 30)
        if label == "mid":
            return date(year, 5, 1), date(year, 8, 31)
        return date(year, 9, 1), date(year, 12, 31)

    fy = FY_RE.search(haystack)
    if fy:
        year = int(fy.group(1))
        return date(year, 1, 1), date(year, 12, 31)

    in_year = IN_YEAR_RE.search(haystack)
    if in_year and not looks_like_financial_table_line(raw):
        year = int(in_year.group(1))
        return date(year, 1, 1), date(year, 12, 31)

    # Bare years in claim or signal text count as dates. Financial table
    # rows stay excluded so figures such as ₦53.54bn are not treated as years.
    year_match = YEAR_RE.search(haystack)
    if year_match and (
        tagged
        or looks_like_signal_line(raw)
        or _looks_like_claim_year_line(raw)
    ):
        year = int(year_match.group(1))
        return date(year, 1, 1), date(year, 12, 31)
    return None


def looks_like_financial_table_line(text: str) -> bool:
    raw = text or ""
    if FINANCIAL_TABLE_RE.search(raw) and not looks_like_signal_line(raw):
        return True
    return False


def _looks_like_claim_year_line(text: str) -> bool:
    raw = (text or "").strip()
    if not raw or looks_like_financial_table_line(raw):
        return False
    if HEADING_RE.match(raw):
        return False
    return bool(YEAR_RE.search(raw))


def looks_like_event_line(text: str) -> bool:
    return bool(EVENT_STEM_RE.search(text or ""))


def looks_like_signal_line(text: str) -> bool:
    if SOURCE_TAG_RE.search(text or "") or URL_RE.search(text or ""):
        return True
    return looks_like_event_line(text)


def _looks_like_financial_table_line(text: str) -> bool:
    return looks_like_financial_table_line(text)


def _looks_like_signal_line(text: str) -> bool:
    return looks_like_signal_line(text)


def classify_period(span: tuple[date, date] | None, today: date) -> str:
    """recent, stale, unconfirmed, or undated.

    A period is confirmed recent only when its entire span falls inside the
    last 12 months. A year-only period that straddles the cutoff is not
    confirmed recent. Undated signals are not confirmed recent.
    """
    if span is None:
        return "undated"
    cutoff = months_ago(today, RECENT_WINDOW_MONTHS)
    start, end = span
    if end < cutoff:
        return "stale"
    if start >= cutoff:
        return "recent"
    return "unconfirmed"


def recency_tag(status: str, span: tuple[date, date] | None, today: date) -> str:
    if status == "recent" and span:
        return f"[recent: dated {span[0].isoformat()} to {span[1].isoformat()}, within {RECENT_WINDOW_MONTHS} months of {today.isoformat()}]"
    if status == "stale" and span:
        return (
            f"[stale: dated {span[0].isoformat()} to {span[1].isoformat()}, "
            f"older than {RECENT_WINDOW_MONTHS} months as of {today.isoformat()}]"
        )
    if status == "unconfirmed" and span:
        return (
            f"[unconfirmed: as-of {span[0].isoformat()} to {span[1].isoformat()} "
            f"straddles the {RECENT_WINDOW_MONTHS}-month window as of {today.isoformat()}; "
            "not confirmed recent]"
        )
    return "[undated: not confirmed recent]"


def strip_recency_tags(text: str) -> str:
    return RECENCY_TAG_RE.sub("", text or "").strip()


def split_signal_items(text: str) -> list[str]:
    raw = (text or "").strip()
    if not raw:
        return []
    lines = [re.sub(r"^[-*]\s+", "", line).strip() for line in raw.splitlines() if line.strip()]
    if len(lines) > 1:
        return lines
    paragraph = lines[0]
    # Split a prose summary after each run of tags so each signal can be dated.
    parts = re.split(r"(?<=\])\s+(?!\[)(?:and\s+)?|(?<=\.)\s+(?!\[)", paragraph)
    items = [part.strip(" .;") for part in parts if part.strip(" .;")]
    return items or [paragraph]


def line_has_source_link(line: str) -> bool:
    if URL_RE.search(line or ""):
        return True
    tagged = SOURCE_TAG_RE.search(line or "")
    if tagged and URL_RE.search(tagged.group(1)):
        return True
    return False


def looks_like_report_metadata(text: str) -> bool:
    raw = (text or "").strip()
    if not raw:
        return False
    if METADATA_LINE_RE.search(raw) or FOUNDED_BACKGROUND_RE.search(raw):
        return True
    if TABLE_ROW_RE.match(raw):
        return True
    return False


def looks_like_inference_signal(text: str) -> bool:
    return bool(INFERENCE_TAG_RE.search(text or ""))


def _funding_absence_only(text: str) -> bool:
    """True when the line is only about missing funding, not about something that happened."""
    if not FUNDING_ABSENCE_RE.search(text or ""):
        return False
    remainder = FUNDING_ABSENCE_RE.sub(" ", text or "")
    if REAL_FUNDING_NEWS_RE.search(text or "") or looks_like_event_line(remainder):
        return False
    if re.search(r"[₦$€£]\s*\d|\b\d+\s*(?:staff|employees|people)\b", remainder, re.IGNORECASE):
        return False
    return True


def says_nothing_was_found(text: str) -> bool:
    plain = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", text or "")
    if FOUND_NOTHING_RE.match(plain):
        return True
    return _funding_absence_only(plain)


def drop_empty_findings(signals: str) -> str:
    """Leaves out "no crisis observed", so it can't be dated, counted or used as a reason to write."""
    items = split_signal_items(signals)
    kept = [item for item in items if not says_nothing_was_found(item)]
    if len(kept) == len(items):
        return signals
    return "\n".join(f"- {item}" for item in kept)


def looks_like_non_signal_line(text: str) -> bool:
    raw = text or ""
    if says_nothing_was_found(raw):
        return True
    if looks_like_report_metadata(raw):
        return True
    if looks_like_inference_signal(raw):
        return True
    if NOT_THIS_COMPANY_RE.search(raw):
        return True
    return False


def annotate_signal_line(line: str, today: date) -> str:
    cleaned = strip_recency_tags(line).rstrip()
    if not cleaned:
        return cleaned
    if looks_like_inference_signal(cleaned) or NOT_THIS_COMPANY_RE.search(cleaned):
        if "[unverified]" not in cleaned.lower() and not line_has_source_link(cleaned):
            cleaned = f"{cleaned} [unverified]"
        if "[undated: not confirmed recent]" not in cleaned.lower():
            cleaned = f"{cleaned} [undated: not confirmed recent]"
        return cleaned
    span = parse_as_of_period(cleaned)
    status = classify_period(span, today)
    tagged = cleaned
    if span and not DATE_TAG_RE.search(tagged) and not AS_OF_TAG_RE.search(tagged):
        if span[0] == span[1]:
            tagged = f"{tagged} [date: {span[0].isoformat()}]"
        else:
            tagged = f"{tagged} [as-of: {span[0].isoformat()} to {span[1].isoformat()}]"
    if not line_has_source_link(tagged) and "[unverified]" not in tagged.lower():
        tagged = f"{tagged} [unverified]"
    return f"{tagged} {recency_tag(status, span, today)}"


def annotate_signals(text: str, today: date | str | None = None) -> str:
    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    items = split_signal_items(text)
    if not items:
        return (text or "").strip()
    annotated = [annotate_signal_line(item, as_of) for item in items]
    if len(annotated) == 1 and "\n" not in (text or "").strip():
        return annotated[0]
    return "\n".join(f"- {item}" if not item.startswith("- ") else item for item in annotated)


@dataclass
class ClassifiedSignal:
    text: str
    status: str
    span: tuple[date, date] | None
    tokens: set[str] = field(default_factory=set)


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("'", " ").replace("'", " ")
    text = re.sub(r"[^a-z0-9$]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _claim_text(text: str) -> str:
    cleaned = strip_recency_tags(text or "")
    cleaned = SOURCE_TAG_RE.sub(" ", cleaned)
    cleaned = DATE_TAG_RE.sub(" ", cleaned)
    cleaned = AS_OF_TAG_RE.sub(" ", cleaned)
    cleaned = INFERENCE_TAG_RE.sub(" ", cleaned)
    cleaned = ARTICLE_DATE_RE.sub(" ", cleaned)
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\[unverified\]", " ", cleaned, flags=re.IGNORECASE)
    return cleaned


def _alias_in_text(alias: str, normalized: str) -> bool:
    return bool(re.search(rf"\b{re.escape(alias)}\b", normalized))


def distinctive_tokens(text: str) -> set[str]:
    normalized = normalize_text(_claim_text(text))
    tokens: set[str] = set()
    for amount in re.findall(r"\$\d+(?:\.\d+)?\s*(?:m|bn|b|million|billion)?", normalized):
        compact = amount.replace(" ", "")
        if compact:
            tokens.add(compact)
    for token in normalized.split():
        if token in SHORT_TOKENS:
            tokens.add(token)
            continue
        if (
            token in STOPWORDS
            or token in GENERIC_TOKENS
            or token in ORDINARY_TOKENS
            or len(token) < 4
        ):
            continue
        if token.isdigit():
            continue
        tokens.add(token)
    for canonical, aliases in COUNTRY_ALIASES.items():
        if any(_alias_in_text(alias, normalized) for alias in aliases):
            tokens.add(canonical.replace(" ", ""))
    return tokens


def _is_event_term(token: str) -> bool:
    if token in GENERIC_TOKENS or token in ORDINARY_TOKENS or token in STOPWORDS:
        return False
    return any(token.startswith(stem) for stem in EVENT_STEMS)


def _is_sentence_start(raw: str, index: int) -> bool:
    prefix = (raw or "")[:index].rstrip()
    if not prefix:
        return True
    return prefix[-1] in ".!?\n:;"


def _is_amount_token(token: str) -> bool:
    return bool(re.fullmatch(r"\$\d+(?:\.\d+)?(?:m|bn|b|million|billion)?", token or ""))


def _is_place_token(token: str) -> bool:
    if token in SHORT_TOKENS or token in PLACE_TOKENS:
        return True
    return token in {canonical.replace(" ", "") for canonical in COUNTRY_ALIASES}


def _is_entity_token(token: str) -> bool:
    if (
        not token
        or token in STOPWORDS
        or token in GENERIC_TOKENS
        or token in ORDINARY_TOKENS
        or token in SENTENCE_WORDS
        or token in MONTHS
        or _is_event_term(token)
        or _is_amount_token(token)
        or _is_place_token(token)
    ):
        return False
    return True


def distinctive_hook_tokens(text: str) -> set[str]:
    """Entities, amounts, and places that can tie an email to a signal."""
    return {
        token
        for token in hook_tokens(text)
        if _is_amount_token(token) or _is_place_token(token) or _is_entity_token(token)
    }


def subject_term_tokens(text: str) -> set[str]:
    """Distinctive role or object terms from a signal, excluding event words.

    Examples are warehouse and supervisors. Event words such as open, hire,
    hiring, launch, and partnership do not count, and neither do generic or
    ordinary words.
    """
    tokens: set[str] = set()
    normalized = normalize_text(_claim_text(text))
    for token in normalized.split():
        if (
            not token
            or token in STOPWORDS
            or token in GENERIC_TOKENS
            or token in ORDINARY_TOKENS
            or token in SENTENCE_WORDS
            or token in MONTHS
            or token in FRAMING_TOKENS
            or _is_event_term(token)
            or _is_amount_token(token)
            or token.isdigit()
            or (len(token) < 4 and token not in SHORT_TOKENS)
        ):
            continue
        tokens.add(token)
    return tokens


def match_tokens(text: str) -> set[str]:
    """Tokens that can show an email is using a specific stale or undated signal."""
    return distinctive_hook_tokens(text) | subject_term_tokens(text)


def _role_subject_terms(text: str, ignore: set[str], supported: set[str]) -> set[str]:
    """Distinctive subject terms that are not already entities, amounts, or places."""
    hooks = distinctive_hook_tokens(text)
    return {
        token
        for token in subject_term_tokens(text) - ignore - supported
        if token not in hooks and not _is_place_token(token) and not _is_amount_token(token)
    }


def hook_tokens(text: str) -> set[str]:
    """Tokens that can tie an email to a specific stale or undated signal.

    Matching uses entities, amounts, places, and event terms. Ordinary
    words such as focus, pointing, toward, active, services, merchant,
    and acquisition do not count. A capital letter at the start of a
    sentence is not enough to treat a word as an entity.
    """
    raw = _claim_text(text)
    normalized = normalize_text(raw)
    tokens: set[str] = set()
    for amount in re.findall(r"\$\d+(?:\.\d+)?\s*(?:m|bn|b|million|billion)?", normalized):
        compact = amount.replace(" ", "")
        if compact:
            tokens.add(compact)
    for token in normalized.split():
        if token in SHORT_TOKENS or token in PLACE_TOKENS:
            tokens.add(token)
            continue
        if _is_event_term(token):
            tokens.add(token)
    for canonical, aliases in COUNTRY_ALIASES.items():
        if any(_alias_in_text(alias, normalized) for alias in aliases):
            tokens.add(canonical.replace(" ", ""))
    for match in re.finditer(r"\b([A-Z][\w'’\-]{2,}|[A-Z]{2,})\b", raw):
        word = match.group(1)
        lower = normalize_text(word)
        if (
            not lower
            or lower in STOPWORDS
            or lower in GENERIC_TOKENS
            or lower in ORDINARY_TOKENS
            or lower in SENTENCE_WORDS
            or lower in MONTHS
        ):
            continue
        if word.isupper() and lower not in SHORT_TOKENS and len(lower) < 3:
            continue
        if _is_sentence_start(raw, match.start()) and not _is_entity_token(lower) and not _is_place_token(lower):
            continue
        tokens.add(lower)
    return tokens


def classify_signal_line(item: str, today: date) -> ClassifiedSignal:
    span = parse_as_of_period(item)
    status = classify_period(span, today)
    return ClassifiedSignal(
        text=item,
        status=status,
        span=span,
        tokens=hook_tokens(strip_recency_tags(item)),
    )


def classify_signals(text: str, today: date | str | None = None) -> list[ClassifiedSignal]:
    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    return [classify_signal_line(item, as_of) for item in split_signal_items(text)]


def iter_claim_lines(text: str) -> list[str]:
    """Return claim-like lines, skipping headings and the quality-check block."""
    collected: list[str] = []
    in_quality = False
    in_gaps = False
    for raw in (text or "").splitlines():
        stripped = raw.strip()
        if stripped == QUALITY_HEADING or stripped.startswith(QUALITY_HEADING):
            in_quality = True
            continue
        if in_quality:
            continue
        if HEADING_RE.match(stripped):
            title = HEADING_RE.sub("", stripped).strip().lower()
            in_gaps = "research gap" in title
            continue
        if in_gaps or not stripped or stripped in {"---", "***"}:
            continue
        body = re.sub(r"^[-*]\s+", "", stripped)
        body = re.sub(r"^\d+\.\s+", "", body).strip()
        if len(body) < 8:
            continue
        collected.append(body)
    if collected:
        return collected
    return split_signal_items(text)


def infer_company_name(report: str = "", company_name: str = "") -> str:
    if (company_name or "").strip():
        return company_name.strip()
    lines = iter_claim_lines(report)
    if not lines:
        return ""
    first = lines[0]
    head = re.split(r"[,:(]", first, maxsplit=1)[0].strip()
    return head


def subject_tokens(company_name: str = "", report: str = "") -> set[str]:
    name = infer_company_name(report, company_name)
    tokens = distinctive_tokens(name)
    normalized = normalize_text(name)
    for part in normalized.split():
        if len(part) >= 4 and part not in STOPWORDS:
            tokens.add(part)
        if part.endswith(".com"):
            tokens.add(part.replace(".com", ""))
    if "wakanow" in normalized:
        tokens.add("wakanow")
    return tokens


def identity_tokens(*values: str) -> set[str]:
    tokens: set[str] = set()
    for value in values:
        text = (value or "").strip()
        if not text:
            continue
        tokens |= distinctive_tokens(text)
        tokens |= hook_tokens(text)
        for part in normalize_text(text).split():
            if part in SHORT_TOKENS or (len(part) >= 3 and part not in STOPWORDS):
                tokens.add(part)
    return tokens


# "Would you be open to a call?" ends most emails, and it isn't an opening.
_OPEN_TO_RE = re.compile(r"\bopen (?:to|for)\b", re.IGNORECASE)
_PRESENTED_AS_NEWS_RE = re.compile(
    r"\b(?:new|newest|latest|recent|recently|just \w+ed|congrat\w*|now that)\b", re.IGNORECASE
)


def standing_names(report: str, website: str, own_pages: str = "") -> set[str]:
    """
    Names their own website shows today, such as a shop, a product or a collection. An email can
    use one without using old news about it. `own_pages` is text taken from their pages.
    """
    from leads_analyzer.company_identity import website_host

    home = website_host(website or "")

    def is_news(line: str) -> bool:
        return looks_like_event_line(_claim_text(line)) or bool(parse_as_of_period(line))

    lines = [line for line in own_pages.splitlines() if not is_news(line)]
    in_website = False
    for raw in (report or "").splitlines():
        if HEADING_RE.match(raw.strip()):
            in_website = "what their website shows" in raw.lower()
            continue
        urls = URL_RE.findall(raw)
        theirs = bool(home and urls) and all(website_host(url) == home for url in urls)
        if (in_website or theirs) and not is_news(raw):
            lines.append(raw)
    return {token for line in lines for token in hook_tokens(line) if _is_entity_token(token)}


def ordinary_words(*texts: str) -> set[str]:
    """
    Words that are also written in lower case, so a capital letter doesn't make them a name. A
    banner in title case, such as "Corporate Christmas Orders Now Open", is full of them.
    """
    plain = " ".join(re.sub(r"https?://\S+|\b[\w-]+(?:\.[\w-]+)+\S*", " ", text or "") for text in texts)
    return {word for word in re.findall(r"(?<![\w'’@/.-])[a-z]{3,}(?![\w@/])", plain) if _is_entity_token(word)}


def _told_as_news(email: str, signal: ClassifiedSignal, names: set[str]) -> bool:
    """Whether a sentence with one of these names presents it as something that happened."""
    events = {stem for stem in EVENT_STEMS if re.search(rf"\b{stem}", _claim_text(signal.text), re.IGNORECASE)}
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", _OPEN_TO_RE.sub(" ", email or "")):
        if not names & set(normalize_text(sentence).split()):
            continue
        if _PRESENTED_AS_NEWS_RE.search(sentence) or any(re.search(rf"\b{stem}", sentence, re.IGNORECASE) for stem in events):
            return True
    return False


def _email_mentions_signal(
    email: str,
    signal: ClassifiedSignal,
    ignore_tokens: set[str] | None = None,
    recent_supported: set[str] | None = None,
    standing: set[str] | None = None,
) -> bool:
    ignore = ignore_tokens or set()
    supported = recent_supported or set()
    if standing and (shared := _shared_with_signal(email, signal, ignore, supported)) and shared <= standing:
        return _told_as_news(email, signal, shared)
    return bool(_shared_with_signal(email, signal, ignore, supported))


def _shared_with_signal(email: str, signal: ClassifiedSignal, ignore: set[str], supported: set[str]) -> set[str]:
    """The words that tie an email to a signal. Empty when there are too few to say it does."""
    hook_overlap = (
        (distinctive_hook_tokens(signal.text) - ignore)
        & (distinctive_hook_tokens(email) - ignore)
    ) - supported
    if hook_overlap:
        return hook_overlap

    signal_subjects = _role_subject_terms(signal.text, ignore, supported)
    shared_subjects = signal_subjects & (subject_term_tokens(email) - ignore)
    # One shared role word is not enough. Require at least two subject
    # terms, and most of the signal's subject terms.
    return shared_subjects if len(shared_subjects) >= max(2, len(signal_subjects) // 2 + 1) else set()


def _email_dates_signal(email: str, signal: ClassifiedSignal) -> bool:
    if not signal.span:
        return False
    years = {str(signal.span[0].year), str(signal.span[1].year)}
    return any(year in (email or "") for year in years)


def _unwrap_gate_item(text: str) -> str:
    cleaned = strip_recency_tags(text or "").strip()
    cleaned = re.sub(r"^[-*]\s+", "", cleaned).strip()
    cleaned = RECENCY_NOTE_PREFIX_RE.sub("", cleaned).strip()
    return cleaned


def _fact_key(text: str) -> str:
    return normalize_text(_claim_text(_unwrap_gate_item(text)))


def _iter_report_recency_lines(report: str) -> list[str]:
    """Claim lines that can count as signals, skipping metadata and sources."""
    collected: list[str] = []
    in_quality = False
    in_gaps = False
    in_sources = False
    in_conflicts = False
    in_website = False
    for raw in (report or "").splitlines():
        stripped = raw.strip()
        if stripped == QUALITY_HEADING or stripped.startswith(QUALITY_HEADING):
            in_quality = True
            continue
        if in_quality:
            continue
        if HEADING_RE.match(stripped):
            title = HEADING_RE.sub("", stripped).strip().lower()
            in_gaps = "research gap" in title
            in_sources = title == "sources" or title.endswith(" sources")
            in_conflicts = "conflict" in title
            in_website = "what their website shows" in title
            continue
        if in_gaps or in_sources or in_conflicts or in_website or not stripped or stripped in {"---", "***"}:
            continue
        if looks_like_report_metadata(stripped):
            continue
        body = re.sub(r"^[-*]\s+", "", stripped)
        body = re.sub(r"^\d+\.\s+", "", body).strip()
        if len(body) < 8:
            continue
        collected.append(body)
    return collected


def collect_gate_facts(
    recent_signals: str = "",
    report: str = "",
    extra_context: str = "",
    today: date | str | None = None,
    lead: Any = None,
    company_name: str = "",
    company_website: str = "",
) -> list[ClassifiedSignal]:
    """Collect recent signals, report facts, and dated extra context."""
    from leads_analyzer.company_identity import claim_is_about_company, lead_identity

    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    identity = lead_identity(
        lead
        or {
            "company_name": company_name,
            "company_website": company_website,
        },
        report,
    )
    facts: list[ClassifiedSignal] = []
    seen: set[str] = set()

    def _add(item: str, *, dated_only: bool = False, events_only: bool = False) -> None:
        cleaned = _unwrap_gate_item(item)
        if not cleaned or RECENCY_NOTE_HEADER_RE.match(cleaned):
            return
        if looks_like_non_signal_line(cleaned):
            return
        if identity.get("company_name") and not claim_is_about_company(cleaned, identity):
            return
        key = _fact_key(cleaned)
        if not key or key in seen:
            return
        classified = classify_signal_line(cleaned, as_of)
        if dated_only and classified.span is None:
            return
        if events_only and classified.span is None and not looks_like_event_line(cleaned):
            return
        if looks_like_financial_table_line(cleaned) and not looks_like_event_line(cleaned):
            return
        seen.add(key)
        facts.append(classified)

    for item in split_signal_items(recent_signals):
        _add(item)
    for item in _iter_report_recency_lines(report):
        _add(item, events_only=True)
        if parse_as_of_period(item):
            _add(item)
    for item in iter_claim_lines(extra_context) or split_signal_items(extra_context):
        _add(item, dated_only=True)
    return facts


def has_dated_reason(recent_signals: str, report: str = "", today: date | str | None = None, lead: Any = None) -> bool:
    """Whether research found any news about this company with a recent date and a link to it."""

    def dated(fact: ClassifiedSignal) -> bool:
        # "In 2026" isn't close enough to say why now.
        return (
            fact.status == "recent"
            and fact.span is not None
            and (fact.span[1] - fact.span[0]).days <= 92
            and line_has_source_link(fact.text)
            and "[unverified" not in fact.text.lower()
        )

    # The report also dates plain facts, such as a staff count, which aren't news.
    return any(map(dated, collect_gate_facts(recent_signals, "", "", today, lead=lead))) or any(
        dated(fact) and looks_like_event_line(_claim_text(fact.text))
        for fact in collect_gate_facts("", report, "", today, lead=lead)
    )


def email_recency_issues(
    email_text: str,
    recent_signals: str = "",
    report: str = "",
    today: date | str | None = None,
    extra_context: str = "",
    company_name: str = "",
    contact_name: str = "",
    sender_name: str = "",
    sender_company: str = "",
    headline_service: str = "",
    company_website: str = "",
    own_pages: str = "",
) -> list[str]:
    """Return blocking issues when the email presents old or undated news as current."""
    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    ignore = subject_tokens(company_name, report) | identity_tokens(
        contact_name,
        sender_name,
        sender_company,
        headline_service,
    )
    issues: list[str] = []
    seen_keys: set[str] = set()
    current_framing = bool(CURRENT_FRAMING_RE.search(email_text or ""))
    facts = collect_gate_facts(
        recent_signals,
        report,
        extra_context,
        as_of,
        company_name=company_name,
    )
    recent_supported: set[str] = set()
    for signal in facts:
        if signal.status == "recent":
            recent_supported |= match_tokens(signal.text)
    recent_supported -= ignore
    standing = (standing_names(report, company_website, own_pages) | ordinary_words(email_text, report)) - ignore
    for signal in facts:
        if signal.status == "recent":
            continue
        key = _fact_key(signal.text)
        if key in seen_keys:
            continue
        if not _email_mentions_signal(
            email_text,
            signal,
            ignore,
            recent_supported,
            standing,
        ):
            continue
        seen_keys.add(key)
        dated = _email_dates_signal(email_text, signal)
        if signal.status == "stale":
            if current_framing or not dated:
                issues.append(
                    "Email presents old news as current: "
                    f"'{_short(signal.text)}' is stale as of {as_of.isoformat()} "
                    f"({signal.span[0].isoformat()} to {signal.span[1].isoformat()}). "
                    "Date it as historical or drop it as a current hook."
                )
        else:
            issues.append(
                "Email uses a signal that is not confirmed recent: "
                f"'{_short(signal.text)}' is {signal.status} as of {as_of.isoformat()}. "
                "Undated or ambiguous signals cannot support a current trigger."
            )
    issues += launch_date_issues(email_text, recent_signals, report)
    unique: list[str] = []
    for issue in issues:
        if issue not in unique:
            unique.append(issue)
    return unique


_LAUNCH = r"(?:(?:re)?launch(?:es|ed|ing)?|unveil(?:s|ed|ing)?|debut(?:s|ed)?|went live|go(?:es|ne) live)"
_MONTH_WORD = r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
# "launched 18 days ago", "just launched", "the first weeks after launch", "since the launch".
TIMED_LAUNCH_RE = re.compile(
    rf"\b{_LAUNCH}\b[^.?!]{{0,60}}?\b(?:\w+ (?:days?|weeks?|months?) ago|yesterday|(?:this|last|earlier this) (?:week|month)"
    rf"|(?:on|in) (?:\d{{1,2}} )?{_MONTH_WORD}\b)"
    rf"|\b(?:just|newly|recently|freshly) {_LAUNCH}\b"
    rf"|\b(?:since|after|following|days into|weeks into|fresh from|fresh off)\b[^.,?!]{{0,40}}?\blaunch\b"
    rf"|\b(?:recent|latest|new) (?:[\w'’-]+ ){{0,3}}launch\b|\bpost-launch\b|\blaunch (?:week|month)\b",
    re.IGNORECASE,
)


def launch_date_issues(email_text: str, recent_signals: str, report: str = "") -> list[str]:
    """Issues where the email says when something launched, but the date found is only an article's."""
    timed = TIMED_LAUNCH_RE.search(email_text or "")
    if not timed:
        return []
    from leads_analyzer.research_quality import launch_subject

    written = set(normalize_text(email_text).split())
    for line in f"{recent_signals}\n{report}".splitlines():
        if not ARTICLE_DATE_RE.search(line) or NOT_THIS_COMPANY_RE.search(line):
            continue
        if launch_subject(line) & written:
            return [
                f"Email says when something launched ('{_short(timed.group(0), 80)}'), but the only date found is "
                f"the day it was written about: '{_short(ARTICLE_DATE_RE.sub('', line), 120)}'. "
                "Don't say or hint at how long ago it launched. Say what is true now, such as that it's on sale."
            ]
    return []


def _service_relevant_section(report: str) -> str:
    lines = (report or "").splitlines()
    collecting = False
    collected: list[str] = []
    for line in lines:
        if re.match(r"^#{1,6}\s+", line):
            title = re.sub(r"^#{1,6}\s+", "", line).strip().lower()
            collecting = "service-relevant" in title or title == "recent signals"
            continue
        if collecting:
            collected.append(line)
    return "\n".join(collected)


def _short(text: str, limit: int = 140) -> str:
    cleaned = re.sub(r"\s+", " ", strip_recency_tags(text)).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def format_recency_notes(
    recent_signals: str,
    today: date | str | None = None,
    report: str = "",
    lead: Any = None,
    company_name: str = "",
) -> str:
    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    classified = collect_gate_facts(
        recent_signals,
        report,
        "",
        as_of,
        lead=lead,
        company_name=company_name,
    )
    counts = {"recent": 0, "stale": 0, "undated": 0, "unconfirmed": 0}
    lines = [
        f"Today is {as_of.isoformat()}. A signal is confirmed recent only when it "
        f"has a source link and a date or as-of period whose entire span falls "
        f"within the last {RECENT_WINDOW_MONTHS} months.",
        "Undated signals are not confirmed recent. Do not use stale, undated, or "
        "unconfirmed signals as a current trigger, and do not present old news as current.",
    ]
    if any(ARTICLE_DATE_RE.search(signal.text) for signal in classified):
        lines.append(
            "A line tagged [article date: ...] only has the day something was written about. It may have launched "
            "long before. Never say or hint at when it launched, such as 'launched last week' or 'since the launch'."
        )
    if not classified:
        lines.append("No dated signals were recorded.")
        return "\n".join(lines)
    lines.append("Signal recency:")
    for signal in classified:
        counts[signal.status] = counts.get(signal.status, 0) + 1
        date_label = (
            f"{signal.span[0].isoformat()} to {signal.span[1].isoformat()}"
            if signal.span
            else "no date"
        )
        written = "written about then, launch date not found; " if ARTICLE_DATE_RE.search(signal.text) else ""
        lines.append(f"- [{signal.status}] {written}{date_label}: {_short(ARTICLE_DATE_RE.sub('', signal.text), 180)}")
    lines.append(
        "Counts: "
        + ", ".join(f"{name}={counts[name]}" for name in ("recent", "stale", "undated", "unconfirmed"))
        + "."
    )
    return "\n".join(lines)


def apply_email_recency_gate(validation: Any, issues: Iterable[str]) -> Any:
    """Force grounded and urgent to fail when old or undated news is used as current."""
    issue_list = [issue for issue in issues if issue]
    if not issue_list:
        return validation
    evidence = " ".join(issue_list)
    feedback = (
        "Remove old or undated news, or date it as historical. "
        "Use only a sourced signal from the last 12 months as a current hook."
    )

    def _fail(criterion: Any) -> Any:
        if criterion is None:
            return criterion
        payload = {
            "verdict": "fail",
            "score": min(int(getattr(criterion, "score", 3) or 3), 3),
            "evidence": evidence,
            "feedback": feedback,
        }
        if hasattr(criterion, "model_copy"):
            return criterion.model_copy(update=payload)
        for key, value in payload.items():
            setattr(criterion, key, value)
        return criterion

    blocking = list(getattr(validation, "blocking_issues", None) or [])
    for issue in issue_list:
        if issue not in blocking:
            blocking.append(issue)
    update = {
        "grounded": _fail(getattr(validation, "grounded", None)),
        "urgent": _fail(getattr(validation, "urgent", None)),
        "verdict": "failed",
        "blocking_issues": blocking,
        "rewrite_direction": (
            getattr(validation, "rewrite_direction", "")
            or "Replace old or undated news with a dated signal from the last 12 months."
        ),
    }
    if hasattr(validation, "model_copy"):
        return validation.model_copy(update=update)
    for key, value in update.items():
        setattr(validation, key, value)
    return validation
