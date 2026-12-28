"""Restore one app from any backup that holds it (mkt-a): App Center's "Restore this app…".

Two kinds of backup hold an app today, and both are read as they are (no new format):
- the app's own archives (app_backup.py: Back up now, the copy kept when it was removed, the copy
  before an update), a .tar.gz with its Compose file and its folders, on a pool or a USB disk;
- the off-site backups that hold "Apps and their data" (offsite_backup.py, backup_apps.py): restic
  versions of the apps' folders, on another pool, a USB disk, a network share, a backup server or a
  cloud. restic reads them with the household's own key: nothing new is asked for.

Two ways back:
- as a copy (the default): a new app, stopped, in its own folder beside the others; its ports moved
  off every port in use; nothing of the running app is touched. A folder of the app's own that the
  backup does not hold is a new empty folder in the copy, never the original's.
- replace: the app's folders are put back over today's, what they held kept beside them (Storage's
  kept copies) and the app started again if it ran. An app's archive goes back through
  app_backup.restore_app_backup; an off-site version through box_restore_swap. On a machine where
  Kiboto works without root (Kiboto OS) restic run by Kiboto would give every file of the live app to
  Kiboto's own user: there the root service restores the version keeping owners and swaps the folder
  (app_replace_door, feat-offsite-replace), for an administrator, an app whose folder is
  <apps' folder>/<name> and a backup the root service reads (not an rclone one); else only a copy.

Either way it runs as a job (Jobs) with progress; Cancel leaves the running app as it was (a copy
half made is removed again; a replace can be cancelled only while the backup is read, before
anything of the app changes); Pause while an archive is read or unpacked. A restore is refused before
anything is written when the pool it goes to lacks the room (its size and a tenth more). A backup on a
drive that sleeps is never read unasked: the person is told and chooses Wake and restore.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import tarfile
import threading
import time
import zlib
from collections.abc import Callable
from datetime import datetime
from typing import Any

import yaml

from backend.config import logger
from backend.fsutil import new_file

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_OFFSITE = re.compile(r"^offsite:([a-z0-9][a-z0-9-]{0,40}):([0-9a-f]{6,64})$")
SPARE = 0.10  # room beyond the restore's own size
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
HOWS = ("copy", "replace")
_LOCK = threading.Lock()
_BUSY: set[str] = set()  # apps with a restore running (tests reset it: conftest)


# a job's lines and outcomes, in English with their keys (the Jobs app and the dialog say them in the
# reader's language: aro.j_<code>)
WORDS = {
    "reading": "Reading the backup",
    "unpacking": "Putting its files in the copy's folder",
    "putting_back": "Putting the app back; this can't be stopped now",
    "making": "Making the copy's app",
    "copy_made": "{name} is ready and stopped: start it under Installed",
    "needs_review": "{name} is back, but it asks for host-level access: look at its Compose file before you start it",
    "files_only": "The files are back in {name}, without a Compose file to make the app from",
    "running_again": "{name} is back and runs again",
    "stopped_kept": "{name} is back; it was stopped and stays stopped",
    "start_failed": "{name} is back, but it did not start again: start it under Installed",
    "brought_back": "{name} is back and started again from its saved Compose file",
    "bring_back_failed": "The folders of {name} are back, but the app did not start again; its Compose file is kept",
    "back_part": "{name} is back, but folders outside the apps' folders were not put back: {folders}",
    "back": "{name} is back",
}


def words(code: str, **params: Any) -> Any:
    from backend.services.job_words import Words

    code = code if code in WORDS else "back"
    english = WORDS[code]
    return Words(english.format(**params), f"aro.j_{code}", **params)


class Refused(ValueError):
    """A restore that does not start, with why as a code the page words ("wrong_app", "no_room", ...)
    and the numbers it names."""

    def __init__(self, code: str, detail: str, **params: Any) -> None:
        super().__init__(detail)
        self.code = code
        self.params = params


class Cancelled(Exception):
    """The person pressed Cancel."""


class _Control:
    """Pause and Cancel of one restore: looked at between files."""

    def __init__(self) -> None:
        self.stop = threading.Event()
        self.going = threading.Event()
        self.going.set()
        self.on_cancel: Callable[[], object] | None = None

    def pause(self, on: bool) -> bool:
        if on:
            self.going.clear()
        else:
            self.going.set()
        return True

    def cancel(self) -> bool:
        self.stop.set()
        self.going.set()
        if self.on_cancel:
            self.on_cancel()
        return True

    def step(self) -> None:
        self.going.wait()
        if self.stop.is_set():
            raise Cancelled()


# ---- the app and where things are ----


def checked_name(app: str) -> str:
    name = str(app or "").strip()
    if not NAME_RE.match(name):
        raise Refused("bad_name", "That is not the name of an app.")
    return name


def _docker(method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
    from backend.services.container_mutator import docker_request

    return docker_request(method, path, body=body)


def _apps_root() -> str:
    from backend.services.app_catalog import default_storage_root

    return default_storage_root()


def own_folder(folder: str) -> bool:
    """A folder of an app's own: below one of the apps' folders, never one of them itself. Only such
    a folder is read out of an off-site backup here: an app's label naming a person's folder or a
    shared folder does not make that folder restorable by an app manager."""
    from backend.services.app_backup import restore_roots

    return any(_inside(folder, r) and os.path.normpath(folder) != os.path.normpath(r) for r in restore_roots())


def app_folder(app: str) -> str:
    """The app's own folder: its Compose folder as Docker's labels name it, else <apps' folder>/<app>."""
    try:
        st, rows = _docker("GET", "/containers/json?all=1")
    except RuntimeError:
        st, rows = 0, []
    for row in rows if st == 200 and isinstance(rows, list) else []:
        labels = row.get("Labels") or {} if isinstance(row, dict) else {}
        wd = str(labels.get("com.docker.compose.project.working_dir") or "")
        if labels.get("com.docker.compose.project") == app and wd.startswith("/"):
            return os.path.normpath(wd)
    return os.path.join(_apps_root(), app)


