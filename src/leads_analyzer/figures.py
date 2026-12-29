"""
Checks the figures in an email against the pages they came from.

A real email said a price guide "puts projects at ₦7M–₦15M+". The guide starts at ₦1.5M, and that
was only its luxury level. The research note had said "top-tier", but the writer dropped it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from leads_analyzer.company_identity import lead_identity, website_host
from leads_analyzer.pages_read import PagesRead

MAX_PASSAGES = 40
MAX_PASSAGE = 320

_CURRENCY = r"(?:₦|NGN|N(?=\d)|\$|USD|£|GBP|€|EUR)"
_AMOUNT = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_SCALE = r"(?:\s?(?:k|m|bn|b|million|billion|thousand)\b)?"


def _one(n: int) -> str:
    return rf"(?P<cur{n}>{_CURRENCY})?\s?(?P<num{n}>{_AMOUNT})(?P<scale{n}>{_SCALE})"


FIGURE_RE = re.compile(
    rf"(?<![\w.,/-]){_one(1)}(?P<pct1>\s?(?:%|percent\b))?\+?"
    rf"(?:\s?(?:-|–|—|to)\s?{_one(2)}(?P<pct2>\s?(?:%|percent\b))?\+?)?(?!\d|[/.,]\d)",
    re.IGNORECASE,
)
SCALES = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9}
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
DATE_RE = re.compile(
    rf"\b\d{{4}}-\d{{2}}(?:-\d{{2}})?\b|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{MONTH}\b(?:,?\s+\d{{4}})?"
    rf"|\b{MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s+\d{{4}})?|\b{MONTH}\s+\d{{4}}\b|\b\d{{1,2}}/\d{{1,2}}/\d{{2,4}}\b|\b(?:19|20)\d{{2}}\b",
    re.IGNORECASE,
)
URL_RE = re.compile(r"https?://\S+")
# How long the call or the work would take is the sender's to say.
OURS_RE = re.compile(r"^\W?(?:minutes?|mins?|hours?|days?|weeks?)\b", re.IGNORECASE)

# What a figure covers. Dropping one of these changes what the figure means.
LEVELS = {
    "the top level": r"luxury|premium|high[- ]end|top[- ](?:tier|level|end|range)|upper (?:tier|end|level)|deluxe",
    "the middle level": r"mid[- ]?(?:range|tier|level|market)|middle (?:tier|level|range)|medium",
    "the entry level": r"entry[- ]level|basic|budget|economy|starter|lower (?:tier|end|level)",
}
LIMITS = {
    "a starting figure": (r"\b(?:from|starting (?:at|from)|starts? (?:at|from)|minimum(?: of)?|at least|upwards of)\s*$",
                          r"\bfrom\b|\bstart|\bminimum\b|\bat least\b|\bupwards\b|\bor more\b"),
    "a maximum": (r"\b(?:up to|maximum(?: of)?|at most|no more than|as (?:much|many|high) as)\s*$",
                  r"\bup to\b|\bmaximum\b|\bat most\b|\bno more than\b|\bas (?:much|many|high) as\b"),
}
ROUGH_RE = re.compile(r"\b(?:about|around|roughly|nearly|almost|over|more than|some|approximately|close to|just under)\s*$", re.IGNORECASE)


# How a shop page gives its own total: "Showing 24 of 40 results".
TOTAL_RE = re.compile(r"\bshowing\b[^.\n]{0,30}?(?<![\d,])(\d[\d,]*) (?:results|products|items)\b", re.IGNORECASE)
_WORDS = "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty"
NUMBERS = {word: at for at, word in enumerate(_WORDS.split(), 2)}
# How many things their shop lists. Someone's order, a minimum and our own plans aren't that.
LISTED_RE = re.compile(
    rf"\b(?P<count>{'|'.join(NUMBERS)}|\d[\d,]*)\b(?!\s*(?:\+|or (?:more|fewer)))"
    r"(?:[ -](?!or\b|to\b|of\b|and\b)[\w'’-]+){0,3}? "
    r"(?:selections|options|boxes|products|items|collections|hampers|gifts|bundles|sets|designs|styles|listings)\b",
    re.IGNORECASE,
)
THEIRS_RE = re.compile(r"\b(?:your|you|their|the) (?:[\w'’-]+ ){0,4}?(?:shop|store|page|site|website|catalogue|collection|range|list|offer|sell|stock|show)s?\b", re.IGNORECASE)
NOT_LISTED_RE = re.compile(
    r"\b(?:order(?:s|ed|ing)?|buy(?:s|ing)?|bought|need(?:s|ed)?|want(?:s|ed)?|pick(?:s|ed)?|choos(?:e|es|ing)|chose|select(?:s|ed)?|compar(?:e|es|ing)|combin(?:e|es|ing)|add(?:s|ed|ing)?|send(?:s|ing)?|sent|get(?:s|ting)?|request(?:s|ed)?|for every|at least|minimum|first|next|if|we|we'd|we’d|i'd|i’d|i'll|i’ll)\b[^,.;:]*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Figure:
    text: str
    values: tuple[float, ...]  # One number, or both ends of a range.
    money: bool
    percent: bool
    start: int
    end: int


def figures(text: str) -> list[Figure]:
    """The amounts, percentages and counts in a text. Dates and web addresses aren't figures."""
    plain = DATE_RE.sub(lambda found: "\x00" * len(found[0]), URL_RE.sub(lambda found: "\x00" * len(found[0]), text))
    found = []
    at = 0
    while match := FIGURE_RE.search(plain, at):
        scale = (match["scale2"] or "").strip().lower()
        first = _value(match["num1"], (match["scale1"] or "").strip().lower() or (scale if match["num2"] and _small(match) else ""))
        values = (first,) if match["num2"] is None else (first, _value(match["num2"], scale))
        end = match.end()
        if len(values) == 2 and values[0] >= values[1]:  # Two numbers side by side, not a range.
            values, end = values[:1], match.end("scale1")
        money = bool(match["cur1"] or (match["cur2"] and len(values) == 2))
        percent = bool(match["pct1"] or (match["pct2"] and len(values) == 2))
        found.append(Figure(plain[match.start() : end].strip(), values, money, percent, match.start(), end))
        at = max(end, match.start() + 1)
    return found


