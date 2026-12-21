"""Encrypting a shared folder that has files (fconv-1): its files are copied into a new encrypted
folder, the copy is checked, and only then is the shared folder switched over to it.

Off unless an administrator starts it for one shared folder (shares:manage). The steps, each a job
that can be stopped and goes on later from where it was (folder_convert_state keeps the record):
1. Check: what may not be encrypted is refused, the files are counted, and the free space on the
   pool must hold a second copy (with room to spare).
2. Start, with the new folder's password: the encrypted folder is made beside the old one (on ZFS
   a dataset in the pool's own folder, elsewhere gocryptfs), with its recovery key shown once, for
   the people who can open the shared folder now. Then the files are copied (folder_copy).
3. Switch over: Samba and NFS stop serving the old folder, what changed meanwhile is copied, the
   copy is compared with it, its owners are given back, and then the shared folder (its name, its
   people, its SMB and NFS settings, its limit) points at the encrypted folder.

Never deleted: the old folder stays where it was, shared no more, until a person deletes it; its
snapshots and backups still hold its files unencrypted, and Kiboto says so. A copy that is not
switched to is never deleted either: it can be kept as a shared folder of its own.

Refused: a folder shown from two pools (merged), one open to guests, a Time Machine folder, one
exported over NFS where gocryptfs would encrypt it, one an app uses, people's private folders, one
already encrypted or holding an encrypted folder, and a pool's own folder."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.config import logger
from backend.errors import SaidError
from backend.services import folder_convert_state as cs
from backend.services import folder_copy

KIND = "folder_encrypt"
RESERVE = 1 << 30  # room left on the pool after the copy
SPARE = 1.05  # the copy takes a little more than the files (encryption, metadata)
PER_ENTRY = 4096
OWNERS_SECS = 6 * 3600  # owners given back by the host door, folder by folder
OLD_COPIES = (
    "Snapshots and backups made before still hold the files unencrypted, and so does the old folder until you "
    "delete it."
)
_runs: dict[str, _Run] = {}
_runs_lock = threading.Lock()


class ConvertError(Exception):
    """Something the person is told: `key` names the sentence for the screen."""

    def __init__(self, message: str, key: str = "failed"):
        super().__init__(message)
        self.key = key


@dataclass
class _Run:
    share: str
    phase: str
    stop: threading.Event = field(default_factory=threading.Event)
    job_id: str = ""
    committed: bool = False  # switching: past the point where stopping would leave it half done
    last: float = 0.0


def _no(key: str, text: str) -> None:
    raise ConvertError(text, key)


# --- the shared folder and where its copy goes -----------------------------------------------------
def _source(share: str) -> dict[str, Any]:
    """{"path", "smb", "nfs"}: the shared folder's settings; KeyError when there is none."""
    from backend.services.nfs_engine import get_nfs_engine
    from backend.services.samba_engine import get_samba_engine

    cfg = get_samba_engine().get_share(share)
    try:
        rule = get_nfs_engine().get_export(share)
    except (OSError, RuntimeError, ValueError):
        rule = None
    path = cfg.path if cfg else rule.path if rule else ""
    if not path:
        raise KeyError(share)
    return {"path": os.path.normpath(path), "smb": cfg, "nfs": rule}


def _taken(name: str, parent: str) -> bool:
    from backend.services import encrypted_share_state as st
    from backend.services import folder_zfs_shares
    from backend.services.nfs_engine import get_nfs_engine
    from backend.services.samba_engine import get_samba_engine

    path = os.path.join(parent, name)
    if os.path.lexists(path) or os.path.lexists(st.cipher_root(path)):
        return True
    if get_samba_engine().get_share(name) or name in st.record() or folder_zfs_shares.path_of(name):
        return True
    try:
        return get_nfs_engine().get_export(name) is not None
    except (OSError, RuntimeError, ValueError):
        return True


def _free_name(share: str, parent: str) -> str:
    from backend.services import folder_zfs

    base = re.sub(r"[^A-Za-z0-9_.-]+", "-", share).strip("-.")[:48] or "folder"
    for i in range(1, 50):
        name = f"{base}-encrypted" + ("" if i == 1 else f"-{i}")
        if folder_zfs.NAME.match(name) and not _taken(name, parent):
            return name
    raise ConvertError("No free name was found for the encrypted copy.", "name")


