"""Tests for Batch 8 (r610): Multi-Vendor Ollama AI Pack, RAG Embedding Parity, Web Privacy Gate & Vision/ReAct/Benchmark/AI-Apps."""

from __future__ import annotations

import io
import json
import sqlite3
import threading
import urllib.error

import pytest

from backend.services import (
    ai_apps,
    ai_chat_agent,
    ai_pack,
    chat_context,
    model_benchmark,
    photo_vectors,
    rag_embeddings,
    rag_engine_search,
    vision_queue,
)


def test_ai_pack_ollama_lifecycle_for_nvidia_and_amd(tmp_path, monkeypatch):
    # NVIDIA & AMD create_body use Ollama entrypoint, /root/.ollama mount, port 11434, and Ollama models
    body_nv = ai_pack.create_body(
        "standard", "/data/models", "kb_net", "ollama/ollama:latest", dev=str(tmp_path), vendor="nvidia"
    )
    assert body_nv["Entrypoint"] == ["/bin/sh"]
    assert "ollama serve" in body_nv["Cmd"][1]
    assert "/data/models:/root/.ollama:rw" in body_nv["HostConfig"]["Binds"]
    assert "CHAT_MODEL=qwen3:4b" in body_nv["Env"]
    assert "EMBED_MODEL=qwen3-embedding:0.6b" in body_nv["Env"]
    assert body_nv["Labels"][ai_pack.STYLE_LABEL] == "ollama"

    # VRAM sizing constrains preset when discrete VRAM is smaller than host RAM
    rec_small_vram = ai_pack.recommend({"ram_gb": 64.0, "vram_gb": 6.0, "gpu": True, "gpu_vendor": "nvidia"})
    assert rec_small_vram["preset"] == "small"
    assert rec_small_vram["chat_model"] == "qwen3:1.7b"
    assert rec_small_vram["api_style"] == "ollama"

    rec_big_vram = ai_pack.recommend({"ram_gb": 64.0, "vram_gb": 24.0, "gpu": True, "gpu_vendor": "amd"})
    assert rec_big_vram["preset"] == "large"
    assert rec_big_vram["chat_model"] == "qwen3:8b"

    # pack_config / reindex_request / models_ready switch to port 11434 and /api/tags for Ollama pack
    monkeypatch.setattr(ai_pack, "pack_name", lambda: "kiboto-ai")
    monkeypatch.setattr(
        ai_pack,
        "_docker",
        lambda m, p, **_kw: (
            200,
            {
                "Config": {
                    "Image": "ollama/ollama:latest",
                    "Labels": {ai_pack.LABEL: "standard", ai_pack.STYLE_LABEL: "ollama"},
                    "Env": ["CHAT_ID=qwen3:4b", "EMBED_ID=qwen3-embedding:0.6b"],
                }
            },
        ),
    )
    assert ai_pack.base_url() == "http://kiboto-ai:11434"
    assert ai_pack.pack_config() == {"llm_endpoint": "http://kiboto-ai:11434/v1", "active_model": "qwen3:4b"}
    assert ai_pack.reindex_request() == {
        "embedding_model": "qwen3-embedding:0.6b",
        "embedding_dim": ai_pack.EMBED_DIM,
        "embedding_host": "http://kiboto-ai:11434",
    }

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"models": [{"name": "qwen3:4b"}, {"name": "qwen3-embedding:0.6b"}]}).encode()

    monkeypatch.setattr(ai_pack.urllib.request, "urlopen", lambda url, timeout=2.0: FakeResp())
    assert ai_pack.models_ready() is True


def test_batch_embedding_parity_and_chunk_model_formatting(monkeypatch):
    seen_batches: list[list[str]] = []
    monkeypatch.setattr(rag_embeddings, "_resolve_ollama_host", lambda h=None: "http://127.0.0.1:11434")
    monkeypatch.setattr(
        rag_embeddings,
        "_embed_one_batch",
        lambda host, model, batch, timeout=None: seen_batches.append(list(batch)) or [[1.0, 0.0] for _ in batch],
    )
    monkeypatch.setattr(rag_embeddings.gpu_queue, "wait_turn", lambda _p: None)

    rag_embeddings._EMBED_BREAKER["until"] = 0.0
    res = rag_embeddings.compute_neural_embeddings_batch(["my tax bill"], model="nomic-embed-text")
    assert res is not None and len(res) == 1
    assert seen_batches[0] == ["search_document: my tax bill"]

    rag_embeddings.embed_for_question(["find tax bill"], model="qwen3-embedding-0.6b", is_query=True)
    assert seen_batches[1][0].startswith("Instruct: ")

    txt_qwen = rag_embeddings.chunk_embedding_text(
        "Taxes", "taxes.pdf", {"chunk_text": "2025 total"}, ".pdf", model="kiboto-embed"
    )
    assert not txt_qwen.startswith("title:")
    assert "Taxes" in txt_qwen and "2025 total" in txt_qwen


