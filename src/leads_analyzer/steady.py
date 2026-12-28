"""
Keeps a rerun's results the same until something that matters has changed.

The agents word and score things a little differently every time. Left alone, one company got
five offers in six runs from the same facts. So a rerun compares what research found with the
last run. With nothing new, the last score, pains, ranking and offer stand. With something new,
only what it touches is worked out again.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

from leads_analyzer.company_identity import company_name_tokens, lead_identity, website_host
from leads_analyzer.crews.pain_points_crew.pain_points_crew import (
    BuyerPainProfile,
    PainPoint,
    StrategicPainPoint,
)
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import PainScores, ScoredPain
from leads_analyzer.crews.qualification_crew.qualification_crew import LeadScore
from leads_analyzer.events import Step
from leads_analyzer.signal_recency import URL_RE, normalize_text, parse_as_of_period

# The steps whose results depend only on the research, the lead, the catalogue and our own rules.
STEADY_STEPS: tuple[Step, ...] = ("qualify", "pains", "rank", "match")
MAX_NEW_PAINS = 2
MAX_KNOWN = 20
UNOPENED = "page wouldn't open"
SAME_NEWS_DAYS = 45  # The same news on another site, or a job advert put up again.

_HERE = Path(__file__).parent
_LEAD_FIELDS = (
    "company_name", "company_website", "contact_name", "contact_title", "industry",
    "location", "employee_count", "annual_revenue", "funding_stage", "notes",
)
# The facts the score and pains lean on. Wording and small gaps in them aren't changes.
_FACTS = {
    "Employees": r"company size|employee count|employees|headcount",
    "Revenue": r"(?:annual )?revenue(?: range)?",
    "Funding": r"(?:total )?funding(?: stage| status| raised)?",
}
_UNKNOWN_RE = re.compile(
    r"not (?:found|known|disclosed|available|stated|public)|unknown|undisclosed|could not|couldn't|unfunded|no (?:external )?funding"
    r"|bootstrapped|n/a|^$",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"\s*\[[^\]]*\]")
_NUMBER_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k|m|bn|b|thousand|million|billion)?\b", re.IGNORECASE)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
_COMMON = {"with", "that", "this", "from", "their", "they", "have", "been", "were", "which", "into", "compan", "more", "than", "likely"}


# ── What research found, in a form that can be compared ──────────────


def _digest(*parts: Any) -> str:
    return hashlib.sha256("\n".join(str(part) for part in parts).encode()).hexdigest()[:16]


def rules_version() -> str:
    """Changes when we change how leads are judged, so an old result never hides a fix."""
    files = [_HERE / name for name in ("steady.py", "lead_pain.py", "pipeline_logic.py")]
    for crew in ("qualification", "pain_points", "pain_rating", "service_matching"):
        folder = _HERE / "crews" / f"{crew}_crew"
        files += [*folder.glob("*.py"), *folder.glob("config/*.yaml")]
    return _digest(*(path.read_text(encoding="utf-8") for path in sorted(files)))


def _address(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", url.strip().lower()).rstrip("/.")


def _plain(line: str) -> str:
    return _TAG_RE.sub("", line).strip(" -*.")


def dated_news(signals: str) -> list[dict[str, str]]:
    """The recent, dated news in research: its page, what it says and when."""
    found = []
    for line in (signals or "").splitlines():
        if "[recent:" not in line or "[not this company" in line:
            continue
        span, urls = parse_as_of_period(line), URL_RE.findall(line)
        if span and urls:
            found.append({"url": urls[0].rstrip(".,;)]"), "claim": _plain(line), "date": span[0].isoformat()})
    return found


def _known_facts(report: str) -> dict[str, str]:
    found = {}
    for name, pattern in _FACTS.items():
        line = re.search(rf"^[\s\-*]*(?:{pattern})[\s*]*:[\s*]*(.+)$", report or "", re.IGNORECASE | re.MULTILINE)
        if line and "[source:" in line[1] and "[unverified" not in line[1] and not _UNKNOWN_RE.search(value := _plain(line[1])):
            found[name] = value
    return found


def basis(report: str, signals: str, lead: Mapping[str, Any], catalogue: str) -> dict[str, Any]:
    """Everything the score, pains, ranking and offer rest on."""
    return {
        "rules": rules_version(),
        "lead": _digest(*(normalize_text(str(lead.get(name) or "")) for name in _LEAD_FIELDS)),
        "catalogue": _digest(catalogue),
        "news": dated_news(signals),
        "facts": _known_facts(report),
    }


# ── Comparing two runs ───────────────────────────────────────────────


def _words(text: str, ignore: Iterable[str] = ()) -> set[str]:
    skip = _COMMON | {word[:6] for word in ignore}
    return {word[:6] for word in re.findall(r"[^\W\d_]{4,}", (text or "").lower())} - skip


def _figures(text: str) -> set[str]:
    """Numbers in a claim, without years."""
    return {item for item in re.findall(r"\d[\d,.]*\d|\d", text or "") if not re.fullmatch(r"(?:19|20)\d{2}", item)}


def _names(text: str) -> set[str]:
    """Words with a capital inside a sentence, such as a place, a person or a product."""
    return {word[:6].lower() for word in re.findall(r"(?<=[a-z,&] )[A-Z][\w'’-]{3,}", text or "")}


def same_news(one: Mapping[str, str], other: Mapping[str, str], company: str = "") -> bool:
    if _address(one["url"]) == _address(other["url"]) and one["date"][:7] == other["date"][:7]:
        return True
    return _same_claim(one["claim"], other["claim"], company) and (
        abs((date.fromisoformat(one["date"]) - date.fromisoformat(other["date"])).days) <= SAME_NEWS_DAYS
    )


def _same_claim(one: str, other: str, company: str = "") -> bool:
    ignore = company_name_tokens(company)
    mine, theirs = _words(one, ignore), _words(other, ignore)
    a, b = _figures(one), _figures(other)
    if a and b and not a & b:
        return False
    own = {word[:6] for word in ignore}
    if _names(one) - theirs - own and _names(other) - mine - own:
        return False  # "Opened in Yaba" isn't "Opened in Ikoyi".
    shared = len(mine & theirs)
    return shared >= 3 and shared >= 0.7 * min(len(mine), len(theirs))


def _range(value: str) -> tuple[float, float] | None:
    numbers = [
        float(number.replace(",", "")) * _SCALE.get(unit.lower(), 1)
        for number, unit in _NUMBER_RE.findall(value)
        if not re.fullmatch(r"(?:19|20)\d{2}", number)
    ]
    return (min(numbers), max(numbers)) if numbers else None


def _same_fact(one: str, other: str) -> bool:
    """ "11-50 employees" and "13" agree. "13" and "120" don't."""
    mine, theirs = _range(one), _range(other)
    if mine and theirs:
        return mine[0] <= theirs[1] and theirs[0] <= mine[1]
    a, b = set(normalize_text(one).split()), set(normalize_text(other).split())
    return a <= b or b <= a


