"""
Photo captions and text-in-image search with a local vision model (AI-14).

Photo search used to know only colours, EXIF and folder names. This queue sends one
photo at a time to a vision model on this NAS (Ollama, which runs on the NPU or GPU
when it has one) and stores a one-line caption plus any readable text (OCR). Both
go into the photo search index, so "receipt from the hardware store" or "kids on
the beach" find the right pictures.

It only works when the box is idle: CPU load under half the cores, CPU under 75 °C,
inside the learning schedule if one is set, and never on a sleeping disk when
"Standby-Safe" is on. Results are keyed by file content, so a re-index or a move
keeps them.

Config (rag_config): vision_captions "auto" (default: on when a vision model is
installed) or "off"; vision_model to pin a model.
"""

import base64
import contextvars
import io
import json
import logging
import os
import re
import threading
import time
import urllib.request
from collections.abc import Callable
from typing import Any

from backend.services import gpu_queue, rag_schema
from backend.services.job_words import Words

logger = logging.getLogger("Kiboto")

VISION_FAMILIES = (
    "llava",
    "bakllava",
    "gemma3",
    "qwen2.5vl",
    "qwen2.5-vl",
    "qwen2-vl",
    "qwen3-vl",
    "minicpm-v",
    "llama3.2-vision",
    "llama4",
    "moondream",
    "granite3.2-vision",
    "mistral-small3",
    "internvl",
)
PROMPT = (
    "You are indexing a personal photo library for search. Reply with JSON only: "
    '{"caption": "<one plain sentence: the main subjects, how many people, the place and what is happening>", '
    '"text": "<all readable text in the image, copied exactly, or empty>"}'
)
# the language captions are written in, for the photo being described (AI-13)
_CAPTION_LANG: contextvars.ContextVar[str] = contextvars.ContextVar("caption_lang", default="en")


def caption_prompt(lang: str = "en") -> str:
    """The prompt, asking for the caption in the household's language (the text stays as written)."""
    from backend.services import rag_lang

    if lang == "en" or lang not in rag_lang.NAMES:
        return PROMPT
    return f"{PROMPT} Write the caption in {rag_lang.NAMES[lang]}; copy the text in the image as it is."


MAX_SIDE = 896
CAPTION_MAX = 300
TEXT_MAX = 2000
_MODEL_CACHE: dict[str, tuple[float, str | None]] = {}

OCR_PROMPT = (
    "This is a page of a scanned document. Copy all of its text exactly, keeping line breaks. "
    'Reply with JSON only: {"text": "<the text>"}'
)
MAX_PDF_PAGES = 24
MAX_PAGE_BYTES = 12 * 1024 * 1024
RENDER_LONG_SIDE = 1600  # pixels on a rendered page's long side, what the OCR call sends anyway

SCHEMA = rag_schema.VISION


def _http_json(url: str, body: dict | None = None, timeout: float = 10.0) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json", "User-Agent": "Kiboto/1.0"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace") or "{}")


def _is_openai_host(host: str) -> bool:
    """True when host speaks OpenAI-compatible /v1 or /v3 APIs (e.g. OVMS, llama.cpp, vLLM)."""
    clean = (host or "").rstrip("/").lower()
    return clean.endswith(("/v1", "/v3")) or "/v1/" in clean or "/v3/" in clean


def _openai_vision_body(model: str, prompt: str, b64_jpeg: str, mime: str = "image/jpeg") -> dict[str, Any]:
    return {
        "model": model,
        "stream": False,
        "temperature": 0,
        "max_tokens": 768,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64_jpeg}"}},
                ],
            }
        ],
    }


def _extract_reply_content(reply: Any) -> str:
    if not isinstance(reply, dict):
        return ""
    choices = reply.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] if isinstance(choices[0], dict) else {}
        msg = first.get("message")
        if isinstance(msg, dict) and msg.get("content"):
            return str(msg["content"])
    return str(((reply.get("message") or {}).get("content")) or "")


