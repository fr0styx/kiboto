"""People's pictures (My account): an upload, one of their own photos, or a ready-made drawing.

A picture is untrusted input. It is decoded with Pillow only after its header says it is one of the
formats below and no larger than MAX_PIXELS (a small file can unpack into gigabytes), turned
upright, cut to the square the page chose, and written again as two WebP files, 256 and 64 pixels.
Only the pixels are written: the camera's EXIF (place, time, device), XMP and colour profile are
left behind. The files live in the data folder (DATA_DIR/avatars, the system disk: showing a
picture never wakes a drive), named by the account id, written whole or not at all.

A ready-made drawing (avatar_presets.py) is kept as its id in <id>.preset; choosing one removes an
uploaded picture, and an upload removes the choice. The account's avatar_url names the picture with
its version, so a browser fetches a changed picture again (backend/api/avatars.py serves it).
"""

from __future__ import annotations

import contextlib
import io
import math
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from typing import Any

from backend import config
from backend.services import avatar_presets

FOLDER = "avatars"
BIG = 256
SMALL = 64
MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # an upload from the computer or the phone
MAX_PHOTO_BYTES = 64 * 1024 * 1024  # a photo chosen from Kiboto Photos
MAX_PIXELS = 50_000_000  # more than any phone's camera; a decompression bomb is refused before decoding
FORMATS = frozenset({"JPEG", "MPO", "PNG", "WEBP", "GIF", "HEIF", "AVIF", "BMP", "TIFF", "JXL"})
# the colours a person picks for the initial shown when they have no picture: the design tokens'
# names (frontend: [data-avatar-color] in 30-users-lock-screen.css); "" is the theme's own
COLORS = ("", "teal", "amber", "green", "blue", "coral", "gold", "violet", "slate")
_ID_OK = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
_LOCK = threading.Lock()  # one change of the folder at a time
URL_BASE = "/api/auth/avatar/"


class Refused(Exception):
    """A picture that is not taken: the HTTP status, a machine-readable code and the English words."""

    def __init__(self, status: int, error: str, message: str):
        super().__init__(message)
        self.status = status
        self.error = error
        self.message = message


@dataclass(frozen=True)
class Crop:
    """The square the person chose, as fractions of the upright picture: its left edge (x, of the
    width), top edge (y, of the height) and side (s, of the shorter side). No x or y: centred."""

    x: float | None = None
    y: float | None = None
    s: float = 1.0

    @classmethod
    def of(cls, x: Any = None, y: Any = None, s: Any = None) -> Crop:
        def num(v: Any, low: float, high: float, name: str) -> float | None:
            if v is None or v == "":
                return None
            try:
                f = float(v)
            except (TypeError, ValueError):
                raise Refused(400, "bad_crop", f"The crop's {name} is not a number.") from None
            if not math.isfinite(f) or not low <= f <= high:
                raise Refused(400, "bad_crop", f"The crop's {name} is outside the picture.")
            return f

        side = num(s, 0.01, 1.0, "size")
        return cls(num(x, 0.0, 1.0, "left edge"), num(y, 0.0, 1.0, "top edge"), side if side else 1.0)

    def box(self, width: int, height: int) -> tuple[int, int, int, int]:
        """The square in pixels, kept inside the picture."""
        side = max(1, min(width, height, round(self.s * min(width, height))))
        left = (width - side) // 2 if self.x is None else round(self.x * width)
        top = (height - side) // 2 if self.y is None else round(self.y * height)
        left = max(0, min(left, width - side))
        top = max(0, min(top, height - side))
        return left, top, left + side, top + side


def folder() -> str:
    return os.path.join(config.DATA_DIR, FOLDER)


def _path(user_id: str, suffix: str) -> str | None:
    """A file of this account's picture; None for an id that is not a plain account id, or when
    the folder is a link (nothing is ever written through one)."""
    if not isinstance(user_id, str) or not _ID_OK.match(user_id):
        return None
    from backend.fsutil import child_path

    base = folder()
    if os.path.islink(base):
        return None
    try:
        return child_path(os.path.realpath(base), f"{user_id}{suffix}")
    except ValueError:
        return None


def _files(user_id: str) -> list[str]:
    return [p for p in (_path(user_id, s) for s in (f"-{BIG}.webp", f"-{SMALL}.webp", ".preset")) if p]


def picture_file(user_id: str, small: bool = False) -> str | None:
    """The stored picture (WebP) of this account, or None."""
    path = _path(user_id, f"-{SMALL if small else BIG}.webp")
    return path if path and os.path.isfile(path) and not os.path.islink(path) else None


