"""
What the engine reads for itself after the agents finish their research.

The agents choose what to search for and what to open, so two runs of one company can
find different facts. These searches and pages are the same every time, and cost no AI calls.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

from datetime import date

from leads_analyzer.company_identity import company_name_tokens, lead_identity, mentions_lead_company, website_host
from leads_analyzer.page_tool import GuardedScrapeTool
from leads_analyzer.pages_read import PagesRead, pages
from leads_analyzer.search_tool import GuardedSerperTool
from leads_analyzer.pages_read import written_days
from leads_analyzer.signal_recency import (
    classify_period,
    distinctive_tokens,
    normalize_text,
    parse_as_of_period,
    utc_today,
)
from leads_analyzer.source_ownership import source_belongs

logger = logging.getLogger(__name__)

OPEN_FAILED_RE = re.compile(
    r"this page couldn't be opened|this address is a file|use another source",
    re.IGNORECASE,
)
GONE_REASONS = ("expired", "page wouldn't open", "not about them", "not found", "not supported", "date unclear")
READER_HEADING_RE = re.compile(r"^\s*The following text is scraped website content:\s*", re.IGNORECASE)
# What a site shows a program instead of the page: a robot check, a sign-in, or a note about scripts.
WALL_RE = re.compile(
    r"just a moment|checking your browser|verify(?:ing)? (?:that )?you(?:'re| are) (?:a )?(?:not a robot|human)"
    r"|are you (?:a robot|human)|unusual traffic|access (?:to this page )?(?:has been |is )?denied|captcha"
    r"|(?:enable|requires?|turn on) (?:java ?script|cookies)|java ?script is (?:disabled|not available|required)"
    r"|(?:log|sign) ?in to (?:continue|see|view)|\b(?:log|sign) ?in\b.{0,80}\bsign ?up\b",
    re.IGNORECASE | re.DOTALL,
)
MAX_WALL_TEXT = 1500  # A real page about someone else is longer, or has none of those words.
MIN_WALL_WORDS = 4  # Fewer words than this is an empty page with only a site name.
NOT_READ = "The site showed a robot check, a sign-in page or nothing at all, so this couldn't be checked."

MAX_ADVERT_PAGES = 10
MAX_SITE_PAGES = 7
MIN_PAGE_TEXT = 200  # A site drawn by scripts comes back almost empty.
JOB_RESULT_RE = re.compile(r"jobs?\b|vacanc|career|hiring|recruit", re.IGNORECASE)
# The pages where a company shows its proof, most useful first.
MAIN_PAGES = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"testimonial|review|success[- ]stor|what.{0,12}(?:client|customer)s?.{0,4}say",
        r"project|portfolio|gallery|case[- ]stud|our[- ]work\b|recent[- ]work",
        r"\babout|who[- ]we[- ]are|our[- ]story",
        r"services|what[- ]we[- ]do|solutions",
        r"pricing|\bprices?\b|\bplans\b",
        r"\bblog|\bnews\b|insights|articles|resources",
        r"\bteam\b|leadership|careers",
    )
]


def page_open_failed(text: str) -> tuple[bool, str]:
    """Whether the reader returned an error instead of the page."""
    raw = text or ""
    if OPEN_FAILED_RE.search(raw):
        return True, raw.strip()
    return False, ""


def page_text(text: str) -> str:
    """What the page itself says, without the heading the reader puts before it."""
    return READER_HEADING_RE.sub("", text or "").strip()


def not_really_read(text: str, address: str, lead: Any) -> bool:
    """
    Whether the reader got something other than the page, for a text that doesn't name the company.
    A blocked page says nothing about who the real one is about.
    """
    body = page_text(text)
    if len(body.split()) < MIN_WALL_WORDS:
        return True
    if len(body) <= MAX_WALL_TEXT and WALL_RE.search(body.replace("’", "'")):
        return True
    # An address with the company's own domain in it, such as a traffic or directory page, is about them.
    home = website_host(lead_identity(lead)["company_website"])
    return bool(home) and re.search(rf"(?<![\w.-]){re.escape(home)}(?![\w-])", urlsplit(address).path.lower()) is not None


def own_search_summary(seen: PagesRead = pages) -> dict[str, Any]:
    """Short structured record of the engine's own searches, for the run outputs."""
    queries = []
    for item in seen.search_log:
        queries.append(
            {
                "query": item.get("query", ""),
                "worked": bool(item.get("worked")),
                "result_count": len(item.get("results") or []),
                "results": list(item.get("results") or []),
                "opened": list(item.get("opened") or []),
                "failed_to_open": list(item.get("failed_to_open") or []),
                "rejected": list(item.get("rejected") or []),
            }
        )
    return {
        "queries": queries,
        "failed_opens": [{"url": url, "reason": reason} for url, reason in seen.failed_opens.items()],
    }


