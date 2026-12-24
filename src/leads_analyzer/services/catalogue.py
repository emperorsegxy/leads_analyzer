"""Structured retrieval of the service catalogue.

The catalogue is small and fixed, so agents just get the whole thing as
plain text — no embeddings, no vector search, no similarity threshold to
tune. This is what makes research service-aware from the start: every
crew that needs to know what we sell gets the same catalogue, upfront.
"""

import json
from functools import lru_cache
from pathlib import Path

_CATALOGUE_PATH = Path(__file__).resolve().parents[2] / "assets" / "3gs-catalogue.json"


def _load_products() -> list[dict]:
    data = json.loads(_CATALOGUE_PATH.read_text(encoding="utf-8"))
    return data["products"]


def _format_product(product: dict) -> str:
    lines = [f"  - {product['product']}"]
    lines.append(f"    Target buyer: {product['target_buyer']}")
    trigger = product.get("trigger")
    if trigger:
        lines.append(f"    Trigger: {trigger}")
    core_value = product.get("core_value")
    if core_value:
        lines.append(f"    Core value: {core_value}")
    return "\n".join(lines)


@lru_cache(maxsize=1)
def load_service_catalogue() -> str:
    """Render the catalogue as plain text, grouped by business line."""
    products = _load_products()

    by_line: dict[str, list[dict]] = {}
    for product in products:
        by_line.setdefault(product["business_line"], []).append(product)

    sections = [
        f"{business_line}:\n" + "\n".join(_format_product(p) for p in line_products)
        for business_line, line_products in by_line.items()
    ]
    return "\n\n".join(sections)


@lru_cache(maxsize=1)
def load_service_names() -> tuple[str, ...]:
    """Distinct service names, for callers that need the raw list rather
    than the formatted catalogue text."""
    return tuple(p["product"] for p in _load_products())