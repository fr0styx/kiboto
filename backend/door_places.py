"""The host door's own record of where people's homes, the apps' data and the virtual machines
live (ADR 0006).

The web process writes these places down in its data folder (places.py, apps_place.py), and it can
write anything there. Root making, emptying or handing over folders at a place read from those files
would do it wherever the web process chose. So the door keeps its own record, PATH (root's, 0600,
in a folder only root may open), and inside the door the places are read from it alone:

- a place is recorded only when it lies inside the storage folders (fsutil.in_storage), as its real
  path; the machines' folder may also be the data folder's own `vms`, the default on every machine;
- it is written only by the door: once, at the door's first start with no record, from the places the
  web process had chosen until then (each only if it passes the check; what was refused is logged),
  and after a pool is made, taken in or unlocked through the door, for a place not recorded yet: that
  pool's folder for it, as the web process chooses it on the first pool (pool_places, apps_place);
- a place still missing while pools are mounted is taken from the web process's files again (at each
  door start, and when the web process says a settings restore was applied): a whole-box restore on
  a fresh install brings those files back after the door's first start had found nothing, and no
  machine could start. Only a place that passes the check and lies in a pool the kernel has mounted
  now (adopt_missing).

Outside the door (the web process, a host without the door, the tests) nothing here is read."""

from __future__ import annotations

import json
import os
import re
import threading

from backend import config, runtime
from backend.config import logger
from backend.fsutil import atomic_write_json, in_storage, read_small_file

FOLDER = "/etc/kiboto/places"
PATH = os.path.join(FOLDER, "places.json")
KINDS = {"homes": "homes", "apps": "appdata", "vms": "vms"}  # a place -> its folder on the first pool
_lock = threading.Lock()


def _web_files() -> dict[str, tuple[str, str]]:
    """Where the web process writes each place down (places.py, apps_place.py), read only once."""
    storage = os.path.join(config.DATA_DIR, "storage")
    places = os.path.join(storage, "places.json")
    return {
        "homes": (places, "homes"),
        "vms": (places, "vms"),
        "apps": (os.path.join(storage, "apps_place.json"), "root"),
    }


def _read(path: str) -> dict[str, object] | None:
    """A small JSON object read as root reads a file another user could swap; None when there is none."""
    raw = read_small_file(path, 64 * 1024)
    if raw is None:
        return None
    try:
        doc = json.loads(raw)
    except ValueError:
        return None
    return doc if isinstance(doc, dict) else None


def _load() -> dict[str, str] | None:
    """The record (only well-formed places), or None while there is none."""
    if not os.path.lexists(PATH):
        return None
    doc = _read(PATH) or {}
    return {k: v for k, v in doc.items() if k in KINDS and isinstance(v, str) and v.startswith("/")}


def recorded(kind: str) -> str:
    """The door's own place of this kind ("" when none is recorded: the caller's default holds)."""
    return (_load() or {}).get(kind, "")


def checked(kind: str, path: object) -> str:
    """The real path of a place that may be recorded as `kind`, or ""."""
    if kind not in KINDS or not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        return ""
    if kind == "vms" and os.path.normpath(path) == os.path.join(config.DATA_DIR, "vms"):
        return os.path.normpath(path)  # every machine's default, chosen by root's settings
    return in_storage(path) or ""


