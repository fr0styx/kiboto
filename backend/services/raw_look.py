"""Pictures of a developed RAW photo (raw_develop.py): the kept development, with the adjustments its
XMP sidecar states (crs: fields, photo_xmp.raw_adjustments: crop, white balance, exposure), turned
upright by the photo's turn (its sidecar's tiff:Orientation, else the camera's: shown()), made no
larger than asked. Photos' viewer, "Download as JPEG" and the index's small picture use it.

The adjustments, in the order applied (the RAW file is never changed):
- crop: crs:CropTop/Left/Bottom/Right, fractions of the picture as the sensor stores it (before the
  turn, as Lightroom measures it); crs:CropAngle is not drawn.
- white balance: As Shot develops with the camera's (dcraw_emu -w), Auto with LibRaw's (-a); a
  preset or Custom develops with daylight (no -w) and then moves the white point from D65 to the
  crs:Temperature/Tint asked (a von Kries scale in linear sRGB, white from the Planckian locus; the
  tint as a green-magenta scale). An approximation of Lightroom's, close enough to look right.
- exposure: crs:Exposure2012 stops, a scale of 2^stops in linear light (highlights clip).

Where developing is off, or the photo is not developed yet, the preview the camera stored takes the
crop and the exposure (preview_adjusted); white balance needs the sensor's data."""

from __future__ import annotations

import io
import math
from typing import Any

from backend.services import raw_develop

INDEX_EDGE = 512  # photo_thumb.EDGE: what the index's small picture needs
PRESETS = {  # Lightroom's white balance presets: (temperature, tint)
    "Daylight": (5500, 10),
    "Cloudy": (6500, 10),
    "Shade": (7500, 10),
    "Tungsten": (2850, 0),
    "Fluorescent": (3800, 21),
    "Flash": (5500, 0),
}
NO_ADJUST: dict[str, Any] = {"exposure": None, "white_balance": None, "temperature": None, "tint": None, "crop": None}


def adjustments(path: str) -> dict[str, Any]:
    """The adjustments the RAW file's sidecar states (NO_ADJUST when none)."""
    from backend.services import photo_xmp

    return photo_xmp.raw_adjustments(path)


def signature(adjust: dict[str, Any]) -> str:
    """A short text that changes with the adjustments ("" for none): in the cache keys of the
    pictures made of the photo, so they follow a change."""
    parts = []
    if adjust.get("exposure"):
        parts.append(f"e{adjust['exposure']:+.2f}")
    if adjust.get("white_balance") not in (None, "As Shot"):
        parts.append(f"w{adjust['white_balance']}/{adjust.get('temperature')}/{adjust.get('tint')}")
    crop = adjust.get("crop")
    if crop:
        parts.append("c" + ",".join(f"{crop[k]:.4f}" for k in ("top", "left", "bottom", "right")))
    return ";".join(parts)


def mode_of(adjust: dict[str, Any]) -> str:
    """How the photo is developed for these adjustments (raw_develop.MODES)."""
    wb = adjust.get("white_balance")
    if wb in (None, "As Shot"):
        return "shot"
    return "auto" if wb == "Auto" else "day"


def white_of(adjust: dict[str, Any]) -> tuple[int, int] | None:
    """(temperature, tint) the white point moves to from daylight; None for As Shot and Auto."""
    if mode_of(adjust) != "day":
        return None
    preset = PRESETS.get(str(adjust.get("white_balance")), (5500, 0))
    temperature, tint = adjust.get("temperature"), adjust.get("tint")
    return int(preset[0] if temperature is None else temperature), int(preset[1] if tint is None else tint)


def _planck_xy(kelvin: float) -> tuple[float, float]:
    """CIE xy of a black body (Kim et al.'s cubic spline, 1667-25000 K)."""
    t = min(25000.0, max(1667.0, kelvin))
    if t <= 4000:
        x = -0.2661239e9 / t**3 - 0.2343589e6 / t**2 + 0.8776956e3 / t + 0.179910
    else:
        x = -3.0258469e9 / t**3 + 2.1070379e6 / t**2 + 0.2226347e3 / t + 0.240390
    if t <= 2222:
        y = -1.1063814 * x**3 - 1.34811020 * x**2 + 2.18555832 * x - 0.20219683
    elif t <= 4000:
        y = -0.9549476 * x**3 - 1.37418593 * x**2 + 2.09137015 * x - 0.16748867
    else:
        y = 3.0817580 * x**3 - 5.87338670 * x**2 + 3.75112997 * x - 0.37001483
    return x, y


