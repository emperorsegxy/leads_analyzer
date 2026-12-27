"""
What a company's own website shows, and a check that nobody says something is missing from it.

Reading some pages can show that something is there. It can never show that it isn't: two real emails
told companies their reviews were hard to find when both had them on the homepage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from leads_analyzer.company_identity import lead_identity
from leads_analyzer.own_reading import readable_site
from leads_analyzer.pages_read import PagesRead

HEADING = "## What Their Website Shows"
UNREAD = "Their website couldn't be opened, so nothing is known about what's on it."
NOT_ALL = "This lists only what was found. Never say or hint that something is missing from their site."


@dataclass(frozen=True)
class Topic:
    label: str
    on_site: re.Pattern[str]  # In a page's headings, links or address.
    in_text: re.Pattern[str] | None  # Clear enough to count anywhere on the page.
    in_email: re.Pattern[str]


def _topic(label: str, on_site: str, in_email: str, in_text: str = "") -> Topic:
    def pattern(text: str) -> re.Pattern[str]:
        return re.compile(text, re.IGNORECASE)

    return Topic(label, pattern(on_site), re.compile(in_text, re.IGNORECASE) if in_text else None, pattern(in_email))


_CLIENT = r"(?:client|customer|buyer|homeowner|owner|patient|guest)s?'?s?'?"
TOPICS = (
    _topic(
        "Client testimonials or reviews",
        r"testimonial|\breviews?\b|(?:clients|customers|people|they) (?:\w+ )?(?:say|think|said|love)|(?:client|customer|success) stor"
        r"|trusted by|loved by|kind words|wall of love|happy (?:clients|customers)|(?:client|customer) (?:feedback|love|satisfaction)",
        rf"testimonials?|\breviews?\b|{_CLIENT} (?:own )?(?:words?|voices?|quotes?|feedback|comments?|stor(?:y|ies)|accounts?)"
        rf"|(?:words?|quotes?|comments?|feedback|line|account) (?:or two )?from (?:the|a|your|their|that|each|past|real) (?:\w+ )?{_CLIENT}"
        rf"|(?:hear|hearing) from (?:the|a|your|their|past|real)?\s?{_CLIENT}",
        # A quote with a name under it: "— Laila A."
        r"testimonial|(?:client|customer) reviews|loved by (?:our|\d)|[\"”][^\"“”]{0,20}\n\s*[—–-]\s?[A-Z][\w'’-]+(?: [A-Z][\w'’.-]*){0,2}\s*\n",
    ),
    _topic(
        "Finished work",
        r"portfolio|\bprojects?\b|gallery|case stud|(?:recent|our|past) work\b|work we have done|before (?:and|&) after",
        r"portfolio|\bprojects?\b|gallery|case stud|(?:finished|completed|delivered|past|recent) (?:\w+ ){0,2}"
        r"(?:rooms?|kitchens?|homes?|work|jobs?|pieces?|installations?|builds?|results?|examples?)|before[- ](?:and|&)[- ]after",
        r"\bportfolio\b|case stud(?:y|ies)",
    ),
    _topic(
        "Prices",
        r"\bpricing\b|\bprices?\b|price list|\bplans\b",
        r"\bpricing\b|\bprices?\b|price list",
    ),
    _topic(
        "A blog or news",
        r"\bblog\b|\bnews\b|\binsights\b|\barticles?\b",
        r"\bblog\b|\barticles?\b|\binsights page\b|\bnews (?:page|section)\b",
    ),
    _topic(
        "A way to book or ask for a quote",
        r"\bbook (?:a|an|your|now)\b|(?:get|request) (?:a |your )?(?:free )?(?:quote|consultation|demo)|free (?:quote|consultation)",
        r"(?:quote|booking|consultation|enquiry|contact) (?:form|button|page)|way to (?:book|get a quote|enquire)",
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
        opened = seen.site(website)
        for topic in TOPICS:
            if spots := [spot for page in opened if (spot := _seen_on(topic, *page))]:
                places = "; ".join(f"{name}" + (f' ("{words}")' if words else "") for name, words, _ in spots[:3])
                section.append(f"- {topic.label}: on {places} [source: {spots[0][2]}]")
        section.append(f"- {NOT_ALL}")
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
    r"|(?:\bnot\b|n't\b|\bnever\b) (?:\w+ ){0,3}?(?:visible|shown|there|obvious|see|seeing|seen|find|found|spot|have|show|include|feature"
    r"|appear|turn(?:ed)? up|come (?:up|across)|surface|locate|carry|offer|list|mention|say|explain|name)\b"
    r"|\b(?:missing|absent|nowhere|buried|invisible|lacks?|lacking|thin)\b"
    r"|\bthere(?:'s| is| are| was| were) (?:no|little|few)\b|\bno (?:sign|trace|mention|visible|obvious|clear|on-?site|public)\b"
    r"|\b(?:has|have|had|found|saw|see|shows?|with) (?:no|little|few|nothing)\b|\bwithout (?:a|any|anything)\b"
    r"|\bnone (?:of|sit|are|were)\b|\b(?:few|little|no) (?:\w+ ){0,3}?(?:testimonials?|reviews?|projects?|photos|proof)",
    re.IGNORECASE,
)
# "Site teams" and "site visits" are about building sites.
ON_SITE_RE = re.compile(
    r"\b(?:web ?sites?|on-?site|(?:your|the|their|its|\w+'s) site(?! (?:team|visit|manager|supervis|work|crew|staff|meeting|office|foreman|audit))"
    r"|site audit|home ?page|(?:web |\d+ |your \w+ |gifting |product )pages?|online|from (?:the )?outside)\b",
    re.IGNORECASE,
)
MAYBE_RE = re.compile(r"\b(?:if|when|whether|suppose)\b|\?\s*$", re.IGNORECASE)
ELSEWHERE_RE = re.compile(r"\b(?:google|search(?:es)?|results?)\b", re.IGNORECASE)


OLD_PROOF_RE = re.compile(
    r"\bnothing recent(?:\s+to\s+(?:validate|go on|show|see|check))?\b"
    r"|\b(?:buyers?|customers?|clients?) (?:have|has) nothing recent\b"
    r"|\b(?:(?:six|seven|eight|nine|ten)|[3-9]|\d{2,})[- ]year[- ]old "
    r"(?:proof|testimonials?|reviews?|case stud(?:y|ies)|photos?|work)\b"
    r"|\boutdated proof\b",
    re.IGNORECASE,
)


def says_missing(text: str, before: str = "") -> bool:
    """Whether a sentence says or hints that something isn't on a company's website."""
    plain = re.sub(r"[’‘]", "'", text)
    if OLD_PROOF_RE.search(plain):
        return True
    if not ABSENT_RE.search(plain):
        return False
    topic = any(item.in_email.search(plain) for item in TOPICS)
    if ON_SITE_RE.search(plain):
        # "If your page doesn't show up on Google" is a question worth asking, about search.
        return topic or not (MAYBE_RE.search(plain) or ELSEWHERE_RE.search(plain))
    return topic and bool(ON_SITE_RE.search(re.sub(r"[’‘]", "'", before)))


def _sentences(text: str) -> list[str]:
    return [item for item in re.split(r"(?<=[.?!])\s+|\n+", text) if item.strip()]


def absence_issues(email: str) -> list[str]:
    """Claims that something is missing from the company's site. Reading some pages can't prove one."""
    sentences = _sentences(email)
    return [
        f"The email says or hints that something is missing from their website: '{sentence.strip()}'. Nobody can be sure of that "
        "from the pages that were read. Say what is there and what we'd build on, or leave it out."
        for before, sentence in zip(["", *sentences], sentences, strict=False)
        if says_missing(sentence, before)
    ]


def without_missing(text: str) -> str:
    """A text without the sentences that say something isn't on their site."""
    sentences = _sentences(text or "")
    kept = [s for before, s in zip(["", *sentences], sentences, strict=False) if not says_missing(s, before)]
    return text if len(kept) == len(sentences) else " ".join(kept)


