"""Pure pipeline helpers that can be tested without API keys or crew runs."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping, Sequence

# Draft/validate attempts per lead. The validator crew's YAML prompts state this number too.
MAX_EMAIL_ITERATIONS = 10

# gpt-6.2-sol list prices (USD per 1M tokens), Dec 2026.
GPT62_SOL_INPUT_PER_M = 2.000
GPT62_SOL_OUTPUT_PER_M = 10.000

# gpt-4o-mini list prices (USD per 1M tokens), Dec 2026.
GPT4O_MINI_INPUT_PER_M = 0.150
GPT4O_MINI_OUTPUT_PER_M = 0.600

# DeepSeek Flash list prices (USD per 1M tokens), cache-miss input, Dec 2026.
# Peak hours: 01:00–04:00 and 06:00–10:00 UTC, Monday–Friday.
DEEPSEEK_FLASH_OFFPEAK_INPUT_PER_M = 0.150
DEEPSEEK_FLASH_OFFPEAK_OUTPUT_PER_M = 0.600
DEEPSEEK_FLASH_PEAK_INPUT_PER_M = 0.300
DEEPSEEK_FLASH_PEAK_OUTPUT_PER_M = 1.200

# Agents in this pipeline: most use DeepSeek Flash, some gpt-4o-mini, and the email writer gpt-6.2-sol.
# Counted from the crew YAML llm fields (research lead_researcher runs two tasks).
DEEPSEEK_AGENT_WEIGHT = 13
GPT62_SOL_AGENT_WEIGHT = 1
GPT4O_MINI_AGENT_WEIGHT = 8

BLOCKING_EMAIL_CRITERIA = (
    "grounded",
    "brief",
    "on_business",
    "specific",
    "urgent",
    "style",
)
SOFT_EMAIL_CRITERIA = (
    "warm",
    "genuinely_human",
    "kind",
)
ALL_EMAIL_CRITERIA = BLOCKING_EMAIL_CRITERIA + SOFT_EMAIL_CRITERIA


# What the timing check says when there was nothing to find. It isn't a pass, but it
# isn't the writer's fault either, so it doesn't use up a rewrite.
NO_REASON = "none"
NO_DATED_REASON = "No dated reason found."
TIMING_RULES = {
    True: (
        "Research found dated, sourced news. A reason to write now must come from a line with a "
        "recent date and a link. A guess about what may happen next is not a reason, however it is "
        "worded: \"if the blog carries on into January\" or \"their apparent activity\" fails."
    ),
    False: (
        "NO DATED REASON. Research found no recent, dated news about this company. The email must "
        "not say or hint at why now is a good time, and must not guess at what may happen next. "
        "It makes its case on the problem alone. This comes before any other instruction about "
        "urgency or timing. Asking for a call in a named month is fine. For the URGENT check: pass "
        "an email that gives no reason for writing now, and fail one that invents or guesses one."
    ),
}


def settle_timing(validation: Any, dated_reason: bool) -> Any:
    """
    With no dated news there is no honest way to pass the timing check. An email that leaves
    timing out is marked as having no reason, for a person to see. An invented one still fails.
    """
    check = validation.urgent
    verdict = criterion_verdict(check)
    if dated_reason:
        # Only this function decides there was no reason, not the model.
        fixed = {"verdict": "fail"} if verdict not in {"pass", "fail"} else {}
    else:
        fixed = {} if verdict == "fail" else {"verdict": NO_REASON, "score": 0, "evidence": NO_DATED_REASON, "feedback": ""}
    return validation.model_copy(update={"urgent": check.model_copy(update=fixed)}) if fixed else validation


LABEL_RE = re.compile(
    r"\s*(?:[—–:|-]+\s*[\[(*]*|[\[(*]+)(?i:recommended|preferred|top pick)[\])*]*\s*$|\s+(?:RECOMMENDED|PREFERRED)\s*$"
)
OPTION_RE = re.compile(r"^\W*(?:(?:option\s+)?[A-C1-3][.):]\s+|subject(?: line)?\s*:\s*|[\[(](?:recommended|preferred)[\])]\s*)", re.IGNORECASE)
BODY_LABEL_RE = re.compile(
    r"^\W*(?:email body|subject line options?|word count(?:\s*:.*)?|verdict\s*:.*|recommended(?: hook)?|final email|subject\s*:.*)\W*$",
    re.IGNORECASE,
)


def clean_subject(subject: str) -> str:
    """The title alone, without labels such as "— RECOMMENDED" that the agents add for each other."""
    text = subject.strip()
    while (bare := LABEL_RE.sub("", OPTION_RE.sub("", text)).strip().strip("*").strip()) and bare != text:
        text = bare
    if len(text) > 2 and text[0] + text[-1] in {'""', "“”", "''"}:
        text = text[1:-1].strip()
    return text


def clean_body(body: str) -> str:
    """The email without headings the agents write around it, such as "EMAIL BODY" or a word count."""
    return "\n".join(line for line in body.splitlines() if not BODY_LABEL_RE.match(line)).strip()


def _sender_only_line(line: str, sender_name: str, sender_company: str, sender_title: str) -> bool:
    """Whether this line is only the sender's name, title or company, not a sentence."""
    text = line.strip()
    if not text or not sender_name or text.endswith((".", "?", "!")):
        return False
    leftover = text
    for part in (sender_name, sender_title, sender_company):
        if part:
            leftover = re.sub(re.escape(part), " ", leftover, flags=re.IGNORECASE)
    leftover = re.sub(r"[\s,|/\-–—]+", "", leftover)
    return leftover == ""


