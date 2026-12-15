"""An app's own folders kept before an update, and put back when the update is taken back.

A snapshot of every share holding the folders when each is on btrfs or ZFS (through the storage
platform; named "<share>@kb-update-<app>-<time>", kept as long as the update's way back), else the
app backup Kiboto already makes. Used by safe_update and by the way back (app_way_back).

Only an app's own data is kept: folders in the apps' folder or its Compose folder, and its named
volumes. A shared folder it is given (a media library, a photo share) stays as it is: copying it
before every update filled disks and woke every drive, and putting it back moved a whole library to
the Recycle Bin. The parts being updated are covered and every part tied to them (tied_parts: one
that waits for another in its Compose file, or shares one of its own folders), so a database a new
version migrated goes back with the version before; an unrelated app that only shares the Compose
project is left alone.
"""

from __future__ import annotations

import logging
import os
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


DEPENDS_LABEL = "com.docker.compose.depends_on"
SERVICE_LABEL = "com.docker.compose.service"


def _service(info: dict[str, Any]) -> str:
    return str(_labels(info).get(SERVICE_LABEL) or _name(info))


def _file_depends(project: str) -> dict[str, set[str]]:
    """What each service of the project's own Compose file waits for (depends_on); {} without a
    file. Kiboto starts an app's parts itself, so their containers do not always carry Compose's label."""
    from backend.services import docker_stacks

    try:
        details = docker_stacks.get_stack_details(project)
    except _FAILS as e:
        logger.info("[Apps] The Compose file of %s could not be read: %s", project, e)
        return {}
    if not details.get("has_real_file"):
        return {}
    return docker_stacks.build_stack_dependency_dag([], details.get("compose_yaml"))


def _waits_for(info: dict[str, Any], from_file: dict[str, set[str]]) -> set[str]:
    raw = str(_labels(info).get(DEPENDS_LABEL) or "")
    return {s.split(":")[0].strip() for s in raw.split(",") if s.strip()} | from_file.get(_service(info), set())


def _own_places(info: dict[str, Any]) -> set[str]:
    """The folders of its own a part keeps data in (as guard_folders chooses them: never a shared
    folder such as a media library) and the named volumes it uses."""
    from backend.services import app_backup

    kept, _ = app_backup.guard_folders([info])
    places = {os.path.realpath(k) for k in kept}
    for m in info.get("Mounts") or []:
        if m.get("Type") == "volume" and m.get("Name"):
            places.add(f"volume:{m['Name']}")
    return places


def _overlap(a: set[str], b: set[str]) -> bool:
    for x in a:
        for y in b:
            if x == y or (x.startswith("/") and y.startswith("/") and (_within(x, y) or _within(y, x))):
                return True
    return False


def _within(inner: str, outer: str) -> bool:
    return inner.startswith(outer.rstrip("/") + "/")


def tied_parts(project: str, chosen: list[dict[str, Any]], others: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Of `others` (the rest of a Compose project), the parts tied to the `chosen` ones, directly or
    through each other: one waits for the other (depends_on, either way), one names the other as a
    host in an address variable (DB_HOST=db), or they share a folder of their own or a named volume.
    A part of the project that only sits beside them is not one."""
    if not others:
        return []
    from_file = _file_depends(project)
    places = {id(i): _own_places(i) for i in [*chosen, *others]}
    tied = list(chosen)
    left = list(others)
    grew = True
    while grew and left:
        grew = False
        names = {_service(i) for i in tied}
        for part in list(left):
            if any(_tie(part, t, names, from_file, places) for t in tied):
                tied.append(part)
                left.remove(part)
                grew = True
    return tied[len(chosen) :]


# environment variables that hold another part's address: DB_HOST=db, DATABASE_URL=postgres://u@db/x
_ADDRESS_KEY = re.compile(r"HOST|URL|URI|ADDR|SERVER|DSN|CONN|ENDPOINT", re.I)
_HOST_SPLIT = re.compile(r"[^A-Za-z0-9_.-]+")


def _hosts_named(info: dict[str, Any]) -> set[str]:
    """The host names a part's address variables name (lower case)."""
    found: set[str] = set()
    for entry in (info.get("Config") or {}).get("Env") or []:
        key, _, value = str(entry).partition("=")
        if value and _ADDRESS_KEY.search(key):
            found |= {t.lower() for t in _HOST_SPLIT.split(value) if t}
    return found


def _names_host(part: dict[str, Any], other: dict[str, Any]) -> bool:
    """`part` reaches `other` by its service or container name: a database linked by host name only,
    with no depends_on and folders of its own (OS10-APPSVM-8)."""
    names = {n.lower() for n in (_service(other), _name(other)) if n}
    return bool(names & _hosts_named(part))


def _tie(
    part: dict[str, Any], member: dict[str, Any], names: set[str], from_file: dict[str, set[str]], places: dict
) -> bool:
    if _waits_for(part, from_file) & names or _service(part) in _waits_for(member, from_file):
        return True
    if _names_host(part, member) or _names_host(member, part):
        return True
    return _overlap(places[id(part)], places[id(member)])


def every_part(app: str, inspects: list[dict[str, Any]], stack: str = "") -> tuple[str, list[dict[str, Any]]]:
    """(its Compose project, the parts given and every part tied to them, tied_parts): an update
    of a server keeps and puts back its database's folders too, so a database the new version
    changed goes back with it; an unrelated app in the same Compose project is not copied. Kiboto's
    own container is never one of them; when it shares the project, the project is not treated as
    one app ("" and the parts given)."""
    from backend.hardware.docker_stats import is_kiboto_itself

    project = stack or next((str(_labels(i).get(PROJECT_LABEL)) for i in inspects if _labels(i).get(PROJECT_LABEL)), "")
    if not project:
        return "", inspects
    seen = {str(i.get("Id") or "") for i in inspects}
    more = [i for i in _project_parts(project) if str(i.get("Id") or "") not in seen]
    if any(is_kiboto_itself(str(i.get("Id") or ""), _name(i)) for i in more):
        return "", inspects
    return project, [*inspects, *tied_parts(project, inspects, more)]


def guard_data(app: str, inspects: list[dict[str, Any]], stack: str = "", progress: Any = None) -> dict[str, Any]:
    """Keeps the app's folders before an update: a snapshot where the storage allows, else the app
    backup. Raises when neither can be made (no copy, no update). Only the app's own data is kept
    (the apps' folder, its Compose folder, its named volumes); a shared folder it uses is left as it
    is and named in "skipped". The parts tied to them in its Compose project are covered too
    (every_part); the archive holds only those parts. `progress` (update_progress.CopyMeter) is
    told the archive's folders and the bytes written of them."""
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
    if not project and not folders:
        return {"kind": "none", "skipped": skipped} if skipped else {"kind": "none"}
    if progress is not None:
        progress.start(names or [app], folders)
    counted = progress.add if progress is not None else None
    if project:  # the whole app's archive: its Compose file and its own folders
        record = app_backup.create_stack_backup(
            project, reason="before-update", data_only=True, only=names, progress=counted
        )
    else:
        record = app_backup.create_app_backup(app, reason="before-update", data_only=True, progress=counted)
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
    from backend.hardware.pal.base import PlatformCapabilityError

    for snap in snaps:
        try:
            pal.delete_snapshot(snap.get("pool_id") or "default", snap["name"])
        except (*_FAILS, PlatformCapabilityError) as e:  # a locked one stays until its date, and is said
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
    from backend.services.app_center_prefs import alert_on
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
    if not alert_on("guard"):  # App Center → Settings → Tell the admins when; the log line above stays
        return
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
