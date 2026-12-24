"""Populate the Pinecone 3GS catalogue index.

Run from the repo root after setting OPENAI_API_KEY and PINECONE_API_KEY
(or PINE_CONE_API_KEY):

    PYTHONPATH=src uv run python src/utils/save_product_catalogue.py
"""

import json
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from embedding import embed
from pinecone_setup import _create_index, upsert_vectorized_chunks
from utils.chunker import hash_content, make_chunk_id


def build_metadata(product):
    metadata = {
        "content_hash": hash_content(json.dumps(product, sort_keys=True)),
        "product_name": product["product"],
        "product_json": json.dumps(product),
        "target_buyer": product["target_buyer"],
        "deliverables": product["deliverables"],
        "process": product["process"],
        "business_line": product["business_line"],
        "billing_type": product["billing"],
    }

    optional_metadata = {
        "core_value": product.get("core_value"),
        "trigger": product.get("trigger"),
    }

    for key, value in optional_metadata.items():
        if value:
            metadata[key] = value
    return metadata


def vectorize_catalogue():
    src_folder = Path(__file__).parent.parent
    assets_folder = src_folder / "assets"
    catalogue_json = json.load(open(assets_folder / "3gs-catalogue.json"))

    products = catalogue_json["products"]
    chunks = [
        {
            "product": product,
            "content_hash": hash_content(json.dumps(product)),
        } for product in products
    ]

    vectors = [
        {
            "id": make_chunk_id("3gs-catalogue", i),
            "values": embed([json.dumps(chunk["product"])]),
            "metadata": build_metadata(chunk["product"]),
        }
        for i, chunk in enumerate(chunks)
    ]

    return vectors


def save_catalogue():
    vectors = vectorize_catalogue()
    _index = _create_index()
    upsert_vectorized_chunks(chunks=vectors, index=_index)
    return len(vectors)


if __name__ == "__main__":
    count = save_catalogue()
    print(f"Upserted {count} catalogue vectors into 3gs-knowledge-base.")
