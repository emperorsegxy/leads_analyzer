"""Decide whether a cited source belongs to the lead, using only the source."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

from leads_analyzer.company_identity import (
    LEGAL_SUFFIXES,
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
PATH_SEGMENTS = {
    "p", "posts", "post", "status", "reel", "reels", "watch", "share",
    "company", "in", "jobs", "job", "video", "videos", "photo", "photos",
}
NAME_JOIN_RE = re.compile(r"[^a-z0-9]+")
WORD_RE = re.compile(r"[A-Za-z][\w'’-]+")
# Suffixes that close a registered name. "company" and "group" are ordinary words here.
CLOSING_SUFFIXES = {"ltd", "limited", "inc", "plc", "llc", "corp", "corporation"}


def owned_tag(rule: str, page: str) -> str:
    return f"[owned: {rule} on {page}]"


def _plain(text: str) -> str:
    return NAME_JOIN_RE.sub(" ", (text or "").lower()).strip()


def _core_tokens(company_name: str) -> list[str]:
    tokens = company_name_tokens(company_name)
    while tokens and tokens[-1] in LEGAL_SUFFIXES:
        tokens.pop()
    return tokens


def names_company(text: str, company_name: str, address: str = "") -> bool:
    """True when the text uses the company's name, including Co/Company, not just shared words."""
    core = _core_tokens(company_name)
    if not core or not text:
        return False
    # A path such as /harbour-gifts-baskets is checked as an address, not as the page's words.
    prose = re.sub(r"https?://[^\s\]\)>\"']+", " ", text)
    pattern = re.compile(r"\b" + r"\W+".join(map(re.escape, core)) + r"\b", re.IGNORECASE)
    for match in pattern.finditer(prose):
        rest = prose[match.end() :]
        # A legal suffix still belongs to the same company: "Harbour Gift Co".
        while True:
            suffix = re.match(r"^[\W_]*([A-Za-z][\w'’-]+)", rest)
            if not suffix or suffix.group(1).lower() not in LEGAL_SUFFIXES:
                break
            rest = rest[suffix.end() :]
        words = WORD_RE.findall(rest)
        if _different_company_evidence(core, words, text, address):
            continue
        return True
    return False


def _different_company_evidence(core: list[str], words: list[str], text: str, address: str = "") -> bool:
    """Leave a story out only with real evidence of a longer, different company name."""
    if not words or words[0].lower() in LEGAL_SUFFIXES or words[0].lower() in CLOSING_SUFFIXES:
        return False
    extra = words[0].lower()
    longer = [*core, extra]
    # A closing suffix that directly ends the longer name: "Harbour Gifts Baskets Ltd".
    if len(words) > 1 and words[1].lower() in CLOSING_SUFFIXES:
        return True
    # The same longer name used again on the page as a name, not a company plus a place.
    prose = re.sub(r"https?://[^\s\]\)>\"']+", " ", text or "")
    phrase = r"\b" + r"\s+".join(map(re.escape, longer)) + r"\b"
    if len(re.findall(phrase, prose, re.IGNORECASE)) >= 2:
        return True
    slug = "".join(longer)
    found = [address, *re.findall(r"https?://[^\s\]\)>\"']+", text or "", re.IGNORECASE)]
    identities = [re.sub(r"[^a-z0-9]", "", handle.lower()) for handle in HANDLE_RE.findall(text or "")]
    for item in found:
        if not item:
            continue
        host = website_host(item)
        identities.append(re.sub(r"[^a-z0-9]", "", host.split(".")[0] if host else ""))
        path = urlsplit(item if "://" in item else f"https://{item}").path
        identities.extend(re.sub(r"[^a-z0-9]", "", part.lower()) for part in path.split("/") if part)
    # The address or account belongs to the longer name, not just a job path that also names a city.
    return bool(slug) and any(item == slug or item.startswith(slug) for item in identities if item)


def _handles_in(text: str) -> set[str]:
    found = {item.lower().lstrip("@") for item in HANDLE_RE.findall(text or "")}
    for match in re.finditer(r"https?://[^\s\]\)>\"']+", text or "", re.IGNORECASE):
        account = posting_account(match.group(0))
        if account:
            found.add(account)
    return {item for item in found if item and item not in PATH_SEGMENTS}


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
    bits = [item for item in path.split("/") if item]
    if not bits:
        return ""
    # linkedin.com/company/<name>
    if "linkedin." in host and bits[0].lower() == "company" and len(bits) > 1:
        return bits[1].lstrip("@").lower()
    if match := SOCIAL_PATH_RE.search(path):
        account = match.group(1).lstrip("@").lower()
        return "" if account in PATH_SEGMENTS else account
    account = bits[0].lstrip("@").lower()
    # Skip only a real path segment such as /p/, not an account whose name starts with p.
    if account in PATH_SEGMENTS:
        return ""
    return account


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
    texts = pages.text_at(cited) if pages else []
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
            if names_company(source, identity.get("company_name", ""), address) or tagged:
                return True, "post names the lead", address
            return False, "", address

    if advert_company and names_company(advert_company, identity.get("company_name", ""), page):
        return True, "hiring company named", page
    if any(JOB_RE.search(f"{address} {source}") for address in cited) and (
        names_company(source, identity.get("company_name", ""), page) or (home and home in source.lower())
    ):
        return True, "hiring company named", page

    if any(PROFILE_HOST_RE.search(website_host(address)) for address in cited) and (
        (home and home in source.lower()) or names_company(source, identity.get("company_name", ""), page)
    ):
        return True, "profile page for the lead", page

    if any(DIRECTORY_RE.search(f"{address} {source}") or "directory." in website_host(address) for address in cited) and (
        names_company(source, identity.get("company_name", ""), page) or (home and home in source.lower())
    ):
        return True, "directory listing", page

    if names_company(source, identity.get("company_name", ""), page):
        return True, "company name", page
    if home and home in source.lower():
        return True, "own domain", page
    if any(handle and (handle in _plain(source).split() or f"@{handle}" in source.lower()) for handle in handles):
        return True, "known handle", page
    return False, "", page
