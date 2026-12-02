"""Tests for Batch 4 (r604): Multi-Vendor AI Pack, VisionQueue, Model-Aware Embeddings, RAG Scale, AI Apps, MCP & Benchmark."""

import base64
import struct
import threading

import pytest

from backend.services import ai_apps, ai_pack, media_engine, model_benchmark, rag_embeddings, vision_queue


def test_ai_pack_create_body_wires_vendor_runtime_spec(tmp_path):
    # NVIDIA: uses DeviceRequests and no /dev/dri
    body_nv = ai_pack.create_body("standard", "/data/models", "kb_net", "img:1", dev=str(tmp_path), vendor="nvidia")
    assert "DeviceRequests" in body_nv["HostConfig"]
    assert "GPU_VENDOR=nvidia" in body_nv["Env"]
    assert "DEVICE=GPU" in body_nv["Env"]

    # AMD: no hardcoded HSA_OVERRIDE_GFX_VERSION=10.3.0
    (tmp_path / "kfd").write_text("")
    (tmp_path / "dri").mkdir()
    body_amd = ai_pack.create_body("standard", "/data/models", "kb_net", "img:1", dev=str(tmp_path), vendor="amd")
    assert not any("HSA_OVERRIDE_GFX_VERSION" in e for e in body_amd["Env"])
    assert "GPU_VENDOR=amd" in body_amd["Env"]
    devs = [d["PathOnHost"] for d in body_amd["HostConfig"]["Devices"]]
    assert "/dev/kfd" in devs and "/dev/dri" in devs


def test_media_engine_prefers_rocm_over_generic_igpu(monkeypatch):
    monkeypatch.setattr(media_engine.glob, "glob", lambda pat: ["/dev/dri/renderD128"] if "renderD" in pat else [])
    monkeypatch.setattr(
        media_engine.os.path,
        "exists",
        lambda p: p in ("/dev/kfd", "/dev/dri/renderD128"),
    )
    info = media_engine.detect_hardware_accelerator()
    assert info["acceleration_backend"] == "amd_rocm"
    assert info["execution_provider"] == "ROCMExecutionProvider"


def test_model_aware_embedding_input_formatting():
    eg_q = rag_embeddings.format_model_embedding_input("tax receipt", model="embeddinggemma", is_query=True)
    assert eg_q.startswith("task: search result | query: ")

    nomic_q = rag_embeddings.format_model_embedding_input("tax receipt", model="nomic-embed-text", is_query=True)
    assert nomic_q == "search_query: tax receipt"
    nomic_d = rag_embeddings.format_model_embedding_input("my receipt", model="nomic-embed-text", is_query=False)
    assert nomic_d == "search_document: my receipt"

    qwen_q = rag_embeddings.format_model_embedding_input("tax receipt", model="qwen3-embedding-0.6b", is_query=True)
    assert qwen_q.startswith("Instruct: ") and "Query: tax receipt" in qwen_q
    qwen_d = rag_embeddings.format_model_embedding_input("my receipt", model="kiboto-embed", is_query=False)
    assert qwen_d == "my receipt"

    other = rag_embeddings.format_model_embedding_input("plain text", model="bge-small", is_query=True)
    assert other == "plain text"


def test_ai_apps_batched_embeddings_and_base64_encoding(monkeypatch):
    monkeypatch.setattr(ai_apps, "_config", lambda: {"embedding_model": "embeddinggemma"})
    monkeypatch.setattr(ai_apps, "_gpu_turn", lambda: None)
    monkeypatch.setattr("backend.services.rag_embeddings.embedding_host", lambda _cfg: "http://127.0.0.1:11434")
    monkeypatch.setattr(
        "backend.services.rag_embeddings.embed_for_question",
        lambda texts, model, host=None: [[0.5, -0.5] for _ in texts],
    )

    out = ai_apps.embeddings({"input": ["hello", "world"], "encoding_format": "base64"})
    assert len(out["data"]) == 2
    raw = base64.b64decode(out["data"][0]["embedding"])
    assert struct.unpack("<2f", raw) == pytest.approx((0.5, -0.5))

    with pytest.raises(ValueError, match="encoding_format"):
        ai_apps.embeddings({"input": "hello", "encoding_format": "invalid"})


def test_model_benchmark_ranks_ovms_models_by_param_scale():
    results = [
        {"name": "tiny-0.5b", "size_bytes": 400_000_000, "tokens_per_s": 50.0, "ok": True},
        {"name": "Qwen/Qwen3-4B-int4-ov", "size_bytes": 0, "tokens_per_s": 28.0, "ok": True},
        {"name": "Qwen/Qwen3-8B-int4-ov", "size_bytes": 0, "tokens_per_s": 8.0, "ok": True},
    ]
    rec = model_benchmark.recommend(results)
    assert rec["fast"] == "tiny-0.5b"
    assert rec["balanced"] == "Qwen/Qwen3-4B-int4-ov"
    assert rec["best"] == "Qwen/Qwen3-8B-int4-ov"


def test_mcp_batch_limit_enforced():
    import asyncio
    from unittest.mock import MagicMock

    from backend.api import mcp

    req = MagicMock()
    req.headers = {}
    req.base_url = "http://localhost:8082/"

    async def fake_json():
        return [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(25)]

    req.json = fake_json
    resp = asyncio.run(mcp.mcp_endpoint(req, principal=MagicMock()))
    assert resp.status_code == 400


def test_vision_queue_skips_sleeping_photos_and_uses_configured_endpoint(tmp_path, monkeypatch):
    import sqlite3

    db_path = str(tmp_path / "rag.db")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE indexed_files (
            file_id INTEGER PRIMARY KEY, canonical_path TEXT, sha256_hash TEXT,
            file_ext TEXT, mtime_ns INTEGER, size_bytes INTEGER
        );
        CREATE TABLE photo_assets (
            file_id INTEGER PRIMARY KEY, file_name TEXT, auto_tags_text TEXT, caption_text TEXT,
            ocr_text TEXT, scene_tags_json TEXT, object_colors_json TEXT, frame_colors_json TEXT,
            center_color_hist_f32 BLOB, vision_embedding_f32 BLOB
        );
        CREATE TABLE document_chunks (chunk_id INTEGER PRIMARY KEY, file_id INTEGER, chunk_text TEXT);
        INSERT INTO indexed_files VALUES (1, '/mnt/ssd/awake.jpg', 'h1', '.jpg', 1, 100);
        INSERT INTO indexed_files VALUES (2, '/mnt/hdd/asleep.jpg', 'h2', '.jpg', 1, 100);
        INSERT INTO photo_assets VALUES (1, 'awake.jpg', '', '', '', '[]', '{}', '{}', NULL, NULL);
        INSERT INTO photo_assets VALUES (2, 'asleep.jpg', '', '', '', '[]', '{}', '{}', NULL, NULL);
        """
    )
    conn.commit()
    conn.close()

    class FakeEngine:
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

    described = []
    monkeypatch.setattr(vision_queue, "_asleep", lambda p: "asleep" in p)
    vq = vision_queue.VisionQueue(
        FakeEngine(),
        describe=lambda p, m, h: described.append((p, m, h)) or ("A sunny park", ""),
        idle=lambda: True,
        model_picker=lambda _cfg, _h: "qwen-vl",
    )
    assert vq._host() == "http://ovms:8000/v1"
    status = vq.process_one()
    assert status == "done"
    assert described == [("/mnt/ssd/awake.jpg", "qwen-vl", "http://ovms:8000/v1")]