def compare(before: Mapping[str, Any] | None, now: Mapping[str, Any], recheck: Mapping[str, Any], company: str) -> dict[str, Any]:
    """
    What's different from the last run: `first`, `rules`, `same` or `changed`.

    News that simply wasn't found this time isn't a change, because searches vary. News whose
    page was opened again and couldn't be confirmed is. `back` is the part of `new` that an
    earlier run already knew.
    """
    nothing: dict[str, Any] = {"new": [], "back": [], "gone": [], "facts": []}
    if not before:
        return {"state": "first", **nothing}
    if any(before.get(name) != now[name] for name in ("rules", "lead", "catalogue")):
        return {"state": "rules", **nothing}
    old, new = before.get("news") or [], now["news"]
    missing = [item for item in old if not any(same_news(item, other, company) for other in new)]
    failed = {_address(str(item.get("url") or "")) for item in recheck.get("gone") or []}
    facts = [
        f"{name}: {value}" + (f" (it was {was})" if (was := (before.get("facts") or {}).get(name)) else "")
        for name, value in now["facts"].items()
        if name not in (before.get("facts") or {}) or not _same_fact(before["facts"][name], value)
    ]
    added = [item for item in new if not any(same_news(item, other, company) for other in old)]
    changed = bool(added or facts or any(_address(item["url"]) in failed for item in missing))
    if not changed:
        return {"state": "same", **nothing}
    known = before.get("known") or []
    back = [item for item in added if any(_known_already(item, other, company) for other in known)]
    return {"state": "changed", "new": added, "back": back, "gone": missing, "facts": facts}


