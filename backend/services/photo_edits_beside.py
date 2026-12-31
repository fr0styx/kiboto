"""Photos' "Keep my edits in a file beside each photo": each person's own choice, off until they turn it on.

With it on, Photos' viewer lets the person give a photo stars, a colour label, a title and keywords
beside its caption and favourite, and those go in the photo's XMP sidecar (photo_xmp: `<photo>.xmp`)
in the fields other photo apps read; an edit's crop and quarter turns also go in the standard fields
(photo_xmp.set_standard_edit). The photo itself is never written. What other apps write in a sidecar
shows in Photos: the viewer reads the sidecars each time, and Kib's index keeps their stars, colour,
favourite and words for search and the person's Favourites (photo_sidecar_index).

A person who may open a photo but not change its folder keeps their edits in Kiboto only, for
themselves (data/photo_my_marks.json: {username: {path: fields}}, at most MAX_KEPT photos each, the
oldest dropped first); the viewer says so. Once they may change the folder, their next edit of that
photo goes in its file and the copy in Kiboto goes.

With it off nothing changes: the viewer keeps the caption and favourite in the sidecar as before.
"""

from __future__ import annotations

import os
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import photo_settings, photo_xmp

FIELDS = ("favourite", "rating", "label", "title", "tags", "caption")
MAX_KEPT = 2000
MAX_FAVOURITES = 2000  # photos marked favourite in their sidecars that Favourites shows, at most


def keeps(username: str) -> bool:
    """Whether this person turned on "Keep my edits in a file beside each photo"."""
    return bool(username) and photo_settings.prefs(username).get("sidecar") is True


# ---------- edits kept in Kiboto only (a folder the person can't change) ----------


def _file() -> str:
    return os.path.join(config.DATA_DIR, "photo_my_marks.json")


def _all() -> dict[str, Any]:
    data = read_json(_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def kept(username: str, path: str) -> dict[str, Any]:
    """The edits this person keeps in Kiboto for the photo at `path` ({} when none)."""
    mine = _all().get(str(username or "").lower())
    found = mine.get(path) if isinstance(mine, dict) else None
    return {k: v for k, v in found.items() if k in FIELDS} if isinstance(found, dict) else {}


def keep(username: str, path: str, changes: dict[str, Any]) -> dict[str, Any]:
    """Keeps these edits of the photo in Kiboto for this person; returns all they keep for it."""
    who = str(username or "").lower()
    with locked_json(_file()):
        data = _all()
        found = data.get(who)
        mine: dict[str, Any] = found if isinstance(found, dict) else {}
        entry = {**(mine.pop(path, None) or {}), **{k: v for k, v in changes.items() if k in FIELDS}}
        entry["at"] = time.time()
        mine[path] = entry
        if len(mine) > MAX_KEPT:
            for old in sorted(mine, key=lambda p: float(mine[p].get("at") or 0))[: len(mine) - MAX_KEPT]:
                mine.pop(old)
        data[who] = mine
        atomic_write_json(_file(), data)
    return {k: v for k, v in entry.items() if k in FIELDS}


def drop(username: str, path: str) -> None:
    """Forgets what this person kept in Kiboto for the photo (its file holds their edits now)."""
    who = str(username or "").lower()
    with locked_json(_file()):
        data = _all()
        mine = data.get(who)
        if isinstance(mine, dict) and mine.pop(path, None) is not None:
            if not mine:
                data.pop(who)
            atomic_write_json(_file(), data)


def forget_person(username: str) -> None:
    """A deleted person's edits kept in Kiboto go."""
    who = str(username or "").lower()
    with locked_json(_file()):
        data = _all()
        if data.pop(who, None) is not None:
            atomic_write_json(_file(), data)


# ---------- what the viewer shows ----------


def view(base: dict[str, Any], username: str, path: str, may_write: bool) -> dict[str, Any]:
    """The viewer's marks (`base`: the photo's sidecar view) with this person's choice (`keeps`), the
    title, whether they may change the folder (`may_write`) and where their edits go (`kept_in`:
    "file", or "kiboto" for a folder they can't change); what they keep in Kiboto shows over the file's."""
    out = {**base, "title": base.get("title", ""), "keeps": keeps(username), "may_write": may_write}
    own = kept(username, path) if out["keeps"] else {}
    out.update(own)
    out["kept_in"] = "file" if may_write else "kiboto"
    if own and "favourite" in own:
        out["favourite_from"] = "kiboto"
    return out


# ---------- the standard fields of an edit ----------


def _file_turn(path: str) -> int:
    """The turn the photo's file states (EXIF orientation, 1 when none); read from its header only."""
    try:
        from PIL import Image

        from backend.services import photo_formats

        photo_formats.heif_decoder()
        with Image.open(path) as img:
            value = int(img.getexif().get(0x0112, 1) or 1)
    except (OSError, ValueError, SyntaxError):
        return 1
    return value if 1 <= value <= 8 else 1


def mirror_edit(path: str, edit: dict[str, Any] | None, before: dict[str, Any] | None) -> bool:
    """Writes the edit's crop and quarter turns in the standard fields of the photo's sidecar too (a
    RAW file keeps those in its turn and adjustments already). False when the sidecar could not be
    changed safely: the edit stays in Kiboto's own fields then."""
    from backend.services import photo_formats

    if photo_formats.is_raw(path):
        return True
    values = photo_xmp.standard_values(edit, before, _file_turn(path))
    try:
        photo_xmp.write_standard_edit(path, values)
    except (OSError, ValueError):
        logger.info("[Photos] an edit's standard fields were not written to %s", os.path.basename(path))
        return False
    return True


# ---------- the index: sidecars' favourites and words ----------


def note(path: str) -> None:
    """Kib's index learns what the photo's sidecars say now (after Kiboto wrote them)."""
    import sqlite3

    from backend.services import photo_index, photo_sidecar_index

    try:
        photo_sidecar_index.note(photo_index._engine(), path)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        logger.debug("[Photos] the index did not note a photo's sidecar", exc_info=True)


def _table() -> bool:
    from backend.services import photo_index

    conn = photo_index._conn(photo_index._engine())
    if conn is None:
        return False
    try:
        return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'photo_sidecar_marks'").fetchone() is not None
    finally:
        conn.close()


def search_clause(principal: Any) -> str:
    """SQL (on indexed_files f, one `?` for a word's LIKE pattern) that finds a word in the title,
    keywords or caption of the photo's sidecars; "" when the person doesn't keep their edits beside
    their photos or the index never read a sidecar."""
    if not keeps(str(getattr(principal, "username", "") or "")) or not _table():
        return ""
    return "f.file_id IN (SELECT file_id FROM photo_sidecar_marks WHERE words LIKE ? ESCAPE '\\')"


_FAV_SQL = """SELECT f.canonical_path FROM photo_sidecar_marks m JOIN indexed_files f ON f.file_id = m.file_id
WHERE m.favourite = 1 AND f.parse_status = 'ok' AND {{rbac}} ORDER BY f.mtime_ns DESC LIMIT {limit}"""


def sidecar_favourites(principal: Any) -> list[str]:
    """The paths of photos the person may open that their sidecars mark favourite, when the person
    keeps their edits beside their photos (another app's flag shows in their Favourites)."""
    from backend.services import photo_index

    if not keeps(str(getattr(principal, "username", "") or "")) or not _table():
        return []
    rows = photo_index._query(_FAV_SQL.format(limit=MAX_FAVOURITES), [], principal)
    return [str(r["canonical_path"]) for r in rows]
