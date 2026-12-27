import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


@pytest.fixture(autouse=True)
def no_real_searches(monkeypatch):
    """The engine reads adverts and websites by itself in a run. Tests never do that for real."""
    monkeypatch.setattr("leads_analyzer.flows.leads_flow.read_by_code", lambda lead, seen: [])
