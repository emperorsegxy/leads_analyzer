"""Run one lead from another Python program, such as a background worker."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from leads_analyzer.events import EventHandler
from leads_analyzer.flows.leads_flow import LeadsAnalyzerFlow, LeadsFlowState
from leads_analyzer.paths import use_workspace

_running = threading.Lock()


def run_lead(
    lead: Mapping[str, Any],
    *,
    workspace: Path | str,
    on_event: EventHandler | None = None,
) -> LeadsFlowState:
    """
    Run the whole pipeline and return its final state.

    `workspace` is this run's own folder: its files go in `output/` and `runs/`
    inside it. `on_event` is called as each step starts and finishes.

    CrewAI saves files relative to the process's working directory, so one
    process can only run one lead at a time. To run several at once, start a
    process for each. A second call while one is running raises RuntimeError.
    """
    if not _running.acquire(blocking=False):
        raise RuntimeError("This process is already running a lead. Start another process.")
    try:
        with use_workspace(workspace):
            flow = LeadsAnalyzerFlow()
            flow.on_event = on_event
            flow.kickoff(inputs=dict(lead))
            return LeadsFlowState.model_validate(flow.state.model_dump())
    finally:
        _running.release()
