"""The host door's side of media pools (mkt-v): making one, starting its SnapRAID runs, and putting a
new drive in place of a failed one. Runs as root in the door (ADR 0006) and trusts nothing the web
process wrote: drives must be whole drives the machine lists now (never the system disk, never a
removable one, never one in use), a pool and a drive slot are looked up in the door's own record.

Three operations, each checked here (host_door.OPERATIONS):
  media_pool.create   formats each drive (ext4, as Kiboto's ext4 pools), mounts it with a mount unit of
                      its own, writes SnapRAID's configuration and the mergerfs mount unit of the pool.
  media_pool.run      starts one SnapRAID run (snapraid_runner.py) as a unit of its own at idle priority.
  media_pool.replace  formats a new drive in a failed drive's place, mounts it there, then starts the
                      run that rebuilds its files from the safety copy and checks them.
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


def _format(dev: str, slot: str, pool: str) -> str:
    """An ext4 file system on the whole drive, as Kiboto's ext4 pools (no space kept back for root;
    a safety drive holds one big file); its id."""
    label = f"{pool[:12]}-{slot}"
    extra = ["-T", "largefile4"] if slot.startswith("p") else []
    code, said = _run(["mkfs.ext4", "-F", "-q", "-m", "0", *extra, "-L", label, f"/dev/{dev}"], timeout=MKFS_SECS)
    if code != 0:
        raise RuntimeError(f"/dev/{dev} could not be formatted: {said[:200]}")
    _run(["udevadm", "settle", "--timeout=30"], timeout=40)  # the drive's /dev/disk/by-uuid name is there
    code, uuid = _run(["blkid", "-o", "value", "-s", "UUID", f"/dev/{dev}"])
    if code != 0 or not uuid.strip():
        raise RuntimeError(f"/dev/{dev} has no file system id after formatting.")
    return uuid.strip()


def _mount_drive(pool: str, slot: str, dev: str) -> dict[str, Any]:
    """Formats a drive and mounts it in its slot with a mount unit of its own."""
    from backend.hardware.pal import pool_registry

    uuid = _format(dev, slot, pool)
    where = _own_folder(mr.slot_mount(pool, slot))
    pool_registry.protect(where, lambda cmd: (*_run(cmd), ""))  # unwritable while nothing is mounted on it
    unit = mr.unit_name(where)
    _write(os.path.join(mr.UNIT_DIR, unit), mr.drive_unit(pool, slot, uuid))
    _systemctl("daemon-reload")
    code, said = _systemctl("enable", "--now", unit)
    if code != 0 or not os.path.ismount(where):
        raise RuntimeError(f"/dev/{dev} could not be mounted at {where}: {said[:200]}")
    if slot.startswith("d"):
        _own_folder(os.path.join(where, mr.FILES))
    return {"slot": slot, "uuid": uuid, "unit": unit}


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
def create_here(name: str, data: list[Any], parity: list[Any]) -> dict[str, Any]:
    """The host door's media_pool.create: a media pool from these drives (their kernel names)."""
    from backend.hardware.pal import pool_registry, pool_rules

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
            made = _mount_drive(name, slot, dev)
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
    row = {"name": name, "mount": target, "unit": unit, "drives": drives, "created_at": time.time(), "fs": "ext4"}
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
    made = _mount_drive(name, slot, disk)
    code, said = _systemctl("start", str(row.get("unit") or mr.unit_name(row["mount"])))
    if code != 0:
        logger.warning("[Media pool] %s's folder did not come back: %s", name, said)
    drives = [d if d["slot"] != slot else {**d, **made, "size_bytes": listed[disk]} for d in row["drives"]]
    _save_record({**row, "drives": drives})
    return {**run_here(name, "fix", slot, False), "slot": slot, "drive": disk}
