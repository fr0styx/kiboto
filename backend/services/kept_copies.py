"""Kept copies: what a restore, a rollback or a conversion moved aside instead of deleting (storage
re-audit ST-11).

An app restore keeps what the app's folders held (`<folder>.before-restore-<time>`), a rollback by
copy keeps the share as it was (`<share>.before-rollback-<time>`), making a share snapshot-ready
keeps its old folder (`<share>.before-subvolume-<time>`, `.before-dataset-` on ZFS), and a whole-box restore keeps what an app
had written too early. A virtual machine's disk files that no record names any more (a restore put
its disks back in their place, a move was cut off: vm_leftovers) are kept the same way
(`.before-restore-`, `.left-over-`). Each is a full copy on the same pool, and three of them can fill it. They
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

ORIGINS = ("app_restore", "rollback", "subvolume", "box_restore", "vm_disks")
REMIND_DAYS = 7
REPEAT_DAYS = 30
_MAX = 200  # rows remembered
# the names Kiboto gives a kept copy, beside the folder or hidden inside it (folder_swap.kept_folder)
NAME = re.compile(r"\.(before-(restore|rollback|subvolume|dataset)|left-over)-\d{8}-\d{6}(-\d+)*$")
ID = re.compile(r"[0-9a-f]{12}")
# this run of Kiboto: a delete or a count an earlier run left unfinished is stale (R5-SECSTORE-3)
_RUN = secrets.token_hex(6)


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
        "dev": _dev(os.path.dirname(real)),  # the filesystem it is on (listing tells a pool that is away)
        "count_run": _RUN,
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


def _dev(path: str) -> int | None:
    try:
        return os.stat(path).st_dev
    except OSError:
        return None


def _through_door() -> bool:
    """Kiboto OS: the web process is not root, and copies kept by the root service (0700, other
    accounts' files) are counted and deleted by the door (R5-SECSTORE-10)."""
    from backend import owned

    return owned._through_door()


def count(path: str) -> tuple[int, int]:
    """(bytes, files) under `path`, symbolic links not followed; through the door when this process
    is not root (it can't read every copy), else here (count_here)."""
    if _through_door():
        from backend import door

        try:
            res = door.call("kept_copies.count", path=path)
            return int(res["bytes"]), int(res["files"])
        except (door.DoorError, OSError, KeyError, TypeError, ValueError):
            logger.warning("[Kept copies] the root service did not count %s", path, exc_info=True)
    return count_here(path)


def count_here(path: str) -> tuple[int, int]:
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


def _door_count(path: str) -> dict[str, int]:
    """The door's side: counted as root, only for a folder that is a kept copy (_deletable)."""
    why = _deletable(path)
    if why:
        raise PermissionError(f"not a kept copy ({why})")
    size, files = count_here(path)
    return {"bytes": size, "files": files}


def _door_delete(path: str) -> dict[str, int]:
    """The door's side: deleted as root, only a folder that is a kept copy (_deletable, checked
    here again), and then through open folders (remove_by_fds): a folder on the way swapped for a
    link after the check is refused, never followed."""
    why = _deletable(path)
    if why:
        raise PermissionError(f"not a kept copy ({why})")
    left = remove_by_fds(path)
    return {"left": len(left)}


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def remove_by_fds(path: str) -> list[str]:
    """Deletes the folder `path` by name inside folders held open: its parent reached from the top
    without following a link, the folder itself opened without following one, everything in it
    removed by name (a link is removed, never followed). Returns what could not be deleted."""
    from backend.services import dir_fds

    parent, name = os.path.split(os.path.normpath(path))
    left: list[str] = []
    try:
        pfd = dir_fds.open_dir_nofollow(os.sep, parent)
    except OSError:
        return [path]
    try:
        fd = os.open(name, _DIR_FLAGS, dir_fd=pfd)
        try:
            _empty_by_fd(fd, path, left)
        finally:
            os.close(fd)
        if not left:
            os.rmdir(name, dir_fd=pfd)
    except OSError:
        left.append(path)
    finally:
        os.close(pfd)
    return left


def _empty_by_fd(fd: int, where: str, left: list[str]) -> None:
    import stat

    for sub in os.listdir(fd):
        try:
            if stat.S_ISDIR(os.stat(sub, dir_fd=fd, follow_symlinks=False).st_mode):
                child = os.open(sub, _DIR_FLAGS, dir_fd=fd)
                try:
                    _empty_by_fd(child, os.path.join(where, sub), left)
                finally:
                    os.close(child)
                os.rmdir(sub, dir_fd=fd)
            else:
                os.unlink(sub, dir_fd=fd)
        except OSError:
            left.append(os.path.join(where, sub))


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


def _busy(row: dict[str, Any]) -> bool:
    """Being deleted by this run of Kiboto (one an earlier run started never finished)."""
    return bool(row.get("deleting")) and row.get("deleting_run") == _RUN


def _where(row: dict[str, Any]) -> str:
    """ "there", "away" (its pool or disk is not there now: the folder that holds it is missing,
    empty like a pool's mount point, or on another filesystem than when it was kept) or "gone"
    (removed by hand)."""
    path = str(row.get("path") or "")
    if os.path.isdir(path):
        return "there"
    parent = os.path.dirname(path)
    try:
        with os.scandir(parent) as it:
            empty = next(it, None) is None
        dev = os.stat(parent).st_dev
    except OSError:
        return "away"
    if empty or (isinstance(row.get("dev"), int) and dev != row["dev"]):
        return "away"
    return "gone"


def _to_recount(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The copies whose size an earlier run of Kiboto never finished counting: counted again, once
    per run (marked here), unless their drive sleeps (counted at a later look, never by waking it)."""
    from backend.services import sleep_wait

    out = []
    for r in rows:
        if r.get("size") is None and r.get("count_run") != _RUN and not r.get("away"):
            if not sleep_wait.path_asleep(str(r.get("path") or "")):
                r["count_run"] = _RUN
                out.append(r)
    return out


def listing(now: float | None = None) -> dict[str, Any]:
    """The kept copies, newest first, each with its age in days. A copy someone removed by hand
    leaves the list; one whose pool is away now stays, marked "away" (R5-SECSTORE-3). A delete or a
    count an earlier run of Kiboto left unfinished is cleared or started again. {copies, total}."""
    now = time.time() if now is None else now
    with locked_json(_file()):
        rows = _rows()
        kept: list[dict[str, Any]] = []
        for row in rows:
            r = dict(row)
            if r.get("deleting") and not _busy(r):
                r.pop("deleting", None)  # Kiboto stopped during the delete: it may be deleted again
            where = "there" if _busy(r) else _where(r)
            if where != "gone":
                kept.append({**r, "away": where == "away"})
        recount = _to_recount(kept)
        saved = [{k: v for k, v in r.items() if k != "away"} for r in kept]
        if saved != rows:
            try:
                _save(saved)
            except OSError:
                logger.debug("[Kept copies] could not save the list", exc_info=True)
    for r in recount:
        _in_background(_count_now, r["id"], str(r.get("path") or ""))
    copies = [
        {**r, "age_days": int(max(0.0, now - float(r.get("made_at") or now)) // 86400)}
        for r in sorted(kept, key=lambda r: -float(r.get("made_at") or 0))
    ]
    return {"copies": copies, "total": sum(int(r.get("size") or 0) for r in copies)}


def _get(copy_id: str) -> dict[str, Any]:
    row = next((r for r in _rows() if r["id"] == copy_id), None) if ID.fullmatch(copy_id or "") else None
    if row is None:
        raise KeyError("No such kept copy.")
    return row


def remove(path: str) -> list[str]:
    """Deletes the folder; returns what could not be deleted. On Kiboto OS the door deletes it
    (_door_delete): a copy the root service kept holds files of other accounts."""
    if _through_door():
        from backend import door

        try:
            res = door.call("kept_copies.delete", path=path)
        except (door.DoorError, OSError) as e:
            return [str(e)]
        return [path] * int((res or {}).get("left") or 0) if isinstance(res, dict) else []
    return remove_here(path)


def remove_here(path: str) -> list[str]:
    """Deletes the folder here; returns what could not be deleted."""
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
    if _busy(row):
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
    _update(copy_id, deleting=True, deleting_run=_RUN)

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
        if _busy(r) or now - made < REMIND_DAYS * 86400:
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
