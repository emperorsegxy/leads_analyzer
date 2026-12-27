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
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Mapping

from leads_analyzer.company_identity import (
    NOT_THIS_COMPANY_TAG,
    claim_is_about_company,
    company_name_tokens,
    lead_identity,
    line_is_not_this_company,
    mentions_lead_company,
)
from leads_analyzer.event_details import event_date_on_page, post_date_on_page
from leads_analyzer.pages_read import JOB_ADDRESS_RE, PagesRead
from leads_analyzer.source_ownership import OWNED_RE, owned_tag, source_belongs
from leads_analyzer.signal_recency import (
    AS_OF_TAG_RE,
    DATE_TAG_RE,
    annotate_signal_line,
    annotate_signals,
    drop_empty_findings,
    format_recency_notes,
    looks_like_event_line,
    looks_like_financial_table_line,
    looks_like_report_metadata,
    parse_as_of_period,
    says_nothing_was_found,
    split_signal_items,
    strip_recency_tags,
    today_iso,
    utc_today,
)

QUALITY_HEADING = "## Research Quality Checks"

URL_RE = re.compile(r"https?://[^\s\]\)>\"']+", re.IGNORECASE)
SOURCE_TAG_RE = re.compile(r"\[source:\s*([^\]]+)\]", re.IGNORECASE)
EMPTY_SOURCE_TAG_RE = re.compile(
    r"\[source:\s*(?:\[\s*\]|\s*)\]",
    re.IGNORECASE,
)
UNUSABLE_SOURCE_LABEL_RE = re.compile(
    r"^(?:\[+|\]+|\[\]|\[missing url\]|-|none recorded)$",
    re.IGNORECASE,
)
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
    r"\bindicates\b",
    r"\bpotential (?:growth|expansion)\b",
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
    r"no (?:independent|reliable)|research gap|unconfirmed|"
    r"\bnot found\b|revenue is unknown",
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
_DEPARTMENT = (
    r"(?:sales|marketing|operations|legal|corporate\s+services|finance|projects?|business\s+development|"
    r"human\s+resources|hr|commercial|construction|technology|products?|customer\s+(?:experience|service)|"
    r"facilit(?:y|ies)|investments?|strategy|communications)"
)
TITLE_PHRASE_RE = re.compile(
    # Without the first word, a Deputy CEO would read as the CEO.
    r"\b((?:(?:Deputy|Acting|Interim|Assistant|Associate|Vice|Former)[\s-]+)?(?:"
    r"Group\s+Chief\s+Executive(?:\s+Officer)?|"
    r"Group\s+CEO|"
    r"Chief\s+Executive(?:\s+Officer)?|"
    r"CEO|"
    r"CFO|COO|CTO|CMO|"
    r"Co-?Founder|Founder|"
    r"Managing\s+Director(?:\s*/\s*CEO)?|"
    r"President|"
    r"Chair(?:man|woman|person)?|"
    r"Country\s+Manager|"
    r"Head(?:\s*,\s*|\s+of\s+)[A-Z][\w\s,&/-]{1,50}|"
    r"Team\s+Lead(?:\s*,\s*|\s+of\s+)?[\w\s,&/-]{0,40}|"
    r"General\s+Manager"
    rf"(?:\s*[,–—-]?\s*(?:(?:of|for)\s+)?{_DEPARTMENT}(?:\s*(?:&|/|,|and)\s*{_DEPARTMENT})*)?"
    r"))\b",
    re.IGNORECASE,
)
MARKDOWN_TEAM_RE = re.compile(
    r"\*\*([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\*\*\s*"
    r"([A-Z][^\n*]{2,80})"
)
YEAR_FOUNDED_RE = re.compile(
    r"(?:\*\*)?(?:year\s+founded|founded(?:\s+in)?|established(?:\s+in)?|"
    r"incorporation(?:\s+year)?|incorporated(?:\s+in)?|registration\s+year|"
    r"registered(?:\s+in)?)"
    r"(?:\*\*)?[:\s*]+(\d{4})",
    re.IGNORECASE,
)
SOURCE_UNVERIFIED_RE = re.compile(
    r"\[source:\s*([^\]]*?)(?:,?\s*unverified)\s*\]",
    re.IGNORECASE,
)
COMPANY_SIZE_LINE_RE = re.compile(
    r"\b(?:employees?|staff|headcount|workforce|company size|employee count)\b",
    re.IGNORECASE,
)
MODEL_CONFLICT_SECTION_RE = re.compile(
    r"^#{1,6}\s+.*lead vs research conflict",
    re.IGNORECASE,
)
RENDERED_CONFLICT_RE = re.compile(
    r"lead input `([^`]+)` vs research(?: \w+){0,3} `([^`]+)`",
    re.IGNORECASE,
)
SOURCES_DISAGREE_RE = re.compile(r"one source says `([^`]+)`(?: \(([^)]*)\))?, another says `([^`]+)`(?: \(([^)]*)\))?", re.IGNORECASE)
WEBSITE_LABEL_RE = re.compile(
    r"(?:\*\*)?(?:website|company website|official site|url)(?:\*\*)?\s*:\s*"
    r"(\S+)",
    re.IGNORECASE,
)
SOURCES_HEADING_RE = re.compile(r"^#{1,6}\s+.*\bsources\b", re.IGNORECASE)
LEADERSHIP_HEADING_RE = re.compile(r"^#{1,6}\s+.*leadership", re.IGNORECASE)
CEO_FAMILY = {"ceo", "group ceo"}
# The exact titles that only one person at a company holds.
TOP_TITLE_RE = re.compile(r"^(?:group )?(?:managing director|ceo)(?:(?: and)? (?:managing director|ceo))?$")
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
    # The page behind each value, when two sources disagree and the lead gave nothing.
    sources: tuple[str, ...] = ()

    def render(self) -> str:
        if self.field in {"contact_title", "contact_name", "contact_role"}:
            return (
                f"- {self.label}: lead input `{self.lead_value}` vs research "
                f"`{self.research_value}`. Treat this contact role as disputed; "
                f"do not attribute a title from research and do not overwrite "
                f"the lead contact."
            )
        if self.sources:
            if self.field == "founding_year" and self.sources[0] == "lead input":
                research = f"`{self.research_value}`" + (f" ({self.sources[1]})" if len(self.sources) > 1 and self.sources[1] else "")
                return (
                    f"- {self.label}: lead input `{self.lead_value}` vs research "
                    f"{research}. Treat this field as disputed; do not "
                    f"pick either figure silently."
                )
            one, other = (f"`{value}`" + (f" ({link})" if link else "") for value, link in zip((self.lead_value, self.research_value), self.sources, strict=True))
            return (
                f"- {self.label}: one source says {one}, another says {other}. Treat this field "
                f"as disputed; do not pick either figure silently."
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
    identity_rejections: list[str] = field(default_factory=list)
    recency_notes: str = ""
    # News that may be about another company with the same name.
    doubtful: list[str] = field(default_factory=list)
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
    data["company_website"] = str(
        getattr(lead, "company_website", "") or getattr(lead, "website", "") or ""
    )
    data["website"] = data["company_website"]
    data["contact_name"] = str(getattr(lead, "contact_name", "") or "")
    data["contact_title"] = str(getattr(lead, "contact_title", "") or "")
    data["notes"] = str(getattr(lead, "notes", "") or "")
    data["founding_year"] = str(getattr(lead, "founding_year", "") or "")
    return data


def _clean_extracted_url(raw: str) -> str:
    cleaned = (raw or "").strip()
    cleaned = re.split(r"\[source:", cleaned, maxsplit=1, flags=re.IGNORECASE)[0]
    cleaned = cleaned.rstrip(".,;:)]}>\"'")
    if not re.match(r"https?://[^/\s]+", cleaned, re.IGNORECASE):
        return ""
    return cleaned


def usable_source_label(label: str) -> bool:
    text = (label or "").strip()
    if not text or UNUSABLE_SOURCE_LABEL_RE.match(text):
        return False
    if re.fullmatch(r"[\[\]\(\)\{\}\-.,;:\s]+", text):
        return False
    if "[source:" in text.lower():
        return False
    if text.lower().startswith("http") and not _clean_extracted_url(text):
        return False
    return True


def extract_urls(text: str) -> list[str]:
    found: list[str] = []
    for match in URL_RE.findall(text or ""):
        cleaned = _clean_extracted_url(match)
        if cleaned and cleaned not in found:
            found.append(cleaned)
    kept: list[str] = []
    for url in found:
        if any(other != url and other.startswith(url) for other in found):
            continue
        kept.append(url)
    return kept


def extract_source_labels(text: str) -> list[str]:
    """Distinct sources: one entry per URL, plus named sources without a URL."""
    labels: list[str] = []
    text = PLACEHOLDER_SOURCE_RE.sub("", text or "")
    text = EMPTY_SOURCE_TAG_RE.sub("", text)
    for match in SOURCE_TAG_RE.findall(text):
        label = match.strip()
        urls = extract_urls(label)
        candidates = urls or ([label] if label else [])
        for candidate in candidates:
            if usable_source_label(candidate) and candidate not in labels:
                labels.append(candidate)
    for url in extract_urls(text):
        if url not in labels:
            labels.append(url)
    return labels


def clean_source_unverified_tags(text: str) -> str:
    """Never keep a valid source URL and unverified in the same tag."""
    def _replace(match: re.Match[str]) -> str:
        inner = match.group(1).strip(" ,;")
        if not inner:
            return "[unverified]"
        return f"[source: {inner}]"

    return SOURCE_UNVERIFIED_RE.sub(_replace, text or "")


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
        stripped = line.strip()
        if stripped in {"- [", "- [missing URL]", "- []", "[", "- [missing URL] [missing URL]"}:
            continue
        if re.match(r"^[-*]\s*\[\s*$", stripped):
            continue
        if TAG_ONLY_LINE_RE.match(line) and not line_has_source(line):
            continue
        line = EMPTY_SOURCE_TAG_RE.sub("", line)
        line = PLACEHOLDER_SOURCE_RE.sub("[unverified]", line)
        line = clean_source_unverified_tags(line)
        line = re.sub(r"(\[unverified\])(\s*\[unverified\])+", r"\1", line, flags=re.IGNORECASE)
        line = re.sub(r"\s{2,}", " ", line).rstrip()
        if not line.strip() or line.strip() in {"-", "*"}:
            continue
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


def line_has_url(line: str) -> bool:
    return bool(extract_urls(line or ""))


def strip_false_unverified_labels(report: str) -> str:
    """A sourced claim is not unverified. Drop the contradictory tag."""
    lines = (report or "").splitlines()
    out: list[str] = []
    in_quality = False
    for index, line in enumerate(lines):
        if line.strip() == QUALITY_HEADING:
            in_quality = True
        cleaned_line = clean_source_unverified_tags(line)
        sourced = line_has_source(cleaned_line) or _following_block_has_source(lines, index)
        if in_quality or not line_is_unverified(cleaned_line) or not sourced:
            out.append(cleaned_line)
            continue
        cleaned = UNVERIFIED_TAG_RE.sub("", cleaned_line)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).rstrip()
        out.append(cleaned)
    return "\n".join(out).rstrip() + ("\n" if report else "")


