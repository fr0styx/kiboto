"""A contact's photo from a face in Photos' People (Contacts: "Use a photo from Photos").

The person picks one of the people in photos they may open (photo_faces.people: the index's access
rules, so a kid sees only faces in photos a kid may open, and kids whose faces the household keeps
out of People are never there), then one of that person's faces. The contact's photo is a square cut
around that face from the small picture Kib's index keeps of the photo (no drive is woken), stored in
the contact as an uploaded photo is (a JPEG, PHOTO in the vCard), so phones get it over CardDAV.

People this person hid from their own People are not offered, nor people hidden for the household;
nothing is offered while people grouping is off.
"""

from __future__ import annotations

import base64
import io
from typing import Any

from backend.services import photo_faces, photo_index, photo_settings

MAX_FACES = 40
EDGE = 256  # the contact photo's side, at most (a face smaller than this in the small picture stays its size)
MIN_EDGE = 128
ROOM = 1.8  # the square is this many times the face's longer side
QUALITY = 85

_THUMB_SQL = """SELECT p.thumb_webp, f.canonical_path FROM photo_assets p JOIN indexed_files f ON f.file_id = p.file_id
WHERE f.file_id = ? AND f.parse_status = 'ok' AND p.thumb_webp IS NOT NULL AND {rbac}"""


class NotOffered(LookupError):
    """The face is not one this person may pick (another person's, a photo they can't open, gone)."""


def _hidden(principal: Any) -> set[int]:
    who = str(getattr(principal, "username", "") or "")
    return set(photo_settings.prefs(who)["hidden_people"]) if who else set()


def enabled() -> bool:
    return bool(photo_faces.settings()["enabled"])


def people(principal: Any) -> dict[str, Any]:
    """{enabled, people: [{person_id, name, count, cover: {file_id, box}}]}: those this person may pick."""
    if not enabled():
        return {"enabled": False, "people": []}
    hidden = _hidden(principal)
    found = [p for p in photo_faces.people(principal) if p["person_id"] not in hidden and p.get("cover")]
    return {"enabled": True, "people": found}


def faces(person_id: int, principal: Any) -> list[dict[str, Any]]:
    """The faces of one person this person may pick from: {file_id, box}, newest photo first."""
    if not enabled() or person_id in _hidden(principal):
        return []
    return photo_faces.faces_shown(person_id, principal, MAX_FACES)


def square(picture: bytes, box: list[float]) -> bytes:
    """A square JPEG cut from `picture` around the face `box` (x, y, w, h as fractions)."""
    from PIL import Image

    with Image.open(io.BytesIO(picture)) as img:
        img = img.convert("RGB")
        width, height = img.size
        x, y, w, h = (float(v) for v in box)
        side = min(width, height, max(8.0, max(w * width, h * height) * ROOM))
        cx, cy = (x + w / 2) * width, (y + h / 2) * height
        left = min(max(0.0, cx - side / 2), width - side)
        top = min(max(0.0, cy - side / 2), height - side)
        cut = img.crop((round(left), round(top), round(left + side), round(top + side)))
        edge = max(MIN_EDGE, min(EDGE, round(side)))
        cut = cut.resize((edge, edge), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        cut.save(out, "JPEG", quality=QUALITY, optimize=True)
    return out.getvalue()


def photo(person_id: int, file_id: int, principal: Any) -> str:
    """The contact photo (a data: URL of a square JPEG) cut around `person_id`'s face in photo `file_id`.
    Raises NotOffered when that face is not one this person may pick."""
    face = next((f for f in faces(person_id, principal) if f["file_id"] == int(file_id)), None)
    if face is None:
        raise NotOffered("that face is not offered")
    rows = photo_index._query(_THUMB_SQL, [int(file_id)], principal)
    if not rows or rows[0]["thumb_webp"] is None:
        raise NotOffered("the photo has no small picture")
    jpeg = square(bytes(rows[0]["thumb_webp"]), face["box"])
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")