def _linear_srgb(x: float, y: float) -> tuple[float, float, float]:
    big_x, big_z = x / y, (1 - x - y) / y
    r = 3.2404542 * big_x - 1.5371385 - 0.4985314 * big_z
    g = -0.9692660 * big_x + 1.8760108 + 0.0415560 * big_z
    b = 0.0556434 * big_x - 0.2040259 + 1.0572252 * big_z
    return r, g, b


def scales(adjust: dict[str, Any]) -> tuple[float, float, float]:
    """The red, green and blue scale (linear light) for the white balance and the exposure."""
    gain = 2.0 ** float(adjust.get("exposure") or 0.0)
    white = white_of(adjust)
    if white is None:
        return gain, gain, gain
    r, g, b = _linear_srgb(*_planck_xy(white[0]))
    ref = _linear_srgb(*_planck_xy(6504))  # what daylight development makes white
    sr, sg, sb = ref[0] / max(r, 1e-6), ref[1] / max(g, 1e-6), ref[2] / max(b, 1e-6)
    sg *= math.exp(-white[1] / 300.0)  # tint: + is magenta (less green), as in Lightroom
    norm = sg  # green keeps its brightness
    return gain * sr / norm, gain * sg / norm, gain * sb / norm


def _curve(scale: float) -> list[int]:
    """A 256-entry table: an sRGB value scaled by `scale` in linear light, back in sRGB."""
    out = []
    for v in range(256):
        c = v / 255.0
        lin = c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        lin = min(1.0, lin * scale)
        enc = lin * 12.92 if lin <= 0.0031308 else 1.055 * lin ** (1 / 2.4) - 0.055
        out.append(max(0, min(255, round(enc * 255))))
    return out


def tone(img: Any, adjust: dict[str, Any], with_white: bool = True) -> Any:
    """`img` (RGB) with the exposure (and the white balance's scale, with_white) applied."""
    sr, sg, sb = scales(adjust if with_white else {**adjust, "white_balance": None})
    if sr == sg == sb == 1.0:
        return img
    return img.point(_curve(sr) + _curve(sg) + _curve(sb))


def cropped(img: Any, crop: dict[str, float] | None) -> Any:
    """`img` (as the sensor stores it, not turned) cut to the crop's fractions."""
    if not crop:
        return img
    w, h = img.size
    box = (
        max(0, int(round(crop["left"] * w))),
        max(0, int(round(crop["top"] * h))),
        min(w, max(1, int(round(crop["right"] * w)))),
        min(h, max(1, int(round(crop["bottom"] * h)))),
    )
    if box[2] - box[0] < 1 or box[3] - box[1] < 1:
        return img
    return img.crop(box)


def preview_adjusted(img: Any, path: str) -> Any:
    """The preview the camera stored (as the sensor stores it, not turned) with the sidecar's crop
    and exposure (its white balance needs the sensor's data: developed pictures only)."""
    adjust = adjustments(path)
    if adjust == NO_ADJUST:
        return img
    return tone(cropped(img.convert("RGB"), adjust.get("crop")), adjust, with_white=False)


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


def picture(
    path: str, limit: int, wait: float = raw_develop.WAIT_S, adjust: dict[str, Any] | None = None, crop: bool = True
) -> Any:
    """The developed photo with its adjustments (the sidecar's, or `adjust`: a draft), upright, at most
    `limit` pixels on its long side (0: its own size); crop False leaves the crop out (the adjust
    panel draws it). Raises raw_develop.NotDeveloped."""
    from PIL import Image

    adjust = adjustments(path) if adjust is None else adjust
    hit = raw_develop.develop(path, mode_of(adjust), wait)
    with Image.open(hit) as img:
        if limit and not (crop and adjust.get("crop")):
            img.draft("RGB", (limit, limit))  # a JPEG decodes at a reduced scale
        img.load()
        out = img.convert("RGB")
    if crop:
        out = cropped(out, adjust.get("crop"))
    if limit and max(out.size) > limit:
        out.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    return turned(tone(out, adjust), shown(path))


def cached_picture(path: str, limit: int) -> Any | None:
    """picture() of a photo adjusted in its sidecar and developed already (never starts LibRaw);
    None otherwise (the preview is used: a photo without adjustments always shows its preview)."""
    adjust = adjustments(path)
    if not signature(adjust) or not raw_develop.enabled() or raw_develop.cached(path, mode_of(adjust)) is None:
        return None
    try:
        return picture(path, limit, wait=0, adjust=adjust)
    except (raw_develop.NotDeveloped, OSError, ValueError):
        return None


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