def pick_model(cfg: dict, host: str, fetch: Callable = _http_json) -> str | None:
    """The configured vision model, else the first installed model that can see images (Ollama or OpenAI/OVMS)."""
    if cfg.get("vision_model"):
        return str(cfg["vision_model"])
    hit = _MODEL_CACHE.get(host)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    found = None
    if _is_openai_host(host):
        try:
            items = (fetch(f"{host.rstrip('/')}/models") or {}).get("data") or []
            for item in items:
                name = str((item or {}).get("id") or "").strip()
                if name and any(f in name.lower() for f in VISION_FAMILIES):
                    found = name
                    break
        except (OSError, ValueError, RuntimeError, TypeError):
            logger.debug("vision_queue.pick_model: OpenAI /models unavailable", exc_info=True)
        _MODEL_CACHE[host] = (time.time(), found)
        return found
    try:
        names = [m.get("name") or m.get("model") for m in (fetch(f"{host}/api/tags") or {}).get("models") or []]
    except Exception:
        logger.debug("vision_queue.pick_model: model list unavailable", exc_info=True)
        names = []
    for name in [n for n in names if n]:
        try:
            caps = (fetch(f"{host}/api/show", {"model": name}) or {}).get("capabilities") or []
        except Exception:
            logger.debug("vision_queue.pick_model: /api/show failed for %s", name, exc_info=True)
            caps = []
        if "vision" in caps or (not caps and any(f in name.lower() for f in VISION_FAMILIES)):
            found = name
            break
    _MODEL_CACHE[host] = (time.time(), found)
    return found


def encode_image(path: str) -> str:
    from PIL import Image, ImageOps

    from backend.services import photo_formats

    photo_formats.heif_decoder()
    with Image.open(path) as im:
        im = (ImageOps.exif_transpose(im) or im).convert("RGB")  # newer Pillow types it Image | None
        im.thumbnail((MAX_SIDE, MAX_SIDE))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def _clean(s: Any, limit: int) -> str:
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(s or ""))
    return re.sub(r"[ \t]+", " ", s).strip()[:limit]


