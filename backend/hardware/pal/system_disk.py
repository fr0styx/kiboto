"""The system disk of a machine set up for Kiboto holds no shared folders.

When that disk fails, what is on it is gone. The settings come back from the copy on the pools
(pool_copy.py) and the apps keep their data on the first pool (apps_place.py); shared folders are
made only on pools, so nothing people put in them lives on the system disk. Until there is a pool
there is nowhere to make one, and Setup and Storage ask for a pool first. A folder shared on the
system disk before this stays shared and says where it is.

Only on a managed host: elsewhere the host decides what its disks are for."""

import os
import shutil
from typing import Any

from backend import runtime

DEFAULT_SHARE = "storage"
# refusals as (sentence, key) for SaidError, raised by the callers (errors.py sits in an import cycle)
ON_SYSTEM_DISK = (
    "Kiboto keeps no shared folders on the system disk. Choose a folder on one of the pools.",
    "share_system_disk",
)
NO_POOL = ("Make a storage pool first. Kiboto keeps no shared folders on the system disk.", "share_no_pool")
NO_POOL_YET = (
    "Make a storage pool first. Kiboto keeps no virtual machines, installer images or apps on the system disk.",
    "no_pool_yet",
)


def applies() -> bool:
    return runtime.managed_host()


def _pool_rows() -> list[dict[str, Any]]:
    """The pools, oldest first. Inside the host door, the pools the kernel has mounted now
    (door_places.live_pools), never the list the web process writes: a row it added naming a system
    folder would make root take that folder for a pool's (ADR 0006)."""
    from backend import door

    if door.inside():
        from backend import door_places

        return [{"mountpoint": mp} for mp in door_places.live_pools()]
    from backend.hardware.pal import media_pool_rules, pool_registry

    # a media pool's folder is a pool's too (mkt-v): it is in the door's record, not in pools.json
    return pool_registry.load() + [{"mountpoint": mp} for mp in media_pool_rules.mounts()]


def first_pool() -> str:
    """The mount folder of the first pool Kiboto made or took in that is here now ("" before any)."""
    for row in _pool_rows():  # oldest first
        mp = row.get("mountpoint") or ""
        if not row.get("ejected") and mp and os.path.ismount(mp):
            return mp
    return ""


def waits_for_pool() -> bool:
    """A managed host with no pool yet: virtual machines, installer images and apps are refused
    (NO_POOL_YET) rather than put on the system disk, where the first machine kept them for good."""
    return applies() and not first_pool()


def left_behind() -> dict[str, Any]:
    """What was put on the system disk before there was a pool and stayed there now that there is
    one: {"vms": machines in the data folder, "apps": apps' folders in the main storage folder}.
    Empty where nothing stayed (or elsewhere than a managed host)."""
    if not applies() or not first_pool():
        return {}
    from backend import config

    found: dict[str, Any] = {}
    size = 0
    vms = os.path.join(config.DATA_DIR, "vms")
    if machines_in(vms):
        found["vms"] = len(_folders(vms, skip=("isos",)))
        size += allocated(vms) if found["vms"] else 0
    apps = os.path.join(config.POOL_PATH, "appdata")
    if on_it(apps):
        found["apps"] = sorted(_folders(apps))
        size += sum(allocated(os.path.join(apps, a)) for a in found["apps"])
    found = {k: v for k, v in found.items() if v}
    # the room a move to a pool needs (APPSVM-4), so the pool list offers only pools it fits on
    return {**found, "bytes": size} if found else {}


def machines_in(vms: str) -> bool:
    """Whether the virtual machines are kept in `vms`, the data folder's machines folder: where the
    place is written down, that place; before it is (the machines page writes it on its first visit),
    the place the machines code would choose (services/pool_places.vms_root): the data folder while
    it holds a machine, and always inside the host door, which never chooses from the pool list."""
    from backend import door, places

    known = places.recorded("vms")
    if known:
        return os.path.realpath(known) == os.path.realpath(vms)
    if door.inside():
        return True
    try:
        return any(e != "isos" and os.path.isdir(os.path.join(vms, e)) for e in os.listdir(vms))
    except OSError:
        return False


def allocated(path: str) -> int:
    """The room the files under `path` take on disk (sparse disks count what they hold)."""
    total = 0
    for top, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(top, f)).st_blocks * 512
            except OSError:
                continue
    return total


def _folders(path: str, skip: tuple[str, ...] = ()) -> list[str]:
    """The folders in `path` that are a machine or an app: hidden ones (.backups) and the shared
    disk bases (_bases), which go with their machines, are not counted."""
    try:
        return [
            e
            for e in os.listdir(path)
            if e not in skip and not e.startswith((".", "_")) and os.path.isdir(os.path.join(path, e))
        ]
    except OSError:
        return []


def on_it(path: str, rows: list[dict[str, Any]] | None = None) -> bool:
    """A folder of a managed host that is on none of its pools. A pool that is away still counts:
    its folder is on that pool, not on the system disk."""
    if not path or not applies():
        return False
    real = os.path.realpath(path)
    for row in _pool_rows() if rows is None else rows:
        mp = os.path.realpath(row.get("mountpoint") or "/")
        if not row.get("ejected") and mp != "/" and (real == mp or real.startswith(mp + "/")):
            return False
    return True


def new_share_problem(path: str) -> tuple[str, str] | None:
    """Why a new shared folder can't be at path (ON_SYSTEM_DISK), or None."""
    return ON_SYSTEM_DISK if on_it(path) else None


HOME_WAITS = (
    "This person's private folder comes with the first storage pool: "
    "Kiboto keeps no private folders on the system disk.",
    "home_waits_for_pool",
)


def _under_a_pool(path: str, rows: list[dict[str, Any]]) -> bool:
    """By the path's words alone (reads no disk: a pool's drives may be asleep)."""
    norm = os.path.normpath(path)
    for row in rows:
        mp = os.path.normpath(row.get("mountpoint") or "/")
        if not row.get("ejected") and mp != "/" and (norm == mp or norm.startswith(mp + "/")):
            return True
    return False


def home_place(home: str) -> str:
    """Where a person's private folder stands on a managed host: "waits" when it is not made and
    would be on the system disk (it is made on the first pool once there is one), "system_disk" when
    it was made there before this rule (it stays, with a warning, as a shared folder does), "" when it
    is on a pool or the host is not managed. The one check every place that makes a home asks."""
    if not home or not applies():
        return ""
    rows = _pool_rows()
    if _under_a_pool(home, rows) or not on_it(home, rows):
        return ""
    return "system_disk" if os.path.isdir(home) else "waits"


def default_folder(name: str) -> str:
    """Where a new share goes when no folder was chosen: on the first pool ("" before there is one)."""
    pool = first_pool()
    return os.path.join(pool, name) if pool else ""


def default_share_after_pool(adapter: Any, have_shares: bool) -> str:
    """After the first pool is made: the shared folder every install starts with, on that pool.
    "" when there are shares already (or elsewhere than a managed host)."""
    if have_shares or not applies() or not first_pool():
        return ""
    adapter.create_share(name=DEFAULT_SHARE, path="", comment="Kiboto storage", security="private")
    return DEFAULT_SHARE


def usage() -> dict[str, Any]:
    """How full the system disk is, for the This machine card."""
    try:
        u = shutil.disk_usage("/")
    except OSError:
        return {}
    return {"total_bytes": u.total, "free_bytes": u.free}
