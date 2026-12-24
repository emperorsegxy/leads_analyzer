"""Project paths that do not depend on the process working directory."""

from pathlib import Path

# src/leads_analyzer/paths.py → repo root
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
OUTPUT_DIR = PROJECT_ROOT / "output"
CATALOGUE_PATH = SRC_DIR / "assets" / "3gs-catalogue.json"


def output_dir() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR
