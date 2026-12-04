"""Kept copies: what a restore, a rollback or a conversion moved aside instead of deleting (storage
re-audit ST-11).

An app restore keeps what the app's folders held (`<folder>.before-restore-<time>`), a rollback by
copy keeps the share as it was (`<share>.before-rollback-<time>`), making a share snapshot-ready
keeps its old folder (`<share>.before-subvolume-<time>`, `.before-dataset-` on ZFS), and a whole-box restore keeps what an app
had written too early. Each is a full copy on the same pool, and three of them can fill it. They
are listed here (DATA_DIR/kept_copies.json), with their size, counted once in the background right
after they are made, while the pool is awake anyway. A person deletes one from Storage, after a
confirmation; Kiboto never deletes one by itself. An administrator is reminded once a copy is
REMIND_DAYS old, then every REPEAT_DAYS while it stays.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import threading
import time
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

ORIGINS = ("app_restore", "rollback", "subvolume", "box_restore")
REMIND_DAYS = 7
REPEAT_DAYS = 30
_MAX = 200  # rows remembered
# the names Kiboto gives a kept copy, beside the folder or hidden inside it (folder_swap.kept_folder)
NAME = re.compile(r"\.before-(restore|rollback|subvolume|dataset)-\d{8}-\d{6}(-\d+)*$")
ID = re.compile(r"[0-9a-f]{12}")


def _file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "kept_copies.json")


def _rows() -> list[dict[str, Any]]:
    data = read_json(_file(), []) if os.path.exists(_file()) else []
    return (
        [r for r in data if isinstance(r, dict) and ID.fullmatch(str(r.get("id") or ""))]
        if isinstance(data, list)
        else []
    )


def _save(rows: list[dict[str, Any]]) -> None:
    atomic_write_json(_file(), rows[-_MAX:])


def _update(copy_id: str, **fields: Any) -> None:
    try:
        with locked_json(_file()):
            rows = _rows()
            for r in rows:
                if r["id"] == copy_id:
                    r.update(fields)
            _save(rows)
    except OSError:
        logger.warning("[Kept copies] could not note %s", copy_id, exc_info=True)


def note(path: str, origin: str, label: str = "") -> str:
    """A kept copy was made at `path`: listed, and its size counted in the background. Returns its
    id ("" when it could not be noted: the job and the activity log still name the folder). Never
    raises, so the operation that kept it is not undone by the list."""
    if not path or origin not in ORIGINS:
        return ""
    real = os.path.realpath(path)
    row = {
        "id": secrets.token_hex(6),
        "path": real,
        "origin": origin,
        "label": str(label or os.path.basename(real))[:200],
        "made_at": time.time(),
        "size": None,
        "files": None,
    }
    try:
        with locked_json(_file()):
            rows = [r for r in _rows() if r.get("path") != real]
            _save([*rows, row])
    except OSError:
        logger.warning("[Kept copies] could not list %s", real, exc_info=True)
        return ""
    _in_background(_count_now, row["id"], real)
    return str(row["id"])


def _in_background(fn: Any, *args: Any) -> None:
    threading.Thread(target=fn, args=args, daemon=True, name="kept-copies").start()


def count(path: str) -> tuple[int, int]:
    """(bytes, files) under `path`, symbolic links not followed; what can't be read is skipped."""
    total = files = 0
    stack = [path]
    while stack:
        top = stack.pop()
        try:
            with os.scandir(top) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                    else:
                        total += st.st_size
                        files += 1
        except OSError:
            continue
    return total, files


def _count_now(copy_id: str, path: str) -> None:
    size, files = count(path)
    _update(copy_id, size=size, files=files)


def _deletable(path: str) -> str:
    """Why `path` is not a kept copy Kiboto may delete ("" when it is): a folder with a kept copy's
    name, reached without a symbolic link, inside the storage or an apps' folder, and neither
    Kiboto's own data nor a folder that holds it. The list is Kiboto's own file; this is checked
    again anyway, right before anything is removed."""
    from backend import config
    from backend.fsutil import protected_dirs, resolve_within

    if not path or not os.path.isabs(path) or not NAME.search(os.path.basename(path)):
        return "not_a_kept_copy"
    if os.path.islink(path) or not os.path.isdir(path) or os.path.realpath(path) != path:
        return "not_a_kept_copy"
    roots = [*(getattr(config, "ALLOWED_BROWSE_ROOTS", None) or []), getattr(config, "POOL_PATH", "") or ""]
    try:
        from backend.services import apps_place

        roots += apps_place.roots()
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Kept copies] the apps' folders are not known", exc_info=True)
    real_roots = [os.path.realpath(r) for r in roots if r and r != os.sep]
    if resolve_within(path, real_roots) in (None, *real_roots):
        return "outside_storage"
    data = os.path.realpath(getattr(config, "DATA_DIR", "") or os.sep)
    for guarded in (data, *protected_dirs()):
        g = guarded.rstrip(os.sep)
        if g and (path == g or path.startswith(g + os.sep) or g.startswith(path + os.sep)):
            return "kiboto_data"
    return ""