def _plan(share: str, path: str) -> dict[str, Any]:
    """Which engine encrypts the copy and where it goes: {"engine", "pool", "parent", "dest_name"}."""
    from backend.hardware.pal.generic_linux import fs_of
    from backend.services import encrypted_shares as es
    from backend.services import folder_zfs_shares

    for p in folder_zfs_shares.pools():
        if path == p["path"]:
            _no("pool_top", "A pool's own folder can't be encrypted: choose a shared folder inside it.")
        if path.startswith(p["path"] + os.sep):
            return {"engine": "zfs", "pool": p["name"], "parent": p["path"], "dest_name": _free_name(share, p["path"])}
    parent = os.path.dirname(path)
    if fs_of(parent) == "zfs":
        _no("zfs_closed", "The ZFS pool this folder is on is not open here.")
    why = es.why_not_here()
    if why:
        _no(why, es.WHY_NOT[why])
    return {"engine": "gocryptfs", "pool": "", "parent": parent, "dest_name": _free_name(share, parent)}


def _apps(path: str) -> None:
    from backend.services import share_quiet

    try:
        apps = share_quiet.apps_on(path)
    except share_quiet.NotQuiet as e:
        raise ConvertError(str(e), "apps_unknown") from None
    if apps:
        names = ", ".join(a["name"] for a in apps[:5])
        _no("apps", f"Apps use this folder ({names}): an encrypted folder is not for apps. Stop using it there first.")


def check(share: str) -> dict[str, Any]:
    """Everything that refuses an encryption by copying, in the order a person can fix them; the
    shared folder's settings and the plan for its copy when nothing does. KeyError for no share."""
    from backend import encrypted_places, merged_folders
    from backend.fsutil import ENCRYPTED_HIDDEN_NAMES
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import encrypted_shares as es
    from backend.services import folder_zfs_shares
    from backend.services.samba_engine import SambaShareConfig

    adapter = get_storage_platform()
    if adapter.get_capabilities().is_observer_mode or not callable(getattr(adapter, "make_share_folder", None)):
        _no("not_here", "Shared folders are encrypted only where Kiboto runs the storage and file sharing.")
    src = _source(share)
    path, cfg = src["path"], src["smb"]
    if es.state(share) or folder_zfs_shares.path_of(share) or encrypted_places.inside_encrypted(path, resolve=False):
        _no("encrypted", "This shared folder is encrypted already.")
    if share == "homes" or share.startswith("homes."):
        _no("private", "People's private folders are not encrypted this way.")
    if cfg is not None and cfg.guest_ok:
        _no("guests", "A shared folder open to guests can't be encrypted: make it private first.")
    if cfg is not None and cfg.timemachine:
        _no("timemachine", "A Time Machine folder can't be encrypted here: Time Machine encrypts its own backups.")
    if merged_folders.of(path) is not None:
        _no("merged", "A folder shown from two pools can't be encrypted.")
    if not os.path.isdir(path) or os.path.islink(path):
        _no("missing", "The shared folder's folder is not there (is its pool away?).")
    if any(p.startswith(path + os.sep) for p in encrypted_places.places()) or any(
        os.path.lexists(os.path.join(path, n)) for n in ENCRYPTED_HIDDEN_NAMES
    ):
        _no("has_encrypted", "This shared folder holds an encrypted folder: it can't be encrypted as a whole.")
    try:
        SambaShareConfig.refuse_new_path(path)
    except (SaidError, ValueError):
        _no("private", "This shared folder holds people's private folders: it can't be encrypted.")
    plan = _plan(share, path)
    if plan["engine"] == "gocryptfs" and src["nfs"] is not None:
        _no("nfs", "An encrypted shared folder on this pool is shared over SMB only: turn NFS off for it first.")
    _apps(path)
    return {**src, **plan}


# --- the jobs ----------------------------------------------------------------------------------------
def _busy(share: str) -> None:
    with _runs_lock:
        if share in _runs:
            _no("busy", "This shared folder is being encrypted already.")
        if _runs:
            _no("busy_other", "Another shared folder is being encrypted: one at a time.")


def _start(share: str, by: str, phase: str, work: Callable[[_Run], None]) -> _Run:
    from backend.services.jobs import job_manager

    run = _Run(share, phase)
    with _runs_lock:
        if _runs:
            _no("busy_other", "Another shared folder is being encrypted: one at a time.")
        _runs[share] = run
    job = job_manager.register(
        KIND,
        f"Encrypt the shared folder {share}",
        owner=by or None,
        cancel=lambda: _stop(run),
        title_id="jobs.t.folder_encrypt",
        title_params={"name": share},
    )
    run.job_id = job.id
    cs.put(share, state=phase, job_id=job.id, error=None, error_key=None)
    _spawn(run, work)
    return run


