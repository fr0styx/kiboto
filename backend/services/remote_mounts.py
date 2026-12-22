"""Cloud folders mounted when opened and let go when idle (ADR 0021).

- Opening a remote in the File Explorer mounts it if it is not (`open_remote`).
- A remote mounted that way and not used for IDLE_MINUTES (no listing, preview, copy or open file:
  remote_guard.touch) is unmounted, so it stops asking its cloud for changes every minute.
- A remote an admin mounted on the Cloud drives page stays mounted ("kept": apps may read it).
- After a restart, the shared remotes and servers that were mounted before are mounted again
  (unless their record says not to); a person's own accounts are not, until they open them.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from backend.services import remote_guard, remote_meta

logger = logging.getLogger("Kiboto.CloudFolders")

IDLE_MINUTES = 15
SWEEP_SECS = 60.0

_opened: dict[tuple[str, str], float] = {}  # mounted by opening: let go when idle
_lock = threading.Lock()


def _key(owner: str, name: str) -> str:
    return f"{owner}/{name}" if owner else name


def engine_for(owner: str) -> Any:
    from backend.services import rclone_engine

    return rclone_engine.person_engine(owner) if owner else rclone_engine.get_rclone_engine()


note_error = remote_guard.note_error  # kept by remote_guard, which reads files and must not import this
last_error = remote_guard.last_error


def _remember_mounted(owner: str, name: str, on: bool, kept: bool | None = None) -> None:
    """What comes back after a restart: shared remotes and servers only."""
    if owner:
        return

    def apply(data: dict[str, Any]) -> None:
        mounted = set(data["mounted"])
        (mounted.add if on else mounted.discard)(name)
        data["mounted"] = sorted(mounted)
        if kept is not None:
            keep = set(data["kept"])
            (keep.add if kept else keep.discard)(name)
            data["kept"] = sorted(keep)

    remote_meta.change(apply)


def remember_kept(name: str, mounted: bool, remote_path: str | None = None) -> None:
    """An admin mounted or unmounted a remote on the Cloud drives page: kept until unmounted (and
    the folder of the drive it shows, so copies by rclone start from the same place)."""
    with _lock:
        _opened.pop(("", name), None)
    _remember_mounted("", name, mounted, kept=mounted)
    if mounted and remote_path is not None:

        def apply(data: dict[str, Any]) -> None:
            entry = dict(data["remotes"].get(name) or {})
            entry["remote_path"] = str(remote_path or "")
            data["remotes"][name] = entry

        remote_meta.change(apply)


def _mount(owner: str, name: str) -> dict[str, Any]:
    server = None if owner else remote_meta.server(name)
    if server is not None:
        from backend.services import nfs_client

        return nfs_client.mount(name, server.get("server", ""), server.get("export", ""), bool(server.get("read_only")))
    entry = {} if owner else remote_meta.record(name)
    friend = remote_meta.friend_of(entry)
    if friend is not None:  # a friend's shared folder (ADR 0028 F6): its relay first; read only when given so
        from backend.services import fed_folders_relay

        fed_folders_relay.ensure()
    read_only = bool(entry.get("read_only")) or bool(friend and friend.get("level") != "write")
    return engine_for(owner).mount_remote(name, str(entry.get("remote_path") or ""), "writes", read_only=read_only)


def _unmount(owner: str, name: str) -> dict[str, Any]:
    if not owner and remote_meta.server(name) is not None:
        from backend.services import nfs_client

        return nfs_client.unmount(name)
    return engine_for(owner).unmount_remote(name)


def _still_away_from_here(owner: str, name: str) -> None:
    """A person's own account is checked again before each mount, not only when it was connected:
    rclone looks a server's name up again each time, and a name the person controls may point at
    this machine or an app on it by now (R5-SECSTORE-7). ValueError when it does."""
    remote_guard.away_from_here(owner, name)


def mount_error(name: str, err: BaseException) -> Any:
    """The API's answer for a mount that failed: "the NAS couldn't start the mount" when it failed
    on this machine (rclone_engine.mount_not_started; never blamed on the remote), else "can't reach
    it right now". The detail stays in the English sentence (Details) and the log."""
    from backend.errors import ApiError, said
    from backend.services import rclone_engine

    if rclone_engine.mount_not_started(err):
        detail = str(err).split(": ", 1)[1] if ": " in str(err) else str(err)
        return ApiError(
            503,
            f"{rclone_engine.NOT_STARTED} for {name}: {detail}",
            "mount_not_started",
            said("cloudf_not_started", name=name),
        )
    return ApiError(
        502, f"Can't reach {name} right now: {err}", "cloud_unreachable", said("cloudf_unreachable", name=name)
    )


