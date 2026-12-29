"""The pages and search results the researchers actually read in this run.

The agents sometimes cite a page for something it doesn't say. They did it with a
contact the lead supplied, and with the day they looked at a page. Keeping the text
lets the code check both.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from leads_analyzer.company_identity import (
    BIG_PLACES,
    LABEL_TOKENS,
    NAMED_THING_RE,
    company_name_tokens,
    home_places,
    lead_identity,
    mentions_lead_company,
    site_country,
    website_host,
)
from leads_analyzer.people import name_key
from leads_analyzer.signal_recency import normalize_text

LAUNCH_RE = re.compile(
    r"\b(?:(?:re)?launch(?:es|ed|ing)?|unveil(?:s|ed|ing)?|(?:goes|went) live"
    r"|(?:is|are) (?:(?:now|officially|finally) )*live|now open"
    r"|(?:grand|official) opening|debut(?:s|ed)?)\b",
    re.IGNORECASE,
)
# How old a post is, as social sites show it: "2w", "3 weeks ago".
AGE_RE = re.compile(r"\b(\d{1,2}) ?(?:(d|w|mo)|(day|week|month)s? ago)\b", re.IGNORECASE)
AGE_DAYS = {"d": 1, "w": 7, "m": 30}
_YEAR = r"(?:19|20)\d{2}"
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
WRITTEN_DAY_RE = re.compile(
    rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)? (?:of )?(?P<month>{_MONTH})\b(?: (?P<year>{_YEAR})\b)?"
    rf"|\b(?P<first>{_MONTH}) (?P<second>\d{{1,2}})(?:st|nd|rd|th)?\b(?: (?P<later>{_YEAR})\b)?"
)
JOB_ADDRESS_RE = re.compile(r"\b(?:jobs?|vacanc\w+|careers?)\b", re.IGNORECASE)

# These change a listing's date when it's renewed, so the day isn't when the job went up.
REFRESHES_RE = re.compile(r"(?:^|\.)(?:glassdoor|indeed|jooble|jobrapido|talent)\.")


@dataclass(frozen=True)
class Advert:
    """One open role, as the advert's own page gives it."""

    role: str
    company: str
    link: str
    posted: date | None = None
    closes: date | None = None


@dataclass(frozen=True)
class Outline:
    """A page's headings and its links: the words on each link and where it goes."""

    headings: tuple[str, ...] = ()
    links: tuple[tuple[str, str], ...] = ()