def read_by_code(lead: Any, seen: PagesRead = pages) -> list[str]:
    """Finds job adverts and reads the company's main pages. Returns what didn't work, in plain words."""
    problems: list[str] = []
    for read in (_read_adverts, _read_site):
        try:
            problems += read(lead, seen)
        except Exception:  # Extra reading, so the agents' research still counts without it.
            logger.exception("%s failed", read.__name__)
    failed = [query for query, worked in seen.searches if not worked]
    if failed and not problems:
        problems.append(f"{len(failed)} of {len(seen.searches)} web searches didn’t work, so some news may be missing.")
    summary = own_search_summary(seen)
    logger.info("Own searches: %s", summary)
    for item in seen.search_log:
        logger.info(
            "Own search %r worked=%s results=%s opened=%s failed=%s rejected=%s",
            item.get("query"),
            item.get("worked"),
            item.get("results"),
            item.get("opened"),
            item.get("failed_to_open"),
            item.get("rejected"),
        )
    return problems


def _open(addresses: Iterable[str], seen: PagesRead = pages) -> dict[str, list]:
    opened: list[str] = []
    failed: list[dict[str, str]] = []

    def one(address: str) -> None:
        try:
            text = GuardedScrapeTool()._run(website_url=address)
        except Exception as exc:  # Many job sites turn away programs.
            logger.info("Couldn't open %s: %s", address, exc)
            seen.fail_open(address, str(exc) or "page wouldn't open")
            failed.append({"url": address, "reason": "page wouldn't open"})
            return
        broke, reason = page_open_failed(str(text or ""))
        if broke:
            seen.fail_open(address, reason)
            failed.append({"url": address, "reason": "page wouldn't open"})
            logger.info("Couldn't open %s: %s", address, reason)
            return
        opened.append(address)

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(one, addresses))
    return {"opened": opened, "failed_to_open": failed}


def job_searches(lead: Any) -> list[str]:
    identity = lead_identity(lead)
    name = identity["company_name"].strip()
    parts = [part.strip() for part in identity.get("location", "").split(",") if part.strip()]
    place = re.sub(r"\s+(?:phase|zone|sector|block)\b.*$", "", parts[0], flags=re.IGNORECASE) if parts else ""
    return [f"{name} jobs", f"{name} job {place} apply".replace("  ", " "), f"{name} hiring sales marketing {place}".strip()]


def _read_adverts(lead: Any, seen: PagesRead) -> list[str]:
    identity = lead_identity(lead)
    if not company_name_tokens(identity["company_name"]):
        return []
    before = len(seen.searches)
    for query in job_searches(lead):
        GuardedSerperTool()._run(search_query=query)
    worked = [ok for _, ok in seen.searches[before:]]

    home = website_host(identity["company_website"])
    named: dict[str, bool] = {}
    for address, text in seen:
        host = website_host(address)
        if (
            address.startswith("http")
            and host != home
            and "/in/" not in address
            and JOB_RESULT_RE.search(f"{address} {text}")
            and mentions_lead_company(f"{text} {re.sub(r'[-_/]', ' ', address)}", identity)
            and not seen.opened(address)
        ):
            # An advert's own address or title names the company. A list of jobs only mentions it.
            title = re.sub(r"[-_/]", " ", f"{urlsplit(address).path} {text[:90]}")
            named[address] = named.get(address, False) or mentions_lead_company(title, identity)
    chosen = sorted(named, key=lambda address: not named[address])[:MAX_ADVERT_PAGES]
    opened = _open(chosen, seen)
    rejected = []
    for address, text in seen:
        host = website_host(address)
        if address.startswith("http") and host != home and address not in named and JOB_RESULT_RE.search(f"{address} {text}"):
            rejected.append({"url": address, "reason": "not about them"})
    if seen.search_log:
        seen.search_log[-1]["opened"] = opened["opened"]
        seen.search_log[-1]["failed_to_open"] = opened["failed_to_open"]
        seen.search_log[-1]["rejected"] = rejected
    if worked and not any(worked):
        return ["The search for job adverts didn’t work, so open roles may be missing."]
    return []


