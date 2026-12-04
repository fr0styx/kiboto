"""Where chunked uploads keep their parts (NARC-9): each upload's staging folder and temporary
file are noted here, in the data folder, so that what an update, a crash or a closed laptop
leaves behind in a share is found and removed, without walking any share.

An entry whose upload is kept in data/uploads.db stays while that upload heard from its page in
the last 72 hours (ADR 0023: uploads carry on after a restart); its parts go once it is older,
and the upload is forgotten with them. An entry with no kept upload goes when it was made before
this process started or is older than 72 hours. A disk that is asleep is left alone until it is
awake.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
from typing import Any

from backend import legacy_names
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json

INDEX = os.path.join(DATA_DIR, "upload_staging.json")
TTL_S = 72 * 3600
SWEEP_EVERY_S = 3600
PROCESS_START = time.time()
_last_sweep = [0.0]


def _load() -> dict[str, Any]:
    data = read_json(INDEX, {}) or {}
    return data if isinstance(data, dict) else {}


def note(upload_id: str, paths: list[str], now: float | None = None) -> None:
    """Remembers an upload's staging folder and temporary file until it ends."""
    with locked_json(INDEX):
        data = _load()
        data[upload_id] = {"paths": [p for p in paths if p], "at": time.time() if now is None else now}
        atomic_write_json(INDEX, data)


def forget(upload_id: str) -> None:
    with locked_json(INDEX):
        data = _load()
        if data.pop(upload_id, None) is not None:
            atomic_write_json(INDEX, data)


def _asleep(path: str) -> bool:
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(os.path.dirname(path)))
    except (ImportError, OSError, ValueError):
        return False


def _remove(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.lexists(path):
        os.unlink(path)


def _touched(upload_id: str) -> float | None:
    """When the kept upload last heard from its page; None when it isn't kept (or can't be read)."""
    try:
        from backend.services import upload_sessions

        return upload_sessions.touched_at(upload_id)
    except (ImportError, OSError, sqlite3.Error) as e:
        logger.warning("[Uploads] Could not read the upload database: %s", e)
        return None


def _still_going(upload_id: str, at: float, now: float) -> bool:
    touched = _touched(upload_id)
    if touched is not None:
        return now - touched < TTL_S
    return at >= PROCESS_START and now - at < TTL_S


def _forget_session(upload_id: str) -> None:
    """The upload's parts are gone: so are its record and its quota hold."""
    try:
        from backend.services import upload_sessions, user_spaces

        session = upload_sessions.get(upload_id, with_name=False)
        if session is None:
            return
        upload_sessions.drop(upload_id)
        user_spaces.release_upload(str(session.get("created_by") or ""), upload_id)
    except (ImportError, OSError, sqlite3.Error) as e:
        logger.warning("[Uploads] Could not forget upload %s: %s", upload_id, e)


def sweep(now: float | None = None, force: bool = False) -> list[str]:
    """Removes the parts of uploads that can't finish any more; returns their upload ids."""
    now = time.time() if now is None else now
    if not force and now - _last_sweep[0] < SWEEP_EVERY_S:
        return []
    _last_sweep[0] = now
    gone = []
    with locked_json(INDEX):
        data = _load()
        for upload_id, entry in list(data.items()):
            if _still_going(upload_id, float(entry.get("at") or 0), now):
                continue
            paths = [
                str(p)
                for p in entry.get("paths") or []
                if any(m in os.path.basename(str(p)) for m in (".kiboto_", legacy_names.OLD_UPLOAD_INFIX))
            ]
            if any(_asleep(p) for p in paths):
                continue  # next time, once the disk is awake
            try:
                for p in paths:
                    _remove(p)
            except OSError as e:
                logger.warning("[Uploads] Could not remove what upload %s left: %s", upload_id, e)
                continue
            data.pop(upload_id, None)
            _forget_session(upload_id)
            gone.append(upload_id)
        if gone:
            atomic_write_json(INDEX, data)
    if gone:
        logger.info("[Uploads] Removed what %d unfinished upload(s) left in shares", len(gone))
    return gone
