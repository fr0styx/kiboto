"""Turning a RAW photo through its XMP sidecar, the way Lightroom, darktable and digiKam keep a turn.

A RAW file is never written: a turn is tiff:Orientation in the photo's sidecar (photo_xmp:
`<file>.xmp` when it has one, else `<stem>.xmp`), set in place so every other byte of an existing
sidecar stays as it was. The new value is the turn shown now (the sidecar's, else the camera's)
turned on by the person's quarter turns and mirroring. The thumbnails, the viewer's picture and
Kib's index's small picture follow it (thumbs.py reads the sidecar's turn).

Undo puts the sidecar back as it was, for photo_rotate.UNDO_SECONDS, if nobody changed it since;
a sidecar that did not exist keeps no turn afterwards. Inside an open encrypted folder no copy of
a sidecar is kept outside it, so such a turn has no undo (as with photo_rotate).
"""

from __future__ import annotations

import hashlib
import os
import secrets
from typing import Any

from backend.config import logger
from backend.services import photo_rotate, photo_xmp

KIND = "sidecar"


def camera_orientation(path: str) -> int:
    """The turn the camera stored in the RAW file (1 when it says none)."""
    from backend.services import raw_preview

    found = raw_preview.dimensions(path)
    value = int(found[2]) if found else 1
    return value if 1 <= value <= 8 else 1


def shown(path: str) -> int:
    """The turn the photo is shown with now: its sidecar's, else the camera's."""
    return photo_xmp.raw_orientation(path) or camera_orientation(path)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def turn(path: str, turns: int, flip: str | None, user: str) -> dict[str, Any]:
    """Turns the RAW file `path` in its sidecar. Returns {orientation, before, sidecar, undo}.
    Raises ValueError for a sidecar that can't be read or changed safely, PermissionError for one
    that can't be written."""
    from backend.fsutil import inside_encrypted

    before = shown(path)
    value = photo_rotate.combine(before, turns, flip)
    sidecar, old, new = photo_xmp.write_orientation(path, value)
    undo = None
    if not inside_encrypted(path):
        token = photo_rotate.stash_bytes(old) if old is not None else secrets.token_urlsafe(12)
        entry = {"kind": KIND, "path": path, "user": user, "sidecar": sidecar, "had": old is not None}
        undo = photo_rotate.keep_entry(token, {**entry, "after": _digest(new), "from": before, "to": value})
    follow_in_index(path, photo_rotate.between(before, value))
    return {"orientation": value, "before": before, "sidecar": sidecar, "undo": undo}


def undo(path: str | None, token: str, user: str) -> int:
    """Puts the sidecar back as it was before the turn; returns the photo's turn again. `path`
    None: the turn of a pair's RAW, undone with its JPEG's. Raises photo_rotate.Refused when it
    can't be undone (unknown, expired, someone else's, or the sidecar changed since)."""

    def put_back(entry: dict[str, Any], copy: str) -> int:
        sidecar = str(entry.get("sidecar") or "")
        try:  # never through a link put in its place (A11-SEC-2)
            got, st = photo_xmp.read_plain(sidecar)
        except (OSError, ValueError):
            got, st = None, None
        now = got or b""
        if st is None or _digest(now) != entry.get("after"):
            raise photo_rotate.Refused(
                "photo_undo_changed", "The file changed since it was turned, so it was left as it is.", status=409
            )
        with photo_xmp.lock_for(sidecar):
            if entry.get("had") and copy:
                with open(copy, "rb") as f:
                    photo_xmp.put_bytes(sidecar, f.read(), st)
            else:  # Kiboto made the sidecar for the turn: it keeps no turn now (nothing is deleted)
                photo_xmp.put_bytes(sidecar, photo_xmp.set_orientation(now, None), st)
        back = photo_rotate.between(int(entry.get("to") or 1), int(entry.get("from") or 1))
        follow_in_index(str(entry.get("path") or ""), back)
        return int(entry.get("from") or 1)

    return photo_rotate.settle(token, path, user, KIND, put_back)


