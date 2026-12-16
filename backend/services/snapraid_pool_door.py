"""The host door's side of media pools (mkt-v): making one, starting its SnapRAID runs, and putting a
new drive in place of a failed one, and taking a pool apart again with every file kept. Runs as root in the door (ADR 0006) and trusts nothing the web
process wrote: drives must be whole drives the machine lists now (never the system disk, never a
removable one, never one in use), a pool and a drive slot are looked up in the door's own record.

Four operations, each checked here (host_door.OPERATIONS):
  media_pool.create   formats each drive (ext4 as Kiboto's ext4 pools, or XFS), mounts it with a mount unit
                      of its own, writes SnapRAID's configuration and the mergerfs mount unit of the pool.
  media_pool.run      starts one SnapRAID run (snapraid_runner.py) as a unit of its own at idle priority.
  media_pool.replace  formats a new drive in a failed drive's place, mounts it there, then starts the
                      run that rebuilds its files from the safety copy and checks them.
  media_pool.remove   takes the pool apart: its mount units, SnapRAID's configuration and the door's record
                      go, the empty folders too. It never formats, wipes or deletes a file: each drive keeps
                      its own files and can be mounted alone.
Commands run through host_basics.run (a fixed program with its arguments, a time limit)."""

from __future__ import annotations

import contextlib
import grp
import json
import os
import sys
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.hardware.pal import media_pool_rules as mr

GROUP = "kiboto"  # the web process's group: it reads the run state
UNIT_PREFIX = "kiboto-media-"
MKFS_SECS = 900
STOP_SECS = 120
# what else may use a media pool's folder, in root's own files: the file server's checked settings
# (samba_trusted.TRUSTED_CONF) and the NFS exports (nfs_engine.EXPORTS_D_FILE, SYSTEM_EXPORTS_FILE)
SAMBA_CONF = "/etc/samba/kiboto.conf"
NFS_FILES = ("/etc/exports.d/kiboto.exports", "/etc/exports")
# what SnapRAID keeps in a pool's state folder on the system disk: Kiboto's, never the person's files
STATE_FILES = ("snapraid.content", "snapraid.content.tmp", "snapraid.content.lock")


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    from backend.services.host_basics import run

    return run(cmd, timeout=timeout)


# --- what is checked ----------------------------------------------------------------------------------
def listed_drives() -> dict[str, int]:
    """The machine's whole drives as Kiboto lists them now, by kernel name, with their size: never the
    system disk, never a removable drive (a USB stick)."""
    from backend.hardware.hal import DiskDiscoveryHAL

    out = {}
    for d in DiskDiscoveryHAL.discover_physical_disks(force=True):
        if d.role not in ("os", "removable") and not d.removable and d.size_bytes > 0 and mr.dev_ok(d.dev_name):
            out[d.dev_name] = int(d.size_bytes)
    return out


def _drive_list(value: Any, what: str) -> list[str]:
    if not isinstance(value, list) or len(value) > mr.MAX_DATA or not all(mr.dev_ok(v) for v in value):
        raise ValueError(f"{what}: drive names as the machine lists them (sdb, nvme0n1).")
    return list(value)


def _checked_drives(names: list[str], listed: dict[str, int]) -> None:
    """Each drive listed now and free: not mounted, not part of a pool, array or the system."""
    from backend.hardware.disk_safety import check_disks

    gone = [n for n in names if n not in listed]
    if gone:
        raise ValueError(
            f"{', '.join(gone)}: not a drive this machine lists for pools now (the system disk and USB sticks never are)."
        )
    problems = check_disks([f"/dev/{n}" for n in names], allow_erase=True)
    if problems:
        raise ValueError("These drives can't be used: " + "; ".join(f"{p['disk']}: {p['reason']}" for p in problems))


def _free_target(name: str) -> str:
    """The pool's folder in the storage root, made by root, empty and with nothing mounted on it."""
    from backend.hardware.pal import pool_rules

    target = pool_rules.door_mount_target(os.path.join(config.POOL_PATH, name))
    if os.path.ismount(target) or os.listdir(target):
        raise ValueError(f"{target} is already in use: pick another name for the pool.")
    return target


def _own_folder(path: str, mode: int = 0o755) -> str:
    """A folder of root's at `path`, reached through no link."""
    os.makedirs(path, mode=mode, exist_ok=True)
    if os.path.realpath(path) != os.path.normpath(path) or os.stat(path).st_uid != os.geteuid():
        raise ValueError(f"{path} is not a folder only root may change.")
    return path