def _read_site(lead: Any, seen: PagesRead) -> list[str]:
    website = lead_identity(lead)["company_website"].strip()
    home = website_host(website)
    if not home:
        return []
    front = website if website.startswith("http") else f"https://{website}"
    front = f"{urlsplit(front).scheme}://{urlsplit(front).netloc}/"
    if not seen.opened(front):
        _open([front], seen)
    links = [
        (text, link)
        for _, _, outline in seen.site(website)
        for text, link in outline.links
        if website_host(link) == home and not re.search(r"\.(?:pdf|jpe?g|png|webp|gif|svg|mp4|zip)$", link, re.IGNORECASE)
    ]
    wanted: dict[str, None] = {}
    for page in MAIN_PAGES:
        found = [link for text, link in links if page.search(f"{text} {urlsplit(link).path}")]
        # The shortest address is the main page, not something inside it.
        for link in sorted(set(found), key=lambda link: (len(urlsplit(link).path), link))[:1]:
            wanted.setdefault(link)
    _open([link for link in wanted if not seen.opened(link)][:MAX_SITE_PAGES], seen)
    if not readable_site(website, seen):
        return ["Their website couldn’t be opened, so nobody checked what’s on it."]
    return []


def readable_site(website: str, seen: PagesRead) -> bool:
    return any(len(text) >= MIN_PAGE_TEXT for _, text, _ in seen.site(website))


def parse_recheck_links(lead: Any = None) -> list[dict[str, str]]:
    """Links to reopen on a rerun. Accepts the lead payload, a list, or RECHECK_LINKS."""
    import json
    import os

    raw = None
    if isinstance(lead, dict):
        raw = lead.get("recheck_links")
    elif lead is not None:
        raw = getattr(lead, "recheck_links", None)
    if raw in (None, "", []):
        env = os.environ.get("RECHECK_LINKS", "").strip()
        if env:
            try:
                raw = json.loads(env)
            except ValueError:
                raw = [item.strip() for item in env.split(",") if item.strip()]
    items: list[dict[str, str]] = []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = [raw]
    for item in raw or []:
        if isinstance(item, str) and item.strip():
            items.append({"url": item.strip(), "claim": "", "saved_date": ""})
        elif isinstance(item, dict) and str(item.get("url") or "").strip():
            items.append(
                {
                    "url": str(item.get("url")).strip(),
                    "claim": str(item.get("claim") or ""),
                    "saved_date": str(item.get("saved_date") or item.get("date") or ""),
                }
            )
    return items


def _live_read(url: str, seen: PagesRead) -> str:
    try:
        text = GuardedScrapeTool()._run(website_url=url)
    except Exception as exc:
        seen.fail_open(url, str(exc) or "page wouldn't open")
        return f"This page couldn't be opened. {exc}"
    broke, reason = page_open_failed(str(text or ""))
    if broke:
        seen.fail_open(url, reason)
    return str(text or "")


def _search_for(url: str) -> None:
    """Looks one address up. The search tool keeps what it finds."""
    GuardedSerperTool()._run(search_query=re.sub(r"^https?://(?:www\.)?", "", url).rstrip("/"))