def _signature_apart(body: str, sender_name: str) -> str:
    """Puts a blank line before a signature that sits right under the last sentence, so it isn't read as one."""
    lines = body.rstrip().splitlines()
    for at in range(max(1, len(lines) - 4), len(lines)):
        line = lines[at].strip()
        starts = CLOSER_RE.match(line) or line.casefold().startswith(sender_name.casefold())
        if starts and not any(rest.strip().endswith((".", "?", "!")) for rest in lines[at:]):
            return "\n".join([*lines[:at], "", *lines[at:]]) if lines[at - 1].strip() else body
    return body


def strip_inline_signature(
    body: str, sender_name: str = "", sender_company: str = "", sender_title: str = ""
) -> str:
    """
    Drop a sender name and company stuck on the line after the last sentence, when the
    real signature block still follows. The body then ends with the message, not a
    second copy of the signature.
    """
    if not body or not sender_name:
        return body
    body = _signature_apart(body, sender_name)
    lines = body.splitlines()
    closer = next((i for i, line in enumerate(lines) if CLOSER_RE.match(line.strip())), None)
    if closer is None:
        return body
    end = closer
    while end and not lines[end - 1].strip():
        end -= 1
    start = end
    while start and _sender_only_line(lines[start - 1], sender_name, sender_company, sender_title):
        start -= 1
    block = lines[start:end]
    if start == end or not any(sender_name.casefold() in line.casefold() for line in block):
        return body
    kept = lines[:start]
    while kept and not kept[-1].strip():
        kept.pop()
    return "\n".join([*kept, "", *lines[closer:]]).strip()


GREETING_RE = re.compile(
    r"^(?:hi|hello|hey|dear|good (?:morning|afternoon|evening))\b.{0,40}[,!:]?$",
    re.IGNORECASE,
)
CLOSER_RE = re.compile(
    r"^(?:best|thanks|thank you|regards|kind regards|best regards|warm regards|"
    r"cheers|sincerely)\b.{0,20}$",
    re.IGNORECASE,
)


def email_body_word_count(body: str, sign_off: Iterable[str] = ()) -> int:
    """Words in the email body, excluding the greeting and the sign-off block."""
    lines = [line.strip() for line in (body or "").strip().splitlines() if line.strip()]
    if lines and GREETING_RE.match(lines[0]):
        lines = lines[1:]
    parts = [part.strip().lower() for part in sign_off if part and part.strip()]
    while lines:
        last = lines[-1]
        leftover = last.lower()
        for part in parts:
            leftover = leftover.replace(part, " ")
        if CLOSER_RE.match(last) or not re.search(r"\w", leftover):
            lines.pop()
            continue
        break
    return sum(1 for token in " ".join(lines).split() if re.search(r"\w", token))


