"""Decide whether a source or claim is about the lead company.

Look-alikes — a shared ticker, acronym, or similar name that belongs to
another organisation — and general industry or sector news are not
company facts. Matching uses the lead company name, website, and other
lead fields. A short acronym that is part of the company's own name is
kept when the claim is about that company.
"""

from __future__ import annotations

import re
from typing import Any, Mapping
from urllib.parse import urlparse

LEGAL_SUFFIXES = {
    "limited", "ltd", "inc", "plc", "llc", "corp", "corporation",
    "company", "co", "group", "holdings", "plc.",
}
GENERIC_NAME_TOKENS = {
    "africa", "nigeria", "ghana", "kenya", "international", "global",
    "services", "service", "solutions", "solution", "technologies",
    "technology", "systems", "partners", "ventures", "the", "and",
    "of", "for", "west", "east", "north", "south", "new",
}
PLACE_OR_COMMON = GENERIC_NAME_TOKENS | {
    "lagos", "london", "nairobi", "accra", "dubai", "united", "kingdom",
    "states", "linkedin", "crunchbase", "google", "news", "report",
    "company", "limited", "source", "https", "http", "www",
    "january", "february", "march", "april", "june", "july", "august",
    "september", "october", "november", "december",
    "uk", "usa", "uae", "nigeria", "ghana", "kenya", "england",
    "scotland", "wales",
}
LABEL_TOKENS = {
    "offer", "product", "service", "services", "description", "structure",
    "core", "target", "segment", "presence", "overview", "name", "legal",
    "full", "former", "founded", "year", "headquarters", "location",
    "size", "employee", "employees", "count", "range", "contact",
    "person", "primary", "operations", "additional", "mentioned",
    "industry", "industries", "secondary", "revenue", "estimated",
    "bounds", "confidence", "level", "high", "low", "mid", "consumer",
    "facing", "pathways", "ownership", "opportunities", "differentiators",
    "model", "emphasis", "costs", "gaps", "gap", "signals", "signal",
    "conflicts", "conflict", "input", "item", "researched", "flag",
    "intelligence", "compiled", "date", "positions", "focuses",
    "announced", "despite", "advertised", "confusion", "specific",
    "development", "build", "land", "buy", "representation", "housing",
    "finance", "advisory", "real", "estate", "property", "corporate",
    "programme", "program", "tracks", "partnership", "lines",
    "institutional", "observation", "entry", "market", "brand",
    "repositioning", "visibility", "deficiency", "differentiators",
    "sources", "source", "lead", "research", "quality", "checks",
    "this", "that", "these", "those", "with", "from", "into",
}
DEMONYM_TOKENS = {
    "nigerian", "nigerians", "ghanaian", "ghanaians", "kenyan", "kenyans",
    "british", "african", "africans", "english", "european", "europeans",
    "diaspora",
}
DEMONYM_SUFFIX_RE = re.compile(
    r"(?:ians?|ese|ish|ean|eans)$",
    re.IGNORECASE,
)
LEGAL_NEAR_RE = re.compile(
    r"\b(?:limited|ltd|inc|plc|llc|corp|corporation|company)\b",
    re.IGNORECASE,
)