def _group() -> int:
    try:
        return grp.getgrnam(GROUP).gr_gid
    except KeyError:
        return -1


def _state_dir() -> str:
    _own_folder(mr.STATE_DIR, 0o750)
    gid = _group()
    if gid >= 0:
        os.chown(mr.STATE_DIR, 0, gid)
    os.chmod(mr.STATE_DIR, 0o750)
    return mr.STATE_DIR


# --- the record and the files the door writes ---------------------------------------------------------
def _write(path: str, text: str, mode: int = 0o644) -> None:
    tmp = f"{path}.new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        os.write(fd, text.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _save_record(row: dict[str, Any]) -> None:
    rows = [r for r in mr.records() if r["name"] != row["name"]] + [row]
    _own_folder(mr.ETC_DIR)
    _write(mr.record_file(), json.dumps({"pools": rows}, indent=1, sort_keys=True))


def _systemctl(*args: str, timeout: float = STOP_SECS) -> tuple[int, str]:
    return _run(["systemctl", *args], timeout=timeout)


def _format(dev: str, slot: str, pool: str, fs: str = "ext4") -> str:
    """A file system on the whole drive; its id. ext4 as Kiboto's ext4 pools (no space kept back for
    root; a safety drive holds one big file), or XFS."""
    label = mr.label(pool, slot, fs)
    if fs == "xfs":
        cmd = ["mkfs.xfs", "-f", "-q", "-L", label, f"/dev/{dev}"]
    else:
        extra = ["-T", "largefile4"] if slot.startswith("p") else []
        cmd = ["mkfs.ext4", "-F", "-q", "-m", "0", *extra, "-L", label, f"/dev/{dev}"]
    code, said = _run(cmd, timeout=MKFS_SECS)
    if code != 0:
        raise RuntimeError(f"/dev/{dev} could not be formatted: {said[:200]}")
    _run(["udevadm", "settle", "--timeout=30"], timeout=40)  # the drive's /dev/disk/by-uuid name is there
    code, uuid = _run(["blkid", "-o", "value", "-s", "UUID", f"/dev/{dev}"])
    if code != 0 or not uuid.strip():
        raise RuntimeError(f"/dev/{dev} has no file system id after formatting.")
    return uuid.strip()


def _mount_drive(pool: str, slot: str, dev: str, fs: str = "ext4") -> dict[str, Any]:
    """Formats a drive and mounts it in its slot with a mount unit of its own."""
    from backend.hardware.pal import pool_registry

    uuid = _format(dev, slot, pool, fs)
    where = _own_folder(mr.slot_mount(pool, slot))
    pool_registry.protect(where, lambda cmd: (*_run(cmd), ""))  # unwritable while nothing is mounted on it
    unit = mr.unit_name(where)
    _write(os.path.join(mr.UNIT_DIR, unit), mr.drive_unit(pool, slot, uuid, fs=fs))
    _systemctl("daemon-reload")
    code, said = _systemctl("enable", "--now", unit)
    if code != 0 or not os.path.ismount(where):
        raise RuntimeError(f"/dev/{dev} could not be mounted at {where}: {said[:200]}")
    if slot.startswith("d"):
        _own_folder(os.path.join(where, mr.FILES))
    return {"slot": slot, "uuid": uuid, "unit": unit, "fs": fs}


def _undo(units: list[str], target: str) -> None:
    """What a failed creation set up is taken down again (the drives stay formatted), and the pool's
    folder goes when it is still empty."""
    for unit in reversed(units):
        _systemctl("disable", "--now", unit)
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(mr.UNIT_DIR, unit))
    _systemctl("daemon-reload")
    if not os.path.ismount(target):
        _run(["chattr", "-i", target])
        with contextlib.suppress(OSError):  # not empty, or already gone: left as it is
            os.rmdir(target)


