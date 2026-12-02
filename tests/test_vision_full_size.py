"""Photo captions come from the photo itself. The 224 px index thumbnail is used only while the
photo's drive sleeps, and what it gives is kept as provisional and made again from the photo once
the drive is awake. Vision never goes to the chat server, and a long scanned PDF goes on where it
stopped when the box gets busy."""

import io
import json
import os
import time

from PIL import Image

from backend.services import rag_engine
from backend.services import vision_queue as vq
from backend.services.rag_engine import RagSearchEngine
from tests.test_d3_scanned_pdf import _scanned_pdf

THUMB_REPLY = {"message": {"content": json.dumps({"caption": "A blurry red square", "text": ""})}}
FULL_REPLY = {
    "message": {"content": json.dumps({"caption": "A receipt from the hardware store", "text": "TOTAL 12.99"})}
}


def _add_file(engine, path, ext, modality, sha):
    conn = engine._get_conn()
    try:
        cur = conn.execute(
            """INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes,
                   mtime_ns, sha256_hash, indexed_at, last_verified_at) VALUES (?, ?, ?, ?, ?, 1, 1, ?, 0, 0)""",
            (path, os.path.dirname(path), os.path.basename(path), ext, modality, sha),
        )
        fid = cur.lastrowid
        if modality == "photo":
            conn.execute(
                "INSERT INTO photo_assets (file_id, file_name, caption_text, ocr_text, thumb_webp, vision_embedding_f32)"
                " VALUES (?, ?, '', '', ?, ?)",
                (fid, os.path.basename(path), _webp(), b"\0" * 16),
            )
        conn.commit()
        return fid
    finally:
        conn.close()


def _engine(tmp_path, monkeypatch):
    # Rows are written directly: the test is about the queue, not about indexing.
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    cfg = dict(engine.get_config())
    cfg.update({"respect_standby": False, "vision_captions": "auto"})
    monkeypatch.setattr(engine, "get_config", lambda: cfg)
    monkeypatch.setattr(engine, "is_within_learning_schedule", lambda: (True, ""))
    img = tmp_path / "IMG_0002.jpg"
    Image.new("RGB", (1200, 900), (200, 30, 30)).save(img)
    _add_file(engine, str(img), ".jpg", "photo", "a" * 64)
    return engine, cfg


def _webp():
    buf = io.BytesIO()
    Image.new("RGB", (224, 168), (200, 30, 30)).save(buf, format="WEBP")
    return buf.getvalue()


def _queue(engine, monkeypatch, asleep):
    seen = {"thumb": 0, "full": 0}

    def thumb(raw, model, host, post=None):
        seen["thumb"] += 1
        return vq.parse_reply(THUMB_REPLY["message"]["content"])

    def full_post(endpoint, body, timeout=0):
        seen["full"] += 1
        return FULL_REPLY

    monkeypatch.setattr(vq, "describe_image_bytes", thumb)
    monkeypatch.setattr(vq.describe_image, "__defaults__", (full_post,))
    monkeypatch.setattr(vq, "_asleep", lambda path: asleep["now"])
    monkeypatch.setattr(vq.gpu_queue, "wait_turn", lambda *a, **k: None)
    q = vq.VisionQueue(
        engine, idle=lambda: True, host=lambda: "http://ollama", model_picker=lambda cfg, host: "gemma3:4b"
    )
    q._turn_counter = 1  # photos first in these tests
    return q, seen


def _row(engine):
    conn = engine._get_conn()
    try:
        pa = conn.execute("SELECT caption_text, ocr_text FROM photo_assets").fetchone()
        v = conn.execute("SELECT status, caption FROM photo_vision").fetchone()
        return dict(pa), (dict(v) if v else None)
    finally:
        conn.close()


def _turn(q):
    q._turn_counter = 0  # an odd turn: photos, not the scanned-PDF slot
    return q.process_one()