def _judge(url: str, claim: str, text: str, lead: Any, as_of: date, seen: PagesRead) -> dict[str, str]:
    """Whether this text is about the company, supports the claim and gives it a recent date."""

    def gone(reason: str, detail: str) -> dict[str, str]:
        return {"url": url, "claim": claim, "reason": reason, "detail": detail}

    owned, _, _ = source_belongs([url], lead, seen)
    if not mentions_lead_company(text, lead_identity(lead)):
        if not_really_read(text, url, lead):
            return gone("page wouldn't open", NOT_READ)
        owned = False
    if not owned:
        return gone("not about them", "The page that loaded is not about this company.")
    fact = without_comment(claim)
    if fact and not page_supports_claim(fact, text, company_name=str((lead or {}).get("company_name") or "")):
        return gone("not supported", "We could not confirm this claim from the page.")
    span = story_span(text, fact, as_of)
    if not span:
        return gone("date unclear", "The story's own date could not be told from the page.")
    if classify_period(span, as_of) != "recent":
        return gone("expired", f"The page now dates this {span[0].isoformat()}, which is not within 12 months.")
    first, last = (day.isoformat() for day in span)
    return {
        "url": url,
        "claim": fact,
        "confirmed_date": first if first == last else f"{first} to {last}",
        "status": "kept",
    }


def recheck_earlier_links(
    links: list[Any],
    lead: Any,
    today: Any,
    *,
    pages: PagesRead = pages,
    reader: Any = None,
    searcher: Any = None,
) -> dict[str, Any]:
    """
    Reopen earlier news links live. Keep an item only when the page belongs to this company,
    still supports the claim, and is still recent by the date it gives now.
    A saved date is never reused.

    Some sites turn programs away. Then the search engine's own text for that same address is
    checked the same way, and the item is kept only if that passes too.
    """
    as_of = utc_today(date.fromisoformat(str(today)[:10]) if today else None)
    kept: list[dict[str, str]] = []
    gone: list[dict[str, str]] = []
    read = reader or (lambda url: _live_read(url, pages))
    look_up = searcher or (None if reader else _search_for)
    for item in parse_recheck_links({"recheck_links": links} if not isinstance(links, dict) else links):
        url, claim = item["url"], item.get("claim", "")
        text = str(read(url) or "")
        broke, reason = page_open_failed(text)
        failed = reason if broke else ("" if pages.opened(url) else pages.open_failed(url))
        if failed:
            missing = "404" in f"{text} {failed}"
            found = {
                "url": url,
                "claim": claim,
                "reason": "not found" if missing else "page wouldn't open",
                "detail": failed,
            }
        else:
            found = _judge(url, claim, page_text(text), lead, as_of, pages)
        if found.get("reason") == "page wouldn't open":
            found = _from_search(url, claim, lead, as_of, pages, look_up) or found
        (kept if found.get("status") == "kept" else gone).append(found)
    result = {"kept": kept, "gone": gone}
    logger.info("Rechecked earlier links: %s", result)
    return result


def _from_search(url: str, claim: str, lead: Any, as_of: date, seen: PagesRead, look_up: Any) -> dict[str, str] | None:
    """The item, when the search engine's text for this same address confirms all of it."""
    if not seen.found_at(url) and look_up:
        try:
            look_up(url)
        except Exception as exc:  # The page stays unchecked, as it was.
            logger.info("Couldn't look up %s: %s", url, exc)
    text = "\n".join(seen.found_at(url))
    found = _judge(url, claim, text, lead, as_of, seen) if text else {}
    if found.get("status") != "kept":
        return None
    seen.confirm_from_search(url, found["claim"])
    return {**found, "checked_from": "search result"}