def test_explicit_web_privacy_gate_and_react_context_atomicity():
    # Private queries with ambiguous words must NOT trigger web search
    for private_q in (
        "look up my latest tax bill",
        "search for my webcam recording from yesterday",
        "what is the latest version of my resume",
        "openwebui container logs",
    ):
        assert ai_chat_agent._explicitly_asked_for_web(private_q, private_q.lower()) is False
        assert ai_chat_agent.asked_for_web(private_q) is False

    # Explicit web requests across all 5 locales and URLs MUST trigger web search
    for web_q in (
        "search online for Debian 13 release notes",
        "check https://example.com/status",
        "bitte im internet nach Debian 13 suchen",
        "fais une recherche web sur Docker",
        "buscar en la web noticias de Linux",
        "帮我上网查一下今天的汇率",
    ):
        assert ai_chat_agent._explicitly_asked_for_web(web_q, web_q.lower()) is True

    # _fit_to_window preserves active user prompt and never leaves an orphaned role="tool"
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "old question " * 40},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "search", "arguments": {"q": "x" * 200}}}],
        },
        {"role": "tool", "name": "search", "content": "tool data " * 60},
        {"role": "user", "content": "current important question"},
    ]
    fitted = chat_context._fit_to_window(msgs, None, num_ctx=1200)
    assert fitted[0]["role"] == "system"
    assert any(m.get("role") == "user" and "current important question" in m.get("content", "") for m in fitted)
    assert fitted[1].get("role") != "tool"


