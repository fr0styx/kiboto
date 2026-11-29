"""Regression tests for r554 OpenAI/OVMS vision & OCR support in vision_queue.py."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from backend.services import vision_queue


def _tiny_jpeg_bytes() -> bytes:
    im = Image.new("RGB", (32, 32), color=(40, 120, 200))
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    return buf.getvalue()


def test_openai_ovms_model_discovery_and_caption_and_ocr(tmp_path: Path) -> None:
    vision_queue._MODEL_CACHE.clear()
    assert vision_queue.MAX_PDF_PAGES == 24
    assert vision_queue._is_openai_host("http://kiboto-ovms:8000/v3") is True
    assert vision_queue._is_openai_host("http://127.0.0.1:11434") is False

    seen_urls: list[str] = []

    def _fake_fetch(url: str, body=None, timeout=10.0):
        seen_urls.append(url)
        if url.endswith("/models"):
            return {"data": [{"id": "qwen3-4b"}, {"id": "qwen2.5-vl-3b"}]}
        if url.endswith("/chat/completions"):
            assert body["messages"][0]["content"][1]["type"] == "image_url"
            return {"choices": [{"message": {"content": '{"caption": "Blue square", "text": "INVOICE 42"}'}}]}
        return {}

    picked = vision_queue.pick_model({}, "http://kiboto-ovms:8000/v3", fetch=_fake_fetch)
    assert picked == "qwen2.5-vl-3b"
    assert seen_urls == ["http://kiboto-ovms:8000/v3/models"]

    img_path = tmp_path / "photo.jpg"
    img_path.write_bytes(_tiny_jpeg_bytes())
    cap, txt = vision_queue.describe_image(
        str(img_path), "qwen2.5-vl-3b", "http://kiboto-ovms:8000/v3", post=_fake_fetch
    )
    assert cap == "Blue square"
    assert txt == "INVOICE 42"

    ocr_txt = vision_queue.ocr_image_bytes(
        _tiny_jpeg_bytes(), "qwen2.5-vl-3b", "http://kiboto-ovms:8000/v3", post=_fake_fetch
    )
    assert ocr_txt == "INVOICE 42"
    assert vision_queue._extract_reply_content(None) == ""
