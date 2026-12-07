"""Where Kiboto puts people's home folders when the storage has a say.

On a machine set up for Kiboto they go on its first pool, never on the system disk
(services/pool_places.py chooses the place once a pool exists and writes it down here, so it never
moves); elsewhere, and until then, in the storage folder of this install."""

import os

from backend import config, door, door_places
from backend.fsutil import atomic_write_json, json_locked, read_json


def _file() -> str:
    return os.path.join(config.DATA_DIR, "storage", "places.json")


def recorded(kind: str) -> str:
    if door.inside():  # root's own record, never this file the web process writes (ADR 0006)
        return door_places.recorded(kind)
    data = read_json(_file(), {}) if os.path.exists(_file()) else {}
    value = data.get(kind) if isinstance(data, dict) else ""
    return value if isinstance(value, str) and value.startswith("/") else ""


@json_locked(lambda *a, **k: _file())
def record(kind: str, path: str) -> None:
    data = read_json(_file(), {}) if os.path.exists(_file()) else {}
    data = data if isinstance(data, dict) else {}
    data[kind] = path
    os.makedirs(os.path.dirname(_file()), exist_ok=True)
    atomic_write_json(_file(), data)


@json_locked(lambda *a, **k: _file())
def forget(kinds: list[str]) -> None:
    """These places are chosen again, as at the first pool (places_gone: the pool they were on is gone)."""
    data = read_json(_file(), {}) if os.path.exists(_file()) else {}
    if not isinstance(data, dict) or not any(k in data for k in kinds):
        return
    atomic_write_json(_file(), {k: v for k, v in data.items() if k not in kinds})


def homes_root() -> str:
    return recorded("homes") or os.path.join(getattr(config, "POOL_PATH", "/mnt/user"), "homes")


UNRAID_HOMES = "/mnt/user/homes"


def homes_roots(resolve: bool = True) -> list[str]:
    """The real homes folders: the one Kiboto keeps people's folders in, and Unraid's own. Only these
    count as "homes" in access rules; a folder of that name anywhere else (a backup, a replica, one
    made by hand) is an ordinary folder (OS9-FILESMEDIA-5). resolve=False reads no disk (for paths
    from the index, stored canonical): the recorded place is not resolved through links."""
    root = homes_root()
    roots = [os.path.realpath(root) if resolve else os.path.normpath(root)]
    if getattr(config, "POOL_PATH", "/mnt/user") == "/mnt/user" and UNRAID_HOMES not in roots:
        roots.append(UNRAID_HOMES)
    return roots


def home_owner(canonical: str) -> str | None:
    """Whose home a canonical path is in ("" for a homes folder itself), or None outside them."""
    for root in homes_roots():
        if canonical == root or canonical.startswith(root.rstrip("/") + "/"):
            return canonical[len(root) :].strip("/").split("/", 1)[0].lower()
    return None
