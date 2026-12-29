"""Tests for Papers local Vision OCR and spindown-safe system-disk WebP page previews."""

from __future__ import annotations

import io
import json
import os
import stat
import time
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from fastapi import HTTPException
from PIL import Image
from starlette.requests import Request

from backend import config
from backend.api import papers as api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import papers_processor as proc
from backend.services import papers_store as store
from backend.services import rag_embeddings, rag_engine, standby_paths, vision_queue
from backend.services.calendar_store import Who


def _person(uid: str, *, role: str = "share_user", scopes: list[str] | None = None) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
        }
    )


def _make_pdf_bytes(num_pages: int = 2) -> bytes:
    doc = pdfium.PdfDocument.new()
    try:
        for _ in range(num_pages):
            doc.new_page(240, 320)
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue()
    finally:
        doc.close()


def _make_text_and_blank_pdf_bytes() -> bytes:
    """Builds a minimal 2-page PDF: page 1 has >=25 chars embedded text, page 2 is blank (scanned-like)."""
    # Build a clean valid 2-page PDF with Helvetica text on page 1 and an empty page 2
    stream1 = b"BT /F1 12 Tf 20 260 Td (Harbor Utility Monthly Statement 2026-04-01 Total Due $88.50) Tj ET"
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] "
            b"/Resources << /Font << /F1 6 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream1)} >>\nstream\n".encode() + stream1 + b"\nendstream\nendobj\n",
        b"6 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode())
    out.extend(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode())
    return bytes(out)


def _make_png_bytes(mode: str = "RGBA", size: tuple[int, int] = (900, 1200)) -> bytes:
    buf = io.BytesIO()
    color = (20, 80, 160, 200) if mode == "RGBA" else (20, 80, 160)
    Image.new(mode, size, color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpg_bytes(size: tuple[int, int] = (600, 800)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color=(180, 90, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _raw_upload(data: bytes, content_type: str = "application/octet-stream") -> Request:
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": data, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/papers/upload",
        "headers": [(b"content-type", content_type.encode("latin-1"))],
    }
    return Request(scope, receive)


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    pool_root = tmp_path / "pool"
    share_dir = pool_root / "Documents"
    share_dir.mkdir(parents=True)
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "papers.db"))
    monkeypatch.setattr(store, "INBOX_DIR", str(tmp_path / "papers_inbox"))
    monkeypatch.setattr(store, "FILED_FALLBACK_DIR", str(tmp_path / "papers_filed"))
    monkeypatch.setattr(store, "THUMBS_DIR", str(tmp_path / "papers_thumbs"))
    monkeypatch.setattr(rag_engine, "RAG_CONFIG_PATH", str(tmp_path / "rag_config.json"))
    monkeypatch.setattr(config, "POOL_PATH", str(pool_root))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool_root)])
    monkeypatch.setattr(vision_queue, "_MODEL_CACHE", {})
    return tmp_path


