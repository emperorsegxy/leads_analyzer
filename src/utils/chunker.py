import hashlib
from typing import TypedDict


class HashedChunk(TypedDict):
    id: str
    text: str
    hash: str

def make_chunk_id(source: str, i: int) -> str:
    return f"{source}-chunk-{i}"

def hash_content(content: str) -> str:
    return hashlib.sha256(content.encode('utf-8')).hexdigest()

def chunks_list(source: str, texts: list[str]) -> list[HashedChunk]:
    return ([
        {
            "id": make_chunk_id(source, i),
            "text": text,
            "hash": hash_content(text)
        }
        for i, text in enumerate(texts)
    ])