"""Where the apps of a machine set up for Kiboto keep their data.

Not on the system disk: when that disk fails, apps whose data was on it are gone with it, while
the settings come back from the copy on the pools (pool_copy.py). So the apps' folder is `appdata`
on the first pool Kiboto made or took in, written down the first time it is needed, so it never
moves when more pools come or the first one is renamed in the list. Until there is a pool at all,
apps fall back to the main storage folder on the system disk, and the next time after a pool
exists the folder is chosen again.

A pool that is away does not make apps fall back: its empty mount folder cannot be written to
(pool_registry.protect, and protect_zfs for ZFS since 2.1.2), so an app fails to start instead of
filling the system disk.

An administrator may pick another pool for apps installed from now on (apps_new_place, App Center →
Settings): they keep their data in that pool's `appdata`. Every pool picked is written down (`used`)
and stays an apps' folder for the rules that start from roots(), so the apps put there keep their
backups and their removal; apps already installed never move."""

import os
from typing import Any

from backend import config, door, door_places
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json

FOLDER = "appdata"


def _file() -> str:
    return os.path.join(DATA_DIR, "storage", "apps_place.json")


def recorded() -> str:
    if door.inside():  # root's own record, never this file the web process writes (ADR 0006)
        return door_places.recorded("apps")
    data = read_json(_file(), {}) if os.path.exists(_file()) else {}
    root = data.get("root") if isinstance(data, dict) else ""
    return root if isinstance(root, str) and root.startswith("/") else ""


def root() -> tuple[str, bool]:
    """(the apps' folder, whether it is settled on a pool)."""
    known = recorded()
    if known:
        return known, True
    if door.inside():  # the door never chooses it from the web process's pool list, nor writes it down
        return os.path.join(config.POOL_PATH, FOLDER), False
    from backend.hardware.pal import system_disk

    pool = system_disk.first_pool()
    if not pool:
        return os.path.join(config.POOL_PATH, FOLDER), False
    chosen = os.path.join(pool, FOLDER)
    os.makedirs(os.path.dirname(_file()), exist_ok=True)
    atomic_write_json(_file(), {"root": chosen})
    logger.info("[Apps] Apps keep their data in %s from now on", chosen)
    return chosen, True


def forget() -> None:
    """The apps' folder is chosen again on the next pool (places_gone: the pool it was on is gone)."""
    if os.path.exists(_file()):
        atomic_write_json(_file(), {})


def new_file() -> str:
    """Where apps_new_place writes the pool picked for new apps, every pool picked before and the
    shared folders an install offers."""
    return os.path.join(DATA_DIR, "storage", "apps_new_place.json")


def new_record() -> dict[str, Any]:
    """{folder, used, offered} as apps_new_place wrote them ({} before anything was picked)."""
    data = read_json(new_file(), {}) if os.path.exists(new_file()) else {}
    return data if isinstance(data, dict) else {}


def _a_pools_appdata(path: object) -> bool:
    return isinstance(path, str) and path.startswith("/") and os.path.basename(path) == FOLDER


def picked() -> list[str]:
    """The folders apps installed after an administrator's pick live in: each pool picked so far
    (`<pool>/appdata`). Inside the door, never from the web process's file: the `appdata` of each pool
    the kernel has mounted now (door_places.live_pools), the same rule a pick follows."""
    if door.inside():
        return [os.path.join(top, FOLDER) for top in door_places.live_pools()]
    used = new_record().get("used")
    return [p for p in used if _a_pools_appdata(p)] if isinstance(used, list) else []


def roots() -> list[str]:
    """Every folder apps keep their data in, resolved: the one written down, the one chosen now,
    the main storage folder's `appdata` and each pool picked for new apps. The root service's rule
    for an app's own folder (app_folders_root) and the app restore's (app_backup.restore_roots) both
    start from it."""
    found = {recorded(), root()[0], os.path.join(config.POOL_PATH, FOLDER), *picked()}
    return sorted({os.path.realpath(r) for r in found if r})
