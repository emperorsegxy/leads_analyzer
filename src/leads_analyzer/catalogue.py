"""3GS service catalogue loading, Pinecone hit cleanup, and prompt formatting."""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from leads_analyzer.paths import CATALOGUE_PATH

# Fields that help matching. Internal index fields stay out of prompts.
PROMPT_METADATA_FIELDS = (
    "product_name",
    "business_line",
    "target_buyer",
    "core_value",
    "trigger",
    "deliverables",
    "process",
    "billing_type",
)

SCORE_FLOOR = 0.30


def load_catalogue(path=CATALOGUE_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def product_display_name(metadata: Mapping[str, Any] | None) -> str:
    if not metadata:
        return ""
    return str(
        metadata.get("product_name")
        or metadata.get("product")
        or metadata.get("name")
        or ""
    ).strip()


def _stringify_value(value: Any) -> str:
    if isinstance(value, list):
        return "; ".join(str(item) for item in value if item not in (None, ""))
    return str(value)


def stringify_service_metadata(metadata: Mapping[str, Any] | None) -> str:
    """Format one catalogue hit for a prompt, omitting index bookkeeping fields."""
    if not metadata:
        return ""
    lines: list[str] = []
    name = product_display_name(metadata)
    if name:
        lines.append(f"product_name: {name}")
    for field in PROMPT_METADATA_FIELDS:
        if field == "product_name":
            continue
        value = metadata.get(field)
        if value in (None, "", [], {}):
            continue
        lines.append(f"{field}: {_stringify_value(value)}")
    return "\n".join(lines)


def dedupe_service_metadata(items: Iterable[Mapping[str, Any] | None]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        if not item:
            continue
        key = product_display_name(item).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(dict(item))
    return unique


def format_catalogue_for_prompt(catalogue: Mapping[str, Any] | None = None) -> str:
    data = catalogue if catalogue is not None else load_catalogue()
    blocks: list[str] = []
    issuer = data.get("issuer", "3GS Network")
    source = data.get("source", "")
    header = f"Catalogue: {issuer}"
    if source:
        header += f" — {source}"
    blocks.append(header)
    for product in data.get("products", []):
        metadata = {
            "product_name": product.get("product"),
            "business_line": product.get("business_line"),
            "target_buyer": product.get("target_buyer"),
            "core_value": product.get("core_value"),
            "trigger": product.get("trigger"),
            "deliverables": product.get("deliverables"),
            "process": product.get("process"),
            "billing_type": product.get("billing"),
        }
        block = stringify_service_metadata(metadata)
        if block:
            blocks.append(block)
    return "\n\n".join(blocks)


def format_matches_for_prompt(matches: Iterable[Mapping[str, Any]]) -> str:
    blocks = [stringify_service_metadata(item) for item in matches]
    return "\n\n".join(block for block in blocks if block)


def collect_pain_descriptions(
    operational: Iterable[Any] | None,
    strategic: Iterable[Any] | None,
) -> list[str]:
    """Pull pain descriptions from structured pain objects or dicts. Skip blanks."""
    descriptions: list[str] = []
    seen: set[str] = set()
    for group in (operational or [], strategic or []):
        for pain in group:
            if pain is None:
                continue
            if isinstance(pain, str):
                text = pain.strip()
            elif isinstance(pain, Mapping):
                text = str(pain.get("description") or "").strip()
            else:
                text = str(getattr(pain, "description", "") or "").strip()
            if not text:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            descriptions.append(text)
    return descriptions


def hits_above_floor(matches: Iterable[Any], score_floor: float = SCORE_FLOOR) -> list[Any]:
    kept = []
    for match in matches or []:
        score = getattr(match, "score", None)
        if score is None and isinstance(match, Mapping):
            score = match.get("score")
        if score is None:
            continue
        if float(score) >= score_floor:
            kept.append(match)
    return kept


def metadata_from_match(match: Any) -> dict[str, Any]:
    metadata = getattr(match, "metadata", None)
    if metadata is None and isinstance(match, Mapping):
        metadata = match.get("metadata")
    return dict(metadata or {})


def lookup_matching_services(
    pain_descriptions: Iterable[str],
    *,
    embed_fn,
    index,
    score_floor: float = SCORE_FLOOR,
    top_k: int = 5,
) -> tuple[list[dict[str, Any]], str]:
    """
    Search the catalogue index for each pain description.

    Returns (matches, source) where source is "pinecone" or "local_fallback".
    """
    collected: list[dict[str, Any]] = []
    for description in pain_descriptions:
        text = (description or "").strip()
        if not text:
            continue
        vector = embed_fn([text])
        query_response = index.query(vector=vector, top_k=top_k, include_metadata=True)
        matches = getattr(query_response, "matches", None)
        if matches is None and isinstance(query_response, Mapping):
            matches = query_response.get("matches")
        for hit in hits_above_floor(matches or [], score_floor=score_floor):
            collected.append(metadata_from_match(hit))
    unique = dedupe_service_metadata(collected)
    if unique:
        return unique, "pinecone"
    return [], "local_fallback"