def criterion_score(criterion: Any) -> int:
    if criterion is None:
        return 0
    if isinstance(criterion, Mapping):
        return int(criterion.get("score") or 0)
    return int(getattr(criterion, "score", 0) or 0)


DISPUTED_CONTACT_LIMIT = 10


def limit_disputed_contact(score: Any, title_check: str) -> Any:
    """
    The model gives a CEO full marks even when research names someone else as CEO.
    Until a person settles it, the contact can't count as the decision maker.
    """
    access = score.decision_maker_access
    if "disagrees with the lead input" not in title_check or access.score <= DISPUTED_CONTACT_LIMIT:
        return score
    limited = access.model_copy(
        update={
            "score": DISPUTED_CONTACT_LIMIT,
            "rationale": f"{access.rationale} Held at {DISPUTED_CONTACT_LIMIT} because research disagrees about who holds this role.",
        }
    )
    return score.model_copy(update={"decision_maker_access": limited})


def qualification_total(score: Any) -> int:
    """Sum the five 0–20 criteria. Ignores the model's total_score field."""
    fields = (
        "icp_fit",
        "budget_signal",
        "timing_signal",
        "decision_maker_access",
        "growth_indicators",
    )
    total = 0
    for field in fields:
        value = score.get(field) if isinstance(score, Mapping) else getattr(score, field, None)
        total += criterion_score(value)
    return total


def is_qualified(score: Any, threshold: int) -> bool:
    """A lead qualifies only when the recomputed total meets the threshold."""
    return qualification_total(score) >= int(threshold)


def extract_research_report(crew_result: Any) -> str:
    """Return the research report from crew task outputs, not a shared file."""
    tasks = getattr(crew_result, "tasks_output", None) or []
    for task in tasks:
        name = (getattr(task, "name", None) or "").strip()
        if name == "research_report_task":
            raw = getattr(task, "raw", None) or ""
            if str(raw).strip():
                return str(raw)
    # Fallback: the compiled report is the long markdown task, not recent_signals JSON.
    for task in tasks:
        raw = str(getattr(task, "raw", "") or "")
        if (
            "Company Overview" in raw
            or "Research Gaps" in raw
            or "Research Quality Checks" in raw
        ):
            return raw
    raw = str(getattr(crew_result, "raw", "") or "")
    return raw


def task_text(crew_result: Any, name: str) -> str:
    """What one task of a crew wrote."""
    for task in getattr(crew_result, "tasks_output", None) or []:
        if getattr(task, "name", None) == name:
            return str(getattr(task, "raw", "") or "")
    return ""


def extract_research_corpus(crew_result: Any) -> str:
    """All research task texts, so compile cannot drop earlier scraped facts."""
    parts: list[str] = []
    for task in getattr(crew_result, "tasks_output", None) or []:
        raw = str(getattr(task, "raw", "") or "").strip()
        if raw:
            parts.append(raw)
    if not parts:
        raw = str(getattr(crew_result, "raw", "") or "").strip()
        if raw:
            parts.append(raw)
    return "\n\n".join(parts)


def criterion_verdict(criterion: Any) -> str:
    if criterion is None:
        return "fail"
    if isinstance(criterion, Mapping):
        return str(criterion.get("verdict") or "fail").strip().lower()
    return str(getattr(criterion, "verdict", "fail") or "fail").strip().lower()


# "**ON BUSINESS** Verdict: **pass** Score: 8/10", with or without line breaks and bold.
CHECK_RE = re.compile(
    r"^[\W\d]*(grounded|warm|genuinely[ _]human|kind|brief|on[ _]business|specific|urgent|style)"
    r"\b[\W_]*(?:verdict\W*)?(pass|fail)(?:ed)?\b(?:\W*(?:score\W*)?(\d{1,2})\s*/\s*10)?",
    re.IGNORECASE | re.MULTILINE,
)


def checkers_verdicts(text: str) -> dict[str, tuple[str, int | None]]:
    """What the criteria checker decided for each check: pass or fail, and the score."""
    found: dict[str, tuple[str, int | None]] = {}
    for name, verdict, score in CHECK_RE.findall(text or ""):
        found.setdefault(
            re.sub(r"[ _]+", "_", name.lower()), (verdict.lower(), int(score) if score else None)
        )
    return found


