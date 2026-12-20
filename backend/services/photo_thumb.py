"""The small picture Kib's index keeps of each photo (photo_assets.thumb_webp), turned upright.

Photos, People, covers and the search results draw it without waking a drive. It is at most EDGE
pixels on its long side, WebP, made from the photo as it is seen: a JPEG or TIFF whose EXIF says
the camera was held sideways is turned first. HEIC comes out of pillow-heif upright already (it
applies the file's turn and resets the tag), so it is never turned twice; AVIF does not: Pillow
reports its turn as the EXIF orientation and leaves the pixels as stored, so it is turned like a
JPEG. photo_assets.thumb_edge records the long side of a picture made this way; NULL marks one
from before (224 px, maybe sideways), which photo_thumb_redo makes again while its drive is
awake, and 0 one that could not be made again (the old one stays).
"""

from __future__ import annotations

import io
import math
from typing import Any

from PIL import Image, ImageOps

EDGE = 512  # the owner's choice (8 Dec 2026): sharp at ~200 px rows on a 2x screen
QUALITY = 80  # WebP: a 4:3 photo's picture is about 25-35 kB at this edge
OLD_EDGE = 224  # what the index kept before; the app assumes it where no edge is recorded
# pillow-heif and libjxl (jxl_image.py) apply the turn the file asks for (Pillow's AVIF does not)
UPRIGHT_ALREADY = ("HEIF", "HEIC", "JXL")


def orientation_of(img: Any) -> int:
    """The EXIF orientation (1-8) a decoder leaves to the reader; 1 for HEIC and when none."""
    if str(img.format or "").upper() in UPRIGHT_ALREADY:
        return 1
    try:
        value = int(img.getexif().get(0x0112) or 1)
    except (TypeError, ValueError, OSError, SyntaxError):
        return 1
    return value if 1 <= value <= 8 else 1


def upright(img: Any) -> tuple[Any, int]:
    """The picture as it is seen and the EXIF orientation that was applied to get there (1: none)."""
    turn = orientation_of(img)
    if turn == 1:
        return img, 1
    try:
        return ImageOps.exif_transpose(img), turn
    except (OSError, ValueError, SyntaxError):
        return img, 1


DECODE_EDGE = 2 * EDGE  # what the index decodes a JPEG down to at least: the small picture stays sharp


def reduced_decode(img: Any, edge: int = DECODE_EDGE) -> tuple[int, int]:
    """Asks the decoder for a picture of at least `edge` pixels on its long side instead of the whole
    photo (JPEG decodes at 1/2, 1/4 or 1/8 of its size: a 24 MP photo is no longer 72 MB of pixels,
    and decoding takes half the time, A11-PERF-6); returns the photo's own size, as stored. Other
    formats decode whole, as before. Call before anything loads the pixels."""
    full = tuple(img.size)
    w, h = int(full[0]), int(full[1])
    if w <= edge and h <= edge:
        return w, h
    scale = edge / float(max(w, h))
    try:
        img.draft(img.mode, (max(1, math.ceil(w * scale)), max(1, math.ceil(h * scale))))
    except (OSError, ValueError, AttributeError):  # not a format that can: decoded whole
        return w, h
    return w, h


def upright_size(size: tuple[int, int], turn: int) -> tuple[int, int]:
    """A stored size as the photo is seen once turned upright by EXIF orientation `turn`."""
    return (size[1], size[0]) if turn in (5, 6, 7, 8) else (size[0], size[1])


def encode(rgb: Any, edge: int = EDGE) -> tuple[bytes, int]:
    """The index's small picture of an RGB image (already upright): WebP bytes (JPEG where this
    Pillow has no WebP) and the long side in pixels (at most `edge`)."""
    small = rgb.copy()
    small.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    try:
        small.save(buf, format="WEBP", quality=QUALITY, method=4)
    except (OSError, KeyError, ValueError):
        buf = io.BytesIO()
        small.save(buf, format="JPEG", quality=82)
    return buf.getvalue(), max(small.size)


def phash(rgb: Any) -> str:
    """64-bit luminance hash (8x8, above or below the mean) as 16 hex digits: look-alikes."""
    small_gray = rgb.resize((8, 8), Image.Resampling.BILINEAR).convert("L")
    pixels = list(getattr(small_gray, "get_flattened_data", small_gray.getdata)())
    avg = sum(pixels) / 64.0
    bits = 0
    for px in pixels:
        bits = (bits << 1) | (1 if px >= avg else 0)
    return f"{bits:016x}"


def _turn_point(x: float, y: float, turn: int) -> tuple[float, float]:
    """Where a point (fractions of the stored picture) lands once the picture is turned upright the
    way exif_transpose turns EXIF orientation `turn`."""
    return {
        2: (1 - x, y),  # mirrored
        3: (1 - x, 1 - y),  # upside down
        4: (x, 1 - y),
        5: (y, x),
        6: (1 - y, x),  # held with the top to the left: turned a quarter clockwise
        7: (1 - y, 1 - x),
        8: (y, 1 - x),  # a quarter anticlockwise
    }.get(turn, (x, y))


def turn_box(box: list[float], turn: int) -> list[float]:
    """A face box (left, top, width, height: fractions of the picture) found on the sideways
    picture, in the upright one."""
    if turn == 1 or len(box) != 4:
        return list(box)
    left, top, width, height = (float(v) for v in box)
    x1, y1 = _turn_point(left, top, turn)
    x2, y2 = _turn_point(left + width, top + height, turn)
    return [round(min(x1, x2), 4), round(min(y1, y2), 4), round(abs(x2 - x1), 4), round(abs(y2 - y1), 4)]