def parse_reply(content: str) -> tuple[str, str]:
    m = re.search(r"\{.*\}", content or "", re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            return _clean(d.get("caption"), CAPTION_MAX), _clean(d.get("text"), TEXT_MAX)
        except ValueError:
            logger.debug("vision_queue.parse_reply: reply was not JSON", exc_info=True)
    return _clean(content, CAPTION_MAX), ""


def extract_pdf_jpegs(path: str, max_pages: int = MAX_PDF_PAGES) -> list[bytes]:
    """The JPEG page images of a scanned PDF (DCTDecode image streams), in file order."""
    try:
        with open(path, "rb") as f:
            raw = f.read(64 * 1024 * 1024)
    except OSError:
        return []
    out = []
    for m in re.finditer(rb"<<(.{0,600}?)>>\s*stream\r?\n", raw, re.S):
        head = m.group(1)
        if b"/DCTDecode" not in head or b"/Image" not in head:
            continue
        start = m.end()
        lm = re.search(rb"/Length\s+(\d+)\b(?!\s+\d+\s+R)", head)
        if lm:
            data = raw[start : start + int(lm.group(1))]
        else:
            end = raw.find(b"endstream", start)
            data = raw[start:end].rstrip(b"\r\n") if end > 0 else b""
        if data.startswith(b"\xff\xd8") and 20_000 < len(data) <= MAX_PAGE_BYTES:
            out.append(data)
        if len(out) >= max_pages:
            break
    return out


def render_pdf_pages(path: str, max_pages: int = MAX_PDF_PAGES) -> list[bytes]:
    """Each page of a PDF drawn as a greyscale JPEG (NAI-11).

    Black-and-white scans store their pages as fax (CCITT), JBIG2 or 1-bit images, which
    have no JPEG to lift out; drawing the page reads every kind, with its crop and rotation.
    """
    from backend.services.rag_documents import PDFIUM_LOCK

    try:
        with PDFIUM_LOCK:
            return _render_pages(path, max_pages)
    except (RuntimeError, OSError, ValueError):  # PdfiumError is a RuntimeError
        logger.debug("vision_queue.render_pdf_pages: could not draw %s", path, exc_info=True)
        return []


def _render_pages(path: str, max_pages: int) -> list[bytes]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(path)
    out = []
    try:
        for i in range(min(len(pdf), max_pages)):
            page = pdf[i]
            try:
                scale = min(4.0, RENDER_LONG_SIDE / max(*page.get_size(), 1.0))
                # pypdfium2 types scale as int; PDFium takes any float
                bitmap = page.render(scale=scale, grayscale=True)  # pyright: ignore[reportArgumentType]
                buf = io.BytesIO()
                bitmap.to_pil().convert("L").save(buf, format="JPEG", quality=85)
                bitmap.close()
                out.append(buf.getvalue())
            finally:
                page.close()
    finally:
        pdf.close()
    return out


def pdf_page_images(path: str) -> list[bytes]:
    """The pages to read: drawn by PDFium, or the JPEGs in the file when it can't open it."""
    return render_pdf_pages(path) or extract_pdf_jpegs(path)


def ocr_image_bytes(data: bytes, model: str, host: str, post: Callable = _http_json) -> str:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((1600, 1600))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=88)
    b64 = base64.b64encode(buf.getvalue()).decode()
    if _is_openai_host(host):
        endpoint = f"{host.rstrip('/')}/chat/completions"
        body = _openai_vision_body(model, OCR_PROMPT, b64)
    else:
        endpoint = f"{host}/api/chat"
        body = {
            "model": model,
            "stream": False,
            "format": "json",
            "keep_alive": "2m",
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": OCR_PROMPT, "images": [b64]}],
        }
    gpu_queue.wait_turn(gpu_queue.VISION)
    with gpu_queue.use(gpu_queue.VISION):
        reply = post(endpoint, body, timeout=300)
    content = _extract_reply_content(reply)
    m = re.search(r"\{.*\}", content, re.S)
    if m:
        try:
            return _clean_text(json.loads(m.group(0)).get("text"))
        except ValueError:
            logger.debug("vision_queue.ocr_image_bytes: reply was not JSON", exc_info=True)
    return _clean_text(content)


def _clean_text(s: Any) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", str(s or "")).strip()[:20000]


def _image_mime(raw: bytes) -> str:
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/jpeg"


def describe_image_bytes(raw: bytes, model: str, host: str, post: Callable = _http_json) -> tuple[str, str]:
    """Captions an image from its cached index thumbnail (224 px WEBP), so a sleeping drive is not
    woken. The result is only good enough for now: it is kept as provisional and made again from
    the photo itself once its drive is awake."""
    prompt = caption_prompt(_CAPTION_LANG.get())
    b64 = base64.b64encode(raw).decode("ascii")
    if _is_openai_host(host):
        endpoint = f"{host.rstrip('/')}/chat/completions"
        body = _openai_vision_body(model, prompt, b64, _image_mime(raw))
    else:
        endpoint = f"{host}/api/chat"
        body = {
            "model": model,
            "stream": False,
            "format": "json",
            "keep_alive": "2m",
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        }
    gpu_queue.wait_turn(gpu_queue.VISION)
    with gpu_queue.use(gpu_queue.VISION):
        reply = post(endpoint, body, timeout=180)
    return parse_reply(_extract_reply_content(reply))