def preset_of(user_id: str) -> str:
    """The ready-made drawing this account chose ("" for none)."""
    path = _path(user_id, ".preset")
    if not path or not os.path.isfile(path) or os.path.islink(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            name = f.read(64).strip()
    except OSError:
        return ""
    return name if avatar_presets.known(name) else ""


def version(user_id: str) -> int | None:
    """When the picture last changed (milliseconds), or None without one."""
    path = picture_file(user_id) or (_path(user_id, ".preset") if preset_of(user_id) else None)
    if not path:
        return None
    try:
        return os.stat(path).st_mtime_ns // 1_000_000
    except OSError:
        return None


def url_for(user_id: str) -> str:
    """The address the account's avatar_url keeps: with its version, so a new picture is a new address."""
    v = version(user_id)
    return f"{URL_BASE}{user_id}?v={v}" if v is not None else ""


def _open(data: bytes) -> Any:
    from PIL import Image, UnidentifiedImageError

    from backend.services import photo_formats

    photo_formats.heif_decoder()  # photos from an iPhone
    photo_formats.jxl_decoder()  # JPEG XL where libjxl is installed
    try:
        img = Image.open(io.BytesIO(data))  # reads the header only
    except Image.DecompressionBombError:
        raise Refused(413, "too_many_pixels", "This picture has too many pixels.") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise Refused(415, "not_a_picture", "This file is not a picture Kiboto can read.") from None
    if img.format not in FORMATS:
        img.close()
        raise Refused(415, "not_a_picture", "This file is not a picture Kiboto can read.")
    width, height = img.size
    if width < 1 or height < 1 or width * height > MAX_PIXELS:
        img.close()
        raise Refused(413, "too_many_pixels", "This picture has too many pixels.")
    return img


def _decoded(img: Any, crop: Crop) -> Any:
    """The chosen square, upright, as plain pixels (RGB, or RGBA where the picture is see-through)."""
    from PIL import Image, ImageOps

    width, height = img.size
    side = max(1.0, crop.s * min(width, height))
    if img.format in ("JPEG", "MPO"):
        # decode at a reduced scale where that still leaves BIG pixels for the square
        img.draft("RGB", (math.ceil(width * BIG / side), math.ceil(height * BIG / side)))
    img.load()
    upright = ImageOps.exif_transpose(img) or img
    square = upright.crop(crop.box(*upright.size))
    see_through = square.mode in ("RGBA", "LA", "PA") or "transparency" in square.info
    square = square.convert("RGBA" if see_through else "RGB")
    plain = Image.new(square.mode, square.size)  # a new image: nothing of the file's info comes along
    plain.paste(square)
    return plain


def _webp(img: Any, size: int) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    img.resize((size, size), Image.Resampling.LANCZOS).save(out, "WEBP", quality=86, method=4)
    return out.getvalue()


def make_pictures(data: bytes, crop: Crop | None = None) -> dict[int, bytes]:
    """The two WebP files {BIG: ..., SMALL: ...} made from a picture's bytes; Refused when it is
    not a picture, too large, or broken."""
    if len(data) > MAX_PHOTO_BYTES:
        raise Refused(413, "too_large", "This picture is too large.")
    img = _open(data)
    try:
        with img:
            plain = _decoded(img, crop or Crop())
    except Refused:
        raise
    except (OSError, ValueError, SyntaxError, MemoryError):
        raise Refused(415, "not_a_picture", "This file is not a picture Kiboto can read.") from None
    return {BIG: _webp(plain, BIG), SMALL: _webp(plain, SMALL)}


def _write(path: str, data: bytes) -> None:
    """The whole file or none of it (temp file, fsync, rename)."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    done = False
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        done = True
    finally:
        if not done:
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def _unlink(path: str) -> bool:
    try:
        os.unlink(path)
        return True
    except FileNotFoundError:
        return False


def save(user_id: str, data: bytes, crop: Crop | None = None) -> str:
    """Makes and keeps the account's picture from a picture's bytes; returns its address."""
    if not _path(user_id, ""):
        raise Refused(400, "bad_account", "This is not an account Kiboto knows.")
    pictures = make_pictures(data, crop)
    with _LOCK:
        for size, blob in sorted(pictures.items()):  # the small one first: the big one dates the change
            path = _path(user_id, f"-{size}.webp")
            if path:
                _write(path, blob)
        preset = _path(user_id, ".preset")
        if preset:
            _unlink(preset)
    return url_for(user_id)


def save_preset(user_id: str, preset_id: str) -> str:
    """Chooses a ready-made drawing for the account (an uploaded picture goes); returns its address."""
    if not avatar_presets.known(preset_id):
        raise Refused(400, "unknown_preset", "There is no such ready-made picture.")
    path = _path(user_id, ".preset")
    if not path:
        raise Refused(400, "bad_account", "This is not an account Kiboto knows.")
    with _LOCK:
        for size in (BIG, SMALL):
            old = _path(user_id, f"-{size}.webp")
            if old:
                _unlink(old)
        _write(path, preset_id.encode("utf-8"))
    return url_for(user_id)


def remove(user_id: str) -> bool:
    """Removes the account's picture or drawing (they chose none, an admin reset it, or the account
    was deleted). True when there was one."""
    with _LOCK:
        return any([_unlink(p) for p in _files(user_id)])