def test_vision_queue_thumb_captioning_photo_rbac_and_benchmark_and_ai_apps(tmp_path, monkeypatch):
    # 1) VisionQueue initializes _stop and captions from cached thumb_webp without waking sleeping disk
    db_path = str(tmp_path / "rag.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE indexed_files (
            file_id INTEGER PRIMARY KEY, canonical_path TEXT, sha256_hash TEXT,
            file_ext TEXT, mtime_ns INTEGER, size_bytes INTEGER, backing_dev TEXT
        );
        CREATE TABLE photo_assets (
            file_id INTEGER PRIMARY KEY, file_name TEXT, auto_tags_text TEXT, caption_text TEXT,
            ocr_text TEXT, scene_tags_json TEXT, object_colors_json TEXT, frame_colors_json TEXT,
            center_color_hist_f32 BLOB, vision_embedding_f32 BLOB, thumb_webp BLOB
        );
        CREATE TABLE document_chunks (chunk_id INTEGER PRIMARY KEY, file_id INTEGER, chunk_text TEXT);
        INSERT INTO indexed_files VALUES (1, '/mnt/hdd/asleep.jpg', 'h1', '.jpg', 1, 100, 'sda');
        INSERT INTO photo_assets VALUES (1, 'asleep.jpg', '', '', '', '[]', '{}', '{}', NULL, NULL, X'52494646');
        """
    )
    conn.commit()
    conn.close()

    class FakeEng:
        def __init__(self):
            self.db_path = db_path
            self._write_lock = threading.Lock()

        def _get_conn(self):
            c = sqlite3.connect(db_path)
            c.row_factory = sqlite3.Row
            return c

        def get_config(self):
            return {"enabled": True, "vision_captions": "auto", "vision_endpoint": "http://ovms:8000/v1"}

        def is_within_learning_schedule(self):
            return True, "ok"

    called_bytes = []
    monkeypatch.setattr(vision_queue, "_asleep", lambda _p: True)
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda _d: True)
    monkeypatch.setattr(
        vision_queue, "describe_image_bytes", lambda b, m, h: called_bytes.append(b) or ("Beach sunset", "")
    )
    vq = vision_queue.VisionQueue(FakeEng(), idle=lambda: True, model_picker=lambda _c, _h: "qwen-vl")
    assert isinstance(vq._stop, threading.Event)
    assert vq.process_one() == "provisional"  # from the thumbnail: made again once the drive wakes
    assert called_bytes == [b"RIFF"]

    # 2) photo_vectors.matches filters allowed_ids BEFORE TOP_K truncation
    monkeypatch.setattr(photo_vectors, "query_vector", lambda _c, _q: [1.0, 0.0])
    monkeypatch.setattr(photo_vectors, "settings", lambda _c: ("http://h", "siglip"))
    monkeypatch.setattr(
        photo_vectors, "_all_cosines", lambda _conn, _v, _m: [(i, 0.99 - i * 0.001) for i in range(1, 250)]
    )
    out_rbac = photo_vectors.matches(None, {}, "dog", k=5, allowed_ids={220, 221})
    assert set(out_rbac.keys()) == {220, 221}

    # 3) model_benchmark resolves kiboto-chat size & pairs llm_endpoint in follow_choice
    assert model_benchmark._effective_size({"name": "kiboto-chat", "size_bytes": 0}) > 0
    saved_cfg: dict = {}
    model_benchmark.follow_choice(
        lambda u: saved_cfg.update(u),
        {"model_choice": "balanced", "active_model": "old", "llm_endpoint": ""},
        {"balanced": "kiboto-chat"},
        results=[{"name": "kiboto-chat", "endpoint": "http://kiboto-ai:8000/v1", "ok": True}],
    )
    assert saved_cfg == {"active_model": "kiboto-chat", "llm_endpoint": "http://kiboto-ai:8000/v1"}

    # 4) ai_apps suppresses Qwen3 thinking, retries on 400 without chat_template_kwargs, and rewrites SSE model
    body = ai_apps.chat_body({"messages": [{"role": "user", "content": "hi"}]}, "qwen3:4b")
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    rewritten = ai_apps._rewrite_sse_model(b'data: {"id":"1","model":"qwen3:4b","choices":[]}\n')
    assert f'"model": "{ai_apps.CHAT_MODEL}"'.encode() in rewritten

    calls = []

    def fake_open(url, payload, timeout):
        calls.append(dict(payload))
        if "chat_template_kwargs" in payload:
            raise urllib.error.HTTPError(url, 400, "bad req", {}, io.BytesIO(b"unknown field"))
        return io.BytesIO(b'{"choices": []}')

    monkeypatch.setattr(
        ai_apps, "_config", lambda: {"active_model": "qwen3:4b", "llm_endpoint": "http://127.0.0.1:8000/v1"}
    )
    monkeypatch.setattr(ai_apps, "_open", fake_open)
    resp, _m = ai_apps._first_answering({"messages": [{"role": "user", "content": "hi"}]}, 10.0)
    assert resp is not None and len(calls) == 2 and "chat_template_kwargs" not in calls[1]


def test_r610_diffcov_vram_probe_describe_bytes_react_trim_and_sse_stream(tmp_path, monkeypatch):
    # 1) _probe_vram_gb reads sysfs card0/device/mem_info_vram_total
    card = tmp_path / "class" / "drm" / "card0" / "device"
    card.mkdir(parents=True)
    (card / "mem_info_vram_total").write_text(str(12 * 1024**3), encoding="utf-8")
    assert ai_pack._probe_vram_gb(str(tmp_path)) == 12.0
    assert ai_pack._probe_vram_gb(str(tmp_path / "missing")) is None

    # 2) describe_image_bytes supports both OpenAI-compatible and Ollama endpoints and waits for GPU turn
    waits: list[int] = []
    monkeypatch.setattr(vision_queue.gpu_queue, "wait_turn", lambda p: waits.append(p))
    cap, ocr = vision_queue.describe_image_bytes(
        b"img",
        "qwen-vl",
        "http://ovms:8000/v1",
        post=lambda ep, body, timeout=180: {"choices": [{"message": {"content": '{"caption": "A cat", "text": ""}'}}]},
    )
    assert cap == "A cat" and waits == [vision_queue.gpu_queue.VISION]
    cap2, _ = vision_queue.describe_image_bytes(
        b"img",
        "qwen-vl",
        "http://127.0.0.1:11434",
        post=lambda ep, body, timeout=180: {"message": {"content": '{"caption": "A dog", "text": "HI"}'}},
    )
    assert cap2 == "A dog"

    # 3) _fit_to_window trims oldest ReAct assistant+tool group AFTER the active user turn
    react_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "check containers"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"function": {"name": "a", "arguments": {"x": "1" * 300}}}],
        },
        {"role": "tool", "name": "a", "content": "result " * 120},
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "b", "arguments": {}}}]},
        {"role": "tool", "name": "b", "content": "latest result"},
    ]
    trimmed = chat_context._fit_to_window(react_msgs, None, num_ctx=1100)
    assert trimmed[1]["role"] == "user"
    assert not any(m.get("name") == "a" for m in trimmed)
    assert any(m.get("name") == "b" for m in trimmed)

    # 4) ai_apps SSE rewriter edge cases & chat_stream
    assert ai_apps._rewrite_sse_model(b"event: ping\n") == b"event: ping\n"
    assert ai_apps._rewrite_sse_model(b"data: [DONE]\n") == b"data: [DONE]\n"
    assert ai_apps._rewrite_sse_model(b"data: {bad-json\n") == b"data: {bad-json\n"
