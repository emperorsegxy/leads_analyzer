"""Deterministic evidence checks shared by research and later stages.

These helpers do not call APIs. They keep later stages from treating
excluded, unsourced, or inferred claims as observed company facts.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from leads_analyzer.company_identity import NOT_THIS_COMPANY_TAG, line_is_not_this_company
from leads_analyzer.research_quality import (
    QUALITY_HEADING,
    UNCONFIRMED_COMPANY,
    SOURCE_TAG_RE,
    URL_RE,
    extract_urls,
    line_has_source,
    line_is_inference,
    line_is_unverified,
)

NOT_THIS_COMPANY_SECTION = "### Not This Company"
EXCLUDED_NOTE = (
    "Claims tagged [not this company] were excluded by identity checks. "
    "Do not use those claims as evidence about this company."
)


def _claim_body(line: str) -> str:
    text = re.sub(r"^[-*]\s+", "", (line or "").strip())
    text = re.sub(r"^\d+\.\s+", "", text)
    text = SOURCE_TAG_RE.sub(" ", text)
    text = URL_RE.sub(" ", text)
    text = re.sub(r"\[[^\]]*\]", " ", text)
    return re.sub(r"\s+", " ", text).strip(" .;:-")


def excluded_claim_lines(report: str) -> list[str]:
    lines: list[str] = []
    in_quality = False
    in_rejected = False
    for line in (report or "").splitlines():
        stripped = line.strip()
        if stripped == QUALITY_HEADING:
            in_quality = True
        if stripped == NOT_THIS_COMPANY_SECTION:
            in_rejected = True
            continue
        if in_rejected and stripped.startswith("### "):
            in_rejected = False
        if line_is_not_this_company(line) or (
            in_rejected and stripped.startswith("- ") and stripped != "- none"
        ):
            body = _claim_body(stripped[2:] if stripped.startswith("- ") else stripped)
            if body and body.lower() != "none":
                lines.append(body)
    return lines


def strip_excluded_claims(text: str) -> str:
    """
    Drop claims about another company, and ones that may be, so later stages cannot
    build on them. They stay in the report for a person to read.
    """
    out: list[str] = []
    skipping_rejected_section = False
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped == NOT_THIS_COMPANY_SECTION:
            skipping_rejected_section = True
            out.append(line)
            out.append("- none used as evidence; excluded claims were removed")
            continue
        if skipping_rejected_section:
            if stripped.startswith("### "):
                skipping_rejected_section = False
            else:
                continue
        if line_is_not_this_company(line) or UNCONFIRMED_COMPANY in line:
            continue
        out.append(line)
    cleaned = "\n".join(out).rstrip()
    if text and EXCLUDED_NOTE not in cleaned:
        cleaned = f"{cleaned}\n\n{EXCLUDED_NOTE}\n"
    return cleaned + ("\n" if text else "")


def report_for_downstream(report: str) -> str:
    """Research text later stages may treat as evidence."""
    return strip_excluded_claims(report)


def _normalize(value: str) -> str:
    text = (value or "").lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _distinctive_tokens(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "from", "that", "this", "company",
        "africa", "limited", "source", "http", "https", "www",
    }
    return {tok for tok in _normalize(text).split() if len(tok) > 3 and tok not in stop}


def text_reuses_excluded_claim(text: str, report: str) -> bool:
    haystack = _normalize(text)
    if not haystack:
        return False
    if NOT_THIS_COMPANY_TAG.lower() in (text or "").lower():
        return True
    for claim in excluded_claim_lines(report):
        tokens = _distinctive_tokens(claim)
        if len(tokens) < 2:
            continue
        hits = sum(1 for tok in tokens if tok in haystack)
        if hits >= min(3, len(tokens)):
            return True
        claim_norm = _normalize(claim)
        if len(claim_norm) > 24 and claim_norm[:48] in haystack:
            return True
    return False


def strip_excluded_from_text(text: str, report: str) -> str:
    if not text_reuses_excluded_claim(text, report):
        return text
    kept: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
        if text_reuses_excluded_claim(sentence, report):
            continue
        kept.append(sentence)
    return " ".join(kept).strip()


def sourced_report_lines(report: str, recent_signals: str = "") -> list[str]:
    lines: list[str] = []
    for line in f"{report or ''}\n{recent_signals or ''}".splitlines():
        if not line.strip() or line_is_not_this_company(line):
            continue
        if line_is_unverified(line) or line_is_inference(line):
            continue
        if line_has_source(line) or extract_urls(line):
            lines.append(line.strip())
    return lines


def source_has_verifiable_url(source_signal: str, report: str = "", recent_signals: str = "") -> bool:
    urls = extract_urls(source_signal or "")
    if urls:
        haystack = f"{report or ''}\n{recent_signals or ''}\n{source_signal or ''}"
        report_urls = set(extract_urls(haystack))
        return any(url in report_urls or url in (source_signal or "") for url in urls)
    return False


ABSENCE_CLAIM_RE = re.compile(
    r"\b(?:no (?:public )?evidence|no standardi[sz]ed|no single|"
    r"lacks?(?:\s+a|\s+an|\s+the)?|lack of|without (?:a |any )?"
    r"(?:standard(?:ised|ized)?|named|public)|does not have|do not have|"
    r"has no |have no )\b",
    re.IGNORECASE,
)
UNGROUNDED_OPERATIONAL_RE = re.compile(
    r"\b(?:board-facing|this quarter|kpis?|underwriting(?:\s+workflow)?|"
    r"eligibility criteria|employer intake|standardi[sz]ed|"
    r"named corporate employer|intake workflow)\b",
    re.IGNORECASE,
)


def _cited_research_text(
    source_signal: str,
    report: str,
    recent_signals: str = "",
) -> str:
    urls = set(extract_urls(source_signal or ""))
    cited: list[str] = []
    for line in sourced_report_lines(report, recent_signals):
        if urls and set(extract_urls(line)) & urls:
            cited.append(line)
    return "\n".join(cited)


def pain_claim_is_grounded_in_cited_line(description: str, cited_text: str) -> bool:
    """Observed pains cannot add absence claims or operational specifics."""
    claim = description or ""
    cited = cited_text or ""
    if ABSENCE_CLAIM_RE.search(claim) and not ABSENCE_CLAIM_RE.search(cited):
        return False
    for match in UNGROUNDED_OPERATIONAL_RE.finditer(claim):
        phrase = match.group(0)
        if phrase.lower() not in cited.lower():
            return False
    return True


def observed_pain_is_supported(
    description: str,
    source_signal: str,
    report: str,
    recent_signals: str = "",
) -> bool:
    """An observed pain needs a URL that appears with a sourced research line."""
    if text_reuses_excluded_claim(f"{description} {source_signal}", report):
        return False
    source_urls = extract_urls(source_signal or "")
    if not source_urls:
        return False
    supported_lines = sourced_report_lines(report, recent_signals)
    supported_urls = set()
    for line in supported_lines:
        supported_urls.update(extract_urls(line))
    if not any(url in supported_urls for url in source_urls):
        # A URL on the pain itself still counts when the same URL is in research.
        research_urls = set(extract_urls(f"{report or ''}\n{recent_signals or ''}"))
        if not any(url in research_urls for url in source_urls):
            return False
    cited = _cited_research_text(source_signal, report, recent_signals)
    if not pain_claim_is_grounded_in_cited_line(description, cited or source_signal):
        return False
    claim_tokens = _distinctive_tokens(f"{description} {source_signal}")
    if not claim_tokens:
        return True
    for line in supported_lines:
        line_tokens = _distinctive_tokens(line)
        if claim_tokens & line_tokens:
            return True
    # URL is present in research even if wording differs.
    return True


def _pain_value(pain: Any, name: str) -> str:
    if isinstance(pain, Mapping):
        return str(pain.get(name) or "").strip()
    return str(getattr(pain, name, "") or "").strip()


def _set_pain_value(pain: Any, name: str, value: str) -> None:
    if isinstance(pain, Mapping):
        pain[name] = value  # type: ignore[index]
        return
    setattr(pain, name, value)


def relabel_pain_evidence(
    pain: Any,
    report: str,
    recent_signals: str = "",
) -> Any:
    """Never leave an unsupported or inferred pain labelled observed."""
    evidence = _pain_value(pain, "evidence_type").lower()
    description = _pain_value(pain, "description")
    source = _pain_value(pain, "source_signal")
    reused = text_reuses_excluded_claim(f"{description} {source}", report)
    supported = observed_pain_is_supported(description, source, report, recent_signals)
    speculative = bool(
        re.search(
            r"\b(?:likely|probably|typically|suggests?|inferred|unworked|"
            r"no single accountable|already offering)\b",
            f"{description} {source}",
            re.IGNORECASE,
        )
    )
    if reused or evidence == "observed" and (not supported or speculative):
        _set_pain_value(pain, "evidence_type", "inferred")
        if not source.lower().startswith("inferred"):
            reason = source or "checked research report"
            _set_pain_value(pain, "source_signal", f"inferred from {reason}")
    elif evidence not in {"observed", "inferred"}:
        _set_pain_value(pain, "evidence_type", "inferred")
        if source and not source.lower().startswith("inferred"):
            _set_pain_value(pain, "source_signal", f"inferred from {source}")
    if reused:
        cleaned = strip_excluded_from_text(description, report)
        if cleaned:
            _set_pain_value(pain, "description", cleaned)
    return pain


def avoid_disputed_contact_title(
    text: str,
    contact_name: str = "",
    contact_title: str = "",
    title_disputed: bool = False,
) -> str:
    """Do not assert a disputed lead title in buyer context."""
    if not text or not title_disputed or not contact_title:
        return text
    cleaned = text
    title = re.escape(contact_title.strip())
    name = re.escape(contact_name.strip()) if contact_name else ""
    if name:
        cleaned = re.sub(
            rf"\b{name}\s*,\s*{title}\b",
            contact_name.strip(),
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(
            rf"\b{name}\s+as\s+(?:the\s+)?{title}\b",
            contact_name.strip(),
            cleaned,
            flags=re.IGNORECASE,
        )
    cleaned = re.sub(
        rf"\b(?:the\s+)?{title}\b",
        "the buyer",
        cleaned,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def sanitize_pain_profile(
    profile: Any,
    report: str,
    recent_signals: str = "",
    lead: Any = None,
    title_check: str = "",
) -> Any:
    operational = getattr(profile, "operational_pain_points", None) or []
    strategic = getattr(profile, "strategic_pain_points", None) or []
    for pain in list(operational) + list(strategic):
        relabel_pain_evidence(pain, report, recent_signals)
    trigger = str(getattr(profile, "primary_trigger", "") or "")
    if text_reuses_excluded_claim(trigger, report):
        profile.primary_trigger = strip_excluded_from_text(trigger, report) or (
            "Primary trigger withheld because it reused a claim excluded as not this company."
        )
    context = str(getattr(profile, "buyer_context", "") or "")
    if text_reuses_excluded_claim(context, report):
        profile.buyer_context = strip_excluded_from_text(context, report)
        context = profile.buyer_context
    contact_name = ""
    contact_title = ""
    if isinstance(lead, Mapping):
        contact_name = str(lead.get("contact_name") or "")
        contact_title = str(lead.get("contact_title") or "")
    elif lead is not None:
        contact_name = str(getattr(lead, "contact_name", "") or "")
        contact_title = str(getattr(lead, "contact_title", "") or "")
    disputed = "disagrees with the lead input" in (title_check or "") or (
        "Contact title" in (report or "") and "disputed" in (report or "").lower()
    )
    profile.buyer_context = avoid_disputed_contact_title(
        context,
        contact_name,
        contact_title,
        disputed,
    )
    angle = str(getattr(profile, "messaging_angle", "") or "")
    if text_reuses_excluded_claim(angle, report):
        profile.messaging_angle = strip_excluded_from_text(angle, report)
    return profile


def sanitize_recommendation_text(text: str, report: str) -> str:
    return strip_excluded_from_text(text, report)


def sender_matches_company_person(
    sender_name: str,
    report: str,
    company_people: Iterable[str] | None = None,
) -> str:
    """Return the matching company person when the sender name overlaps."""
    sender = _normalize(sender_name)
    if not sender or len(sender.split()) < 2:
        return ""
    people = list(company_people or [])
    if not people:
        from leads_analyzer.research_quality import extract_person_title_pairs

        people = [person for person, _title, _line in extract_person_title_pairs(report)]
        # Also catch a bare name on a leadership line.
        for match in re.finditer(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b", report or ""):
            people.append(match.group(1))
    seen: set[str] = set()
    for person in people:
        key = _normalize(person)
        if not key or key in seen:
            continue
        seen.add(key)
        if key == sender or sender in key or key in sender:
            return person
    return ""