def _inside(path: str, folder: str) -> bool:
    p, f = os.path.normpath(path or "/"), os.path.normpath(folder or "/").rstrip("/")
    return bool(path) and bool(folder) and (p == f or p.startswith(f + "/"))


def _top(path: str) -> str:
    parts = os.path.normpath(path).strip("/").split("/")
    return "/" + "/".join(parts[:2])


def place_of(location: str) -> dict[str, str]:
    """Where a backup is, in a word the page says: here (the apps' pool), another pool, a USB disk, a
    network share, a backup server or a cloud. Read from the path alone: nothing is woken."""
    loc = str(location or "")
    if loc.startswith("rclone:"):
        return {"kind": "cloud", "name": loc.split(":")[1]}
    m = re.match(r"^[a-z0-9]+:(?:https?://)?\[?([A-Za-z0-9.\-:]+?)\]?(?::\d+)?(?:/|$)", loc)
    if not loc.startswith("/"):
        return {"kind": "server", "name": m.group(1) if m else loc.split(":")[0]}
    for parent, kind in (("/mnt/disks/", "usb"), ("/mnt/addons/", "usb"), ("/mnt/remotes/", "network")):
        if loc.startswith(parent):
            return {"kind": kind, "name": loc[len(parent) :].split("/")[0]}
    top = _top(loc)
    try:
        here = _top(_apps_root())
    except (OSError, RuntimeError, ValueError):
        here = ""
    return {"kind": "here" if top == here else "other_pool", "name": top.rsplit("/", 1)[-1]}


def _asleep(path: str) -> bool:
    from backend.services.sleep_wait import path_asleep

    return bool(path) and path_asleep(path)


def _when(text: Any) -> float:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _names(record: dict[str, Any]) -> set[str]:
    """The app names an archive answers to: its app's, its stack's and its containers'."""
    found = [
        record.get("app_name"),
        record.get("stack"),
        record.get("container_name"),
        *(record.get("containers") or []),
    ]
    return {str(n).strip().lstrip("/").lower() for n in found if n}


# ---- every backup that holds the app ----


def _archive_rows(app: str) -> list[dict[str, Any]]:
    from backend.services import app_backup

    rows = []
    for r in app_backup.get_app_backups_registry():
        if not isinstance(r, dict) or app.lower() not in _names(r):
            continue
        path = str(r.get("filepath") or "")
        asleep = _asleep(os.path.dirname(path))
        rows.append(
            {
                "id": f"archive:{r.get('id')}",
                "kind": "archive",
                "when": float(r.get("created_at") or 0),
                "place": place_of(path),
                "size_bytes": int(r.get("size_bytes") or 0),
                "reason": str(r.get("reason") or ""),
                "asleep": asleep,
                "missing": not asleep and not (path and os.path.isfile(path)),
            }
        )
    return rows


def _repo_rows(repo: dict[str, Any], folder: str, wake: bool) -> tuple[list[dict[str, Any]], str]:
    """The versions of one off-site backup that hold the app's folder, or why none are listed now:
    "away" (its disk is not connected), "asleep", "unreadable"."""
    from backend.services import offsite_backup as ob

    loc = str(repo.get("location") or "")
    if loc.startswith("/"):
        if ob.disk_missing(loc):
            return [], "away"
        if not wake and _asleep(loc):
            return [], "asleep"
    try:
        versions = ob.snapshots(str(repo["id"]))
    except (ob.ResticError, OSError, ValueError, KeyError) as e:
        logger.info("[App restore] %s could not be read: %s", repo.get("id"), e)
        return [], "unreadable"
    rows = []
    for v in versions:
        if any(_inside(folder, p) for p in v.get("paths") or []):
            rows.append(
                {
                    "id": f"offsite:{repo['id']}:{v.get('full_id') or v['id']}",
                    "kind": "offsite",
                    "when": _when(v.get("time")),
                    "place": place_of(loc),
                    "repo_name": str(repo.get("name") or repo["id"]),
                    "size_bytes": None,  # said once it is picked (check): restic reads the version then
                    "asleep": False,
                    "missing": False,
                }
            )
    return rows, ""


