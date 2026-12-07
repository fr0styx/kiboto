"""Places and home folder records that name a pool which is no longer there, put right.

On a machine set up for Kiboto people's homes, the apps' data and the virtual machines go on the
first pool, written down once so they never move (pool_places, apps_place, door_places). Erasing
that pool left those records naming it: people added afterwards were given folders on the gone
pool, the next pool was never used for them, and an earlier admin's folder kept waiting for ever.
So, right after a pool is erased and at every start (a pool erased before this existed):

- each place (homes, apps, machines) recorded on a pool Kiboto no longer knows is cleared, so the
  next pool is chosen for it as the first pool was;
- each person's home folder record on such a pool goes back to where a new person's folder would
  go: the storage folder's homes ("comes with the first pool", which the page shows) while no pool
  holds homes, so the next pool makes the folder as it does for anyone added before there was one.
  An empty record, which an erase by an earlier version left (the page said neither "waits" nor a
  pool, and the next pool made the folder but left the record empty), is put right the same way.

A path is on a gone pool when it is inside the storage folder (where pools are made and taken in)
but under none of the pools the record of pools names (away and ejected ones too: their places
stay), it is not in the data folder, and nothing is there (a folder that exists is never forgotten). When the record of pools can't be read, or names a pool without
its folder, nothing changes. Each process puts right its own records: the web process its files
and the accounts, the host door its own record (ADR 0006). It reads the record of pools and the
system disk only: no pool's drives."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable

from backend import config, door
from backend.config import logger


def _pool_folders() -> list[str] | None:
    """The folder of every pool in the record of pools; None when that can't be told."""
    found = _pools()
    return None if found is None else found[0]


def _pools() -> tuple[list[str], list[str]] | None:
    """The folder of every pool in the record of pools, and of those taken away on purpose
    (exported: ejected); None when that can't be told."""
    from backend.hardware.pal import pool_registry

    try:  # read here: load() answers "no pools" for a file it can't read
        with open(pool_registry._file(), encoding="utf-8") as f:
            rows = json.load(f)
    except FileNotFoundError:
        rows = []  # no pool was ever made: anything recorded on a pool names one that is gone
    except (OSError, ValueError) as e:
        logger.warning("[Places] The record of pools could not be read, so no place was checked: %s", e)
        return None
    if not isinstance(rows, list):
        return None
    folders, ejected = [], []
    for row in rows:
        if not isinstance(row, dict) or row.get("fs_type") not in pool_registry.KINDS:
            continue
        mp = str(row.get("mountpoint") or "")
        if not mp.startswith("/"):
            return None  # a pool whose folder is not known: nothing can be said to be off every pool
        folders.append(os.path.normpath(mp))
        if row.get("ejected"):
            ejected.append(os.path.normpath(mp))
    return folders, ejected


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def gone_test(pools: list[str]) -> Callable[[str], bool]:
    """Whether a recorded path is on a pool that is no longer there (see the note above)."""
    data = os.path.normpath(config.DATA_DIR)
    storage = os.path.normpath(config.POOL_PATH)

    def gone(path: str) -> bool:
        if not isinstance(path, str) or not path.startswith("/"):
            return False
        norm = os.path.normpath(path)
        if norm == storage or not _under(norm, storage):  # pools are made and taken in inside it
            return False
        if _under(norm, data) or any(_under(norm, p) for p in pools):
            return False
        return not os.path.lexists(norm)

    return gone


def away_test() -> Callable[[str], bool]:
    """Whether a shared folder's path is on a pool that is not here: erased or removed (no longer in
    the record of pools) or exported, and nothing is there. Samba leaves such a share out of its
    settings (samba_engine); Kiboto keeps the share's record, so it comes back with its pool. A pool
    still in the record that is only locked or not mounted yet keeps its shares, as its places stay."""
    from backend.hardware.pal import system_disk

    if not system_disk.applies():
        return _never
    found = _pools()
    if found is None:
        return _never
    pools, ejected = found
    return gone_test([p for p in pools if p not in ejected])


def _never(_path: str) -> bool:
    return False


def _homes_back(gone: Callable[[str], bool]) -> list[str]:
    """People's home folder records on a gone pool (or empty), set to where a new person's folder
    goes (the places were cleared first): the storage folder's homes, so it comes with the next pool,
    or the pool that holds homes now. The record from before there was any pool already waits."""
    from backend import users_db

    first = os.path.normpath(os.path.join(config.POOL_PATH, "homes"))
    back, rows = [], []
    for person in users_db.list_users():
        home = str(person.get("home_directory") or "")
        if not home or (os.path.dirname(os.path.normpath(home)) != first and gone(home)):
            new = users_db.default_home(str(person["username"]))
            if new != home:  # already where a new person's folder goes: nothing to put right
                back.append(person)
                rows.append((new, person["id"]))
    if rows:
        with users_db.users_db_session() as conn:
            conn.executemany("UPDATE users SET home_directory = ? WHERE id = ?", rows)
    return [str(p.get("username") or "") for p in back]


def _web_places(gone: Callable[[str], bool]) -> list[str]:
    from backend import places
    from backend.services import apps_place

    kinds = [k for k in ("homes", "vms") if gone(places.recorded(k))]
    if kinds:
        places.forget(kinds)
    if gone(apps_place.recorded()):
        apps_place.forget()
        kinds.append("apps")
    return kinds


def repair(why: str = "start") -> dict[str, list[str]]:
    """Clears what names a gone pool (this process's own records). Returns what was put right:
    {"places": [...], "homes": [names]}. Says it in the log once (the next run finds nothing)."""
    from backend.hardware.pal import system_disk

    if not system_disk.applies():
        return {}
    pools = _pool_folders()
    if pools is None:
        return {}
    gone = gone_test(pools)
    try:
        if door.inside():
            from backend import door_places

            done = {"places": door_places.drop([k for k in door_places.KINDS if gone(door_places.recorded(k))])}
        else:
            cleared = _web_places(gone)  # first: a home record goes where a new person's would
            done = {"places": cleared, "homes": _homes_back(gone)}
    except (OSError, ValueError, sqlite3.Error) as e:  # never the erase's answer: tried again at the next start
        logger.warning("[Places] Places on a pool that is gone were not put right: %s", e)
        return {}
    if any(done.values()):
        logger.warning(
            "[Places] Put right after %s: places on a pool that is gone cleared (%s); home folders that "
            "come with the next pool now (%s)",
            "a pool was erased" if why == "erase" else "a pool was erased earlier",
            ", ".join(done.get("places") or []) or "none",
            ", ".join(done.get("homes") or []) or "none",
        )
    return done
