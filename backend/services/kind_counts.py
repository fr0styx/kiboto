"""How many photos, videos and documents a person may open, for the kind tiles of Files' Home on a
phone (filescv-f, the board FilesPhone).

Counted in Kib's index only, the same answer a search of everywhere for that kind gives: no folder
is read and no drive wakes. The rights are the search's (indexed_path_checker on the stored paths),
and what a search leaves out is left out here too: hidden files and folders, app folders, cloud
folders. A number is never made up: there is no count (None, not 0) while no index is open, while
Kib reads no folder, or until every folder Kib reads has been read through once (its rollup in
folder_manifests is written at the end of a full pass; an empty folder, which has nothing to roll up,
is marked in folders_read_empty instead). Kept a minute per person.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger

KINDS = ("photo", "video", "document")
KEEP_SECS = 60.0
KEEP_PEOPLE = 64
_KEPT: dict[tuple, tuple[float, dict[str, int | None]]] = {}
_LOCK = threading.Lock()


def _nothing() -> dict[str, int | None]:
    return dict.fromkeys(KINDS)


def _open_index() -> tuple[Any, Any]:
    """Kib's engine and a read-only connection to its index when one is open already; (None, None)
    otherwise (never starts one)."""
    try:
        from backend.services import rag_engine

        engine = rag_engine._RAG_ENGINE
        if engine is None or not os.path.exists(engine.db_path):
            return None, None
        return engine, engine._get_conn(readonly=True)
    except (sqlite3.Error, OSError, AttributeError):
        logger.debug("[Files] the index could not be opened for the kind counts", exc_info=True)
        return None, None


def folders_read(cfg: dict[str, Any]) -> list[str]:
    """The folders Kib reads, none of those it was told to forget."""
    gone = {os.path.normpath(p) for p in cfg.get("excluded_paths") or [] if p}
    return sorted({os.path.normpath(p) for p in cfg.get("watched_paths") or [] if p} - gone)


def _read_empty(conn: Any, folder: str) -> bool:
    """Whether a full pass found the folder empty (rag_engine_manifests.note_folder_read)."""
    from backend import db_crypto

    try:
        row = conn.execute("SELECT 1 FROM folders_read_empty WHERE folder_path = ? LIMIT 1", (folder,)).fetchone()
    except db_crypto.errors():  # an index from before the mark: its table comes at the engine's next start
        return False
    return row is not None


def _all_read(conn: Any, folders: list[str]) -> bool:
    """Whether every folder Kib reads was read through once (its rollup exists, or it was empty)."""
    for folder in folders:
        rolled = conn.execute("SELECT 1 FROM folder_manifests WHERE folder_path = ? LIMIT 1", (folder,)).fetchone()
        if rolled is None and not _read_empty(conn, folder):
            return False
    return True


def _ext_kinds() -> dict[str, str]:
    from backend.services.storage_analyzer import KINDS as EXTS

    return {f".{ext}": kind for kind, exts in EXTS.items() if kind in KINDS for ext in exts}


def _shown(folder: str, roots: list[str]) -> bool:
    """Below a place a search of everywhere starts from, not in a hidden, app or cloud folder."""
    from backend.fsutil import is_protected
    from backend.services.remote_guard import under_remotes

    if is_protected(folder) or under_remotes(folder):
        return False
    for root in roots:
        base = root.rstrip("/") or "/"
        if folder == base or folder.startswith(base.rstrip("/") + "/"):
            rest = folder[len(base) :].strip("/")
            return not any(part.startswith(".") for part in rest.split("/") if part)
    return False


def count(conn: Any, roots: list[str], readable: Callable[[str], bool]) -> dict[str, int | None]:
    """Each kind's files under `roots` that `readable` lets through, one folder at a time: the
    rights are a folder's, checked on a file of it."""
    kinds = _ext_kinds()
    marks = ",".join("?" * len(kinds))
    rows = conn.execute(
        "SELECT parent_dir, lower(file_ext), COUNT(*), MIN(file_name) FROM indexed_files "
        f"WHERE lower(file_ext) IN ({marks}) AND substr(file_name, 1, 1) != '.' "
        "GROUP BY parent_dir, lower(file_ext)",
        sorted(kinds),
    ).fetchall()
    out: dict[str, int | None] = dict.fromkeys(KINDS, 0)
    for folder, ext, n, name in rows:
        folder = str(folder or "")
        if not _shown(folder, roots) or not readable(os.path.join(folder, str(name or ""))):
            continue
        kind = kinds[ext]
        out[kind] = int(out[kind] or 0) + int(n or 0)
    return out


def for_person(principal: Any, roots: list[str]) -> dict[str, int | None]:
    """The counts for this person (see the module's note), kept a minute."""
    from backend.services import private_pass
    from backend.services.path_access import indexed_path_checker, token_folders

    # a key limited to some folders counts only those: it never shares its owner's numbers; nor does
    # an API key or another session share the numbers of a session that opened someone's private
    # folder with its password (A11-SEC-8)
    folders = tuple(sorted(token_folders(principal) or []))
    key = (
        str(getattr(principal, "username", "") or "").lower(),
        str(getattr(principal, "role_id", "")),
        folders,
        tuple(roots),
        not private_pass.session_of(principal),
        tuple(sorted(private_pass.open_owners(principal))),
    )
    now = time.monotonic()
    with _LOCK:
        hit = _KEPT.get(key)
    if hit and now - hit[0] < KEEP_SECS:
        return dict(hit[1])
    engine, conn = _open_index()
    if conn is None:
        return _nothing()
    try:
        folders = folders_read(engine.get_config())
        ready = bool(folders) and _all_read(conn, folders)
        got = count(conn, roots, indexed_path_checker(principal)) if ready else _nothing()
    except sqlite3.Error:
        logger.debug("[Files] the kind counts could not be read", exc_info=True)
        return _nothing()
    finally:
        conn.close()
    with _LOCK:
        if len(_KEPT) >= KEEP_PEOPLE:
            _KEPT.pop(next(iter(_KEPT)))
        _KEPT[key] = (now, got)
    return dict(got)