def _following_block_has_source(lines: list[str], index: int) -> bool:
    """A heading or item is sourced when the next line in its block cites a source."""
    for nxt in lines[index + 1 : index + 4]:
        stripped = nxt.strip()
        if not stripped:
            break
        if HEADING_RE.match(stripped) or stripped == QUALITY_HEADING:
            break
        if re.match(r"^\d+\.\s+", stripped) or re.match(r"^[-*]\s+\*\*", stripped):
            break
        if line_has_source(nxt):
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

    for index, line in enumerate(lines):
        if line.strip() == QUALITY_HEADING:
            in_quality = True
        if in_quality:
            out.append(line)
            continue

        section = _current_section(line, section)
        sourced = line_has_source(line) or _following_block_has_source(lines, index)
        if (
            _looks_like_claim(line)
            and _is_fact_section(section)
            and not _is_gap_section(section)
            and not GAP_HINT_RE.search(line)
            and not sourced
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


def parse_all_employee_spans(text: str) -> list[tuple[int, int]]:
    """Every headcount range or point figure on a line, in order."""
    if not text:
        return []
    spans: list[tuple[int, int]] = []
    for match in EMPLOYEE_RANGE_RE.finditer(text):
        low = _parse_int(match.group(1))
        high = _parse_int(match.group(2))
        span = (min(low, high), max(low, high))
        if span not in spans:
            spans.append(span)
    if spans:
        return spans
    for match in EMPLOYEE_POINT_RE.finditer(text):
        value = _parse_int(match.group(1))
        span = (value, value)
        if span not in spans:
            spans.append(span)
    bare = parse_employee_span(text)
    return [bare] if bare else []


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


CONFLICT_TABLE_ROW_RE = re.compile(
    r"^\|\s*\**\s*(employee count|employees|headcount)\s*\**\s*\|([^|]+)\|([^|]+)\|",
    re.IGNORECASE,
)
GUESSED_CONFLICT_RE = re.compile(
    r"(?:effective range\s+)?likely between\s+\d+\s*[-–—to]+\s*\d+"
    r"|probably between\s+\d+\s*[-–—to]+\s*\d+"
    r"|midpoint(?:\s+of)?"
    r"|compromise(?:\s+figure)?"
    r"|split the difference"
    r"|effective range likely[^.|]*",
    re.IGNORECASE,
)
GENERIC_REVENUE_EVIDENCE_RE = re.compile(
    r"salary|salaries|paylab|myjobmag|glassdoor|average pay|"
    r"industry multiple|typical for (?:their|the) industry|"
    r"headcount as a proxy|inferred data|no direct revenue|"
    r"no company-specific financial|salary benchmark",
    re.IGNORECASE,
)
NO_COMPANY_FINANCIALS_RE = re.compile(
    r"no direct revenue|no company-specific financial|"
    r"no (?:public |published )?(?:revenue|financial) (?:figures|data|numbers)|"
    r"financial filings are publicly available|"
    r"relies heavily on inferred",
    re.IGNORECASE,
)
COMPANY_FINANCIAL_EVIDENCE_RE = re.compile(
    r"\b(?:audited accounts|financial statements?|annual report|"
    r"reported revenue|self-reported|turnover of|revenue of|"
    r"arr of|filed accounts)\b",
    re.IGNORECASE,
)
REVENUE_RANGE_LINE_RE = re.compile(
    r"(?:low|mid|high|estimated revenue)\b|[₦$€£]\s*\d",
    re.IGNORECASE,
)
UNKNOWN_REVENUE_SECTION = (
    "**Revenue:** not found. Revenue is unknown; company-specific financial "
    "evidence could not be confirmed.\n"
    "Generic salary benchmarks, industry multiples, and headcount proxies "
    "are not company revenue; those figures could not be confirmed.\n"
)


def sourced_employee_claims(report: str) -> list[tuple[str, tuple[int, int]]]:
    """Headcount figures on sourced report lines, ignoring echoes of the lead input."""
    claims: list[tuple[str, tuple[int, int]]] = []
    for line in _strip_quality_block(report).splitlines():
        table = CONFLICT_TABLE_ROW_RE.match(line.strip())
        if table:
            researched = table.group(3)
            if line_has_source(researched) or line_has_source(line):
                claim = URL_RE.sub(" ", SOURCE_TAG_RE.sub(" ", researched))
                claim = re.sub(r"\[[^\]]*\]", " ", claim)
                span = parse_employee_span(claim) or parse_employee_span(
                    claim + " employees"
                )
                if span:
                    sources = extract_source_labels(researched) or extract_source_labels(line)
                    figure = f"{span[0]}-{span[1]}" if span[0] != span[1] else str(span[0])
                    label = f"{figure} (per {sources[0]})" if sources else figure
                    claims.append((label, span))
            continue
        rendered = RENDERED_CONFLICT_RE.search(line)
        if rendered and re.search(r"employee count", line, re.IGNORECASE):
            span = parse_employee_span(rendered.group(2)) or parse_employee_span(
                rendered.group(2) + " employees"
            )
            if span:
                claims.append((rendered.group(2), span))
            continue
        size_line = bool(HEADCOUNT_WORD_RE.search(line) or COMPANY_SIZE_LINE_RE.search(line))
        if not size_line:
            continue
        if not line_has_source(line) and not re.search(r"\blinkedin\b|\blead\b", line, re.IGNORECASE):
            continue
        if line_is_unverified(line) and not line_has_source(line):
            continue
        claim = URL_RE.sub(" ", SOURCE_TAG_RE.sub(" ", line))
        claim = re.sub(r"\[[^\]]*\]", " ", claim)
        spans = parse_all_employee_spans(claim)
        if not spans:
            continue
        sources = extract_source_labels(line)
        lead_echo = bool(LEAD_ECHO_RE.search(line) or re.search(r"\blead\s*:", line, re.IGNORECASE))
        for span in spans:
            figure = f"{span[0]}-{span[1]}" if span[0] != span[1] else str(span[0])
            if re.search(r"\bemployees?\b", claim, re.IGNORECASE):
                figure = f"{figure} employees"
            # A dual-value line such as "Lead: 11-50 | LinkedIn: 2-10" must keep
            # the researched figure, not only the first/lead echo.
            if lead_echo and len(spans) > 1 and span == spans[0]:
                continue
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


INDUSTRY_LABEL_RE = re.compile(
    r"(?:\*\*)?(?:primary industry|industry classification|industries served|industry)"
    r"(?:\*\*)?\s*:\s*(?:\*\*)?\s*(.+)",
    re.IGNORECASE,
)


def extract_research_industry_text(report: str) -> str:
    industries = _section_text(report, ("industries served",))
    if industries.strip():
        return industries.strip()
    overview = _section_text(report, ("company overview", "overview"))
    haystack = overview or report or ""
    for raw_line in haystack.splitlines():
        match = INDUSTRY_LABEL_RE.search(raw_line)
        if not match:
            continue
        value = _clean_location_value(match.group(1))
        if value:
            return value
    return ""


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


def _roles(title: str) -> set[str]:
    """Each job in a joined title: "Curator and CEO" is a curator and a CEO."""
    parts = re.split(r"[/&,|+]|\band\b", title, flags=re.IGNORECASE)
    return {core for part in parts if (core := title_core(part))}


def titles_equivalent(lead_title: str, research_title: str) -> bool:
    """Whether two titles for the same person agree. One can say less than the other."""
    lead_core = title_core(lead_title)
    research_core = title_core(research_title)
    if not lead_core or not research_core:
        return True
    # Whole jobs are compared, so "Deputy CEO" and "Group CEO" still aren't "CEO".
    ours, theirs = _roles(lead_title), _roles(research_title)
    if ours <= theirs or theirs <= ours:
        return True
    short, long = sorted((lead_core, research_core), key=len)
    return short == long or (short == "general manager" and long.startswith("general manager "))


def _top_roles(core: str) -> set[str]:
    if not TOP_TITLE_RE.match(core):
        return set()
    return {role for role in ("managing director", "ceo") if role in core}


def titles_confusable(lead_title: str, research_title: str) -> bool:
    """Roles outreach can easily mix up, such as CEO, Group CEO and Managing Director/CEO."""
    lead_core = title_core(lead_title)
    research_core = title_core(research_title)
    if not lead_core or not research_core:
        return False
    if lead_core == research_core:
        return True
    if lead_core in CEO_FAMILY and research_core in CEO_FAMILY:
        return True
    # "Managing Director/CEO" clashes with "CEO", but a separate MD and CEO is normal.
    return bool(_top_roles(lead_core) & _top_roles(research_core))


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
# A job advert can put two of these side by side, which looks like a name and a title.
JOB_WORDS = {
    "account", "accountant", "accounts", "admin", "administrative", "administrator", "advisor", "analyst",
    "architect", "assistant", "associate", "auditor", "business", "chief", "civil", "commercial",
    "communications", "consultant", "content", "coordinator", "corporate", "creative", "customer", "designer",
    "developer", "development", "digital", "director", "editor", "engineer", "engineering", "estimator",
    "executive", "experience", "facility", "finance", "financial", "general", "graphic", "head", "human",
    "intern", "investment", "junior", "lead", "legal", "logistics", "manager", "marketer", "marketing", "media",
    "officer", "operations", "personal", "procurement", "producer", "product", "project", "quantity",
    "real", "receptionist", "recruiter", "recruitment", "relationship", "representative", "resources", "sales",
    "secretary", "senior", "site", "social", "software", "specialist", "storekeeper", "strategy", "supervisor",
    "support", "surveyor", "team", "technician", "technology", "trainee", "vice", "video", "videographer",
}
LOCATION_CONTEXT_RE = re.compile(
    r"\b(?:based in|headquartered in|located in|offices? in|"
    r"headquarters(?:\s+location)?|hq(?:\s+location)?|geographic presence|"
    r"location)\b",
    re.IGNORECASE,
)
LOCATION_PREPOSITION_RE = re.compile(
    r"\b(?:in|at|from|near)\s+$",
    re.IGNORECASE,
)
NON_ROLE_TITLE_RE = re.compile(
    r"\b(?:product|products|programme|program|offering|platform|"
    r"mortgage|service line|parent(?:\s+company)?)\b|[®™]",
    re.IGNORECASE,
)
ROLE_WORD_RE = re.compile(
    r"\b(?:director|officer|manager|head|lead|founder|president|"
    r"chair(?:man|woman|person)?|partner|vp|vice\s+president|executive|"
    r"ceo|cfo|coo|cto|cmo)\b",
    re.IGNORECASE,
)
HYPHENATED_NAME_TAIL_RE = re.compile(r"(?:-[A-Z][A-Za-z]+)+")


class _NameSpan:
    def __init__(self, start: int, end: int, person: str):
        self._start = start
        self._end = end
        self.person = person

    def start(self) -> int:
        return self._start

    def end(self) -> int:
        return self._end


def _looks_like_role_title(title: str) -> bool:
    text = (title or "").strip()
    if not text:
        return False
    if NON_ROLE_TITLE_RE.search(text) and not TITLE_PHRASE_RE.search(text):
        return False
    return bool(TITLE_PHRASE_RE.search(text) or ROLE_WORD_RE.search(text))


def _title_richness(title: str) -> tuple[int, int, int]:
    text = title or ""
    core = title_core(text)
    compound = 1 if re.search(r"&| and |/", text, re.IGNORECASE) else 0
    return (compound, len(core.split()), len(text))


def _extend_hyphenated_name(line: str, end: int, person: str) -> tuple[str, int]:
    extra = HYPHENATED_NAME_TAIL_RE.match(line[end:] or "")
    if not extra:
        return person, end
    return person + extra.group(0), end + extra.end()


def _name_in_location_context(line: str, start: int, name: str) -> bool:
    if LOCATION_LABEL_RE.search(line or ""):
        return True
    prefix = (line or "")[:start]
    if LOCATION_PREPOSITION_RE.search(prefix) and LOCATION_CONTEXT_RE.search(line or ""):
        return True
    if LOCATION_PREPOSITION_RE.search(prefix) and re.search(
        rf"\b{re.escape(name)}\b",
        line or "",
    ):
        # "based in Place-Name" without a separate location label still counts
        # when the surrounding clause is geographic rather than a job title.
        if LOCATION_CONTEXT_RE.search(line or "") or re.search(
            r"\b(?:city|region|resort|office|branch)\b",
            line or "",
            re.IGNORECASE,
        ):
            return True
    return False


LOCATION_NAME_RE = re.compile(
    r"\b([A-Z][A-Za-z]+(?:(?:\s+|-)[A-Z][A-Za-z]+)+)\b"
)
BASED_IN_PLACE_RE = re.compile(
    r"\b(?:based in|located in|headquartered in|offices? in)\s+([^\[.\n]+)",
    re.IGNORECASE,
)


def _location_names_in_text(text: str) -> set[str]:
    names: set[str] = set()
    in_geo = False
    for line in (text or "").splitlines():
        if HEADING_RE.match(line):
            title = HEADING_RE.sub("", line).strip().lower()
            in_geo = "geographic" in title or title in {"location", "locations"}
            continue
        location_line = bool(
            in_geo
            or LOCATION_LABEL_RE.search(line)
            or LOCATION_CONTEXT_RE.search(line)
        )
        if not location_line:
            continue
        for match in LOCATION_NAME_RE.finditer(line):
            names.add(_normalize_text(match.group(1)))
        based = BASED_IN_PLACE_RE.search(line)
        if based:
            names.add(_normalize_text(based.group(1)))
    names.discard("")
    return names


def _name_matches_location(name: str, location_names: set[str]) -> bool:
    key = _normalize_text(name)
    if not key:
        return False
    if key in location_names:
        return True
    return any(key in place or place in key for place in location_names if place)


def _looks_like_person_name(name: str, company_name: str = "") -> bool:
    tokens = _normalize_text(name).split()
    if len(tokens) < 2:
        return False
    company_tokens = set(_normalize_text(company_name).split())
    if any(token in NON_PERSON_TOKENS or token in company_tokens for token in tokens):
        return False
    if NON_ROLE_TITLE_RE.search(name or ""):
        return False
    # One is fine, because people can be called Head or Sales.
    return sum(token in JOB_WORDS for token in tokens) < 2


def _names_only_jobs(item: str) -> bool:
    """Whether a Leadership bullet has a job title and nobody's name."""
    words = _normalize_text(re.sub(r"\[[^\]]*\]", " ", item)).split()
    return any(word in JOB_WORDS for word in words) and all(word in JOB_WORDS | {"and", "of"} for word in words)


def _mask_title_phrases(line: str) -> str:
    chars = list(line)
    for match in TITLE_PHRASE_RE.finditer(line):
        for index in range(match.start(), match.end()):
            chars[index] = " "
    return "".join(chars)


def _person_name_from_match(raw_name: str) -> str:
    cleaned = TITLE_PHRASE_RE.sub(" ", raw_name or "")
    return re.sub(r"\s+", " ", cleaned).strip(" ,;:-")


def _span_gap(left_end: int, right_start: int) -> int:
    return max(0, right_start - left_end)


def _name_between(names: list[tuple[_NameSpan, str]], start: int, end: int) -> bool:
    for match, _person in names:
        if match.start() >= start and match.end() <= end:
            return True
    return False


def _title_belongs_to_person(
    name_match: _NameSpan,
    title_match: re.Match[str],
    names: list[tuple[_NameSpan, str]],
) -> bool:
    """A title belongs to a person only when no other name sits between them."""
    if title_match.end() <= name_match.start():
        gap_start, gap_end = title_match.end(), name_match.start()
        distance = _span_gap(title_match.end(), name_match.start())
    elif name_match.end() <= title_match.start():
        gap_start, gap_end = name_match.end(), title_match.start()
        distance = _span_gap(name_match.end(), title_match.start())
    else:
        return False
    if _name_between(names, gap_start, gap_end):
        return False
    return distance <= 48


def _clean_markdown_title(title: str) -> str:
    text = (title or "").strip(" -–—:|*")
    text = re.split(r"(?<=[A-Za-z])\s{2,}|\.\s+[A-Z]", text, maxsplit=1)[0]
    return text.strip(" -–—:|*")


def dedupe_person_title_pairs(
    pairs: list[tuple[str, str, str]],
) -> list[tuple[str, str, str]]:
    """Keep one entry per person, preferring the richest role title."""
    best: dict[str, tuple[str, str, str]] = {}
    order: list[str] = []
    for person, title, line in pairs:
        if not _looks_like_role_title(title):
            continue
        key = _normalize_text(person)
        if not key:
            continue
        current = best.get(key)
        if current is None:
            best[key] = (person, title, line)
            order.append(key)
            continue
        challenger = _title_richness(title)
        incumbent = _title_richness(current[1])
        if challenger > incumbent:
            best[key] = (person, title, line)
        elif challenger == incumbent and extract_urls(line) and not extract_urls(current[2]):
            best[key] = (person, title, line)
    return [best[key] for key in order]


def extract_person_title_pairs(
    text: str,
    company_name: str = "",
) -> list[tuple[str, str, str]]:
    """Return (person, title, source line) mentions from research text.

    A title is attached only to the person it clearly belongs to. Other names
    on the same line do not inherit that title.
    """
    pairs: list[tuple[str, str, str]] = []
    location_names = _location_names_in_text(text)
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or HEADING_RE.match(line):
            continue
        if LOCATION_LABEL_RE.search(line):
            continue
        masked = _mask_title_phrases(line)
        names: list[tuple[_NameSpan, str]] = []
        for match in PERSON_NAME_RE.finditer(masked):
            person = _person_name_from_match(match.group(1))
            person, end = _extend_hyphenated_name(line, match.end(), person)
            span = _NameSpan(match.start(), end, person)
            if _name_in_location_context(line, match.start(), person):
                continue
            if _name_matches_location(person, location_names):
                continue
            if _looks_like_person_name(person, company_name):
                names.append((span, person))
        team = MARKDOWN_TEAM_RE.search(line)
        if team and len(names) <= 1:
            person = team.group(1).strip()
            person, _end = _extend_hyphenated_name(line, team.end(1), person)
            title = _clean_markdown_title(team.group(2))
            if (
                _looks_like_person_name(person, company_name)
                and _looks_like_role_title(title)
                and not _name_in_location_context(line, team.start(1), person)
                and not _name_matches_location(person, location_names)
            ):
                pairs.append((person, title, line))
                continue
        titles = list(TITLE_PHRASE_RE.finditer(line))
        if not names or not titles:
            continue
        claimed_titles: set[int] = set()
        for name_match, person in names:
            owned = [
                title
                for title in titles
                if id(title) not in claimed_titles
                and _title_belongs_to_person(name_match, title, names)
            ]
            if not owned:
                continue
            nearest = min(
                owned,
                key=lambda item: min(
                    abs(item.start() - name_match.end()),
                    abs(name_match.start() - item.end()),
                ),
            )
            title_text = nearest.group(1).strip()
            if not _looks_like_role_title(title_text):
                continue
            claimed_titles.add(id(nearest))
            pairs.append((person, title_text, line))
    return dedupe_person_title_pairs(pairs)


LEAD_ECHO_RE = re.compile(r"lead input|^[\s\-*]*lead\b[^:]{0,20}:", re.IGNORECASE)


LEAD_ONLY_CONTACT = "[unverified: given with the lead, not named on any page read]"


def mark_unseen_contact(report: str, lead: Any, pages: PagesRead | None) -> str:
    """
    The researchers are told who the contact is, and sometimes list them as a finding
    with the company's homepage as the source. If no page names them, say so instead.
    """
    data = _as_mapping(lead)
    contact, title = data.get("contact_name", "").strip(), data.get("contact_title", "").strip()
    if not contact or not pages or pages.name_person(contact, data):
        return report
    lines = report.splitlines()
    start = next((n for n, line in enumerate(lines) if LEADERSHIP_HEADING_RE.match(line)), None)
    if start is None:
        return report
    end = next((n for n in range(start + 1, len(lines)) if HEADING_RE.match(lines[n])), len(lines))
    listed = False
    for number in range(start + 1, end):
        if _normalize_text(contact) in _normalize_text(lines[number]):
            bare = UNVERIFIED_TAG_RE.sub("", SOURCE_TAG_RE.sub("", lines[number])).rstrip()
            lines[number] = f"{bare} {LEAD_ONLY_CONTACT}"
            listed = True
    if not listed:
        lines.insert(start + 1, f"- {', '.join(filter(None, (contact, title)))} {LEAD_ONLY_CONTACT}")
    return "\n".join(lines) + "\n"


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
    # The report also repeats what the lead said, marked unverified or as one side of a
    # conflict. That isn't research agreeing with it.
    contact_title_confirmed = bool(
        contact_name
        and contact_title
        and any(
            names_match(contact_name, person)
            and titles_equivalent(contact_title, title)
            and not line_is_unverified(line)
            and not LEAD_ECHO_RE.search(line)
            for person, title, line in pairs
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
    rendered_location = ""
    for line in (report or "").splitlines():
        if re.search(r"\blocation\b", line, re.IGNORECASE):
            rendered = RENDERED_CONFLICT_RE.search(line)
            if rendered:
                rendered_location = rendered.group(2)
                break
    if rendered_location:
        research_location = rendered_location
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
    conflicts.extend(detect_founding_year_conflicts(lead, report))
    conflicts.extend(detect_website_conflicts(lead, report))
    return conflicts


def _lead_founding_year(data: dict[str, str]) -> str:
    explicit = (data.get("founding_year") or "").strip()
    if re.fullmatch(r"\d{4}", explicit):
        return explicit
    notes = data.get("notes") or ""
    match = YEAR_FOUNDED_RE.search(notes)
    if match:
        return match.group(1)
    match = re.search(r"\b(?:trading|operating|open|in business|started|began) (?:since |in )?(?:about |around )?((?:19|20)\d{2})\b", notes, re.IGNORECASE)
    if match:
        return match.group(1)
    match = re.search(r"\b(19|20)\d{2}\b", notes)
    if match and re.search(r"found", notes, re.IGNORECASE):
        return match.group(0)
    return ""


def _other_year(found: str, lead_year: str, data: Mapping[str, str]) -> bool:
    """Whether this isn't the lead's year. "About 2015" and 2016 are the same."""
    about = re.search(rf"\b(?:about|around|circa|roughly|c\.?) ?{lead_year}\b", data.get("notes") or "", re.IGNORECASE)
    if about and found.isdigit():
        return abs(int(found) - int(lead_year)) > 1
    return found != lead_year


def extract_research_founding_years(report: str) -> list[str]:
    years: list[str] = []
    for line in _strip_quality_block(report).splitlines():
        if LEAD_ECHO_RE.search(line) or re.search(r"\blead notes\b|\bper lead\b", line, re.IGNORECASE):
            continue
        if MODEL_CONFLICT_SECTION_RE.match(line):
            continue
        sourced = bool(SOURCE_TAG_RE.search(line) or URL_RE.search(line))
        for match in YEAR_FOUNDED_RE.finditer(line):
            year = match.group(1)
            # A founding year with no source is not a researched fact.
            if year not in years and sourced:
                years.append(year)
        rendered = RENDERED_CONFLICT_RE.search(line)
        if rendered and re.search(r"year founded|founding|incorporation", line, re.IGNORECASE):
            year_match = re.search(r"\b((?:19|20)\d{2})\b", rendered.group(2))
            if year_match and year_match.group(1) not in years:
                years.append(year_match.group(1))
        trusted = re.search(
            r"\btrusted by (?:our )?(?:customers|clients|patients)\W+since\W+((?:19|20)\d{2})\b",
            line,
            re.IGNORECASE,
        )
        if trusted and trusted.group(1) not in years and sourced:
            years.append(trusted.group(1))
    return years


def extract_research_founding_year(report: str) -> str:
    years = extract_research_founding_years(report)
    return years[0] if years else ""


def detect_founding_year_conflicts(lead: Any, report: str) -> list[FactConflict]:
    data = _as_mapping(lead)
    lead_year = _lead_founding_year(data)
    if not lead_year:
        return []
    conflicts: list[FactConflict] = []
    for research_year in extract_research_founding_years(report):
        if _other_year(research_year, lead_year, data):
            conflicts.append(
                FactConflict(
                    field="founding_year",
                    label="Year founded",
                    lead_value=lead_year,
                    research_value=research_year,
                )
            )
            break
    return conflicts


def _own_founding_year(pages: PagesRead | None, lead: Any) -> tuple[str, str]:
    """The year and page from the company's own site, if a page that was read gives one."""
    if not pages or lead is None:
        return "", ""
    home = _website_host(_as_mapping(lead).get("company_website", ""))
    for year, address in pages.founding_years(lead):
        if year and address and home and _website_host(address) == home:
            return year, address
    return "", ""


def settle_founding_year_conflicts(
    conflicts: list[FactConflict],
    lead: Any,
    pages: PagesRead | None,
    report: str = "",
) -> list[FactConflict]:
    """
    The company's own site wins over a directory. If that year matches what the user
    typed, there is nothing to confirm. A year with no source is dropped. Every year
    that stays in a dispute names the page it came from.
    """
    data = _as_mapping(lead) if lead is not None else {}
    lead_year = _lead_founding_year(data)
    own_year, _own_source = _own_founding_year(pages, lead)
    kept: list[FactConflict] = []
    for conflict in conflicts:
        if conflict.field != "founding_year":
            kept.append(conflict)
            continue
        research_year = _first_year(conflict.research_value)
        research_source = ""
        if pages and research_year:
            research_source = pages.year_source(research_year, lead)
        if conflict.sources:
            research_source = research_source or next((item for item in reversed(conflict.sources) if item and item != "lead input"), "")
        if not research_source:
            tagged = next(
                (
                    URL_RE.search(line).group(0)
                    for line in (report or "").splitlines()
                    if research_year and research_year in line and URL_RE.search(line)
                ),
                "",
            )
            research_source = tagged
        # Pages were read and none of them give this year: drop the unsourced value.
        if pages and (not research_year or not research_source):
            continue
        if not research_year:
            continue
        if lead_year and own_year and not _other_year(own_year, lead_year, data):
            continue
        lead_source = "lead input" if lead_year else (conflict.sources[0] if conflict.sources else "")
        if not lead_year:
            lead_source = (
                (pages.year_source(_first_year(conflict.lead_value), lead) if pages else "")
                or (conflict.sources[0] if conflict.sources else "")
            )
            if pages and not lead_source:
                continue
        if research_source:
            lead_source = lead_source or ("lead input" if lead_year else "")
            sources = (lead_source, research_source) if lead_source else conflict.sources
        else:
            sources = conflict.sources
        named = (lead_source, research_source)
        kept.append(
            replace(
                conflict,
                research_value=research_year,
                sources=named if all(named) else conflict.sources,
            )
        )
    return kept


YEAR_FOUNDED_HEADER_RE = re.compile(
    r"^(\s*(?:[-*]\s+)?)(\*\*)?(Year Founded|Founded(?: Year)?|Incorporation Year)(\*\*)?\s*:\s*(.+)$",
    re.IGNORECASE,
)


def _first_year(value: str) -> str:
    match = re.search(r"\b((?:19|20)\d{2})\b", value or "")
    return match.group(1) if match else (value or "").strip()


def rewrite_disputed_founding_year_header(
    report: str,
    conflicts: list[FactConflict],
) -> str:
    """Do not present an unconfirmed lead founding year as a sourced fact."""
    founding = next((item for item in conflicts if item.field == "founding_year"), None)
    if founding is None:
        return report
    lead_year = _first_year(founding.lead_value)
    research_year = _first_year(founding.research_value)
    if not lead_year or not research_year or lead_year == research_year:
        return report
    out: list[str] = []
    for line in (report or "").splitlines():
        match = YEAR_FOUNDED_HEADER_RE.match(line)
        if not match:
            out.append(line)
            continue
        value = match.group(5)
        if "disputed" in value.lower():
            out.append(line)
            continue
        header_year = _first_year(value)
        if header_year and header_year == research_year and header_year != lead_year:
            out.append(line)
            continue
        prefix = match.group(1)
        out.append(
            f"{prefix}**Year Founded:** disputed — "
            + (f"one source says {lead_year}, another {research_year}" if founding.sources else f"lead input {lead_year} vs research {research_year}")
            + ". Treat this field as disputed; do not "
            + ("treat either year as confirmed." if founding.sources else "treat the lead year as confirmed.")
        )
    return "\n".join(out).rstrip() + ("\n" if report else "")


def extract_model_conflict_lines(report: str) -> list[str]:
    """Keep conflict statements the compiler already wrote."""
    lines = (report or "").splitlines()
    collected: list[str] = []
    in_section = False
    for line in lines:
        if HEADING_RE.match(line) and "lead vs research conflict" in line.lower():
            in_section = True
            continue
        if in_section and HEADING_RE.match(line):
            break
        if not in_section:
            continue
        stripped = line.strip()
        if not stripped or stripped.lower() in {"- none detected", "none detected", "- none"}:
            continue
        if _is_markdown_table_header_or_separator(stripped):
            continue
        if (
            re.search(r"conflict|vs\.?|versus|lead input|lead:|one source says", stripped, re.IGNORECASE)
            or MODEL_SIDE_RE.match(stripped)
            or re.search(r":\**\s*$", stripped)
        ):
            collected.append(stripped if stripped.startswith("- ") else f"- {stripped}")
    return _join_conflict_sides(collected)


TABLE_SEPARATOR_RE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")
TABLE_HEADER_RE = re.compile(
    r"^\|?\s*(?:field|item)\s*\|.+\|\s*(?:status|flag|researched(?:\s+value)?)\s*\|?\s*$",
    re.IGNORECASE,
)


def _is_markdown_table_header_or_separator(line: str) -> bool:
    stripped = (line or "").strip()
    if not stripped:
        return False
    if TABLE_SEPARATOR_RE.match(stripped):
        return True
    if TABLE_HEADER_RE.match(stripped):
        return True
    if stripped.startswith("|") and re.search(
        r"\|\s*(?:lead input|researched(?:\s+value)?)\s*\|",
        stripped,
        re.IGNORECASE,
    ) and not re.search(r"conflict|vs\.?|versus|\d{4}|\d+\s*[-–—]\s*\d+", stripped, re.IGNORECASE):
        return True
    return False


MODEL_SIDE_RE = re.compile(
    r"^[\s\-*]*(?P<side>lead|research)(?:ed|\s+input|\s+value|\s+finding)?s?\s*\**\s*:\s*\**\s*(?P<value>.+)$",
    re.IGNORECASE,
)


def _join_conflict_sides(lines: list[str]) -> list[str]:
    """The compiler sometimes writes each side on its own line. Put them back together."""
    joined: list[str] = []
    topic, lead_side = "", ""
    for line in lines:
        side = MODEL_SIDE_RE.match(line)
        if not side:
            topic = line.strip(" -*:") if re.search(r":\**\s*$", line) else ""
            if not topic:
                joined.append(line)
        elif side["side"].lower() == "lead":
            lead_side = side["value"].strip()
        elif lead_side:
            both = f"lead input `{lead_side}` vs research `{side['value'].strip()}`"
            joined.append(f"- {topic or 'Lead vs research'}: {both}")
            lead_side = ""
    return joined


NO_VALUE_RE = re.compile(
    r"^\W*(?:(?:left |was |is )?(?:blank|empty|missing|none|null|n/?a|tbd|unknown|undisclosed|unspecified)"
    r"|not (?:\w+ )?(?:found|given|supplied|provided|specified|stated|disclosed|available|confirmed|known|applicable))?\W*$",
    re.IGNORECASE,
)


def _is_real_conflict(field: str, conflict: FactConflict, lead: Mapping[str, str] | None) -> bool:
    """The compiler also lists figures that agree, and ones that only one side gave."""
    if NO_VALUE_RE.match(conflict.lead_value) or NO_VALUE_RE.match(conflict.research_value):
        return False
    column = {"founding_year": "", "contact_role": "", "website": "company_website"}.get(field, field)
    if lead is not None and column in lead and not lead[column].strip():
        return False
    if field == "employee_count":
        spans = [
            parse_employee_span(text) or parse_employee_span(f"{text} employees")
            for text in (conflict.lead_value, conflict.research_value)
        ]
        if all(spans):
            return employee_spans_conflict(spans[0], spans[1])
    return _normalize_text(conflict.lead_value) != _normalize_text(conflict.research_value)


def _lead_side(field: str, lead: Mapping[str, str] | None) -> str:
    """What the lead said, for a conflict the compiler wrote without showing both sides."""
    lead = lead or {}
    if field == "contact_role":
        return ", ".join(filter(None, (lead.get("contact_name"), lead.get("contact_title"))))
    return lead.get("company_website" if field == "website" else field, "").strip()


def _settle_sides(conflict: FactConflict, given: Mapping[str, str], lead: Any, pages: PagesRead | None) -> FactConflict | None:
    """
    The compiler sometimes says the lead gave a value that nobody typed. Only a value the lead
    has can be the lead's side. Otherwise two sources disagree, and both are named.
    """
    field = conflict.field
    if field == "model_conflict":
        # It didn't say which field this is, so it only counts when somebody typed that value.
        said = _normalize_text(conflict.lead_value)
        typed = next((name for name, value in given.items() if said and said in _normalize_text(str(value))), "")
        if not typed and given.get("location") and not texts_conflict(given["location"], conflict.lead_value):
            typed = "location"
        if typed == "location":
            # One can be inside the other, such as Lekki, Lagos and the cities a company delivers to.
            if not texts_conflict(given["location"], conflict.research_value):
                return None
            return replace(conflict, field="location", label="Location", lead_value=given["location"])
        return conflict if typed else None
    if field == "founding_year":
        years = re.findall(r"\b(?:19|20)\d{2}\b", f"{conflict.lead_value} {conflict.research_value}")
        if mine := _lead_founding_year(dict(given)):
            others = [year for year in years if _other_year(year, mine, given)]
            return replace(conflict, lead_value=mine, research_value=others[0]) if others else None
        both = list(dict.fromkeys(years))[:2]
        if len(both) < 2:
            return None
        links = tuple(pages.year_source(year, lead) if pages else "" for year in both) if not conflict.sources else conflict.sources
        return replace(conflict, lead_value=both[0], research_value=both[1], sources=links)
    if field != "contact_role" and (mine := _lead_side(field, given)):
        conflict = replace(conflict, lead_value=mine)
        if field == "location" and not texts_conflict(mine, conflict.research_value):
            return None
    return conflict


def merge_model_conflicts(
    conflicts: list[FactConflict],
    report: str,
    lead: Any = None,
    pages: PagesRead | None = None,
) -> list[FactConflict]:
    merged = list(conflicts)
    given = _as_mapping(lead) if lead is not None else None
    known_fields = {item.field for item in merged}
    field_hints = (
        ("founding_year", r"year founded|founding|incorporation"),
        ("employee_count", r"employee|headcount|company size"),
        ("annual_revenue", r"revenue"),
        ("location", r"location|headquarters|\bhq\b"),
        ("website", r"website|domain"),
        ("industry", r"industry"),
        ("contact_role", r"contact title|contact role|leadership|managing director|ceo"),
    )
    for line in extract_model_conflict_lines(report):
        field = "model_conflict"
        label = "Lead vs research"
        for candidate, pattern in field_hints:
            if re.search(pattern, line, re.IGNORECASE):
                field = candidate
                label = candidate.replace("_", " ").title()
                break
        if field in known_fields:
            continue
        years = re.findall(r"\b(?:19|20)\d{2}\b", line)
        spans = parse_all_employee_spans(line)
        lead_value = ""
        research_value = line
        rendered = RENDERED_CONFLICT_RE.search(line)
        links: tuple[str, ...] = ()
        if sides := SOURCES_DISAGREE_RE.search(line):
            lead_value, research_value, links = sides[1], sides[3], (sides[2] or "", sides[4] or "")
        elif rendered:
            lead_value, research_value = rendered.group(1), rendered.group(2)
        elif field == "founding_year" and len(years) >= 2:
            lead_value, research_value = years[0], years[1]
        elif field == "employee_count" and len(spans) >= 2:
            lead_value = f"{spans[0][0]}-{spans[0][1]}"
            research_value = f"{spans[1][0]}-{spans[1][1]}"
        conflict = FactConflict(
            field=field,
            label=label if field != "founding_year" else "Year founded",
            lead_value=lead_value or _lead_side(field, given),
            research_value=research_value,
            sources=links,
        )
        if not conflict.lead_value:
            continue
        if not _is_real_conflict(field, conflict, given):
            continue
        if given is not None:
            settled = _settle_sides(conflict, given, lead, pages)
            if settled is None or settled.field in known_fields:
                continue
            conflict = settled
        merged.append(conflict)
        known_fields.add(conflict.field)
    return merged


def _website_host(value: str) -> str:
    from leads_analyzer.company_identity import website_host

    return website_host(value)


def extract_research_website(report: str) -> str:
    body = _strip_quality_block(report)
    match = WEBSITE_LABEL_RE.search(body)
    if match:
        return match.group(1).strip(" .,;)]>")
    urls = extract_urls(body)
    return urls[0] if urls else ""


def detect_website_conflicts(lead: Any, report: str) -> list[FactConflict]:
    data = _as_mapping(lead)
    lead_site = (data.get("company_website") or data.get("website") or "").strip()
    lead_host = _website_host(lead_site)
    if not lead_host:
        return []
    research_site = extract_research_website(report)
    research_host = _website_host(research_site)
    body_hosts = {_website_host(url) for url in extract_urls(_strip_quality_block(report))}
    body_hosts.discard("")
    if lead_host in body_hosts or (research_host and research_host == lead_host):
        return []
    labelled = WEBSITE_LABEL_RE.search(_strip_quality_block(report) or "")
    if labelled and research_host and research_host != lead_host:
        return [
            FactConflict(
                field="website",
                label="Website",
                lead_value=lead_site,
                research_value=research_site,
            )
        ]
    return []


def extract_leadership_roster(
    text: str,
    company_name: str = "",
) -> list[tuple[str, str, str]]:
    return extract_person_title_pairs(text, company_name)


def preserve_leadership_section(
    report: str,
    corpus: str = "",
    company_name: str = "",
) -> str:
    """Keep scraped leadership names and titles in the compiled report."""
    body = report or ""
    roster = dedupe_person_title_pairs(
        extract_leadership_roster(f"{body}\n{corpus or ''}", company_name)
    )
    if not roster:
        return collapse_leadership_duplicates(body)
    existing_people = {
        _normalize_text(person)
        for person, _title, _ in extract_leadership_roster(body, company_name)
    }
    missing = [
        (person, title, line)
        for person, title, line in roster
        if _normalize_text(person) not in existing_people
        or person.lower() not in body.lower()
    ]
    has_heading = any(LEADERSHIP_HEADING_RE.match(line) for line in body.splitlines())
    if has_heading and not missing:
        return collapse_leadership_duplicates(body)
    lines = [
        "",
        "## Leadership",
        "Names and titles below are copied from researched or scraped leadership sources.",
    ]
    seen: set[str] = set()
    for person, title, line in roster:
        key = _normalize_text(person)
        if key in seen:
            continue
        seen.add(key)
        source = ""
        urls = extract_urls(line)
        if urls:
            source = f" [source: {urls[0]}]"
        elif line_has_source(line):
            labels = extract_source_labels(line)
            if labels:
                source = f" [source: {labels[0]}]"
        lines.append(f"- {person}, {title}{source}")
    section = "\n".join(lines) + "\n"
    if has_heading:
        # Append any missing people under the existing heading.
        out: list[str] = []
        inserted = False
        in_leadership = False
        for line in body.splitlines():
            if LEADERSHIP_HEADING_RE.match(line):
                in_leadership = True
                out.append(line)
                continue
            if in_leadership and HEADING_RE.match(line) and not inserted:
                for person, title, src_line in missing:
                    urls = extract_urls(src_line)
                    source = f" [source: {urls[0]}]" if urls else ""
                    out.append(f"- {person}, {title}{source}")
                inserted = True
                in_leadership = False
            out.append(line)
        if in_leadership and not inserted:
            for person, title, src_line in missing:
                urls = extract_urls(src_line)
                source = f" [source: {urls[0]}]" if urls else ""
                out.append(f"- {person}, {title}{source}")
        return collapse_leadership_duplicates("\n".join(out).rstrip() + "\n")
    # Insert before Sources or at the end of the body.
    out = []
    inserted = False
    for line in body.splitlines():
        if not inserted and SOURCES_HEADING_RE.match(line):
            out.extend(section.strip("\n").splitlines())
            out.append("")
            inserted = True
        out.append(line)
    if not inserted:
        out.extend(section.strip("\n").splitlines())
    return collapse_leadership_duplicates("\n".join(out).rstrip() + "\n")


def collapse_leadership_duplicates(report: str) -> str:
    """Keep one Leadership bullet per person, with the richest title."""
    lines = (report or "").splitlines()
    out: list[str] = []
    in_leadership = False
    pending: list[str] = []

    location_names = _location_names_in_text(report)

    def _flush() -> None:
        parsed: list[tuple[str, str, str]] = []
        passthrough: list[str] = []
        for item in pending:
            match = re.match(
                # Stops at a bracket, so a comma inside a source isn't read as "name, title".
                r"^(\s*[-*]\s+)([^,\[]+),\s+(.+?)(\s+\[source:[^\]]+\])?\s*$",
                item,
            )
            if not match:
                if not _names_only_jobs(item):
                    passthrough.append(item)
                continue
            person = match.group(2).strip()
            title = match.group(3).strip()
            source = match.group(4) or ""
            if (
                not _looks_like_person_name(person)
                or not _looks_like_role_title(title)
                or _name_matches_location(person, location_names)
            ):
                continue
            parsed.append((person, title, f"{match.group(1)}{person}, {title}{source}"))
        kept = dedupe_person_title_pairs(
            [(person, title, line) for person, title, line in parsed]
        )
        rendered = {
            (_normalize_text(person), title): line for person, title, line in parsed
        }
        out.extend(passthrough)
        for person, title, _line in kept:
            line = rendered.get((_normalize_text(person), title))
            if line:
                out.append(line)

    for line in lines:
        if LEADERSHIP_HEADING_RE.match(line):
            if in_leadership:
                _flush()
                pending = []
            in_leadership = True
            out.append(line)
            continue
        if in_leadership and HEADING_RE.match(line):
            _flush()
            pending = []
            in_leadership = False
            out.append(line)
            continue
        if in_leadership:
            pending.append(line)
            continue
        out.append(line)
    if in_leadership:
        _flush()
    return "\n".join(out).rstrip() + ("\n" if report else "")


def rewrite_sources_section(report: str) -> str:
    """Keep cited URLs in Sources and drop uncited leftovers."""
    body = report or ""
    cited_urls = extract_urls(_strip_quality_block(body))
    cited_labels = extract_source_labels(_strip_quality_block(body))
    lines = body.splitlines()
    out: list[str] = []
    in_sources = False
    replaced = False
    for line in lines:
        if HEADING_RE.match(line) and SOURCES_HEADING_RE.match(line):
            in_sources = True
            replaced = True
            out.append(line)
            urls = []
            for url in cited_urls:
                if url not in urls:
                    urls.append(url)
            named = [
                label
                for label in cited_labels
                if label not in urls
                and not str(label).startswith("http")
                and usable_source_label(label)
            ]
            urls = [url for url in urls if usable_source_label(url)]
            if not urls and not named:
                out.append("- none recorded")
            for url in urls:
                out.append(f"- {url}")
            for label in named:
                out.append(f"- {label} [missing URL]")
            continue
        if in_sources:
            if HEADING_RE.match(line):
                in_sources = False
                out.append(line)
            continue
        out.append(line)
    if not replaced:
        out.append("")
        out.append("## Sources")
        urls = []
        for url in cited_urls:
            if url not in urls:
                urls.append(url)
        urls = [url for url in urls if usable_source_label(url)]
        if urls:
            out.extend(f"- {url}" for url in urls)
        else:
            named = [
                label
                for label in cited_labels
                if not str(label).startswith("http") and usable_source_label(label)
            ]
            if named:
                out.extend(f"- {label} [missing URL]" for label in named)
            else:
                out.append("- none recorded")
    return "\n".join(out).rstrip() + ("\n" if report else "")


def inject_conflict_section(report: str, conflicts: list[FactConflict]) -> str:
    """Write deterministic lead-vs-research conflicts into the report body."""
    rendered = [conflict.render() for conflict in conflicts] or ["- none detected"]
    section_lines = ["## Lead vs Research Conflicts", *rendered, ""]
    lines = (report or "").splitlines()
    out: list[str] = []
    in_section = False
    replaced = False
    for line in lines:
        if HEADING_RE.match(line) and "lead vs research conflict" in line.lower():
            in_section = True
            replaced = True
            out.extend(section_lines)
            continue
        if in_section:
            if HEADING_RE.match(line):
                in_section = False
                out.append(line)
            continue
        out.append(line)
    if not replaced:
        inserted = False
        rebuilt: list[str] = []
        for line in out:
            if not inserted and SOURCES_HEADING_RE.match(line):
                rebuilt.extend(section_lines)
                inserted = True
            rebuilt.append(line)
        if not inserted:
            rebuilt.extend(["", *section_lines])
        out = rebuilt
    return "\n".join(out).rstrip() + ("\n" if report else "")


def contact_title_check_notes(lead: Any, report: str, recent_signals: str = "") -> str:
    conflicts = detect_contact_role_conflicts(lead, report, recent_signals)
    data = _as_mapping(lead)
    contact = f"{data.get('contact_name', '')}, {data.get('contact_title', '')}".strip(", ")
    if not conflicts and LEAD_ONLY_CONTACT in (report or ""):
        return (
            f"Contact title check: no page the researchers read names `{contact}` at this company. "
            "Treat the name and title as given by the lead, not as confirmed."
        )
    if not conflicts:
        return (
            f"Contact title check: lead input `{contact}` was not contradicted "
            "by researched leadership titles."
        )
    lines = [
        "Contact title check: researched leadership disagrees with the lead input. "
        "Do not silently assume the lead title is current."
    ]
    lines.extend(conflict.render() for conflict in conflicts)
    return "\n".join(lines)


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
        if RENDERED_CONFLICT_RE.search(line):
            continue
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
            "are marked [unverified]. A claim that already has a source is not",
            "left tagged [unverified]. Inferences are labelled. Conflicts between",
            "the lead input and the research stay visible. Named sources without",
            "a URL are flagged [missing URL].",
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
            "### Not This Company",
            *(
                [f"- {item}" for item in result.identity_rejections]
                or ["- none"]
            ),
            "",
            "### May Be Another Company",
            *(result.doubtful or ["- none"]),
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


def _line_cites_lead_website(line: str, identity: dict[str, str] | None) -> bool:
    if not identity:
        return False
    host = _website_host(identity.get("company_website") or "")
    if not host:
        return False
    for url in extract_urls(line or ""):
        found = _website_host(url)
        if found == host or found.endswith("." + host):
            return True
    return False


def mark_off_company_claims(
    report: str,
    lead: Any = None,
) -> tuple[str, list[str]]:
    """Flag look-alike and sector claims so they are not treated as company facts."""
    identity = lead_identity(lead, report)
    if not identity.get("company_name") and not identity.get("company_website"):
        return report, []
    lines = (report or "").splitlines()
    out: list[str] = []
    rejected: list[str] = []
    in_quality = False
    for line in lines:
        if line.strip() == QUALITY_HEADING:
            in_quality = True
        if in_quality or not _looks_like_claim(line) or line_is_not_this_company(line):
            if line_is_not_this_company(line):
                rejected.append(re.sub(r"^[-*]\s+", "", line).strip())
            out.append(line)
            continue
        if _line_cites_lead_website(line, identity):
            out.append(line)
            continue
        if not claim_is_about_company(line, identity):
            tagged = _append_tag(line, NOT_THIS_COMPANY_TAG)
            rejected.append(re.sub(r"^[-*]\s+", "", tagged).strip())
            out.append(tagged)
        else:
            out.append(line)
    return "\n".join(out).rstrip() + ("\n" if report else ""), rejected


def rewrite_unknown_revenue(report: str) -> str:
    """Replace guessed revenue ranges when there is no company-specific financial evidence."""
    text = report or ""
    revenue = _section_text(text, ("revenue",))
    if not revenue.strip():
        return text
    if re.search(r"\brevenue:\s*not found\b|\brevenue is unknown\b", revenue, re.IGNORECASE):
        return text
    has_range = bool(REVENUE_RANGE_LINE_RE.search(revenue))
    if not has_range:
        return text
    report_and_revenue = f"{revenue}\n{text}"
    generic = bool(
        GENERIC_REVENUE_EVIDENCE_RE.search(revenue)
        or NO_COMPANY_FINANCIALS_RE.search(revenue)
        or (
            GENERIC_REVENUE_EVIDENCE_RE.search(text)
            and not COMPANY_FINANCIAL_EVIDENCE_RE.search(revenue)
        )
    )
    company_specific = bool(COMPANY_FINANCIAL_EVIDENCE_RE.search(revenue))
    if company_specific and not NO_COMPANY_FINANCIALS_RE.search(revenue):
        return text
    if not generic:
        return text
    _ = report_and_revenue
    lines = text.splitlines()
    out: list[str] = []
    in_revenue = False
    replaced = False
    for line in lines:
        if HEADING_RE.match(line):
            title = HEADING_RE.sub("", line).strip().lower()
            if in_revenue and not replaced:
                out.extend(UNKNOWN_REVENUE_SECTION.rstrip().splitlines())
                replaced = True
            in_revenue = "revenue" in title
            out.append(line)
            continue
        if in_revenue:
            continue
        out.append(line)
    if in_revenue and not replaced:
        out.extend(UNKNOWN_REVENUE_SECTION.rstrip().splitlines())
    return "\n".join(out).rstrip() + ("\n" if text else "")


def rewrite_guessed_conflict_resolutions(report: str) -> str:
    """Keep both conflict values visible; drop a guessed middle figure."""
    lines = (report or "").splitlines()
    out: list[str] = []
    for line in lines:
        if GUESSED_CONFLICT_RE.search(line):
            cleaned = GUESSED_CONFLICT_RE.sub("", line)
            cleaned = re.sub(r"\s{2,}", " ", cleaned)
            cleaned = re.sub(r"\.\s*\.", ".", cleaned)
            cleaned = cleaned.replace(" .", ".").replace(" |", " |")
            cleaned = cleaned.replace("**CONFLICT**. .", "**CONFLICT**.")
            if "CONFLICT" in cleaned.upper() and "both values" not in cleaned.lower():
                if cleaned.rstrip().endswith("|"):
                    cleaned = cleaned.rstrip()[:-1].rstrip() + (
                        " Keep both values; do not settle with a guessed figure. |"
                    )
                else:
                    cleaned = (
                        cleaned.rstrip(" .")
                        + ". Keep both values; do not settle with a guessed figure."
                    )
            out.append(cleaned)
        else:
            out.append(line)
    return "\n".join(out).rstrip() + ("\n" if report else "")


def filter_recent_signals_for_company(
    signals: str,
    lead: Any = None,
    report: str = "",
) -> tuple[str, list[str]]:
    identity = lead_identity(lead, report)
    kept: list[str] = []
    rejected: list[str] = []
    for item in split_signal_items(signals):
        if not item.strip():
            continue
        if identity.get("company_name") and not claim_is_about_company(item, identity):
            rejected.append(item.strip())
            continue
        kept.append(item.strip())
    if not kept:
        return "", rejected
    rendered = "\n".join(
        item if item.startswith("- ") else f"- {item}" for item in kept
    )
    return rendered, rejected


_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DAY = rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}\.?,?\s+\d{{4}}|{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})"
SOURCE_DAY_RE = re.compile(rf"(https?://[^\s,;)\]]+)[,;]?\s*\(?({_DAY})", re.IGNORECASE)
WRITTEN_DAY_RE = re.compile(
    rf"(?:,?\s*(?:as\s+)?(?:reported|published|stated|announced|posted|dated)?\s*(?:on\s+)?)({_DAY})",
    re.IGNORECASE,
)


# "**26 Dec 2026:** Launched…", which says when it was seen, not when it happened.
OPENING_DAY_RE = re.compile(
    rf"(?<=^)(?P<start>\s*(?:[-*]|\d+\.)?\s*)\*{{0,2}}(?P<day>{_DAY})\s*(?::\*{{0,2}}|\*{{0,2}}\s*(?::|—|–|-))\s*",
    re.IGNORECASE,
)
PLAIN_DAY_RE = re.compile(rf"\b(?:as of |on )?(?P<day>{_DAY})\b", re.IGNORECASE)
PLAIN_WORDS = {
    "about", "also", "from", "have", "into", "more", "only", "over", "that", "their", "there",
    "these", "they", "this", "undated", "unverified", "were", "when", "which", "will", "with",
    "source", "inference", "based", "cited", "confirmed", "company", "january", "february", "march", "april", "june", "july", "august", "september", "october",
    "november", "december",
}
VIEWED_TAG_RE = re.compile(
    rf"\[(?:date|dated|as[- ]of):?\s*(?P<day>{_DAY})(?P<rest>;[^\]]*)?\]", re.IGNORECASE
)


def _day(text: str) -> date | None:
    text = re.sub(r"[.,]|(?<=\d)(?:st|nd|rd|th)\b", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"[A-Za-z]+", lambda word: word[0][:3].title(), text)
    for style in ("%Y-%m-%d", "%d %b %Y", "%b %d %Y"):
        try:
            return datetime.strptime(text, style).date()
        except ValueError:
            continue
    return None


def _page(url: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", url.lower()).rstrip("/.")


def use_source_dates(signals: str, research: str) -> str:
    """
    A signal can carry one article's date and another page's link, which makes an old
    page look new. Where the research noted a day beside that link, it wins.
    """
    days: dict[str, set[date]] = {}
    for url, day in SOURCE_DAY_RE.findall(research or ""):
        if found := _day(day):
            days.setdefault(_page(url), set()).add(found)

    fixed = []
    for line in signals.splitlines():
        tag = DATE_TAG_RE.search(line)
        claimed = parse_as_of_period(tag.group(0)) if tag else None
        links = {_page(url) for url in extract_urls(line)}
        known = days.get(links.pop(), set()) if len(links) == 1 else set()
        if claimed and known and not any(claimed[0] <= day <= claimed[1] for day in known):
            text = line[: tag.start()]
            for written in reversed(list(WRITTEN_DAY_RE.finditer(text))):
                if (day := _day(written.group(1))) and claimed[0] <= day <= claimed[1]:
                    text = text[: written.start()] + text[written.end() :]
            line = f"{text.rstrip()} [date: {max(known).isoformat()}]{line[tag.end() :]}"
        fixed.append(line)
    return "\n".join(fixed)


def drop_viewing_dates(text: str, today: date, pages: PagesRead | None = None) -> str:
    """
    A page with no date of its own can end up dated the day it was read, which makes
    it look like today's news. The day only counts if the page itself shows it.
    """
    fixed = []
    for line in (text or "").splitlines():
        if looks_like_report_metadata(line) or HEADING_RE.match(line.strip()):
            fixed.append(line)
            continue
        if today not in map(_day, re.findall(_DAY, line, re.IGNORECASE)):
            fixed.append(line)
            continue
        # A job page's own date shows when the advert really went up, which can be years ago.
        given = [day for url in extract_urls(line) if pages and (day := pages.posted(url))]
        if given and all(abs((today - day).days) > 1 for day in given):
            fixed.append(_swap_day(line, today, max(given)))
            continue
        if pages and pages.show_day(today, extract_urls(line)):
            fixed.append(line)
            continue

        def viewed(found: re.Match[str]) -> str:
            return found["start"] if _day(found["day"]) == today else found.group(0)

        def tagged(found: re.Match[str]) -> str:
            if _day(found["day"]) != today:
                return found.group(0)
            source = (found["rest"] or "").lstrip("; ")
            return f"[{source}]" if source else ""

        def plain(found: re.Match[str]) -> str:
            return "when checked" if _day(found["day"]) == today else found.group(0)

        bare = VIEWED_TAG_RE.sub(tagged, line)
        bare = PLAIN_DAY_RE.sub(plain, OPENING_DAY_RE.sub(viewed, bare))
        bare = re.sub(r"(?<=\S) {2,}", " ", bare).rstrip()
        # Another date on the line, such as the month of the post, is the one that counts.
        if not parse_as_of_period(bare) and "[undated" not in bare.lower():
            bare += " [undated: not confirmed recent]"
        fixed.append(bare)
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")


def drop_viewing_months(text: str, today: date, pages: PagesRead | None) -> str:
    """
    Told not to use the day they looked, the agents write its month: "as of December 2026" for
    a blog last updated in April. This month only counts if the page shows a date in it.
    """
    if not pages:
        return text
    name = today.strftime("%B")
    month = rf"(?:{name}|{name[:3]}\.?),? {today.year}"
    range_ = rf"{today:%Y-%m}(?:-\d{{2}})?(?: to {today:%Y-%m}-\d{{2}})?"
    tag = re.compile(rf"\s*\[(?:date|dated|as[- ]of):?\s*(?:{range_}|{month})\]", re.IGNORECASE)
    words = re.compile(rf"\s*\(?\b(?:as of|as at|in|during|this month,?) {month}\b\)?|\b{month}\b", re.IGNORECASE)
    fixed = []
    for line in (text or "").splitlines():
        bare = strip_recency_tags(line)
        span = parse_as_of_period(bare) if _looks_like_claim(line) else None
        if (
            not span
            or HEADING_RE.match(line.strip())
            or looks_like_report_metadata(line)
            or span[0] == span[1]
            or span[0] != today.replace(day=1)
            or (span[1].year, span[1].month) != (today.year, today.month)
            or pages.show_month(today, extract_urls(line))
        ):
            fixed.append(line)
            continue
        undated = words.sub(" ", tag.sub("", bare))
        undated = re.sub(r"(?<=\S)\s{2,}", " ", undated).rstrip()
        fixed.append(f"{undated} [undated: not confirmed recent]")
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")


def keep_event_dates(text: str, today: date, pages: PagesRead | None) -> str:
    """Keep the day of the event when a later post writes about it."""
    if not pages:
        return text
    fixed = []
    for line in (text or "").splitlines():
        links = extract_urls(line)
        span = parse_as_of_period(line) if _looks_like_claim(line) else None
        if not links or not span or span[0] != span[1] or not looks_like_event_line(line):
            fixed.append(line)
            continue
        page = " ".join(pages.text_at(links))
        event_day = event_date_on_page(page, today)
        posted = post_date_on_page(page, today)
        if event_day and posted and span[0] == posted and event_day != posted:
            line = _swap_day(line, posted, event_day)
        fixed.append(line)
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")


def use_page_days(texts: Iterable[str], today: date, pages: PagesRead | None) -> list[str]:
    """
    An exact day has to be on the page it came from. When a job page gives another day for its
    advert, that one is used. When nothing that was read shows the day, the claim is undated.
    """
    texts = list(texts)
    if not pages:
        return texts
    moved: dict[date, date | None] = {}

    def checked(line: str, sourced: bool) -> str:
        if HEADING_RE.match(line.strip()) or looks_like_report_metadata(line) or not _looks_like_claim(line):
            return line
        addresses = extract_urls(line)
        if bool(addresses) is not sourced:
            return line
        indent = line[: len(line) - len(line.lstrip())]
        fixed = indent + strip_recency_tags(line)
        changed = False
        for _ in range(4):
            span = parse_as_of_period(fixed)
            # The day of the run has its own check.
            if not span or span[0] != span[1] or span[0] == today:
                break
            day = span[0]
            right = pages.right_day(day, addresses, today) if sourced else moved.get(day, day)
            if right == day:
                break
            if sourced:
                moved[day] = right
            changed = True
            if right:
                fixed = _swap_day(fixed, day, right)
                continue
            month = pages.recovered_month(addresses, today) if sourced else None
            fixed = _swap_day(fixed, day, None)
            if month:
                fixed = f"{fixed} [as-of: {month:%Y-%m}]"
            break
        if not changed:
            return line
        if not parse_as_of_period(fixed) and "[undated" not in fixed.lower():
            fixed += " [undated: not confirmed recent]"
        return fixed

    for sourced in (True, False):  # A line with no link follows the ones that have one.
        texts = ["\n".join(checked(line, sourced) for line in text.split("\n")) for text in texts]
    return texts


def settle_job_dates(text: str, today: date, pages: PagesRead | None) -> str:
    """
    A job's exact day only stands when the advert's own page was opened and gives it. Search
    results are often a day or a month out, and some sites change the date when a job is renewed.
    Then only the month is kept. A line with no date gets the one its advert's page gives.
    """
    if not pages:
        return text
    fixed = []
    for line in text.split("\n"):
        links = extract_urls(line)
        if not links or not _looks_like_claim(line) or HEADING_RE.match(line.strip()) or not all(JOB_ADDRESS_RE.search(u) for u in links):
            fixed.append(line)
            continue
        bare = strip_recency_tags(line)
        span = parse_as_of_period(bare)
        if span and span[0] == span[1] and not pages.gives_day(span[0], links, today):
            bare = _swap_day(bare, span[0], None)
            if not parse_as_of_period(bare):
                bare = f"{bare} [as-of: {span[0]:%Y-%m}]"
            line = bare
        elif not span and len(links) == 1:
            posted, about = pages.posted(links[0]), pages.about(links[0])
            tag = f"[date: {posted}]" if posted and pages.gives_day(posted, links, today) else ""
            if not tag and (rough := posted or about):
                tag = f"[as-of: {rough:%Y-%m}]"
            if tag:
                line = re.sub(r"\s*(?:\[undated[^\]]*\]|\(undated[^)]*\)|,? ?date undated(?: and not confirmed recent)?)", "", bare).rstrip() + f" {tag}"
        fixed.append(line)
    return "\n".join(fixed)


def _swap_day(line: str, day: date, right: date | None) -> str:
    """Puts the right day in place of a wrong one, or takes the wrong one out."""
    if right:
        return re.sub(
            _DAY, lambda found: right.isoformat() if _day(found[0]) == day else found[0], line, flags=re.IGNORECASE
        )

    def tagged(found: re.Match[str]) -> str:
        if _day(found["day"]) != day:
            return found[0]
        source = (found["rest"] or "").lstrip("; ")
        return f"[{source}]" if source else ""

    line = VIEWED_TAG_RE.sub(tagged, line)
    line = OPENING_DAY_RE.sub(lambda found: found["start"] if _day(found["day"]) == day else found[0], line)
    line = WRITTEN_DAY_RE.sub(lambda found: "" if _day(found[1]) == day else found[0], line)
    return re.sub(r"(?<=\S)\s{2,}", " ", re.sub(r"\(\s*\)|\[\s*\]", "", line)).rstrip()


UNCONFIRMED_COMPANY = "[may be about another company]"
UNCONFIRMED_RE = re.compile(
    r"attribution\W+(?:is|remains)?\s*(?:still\s+)?(?:unconfirmed|not confirmed)"
    r"|(?:could not|couldn['’]t|cannot|can['’]t|unable to|not able to)\s+(?:be\s+)?"
    r"(?:verif|confirm|tell|establish|attribut)\w*[^.;]{0,160}?"
    r"\b(?:entity|compan(?:y|ies)|firm|concerns|refers to|is about|same[- ]named)\b",
    re.IGNORECASE,
)


def keep_unconfirmed_notes(text: str, corpus: str, company_name: str = "") -> str:
    """
    A researcher may say they couldn't tell whether something is about this company.
    The compiler tends to keep the claim and lose that note, so it's put back here.
    """
    company = set(_normalize_text(company_name).split())

    def subject(line: str) -> set[str]:
        plain = URL_RE.sub(" ", re.sub(r"\[(?:source|date|as[- ]of)[^\]]*\]", " ", line, flags=re.IGNORECASE))
        return {
            word
            for word in _normalize_text(plain).split()
            if len(word) > 3 and word not in company and word not in PLAIN_WORDS
        }

    doubted = [subject(line) for line in (corpus or "").splitlines() if UNCONFIRMED_RE.search(line)]
    if not doubted:
        return text
    fixed = []
    for line in (text or "").splitlines():
        words = subject(line) if _looks_like_claim(line) and UNCONFIRMED_COMPANY not in line else set()
        same = max((len(words & doubt) for doubt in doubted), default=0)
        fixed.append(_append_tag(line, UNCONFIRMED_COMPANY) if same >= 4 and same * 2 >= len(words) else line)
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")


def _without_repeats(lines: list[str]) -> list[str]:
    """The report and the signals often carry the same news, so the first of each link is kept."""
    kept: dict[str, str] = {}
    for line in lines:
        text = re.sub(r"^\s*(?:[-*]|\d+\.)\s+", "", line).strip()
        key = "|".join(map(_page, extract_urls(text))) or _normalize_text(text)
        kept.setdefault(key, f"- {text}")
    return list(kept.values())


def mark_same_named_company(
    text: str, lead: Any, pages: PagesRead | None, report: str = "", every_line: bool = False
) -> str:
    """
    News from another site only counts when something ties it to this company. Two companies
    can share a name, and an agent can't tell them apart by the name alone.
    """
    if lead is None or not pages:
        return text
    fixed = []
    in_signals = every_line
    for line in (text or "").splitlines():
        if HEADING_RE.match(line):
            title = HEADING_RE.sub("", line).lower()
            in_signals = every_line or "signal" in title
        news = in_signals or looks_like_event_line(line) or (looks_like_event_line(line) and parse_as_of_period(line))
        links = extract_urls(line)
        if news and links and _looks_like_claim(line) and UNCONFIRMED_COMPANY not in line:
            owned, rule, page = source_belongs(links, lead, pages)
            blocked_social = any(pages.open_failed(link) and "instagram." in link.lower() for link in links)
            # Ownership uses only the source. The older same-name check still runs after that.
            # An Instagram page that blocked the reader is kept undated, not treated as another company.
            if blocked_social:
                pass
            elif not owned or not pages.fit_lead(re.sub(r"\[[^\]]*\]", " ", line), links, lead, report):
                line = _append_tag(line, UNCONFIRMED_COMPANY)
            elif rule and page and not OWNED_RE.search(line):
                line = _append_tag(line, owned_tag(rule, page))
        fixed.append(line)
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")


ARTICLE_DATE = "[article date: the day it was written about, not the day it launched]"
SAYS_LAUNCHED_RE = re.compile(
    r"\b(?:re)?launch(?:es|ed|ing)?\b|\bunveil\w*|\bintroduc(?:es|ed|tion)\b|\bdebut\w*|\bopening of\b|\bwent live\b",
    re.IGNORECASE,
)


def launch_subject(line: str) -> set[str]:
    """The words that say what was launched, such as "reserve" in "Launch of Reserve X"."""
    plain = PLAIN_DAY_RE.sub(" ", URL_RE.sub(" ", re.sub(r"\[[^\]]*\]", " ", line)))
    plain = SAYS_LAUNCHED_RE.sub(" ", plain)
    names = {
        word
        for word in _normalize_text(" ".join(re.findall(r"\b[A-Z][\w'’-]+", plain))).split()
        if len(word) > 3 and word not in PLAIN_WORDS
    }
    return names or {word for word in _normalize_text(plain).split() if len(word) > 4 and word not in PLAIN_WORDS}


def mark_article_dates(
    text: str, pages: PagesRead | None, company_name: str = "", today: date | None = None
) -> str:
    """
    A blog post about something isn't its launch. When no page says it launched on that date,
    the line says the date is the article's, so nobody writes "launched 18 days ago".
    """
    if not pages:
        return text
    company = set(_normalize_text(company_name).split())
    fixed = []
    for line in (text or "").splitlines():
        body = re.sub(r"\[[^\]]*\]", " ", line)
        span = parse_as_of_period(line)
        if (
            span
            and (span[1] - span[0]).days <= 31
            and SAYS_LAUNCHED_RE.search(body)
            and _looks_like_claim(line)
            and "[article date" not in line
            and not line_is_not_this_company(line)
            and not pages.show_launch(launch_subject(line) - company, *span, today)
        ):
            line = _append_tag(line, ARTICLE_DATE)
        fixed.append(line)
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")


def annotate_recent_signals(
    signals: str,
    report: str = "",
    today: str | date | None = None,
    lead: Any = None,
    corpus: str = "",
) -> str:
    text = (signals or "").strip()
    if not text:
        return text
    filtered, _ = filter_recent_signals_for_company(text, lead, report)
    text = filtered or ""
    if not text:
        return text
    text = use_source_dates(text, f"{report}\n{corpus}")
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
        if line_is_inference(line) or line_is_not_this_company(line) or says_nothing_was_found(line):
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
        if line_is_inference(line) or line_is_not_this_company(line) or says_nothing_was_found(line):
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


def _identity_rejections_from_quality_block(report: str) -> list[str]:
    text = report or ""
    marker = "### Not This Company"
    if marker not in text:
        return []
    section = text.split(marker, 1)[1]
    section = section.split("### ", 1)[0]
    items: list[str] = []
    for line in section.splitlines():
        stripped = line.strip()
        if stripped.startswith("- ") and stripped != "- none":
            items.append(stripped[2:].strip())
    return items


MONTH_HEADING_RE = re.compile(
    r"^(?:#{1,6}\s+|\*\*)?"
    r"(January|February|March|April|May|June|July|August|September|"
    r"October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|"
    r"Oct|Nov|Dec)\.?\s+((?:19|20)\d{2})"
    r"(?:\*\*)?\s*$",
    re.IGNORECASE,
)


def restore_month_heading_dates(text: str, today: str | date | None = None) -> str:
    """Keep a month-only heading date instead of a run-date stamp."""
    from leads_analyzer.signal_recency import parse_as_of_period

    as_of = _as_of_date(today)
    today_iso = as_of.isoformat()
    current_span = None
    out: list[str] = []
    for line in (text or "").splitlines():
        heading = MONTH_HEADING_RE.match(line.strip().strip("*").strip())
        if heading or (
            HEADING_RE.match(line.strip()) and parse_as_of_period(line) and len(line.strip()) < 48
        ):
            current_span = parse_as_of_period(line)
            out.append(line)
            continue
        if HEADING_RE.match(line.strip()):
            current_span = None
            out.append(line)
            continue
        if not current_span:
            out.append(line)
            continue
        span = parse_as_of_period(line)
        month_tag = (
            f"[as-of: {current_span[0].isoformat()} to {current_span[1].isoformat()}]"
        )
        updated = line
        if span and span[0] == as_of and span[1] == as_of:
            updated = DATE_TAG_RE.sub("", updated)
            updated = AS_OF_TAG_RE.sub("", updated)
            updated = re.sub(
                rf"\[(?:recent|stale|unconfirmed):[^\]]*\]",
                "",
                updated,
                flags=re.IGNORECASE,
            )
            updated = re.sub(r"\s{2,}", " ", updated).rstrip()
            if month_tag.lower() not in updated.lower():
                updated = f"{updated} {month_tag}"
        elif span is None and _looks_like_claim(line):
            if month_tag.lower() not in updated.lower():
                updated = f"{updated.rstrip()} {month_tag}"
        out.append(updated)
    return "\n".join(out).rstrip() + ("\n" if text else "")


JOB_PAGE_RE = re.compile(r"\b(?:jobs?|vacanc\w+|careers?|hiring|recruit\w*|apply)\b", re.IGNORECASE)
# A role stays on one line. The line above it is often another job's title.
_ROLE = r"[A-Z][\w./'-]*(?:(?:[ \t]+|[ \t]*[,&/][ \t]*)(?:and|of|to|&|[A-Z][\w./'-]*)){0,6}"
MAX_ADVERTS = 8


def _role_key(role: str) -> str:
    """"Sales Executive (Hybrid)" and "Sales Executive" are the same role."""
    return _normalize_text(re.sub(r"\([^)]*\)", " ", role)) or _normalize_text(role)


def job_adverts(pages: PagesRead | None, lead: Any, report: str = "") -> list[tuple[str, str, str]]:
    """The roles this company advertised in the pages that were read: the role, its date if shown, and the link."""
    name = r"\W+".join(map(re.escape, company_name_tokens(lead_identity(lead)["company_name"])))
    if not pages or not name:
        return []
    # An advert's own page beats what a search engine says about it.
    own: dict[str, tuple[str, str, str]] = {}
    for item in pages.adverts:
        owned, _, _ = source_belongs([item.link], lead, pages, advert_company=item.company)
        fits = (
            re.search(rf"\b{name}\b", item.company, re.IGNORECASE)
            and owned
            and pages.fit_lead(item.role, [item.link], lead, report)
        )
        day = item.posted.isoformat() if item.posted else ""
        if fits and day >= own.get(_role_key(item.role), ("", "", ""))[1]:
            own[_role_key(item.role)] = (item.role, day, item.link)
    company = rf"(?i:{name})(?:\s+(?i:limited|ltd|plc|inc|llc))?\b\.?"
    advert = re.compile(rf"(?P<role>{_ROLE})\s+(?:at|[-–|])\s+{company}|{company}\s+(?i:hiring|recruits?)\s+(?P<sought>{_ROLE})")
    found: dict[str, tuple[str, str, str]] = {}
    for address, text in pages:
        # A person's profile also says "Sales Manager at", but it isn't an advert.
        if "/in/" in address:
            continue
        for match in advert.finditer(text):
            near = text[max(0, match.start() - 100) : match.end() + 200]
            role = re.sub(
                r"^(?:(?:apply|hiring|home|new|subscribe|urgent|vacancy)\s+)+|(?:\s+(?:in|job|jobs|at))+$",
                "",
                match["role"] or match["sought"],
                flags=re.IGNORECASE,
            )
            words = _normalize_text(role).split()
            if (
                not JOB_PAGE_RE.search(f"{address} {near}")
                or not set(words) & JOB_WORDS
                or set(words) & {"job", "jobs", "vacancies", "recruitment", "careers"}
                or not source_belongs([address], lead, pages)[0]
                or not pages.fit_lead(role, [address], lead, report)
            ):
                continue
            after = text[match.end() : match.end() + 160]
            span = parse_as_of_period(after)
            day = ""
            # A year alone is usually from something else on the page.
            if span and (span[1] - span[0]).days <= 31:
                day = f"{span[0]:%Y-%m-%d}" if span[0] == span[1] else f"{span[0]:%Y-%m}"
            if posted := pages.posted(address):
                day = posted.isoformat()
            elif about := pages.about(address):
                day = f"{about:%Y-%m}"
            if len(day) == 10 and not pages.gives_day(date.fromisoformat(day), [address], date.today()):
                day = day[:7]  # Only a search result gives the day, and those are often wrong.
            key = _role_key(role)
            if key not in found or day > found[key][1]:
                found[key] = (role, day, address)
    found = {key: item for key, item in found.items() if not own.get(key, ("", "", ""))[1]} | {
        key: item for key, item in own.items() if item[1] or key not in found
    }
    newest = sorted(found.values(), key=lambda item: item[1], reverse=True)
    return newest[:MAX_ADVERTS]


def add_job_adverts(report: str, pages: PagesRead | None, lead: Any) -> str:
    """Puts adverts the agents read but left out into the report's Hiring section."""
    adverts = job_adverts(pages, lead, report)
    if not adverts:
        return report
    lines = report.splitlines()
    at = next((i for i, line in enumerate(lines) if HEADING_RE.match(line) and "hiring" in line.lower()), None)
    if at is None:
        lines += ["", "## Hiring"]
        at = len(lines) - 1
    end = next((i for i in range(at + 1, len(lines)) if HEADING_RE.match(lines[i])), len(lines))
    # A role the agents listed with no date gets the date its advert gives. An entry can run over
    # several lines, such as the role, then its date, then its link.
    dated = [_role_key(role) for role, day, _ in adverts if day]
    entries: list[list[str]] = []
    for line in lines[at + 1 : end]:
        starts = not entries or not line.strip() or re.match(r"^(?:[-*]|\d+\.)\s", line)
        entries.append([line]) if starts else entries[-1].append(line)
    section = [
        line
        for entry in entries
        for line in entry
        if not (
            not parse_as_of_period("\n".join(entry))
            and any(re.search(rf"\b{re.escape(role)}\b", _normalize_text(URL_RE.sub(" ", " ".join(entry)))) for role in dated)
        )
    ]
    listed = _normalize_text(URL_RE.sub(" ", " ".join(section)))
    new = [
        f"- {role} (" + (f"job advert) [date: {day}]" if day else "job advert, date not shown)") + f" [source: {link}]"
        for role, day, link in adverts
        if _role_key(role) not in listed
    ]
    if new:
        section = [line for line in section if not re.search(r"\bnone found\b|\bnot found\b", line, re.IGNORECASE)]
    return "\n".join([*lines[: at + 1], *section, *new, *lines[end:]])


MAX_ADVERT_SIGNALS = 3


def add_advert_signals(signals: str, report: str, pages: PagesRead | None, lead: Any, today: date) -> str:
    """
    A recent advert is news about the company. The agents find it in some runs and miss it in
    others, so the newest ones are added from the adverts' own pages.
    """
    company = lead_identity(lead)["company_name"]
    recent = [
        item for item in job_adverts(pages, lead, report)
        if item[1] and 0 <= (today - date.fromisoformat(f"{item[1]}-01"[:10])).days <= 365
    ][:MAX_ADVERT_SIGNALS]
    lines = signals.splitlines()
    for role, day, link in recent:
        same = [
            line for line in lines
            if _page(link) in map(_page, extract_urls(line)) or re.search(rf"\b{re.escape(_role_key(role))}\b", _normalize_text(line))
        ]
        if any(parse_as_of_period(line) for line in same):
            continue
        # The agents had this one without its date.
        lines = [line for line in lines if line not in same]
        lines.append(f"- {company} posted a job advert for {role} [date: {day}] [source: {link}]")
    return "\n".join(lines) + ("\n" if lines else "")


def leave_out_repeats(text: str, doubtful: Iterable[str], lead: Any) -> str:
    """
    A story left out in one place can sit in another part of the report in other words, such as
    a plain job title under Hiring. Later steps would still build on it there.
    """
    home = _website_host(lead_identity(lead)["company_website"])
    doubtful = list(doubtful)
    links = {_page(url) for line in doubtful for url in extract_urls(line) if _website_host(url) != home}
    company = set(_normalize_text(lead_identity(lead)["company_name"]).split())

    def subject(line: str) -> set[str]:
        plain = URL_RE.sub(" ", re.sub(r"\[[^\]]*\]", " ", line))
        return {word for word in _normalize_text(plain).split() if len(word) > 3 and word not in company | PLAIN_WORDS}

    subjects = [subject(line) for line in doubtful]
    fixed = []
    for line in (text or "").splitlines():
        if _looks_like_claim(line) and UNCONFIRMED_COMPANY not in line:
            cited = {_page(url) for url in extract_urls(line)}
            words = set() if cited else subject(line)
            same = max((len(words & doubt) for doubt in subjects), default=0)
            if (cited and cited <= links) or (same >= 3 and same * 2 >= len(words)):
                line = _append_tag(line, UNCONFIRMED_COMPANY)
        fixed.append(line)
    return "\n".join(fixed) + ("\n" if (text or "").endswith("\n") else "")


FACT_LINE_RE = {
    "employees": re.compile(r"^[\s\-*]*(?:company size|employee count(?: range)?|employees|headcount)[\s*]*:[\s*]*(.+)$", re.IGNORECASE),
    "founded": re.compile(r"^[\s\-*]*(?:year founded|founded|founding year|incorporation year)[\s*]*:[\s*]*(.+)$", re.IGNORECASE),
    "place": re.compile(r"^[\s\-*]*(?:headquarters(?: location)?|hq(?: location)?|head office|location)[\s*]*:[\s*]*(.+)$", re.IGNORECASE),
    "revenue": re.compile(r"^[\s\-*]*(?:annual )?revenue(?: range)?[\s*]*:[\s*]*(.+)$", re.IGNORECASE),
}
NOT_ON_PAGE = "[unverified: the linked page doesn't say this]"
# "google.com/goto?url=…" and a page of results aren't where a fact comes from.
SEARCH_PAGE_RE = re.compile(r"^https?://(?:www\.)?(?:google|bing|duckduckgo)\.[a-z.]+/", re.IGNORECASE)


def _fact_on_page(fact: str, value: str, text: str) -> bool:
    plain = _normalize_text(re.sub(r"(?<=\d),(?=\d{3})", "", text))
    if fact == "employees":
        if not (span := parse_employee_span(value)):
            return True
        people = r"(?:employees?|staff|people|headcount|workforce|team|members|professionals|company size)"
        figure = rf"\b{span[0]}\b" if span[0] == span[1] else rf"\b{span[0]} (?:to |and )?{span[1]}\b"
        return bool(re.search(rf"{figure}.{{0,30}}?\b{people}\b|\b{people}\b.{{0,30}}?{figure}", plain))
    if fact == "founded":
        return not (year := _first_year(value)) or bool(re.search(rf"\b{year}\b", plain))
    if fact == "place":
        parts = [_normalize_text(part) for part in re.split(r"[,(;]", value)]
        return any(re.search(rf"\b{re.escape(part)}\b", plain) for part in parts if len(part) > 2)
    numbers = re.findall(r"\d+(?: \d+)*", _normalize_text(re.sub(r"(?<=\d),(?=\d{3})", "", value)))
    return not numbers or bool(re.search(rf"\b{numbers[0]}\b", plain))


def check_fact_sources(report: str, pages: PagesRead | None, lead: Any) -> str:
    """
    A main fact only keeps its link when that page says it. If another page that was read does,
    the link is changed to that one. Otherwise the fact is unverified, the same way in every run.
    """
    if not pages or lead is None:
        return report
    identity = lead_identity(lead)
    home = _website_host(identity["company_website"])
    fixed = []
    for line in report.splitlines():
        fact, found = next(((name, match) for name, rule in FACT_LINE_RE.items() if (match := rule.match(line))), ("", None))
        links = extract_urls(line) if found else []
        value = re.sub(r"\[[^\]]*\]", " ", found[1]) if found else ""
        if not links or line_is_inference(line) or GAP_HINT_RE.search(value) or re.search(r"\bnot found\b|\bunknown\b", value, re.IGNORECASE):
            fixed.append(line)
            continue
        if not any(_fact_on_page(fact, value, text) for text in pages.text_at(u for u in links if not SEARCH_PAGE_RE.match(u))):
            other = next(
                (
                    address for address, text in pages
                    if address and not SEARCH_PAGE_RE.match(address) and _fact_on_page(fact, value, text)
                    and ((home and _website_host(address) == home) or mentions_lead_company(text, identity))
                ),
                "",
            )
            bare = re.sub(r"\(\s*\)", "", URL_RE.sub("", SOURCE_TAG_RE.sub("", line))).rstrip()
            line = f"{bare} [source: {other}]" if other else f"{bare} {NOT_ON_PAGE}"
        fixed.append(line)
    return "\n".join(fixed) + ("\n" if report.endswith("\n") else "")


def add_founding_year(report: str, pages: PagesRead | None, lead: Any) -> str:
    """
    Fills in the year the company began when a page said it but the agents missed it, such as
    "we started off at our first store in 2015". Two sources that disagree are both kept.
    """
    def header_at(lines: list[str]) -> int | None:
        for i, line in enumerate(lines):
            if YEAR_FOUNDED_HEADER_RE.match(line) and not re.search(
                r"\b(?:vs\.?|versus|lead input|lead notes|disputed|one source says)\b", line, re.IGNORECASE
            ):
                return i
        return None

    found = [item for item in (pages.founding_years(lead) if pages else []) if item[0] and item[1]]
    if not found:
        # A year the agents wrote with no page behind it is not kept as a fact.
        lines = report.splitlines()
        at = header_at(lines)
        if at is not None:
            value = YEAR_FOUNDED_HEADER_RE.match(lines[at])[5]
            if _first_year(value) and not (SOURCE_TAG_RE.search(lines[at]) or URL_RE.search(lines[at])):
                lines[at] = "- **Year founded:** Not found"
                return "\n".join(lines) + "\n"
        return report
    lines = report.splitlines()
    at = header_at(lines)
    known = _first_year(re.sub(r"\[[^\]]*\]", "", YEAR_FOUNDED_HEADER_RE.match(lines[at])[5])) if at is not None else ""
    home = _website_host(_as_mapping(lead).get("company_website", "")) if lead is not None else ""
    own = next((item for item in found if home and _website_host(item[1]) == home), None)
    primary = own or found[0]
    others = [item for item in found if item[0] != primary[0]]
    if re.fullmatch(r"\d{4}", known):
        sourced = bool(at is not None and (SOURCE_TAG_RE.search(lines[at]) or URL_RE.search(lines[at])))
        if own and known != own[0]:
            line = f"- **Year founded:** {own[0]} [source: {own[1]}]"
            if others:
                line += f"; another page says {others[0][0]} [source: {others[0][1]}]"
            elif known != own[0]:
                other = next((item for item in found if item[0] == known), None)
                if other:
                    line += f"; another page says {other[0]} [source: {other[1]}]"
            lines[at] = line
            return "\n".join(lines) + "\n"
        if not sourced:
            lines[at] = f"- **Year founded:** {primary[0]} [source: {primary[1]}]"
            return "\n".join(lines) + "\n"
        different = [item for item in found if item[0] != known]
        if not different or re.search(rf"\b{different[0][0]}\b", lines[at]):
            return report
        lines[at] = f"{lines[at].rstrip()}; another page says {different[0][0]} [source: {different[0][1]}]"
        return "\n".join(lines) + "\n"
    line = f"- **Year founded:** {primary[0]} [source: {primary[1]}]"
    if others:
        line += f"; another page says {others[0][0]} [source: {others[0][1]}]"
    if at is not None:
        lines[at] = line
    else:
        overview = next((i for i, text in enumerate(lines) if HEADING_RE.match(text) and "overview" in text.lower()), None)
        if overview is None:
            return report
        lines.insert(overview + 1, line)
    return "\n".join(lines) + "\n"


def review_research(
    report: str,
    lead: Any = None,
    recent_signals: str = "",
    today: str | date | None = None,
    research_corpus: str = "",
    pages: PagesRead | None = None,
) -> ResearchQualityResult:
    """
    Annotate a research report so later stages can see source quality.

    Pass `pages` to check the contact and same-day dates against what was really read.
    """
    as_of = _as_of_date(today)
    previous_rejections = _identity_rejections_from_quality_block(report)
    company_name = ""
    if lead is not None:
        company_name = _as_mapping(lead).get("company_name", "")
    cleaned = normalize_report_markup(_strip_quality_block(report))
    cleaned = drop_viewing_dates(cleaned, as_of, pages)
    recent_signals = drop_viewing_dates(recent_signals, as_of, pages)
    cleaned = drop_viewing_months(cleaned, as_of, pages)
    recent_signals = drop_empty_findings(drop_viewing_months(recent_signals, as_of, pages))
    cleaned = keep_unconfirmed_notes(cleaned, research_corpus, company_name)
    cleaned = mark_same_named_company(cleaned, lead, pages, cleaned)
    recent_signals = keep_unconfirmed_notes(recent_signals, research_corpus, company_name)
    recent_signals = mark_same_named_company(recent_signals, lead, pages, cleaned, every_line=True)
    # Later stages read the signals as they are, so a doubtful one only stays in the report.
    doubtful = [line for line in recent_signals.splitlines() if UNCONFIRMED_COMPANY in line]
    if lead is not None:
        doubts = [line for line in cleaned.splitlines() if UNCONFIRMED_COMPANY in line] + doubtful
        repeats = leave_out_repeats(cleaned, doubts, lead)
        recent_signals = leave_out_repeats(recent_signals, doubts, lead)
    else:
        repeats = cleaned
    recent_signals = "\n".join(line for line in recent_signals.splitlines() if UNCONFIRMED_COMPANY not in line)
    doubtful = [line for line in cleaned.splitlines() if UNCONFIRMED_COMPANY in line] + doubtful
    cleaned = preserve_leadership_section(repeats, research_corpus, company_name)
    if lead is not None:
        cleaned = add_job_adverts(cleaned, pages, lead)
        recent_signals = add_advert_signals(recent_signals, cleaned, pages, lead, as_of)
        cleaned = add_founding_year(cleaned, pages, lead)
        cleaned = check_fact_sources(cleaned, pages, lead)
    cleaned, recent_signals = use_page_days([cleaned, recent_signals], as_of, pages)
    cleaned, recent_signals = (keep_event_dates(text, as_of, pages) for text in (cleaned, recent_signals))
    cleaned, recent_signals = (settle_job_dates(text, as_of, pages) for text in (cleaned, recent_signals))
    cleaned = mark_same_named_company(cleaned, lead, pages, cleaned)
    recent_signals = mark_same_named_company(recent_signals, lead, pages, cleaned, every_line=True)
    if lead is not None:
        doubts = [line for line in cleaned.splitlines() if UNCONFIRMED_COMPANY in line] + [
            line for line in recent_signals.splitlines() if UNCONFIRMED_COMPANY in line
        ]
        cleaned = leave_out_repeats(cleaned, doubts, lead)
        recent_signals = leave_out_repeats(recent_signals, doubts, lead)
    recent_signals = "\n".join(line for line in recent_signals.splitlines() if UNCONFIRMED_COMPANY not in line)
    doubtful = [line for line in cleaned.splitlines() if UNCONFIRMED_COMPANY in line] + [
        line for line in recent_signals.splitlines() if UNCONFIRMED_COMPANY in line
    ] + doubtful
    cleaned = rewrite_unknown_revenue(cleaned)
    cleaned = rewrite_guessed_conflict_resolutions(cleaned)
    cleaned = strip_false_unverified_labels(cleaned)
    marked, _ = mark_unsourced_claims(cleaned)
    labelled, inferences = label_inferences(marked)
    labelled, identity_rejections = mark_off_company_claims(labelled, lead)
    labelled = strip_false_unverified_labels(labelled)
    labelled = mark_unseen_contact(labelled, lead, pages) if lead is not None else labelled
    labelled = restore_month_heading_dates(labelled, as_of)
    labelled = annotate_service_relevant_signals(labelled, as_of)
    labelled = annotate_dated_event_lines(labelled, as_of)
    labelled = rewrite_sources_section(labelled)
    sources = extract_source_labels(labelled)
    unverified = collect_unverified_claims(labelled)
    _kept_signals, signal_rejections = filter_recent_signals_for_company(
        recent_signals, lead, labelled
    )
    identity_rejections.extend(signal_rejections)
    for item in previous_rejections:
        if item not in identity_rejections:
            identity_rejections.append(item)
    annotated_signals = annotate_recent_signals(
        recent_signals, labelled, as_of, lead, research_corpus
    )
    annotated_signals = restore_month_heading_dates(annotated_signals, as_of)
    labelled = mark_article_dates(labelled, pages, company_name, as_of)
    annotated_signals = mark_article_dates(annotated_signals, pages, company_name, as_of)
    conflicts: list[FactConflict] = []
    if lead is not None:  # The compile step checks its own report first, before there's a lead to compare.
        conflicts = detect_lead_research_conflicts(lead, labelled, annotated_signals)
        conflicts = merge_model_conflicts(conflicts, labelled, lead, pages)
        conflicts = settle_founding_year_conflicts(conflicts, lead, pages, labelled)
        labelled = rewrite_disputed_founding_year_header(labelled, conflicts)
        labelled = inject_conflict_section(labelled, conflicts)
    contradictions = detect_contradictions(labelled, annotated_signals)
    recency_notes = format_recency_notes(
        annotated_signals, as_of, labelled, lead=lead
    )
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
        identity_rejections=identity_rejections,
        recency_notes=recency_notes,
        doubtful=_without_repeats(doubtful),
        today=as_of.isoformat(),
    )
    from leads_analyzer.unreadable import drop_unreadable_claims, mark_blocked_social

    labelled = drop_unreadable_claims(labelled, pages)
    annotated_signals = drop_unreadable_claims(annotated_signals, pages)
    labelled = mark_blocked_social(labelled, pages)
    annotated_signals = mark_blocked_social(annotated_signals, pages)
    result.recent_signals = annotated_signals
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
