"""Delete a pool and erase its drives (S29: the owner chose to build it, 12 Nov 2026: A + B).

The danger is erasing a drive that is not in the pool, so nothing here guesses:

- the pool's drives come from the pool's own tool (ZFS, Btrfs, mdadm), never from names or rules
  of thumb, and every one is checked on disk: its label must carry this pool's id;
- one drive that cannot be confirmed refuses the whole erase, before anything changes;
- other kinds of pool (Unraid's array and pools, a plain disk) are not offered: the host's own
  settings delete them (decision B). An ext4 pool is the exception when Kiboto made or imported it:
  its record names the file system, and on a machine Kiboto manages there are no other settings.

`run(cmd) -> (code, out, err)` is the caller's command runner, so tests use image files instead of
drives (decision A): mkfs.btrfs, blkid and wipefs work on files.
"""

import contextlib
import os
import re
import time
from collections.abc import Callable
from typing import Any

from backend.hardware import blockdev, findmnt_said
from backend.hardware.pal import pool_registry

Run = Callable[[list[str]], tuple[int, str, str]]

ERASABLE_KINDS = ("zfs", "btrfs", "md", "ext4")
# the small partition ZFS makes beside its own when it is given a whole drive
ZFS_RESERVED = "6a945a3b-1dd2-11b2-99a6-080020736631"
PROC = "/proc"  # where the programs holding a pool are read from (tests point it at a tree of their own)


class EraseRefused(Exception):
    """The erase would not be certain; nothing was changed. The message is for the person; what the
    tool itself said is `detail`, for the log (never in the message: it reads as a fault of theirs)."""

    def __init__(self, message: str, detail: str = "", erased: list[str] | None = None):
        super().__init__(message)
        self.detail = (detail or "").strip()[:400]
        self.erased = list(erased or [])  # drives already erased when it stopped


def kind_of(pool: Any) -> str:
    """'zfs', 'btrfs', 'md' or 'ext4' for a pool Kiboto can erase with certainty, else ''."""
    fs = str(getattr(pool, "fs_type", "") or "").lower()
    ptype = str(getattr(pool, "pool_type", "") or "").lower()
    if fs == "zfs" or ptype == "zfs_pool":
        return "zfs"
    if fs == "btrfs":
        return "btrfs"
    if fs == "ext4" and pool_registry.find(str(getattr(pool, "id", ""))):
        return "ext4"
    if ptype in ("mdadm", "md_raid", "raid") or str(getattr(pool, "id", "")).startswith("md"):
        return "md"
    return ""


