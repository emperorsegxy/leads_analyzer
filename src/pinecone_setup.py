"""Pinecone index helpers. The client is created on first use so imports do not need a key."""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from pinecone import Pinecone, ServerlessSpec

load_dotenv(verbose=False)

index_name = "3gs-knowledge-base"
DIM = 1536

_pc: Pinecone | None = None
_index = None


def get_pinecone_api_key() -> str | None:
    return os.getenv("PINECONE_API_KEY") or os.getenv("PINE_CONE_API_KEY") or None


def get_pinecone_client() -> Pinecone:
    global _pc
    if _pc is None:
        api_key = get_pinecone_api_key()
        if not api_key:
            raise RuntimeError(
                "Missing Pinecone API key. Set PINECONE_API_KEY or PINE_CONE_API_KEY."
            )
        _pc = Pinecone(api_key=api_key)
    return _pc


def _create_index():
    global _index
    pc = get_pinecone_client()
    if not pc.has_index(index_name):
        try:
            created = pc.create_index(
                index_name,
                vector_type="dense",
                dimension=DIM,
                spec=ServerlessSpec(
                    cloud="aws",
                    region="us-east-1",
                ),
            )
            _index = pc.Index(created.name)
        except Exception as ex:
            print("Failed to create index", {"exception": ex})
            sys.exit(1)
    else:
        _index = pc.Index(index_name)
    return _index


def index_vector_count(index) -> int | None:
    """Return the index vector count when the API provides it, else None."""
    try:
        stats = index.describe_index_stats()
    except Exception:
        return None
    count = getattr(stats, "total_vector_count", None)
    if count is None and isinstance(stats, dict):
        count = stats.get("total_vector_count")
    return int(count) if count is not None else None


def upsert_vectorized_chunks(chunks, index):
    index.upsert(vectors=chunks)


if __name__ == "__main__":
    _create_index()
