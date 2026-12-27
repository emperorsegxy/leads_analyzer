"""Decide whether a cited source belongs to the lead, using only the source."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from leads_analyzer.company_identity import (
    COUNTRY_ENDINGS,
    LEGAL_SUFFIXES,
    PLACE_OR_COMMON,
    company_name_tokens,
    lead_identity,
    website_host,
)

OWNED_RE = re.compile(r"\[owned:[^\]]+\]", re.IGNORECASE)
HANDLE_RE = re.compile(r"(?<!\w)@([A-Za-z0-9._]{2,40})")
SOCIAL_HOST_RE = re.compile(
    r"(?:^|\.)(?:instagram|facebook|fb|twitter|x|linkedin|tiktok|youtube|social)\.",
    re.IGNORECASE,
)
SOCIAL_PATH_RE = re.compile(
    r"^/(@?[\w.]+)/(?:p|posts|status|reel|reels|videos?|photo)/",
    re.IGNORECASE,
)
JOB_RE = re.compile(r"\b(?:jobs?|vacanc\w+|careers?|hiring|recruit\w*|apply)\b", re.IGNORECASE)
DIRECTORY_RE = re.compile(r"\b(?:director(?:y|ies)|listing|listed|profile)\b", re.IGNORECASE)
PROFILE_HOST_RE = re.compile(r"(?:^|\.)(?:similarweb|tracxn)\.", re.IGNORECASE)
SKIP_ACCOUNTS = {"p", "posts", "status", "reel", "reels", "watch", "share", "company", "in", "jobs", "job"}
NAME_JOIN_RE = re.compile(r"[^a-z0-9]+")
# Words that often follow a company name in a sentence. They are not a longer company name.
AFTER_NAME = {
    "a", "an", "the", "and", "of", "in", "on", "at", "to", "for", "from", "with", "by", "as",
    "is", "are", "was", "were", "has", "have", "had", "will", "can", "may",
    "wins", "won", "cuts", "cut", "buys", "bought", "opens", "opened", "holds", "held",
    "sells", "sold", "makes", "made", "posted", "posts", "hiring", "hires", "hired",
    "launches", "launched", "lists", "listed", "received", "said", "says",
    "grand", "new", "our", "their", "its", "this", "that",
    "builds", "build", "makes", "make", "runs", "run", "offers", "offer",
    "provides", "develops", "operates", "serves", "based", "located",
    "founded", "started", "began", "helps", "works", "work",
}


def owned_tag(rule: str, page: str) -> str:
    return f"[owned: {rule} on {page}]"


def _plain(text: str) -> str:
    return NAME_JOIN_RE.sub(" ", (text or "").lower()).strip()


def _core_tokens(company_name: str) -> list[str]:
    tokens = company_name_tokens(company_name)
    while tokens and tokens[-1] in LEGAL_SUFFIXES:
        tokens.pop()
    return tokens


JOB_AFTER = {
    "sales", "officer", "manager", "executive", "associate", "supervisor", "assistant",
    "director", "engineer", "developer", "analyst", "coordinator", "specialist",
    "lead", "conversion", "hybrid", "jobs", "job", "careers", "hiring", "vacancy",
    "site", "store", "team", "office",
}


def names_company(text: str, company_name: str) -> bool:
    """True when the text uses the company's name, including Co/Company, not just shared words."""
    core = _core_tokens(company_name)
    if not core:
        return False
    haystack = f" {_plain(text)} "
    phrase = " ".join(core)
    start = 0
    followers = (
        AFTER_NAME | PLACE_OR_COMMON | JOB_AFTER | set(COUNTRY_ENDINGS.values())
        | {"nigeria", "kenya", "ghana", "lagos", "lekki"}
    )
    while True:
        at = haystack.find(f" {phrase} ", start)
        if at < 0:
            return False
        rest = haystack[at + len(phrase) + 2 :].split()
        after = rest[0] if rest else ""
        if after in LEGAL_SUFFIXES:
            return True
        # "Harbour Gift Baskets" is a different company. A job title or place after the name is not.
        # "Harbour Gift Baskets" is a different company, even in lower case.
        if after and after not in followers and after.isalpha() and len(after) > 2:
            start = at + 1
            continue
        return True


