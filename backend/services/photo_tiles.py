"""Deep zoom for very large pictures (over MIN_PIXELS): Deep Zoom (DZI) tiles.

A 100-megapixel panorama sent whole takes long to arrive and more memory than a phone has. Above
MIN_PIXELS the viewer asks for a DZI descriptor and then 512-pixel JPEG tiles of the level it
shows. The whole pyramid is made once, with Pillow (libvips is not in Kiboto's image), one picture
at a time, upright, and kept in the picture cache (photo_screen.py, data/cache/photo/tiles) until
the cache trims it or the file changes. A picture in an encrypted folder gets no tiles.

Levels follow the DZI rule: level L is the picture scaled to ceil(size / 2^(max_level - L)),
max_level = ceil(log2(longest side)); tile (col, row) of a level covers
[col*512, (col+1)*512) x [row*512, (row+1)*512), with no overlap.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
from typing import Any

from backend.config import logger
from backend.services import photo_formats, photo_screen

TILE = 512
MIN_PIXELS = 50_000_000
QUALITY = 85
_BUILD = threading.Lock()  # one pyramid at a time: each holds the whole picture in memory
_VERSION = "1"


def shown_size(path: str) -> tuple[int, int] | None:
    """(width, height) as the picture is shown, upright."""
    from backend.services import photo_meta

    meta = photo_meta.extract_image_metadata(path) if photo_formats.is_raw(path) else None
    if meta is not None:
        return (meta["width"], meta["height"]) if meta.get("width") else None
    with photo_screen.open_large(path) as img:
        w, h, orientation = photo_meta.stored_size(img)
    return (h, w) if orientation in (5, 6, 7, 8) else (w, h)


def max_level(w: int, h: int) -> int:
    return max(0, math.ceil(math.log2(max(w, h, 1))))


def level_size(w: int, h: int, level: int) -> tuple[int, int]:
    scale = 2 ** (max_level(w, h) - level)
    return max(1, math.ceil(w / scale)), max(1, math.ceil(h / scale))


def _dir(path: str) -> str:
    st = os.stat(path)
    raw = f"{_VERSION}|{path}|{st.st_size}|{st.st_mtime_ns}"
    key = hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest()
    return os.path.join(photo_screen.cache_dir(), "tiles", key[:2], key)


def wanted(path: str, size: tuple[int, int] | None = None) -> bool:
    size = size or shown_size(path)
    return bool(size) and size[0] * size[1] >= MIN_PIXELS and not photo_screen.encrypted(path)


def descriptor(path: str, tile_url: str) -> dict[str, Any] | None:
    """The DZI descriptor as JSON (the form OpenSeadragon reads), or None when the picture is
    small enough to send whole (or sits in an encrypted folder)."""
    size = shown_size(path)
    if not size or not wanted(path, size):
        return None
    w, h = size
    return {
        "Image": {
            "xmlns": "http://schemas.microsoft.com/deepzoom/2008",
            "Url": tile_url,
            "Format": "jpg",
            "Overlap": "0",
            "TileSize": str(TILE),
            "Size": {"Width": str(w), "Height": str(h)},
        },
        "width": w,
        "height": h,
        "tile_size": TILE,
        "max_level": max_level(w, h),
        "ready": os.path.exists(os.path.join(_dir(path), "done.json")),
    }


def _write_level(img: Any, folder: str, level: int) -> int:
    os.makedirs(folder, exist_ok=True)
    count = 0
    w, h = img.size
    for row in range(math.ceil(h / TILE)):
        for col in range(math.ceil(w / TILE)):
            tile = img.crop((col * TILE, row * TILE, min(w, (col + 1) * TILE), min(h, (row + 1) * TILE)))
            tmp = os.path.join(folder, f".{col}_{row}.tmp")
            tile.save(tmp, format="JPEG", quality=QUALITY)
            os.replace(tmp, os.path.join(folder, f"{col}_{row}.jpg"))
            count += 1
    return count


def build(path: str) -> str:
    """Makes every level's tiles (once) and returns their folder."""
    from PIL import Image

    out = _dir(path)
    done = os.path.join(out, "done.json")
    with _BUILD:
        if os.path.exists(done):
            return out
        img = photo_screen.decode(path, 0)
        if img is None:
            raise ValueError("no picture in this file")
        img = img.convert("RGB")
        w, h = img.size
        top = max_level(w, h)
        count = 0
        for level in range(top, -1, -1):
            lw, lh = level_size(w, h, level)
            if img.size != (lw, lh):
                img = img.resize((lw, lh), Image.Resampling.LANCZOS)
            count += _write_level(img, os.path.join(out, str(level)), level)
        photo_screen.store(done, json.dumps({"width": w, "height": h, "tiles": count}).encode())
        logger.info("[Photos] deep-zoom tiles made for %s: %d", os.path.basename(path), count)
    return out


def tile(path: str, level: int, col: int, row: int) -> bytes | None:
    """One tile's JPEG; None when the level or position is outside the picture."""
    folder = build(path)
    done = os.path.join(folder, "done.json")
    with open(done, encoding="utf-8") as f:
        info = json.load(f)
    w, h = int(info["width"]), int(info["height"])
    if not 0 <= level <= max_level(w, h):
        return None
    lw, lh = level_size(w, h, level)
    if not (0 <= col < math.ceil(lw / TILE) and 0 <= row < math.ceil(lh / TILE)):
        return None
    target = os.path.join(folder, str(level), f"{col}_{row}.jpg")
    if not os.path.exists(target):  # the cache trimmed it: the pyramid is made again
        os.remove(done)
        build(path)
    with open(target, "rb") as f:
        return f.read()
