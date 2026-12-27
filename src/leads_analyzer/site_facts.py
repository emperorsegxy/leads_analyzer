"""
What a company's own website shows, and whether an email is right to say something is missing.

A real email said client comments were hard to find on a site with seven of them on its homepage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from leads_analyzer.company_identity import lead_identity
from leads_analyzer.own_reading import MAX_SITE_PAGES, readable_site
from leads_analyzer.pages_read import PagesRead

HEADING = "## What Their Website Shows"
UNREAD = "Their website couldn't be opened, so nothing can be said to be missing from it."


@dataclass(frozen=True)
class Topic:
    label: str
    on_site: re.Pattern[str]  # In a page's headings, links or address.
    in_text: re.Pattern[str] | None  # Clear enough to count anywhere on the page.
    in_email: re.Pattern[str]
    credited: re.Pattern[str]  # The email says it's there.


def _topic(label: str, on_site: str, in_email: str, credited: str, in_text: str = "") -> Topic:
    def pattern(text: str) -> re.Pattern[str]:
        return re.compile(text, re.IGNORECASE)

    return Topic(label, pattern(on_site), pattern(in_text) if in_text else None, pattern(in_email), pattern(credited))


_CLIENT = r"(?:client|customer|buyer|homeowner|owner|patient|guest)s?'?s?'?"
TOPICS = (
    _topic(
        "Client testimonials or reviews",
        r"testimonial|\breviews?\b|(?:clients|customers) (?:say|think)|(?:client|customer|success) stor|trusted by",
        rf"testimonials?|\breviews?\b|{_CLIENT} (?:own )?(?:words?|voices?|quotes?|feedback|comments?|stor(?:y|ies)|accounts?)"
        rf"|(?:words?|quotes?|comments?|feedback|line|account) (?:or two )?from (?:the|a|your|their|that|each|past|real) (?:\w+ )?{_CLIENT}"
        rf"|(?:hear|hearing) from (?:the|a|your|their|past|real)?\s?{_CLIENT}",
        r"testimonials?|\breviews?\b",
        r"testimonial",
    ),
    _topic(
        "Finished work",
        r"portfolio|\bprojects?\b|gallery|case stud|(?:recent|our|past) work\b|work we have done|before (?:and|&) after",
        r"portfolio|\bprojects?\b|gallery|case stud|(?:finished|completed|delivered|past|recent) (?:\w+ ){0,2}"
        r"(?:rooms?|kitchens?|homes?|work|jobs?|pieces?|installations?|builds?|results?|examples?)|before[- ](?:and|&)[- ]after",
        r"portfolio|\bprojects? (?:page|section|gallery)|(?:your|the) (?:\w+ )?projects|gallery|case stud|photos",
        r"\bportfolio\b|case stud(?:y|ies)",
    ),
    _topic(
        "Prices",
        r"\bpricing\b|\bprices?\b|price list|\bplans\b",
        r"\bpricing\b|\bprices?\b|price list",
        r"\bpricing\b|\bprices?\b",
    ),
    _topic(
        "A blog or news",
        r"\bblog\b|\bnews\b|\binsights\b|\barticles?\b",
        r"\bblog\b|\barticles?\b|\binsights page\b|\bnews (?:page|section)\b",
        r"\bblog\b|\barticles?\b|\bnews (?:page|section)\b",
    ),
    _topic(
        "A way to book or ask for a quote",
        r"\bbook (?:a|an|your|now)\b|(?:get|request) (?:a |your )?(?:free )?(?:quote|consultation|demo)|free (?:quote|consultation)",
        r"(?:quote|booking|consultation|enquiry|contact) (?:form|button|page)|way to (?:book|get a quote|enquire)",
        r"(?:quote|booking|consultation|enquiry|contact) (?:form|button|page)|free (?:quote|consultation)",
    ),
)


def add_site_section(report: str, lead: Any, seen: PagesRead) -> str:
    """Adds what the company's own pages show, so nobody has to guess what's there."""
    website = lead_identity(lead)["company_website"]
    if not website:
        return report
    section = [HEADING, ""]
    if not readable_site(website, seen):
        section.append(f"- {UNREAD}")
    else:
        opened = seen.site(website)[: MAX_SITE_PAGES + 8]
        for topic in TOPICS:
            if spots := [spot for page in opened if (spot := _seen_on(topic, *page))]:
                places = "; ".join(f"{name}" + (f' ("{words}")' if words else "") for name, words, _ in spots[:3])
                section.append(f"- {topic.label}: on {places} [source: {spots[0][2]}]")
        missing = [topic.label for topic in TOPICS if not any(_seen_on(topic, *page) for page in opened)]
        if missing:
            names = "; ".join(missing)
            section.append(f"- Not seen on the {len(opened)} page{'s' * (len(opened) != 1)} opened: {names}")
    body, mark, checks = report.partition("\n---\n\n## Research Quality Checks")
    return f"{body.rstrip()}\n\n" + "\n".join(section) + "\n" + mark + checks


def _seen_on(topic: Topic, address: str, text: str, outline: Any) -> tuple[str, str, str] | None:
    path = urlsplit(address).path.strip("/")
    name = f"the {re.sub(r'[-_/]+', ' ', path)} page" if path else "the homepage"
    if words := next((item for item in outline.headings if topic.on_site.search(item)), None):
        return name, words.replace('"', "'"), address
    if topic.on_site.search(re.sub(r"[-_/]", " ", path)) or (topic.in_text and topic.in_text.search(text)):
        return name, "", address
    link = next(((words, link) for words, link in outline.links if words and topic.on_site.search(words)), None)
    return (name, link[0].replace('"', "'"), link[1] if urlsplit(link[1]).netloc == urlsplit(address).netloc else address) if link else None


ABSENT_RE = re.compile(
    r"\b(?:less|barely|hardly|rarely) (?:visible|obvious|clear|shown)|\bhard(?:er)? (?:\w+ ){0,3}?to (?:find|see|spot|tell)"
    r"|(?:\bnot\b|n't\b) (?:\w+ ){0,3}?(?:visible|shown|there|obvious|see|seeing|find|spot|have|show|include|feature|appear)\b"
    r"|\b(?:missing|absent|nowhere|buried|invisible|lacks?|lacking|thin)\b"
    r"|\bthere(?:'s| is| are) (?:no|little|few)\b|\bno (?:sign|trace|mention|visible|obvious|clear)\b|\bhas no\b|\bwithout (?:a|any)\b"
    r"|\b(?:few|little) (?:\w+ ){0,3}?(?:testimonials?|reviews?|projects?|photos)",
    re.IGNORECASE,
)
# "Site teams" and "site visits" are about building sites.
ON_SITE_RE = re.compile(
    r"\b(?:web ?site|(?:your|the|their|\w+'s) site(?! (?:team|visit|manager|supervis|work|crew|staff|meeting|office|foreman))"
    r"|home ?page|page|online|from (?:the )?outside|visible|equivalent)\b",
    re.IGNORECASE,
)


def absence_issues(email: str, report: str) -> list[str]:
    """Claims that something is missing from the company's site when it's there, or nobody could look."""
    _, found, section = report.partition(HEADING)
    if not found:  # From before the engine read their site.
        return []
    section = re.split(r"^#|^---", section, maxsplit=1, flags=re.MULTILINE)[0]
    unread = UNREAD in section
    sentences = re.split(r"(?<=[.?!])\s+|\n+", re.sub(r"[’‘]", "'", email))
    issues: list[str] = []
    for at, sentence in enumerate(sentences):
        absent = ABSENT_RE.search(sentence)
        if not absent or not ON_SITE_RE.search(" ".join(sentences[max(0, at - 1) : at + 1])):
            continue
        for topic in TOPICS:
            if not topic.in_email.search(sentence):
                continue
            line = re.search(rf"^- {re.escape(topic.label)}: (.+?)(?: \[source.*)?$", section, re.MULTILINE)
            others = [item for item in sentences if item is not sentence and not ABSENT_RE.search(item)]
            before = sentence[: absent.start()]  # "You have testimonials, but none sit beside the rooms."
            if re.search(r"\b(?:but|though|although|yet|while)\b", before):
                others.append(before)
            credited = topic.credited.search(" ".join(others))
            if unread:
                issues.append(
                    f"The email says something is missing from their website, but the site couldn't be opened: '{sentence.strip()}'. "
                    "Take that claim out."
                )
            elif line and not credited:
                issues.append(
                    f"The email suggests {topic.label.lower()} can't be found on their site ('{sentence.strip()}'), but it's {line[1]}. "
                    "Say what is there first, then what could be better, or drop the claim."
                )
    return list(dict.fromkeys(issues))