# --- the operations -----------------------------------------------------------------------------------
def create_here(name: str, data: list[Any], parity: list[Any], fs: str = "ext4") -> dict[str, Any]:
    """The host door's media_pool.create: a media pool from these drives (their kernel names), the drives
    for files made `fs` (ext4 or xfs). A safety drive is ext4, or XFS when it is larger than one ext4 file
    can be (mr.safety_fs)."""
    from backend.hardware.pal import pool_registry, pool_rules

    if fs not in mr.FS_KINDS:
        raise ValueError("fs: ext4 or xfs.")
    pool_rules.new_pool_name(name)
    if mr.find(name) or pool_registry.find(name):
        raise ValueError(f"A pool named {name} is already there.")
    data, parity = _drive_list(data, "data"), _drive_list(parity, "parity")
    listed = listed_drives()
    _checked_drives(data + parity, listed)
    problems = mr.check_plan([(d, listed[d]) for d in data], [(p, listed[p]) for p in parity])
    if problems:
        raise ValueError(" ".join(problems))
    target = _free_target(name)
    slots = [(f"d{i}", dev) for i, dev in enumerate(data, 1)] + [(f"p{i}", dev) for i, dev in enumerate(parity, 1)]
    logger.warning("[Media pool] Making %s on %s", name, ", ".join(f"{s}={d}" for s, d in slots))
    units: list[str] = []
    drives = []
    try:
        _own_folder(os.path.join(mr.MEDIA_ROOT, name))
        for slot, dev in slots:
            made = _mount_drive(name, slot, dev, fs if slot[0] == "d" else mr.safety_fs(listed[dev]))
            units.append(made["unit"])
            drives.append({**made, "size_bytes": listed[dev], "role": "data" if slot[0] == "d" else "parity"})
        _own_folder(os.path.join(_state_dir(), name), 0o700)
        _own_folder(mr.CONF_DIR)
        data_slots, safety = [s for s, _ in slots if s[0] == "d"], [s for s, _ in slots if s[0] == "p"]
        _write(mr.conf_path(name), mr.snapraid_conf(name, data_slots, safety))
        pool_registry.protect(target, lambda cmd: (*_run(cmd), ""))
        unit = mr.unit_name(target)
        _write(os.path.join(mr.UNIT_DIR, unit), mr.pool_unit(name, data_slots, target))
        units.append(unit)
        _systemctl("daemon-reload")
        code, said = _systemctl("enable", "--now", unit)
        if code != 0 or not os.path.ismount(target):
            raise RuntimeError(f"The pool's folder {target} could not be mounted: {said[:200]}")
    except (OSError, ValueError, RuntimeError):
        _undo(units, target)
        raise
    row = {"name": name, "mount": target, "unit": unit, "drives": drives, "created_at": time.time(), "fs": fs}
    _save_record(row)
    from backend.services import web_user

    web_user.let_into_pools([target])
    return {"status": "provisioned", "name": name, "mountpoint": target, "drives": drives}


def _busy(name: str) -> bool:
    return _systemctl("is-active", f"{UNIT_PREFIX}{name}", timeout=20)[1].strip() in ("active", "activating")


def run_here(name: str, action: str, disk: str, force: bool) -> dict[str, Any]:
    """The host door's media_pool.run: one SnapRAID run of a pool this door made, as a unit of its own
    at idle priority (snapraid_runner.py). `disk` only for "fix" (a slot of the pool's own record);
    `force` only for "sync" (an administrator's "Sync anyway"). {"started"} or {"started": False, "why"}."""
    from backend.services import snapraid_runner

    row = mr.find(name)
    if row is None:
        raise LookupError("There is no media pool of that name.")
    if action not in snapraid_runner.ACTIONS:
        raise ValueError("A media pool runs sync, diff, scrub or fix.")
    if action == "fix" and not any(d["slot"] == disk for d in row["drives"]):
        raise ValueError("Fix needs one of the pool's drives.")
    if action != "fix" and disk:
        raise ValueError("Only a fix names a drive.")
    if force and action != "sync":
        raise ValueError("Only a sync can be run anyway.")
    conf, state = mr.conf_path(name), mr.state_path(name, _state_dir())
    if not os.path.isfile(conf) or not state:
        raise RuntimeError(f"{name} has no SnapRAID configuration.")
    if _busy(name):
        return {"started": False, "why": "busy"}
    cmd = [
        "systemd-run", "--quiet", "--collect", "--unit", f"{UNIT_PREFIX}{name}",
        "--description", f"Kiboto media pool {name}: {action}", "-p", "Nice=19", "-p", "IOSchedulingClass=idle",
        "--", sys.executable, os.path.abspath(snapraid_runner.__file__),
        conf, state, action, mr.snap_name(disk) if disk else "", "1" if force else "0", str(_group()),
    ]  # fmt: skip
    code, said = _run(cmd, timeout=30)
    if code != 0:
        raise RuntimeError(f"The SnapRAID run of {name} did not start: {said[:200]}")
    logger.info("[Media pool] %s: %s started%s", name, action, " (anyway)" if force else "")
    return {"started": True}


