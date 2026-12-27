"""Stop the email rewrite loop from repeating the same rejection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from leads_analyzer.pipeline_logic import NO_DATED_REASON
from leads_analyzer.signal_recency import SENTENCE_WORDS, distinctive_tokens, normalize_text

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


def _quotes(text: str) -> list[str]:
    found = []
    for first, second in QUOTE_RE.findall(text or ""):
        quote = first or second
        if quote:
            found.append(quote)
    return found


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


def rejection_signature(reason: str, claim: str = "") -> tuple[Any, ...]:
    """What the rejection is about: the quoted claim and its date, figure, place, or name."""
    text = _claim_text(reason, claim)
    checks = tuple(sorted({re.sub(r"[ _]+", "_", item.lower()) for item in CHECK_RE.findall(reason or "")}))
    if not checks and TIMING_RE.search(reason or ""):
        checks = ("urgent",)
    figures = tuple(sorted({normalize_text(item) for item in FIGURE_RE.findall(text)}))
    months = tuple(sorted({item.lower() for item in MONTH_RE.findall(text)}))
    words = tuple(sorted(token for token in distinctive_tokens(text) if token not in SENTENCE_WORDS))
    # A bare year appears in many dates, so it does not by itself make two claims the same.
    years = {item for item in figures if re.fullmatch(r"(?:19|20)\d{2}", item)}
    subject = tuple(sorted((set(months) | set(words) | set(figures)) - years))
    return (checks, figures, subject)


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


def _same_problem(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    if not left or not right:
        return False
    if left[0] and right[0] and left[0] != right[0]:
        return False
    if left[1] and right[1] and left[1] != right[1]:
        return False
    if left[2] and right[2]:
        return bool(set(left[2]) & set(right[2]))
    return False


def next_rewrite_step(
    history: list[Any],
    reason: str,
    *,
    timing: bool,
    claim: str = "",
) -> RewriteStep:
    signature = rejection_signature(reason, claim)
    previous = history[-1] if history else None
    previous_sig = (
        previous.signature
        if isinstance(previous, RewriteStep) and previous.signature
        else rejection_signature(previous.reason if isinstance(previous, RewriteStep) else str(previous or ""), claim)
        if previous
        else ()
    )
    same_twice = bool(previous) and (
        (isinstance(previous, RewriteStep) and previous.reason == reason) or _same_problem(previous_sig, signature)
    )
    changed = any(
        (item.action if isinstance(item, RewriteStep) else "") == "change_approach" for item in history
    )
    if same_twice and changed:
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
            "The same rejection came back after a change of approach. Keep the best draft and show its failures.",
            passed=False,
            signature=signature,
        )
    if same_twice:
        target = claim or "that signal or claim"
        return RewriteStep(
            "change_approach",
            reason,
            f"Stop using {target}. The same rejection came back twice, so do not hook on it again.",
            signature=signature,
        )
    return RewriteStep("retry", reason, "", signature=signature)
