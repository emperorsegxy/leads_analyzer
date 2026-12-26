"""The pages and search results the researchers actually read in this run.

The agents sometimes cite a page for something it doesn't say. They did it with a
contact the lead supplied, and with the day they looked at a page. Keeping the text
lets the code check both.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from leads_analyzer.company_identity import lead_identity, mentions_lead_company, website_host
from leads_analyzer.signal_recency import normalize_text


class PagesRead:
    def __init__(self) -> None:
        self._pages: list[tuple[str, str]] = []

    def __bool__(self) -> bool:
        return bool(self._pages)

    def clear(self) -> None:
        self._pages.clear()

    def add(self, address: str, text: str) -> None:
        self._pages.append((address, text))

    def add_results(self, found: Any) -> None:
        """Each search result counts on its own. The search itself doesn't, because it repeats the question."""
        if not isinstance(found, Mapping):
            return
        for kind in ("organic", "news", "peopleAlsoAsk"):
            for item in found.get(kind) or []:
                if isinstance(item, Mapping):
                    text = " ".join(str(item.get(key) or "") for key in ("title", "snippet", "date"))
                    self.add(str(item.get("link") or ""), text)

    def name_person(self, person: str, lead: Any) -> bool:
        """Whether any page names this person and is about, or belongs to, the lead's company."""
        words = normalize_text(person).split()
        if not words:
            return False
        ends = (words[0], words[-1])
        orders = {ends, ends[::-1]} if len(words) > 1 else {(words[0],)}
        # A middle name or initial may sit between the two.
        name = re.compile("|".join(r"\b" + r" (?:\w+ ){0,2}".join(order) + r"\b" for order in orders))
        identity = lead_identity(lead)
        home = website_host(identity.get("company_website", ""))
        return any(
            name.search(normalize_text(text))
            and ((home and website_host(address) == home) or mentions_lead_company(text, identity))
            for address, text in self._pages
        )

    def show_day(self, day: date, addresses: Iterable[str] = ()) -> bool:
        """Whether a page carries this day. Give addresses to look only at those pages."""
        wanted = {_address(item) for item in addresses}
        month = day.strftime("%B").lower()
        short = month[:3]
        spelled = re.compile(
            rf"\b0?{day.day}(?:st|nd|rd|th)? (?:{month}|{short}) {day.year}\b"
            rf"|\b(?:{month}|{short}) 0?{day.day}(?:st|nd|rd|th)? {day.year}\b"
            rf"|\b{day.year} {day.month:02d} {day.day:02d}\b"
        )
        return any(
            spelled.search(normalize_text(text))
            for address, text in self._pages
            if not wanted or _address(address) in wanted
        )


def _address(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", url.strip().lower()).rstrip("/.")


# One process runs one lead at a time, so one record is enough.
pages = PagesRead()
