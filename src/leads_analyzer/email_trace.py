"""
The evidence an email can rest on, numbered for the tracer.

The tracer only answers with numbers, and those are looked up here. It can pick
the wrong item, but it can't make one up.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from leads_analyzer.email_lines import plain, split_email

TAG = re.compile(r"\s*\[([a-z][a-z ]*)(?::\s*([^\]]*))?\](?!\()", re.IGNORECASE)
# These sections repeat or question earlier lines.
REPORT_END = re.compile(r"^#+\s*(lead vs research conflicts|research quality checks)", re.IGNORECASE | re.MULTILINE)
NOT_EVIDENCE = {"unverified", "inference", "not this company", "may be about another company"}


@dataclass(frozen=True)
class Evidence:
    kind: str  # "signal" for dated news, "fact" for anything else in the report
    text: str
    source: str


def collect_evidence(recent_signals: str, report: str) -> list[Evidence]:
    end = REPORT_END.search(report)
    lines = [("signal", line) for line in recent_signals.splitlines()]
    lines += [("fact", line) for line in report[: end.start() if end else None].splitlines()]
    found: dict[str, Evidence] = {}
    for kind, line in lines:
        tags = {name.lower(): (value or "").strip() for name, value in TAG.findall(line)}
        if not tags.get("source") or NOT_EVIDENCE & set(tags):
            continue
        text = plain(TAG.sub("", line).replace("**", "")).strip(" -.")
        # The report numbers some items, which would clash with the numbers given to the tracer.
        text = re.sub(r"^\d+\.\s+", "", text)
        if not text:
            continue
        # A signal is often in the report too. The first one is kept.
        found.setdefault(re.sub(r"\W+", "", text.lower())[:60], Evidence(kind, text, tags["source"]))
    return list(found.values())


def numbered(items: list[str]) -> str:
    return "\n".join(f"{i}. {item}" for i, item in enumerate(items, 1)) or "None."


def email_line_texts(body: str, sender_name: str) -> list[str]:
    return [plain(line.text) for line in split_email(body, sender_name).lines]


def resolve(trace: Any, lines: list[str], pains: list[str], evidence: list[Evidence]) -> list[dict]:
    """Swaps the tracer's numbers for what they stand for. Numbers that don't exist are dropped."""

    def pick(items: list, number: int) -> Any:
        return items[number - 1] if 1 <= number <= len(items) else None

    answers = {item.line: item for item in trace.lines}
    found = []
    for i, text in enumerate(lines, 1):
        answer = answers.get(i)
        source = pick(evidence, answer.evidence) if answer else None
        found.append(
            {
                "text": text,
                "pain": pick(pains, answer.pain) if answer else None,
                "evidence": asdict(source) if source else None,
            }
        )
    return found