def held(path: str, also: tuple[str, ...] = ()) -> int:
    """A place (or a folder in one) opened for the door to work in: reached from / one folder at a
    time without following a link, and only inside the storage folders (or one of `also`, exact
    folders root's own settings name, such as the data folder's `vms`). The web process may rename
    what it finds in a pool's top folder, so a place recorded as a real path may have had a link put
    in its place since: that is refused (OSError), never followed. The caller closes the fd."""
    if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
        raise ValueError("not a place")
    norm = os.path.normpath(path)
    for root in [getattr(config, "POOL_PATH", "") or "", *(getattr(config, "ALLOWED_BROWSE_ROOTS", []) or [])]:
        top = os.path.normpath(root) if root else ""
        if top and top != "/" and (norm == top or norm.startswith(top + "/")):
            norm = os.path.realpath(top) + norm[len(top) :]  # the storage root as root set it up
            break
    exact = {os.path.normpath(a) for a in also}
    if norm in exact:  # its parent is root's setting (the data folder): only the last part is the web user's
        norm = os.path.join(os.path.realpath(os.path.dirname(norm)), os.path.basename(norm))
    elif in_storage(norm) != norm:
        raise PermissionError(f"{path} is not a folder inside the storage folders")
    return _open_real(norm)


def _open_real(path: str) -> int:
    """The folder at `path` opened from / one folder at a time with O_NOFOLLOW (as dir_fds.open_dir_nofollow does,
    kept here: this module sits a layer below the services)."""
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open("/", flags)
    try:
        for part in [p for p in path.split("/") if p]:
            nxt = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = nxt
    except OSError:
        os.close(fd)
        raise
    return fd


def _save(doc: dict[str, str]) -> None:
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    os.chmod(FOLDER, 0o700)
    atomic_write_json(PATH, doc)  # 0600
    os.chmod(PATH, 0o600)


def adopt_at_start() -> dict[str, str] | None:
    """At the door's start: with no record yet, the places the web process chose until now become
    the record, each only if it passes the check. None when there was a record already."""
    with _lock:
        if _load() is not None:
            return None
        doc: dict[str, str] = {}
        for kind, (path, key) in _web_files().items():
            value = (_read(path) or {}).get(key)
            if not value:
                continue
            real = checked(kind, value)
            if real:
                doc[kind] = real
                logger.warning("[Door] Took the %s place %s into the door's own record", kind, real)
            else:
                logger.warning("[Door] Refused the %s place %r: it is not inside the storage folders", kind, value)
        _save(doc)
        return doc


def _on_live_pool(kind: str, real: str, pools: list[str]) -> bool:
    """A checked place inside one of the pools mounted now (the machines' default in the data folder
    counts too: recording it changes nothing)."""
    if kind == "vms" and real == os.path.join(config.DATA_DIR, "vms"):
        return True
    return any(real.startswith(top.rstrip("/") + "/") for top in pools)


def adopt_missing(mountinfo: str = "/proc/self/mountinfo") -> dict[str, str]:
    """Places the record misses while pools are mounted, taken from the web process's files again:
    after a whole-box restore on a fresh install, the door's first start had found no places and
    recorded none, and the restore brought them back only afterwards. Each one only when it passes
    the check (as at the first start) and lies in a pool the kernel has mounted now; homes and
    machines on Kiboto OS only, as fill_from_pool records them. Nothing while there is no record
    (adopt_at_start makes it) or no pool. Returns what was added."""
    pools = live_pools(mountinfo)
    if not pools:
        return {}
    with _lock:
        doc = _load()
        if doc is None:
            return {}
        added: dict[str, str] = {}
        for kind, (path, key) in _web_files().items():
            if doc.get(kind) or (kind != "apps" and not runtime.managed_host()):
                continue
            value = (_read(path) or {}).get(key)
            if not value:
                continue
            real = checked(kind, value)
            if real and _on_live_pool(kind, real, pools):
                added[kind] = real
                logger.warning("[Door] Took the %s place %s into the door's own record again", kind, real)
            else:
                logger.warning("[Door] Refused the %s place %r: it is in no pool mounted now", kind, value)
        if added:
            _save({**doc, **added})
        return added


def set_place(kind: str, path: str) -> str:
    """A place moved by the door itself (system_disk_move: the machines from the data folder to a
    pool). Only a place that passes the check and is reached by no link; returns it."""
    real = checked(kind, path)
    if not real or real != os.path.normpath(path):
        raise ValueError(f"{path} is not a place for {kind}")
    with _lock:
        _save({**(_load() or {}), kind: real})
    logger.warning("[Door] The %s place is %s now", kind, real)
    return real