def replace_offsite_here(folder: str, admin: bool, location: str = "") -> bool:
    """Whether an off-site version may replace the app here: always where Kiboto is root; on Kiboto
    OS only through the root service (app_replace_door), for an administrator, when the app's
    folder is <apps' folder>/<name> and the backup is not an rclone one (the root service leaves
    those to Kiboto, whose user would then own every file)."""
    from backend import door, runtime
    from backend.services import app_replace_door

    if not runtime.without_root():
        return True
    if not admin or not door.available() or str(location or "").startswith("rclone:"):
        return False
    return app_replace_door.plain_app_folder(folder)


def sources(app: str, wake: bool = False, admin: bool = True) -> dict[str, Any]:
    """Every backup that holds the app, newest first, with when, where and its size where known;
    the off-site backups not read now, and why. `wake`: read off-site backups on sleeping drives too."""
    from backend.services import offsite_backup as ob

    app = checked_name(app)
    folder = app_folder(app)
    rows = _archive_rows(app)
    held_back = []
    for repo in ob.list_repos() if own_folder(folder) else []:
        if not (repo.get("apps") or repo.get("restored_from_kit")) or not repo.get("initialized"):
            continue
        found, why = _repo_rows(repo, folder, wake)
        rows += found
        if why:
            held_back.append({"repo": repo["id"], "name": str(repo.get("name") or repo["id"]), "why": why})
    rows.sort(key=lambda r: r["when"], reverse=True)
    return {
        "app": app,
        "folder": folder,
        "sources": rows,
        "held_back": held_back,
        "replace_offsite": replace_offsite_here(folder, admin),
    }


# ---- one backup, checked ----


def _resolve(app: str, source: str) -> dict[str, Any]:
    from backend.services import app_backup
    from backend.services import offsite_backup as ob

    if source.startswith("archive:"):
        rid = source[len("archive:") :]
        record = next((r for r in app_backup.get_app_backups_registry() if r.get("id") == rid), None)
        if not record:
            raise Refused("not_found", "That backup is not there any more.")
        if app.lower() not in _names(record):
            raise Refused("wrong_app", f"That backup holds another app, not {app}.", app=app)
        return {"kind": "archive", "record": record, "path": str(record.get("filepath") or "")}
    m = _OFFSITE.match(source)
    if not m:
        raise Refused("not_found", "That backup is not there any more.")
    try:
        repo = ob.get_repo(m.group(1))
    except KeyError:
        raise Refused("not_found", "That backup is not there any more.") from None
    folder = app_folder(app)
    if not (repo.get("apps") or repo.get("restored_from_kit")) or not own_folder(folder):
        raise Refused("not_in_backup", f"That backup does not hold {app}.", app=app)
    return {"kind": "offsite", "repo": repo, "version": m.group(2), "folder": folder}


def _offsite_size(src: dict[str, Any], app: str) -> int:
    """The bytes of the app's folder in the version, read with restic ls; Refused when it holds none."""
    from backend.services import offsite_backup as ob

    folder = src["folder"].rstrip("/")
    try:
        # A reconnected kit can read old versions before app backups are enabled again.
        # In that case a shared parent folder alone cannot identify this app.
        if not src["repo"].get("apps"):
            from backend.services import box_restore_apps

            try:
                listing = box_restore_apps.version_apps(src["repo"]["id"], src["version"])
            except (KeyError, ValueError):
                raise Refused("not_in_backup", f"That backup does not hold {app}.", app=app) from None
            if not any(
                a.get("name") == app and a.get("in_version") and os.path.normpath(a.get("folder") or "") == folder
                for a in listing.get("apps") or []
            ):
                raise Refused("not_in_backup", f"That backup does not hold {app}.", app=app)
        out = ob.run_restic(src["repo"], ["ls", "--json", "--recursive", src["version"], folder], timeout=900)
    except ob.ResticError as e:
        raise Refused("unreadable", f"The backup could not be read: {e}") from None
    size, seen = 0, False
    for line in out.splitlines():
        try:
            node = json.loads(line)
        except ValueError:
            continue
        if isinstance(node, dict) and node.get("struct_type") == "node" and _inside(str(node.get("path")), folder):
            seen = True
            size += int(node.get("size") or 0) if node.get("type") == "file" else 0
    if not seen:
        raise Refused("not_in_backup", f"That backup does not hold {app}.", app=app)
    return size


def _size(src: dict[str, Any], app: str, wake: bool) -> int:
    if src["kind"] == "archive":
        path = src["path"]
        if not wake and _asleep(os.path.dirname(path)):
            raise Refused("asleep", "The backup drive is asleep.")
        if not path or not os.path.isfile(path):
            raise Refused("missing", "The backup's file is not there right now.")
        return int(src["record"].get("size_bytes") or os.path.getsize(path))
    loc = str(src["repo"].get("location") or "")
    if loc.startswith("/") and not wake and _asleep(loc):
        raise Refused("asleep", "The backup drive is asleep.")
    return _offsite_size(src, app)