def _spawn_thread(run: _Run, work: Callable[[_Run], None]) -> None:
    threading.Thread(target=_work, args=(run, work), name="FolderEncrypt", daemon=True).start()


_spawn = _spawn_thread  # tests (conftest) start none unless they ask for it


def _stop(run: _Run) -> bool:
    if run.committed:
        return False
    run.stop.set()
    return True


def _work(run: _Run, work: Callable[[_Run], None]) -> None:
    from backend.services.jobs import job_manager

    try:
        work(run)
        job_manager.finish(run.job_id, "done")
    except folder_copy.Stopped:
        cs.put(run.share, state="stopped")
        job_manager.finish(run.job_id, "cancelled")
    except (ConvertError, OSError, ValueError, RuntimeError, LookupError) as e:
        key = getattr(e, "key", "failed")
        logger.warning("[Storage] Encrypting %s stopped: %s", run.share, e)
        cs.put(run.share, state="failed", error=str(e)[:500], error_key=key)
        job_manager.finish(run.job_id, "error", error=str(e)[:500])
    finally:
        with _runs_lock:
            if _runs.get(run.share) is run:
                del _runs[run.share]


def _progress(run: _Run, total: int) -> Callable[[folder_copy.Tally], None]:
    from backend.services.jobs import job_manager

    def tell(t: folder_copy.Tally) -> None:
        now = time.monotonic()
        if now - run.last < 1.0:
            return
        run.last = now
        pct = round(min(99.0, 100.0 * t.done_bytes / total), 1) if total else None
        job_manager.update(run.job_id, percent=pct, detail=f"{t.files} files")
        cs.put(run.share, copied_files=t.files, copied_bytes=t.done_bytes)

    return tell


# --- 1. checking and counting ----------------------------------------------------------------------------
def start_check(share: str, by: str) -> dict[str, Any]:
    _busy(share)
    rec = cs.get(share) or {}
    if rec.get("dest") and rec.get("state") != "done":
        _no("has_copy", "An encrypted copy of this folder is made already: go on with it, or keep it.")
    info = check(share)
    cs.drop(share)
    fields = {k: info[k] for k in ("path", "engine", "pool", "parent", "dest_name")}
    cs.put(share, state="measuring", by=by, **fields)
    _start(share, by, "measuring", lambda run: _measure(run, info))
    return status(share) or {}


def _measure(run: _Run, info: dict[str, Any]) -> None:
    t = folder_copy.measure(info["path"], run.stop.is_set)
    need = int(t.bytes * SPARE) + PER_ENTRY * (t.files + t.dirs + t.links) + RESERVE
    free = shutil.disk_usage(info["parent"]).free
    cs.put(run.share, state="measured" if free >= need else "no_room", need=need, free=free, counted=t.as_dict())


# --- 2. the encrypted folder made, and the copy -----------------------------------------------------------
def _levels(share: str) -> dict[str, str]:
    """{person: "read" or "write"} of everyone who opens the shared folder now."""
    from backend.services.share_access import who_can_open
    from backend.users_db import list_users

    found = who_can_open(list_users())
    row = next((s for s in found["shares"] if s["name"] == share), {"people": []})
    return {str(p["username"]): str(p["level"]) for p in row["people"] if p.get("level") in ("read", "write")}


def _people(share: str, by: str) -> list[str]:
    """Who opens the copy: whoever opens the shared folder now, and the administrator encrypting it."""
    return list(dict.fromkeys([u for u in (by, *_levels(share)) if u]))


def _make_copy(info: dict[str, Any], password: str, people: list[str]) -> dict[str, Any]:
    """The encrypted folder for the copy, open: {"dest", "recovery_key", "unlocked"}."""
    from backend import owned

    if info["engine"] == "zfs":
        from backend.services import folder_zfs, folder_zfs_shares

        folder_zfs.check_password(password)
        try:
            made = folder_zfs_shares.make(info["pool"], info["dest_name"], password, people or None)
        except (RuntimeError, LookupError) as e:
            raise ConvertError(f"The encrypted folder was not made: {e}") from None
        owned.to_people(made["path"], "nobody", "users", 0o775)  # the copy is written as the file server writes
        return {"dest": made["path"], "recovery_key": made["recovery_key"], "unlocked": True}
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import encrypted_shares as es

    dest = os.path.join(info["parent"], info["dest_name"])
    try:
        es.refuse_new(dest)
    except ValueError as e:
        raise ConvertError(str(e), getattr(e, "key", "failed")) from None
    es.check_password(password)
    es.prepare(info["dest_name"], dest, people or None)
    try:
        get_storage_platform().make_share_folder(dest, 0)  # type: ignore[attr-defined]
        made = es.create(info["dest_name"], password, 0)
    except (OSError, ValueError, RuntimeError, KeyError, es.EncryptedShareError) as e:
        es.abandon(info["dest_name"])
        raise ConvertError(f"The encrypted folder was not made: {e}") from None
    return {"dest": dest, "recovery_key": made["recovery_key"], "unlocked": bool(made.get("unlocked"))}


