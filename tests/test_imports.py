import importlib
import os


def test_support_modules_import_without_api_keys(monkeypatch):
    for key in (
        "OPENAI_API_KEY",
        "OPENAI_ADMIN_KEY",
        "DEEPSEEK_API_KEY",
        "SERPER_API_KEY",
        "PINECONE_API_KEY",
        "PINE_CONE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    embedding = importlib.import_module("embedding")
    pinecone_setup = importlib.import_module("pinecone_setup")
    flow = importlib.import_module("leads_analyzer.flows.leads_flow")
    main = importlib.import_module("leads_analyzer.main")

    assert hasattr(embedding, "embed")
    assert hasattr(pinecone_setup, "_create_index")
    assert hasattr(flow, "LeadsAnalyzerFlow")
    assert "Google My Name" in main.DEFAULT_SERVICE_CATALOGUE
    assert os.getenv("OPENAI_API_KEY") is None


def test_chunk_overlap_is_an_integer():
    from chunking import chunk_docs

    chunks = chunk_docs("word " * 400)
    assert isinstance(chunks, list)
    assert chunks
