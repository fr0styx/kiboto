"""People in photos for the Photos app: faces grouped by person, on the NAS only, OFF by default.

An administrator turns it on (data/photo_faces.json). Nothing is grouped until a face model is
on the NAS: none ships in the image; the administrator's one-time download (face_fetch.py) brings
YuNet and SFace, checked against fixed fingerprints and run in a process of its own that the
worker starts (OpenCV never loads into the web process). With one, the index's stored thumbnails
are read (never a drive, never sent anywhere), each face's vector is kept in the index (encrypted
with it when the install has a data key) and faces close enough are put together as one person.

- Kids' photos (those a kid account owns, and those in a kid's home folder) are never read
  unless an administrator allows it for that kid; taking the allowance back forgets their faces.
- Names belong to the household: one name per person for everyone on this NAS. Naming a person
  with a name another person has puts the two together.
- A person sees only people in photos they may open, counted over those photos.
- Forget everything deletes every face, person and name and turns the feature off; asked, it also
  deletes the downloaded model. Turning the feature off keeps the model. Forgetting (everything, or
  a kid's faces) moves a generation number on first: a batch read before it stores nothing.
- Nothing is loaded while no photo waits: a cheap look at the index comes first, so opening People
  with everything read never checks the model's files or starts its reader.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import sqlite3
import struct
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import config, db_crypto
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import face_fetch, face_model, photo_index, rag_schema

BATCH = 16
PAUSE = 0.5  # seconds between batches, so the index stays free for searches
BUSY_PAUSE_S = 30.0  # how long reading waits while the NAS is busy before it looks again (A11-PERF-7)
MIN_FACES = 2  # a person shows once this many faces are theirs
MAX_NAME = 60
MAX_PEOPLE = 500
_RUN: dict[str, threading.Thread] = {}
_RUN_LOCK = threading.Lock()
# Jobs' Pause (jobscv-b): the reading ends the batch it is in, lets its reader go and waits; what it
# read stays, and Resume goes on with the photos not read yet
HELD = threading.Event()
HELD_LOOK_S = 5.0


def hold(on: bool) -> bool:
    """Pause (`on`) or Resume the reading of faces; False when nothing reads faces now."""
    if not running():
        return False
    if on:
        HELD.set()
    else:
        HELD.clear()
    return True


def _file() -> str:
    return os.path.join(config.DATA_DIR, "photo_faces.json")


def _raw() -> dict[str, Any]:
    data = read_json(_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def settings(data: dict[str, Any] | None = None) -> dict[str, Any]:
    data = _raw() if data is None else data
    kids = data.get("kids_allowed")
    return {
        "enabled": bool(data.get("enabled")),
        "kids_allowed": sorted({str(k).lower() for k in kids if k}) if isinstance(kids, list) else [],
    }


def generation(data: dict[str, Any] | None = None) -> int:
    """Moves on each time faces are forgotten, so a batch read before that stores nothing."""
    gen = (_raw() if data is None else data).get("gen")
    return gen if isinstance(gen, int) else 0


def _allowed_ids(data: dict[str, Any] | None = None) -> dict[str, str]:
    """The account each allowed kid's name stood for when it was allowed."""
    ids = (_raw() if data is None else data).get("kids_allowed_ids")
    return {str(k): str(v) for k, v in ids.items()} if isinstance(ids, dict) else {}


def _save(cfg: dict[str, Any], forgets: bool = False, ids: dict[str, str] | None = None) -> None:
    """Writes the settings, keeping the generation (moved on when `forgets`) and the accounts the
    allowed names stand for (`ids` when the list changes)."""
    with locked_json(_file()):
        data = _raw()
        gen = generation(data) + int(forgets)
        kept = _allowed_ids(data) if ids is None else ids
        allowed = list(cfg["kids_allowed"])
        atomic_write_json(
            _file(),
            {
                "enabled": bool(cfg["enabled"]),
                "kids_allowed": allowed,
                "kids_allowed_ids": {k: v for k, v in kept.items() if k in allowed},
                "gen": gen,
            },
        )