def _free(path: str) -> int:
    while path and not os.path.isdir(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    return int(shutil.disk_usage(path or "/").free)


def _replace_target(src: dict[str, Any], app: str) -> str:
    if src["kind"] == "offsite":
        return src["folder"]
    mounts = src["record"].get("mounts") or []
    first = next((str(m.get("source")) for m in mounts if isinstance(m, dict) and m.get("source")), "")
    return first or app_folder(app)


def room(target: str, size: int) -> dict[str, Any]:
    need = int(size * (1 + SPARE))
    free = _free(target)
    return {"need_bytes": need, "free_bytes": free, "fits": free >= need}


def _taken_names(root: str) -> set[str]:
    try:
        st, rows = _docker("GET", "/containers/json?all=1")
    except RuntimeError:
        st, rows = 0, []
    projects = {
        str((r.get("Labels") or {}).get("com.docker.compose.project") or "")
        for r in (rows if st == 200 and isinstance(rows, list) else [])
        if isinstance(r, dict)
    }
    return projects | {n for n in (os.listdir(root) if os.path.isdir(root) else [])}


def copy_name(app: str, at: float | None = None, root: str | None = None) -> str:
    """The copy's name: <app>-restored-12dec, with -2, -3… when that is taken (a Compose project's
    name: lower case, no spaces)."""
    t = time.localtime(at if at is not None else time.time())
    base = re.sub(r"[^a-z0-9_-]+", "-", app.lower()).strip("-_") or "app"
    base = f"{base[:80]}-restored-{t.tm_mday}{MONTHS[t.tm_mon - 1]}"
    taken = _taken_names(root if root is not None else _apps_root())
    name, n = base, 1
    while name in taken:
        n += 1
        name = f"{base}-{n}"
    return name


def _plan(app: str, source: str, how: str, wake: bool, admin: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
    if how not in HOWS:
        raise Refused("bad_how", "Choose a copy or replace.")
    src = _resolve(app, source)
    location = str(src["repo"].get("location") or "") if src["kind"] == "offsite" else ""
    if how == "replace" and src["kind"] == "offsite" and not replace_offsite_here(src["folder"], admin, location):
        raise Refused("replace_here", "On this system an app comes back from an off-site backup as a copy.")
    size = _size(src, app, wake)
    target = _apps_root() if how == "copy" else _replace_target(src, app)
    out = {"source": source, "how": how, "size_bytes": size, **room(target, size), "where": target}
    out["copy_name"] = copy_name(app) if how == "copy" else ""
    return src, out


def check(app: str, source: str, how: str = "copy", wake: bool = False, admin: bool = True) -> dict[str, Any]:
    """What restoring `source` would take, before anything is written: the size, the room it needs
    (its size and a tenth more) and has, and the copy's name. Refused with why."""
    return _plan(checked_name(app), source, how, wake, admin)[1]


# ---- the job ----


def _job(app: str, how: str, ctl: _Control, pausable: bool, owner: str | None) -> Any:
    from backend.services.jobs import job_manager

    return job_manager.register(
        "restore",
        f"Restore {app} from a backup",
        owner=owner,
        cancel=ctl.cancel,
        title_id="jobs.t.app_restore_copy" if how == "copy" else "jobs.t.app_restore",
        title_params={"app": app},
        pause=ctl.pause if pausable else None,
    )


def start(
    app: str, source: str, how: str = "copy", wake: bool = False, owner: str | None = None, admin: bool = True
) -> dict[str, Any]:
    """Checks the restore (check) and runs it as a job. Refused when it does not fit, or when this
    app is being restored already."""
    app = checked_name(app)
    src, plan = _plan(app, source, how, wake, admin)
    if not plan["fits"]:
        raise Refused("no_room", "There is not enough room for it.", need=plan["need_bytes"], free=plan["free_bytes"])
    with _LOCK:
        if app in _BUSY:
            raise Refused("busy", f"{app} is being restored already.")
        _BUSY.add(app)
    ctl = _Control()
    try:
        job = _job(app, how, ctl, src["kind"] == "archive", owner)
        _spawn(_run, app, src, how, plan, ctl, job.id)
    except (RuntimeError, OSError):
        _BUSY.discard(app)
        raise
    return {"status": "started", "job": job.id, "copy_name": plan["copy_name"]}


def _spawn(fn: Callable[..., object], *args: Any) -> None:
    threading.Thread(target=fn, args=args, daemon=True, name="app-restore").start()


def _run(app: str, src: dict[str, Any], how: str, plan: dict[str, Any], ctl: _Control, job_id: str) -> None:
    """The restore itself, in its own thread; the job ends done, cancelled or with the error."""
    from backend.services.jobs import job_manager

    try:
        if src["kind"] == "archive":
            done = (
                _archive_copy(app, src, plan, ctl, job_id) if how == "copy" else _archive_replace(app, src, ctl, job_id)
            )
        else:
            done = (
                _offsite_copy(app, src, plan, ctl, job_id) if how == "copy" else _offsite_replace(app, src, ctl, job_id)
            )
        done, extra = done if isinstance(done, tuple) else (done, {})
        said = words(done, name=plan.get("copy_name") or app, **extra)
        job_manager.finish(job_id, "done", detail=str(said), detail_id=said.key, detail_params=said.params)
        logger.info("[App restore] %s (%s from %s): %s", app, how, src["kind"], done)
    except Cancelled:
        job_manager.finish(job_id, "cancelled")
        logger.info("[App restore] %s: cancelled, the app is as it was", app)
    except (Refused, OSError, RuntimeError, ValueError, tarfile.TarError, EOFError, zlib.error) as e:
        job_manager.finish(job_id, "error", error=str(e)[:300])
        logger.warning("[App restore] %s (%s) failed: %s", app, how, e)
    finally:
        _BUSY.discard(app)


def _say(job_id: str, percent: float | None = None, step: str = "") -> None:
    from backend.services.jobs import job_manager

    fields: dict[str, Any] = {}
    if step:
        said = words(step)
        fields.update(detail=str(said), detail_id=said.key, detail_params=said.params)
    if percent is not None:
        fields["percent"] = round(max(0.0, min(100.0, percent)), 1)
    job_manager.update(job_id, **fields)


class _Counting(io.RawIOBase):
    """The archive's file, telling how far it has been read and stopping where the person paused."""

    def __init__(self, f: Any, total: int, tell: Callable[[float], object], ctl: _Control) -> None:
        self._f, self._total, self._tell, self._ctl, self._got = f, max(total, 1), tell, ctl, 0

    def readable(self) -> bool:
        return True

    def readinto(self, b: Any) -> int:
        self._ctl.step()
        data = self._f.read(len(b))
        b[: len(data)] = data
        self._got += len(data)
        self._tell(self._got / self._total)
        return len(data)


def read_archive(path: str, ctl: _Control, tell: Callable[[float], object]) -> dict[str, Any]:
    """One pass over an app's archive: every file read to its end (a damaged one stops here, before
    anything is written), its unpacked size, its manifest and its Compose file."""
    out: dict[str, Any] = {"bytes": 0, "manifest": {}, "compose": ""}
    with open(path, "rb") as raw:
        counted = io.BufferedReader(_Counting(raw, os.fstat(raw.fileno()).st_size, tell, ctl), 1 << 20)
        with tarfile.open(fileobj=counted, mode="r|gz") as tar:
            for member in tar:
                if not member.isfile():
                    continue
                f = tar.extractfile(member)
                data = f.read() if f is not None and member.name in ("manifest.json", "docker-compose.yml") else b""
                while f is not None and not data and f.read(1 << 20):
                    pass
                out["bytes"] += member.size
                if member.name == "manifest.json":
                    out["manifest"] = json.loads(data.decode("utf-8") or "{}")
                elif member.name == "docker-compose.yml":
                    out["compose"] = data.decode("utf-8")
    if not isinstance(out["manifest"], dict) or not out["manifest"]:
        raise ValueError("The backup has no list of what it holds (manifest.json); nothing was changed.")
    return out


def _archive_replace(app: str, src: dict[str, Any], ctl: _Control, job_id: str) -> tuple[str, dict[str, str]]:
    """Read the whole archive first (Pause and Cancel work here, nothing changed yet), check the room
    with its real size, then put the app back (app_backup.restore_app_backup: stopped, today's
    folders kept beside them, started again)."""
    from backend.services import app_backup
    from backend.services.jobs import job_manager

    _say(job_id, 0, "reading")
    read = read_archive(src["path"], ctl, lambda part: _say(job_id, part * 50))
    fit = room(_replace_target(src, app), read["bytes"])
    if not fit["fits"]:
        raise Refused("no_room", "There is not enough room for it.", need=fit["need_bytes"], free=fit["free_bytes"])
    ctl.step()
    job_manager.update(job_id, can_cancel=False, can_pause=False)
    _say(job_id, 50, "putting_back")
    res = app_backup.restore_app_backup(str(src["record"]["id"]), recreate_container=True)
    refused = [str(m.get("source") or "?") for m in res.get("refused_mounts") or [] if isinstance(m, dict)]
    if refused:
        return "back_part", {"folders": ", ".join(refused)}
    return str(res.get("outcome") or "back"), {}


def _new_path(source: str, dest: str, bases: list[str], used: set[str]) -> str:
    """Where one of the app's folders goes in the copy's own folder: the same place below the copy's
    folder as below the app's (its Compose folder, <apps' folder>/<app>, an apps' folder), else
    <copy>/restored/<name>. Never the same place twice."""
    real = os.path.normpath(source)
    base = next((b for b in bases if _inside(real, b)), "")
    rel = os.path.relpath(real, base) if base else ""
    if not base:
        path = os.path.join(dest, "restored", os.path.basename(real) or "folder")
    else:
        path = dest if rel == "." else os.path.join(dest, rel)
    first, n = path, 1
    while path in used:
        n += 1
        path = f"{first}-{n}"
    used.add(path)
    return path


def mapping(manifest: dict[str, Any], dest: str, app: str) -> list[tuple[str, str]]:
    """(the app's folder, its place in the copy) for each folder the archive holds, longest first."""
    from backend.services.app_backup import restore_roots

    wd = str(manifest.get("working_dir") or "")
    roots = restore_roots()
    bases = [b for b in [wd, *[str(d) for d in manifest.get("compose_dirs") or []]] if b.startswith("/")]
    bases += [os.path.join(r, app) for r in roots] + roots
    used: set[str] = set()
    out = []
    for m in manifest.get("mounts") or []:
        if isinstance(m, dict) and str(m.get("source") or "").startswith("/") and m.get("archive_prefix"):
            out.append((os.path.normpath(str(m["source"])), _new_path(str(m["source"]), dest, bases, used)))
    if wd.startswith("/") and not any(old == os.path.normpath(wd) for old, _ in out):
        out.append((os.path.normpath(wd), dest))
    return sorted(out, key=lambda pair: len(pair[0]), reverse=True)


def _unpack(path: str, manifest: dict[str, Any], moved: list[tuple[str, str]], ctl: _Control, tell: Callable) -> None:
    """Each folder of the archive into its place in the copy: by the root service where it must keep
    owners (app_backup.unpack_as_root), else here, file by file, safely (filter "data")."""
    import copy

    from backend.services import app_backup

    places = dict(moved)
    with tarfile.open(path, "r:gz") as tar:
        members = tar.getmembers()
        total = max(sum(m.size for m in members if m.isfile()), 1)
        done = 0
        for m in manifest.get("mounts") or []:
            if not isinstance(m, dict) or os.path.normpath(str(m.get("source") or "/")) not in places:
                continue
            prefix = str(m.get("archive_prefix") or "").rstrip("/")
            own = [x for x in members if x.name.startswith(prefix + "/") or x.name.startswith(prefix + ".")]
            is_dir = any(x.name == prefix and x.isdir() for x in members) or any(
                x.name.endswith(".root.tar") for x in own
            )
            target = places[os.path.normpath(str(m["source"]))]
            into = target if is_dir else os.path.dirname(target)
            os.makedirs(into, exist_ok=True)
            ctl.step()
            if app_backup.unpack_as_root(tar, m, into, os.path.dirname(path)):
                done += sum(x.size for x in own)
                tell(done / total)
                continue
            for member in own:
                if not member.name.startswith(prefix + "/"):
                    continue
                one = copy.copy(member)
                one.name = member.name[len(prefix) + 1 :]
                if not one.name or not app_backup.is_safe_tar_member(one, into):
                    continue
                ctl.step()
                tar.extract(one, into, filter="data")
                done += member.size
                tell(done / total)


def _archive_copy(app: str, src: dict[str, Any], plan: dict[str, Any], ctl: _Control, job_id: str) -> str:
    root = _apps_root()
    _say(job_id, 0, "reading")
    read = read_archive(src["path"], ctl, lambda part: _say(job_id, part * 30))
    fit = room(root, read["bytes"])
    if not fit["fits"]:
        raise Refused("no_room", "There is not enough room for it.", need=fit["need_bytes"], free=fit["free_bytes"])
    name = plan.get("copy_name") or copy_name(app)
    dest = os.path.join(root, name)
    os.mkdir(dest, 0o755)  # its own: a name taken since stops here, before anything is written
    moved = mapping(read["manifest"], dest, app)
    try:
        _say(job_id, 30, "unpacking")
        _unpack(src["path"], read["manifest"], moved, ctl, lambda part: _say(job_id, 30 + part * 60))
        ctl.step()
    except (Cancelled, OSError, tarfile.TarError, EOFError, zlib.error):
        _drop(dest)  # half made: never left behind as if it were the copy
        raise
    old_base = str(read["manifest"].get("working_dir") or "")
    return _make_copy(name, dest, read["compose"], "", old_base, moved, job_id)


def _offsite_copy(app: str, src: dict[str, Any], plan: dict[str, Any], ctl: _Control, job_id: str) -> str:
    from backend.services import apps_back
    from backend.services import offsite_backup as ob

    repo_id = str(src["repo"]["id"])
    name = plan.get("copy_name") or copy_name(app)
    dest = os.path.join(_apps_root(), name)
    ctl.on_cancel = lambda: ob.cancel(repo_id)
    with ob.held(repo_id):
        os.mkdir(dest, 0o755)
        try:
            ob.restore_contents(repo_id, src["version"], src["folder"], dest, _restic_progress(job_id, 90))
            ctl.step()
        except (Cancelled, ob.ResticError):
            _drop(dest)
            ctl.step()  # a Stop ends here as a cancel, anything else as the error it was
            raise
    compose = apps_back.compose_file(dest)
    if not compose:
        return "files_only"
    with open(compose, encoding="utf-8") as f:
        text = f.read()
    env = os.path.join(dest, ".env")
    env_text = ""
    if os.path.isfile(env):
        with open(env, encoding="utf-8") as f:
            env_text = f.read()
    return _make_copy(
        name, dest, text, env_text, src["folder"], [(os.path.normpath(src["folder"]), dest)], job_id, compose
    )


def _restic_progress(job_id: str, upto: float) -> Callable[[str], None]:
    def line(text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if isinstance(msg, dict) and msg.get("message_type") == "status" and msg.get("percent_done") is not None:
            _say(job_id, float(msg["percent_done"]) * upto)

    return line


def _offsite_replace(app: str, src: dict[str, Any], ctl: _Control, job_id: str) -> str:
    """The app's folder replaced by the version's (box_restore_swap: restored whole into a stage
    first, what was there kept, the apps in it stopped for the swap); the parts that ran start again.
    Where Kiboto has no root, through the root service (_offsite_replace_by_door)."""
    from backend import runtime
    from backend.services import box_restore_swap
    from backend.services import offsite_backup as ob

    if runtime.without_root():
        return _offsite_replace_by_door(app, src, ctl, job_id)
    repo_id = str(src["repo"]["id"])
    ctl.on_cancel = lambda: ob.cancel(repo_id)
    progress = _restic_progress(job_id, 90)

    def restore_into(stage: str) -> None:
        from backend.services.jobs import job_manager

        ob.restore_contents(repo_id, src["version"], src["folder"], stage, progress)
        ctl.step()  # a Stop before the swap: the stage is dropped, the folder stays as it was
        job_manager.update(job_id, can_cancel=False)
        _say(job_id, 90, "putting_back")

    with ob.held(repo_id):
        try:
            res = box_restore_swap.replace_folder(src["folder"], restore_into, origin="app_restore")
        except ob.ResticError:
            ctl.step()
            raise
    for name in res.get("stopped") or []:
        _docker("POST", f"/containers/{name}/start")
    return "running_again" if res.get("stopped") else "stopped_kept"


def _offsite_replace_by_door(app: str, src: dict[str, Any], ctl: _Control, job_id: str) -> str:
    """Kiboto OS (feat-offsite-replace): the version put by the root service into a stage beside
    the app's folder, keeping every file's owner (offsite.restore); the app's containers stopped
    here; the root service swaps the folder's entries for the copy's, keeps what they were inside
    it and removes the stage (apps.replace_folder, app_replace_door). A Stop works until the swap."""
    import secrets

    from backend.services import app_replace_door, box_restore_swap, kept_copies
    from backend.services import offsite_backup as ob
    from backend.services.box_restore_guard import recovery_step
    from backend.services.jobs import job_manager

    folder, repo_id = str(src["folder"]), str(src["repo"]["id"])
    stage = os.path.join(os.path.dirname(folder), app_replace_door.STAGE_PREFIX + secrets.token_hex(6))
    ctl.on_cancel = lambda: ob.cancel(repo_id)
    app_replace_door.drop_old_stages(folder)
    stopped: list[str] = []
    swapped = False
    with recovery_step(), ob.held(repo_id):
        os.mkdir(stage, 0o700)
        try:
            try:
                ob.restore_keeping_owners(repo_id, src["version"], folder, stage, _restic_progress(job_id, 90))
            except ob.ResticError:
                ctl.step()  # a Stop ends here as a cancel, anything else as the error it was
                raise
            ctl.step()  # a Stop before the swap: the stage goes, the folder stays as it was
            job_manager.update(job_id, can_cancel=False)
            _say(job_id, 90, "putting_back")
            stopped = box_restore_swap.stop_apps_in(folder)
            above = box_restore_swap.stop_apps_above(folder)
            try:
                res = app_replace_door.replace(folder, stage, True)
                swapped = True
            finally:
                box_restore_swap.start_again(above)
        finally:
            if not swapped:
                app_replace_door.drop_stage(folder, stage)
                for name in stopped:  # nothing was replaced: the app runs on as it was
                    _docker("POST", f"/containers/{name}/start")
    if res.get("kept"):
        kept_copies.note(str(res["kept"]), "app_restore", app)
    for name in stopped:
        _docker("POST", f"/containers/{name}/start")
    return "running_again" if stopped else "stopped_kept"


def _drop(dest: str) -> None:
    """A copy half made, removed again (through the root service where files it made are root's)."""
    from backend.services import app_folder_remove

    try:
        app_folder_remove.remove(dest)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[App restore] the half-made copy %s could not be removed: %s", dest, e)


# ---- the copy's Compose file ----

SYSTEM = ("/var/run", "/run", "/dev", "/sys", "/proc", "/etc", "/boot", "/usr", "/lib")


def _host_ports() -> set[int]:
    """Every host port a container publishes or is set to publish, stopped ones included."""
    taken: set[int] = set()
    try:
        st, rows = _docker("GET", "/containers/json?all=1")
    except RuntimeError:
        return taken
    for row in rows if st == 200 and isinstance(rows, list) else []:
        for p in row.get("Ports") or []:
            if p.get("PublicPort"):
                taken.add(int(p["PublicPort"]))
        if row.get("State") != "running":
            st2, info = _docker("GET", f"/containers/{row.get('Id')}/json")
            binds = ((info or {}).get("HostConfig") or {}).get("PortBindings") or {} if st2 == 200 else {}
            for spec in binds.values():
                for b in spec or []:
                    if str(b.get("HostPort") or "").isdigit():
                        taken.add(int(b["HostPort"]))
    return taken


def _free_port(old: int, taken: set[int]) -> int:
    from backend.services.container_mutator import check_port_available

    p = old
    while p < 65535:
        p += 1
        if p not in taken and check_port_available(p):
            taken.add(p)
            return p
    raise RuntimeError(f"No free port was found for {old}.")


def _port(item: Any, taken: set[int], moved: dict[int, int]) -> Any:
    if isinstance(item, dict):
        pub = str(item.get("published") or "")
        if pub.isdigit():
            moved.setdefault(int(pub), _free_port(int(pub), taken))
            return {**item, "published": moved[int(pub)]}
        return item
    spec, slash, proto = str(item).partition("/")
    parts = spec.split(":")
    if len(parts) >= 2 and parts[-2].isdigit():
        moved.setdefault(int(parts[-2]), _free_port(int(parts[-2]), taken))
        parts[-2] = str(moved[int(parts[-2])])
    return ":".join(parts) + (slash + proto if slash else "")


def _bind(src: str, moved: list[tuple[str, str]], dest: str, emptied: list[str], keep: Callable[[str], bool]) -> str:
    """A folder the copy uses: the copy's own where the backup held it; a folder of another app's (or
    of the original's that the backup does not hold) becomes a new empty folder in the copy; a shared
    folder, a device or a system file stays as it is."""
    if not src.startswith("/"):
        return src
    real = os.path.normpath(src)
    for old, new in moved:
        if _inside(real, old):
            return new + real[len(old.rstrip("/")) :] if real != old else new
    if keep(real) or any(_inside(real, s) for s in SYSTEM):
        return src
    empty = os.path.join(dest, "not-in-backup", os.path.basename(real) or "folder")
    os.makedirs(empty, exist_ok=True)
    emptied.append(real)
    return empty


def _volume(item: Any, bind: Callable[[str], str]) -> Any:
    if isinstance(item, dict):
        if str(item.get("type") or "volume") == "bind":
            return {**item, "source": bind(str(item.get("source") or ""))}
        return item
    parts = str(item).split(":")
    if len(parts) >= 2 and parts[0].startswith("/"):
        parts[0] = bind(parts[0])
    return ":".join(parts)


def _labels(labels: Any, ports: dict[int, int]) -> Any:
    def fix(value: Any) -> Any:
        text = str(value)
        for old, new in ports.items():
            text = text.replace(f"[PORT:{old}]", f"[PORT:{new}]")
        return text

    if isinstance(labels, dict):
        return {k: fix(v) for k, v in labels.items() if not str(k).startswith("com.docker.compose.")}
    if isinstance(labels, list):
        return [fix(v) for v in labels if not str(v).startswith("com.docker.compose.")]
    return labels


def reshape(
    text: str, project: str, dest: str, moved: list[tuple[str, str]], keep: Callable[[str], bool], taken: set[int]
) -> tuple[str, dict[str, Any]]:
    """The app's Compose file made the copy's: its own name and containers' names, its folders the
    copy's (_bind), every published port moved to a free one. Returns the file and what changed."""
    doc = yaml.safe_load(text)
    if not isinstance(doc, dict) or not isinstance(doc.get("services"), dict):
        raise ValueError("The backup's Compose file has no services.")
    doc["name"] = project
    ports: dict[int, int] = {}
    emptied: list[str] = []
    services = doc["services"]
    for svc_name, svc in services.items():
        if not isinstance(svc, dict):
            continue
        if svc.get("container_name"):
            svc["container_name"] = project if len(services) == 1 else f"{project}-{svc_name}"
        svc["ports"] = [_port(p, taken, ports) for p in svc.get("ports") or []] or svc.get("ports")
        svc["volumes"] = [
            _volume(v, lambda s: _bind(s, moved, dest, emptied, keep)) for v in svc.get("volumes") or []
        ] or svc.get("volumes")
        if svc.get("labels"):
            svc["labels"] = _labels(svc["labels"], ports)
        for key in ("ports", "volumes"):
            if svc.get(key) is None:
                svc.pop(key, None)
    out = yaml.safe_dump(doc, sort_keys=False)
    return out, {"ports": [{"from": a, "to": b} for a, b in sorted(ports.items())], "emptied": sorted(set(emptied))}


def _keeps_shared(real: str) -> bool:
    """A folder outside every apps' folder (a shared folder, a person's media): the copy uses it as
    the app did. One inside the apps' folders is another app's, or the original's own."""
    from backend.services.app_backup import restore_roots

    return not any(_inside(real, r) for r in restore_roots())


def _make_copy(
    name: str,
    dest: str,
    text: str,
    env_text: str,
    old_base: str,
    moved: list[tuple[str, str]],
    job_id: str,
    compose_path: str = "",
) -> str:
    """The copy's Compose file written in its folder and its containers made, stopped."""
    from backend.services import compose_apply
    from backend.services.app_catalog import pull_image_blocking
    from backend.services.container_mutator import docker_request
    from backend.services.docker_stacks import elevated_reasons_for

    _say(job_id, 92, "making")
    if not text:
        return "files_only"
    if old_base.startswith("/") and not any(old == os.path.normpath(old_base) for old, _ in moved):
        moved = [*moved, (os.path.normpath(old_base), dest)]
    new_text, changed = reshape(text, name, dest, moved, _keeps_shared, _host_ports())
    path = compose_path or os.path.join(dest, "compose.yaml")
    with open(path, "w", encoding="utf-8", opener=new_file) as f:
        f.write(new_text)
    try:
        built = compose_apply.build(new_text, env_text or None, name, dest)
    except compose_apply.ComposeError as e:
        raise RuntimeError(f"The copy's files are in {dest}, but its app could not be made: {e}") from None
    res = compose_apply.create_stopped(
        built, compose_apply.Docker(docker_request, pull_image_blocking), elevated_reasons=elevated_reasons_for
    )
    if res["elevated"]:
        return "needs_review"
    if not res["ok"]:
        raise RuntimeError(f"The copy's files are in {dest}, but its app could not be made: {res['error']}")
    logger.info(
        "[App restore] copy %s made in %s; ports %s; empty %s", name, dest, changed["ports"], changed["emptied"]
    )
    return "copy_made"