def use_checkers_verdicts(validation: Any, text: str) -> Any:
    """
    The checker reads the email against each rule. The judge only writes the result up,
    but it sometimes turns a pass into a fail, or the other way round, while copying the
    same score and evidence. The checker's decision counts.
    """
    changes: dict[str, Any] = {}
    for name, (verdict, score) in checkers_verdicts(text).items():
        check = getattr(validation, name)
        if criterion_verdict(check) == verdict:
            continue
        same = {"verdict": verdict, "score": score or check.score}
        changes[name] = check.model_copy(update={**same, **({"feedback": ""} if verdict == "pass" else {})})
    if not changes:
        return validation
    fixed = validation.model_copy(update=changes)
    if email_passes(fixed):
        fixed = fixed.model_copy(
            update={
                "verdict": "passed", "blocking_issues": [], "rewrite_direction": "", "residual_issues": [],
            }
        )
    return fixed


def checks_as_judged(validation: Any) -> dict[str, dict[str, Any]]:
    """
    Every check as the checker left it. The code changes some of them afterwards, and
    without this nobody could tell the checker's mistakes from the code's.
    """
    return {name: _criterion(validation, name).model_dump() for name in ALL_EMAIL_CRITERIA}


def fail_grounded(validation: Any, issues: list[str]) -> Any:
    """Fails the Grounded check, whatever score the model gave, for claims the code found to be wrong."""
    if not issues:
        return validation
    check = validation.grounded
    why = " ".join(issues)
    failed = check.model_copy(update={"verdict": "fail", "score": min(check.score or 3, 3), "evidence": why, "feedback": why})
    direction = "\n".join(part for part in (validation.rewrite_direction, why) if part)
    return validation.model_copy(
        update={
            "grounded": failed,
            "verdict": "failed",
            "blocking_issues": [*(validation.blocking_issues or []), *issues],
            "rewrite_direction": direction,
        }
    )


def settle_verdict(validation: Any, passed: bool) -> Any:
    """The verdict as the rules decided it, because the model's own can say something else."""
    if passed == (validation.verdict == "passed"):
        return validation
    return validation.model_copy(update={"verdict": "passed" if passed else "failed"})


def email_passes(validation: Any) -> bool:
    """
    Pass when every blocking criterion passes and at least two of the three
    softer tone criteria pass. Subjective tone alone should not burn the loop, and
    neither should timing when research found nothing to base it on.
    """
    blocking_ok = all(
        (verdict := criterion_verdict(_criterion(validation, name))) == "pass"
        or (name == "urgent" and verdict == NO_REASON)
        for name in BLOCKING_EMAIL_CRITERIA
    )
    soft_passes = sum(
        1
        for name in SOFT_EMAIL_CRITERIA
        if criterion_verdict(_criterion(validation, name)) == "pass"
    )
    return blocking_ok and soft_passes >= 2


def email_quality_key(validation: Any, passed: bool | None = None) -> tuple[int, int, int]:
    """Higher is better: passed flag, blocking passes, then total criterion score."""
    if passed is None:
        passed = email_passes(validation)
    blocking_passes = sum(
        1
        for name in BLOCKING_EMAIL_CRITERIA
        if criterion_verdict(_criterion(validation, name)) == "pass"
    )
    total_score = sum(criterion_score(_criterion(validation, name)) for name in ALL_EMAIL_CRITERIA)
    return (1 if passed else 0, blocking_passes, total_score)


def _criterion(validation: Any, name: str) -> Any:
    if isinstance(validation, Mapping):
        return validation.get(name)
    return getattr(validation, name, None)


def is_deepseek_peak(now: datetime | None = None) -> bool:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    utc = current.astimezone(timezone.utc)
    if utc.weekday() >= 5:
        return False
    hour = utc.hour
    return (1 <= hour < 4) or (6 <= hour < 10)


