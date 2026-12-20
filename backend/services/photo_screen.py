"""Copies of pictures for the viewer: made only when the browser can't show the original.

HEIC/HEIF, TIFF, JPEG XL (when this Pillow reads it) and RAW files (their embedded JPEG) get a
copy turned upright by their orientation. Sizes are rounded up to a few steps (1024, 2048, 3072
pixels on the longest side, or full size) so one copy serves many screens. Full size is the
picture's own, at most FULL_CAP pixels on its longest side (a larger one is scaled down and the
answer says so). A picture with a non-destructive edit (photo_xmp) is drawn with the edit applied,
whatever its format.

The copies are kept in data/cache/photo, apart from the thumbnails, with their own size limit
(KIBOTO_PHOTO_CACHE_MB): one large copy can't push hundreds of thumbnails out. A picture in an
encrypted folder is never kept (as with thumbnails, NSEC-3). Deep-zoom tiles share this cache
(photo_tiles.py).

HDR: a copy is an ordinary (SDR) picture: Pillow can't write a gain map. The original JPEG or
AVIF is sent as it is, so an Ultra HDR picture stays HDR in a browser that shows gain maps;
hdr_info() tells the viewer what the file carries.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import threading
import time
from collections.abc import Iterator
from typing import Any

from backend import config
from backend.config import logger
from backend.services import photo_formats

BUCKETS = (1024, 2048, 3072)
SCREEN = 2048
FULL_CAP = 12000
LARGE_PIXELS = 300_000_000  # the most the viewer decodes at once (a guard against decompression bombs)
_VERSION = "1"
_PIXELS_LOCK = threading.Lock()
_SLOTS = threading.BoundedSemaphore(2)
_writes = [0]


class TooLarge(ValueError):
    """The picture has more pixels than the viewer decodes."""


def bucket(size: str | None) -> int:
    """The size step for a request: screen (2048), full (0) or a pixel count rounded up to a step."""
    if size in (None, "", "screen"):
        return SCREEN
    if size == "full":
        return 0
    px = int(str(size))  # ValueError for anything else
    if px <= 0:
        raise ValueError("size must be positive")
    return next((b for b in BUCKETS if px <= b), 0)


def cache_dir() -> str:
    return os.path.join(config.DATA_DIR, "cache", "photo")


def cache_limit_bytes() -> int:
    return max(64, int(getattr(config.SETTINGS, "photo_cache_mb", 2048))) * 1024 * 1024


@contextlib.contextmanager
def open_large(path: str) -> Iterator[Any]:
    """Image.open for a picture up to LARGE_PIXELS pixels (Pillow refuses past 128 MP as Kiboto
    sets it for the AI index); the limit is raised only while the header is read."""
    from PIL import Image

    photo_formats.heif_decoder()
    photo_formats.jxl_decoder()
    with _PIXELS_LOCK:
        was = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = max(was, LARGE_PIXELS) if was else None
        try:
            img = Image.open(path)
        except Image.DecompressionBombError as e:
            raise TooLarge(str(e)) from e
        finally:
            Image.MAX_IMAGE_PIXELS = was
    with img:
        if img.size[0] * img.size[1] > LARGE_PIXELS:
            raise TooLarge(f"{img.size[0]} × {img.size[1]} is more than the viewer opens")
        yield img


def decode(path: str, limit: int, develop: bool = False) -> Any:
    """The picture upright, decoded at a reduced scale where the format allows it (JPEG); a RAW
    file's embedded preview, or with `develop` the RAW developed on this NAS (raw_look; raises
    raw_develop.NotDeveloped). None when a RAW file has no preview."""
    from PIL import ImageOps

    from backend.services import thumbs

    if develop and photo_formats.is_raw(path):
        from backend.services import raw_look

        return raw_look.picture(path, limit or FULL_CAP)
    if photo_formats.is_raw(path):
        return thumbs.open_upright(path, limit or FULL_CAP)
    with open_large(path) as img:
        if limit:
            img.draft("RGB", (limit, limit))  # JPEG only: decoded at a reduced scale; others ignore it
        img.load()
        return _eight_bit(ImageOps.exif_transpose(img))


def _eight_bit(img: Any) -> Any:
    """16- and 32-bit grey pictures (scans, some TIFFs) scaled to 8 bits instead of clipped."""
    if img.mode in ("I;16", "I;16B", "I;16L"):
        return img.point(lambda v: v / 256).convert("L")
    if img.mode == "I":
        lo, hi = img.getextrema()
        span = max(1, hi - lo)
        return img.point(lambda v: (v - lo) * 255 / span).convert("L")
    if img.mode == "F":
        return img.convert("L")
    return img


def _encode(img: Any, limit: int) -> tuple[bytes, str]:
    """WebP for a size step; full size as JPEG (fast, any size), or WebP when it has transparency."""
    from PIL import Image

    cap = limit or FULL_CAP
    if max(img.size) > cap:
        img.thumbnail((cap, cap), Image.Resampling.LANCZOS)
    alpha = "A" in img.getbands() or (img.mode == "P" and "transparency" in img.info)
    want = "RGBA" if alpha else "RGB"
    if img.mode != want:
        img = img.convert(want)
    buf = io.BytesIO()
    if limit or alpha:
        img.save(buf, format="WEBP", quality=86 if limit else 92, method=4)
        return buf.getvalue(), "image/webp"
    img.save(buf, format="JPEG", quality=92, optimize=True)
    return buf.getvalue(), "image/jpeg"


def _key(path: str, st: os.stat_result, limit: int, edit: dict[str, Any] | None, develop: bool = False) -> str:
    from backend.services import thumbs

    edit_part = json.dumps(edit, sort_keys=True) if edit else ""
    turn = thumbs.turn_of(path)  # a RAW file turned in its sidecar: its file is not changed
    turn += "|dev" if develop else ""  # the RAW developed on this NAS, not its preview
    raw = f"{_VERSION}|{path}|{st.st_size}|{st.st_mtime_ns}|{limit}|{edit_part}" + (f"|{turn}" if turn else "")
    return hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest()


def etag(path: str, limit: int, edit: dict[str, Any] | None = None, develop: bool = False) -> str:
    return '"' + _key(path, os.stat(path), limit, edit, develop)[:32] + '"'


def _cached_path(key: str, mime: str) -> str:
    ext = ".jpg" if mime == "image/jpeg" else ".webp"
    return os.path.join(cache_dir(), "screen", key[:2], key + ext)


def _from_cache(key: str) -> tuple[bytes, str] | None:
    for mime in ("image/webp", "image/jpeg"):
        hit = _cached_path(key, mime)
        try:
            with open(hit, "rb") as f:
                return f.read(), mime
        except FileNotFoundError:
            continue
    return None


def encrypted(path: str) -> bool:
    from backend.fsutil import ENCRYPTED_ROOT

    return os.path.realpath(path).startswith(ENCRYPTED_ROOT + os.sep)


def copy(path: str, limit: int, edit: dict[str, Any] | None = None, develop: bool = False) -> tuple[bytes, str] | None:
    """(bytes, media type) of the picture at a size step (0 = full), with `edit` applied; None when
    it can't be decoded. `develop`: a RAW file developed on this NAS (raw_develop.NotDeveloped when it
    can't be now). Raises TooLarge past LARGE_PIXELS."""
    st = os.stat(path)
    key = _key(path, st, limit, edit, develop)
    keep = not encrypted(path)
    found = _from_cache(key) if keep else None
    if found:
        return found
    if develop and photo_formats.is_raw(path):
        from backend.services import raw_develop

        raw_develop.develop(path)  # made (or found) before a slot is taken: developing is slow
    with _SLOTS:
        img = decode(path, limit, develop)
        if img is None:
            return None
        if edit:
            img = apply_edit(img, edit)
        data, mime = _encode(img, limit)
    if keep:
        store(_cached_path(key, mime), data)
    return data, mime


