import json
from pathlib import Path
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
    # catalogue = json.load(open(os.path.basename(__file__)))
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

    print(vectors)

    return vectors

def save_catalogue():
    vectors = vectorize_catalogue()
    _index = _create_index()
    upsert_vectorized_chunks(chunks=vectors, index=_index)
    return

if __name__ == "__main__":
    # save_catalogue()
    index = _create_index()
    res = index.query(vector=embed(["growth increment"]), top_k=5, include_metadata=True)
    print(res)