@pytest.mark.asyncio
async def test_ocr_engine_status_zero_network_and_settings_fields(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice")

    # In TESTING=1 with no configured vision_model and empty cache, never calls _http_json
    def _boom(*_a, **_k):
        raise AssertionError("network must not be called in TESTING=1")

    monkeypatch.setattr(vision_queue, "_http_json", _boom)

    st0 = await api.get_papers_settings(principal=alice)
    assert st0["ocr_available"] is False
    assert st0["ocr_engine"] is None
    assert st0["ocr_model"] is None

    # Warm _MODEL_CACHE entry is respected without network in TESTING=1
    _, resolved_host = proc._vision_config_and_host()
    monkeypatch.setattr(vision_queue, "_MODEL_CACHE", {resolved_host: (time.time(), "qwen3-vl:8b")})
    st_cached = proc.ocr_engine_status()
    assert st_cached == {"ocr_available": True, "ocr_engine": "vision", "ocr_model": "qwen3-vl:8b"}
    monkeypatch.setattr(vision_queue, "_MODEL_CACHE", {})

    # Configured vision_model + vision_endpoint in rag_config.json works with zero network
    (isolated / "rag_config.json").write_text(
        json.dumps({"vision_model": "gemma3:12b", "vision_endpoint": "http://192.168.1.50:8000/v3"}),
        encoding="utf-8",
    )
    st1 = await api.get_papers_settings(principal=alice)
    assert st1["ocr_available"] is True
    assert st1["ocr_engine"] == "vision"
    assert st1["ocr_model"] == "gemma3:12b"

    # Non-testing branch uses _resolve_ollama_host and pick_model; exceptions degrade gracefully
    (isolated / "rag_config.json").write_text(json.dumps({}), encoding="utf-8")
    monkeypatch.setenv("TESTING", "0")
    monkeypatch.delenv("KIBOTO_TEST_MODE", raising=False)
    monkeypatch.setattr(rag_embeddings, "_resolve_ollama_host", lambda: "http://127.0.0.1:11434")
    monkeypatch.setattr(vision_queue, "pick_model", lambda _cfg, _host: "llava:7b")
    assert proc.ocr_engine_status() == {"ocr_available": True, "ocr_engine": "vision", "ocr_model": "llava:7b"}

    def _raise_pick(_cfg, _host):
        raise RuntimeError("offline")

    monkeypatch.setattr(vision_queue, "pick_model", _raise_pick)
    assert proc.ocr_engine_status() == {"ocr_available": False, "ocr_engine": None, "ocr_model": None}


@pytest.mark.asyncio
async def test_ocr_endpoint_unavailable_acl_txt_and_no_wake(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice", role="admin", scopes=["*"])
    kid = _person("u-kid", role="kid", scopes=["shares:read", "shares:user_write"])
    guest = _person("u-guest", role="guest", scopes=[])

    # Upload an image paper and a txt paper
    up_img = await api.upload_paper(
        _raw_upload(_make_png_bytes(size=(64, 64)), "image/png"),
        filename="receipt.png",
        scope="household",
        principal=alice,
    )
    img_id = up_img["paper"]["id"]

    up_txt = await api.upload_paper(
        _raw_upload(b"Plain text note about water bill", "text/plain"),
        filename="note.txt",
        scope="personal",
        principal=alice,
    )
    txt_id = up_txt["paper"]["id"]

    # Guest refused (403)
    with pytest.raises(HTTPException) as exc_guest:
        await api.ocr_paper(img_id, principal=guest)
    assert exc_guest.value.status_code == 403

    # Kid cannot OCR household paper (403)
    with pytest.raises(HTTPException) as exc_kid:
        await api.ocr_paper(img_id, principal=kid)
    assert exc_kid.value.status_code == 403

    # Missing paper -> 404
    with pytest.raises(HTTPException) as exc_404:
        await api.ocr_paper("missing-id", principal=alice)
    assert exc_404.value.status_code == 404

    # .txt paper -> 400
    with pytest.raises(HTTPException) as exc_txt:
        await api.ocr_paper(txt_id, principal=alice)
    assert exc_txt.value.status_code == 400

    # No vision model configured -> structured 503 ocr_unavailable
    with pytest.raises(ApiError) as exc_503:
        await api.ocr_paper(img_id, principal=alice)
    assert exc_503.value.status_code == 503
    assert exc_503.value.error == "ocr_unavailable"

    # File the paper onto the pool share and verify no_wake=True returns 409 drive_asleep
    share_root = isolated / "pool" / "Documents"
    await api.put_papers_settings(api.PaperSettingsUpdate(share_root=str(share_root)), principal=alice)
    await api.file_paper(img_id, principal=alice)

    (isolated / "rag_config.json").write_text(json.dumps({"vision_model": "qwen3-vl:8b"}), encoding="utf-8")
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda _p: True)
    with pytest.raises(ApiError) as exc_sleep:
        await api.ocr_paper(img_id, req=api.PaperOcrRequest(no_wake=True), principal=alice)
    assert exc_sleep.value.status_code == 409
    assert exc_sleep.value.error == "drive_asleep"


@pytest.mark.asyncio
async def test_ocr_image_and_pdf_embedded_skip_force_and_meta_preservation(
    isolated: Path, monkeypatch: pytest.MonkeyPatch
):
    alice = _person("u-alice")
    (isolated / "rag_config.json").write_text(json.dumps({"vision_model": "qwen3-vl:8b"}), encoding="utf-8")

    # Add a rule that would set sender/category when matched
    await api.create_paper_rule(
        api.PaperRuleCreate(
            name="Clinic rule",
            match_field="ocr_text",
            match_mode="contains",
            match_text="Northside Clinic",
            set_sender="Rule Clinic Sender",
            set_category="Medical",
            add_tags=["rule-med"],
        ),
        principal=alice,
    )

    # 1. Image OCR: RGBA PNG + metadata extraction + FTS5 + preserving user-edited non-empty fields
    up_img = await api.upload_paper(
        _raw_upload(_make_png_bytes(mode="RGBA", size=(1800, 1200)), "image/png"),
        filename="scan-visit.png",
        scope="personal",
        principal=alice,
    )
    img_id = up_img["paper"]["id"]
    # User manually edits sender before running OCR
    await api.update_paper(img_id, api.PaperMetadataUpdate(sender="My Custom Doctor"), principal=alice)

    ocr_calls: list[tuple[int, str]] = []

    def _fake_ocr(data: bytes, model: str, host: str) -> str:
        ocr_calls.append((len(data), model))
        return (
            "From: Northside Clinic\n"
            "Date: 2026-04-10\n"
            "Medical Visit Receipt\n"
            "Total Due: $142.75\n"
            "Valid until: 2027-04-10"
        )

    monkeypatch.setattr(vision_queue, "ocr_image_bytes", _fake_ocr)

    res_img = await api.ocr_paper(img_id, req=api.PaperOcrRequest(reextract_meta=True), principal=alice)
    assert res_img["ocr_pages"] == 1
    assert res_img["ocr_engine"] == "vision"
    assert len(ocr_calls) == 1
    paper_img = res_img["paper"]
    assert "Northside Clinic" in paper_img["ocr_text"]
    # User-edited sender MUST NOT be overwritten!
    assert paper_img["sender"] == "My Custom Doctor"
    # Empty fields ARE filled from OCR + rules
    assert paper_img["doc_date"] == "2026-04-10"
    assert paper_img["amount"] == 142.75
    assert paper_img["currency"] == "USD"
    assert paper_img["category"] == "Medical"
    assert "rule-med" in paper_img["tags"]

    # FTS5 search finds the OCR text immediately
    found = await api.list_papers(q="Northside", principal=alice)
    assert [p["id"] for p in found["items"]] == [img_id]

    # 2. PDF OCR: page 1 has >=25 chars embedded text, page 2 is blank (sparse)
    up_pdf = await api.upload_paper(
        _raw_upload(_make_text_and_blank_pdf_bytes(), "application/pdf"),
        filename="mixed.pdf",
        scope="personal",
        principal=alice,
    )
    pdf_id = up_pdf["paper"]["id"]

    pdf_calls: list[bytes] = []

    def _fake_pdf_ocr(data: bytes, model: str, host: str) -> str:
        pdf_calls.append(data)
        return f"Scanned OCR page #{len(pdf_calls)}"

    monkeypatch.setattr(vision_queue, "ocr_image_bytes", _fake_pdf_ocr)

    # force=False: skips page 1 (embedded >= 25 chars), OCRs only page 2
    res_pdf = await api.ocr_paper(
        pdf_id, req=api.PaperOcrRequest(force=False, max_pages=12, reextract_meta=False), principal=alice
    )
    assert res_pdf["ocr_pages"] == 1
    assert len(pdf_calls) == 1
    assert "Harbor Utility Monthly Statement" in res_pdf["paper"]["ocr_text"]
    assert "Scanned OCR page #1" in res_pdf["paper"]["ocr_text"]

    # force=True: OCRs both pages
    pdf_calls.clear()
    res_pdf_force = await api.ocr_paper(
        pdf_id, req=api.PaperOcrRequest(force=True, max_pages=12, reextract_meta=False), principal=alice
    )
    assert res_pdf_force["ocr_pages"] == 2
    assert len(pdf_calls) == 2
    assert "Scanned OCR page #1" in res_pdf_force["paper"]["ocr_text"]
    assert "Scanned OCR page #2" in res_pdf_force["paper"]["ocr_text"]

    # max_pages=1 caps OCR to first page only
    pdf_calls.clear()
    res_pdf_cap = await api.ocr_paper(
        pdf_id, req=api.PaperOcrRequest(force=True, max_pages=1, reextract_meta=False), principal=alice
    )
    assert res_pdf_cap["ocr_pages"] == 1
    assert len(pdf_calls) == 1


@pytest.mark.asyncio
async def test_page_preview_cache_etag_304_spindown_headers_and_lru(isolated: Path, monkeypatch: pytest.MonkeyPatch):
    alice = _person("u-alice", role="admin", scopes=["*"])
    share_root = isolated / "pool" / "Documents"
    await api.put_papers_settings(api.PaperSettingsUpdate(share_root=str(share_root)), principal=alice)

    # Upload 2-page PDF: upload_paper pre-generates page-1 w=400 WebP on system disk
    up_pdf = await api.upload_paper(
        _raw_upload(_make_pdf_bytes(2), "application/pdf"),
        filename="contract.pdf",
        scope="personal",
        principal=alice,
    )
    pdf_id = up_pdf["paper"]["id"]
    sha = up_pdf["paper"]["sha256"]

    thumb_p1_400 = isolated / "papers_thumbs" / f"{sha}_p1_400.webp"
    assert thumb_p1_400.is_file()
    mode = stat.S_IMODE(thumb_p1_400.stat().st_mode)
    assert mode == 0o600
    assert thumb_p1_400.read_bytes()[:4] == b"RIFF"
    assert thumb_p1_400.read_bytes()[8:12] == b"WEBP"

    # File paper onto pool share so stored_path is on pool
    filed = await api.file_paper(pdf_id, principal=alice)
    assert filed["paper"]["status"] == "filed"

    # Simulate pool drive asleep:
    # 1) Matching If-None-Match short-circuits 304 from SQLite without touching disk
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda _p: True)
    expected_etag = f'"{sha}-p1-400"'
    r304 = await api.get_paper_page(
        pdf_id, page_no=1, w=400, no_wake=True, if_none_match=expected_etag, principal=alice
    )
    assert r304.status_code == 304
    assert r304.headers["etag"] == expected_etag
    assert r304.headers["x-content-type-options"] == "nosniff"
    assert r304.headers["cache-control"] == "private, max-age=86400"
    assert r304.headers["content-security-policy"] == "default-src \x27none\x27"

    # 2) Cache hit on system disk serves 200 WebP WITHOUT waking pool drive even with no_wake=True
    r_hit = await api.get_paper_page(pdf_id, page_no=1, w=200, no_wake=True, principal=alice)
    assert r_hit.status_code == 200
    assert r_hit.media_type == "image/webp"
    assert r_hit.headers["etag"] == expected_etag  # w=200 clamped to 400

    # 3) Cache miss (page 2, w=1200) while drive is asleep + no_wake=True -> 409 drive_asleep
    with pytest.raises(ApiError) as exc_sleep:
        await api.get_paper_page(pdf_id, page_no=2, w=1200, no_wake=True, principal=alice)
    assert exc_sleep.value.status_code == 409
    assert exc_sleep.value.error == "drive_asleep"

    # 4) Wake drive -> page 2 w=950 (clamped to 1200) renders and caches at 0o600
    monkeypatch.setattr(standby_paths, "asleep_by_words", lambda _p: False)
    r_p2 = await api.get_paper_page(pdf_id, page_no=2, w=950, no_wake=True, principal=alice)
    assert r_p2.status_code == 200
    assert r_p2.headers["etag"] == f'"{sha}-p2-1200"'
    thumb_p2_1200 = isolated / "papers_thumbs" / f"{sha}_p2_1200.webp"
    assert thumb_p2_1200.is_file()
    assert stat.S_IMODE(thumb_p2_1200.stat().st_mode) == 0o600

    # 5) Out-of-range page -> 404
    with pytest.raises(HTTPException) as exc_oob:
        await api.get_paper_page(pdf_id, page_no=3, w=400, principal=alice)
    assert exc_oob.value.status_code == 404

    # 6) Image preview: page 1 works, page 2 -> 404
    up_jpg = await api.upload_paper(
        _raw_upload(_make_jpg_bytes(size=(1600, 900)), "image/jpeg"),
        filename="photo.jpg",
        scope="personal",
        principal=alice,
    )
    jpg_id = up_jpg["paper"]["id"]
    r_jpg = await api.get_paper_page(jpg_id, page_no=1, w=1200, principal=alice)
    assert r_jpg.status_code == 200
    with pytest.raises(HTTPException) as exc_jpg_p2:
        await api.get_paper_page(jpg_id, page_no=2, w=400, principal=alice)
    assert exc_jpg_p2.value.status_code == 404

    # 7) .txt refused with 400
    up_txt = await api.upload_paper(
        _raw_upload(b"just text", "text/plain"),
        filename="plain.txt",
        scope="personal",
        principal=alice,
    )
    with pytest.raises(HTTPException) as exc_txt_prev:
        await api.get_paper_page(up_txt["paper"]["id"], page_no=1, w=400, principal=alice)
    assert exc_txt_prev.value.status_code == 400

    # 8) LRU eviction removes oldest .webp when exceeding max_bytes while preserving newest
    lru_dir = isolated / "lru_test"
    lru_dir.mkdir()
    old_f = lru_dir / "old.webp"
    mid_f = lru_dir / "mid.webp"
    new_f = lru_dir / "new.webp"
    old_f.write_bytes(b"a" * 100)
    mid_f.write_bytes(b"b" * 100)
    new_f.write_bytes(b"c" * 100)
    now = time.time()
    os.utime(old_f, (now - 300, now - 300))
    os.utime(mid_f, (now - 100, now - 100))
    os.utime(new_f, (now, now))
    store._prune_thumbs_cache(str(lru_dir), keep_path=str(new_f), max_bytes=150)
    assert not old_f.exists()
    assert not mid_f.exists()
    assert new_f.exists()