def _handles_in(text: str) -> set[str]:
    found = {item.lower().lstrip("@") for item in HANDLE_RE.findall(text or "")}
    for match in re.finditer(r"https?://[^\s\]\)>\"']+", text or "", re.IGNORECASE):
        account = posting_account(match.group(0))
        if account:
            found.add(account)
    return {item for item in found if item and item not in SKIP_ACCOUNTS}


def posting_account(address: str) -> str:
    """The account that published a social post, when the address shows it."""
    raw = (address or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    parts = urlsplit(raw)
    host = parts.netloc.lower()
    path = parts.path or ""
    social = bool(SOCIAL_HOST_RE.search(host) or SOCIAL_PATH_RE.search(path))
    if not social:
        return ""
    if match := SOCIAL_PATH_RE.search(path):
        account = match.group(1).lstrip("@").lower()
        return "" if account in SKIP_ACCOUNTS else account
    bits = [item for item in path.split("/") if item]
    if bits and bits[0].lower() not in SKIP_ACCOUNTS and not bits[0].startswith("p"):
        return bits[0].lstrip("@").lower()
    return ""


def known_handles(lead: Any, pages: Any = None) -> set[str]:
    """Handles from the lead notes and from social links on the company's own website."""
    identity = lead_identity(lead)
    found = _handles_in(identity.get("notes", ""))
    website = identity.get("company_website", "")
    home = website_host(website)
    if pages and home:
        for address, text, outline in pages.site(website):
            found |= _handles_in(f"{address} {text}")
            for _label, link in getattr(outline, "links", ()) or ():
                found |= _handles_in(link)
                if account := posting_account(link):
                    found.add(account)
        for address, text in pages:
            if website_host(address) == home:
                found |= _handles_in(text)
    return found


def _source_text(pages: Any, addresses: Iterable[str]) -> tuple[str, str]:
    cited = [item for item in addresses if item]
    page = cited[0] if cited else ""
    texts = []
    if pages:
        texts = pages.text_at(cited)
        if not texts:
            hosts = {website_host(item) for item in cited}
            texts = [text for address, text in pages if website_host(address) in hosts]
    return page, " ".join([*cited, *texts])


def source_belongs(
    addresses: Iterable[str],
    lead: Any,
    pages: Any = None,
    advert_company: str = "",
) -> tuple[bool, str, str]:
    """
    Whether these sources belong to the lead. The agent's claim is never used.
    Returns (owned, rule, page).
    """
    identity = lead_identity(lead)
    cited = [item for item in addresses if item]
    if not cited:
        return False, "", ""
    page, source = _source_text(pages, cited)
    home = website_host(identity.get("company_website", ""))
    handles = known_handles(lead, pages)
    hosts = {website_host(item) for item in cited}

    if home and any(host == home or host.endswith(f".{home}") for host in hosts):
        return True, "own domain", page

    for address in cited:
        account = posting_account(address)
        if account and account in handles:
            return True, "known handle", address
        if account and account not in handles:
            tagged = any(handle in _plain(source).split() or f"@{handle}" in source.lower() for handle in handles)
            if names_company(source, identity.get("company_name", "")) or tagged:
                return True, "post names the lead", address
            return False, "", address

    if advert_company and names_company(advert_company, identity.get("company_name", "")):
        return True, "hiring company named", page
    if any(JOB_RE.search(f"{address} {source}") for address in cited) and (
        names_company(source, identity.get("company_name", "")) or (home and home in source.lower())
    ):
        return True, "hiring company named", page

    if any(PROFILE_HOST_RE.search(website_host(address)) for address in cited) and (
        (home and home in source.lower()) or names_company(source, identity.get("company_name", ""))
    ):
        return True, "profile page for the lead", page

    if any(DIRECTORY_RE.search(f"{address} {source}") or "directory." in website_host(address) for address in cited) and (
        names_company(source, identity.get("company_name", "")) or (home and home in source.lower())
    ):
        return True, "directory listing", page

    if names_company(source, identity.get("company_name", "")):
        return True, "company name", page
    if home and home in source.lower():
        return True, "own domain", page
    if any(handle and (handle in _plain(source).split() or f"@{handle}" in source.lower()) for handle in handles):
        return True, "known handle", page
    return False, "", page
