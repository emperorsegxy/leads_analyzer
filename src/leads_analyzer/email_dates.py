"""
Checks each date in an email against the research, because the AI checker can miss a wrong one.
"""

from __future__ import annotations

import re
from datetime import date

from leads_analyzer.evidence import report_for_downstream
from leads_analyzer.pages_read import MONTHS, written_days
from leads_analyzer.signal_recency import METADATA_LINE_RE, URL_RE, normalize_text
from leads_analyzer.site_facts import HEADING as WEBSITE_HEADING

_MONTH_NAME = "|".join(f"{name}[a-z]*" for name in MONTHS)
MONTH_YEAR_RE = re.compile(rf"(?<!\d )(?<!st )(?<!nd )(?<!rd )(?<!th )\b({_MONTH_NAME}) ((?:19|20)\d\d)\b")
ORDINARY = {
    "about", "advert", "after", "before", "been", "date", "dated", "from", "have", "into", "listing", "month", "more",
    "posted", "since", "site", "that", "their", "there", "this", "today", "week", "were", "what", "when", "which", "will",
    "with", "year", "your", "source", "https", "recent",
}
# A shared verb such as "opened" does not show the sentence is about the same event.
WEAK_EVENT = {
    "opened", "opening", "opens", "open", "posted", "post", "launch", "launched", "hired", "hiring",
    "held", "made", "came", "went", "says", "said", "seen", "read", "caught", "advertised",
}


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _words(text: str) -> set[str]:
    return {
        _stem(word)
        for word in normalize_text(text).split()
        if len(word) > 3 and not word.isdigit() and word not in ORDINARY and word[:3] not in MONTHS
    }


def _months(text: str) -> set[tuple[int, int]]:
    plain = normalize_text(text)
    found = {(int(year), MONTHS.index(name[:3]) + 1) for name, year in MONTH_YEAR_RE.findall(plain)}
    return found | {(int(y), int(m)) for y, m in re.findall(r"\b((?:19|20)\d\d) (0[1-9]|1[0-2])\b", plain)}


def _same_happening(sentence: set[str], line: set[str]) -> bool:
    """One shared ordinary word is not enough. The sentence and the source must describe the same thing."""
    if not line:
        return False
    shared = sentence & line
    distinctive = {word for word in shared if word not in WEAK_EVENT and _stem(word) not in WEAK_EVENT}
    # "opened" alone does not show a branch opening is the showroom opening.
    return len(distinctive) >= 1 and (len(shared) >= 2 or len(line) <= 2)


def _research_lines(report: str) -> list[str]:
    lines = []
    skipping = False
    for line in (report or "").splitlines():
        if line.strip() == WEBSITE_HEADING:
            skipping = True
            continue
        if skipping and line.startswith("#"):
            skipping = False
        if skipping:
            continue
        lines.append(line)
    return lines


def email_date_issues(email: str, recent_signals: str, report: str, today: date, company_name: str = "") -> list[str]:
    """Dates in the email that no research line about the same thing gives. A day still to come is left alone."""
    company = _words(company_name)
    evidence = []
    research = "\n".join(_research_lines(report_for_downstream(report)))
    for line in f"{recent_signals}\n{research}".splitlines():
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
            if any(
                (days & known if days else month in months) and _same_happening(around, about)
                for known, months, about in evidence
            ):
                continue
            issues.append(
                f"The email gives a date the research doesn't: '{words}' in '{sentence.strip()}'. "
                "Use the date on the research line about the same thing, or leave the date out."
            )
    return list(dict.fromkeys(issues))


def _claim_key(text: str, today: date, company_name: str = "") -> tuple[tuple[tuple[int, int], ...], tuple[str, ...]]:
    company = _words(company_name)
    months = set(_months(text) | {(day.year, day.month) for _, days in written_days(text, today) for day in days})
    plain = normalize_text(text)
    for index, name in enumerate(MONTHS, start=1):
        if re.search(rf"\b{name}[a-z]*\b", plain):
            months.add((today.year, index))
    words = tuple(sorted((_words(text) - company) - WEAK_EVENT))
    return tuple(sorted(months)), words


class ClaimMemory:
    """Rejected claims stay blocked for the rest of the run, even when a later draft rewords them."""

    def __init__(self) -> None:
        self._rejected: list[tuple[tuple[tuple[int, int], ...], tuple[str, ...], str]] = []

    def remember(self, email: str, issues: list[str], today: date, company_name: str = "") -> None:
        if not issues:
            return
        sentences = [item for item in re.split(r"(?<=[.?!])\s+|\n+", email or "") if item.strip()]
        for sentence in sentences or [email]:
            # Only the sentence that caused the issue is remembered.
            if not any(sentence.strip() in issue for issue in issues):
                continue
            key = _claim_key(sentence, today, company_name)
            item = (*key, sentence.strip())
            if item not in self._rejected:
                self._rejected.append(item)
        self._rejected.sort()

    def reworded_issues(
        self,
        email: str,
        today: date,
        company_name: str = "",
        recent_signals: str = "",
        report: str = "",
    ) -> list[str]:
        issues = []
        sentences = [item for item in re.split(r"(?<=[.?!])\s+|\n+", email or "") if item.strip()]
        for sentence in sentences:
            # A sentence whose date now matches the research is never blocked.
            if (recent_signals or report) and not email_date_issues(
                sentence, recent_signals, report, today, company_name
            ):
                days = set().union(*(found for _, found in written_days(sentence, today)))
                months = _months(sentence)
                if days or months:
                    continue
            months, words = _claim_key(sentence, today, company_name)
            for old_months, old_words, original in self._rejected:
                shared_words = set(words) & set(old_words)
                shared_months = set(months) & set(old_months)
                if shared_words and (shared_months or len(shared_words) >= 2):
                    issues.append(
                        f"The email repeats a claim that was already rejected: '{sentence.strip()}'. "
                        f"The earlier draft said '{original}'. Use a fact the research gives, or leave it out."
                    )
                    break
        return list(dict.fromkeys(issues))

    def check(
        self,
        email: str,
        recent_signals: str,
        report: str,
        today: date,
        company_name: str = "",
        extra: list[str] | None = None,
    ) -> list[str]:
        issues = email_date_issues(email, recent_signals, report, today, company_name)
        issues += extra or []
        issues += self.reworded_issues(email, today, company_name, recent_signals, report)
        issues = list(dict.fromkeys(issues))
        self.remember(email, issues, today, company_name)
        return issues