def replace_here(name: str, slot: str, disk: str) -> dict[str, Any]:
    """The host door's media_pool.replace: a new drive formatted and mounted in the place of a failed
    one (slot), then its files rebuilt from the safety copy and checked (a "fix" run). A drive for files
    must be at least as large as the one it replaces; a safety drive at least as large as the largest
    drive for files."""
    row = mr.find(name)
    if row is None:
        raise LookupError("There is no media pool of that name.")
    old = next((d for d in row["drives"] if d["slot"] == slot), None)
    if old is None or not mr.dev_ok(disk):
        raise ValueError("Pick one of the pool's drives and a new drive for it.")
    listed = listed_drives()
    _checked_drives([disk], listed)
    if slot.startswith("d"):
        need = int(old.get("size_bytes") or 0)
    else:
        need = max((int(d.get("size_bytes") or 0) for d in row["drives"] if d["slot"].startswith("d")), default=0)
    if listed[disk] < need:
        raise ValueError(f"{disk} ({mr.tb(listed[disk])}) is smaller than the {mr.tb(need)} this place needs.")
    if _busy(name):
        return {"started": False, "why": "busy"}
    logger.warning("[Media pool] %s: drive %s goes on %s", name, slot, disk)
    _systemctl("stop", str(row.get("unit") or mr.unit_name(row["mount"])))
    _systemctl("stop", mr.unit_name(mr.slot_mount(name, slot)))
    fs = str(row.get("fs") or "ext4") if slot.startswith("d") else mr.safety_fs(listed[disk])
    made = _mount_drive(name, slot, disk, fs if fs in mr.FS_KINDS else "ext4")
    code, said = _systemctl("start", str(row.get("unit") or mr.unit_name(row["mount"])))
    if code != 0:
        logger.warning("[Media pool] %s's folder did not come back: %s", name, said)
    drives = [d if d["slot"] != slot else {**d, **made, "size_bytes": listed[disk]} for d in row["drives"]]
    _save_record({**row, "drives": drives})
    return {**run_here(name, "fix", slot, False), "slot": slot, "drive": disk}


# --- taking a pool apart, every file kept ---------------------------------------------------------------
def _under(path: str, root: str) -> bool:
    path, root = os.path.normpath(path), os.path.normpath(root)
    return path == root or path.startswith(root + os.sep)


def _small_text(path: str) -> str:
    from backend.fsutil import read_small_file

    try:
        return (read_small_file(path, 4 * 1024 * 1024) or b"").decode("utf-8", "replace")
    except OSError:
        return ""


def _samba_shares(mount: str) -> list[str]:
    """The file server's shared folders inside `mount`, from root's checked copy of its settings."""
    found, section = [], ""
    for line in _small_text(SAMBA_CONF).splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif section and line.split("=", 1)[0].strip().lower() == "path" and "=" in line:
            if _under(line.split("=", 1)[1].strip(), mount):
                found.append(section)
    return found


def _nfs_exports(mount: str) -> list[str]:
    """The NFS exports of folders inside `mount` (the first word of each line is the folder)."""
    found = []
    for path in NFS_FILES:
        for line in _small_text(path).splitlines():
            words = line.split()
            if words and not words[0].startswith("#") and _under(words[0].strip('"'), mount):
                found.append(words[0].strip('"'))
    return found


def users_of(mount: str) -> list[str]:
    """What still uses a media pool's folder, in plain words: shared folders, NFS exports, Kiboto's own
    places (people's homes, apps, virtual machines) and anything mounted inside it. Read from root's own
    files and the kernel's list of mounts, never from the web process's."""
    from backend import door_places

    said = []
    shares = _samba_shares(mount)
    if shares:
        said.append("shared folders " + ", ".join(sorted(set(shares))))
    exports = _nfs_exports(mount)
    if exports:
        said.append("NFS exports " + ", ".join(sorted(set(exports))))
    places = [k for k in door_places.KINDS if door_places.recorded(k) and _under(door_places.recorded(k), mount)]
    if places:
        said.append("Kiboto's folder for " + ", ".join(places))
    inside = sorted({mp for mp, _src in door_places.sources(pool_kinds_only=False) if mp.startswith(mount + "/")})
    if inside:
        said.append("folders mounted inside it: " + ", ".join(inside))
    return said


def _drop_record(name: str) -> None:
    rows = [r for r in mr.records() if r["name"] != name]
    _write(mr.record_file(), json.dumps({"pools": rows}, indent=1, sort_keys=True))