def kids() -> list[dict[str, str]]:
    """The kid accounts: username, account id and home folder."""
    from backend.users_db import list_users

    return [
        {
            "username": str(u["username"]).lower(),
            "id": str(u.get("id") or ""),
            "home": str(u.get("home_directory") or "").rstrip("/"),
        }
        for u in list_users()
        if u.get("role_id") == "kid"
    ]


def blocked_kids(cfg: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """The kids whose photos are not read: all but those allowed, and an allowed name now worn by
    another account (a new kid given an old name) is not allowed."""
    allowed = set((cfg or settings())["kids_allowed"])
    ids = _allowed_ids()
    out = []
    for k in kids():
        own = k.get("id", "")
        if k["username"] not in allowed or ids.get(k["username"], own) != own:
            out.append(k)
    return out


def _forget_blocked(cfg: dict[str, Any]) -> None:
    """Faces read from the photos of a kid who is not allowed (an account that became a kid, an
    allowed name taken over) are forgotten: one cheap look at the index when there are none."""
    blocked = blocked_kids(cfg)
    conn = photo_index._conn(_engine()) if blocked else None
    if conn is None:
        return
    sql, params = _kid_clause(blocked)
    try:
        found = (
            conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'photo_faces'").fetchone()
            and conn.execute(  # no face was ever read here: no table
                "SELECT 1 FROM photo_faces WHERE file_id IN "
                f"(SELECT f.file_id FROM indexed_files f WHERE NOT ({sql})) LIMIT 1",
                params,
            ).fetchone()
        )
    except (sqlite3.Error, ValueError):
        logger.debug("[Photos] could not ask the index for faces of kids", exc_info=True)
        found = None
    finally:
        conn.close()
    if found:
        forget_kids(blocked)


def _engine() -> Any:
    return photo_index._engine()


def _write(fn: Any) -> Any:
    """Runs fn(conn) on a writable index connection with the face tables in place."""
    engine = _engine()
    with engine._write_lock:
        conn = engine._get_conn()
        try:
            conn.executescript(rag_schema.FACES)
            out = fn(conn)
            conn.commit()
            return out
        finally:
            conn.close()


def _kid_clause(blocked: list[dict[str, str]]) -> tuple[str, list[Any]]:
    """SQL (on indexed_files f) that leaves out the photos of these kids."""
    if not blocked:
        return "1=1", []
    parts = [f"f.owner_username NOT IN ({','.join('?' for _ in blocked)})"]
    params: list[Any] = [k["username"] for k in blocked]
    for k in blocked:
        if k["home"]:
            parts.append("f.canonical_path NOT LIKE ? ESCAPE '\\'")
            params.append(k["home"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%")
    return " AND ".join(parts), params


_PENDING = """FROM photo_assets p JOIN indexed_files f ON f.file_id = p.file_id
LEFT JOIN photo_face_scans s ON s.file_id = p.file_id AND s.model = ?
WHERE s.file_id IS NULL AND f.parse_status = 'ok' AND p.thumb_webp IS NOT NULL AND {kids}"""
_NEVER_READ = """SELECT 1 FROM photo_assets p JOIN indexed_files f ON f.file_id = p.file_id
WHERE f.parse_status = 'ok' AND p.thumb_webp IS NOT NULL AND {kids} LIMIT 1"""


def pack(vec: list[float]) -> bytes:
    return struct.pack(f"<{len(vec)}f", *vec)


def unpack(blob: bytes | None) -> list[float]:
    if not blob:
        return []
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _norm(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / n for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    if not a or len(a) != len(b):
        return -1.0
    return sum(x * y for x, y in zip(_norm(a), _norm(b), strict=True))


STRIKES = 2  # a picture that stops the reader this many times counts as unreadable
READER_RETRIES = 3  # reader stops in a row, without a photo kept, before the worker waits for the next start
_STRIKES: dict[int, int] = {}  # file id: how often its picture stopped the reader (this run of the worker)


def _read_rows(model: Any, rows: list[Any], strikes: dict[int, int]) -> tuple[list[tuple[int, list[Any]]], Any]:
    """The faces of each photo, until the reader stops: (what was read, the ReaderGone or None).
    A picture the reader turns down (ValueError, or an answer without faces) counts as read with
    no faces; a stopped reader leaves the rest of the batch unread (R5-SECSTORE-2)."""
    found: list[tuple[int, list[Any]]] = []
    for r in rows:
        fid = int(r["file_id"])
        try:
            found.append((fid, list(model.faces(bytes(r["thumb_webp"])))))
        except face_model.ReaderGone as gone:
            strikes[fid] = strikes.get(fid, 0) + 1
            if strikes[fid] >= STRIKES:
                logger.info("[Photos] photo %s stopped the face reader %d times; it is left out", fid, strikes[fid])
                found.append((fid, []))
            return found, gone
        except (ValueError, OSError, RuntimeError):
            logger.info("[Photos] the face model could not read photo %s", fid, exc_info=True)
            found.append((fid, []))
    return found, None


def _pending_rows(sql: str, params: list[Any]) -> list[Any]:
    """The photos a batch reads, asked on a read-only connection outside the index's write lock (the
    indexer waited behind it, A11-PERF-7); through the write lock only when that is not possible
    (no face was read yet here: the tables are made there)."""
    conn = photo_index._conn(_engine())
    if conn is not None:
        try:
            return conn.execute(sql, params).fetchall()
        except (*db_crypto.errors(), ValueError):  # the stdlib's or SQLCipher's (no face table yet)
            logger.debug("[Photos] photos to read asked through the write lock", exc_info=True)
        finally:
            conn.close()
    return _write(lambda c: c.execute(sql, params).fetchall())


def run_batch(model: Any, limit: int = BATCH, walk: dict[str, Any] | None = None) -> int:
    """Reads faces from up to `limit` photos not read yet; returns how many photos were read. When
    the model's reader stops, what was read is kept and face_model.ReaderGone is raised.

    `walk` (the worker's pass): the batch goes on below the oldest photo of the batch before, so a
    pass reads the library once instead of passing every photo read so far again for each batch,
    and people are tidied (_tidy) on its first batch only (A11-PERF-7)."""
    data = _raw()
    cfg, gen = settings(data), generation(data)
    if not cfg["enabled"] or model is None:
        return 0
    kid_sql, kid_params = _kid_clause(blocked_kids(cfg))
    after = walk.get("after") if walk is not None else None
    below = " AND f.mtime_ns <= ?" if after is not None else ""
    sql = "SELECT p.file_id, p.thumb_webp, f.mtime_ns " + _PENDING.format(kids=kid_sql) + below
    sql += " ORDER BY f.mtime_ns DESC LIMIT ?"
    rows = _pending_rows(sql, [model.name, *kid_params, *([after] if after is not None else []), int(limit)])
    if not rows:
        return 0
    found, gone = _read_rows(model, rows, _STRIKES)
    tidy = walk is None or not walk.get("tidied")

    def store(conn: Any) -> int:
        now_data = _raw()  # read again under the write lock: forgetting meanwhile drops this batch
        if not settings(now_data)["enabled"] or generation(now_data) != gen:
            return 0
        now = time.time()
        first: int | None = None
        for fid, faces in found:
            conn.execute(
                "INSERT OR REPLACE INTO photo_face_scans (file_id, model, scanned_at) VALUES (?, ?, ?)",
                (fid, model.name, now),
            )
            for f in faces:
                cur = conn.execute(
                    "INSERT INTO photo_faces (file_id, model, box_json, score, vec) VALUES (?, ?, ?, ?, ?)",
                    (fid, model.name, json.dumps([round(float(x), 4) for x in f.box]), float(f.score), pack(f.vector)),
                )
                first = cur.lastrowid if first is None else first
        if first is not None:
            group(conn, model, first, tidy=tidy)
            if walk is not None:
                walk["tidied"] = True
        return len(found)

    stored = _write(store) if found else 0
    if gone is not None:
        gone.stored = stored
        raise gone
    if walk is not None:
        walk["after"] = int(rows[-1]["mtime_ns"] or 0)  # the batch was read whole: on below it
    return len(found)


def group(conn: Any, model: Any, since: int = 0, tidy: bool = True) -> int:
    """Puts each face without a person (face ids from `since`: the batch just stored) with the
    closest person, or starts a new one. A face no person fits once MAX_PEOPLE exist stays loose
    and is not compared again by later batches (they pass their own first id), so the write lock
    is never held over a growing pile of them. Centres are normalised once per call. People left
    without faces (their photos gone) go first (`tidy`: once per pass of the worker), so they never
    hold places under MAX_PEOPLE."""
    if tidy:
        _tidy(conn)
    people = {
        int(r["person_id"]): [unpack(r["centroid"]), int(r["faces"])]
        for r in conn.execute("SELECT person_id, centroid, faces FROM photo_face_people")
    }
    unit = {pid: _norm(centre) for pid, (centre, _n) in people.items()}
    loose = conn.execute(
        "SELECT face_id, vec FROM photo_faces WHERE person_id IS NULL AND model = ? AND face_id >= ?",
        (model.name, int(since)),
    )
    placed, changed = 0, set()
    for face in loose.fetchall():
        vec = _norm(unpack(face["vec"]))
        best, best_sim = None, float(model.threshold)
        for pid, centre in unit.items():
            sim = sum(x * y for x, y in zip(vec, centre, strict=True)) if len(centre) == len(vec) else -1.0
            if sim >= best_sim:
                best, best_sim = pid, sim
        if best is None:
            if len(people) >= MAX_PEOPLE:
                continue
            cur = conn.execute(
                "INSERT INTO photo_face_people (centroid, faces, updated_at) VALUES (?, 0, ?)", (pack(vec), time.time())
            )
            best = int(cur.lastrowid)
            people[best] = [vec, 0]
        centre, n = people[best]
        people[best] = [[(c * n + v) / (n + 1) for c, v in zip(centre, vec, strict=True)], n + 1]
        unit[best] = _norm(people[best][0])
        changed.add(best)
        conn.execute("UPDATE photo_faces SET person_id = ? WHERE face_id = ?", (best, face["face_id"]))
        placed += 1
    for pid in changed:
        centre, n = people[pid]
        conn.execute("UPDATE photo_face_people SET centroid = ?, faces = ? WHERE person_id = ?", (pack(centre), n, pid))
    return placed


def pending(name: str | None, cfg: dict[str, Any] | None = None) -> bool:
    """Whether any photo waits for model `name` to read its faces: one cheap read of the index,
    so nothing is loaded or checked when everything is read (and no drive is touched)."""
    if not name:
        return False
    conn = photo_index._conn(_engine())
    if conn is None:
        return False
    kid_sql, kid_params = _kid_clause(blocked_kids(cfg))
    sql, params = "SELECT 1 " + _PENDING.format(kids=kid_sql) + " LIMIT 1", [name, *kid_params]
    try:
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'photo_face_scans'"
        ).fetchone():
            sql, params = _NEVER_READ.format(kids=kid_sql), kid_params  # no face was ever read here
        return conn.execute(sql, params).fetchone() is not None
    except (sqlite3.Error, ValueError):  # an index opened with SQLCipher raises its own kinds too
        logger.debug("[Photos] could not ask the index for photos to read", exc_info=True)
        return False
    finally:
        conn.close()


def _reader_name() -> str | None:
    current = face_model.current()
    return current.name if current is not None else face_fetch.model_name()


def _idle() -> bool:
    """Whether the NAS has room for face reading now (vision_queue.system_idle: the load, the
    chat, the GPU queue and the processor's heat), as for the other background picture work."""
    from backend.services import vision_queue

    return vision_queue.system_idle()


def _worker(key: str) -> None:
    _STRIKES.clear()
    stops = 0
    walk: dict[str, Any] = {"after": None, "tidied": False}
    try:
        while settings()["enabled"]:
            if HELD.is_set():
                face_fetch.unload()  # its memory is free while it waits; loaded again on Resume
                time.sleep(HELD_LOOK_S)
                continue
            if not _idle():  # a busy NAS goes first: reading waits (A11-PERF-7)
                time.sleep(BUSY_PAUSE_S)
                continue
            if not pending(_reader_name()):
                break  # everything is read: the model is not loaded (its files hashed, OpenCV started) for nothing
            model = face_model.current() or face_fetch.load()
            if model is None:
                break
            try:
                read = run_batch(model, walk=walk)
            except face_model.ReaderGone as gone:
                # the reader stopped: it is loaded again (with a pause), the photos not read wait
                face_fetch.unload()
                stops = 0 if gone.stored else stops + 1
                if stops > READER_RETRIES:
                    logger.warning(
                        "[Photos] the face reader keeps stopping (%s); reading waits for the next start", gone
                    )
                    break
                time.sleep(PAUSE * 4**stops)
                continue
            if read == 0:
                if walk["after"] is None or walk.get("again"):
                    break
                # once more from the newest: photos added while this pass read (once: a batch of
                # photos that can't be read reads nothing either, and the pass ends as before)
                walk.update(after=None, again=True)
                continue
            walk["again"] = False
            stops = 0
            time.sleep(PAUSE)
    except (OSError, RuntimeError, ValueError):
        logger.warning("[Photos] reading faces stopped", exc_info=True)
    finally:
        face_fetch.unload()  # the reader process ends; the next run checks the files again
        HELD.clear()  # a pause holds this run, not the next one
        with _RUN_LOCK:
            _RUN.pop(key, None)


def start() -> bool:
    """Reads the photos not read yet, in the background, when it is on, a model is here (one
    downloaded is loaded by the worker, never here) and a photo waits."""
    cfg = settings()
    if not cfg["enabled"]:
        return False
    _forget_blocked(cfg)
    if not pending(_reader_name()):
        return False
    with _RUN_LOCK:
        if "faces" in _RUN:
            return False
        t = threading.Thread(target=_worker, args=("faces",), name="photo-faces", daemon=True)
        _RUN["faces"] = t
    t.start()
    return True


def running() -> bool:
    with _RUN_LOCK:
        return "faces" in _RUN


def save_settings(enabled: bool | None, kids_allowed: list[str] | None) -> dict[str, Any]:
    """An administrator's change; a kid taken off the allowed list has their faces forgotten."""
    cfg = settings()
    known = {k["username"] for k in kids()}
    dropped: list[dict[str, str]] = []
    if kids_allowed is not None:
        wanted = sorted({str(k).lower() for k in kids_allowed if str(k).lower() in known})
        dropped = [k for k in kids() if k["username"] in set(cfg["kids_allowed"]) - set(wanted)]
        cfg["kids_allowed"] = wanted
        ids = {k["username"]: k.get("id", "") for k in kids() if k["username"] in wanted}
    else:
        ids = None
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    _save(cfg, ids=ids)
    if dropped:
        forget_kids(dropped)
    if cfg["enabled"]:
        start()
    return cfg


def forget_kids(dropped: list[dict[str, str]]) -> None:
    """These kids' faces are forgotten; the generation moves on first, so a batch being read now
    stores none of them."""
    _save(settings(), forgets=True)
    sql, params = _kid_clause(dropped)
    where = f"file_id IN (SELECT f.file_id FROM indexed_files f WHERE NOT ({sql}))"

    def drop(conn: Any) -> None:
        conn.execute(f"DELETE FROM photo_faces WHERE {where}", params)
        conn.execute(f"DELETE FROM photo_face_scans WHERE {where}", params)
        _tidy(conn)

    _write(drop)


def _tidy(conn: Any) -> None:
    """People without faces go; the others get their face count again."""
    conn.execute(
        "DELETE FROM photo_face_people WHERE person_id NOT IN (SELECT DISTINCT person_id FROM photo_faces "
        "WHERE person_id IS NOT NULL)"
    )
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'photo_face_birthdays'").fetchone():
        # a person who is gone takes their birthday along
        conn.execute(
            "DELETE FROM photo_face_birthdays WHERE person_id NOT IN (SELECT person_id FROM photo_face_people)"
        )
    conn.execute(
        "UPDATE photo_face_people SET faces = (SELECT COUNT(*) FROM photo_faces pf "
        "WHERE pf.person_id = photo_face_people.person_id)"
    )


def fetch_model() -> bool:
    """An administrator's one-time download of the face model; reading starts when it is here."""
    return face_fetch.start(on_ready=start)


def forget_all(delete_model: bool = False) -> None:
    """Every face, person and name is deleted, and the feature is turned off; with `delete_model`
    the downloaded face model goes too."""

    def drop(conn: Any) -> None:
        for table in ("photo_faces", "photo_face_scans", "photo_face_people", "photo_face_birthdays"):
            conn.execute(f"DELETE FROM {table}")

    _save({**settings(), "enabled": False}, forgets=True)  # first: a batch being read now stores nothing
    if os.path.exists(_engine().db_path):
        _write(drop)
    if delete_model:
        face_fetch.delete_files()


_SEEN_SQL = """
SELECT pf.person_id, pf.file_id, pf.box_json, f.canonical_path, (p.thumb_webp IS NOT NULL) AS has_thumb,
       pp.name, pp.hidden
FROM photo_faces pf
JOIN indexed_files f ON f.file_id = pf.file_id
JOIN photo_assets p ON p.file_id = pf.file_id
JOIN photo_face_people pp ON pp.person_id = pf.person_id
WHERE f.parse_status = 'ok' AND {rbac}
ORDER BY f.mtime_ns DESC
"""


def _has_tables() -> bool:
    """Whether faces were ever read here (the tables exist), asked without writing to the index."""
    conn = photo_index._conn(_engine())
    if conn is None:
        return False
    try:
        found = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'photo_face_people'")
        return found.fetchone() is not None
    finally:
        conn.close()


def people(principal: Any, hidden: bool = False) -> list[dict[str, Any]]:
    """The people in photos this person may open: name, how many of those photos, a face to show."""
    if not _has_tables():
        return []
    by: dict[int, dict[str, Any]] = {}
    paths: dict[str, int] = {}
    for r in photo_index._query(_SEEN_SQL, [], principal):
        if bool(r["hidden"]) != hidden:
            continue
        pid = int(r["person_id"])
        entry = by.setdefault(pid, {"person_id": pid, "name": r["name"] or "", "files": set(), "faces": 0})
        entry["faces"] += 1
        entry["files"].add(int(r["file_id"]))
        paths[r["canonical_path"]] = int(r["file_id"])
        if "cover" not in entry and r["has_thumb"]:
            box = json.loads(r["box_json"] or "[]")
            entry["cover"] = {"file_id": int(r["file_id"]), "box": box if len(box) == 4 else None}
    born = birthdays()
    shots = _shots(principal, paths)
    out = []
    for e in by.values():
        if e["faces"] >= MIN_FACES or e["name"]:
            out.append(
                {
                    "person_id": e["person_id"],
                    "name": e["name"],
                    "count": len({shots.get(f, f) for f in e["files"]}),
                    "cover": e.get("cover"),
                    "birthday": born.get(e["person_id"], ""),
                }
            )
    out.sort(key=lambda p: (not p["name"], -p["count"], p["name"].lower()))
    return out


def _shots(principal: Any, paths: dict[str, int]) -> dict[int, int]:
    """{RAW file_id: the file_id of the JPEG or HEIC of its shot}: a pair counts as one photo."""
    from backend.services import photo_library

    return {paths[raw]: lead[0] for raw, lead in photo_library.lead_of(principal, paths).items()}


def in_photo(file_id: int, principal: Any) -> list[dict[str, Any]]:
    """The people found in one photo, when this person may open it: each person once, with the box of
    their face in this photo (fractions) and their name ("" while nobody named them). People hidden
    for the household are left out."""
    if not _has_tables():
        return []
    sql = _SEEN_SQL.replace("WHERE f.parse_status", "WHERE pf.file_id = ? AND f.parse_status")
    out: dict[int, dict[str, Any]] = {}
    for r in photo_index._query(sql, [int(file_id)], principal):
        pid = int(r["person_id"])
        if r["hidden"] or pid in out:
            continue
        box = json.loads(r["box_json"] or "[]")
        out[pid] = {"person_id": pid, "name": r["name"] or "", "box": box if len(box) == 4 else None}
    return sorted(out.values(), key=lambda p: (not p["name"], p["name"].lower(), p["person_id"]))


_FILE_SQL = """
SELECT f.file_id, f.canonical_path FROM indexed_files f
WHERE f.canonical_path IN ({marks}) AND f.parse_status = 'ok' AND {{rbac}}
"""


def in_photo_at(path: str, principal: Any) -> tuple[int | None, list[dict[str, Any]]]:
    """(the index's id of the photo at `path`, in_photo() of it) for the Files picture viewer, found
    as this person may open it: (None, []) for a photo the index does not know or they may not open."""
    if not path or not _has_tables():
        return None, []
    candidates = list(dict.fromkeys([path, os.path.realpath(path)]))
    sql = _FILE_SQL.format(marks=",".join("?" for _ in candidates))
    rows = photo_index._query(sql, candidates, principal)
    if not rows:
        return None, []
    file_id = int(rows[0]["file_id"])
    return file_id, in_photo(file_id, principal)


def faces_shown(person_id: int, principal: Any, limit: int = 40) -> list[dict[str, Any]]:
    """The faces of `person_id` in photos this person may open that have a small picture, newest photo
    first, each photo once: {file_id, box} (the face's box in it, fractions). None of a person hidden
    for the household (Contacts' "Use a photo from Photos" picks one)."""
    if not _has_tables():
        return []
    sql = _SEEN_SQL.replace("WHERE f.parse_status", "WHERE pf.person_id = ? AND f.parse_status")
    out: dict[int, dict[str, Any]] = {}
    for r in photo_index._query(sql, [int(person_id)], principal):
        box = json.loads(r["box_json"] or "[]")
        if r["hidden"] or not r["has_thumb"] or len(box) != 4 or int(r["file_id"]) in out:
            continue
        out[int(r["file_id"])] = {"file_id": int(r["file_id"]), "box": box}
        if len(out) >= limit:
            break
    return list(out.values())


def files_of(person_id: int, principal: Any) -> set[int]:
    """The photos this person may open that show `person_id`."""
    if not _has_tables():
        return set()
    sql = _SEEN_SQL.replace("WHERE f.parse_status", "WHERE pf.person_id = ? AND f.parse_status")
    return {int(r["file_id"]) for r in photo_index._query(sql, [int(person_id)], principal)}


def files_and_name(person_id: int, principal: Any) -> tuple[set[int], str]:
    """files_of() and the person's name ("" while nobody named them, or when they are in no photo
    this person may open: a name is only told beside photos that show it)."""
    if not _has_tables():
        return set(), ""
    sql = _SEEN_SQL.replace("WHERE f.parse_status", "WHERE pf.person_id = ? AND f.parse_status")
    rows = photo_index._query(sql, [int(person_id)], principal)
    return {int(r["file_id"]) for r in rows}, (rows[0]["name"] or "") if rows else ""


def name_person(person_id: int, name: str, by: str, may_join: Callable[[int], bool] | None = None) -> dict[str, Any]:
    """Names a person for the household. A name another person has puts the two together, when
    may_join(that person) says the namer may see them; otherwise it is only a rename."""
    name = " ".join((name or "").split())[:MAX_NAME]

    def do(conn: Any) -> dict[str, Any]:
        if not conn.execute("SELECT 1 FROM photo_face_people WHERE person_id = ?", (person_id,)).fetchone():
            raise KeyError(person_id)
        other = None
        if name:
            found = conn.execute(
                "SELECT person_id FROM photo_face_people WHERE lower(name) = lower(?) AND person_id != ? "
                "ORDER BY person_id",
                (name, person_id),
            ).fetchall()
            other = next((r for r in found if may_join is None or may_join(int(r["person_id"]))), None)
        if other is None:
            conn.execute(
                "UPDATE photo_face_people SET name = ?, named_by = ?, updated_at = ? WHERE person_id = ?",
                (name, by, time.time(), person_id),
            )
            return {"person_id": person_id, "name": name, "merged": False}
        keep = int(other["person_id"])
        # the birthday of the one named first stays; the other's comes along when it had none
        conn.execute("UPDATE OR IGNORE photo_face_birthdays SET person_id = ? WHERE person_id = ?", (keep, person_id))
        conn.execute("UPDATE photo_faces SET person_id = ? WHERE person_id = ?", (keep, person_id))
        conn.execute("DELETE FROM photo_face_people WHERE person_id = ?", (person_id,))
        _recentre(conn, keep)
        _tidy(conn)
        return {"person_id": keep, "name": name, "merged": True}

    return _write(do)


def _recentre(conn: Any, person_id: int) -> None:
    vecs = [
        _norm(unpack(r["vec"])) for r in conn.execute("SELECT vec FROM photo_faces WHERE person_id = ?", (person_id,))
    ]
    if vecs:
        centre = [sum(col) / len(vecs) for col in zip(*vecs, strict=True)]
        conn.execute("UPDATE photo_face_people SET centroid = ? WHERE person_id = ?", (pack(centre), person_id))


def hide_person(person_id: int, hidden: bool) -> None:
    def do(conn: Any) -> None:
        cur = conn.execute("UPDATE photo_face_people SET hidden = ? WHERE person_id = ?", (int(hidden), person_id))
        if not cur.rowcount:
            raise KeyError(person_id)

    _write(do)


def birthday_of(text: str | None) -> str:
    """A birthday as it is kept: "YYYY-MM-DD", or "MM-DD" when the year is not known; "" for none.
    ValueError for anything that is not a real day (29 February counts, with or without a year)."""
    text = (text or "").strip()
    if not text:
        return ""
    year = "2000"  # a leap year: "02-29" without a year is a real birthday
    day = text
    if len(text) == 10:
        year, day = text[:4], text[5:]
    if len(day) != 5 or not year.isdigit() or int(year) < 1850:
        raise ValueError("a birthday is YYYY-MM-DD or MM-DD")
    datetime.date.fromisoformat(f"{year}-{day}")  # ValueError when there is no such day
    return text


def birthdays() -> dict[int, str]:
    """{person_id: birthday} for the people whose birthday the household set."""
    conn = photo_index._conn(_engine())
    if conn is None:
        return {}
    try:
        found = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'photo_face_birthdays'")
        if found.fetchone() is None:
            return {}
        return {int(r[0]): str(r[1]) for r in conn.execute("SELECT person_id, birthday FROM photo_face_birthdays")}
    finally:
        conn.close()


def set_birthday(person_id: int, birthday: str) -> dict[str, Any]:
    """Sets (or with "" clears) a person's birthday for the household; KeyError for no such person."""
    day = birthday_of(birthday)

    def do(conn: Any) -> dict[str, Any]:
        row = conn.execute("SELECT name FROM photo_face_people WHERE person_id = ?", (person_id,)).fetchone()
        if row is None:
            raise KeyError(person_id)
        if day:
            conn.execute(
                "INSERT INTO photo_face_birthdays (person_id, birthday) VALUES (?, ?) "
                "ON CONFLICT(person_id) DO UPDATE SET birthday = excluded.birthday",
                (person_id, day),
            )
        else:
            conn.execute("DELETE FROM photo_face_birthdays WHERE person_id = ?", (person_id,))
        return {"person_id": person_id, "name": row["name"] or "", "merged": False, "birthday": day}

    return _write(do)


def _counts() -> dict[str, int]:
    engine = _engine()
    if not os.path.exists(engine.db_path):
        return {"scanned": 0, "faces": 0, "people": 0}

    def count(conn: Any) -> dict[str, int]:
        return {
            "scanned": conn.execute("SELECT COUNT(*) FROM photo_face_scans").fetchone()[0],
            "faces": conn.execute("SELECT COUNT(*) FROM photo_faces").fetchone()[0],
            "people": conn.execute("SELECT COUNT(*) FROM photo_face_people").fetchone()[0],
        }

    return _write(count)


def status(admin: bool) -> dict[str, Any]:
    """Whether people grouping is on, which model reads faces, and how far it got."""
    cfg = settings()
    model = face_model.current()
    out: dict[str, Any] = {
        "enabled": cfg["enabled"],
        "model": model.name if model is not None else face_fetch.model_name(),
        "running": running(),
    }
    if admin:
        out["fetch"] = face_fetch.state()
        out["kids_allowed"] = cfg["kids_allowed"]
        out["kids"] = [k["username"] for k in kids()]
        out.update(_counts() if cfg["enabled"] or model is not None else {"scanned": 0, "faces": 0, "people": 0})
    return out
