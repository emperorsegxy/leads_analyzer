"""Date and recency checks for research signals and outreach emails.

Researchers must date every recent trigger. This module then:
- parses a date or as-of period from each signal
- marks signals older than 12 months as stale
- treats undated signals as not confirmed recent
- rejects emails that present stale or undated news as current

The 12-month window matches the outer bound of the recent-signals prompt.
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
URL_RE = re.compile(r"https?://[^\s\]\)>\"']+", re.IGNORECASE)

ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})-(\d{2})(?:-(\d{2}))?\b")
MONTH_YEAR_RE = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|"
    r"October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|"
    r"Oct|Nov|Dec)\.?\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
DAY_MONTH_YEAR_RE = re.compile(
    r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|"
    r"September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|"
    r"Sep|Sept|Oct|Nov|Dec)\.?,?\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
QUARTER_RE = re.compile(r"\bQ([1-4])\s*((?:19|20)\d{2})\b", re.IGNORECASE)
PART_YEAR_RE = re.compile(
    r"\b(early|mid|late|beginning of|end of)\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
FY_RE = re.compile(r"\bFY\s*((?:19|20)\d{2})\b", re.IGNORECASE)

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
    "https", "http", "www", "example", "date", "com", "org",
}
GENERIC_TOKENS = {
    "expand", "expanding", "expansion", "planned", "received", "investment",
    "launch", "launched", "hiring", "partner", "partners", "coverage",
    "getting", "harder", "clearly", "strong", "commercial", "motion",
    "several", "countries", "markets", "market", "growth", "business",
}

COUNTRY_ALIASES = {
    "cote d ivoire": ("cote d ivoire", "côte d ivoire", "ivory coast", "cote divoire"),
    "united kingdom": ("united kingdom", "uk"),
    "united states": ("united states", "usa", "us"),
}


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

    iso = ISO_DATE_RE.search(haystack)
    if iso:
        year, month, day = int(iso.group(1)), int(iso.group(2)), iso.group(3)
        if day:
            point = date(year, month, int(day))
            return point, point
        return date(year, month, 1), _month_end(year, month)

    day_month = DAY_MONTH_YEAR_RE.search(haystack)
    if day_month:
        day = int(day_month.group(1))
        month = MONTHS[day_month.group(2).lower().rstrip(".")]
        year = int(day_month.group(3))
        point = date(year, month, min(day, calendar.monthrange(year, month)[1]))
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

    # Bare years are accepted only from a [date:] / [as-of:] tag, or when the
    # surrounding text is a short signal line rather than a financial table.
    year_match = YEAR_RE.search(haystack)
    if year_match and (tagged or _looks_like_signal_line(raw)):
        year = int(year_match.group(1))
        return date(year, 1, 1), date(year, 12, 31)
    return None


def _looks_like_signal_line(text: str) -> bool:
    lowered = (text or "").lower()
    if SOURCE_TAG_RE.search(text or "") or URL_RE.search(text or ""):
        return True
    return any(
        token in lowered
        for token in (
            "invest", "fund", "raise", "launch", "expand", "hire", "hiring",
            "appoint", "open", "partner", "acqui", "announce",
        )
    )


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
    # Split a prose summary after each source tag so each signal can be dated.
    parts = re.split(r"(?<=\])\s+(?:and\s+)?|(?<=\.)\s+", paragraph)
    items = [part.strip(" .;") for part in parts if part.strip(" .;")]
    return items or [paragraph]


def line_has_source_link(line: str) -> bool:
    if URL_RE.search(line or ""):
        return True
    tagged = SOURCE_TAG_RE.search(line or "")
    if tagged and URL_RE.search(tagged.group(1)):
        return True
    return False


def annotate_signal_line(line: str, today: date) -> str:
    cleaned = strip_recency_tags(line).rstrip()
    if not cleaned:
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
    cleaned = URL_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\[unverified\]", " ", cleaned, flags=re.IGNORECASE)
    return cleaned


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
        if token in STOPWORDS or token in GENERIC_TOKENS or len(token) < 4:
            continue
        if token.isdigit():
            continue
        tokens.add(token)
    for canonical, aliases in COUNTRY_ALIASES.items():
        if any(alias in normalized for alias in aliases):
            tokens.add(canonical.replace(" ", ""))
    return tokens


def classify_signals(text: str, today: date | str | None = None) -> list[ClassifiedSignal]:
    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    classified: list[ClassifiedSignal] = []
    for item in split_signal_items(text):
        span = parse_as_of_period(item)
        status = classify_period(span, as_of)
        classified.append(
            ClassifiedSignal(
                text=item,
                status=status,
                span=span,
                tokens=distinctive_tokens(strip_recency_tags(item)),
            )
        )
    return classified


def _email_mentions_signal(email: str, signal: ClassifiedSignal) -> bool:
    email_tokens = distinctive_tokens(email)
    overlap = signal.tokens & email_tokens
    if not overlap:
        return False
    strong = {
        token for token in overlap
        if token.startswith("$")
        or len(token) >= 5
        or token in SHORT_TOKENS
        or token in {alias.replace(" ", "") for aliases in COUNTRY_ALIASES.values() for alias in aliases}
        or token in {key.replace(" ", "") for key in COUNTRY_ALIASES}
    }
    if strong:
        return True
    return len(overlap) >= 2


def _email_dates_signal(email: str, signal: ClassifiedSignal) -> bool:
    if not signal.span:
        return False
    years = {str(signal.span[0].year), str(signal.span[1].year)}
    return any(year in (email or "") for year in years)


def email_recency_issues(
    email_text: str,
    recent_signals: str = "",
    report: str = "",
    today: date | str | None = None,
) -> list[str]:
    """Return blocking issues when the email presents old or undated news as current."""
    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    haystack = f"{recent_signals or ''}\n{_service_relevant_section(report)}"
    issues: list[str] = []
    current_framing = bool(CURRENT_FRAMING_RE.search(email_text or ""))
    for signal in classify_signals(haystack, as_of):
        if signal.status == "recent":
            continue
        if not _email_mentions_signal(email_text, signal):
            continue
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
    # Deduplicate while preserving order.
    unique: list[str] = []
    for issue in issues:
        if issue not in unique:
            unique.append(issue)
    return unique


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
) -> str:
    as_of = utc_today() if today is None else (
        parse_iso_date(today) if isinstance(today, str) else utc_today(today)
    )
    classified = classify_signals(
        f"{recent_signals or ''}\n{_service_relevant_section(report)}",
        as_of,
    )
    counts = {"recent": 0, "stale": 0, "undated": 0, "unconfirmed": 0}
    lines = [
        f"Today is {as_of.isoformat()}. A signal is confirmed recent only when it "
        f"has a source link and a date or as-of period whose entire span falls "
        f"within the last {RECENT_WINDOW_MONTHS} months.",
        "Undated signals are not confirmed recent. Do not use stale, undated, or "
        "unconfirmed signals as a current trigger, and do not present old news as current.",
    ]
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
        lines.append(f"- [{signal.status}] {date_label}: {_short(signal.text, 180)}")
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