def _forget_state(name: str) -> None:
    """The pool's run state and SnapRAID's list on the system disk (Kiboto's files, never a person's)."""
    state = mr.state_path(name)
    for path in [state, f"{state}.lock"] if state else []:
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)
    state_root = os.path.normpath(mr.STATE_DIR)
    folder = os.path.normpath(os.path.join(state_root, name))
    if not folder.startswith(state_root + os.sep):
        return
    for part in STATE_FILES:
        target = os.path.normpath(os.path.join(folder, part))
        if not target.startswith(folder + os.sep):
            continue
        with contextlib.suppress(FileNotFoundError):
            os.remove(target)
    with contextlib.suppress(OSError):  # anything else in it stays, and so does the folder
        os.rmdir(folder)


def _empty_folder_gone(path: str) -> bool:
    """An empty mount folder removed (it was made unwritable while empty); a folder with anything in it, or
    one something is mounted on, stays as it is. Nothing inside a folder is ever deleted here."""
    from backend.hardware.pal import pool_registry

    path = os.path.normpath(path)
    media_root = os.path.normpath(mr.MEDIA_ROOT)
    pool_root = os.path.normpath(config.POOL_PATH)
    if not (path.startswith(media_root + os.sep) or path.startswith(pool_root + os.sep)):
        return False  # only a media pool's own mount folders are ever removed here
    if not os.path.isdir(path) or os.path.islink(path) or os.path.ismount(path):
        return not os.path.lexists(path)
    pool_registry.unprotect(path, lambda cmd: (*_run(cmd), ""))
    try:
        os.rmdir(path)
    except OSError:
        pool_registry.protect(path, lambda cmd: (*_run(cmd), ""))
        return False
    return True


def remove_here(name: str) -> dict[str, Any]:
    """The host door's media_pool.remove: Kiboto stops using these drives as one pool. Refused while a run
    is under way or while anything uses the pool's folder (users_of). The pool's folder and then each
    drive is unmounted (a drive that stays open puts everything back as it was), their mount units, the
    SnapRAID configuration, the run state and the door's record go, and the empty mount folders. Nothing
    is formatted, wiped or deleted on a drive: each keeps its files in its folder "files" (and SnapRAID's
    own files beside them) and can be mounted alone."""
    row = mr.find(name)
    if row is None:
        raise LookupError("There is no media pool of that name.")
    if _busy(name):
        raise ValueError("A run of this pool is under way: wait until it has finished, then remove the pool.")
    mount = os.path.normpath(row["mount"])
    pool_root = os.path.normpath(config.POOL_PATH)
    if not mount.startswith(pool_root + os.sep):
        raise ValueError(f"{name}: its folder is not in the storage root; nothing was changed.")
    users = users_of(mount)
    if users:
        raise ValueError(
            f"{name} is still in use by {'; '.join(users)}. Remove them or move them to another pool first."
        )
    media_root = os.path.normpath(mr.MEDIA_ROOT)
    drives = []
    for d in row["drives"]:
        where = os.path.normpath(mr.slot_mount(name, d["slot"]))
        if not where.startswith(media_root + os.sep):
            raise ValueError(f"{name}: a drive's folder is not under {media_root}; nothing was changed.")
        drives.append((d["slot"], where))
    pool_unit, drive_units = mr.unit_name(mount), [mr.unit_name(where) for _slot, where in drives]
    logger.warning("[Media pool] Taking %s apart; every drive keeps its files", name)
    _systemctl("stop", pool_unit)
    if os.path.ismount(mount):
        raise RuntimeError(f"{mount} is still open (a program has files of it open): close them, then try again.")
    for unit in drive_units:
        _systemctl("stop", unit)
    still = [where for _slot, where in drives if os.path.ismount(where)]
    if still:
        for unit in [*drive_units, pool_unit]:
            _systemctl("start", unit)
        raise RuntimeError(f"{', '.join(still)} could not be unmounted: the pool is back as it was.")
    for unit in [pool_unit, *drive_units]:
        _systemctl("disable", unit)
        unit_root = os.path.normpath(mr.UNIT_DIR)
        unit_file = os.path.normpath(os.path.join(unit_root, unit))
        if not unit_file.startswith(unit_root + os.sep) or os.path.dirname(unit_file) != unit_root:
            continue
        with contextlib.suppress(FileNotFoundError):
            os.remove(unit_file)
    _systemctl("daemon-reload")
    with contextlib.suppress(FileNotFoundError):
        os.remove(mr.conf_path(name))
    _drop_record(name)
    _forget_state(name)
    left = [
        p for p in [*(w for _s, w in drives), os.path.join(mr.MEDIA_ROOT, name), mount] if not _empty_folder_gone(p)
    ]
    kept = [{"slot": d["slot"], "uuid": d.get("uuid") or "", "fs": d.get("fs") or "ext4"} for d in row["drives"]]
    return {"removed": name, "drives": kept, "left": left}
