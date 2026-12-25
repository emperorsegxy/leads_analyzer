"""Splitting an email into lines, and matching them to the research."""

import pytest

from leads_analyzer.crews.email_tracer_crew.email_tracer_crew import EmailTrace
from leads_analyzer.email_lines import plain, split_email
from leads_analyzer.email_trace import collect_evidence, resolve

LINK = "[The Daily’s report](https://daily.example/a_(b)?q=1.2)"
EMAILS = {
    "usual": ("Hi Priya,\n\nOne here. Two there?\n\nThree.\n\nBest,\nTobi Ade\n3GS", 3, "Best,\nTobi Ade\n3GS"),
    "name only": ("Hi Kola,\n\nOne.\n\nTobi Ade  \n3GS Network", 1, "Tobi Ade  \n3GS Network"),
    "no greeting": ("One. Two.\n\nThanks,\nTobi Ade", 2, "Thanks,\nTobi Ade"),
    "no sign-off": ("Hi Priya,\n\nOne.", 1, ""),
    "quotes": ("Hi P,\n\nIt said “structured pathways.” I looked.\n\nBest,\nT", 2, "Best,\nT"),
    "titles": ("Hi Dr. Shah,\n\nDr. Obi spoke. Mr. Ade replied.\n\nBest,\nT", 2, "Best,\nT"),
    "link first": ("Hi P,\n\nOne. [Two](https://a.example/x) is linked.\n\nBest,\nT", 2, "Best,\nT"),
    "thanks, unfinished": ("Hi P,\n\nOne.\n\nThanks so much for your time\n\nBest, T", 2, "Best, T"),
    "thanks as a line": ("Hi P,\n\nOne.\n\nThanks for reading this far.\n\nThanks,\nT", 2, "Thanks,\nT"),
    "thanks inside": ("Hi P,\n\nBest practice says this. More.\n\nBest,\nT", 2, "Best,\nT"),
}


@pytest.mark.parametrize("name", EMAILS)
def test_an_email_comes_apart_and_goes_back_together(name):
    body, lines, sign_off = EMAILS[name]
    email = split_email(body, "Tobi Ade")
    assert (len(email.lines), email.sign_off) == (lines, sign_off)
    assert email.body() == body


def test_links_are_hidden_from_the_reader_but_kept_in_the_line():
    [line] = split_email("[BusinessDay](https://b.example/x) , covered it.").lines
    assert line.text == "[BusinessDay](https://b.example/x) , covered it."
    assert plain(line.text) == "BusinessDay, covered it."


SIGNALS = """\
- Relaunched its plan [date: 2026-09-01] [source: https://a.example/x].
- Heard a rumour [unverified] [source: https://a.example/y].
"""
REPORT = """\
- **Headquarters:** Nairobi [source: https://a.example/about]
- Relaunched its plan [source: https://a.example/x] [recent: dated 2026-09-01]
- Growth stage: Scale-up [inference: many projects]
- Employees: 40
1. **Opened in Kigali** [source: https://a.example/k]
 [source: https://a.example/alone]
## Lead vs Research Conflicts
- Founded in 2019 [source: https://a.example/z]
"""


def test_only_sourced_claims_count_as_evidence_and_each_counts_once():
    evidence = collect_evidence(SIGNALS, REPORT)
    assert [(e.kind, e.text) for e in evidence] == [
        ("signal", "Relaunched its plan"),
        ("fact", "Headquarters: Nairobi"),
        ("fact", "Opened in Kigali"),
    ]


def test_numbers_become_findings_and_wrong_numbers_are_dropped():
    evidence = collect_evidence(SIGNALS, REPORT)
    trace = EmailTrace(
        lines=[
            {"line": 2, "evidence": 0, "pain": 1},
            {"line": 1, "evidence": 2, "pain": 0},
            {"line": 3, "evidence": 7, "pain": -1},
            {"line": 9, "evidence": 1, "pain": 1},
        ]
    )
    found = resolve(trace, ["a", "b", "c", "d"], ["Slow replies"], evidence)
    assert [(f["text"], f["pain"], (f["evidence"] or {}).get("text")) for f in found] == [
        ("a", None, "Headquarters: Nairobi"),
        ("b", "Slow replies", None),
        ("c", None, None),
        ("d", None, None),
    ]
