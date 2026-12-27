"""Stop the email rewrite loop from repeating the same rejection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from leads_analyzer.pipeline_logic import NO_DATED_REASON
from leads_analyzer.signal_recency import SENTENCE_WORDS, STOPWORDS, distinctive_tokens, normalize_text

TIMING_RE = re.compile(r"\b(?:urgent|urgency|timely|timing|why now|dated reason|recent news)\b", re.IGNORECASE)
BRIEF_RE = re.compile(r"\b(?:too long|too short|word count|brief)\b", re.IGNORECASE)
# Double quotes only. Apostrophes in doesn't / they've / it's are not quotes.
QUOTE_RE = re.compile(r"[\"“]([^\"”]{3,})[\"”]|(?<!\w)'([^']{8,})'(?!\w)")
SENTENCE_RE = re.compile(r"(?<=[.?!])\s+|\n+")
CHECK_RE = re.compile(
    r"\b(grounded|brief|on[ _]business|specific|urgent|style|warm|kind|genuinely[ _]human)\b",
    re.IGNORECASE,
)
FIGURE_RE = re.compile(
    r"[₦$€£]\s*\d[\d,]*(?:\.\d+)?\s*(?:m|bn|b|million|billion)?|\b\d{2,}\b|\b\d{4}-\d{2}(?:-\d{2})?\b",
    re.IGNORECASE,
)
MONTH_RE = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\b",
    re.IGNORECASE,
)
GENERIC_RE = re.compile(
    r"^(?:the email )?(?:is )?not (?:urgent|specific|brief|grounded) enough\.?$",
    re.IGNORECASE,
)
MESSAGE_RE = re.compile(
    r"\b(?:has no source(?: in the research)?|is unsourced|isn't in the research|"
    r"the email gives a (?:wrong )?(?:date|name|figure) the research doesn't|"
    r"has no source|no source in the research)\b",
    re.IGNORECASE,
)
NAME_RE = re.compile(r"\b([A-Z][A-Za-z'-]{2,})\b")


@dataclass
class RewriteStep:
    action: str
    reason: str
    instruction: str = ""
    passed: bool = False
    history: list[str] = field(default_factory=list)
    signature: tuple[Any, ...] = ()


def email_sentences(email: str) -> list[str]:
    return [item.strip() for item in SENTENCE_RE.split(email or "") if item.strip()]


def quoted_passages(text: str) -> list[str]:
    """Quoted wording. Apostrophes in you've / that's are not quote marks."""
    found = []
    for first, second in QUOTE_RE.findall(text or ""):
        quote = first or second
        if quote:
            found.append(quote)
    return found


def _quotes(text: str) -> list[str]:
    return quoted_passages(text)


def _plain(text: str) -> str:
    cleaned = (text or "").replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def quoted_rejections(issues: list[str], email: str) -> list[str]:
    """Keep a rejection when its quote is in the email, or when the issue itself is specific."""
    kept: list[str] = []
    haystack = _plain(email)
    for issue in issues or []:
        text = str(issue or "").strip()
        if not text:
            continue
        quotes = _quotes(text)
        if quotes:
            if any(_plain(quote) in haystack for quote in quotes):
                kept.append(text)
            continue
        if GENERIC_RE.match(text):
            continue
        kept.append(text)
    return kept


def _claim_text(reason: str, claim: str = "") -> str:
    quotes = _quotes(reason)
    if quotes:
        return " ".join(quotes)
    if claim and claim != reason and not _quotes(claim):
        return claim
    return MESSAGE_RE.sub(" ", reason or "")


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _company_tokens(*names: str) -> set[str]:
    found: set[str] = set()
    for name in names:
        for token in normalize_text(name or "").split():
            if len(token) >= 3:
                found.add(token)
    return found


def _dates_and_figures(text: str) -> set[str]:
    found = {item.lower() for item in MONTH_RE.findall(text or "")}
    for item in FIGURE_RE.findall(text or ""):
        plain = normalize_text(item)
        if plain and not re.fullmatch(r"(?:19|20)\d{2}", plain):
            found.add(plain)
    return found


def _names(text: str, ignore: set[str] | None = None) -> set[str]:
    found = set()
    skip = ignore or set()
    months = {item.lower() for item in MONTH_RE.findall(text or "")}
    for name in NAME_RE.findall(text or ""):
        plain = normalize_text(name)
        if (
            plain
            and len(plain) >= 4
            and plain not in SENTENCE_WORDS
            and plain not in STOPWORDS
            and plain not in months
            and plain not in skip
            and _stem(plain) not in skip
        ):
            found.add(plain)
    return found


def rejection_signature(
    reason: str,
    claim: str = "",
    company_name: str = "",
    sender_company: str = "",
) -> tuple[Any, ...]:
    """What the rejection is about: the quoted claim and its date, figure, place, or name."""
    text = _claim_text(reason, claim)
    ignore = _company_tokens(company_name, sender_company)
    checks = tuple(sorted({re.sub(r"[ _]+", "_", item.lower()) for item in CHECK_RE.findall(reason or "")}))
    if not checks and TIMING_RE.search(reason or ""):
        checks = ("urgent",)
    figures = tuple(sorted({normalize_text(item) for item in FIGURE_RE.findall(text)}))
    months = tuple(sorted({item.lower() for item in MONTH_RE.findall(text)}))
    words = tuple(
        sorted(
            _stem(token)
            for token in distinctive_tokens(text)
            if token not in SENTENCE_WORDS and token not in ignore and _stem(token) not in ignore
        )
    )
    # A bare year appears in many dates, so it does not by itself make two claims the same.
    years = {item for item in figures if re.fullmatch(r"(?:19|20)\d{2}", item)}
    subject = tuple(sorted((set(months) | set(words) | set(figures)) - years - ignore))
    dated = tuple(sorted(_dates_and_figures(text) - years))
    names = tuple(sorted(_names(text, ignore)))
    return (checks, figures, subject, dated, names, words)


def rejection_reason(validation: Any, issues: list[str] | None = None) -> str:
    blocking = list(issues or getattr(validation, "blocking_issues", None) or [])
    failed = []
    for name in ("grounded", "brief", "on_business", "specific", "urgent", "style"):
        check = getattr(validation, name, None)
        verdict = str(getattr(check, "verdict", "") or "").lower()
        if verdict == "fail":
            evidence = str(getattr(check, "evidence", "") or getattr(check, "feedback", "") or name)
            failed.append(f"{name}: {evidence}")
    parts = [*failed, *blocking]
    return " | ".join(dict.fromkeys(part for part in parts if part)) or "failed"


def timing_problem(reason: str, validation: Any = None) -> bool:
    if TIMING_RE.search(reason or ""):
        return True
    urgent = getattr(validation, "urgent", None) if validation is not None else None
    return str(getattr(urgent, "verdict", "") or "").lower() == "fail"


def _mostly_same_words(left: set[str], right: set[str]) -> bool:
    if not left or not right:
        return False
    shared = left & right
    smaller = min(len(left), len(right))
    return len(shared) >= 2 and len(shared) * 2 > smaller


def _checks_match(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    if not left or not right:
        return False
    if left[0] and right[0]:
        return left[0] == right[0]
    return left[0] == right[0]


def _same_date_or_figure(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    left_dated = set(left[3]) if len(left) > 3 else set()
    right_dated = set(right[3]) if len(right) > 3 else set()
    return bool(left_dated and right_dated and (left_dated & right_dated))


def _same_words(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    left_words = set(left[5]) if len(left) > 5 else {_stem(token) for token in left[2]}
    right_words = set(right[5]) if len(right) > 5 else {_stem(token) for token in right[2]}
    return _mostly_same_words(left_words, right_words)


def _shared_place_or_name(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    left_names = set(left[4]) if len(left) > 4 else set()
    right_names = set(right[4]) if len(right) > 4 else set()
    return bool(left_names and right_names and (left_names & right_names))


def _same_repeat(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    if not left or not right or not _checks_match(left, right):
        return False
    return _same_date_or_figure(left, right) or _same_words(left, right) or _shared_place_or_name(left, right)


def _same_enough_to_stop(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    if not left or not right or not _checks_match(left, right):
        return False
    # A shared place or name alone is never enough to stop.
    return _same_date_or_figure(left, right) or _same_words(left, right)


def _check_streak(history: list[Any], signature: tuple[Any, ...]) -> int:
    streak = 1
    for item in reversed(history):
        previous = item.signature if isinstance(item, RewriteStep) else ()
        if previous and _checks_match(previous, signature) and (previous[0] or signature[0]):
            streak += 1
            continue
        break
    return streak


def next_rewrite_step(
    history: list[Any],
    reason: str,
    *,
    timing: bool,
    claim: str = "",
    company_name: str = "",
    sender_company: str = "",
) -> RewriteStep:
    signature = rejection_signature(reason, claim, company_name, sender_company)
    previous = history[-1] if history else None
    previous_sig = (
        previous.signature
        if isinstance(previous, RewriteStep) and previous.signature
        else rejection_signature(
            previous.reason if isinstance(previous, RewriteStep) else str(previous or ""),
            claim,
            company_name,
            sender_company,
        )
        if previous
        else ()
    )
    same_reason = isinstance(previous, RewriteStep) and previous.reason == reason
    same_twice = bool(previous) and (same_reason or _same_repeat(previous_sig, signature))
    changed_this = any(
        isinstance(item, RewriteStep)
        and item.action == "change_approach"
        and (item.reason == reason or _same_repeat(item.signature, signature))
        for item in history
    )
    if _check_streak(history, signature) >= 5:
        if timing:
            return RewriteStep(
                "drop_timing",
                reason,
                f"Drop the why-now claim. {NO_DATED_REASON} Stop using {claim or 'that timing claim'}.",
                signature=signature,
            )
        return RewriteStep(
            "stop",
            reason,
            "The same check failed five drafts in a row. Keep the best draft and show its failures.",
            passed=False,
            signature=signature,
        )
    if same_twice and changed_this:
        if timing:
            return RewriteStep(
                "drop_timing",
                reason,
                f"Drop the why-now claim. {NO_DATED_REASON} Stop using {claim or 'that timing claim'}.",
                signature=signature,
            )
        if same_reason or _same_enough_to_stop(previous_sig, signature):
            return RewriteStep(
                "stop",
                reason,
                "The same rejection came back after a change of approach. Keep the best draft and show its failures.",
                passed=False,
                signature=signature,
            )
        return RewriteStep("retry", reason, "", signature=signature)
    if same_twice:
        target = claim or "that signal or claim"
        return RewriteStep(
            "change_approach",
            reason,
            f"Stop using {target}. The same rejection came back twice, so do not hook on it again.",
            signature=signature,
        )
    return RewriteStep("retry", reason, "", signature=signature)