def begin(share: str, password: str, by: str) -> dict[str, Any]:
    """The encrypted folder made (its recovery key comes back, shown this once) and the copy started."""
    _busy(share)
    rec = cs.get(share) or {}
    if rec.get("state") != "measured":
        _no("not_measured", "Check the folder and its free space first.")
    info = check(share)
    if info["path"] != rec.get("path") or info["engine"] != rec.get("engine"):
        _no("changed", "The shared folder changed since it was checked: check it again.")
    if shutil.disk_usage(info["parent"]).free < int(rec.get("need") or 0):
        cs.put(share, state="no_room")
        _no("no_room", "There is no longer room on the pool for the copy.")
    made = _make_copy(info, password, _people(share, by))
    cs.put(share, dest=made["dest"], dest_name=info["dest_name"], started=time.time())
    logger.info("[Storage] Encrypting %s by copying it into %s", share, made["dest"])
    _start(share, by, "copying", _copy)
    return {"name": share, "recovery_key": made["recovery_key"], "dest": made["dest"], "unlocked": made["unlocked"]}


def _dest_open(rec: dict[str, Any]) -> bool:
    from backend.services import encrypted_share_state as st
    from backend.services import folder_zfs_state

    dest = str(rec.get("dest") or "")
    if rec.get("engine") == "zfs":
        return os.path.isdir(dest) and not folder_zfs_state.locked(dest)
    return st.is_open(dest)


def _copy(run: _Run) -> None:
    rec = cs.get(run.share) or {}
    if not _dest_open(rec):
        _no("dest_locked", "The encrypted copy is locked: unlock it to go on.")
    total = int((rec.get("counted") or {}).get("bytes") or 0)
    t = folder_copy.copy_tree(rec["path"], rec["dest"], run.stop.is_set, _progress(run, total))
    cs.put(run.share, state="copied", copied=t.as_dict(), copied_files=t.files, copied_bytes=t.done_bytes)


def go_on(share: str, by: str, secret: str = "") -> dict[str, Any]:
    """A stopped, failed or finished copy goes on (the encrypted copy unlocked first with `secret`
    when it is locked): what is copied already is not copied again."""
    _busy(share)
    rec = cs.get(share) or {}
    if not rec.get("dest") or rec.get("state") not in ("stopped", "failed", "copied"):
        _no("nothing", "There is no copy to go on with.")
    check(share)
    if not _dest_open(rec):
        if not secret:
            _no("dest_locked", "The encrypted copy is locked: type its password or recovery key to go on.")
        _unlock_copy(rec, secret)
    _start(share, by, "copying", _copy)
    return status(share) or {}


def _unlock_copy(rec: dict[str, Any], secret: str) -> None:
    from backend.services import encrypted_shares as es
    from backend.services import folder_zfs_shares

    try:
        if rec.get("engine") == "zfs":
            folder_zfs_shares.unlock(str(rec["dest_name"]), secret)
        else:
            es.unlock(str(rec["dest_name"]), secret)
    except es.EncryptedShareError as e:
        raise ConvertError(str(e), e.key) from None


# --- 3. the switch-over -------------------------------------------------------------------------------------
def switch(share: str, by: str) -> dict[str, Any]:
    _busy(share)
    rec = cs.get(share) or {}
    if rec.get("state") != "copied":
        _no("not_copied", "The copy is not finished yet.")
    if int((rec.get("copied") or {}).get("problems_n") or 0):
        _no("problems", "Some files were not copied: fix them and go on with the copy first.")
    check(share)
    if not _dest_open(rec):
        _no("dest_locked", "The encrypted copy is locked: unlock it to go on.")
    _start(share, by, "switching", _switch)
    return status(share) or {}


