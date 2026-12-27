"""Web page reader that skips files it can't read and limits what it takes.

CrewAI's reader treats every address as a web page. A PDF came back as 5 MB of
unreadable text, which went over the model's limit and was paid for on every
call that fitted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from crewai_tools import ScrapeWebsiteTool
from crewai_tools.security.safe_path import validate_url

from leads_analyzer.pages_read import AGE_DAYS, AGE_RE, Advert, Outline, pages, written_days

# The longest useful page in real runs was about 32,000 characters.
MAX_CHARACTERS = 40_000
MAX_BYTES = 3_000_000
# "[spb_text_block width="1/2"]", which WordPress leaves behind when a page builder is gone.
SHORTCODE = re.compile(r"\[/?[a-z]+(?:_[a-z0-9]+)+(?:\s[^\]]{0,2000})?\]")
READABLE = re.compile(r"^(text/|application/(.+\+)?(xml|json)\b|$)")


# "Posted on Wed 09th Oct, 2019" on a job page that keeps the date out of its data.
POSTED_RE = re.compile(r"\b(?:date )?posted(?: on)?\s*:?\s*(?:(?:mon|tue|wed|thu|fri|sat|sun)\w*,?\s+)?([^\n]{6,24})", re.IGNORECASE)
JOB_PAGE_RE = re.compile(r"jobs?\b|vacanc|career", re.IGNORECASE)


# After this a job page lists other jobs, each with its own age.
OTHER_JOBS_RE = re.compile(r"\b(?:similar|related|other|more|explore|recommended|recent) (?:\w+ )?(?:jobs?|roles|vacancies|openings|postings)\b", re.IGNORECASE)


def rough_month(text: str, today: date) -> date | None:
    """The month a job went up, from a page that only says how long ago that was."""
    own = OTHER_JOBS_RE.split(text, maxsplit=1)[0][:4000]
    ages = {(int(age[1]), (age[2] or age[3])[0].lower()) for age in AGE_RE.finditer(own)}
    if len(ages) != 1:
        return None
    ((number, unit),) = ages
    return (today - timedelta(days=number * AGE_DAYS[unit])).replace(day=1)


def _day(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _entries(data: Any) -> Iterator[dict[str, Any]]:
    """Every object in a page's data, however deep it is."""
    if isinstance(data, dict):
        yield data
        data = list(data.values())
    if isinstance(data, list):
        for item in data:
            yield from _entries(item)


def job_advert(soup: BeautifulSoup, address: str) -> Advert | None:
    """The role a job page advertises, from the data it keeps for search engines."""
    found: dict[tuple[str, str], Advert] = {}
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.get_text(), strict=False)
        except ValueError:
            continue
        for item in _entries(data):
            company = item.get("hiringOrganization")
            company = company.get("name") if isinstance(company, dict) else company
            role = re.sub(r"(?<=\w)\(", " (", re.sub(r"\s+", " ", BeautifulSoup(str(item.get("title") or ""), "html.parser").get_text())).strip()
            if "JobPosting" not in str(item.get("@type")) or not role or not company:
                continue
            advert = Advert(role, str(company), address, _day(item.get("datePosted")), _day(item.get("validThrough")))
            found[role.lower(), str(company).lower()] = advert
    # A page listing many adverts isn't any one advert's page.
    return next(iter(found.values())) if len(found) == 1 else None


def outline(soup: BeautifulSoup, address: str) -> Outline:
    def words(tag: Any) -> str:
        return re.sub(r"\s+", " ", tag.get_text(" ")).strip()

    headings = dict.fromkeys(text for tag in soup.find_all(re.compile(r"^h[1-6]$")) if 2 < len(text := words(tag)) <= 90)
    links = {}
    for tag in soup.find_all("a", href=True):
        link = urljoin(address, tag["href"]).partition("#")[0]
        if link.startswith("http"):
            links.setdefault(link, words(tag)[:80])
    return Outline(tuple(headings), tuple((text, link) for link, text in links.items()))


def date_posted(soup: BeautifulSoup) -> date | None:
    """The day a job advert went up. Job sites keep it in the page's data, often not in its text."""
    data = " ".join(script.get_text() for script in soup.find_all("script", type="application/ld+json"))
    given = re.findall(r'"datePosted"\s*:\s*"(\d{4}-\d{2}-\d{2})', data)
    given += [str(tag.get("content") or tag.get("datetime") or "")[:10] for tag in soup.find_all(itemprop="datePosted")]
    days = set()
    for day in given:
        try:
            days.add(date.fromisoformat(day))
        except ValueError:
            continue
    # A page listing many adverts has many dates, and none of them is the page's.
    return days.pop() if len(days) == 1 else None


class GuardedScrapeTool(ScrapeWebsiteTool):
    """Reads a web page as text, up to a sensible length."""

    def _run(self, **kwargs: Any) -> str:
        address = kwargs.get("website_url", self.website_url)
        if address is None:
            raise ValueError("Website URL must be provided.")

        body = bytearray()
        with requests.get(
            validate_url(address),
            timeout=15,
            headers=self.headers,
            cookies=self.cookies or {},
            stream=True,
        ) as page:
            if page.status_code >= 400:
                # The words on an error page aren't the site's.
                failed = f"This page couldn't be opened (error {page.status_code}). Use another source."
                pages.fail_open(address, failed)
                return failed
            kind = page.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            for chunk in page.iter_content(64 * 1024):
                body += chunk
                # Some servers call every file a web page, so the start is checked too.
                if not READABLE.match(kind) or body.startswith(b"%PDF") or b"\0" in body[:1024]:
                    return (
                        f"This address is a file ({kind or 'unknown type'}), not a web page, "
                        "so it can't be read. Use another source."
                    )
                if len(body) >= MAX_BYTES:
                    break
            charset = page.encoding if "charset" in page.headers.get("Content-Type", "") else None

        soup = BeautifulSoup(bytes(body), "html.parser", from_encoding=charset)
        posted = date_posted(soup)
        advert, shape = job_advert(soup, address), outline(soup, address)
        text = soup.get_text(" ")
        text = SHORTCODE.sub(" ", text)
        text = re.sub(r"\s+\n\s+", "\n", re.sub(r"[ \t]+", " ", text))
        if len(text) > MAX_CHARACTERS:
            text = text[:MAX_CHARACTERS] + "\n[The page is longer. Only the first part is shown.]"
        if not posted and JOB_PAGE_RE.search(address):
            written = [days for line in POSTED_RE.findall(text) for _, days in written_days(line, date.today())[:1]]
            days = set().union(*written)
            posted = days.pop() if len(days) == 1 else None
        about = None if posted or not JOB_PAGE_RE.search(address) else rough_month(text, date.today())
        if posted:
            text = f"Date posted: {posted}\n{text}"
        pages.add(address, text, posted, advert, shape, about)
        return "The following text is scraped website content:\n\n" + text