def blended_token_prices(now: datetime | None = None) -> tuple[float, float]:
    deepseek_in = (
        DEEPSEEK_FLASH_PEAK_INPUT_PER_M if is_deepseek_peak(now) else DEEPSEEK_FLASH_OFFPEAK_INPUT_PER_M
    )
    deepseek_out = (
        DEEPSEEK_FLASH_PEAK_OUTPUT_PER_M if is_deepseek_peak(now) else DEEPSEEK_FLASH_OFFPEAK_OUTPUT_PER_M
    )
    total_weight = DEEPSEEK_AGENT_WEIGHT + GPT4O_MINI_AGENT_WEIGHT + GPT62_SOL_AGENT_WEIGHT
    input_price = (
        (DEEPSEEK_AGENT_WEIGHT * deepseek_in) + (GPT4O_MINI_AGENT_WEIGHT * GPT4O_MINI_INPUT_PER_M)
        + (GPT62_SOL_AGENT_WEIGHT * GPT62_SOL_INPUT_PER_M)
    ) / total_weight
    output_price = (
        (DEEPSEEK_AGENT_WEIGHT * deepseek_out) + (GPT4O_MINI_AGENT_WEIGHT * GPT4O_MINI_OUTPUT_PER_M)
        + (GPT62_SOL_AGENT_WEIGHT * GPT62_SOL_OUTPUT_PER_M)
    ) / total_weight
    return input_price, output_price


def format_cost_summary(
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    requests: int,
    now: datetime | None = None,
) -> str:
    input_price, output_price = blended_token_prices(now)
    input_cost = (prompt_tokens / 1_000_000) * input_price
    output_cost = (completion_tokens / 1_000_000) * output_price
    total_cost = input_cost + output_cost
    peak_note = "DeepSeek peak rates" if is_deepseek_peak(now) else "DeepSeek off-peak rates"
    return (
        f"\n  FLOW COST SUMMARY (estimate)\n"
        f"  Requests      : {requests}\n"
        f"  Prompt tokens : {prompt_tokens:,}\n"
        f"  Output tokens : {completion_tokens:,}\n"
        f"  Total tokens  : {total_tokens:,}\n"
        f"  Pricing       : blended gpt-4o-mini + gpt-6.2-sol + DeepSeek Flash ({peak_note})\n"
        f"  Cost          : ${total_cost:.4f}  "
        f"(input ${input_cost:.4f} + output ${output_cost:.4f})\n"
        f"  Note          : CrewAI reports combined tokens, so this is a weighted estimate."
    )


def format_pain_lines(pains: Iterable[Any], extra_field: str) -> str:
    """One line per pain. The evidence tag drives how the email drafter words each claim."""

    def value(pain: Any, name: str) -> str:
        found = pain.get(name) if isinstance(pain, Mapping) else getattr(pain, name, None)
        return str(found or "").strip()

    lines: list[str] = []
    for pain in pains or []:
        ident = value(pain, "id")
        line = f"- {value(pain, 'description')} [urgency: {value(pain, 'urgency')}]"
        if ident:
            line = f"- {value(pain, 'description')} [id: {ident}] [urgency: {value(pain, 'urgency')}]"
        evidence = " — ".join(
            part for part in (value(pain, "evidence_type"), value(pain, "source_signal")) if part
        )
        if evidence:
            line += f" [evidence: {evidence}]"
        relevance = value(pain, "catalogue_relevance")
        if relevance:
            line += f" [catalogue: {relevance}]"
        lines.append(f"{line} — {extra_field}: {value(pain, extra_field)}")
    return "\n".join(lines)


def research_inputs(state: Any) -> dict[str, Any]:
    """Common lead context passed into crews after research."""
    return {
        "company_name": state.company_name,
        "company_website": state.company_website,
        "contact_name": state.contact_name,
        "contact_title": state.contact_title,
        "industry": state.industry,
        "website": state.company_website,
        "employee_count": state.employee_count,
        "annual_revenue": state.annual_revenue,
        "location": state.location,
        "funding_stage": state.funding_stage,
        "recent_signals": state.recent_signals,
        "research_report": state.research_report,
        "citation_notes": getattr(state, "citation_notes", "") or "",
        "fact_conflicts": getattr(state, "fact_conflicts", "") or "",
        "contact_title_check": getattr(state, "contact_title_check", "") or "",
        "today": getattr(state, "today", "") or "",
        "recency_notes": getattr(state, "recency_notes", "") or "",
        "notes": state.notes,
        "threshold": state.threshold,
        "service_catalogue": state.service_catalogue,
        # What the last run decided, when only some of it has to be worked out again.
        "earlier_result": "None. Judge this lead from scratch.",
    }
