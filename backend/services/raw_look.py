"""Pictures of a developed RAW photo (raw_develop.py): the kept development, turned upright by the
photo's turn (its XMP sidecar's tiff:Orientation, else the camera's: shown()),
made no larger than asked. Photos' viewer, "Download as JPEG" and the index's small picture of a
camera with a tiny preview use it; everything else keeps the preview the camera stored."""

from __future__ import annotations

import io
from typing import Any

from backend.services import raw_develop

INDEX_EDGE = 512  # photo_thumb.EDGE: what the index's small picture needs


def turned(img: Any, orientation: int) -> Any:
    """A picture stored as the sensor is, turned upright by an EXIF orientation (1-8)."""
    from PIL import Image

    turn = {
        2: Image.Transpose.FLIP_LEFT_RIGHT,
        3: Image.Transpose.ROTATE_180,
        4: Image.Transpose.FLIP_TOP_BOTTOM,
        5: Image.Transpose.TRANSPOSE,
        6: Image.Transpose.ROTATE_270,
        7: Image.Transpose.TRANSVERSE,
        8: Image.Transpose.ROTATE_90,
    }.get(orientation)
    return img.transpose(turn) if turn is not None else img


def camera_orientation(path: str) -> int:
    """The turn the camera stored in the RAW file (1 when it says none)."""
    from backend.services import raw_preview

    found = raw_preview.dimensions(path)
    value = int(found[2]) if found else 1
    return value if 1 <= value <= 8 else 1


def shown(path: str) -> int:
    """The turn the photo is shown with now: its sidecar's, else the camera's."""
    from backend.services import photo_xmp

    return photo_xmp.raw_orientation(path) or camera_orientation(path)


def picture(path: str, limit: int, wait: float = raw_develop.WAIT_S) -> Any:
    """The developed photo upright, at most `limit` pixels on its long side (0: its own size).
    Raises raw_develop.NotDeveloped."""
    from PIL import Image

    hit = raw_develop.develop(path, "shot", wait)
    with Image.open(hit) as img:
        if limit:
            img.draft("RGB", (limit, limit))  # a JPEG decodes at a reduced scale
        img.load()
        out = img.convert("RGB")
    if limit and max(out.size) > limit:
        out.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    return turned(out, shown(path))


def preview_too_small(preview: bytes | None) -> bool:
    """Whether the preview the camera stored is smaller than the index's small picture needs (or
    missing): only then is a RAW photo developed while Kib reads it."""
    from backend.services import raw_preview

    size = raw_preview.jpeg_size(preview[: 256 * 1024]) if preview else None
    return size is None or max(size) < INDEX_EDGE


def for_index(path: str, preview: bytes | None) -> bytes | None:
    """A JPEG for Kib's index of a RAW photo whose preview is too small: developed (the household's
    switch on, LibRaw here), upright, about twice the small picture's size. None otherwise; the
    preview is used then. Called only while Kib reads the photo, so its drive is awake."""
    if not preview_too_small(preview) or not raw_develop.enabled():
        return None
    try:
        img = picture(path, 2 * INDEX_EDGE, wait=raw_develop.BACKGROUND_WAIT_S)
    except (raw_develop.NotDeveloped, OSError, ValueError):
        return None
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    return buf.getvalue()