# ---------- Kib's index: the small picture the Photos grid draws ----------


def follow_in_index(path: str, delta: int) -> bool:
    """Turns the small picture Kib's index keeps of the photo by `delta` (an EXIF orientation), and
    with it the photo's width and height and the boxes of the faces found in it. It is made again
    from the photo (its drive is awake: its sidecar was just written), one pixel smaller or larger
    than before, so its address changes and no browser keeps the old one. Returns whether the
    index had the photo."""
    import sqlite3

    from backend.services import photo_index

    if delta == 1:
        return False
    engine = photo_index._engine()
    if not os.path.exists(getattr(engine, "db_path", "") or ""):
        return False
    try:
        conn = engine._get_conn(readonly=True)
        try:
            row = conn.execute(
                "SELECT p.file_id, p.thumb_edge, p.width, p.height FROM photo_assets p "
                "JOIN indexed_files f ON f.file_id = p.file_id WHERE f.canonical_path = ?",
                (path,),
            ).fetchone()
        finally:
            conn.close()
    except (sqlite3.Error, OSError, RuntimeError, ValueError):
        logger.debug("[Photos] the index can't be read for %s", os.path.basename(path), exc_info=True)
        return False
    if row is None:
        return False
    made = _picture(path, int(row["thumb_edge"] or 0))
    try:
        with engine._write_lock:
            conn = engine._get_conn()
            try:
                _store(conn, int(row["file_id"]), row, made, delta)
                conn.commit()
            finally:
                conn.close()
    except (sqlite3.Error, OSError, RuntimeError, ValueError):
        logger.info("[Photos] the index's picture of %s did not follow its turn", os.path.basename(path))
        return False
    return True


def _picture(path: str, old_edge: int) -> tuple[bytes, int, str] | None:
    """(picture, edge, hash) of the photo as it is shown now; None when it can't be read."""
    from backend.services import photo_thumb, thumbs

    try:
        img = thumbs.open_upright(path, photo_thumb.EDGE * 2)
        if img is None:
            return None
        rgb = img.convert("RGB")
        edge = min(photo_thumb.EDGE, max(rgb.size))
        data, edge = photo_thumb.encode(rgb, edge - 1 if edge == old_edge else edge)
        return data, edge, photo_thumb.phash(rgb)
    except (OSError, ValueError, SyntaxError):
        logger.debug("[Photos] no new small picture of %s", os.path.basename(path), exc_info=True)
        return None


def _store(conn: Any, file_id: int, row: Any, made: tuple[bytes, int, str] | None, delta: int) -> None:
    import json

    from backend.services import photo_thumb

    quarter = delta >= 5  # the photo stands the other way now
    w, h = int(row["width"] or 0), int(row["height"] or 0)
    if quarter:
        w, h = h, w
    sets, args = ["width = ?", "height = ?", "aspect_ratio = ?"], [w, h, round(w / float(max(1, h)), 3)]
    if made is not None:
        sets += ["thumb_webp = ?", "thumb_edge = ?", "phash_hex = ?"]
        args += [made[0], made[1], made[2]]
    conn.execute(f"UPDATE photo_assets SET {', '.join(sets)} WHERE file_id = ?", (*args, file_id))
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
    if "photo_faces" in tables:
        for face_id, box_json in conn.execute(
            "SELECT face_id, box_json FROM photo_faces WHERE file_id = ?", (file_id,)
        ).fetchall():
            try:
                box = json.loads(box_json or "[]")
            except ValueError:
                continue
            conn.execute(
                "UPDATE photo_faces SET box_json = ? WHERE face_id = ?",
                (json.dumps(photo_thumb.turn_box(box, delta)), face_id),
            )
    if "photo_semantic" in tables:
        conn.execute("DELETE FROM photo_semantic WHERE file_id = ?", (file_id,))  # made again, as it stands
