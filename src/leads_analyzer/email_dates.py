"""
Checks each date in an email against the research, because the AI checker can miss a wrong one.
"""

from __future__ import annotations

import re
from datetime import date

from leads_analyzer.evidence import report_for_downstream
from leads_analyzer.pages_read import MONTHS, written_days
from leads_analyzer.signal_recency import METADATA_LINE_RE, URL_RE, normalize_text

_MONTH_NAME = "|".join(f"{name}[a-z]*" for name in MONTHS)
MONTH_YEAR_RE = re.compile(rf"(?<!\d )(?<!st )(?<!nd )(?<!rd )(?<!th )\b({_MONTH_NAME}) ((?:19|20)\d\d)\b")
ORDINARY = {
    "about", "advert", "after", "before", "been", "date", "dated", "from", "have", "into", "listing", "month", "more",
    "posted", "since", "site", "that", "their", "there", "this", "today", "week", "were", "what", "when", "which", "will",
    "with", "year", "your", "source", "https", "recent",
}


def _words(text: str) -> set[str]:
    return {
        word
        for word in normalize_text(text).split()
        if len(word) > 3 and not word.isdigit() and word not in ORDINARY and word[:3] not in MONTHS
    }


def _months(text: str) -> set[tuple[int, int]]:
    plain = normalize_text(text)
    found = {(int(year), MONTHS.index(name[:3]) + 1) for name, year in MONTH_YEAR_RE.findall(plain)}
    return found | {(int(y), int(m)) for y, m in re.findall(r"\b((?:19|20)\d\d) (0[1-9]|1[0-2])\b", plain)}


def email_date_issues(email: str, recent_signals: str, report: str, today: date, company_name: str = "") -> list[str]:
    """Dates in the email that no research line about the same thing gives. A day still to come is left alone."""
    company = _words(company_name)
    evidence = []
    for line in f"{recent_signals}\n{report_for_downstream(report)}".splitlines():
        if METADATA_LINE_RE.search(line) and "date compiled" in line.lower():
            continue
        plain = URL_RE.sub(" ", line)
        days = set().union(*(found for _, found in written_days(plain, today)))
        months = _months(plain) | {(day.year, day.month) for day in days}
        if days or months:
            evidence.append((days, months, _words(line) - company))

    text = URL_RE.sub(" ", email)
    sentences = [item for item in re.split(r"(?<=[.?!])\s+|\n+", text) if item.strip()]
    issues = []
    for at, sentence in enumerate(sentences):
        around = _words(" ".join(sentences[max(0, at - 1) : at + 2])) - company
        written = [(words, days, None) for words, days in written_days(sentence, today) if days]
        written += [
            (f"{name} {year}", set(), (int(year), MONTHS.index(name[:3]) + 1))
            for name, year in MONTH_YEAR_RE.findall(normalize_text(sentence))
        ]
        for words, days, month in written:
            if any(day > today for day in days) or (month and month >= (today.year, today.month)):
                continue
            if any((days & known if days else month in months) and (around & about or not about) for known, months, about in evidence):
                continue
            issues.append(
                f"The email gives a date the research doesn't: '{words}' in '{sentence.strip()}'. "
                "Use the date on the research line about the same thing, or leave the date out."
            )
    return list(dict.fromkeys(issues))