# The country a web address belongs to. Endings such as .co or .io are used everywhere, so they're left out.
COUNTRY_ENDINGS = {
    "ae": "united arab emirates", "au": "australia", "bj": "benin", "br": "brazil", "bw": "botswana",
    "ca": "canada", "ch": "switzerland", "ci": "ivory coast", "cm": "cameroon", "de": "germany",
    "eg": "egypt", "es": "spain", "et": "ethiopia", "fr": "france", "gh": "ghana", "ie": "ireland",
    "in": "india", "it": "italy", "ke": "kenya", "ma": "morocco", "mu": "mauritius", "mw": "malawi",
    "mz": "mozambique", "na": "namibia", "ng": "nigeria", "nl": "netherlands", "nz": "new zealand",
    "pt": "portugal", "rw": "rwanda", "sa": "saudi arabia", "se": "sweden", "sg": "singapore",
    "sl": "sierra leone", "sn": "senegal", "tn": "tunisia", "tz": "tanzania", "ug": "uganda",
    "uk": "united kingdom", "za": "south africa", "zm": "zambia", "zw": "zimbabwe",
}
# A company's own site can name these for its customers abroad, so they don't show whose news it is.
BIG_PLACES = {
    "abu dhabi", "cape town", "hong kong", "ivory coast", "las vegas", "long island", "los angeles",
    "new jersey", "new york", "new zealand", "north america", "san francisco", "saudi arabia",
    "south africa", "south korea", "united arab emirates", "united kingdom", "united states",
    "washington dc", "west africa",
}
PLACE_WORDS = {"headquarters", "head office", "office", "offices", "head", "global", "remote", "west africa", "africa", "online"}
OTHER_NAMES = (
    {"united kingdom", "uk", "england", "britain"},
    {"united states", "usa", "u s", "american"},
    {"united arab emirates", "uae"},
    {"ivory coast", "cote d ivoire"},
)
NAMED_THING_RE = re.compile(r"\b[A-Z][\w&'’-]*(?:\s+[A-Z][\w&'’-]*)+")
HOME_LINE_RE = re.compile(
    r"headquarters|\bhq\b|head office|based in|geograph|\boffices?\b|locations?\b", re.IGNORECASE
)
CUSTOMER_LINE_RE = re.compile(r"diaspora|buyer|customer|client|investor|serv(?:es|ing)|target|export", re.IGNORECASE)

URL_RE = re.compile(r"https?://[^\s\]\)>\"']+", re.IGNORECASE)
TICKER_URL_RE = re.compile(
    r"(?:/ticker/|/quote/|/symbol/|finance\.yahoo\.|/investing/stock/|"
    r"marketwatch\.com/.*/(?:investing|stock)|altindex\.com/ticker/)",
    re.IGNORECASE,
)
ASSOCIATION_RE = re.compile(
    r"\b(?:associated with|linked to|related to|tied to|"
    r"same (?:ticker|acronym|symbol|name) as|"
    r"shares (?:the |an |a )?(?:ticker|acronym|symbol|name)|"
    r"ticker(?:\s+symbol)?)\b",
    re.IGNORECASE,
)
SECTOR_GAP_RE = re.compile(
    r"(?:specific|company[- ]specific|direct)?\s*"
    r"(?:funding |financial |revenue |company )?"
    r"(?:details|figures|news|data|information)?\s*"
    r"(?:for|about|on)\b.{0,80}?"
    r"(?:weren't|were not|wasn't|was not|could not be|cannot be|"
    r"not)\s+(?:found|available|confirmed|disclosed)",
    re.IGNORECASE,
)
SECTOR_NEWS_RE = re.compile(
    r"\b(?:broader|wider|general(?!\s+manager)|overall)\b.{0,40}"
    r"\b(?:industry|sector|landscape|market|investment|trend)|"
    r"\b(?:industry|sector)\s+(?:news|trend|landscape|outlook)|"
    r"\bacross (?:the )?(?:industry|sector|africa|the market)\b|"
    r"\binvestment landscape\b",
    re.IGNORECASE,
)
COMPANY_EVENT_RE = re.compile(
    r"\b(?:announc\w*|launch\w*|rais\w*|hir\w*|appoint\w*|open\w*|"
    r"partner\w*|rebrand\w*|expand\w*|acqui\w*|unveil\w*|introduc\w*|"
    # "Advert for Site Supervisor" names a job, not another company.
    r"advert\w*|vacanc\w*|recruit\w*|job (?:post|listing|opening)\w*)\b",
    re.IGNORECASE,
)
MULTIWORD_ORG_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&.'’-]+(?:\s+[A-Z][A-Za-z0-9&.'’-]+)+)\b"
)
CAPITALISED_WORD_RE = re.compile(r"\b([A-Z][A-Za-z0-9&.'’-]{2,})\b")
NOT_THIS_COMPANY_TAG = "[not this company]"
NOT_THIS_COMPANY_RE = re.compile(r"\[not this company\]", re.IGNORECASE)