def _small(match: re.Match[str]) -> bool:
    """In "₦7–15M" the first number is in millions too."""
    return float(match["num1"].replace(",", "")) < float(match["num2"].replace(",", ""))


def _value(number: str, scale: str) -> float:
    return float(number.replace(",", "")) * SCALES.get(scale, 1)


def _same(one: Figure, other: Figure, rough: bool = False) -> bool:
    room = 0.06 if rough else 0.01
    return (
        len(one.values) == len(other.values)
        and one.percent == other.percent
        and all(abs(a - b) <= room * max(a, b) for a, b in zip(one.values, other.values, strict=True))
    )


def _counts(figure: Figure, after: str) -> bool:
    """Whether it's a claim about them. "Two options" and "a 20-minute call" aren't."""
    if OURS_RE.match(after.lstrip("- ")) and not (figure.money or figure.percent):
        return False
    return figure.money or figure.percent or max(figure.values) >= 10 or bool(re.match(r"-year\b", after))


def page_passages(report: str, recent_signals: str, lead: Any, seen: PagesRead) -> list[dict[str, str]]:
    """The pages' own words around each figure in the research, so a later step can compare them."""
    known = [
        item for line in f"{recent_signals}\n{report}".splitlines() for item in figures(line) if _counts(item, line[item.end :])
    ]
    home = website_host(lead_identity(lead)["company_website"])
    cited = {_page(url) for url in URL_RE.findall(f"{report}\n{recent_signals}")}
    passages: dict[tuple[str, str], None] = {}
    for address, text in seen:
        if not address or not (_page(address) in cited or (home and website_host(address) == home)):
            continue
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        spots = [at for at, line in enumerate(lines) if any(_same(item, one, True) for item in figures(line) for one in known)]
        if home and website_host(address) == home:
            spots = sorted({*spots, *(at for at, line in enumerate(lines) if TOTAL_RE.search(line))})
        # A price only makes sense beside the page's other prices.
        if any(item.money for at in spots for item in figures(lines[at])):
            prices = [at for at, line in enumerate(lines) if any(item.money for item in figures(line))]
            spots = sorted({*spots, *prices[:8]})
        for at in spots:
            passages.setdefault((address, _around(lines, at)))
    return [{"source": source, "text": text} for source, text in list(passages)[:MAX_PASSAGES]]


def _around(lines: Sequence[str], at: int) -> str:
    """A line with the short lines above it, which are often its heading."""
    before: list[str] = []
    for line in reversed(lines[max(0, at - 3) : at]):
        if len(line) > 90 or figures(line):
            break
        before.insert(0, line)
    line = lines[at]
    if len(line) > MAX_PASSAGE:
        first = figures(line)[0].start
        line = line[max(0, first - 120) : first + MAX_PASSAGE - 120]
    return " / ".join([*before, line])[-(MAX_PASSAGE + 200) :]


def _page(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", url.rstrip(".,;:)]>\"'").lower()).rstrip("/")


def passages_note(passages: Iterable[Mapping[str, str]] | None) -> str:
    """For the writer and the checker: what the pages say, in their own words."""
    lines = [f'- "{item["text"]}" ({item["source"]})' for item in passages or []]
    if not lines:
        return ""
    return (
        "THE PAGES' OWN WORDS FOR EACH FIGURE. These beat any summary in the report. When a figure "
        "covers one level, a starting price or a maximum, the email has to say so:\n" + "\n".join(lines)
    )