def _serve_again(close: bool = False) -> None:
    from backend.services.nfs_engine import get_nfs_engine
    from backend.services.samba_engine import get_samba_engine

    try:
        eng = get_samba_engine()
        eng.generate_and_save_conf()
        eng.reload_service(close_sessions=close)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Storage] Samba was not told about the switch-over: %s", e)
    try:
        get_nfs_engine().apply_exports()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Storage] NFS was not told about the switch-over: %s", e)


def _switch(run: _Run) -> None:
    rec = cs.get(run.share) or {}
    src, dest = str(rec["path"]), str(rec["dest"])
    cs.hold(src)
    try:
        _serve_again(close=True)  # nobody writes to the old folder from now on
        t = folder_copy.copy_tree(src, dest, run.stop.is_set)
        if t.problems_n:
            raise ConvertError("Some files could not be copied: " + "; ".join(t.problems[:3]), "problems")
        same = folder_copy.verify(src, dest, run.stop.is_set)
        cs.put(run.share, checked=same.as_dict())
        if same.problems_n:
            raise ConvertError("The copy is not the same as the folder: " + "; ".join(same.problems[:3]), "not_same")
        run.committed = True
        _give_owners(src, dest)
        _repoint(run.share, rec)
    finally:
        cs.release(src)
        _serve_again()
    cs.put(run.share, state="done", old=src, done_at=time.time())
    logger.warning("[Storage] %s is encrypted now; its old folder %s is kept, shared no more", run.share, src)


def _give_owners(src: str, dest: str) -> None:
    """The copy's files get the old folder's owners, as root (the host door's files.like_source,
    entry by entry: each is a file the web process made), and the top folder the file server's."""
    import pwd

    from backend import door, owned

    for name in sorted(os.listdir(src)):
        if name in folder_copy.SKIP or not os.path.lexists(os.path.join(dest, name)):
            continue
        if os.geteuid() == 0:
            owned.like_source(os.path.join(src, name), os.path.join(dest, name))
            continue
        try:
            door.call(
                "files.like_source", src=os.path.join(src, name), dst=os.path.join(dest, name), timeout=OWNERS_SECS
            )
        except (OSError, door.DoorError) as e:
            raise ConvertError(f"The files' owners could not be given back: {e}", "owners") from None
    top = os.lstat(src)
    try:
        user = pwd.getpwuid(top.st_uid).pw_name if top.st_uid else "nobody"
    except KeyError:
        user = "nobody"
    owned.to_people(dest, user, "users", top.st_mode & 0o777)
    if folder_copy.owners_differ(src, dest):
        raise ConvertError("The files' owners could not be given back.", "owners")


def _rename(rec: dict[str, Any], old: str, new: str) -> None:
    from backend.services import encrypted_shares as es
    from backend.services import folder_zfs_shares

    if rec.get("engine") == "zfs":
        folder_zfs_shares.rename_share(old, new)
    else:
        es.rename(old, new)


def _repoint(share: str, rec: dict[str, Any]) -> None:
    """The shared folder is the encrypted one now: its encrypted folder's record takes its name, and
    Samba (and NFS, on ZFS) point at it. Undone when Samba refuses."""
    from backend.services.nfs_engine import get_nfs_engine
    from backend.services.samba_engine import get_samba_engine

    dest, temp, zfs = str(rec["dest"]), str(rec["dest_name"]), rec.get("engine") == "zfs"
    eng = get_samba_engine()
    cfg = eng.get_share(share)
    _rename(rec, temp, share)
    try:
        if cfg is not None:
            changes: dict[str, Any] = {"path": dest} if zfs else {"path": dest, "previous_versions": False}
            eng.add_or_update_share(cfg.model_copy(update=changes))
        rule = get_nfs_engine().get_export(share) if zfs else None
        if rule is not None:
            get_nfs_engine().add_or_update_export(rule.model_copy(update={"path": dest}))
    except (OSError, RuntimeError, ValueError) as e:
        _rename(rec, share, temp)
        if cfg is not None:
            try:
                eng.add_or_update_share(cfg)
            except (OSError, RuntimeError, ValueError) as again:
                logger.error("[Storage] %s was not pointed back at its old folder: %s", share, again)
        raise ConvertError(f"The shared folder could not be switched over: {e}") from None
    _carry_limit(share, dest, zfs)
    if not zfs:
        from backend.services import snapshot_service

        snapshot_service.delete_schedule(share)  # a snapshot of its place holds only the locked folder