def capped(path: str) -> bool:
    """Whether full size is smaller than the picture (more than FULL_CAP pixels on a side)."""
    try:
        if photo_formats.is_raw(path):
            from backend.services import raw_preview

            size = raw_preview.dimensions(path)
            return bool(size) and max(size[:2]) > FULL_CAP  # type: ignore[index]
        with open_large(path) as img:
            return max(img.size) > FULL_CAP
    except (OSError, ValueError):
        return False


# ---------- non-destructive edits ----------


def inscribed_scale(w: int, h: int, degrees: float) -> float:
    """How much a picture turned by `degrees` is scaled so a rectangle of its own shape has no
    empty corners."""
    import math

    a = math.radians(abs(degrees))
    cos, sin = math.cos(a), math.sin(a)
    return min(w / (w * cos + h * sin), h / (w * sin + h * cos))


def apply_edit(img: Any, edit: dict[str, Any]) -> Any:
    """Quarter turns (clockwise), then straightening (degrees, clockwise, cropped to no empty
    corners), then the crop (x, y, w, h as parts of the picture after the turns)."""
    from PIL import Image

    turns = (int(edit.get("rotate") or 0) // 90) % 4
    for _ in range(turns):
        img = img.transpose(Image.Transpose.ROTATE_270)
    degrees = float(edit.get("straighten") or 0)
    if abs(degrees) >= 0.01:
        w, h = img.size
        scale = inscribed_scale(w, h, degrees)
        turned = img.convert("RGBA" if "A" in img.getbands() else "RGB").rotate(
            -degrees, resample=Image.Resampling.BICUBIC, expand=False
        )
        cw, ch = max(1, int(w * scale)), max(1, int(h * scale))
        left, top = (w - cw) // 2, (h - ch) // 2
        img = turned.crop((left, top, left + cw, top + ch))
    crop = edit.get("crop")
    if crop:
        w, h = img.size
        left, top = round(crop["x"] * w), round(crop["y"] * h)
        right, bottom = (
            max(left + 1, round((crop["x"] + crop["w"]) * w)),
            max(top + 1, round((crop["y"] + crop["h"]) * h)),
        )
        img = img.crop((left, top, min(right, w), min(bottom, h)))
    return img


# ---------- HDR ----------


def hdr_info(path: str) -> dict[str, Any] | None:
    """What HDR the file carries, read from its first 256 KB; None when it has none."""
    try:
        with open(path, "rb") as f:
            head = f.read(256 * 1024)
    except OSError:
        return None
    ext = photo_formats.ext_of(path)
    kind = ""
    if ext in (".jpg", ".jpeg") and (b"hdrgm:Version" in head or b"urn:iso:std:iso:ts:21496" in head):
        kind = "ultra_hdr"
    elif ext in (".heic", ".heif") and b"urn:com:apple:photo:2020:aux:hdrgainmap" in head:
        kind = "apple_gain_map"
    elif ext == ".avif" and (b"tmap" in head or b"urn:iso:std:iso:ts:21496" in head):
        kind = "avif_gain_map"
    if not kind:
        return None
    return {
        "kind": kind,
        # the original is sent as it is: HDR shows where the browser understands gain maps
        "original_keeps_hdr": ext in photo_formats.NATIVE_EXTS,
        "copy_keeps_hdr": False,
    }


# ---------- the cache ----------


def store(target: str, data: bytes) -> None:
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        tmp = f"{target}.{os.getpid()}.{threading.get_ident()}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    except OSError as e:
        logger.warning("[Photos] Could not keep a picture copy: %s", e)
        return
    _writes[0] += 1
    if _writes[0] % 50 == 0:
        threading.Thread(target=prune, name="photo-cache-prune", daemon=True).start()


def prune(limit: int | None = None) -> int:
    """Deletes the least recently used copies and tiles until the cache is under 80% of its limit."""
    limit = cache_limit_bytes() if limit is None else limit
    entries, total = [], 0
    for root, _dirs, files in os.walk(cache_dir()):
        for name in files:
            p = os.path.join(root, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if name.endswith(".tmp") and time.time() - st.st_mtime < 300:
                continue
            entries.append((st.st_mtime, st.st_size, p))
            total += st.st_size
    if total <= limit:
        return 0
    freed, goal = 0, total - int(limit * 0.8)
    for _mtime, size, p in sorted(entries):
        if freed >= goal:
            break
        with contextlib.suppress(OSError):
            os.remove(p)
            freed += size
    logger.info("[Photos] picture copy cache trimmed by %.1f MB", freed / 1048576)
    return freed