def _known_already(item: Mapping[str, str], other: Mapping[str, str], company: str) -> bool:
    if other.get("date"):
        return same_news(item, other, company)
    return _address(item["url"]) == _address(other["url"]) and _same_claim(item["claim"], other["claim"], company)


def still_known(
    before: Mapping[str, Any] | None, now: dict[str, Any], recheck: Mapping[str, Any], company: str
) -> dict[str, Any]:
    """
    Remembers news from earlier runs that this one couldn't open or didn't find, so it isn't
    called new when it comes back. News that turned out wrong is forgotten.
    """
    wrong = [item for item in recheck.get("gone") or [] if item.get("reason") != UNOPENED]
    unopened = [
        {"url": str(item.get("url") or ""), "claim": _plain(str(item.get("claim") or ""))}
        for item in recheck.get("gone") or []
        if item.get("reason") == UNOPENED
    ]
    known: list[dict[str, str]] = []
    for item in [*((before or {}).get("news") or []), *((before or {}).get("known") or []), *unopened]:
        if any(_address(item["url"]) == _address(str(bad.get("url") or "")) for bad in wrong):
            continue
        if any(_known_already(other, item, company) for other in now["news"]):
            continue
        if not any(_address(item["url"]) == _address(kept["url"]) and item["claim"] == kept["claim"] for kept in known):
            known.append(dict(item))
    return {**now, "known": known[:MAX_KNOWN]}


def carry_facts(before: Mapping[str, Any] | None, now: dict[str, Any]) -> dict[str, Any]:
    """A fact that wasn't found this time is still known, or finding it again would look new."""
    return {**now, "facts": {**((before or {}).get("facts") or {}), **now["facts"]}}


def usable(previous: Mapping[Step, Mapping[str, Any]] | None) -> dict[Step, Mapping[str, Any]]:
    """The last run's results up to the first step it didn't finish."""
    found: dict[Step, Mapping[str, Any]] = {}
    for step in ("research", *STEADY_STEPS):
        if not (data := (previous or {}).get(step)):
            break
        found[step] = data
    return found


def drop_disproved(text: str, recheck: Mapping[str, Any], lead: Any) -> str:
    """
    Research without news that was opened again and turned out wrong. The agents can find the
    same story again, and it would come and go from one run to the next.
    """
    home = website_host(lead_identity(lead)["company_website"])
    company = str((lead or {}).get("company_name") or "")
    wrong = [
        item
        for item in recheck.get("gone") or []
        if item.get("reason") in ("not about them", "not supported", "expired", "not found")
    ]

    def disproved(line: str) -> bool:
        cited = {_address(url.rstrip(".,;)]")) for url in URL_RE.findall(line)}
        return any(
            _address(item["url"]) in cited
            and (
                (item["reason"] == "not about them" and website_host(item["url"]) != home)
                or _same_claim(_plain(line), str(item.get("claim") or ""), company)
            )
            for item in wrong
        )

    kept = [line for line in (text or "").splitlines() if line.startswith("#") or not disproved(line)]
    return "\n".join(kept) + ("\n" if (text or "").endswith("\n") else "")


# ── Working out only what changed ────────────────────────────────────


def _bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items) or "- Nothing"


def _change_note(compared: Mapping[str, Any]) -> str:
    return (
        "WHAT CHANGED SINCE\n"
        f"New news:\n{_bullets(item['claim'] for item in compared['new'])}\n"
        f"News we could no longer confirm, so don't use it:\n{_bullets(item['claim'] for item in compared['gone'])}\n"
        f"New or corrected facts:\n{_bullets(compared['facts'])}"
    )


def score_note(previous: Mapping[str, Any], compared: Mapping[str, Any]) -> str:
    names = [name for name in LeadScore.model_fields if isinstance(previous.get(name), Mapping)]
    scores = _bullets(f"{name}: {previous[name]['score']} of 20. {previous[name]['rationale']}" for name in names)
    return (
        "This lead was scored before. Start from each earlier score. Move one only when something under WHAT CHANGED "
        f"bears on it, and say what in the rationale.\n{scores}\n\n{_change_note(compared)}"
    )


