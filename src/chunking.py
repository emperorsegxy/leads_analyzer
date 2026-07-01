from crewai_tools.rag.chunkers.base_chunker import RecursiveCharacterTextSplitter

from pinecone_setup import _create_index, upsert_vectorized_chunks


def chunk_docs(docs):
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=True,
    )
    return splitter.split_text(docs)

if __name__ == "__main__":
    text = "life is beautiful, but fret not"

    from embedding import embed
    from utils.chunker import chunks_list
    print(chunk_docs(text))

    chunks = chunk_docs(text)
    print(chunks)

    print(chunks_list("3gs", chunks))
    chunks = chunks_list("3gs", chunks)
    print(chunks)

    # embeddings = embed([c["text"] for c in chunks])
    embeddings = [embed([c["text"]]) for c in chunks]
    print(embeddings)
    assert len(embeddings) == len(chunks)
    print(len(embeddings) == len(chunks))

    vectors = [
        {
            "id": c["id"],
            "values": emb,
            "metadata": {
                "text": c["text"],
                "content_hash": c["hash"],
            }
        }
        for c, emb in zip(chunks, embeddings)
    ]

    print(vectors)

    index = _create_index()

    upsert_vectorized_chunks(chunks=vectors, index=index)

    # embedded_chunks = embedding.embed(chunks)

    # print(embedded_chunks, "embedded chunks")