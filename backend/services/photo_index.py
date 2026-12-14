"""What Kib's photo index knows about one photo or one folder, for the viewer.

Only the index (rag_index.db) is read, never a drive: the answers come back while the disks sleep.
A photo the index hasn't seen has no insights (None); a folder it hasn't seen has no rows. Only
what the asking person may open is returned (the index's own access rules, then a check of each
path without touching the disk), and never a picture from a folder another program made (a media
server's preview sheets, a NAS's thumbnails): the next index pass removes those entries.
"""

from __future__ import annotations

import datetime
import json
import os
import sqlite3
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import generated_folders

SIMILAR_BITS = 6  # perceptual hashes this close count as the same scene
MAX_LISTED = 20


def _engine() -> Any:
    from backend.services.rag_engine import get_rag_engine

    return get_rag_engine()


def _conn(engine: Any) -> sqlite3.Connection | None:
    """A read-only connection to the index; None when there is none (Kib never ran) or it's busy."""
    if not os.path.exists(engine.db_path):
        return None
    try:
        return engine._get_conn(readonly=True)
    except (sqlite3.Error, OSError, RuntimeError):
        logger.debug("[Photos] the photo index can't be read now", exc_info=True)
        return None


def _query(sql: str, params: list[Any], principal: Any) -> list[sqlite3.Row]:
    """Rows of `sql` (which uses {rbac} for the access clause on indexed_files f), readable only."""
    engine = _engine()
    conn = _conn(engine)
    if conn is None:
        return []
    rbac_sql, rbac_params = engine._build_rbac_clause(principal, "f")
    try:
        rows = conn.execute(sql.format(rbac=rbac_sql), [*params, *rbac_params]).fetchall()
    except (sqlite3.Error, ValueError):  # an index opened with SQLCipher raises its own kinds too
        logger.debug("[Photos] photo index query failed", exc_info=True)
        return []
    finally:
        conn.close()
    readable: Callable[[str], bool] = engine._post_rbac_checker(principal)
    return [r for r in rows if readable(r["canonical_path"]) and not generated_folders.file_inside(r["canonical_path"])]


def thumb_of(path: str) -> bytes | None:
    """The small picture (at most 512 px, WebP, no metadata) the index keeps of the photo at
    `path`, or None; read from the index alone, so no drive wakes. The caller checks access."""
    conn = _conn(_engine())
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT p.thumb_webp FROM photo_assets p JOIN indexed_files f ON f.file_id = p.file_id "
            "WHERE f.canonical_path = ? AND f.parse_status = 'ok'",
            (path,),
        ).fetchone()
    except (sqlite3.Error, ValueError):  # an index opened with SQLCipher raises its own kinds too
        logger.debug("[Photos] photo index thumbnail lookup failed", exc_info=True)
        return None
    finally:
        conn.close()
    return bytes(row["thumb_webp"]) if row is not None and row["thumb_webp"] else None


def edges(ids: list[int]) -> dict[int, int]:
    """The long side of the small picture of each of these photos (0: an older one, see
    photo_thumb): a cover's address carries it, so a browser drops the older picture it cached.
    Only the covers are asked, by their ids; the caller already checked access."""
    wanted = sorted({int(i) for i in ids})
    conn = _conn(_engine()) if wanted else None
    if conn is None:
        return {}
    out: dict[int, int] = {}
    try:
        for start in range(0, len(wanted), 500):
            part = wanted[start : start + 500]
            sql = f"SELECT file_id, thumb_edge FROM photo_assets WHERE file_id IN ({','.join('?' for _ in part)})"
            out.update({int(r[0]): int(r[1] or 0) for r in conn.execute(sql, part)})
    except (sqlite3.Error, ValueError):
        logger.debug("[Photos] picture edges could not be read", exc_info=True)
    finally:
        conn.close()
    return out


def readable(principal: Any) -> Callable[[str], bool]:
    """Whether the person may open a path, decided without touching the disk (the index's rule)."""
    return _engine()._post_rbac_checker(principal)


def iso(ts: float | None) -> str | None:
    """The index keeps the capture time as the clock on the camera read as UTC: shown as it was."""
    if ts is None:
        return None
    return datetime.datetime.fromtimestamp(float(ts), tz=datetime.UTC).replace(tzinfo=None).isoformat()


def _loads(raw: str | None, default: Any) -> Any:
    try:
        value = json.loads(raw or "")
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