def _kv(out: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def pool_id_and_devices(pool: Any, kind: str, run: Run) -> tuple[str, list[str]]:
    """The pool's own id and the devices its tool lists for it."""
    name = str(pool.id)
    if kind == "zfs":
        code, out, err = run(["zpool", "get", "-H", "-o", "value", "guid", name])
        if code != 0 or not out.strip():
            raise EraseRefused(f"ZFS did not give the id of {name}, so nothing is erased.", err or out)
        guid = out.strip()
        code, out, err = run(["zpool", "status", "-P", "-L", name])
        devs = re.findall(r"^\s+(/dev/\S+)\s", out, re.M) if code == 0 else []
        return guid, devs
    if kind == "btrfs":
        where = str(getattr(pool, "mountpoint", "") or name)
        code, out, err = run(["btrfs", "filesystem", "show", where])
        m = re.search(r"uuid:\s*([0-9a-f-]{36})", out or "")
        if code != 0 or not m:
            raise EraseRefused(f"Btrfs did not give the id of {name}, so nothing is erased.", err or out)
        if m.group(1) != (pool_registry.find(name) or {}).get("uuid"):
            raise EraseRefused(f"{name} is not mounted as the pool Kiboto recorded, so nothing is erased.")
        return m.group(1), re.findall(r"\spath\s+(\S+)", out)
    if kind == "md":
        dev = name if name.startswith("/dev/") else f"/dev/{name}"
        code, out, err = run(["mdadm", "--detail", "--export", dev])
        info = _kv(out) if code == 0 else {}
        if not info.get("MD_UUID"):
            raise EraseRefused(f"mdadm did not give the id of {name}, so nothing is erased.", err or out)
        devs = [v for k, v in info.items() if re.fullmatch(r"MD_DEVICE_\w+_DEV", k)]
        return info["MD_UUID"], devs
    if kind == "ext4":
        where = str(getattr(pool, "mountpoint", "") or "")
        code, out, _err = run(["findmnt", "-rno", "UUID,SOURCE", "-M", where])
        found = findmnt_said.top(out).split()  # one mount can be listed twice (findmnt_said)
        if code != 0 or len(found) != 2 or found[0] != (pool_registry.find(name) or {}).get("uuid"):
            raise EraseRefused(f"{name} is not mounted as the pool Kiboto recorded, so nothing is erased.")
        return found[0], [found[1]]
    raise EraseRefused("Kiboto deletes only ZFS, Btrfs and mdadm pools; delete this one in the host's own settings.")


def label_of(dev: str, kind: str, run: Run) -> str:
    """The pool id written on the device itself ('' when there is none)."""
    if kind == "zfs":
        code, out, _ = run(["zdb", "-l", dev])
        m = re.search(r"^\s*pool_guid:\s*(\d+)", out or "", re.M) if code == 0 else None
        return m.group(1) if m else ""
    if kind in ("btrfs", "ext4"):
        code, out, _ = run(["blkid", "-p", "-o", "export", dev])
        info = _kv(out) if code == 0 else {}
        return info.get("UUID", "") if info.get("TYPE") == kind else ""
    if kind == "md":
        code, out, _ = run(["mdadm", "--examine", "--export", dev])
        return _kv(out).get("MD_UUID", "") if code == 0 else ""
    return ""


def emptied_disks(devices: list[str], run: Run) -> list[str]:
    """The whole drives that hold nothing but this pool's partitions and the small one ZFS reserves
    beside them. Their partition table is erased too, or the drive would still read as holding data."""
    disks: list[str] = []
    for dev in devices:
        code, parent, _ = run(["lsblk", "-ndo", "PKNAME", dev])
        disk = f"/dev/{parent.strip()}" if code == 0 and parent.strip() else ""
        if not disk or disk in disks:
            continue
        code, kids, _ = run(["lsblk", "-rno", "PATH,TYPE,PARTTYPE", disk])
        parts = [line.split() for line in kids.splitlines() if " part" in line] if code == 0 else []
        if parts and all(p[0] in devices or (len(p) > 2 and p[2].lower() == ZFS_RESERVED) for p in parts):
            disks.append(disk)
    return disks


def _backing(mapper: str, run: Run) -> str:
    """The drive under an open LUKS container, as cryptsetup says ("" when it is not one)."""
    code, out, _ = run(["cryptsetup", "status", mapper])
    for line in out.splitlines() if code == 0 else []:
        key, _, value = line.strip().partition(":")
        if key.strip() == "device" and value.strip().startswith("/dev/"):
            return os.path.realpath(value.strip())
    return ""


def _luks_disks(row: dict[str, Any], drives: list[str] | None = None, run: Run | None = None) -> list[str]:
    """A LUKS pool's drives, found by their containers' UUIDs on disk now (never the record's names).
    The record is the web user's file: a UUID put in it (the system disk's container) would have its
    key slots destroyed (B3-5). A drive is taken only when one of the pool's confirmed containers is
    open on it; any other refuses the erase."""
    if not row.get("luks"):
        return []
    from backend.hardware.pal import pool_luks

    disks = pool_luks.devices(row)
    if drives is None or run is None:
        return disks
    under = {_backing(d, run) for d in drives} - {""}
    stray = [d for d in disks if os.path.realpath(d) not in under]
    if stray or len(disks) != len(row.get("luks") or []):
        raise EraseRefused(
            f"{', '.join(stray) or 'A drive of this pool'} could not be confirmed as part of this pool, so nothing is erased."
        )
    return disks


def _a_drive_path(device: str) -> bool:
    """A pool's tool lists drives by their /dev path; anything else (a file, a link elsewhere) is refused."""
    return device.startswith("/dev/")


def plan(pool: Any, run: Run) -> dict[str, Any]:
    """What would be erased, every drive confirmed on disk; raises EraseRefused otherwise."""
    kind = kind_of(pool)
    if not kind:
        raise EraseRefused(
            "Kiboto deletes only ZFS, Btrfs and mdadm pools; delete this one in the host's own settings."
        )
    from backend import door

    if kind in ("btrfs", "ext4") and door.inside() and not getattr(pool, "mountpoint", ""):
        raise EraseRefused(f"{pool.name} is not mounted where Kiboto keeps it, so nothing is erased.")
    pid, devices = pool_id_and_devices(pool, kind, run)
    if not devices:
        raise EraseRefused(f"{pool.name}: its drives could not be listed, so nothing is erased.")
    from backend.hardware.pal import pool_live

    system = pool_live.system_devices(run)
    if any(not _a_drive_path(d) or os.path.realpath(d) in system for d in devices):
        raise EraseRefused(f"{pool.name} lists a drive the system runs from, so nothing is erased.")
    drives = [{"device": d, "label": label_of(d, kind, run)} for d in devices]
    stray = [d["device"] for d in drives if d["label"] != pid]
    if stray:
        raise EraseRefused(f"{', '.join(stray)} could not be confirmed as part of {pool.name}, so nothing is erased.")
    from backend.hardware.pal import pool_registry

    row = pool_registry.find(str(pool.id)) or {}
    return {
        "pool": str(pool.id),
        "name": str(pool.name),
        "kind": kind,
        "id": pid,
        "drives": [d["device"] for d in drives],
        "whole_disks": emptied_disks(devices, run) if kind == "zfs" else [],
        "mountpoint": getattr(pool, "mountpoint", "") or "",
        # btrfs or ext4 on LUKS drives (B16): the containers under the drives above
        "luks": list(row.get("luks") or []),
        "luks_disks": _luks_disks(row, [d["device"] for d in drives], run),
    }


def _places_of(mp: str, mountinfo: str) -> list[str]:
    """Every path the pool's file system shows at: its own mount point and any bind mount of it
    elsewhere (the same device in the mount table). Paths below them are on the pool too."""
    rows = blockdev.read_mounts(mountinfo)
    own = next((m["majmin"] for m in rows if m["mountpoint"].rstrip("/") == mp), "")
    return sorted({mp} | {m["mountpoint"].rstrip("/") for m in rows if own and m["majmin"] == own} - {""})


def _on(path: str, places: list[str]) -> bool:
    path = path.removesuffix(" (deleted)")
    return any(path == pl or path.startswith(pl + "/") for pl in places)


def _links(pid_dir: str) -> list[str]:
    """Where a program stands, runs from and has files open or mapped: what keeps a file system busy."""
    names = [os.path.join(pid_dir, n) for n in ("cwd", "root", "exe")]
    with contextlib.suppress(OSError):  # gone, or not ours to read: its fds are not counted
        names += [os.path.join(pid_dir, "fd", fd) for fd in os.listdir(os.path.join(pid_dir, "fd"))]
    out = []
    for name in names:
        try:
            out.append(os.readlink(name))
        except OSError:  # a kernel thread has none; a program can end while we look
            continue
    with contextlib.suppress(OSError):  # no maps to read (a kernel thread, or it ended)
        with open(os.path.join(pid_dir, "maps"), encoding="utf-8", errors="replace") as f:
            out += [line.split(None, 5)[5].strip() for line in f if len(line.split(None, 5)) == 6]
    return out


def programs_on(mp: str, proc: str = "") -> list[int]:
    """The programs holding files on the pool mounted at `mp`, read from /proc itself (the image has
    no fuser): each one's working folder, root, program file, open files and mapped files. This
    process is left out."""
    proc = proc or PROC
    places = _places_of(os.path.realpath(mp).rstrip("/") or mp, os.path.join(proc, "self", "mountinfo"))
    try:
        pids = sorted(int(n) for n in os.listdir(proc) if n.isdigit())
    except OSError:
        return []
    return [
        pid for pid in pids if pid != os.getpid() and any(_on(x, places) for x in _links(os.path.join(proc, str(pid))))
    ]


def program_name(pid: int, proc: str = "") -> str:
    """How a program holding a pool is shown: its name and number, "tail (14429)", read from
    /proc/<pid>/comm; "PID 14429" when the name can't be read (it ended, or another's /proc)."""
    try:
        with open(os.path.join(proc or PROC, str(pid), "comm"), encoding="utf-8", errors="replace") as fh:
            name = fh.read(64).strip()
    except OSError:
        name = ""
    name = "".join(c for c in name if c.isprintable())
    return f"{name} ({pid})" if name else f"PID {pid}"


def no_compliance_lock(p: dict[str, Any], locks: list[dict[str, Any]]) -> None:
    """Refuses (EraseRefused) while any snapshot on the pool holds a compliance lock (WORM-ERASE): a
    lock no one may lift before its date, the pool's erase included. Each is named with its date.
    Governance locks do not refuse: the confirm dialog names them."""
    held = [x for x in locks if x.get("mode") == "compliance"]
    if held:
        dates = ", ".join(f"{x['name']} (until {time.strftime('%Y-%m-%d', time.localtime(x['until']))})" for x in held)
        raise EraseRefused(f"{p['name']} can't be erased while snapshots on it hold a compliance lock: {dates}.")


def holders(p: dict[str, Any], run: Run, containers: list[dict[str, Any]]) -> None:
    """Refuses (EraseRefused) while something holds the pool: a running app with a folder on it
    (`containers`, Docker's list of running ones) or another program with files open there. Checked
    before the pool is stopped: unmounted under a running app, its drives stay busy and can't be
    erased, and the pool would be left neither mounted nor deleted."""
    mp = str(p.get("mountpoint") or "").rstrip("/")
    if not mp:
        return
    apps = sorted(
        str((c.get("Names") or ["/?"])[0]).lstrip("/")
        for c in containers
        if any(
            str(m.get("Source") or "").rstrip("/") in (mp,) or str(m.get("Source") or "").startswith(mp + "/")
            for m in c.get("Mounts") or []
        )
    )
    others = len(programs_on(mp))
    if apps:
        raise EraseRefused(
            f"{p['name']} is in use by the apps {', '.join(apps)}. Stop them, then delete the pool again."
        )
    if others:
        raise EraseRefused(
            f"{p['name']} is in use: {others} programs have files open on it. Close them, then delete the pool again."
        )


def execute(p: dict[str, Any], run: Run) -> list[str]:
    """Stops the pool, then erases each confirmed drive's signatures. Returns the drives erased."""
    kind, name = p["kind"], p["pool"]
    if kind == "zfs":
        code, out, err = run(["zpool", "destroy", "-f", name])
        if code != 0:
            raise EraseRefused(f"ZFS did not delete {name}.", err or out)
    else:
        if p.get("mountpoint"):
            code, out, err = run(["umount", "--", p["mountpoint"]])
            if code != 0:
                raise EraseRefused(f"{p['name']} is in use and was not unmounted.", err or out)
        if kind == "md":
            run(["mdadm", "--stop", name if name.startswith("/dev/") else f"/dev/{name}"])
    erased = []
    for dev in p["drives"]:
        if kind == "zfs":
            run(["zpool", "labelclear", "-f", dev])
        elif kind == "md":
            run(["mdadm", "--zero-superblock", dev])
        code, out, err = run(["wipefs", "-a", dev])
        if code != 0:
            said = "the drives before it were" if erased else "no drive was"
            raise EraseRefused(f"{dev} was not erased; {said}.", err or out, erased)
        erased.append(dev)
    for disk in p.get("whole_disks") or []:  # after its partitions: the table that named them
        run(["wipefs", "-a", disk])
    if p.get("luks"):
        # the containers are closed, then their key slots destroyed: what is left can't be read
        from backend.hardware.pal import pool_luks

        pool_luks.close_all({"name": p["pool"], "luks": p["luks"]}, run)
        for disk in p.get("luks_disks") or []:
            run(["cryptsetup", "erase", "--batch-mode", disk])
            code, out, err = run(["wipefs", "-a", disk])
            if code != 0:
                raise EraseRefused(f"{disk} was not erased.", err or out)
            erased.append(disk)
    return erased
