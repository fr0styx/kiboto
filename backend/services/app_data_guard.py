"""An app's own folders kept before an update, and put back when the update is taken back.

A snapshot of every share holding the folders when each is on btrfs or ZFS (through the storage
platform; named "<share>@kb-update-<app>-<time>", kept as long as the update's way back), else the
app backup Kiboto already makes. Used by safe_update and by the way back (app_way_back).
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

logger = logging.getLogger(__name__)

SNAPSHOT_FS = ("btrfs", "zfs")
_FAILS = (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError)


def _docker(method: str, path: str) -> tuple[int, Any]:
    from backend.services.container_mutator import docker_request

    return docker_request(method, path)


def inspect(cid: str) -> dict[str, Any]:
    """A container's inspect answer ({} when there is none)."""
    from backend.services.compose_synthesizer import fetch_container_raw_inspect

    info = fetch_container_raw_inspect(cid)
    return info if isinstance(info, dict) else {}


def _pal() -> Any:
    from backend.hardware.pal_storage import get_storage_platform

    return get_storage_platform()


def _share_of(path: str, shares: list[tuple[str, str]]) -> tuple[str, str] | None:
    """(share, folder inside it) for a path on one of the shares; the deepest share wins."""
    import os

    real = os.path.realpath(path)
    best: tuple[str, str] | None = None
    for name, mount in shares:
        if real == mount or real.startswith(mount.rstrip("/") + "/"):
            if best is None or len(mount) > len(dict(shares)[best[0]]):
                best = (name, os.path.relpath(real, mount).replace(os.sep, "/"))
    return best


def _pool_of(pal: Any, share: str) -> str:
    where = getattr(pal, "snapshot_pool_of", None)
    found = where(share) if callable(where) else ""
    if found:
        return str(found)
    pools = pal.list_pools() or []
    return str(pools[0].id) if pools else "default"


def _snapshot_name(share: str, app: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", app)[:40] or "app"
    return f"{share}@kb-update-{slug}-{time.strftime('%Y%m%d-%H%M%S')}"


def snapshot_folders(app: str, folders: list[str], pal: Any = None) -> dict[str, Any] | None:
    """A snapshot of every share holding the app's folders, when each is on btrfs or ZFS; None when
    any folder can't be covered that way (the app backup is made instead)."""
    import os

    from backend.services import snapshot_service

    pal = pal or _pal()
    if not folders or not snapshot_service.availability(pal)[0]:
        return None
    shares = [(str(s.name), os.path.realpath(str(s.mountpoint))) for s in pal.list_shares() if s.mountpoint]
    fs_of = {str(p.id): str(p.fs_type or "") for p in pal.list_pools() or []}
    wanted: dict[str, list[str]] = {}
    for folder in folders:
        where = _share_of(folder, shares)
        if where is None or where[1] in (".", ""):
            return None  # outside every share, or a whole share: not one app's folder to put back
        wanted.setdefault(where[0], []).append(where[1])
    taken: list[dict[str, Any]] = []
    for share, rels in wanted.items():
        pool_id = _pool_of(pal, share)
        if fs_of.get(pool_id) not in SNAPSHOT_FS:
            drop_guard({"kind": "snapshot", "snapshots": taken}, pal)
            return None
        name = _snapshot_name(share, app)
        res = pal.create_snapshot(pool_id, share, name, readonly=True) or {}
        if res.get("status") not in ("created", "ok") and res.get("success") is not True:
            drop_guard({"kind": "snapshot", "snapshots": taken}, pal)
            return None
        taken.append({"share": share, "pool_id": pool_id, "name": name, "rels": sorted(set(rels))})
    return {"kind": "snapshot", "snapshots": taken}


def guard_data(app: str, inspects: list[dict[str, Any]], stack: str = "") -> dict[str, Any]:
    """Keeps the app's folders before an update: a snapshot where the storage allows, else the app
    backup. Raises when neither can be made (no copy, no update)."""
    from backend.services import app_backup

    folders = app_backup.app_folders(inspects) if inspects else []
    try:
        snap = snapshot_folders(app, folders) if folders else None
    except _FAILS as e:
        logger.info("[Apps] No snapshot of %s's folders (%s); an app backup is made instead", app, e)
        snap = None
    if snap:
        return snap
    if stack:
        record = app_backup.create_stack_backup(stack, reason="before-update")
    elif folders:
        record = app_backup.create_app_backup(app, reason="before-update")
    else:
        return {"kind": "none"}
    return {"kind": "backup", "backup_id": str((record or {}).get("id") or ""), "skipped": _skipped(record)}


def _skipped(record: Any) -> list[Any]:
    return list((record or {}).get("skipped_mounts") or []) if isinstance(record, dict) else []


def _hold(names: list[str]) -> list[str]:
    """Stops the running ones of `names` while their folders are written; returns those."""
    running = [n for n in names if (inspect(n).get("State") or {}).get("Running")]
    for n in running:
        _docker("POST", f"/containers/{n}/stop?t=10")
    return running


def restore_data(guard: dict[str, Any], names: list[str]) -> bool:
    """Puts the app's folders back as they were before the update (the containers in `names` are
    stopped meanwhile and started again). False when there was nothing to put back or it failed."""
    kind = guard.get("kind")
    if kind == "backup" and guard.get("backup_id"):
        from backend.services.app_backup import restore_app_backup

        try:
            restore_app_backup(str(guard["backup_id"]), recreate_container=False)
            return True
        except _FAILS as e:
            logger.error("[Apps] The folders could not be put back from %s: %s", guard.get("backup_id"), e)
            return False
    if kind != "snapshot":
        return False
    from backend.services import snapshot_service

    held = _hold(names)
    ok = True
    try:
        for snap in guard.get("snapshots") or []:
            for rel in snap.get("rels") or []:
                try:
                    snapshot_service.restore(snap["name"], rel, overwrite=True, pool_id=snap.get("pool_id"))
                except _FAILS as e:
                    logger.error("[Apps] %s was not put back from %s: %s", rel, snap.get("name"), e)
                    ok = False
    finally:
        for n in held:
            _docker("POST", f"/containers/{n}/start")
    return ok


def drop_guard(guard: dict[str, Any] | None, pal: Any = None) -> None:
    """The snapshots taken before an update are no longer needed (the way back is over)."""
    snaps = (guard or {}).get("snapshots") or []
    if not snaps:
        return
    pal = pal or _pal()
    for snap in snaps:
        try:
            pal.delete_snapshot(snap.get("pool_id") or "default", snap["name"])
        except _FAILS as e:
            logger.warning("[Apps] The snapshot %s was left behind: %s", snap.get("name"), e)
