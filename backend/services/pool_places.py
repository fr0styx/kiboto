"""People's home folders on the first pool of a machine set up for Kiboto.

The first admin is made at the first start, before there is any pool, and was given a home folder
in the storage folder, which on such a machine is the system disk (hardware/pal/system_disk.py).
Once a pool exists, homes go on it: the place is written down (places.py), and the records of home
folders that were never used (missing or empty) follow it, and the folders of people added before
the pool are made there (until then they wait: user_spaces makes none on the system disk). A home
folder with files in it stays. Settled at every start and after a pool is made.

Virtual machines (their disks, snapshots and settings files) and installer images go on the first
pool the same way, unless machines were already made in the data folder: those stay."""

import os

from backend import config, door, helper_access, places
from backend.config import logger
from backend.hardware.pal import system_disk


def settle() -> dict[str, object]:
    from backend.services import places_gone

    fixed = places_gone.repair()  # a pool erased earlier: what named it waits for this one (or the next)
    if not system_disk.applies():
        return {}
    if places.recorded("homes"):
        # records put right just now that name the pool holding homes: their folders are made there now
        return {"made": make_waiting_homes()} if fixed.get("homes") else {}
    pool = system_disk.first_pool()
    if not pool:
        return {}
    from backend.users_db import move_unused_homes

    new = os.path.join(pool, "homes")
    places.record("homes", new)
    moved = move_unused_homes(os.path.join(config.POOL_PATH, "homes"), new)
    logger.info("[Users] Home folders are made in %s from now on (%s record(s) moved there)", new, moved)
    return {"homes": new, "moved": moved, "made": make_waiting_homes()}


def make_waiting_homes() -> list[str]:
    """The private folders of people added before there was a pool, made on it now (they were never
    made on the system disk). Returns whose. One that fails is said in the log and made the next
    time it is needed (Files, WebDAV)."""
    from backend.services import user_spaces
    from backend.users_db import list_users

    root = os.path.normpath(places.homes_root())
    made = []
    for person in list_users():
        name = str(person.get("username") or "")
        home = os.path.normpath(str(person.get("home_directory") or "") or os.path.join(root, name.lower()))
        # only folders the pool is to hold: a record pointing elsewhere was chosen by hand, or has files
        if not name or os.path.dirname(home) != root or os.path.isdir(home):
            continue
        if person.get("role_id") == helper_access.ROLE:
            continue  # a helper has no private folder (mkt-g)
        try:
            user_spaces.ensure_home(name, int(person.get("storage_quota_bytes") or 0))
        except (OSError, RuntimeError, ValueError) as e:  # RuntimeError: the host door refused it
            logger.warning("[Users] The private folder of %s was not made on the new pool: %s", name, e)
            continue
        made.append(name)
    if made:
        logger.info("[Users] Private folders made on the first pool: %s", ", ".join(made))
    return made


def _has_machines(folder: str) -> bool:
    try:
        return any(e != "isos" and os.path.isdir(os.path.join(folder, e)) for e in os.listdir(folder))
    except OSError:
        return False


def vms_root(data_dir: str) -> str:
    """The folder that holds a folder per virtual machine: <data_dir>/vms, or on a managed host with a
    pool <first pool>/vms (chosen once and written down; machines already in the data folder keep it)."""
    default = os.path.join(data_dir, "vms")
    if not system_disk.applies():
        return default
    known = places.recorded("vms")
    if known:
        return known
    if door.inside():  # only the door's own record counts there (door_places): never chosen from the pool list
        return default
    pool = system_disk.first_pool()
    if not pool:
        return default
    chosen = default if _has_machines(default) else os.path.join(pool, "vms")
    places.record("vms", chosen)
    logger.info("[VMs] Virtual machines are kept in %s", chosen)
    return chosen


def iso_dir(data_dir: str) -> str:
    """Where installer images go on a managed host with its machines on a pool ("" elsewhere)."""
    root = vms_root(data_dir)
    return os.path.join(root, "isos") if root != os.path.join(data_dir, "vms") else ""