def test_an_awake_drive_is_captioned_from_the_photo_not_the_thumbnail(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    q, seen = _queue(engine, monkeypatch, {"now": False})
    assert _turn(q) == "done"
    assert seen == {"thumb": 0, "full": 1}
    pa, v = _row(engine)
    assert v["status"] == "done" and "hardware store" in pa["caption_text"]


def test_a_sleeping_drive_gets_a_provisional_caption_made_again_when_it_wakes(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    asleep = {"now": True}
    q, seen = _queue(engine, monkeypatch, asleep)
    assert _turn(q) == "provisional"
    pa, v = _row(engine)
    assert v["status"] == "provisional" and pa["caption_text"].startswith("A blurry red square")
    assert q.status()["captioned"] == 1
    # still asleep: no second thumbnail caption, nothing woken
    assert _turn(q) in ("standby", "empty") and seen == {"thumb": 1, "full": 0}
    asleep["now"] = False
    assert _turn(q) == "done" and seen == {"thumb": 1, "full": 1}
    pa, v = _row(engine)
    assert v["status"] == "done"
    assert pa["caption_text"].startswith("A receipt from the hardware store")
    assert "blurry" not in pa["caption_text"]
    assert _turn(q) == "empty"


def test_captions_from_the_thumbnail_era_are_made_again_once(tmp_path, monkeypatch):
    engine, _ = _engine(tmp_path, monkeypatch)
    q, _ = _queue(engine, monkeypatch, {"now": False})
    conn = q._conn()
    rows = [
        ("old", "done", 0, vq.THUMB_ERA_START - 10),
        ("thumb", "done", 1, vq.THUMB_ERA_START + 10),
        ("failed", "error", 3, vq.WRONG_HOST_ERA_START + 10),
        ("failed-before", "error", 3, vq.WRONG_HOST_ERA_START - 10),
    ]
    for key, status, attempts, at in rows:
        conn.execute(
            "INSERT INTO photo_vision (content_key, status, attempts, updated_at) VALUES (?, ?, ?, ?)",
            (key, status, attempts, at),
        )
    assert q._redo_marks(conn) == 2
    got = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT content_key, status, attempts FROM photo_vision")}
    assert got["old"] == ("done", 0) and got["thumb"] == ("provisional", 1)
    assert got["failed"] == ("error", 0) and got["failed-before"] == ("error", 3)
    conn.execute("UPDATE photo_vision SET status = 'done', updated_at = ?", (time.time(),))
    assert q._redo_marks(conn) == 0  # once per index: later captions are never touched
    conn.close()


def test_vision_never_goes_to_the_chat_server(tmp_path, monkeypatch):
    engine, cfg = _engine(tmp_path, monkeypatch)
    monkeypatch.setattr(rag_engine, "_resolve_ollama_host", lambda: "http://kiboto-ollama:11434")
    q = vq.VisionQueue(engine)
    cfg["llm_endpoint"] = "http://kiboto-ovms:8000/v3"
    assert q._host() == "http://kiboto-ollama:11434"
    cfg["vision_endpoint"] = "http://vision:8000/v1/"
    assert q._host() == "http://vision:8000/v1"


def test_a_thumbnail_is_sent_as_webp_to_an_openai_server(monkeypatch):
    bodies = []
    monkeypatch.setattr(vq.gpu_queue, "wait_turn", lambda *a, **k: None)
    vq.describe_image_bytes(_webp(), "m", "http://ovms:8000/v3", post=lambda e, b, timeout=0: bodies.append(b) or {})
    url = bodies[0]["messages"][0]["content"][1]["image_url"]["url"]
    assert url.startswith("data:image/webp;base64,")
    assert vq._image_mime(b"\xff\xd8\xff\xe0rest") == "image/jpeg"


def test_a_long_scan_goes_on_where_it_stopped(tmp_path, monkeypatch):
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    cfg = dict(engine.get_config())
    monkeypatch.setattr(engine, "get_config", lambda: cfg)
    pdf = tmp_path / "scan.pdf"
    _scanned_pdf(pdf)
    _add_file(engine, str(pdf), ".pdf", "document", "b" * 64)
    monkeypatch.setattr(vq, "pdf_page_images", lambda path: [b"p1", b"p2", b"p3"])
    monkeypatch.setattr(vq, "_asleep", lambda path: False)
    indexed = []
    monkeypatch.setattr(engine, "_index_single_file", lambda *a, **k: indexed.append(a[0]))
    idle = iter([True, False, True, True, True])
    q = vq.VisionQueue(
        engine, idle=lambda: next(idle), host=lambda: "http://ollama", model_picker=lambda c, h: "gemma3:4b"
    )
    read = []
    q.ocr = lambda data, model, host: read.append(data) or f"PAGE {data.decode()}"
    assert q._process_scanned_pdf(cfg) == "busy"
    assert read == [b"p1"]
    assert q._process_scanned_pdf(cfg) == "done"
    assert read == [b"p1", b"p2", b"p3"]  # page 1 was not read again
    assert not q._pdf_progress and indexed == [str(pdf)]
    conn = engine._get_conn()
    try:
        text = conn.execute("SELECT text FROM pdf_ocr").fetchone()[0]
    finally:
        conn.close()
    assert text == "PAGE p1\n\nPAGE p2\n\nPAGE p3"
