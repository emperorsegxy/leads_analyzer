"""Places, names and dates tied to an event must appear in that event's source."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from leads_analyzer.company_identity import company_name_tokens
from leads_analyzer.pages_read import written_days
from leads_analyzer.signal_recency import URL_RE, looks_like_event_line, normalize_text


def extract_urls(text: str) -> list[str]:
    found: list[str] = []
    for match in URL_RE.findall(text or ""):
        cleaned = match.rstrip(".,;:)]}>\"'")
        if cleaned and cleaned not in found:
            found.append(cleaned)
    return found

BRANCH_RE = re.compile(
    r"\b(?:the\s+)?([A-Z][\w'’-]+)\s+(?:store|branch|shop|clinic|office|location|site)\b"
)
EVENT_RE = re.compile(
    r"\b(?:grand opening|opening|opened|launch(?:ed|es)?|unveil(?:ed|s)?|hired|hiring)\b",
    re.IGNORECASE,
)
POSTED_RE = re.compile(
    r"\b(?:posted|published|shared)(?:\s+on)?\s+",
    re.IGNORECASE,
)


def _pain_value(pain: Any, name: str) -> str:
    if isinstance(pain, dict):
        return str(pain.get(name) or "")
    return str(getattr(pain, name, "") or "")


def _set_pain(pain: Any, name: str, value: str) -> None:
    if isinstance(pain, dict):
        pain[name] = value
        return
    setattr(pain, name, value)


def _event_urls(report: str, recent_signals: str) -> list[str]:
    found: list[str] = []
    # Recent signals name the event. A background line such as "the Westside store opened in 2019"
    # is not that event's source.
    lines = (recent_signals or "").splitlines() or (report or "").splitlines()
    for line in lines:
        if looks_like_event_line(line) or EVENT_RE.search(line):
            for url in extract_urls(line):
                if url not in found:
                    found.append(url)
    return found


def _event_source(source_signal: str, report: str, recent_signals: str, pages: Any) -> str:
    urls = extract_urls(source_signal or "")
    if not urls:
        urls = _event_urls(report, recent_signals)
    texts: list[str] = []
    if pages and urls:
        texts.extend(pages.text_at(urls))
    wanted = set(urls)
    for line in f"{report or ''}\n{recent_signals or ''}".splitlines():
        if wanted and set(extract_urls(line)) & wanted:
            texts.append(URL_RE.sub(" ", line))
    return " ".join(texts)


def _details(text: str, today: date) -> list[str]:
    found: list[str] = []
    for match in BRANCH_RE.finditer(text or ""):
        found.append(match.group(0))
        found.append(match.group(1))
    for written, _days in written_days(text or "", today):
        found.append(written)
    # Keep order, drop repeats.
    return list(dict.fromkeys(item for item in found if item))


ISO_DAY_RE = re.compile(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b")


def _days_in(text: str, today: date) -> set[date]:
    found = set().union(*(days for _, days in written_days(text or "", today)))
    for year, month, day in ISO_DAY_RE.findall(text or ""):
        try:
            found.add(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return found


def _in_source(detail: str, source: str, today: date | None = None) -> bool:
    if not detail or not source:
        return False
    if today:
        detail_days = _days_in(detail, today)
        if detail_days:
            return bool(detail_days & _days_in(source, today))
    if detail.lower() in source.lower():
        return True
    return normalize_text(detail) in normalize_text(source)


def ungrounded_event_details(text: str, source: str, today: date, company_name: str = "") -> list[str]:
    if not text or not EVENT_RE.search(text):
        return []
    company = {token.lower() for token in company_name_tokens(company_name)}
    missing = []
    for detail in _details(text, today):
        if detail.lower() in company:
            continue
        if not _in_source(detail, source, today):
            missing.append(detail)
    return missing


def _strip_details(text: str, missing: list[str]) -> str:
    cleaned = text or ""
    for detail in sorted(missing, key=len, reverse=True):
        cleaned = re.sub(rf"\b{re.escape(detail)}\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:the|a|an)\s+(store|branch|shop|clinic|office|location)\b", r"\1", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+,", ",", cleaned)
    return cleaned.strip(" ,")


def strip_event_details(
    profile: Any,
    report: str,
    recent_signals: str = "",
    pages: Any = None,
    today: date | None = None,
    company_name: str = "",
) -> Any:
    """Take places, names and dates out of a pain when that event's source does not give them."""
    as_of = today or date.today()
    pains = list(getattr(profile, "operational_pain_points", None) or []) + list(
        getattr(profile, "strategic_pain_points", None) or []
    )
    for pain in pains:
        description = _pain_value(pain, "description")
        source = _event_source(_pain_value(pain, "source_signal"), report, recent_signals, pages)
        missing = ungrounded_event_details(description, source, as_of, company_name)
        if missing:
            _set_pain(pain, "description", _strip_details(description, missing) or description)
    for field in ("primary_trigger", "messaging_angle", "buyer_context"):
        text = str(getattr(profile, field, "") or "")
        if not text:
            continue
        source = _event_source("", report, recent_signals, pages) or _event_source(text, report, recent_signals, pages)
        missing = ungrounded_event_details(text, source, as_of, company_name)
        if missing:
            setattr(profile, field, _strip_details(text, missing) or text)
    return profile


def event_detail_issues(
    email: str,
    recent_signals: str,
    report: str,
    pages: Any,
    today: date,
    company_name: str = "",
) -> list[str]:
    """Fail Grounded when an email ties a place, name or date to an event that source does not give."""
    issues: list[str] = []
    source = _event_source("", report, recent_signals, pages)
    sentences = [item for item in re.split(r"(?<=[.?!])\s+|\n+", email or "") if item.strip()]
    for sentence in sentences:
        missing = ungrounded_event_details(sentence, source, today, company_name)
        for detail in missing:
            issues.append(
                f"The email ties '{detail}' to an event, but that event's source doesn't give it "
                f"('{sentence.strip()}'). Use only what that source says, or leave the detail out."
            )
    return list(dict.fromkeys(issues))


def event_date_on_page(text: str, today: date) -> date | None:
    """The day the page gives for the event itself, not the day the post went up."""
    if not text or not EVENT_RE.search(text):
        return None
    posted: set[date] = set()
    events: set[date] = set()
    for match in POSTED_RE.finditer(text):
        window = text[match.end() : match.end() + 40]
        for _written, days in written_days(window, today):
            posted |= days
    for match in EVENT_RE.finditer(text):
        window = text[max(0, match.start() - 50) : match.end() + 50]
        for _written, days in written_days(window, today):
            events |= days
    events -= posted
    if len(events) == 1:
        return next(iter(events))
    return min(events) if events else None


def post_date_on_page(text: str, today: date) -> date | None:
    found: set[date] = set()
    for match in POSTED_RE.finditer(text or ""):
        window = text[match.end() : match.end() + 40]
        for _written, days in written_days(window, today):
            found |= days
    if len(found) == 1:
        return next(iter(found))
    return None
