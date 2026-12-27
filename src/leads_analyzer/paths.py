"""Project paths that do not depend on the process working directory."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

# src/leads_analyzer/paths.py → repo root
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"

# The catalogue sits beside the package in the repo and inside it once installed.
_REPO_CATALOGUE = SRC_DIR / "assets" / "3gs-catalogue.json"
_INSTALLED_CATALOGUE = Path(__file__).resolve().parent / "assets" / "3gs-catalogue.json"
CATALOGUE_PATH = _REPO_CATALOGUE if _REPO_CATALOGUE.is_file() else _INSTALLED_CATALOGUE

# Where output/ and runs/ live. The repo root unless use_workspace() changes it.
_workspace = PROJECT_ROOT

# Files written by one pipeline run. Cleared at the start of the next run
# so a later qualified lead cannot leave an earlier disqualified.md behind.
RUN_OUTPUT_FILES = (
    "research_report.md",
    "recent_signals.md",
    "own_search.json",
    "recheck_links.json",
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

LEAD_PAYLOAD_FIELDS = (
    "company_name",
    "company_website",
    "contact_name",
    "contact_title",
    "contact_email",
    "industry",
    "employee_count",
    "annual_revenue",
    "location",
    "funding_stage",
    "recent_signals",
    "notes",
    "threshold",
    "recheck_links",
)


@contextmanager
def use_workspace(path: Path | str) -> Iterator[Path]:
    """Keep one run's files in its own folder. Applies to the whole process."""
    global _workspace
    previous, previous_cwd = _workspace, Path.cwd()
    _workspace = Path(path).resolve()
    _workspace.mkdir(parents=True, exist_ok=True)
    try:
        yield _workspace
    finally:
        _workspace = previous
        os.chdir(previous_cwd)


def output_dir() -> Path:
    path = _workspace / "output"
    path.mkdir(parents=True, exist_ok=True)
    return path


def runs_dir(path: Path | str | None = None) -> Path:
    root = Path(path) if path is not None else _workspace / "runs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def crew_output_file(filename: str) -> str:
    """Relative path for CrewAI task output_file.

    CrewAI 1.14 strips a leading slash from absolute paths and then joins
    the remainder to the process working directory, which created nested
    folders such as Users/mac/.../output/. A path relative to the workspace
    stays inside output/.
    """
    output_dir()
    name = Path(filename).name
    return f"output/{name}"


def ensure_project_cwd() -> Path:
    """Run from the workspace so relative crew output paths land in output/."""
    os.chdir(_workspace)
    return _workspace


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
    if _workspace == PROJECT_ROOT and nested_root.is_dir():
        for path in nested_root.rglob("*"):
            if path.is_file() and path.suffix in {".md", ".json", ".txt"}:
                path.unlink()
                removed.append(path)
    return removed


def company_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    return slug or "lead"


def git_commit_sha(cwd: Path | str | None = None) -> str | None:
    """Return HEAD SHA when git is available; otherwise None."""
    # Once installed, git would report whichever repo the environment sits in.
    if cwd is None and not (PROJECT_ROOT / ".git").exists():
        return None
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(cwd or PROJECT_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    sha = (result.stdout or "").strip()
    if result.returncode != 0 or not sha:
        return None
    return sha


def unique_run_archive_dir(
    runs_root: Path,
    stamp: str,
    slug: str,
) -> Path:
    """Pick runs/<stamp>_<slug>/, adding a numeric suffix on collision."""
    candidate = runs_root / f"{stamp}_{slug}"
    if not candidate.exists():
        return candidate
    index = 2
    while True:
        candidate = runs_root / f"{stamp}_{slug}_{index}"
        if not candidate.exists():
            return candidate
        index += 1


def lead_payload_from_mapping(lead: Mapping[str, Any] | None) -> dict[str, Any]:
    data = dict(lead or {})
    payload: dict[str, Any] = {}
    for key in LEAD_PAYLOAD_FIELDS:
        if key in data:
            payload[key] = data[key]
    return payload


def build_run_meta(
    *,
    lead: Mapping[str, Any] | None,
    qualified: bool,
    qualification_score: int,
    qualification_threshold: int,
    recommended_service: str = "",
    email_passed: bool | None = None,
    email_iteration: int | None = None,
    artifacts: list[str] | None = None,
    timestamp: datetime | None = None,
    commit_sha: str | None = None,
) -> dict[str, Any]:
    when = timestamp or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    meta: dict[str, Any] = {
        "timestamp": when.astimezone(timezone.utc).isoformat(),
        "git_commit": commit_sha,
        "lead": lead_payload_from_mapping(lead),
        "qualified": bool(qualified),
        "qualification_score": int(qualification_score),
        "qualification_threshold": int(qualification_threshold),
        "artifacts": list(artifacts or []),
    }
    if qualified and recommended_service:
        meta["recommended_service"] = recommended_service
    if email_iteration:
        meta["email_validation_passed"] = bool(email_passed)
        meta["email_iteration"] = int(email_iteration)
    return meta


def archive_run_outputs(
    *,
    source_dir: Path | str | None = None,
    runs_root: Path | str | None = None,
    company_name: str = "",
    meta: Mapping[str, Any] | None = None,
    now: datetime | None = None,
) -> Path:
    """Copy the current output/ artifacts into a timestamped runs/ folder."""
    source = Path(source_dir) if source_dir is not None else output_dir()
    root = runs_dir(runs_root)
    when = now or datetime.now(timezone.utc)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    stamp = when.astimezone(timezone.utc).strftime("%Y%m%d_%H%M%S")
    archive = unique_run_archive_dir(root, stamp, company_slug(company_name))
    archive.mkdir(parents=True, exist_ok=False)

    artifacts: list[str] = []
    if source.is_dir():
        for path in sorted(source.iterdir()):
            if not path.is_file():
                continue
            shutil.copy2(path, archive / path.name)
            artifacts.append(path.name)

    payload = dict(meta or {})
    payload.setdefault("timestamp", when.astimezone(timezone.utc).isoformat())
    payload.setdefault("git_commit", git_commit_sha())
    payload["artifacts"] = artifacts
    (archive / "run_meta.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return archive
