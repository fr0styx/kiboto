"""An app's own folders kept before an update, and put back when the update is taken back.

A snapshot of every share holding the folders when each is on btrfs or ZFS (through the storage
platform; named "<share>@kb-update-<app>-<time>", kept as long as the update's way back), else the
app backup Kiboto already makes. Used by safe_update and by the way back (app_way_back).

Only an app's own data is kept: folders in the apps' folder or its Compose folder, and its named
volumes. A shared folder it is given (a media library, a photo share) stays as it is: copying it
before every update filled disks and woke every drive, and putting it back moved a whole library to
the Recycle Bin. Every part of the app's Compose project is covered, so a database a new version
migrated goes back with the version before.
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


PROJECT_LABEL = "com.docker.compose.project"


def _labels(info: dict[str, Any]) -> dict[str, Any]:
    return (info.get("Config") or {}).get("Labels") or {}


def _name(info: dict[str, Any]) -> str:
    return str(info.get("Name") or "").lstrip("/")


def _project_parts(project: str) -> list[dict[str, Any]]:
    """Every container of a Compose project, inspected ([] when Docker does not say)."""
    import json
    from urllib.parse import quote

    filters = quote(json.dumps({"label": [f"{PROJECT_LABEL}={project}"]}))
    try:
        st, listed = _docker("GET", f"/containers/json?all=1&filters={filters}")
    except _FAILS as e:
        logger.info("[Apps] The parts of %s could not be listed: %s", project, e)
        return []
    if st != 200 or not isinstance(listed, list):
        return []
    return [i for i in (inspect(str(c.get("Id") or "")) for c in listed if isinstance(c, dict)) if i]


def every_part(app: str, inspects: list[dict[str, Any]], stack: str = "") -> tuple[str, list[dict[str, Any]]]:
    """(its Compose project, every part of it): an update of one part (a server beside its
    database) keeps and puts back the folders of all of them, so a database the new version
    changed goes back with it. Kiboto's own container is never one of them; when it shares the
    project, the project is not treated as one app ("" and the parts given)."""
    from backend.hardware.docker_stats import is_kiboto_itself

    project = stack or next((str(_labels(i).get(PROJECT_LABEL)) for i in inspects if _labels(i).get(PROJECT_LABEL)), "")
    if not project:
        return "", inspects
    seen = {str(i.get("Id") or "") for i in inspects}
    more = [i for i in _project_parts(project) if str(i.get("Id") or "") not in seen]
    if any(is_kiboto_itself(str(i.get("Id") or ""), _name(i)) for i in more):
        return "", inspects
    return project, [*inspects, *more]


def guard_data(app: str, inspects: list[dict[str, Any]], stack: str = "") -> dict[str, Any]:
    """Keeps the app's folders before an update: a snapshot where the storage allows, else the app
    backup. Raises when neither can be made (no copy, no update). Only the app's own data is kept
    (the apps' folder, its Compose folder, its named volumes); a shared folder it uses is left as it
    is and named in "skipped". Every part of its Compose project is covered (every_part)."""
    from backend.services import app_backup

    project, parts = every_part(app, inspects, stack) if inspects else (stack, [])
    folders, skipped = app_backup.guard_folders(parts) if parts else ([], [])
    names = [n for n in (_name(i) for i in parts) if n]
    try:
        snap = snapshot_folders(app, folders) if folders else None
    except _FAILS as e:
        logger.info("[Apps] No snapshot of %s's folders (%s); an app backup is made instead", app, e)
        snap = None
    if snap:
        return {**snap, "names": names, "skipped": skipped}
    if project:  # the whole app's archive: its Compose file and its own folders
        record = app_backup.create_stack_backup(project, reason="before-update", data_only=True)
    elif folders:
        record = app_backup.create_app_backup(app, reason="before-update", data_only=True)
    else:
        return {"kind": "none", "skipped": skipped} if skipped else {"kind": "none"}
    return {"kind": "backup", "backup_id": str((record or {}).get("id") or ""), "skipped": _skipped(record)}


def _skipped(record: Any) -> list[Any]:
    return list((record or {}).get("skipped_mounts") or []) if isinstance(record, dict) else []


def _hold(names: list[str]) -> list[str]:
    """Stops the running ones of `names` while their folders are written; returns those."""
    running = [n for n in names if (inspect(n).get("State") or {}).get("Running")]
    for n in running:
        _docker("POST", f"/containers/{n}/stop?t=10")
    return running


def _all_parts(guard: dict[str, Any], names: list[str]) -> list[str]:
    """The parts stopped while the folders go back: every part the copy covered (its database
    too), those not updated first so they are up again before the updated ones start."""
    covered = [str(n) for n in guard.get("names") or [] if n]
    return [*[n for n in covered if n not in names], *[n for n in names if n]]


def restore_data(guard: dict[str, Any], names: list[str]) -> bool:
    """Puts the app's folders back as they were before the update (the containers in `names`, and
    every other part the copy covered, are stopped meanwhile and started again). False when there
    was nothing to put back or it failed."""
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

    held = _hold(_all_parts(guard, names))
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


def kept_where(guard: dict[str, Any] | None) -> str:
    """Where the copy made before an update is: its snapshots' names, or its app backup's id."""
    names = [str(s.get("name") or "") for s in (guard or {}).get("snapshots") or [] if isinstance(s, dict)]
    return ", ".join(n for n in names if n) or str((guard or {}).get("backup_id") or "")


def settle(app: str, guard: dict[str, Any] | None, back: bool) -> str:
    """After the folders were to go back: the copy made before the update goes once they are back.
    When putting them back failed (a copy stopped part-way, the pool was full), that copy is the
    only whole one of the data from before: it stays, and the household is told where it is.
    Returns where it is ("" when it was dropped, or there was none)."""
    if back or not guard:
        drop_guard(guard)
        return ""
    where = kept_where(guard)
    if where:
        _tell_kept(app, guard, where)
    return where


def _tell_kept(app: str, guard: dict[str, Any], where: str) -> None:
    from backend.services.notifications import alert_text, send_notification

    if guard.get("snapshots"):
        alert = "app_data_kept_snapshot"
        how = (
            f"The copy made before the update is kept as the snapshot {where}, so nothing from before the "
            "update is lost: put the app's folders back from it, then delete the snapshot."
        )
    else:
        alert = "app_data_kept_backup"
        how = (
            f"The copy made before the update is kept as the app backup {where} under Settings, Backup: "
            "restore the app from it there."
        )
    logger.error("[Apps] %s: the folders did not all go back; the copy from before the update stays: %s", app, where)
    try:
        send_notification(
            title=f"{app}: its folders were not put back",
            message=f"{app}'s folders could not all be put back as they were before the update. {how}",
            level="error",
            event_type="container",
            dedup_key=f"app-data-kept:{app}",
            text=alert_text(alert, app=app, where=where),
        )
    except _FAILS as e:
        logger.warning("[Apps] Could not tell where the copy of %s is: %s", app, e)