def _carry_limit(share: str, dest: str, zfs: bool) -> None:
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import encrypted_share_state as st
    from backend.services import share_limits

    gb = share_limits.limit_gb(share)
    setter = getattr(get_storage_platform(), "set_share_limit", None)
    if not gb or not callable(setter):
        return
    try:
        setter(dest if zfs else st.cipher_root(dest), gb << 30)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Storage] %s's size limit was not set on its encrypted folder: %s", share, e)


# --- stopping, and what is left ---------------------------------------------------------------------------
def cancel(share: str) -> dict[str, Any]:
    with _runs_lock:
        run = _runs.get(share)
    if run is None:
        _no("not_running", "Nothing is running for this folder.")
    elif not _stop(run):
        _no("too_late", "The switch-over is finishing: it can't be stopped now.")
    return {"name": share, "stopping": True}


def keep_copy(share: str) -> dict[str, Any]:
    """The copy that was not switched to becomes a shared folder of its own (private, SMB, for the
    same people); the old one stays as it was. Nothing is deleted."""
    from backend.services.samba_engine import SambaShareConfig, get_samba_engine, refresh_access
    from backend.services.share_access import grant_many

    rec = cs.get(share) or {}
    if share in _runs:
        _no("busy", "Stop the copy first.")
    if not rec.get("dest") or rec.get("state") == "done":
        _no("nothing", "There is no copy to keep.")
    name = str(rec["dest_name"])
    get_samba_engine().add_or_update_share(
        SambaShareConfig(name=name, path=str(rec["dest"]), comment=f"Encrypted copy of {share}", guest_ok=False)
    )
    levels = _levels(share)
    if levels:
        grant_many(name, levels)
    refresh_access()
    cs.drop(share)
    return {"name": share, "kept_as": name}


def dismiss(share: str) -> bool:
    """The record of a check, or of a finished switch-over, put away. A copy not switched to is kept."""
    rec = cs.get(share)
    if rec is None:
        return False
    if share in _runs:
        _no("busy", "Stop it first.")
    if rec.get("dest") and rec.get("state") != "done":
        _no("has_copy", "An encrypted copy was made: switch over to it, or keep it as a shared folder of its own.")
    return cs.drop(share)


# --- what the page shows ------------------------------------------------------------------------------------
def status(share: str) -> dict[str, Any] | None:
    running = share in _runs  # before the record: a job that ends in between has written its end
    rec = cs.get(share)
    if rec is None:
        return None
    state = str(rec.get("state"))
    if state in cs.RUNNING and not running:  # Kiboto restarted while it ran
        state = _settle(share, rec)
    counted = rec.get("counted") or {}
    total = int(counted.get("bytes") or 0)
    done = int(rec.get("copied_bytes") or 0)
    keys = ("path", "engine", "dest", "dest_name", "need", "free", "error", "error_key", "old", "job_id")
    out: dict[str, Any] = {k: rec.get(k) for k in keys if rec.get(k) is not None}
    out.update(
        state=state,
        running=running,
        counted=counted,
        copied=rec.get("copied") or {},
        copied_files=int(rec.get("copied_files") or 0),
        percent=round(min(100.0, 100.0 * done / total), 1) if total else None,
        dest_open=bool(rec.get("dest")) and _dest_open(rec),
    )
    if state == "done":
        out["note"] = OLD_COPIES
    return out


def _settle(share: str, rec: dict[str, Any]) -> str:
    """A job that a restart cut off: stopped where it was. A switch-over cut off is undone where it
    was half done (the shared folder still points at its old folder), or finished when it was not."""
    from backend.services.samba_engine import get_samba_engine

    state = "stopped"
    if rec.get("state") == "switching":
        cfg = get_samba_engine().get_share(share)
        if cfg is not None and os.path.normpath(cfg.path) == rec.get("dest"):
            state = "done"
        else:
            with contextlib.suppress(KeyError, ValueError):  # not renamed yet
                _rename(rec, share, str(rec.get("dest_name")))
    cs.put(share, state=state, old=rec.get("path") if state == "done" else None)
    return state


def on_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The share list's rows, for an administrator: each folder's encryption by copying, and open at
    start on the encrypted ones."""
    from backend.services import folder_seal

    found = cs.record()
    offered = folder_seal.offered()
    out = []
    for r in rows:
        name = str(r.get("name") or "")
        r = {**r, "conversion": status(name) if name in found else {"state": ""}}
        if isinstance(r.get("encryption"), dict):
            r["encryption"] = {**r["encryption"], "manage": True, "seal_offered": offered}
        out.append(r)
    return out