def drop_missing_claims(report: str) -> str:
    """
    Takes these claims out of the research, so no score, problem or offer is built on one.
    The list of what couldn't be researched stays, because it's about us, not about them.
    """
    kept = []
    gaps = False
    for line in (report or "").splitlines():
        if line.startswith("#"):
            gaps = "gap" in line.lower()
        body = re.sub(r"\[[^\]]*\]|https?://\S+", " ", line)
        topic = any(item.in_email.search(body) or item.on_site.search(body) for item in TOPICS)
        if gaps or line.startswith("#") or not topic or not says_missing(body) or NOT_ALL in line:
            kept.append(line)
    return "\n".join(kept) + ("\n" if (report or "").endswith("\n") else "")


def drop_missing_pains(profile: Any) -> Any:
    """Problems that rest on something not being on their site. One is always kept, as a guess."""
    lists = [getattr(profile, name, None) or [] for name in ("operational_pain_points", "strategic_pain_points")]
    wrong = [pain for pains in lists for pain in pains if says_missing(f"{pain.description}")]
    if len(wrong) == sum(map(len, lists)):
        wrong = wrong[1:]
    for pains in lists:
        pains[:] = [pain for pain in pains if not any(pain is item for item in wrong)]
    for name in ("primary_trigger", "messaging_angle", "buyer_context"):
        if text := getattr(profile, name, ""):
            setattr(profile, name, without_missing(text) or "None.")
    return profile