def _has_machines(folder: str) -> bool:
    try:
        return any(e != "isos" and os.path.isdir(os.path.join(folder, e)) for e in os.listdir(folder))
    except OSError:
        return False


def fill_from_pool(top: str) -> dict[str, str]:
    """After a pool was made, taken in or unlocked through the door: each place not recorded yet
    goes on that pool, as the web process puts it on the first pool (machines already in the data
    folder stay there). `top` is the pool's folder as the door saw it mounted. Returns what was added."""
    real = checked("homes", top)
    if not real or not os.path.ismount(real) or os.statvfs(real).f_flag & os.ST_RDONLY:
        return {}  # a pool opened for reading only is no place for anything
    with _lock:
        doc = _load() or {}
        added = {}
        for kind, folder in KINDS.items():
            if doc.get(kind) or (kind != "apps" and not runtime.managed_host()):
                continue  # homes and machines go on a pool on Kiboto OS only, as pool_places has it
            default = os.path.join(config.DATA_DIR, "vms")
            added[kind] = default if kind == "vms" and _has_machines(default) else os.path.join(real, folder)
        if added:
            _save({**doc, **added})
            logger.warning("[Door] Places recorded on the pool at %s: %s", real, ", ".join(sorted(added)))
        return added


POOL_KINDS = ("zfs", "btrfs", "ext4", "xfs")
MEDIA_POOL = ("fuse.mergerfs", "kiboto-media-")  # a media pool's folder (media_pool_rules.FSNAME, mkt-v)


def _mounts(mountinfo: str) -> list[tuple[str, str, str]]:
    """(mount point, filesystem type, source) of each mount the kernel lists in `mountinfo`."""
    try:
        with open(mountinfo, encoding="utf-8", errors="replace") as f:  # the kernel's, not a file anyone writes
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        left, _, right = line.partition(" - ")
        lf, rf = left.split(), right.split()
        if len(lf) >= 5 and len(rf) >= 2:
            out.append((_unescape(lf[4]), rf[0], _unescape(rf[1])))
    return out


def _unescape(raw: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), raw)


def live_pools(mountinfo: str = "/proc/self/mountinfo") -> list[str]:
    """The top folders of the pools mounted now, strictly inside the storage root (POOL_PATH): what
    the kernel has mounted there (a ZFS pool's own top dataset, a btrfs, ext4 or XFS filesystem, a
    media pool's mergerfs folder named by the door), leaving out what is mounted inside one of them. Never the pool list the web process writes."""
    root = os.path.realpath(config.POOL_PATH).rstrip("/") + "/"
    found = sorted(
        {
            mp
            for mp, fstype, source in _mounts(mountinfo)
            if (fstype in POOL_KINDS or (fstype == MEDIA_POOL[0] and source.startswith(MEDIA_POOL[1])))
            and mp.startswith(root)
            and not (fstype == "zfs" and "/" in source)  # a dataset inside a pool
        }
    )
    return [mp for mp in found if not any(mp.startswith(o + "/") for o in found)]


def sources(mountinfo: str = "/proc/self/mountinfo", pool_kinds_only: bool = True) -> list[tuple[str, str]]:
    """(mount point, source) of each mount the kernel lists: of a pool's kind only, by default."""
    return [(mp, src) for mp, fstype, src in _mounts(mountinfo) if not pool_kinds_only or fstype in POOL_KINDS]


def drop(kinds: list[str]) -> list[str]:
    """These places are no longer recorded (places_gone: the pool they were on is gone); the next pool
    made, taken in or unlocked through the door gets them (fill_from_pool). Returns those dropped."""
    with _lock:
        doc = _load()
        gone = [k for k in kinds if doc and k in doc]
        if doc is not None and gone:
            _save({k: v for k, v in doc.items() if k not in gone})
    return gone
