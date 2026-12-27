"""Web page reader that skips files it can't read and limits what it takes.

CrewAI's reader treats every address as a web page. A PDF came back as 5 MB of
unreadable text, which went over the model's limit and was paid for on every
call that fitted.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import requests
from bs4 import BeautifulSoup
from crewai_tools import ScrapeWebsiteTool
from crewai_tools.security.safe_path import validate_url

from leads_analyzer.pages_read import pages

# The longest useful page in real runs was about 32,000 characters.
MAX_CHARACTERS = 40_000
MAX_BYTES = 3_000_000
# "[spb_text_block width="1/2"]", which WordPress leaves behind when a page builder is gone.
SHORTCODE = re.compile(r"\[/?[a-z]+(?:_[a-z0-9]+)+(?:\s[^\]]{0,2000})?\]")
READABLE = re.compile(r"^(text/|application/(.+\+)?(xml|json)\b|$)")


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
        text = soup.get_text(" ")
        text = SHORTCODE.sub(" ", text)
        text = re.sub(r"\s+\n\s+", "\n", re.sub(r"[ \t]+", " ", text))
        if len(text) > MAX_CHARACTERS:
            text = text[:MAX_CHARACTERS] + "\n[The page is longer. Only the first part is shown.]"
        if posted:
            text = f"Date posted: {posted}\n{text}"
        pages.add(address, text, posted)
        return "The following text is scraped website content:\n\n" + text
