"""Deterministic research-report checks that do not need API keys.

Researchers are prompted to cite sources. This module then:
- marks key claims that still lack a source as unverified
- labels inferences that were written as findings
- surfaces lead-input vs research conflicts
- flags contradictory signals

Downstream crews read the annotated report, so the validator and drafter
can tell sourced claims from unsourced ones.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping

from leads_analyzer.signal_recency import (
    annotate_signal_line,
    annotate_signals,
    format_recency_notes,
    looks_like_event_line,
    looks_like_financial_table_line,
    parse_as_of_period,
    today_iso,
    utc_today,
)

QUALITY_HEADING = "## Research Quality Checks"

URL_RE = re.compile(r"https?://[^\s\]\)>\"']+", re.IGNORECASE)
SOURCE_TAG_RE = re.compile(r"\[source:\s*([^\]]+)\]", re.IGNORECASE)
UNVERIFIED_TAG_RE = re.compile(r"\[unverified(?::[^\]]*)?\]", re.IGNORECASE)
INFERENCE_TAG_RE = re.compile(r"\[inference(?::[^\]]*)?\]", re.IGNORECASE)
PLACEHOLDER_SOURCE_RE = re.compile(
    r"\[source:\s*(?:unverified|unconfirmed|unknown|none|n/?a|tbd|"
    r"not (?:publicly )?(?:available|found|disclosed)|"
    r"verified(?:\s+as\b[^\]]*)?|internal[^\]]*|"
    r"lead[ -]?(?:input|supplied)[^\]]*)\s*\]",
    re.IGNORECASE,
)
CODE_FENCE_RE = re.compile(r"^\s*```[\w-]*\s*(?:\[[^\]]*\]\s*)*$")
EMPTY_BULLET_RE = re.compile(r"^\s*(?:[-*]|\d+\.)\s*$")
TAG_ONLY_LINE_RE = re.compile(r"^\s*(?:[-*]|\d+\.)?\s*(?:\[[^\]]*\]\s*)+$")
NAMED_SOURCE_RE = re.compile(
    r"\b(?:according to|cited (?:by|in|from)|reported by|per)\s+([A-Z][\w.&'’\- ]{1,60})",
)

HEADING_RE = re.compile(r"^#{1,6}\s+")
EMPLOYEE_RANGE_RE = re.compile(
    r"(?:about\s+|approx(?:imately)?\s+|~\s*)?"
    r"(\d{1,3}(?:,\d{3})*|\d+)\s*(?:[-–—]|to)\s*"
    r"(\d{1,3}(?:,\d{3})*|\d+)"
    r"(?:\s*\+)?\s*(?:employees|staff|people|headcount)?",
    re.IGNORECASE,
)
EMPLOYEE_POINT_RE = re.compile(
    r"(?:about\s+|approx(?:imately)?\s+|~\s*)?"
    r"(\d{1,3}(?:,\d{3})*|\d+)\s*\+?\s*(?:employees|staff|people)\b",
    re.IGNORECASE,
)
MONEY_RE = re.compile(
    r"(?:USD\s*)?\$?\s*(\d+(?:\.\d+)?)\s*(billion|million|bn|m|b)?",
    re.IGNORECASE,
)

INFERENCE_PHRASES = (
    r"\bexplicit need\b",
    r"\bclear(?:ly)? needs?\b",
    r"\bobvious(?:ly)? needs?\b",
    r"\bmust (?:improve|need)\b",
    r"\bthis (?:implies|suggests|means)\b",
    r"\bsignals suggest\b",
    r"\blikely (?:means|indicates|needs)\b",
    r"\binferred\b",
    r"\bprobably\b",
)
INFERENCE_RE = re.compile("|".join(INFERENCE_PHRASES), re.IGNORECASE)

HIRING_RE = re.compile(
    r"\b(hiring|recruit(?:ing|ment)|job postings?|actively hiring|open roles?)\b",
    re.IGNORECASE,
)
NO_EXTRA_HIRING_RE = re.compile(
    r"without (?:extra |additional )?(?:hiring|headcount)|"
    r"growing without (?:extra )?hiring|"
    r"no additional (?:hiring|headcount)|"
    r"scale(?:d|s|ing)? without (?:extra |additional )?(?:hiring|headcount)",
    re.IGNORECASE,
)

SKIP_LINE_RE = re.compile(
    r"^(?:none observed\.?|n/?a|not found|unknown)\s*$",
    re.IGNORECASE,
)
GAP_HINT_RE = re.compile(
    r"could not be confirmed|not (?:publicly )?available|no audited|"
    r"no (?:independent|reliable)|research gap|unconfirmed",
    re.IGNORECASE,
)

FACT_SECTIONS = (
    "company overview",
    "geographic presence",
    "industries served",
    "revenue range",
    "products",
    "key differentiators",
    "service-relevant signals",
    "recent signals",
)

LEAD_FIELDS = (
    ("employee_count", "Employee count"),
    ("annual_revenue", "Annual revenue"),
    ("location", "Location"),
    ("industry", "Industry"),
    ("contact_name", "Contact name"),
    ("contact_title", "Contact title"),
)

PERSON_NAME_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Z]\.)?(?:\s+[A-Z][a-z]+)+)\b"
)
TITLE_PHRASE_RE = re.compile(
    r"\b("
    r"Group\s+Chief\s+Executive(?:\s+Officer)?|"
    r"Group\s+CEO|"
    r"Chief\s+Executive(?:\s+Officer)?|"
    r"CEO|"
    r"CFO|COO|CTO|CMO|"
    r"Co-?Founder|Founder|"
    r"Managing\s+Director|"
    r"President|"
    r"Chair(?:man|woman|person)?|"
    r"Country\s+Manager"
    r")\b",
    re.IGNORECASE,
)
CEO_FAMILY = {"ceo", "group ceo"}
LOCATION_LABEL_RE = re.compile(
    r"(?:\*\*)?\s*"
    r"(?:headquarters\s+location|hq\s+location|headquarters|hq|location)"
    r"\s*(?:\*\*)?\s*:\s*(?:\*\*)?\s*"
    r"(.+)",
    re.IGNORECASE,
)
BASED_IN_RE = re.compile(
    r"(?:based in|headquartered in)\s+([A-Z][\w\s,]+)",
    re.IGNORECASE,
)


@dataclass
class FactConflict:
    field: str
    label: str
    lead_value: str
    research_value: str

    def render(self) -> str:
        if self.field in {"contact_title", "contact_name", "contact_role"}:
            return (
                f"- {self.label}: lead input `{self.lead_value}` vs research "
                f"`{self.research_value}`. Treat this contact role as disputed; "
                f"do not attribute a title from research and do not overwrite "
                f"the lead contact."
            )
        return (
            f"- {self.label}: lead input `{self.lead_value}` vs research "
            f"`{self.research_value}`. Treat this field as disputed; do not "
            f"pick either figure silently."
        )


@dataclass
class ResearchQualityResult:
    report: str
    recent_signals: str
    citation_notes: str
    fact_conflicts: str
    conflicts: list[FactConflict] = field(default_factory=list)
    contradictions: list[str] = field(default_factory=list)
    unverified_claims: list[str] = field(default_factory=list)
    inferences: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    recency_notes: str = ""
    today: str = ""


def _as_mapping(lead: Any) -> dict[str, str]:
    if lead is None:
        return {}
    if isinstance(lead, Mapping):
        return {str(k): "" if v is None else str(v) for k, v in lead.items()}
    data = {}
    for key, _label in LEAD_FIELDS:
        data[key] = str(getattr(lead, key, "") or "")
    data["company_name"] = str(getattr(lead, "company_name", "") or "")
    data["contact_name"] = str(getattr(lead, "contact_name", "") or "")
    data["contact_title"] = str(getattr(lead, "contact_title", "") or "")
    return data


def extract_urls(text: str) -> list[str]:
    found: list[str] = []
    for match in URL_RE.findall(text or ""):
        cleaned = match.rstrip(".,;:)")
        if cleaned not in found:
            found.append(cleaned)
    return found


def extract_source_labels(text: str) -> list[str]:
    """Distinct sources: one entry per URL, plus named sources without a URL."""
    labels: list[str] = []
    text = PLACEHOLDER_SOURCE_RE.sub("", text or "")
    for match in SOURCE_TAG_RE.findall(text):
        label = match.strip()
        urls = extract_urls(label)
        candidates = urls or ([label] if label else [])
        for candidate in candidates:
            if candidate not in labels:
                labels.append(candidate)
    for url in extract_urls(text):
        if url not in labels:
            labels.append(url)
    return labels


def normalize_report_markup(report: str) -> str:
    """Undo LLM formatting that would otherwise read as claims or sources.

    - drops code-fence lines wrapping the report
    - turns placeholder sources such as [source: unverified] into [unverified]
    - drops bullets with no text, or with only date/status tags and no source
    """
    out: list[str] = []
    for line in (report or "").splitlines():
        if CODE_FENCE_RE.match(line) or EMPTY_BULLET_RE.match(line):
            continue
        if TAG_ONLY_LINE_RE.match(line) and not line_has_source(line):
            continue
        line = PLACEHOLDER_SOURCE_RE.sub("[unverified]", line)
        line = re.sub(r"(\[unverified\])(\s*\[unverified\])+", r"\1", line, flags=re.IGNORECASE)
        out.append(line)
    return "\n".join(out).rstrip() + ("\n" if report else "")


def line_has_source(line: str) -> bool:
    if not line:
        return False
    line = PLACEHOLDER_SOURCE_RE.sub("", line)
    if SOURCE_TAG_RE.search(line) or URL_RE.search(line):
        return True
    if NAMED_SOURCE_RE.search(line):
        return True
    return False


def line_is_unverified(line: str) -> bool:
    return bool(UNVERIFIED_TAG_RE.search(line or ""))


def line_is_inference(line: str) -> bool:
    return bool(INFERENCE_TAG_RE.search(line or ""))


def _strip_quality_block(report: str) -> str:
    text = report or ""
    marker = f"\n{QUALITY_HEADING}"
    idx = text.find(QUALITY_HEADING)
    if idx == -1:
        return text.rstrip() + ("\n" if text else "")
    # Keep any content before the quality block, including a leading heading.
    prefix = text[:idx].rstrip()
    if prefix.endswith("---"):
        prefix = prefix[:-3].rstrip()
    return prefix + "\n"


def _current_section(line: str, current: str) -> str:
    if HEADING_RE.match(line):
        return HEADING_RE.sub("", line).strip().lower()
    return current


def _is_fact_section(section: str) -> bool:
    if not section:
        return True
    return any(token in section for token in FACT_SECTIONS)


def _is_gap_section(section: str) -> bool:
    return "research gap" in (section or "")


def _looks_like_claim(line: str) -> bool:
    stripped = line.strip()
    if not stripped or HEADING_RE.match(stripped) or stripped in {"---", "***"}:
        return False
    if SKIP_LINE_RE.match(stripped.lstrip("-* ").strip()):
        return False
    body = re.sub(r"^[-*]\s+", "", stripped)
    body = re.sub(r"^\d+\.\s+", "", body)
    if len(body) < 8:
        return False
    return True


def _append_tag(line: str, tag: str) -> str:
    stripped = line.rstrip()
    if tag.lower() in stripped.lower():
        return stripped
    return f"{stripped} {tag}"


def mark_unsourced_claims(report: str) -> tuple[str, list[str]]:
    """Mark key factual lines that have no source as unverified."""
    lines = (report or "").splitlines()
    out: list[str] = []
    unverified: list[str] = []
    section = ""
    in_quality = False

    for line in lines:
        if line.strip() == QUALITY_HEADING:
            in_quality = True
        if in_quality:
            out.append(line)
            continue

        section = _current_section(line, section)
        if (
            _looks_like_claim(line)
            and _is_fact_section(section)
            and not _is_gap_section(section)
            and not GAP_HINT_RE.search(line)
            and not line_has_source(line)
            and not line_is_unverified(line)
            and not line_is_inference(line)
        ):
            tagged = _append_tag(line, "[unverified]")
            unverified.append(re.sub(r"^[-*]\s+", "", tagged).strip())
            out.append(tagged)
        else:
            out.append(line)
    return "\n".join(out).rstrip() + "\n", unverified


def label_inferences(report: str) -> tuple[str, list[str]]:
    """Label inference language that was written as a finding."""
    lines = (report or "").splitlines()
    out: list[str] = []
    inferences: list[str] = []
    in_quality = False

    for line in lines:
        if line.strip() == QUALITY_HEADING:
            in_quality = True
        if in_quality or not _looks_like_claim(line):
            out.append(line)
            continue
        if INFERENCE_RE.search(line) and not line_is_inference(line):
            tagged = _append_tag(line, "[inference: not directly stated as a public finding]")
            inferences.append(re.sub(r"^[-*]\s+", "", tagged).strip())
            out.append(tagged)
        elif line_is_inference(line):
            inferences.append(re.sub(r"^[-*]\s+", "", line).strip())
            out.append(line)
        else:
            out.append(line)
    return "\n".join(out).rstrip() + "\n", inferences


def _parse_int(value: str) -> int:
    return int(value.replace(",", ""))


def parse_employee_span(text: str) -> tuple[int, int] | None:
    if not text:
        return None
    range_match = EMPLOYEE_RANGE_RE.search(text)
    if range_match:
        low = _parse_int(range_match.group(1))
        high = _parse_int(range_match.group(2))
        return (min(low, high), max(low, high))
    point_match = EMPLOYEE_POINT_RE.search(text)
    if point_match:
        value = _parse_int(point_match.group(1))
        return (value, value)
    # Bare lead values such as "200-500".
    bare = re.fullmatch(
        r"\s*(\d{1,3}(?:,\d{3})*|\d+)\s*(?:[-–—]|to)\s*(\d{1,3}(?:,\d{3})*|\d+)\s*\+?\s*",
        text,
    )
    if bare:
        low = _parse_int(bare.group(1))
        high = _parse_int(bare.group(2))
        return (min(low, high), max(low, high))
    return None


def employee_spans_conflict(lead_span: tuple[int, int], research_span: tuple[int, int]) -> bool:
    """LinkedIn-style buckets conflict unless they match or one contains the other.

    51-200 vs 200-500 only touch at 200, so they count as a conflict.
    """
    if lead_span == research_span:
        return False
    lead_low, lead_high = lead_span
    research_low, research_high = research_span
    lead_contains = lead_low <= research_low and lead_high >= research_high
    research_contains = research_low <= lead_low and research_high >= lead_high
    return not (lead_contains or research_contains)


def _money_to_millions(amount: str, unit: str | None) -> float:
    value = float(amount)
    unit = (unit or "").lower()
    if unit in {"billion", "bn", "b"}:
        return value * 1000
    if unit in {"million", "m"}:
        return value
    # Bare numbers under 1000 in a revenue field are treated as millions
    # when the surrounding text uses $10M-style lead ranges.
    if value >= 1000:
        return value / 1_000_000
    return value


def parse_revenue_span(text: str) -> tuple[float, float] | None:
    if not text:
        return None
    values: list[float] = []
    for match in MONEY_RE.finditer(text):
        raw = match.group(0)
        if "$" not in raw and "usd" not in raw.lower():
            continue
        values.append(_money_to_millions(match.group(1), match.group(2)))
    if not values:
        # Lead payloads often look like "$10M-$50M".
        compact = re.findall(
            r"\$?\s*(\d+(?:\.\d+)?)\s*([mb]|million|billion)?",
            text,
            flags=re.IGNORECASE,
        )
        for amount, unit in compact:
            if unit or "$" in text:
                values.append(_money_to_millions(amount, unit or "m"))
    if not values:
        return None
    return (min(values), max(values))


def revenue_spans_conflict(lead_span: tuple[float, float], research_span: tuple[float, float]) -> bool:
    return lead_span[1] < research_span[0] or research_span[1] < lead_span[0]


def _normalize_text(value: str) -> str:
    text = (value or "").lower()
    text = text.replace("travels", "travel")
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def texts_conflict(lead_value: str, research_value: str) -> bool:
    lead = _normalize_text(lead_value)
    research = _normalize_text(research_value)
    if not lead or not research:
        return False
    if lead in research or research in lead:
        return False
    lead_tokens = {tok for tok in lead.split() if len(tok) > 3}
    research_tokens = {tok for tok in research.split() if len(tok) > 3}
    if lead_tokens and research_tokens and lead_tokens & research_tokens:
        return False
    return True


def _section_text(report: str, names: tuple[str, ...]) -> str:
    lines = (report or "").splitlines()
    collecting = False
    collected: list[str] = []
    for line in lines:
        if HEADING_RE.match(line):
            title = HEADING_RE.sub("", line).strip().lower()
            collecting = any(name in title for name in names)
            continue
        if collecting:
            collected.append(line)
    return "\n".join(collected)


def extract_research_employee_text(report: str) -> str:
    overview = _section_text(report, ("company overview", "overview"))
    haystack = overview or report
    span = parse_employee_span(haystack)
    if not span:
        span = parse_employee_span(report)
        haystack = report
    if not span:
        return ""
    match = EMPLOYEE_RANGE_RE.search(haystack) or EMPLOYEE_POINT_RE.search(haystack)
    return match.group(0).strip() if match else f"{span[0]}-{span[1]}"


HEADCOUNT_WORD_RE = re.compile(r"\b(?:employees?|staff|headcount|workforce)\b", re.IGNORECASE)
LEAD_ECHO_RE = re.compile(r"\blead[ -]?(?:input|supplied|value)\b", re.IGNORECASE)


def sourced_employee_claims(report: str) -> list[tuple[str, tuple[int, int]]]:
    """Headcount figures on sourced report lines, ignoring echoes of the lead input."""
    claims: list[tuple[str, tuple[int, int]]] = []
    for line in _strip_quality_block(report).splitlines():
        if not HEADCOUNT_WORD_RE.search(line) or LEAD_ECHO_RE.search(line):
            continue
        if not line_has_source(line) or line_is_unverified(line):
            continue
        claim = URL_RE.sub(" ", SOURCE_TAG_RE.sub(" ", line))
        claim = re.sub(r"\[[^\]]*\]", " ", claim)
        span = parse_employee_span(claim)
        if not span:
            continue
        match = EMPLOYEE_RANGE_RE.search(claim) or EMPLOYEE_POINT_RE.search(claim)
        figure = match.group(0).strip() if match else f"{span[0]}-{span[1]}"
        sources = extract_source_labels(line)
        label = f"{figure} (per {sources[0]})" if sources else figure
        claims.append((label, span))
    return claims


def extract_research_revenue_text(report: str) -> str:
    revenue = _section_text(report, ("revenue",))
    return revenue.strip() or ""


def _clean_location_value(value: str) -> str:
    text = (value or "").replace("*", " ")
    text = SOURCE_TAG_RE.sub("", text)
    text = URL_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" .,;:-")
    if "." in text:
        text = text.split(".", 1)[0].strip(" .,;:-")
    return text


def extract_research_location_text(report: str) -> str:
    overview = _section_text(report, ("company overview", "overview", "geographic"))
    haystack = overview or report or ""
    for raw_line in haystack.splitlines():
        match = LOCATION_LABEL_RE.search(raw_line)
        if not match:
            continue
        value = _clean_location_value(match.group(1))
        if value:
            return value
    match = BASED_IN_RE.search(haystack)
    if match:
        value = _clean_location_value(match.group(1))
        if value:
            return value
    return ""


def extract_research_industry_text(report: str) -> str:
    industries = _section_text(report, ("industries served", "industry"))
    if industries.strip():
        return industries.strip()
    overview = _section_text(report, ("company overview", "overview"))
    return overview.strip()


def normalize_title(title: str) -> str:
    text = _normalize_text(title)
    replacements = (
        ("group chief executive officer", "group ceo"),
        ("group chief executive", "group ceo"),
        ("chief executive officer", "ceo"),
        ("chief executive", "ceo"),
    )
    for source, dest in replacements:
        text = text.replace(source, dest)
    return text


def title_core(title: str) -> str:
    text = normalize_title(title)
    text = re.sub(r"\bof\b.*", "", text).strip()
    text = re.sub(r"\b(?:the|a|an|new|current)\b", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def titles_equivalent(lead_title: str, research_title: str) -> bool:
    lead_core = title_core(lead_title)
    research_core = title_core(research_title)
    if not lead_core or not research_core:
        return True
    return lead_core == research_core


def titles_confusable(lead_title: str, research_title: str) -> bool:
    """CEO and Group CEO are different roles that outreach can easily mix up."""
    lead_core = title_core(lead_title)
    research_core = title_core(research_title)
    if not lead_core or not research_core:
        return False
    if lead_core == research_core:
        return True
    return lead_core in CEO_FAMILY and research_core in CEO_FAMILY


def names_match(contact_name: str, found_name: str) -> bool:
    contact = _normalize_text(contact_name)
    found = _normalize_text(found_name)
    if not contact or not found:
        return False
    return contact == found or contact in found or found in contact


NON_PERSON_TOKENS = {
    "nigeria", "ghana", "senegal", "lagos", "london", "africa",
    "limited", "company", "group", "online", "travel", "united", "kingdom",
    "january", "february", "march", "april", "june", "july", "august",
    "september", "october", "november", "december", "service", "relevant",
    "signals", "research", "quality", "checks", "overview", "presence",
}


def _looks_like_person_name(name: str, company_name: str = "") -> bool:
    tokens = _normalize_text(name).split()
    if len(tokens) < 2:
        return False
    company_tokens = set(_normalize_text(company_name).split())
    if any(token in NON_PERSON_TOKENS or token in company_tokens for token in tokens):
        return False
    return True


def _mask_title_phrases(line: str) -> str:
    chars = list(line)
    for match in TITLE_PHRASE_RE.finditer(line):
        for index in range(match.start(), match.end()):
            chars[index] = " "
    return "".join(chars)


def _person_name_from_match(raw_name: str) -> str:
    cleaned = TITLE_PHRASE_RE.sub(" ", raw_name or "")
    return re.sub(r"\s+", " ", cleaned).strip(" ,;:-")


def extract_person_title_pairs(
    text: str,
    company_name: str = "",
) -> list[tuple[str, str, str]]:
    """Return (person, title, source line) mentions from research text."""
    pairs: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or HEADING_RE.match(line):
            continue
        titles = list(TITLE_PHRASE_RE.finditer(line))
        masked = _mask_title_phrases(line)
        names = []
        for match in PERSON_NAME_RE.finditer(masked):
            person = _person_name_from_match(match.group(1))
            if _looks_like_person_name(person, company_name):
                names.append((match, person))
        if not names or not titles:
            continue
        for name_match, person in names:
            nearest = min(
                titles,
                key=lambda item: min(
                    abs(item.start() - name_match.end()),
                    abs(name_match.start() - item.end()),
                ),
            )
            title = nearest.group(1).strip()
            key = (_normalize_text(person), title_core(title))
            if key in seen:
                continue
            seen.add(key)
            pairs.append((person, title, line))
    return pairs


def detect_contact_role_conflicts(
    lead: Any,
    report: str,
    recent_signals: str = "",
) -> list[FactConflict]:
    """Flag when research names a different person or role for the contact.

    The lead title is left unchanged. Later stages see both values.
    """
    data = _as_mapping(lead)
    contact_name = data.get("contact_name", "").strip()
    contact_title = data.get("contact_title", "").strip()
    if not contact_name and not contact_title:
        return []

    haystack = f"{report or ''}\n{recent_signals or ''}"
    pairs = extract_person_title_pairs(haystack, data.get("company_name", ""))
    conflicts: list[FactConflict] = []
    seen_research: set[str] = set()
    contact_title_confirmed = bool(
        contact_name
        and contact_title
        and any(
            names_match(contact_name, person) and titles_equivalent(contact_title, title)
            for person, title, _line in pairs
        )
    )

    for person, title, line in pairs:
        research_value = f"{person}, {title}"
        if contact_name and names_match(contact_name, person):
            if contact_title and not titles_equivalent(contact_title, title):
                key = f"role:{research_value}"
                if key not in seen_research:
                    seen_research.add(key)
                    conflicts.append(
                        FactConflict(
                            field="contact_role",
                            label="Contact title",
                            lead_value=f"{contact_name}, {contact_title}".strip(", "),
                            research_value=research_value,
                        )
                    )
            continue
        if contact_title_confirmed:
            continue
        if contact_title and titles_confusable(contact_title, title):
            key = f"person:{research_value}"
            if key not in seen_research:
                seen_research.add(key)
                conflicts.append(
                    FactConflict(
                        field="contact_role",
                        label="Contact title",
                        lead_value=(
                            f"{contact_name}, {contact_title}".strip(", ")
                            if contact_name
                            else contact_title
                        ),
                        research_value=research_value,
                    )
                )
    return conflicts


def detect_lead_research_conflicts(
    lead: Any,
    report: str,
    recent_signals: str = "",
) -> list[FactConflict]:
    data = _as_mapping(lead)
    conflicts: list[FactConflict] = []

    lead_employees = data.get("employee_count", "").strip()
    research_employees = extract_research_employee_text(report)
    lead_span = parse_employee_span(lead_employees)
    research_span = parse_employee_span(research_employees) or parse_employee_span(report)
    candidates = sourced_employee_claims(report)
    if research_span:
        candidates.append(
            (research_employees or f"{research_span[0]}-{research_span[1]}", research_span)
        )
    for research_value, span in candidates:
        if lead_span and employee_spans_conflict(lead_span, span):
            conflicts.append(
                FactConflict(
                    field="employee_count",
                    label="Employee count",
                    lead_value=lead_employees,
                    research_value=research_value,
                )
            )
            break

    lead_revenue = data.get("annual_revenue", "").strip()
    research_revenue = extract_research_revenue_text(report)
    lead_rev_span = parse_revenue_span(lead_revenue)
    research_rev_span = parse_revenue_span(research_revenue)
    if lead_rev_span and research_rev_span and revenue_spans_conflict(lead_rev_span, research_rev_span):
        conflicts.append(
            FactConflict(
                field="annual_revenue",
                label="Annual revenue",
                lead_value=lead_revenue,
                research_value=research_revenue.splitlines()[0][:120],
            )
        )

    lead_location = data.get("location", "").strip()
    research_location = extract_research_location_text(report)
    if lead_location and research_location and texts_conflict(lead_location, research_location):
        conflicts.append(
            FactConflict(
                field="location",
                label="Location",
                lead_value=lead_location,
                research_value=research_location[:120],
            )
        )

    lead_industry = data.get("industry", "").strip()
    research_industry = extract_research_industry_text(report)
    if lead_industry and research_industry and texts_conflict(lead_industry, research_industry):
        conflicts.append(
            FactConflict(
                field="industry",
                label="Industry",
                lead_value=lead_industry,
                research_value=research_industry.splitlines()[0][:120],
            )
        )

    conflicts.extend(detect_contact_role_conflicts(lead, report, recent_signals))
    return conflicts


def detect_contradictions(report: str, recent_signals: str = "") -> list[str]:
    text = f"{report or ''}\n{recent_signals or ''}"
    contradictions: list[str] = []
    if HIRING_RE.search(text) and NO_EXTRA_HIRING_RE.search(text):
        contradictions.append(
            "Hiring or recruitment signals appear alongside a claim that the "
            "company is growing without extra hiring. Do not treat both as settled."
        )
    if re.search(r"explicit need.*reputation|reputation management", text, re.IGNORECASE):
        if not INFERENCE_TAG_RE.search(text):
            contradictions.append(
                "A reputation-management need is stated as a finding. Negative "
                "reviews support an inference, not an explicit company request."
            )
    return contradictions


def collect_unverified_claims(report: str) -> list[str]:
    claims: list[str] = []
    for line in (report or "").splitlines():
        if line_is_unverified(line) and _looks_like_claim(line):
            claims.append(re.sub(r"^[-*]\s+", "", line).strip())
    return claims


def format_citation_notes(sources: list[str], unverified: list[str], inferences: list[str]) -> str:
    source_text = ", ".join(sources) if sources else "none recorded"
    return (
        "Citation status for the research report:\n"
        f"- Sourced claims carry a URL or [source: named source]. Sources found: {source_text}.\n"
        f"- Unverified claims are marked [unverified] ({len(unverified)}). "
        "Do not treat those as established fact.\n"
        f"- Inferences are marked [inference: ...] ({len(inferences)}). "
        "Hedge them; do not restate them as findings.\n"
        "- The research report is not automatically true. A claim is grounded "
        "only when it traces to a sourced line."
    )


def format_fact_conflicts(conflicts: list[FactConflict], contradictions: list[str]) -> str:
    if not conflicts and not contradictions:
        return "Lead vs research conflicts: none detected."
    lines = ["Lead vs research conflicts and signal contradictions:"]
    lines.extend(conflict.render() for conflict in conflicts)
    for item in contradictions:
        lines.append(f"- Contradiction: {item}")
    lines.append(
        "Handle disputed fields consistently: keep both values visible and do "
        "not pass one figure downstream as if it were settled."
    )
    return "\n".join(lines)


def _as_of_date(today: str | date | None) -> date:
    if today is None or today == "":
        return utc_today()
    if isinstance(today, date):
        return utc_today(today)
    return utc_today(date.fromisoformat(today_iso(today)))


def _quality_block(result: ResearchQualityResult) -> str:
    source_lines = [f"- {source}" for source in result.sources] or ["- none recorded"]
    unverified_lines = [f"- {claim}" for claim in result.unverified_claims] or ["- none"]
    inference_lines = [f"- {item}" for item in result.inferences] or ["- none labelled"]
    conflict_lines = [conflict.render() for conflict in result.conflicts] or ["- none detected"]
    contradiction_lines = [f"- {item}" for item in result.contradictions] or ["- none detected"]
    return "\n".join(
        [
            "",
            "---",
            "",
            QUALITY_HEADING,
            "",
            "These checks are applied after the researchers compile the report.",
            "Sourced claims keep their URL or named source. Unsourced key claims",
            "are marked [unverified]. Inferences are labelled. Conflicts between",
            "the lead input and the research stay visible.",
            "",
            "### Sources",
            *source_lines,
            "",
            "### Unverified Claims",
            *unverified_lines,
            "",
            "### Inferences",
            *inference_lines,
            "",
            "### Lead vs Research Conflicts",
            *conflict_lines,
            "",
            "### Contradictions",
            *contradiction_lines,
            "",
            "### Signal Recency",
            result.recency_notes or "No recency notes recorded.",
            "",
        ]
    )


def annotate_recent_signals(
    signals: str,
    report: str = "",
    today: str | date | None = None,
) -> str:
    text = (signals or "").strip()
    if not text:
        return text
    as_of = _as_of_date(today)
    if line_has_source(text) or line_is_unverified(text) or line_is_inference(text):
        labelled, _ = label_inferences(text)
    else:
        # If the compiled report already sourced the same facts, still require the
        # summary itself to carry a source or an unverified mark.
        _ = report
        labelled, _ = label_inferences(text + " [unverified]")
    return annotate_signals(labelled.strip(), as_of)


def annotate_service_relevant_signals(report: str, today: str | date | None = None) -> str:
    """Date-check service-relevant signal lines that later stages treat as triggers."""
    as_of = _as_of_date(today)
    lines = (report or "").splitlines()
    out: list[str] = []
    in_signals = False
    in_quality = False
    for line in lines:
        if line.strip() == QUALITY_HEADING:
            in_quality = True
        if HEADING_RE.match(line):
            title = HEADING_RE.sub("", line).strip().lower()
            in_signals = (not in_quality) and (
                "service-relevant" in title or title == "recent signals"
            )
            out.append(line)
            continue
        if in_quality or not in_signals or not _looks_like_claim(line):
            out.append(line)
            continue
        out.append(_annotate_report_line(line, as_of))
    return "\n".join(out).rstrip() + ("\n" if report else "")


def _annotate_report_line(line: str, as_of: date) -> str:
    """Date-tag one report line in place, keeping it a single line."""
    prefix = ""
    body = line
    bullet = re.match(r"^(\s*(?:[-*]|\d+\.)\s+)", line)
    if bullet:
        prefix = bullet.group(1)
        body = line[bullet.end():]
    annotated = annotate_signal_line(body.strip(), as_of)
    return f"{prefix}{annotated}" if annotated else line


def annotate_dated_event_lines(report: str, today: str | date | None = None) -> str:
    """Date-check event claims anywhere in the report, not only service-relevant signals."""
    as_of = _as_of_date(today)
    lines = (report or "").splitlines()
    out: list[str] = []
    in_quality = False
    in_gaps = False
    in_signals = False
    for line in lines:
        if line.strip() == QUALITY_HEADING:
            in_quality = True
        if HEADING_RE.match(line):
            title = HEADING_RE.sub("", line).strip().lower()
            in_gaps = "research gap" in title
            in_signals = (not in_quality) and (
                "service-relevant" in title or title == "recent signals"
            )
            out.append(line)
            continue
        if in_quality or in_gaps or in_signals or not _looks_like_claim(line):
            out.append(line)
            continue
        if looks_like_financial_table_line(line) and not looks_like_event_line(line):
            out.append(line)
            continue
        if not parse_as_of_period(line) or not looks_like_event_line(line):
            out.append(line)
            continue
        out.append(_annotate_report_line(line, as_of))
    return "\n".join(out).rstrip() + ("\n" if report else "")


def review_research(
    report: str,
    lead: Any = None,
    recent_signals: str = "",
    today: str | date | None = None,
) -> ResearchQualityResult:
    """Annotate a research report so later stages can see source quality."""
    as_of = _as_of_date(today)
    cleaned = normalize_report_markup(_strip_quality_block(report))
    marked, _ = mark_unsourced_claims(cleaned)
    labelled, inferences = label_inferences(marked)
    labelled = annotate_service_relevant_signals(labelled, as_of)
    labelled = annotate_dated_event_lines(labelled, as_of)
    sources = extract_source_labels(labelled)
    unverified = collect_unverified_claims(labelled)
    annotated_signals = annotate_recent_signals(recent_signals, labelled, as_of)
    conflicts = detect_lead_research_conflicts(lead, labelled, annotated_signals)
    contradictions = detect_contradictions(labelled, annotated_signals)
    recency_notes = format_recency_notes(annotated_signals, as_of, labelled)
    result = ResearchQualityResult(
        report="",
        recent_signals=annotated_signals,
        citation_notes=format_citation_notes(sources, unverified, inferences),
        fact_conflicts=format_fact_conflicts(conflicts, contradictions),
        conflicts=conflicts,
        contradictions=contradictions,
        unverified_claims=unverified,
        inferences=inferences,
        sources=sources,
        recency_notes=recency_notes,
        today=as_of.isoformat(),
    )
    result.report = labelled.rstrip() + "\n" + _quality_block(result)
    return result


# No return annotation: this module postpones annotations, so CrewAI would see the
# string "tuple[bool, Any]" and refuse to build the task.
def research_report_citation_guardrail(result: Any):
    """CrewAI task guardrail: keep the compiled report, then mark citation gaps.

    Returns ``(ok, report_or_error)``.
    """
    raw = result if isinstance(result, str) else getattr(result, "raw", "") or ""
    text = str(raw).strip()
    if not text:
        return False, "Research report is empty. Compile the earlier findings into the required sections."
    reviewed = review_research(text)
    return True, reviewed.report