def listing(now: float | None = None) -> dict[str, Any]:
    """The kept copies still there, newest first, each with its age in days; a copy someone removed
    by hand leaves the list. {copies, total}."""
    now = time.time() if now is None else now
    with locked_json(_file()):
        rows = _rows()
        there = [r for r in rows if r.get("deleting") or os.path.isdir(str(r.get("path") or ""))]
        if len(there) != len(rows):
            try:
                _save(there)
            except OSError:
                logger.debug("[Kept copies] could not drop the gone ones", exc_info=True)
    copies = [
        {**r, "age_days": int(max(0.0, now - float(r.get("made_at") or now)) // 86400)}
        for r in sorted(there, key=lambda r: -float(r.get("made_at") or 0))
    ]
    return {"copies": copies, "total": sum(int(r.get("size") or 0) for r in copies)}


def _get(copy_id: str) -> dict[str, Any]:
    row = next((r for r in _rows() if r["id"] == copy_id), None) if ID.fullmatch(copy_id or "") else None
    if row is None:
        raise KeyError("No such kept copy.")
    return row


def remove(path: str) -> list[str]:
    """Deletes the folder; returns what could not be deleted (Kiboto may not remove every file
    there, e.g. a folder of another account on Kiboto OS)."""
    left: list[str] = []

    def failed(_fn: Any, p: str, _exc: Any) -> None:
        left.append(p)

    shutil.rmtree(path, onexc=failed)
    return left


def delete(copy_id: str, owner: str | None = None, background: bool = True) -> dict[str, Any]:
    """Deletes one kept copy, as a job (a copy of a whole share takes a while). KeyError for an
    unknown id, ValueError when its folder is not one Kiboto may delete."""
    row = _get(copy_id)
    path = str(row.get("path") or "")
    if row.get("deleting"):
        raise ValueError("This copy is being deleted already.")
    why = _deletable(path)
    if why:
        raise ValueError(f"Kiboto does not delete this folder ({why}): {path}")
    from backend.services.jobs import job_manager

    job = job_manager.register(
        "kept_copy",
        f"Delete the kept copy {path}",
        owner=owner,
        title_id="jobs.t.kept_copy",
        title_params={"path": path},
    )
    _update(copy_id, deleting=True)

    def work() -> None:
        try:
            left = remove(path)
        except OSError as e:
            left = [str(e)]
        if left or os.path.lexists(path):
            logger.warning("[Kept copies] %s: %d entries could not be deleted", path, len(left))
            _update(copy_id, deleting=False, left=len(left))
            job_manager.finish(job.id, "error", error=f"{len(left)} entries could not be deleted.")
            return
        with locked_json(_file()):
            _save([r for r in _rows() if r["id"] != copy_id])
        logger.info("[Kept copies] deleted %s", path)
        job_manager.finish(job.id, "done")

    if background:
        _in_background(work)
    else:
        work()
    return {"status": "started", "job": job.id, "id": copy_id}


def due(rows: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """The copies to remind about now: REMIND_DAYS old and not reminded yet, or reminded REPEAT_DAYS ago."""
    out = []
    for r in rows:
        made, said = float(r.get("made_at") or now), r.get("reminded_at")
        if r.get("deleting") or now - made < REMIND_DAYS * 86400:
            continue
        if said is None or now - float(said) >= REPEAT_DAYS * 86400:
            out.append(r)
    return out


def remind(now: float | None = None) -> int:
    """Once a day: the administrators hear about the kept copies that are due (due()). Reads only
    Kiboto's own list, never the pool, so no drive is woken. Returns how many it named."""
    now = time.time() if now is None else now
    rows = due(_rows(), now)
    if not rows:
        return 0
    from backend.services.notifications import alert_text, send_notification

    size = sum(int(r.get("size") or 0) for r in rows)
    gb = f"{size / 1e9:.1f} GB"
    send_notification(
        f"{len(rows)} kept {'copy takes' if len(rows) == 1 else 'copies take'} up {gb}",
        "Restores and rollbacks kept the folders as they were before. Check them and delete those "
        "you no longer need in Storage, Pools, Kept copies. Kiboto never deletes them by itself.",
        level="normal",
        event_type="storage",
        dedup_key=f"kept_copies:{now // 86400:.0f}",
        text=alert_text("kept_copies", n=len(rows), size=gb),
    )
    ids = {r["id"] for r in rows}
    try:
        with locked_json(_file()):
            fresh = _rows()
            for r in fresh:
                if r["id"] in ids:
                    r["reminded_at"] = now
            _save(fresh)
    except OSError:
        logger.warning("[Kept copies] could not note the reminder", exc_info=True)
    return len(rows)