REPORTING_RE = re.compile(
    r"^(?:confirm(?:s|ed|ing)?|announc(?:e|es|ed|ing|ement)|report(?:s|ed|ing)?|said|says)$",
    re.IGNORECASE,
)
ARTICLE_OR_PREP = {
    "a", "an", "the", "its", "their", "our", "his", "her", "this", "that",
    "in", "on", "at", "of", "for", "to", "from", "across", "by", "with", "into",
}
HELPER_WORDS = {
    "am", "is", "are", "was", "were", "be", "been", "being",
    "has", "have", "had", "having",
    "do", "does", "did",
    "will", "would", "shall", "should", "can", "could", "may", "might", "must",
}
PRONOUNS = {
    "i", "me", "my", "you", "your", "he", "him", "his",
    "she", "it", "we", "us", "they", "them",
    "who", "whom", "which",
}
PRE_ACTION_WORDS = {"also", "just", "already", "still", "then", "now", "later", "soon"}
CLAUSE_LINK = {"and", "or", "then"}
PLACE_BREAK = {"in", "on", "at", "from", "across"}
PAGE_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'-]*|[,;]")
FIGURE_RE = re.compile(
    r"[₦$€£]\s*\d[\d,.]*(?:\s*(?:m|bn|b|million|billion))?|\b\d{2,}\b",
    re.IGNORECASE,
)
NAME_RE = re.compile(r"\b([A-Z][A-Za-z'-]{2,})\b")
# "had approximately 515 website visits". A claim with an action, such as "has opened 12 shops", isn't one.
MEASURE_RE = re.compile(
    r"\b(?:had|has|have|having)\s+(?:(?:an?|estimated|approximately|about|around|roughly|nearly|almost|over|only|just|some)\s+)*"
    r"(?P<number>\d[\d,.]*)\s+(?P<thing>[A-Za-z][\w'-]*(?:\s+[A-Za-z][\w'-]*)?)",
    re.IGNORECASE,
)
NOT_COUNTED = ARTICLE_OR_PREP | HELPER_WORDS | {"and", "or", "during", "per", "each", "last", "every", "while", "as"}
COMMENT_RE = re.compile(
    r",\s+(?:which\s+)?(?:highlight|indicat|suggest|reflect|signal|signall|underlin|underscor|demonstrat|impl[yi])"
    r"(?:s|es|ing|ying|ies)\b.*$",
    re.IGNORECASE | re.DOTALL,
)
WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _page_forms(page: str) -> set[str]:
    words = set(normalize_text(page).split())
    return words | {_stem(word) for word in words}


def _company_tokens(company_name: str, claim: str) -> set[str]:
    found = {normalize_text(token) for token in WORD_RE.findall(company_name or "") if len(token) >= 3}
    if found:
        return found
    leading = []
    for raw in WORD_RE.findall(claim or ""):
        if raw[0].isupper():
            leading.append(normalize_text(raw))
            continue
        break
    return {token for token in leading if len(token) >= 3}


def _claim_names(claim: str, company: set[str]) -> list[str]:
    names = []
    for raw in NAME_RE.findall(claim or ""):
        plain = normalize_text(raw)
        if plain and plain not in company and _stem(plain) not in company:
            names.append(plain)
    return names


def _is_adverb(word: str) -> bool:
    plain = (word or "").lower()
    return len(plain) > 3 and plain.endswith("ly")


def _is_verb(word: str) -> bool:
    """Whether this word can be the claim action. Position picks it; spelling does not."""
    plain = (word or "").lower()
    if not plain or not WORD_RE.fullmatch(plain):
        return False
    if plain in HELPER_WORDS or plain in ARTICLE_OR_PREP or plain in PRONOUNS:
        return False
    if REPORTING_RE.match(plain):
        return False
    if _is_adverb(plain) or plain in PRE_ACTION_WORDS:
        return False
    return True


def _consonant_shape(word: str) -> str:
    return re.sub(r"[aeiou]", "", word or "")


def _one_vowel_apart(left: str, right: str) -> bool:
    if len(left) != len(right):
        return False
    diffs = [(first, second) for first, second in zip(left, right) if first != second]
    if len(diffs) != 1:
        return False
    first, second = diffs[0]
    return first in "aeiou" and second in "aeiou"


