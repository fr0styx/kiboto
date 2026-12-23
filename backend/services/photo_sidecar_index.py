"""Kib's index learns what the photos' XMP sidecars say, so edits made in other photo apps show in Photos.

For Photos' "Keep my edits in a file beside each photo" (photo_edits_beside.py): the stars, the colour
label and the favourite of each photo whose sidecar (`<file>.xmp` or `<stem>.xmp`) says something, and
its title, keywords and caption as the words Photos' search finds (photo_sidecar_marks, beside the
photo's own entry and gone with it).

Read only while at least one person keeps their edits beside their photos, and only where the index's
walk already is: the walk hands each folder's entries here (noted), so no drive is woken for it and no
folder is listed twice. A sidecar is read again only when its size or time changed; a photo whose
sidecars went is forgotten here. A write by Kiboto itself is noted at once (note).
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from backend.config import logger
from backend.services import photo_settings, photo_xmp, rag_schema

SCHEMA = rag_schema.SIDECAR_MARKS
_CHUNK = 500
MAX_WORDS = 4000  # the title, keywords and caption kept for search, at most


def _sidecars_by_photo(entries: list[Any], here: dict[str, Any]) -> dict[str, list[Any]]:
    """{the path of a file the index knows here: its sidecar entries in this folder} (photo.jpg.xmp,
    and photo.xmp for every photo.* beside it)."""
    names = {os.path.basename(p): p for p in here}
    stems: dict[str, list[str]] = {}
    for name, path in names.items():
        stems.setdefault(os.path.splitext(name)[0], []).append(path)
    out: dict[str, list[Any]] = {}
    for e in entries:
        if not e.name.lower().endswith(".xmp"):
            continue
        base = e.name[:-4]
        for photo in dict.fromkeys(([names[base]] if base in names else []) + stems.get(base, [])):
            out.setdefault(photo, []).append(e)
    return out


def _stamp(sides: list[Any]) -> str:
    """What changes when a sidecar is written: each one's name, size and time."""
    parts = []
    for e in sorted(sides, key=lambda e: e.name):
        st = e.stat(follow_symlinks=False)
        parts.append(f"{e.name}:{st.st_size}:{st.st_mtime_ns}")
    return "|".join(parts)


def row_of(found: dict[str, Any]) -> tuple[int, str, int, str]:
    """(stars, colour, favourite, words) of what a photo's sidecars say."""
    words = " ".join(
        [str(found.get("title") or ""), *map(str, found.get("tags") or []), str(found.get("caption") or "")]
    )
    return (
        int(found.get("rating") or 0),
        str(found.get("label") or ""),
        1 if found.get("favourite") else 0,
        " ".join(words.split())[:MAX_WORDS],
    )


def _stored(engine: Any, ids: list[int]) -> dict[int, str]:
    """{file_id: stamp} of these photos' rows; {} while there is no table yet."""
    if not ids or not os.path.exists(engine.db_path):
        return {}
    conn = engine._get_conn(readonly=True)
    try:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'photo_sidecar_marks'").fetchone():
            return {}
        out: dict[int, str] = {}
        for i in range(0, len(ids), _CHUNK):
            part = ids[i : i + _CHUNK]
            sql = f"SELECT file_id, stamp FROM photo_sidecar_marks WHERE file_id IN ({','.join('?' for _ in part)})"
            out.update({int(r[0]): str(r[1]) for r in conn.execute(sql, part)})
        return out
    finally:
        conn.close()


def _write(engine: Any, changes: list[tuple[int, str | None, dict[str, Any] | None]]) -> None:
    """Keeps (file_id, stamp, fields) rows; a stamp of None forgets the photo's row."""
    with engine._write_lock:
        conn = engine._get_conn()
        try:
            conn.executescript(SCHEMA)
            for file_id, stamp, found in changes:
                if stamp is None or found is None:
                    conn.execute("DELETE FROM photo_sidecar_marks WHERE file_id = ?", (file_id,))
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO photo_sidecar_marks (file_id, stamp, rating, label, favourite, words) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (file_id, stamp, *row_of(found)),
                )
            conn.commit()
        finally:
            conn.close()


def _note_folder(engine: Any, entries: list[Any], here: dict[str, Any]) -> int:
    """Reads the changed sidecars of one folder; returns how many photos' rows changed."""
    found = _sidecars_by_photo(entries, here)
    ids = {path: int(row["file_id"]) for path, row in here.items()}
    known = _stored(engine, list(ids.values()))
    changes: list[tuple[int, str | None, dict[str, Any] | None]] = []
    for path, sides in found.items():
        stamp = _stamp(sides)
        if known.get(ids[path]) != stamp:
            changes.append((ids[path], stamp, photo_xmp.sidecar_fields(path)))
    with_sidecar = {ids[p] for p in found}
    changes += [(file_id, None, None) for file_id in known if file_id not in with_sidecar]
    if changes:
        _write(engine, changes)
    return len(changes)


def noted(engine: Any, entries: list[Any], here: dict[str, Any]) -> dict[str, Any]:
    """`here` as it was (the walk's entries of the index in this folder, by path), once what this
    folder's sidecars say is noted; nothing is read while nobody keeps their edits beside their
    photos. Never stops the walk: a sidecar that can't be read is tried again next time."""
    if not here or not photo_settings.anyone_keeps_sidecars():
        return here
    try:
        _note_folder(engine, entries, here)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        logger.debug("[Photos] a folder's sidecars were not read into the index", exc_info=True)
    return here


def note(engine: Any, path: str) -> None:
    """Notes what the sidecars of the photo at `path` say now (after Kiboto wrote them)."""
    if not os.path.exists(engine.db_path):
        return
    conn = engine._get_conn(readonly=True)
    try:
        row = conn.execute("SELECT file_id FROM indexed_files WHERE canonical_path = ?", (path,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return
    sides = [p for p in (photo_xmp.stem_sidecar_path(path), photo_xmp.sidecar_path(path)) if os.path.isfile(p)]
    stamp = "|".join(f"{os.path.basename(p)}:{os.stat(p).st_size}:{os.stat(p).st_mtime_ns}" for p in sorted(set(sides)))
    _write(engine, [(int(row[0]), stamp or None, photo_xmp.sidecar_fields(path) if sides else None)])