def test_processor_edge_errors(tmp_path: Path):
    # Unsupported extension for preview & OCR
    bad = tmp_path / "doc.bin"
    bad.write_bytes(b"binary")
    with pytest.raises(ValueError, match="only supported"):
        proc.ocr_document(str(bad), ".txt")
    with pytest.raises(ValueError, match="plain text"):
        proc.render_page_webp(str(bad), ".txt", page_no=1, width=400)
    with pytest.raises(ValueError, match="file type"):
        proc.render_page_webp(str(bad), ".exe", page_no=1, width=400)
    with pytest.raises(proc.PageOutOfRange):
        proc.render_page_webp(str(bad), ".png", page_no=0, width=400)
    with pytest.raises(proc.PageOutOfRange):
        proc.render_page_webp(str(bad), ".png", page_no=2, width=400)

    # Corrupt image & corrupt PDF
    bad_img = tmp_path / "corrupt.png"
    bad_img.write_bytes(b"not an image")
    with pytest.raises(ValueError, match="unreadable image"):
        proc.render_page_webp(str(bad_img), ".png", page_no=1, width=400)

    bad_pdf = tmp_path / "corrupt.pdf"
    bad_pdf.write_bytes(b"%PDF-corrupt")
    with pytest.raises(ValueError, match="corrupt PDF"):
        proc.render_page_webp(str(bad_pdf), ".pdf", page_no=1, width=400)

    # Direct store guest check on preview meta
    with pytest.raises(store.PapersError) as exc_g:
        store.get_page_preview_meta(Who("g1", "guest", False), "p1", 1, 400)
    assert exc_g.value.status == 403