def _same_action(left: str, right: str) -> bool:
    """Match an action across tense, including regular endings and vowel-change past forms."""
    first, second = (left or "").lower(), (right or "").lower()
    if not first or not second:
        return False
    first_stem, second_stem = _stem(first), _stem(second)
    if first == second or first_stem == second_stem or first_stem == second or first == second_stem:
        return True
    # Short vowel-change pairs such as win/won. Longer regular forms already match by stem,
    # so a word like "fired" is not compared with a function word that only shares consonants.
    if max(len(first), len(second)) > 4:
        return False
    if (
        len(first_stem) == 3
        and len(second_stem) == 3
        and first_stem != second_stem
        and _consonant_shape(first_stem)
        and _consonant_shape(first_stem) == _consonant_shape(second_stem)
        and _one_vowel_apart(first_stem, second_stem)
        and ("i" in first_stem or "i" in second_stem)
    ):
        return True
    return False


def _page_action_words(page: str, company: set[str]) -> set[str]:
    """Words used as actions on the page, not every word that happens to appear."""
    found: set[str] = set()
    for sentence in re.split(r"(?<=[.?!])\s+|\n+| / ", page or ""):
        expect_action = False
        for raw in PAGE_TOKEN_RE.findall(sentence):
            if raw in {",", ";"}:
                expect_action = True
                continue
            plain = raw.lower()
            if plain in company or plain in PRONOUNS or plain in CLAUSE_LINK:
                expect_action = True
                continue
            if (
                plain in HELPER_WORDS
                or REPORTING_RE.match(plain)
                or _is_adverb(plain)
                or plain in PRE_ACTION_WORDS
            ):
                if expect_action or plain in HELPER_WORDS or REPORTING_RE.match(plain):
                    expect_action = True
                continue
            if plain in ARTICLE_OR_PREP:
                continue
            if expect_action:
                found.add(plain)
                expect_action = False
                continue
            if re.search(r"(?:ing|ed)$", plain):
                found.add(plain)
    return found


def _action_on_page(action: str, page: str, company: set[str] | None = None) -> bool:
    return any(_same_action(action, raw) for raw in _page_action_words(page, company or set()))


def _object_words(words: list[str], company: set[str]) -> list[str]:
    phrase: list[str] = []
    for raw in words:
        plain = raw.lower()
        if plain in PLACE_BREAK:
            break
        if (
            plain in ARTICLE_OR_PREP
            or plain in HELPER_WORDS
            or plain in PRONOUNS
            or plain in company
            or _is_adverb(plain)
        ):
            continue
        if REPORTING_RE.match(plain):
            continue
        phrase.append(plain)
    return phrase


def _action_and_object(claim: str, company: set[str]) -> tuple[str, str] | None:
    words = WORD_RE.findall(claim or "")
    action = ""
    action_at = -1
    for index, raw in enumerate(words):
        plain = raw.lower()
        if plain in company:
            continue
        if _is_verb(plain):
            action = plain
            action_at = index
            break
    if not action:
        return None
    phrase = _object_words(words[action_at + 1 :], company)
    if not phrase:
        phrase = _object_words(words[:action_at], company)
    if not phrase:
        return None
    return action, phrase[-1]


def without_comment(claim: str) -> str:
    """The fact in a claim, without what the agent made of it: "..., highlighting a lack of growth"."""
    return COMMENT_RE.sub("", (claim or "").strip()).strip()


def _measure_on_page(claim: str, page: str) -> bool | None:
    """
    For "had about 515 website visits", whether the page gives that number for that thing.
    None when the claim isn't about a number the company has.
    """
    found = MEASURE_RE.search(claim or "")
    if not found:
        return None
    counted = [word for word in found["thing"].lower().split() if word not in NOT_COUNTED]
    if not counted:
        return False
    # Only words that describe the thing may come between, so "40 staff and 12 shops" isn't 40 shops.
    between = rf"(?:\s+(?!(?:{'|'.join(sorted(NOT_COUNTED))})\b)[A-Za-z][\w'-]*){{0,2}}"
    number = re.escape(found["number"].rstrip(".,"))
    thing = re.escape(_stem(counted[-1]))
    return re.search(rf"(?<![\d.,]){number}{between}\s+{thing}(?:s|es|ing|ed)?\b", page or "", re.IGNORECASE) is not None