class PagesRead:
    def __init__(self) -> None:
        self._pages: list[tuple[str, str]] = []  # Everything seen, search results included.
        self._opened: list[tuple[str, str]] = []  # Only the pages that were opened.
        self._posted: dict[str, date] = {}
        self._about: dict[str, date] = {}
        self._adverts: dict[str, Advert] = {}
        self._outlines: dict[str, Outline] = {}
        self.searches: list[tuple[str, bool]] = []  # What was searched for, and whether it worked.
        self.failed_opens: dict[str, str] = {}  # Pages that wouldn't open, and the error text.
        self._confirmed: dict[str, str] = {}  # Claims a search result confirmed when the page wouldn't open.
        self.search_log: list[dict[str, Any]] = []  # Full record of each search the engine ran.

    def __bool__(self) -> bool:
        return bool(self._pages)

    def clear(self) -> None:
        self._pages.clear()
        self._opened.clear()
        self._posted.clear()
        self._about.clear()
        self._adverts.clear()
        self._outlines.clear()
        self.searches.clear()
        self.failed_opens.clear()
        self._confirmed.clear()
        self.search_log.clear()

    def add(
        self,
        address: str,
        text: str,
        posted: date | None = None,
        advert: Advert | None = None,
        outline: Outline | None = None,
        about: date | None = None,
    ) -> None:
        """
        `posted` is the day a job page gives for its advert, which often isn't in the text.
        `about` is the month, when the page only says something like "2 months ago".
        """
        self._pages.append((address, text))
        self._opened.append((address, text))
        self.failed_opens.pop(_address(address), None)
        if posted:
            self._posted[_address(address)] = posted
        if about:
            self._about[_address(address)] = about.replace(day=1)
        if advert:
            self._adverts[_address(address)] = advert
        if outline:
            self._outlines[_address(address)] = outline

    @property
    def adverts(self) -> list[Advert]:
        return list(self._adverts.values())

    def opened(self, address: str) -> bool:
        return any(_address(item) == _address(address) for item, _ in self._opened)

    def fail_open(self, address: str, reason: str) -> None:
        """A page that wouldn't open. Its error text is not evidence about the company."""
        if address:
            self.failed_opens[_address(address)] = reason or "page wouldn't open"

    def open_failed(self, address: str) -> str:
        return self.failed_opens.get(_address(address), "")

    def confirm_from_search(self, address: str, claim: str) -> None:
        self._confirmed[_address(address)] = claim

    def confirmed_from_search(self, address: str, text: str) -> bool:
        """Whether this text is the claim that was confirmed. Anything else citing the page still isn't."""
        claim = self._confirmed.get(_address(address), "")
        return bool(claim) and claim.lower() in (text or "").lower()

    def record_search(
        self,
        query: str,
        found: Any,
        *,
        opened: list[str] | None = None,
        failed_to_open: list[dict[str, str]] | None = None,
        rejected: list[dict[str, str]] | None = None,
    ) -> None:
        results = []
        if isinstance(found, Mapping):
            for kind in ("organic", "news", "peopleAlsoAsk"):
                for item in found.get(kind) or []:
                    if isinstance(item, Mapping):
                        results.append(
                            {
                                "title": str(item.get("title") or ""),
                                "link": str(item.get("link") or ""),
                                "snippet": str(item.get("snippet") or ""),
                                "date": str(item.get("date") or ""),
                            }
                        )
        self.search_log.append(
            {
                "query": query,
                "worked": not (isinstance(found, Mapping) and found.get("error")),
                "results": results,
                "opened": list(opened or []),
                "failed_to_open": list(failed_to_open or []),
                "rejected": list(rejected or []),
            }
        )

    def posted(self, address: str) -> date | None:
        return self._posted.get(_address(address))

    def about(self, address: str) -> date | None:
        return self._about.get(_address(address))

    def gives_day(self, day: date, addresses: Iterable[str], today: date) -> bool:
        """Whether one of these pages was opened and shows this day itself, not just a search result for it."""
        wanted = {_address(item) for item in addresses if not REFRESHES_RE.search(website_host(item))}
        if any(abs((self._posted[item] - day).days) <= 1 for item in wanted if item in self._posted):
            return True
        return any(day in _days_in(text, today) for address, text in self._opened if _address(address) in wanted)

    def year_source(self, year: str, lead: Any) -> str:
        """The page that says the company began in this year, its own site first."""
        home = website_host(lead_identity(lead)["company_website"])
        near = re.compile(
            rf"\b(?:founded|established|incorporated|registered|began|started|since|est|"
            rf"trusted by (?:our )?(?:customers|clients|patients))\b[^.!?\n]{{0,80}}\b{year}\b",
            re.IGNORECASE,
        )
        found = [address for address, text in self._pages if address and near.search(text)]
        return next((item for item in found if home and website_host(item) == home), found[0] if found else "")

    def site(self, website: str) -> list[tuple[str, str, Outline]]:
        """The pages of one site that were opened: the address, the text and the outline."""
        home = website_host(website)
        found = {_address(address): (address, text) for address, text in self._opened if home and website_host(address) == home}
        return [(address, text, self._outlines.get(key, Outline())) for key, (address, text) in found.items()]

    def text_at(self, addresses: Iterable[str]) -> list[str]:
        """What was read at these addresses, search results included."""
        wanted = {_address(item) for item in addresses}
        return [text for address, text in self._pages if _address(address) in wanted]

    def found_at(self, address: str) -> list[str]:
        """
        What the searches showed for this one address. The date a search engine puts beside a
        result is left out, because it can be the day it last looked.
        """
        shown = [
            f"{result['title']}. {result['snippet']}".strip(". ")
            for search in self.search_log
            for result in search["results"]
            if _address(result["link"]) == _address(address)
        ]
        return list(dict.fromkeys(item for item in shown if item))

    def add_results(self, found: Any) -> None:
        """Each search result counts on its own. The search itself doesn't, because it repeats the question."""
        if not isinstance(found, Mapping):
            return
        for kind in ("organic", "news", "peopleAlsoAsk"):
            for item in found.get(kind) or []:
                if isinstance(item, Mapping):
                    text = " ".join(str(item.get(key) or "") for key in ("title", "snippet", "date"))
                    self._pages.append((str(item.get("link") or ""), text))

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(self._pages)

    def name_person(self, person: str, lead: Any) -> bool:
        """Whether any page names this person and is about, or belongs to, the lead's company."""
        words = name_key(person).split()
        if not words:
            return False
        ends = (words[0], words[-1])
        orders = {ends, ends[::-1]} if len(words) > 1 else {(words[0],)}
        # A middle name or initial may sit between the two.
        name = re.compile("|".join(r"\b" + r" (?:\w+ ){0,2}".join(order) + r"\b" for order in orders))
        identity = lead_identity(lead)
        home = website_host(identity.get("company_website", ""))
        return any(
            name.search(name_key(text))
            and ((home and website_host(address) == home) or mentions_lead_company(text, identity))
            for address, text in self._pages
        )

    def show_day(self, day: date, addresses: Iterable[str] = ()) -> bool:
        """Whether a page carries this day. Give addresses to look only at those pages."""
        wanted = {_address(item) for item in addresses}
        spelled = _spelled(day)
        return any(
            spelled.search(normalize_text(text))
            for address, text in self._pages
            if not wanted or _address(address) in wanted
        )

    def right_day(self, day: date, addresses: Iterable[str], today: date) -> date | None:
        """
        The day these pages really give. That's `day` when they show it, the advert's own date
        when a job page gives another, and None when nothing that was read shows it.
        """
        wanted = {_address(item) for item in addresses}
        posted = [self._posted[item] for item in wanted if item in self._posted]
        if posted:
            # Sites in other time zones can be a day out.
            return day if any(abs((day - item).days) <= 1 for item in posted) else max(posted)
        opened = [text for address, text in self._opened if _address(address) in wanted]
        dates = set().union(*(_days_in(text, today) for text in opened))
        if day in dates or any(_spelled(day).search(normalize_text(item)) for item in wanted):
            return day
        if dates and all(JOB_ADDRESS_RE.search(item) for item in wanted):
            # A job page's own date beats the one a search engine gives for it.
            only = next(iter(dates)) if len(dates) == 1 else None
            return only if only and only <= today else None
        if not dates and any(_age_fits(text, day, today) for text in opened):
            return day
        hosts = {item.partition("/")[0] for item in wanted}
        for address, text in self._pages:
            page = _address(address)
            # A news page can leave out the date that the site's list of news gives it.
            near = page in wanted or not opened or page.partition("/")[0] in hosts
            if near and (day in _days_in(text, today) or (page in wanted and _age_fits(text, day, today))):
                return day
        recovered = self.recovered_day(addresses, today)
        return recovered

    def recovered_day(self, addresses: Iterable[str], today: date) -> date | None:
        """The one real day on the post or its search result. Two dates are never guessed between."""
        wanted = {_address(item) for item in addresses}
        days: set[date] = set()
        for address, text in (*self._opened, *self._pages):
            if _address(address) in wanted:
                days |= {item for item in _days_in(text, today) if item <= today}
        return next(iter(days)) if len(days) == 1 else None

    def recovered_month(self, addresses: Iterable[str], today: date) -> date | None:
        """The month, when that is all the post or search result makes certain."""
        if self.recovered_day(addresses, today):
            return None
        wanted = {_address(item) for item in addresses}
        months: set[tuple[int, int]] = set()
        month_re = re.compile(
            r"\b(january|february|march|april|may|june|july|august|september|october|november|december|"
            r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.?,?\s+((?:19|20)\d{2})\b",
            re.IGNORECASE,
        )
        names = {
            "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
            "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
            "september": 9, "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
            "december": 12, "dec": 12,
        }
        for address, text in (*self._opened, *self._pages):
            if _address(address) not in wanted:
                continue
            for found in month_re.finditer(text or ""):
                months.add((int(found.group(2)), names[found.group(1).lower().rstrip(".")]))
            for day in _days_in(text, today):
                months.add((day.year, day.month))
        if len(months) != 1:
            return None
        year, month = next(iter(months))
        return date(year, month, 1)

    def show_month(self, day: date, addresses: Iterable[str] = ()) -> bool:
        """Whether a page carries any date in this month, written out or as an age such as "2w"."""
        wanted = {_address(item) for item in addresses}
        month = day.strftime("%B").lower()
        name = rf"(?:{month}|{month[:3]})"
        spelled = re.compile(
            rf"\b{name} (?:\d{{1,2}}(?:st|nd|rd|th)? )?{day.year}\b"
            rf"|\b{day.year} {day.month:02d}\b|\b\d{{1,2}} {day.month:02d} {day.year}\b"
            # Social sites leave the year off this year's posts.
            rf"|\b{name} \d{{1,2}}\b(?! \d{{4}})|\b\d{{1,2}}(?:st|nd|rd|th)? {name}\b(?! \d{{4}})"
        )
        for address, text in self._pages:
            if wanted and _address(address) not in wanted:
                continue
            if f"/{day.year}/{day.month:02d}/" in address or spelled.search(normalize_text(text)):
                return True
            for age in AGE_RE.finditer(text):
                posted = day - timedelta(days=int(age[1]) * AGE_DAYS[(age[2] or age[3])[0].lower()])
                if (posted.year, posted.month) == (day.year, day.month):
                    return True
        return False

    def founding_years(self, lead: Any) -> list[tuple[str, str]]:
        """
        When the company began, and the page that says so: its own site first, then the first
        other page about it that gives a different year.
        """
        identity = lead_identity(lead)
        home = website_host(identity["company_website"])
        name = r"\W+".join(map(re.escape, company_name_tokens(identity["company_name"])))
        if not name:
            return []
        named = rf"{name}(?:\W+(?:limited|ltd|company|co|group))?"
        began = (
            r" ?\W?(?:was |were |has been |have been )?(?:first |officially )?"
            r"(?:founded|established|incorporated|began|started(?: off| out)?|opened (?:our|its) (?:first|doors))"
            # "We started offering gift cards in 2019" isn't when they began.
            rf"\b(?! \w+ing\b)[^.!?]{{0,60}}?\b(?:in|since) (?:[a-z]+ )?({_YEAR})\b"
        )
        ours = re.compile(
            rf"\b(?:we|(?:the |our )?(?:company|brand|business|store|firm)|{named}){began}"
            rf"|\b(?:founded|established|est\.?|incorporated|in business|trading|operating)\W+(?:in |since )?({_YEAR})\b"
            # A homepage banner such as "Trusted By Customers Since 2015" is the company's own year.
            rf"|\btrusted by (?:our )?(?:customers|clients|patients)\W+since\W+({_YEAR})\b",
            re.IGNORECASE,
        )
        # A page about many companies has to give the year for this one: "Harbour Homes. Founded 2016".
        theirs = re.compile(
            rf"\b{named}(?:{began}|[^!?]{{0,120}}?[.|·•;:\n-]\s*(?:Founded|Established)\W+(?:in )?({_YEAR})\b)", re.IGNORECASE
        )
        own: list[tuple[str, str]] = []
        other: list[tuple[str, str]] = []
        for address, text in self._pages:
            is_own = bool(home) and website_host(address) == home
            if not is_own and not mentions_lead_company(text, identity):
                continue
            found = (ours if is_own else theirs).finditer(text)
            (own if is_own else other).extend((next(filter(None, match.groups())), address) for match in found)
        # Drop a year that has no page behind it.
        own = [item for item in own if item[0] and item[1]]
        other = [item for item in other if item[0] and item[1]]
        # A later branch or service can have its own year, so the earliest one is the company's.
        first = min(own, default=None)
        others = [item for item in other if not first or item[0] != first[0]]
        return [item for item in (first, others[0] if others else None) if item]

    def show_launch(
        self, subject: Iterable[str], first: date, last: date, today: date | None = None
    ) -> bool:
        """Whether a page says this was launched then, not just that something was written that day."""
        words = {word for word in subject if word}
        if first == last:
            when = _spelled(first)
        else:
            when = re.compile(rf"\b(?:{first:%B}|{first:%b}) (?:\d{{1,2}} )?{first.year}\b", re.IGNORECASE)
        in_address = re.compile(rf"/{first.year}/{first.month:02d}/" + (f"{first.day:02d}/" if first == last else ""))
        for address, text in self._pages:
            plain = normalize_text(text)
            # The address of an article often repeats its headline.
            heading = normalize_text(address.rstrip("/").rpartition("/")[2])
            if in_address.search(address) and LAUNCH_RE.search(heading) and words & set(heading.split()):
                return True
            for launch in LAUNCH_RE.finditer(plain):
                near = plain[max(0, launch.start() - 60) : launch.end() + 60].split()
                around = plain[max(0, launch.start() - 110) : launch.end() + 110]
                if not words & set(near):
                    continue
                if when.search(around) or in_address.search(address):
                    return True
                # A post's age comes before its text, so the last one is this post's.
                ages = list(AGE_RE.finditer(plain[max(0, launch.start() - 160) : launch.start()]))
                if today and ages:
                    unit = AGE_DAYS[(ages[-1][2] or ages[-1][3])[0].lower()]
                    posted = today - timedelta(days=int(ages[-1][1]) * unit)
                    # "2w" can be anything from two weeks to almost three.
                    if first - timedelta(days=unit) <= posted <= last + timedelta(days=unit):
                        return True
        return False

    def fit_lead(self, claim: str, addresses: Iterable[str], lead: Any, report: str = "") -> bool:
        """
        Whether news from another site is clearly about the lead's company, and not one with
        the same name: the pages it cites give the company's country, city, website or contact,
        or it names something found on the company's own site.
        """
        identity = lead_identity(lead)
        home = website_host(identity["company_website"])
        places = home_places(identity, report)
        cited = [item for item in addresses if item]
        if not self or not cited or not places:
            return True  # There's nothing to compare it with.
        hosts = {website_host(item) for item in cited}
        if any(host == home or (home and host.endswith(f".{home}")) or site_country(host) in places for host in hosts):
            return True

        name = " ".join(company_name_tokens(identity["company_name"]))
        exact = {_address(item) for item in cited}
        read = [text for address, text in self._pages if _address(address) in exact]
        # A bare homepage isn't the article, so look at what was read from that site.
        read = read or [t for a, t in self._pages if website_host(a) in hosts and name in normalize_text(t)]
        about = [part for text in read for part in _near(name, text)]

        own = _straight(" ".join(text for address, text in self._pages if home and website_host(address) == home))
        ordinary = LABEL_TOKENS | set(re.findall(r"\b[a-z][\w']*", own))
        for thing in NAMED_THING_RE.findall(_straight(" . ".join([claim, *about]))):
            plain = normalize_text(thing)
            if (
                len(plain) > 5
                and thing in own
                and name not in plain
                and plain not in name
                and not any(place in plain for place in BIG_PLACES)
                # "Real Estate" is on every developer's site. "Harbour Heights" isn't.
                and not {word.lower() for word in thing.split()} <= ordinary
            ):
                return True

        seen = [normalize_text(item) for item in [*cited, *(about or [claim])]]
        signs = places | {normalize_text(identity["contact_name"]), normalize_text(home)}
        # "Nigeria" should also find "Nigerian", but "uk" shouldn't find "Ukraine".
        sign = re.compile("|".join(rf"\b{re.escape(item)}" + (r"\b" if len(item) < 4 else "") for item in signs if item))
        return any(sign.search(text) for text in seen)