def open_remote(owner: str, name: str, may_reach_here: bool = True) -> dict[str, Any]:
    """Mounts a remote for the person who opens it (their access was checked by the caller);
    already mounted: nothing to do. Its use is noted either way. A person's own account that may
    not reach this machine (`may_reach_here` False: not an admin) is checked again first."""
    path = remote_guard.mount_root(owner, name)
    try:
        if owner and not may_reach_here:
            _still_away_from_here(owner, name)
        res = _mount(owner, name)
    except (RuntimeError, ValueError, OSError) as e:
        note_error(owner, name, str(e))
        logger.warning("[CloudFolders] %s could not be opened: %s", _key(owner, name), e)
        raise
    remote_guard.clear_error(owner, name)
    if res.get("status") != "already_mounted":
        with _lock:
            _opened[(owner, name)] = time.monotonic()
        _remember_mounted(owner, name, True)
    remote_guard.touch(path)
    return {"status": res.get("status") or "mounted", "path": path}


def idle_ones(now: float | None = None, minutes: float | None = None) -> list[tuple[str, str]]:
    """The remotes mounted by opening that nobody used for the idle time."""
    now = time.monotonic() if now is None else now
    limit = (IDLE_MINUTES if minutes is None else minutes) * 60
    with _lock:
        opened = dict(_opened)
    out = []
    for (owner, name), since in opened.items():
        used = max(since, remote_guard.last_used(owner, name) or 0.0)
        if now - used >= limit:
            out.append((owner, name))
    return out


def sweep(now: float | None = None) -> list[str]:
    """Unmounts the idle ones; returns what was let go."""
    gone = []
    for owner, name in idle_ones(now):
        try:
            _unmount(owner, name)
        except (RuntimeError, ValueError, OSError) as e:  # busy (a file open): tried again next time
            logger.info("[CloudFolders] %s stays mounted for now: %s", _key(owner, name), e)
            continue
        with _lock:
            _opened.pop((owner, name), None)
        remote_guard.forget(owner, name)
        _remember_mounted(owner, name, False)
        gone.append(_key(owner, name))
    if gone:
        logger.info("[CloudFolders] let go after %d idle minutes: %s", IDLE_MINUTES, ", ".join(gone))
    return gone


def mount_at_start() -> list[str]:
    """The shared remotes and servers that were mounted before the restart, mounted again (those an
    admin kept stay kept; the others are let go again when idle)."""
    data = remote_meta.load()
    back = []
    for name in data["mounted"]:
        entry = data["remotes"].get(name) or data["servers"].get(name) or {}
        if entry.get("auto_mount") is False:
            continue
        try:
            res = _mount("", name)
        except (RuntimeError, ValueError, OSError) as e:
            note_error("", name, str(e))
            logger.warning("[CloudFolders] %s did not come back after the restart: %s", name, e)
            continue
        if name not in data["kept"] and res.get("status") != "already_mounted":
            with _lock:
                _opened[("", name)] = time.monotonic()
        back.append(name)
    return back


def daemon(stop: threading.Event | None = None, tick: float = SWEEP_SECS) -> None:
    """The supervised thread "CloudFolders": the mounts of before the restart, then the idle sweep."""
    from backend.services.supervisor import beat

    stop = stop or threading.Event()
    beat("CloudFolders")
    try:
        mount_at_start()
    except (RuntimeError, ValueError, OSError):
        logger.warning("[CloudFolders] could not mount the remotes of before the restart", exc_info=True)
    while not stop.wait(tick):
        beat("CloudFolders")
        sweep()


def state_of(owner: str, name: str, mounted: bool) -> str:
    """connected / on_open (mounted when opened) / unreachable (the last open or read failed)."""
    if last_error(owner, name):
        return "unreachable"
    return "connected" if mounted else "on_open"


def let_go_of_person(owner: str) -> list[str]:
    """An account about to be deleted: every one of its own cloud accounts unmounted (while its
    settings file can still be found). Returns what stays mounted (busy); the delete goes on."""
    name = str(owner or "").lower()
    stuck = []
    for remote in sorted(remote_meta.person_remotes(name)):
        try:
            engine_for(name).unmount_remote(remote)
        except (RuntimeError, ValueError, OSError) as e:
            logger.warning("[CloudFolders] %s stays mounted after its account was deleted: %s", _key(name, remote), e)
            stuck.append(remote)
        with _lock:
            _opened.pop((name, remote), None)
        remote_guard.forget(name, remote)
        remote_guard.clear_error(name, remote)
    return stuck


def forget_person(owner: str, user_id: str) -> None:
    """A deleted account: its own cloud accounts' settings and cache removed, its name off every
    list, and nothing kept for it in this process (a new account with the name starts empty)."""
    from backend.services import rclone_engine, share_access

    try:
        remote_meta.forget_person(owner, user_id)
    except (ValueError, OSError):
        logger.warning("[CloudFolders] the cloud accounts of %s could not all be removed", owner, exc_info=True)
    rclone_engine.drop_person_engine(owner)
    share_access.invalidate()
