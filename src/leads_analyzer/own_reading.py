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

from leads_analyzer.company_identity import company_name_tokens, lead_identity, mentions_lead_company, website_host
from leads_analyzer.page_tool import GuardedScrapeTool
from leads_analyzer.pages_read import PagesRead, pages
from leads_analyzer.search_tool import GuardedSerperTool

logger = logging.getLogger(__name__)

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
    return problems


def _open(addresses: Iterable[str]) -> None:
    def one(address: str) -> None:
        try:
            GuardedScrapeTool()._run(website_url=address)
        except Exception as exc:  # Many job sites turn away programs.
            logger.info("Couldn't open %s: %s", address, exc)

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(one, addresses))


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
    _open(sorted(named, key=lambda address: not named[address])[:MAX_ADVERT_PAGES])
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
        _open([front])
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
    _open([link for link in wanted if not seen.opened(link)][:MAX_SITE_PAGES])
    if not readable_site(website, seen):
        return ["Their website couldn’t be opened, so nobody checked what’s on it."]
    return []


def readable_site(website: str, seen: PagesRead) -> bool:
    return any(len(text) >= MIN_PAGE_TEXT for _, text, _ in seen.site(website))

