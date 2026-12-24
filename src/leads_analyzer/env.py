"""Environment helpers. Clients are created lazily so imports never need API keys."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from leads_analyzer.paths import PROJECT_ROOT

_LOADED = False


def load_env() -> None:
    global _LOADED
    if _LOADED:
        return
    load_dotenv(PROJECT_ROOT / ".env", verbose=False)
    _LOADED = True


def pinecone_api_key() -> str | None:
    """Accept the documented Pinecone name and the project's historical alias."""
    load_env()
    return os.getenv("PINECONE_API_KEY") or os.getenv("PINE_CONE_API_KEY") or None


def missing_runtime_keys(*, require_search: bool = True) -> list[str]:
    """Return required keys that are unset. Pinecone is optional: the local catalogue is the fallback."""
    load_env()
    required = ["OPENAI_API_KEY", "DEEPSEEK_API_KEY"]
    if require_search:
        required.append("SERPER_API_KEY")
    return [name for name in required if not os.getenv(name)]


def sender_identity() -> dict[str, str]:
    load_env()
    return {
        "sender_name": os.getenv("SENDER_NAME", "").strip(),
        "sender_title": os.getenv("SENDER_TITLE", "").strip(),
        "sender_company": os.getenv("SENDER_COMPANY", "").strip() or "3GS Network",
    }


def env_file_hint() -> Path:
    return PROJECT_ROOT / ".env"