def describe_image(path: str, model: str, host: str, post: Callable = _http_json) -> tuple[str, str]:
    prompt = caption_prompt(_CAPTION_LANG.get())
    b64 = encode_image(path)
    if _is_openai_host(host):
        endpoint = f"{host.rstrip('/')}/chat/completions"
        body = _openai_vision_body(model, prompt, b64)
    else:
        endpoint = f"{host}/api/chat"
        body = {
            "model": model,
            "stream": False,
            "format": "json",
            "keep_alive": "2m",
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt, "images": [b64]}],
        }
    gpu_queue.wait_turn(gpu_queue.VISION)
    with gpu_queue.use(gpu_queue.VISION):
        reply = post(endpoint, body, timeout=180)
    return parse_reply(_extract_reply_content(reply))


def system_idle() -> bool:
    try:
        from backend.services.chat_llm_runtime import chat_recently_active

        if chat_recently_active():
            return False  # someone is chatting: the iGPU is theirs (AI-14)
        if gpu_queue.ahead_of(gpu_queue.VISION):
            return False  # a reply, a search or indexing is on the GPU now (PERF-1)
        if os.getloadavg()[0] > max(1, os.cpu_count() or 1) * 0.5:
            return False
        from backend.hardware.cpu import read_cpu_temp

        return (read_cpu_temp() or 0.0) < 75.0
    except Exception:
        logger.debug("vision_queue.system_idle: probe failed", exc_info=True)
        return False


def _asleep(path: str) -> bool:
    """True when the file's drive is asleep. Captions and scanned-PDF reading never wake one,
    also where reading with the sleep check off is allowed (SET-04)."""
    from backend.services.rag_standby import is_backing_disk_in_standby, resolve_path_backing_dev

    return bool(is_backing_disk_in_standby(resolve_path_backing_dev(path)))


def merged_caption(base: str, caption: str, text: str) -> str:
    out = caption.rstrip(".")
    if text:
        out += f". Text: {text[:300]}"
    return f"{out}. {base}".strip(" .") if base else out


def unmerged_caption(merged: str, caption: str, text: str) -> str:
    """The photo's own caption with an earlier vision caption taken off again, so a caption made
    again does not sit next to the one it replaces."""
    head = merged_caption("", caption, text)
    if head and merged.startswith(head):
        return merged[len(head) :].strip(" .")
    return merged


def unmerged_ocr(merged: str, text: str) -> str:
    if not text:
        return merged
    lines = (merged or "").split("\n")
    return "\n".join(x for x in lines if x != text)


# Captions made between these commits came from the 224 px index thumbnail (or failed against
# the chat server): once per index they are made again from the photo itself (see _redo_marks).
THUMB_ERA_START = 1796227200.0  # 2 Dec 2026 16:00 UTC
WRONG_HOST_ERA_START = 1796187600.0  # 2 Dec 2026 05:00 UTC
REDO_MARK = "thumb-captions-redo-1"
PDF_PROGRESS_KEEP = 8


