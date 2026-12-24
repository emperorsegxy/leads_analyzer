"""Project paths that do not depend on the process working directory."""

from __future__ import annotations

import os
from pathlib import Path

# src/leads_analyzer/paths.py → repo root
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
OUTPUT_DIR = PROJECT_ROOT / "output"
CATALOGUE_PATH = SRC_DIR / "assets" / "3gs-catalogue.json"

# Files written by one pipeline run. Cleared at the start of the next run
# so a later qualified lead cannot leave an earlier disqualified.md behind.
RUN_OUTPUT_FILES = (
    "research_report.md",
    "recent_signals.md",
    "qualification_report.md",
    "pain_points_report.md",
    "pain_priority_map.md",
    "service_recommendation.md",
    "email_draft_review.md",
    "email_validation.md",
    "outreach_email.md",
    "lead_summary.md",
    "disqualified.md",
)


def output_dir() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR


def crew_output_file(filename: str) -> str:
    """Relative path for CrewAI task output_file.

    CrewAI 1.14 strips a leading slash from absolute paths and then joins
    the remainder to the process working directory, which created nested
    folders such as Users/mac/.../output/. A path relative to the repo
    root stays inside output/.
    """
    output_dir()
    name = Path(filename).name
    return f"output/{name}"


def ensure_project_cwd() -> Path:
    """Run from the repo root so relative crew output paths land in output/."""
    os.chdir(PROJECT_ROOT)
    return PROJECT_ROOT


def clear_run_outputs() -> list[Path]:
    """Remove artifacts from a previous run, including leftover nested mirrors."""
    removed: list[Path] = []
    out = output_dir()
    for name in RUN_OUTPUT_FILES:
        path = out / name
        if path.is_file():
            path.unlink()
            removed.append(path)
    for path in out.glob("email_validation_iter_*.md"):
        if path.is_file():
            path.unlink()
            removed.append(path)
    nested_root = PROJECT_ROOT / "Users"
    if nested_root.is_dir():
        for path in nested_root.rglob("*"):
            if path.is_file() and path.suffix in {".md", ".json", ".txt"}:
                path.unlink()
                removed.append(path)
    return removed