def pains_note(previous: Mapping[str, Any], compared: Mapping[str, Any]) -> str:
    pains = [*(previous.get("operational_pain_points") or []), *(previous.get("strategic_pain_points") or [])]
    return (
        "These pains were found before. Copy each one word for word, unless something under WHAT CHANGED shows it's no "
        "longer true or makes it more specific. Add a pain only when it comes from something new there.\n"
        f"{_bullets(pain['description'] for pain in pains)}\n\n{_change_note(compared)}"
    )


def settle_score(score: LeadScore, previous: Mapping[str, Any], compared: Mapping[str, Any], same_contact: bool) -> LeadScore:
    """News doesn't change who the contact is, or what kind of company it is."""
    earlier = LeadScore.model_validate(previous)
    if same_contact:
        score.decision_maker_access = earlier.decision_maker_access
    if not compared["facts"]:
        score.icp_fit = earlier.icp_fit
    return LeadScore.model_validate(score.model_dump())


def _rests_on(pain: Any, news: Sequence[Mapping[str, str]], company: str, least: int = 3) -> bool:
    """Whether a pain comes from this news: it cites the page, or shares its particular words."""
    said = " ".join(str(getattr(pain, name, "") or "") for name in ("description", "consequence", "driver", "source_signal"))
    ignore = company_name_tokens(company)
    words, cited = _words(said, ignore), {_address(url.rstrip(".,;)]")) for url in URL_RE.findall(said)}
    return any(_address(item["url"]) in cited or len(words & _words(item["claim"], ignore)) >= least for item in news)


def _number(pain: Any) -> int:
    found = re.fullmatch(r"pain_(\d+)", pain.id or "")
    return int(found[1]) if found else 0


def settle_pains(profile: BuyerPainProfile, previous: Mapping[str, Any], compared: Mapping[str, Any], company: str) -> set[str]:
    """
    Puts the last run's pains back as they were, unless the news changed them. Changes `profile`,
    gives every pain its id, and returns the ids of the ones that are exactly as before.
    """
    earlier = BuyerPainProfile.model_validate(previous)
    old = [*earlier.operational_pain_points, *earlier.strategic_pain_points]
    fresh = [*profile.operational_pain_points, *profile.strategic_pain_points]
    kept: list[Any] = []
    settled: set[str] = set()
    for pain in old:
        words = _words(pain.description)
        again = max(fresh, key=lambda item: len(words & _words(item.description)), default=None)
        if again is not None:
            theirs = _words(again.description)
            shared = len(words & theirs)
            if shared < 5 or shared < min(len(words), len(theirs)) / 2:  # The rule merge_repeated_pains uses.
                again = None
        if again is not None:
            fresh = [item for item in fresh if item is not again]
        if _rests_on(pain, compared["gone"], company):
            continue
        if _rests_on(pain, compared["new"], company):
            # The news is about this one, so the agents' new view of it counts, even that it's over.
            if again is not None:
                again.id = pain.id
                kept.append(again)
            continue
        kept.append(pain)
        settled.add(pain.id)
    last = max(map(_number, old), default=0)
    added = [pain for pain in fresh if compared["facts"] or _rests_on(pain, compared["new"], company, least=2)]
    for number, pain in enumerate(added[:MAX_NEW_PAINS], last + 1):
        pain.id = f"pain_{number}"
        kept.append(pain)
    if not kept:
        # Every earlier pain rested on news that's gone, so this is a new start.
        kept = [*profile.operational_pain_points, *profile.strategic_pain_points]
        for number, pain in enumerate(kept, last + 1):
            pain.id = f"pain_{number}"
    profile.operational_pain_points = [pain for pain in kept if isinstance(pain, PainPoint)]
    profile.strategic_pain_points = [pain for pain in kept if isinstance(pain, StrategicPainPoint)]
    return settled


def settle_scores(scores: PainScores, previous: Mapping[str, Any], settled: set[str]) -> PainScores:
    """A pain that hasn't changed keeps the scores it had."""
    earlier = {pain.id: pain for item in previous.get("scores") or [] if (pain := ScoredPain.model_validate(item)).id in settled}
    pains = [earlier.pop(pain.id, pain) for pain in scores.pains]
    return PainScores(pains=[*pains, *earlier.values()], strategic_note=scores.strategic_note)
