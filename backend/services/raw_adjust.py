"""Simple adjustments of a RAW photo (rawcv-b batch 4): exposure, white balance and crop, kept ONLY in
its XMP sidecar as the Camera Raw fields Lightroom reads (photo_xmp.set_adjustments: crs:Exposure2012,
WhiteBalance, Temperature, Tint, HasCrop, CropTop/Left/Bottom/Right, CropAngle), set in place so every
other byte of the sidecar stays as it was. The RAW file is never written. The developed picture, the
thumbnails, Kib's index's small picture and "Download as JPEG" follow them (raw_look.py; the cache
keys carry them through thumbs.turn_of).

Kiboto's panel measures the crop on the photo as it is shown (turned); the sidecar keeps it as
Lightroom does, on the picture as the sensor stores it, so it is moved between the two frames here.
Reset takes the fields out again. Undo puts the sidecar back as it was, for photo_rotate.UNDO_SECONDS,
if nobody changed it since (as a turn's undo, photo_sidecar_turn); inside an open encrypted folder no
copy of a sidecar is kept outside it, so such a change has no undo.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from backend.services import photo_rotate, photo_xmp, raw_look

KIND = "crs"
_INVERSE = {6: 8, 8: 6}  # the other EXIF turns undo themselves


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _turn_box(box: list[float], turn: int) -> list[float]:
    from backend.services import photo_thumb

    return [min(1.0, max(0.0, round(v, 6))) for v in photo_thumb.turn_box(box, turn)]


def crop_shown(crop: dict[str, float] | None, orientation: int) -> dict[str, float] | None:
    """A sidecar's crop (fractions of the sensor's picture) as {x, y, w, h} of the picture shown."""
    if not crop:
        return None
    box = [crop["left"], crop["top"], crop["right"] - crop["left"], crop["bottom"] - crop["top"]]
    x, y, w, h = _turn_box(box, orientation)
    return {"x": x, "y": y, "w": w, "h": h}


def crop_stored(crop: dict[str, float] | None, orientation: int) -> dict[str, float] | None:
    """{x, y, w, h} of the picture shown as the sidecar keeps it (fractions of the sensor's picture);
    None for no crop or one that keeps (nearly) the whole picture."""
    if not crop:
        return None
    x, y, w, h = (float(crop[k]) for k in ("x", "y", "w", "h"))
    if x <= 0.001 and y <= 0.001 and w >= 0.999 and h >= 0.999:
        return None
    left, top, width, height = _turn_box([x, y, w, h], _INVERSE.get(orientation, orientation))
    return {"top": top, "left": left, "bottom": min(1.0, top + height), "right": min(1.0, left + width)}


def state(path: str) -> dict[str, Any]:
    """The photo's adjustments as Photos' panel shows them: exposure (stops), white_balance (one of
    photo_xmp.WHITE_BALANCES, "As Shot" when none), temperature and tint (the preset's when the
    sidecar states none), crop {x, y, w, h} of the picture shown or None."""
    adjust = raw_look.adjustments(path)
    white = raw_look.white_of(adjust)
    return {
        "exposure": adjust.get("exposure") or 0.0,
        "white_balance": adjust.get("white_balance") or "As Shot",
        "temperature": white[0] if white else adjust.get("temperature"),
        "tint": white[1] if white else adjust.get("tint"),
        "crop": crop_shown(adjust.get("crop"), raw_look.shown(path)),
        "adjusted": bool(raw_look.signature(adjust)),
    }


def stored(path: str, wanted: dict[str, Any]) -> dict[str, Any]:
    """The panel's adjustments (state()'s shape) as photo_xmp writes them."""
    wb = wanted.get("white_balance") or "As Shot"
    out = {
        "exposure": round(float(wanted.get("exposure") or 0.0), 2),
        "white_balance": wb,
        "temperature": None,
        "tint": None,
        "crop": crop_stored(wanted.get("crop"), raw_look.shown(path)),
    }
    if wb not in ("As Shot", "Auto"):
        preset = raw_look.PRESETS.get(wb, (5500, 0))
        out["temperature"] = int(wanted["temperature"]) if wanted.get("temperature") is not None else preset[0]
        out["tint"] = int(wanted["tint"]) if wanted.get("tint") is not None else preset[1]
    return out


def save(path: str, wanted: dict[str, Any] | None, user: str) -> dict[str, Any]:
    """Writes the adjustments (None: Reset, all taken out) to the RAW file's sidecar. Returns
    {adjust (state()), sidecar, undo}. Raises ValueError for a sidecar that can't be read or changed
    safely, PermissionError for one that can't be written."""
    from backend.encrypted_places import inside_encrypted

    if wanted is None and not raw_look.signature(raw_look.adjustments(path)):
        return {"adjust": state(path), "sidecar": None, "undo": None}  # nothing to reset
    sidecar, old, new = photo_xmp.write_adjustments(path, stored(path, wanted) if wanted is not None else None)
    undo = None
    if not inside_encrypted(path):
        token = photo_rotate.stash_bytes(old) if old is not None else secrets.token_urlsafe(12)
        entry = {"kind": KIND, "path": path, "user": user, "sidecar": sidecar, "had": old is not None}
        undo = photo_rotate.keep_entry(token, {**entry, "after": _digest(new)})
    follow_in_index(path)
    return {"adjust": state(path), "sidecar": sidecar, "undo": undo}


def undo(path: str, token: str, user: str) -> dict[str, Any]:
    """Puts the sidecar back as it was before the change; returns state(). Raises
    photo_rotate.Refused when it can't be undone (unknown, expired, someone else's, changed since)."""

    def put_back(entry: dict[str, Any], copy: str) -> None:
        sidecar = str(entry.get("sidecar") or "")
        try:  # never through a link put in its place (A11-SEC-2)
            got, st = photo_xmp.read_plain(sidecar)
        except (OSError, ValueError):
            got, st = None, None
        now = got or b""
        if st is None or _digest(now) != entry.get("after"):
            raise photo_rotate.Refused(
                "photo_undo_changed", "The file changed since it was adjusted, so it was left as it is.", status=409
            )
        with photo_xmp.lock_for(sidecar):
            if entry.get("had") and copy:
                with open(copy, "rb") as f:
                    photo_xmp.put_bytes(sidecar, f.read(), st)
            else:  # Kiboto made the sidecar for the change: it keeps no adjustments now (nothing is deleted)
                photo_xmp.put_bytes(sidecar, photo_xmp.set_adjustments(now, None), st)

    photo_rotate.settle(token, path, user, KIND, put_back)
    follow_in_index(path)
    return state(path)


def follow_in_index(path: str) -> bool:
    """Makes Kib's index's small picture of the photo again, with its adjustments (its address
    changes, so no browser keeps the old one). Returns whether the index had the photo."""
    from backend.services import photo_sidecar_turn

    return photo_sidecar_turn.follow_in_index(path, 1, again=True)