def page_supports_claim(claim: str, page: str, company_name: str = "") -> bool:
    """Whether the opened page actually supports the saved claim."""
    haystack = normalize_text(page)
    page_forms = _page_forms(page)
    figures = {normalize_text(item) for item in FIGURE_RE.findall(claim or "")}
    if figures and not all(
        figure in haystack or figure.replace(" ", "") in haystack.replace(" ", "") for figure in figures
    ):
        return False
    company = _company_tokens(company_name, claim)
    names = _claim_names(claim, company)
    if names and not any(name in page_forms or _stem(name) in page_forms for name in names):
        return False
    measured = _measure_on_page(claim, page)
    if measured is not None:
        return measured
    parsed = _action_and_object(claim, company)
    if not parsed:
        # No action or object we can check, so we cannot confirm the claim.
        wanted = distinctive_tokens(claim)
        if not wanted and not figures:
            return bool((claim or "").strip()) and normalize_text(claim) in haystack
        return False
    action, thing = parsed
    if not _action_on_page(action, page, company):
        return False
    if thing not in page_forms and _stem(thing) not in page_forms:
        return False
    return True


def story_span(text: str, claim: str, today: date) -> tuple[date, date] | None:
    """The date of the story itself, not a header, footer, or the day the page was viewed."""
    body = _without_chrome(text, today)
    passage = _claim_passage(body, claim) or body
    days = {day for _, found in written_days(passage, today) for day in found if day != today}
    if len(days) == 1:
        day = next(iter(days))
        return day, day
    if len(days) > 1:
        return None
    span = parse_as_of_period(passage)
    if span and span[0] != today:
        return span
    return None


def merge_rechecked_signals(existing: str, kept: list[dict[str, str]]) -> str:
    """Add kept recheck lines, skipping any URL or claim already present."""
    lines = [line for line in (existing or "").splitlines() if line.strip()]
    seen = " ".join(lines).lower()
    for item in kept or []:
        url = str(item.get("url") or "")
        claim = str(item.get("claim") or "Earlier news")
        date_ = str(item.get("confirmed_date") or "")
        if not url or not date_:
            continue
        if url.lower() in seen or claim.lower() in seen:
            continue
        line = f"- {claim} [date: {date_}] [source: {url}]"
        lines.append(line)
        seen += " " + line.lower()
    return "\n".join(lines)


def _without_chrome(text: str, today: date) -> str:
    cleaned = text or ""
    cleaned = re.sub(
        rf"\b(?:today is|as of)\s+\d{{1,2}}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+(?:19|20)\d{{2}}\b\.?",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    lines = []
    for line in cleaned.splitlines() or [cleaned]:
        plain = line.strip()
        if re.fullmatch(rf"{today.day}\s+{today:%B}\s+{today.year}\.?", plain, re.IGNORECASE):
            continue
        lines.append(line)
    return "\n".join(lines)


def _claim_passage(text: str, claim: str) -> str:
    tokens = distinctive_tokens(claim)
    if not tokens:
        return text
    sentences = [item.strip() for item in re.split(r"(?<=[.?!])\s+|\n+| / ", text or "") if item.strip()]
    hits = [sentence for sentence in sentences if tokens & set(normalize_text(sentence).split())]
    if not hits:
        return ""
    found = []
    for index, sentence in enumerate(sentences):
        if sentence not in hits or _related_line(sentence):
            continue
        found.append(sentence)
        nxt = sentences[index + 1] if index + 1 < len(sentences) else ""
        # A date or published line can date this story. A related story cannot.
        if nxt and not _related_line(nxt) and (
            re.search(r"\b(?:published|posted|dated)\b", nxt, re.IGNORECASE) or _date_only(nxt)
        ):
            found.append(nxt)
    return " ".join(dict.fromkeys(found))


def _related_line(sentence: str) -> bool:
    return bool(re.match(r"^\W*(?:related|other stories|more from|see also)\b", sentence or "", re.IGNORECASE))


def _date_only(sentence: str) -> bool:
    plain = re.sub(r"[^\w\s]", " ", sentence or "")
    plain = re.sub(r"\s+", " ", plain).strip()
    return bool(plain) and bool(parse_as_of_period(sentence)) and len(plain.split()) <= 4

