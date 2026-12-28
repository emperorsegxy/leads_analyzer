"""Run one lead from another Python program, such as a background worker."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from leads_analyzer.events import STEPS, EventHandler, Step, StepEvent
from leads_analyzer.flows.leads_flow import (
    DraftLimits,
    LeadsAnalyzerFlow,
    LeadsFlowState,
    Rewrite,
)
from leads_analyzer.lead_pain import choose_service
from leads_analyzer.paths import use_workspace

__all__ = ["Rewrite", "run_lead"]

_running = threading.Lock()

# A person may want a shorter email than the engine writes by itself.
CHECK_ONLY = DraftLimits(min_words=80, drafts=1)
REWRITING = DraftLimits(min_words=80, drafts=3)
ANOTHER_SERVICE = DraftLimits(drafts=3)


def run_lead(
    lead: Mapping[str, Any],
    *,
    workspace: Path | str,
    on_event: EventHandler | None = None,
    earlier: Mapping[Step, Mapping[str, Any]] | None = None,
    check_only: bool = False,
    rewrite: Rewrite | None = None,
    service: str | None = None,
    recheck_links: list | None = None,
    previous: Mapping[Step, Mapping[str, Any]] | None = None,
) -> LeadsFlowState:
    """
    Run the whole pipeline and return its final state.

    `workspace` is this run's own folder: its files go in `output/` and `runs/`
    inside it. `on_event` is called as each step starts and finishes.

    To start part of the way through, pass `earlier`: the `data` of each step's
    `finished` event from a previous run of the same lead, for every step before
    the one to start from. Those steps cost nothing and send no events. The score
    is compared with this run's threshold. To start from check, include the draft.

    When a person has changed the email, pass `check_only=True` with their draft in
    `earlier["write"]`: it is checked once and never reworded. When they asked for
    a change, pass `rewrite` with every step before write: up to three drafts are
    written and checked. Both allow emails from 80 words.

    To lead with another service, pass its name from the shortlist as `service`, with
    every step before write. The new ranking and match are sent as their own `finished`
    events, marked `chosen`, and a new email is written around them in up to three drafts.

    To keep a rerun from Research steady, pass `previous`: the same kind of data as
    `earlier`, from the last run that finished. When research finds nothing that matters
    has changed, that run's score, pains, ranking and offer are used again, and their
    `finished` events are marked `kept`. When something has, only what it touches is
    worked out again. Leave it out to judge the lead from scratch.

    CrewAI saves files relative to the process's working directory, so one
    process can only run one lead at a time. To run several at once, start a
    process for each. A second call while one is running raises RuntimeError.
    """
    earlier = earlier or {}
    if set(earlier) != set(STEPS[: len(earlier)]) or "check" in earlier:
        raise ValueError(f"earlier must hold every step before the one to start from, not {[*earlier]}")
    first = STEPS[len(earlier)]
    if (check_only and first != "check") or ((rewrite or service) and first != "write"):
        raise ValueError("check_only starts from check. rewrite and service start from write.")
    if sum(map(bool, (check_only, rewrite, service))) > 1:
        raise ValueError("Pass only one of check_only, rewrite and service.")
    changed: dict[Step, dict[str, Any]] = {}
    if service:
        changed["rank"], changed["match"] = choose_service(service, earlier["rank"], earlier["match"])
        earlier = {**earlier, **changed}
    if not _running.acquire(blocking=False):
        raise RuntimeError("This process is already running a lead. Start another process.")
    try:
        with use_workspace(workspace):
            flow = LeadsAnalyzerFlow()
            flow.on_event = on_event
            flow.earlier = earlier
            flow.previous = {} if earlier else previous or {}
            flow.rewrite = rewrite
            if check_only:
                flow.limits = CHECK_ONLY
            elif rewrite:
                flow.limits = REWRITING
            elif service:
                flow.limits = ANOTHER_SERVICE
            for step, data in changed.items():
                if on_event:
                    on_event(StepEvent(step, "finished", data=data))
            payload = dict(lead)
            if recheck_links is not None:
                payload["recheck_links"] = recheck_links
            flow.kickoff(inputs=payload)
            return LeadsFlowState.model_validate(flow.state.model_dump())
    finally:
        _running.release()
