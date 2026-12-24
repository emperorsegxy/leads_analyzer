"""OpenAI embeddings. The client is created on first use so imports do not need a key."""

from __future__ import annotations

from openai import OpenAI

_client: OpenAI | None = None


def _openai_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI()
    return _client


def embed(docs: list[str]) -> list[float]:
    cleaned = [doc for doc in docs if isinstance(doc, str) and doc.strip()]
    if not cleaned:
        raise ValueError("Cannot embed an empty document list.")
    res = _openai_client().embeddings.create(model="text-embedding-3-small", input=cleaned)
    return res.data[0].embedding


if __name__ == "__main__":
    text = ["let her run", "from all the worries"]
    embedded_chunks = embed(text)
    print(len(embedded_chunks))