class VisionQueue:
    def __init__(
        self,
        engine,
        describe: Callable = describe_image,
        idle: Callable = system_idle,
        host: Callable | None = None,
        model_picker: Callable = pick_model,
    ):
        self.engine = engine
        self.describe = describe
        self.idle = idle
        self.host = host
        self.model_picker = model_picker
        self.ocr = ocr_image_bytes
        self.last_state = "starting"
        self.last_error = ""
        self._schema_done_for: str | None = None
        self._turn_counter = 0
        self._stop = threading.Event()
        self._pdf_progress: dict[tuple[str, int], tuple[int, list[str]]] = {}
        from backend.services.jobs import PassReport

        self.report = PassReport("photo_captions", "Describing photos for search", "jobs.t.captions")  # NJOB-2

    def _progress(self) -> tuple[str, float | None]:
        st = self.status()
        photos, done = int(st["photos"]), int(st["captioned"])
        words = Words(f"{done:,} of {photos:,} photos described", "jobs.d.photos_described", done=done, photos=photos)
        return words, (100.0 * done / photos if photos else None)

    def _host(self) -> str:
        if self.host:
            return self.host()
        cfg = self.engine.get_config() or {}
        # Only an endpoint set for vision: llm_endpoint is the chat server, which on Kiboto OS
        # serves a text-only model (OVMS Qwen3), so photos sent there come back with nothing.
        ep = str(cfg.get("vision_endpoint") or "").strip().rstrip("/")
        if ep:
            return ep
        from backend.services.rag_engine import _resolve_ollama_host

        return _resolve_ollama_host()

    def _conn(self):
        conn = self.engine._get_conn()
        db_key = str(getattr(self.engine, "db_path", "") or id(self.engine))
        if self._schema_done_for != db_key:
            conn.executescript(SCHEMA)
            self._schema_done_for = db_key
        return conn

    @staticmethod
    def _redo_marks(conn) -> int:
        """Once per index: captions from the thumbnail era become provisional (made again from the
        photo when its drive is awake), and photos that failed against the chat server get their
        three tries back."""
        if conn.execute("SELECT 1 FROM vision_marks WHERE name = ?", (REDO_MARK,)).fetchone():
            return 0
        n = conn.execute(
            "UPDATE photo_vision SET status = 'provisional' WHERE status = 'done' AND updated_at >= ?",
            (THUMB_ERA_START,),
        ).rowcount
        n += conn.execute(
            "UPDATE photo_vision SET attempts = 0, updated_at = 0 WHERE status = 'error' AND updated_at >= ?",
            (WRONG_HOST_ERA_START,),
        ).rowcount
        conn.execute("INSERT OR IGNORE INTO vision_marks (name) VALUES (?)", (REDO_MARK,))
        if n:
            logger.info("[Vision] %d photo captions will be made again from the photos themselves", n)
        return n

    def _reapply(self, conn) -> int:
        """Puts stored captions back on photos whose index row was rebuilt."""
        rows = conn.execute(
            """SELECT pa.file_id, pa.caption_text, pa.ocr_text, v.caption, v.ocr_text AS vtext
               FROM photo_assets pa JOIN indexed_files f ON f.file_id = pa.file_id
               JOIN photo_vision v ON v.content_key = f.sha256_hash
               WHERE v.status IN ('done', 'provisional') AND v.caption != '' AND instr(pa.caption_text, v.caption) = 0
               LIMIT 200"""
        ).fetchall()
        for r in rows:
            self._apply(conn, r["file_id"], r["caption_text"], r["ocr_text"], r["caption"], r["vtext"])
        return len(rows)

    @staticmethod
    def _apply(conn, file_id: int, base_caption: str, base_ocr: str, caption: str, text: str) -> None:
        ocr = base_ocr if not text or text in (base_ocr or "") else "\n".join(x for x in (base_ocr, text) if x)
        new_caption = merged_caption(base_caption, caption, text)
        conn.execute(
            "UPDATE photo_assets SET caption_text = ?, ocr_text = ? WHERE file_id = ?",
            (new_caption, ocr[: TEXT_MAX * 2], file_id),
        )
        VisionQueue._embed_caption(conn, file_id)

    @staticmethod
    def _embed_caption(conn, file_id: int) -> None:
        """The photo's vector is made again with its caption and text in it, so a search finds
        what the caption says, not only its words in the keyword index (AI-13)."""
        import json as _json

        from backend.services.rag_embeddings import compute_384d_embedding, unpack_embedding

        try:
            r = conn.execute(
                "SELECT file_name, auto_tags_text, caption_text, ocr_text, scene_tags_json, object_colors_json, "
                "frame_colors_json, center_color_hist_f32 FROM photo_assets WHERE file_id = ?",
                (file_id,),
            ).fetchone()
            if not r:
                return
            blob, _ = compute_384d_embedding(
                text=f"{r[0] or ''} {r[1] or ''} {r[2] or ''} {r[3] or ''}",
                scene_tags=_json.loads(r[4] or "[]"),
                object_colors=_json.loads(r[5] or "{}"),
                frame_colors=_json.loads(r[6] or "{}"),
                color_hist_64=unpack_embedding(r[7]) or None,
            )
            conn.execute("UPDATE photo_assets SET vision_embedding_f32 = ? WHERE file_id = ?", (blob, file_id))
        except (ValueError, TypeError):
            logger.debug("vision_queue: the photo's vector was not remade", exc_info=True)

    def process_one(self) -> str:
        """Captions one photo. Returns what happened; run_forever waits based on it."""
        cfg = self.engine.get_config()
        if not cfg.get("enabled", True) or str(cfg.get("vision_captions", "auto")).lower() == "off":
            return "disabled"
        in_window, _ = self.engine.is_within_learning_schedule()
        if not in_window:
            return "outside-schedule"
        if not self.idle():
            return "busy"
        import contextlib

        write_lock = getattr(self.engine, "_write_lock", None) or contextlib.nullcontext()
        from backend.services import rag_lang

        # Phase 1: Reapply cached vision rows & pick next photo candidate, then close SQLite before HTTP I/O.
        caption_lang = "en"
        row_data: dict[str, Any] | None = None
        with write_lock:
            conn = self._conn()
            try:
                self._redo_marks(conn)
                self._reapply(conn)
                conn.commit()
            finally:
                conn.close()

        # Interleave scanned PDF OCR every other turn so large photo libraries never starve PDFs
        self._turn_counter += 1
        if self._turn_counter % 2 == 0:
            pdf_res = self._process_scanned_pdf(cfg)
            if pdf_res not in ("empty", "standby"):
                return pdf_res

        any_asleep = False
        conn = self._conn()
        try:
            pa_cols = {r[1] for r in conn.execute("PRAGMA table_info(photo_assets)").fetchall()}
            f_cols = {r[1] for r in conn.execute("PRAGMA table_info(indexed_files)").fetchall()}
            thumb_sel = ", pa.thumb_webp" if "thumb_webp" in pa_cols else ""
            sleeping_devs: list[str] = []
            if "backing_dev" in f_cols:
                from backend.services.rag_standby import is_backing_disk_in_standby

                for (dev_name,) in conn.execute(
                    "SELECT DISTINCT backing_dev FROM indexed_files WHERE backing_dev IS NOT NULL AND backing_dev != ''"
                ).fetchall():
                    if is_backing_disk_in_standby(str(dev_name)):
                        sleeping_devs.append(str(dev_name))
            # If cached thumbnails exist, sleeping disks can still be captioned without waking HDDs.
            dev_filter = ""
            params: list[Any] = [time.time() - 3600]
            if sleeping_devs and "thumb_webp" not in pa_cols:
                placeholders = ",".join("?" * len(sleeping_devs))
                dev_filter = f" AND (f.backing_dev IS NULL OR f.backing_dev NOT IN ({placeholders}))"
                params.extend(sleeping_devs)
                any_asleep = True
            rows = conn.execute(
                f"""SELECT pa.file_id, f.canonical_path, f.sha256_hash, pa.caption_text, pa.ocr_text{thumb_sel},
                          v.status AS vstatus, v.caption AS vcaption, v.ocr_text AS vtext
                   FROM photo_assets pa JOIN indexed_files f ON f.file_id = pa.file_id
                   LEFT JOIN photo_vision v ON v.content_key = f.sha256_hash
                   WHERE (v.content_key IS NULL OR v.status = 'provisional'
                          OR (v.status = 'error' AND v.attempts < 3 AND v.updated_at < ?)){dev_filter}
                   ORDER BY (v.status IS 'provisional'), pa.file_id DESC LIMIT 50""",
                params,
            ).fetchall()
            for cand in rows:
                if not _asleep(cand["canonical_path"]):
                    row_data = dict(cand, use_thumb=False)
                else:
                    any_asleep = True
                    # A sleeping drive: the index thumbnail gives a caption for now, never a second
                    # thumbnail caption for a photo that already has one.
                    has_thumb = "thumb_webp" in pa_cols and cand["thumb_webp"] and self.describe is describe_image
                    if not has_thumb or cand["vstatus"] == "provisional":
                        continue
                    row_data = dict(cand, use_thumb=True)
                caption_lang = rag_lang.caption_language(cfg, conn, getattr(self.engine, "db_path", ""))
                break
        finally:
            conn.close()

        if not row_data:
            pdf_res = self._process_scanned_pdf(cfg)
            if pdf_res != "empty":
                return pdf_res
            return "standby" if any_asleep else "empty"

        host = self._host()
        model = self.model_picker(cfg, host)
        if not model:
            return "no-model"
        path = row_data["canonical_path"]
        key = row_data["sha256_hash"]

        # Phase 2: Blocking HTTP inference with ZERO open SQLite connections.
        try:
            lang_token = _CAPTION_LANG.set(caption_lang)
            try:
                if row_data.get("use_thumb"):
                    caption, text = describe_image_bytes(bytes(row_data["thumb_webp"]), model, host)
                else:
                    caption, text = self.describe(path, model, host)
            finally:
                _CAPTION_LANG.reset(lang_token)
            done = "provisional" if row_data.get("use_thumb") else "done"
            status, err = (done, "") if caption or text else ("error", "empty reply")
        except Exception as e:
            caption, text, status, err = "", "", "error", f"{type(e).__name__}: {e}"[:300]
            logger.debug("vision_queue: captioning %s failed", path, exc_info=True)

        # Phase 3: Persist vision result under engine._write_lock.
        with write_lock:
            wconn = self._conn()
            try:
                wconn.execute(
                    """INSERT INTO photo_vision (content_key, model, caption, ocr_text, status, error, attempts, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                       ON CONFLICT(content_key) DO UPDATE SET model = excluded.model, caption = excluded.caption,
                         ocr_text = excluded.ocr_text, status = excluded.status, error = excluded.error,
                         attempts = photo_vision.attempts + 1, updated_at = excluded.updated_at""",
                    (key, model, caption, text, status, err, time.time()),
                )
                if status in ("done", "provisional"):
                    base_caption, base_ocr = row_data["caption_text"], row_data["ocr_text"]
                    if row_data.get("vstatus") == "provisional":  # the thumbnail caption is replaced
                        old_cap, old_text = row_data.get("vcaption") or "", row_data.get("vtext") or ""
                        base_caption = unmerged_caption(base_caption or "", old_cap, old_text)
                        base_ocr = unmerged_ocr(base_ocr or "", old_text)
                    self._apply(wconn, row_data["file_id"], base_caption, base_ocr, caption, text)
                wconn.commit()
            finally:
                wconn.close()
        self.last_error = err
        return status

    def _process_scanned_pdf(self, cfg: dict[str, Any]) -> str:
        """Reads one scanned PDF (no text layer) through the vision model and re-indexes it (D3)."""
        import contextlib

        conn = self._conn()
        try:
            row = conn.execute(
                """SELECT f.file_id, f.canonical_path, f.mtime_ns, f.size_bytes FROM indexed_files f
                   WHERE f.file_ext = '.pdf'
                     AND NOT EXISTS (SELECT 1 FROM pdf_ocr o WHERE o.path = f.canonical_path
                                     AND o.mtime_ns = f.mtime_ns AND o.status <> 'no-images')
                     AND (SELECT COALESCE(SUM(LENGTH(c.chunk_text)), 0) FROM document_chunks c WHERE c.file_id = f.file_id) < 400
                   ORDER BY f.file_id DESC LIMIT 1"""
            ).fetchone()
            row_data = dict(row) if row else None
        finally:
            conn.close()
        if not row_data:
            return "empty"
        path, mtime_ns = row_data["canonical_path"], int(row_data["mtime_ns"])
        if _asleep(path):
            return "standby"
        pages = pdf_page_images(path)  # 'no-images' rows, from before pages were drawn, are tried again
        text, status = "", "no-pages"
        if pages:
            host = self._host()
            model = self.model_picker(cfg, host)
            if not model:
                return "no-model"
            # Pages already read are kept while the box is busy, so a long scan goes on where it
            # stopped instead of starting again from page 1 each time.
            key = (path, mtime_ns)
            done_pages, page_texts = self._pdf_progress.get(key, (0, []))
            try:
                for i in range(done_pages, len(pages)):
                    stop_ev = getattr(self, "_stop", None)
                    if (stop_ev is not None and stop_ev.is_set()) or not self.idle():
                        self._pdf_progress[key] = (i, page_texts)
                        while len(self._pdf_progress) > PDF_PROGRESS_KEEP:
                            self._pdf_progress.pop(next(iter(self._pdf_progress)))
                        return "busy"
                    part = self.ocr(pages[i], model, host)
                    if part:
                        page_texts = [*page_texts, part]
                self._pdf_progress.pop(key, None)
                text = "\n\n".join(page_texts)
                status = "done"
            except Exception as e:
                status, self.last_error = "error", f"{type(e).__name__}: {e}"[:300]
                self._pdf_progress.pop(key, None)
                logger.debug("vision_queue: PDF OCR failed for %s", path, exc_info=True)

        write_lock = getattr(self.engine, "_write_lock", None) or contextlib.nullcontext()
        with write_lock:
            wconn = self._conn()
            try:
                wconn.execute(
                    "INSERT OR REPLACE INTO pdf_ocr (path, mtime_ns, pages, text, status, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (path, mtime_ns, len(pages), text, status, time.time()),
                )
                wconn.commit()
            finally:
                wconn.close()

        if text:
            self.engine._index_single_file(
                path,
                os.path.basename(path),
                ".pdf",
                int(row_data["size_bytes"]),
                mtime_ns,
                None,
                respect_standby=True,
                force_wake=False,
            )
            return "done"
        return "empty" if status == "no-pages" else status

    def status(self) -> dict[str, Any]:
        conn = self._conn()
        try:
            total = conn.execute("SELECT COUNT(*) FROM photo_assets").fetchone()[0]
            counts = {r[0]: r[1] for r in conn.execute("SELECT status, COUNT(*) FROM photo_vision GROUP BY status")}
        finally:
            conn.close()
        cfg = self.engine.get_config()
        return {
            "mode": str(cfg.get("vision_captions", "auto")).lower(),
            "model": cfg.get("vision_model") or None,
            "photos": total,
            "captioned": counts.get("done", 0) + counts.get("provisional", 0),
            "failed": counts.get("error", 0),
            "state": self.last_state,
            "last_error": self.last_error,
        }

    def run_forever(self, sleep: Callable = time.sleep) -> None:
        waits = {
            "done": 2,
            "error": 10,
            "empty": 300,
            "busy": 60,
            "standby": 300,
            "no-model": 600,
            "disabled": 300,
            "outside-schedule": 300,
        }
        while True:
            try:
                self.last_state = self.process_one()
            except Exception as e:
                self.last_state, self.last_error = "error", f"{type(e).__name__}: {e}"[:300]
                logger.debug("vision_queue.run_forever: pass failed", exc_info=True)
            self.report.note(self.last_state, self._progress, worked=("done", "error"))
            sleep(waits.get(self.last_state, 60))


_QUEUE: VisionQueue | None = None


def get_vision_queue() -> VisionQueue:
    global _QUEUE
    if _QUEUE is None:
        from backend.services.rag_engine import get_rag_engine

        _QUEUE = VisionQueue(get_rag_engine())
    return _QUEUE


def vision_daemon() -> None:
    time.sleep(60)  # let startup and the first index pass settle
    get_vision_queue().run_forever()
