import os
import sys

from dotenv import load_dotenv
from pinecone import Pinecone, ServerlessSpec

load_dotenv(verbose=True)

index_name = "3gs-knowledge-base"

pc = Pinecone(api_key=os.getenv("PINE_CONE_API_KEY"))

DIM = 1536

def _create_index():

    global _index
    if not pc.has_index(index_name):
        try:
            _index = pc.create_index(
                index_name,
                vector_type="dense",
                dimension=DIM,
                spec=ServerlessSpec(
                    cloud="aws",
                    region="us-east-1",
                )
            )
            _index = pc.Index(_index.name)
        except Exception as ex:
            print("Failed to create index", {"exception": ex})
            sys.exit(1)
    else:
        print("Index already exists")
        _index = pc.Index(index_name)
        print(_index)
    return _index

def upsert_vectorized_chunks(chunks, index):
    print("Upserting vectorized chunks")
    print(chunks)
    index.upsert(vectors=chunks)
    print("Upserted vectorized chunks")

if __name__ == "__main__":
    _create_index()