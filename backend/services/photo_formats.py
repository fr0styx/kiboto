"""The one list of picture formats the Files viewer knows, shared by the server and the page.

Three groups:

- shown as they are: every current browser draws them (JPEG, PNG, GIF, WebP, AVIF, BMP, ICO, SVG).
  An animated GIF, WebP, PNG or AVIF stays animated because the file itself is sent.
- shown through a copy the server makes: HEIC/HEIF (iPhone), TIFF and JPEG XL (through libjxl,
  jxl_image.py). Safari draws some of them itself; the page decides, the server only says what it
  can make.
- RAW camera files: the JPEG preview the camera stored inside the file (raw_preview.py), never a
  development of the sensor data.

GET /api/fs/formats sends this to the page, and scripts/photo_formats.py writes the same list
as frontend/src/photo-formats.generated.js (tests/test_photo_formats.py keeps them in step).
"""

from __future__ import annotations

import functools
import os
from typing import Any

NATIVE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".bmp", ".ico", ".svg"})
CONVERT_EXTS = frozenset({".heic", ".heif", ".tif", ".tiff", ".jxl"})
RAW_EXTS = frozenset(
    {
        ".dng",
        ".cr2",
        ".cr3",
        ".nef",
        ".nrw",
        ".arw",
        ".srf",
        ".sr2",
        ".raf",
        ".orf",
        ".rw2",
        ".pef",
        ".srw",
        ".x3f",
        ".3fr",
        ".iiq",
        ".erf",
        ".mrw",
    }
)
ANIMATED_EXTS = frozenset({".gif", ".webp", ".png", ".avif"})  # may hold more than one frame
IMAGE_EXTS = NATIVE_EXTS | CONVERT_EXTS | RAW_EXTS
NOT_DECODED = frozenset({".svg", ".ico"})  # drawn by the browser only; no thumbnail is made
DECODED_EXTS = IMAGE_EXTS - NOT_DECODED - {".jxl"}  # known without loading libjxl (jxl_decoder)

MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".svg": "image/svg+xml",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".jxl": "image/jxl",
}


def ext_of(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def is_image(path_or_ext: str) -> bool:
    ext = path_or_ext if path_or_ext.startswith(".") else ext_of(path_or_ext)
    return ext in IMAGE_EXTS


def is_raw(path: str) -> bool:
    return ext_of(path) in RAW_EXTS


def native(path: str) -> bool:
    """Whether every browser draws the file itself."""
    return ext_of(path) in NATIVE_EXTS


@functools.cache
def jxl_decoder() -> bool:
    """Whether this server reads JPEG XL, and lets Pillow open it: Debian's libjxl (in the image and on
    Kiboto OS) through jxl_image.py, or another Pillow plugin. Without either a JPEG XL file keeps
    its icon."""
    try:
        from PIL import Image

        from backend.services import jxl_image

        return jxl_image.register() or ".jxl" in Image.registered_extensions()
    except ImportError:
        return False


@functools.cache
def heif_decoder() -> bool:
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        return True
    except (ImportError, RuntimeError, OSError):
        return False


def decodable() -> frozenset[str]:
    """The extensions the server can turn into a picture (thumbnails, screen copies): HEIC through
    pillow-heif (a requirement), JPEG XL where libjxl is installed."""
    return DECODED_EXTS | ({".jxl"} if jxl_decoder() else frozenset())


def server_copy(path: str) -> bool:
    """Whether the viewer needs a copy from the server to show this file in every browser."""
    ext = ext_of(path)
    return (ext in CONVERT_EXTS or ext in RAW_EXTS) and ext in decodable()


def table() -> dict[str, Any]:
    """What GET /api/fs/formats answers: each extension and how the viewer shows it."""
    can = decodable()
    rows = {}
    for ext in sorted(IMAGE_EXTS):
        rows[ext.lstrip(".")] = {
            "group": "native" if ext in NATIVE_EXTS else "raw" if ext in RAW_EXTS else "convert",
            "mime": MIME.get(ext, "image/x-raw" if ext in RAW_EXTS else "application/octet-stream"),
            "server_copy": ext not in NATIVE_EXTS and ext in can,
            "thumbnail": ext in can,
            "animated": ext in ANIMATED_EXTS,
        }
    return {
        "image": sorted(e.lstrip(".") for e in IMAGE_EXTS),
        "native": sorted(e.lstrip(".") for e in NATIVE_EXTS),
        "convert": sorted(e.lstrip(".") for e in CONVERT_EXTS),
        "raw": sorted(e.lstrip(".") for e in RAW_EXTS),
        "animated": sorted(e.lstrip(".") for e in ANIMATED_EXTS),
        "formats": rows,
    }