def _normalize(value: str) -> str:
    text = (value or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def website_host(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    host = urlparse(raw).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _lead_mapping(lead: Any) -> dict[str, str]:
    if lead is None:
        return {}
    if isinstance(lead, Mapping):
        return {str(k): "" if v is None else str(v) for k, v in lead.items()}
    keys = (
        "company_name",
        "company_website",
        "website",
        "location",
        "industry",
        "contact_name",
        "notes",
    )
    return {key: str(getattr(lead, key, "") or "") for key in keys}


def company_name_tokens(company_name: str) -> list[str]:
    tokens = [
        token
        for token in _normalize(company_name).split()
        if token and token not in LEGAL_SUFFIXES
    ]
    return tokens


def distinctive_company_tokens(company_name: str, website: str = "") -> set[str]:
    tokens = {
        token
        for token in company_name_tokens(company_name)
        if token not in GENERIC_NAME_TOKENS
    }
    host = website_host(website)
    if host:
        stem = host.split(".")[0]
        if stem and stem not in GENERIC_NAME_TOKENS:
            tokens.add(stem)
    return tokens


def lead_identity(lead: Any = None, report: str = "") -> dict[str, str]:
    data = _lead_mapping(lead)
    name = (data.get("company_name") or "").strip()
    website = (data.get("company_website") or data.get("website") or "").strip()
    if not name:
        heading = re.search(r"^#\s+(.+)$", report or "", re.MULTILINE)
        if heading:
            name = re.split(r"\s+[—\-–:]\s+", heading.group(1), maxsplit=1)[0].strip()
    return {
        "company_name": name,
        "company_website": website,
        "location": (data.get("location") or "").strip(),
        "industry": (data.get("industry") or "").strip(),
        "contact_name": (data.get("contact_name") or "").strip(),
        "notes": (data.get("notes") or "").strip(),
    }


def site_country(host: str) -> str:
    """The country in an address, whether at the end (example.com.ng) or the start (ng.example.com)."""
    parts = host.split(".")
    if len(parts) < 2:
        return ""
    return COUNTRY_ENDINGS.get(parts[-1]) or (COUNTRY_ENDINGS.get(parts[0], "") if len(parts) > 2 else "")


def home_places(identity: Mapping[str, str], report: str = "") -> set[str]:
    """Where the lead's company is: from the lead, its web address, and its own site as the report quotes it."""
    host = website_host(identity.get("company_website", ""))
    written = [identity.get("location", "")]
    in_places = False
    for line in (report or "").splitlines():
        if line.startswith("#"):
            in_places = bool(re.search(r"geograph|location", line, re.IGNORECASE))
            continue
        if not (in_places or HOME_LINE_RE.search(line)) or CUSTOMER_LINE_RE.search(line):
            continue
        if host and any(website_host(url) == host for url in URL_RE.findall(line)):
            body = re.sub(r"\[[^\]]*\]", "", line)
            written += re.findall(r"[A-Z][\w'’-]+(?:\s+[A-Z][\w'’-]+)*", body.rpartition(":")[2])
    places = {
        _normalize(part)
        for text in written
        for part in re.split(r"[,/;&()|]|\band\b", text)
    }
    # "Harbour Phase 1" is in Harbour, which is all that most pages say.
    places |= {re.sub(r"\s+(?:phase|zone|sector|block|extension|ext)\b.*$", "", place) for place in places}
    places.add(site_country(host))
    ignored = PLACE_WORDS | {" ".join(company_name_tokens(identity.get("company_name", "")))}
    places = {
        place
        for place in places
        if (len(place) > 3 or place in {"uk", "usa", "uae"}) and place not in ignored and not LABEL_TOKENS & set(place.split())
    }
    for names in OTHER_NAMES:
        if places & names:
            places |= names
    return places


def mentions_lead_company(text: str, identity: Mapping[str, str] | None) -> bool:
    if not identity:
        return False
    haystack = _normalize(text)
    if not haystack:
        return False
    name = identity.get("company_name") or ""
    core_name = " ".join(company_name_tokens(name))
    if core_name and core_name in haystack:
        return True
    host = website_host(identity.get("company_website") or "")
    if host and _normalize(host.replace(".", " ")) in haystack:
        return True
    if host and host.split(".")[0] and host.split(".")[0] in haystack:
        return True
    distinctive = distinctive_company_tokens(name, identity.get("company_website") or "")
    long_tokens = {token for token in distinctive if len(token) >= 4}
    if long_tokens and all(token in haystack.split() or token in haystack for token in long_tokens):
        return True
    return False


def _name_overlaps_lead(candidate: str, identity: Mapping[str, str]) -> bool:
    cand = _normalize(candidate)
    if not cand:
        return True
    lead_name = _normalize(identity.get("company_name") or "")
    if cand in lead_name or lead_name in cand:
        return True
    lead_tokens = set(company_name_tokens(identity.get("company_name") or ""))
    cand_tokens = set(cand.split())
    if cand_tokens and cand_tokens <= lead_tokens:
        return True
    contact = _normalize(identity.get("contact_name") or "")
    if contact and (cand in contact or contact in cand):
        return True
    location = _normalize(identity.get("location") or "")
    if location and cand in location:
        return True
    return False


def _token_is_non_org(token: str) -> bool:
    lower = _normalize(token)
    if not lower:
        return True
    if (
        lower in PLACE_OR_COMMON
        or lower in LABEL_TOKENS
        or lower in LEGAL_SUFFIXES
        or lower in DEMONYM_TOKENS
        or lower in GENERIC_NAME_TOKENS
    ):
        return True
    if DEMONYM_SUFFIX_RE.search(lower) and lower not in {"express"}:
        # Demonyms such as Nigerians are not organisations. Keep ordinary
        # name tokens that only happen to end with those letters when they
        # are part of a longer organisation name checked separately.
        if lower.endswith(("ians", "ian", "ese", "ean", "eans")):
            return True
    return False


def _looks_like_organisation_name(name: str, raw: str = "") -> bool:
    tokens = [token for token in _normalize(name).split() if token]
    if not tokens:
        return False
    meaningful = [token for token in tokens if not _token_is_non_org(token)]
    if not meaningful:
        return False
    if len(tokens) == 1:
        word = name.strip()
        lower = meaningful[0]
        if word.isupper() and len(lower) >= 3:
            return True
        nearby = raw or ""
        if LEGAL_NEAR_RE.search(nearby) and re.search(
            rf"\b{re.escape(word)}\b.{{0,24}}\b(?:limited|ltd|inc|plc|llc|corp|corporation)\b",
            nearby,
            re.IGNORECASE,
        ):
            return True
        return False
    # Multi-word names need at least two organisation-like tokens, so
    # labels and places such as "Kent Presence" or "The UK" do not count.
    return len(meaningful) >= 2


def other_organization_names(text: str, identity: Mapping[str, str] | None) -> list[str]:
    if not identity or not (identity.get("company_name") or identity.get("company_website")):
        return []
    found: list[str] = []
    raw = text or ""
    for match in MULTIWORD_ORG_RE.finditer(raw):
        name = match.group(1).strip()
        if _name_overlaps_lead(name, identity):
            continue
        if not _looks_like_organisation_name(name, raw):
            continue
        if name not in found:
            found.append(name)
    lead_tokens = set(company_name_tokens(identity.get("company_name") or ""))
    distinctive = distinctive_company_tokens(
        identity.get("company_name") or "",
        identity.get("company_website") or "",
    )
    for match in CAPITALISED_WORD_RE.finditer(raw):
        word = match.group(1)
        lower = _normalize(word)
        if (
            not lower
            or lower in lead_tokens
            or lower in distinctive
            or _token_is_non_org(lower)
            or len(lower) < 3
        ):
            continue
        if _name_overlaps_lead(word, identity):
            continue
        if not _looks_like_organisation_name(word, raw):
            continue
        # Skip sentence-start ordinary words that are not clearly an organisation.
        if word[0].isupper() and not word.isupper() and " " not in word:
            prefix = raw[: match.start()].rstrip()
            if not prefix or prefix[-1] in ".!?\n:":
                continue
        if word not in found and not any(word in item for item in found):
            found.append(word)
    return found


def _urls(text: str) -> list[str]:
    return [match.rstrip(".,;:)") for match in URL_RE.findall(text or "")]


def has_ticker_source(text: str) -> bool:
    return any(TICKER_URL_RE.search(url) for url in _urls(text)) or bool(
        TICKER_URL_RE.search(text or "")
    )


def looks_like_lookalike_claim(text: str, identity: Mapping[str, str] | None) -> bool:
    """True when the claim is about another organisation that only resembles the lead."""
    if not identity or not (identity.get("company_name") or "").strip():
        return False
    raw = text or ""
    others = other_organization_names(raw, identity)
    ticker = has_ticker_source(raw)
    associated = bool(ASSOCIATION_RE.search(raw))
    mentions_lead = mentions_lead_company(raw, identity)

    # Association wording such as "tied to" is a look-alike clue only when a
    # real other organisation is named. Labels, demonyms, and places do not
    # count as that organisation.
    if ticker and others:
        return True
    if associated and others:
        return True
    if ticker and not mentions_lead:
        return True
    # A different organisation is the grammatical subject of the fact.
    if others and mentions_lead and associated:
        return True
    subject = re.search(
        r"\b(?:show(?:s|ed)? that|according to|for)\s+([A-Z][\w.&'’\-]+(?:\s+[A-Z][\w.&'’\-]+)*)",
        raw,
    )
    if subject and others:
        subject_name = subject.group(1)
        if any(_normalize(subject_name) in _normalize(other) or _normalize(other) in _normalize(subject_name) for other in others):
            if associated or ticker or not mentions_lead:
                return True
            # "show that OtherCo, associated with Lead" is already covered.
            # "show that OtherCo has 587 postings" while Lead is only nearby.
            if mentions_lead and not COMPANY_EVENT_RE.search(raw):
                return True
    return False


def looks_like_sector_news_claim(text: str, identity: Mapping[str, str] | None) -> bool:
    """True when sector or industry news is standing in for company news."""
    raw = text or ""
    if not SECTOR_NEWS_RE.search(raw) and not SECTOR_GAP_RE.search(raw):
        return False
    mentions_lead = mentions_lead_company(raw, identity) if identity else False
    company_event = bool(COMPANY_EVENT_RE.search(raw))
    if SECTOR_GAP_RE.search(raw) and SECTOR_NEWS_RE.search(raw):
        return True
    if SECTOR_NEWS_RE.search(raw) and not company_event:
        # Industry colour next to a named company event is still company news.
        if mentions_lead and company_event:
            return False
        if not mentions_lead:
            return True
        # Company is named only as the missing subject of sector news.
        if SECTOR_GAP_RE.search(raw) or re.search(
            r"\b(?:weren't|were not|not) found\b", raw, re.IGNORECASE
        ):
            return True
        if not company_event:
            return True
    return False


def claim_is_about_company(text: str, identity: Mapping[str, str] | None) -> bool:
    if NOT_THIS_COMPANY_RE.search(text or ""):
        return False
    if looks_like_lookalike_claim(text, identity):
        return False
    if looks_like_sector_news_claim(text, identity):
        return False
    return True


def line_is_not_this_company(line: str) -> bool:
    return bool(NOT_THIS_COMPANY_RE.search(line or ""))
