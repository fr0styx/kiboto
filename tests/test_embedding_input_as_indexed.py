"""What goes to the embedding model stays the form every index was built in. Query/document
prefixes for nomic or Qwen3 on one side only, with no re-embed and no new calibration, left
stored vectors and new queries mismatched; EmbeddingGemma (the NAS's own embedder) is unchanged."""

from backend.services import rag_calibration, rag_embeddings

CJK = "税务" * 2000  # 4,000 CJK characters


def _capture(monkeypatch):
    seen: list[list[str]] = []
    monkeypatch.setattr(rag_embeddings, "_resolve_ollama_host", lambda h=None: "http://127.0.0.1:11434")
    monkeypatch.setattr(
        rag_embeddings,
        "_embed_one_batch",
        lambda host, model, batch, timeout=None: seen.append(list(batch)) or [[1.0, 0.0] for _ in batch],
    )
    monkeypatch.setattr(rag_embeddings.gpu_queue, "wait_turn", lambda _p: None)
    rag_embeddings._EMBED_BREAKER["until"] = 0.0
    return seen


def test_embeddinggemma_documents_and_questions_are_as_before(monkeypatch):
    seen = _capture(monkeypatch)
    chunk = rag_embeddings.chunk_embedding_text("Lease", "lease.pdf", {"chunk_text": "No pets."}, ".pdf")
    assert chunk == "title: Lease | text: No pets."
    rag_embeddings.compute_neural_embeddings_batch([chunk, CJK], model="embeddinggemma-2-ov")
    assert seen[0][0] == chunk and len(seen[0][1]) == 4000  # a batch cuts at 6,000, CJK too
    rag_embeddings.embed_for_question(["what does my lease say"], model="embeddinggemma-2-ov")
    assert seen[1] == ["what does my lease say"]
    q = rag_embeddings.format_model_embedding_input("pets", model="embeddinggemma-2-ov", is_query=True)
    assert q == "task: search result | query: pets"
    assert len(rag_embeddings.format_model_embedding_input(CJK, model="embeddinggemma")) == 2500


def test_other_models_get_no_prefix_on_either_side(monkeypatch):
    seen = _capture(monkeypatch)
    for model in ("nomic-embed-text", "qwen3-embedding:0.6b", "kiboto-embed"):
        seen.clear()
        rag_embeddings.compute_neural_embeddings_batch(["title: none | text: a passage"], model=model)
        rag_embeddings.embed_for_question(["a question"], model=model)
        assert seen == [["title: none | text: a passage"], ["a question"]]
        assert rag_embeddings.format_model_embedding_input("a question", model=model, is_query=True) == "a question"


def test_calibration_measures_the_form_that_was_indexed(monkeypatch):
    sent: list[list[str]] = []
    monkeypatch.setattr(
        rag_embeddings, "compute_neural_embeddings_batch", lambda texts, model, **k: sent.append(texts) or None
    )
    rag_calibration.measure("qwen3-embedding:0.6b", None, None)
    assert sent and all(t.startswith("title: none | text: ") for t in sent[0])