def figure_issues(email: str, passages: Sequence[Mapping[str, str]] | None, report: str = "", known: str = "") -> list[str]:
    """
    Figures no page gives, and ones that lost the words saying what they cover. `known` is what
    we supplied ourselves, such as the lead's details and our own services.
    """
    if passages is None:  # From before the pages' words were kept.
        return []
    ours = figures(known)
    texts = [(item["text"], figures(item["text"]), item["source"]) for item in passages]
    issues = []
    for sentence in re.split(r"(?<=[.?!])\s+(?=[A-Z“\"])|\n+", email):
        for figure in figures(sentence):
            if not _counts(figure, sentence[figure.end :]) or any(_same(figure, one, True) for one in ours):
                continue
            rough = bool(ROUGH_RE.search(sentence[: figure.start]))
            places = [(text, one, source) for text, all_, source in texts for one in all_ if _same(figure, one, rough)]
            places = places or [(t, one, source) for t, all_, source in texts for one in all_ if _ends(figure, one, rough)]
            if not places and len(figure.values) == 2 and _both_on_one_page(figure, texts):
                continue
            if not places:
                issues.append(
                    f"No page that was read gives '{figure.text}' ('{sentence.strip()}'). Use a figure from the pages, or leave it out."
                )
                continue
            if lost := _lost(sentence, figure, places, report):
                covers, text, source = lost
                issues.append(
                    f"'{figure.text}' in the email is only {covers} on the page, and the email doesn't say so ('{sentence.strip()}'). "
                    f'The page says: "{text}" ({source}). Say what the figure covers, or use the whole range.'
                )
    return list(dict.fromkeys(issues))


def count_issues(email: str, passages: Sequence[Mapping[str, str]] | None) -> list[str]:
    """
    A count of what their shop lists that isn't the shop's own total. A real email said "seven
    selections" about a shop that lists 40, because only part of the page had been read.
    """
    totals = {
        int(found[1].replace(",", "")): (found[0], item["source"])
        for item in passages or []
        for found in TOTAL_RE.finditer(item["text"])
    }
    if not totals:  # Nothing to compare it with.
        return []
    issues = []
    for sentence in re.split(r"(?<=[.?!])\s+|\n+", email):
        for found in LISTED_RE.finditer(sentence):
            count = found["count"].lower()
            number = NUMBERS.get(count) or int(count.replace(",", ""))
            before = sentence[: found.start()]
            if number in totals or not THEIRS_RE.search(sentence) or NOT_LISTED_RE.search(before):
                continue
            said = "; ".join(f'"{words}" ({source})' for words, source in totals.values())
            issues.append(
                f"'{found[0]}' isn't how many their shop lists ('{sentence.strip()}'). The page says: {said}. "
                "Use the page's own total, or leave the count out."
            )
    return list(dict.fromkeys(issues))


def _both_on_one_page(figure: Figure, texts: Sequence[tuple[str, list[Figure], str]]) -> bool:
    """A range made of two prices that one page gives apart."""
    ends = [Figure("", (value,), figure.money, figure.percent, 0, 0) for value in figure.values]
    return any(
        all(any(_same(end, one) or _ends(end, one, False) for _, all_, at in texts if at == source for one in all_) for end in ends)
        for source in {source for _, _, source in texts}
    )


def _ends(figure: Figure, one: Figure, rough: bool) -> bool:
    """One end of a range on the page, such as "from ₦1.5M" for "₦1.5M to ₦15M+"."""
    return len(figure.values) == 1 and any(
        _same(figure, Figure("", (value,), one.money, one.percent, 0, 0), rough) for value in one.values
    )


def _level(text: str, figure: Figure) -> str:
    """The level a figure belongs to: the closest one named before it, or straight after it."""
    near: list[tuple[int, str]] = []
    for name, words in LEVELS.items():
        for found in re.finditer(rf"\b(?:{words})\b", text, re.IGNORECASE):
            if re.search(r"\b(?:not|isn['’]t)\s*$", text[: found.start()], re.IGNORECASE):
                continue
            if found.end() <= figure.start:
                near.append((figure.start - found.end(), name))
            elif 0 <= found.start() - figure.end <= 40 and "/" not in text[figure.end : found.start()]:
                near.append((found.start() - figure.end, name))
    return min(near)[1] if near else ""


def _lost(
    sentence: str, figure: Figure, places: Sequence[tuple[str, Figure, str]], report: str
) -> tuple[str, str, str] | None:
    """What the figure covers, when every place that gives it says so and the email doesn't."""
    levels = [(_level(text, one), text, source) for text, one, source in places]
    if not any(level for level, _, _ in levels):
        # The research note can carry the level when the page gives it in a picture or a table.
        noted = [_level(line, one) for line in report.splitlines() for one in figures(line) if _same(figure, one)]
        levels = [(level, *levels[0][1:]) for level in noted] or levels
    if all(level for level, _, _ in levels) and not any(
        re.search(rf"\b(?:{LEVELS[level]})\b", sentence, re.IGNORECASE) for level, _, _ in levels
    ):
        return levels[0]
    for covers, (before, said) in LIMITS.items():
        limited = [p for p in places if len(p[1].values) == 1 and re.search(before, p[0][: p[1].start], re.IGNORECASE)]
        if len(limited) == len(places) and not re.search(said, sentence, re.IGNORECASE):
            return covers, limited[0][0], limited[0][2]
    return None