def _place(row: sqlite3.Row) -> dict[str, Any] | None:
    label = (row["location_label"] or "").strip()
    lat, lon = row["gps_lat"], row["gps_lon"]
    if not label and lat is None:
        return None
    parts = [p.strip() for p in label.split(",") if p.strip()]
    return {
        "name": parts[0] if parts else "",
        "label": label,
        "country": parts[-1] if len(parts) > 1 else "",
        "lat": lat,
        "lon": lon,
    }


def hamming(a: str, b: str) -> int:
    try:
        return (int(a, 16) ^ int(b, 16)).bit_count()
    except ValueError:
        return 64


_PHOTO_SQL = """
SELECT f.file_id, f.canonical_path, f.file_name, f.size_bytes, f.mtime_ns, f.sha256_hash,
       p.width, p.height, p.taken_at, p.gps_lat, p.gps_lon, p.location_label, p.phash_hex,
       p.dominant_hex, p.palette_json, p.scene_tags_json, p.caption_text, p.ocr_text,
       p.camera_make, p.camera_model
FROM indexed_files f JOIN photo_assets p ON p.file_id = f.file_id
WHERE {where} AND f.parse_status = 'ok' AND {{rbac}}
"""


def _same(row: sqlite3.Row, principal: Any) -> tuple[list[str], int]:
    """Paths kept twice (same content, or the same perceptual hash) and how many look alike."""
    me, phash = row["canonical_path"], row["phash_hex"] or ""
    dup_rows = _query(
        _PHOTO_SQL.format(where="(f.sha256_hash = ? AND f.size_bytes = ?) AND f.canonical_path != ?"),
        [row["sha256_hash"], row["size_bytes"], me],
        principal,
    )
    dups = {r["canonical_path"] for r in dup_rows}
    similar = 0
    if phash:
        sql = "SELECT f.canonical_path, p.phash_hex FROM indexed_files f JOIN photo_assets p ON p.file_id = f.file_id "
        sql += "WHERE p.phash_hex != '' AND f.canonical_path != ? AND {rbac}"
        for r in _query(sql, [me], principal):
            d = hamming(phash, r["phash_hex"])
            if d == 0:
                dups.add(r["canonical_path"])
            elif d <= SIMILAR_BITS:
                similar += 1
    return sorted(dups)[:MAX_LISTED], similar


def insights(path: str, principal: Any) -> dict[str, Any] | None:
    """What the index knows about one photo; None when it hasn't indexed it."""
    candidates = list(dict.fromkeys([path, os.path.realpath(path)]))
    where = "f.canonical_path IN (" + ",".join("?" for _ in candidates) + ")"
    rows = _query(_PHOTO_SQL.format(where=where), candidates, principal)
    if not rows:
        return None
    row = rows[0]
    duplicates, similar = _same(row, principal)
    tags = [t for t in _loads(row["scene_tags_json"], []) if isinstance(t, str)]
    camera = " ".join(x for x in (row["camera_make"], row["camera_model"]) if x).strip()
    return {
        "indexed": True,
        "path": row["canonical_path"],
        "caption": row["caption_text"] or "",
        "tags": tags,
        "ocr_text": row["ocr_text"] or "",
        "place": _place(row),
        "taken_at": iso(row["taken_at"]),
        "camera": camera,
        "width": row["width"],
        "height": row["height"],
        "similar_count": similar,
        "duplicate_of": duplicates,
        "palette": [c for c in _loads(row["palette_json"], []) if isinstance(c, str)],
        "dominant": row["dominant_hex"] or "",
    }


def folder_rows(folder: str, recursive: bool, principal: Any) -> list[dict[str, Any]]:
    """The indexed photos in a folder (and below it when `recursive`): path, name, size, taken_at
    (epoch, None when the photo has no date), mtime, width, height, phash."""
    folder = folder.rstrip("/") or "/"
    if recursive:
        pattern = folder.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
        where, params = "f.canonical_path LIKE ? ESCAPE '\\'", [pattern]
    else:
        where, params = "f.parent_dir = ?", [folder]
    out = []
    for r in _query(_PHOTO_SQL.format(where=where), params, principal):
        out.append(
            {
                "path": r["canonical_path"],
                "name": r["file_name"],
                "size": int(r["size_bytes"] or 0),
                "taken_at": r["taken_at"],
                "mtime": (r["mtime_ns"] or 0) / 1e9,
                "width": int(r["width"] or 0),
                "height": int(r["height"] or 0),
                "phash": r["phash_hex"] or "",
                "sha": f"{r['sha256_hash']}:{r['size_bytes']}",
            }
        )
    return out
