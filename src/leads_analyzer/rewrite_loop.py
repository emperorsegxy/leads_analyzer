"""Stop the email rewrite loop from repeating the same rejection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from leads_analyzer.pipeline_logic import NO_DATED_REASON

TIMING_RE = re.compile(r"\b(?:urgent|timing|why now|dated reason|recent news)\b", re.IGNORECASE)
BRIEF_RE = re.compile(r"\b(?:too long|too short|word count|brief)\b", re.IGNORECASE)
QUOTE_RE = re.compile(r"[\"“']([^\"”']{8,})[\"”']")
SENTENCE_RE = re.compile(r"(?<=[.?!])\s+|\n+")


@dataclass
class RewriteStep:
    action: str
    reason: str
    instruction: str = ""
    passed: bool = False
    history: list[str] = field(default_factory=list)


def email_sentences(email: str) -> list[str]:
    return [item.strip() for item in SENTENCE_RE.split(email or "") if item.strip()]


def quoted_rejections(issues: list[str], email: str) -> list[str]:
    """Keep a rejection only when it quotes a sentence from the email, or names the draft's length."""
    sentences = email_sentences(email)
    kept: list[str] = []
    for issue in issues or []:
        text = str(issue or "").strip()
        if not text:
            continue
        quoted = [part for match in QUOTE_RE.findall(text) for part in match if part]
        if any(piece and piece in (email or "") for piece in quoted):
            kept.append(text)
            continue
        match = next((sentence for sentence in sentences if sentence and sentence in text), "")
        if match:
            kept.append(f"{text} '{match}'" if match not in text else text)
            continue
        if BRIEF_RE.search(text) and sentences:
            kept.append(f"{text} '{sentences[min(1, len(sentences) - 1)]}'")
            continue
    return kept


def rejection_reason(validation: Any, issues: list[str] | None = None) -> str:
    blocking = list(issues or getattr(validation, "blocking_issues", None) or [])
    if blocking:
        return " | ".join(blocking)
    failed = []
    for name in ("grounded", "brief", "on_business", "specific", "urgent", "style"):
        check = getattr(validation, name, None)
        verdict = str(getattr(check, "verdict", "") or "").lower()
        if verdict == "fail":
            evidence = str(getattr(check, "evidence", "") or getattr(check, "feedback", "") or name)
            failed.append(f"{name}: {evidence}")
    return " | ".join(failed) or "failed"


def timing_problem(reason: str, validation: Any = None) -> bool:
    if TIMING_RE.search(reason or ""):
        return True
    urgent = getattr(validation, "urgent", None) if validation is not None else None
    return str(getattr(urgent, "verdict", "") or "").lower() == "fail"


def next_rewrite_step(
    history: list[Any],
    reason: str,
    *,
    timing: bool,
    claim: str = "",
) -> RewriteStep:
    previous = []
    for item in history:
        previous.append(item.reason if isinstance(item, RewriteStep) else str(item))
    same_twice = bool(previous) and previous[-1] == reason
    changed = any(
        (item.action if isinstance(item, RewriteStep) else "") == "change_approach" for item in history
    )
    if same_twice and changed:
        if timing:
            return RewriteStep(
                "drop_timing",
                reason,
                f"Drop the why-now claim. {NO_DATED_REASON} Stop using {claim or 'that timing claim'}.",
            )
        return RewriteStep(
            "stop",
            reason,
            "The same rejection came back after a change of approach. Keep the best draft and show its failures.",
            passed=False,
        )
    if same_twice:
        target = claim or "that signal or claim"
        return RewriteStep(
            "change_approach",
            reason,
            f"Stop using {target}. The same rejection came back twice, so do not hook on it again.",
        )
    return RewriteStep("retry", reason, "")
