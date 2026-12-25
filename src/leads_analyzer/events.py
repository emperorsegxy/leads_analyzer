"""Progress events, so another app can follow a run while it happens."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, get_args

Step = Literal["research", "qualify", "pains", "rank", "match", "write", "check"]
STEPS: tuple[Step, ...] = get_args(Step)


@dataclass(frozen=True)
class StepEvent:
    """
    One moment in a run.

    A step sends `started`, one `agent_done` per finished agent task, then
    `finished` with its results in `data`. Write and check repeat for every
    draft, counted by `attempt`. After the last check, one `traced` event gives the
    research behind each line of the email that was kept.
    """

    step: Step
    state: Literal["started", "agent_done", "finished", "traced"]
    attempt: int | None = None
    data: dict[str, Any] = field(default_factory=dict)
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


EventHandler = Callable[[StepEvent], None]