def _near(name: str, text: str) -> list[str]:
    """The parts of a page around the company's name, because the rest can be about anyone."""
    words = r"\W+".join(map(re.escape, name.split()))
    named = [found.start() for found in re.finditer(rf"\b{words}\b", text, re.IGNORECASE)] if words else []
    return [text[max(0, at - 400) : at + 400] for at in named] or [text[:2000]]


def _days_in(text: str, today: date) -> set[date]:
    """Every day written on a page. One with no year is the nearest, and usually a past one."""
    return set().union(*(days for _, days in written_days(text, today)))


def written_days(text: str, today: date) -> list[tuple[str, set[date]]]:
    """Each day written in a text, and what it can mean."""
    found_days: list[tuple[str, set[date]]] = []
    days: set[date] = set()

    def start(written: str) -> None:
        nonlocal days
        days = set()
        found_days.append((written, days))

    def add(year: str | int, month: int, day: str | int, nearest: bool = False) -> None:
        try:
            item = date(int(year), month, int(day))
        except ValueError:
            return
        if not nearest or -270 <= (item - today).days <= 95:
            days.add(item)

    words = normalize_text(text)
    for found in WRITTEN_DAY_RE.finditer(words):
        month = MONTHS.index((found["month"] or found["first"])[:3]) + 1
        day = found["day"] or found["second"]
        start(found[0])
        if year := found["year"] or found["later"]:
            add(year, month, day)
        else:
            for year in (today.year - 1, today.year, today.year + 1):
                add(year, month, day, nearest=True)
    for found in re.finditer(r"\b(\d{4}) (\d{2}) (\d{2})\b", words):
        start(found[0])
        add(found[1], int(found[2]), found[3])
    for found in re.finditer(rf"\b(\d{{1,2}}) (\d{{1,2}}) ({_YEAR})\b", words):
        start(found[0])
        # 4/12/2026 is read both ways round.
        add(found[3], int(found[2]), found[1])
        add(found[3], int(found[1]), found[2])
    return found_days


def _age_fits(text: str, day: date, today: date) -> bool:
    """Whether "3 weeks ago" on a page could be this day."""
    for age in AGE_RE.finditer(text):
        unit = AGE_DAYS[(age[2] or age[3])[0].lower()]
        if abs((today - day).days - int(age[1]) * unit) <= max(1, unit - 1):
            return True
    return False


def _straight(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("‘", "'"))


def _spelled(day: date) -> re.Pattern[str]:
    month = day.strftime("%B").lower()
    short = month[:3]
    return re.compile(
        rf"\b0?{day.day}(?:st|nd|rd|th)? (?:{month}|{short}) {day.year}\b"
        rf"|\b(?:{month}|{short}) 0?{day.day}(?:st|nd|rd|th)? {day.year}\b"
        rf"|\b{day.year} {day.month:02d} {day.day:02d}\b"
    )


def _address(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", url.strip().lower()).rstrip("/.")


# One process runs one lead at a time, so one record is enough.
pages = PagesRead()
