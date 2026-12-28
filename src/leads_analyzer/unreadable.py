"""A page that wouldn't open says nothing about the company."""

from __future__ import annotations

import re
from typing import Any

from leads_analyzer.pages_read import PagesRead
from leads_analyzer.signal_recency import URL_RE

UNREADABLE_RE = re.compile(
    r"couldn't be opened|could not be opened|couldn['’]t be retrieved|could not be retrieved|"
    r"page wouldn't open|failed to (?:open|fetch|load)|unretrievable",
    re.IGNORECASE,
)
SOCIAL_BLOCK_RE = re.compile(r"instagram\.", re.IGNORECASE)


def _urls(text: str) -> list[str]:
    return [item.rstrip(".,;:)]}>\"'") for item in URL_RE.findall(text or "")]


def cites_unreadable(text: str, seen: PagesRead | None) -> bool:
    if UNREADABLE_RE.search(text or ""):
        return True
    if seen is None:
        return False
    return any(
        seen.open_failed(url) and not SOCIAL_BLOCK_RE.search(url) and not seen.confirmed_from_search(url, text)
        for url in _urls(text)
    )


def drop_unreadable_claims(report: str, seen: PagesRead | None) -> str:
    kept = []
    for line in (report or "").splitlines():
        if line.startswith("#") or not cites_unreadable(line, seen):
            kept.append(line)
    return "\n".join(kept) + ("\n" if (report or "").endswith("\n") else "")


def drop_unreadable_pains(profile: Any, seen: PagesRead | None) -> Any:
    lists = [getattr(profile, name, None) or [] for name in ("operational_pain_points", "strategic_pain_points")]
    wrong = [pain for pains in lists for pain in pains if cites_unreadable(str(getattr(pain, "description", pain)), seen)]
    if len(wrong) == sum(map(len, lists)):
        wrong = wrong[1:]
    for pains in lists:
        pains[:] = [pain for pain in pains if not any(pain is item for item in wrong)]
    for name in ("primary_trigger", "messaging_angle", "buyer_context"):
        text = str(getattr(profile, name, "") or "")
        if cites_unreadable(text, seen):
            sentences = [item for item in re.split(r"(?<=[.?!])\s+", text) if item.strip() and not cites_unreadable(item, seen)]
            setattr(profile, name, " ".join(sentences) or "None.")
    return profile


def mark_blocked_social(text: str, seen: PagesRead | None) -> str:
    """Instagram and similar sites can block the reader. Keep the item, undated, and say so."""
    if seen is None:
        return text
    fixed = []
    for line in (text or "").splitlines():
        urls = _urls(line)
        blocked = [url for url in urls if seen.open_failed(url) and SOCIAL_BLOCK_RE.search(url)]
        if blocked and "[instagram blocked the reader]" not in line.lower() and "blocked the reader" not in line.lower():
            line = re.sub(r"\s*\[date:[^\]]+\]", "", line, flags=re.IGNORECASE)
            if "[undated: not confirmed recent]" not in line.lower():
                line = f"{line.rstrip()} [undated: not confirmed recent]"
            host = "instagram" if "instagram" in blocked[0].lower() else "the site"
            line = f"{line} [{host} blocked the reader]"
        fixed.append(line)
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")
