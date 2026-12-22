"""The files a pool error damaged, one by one, each with "Put back an earlier version" (mkt-b).

What is read: each pool's last check as pool_alerts keeps it (`zpool status -v` names ZFS's damaged
files; nothing more is asked of ZFS), and for btrfs, whose scrub status gives counts only, the
kernel's own log, where a scrub writes the path of every block it found damaged and whether it
could repair it (kernel_telemetry, through the host door on Kiboto OS). ext4 and xfs on mdadm name
no file: those stay the pool alert they are. A btrfs read whose checksum failed on every copy, and a
check's report the kernel could not name, give only the subvolume and the file's number: btrfs names
them on an administrator's listing through the host door (storage.btrfs_inode_paths, feat-btrfs-path),
only on a pool whose drives are awake. A file's size, and whether it is still there, are looked at
only on a pool whose drives are awake: listing never wakes a drive.

Put back: the newest kept copy that reads back whole. The snapshots (file_versions.copies: ZFS's
own and Kiboto's btrfs ones) and Kiboto's backups (restic, offsite_backup) are tried newest first.
ZFS and btrfs check every block's checksum as it is read and restic every piece's hash, so a copy
that is damaged too fails its read, nothing of it stays, and the next one is tried. A snapshot copy
ZFS itself lists as damaged is never tried. The copy lands beside the file as "<name>
(restored)<ext>" by default, or over it when asked, the damaged file going to the Recycle Bin.
"""

from __future__ import annotations

import datetime
import errno
import hashlib
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

KINDS_NO_FILE = ("metadata", "object")  # nothing to put back: pool metadata, a file ZFS names by number only
BACKUP_VERSIONS = 5  # the newest versions of each backup that are looked in
KEPT_MARKS = 2000
_PROCESS = time.time_ns()
# a copy whose read failed its checksum: ZFS and btrfs answer EIO (ZFS's own ECKSUM is EBADE inside)
DAMAGED_READ = {errno.EIO, getattr(errno, "EBADE", 52), getattr(errno, "EILSEQ", 84)}
NO_ROOM = {errno.ENOSPC, getattr(errno, "EDQUOT", 122), errno.EROFS}

Rights = Callable[[str], tuple[bool, bool]]


def _state_file() -> str:
    return os.path.join(config.DATA_DIR, "damaged_files.json")


def _id(pool: str, raw: str) -> str:
    return hashlib.sha256(f"{pool}\0{raw}".encode("utf-8", "replace")).hexdigest()[:16]


# --- what the checks found ---------------------------------------------------------------------
def zfs_entries(check: dict[str, Any]) -> list[dict[str, Any]]:
    """The damaged things `zpool status -v` names for one pool: a file by its path, a file only
    the copy in a snapshot of which is damaged, a file of a dataset that is not mounted, and what
    has no name (pool metadata; a file deleted since, or one ZFS names by number only)."""
    damaged = check.get("damaged") or {}
    pool, found = str(check.get("name") or check.get("id") or ""), check.get("finished_at")
    out = []
    for raw in damaged.get("files") or []:
        raw = str(raw)
        entry: dict[str, Any] = {"pool": pool, "raw": raw, "found_at": found, "path": ""}
        head, sep, rest = raw.partition(":")
        if raw.startswith("/"):
            entry.update(kind="file", path=os.path.normpath(raw))
        elif sep and "@" in head:  # tank/data@auto-20261212:/photos/a.jpg
            entry.update(kind="snapshot_copy", snapshot=head.split("@", 1)[1], rel=rest.lstrip("/"))
        else:  # tank/data:/photos/a.jpg: a dataset that is not mounted here
            entry.update(kind="unreachable")
        out.append(entry)
    for raw in damaged.get("unnamed") or []:
        raw = str(raw)
        kind = "metadata" if raw.startswith("<metadata>") else "object"
        out.append({"pool": pool, "raw": raw, "found_at": found, "path": "", "kind": kind})
    for e in out:
        e["id"] = _id(pool, e["raw"])
    return out


_WHEN = re.compile(r"^\[(\w{3} \w{3} +\d+ \d\d:\d\d:\d\d \d{4})\]")
_DEVICE = re.compile(r"BTRFS \w+ \(device ([^)]+)\)")
_SCRUB_PATH = re.compile(
    r"error at logical (\d+) on dev (\S+?),? physical \d+,? root (\d+),? inode (\d+),? offset \d+,? "
    r"length \d+,? links \d+ \(path: (.*)\)\s*$"
)
_FIXED = re.compile(r"fixed up error at logical (\d+)")
# a check's report the kernel could not name (feat-btrfs-path): only the subvolume and the inode number
_SCRUB_UNNAMED = re.compile(
    r"error at logical (\d+) on dev (\S+?),? physical \d+,? root (\d+),? inode (\d+),? offset \d+:? "
    r"path resolving failed"
)
# a read outside a check that found a block whose checksum is wrong, on one copy ("mirror") of it
_CSUM_FAILED = re.compile(r"csum failed root (\d+) ino (\d+) off (\d+)\b.*?\bmirror (\d+)")
# the copies btrfs keeps of every data block, by the pool's data profile; a read error stays damage
# only when every copy failed (a RAID1 read that the other copy answered was repaired by the kernel)
COPIES = {"single": 1, "raid0": 1, "dup": 2, "raid1": 2, "raid10": 2, "raid1c3": 3, "raid1c4": 4}
LOOKUPS = 50  # names asked of the pool per listing at most


def _line_time(line: str) -> float | None:
    m = _WHEN.match(line.strip())
    if not m:
        return None
    try:
        return time.mktime(time.strptime(" ".join(m.group(1).split()), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


def parse_btrfs_kernel(lines: list[str]) -> list[dict[str, Any]]:
    """The files a btrfs scrub wrote to the kernel's log as damaged and did not repair: device,
    root (subvolume id), inode, path within that subvolume, when. A block it fixed from the other
    copy ("fixed up error at logical …") is not damage that stays."""
    # Logical addresses are local to a filesystem. A repair on a second pool
    # at the same offset must never conceal the first pool's damaged file.
    repaired_at: dict[tuple[str, str], int] = {}
    reports = []
    for index, line in enumerate(lines or []):
        dev = _DEVICE.search(line) or re.search(r" on dev (\S+?)(?:,|\s|$)", line)
        if m := _SCRUB_PATH.search(line):
            logical, on_dev, root, inode, path = m.groups()
            device = dev.group(1) if dev else os.path.basename(on_dev)
            reports.append((index, (device, logical), root, inode, path, on_dev, line))
        elif dev and (m := _FIXED.search(line)):
            repaired_at[(dev.group(1), m.group(1))] = index

    # A repair only clears earlier reports. The same block may later belong to another file.
    # Keep the latest unresolved details per path, even when another block of that file was fixed.
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for index, block, root, inode, path, on_dev, line in reports:
        if repaired_at.get(block, -1) > index:
            continue
        found[(block[0], root, path)] = {
            "device": block[0],
            "member": os.path.basename(on_dev),
            "root": int(root),
            "inode": int(inode),
            "path": path,
            "found_at": _line_time(line),
        }
    return list(found.values())


def parse_btrfs_unnamed(lines: list[str]) -> list[dict[str, Any]]:
    """The damaged files the kernel's log names only by subvolume id and inode number: a check's
    report whose path it could not resolve (and did not repair), and reads outside a check whose
    checksum failed. A read error says how many copies failed (`mirrors`, the most of any one place
    in the file); `scrub` marks a check's report, which is damage that stays."""
    repaired_at: dict[tuple[str, str], int] = {}
    scrubs: list[tuple[int, tuple[str, str], dict[str, Any]]] = []
    reads: dict[tuple[str, int, int], dict[str, Any]] = {}
    failed: dict[tuple[str, int, int, str], set[str]] = {}
    for index, line in enumerate(lines or []):
        dev = _DEVICE.search(line) or re.search(r" on dev (\S+?)(?:,|\s|$)", line)
        if m := _SCRUB_UNNAMED.search(line):
            logical, on_dev, root, inode = m.groups()
            device = dev.group(1) if dev else os.path.basename(on_dev)
            report = {"device": device, "member": os.path.basename(on_dev), "root": int(root), "inode": int(inode)}
            scrubs.append((index, (device, logical), {**report, "found_at": _line_time(line), "scrub": True}))
        elif dev and (m := _FIXED.search(line)):
            repaired_at[(dev.group(1), m.group(1))] = index
        elif dev and (m := _CSUM_FAILED.search(line)):
            root, inode, off, mirror = m.groups()
            key = (dev.group(1), int(root), int(inode))
            failed.setdefault((*key, off), set()).add(mirror)
            row = reads.setdefault(key, {"device": key[0], "member": "", "root": key[1], "inode": key[2]})
            row.update(found_at=_line_time(line), scrub=False)
            row["mirrors"] = max(row.get("mirrors", 0), len(failed[(*key, off)]))
    out = [r for index, block, r in scrubs if repaired_at.get(block, -1) <= index]
    return out + list(reads.values())


def _disk_of(dev: str) -> str:
    """sdb1 → sdb, nvme0n1p2 → nvme0n1."""
    m = re.match(r"^(nvme\d+n\d+|mmcblk\d+)p\d+$", dev) or re.match(r"^([a-z]+?)\d+$", dev)
    return m.group(1) if m else dev


def _report_pool(report: dict[str, Any], pools: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Prefer an exact partition. Only use a whole-drive name when just one pool fits."""
    devices = [{os.path.basename(d) for d in p.get("devices") or [] if d} for p in pools]
    said = {os.path.basename(d) for d in (report.get("device"), report.get("member")) if d}
    exact = [pool for pool, names in zip(pools, devices, strict=True) if said & names]
    if exact:
        return exact[0] if len(exact) == 1 else None
    # sdb and sdb1 can refer to the same drive. sdb1 and sdb2 are distinct.
    matches = [
        pool
        for pool, names in zip(pools, devices, strict=True)
        if any(_disk_of(d) in names for d in said) or any(_disk_of(d) in said for d in names)
    ]
    return matches[0] if len(matches) == 1 else None


def _subvolume_paths(pool_id: str) -> dict[int, str]:
    """{subvolume id: its path below the pool's top}, through the host door on Kiboto OS."""
    from backend.hardware.pal import btrfs_subvolumes

    try:
        listed = btrfs_subvolumes.list_subvolumes(pool_id)
    except (OSError, RuntimeError, ValueError, LookupError):
        logger.debug("[Damaged] the subvolumes of %s could not be read", pool_id, exc_info=True)
        return {}
    rows = listed.get("items") if isinstance(listed, dict) else None
    return {int(r["id"]): str(r.get("path") or "") for r in rows or [] if isinstance(r, dict) and "id" in r}


def btrfs_entries(
    check: dict[str, Any], found: list[dict[str, Any]], only: bool, *, pools: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """One btrfs pool's damaged files from the scrub's log lines (parse_btrfs_kernel); `only`: this
    is the one btrfs pool whose check found errors, so a line naming no drive of it is its."""
    pool, top = str(check.get("name") or check.get("id") or ""), str(check.get("mountpoint") or "")
    mine = (
        found if only and not check.get("devices") else [e for e in found if _report_pool(e, pools or [check]) is check]
    )
    subvols = _subvolume_paths(str(check.get("id") or "")) if any(e["root"] != 5 for e in mine) else {}
    out = []
    for e in mine:
        if check.get("started_at") and (not e["found_at"] or e["found_at"] < check["started_at"]):
            continue  # older or undated lines cannot identify this check's errors
        raw = f"root {e['root']}:{e['path']}"
        entry: dict[str, Any] = {"pool": pool, "raw": raw, "found_at": e["found_at"] or check.get("finished_at")}
        below = "" if e["root"] == 5 else subvols.get(e["root"])
        if top.startswith("/") and below is not None:
            entry.update(kind="file", path=os.path.normpath(os.path.join(top, below, e["path"].lstrip("/"))))
        else:
            entry.update(kind="unreachable", path="")
        entry["inode"] = e["inode"]
        entry["root"] = e["root"]
        entry["id"] = _id(pool, f"{e['inode']}:{raw}")
        out.append(entry)
    return out


def _copies(check: dict[str, Any]) -> int | None:
    """How many copies of each data block the pool keeps, from its data profile in /sys (no drive
    is read); None when the profile is not known or keeps parity rather than copies (raid5/6)."""
    from backend.hardware.pal import base

    devices = [d for d in check.get("devices") or [] if d]
    profiles = base.btrfs_data_profiles(f"/dev/{devices[0]}") if devices else []
    counts = [COPIES.get(p) for p in profiles]
    return max(c for c in counts if c) if counts and all(counts) else None


Look = Callable[[dict[str, Any], int, int], list[str]]


def btrfs_unnamed_entries(
    check: dict[str, Any],
    reports: list[dict[str, Any]],
    only: bool,
    *,
    pools: list[dict[str, Any]] | None = None,
    look: Look | None = None,
) -> list[dict[str, Any]]:
    """One btrfs pool's damaged files the kernel named by number only (parse_btrfs_unnamed): a
    read error counts once every copy of the block failed. Each is named through `look` (the host
    door asks btrfs, feat-btrfs-path) when given; else, or when the file is not found, it stays an
    entry without a path. The id does not change with the name: a mark stays on it."""
    pool = str(check.get("name") or check.get("id") or "")
    mine = (
        reports
        if only and not check.get("devices")
        else [e for e in reports if _report_pool(e, pools or [check]) is check]
    )
    copies = _copies(check) if any(not e["scrub"] for e in mine) else None
    out = []
    for e in mine:
        if check.get("started_at") and (not e["found_at"] or e["found_at"] < check["started_at"]):
            continue  # what the last check saw was named by it, or was gone
        if not e["scrub"] and (copies is None or int(e.get("mirrors") or 0) < copies):
            continue  # another copy answered, and the kernel put the block right
        raw = f"root {e['root']} inode {e['inode']}"
        entry: dict[str, Any] = {"pool": pool, "raw": raw, "found_at": e["found_at"] or check.get("finished_at")}
        paths = look(check, e["root"], e["inode"]) if look else []
        entry.update(kind="file", path=paths[0]) if paths else entry.update(kind="unreachable", path="")
        entry.update(inode=e["inode"], root=e["root"], id=_id(pool, f"{e['inode']}:{raw}"))
        out.append(entry)
    return out


def _looker(allowed: bool) -> Look | None:
    """Names files by number through the host door, at most LOOKUPS per listing, and only on a pool
    whose drives are awake (asking reads the pool's own records): listing never wakes a drive."""
    if not allowed:
        return None
    left = [LOOKUPS]

    def look(check: dict[str, Any], root: int, inode: int) -> list[str]:
        from backend.hardware.pal import btrfs_subvolumes

        if left[0] <= 0 or _pool_asleep(str(check.get("mountpoint") or "")):
            return []
        left[0] -= 1
        try:
            got = btrfs_subvolumes.inode_paths(str(check.get("id") or check.get("name") or ""), root, inode)
        except (OSError, RuntimeError, ValueError, LookupError):
            logger.info("[Damaged] file %s of %s could not be named", inode, check.get("name"), exc_info=True)
            return []
        return [str(p) for p in (got.get("paths") or [])] if isinstance(got, dict) else []

    return look


def _kernel_lines() -> list[str]:
    from backend.hardware import kernel_telemetry

    got = kernel_telemetry.get_categorized_dmesg(max_lines=1000)
    return [str(x) for x in (got.get("recent_lines") or [])] if isinstance(got, dict) else []


def entries(look_up: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(every damaged thing the pools' last checks name, each pool's last check). Nothing is read
    when no check found anything and no drive of a btrfs pool counts errors: the checks are the
    ones pool_alerts read anyway. `look_up`: files the kernel named by number only are named
    through the host door (an administrator's listing, or an action on one)."""
    from backend.services import pool_alerts

    checked = pool_alerts.checks()
    out: list[dict[str, Any]] = []
    pools = [c for c in checked if c.get("fs_type") == "btrfs"]
    btrfs = [c for c in pools if int(c.get("errors") or 0) > 0]
    reads = [c for c in pools if int(c.get("errors") or 0) > 0 or int(c.get("member_errors") or 0) > 0]
    for c in checked:
        if (c.get("damaged") or {}).get("count") or (c.get("damaged") or {}).get("unnamed"):
            out.extend(zfs_entries(c))
    lines = _kernel_lines() if reads else []
    if btrfs:
        found = parse_btrfs_kernel(lines)
        for c in btrfs:
            out.extend(btrfs_entries(c, found, len(pools) == 1, pools=pools))
    unnamed = parse_btrfs_unnamed(lines) if reads else []
    if unnamed:
        named = {(e["pool"], e.get("root"), e.get("inode")) for e in out if e.get("inode")}
        look = _looker(look_up)
        for c in reads:
            more = btrfs_unnamed_entries(c, unnamed, len(pools) == 1, pools=pools, look=look)
            out.extend(e for e in more if (e["pool"], e["root"], e["inode"]) not in named)
    return out, checked


# --- marks: handled, put back ------------------------------------------------------------------
def _state() -> dict[str, Any]:
    data = read_json(_state_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def _hidden_for(entry: dict[str, Any], marks: dict[str, Any], username: str) -> bool:
    """Handled for this person: marked by them, or by an administrator for everyone, since the
    check that found it (a later check that finds it again shows it again)."""
    found = float(entry.get("found_at") or 0)
    for m in (marks.get(entry["id"]) or {}).values():
        if not isinstance(m, dict) or float(m.get("found") or 0) < found:
            continue
        if m.get("everyone") or m.get("by") == username:
            return True
    return False


def mark_handled(entry: dict[str, Any], username: str, everyone: bool, on: bool = True) -> None:
    """Marks a damaged file as handled, or not any more. An administrator's mark is for everyone;
    anyone else's only hides it from them (an administrator still sees it)."""
    with locked_json(_state_file()):
        data = _state()
        marks = data.setdefault("handled", {})
        mine = marks.setdefault(entry["id"], {})
        if on:
            mine[username] = {"by": username, "everyone": everyone, "at": time.time(), "found": entry.get("found_at")}
        else:
            mine.pop(username, None)
            if everyone:  # an administrator takes back every mark for everyone
                for who in [w for w, m in mine.items() if isinstance(m, dict) and m.get("everyone")]:
                    mine.pop(who, None)
            if not mine:
                marks.pop(entry["id"], None)
        _trim(marks)
        atomic_write_json(_state_file(), data)


def _trim(table: dict[str, Any]) -> None:
    while len(table) > KEPT_MARKS:
        table.pop(next(iter(table)), None)


def _note_put_back(entry_id: str, record: dict[str, Any]) -> None:
    with locked_json(_state_file()):
        data = _state()
        table = data.setdefault("put_back", {})
        if record.get("state") != "running" and entry_id in table and table[entry_id].get("job") != record.get("job"):
            return  # a newer attempt owns the row
        table.pop(entry_id, None)
        table[entry_id] = record
        _trim(table)
        atomic_write_json(_state_file(), data)


# --- the list as a person sees it --------------------------------------------------------------
def _pool_asleep(mountpoint: str) -> bool:
    """Whether a pool's drives are known to be asleep (asked without waking them)."""
    if not mountpoint:
        return False
    try:
        from backend.hardware import power_state
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(mountpoint, unknown=power_state.CHECK))
    except (ImportError, OSError, ValueError, RuntimeError):
        logger.debug("[Damaged] standby check for %s failed", mountpoint, exc_info=True)
        return False


def _shares() -> dict[str, str]:
    from backend.hardware.pal_storage import get_storage_platform

    try:
        listed = get_storage_platform().list_shares()
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Damaged] the shared folders could not be read", exc_info=True)
        return {}
    return {str(s.name): os.path.normpath(str(s.mountpoint)) for s in listed if getattr(s, "mountpoint", "")}


def where(path: str, shares: dict[str, str]) -> dict[str, Any]:
    """Where a file is, in the household's words: a shared folder's name, or whose private folder,
    and the folders below it ("Photos", ["2024"]). Read from the path's words: no disk is looked at."""
    from backend import places

    norm = os.path.normpath(path)
    for root in places.homes_roots():
        if norm.startswith(root.rstrip("/") + "/"):
            parts = norm[len(root.rstrip("/")) + 1 :].split("/")
            if len(parts) > 1:
                return {"kind": "home", "name": parts[0].lower(), "folders": parts[1:-1]}
    best = max(
        (n for n, mp in shares.items() if norm.startswith(mp.rstrip("/") + "/")),
        key=lambda n: len(shares[n]),
        default="",
    )
    if best:
        return {"kind": "share", "name": best, "folders": norm[len(shares[best].rstrip("/")) + 1 :].split("/")[:-1]}
    return {"kind": "other", "name": "", "folders": []}


def _looked_at(path: str) -> tuple[int | None, bool | None]:
    """(size, gone) of a file on an awake pool."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, True
    except OSError:
        return None, None
    return int(st.st_size), False


def _sees(principal: Any, entry: dict[str, Any], awake: bool, admin: bool) -> bool:
    """Admins see every damaged thing; anyone else the files they may open today (homes stay
    private), and what has no file only with storage rights. A file on a sleeping pool is not
    looked up for them: that would wake it."""
    if admin:
        return True
    if not entry["path"]:
        return entry["kind"] in KINDS_NO_FILE and principal.has_any_scope(
            "storage:read", "storage:write", "storage:admin"
        )
    if not awake:
        return False
    from backend.services.path_access import user_can_access_path

    return user_can_access_path(entry["path"], principal)


def _same_file(entry: dict[str, Any]) -> bool:
    """A kernel report belongs to a Btrfs inode, not the next file at its path."""
    if not entry.get("inode") or not entry["path"]:
        return True
    try:
        current = os.lstat(entry["path"])
    except FileNotFoundError:
        return True  # a separate restore can still fill an empty name
    except OSError:
        return False
    return (
        current.st_ino == entry["inode"]
        and stat.S_ISREG(current.st_mode)
        and (not entry.get("found_at") or int(current.st_mtime) <= entry["found_at"])
    )


def _current_attempt(entry: dict[str, Any], record: Any) -> dict[str, Any] | None:
    if not isinstance(record, dict) or record.get("found") != entry.get("found_at"):
        return None
    if record.get("state") == "running" and record.get("process") != _PROCESS:
        return {**record, "state": "failed", "error": "broken"}
    return record


def listing(principal: Any, rights: Rights, include_handled: bool = False) -> dict[str, Any]:
    """The damaged files this person may see, each with what they may do (`rights(path)`: may
    put back a copy, may replace), and each pool's last check for the empty state."""
    from backend.services.path_access import files_admin

    admin = files_admin(principal)
    found, checked = entries(look_up=admin)
    username = str(getattr(principal, "username", "") or "")
    state = _state()
    marks, put = state.get("handled") or {}, state.get("put_back") or {}
    awake = {c["name"]: not _pool_asleep(c.get("mountpoint") or "") for c in checked}
    shares = _shares() if any(e["path"] for e in found) else {}
    items, handled, asleep = [], 0, False
    named: dict[str, int] = {}
    stale: set[str] = set()
    for e in found:
        pool_awake = awake.get(e["pool"], True)
        if pool_awake and not _same_file(e):
            stale.add(e["pool"])
            continue
        if e["path"]:
            named[e["pool"]] = named.get(e["pool"], 0) + 1
        elif e.get("inode"):
            stale.add(e["pool"])
        if not _sees(principal, e, pool_awake, admin):
            asleep = asleep or (not pool_awake and bool(e["path"]))
            continue
        hidden = _hidden_for(e, marks, username)
        handled += int(hidden)
        if hidden and not include_handled:
            continue
        items.append(_item(e, shares, pool_awake, admin, rights, hidden, _current_attempt(e, put.get(e["id"]))))
    # Btrfs reports damaged blocks, not an exact file count. More errors than
    # current paths mean the list may be incomplete, even with some matches.
    for check in checked:
        if check.get("fs_type") == "btrfs" and int(check.get("errors") or 0) > named.get(check["name"], 0):
            stale.add(check["name"])
    return {
        "checks": [
            {
                "pool": c["name"],
                "state": c.get("state") or "",
                "finished_at": c.get("finished_at"),
                **({"unlocated": True} if c["name"] in stale or (c.get("errors") and c["name"] not in named) else {}),
            }
            for c in checked
        ],
        "checked_at": max((float(c["finished_at"]) for c in checked if c.get("finished_at")), default=None),
        "items": items,
        "handled": handled,
        "more": _more(checked, admin),
        "asleep": asleep,
    }


def _more(checked: list[dict[str, Any]], admin: bool) -> int:
    """Damaged files ZFS counted beyond the ones it lists (zpool status -v lists the first 100 here)."""
    if not admin:
        return 0
    return sum(
        max(0, int((c.get("damaged") or {}).get("count") or 0) - len((c.get("damaged") or {}).get("files") or []))
        for c in checked
    )


def _item(
    e: dict[str, Any],
    shares: dict[str, str],
    awake: bool,
    admin: bool,
    rights: Rights,
    handled: bool,
    put: Any,
) -> dict[str, Any]:
    path = e["path"]
    size, gone = _looked_at(path) if path and awake else (None, None)
    place = where(path, shares) if path else {"kind": "other", "name": "", "folders": []}
    can_copy = can_replace = False
    if e["kind"] == "file" and place["kind"] in ("share", "home"):
        # an admin's rights on a sleeping pool are its role's: asking the folders would wake the drives
        can_copy, can_replace = rights(path) if awake else (admin, admin)
        can_replace = can_replace and gone is not True  # nothing to replace: it comes back in its place
    return {
        "id": e["id"],
        "pool": e["pool"],
        "kind": e["kind"],
        "name": os.path.basename(path) if path else (os.path.basename(str(e.get("rel") or "")) or ""),
        "path": path,
        "where": place,
        "size": size,
        "gone": gone,
        "found_at": e.get("found_at"),
        "handled": handled,
        "can_copy": bool(can_copy),
        "can_replace": bool(can_replace),
        "raw": e["raw"] if admin else "",
        "snapshot": str(e.get("snapshot") or "") if admin else "",
        "put_back": put if isinstance(put, dict) else None,
    }


def find(entry_id: str, look_up: bool = False) -> dict[str, Any] | None:
    """One damaged thing by its id (the same whether its file was named or not). `look_up`: an
    administrator's action, which names files the kernel gave by number (_looker)."""
    found, _checked = entries(look_up=look_up)
    return next((e for e in found if e["id"] == entry_id and _same_file(e)), None)


def sees(principal: Any, entry: dict[str, Any]) -> bool:
    """Whether this person sees this damaged thing (the list's own rule), for an action on it."""
    from backend.services.path_access import files_admin

    admin = files_admin(principal)
    return _sees(principal, entry, True, admin)  # asked for: the drive may be woken


# --- put back -------------------------------------------------------------------------------------
def _known_bad(found: list[dict[str, Any]], pool: str) -> set[tuple[str, str]]:
    """The snapshot copies ZFS lists as damaged in this pool: (snapshot, path in its dataset)."""
    return {
        (str(e.get("snapshot")), str(e.get("rel"))) for e in found if e["pool"] == pool and e["kind"] == "snapshot_copy"
    }


def _snapshot_sources(path: str, bad: set[tuple[str, str]]) -> list[dict[str, Any]]:
    from backend.services import file_versions

    out = []
    for c in file_versions.copies(path):
        zfs = str(c.get("id") or "").startswith("zfs:")
        if zfs and (str(c.get("label")), str(c.get("rel") or "").lstrip("/")) in bad:
            continue  # ZFS says this copy is damaged too
        out.append({"kind": "snapshot", "id": c["id"], "when": float(c.get("created") or 0), "label": c.get("label")})
    return out


def _iso_time(text: Any) -> float:
    """Compare Restic versions with local snapshots by instant, including UTC offsets."""
    try:
        at = datetime.datetime.fromisoformat(str(text or ""))
        if at.tzinfo is None:
            at = at.replace(tzinfo=datetime.UTC)
        return at.timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def _covers(paths: list[Any], path: str) -> bool:
    return any(path == str(p) or path.startswith(str(p).rstrip("/") + "/") for p in paths or [])


def _backup_sources(path: str) -> list[dict[str, Any]]:
    """The newest versions of each Kiboto backup (restic) that backs up the file's folder; a backup
    whose disk is not connected is left out."""
    from backend.services import offsite_backup

    out = []
    for repo in offsite_backup.list_repos():
        location = str(repo.get("location") or "")
        if not repo.get("initialized") or not _covers(repo.get("paths") or [], path):
            continue
        if location.startswith("/") and offsite_backup.disk_missing(location):
            continue
        try:
            versions = offsite_backup.snapshots(str(repo["id"]))
        except (OSError, RuntimeError, ValueError, LookupError):
            logger.info("[Damaged] the versions of backup %s could not be read", repo.get("id"), exc_info=True)
            continue
        # Restic may have recorded snapshots in different time zones. Sort
        # before limiting the attempts so the newest usable copy isn't omitted.
        covered = [v for v in versions if _covers(v.get("paths") or [], path)]
        covered.sort(key=lambda v: _iso_time(v.get("time")), reverse=True)
        for v in covered[:BACKUP_VERSIONS]:
            out.append(
                {
                    "kind": "backup",
                    "repo": str(repo["id"]),
                    "name": str(repo.get("name") or ""),
                    "id": str(v["id"]),
                    "when": _iso_time(v.get("time")),
                }
            )
    return out


def _from_backup(
    src: dict[str, Any], path: str, overwrite: bool, binned: list[str], beside: str, expected_inode: int | None = None
) -> str:
    """One file out of a backup version (restic checks each piece's hash as it restores), made
    whole in a hidden folder beside the file, then put in place."""
    from backend.services import file_versions, offsite_backup

    folder, name = os.path.dirname(path), os.path.basename(path)
    listed = offsite_backup.browse(src["repo"], src["id"], folder)
    if not any(e.get("name") == name and not e.get("is_dir") for e in listed):
        raise FileNotFoundError("Not in this backup version.")
    stage = tempfile.mkdtemp(prefix=".kiboto-restore-", dir=folder)
    try:
        offsite_backup.restore(src["repo"], src["id"], path, stage)
        got = os.path.join(stage, path.lstrip("/"))
        if os.path.islink(got) or not os.path.isfile(got):
            raise FileNotFoundError("The backup gave back no file.")
        try:
            before: os.stat_result | None = os.lstat(path)
        except OSError:
            before = None
        return file_versions.put_in_place(got, path, overwrite, binned, beside, before, expected_inode=expected_inode)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def put_back(
    path: str,
    overwrite: bool,
    bad: set[tuple[str, str]] | None = None,
    on_try: Callable[[dict[str, Any], int, int], Any] | None = None,
    *,
    expected_inode: int | None = None,
) -> dict[str, Any]:
    """Puts back the newest copy that reads back whole: {state: "done", to, source, in_bin} or
    {state: "failed", error, tried}. error: no_copy (nothing keeps a copy), no_good_copy (every
    copy is damaged too or can't be read), no_room, no_bin (Replace found no Recycle Bin to take
    the damaged file, so nothing was replaced), too_many (no free name beside it)."""
    from backend.services import file_versions

    gone = not os.path.lexists(path)
    stem, ext = os.path.splitext(os.path.basename(path))
    beside = os.path.basename(path) if gone else f"{stem} (restored){ext}"
    overwrite = overwrite and not gone
    sources = _snapshot_sources(path, bad or set()) + _backup_sources(path)
    sources.sort(key=lambda s: s["when"], reverse=True)
    binned: list[str] = []
    tried = 0
    for n, src in enumerate(sources):
        if on_try:
            on_try(src, n, len(sources))
        tried += 1
        try:
            if src["kind"] == "snapshot":
                dest = file_versions.restore_version(
                    path, src["id"], overwrite=overwrite, binned=binned, beside=beside, expected_inode=expected_inode
                )
            else:
                dest = _from_backup(src, path, overwrite, binned, beside, expected_inode)
        except FileExistsError as e:
            return {
                "state": "failed",
                "error": "no_bin" if str(e) == file_versions.NO_BIN else "too_many",
                "tried": tried,
            }
        except OSError as e:
            if e.errno in NO_ROOM:
                return {"state": "failed", "error": "no_room", "tried": tried}
            why = "damaged" if e.errno in DAMAGED_READ else "unreadable"
            logger.info("[Damaged] the copy of %s from %s is %s: %s", path, src.get("label") or src["id"], why, e)
            continue
        except (RuntimeError, ValueError, LookupError) as e:  # a backup that could not be read now
            logger.info("[Damaged] backup %s could not give %s back: %s", src.get("name"), path, e)
            continue
        source = {"kind": src["kind"], "when": src["when"], "name": src.get("name") or ""}
        return {"state": "done", "to": dest, "source": source, "in_bin": bool(binned), "replaced": overwrite}
    return {"state": "failed", "error": "no_good_copy" if tried else "no_copy", "tried": tried}


def _spawn(work: Callable[[], Any]) -> None:
    threading.Thread(target=work, name="damaged-put-back", daemon=True).start()


def start_put_back(
    entry: dict[str, Any],
    overwrite: bool,
    username: str,
    done: Callable[[dict[str, Any]], Any] | None = None,
) -> str:
    """Puts a damaged file back as a job with progress (Jobs); the list shows how it went. Returns
    the job's id."""
    from backend.services.jobs import job_manager

    path = entry["path"]
    name = os.path.basename(path)
    found, _checked = entries()
    bad = _known_bad(found, entry["pool"])
    job = job_manager.register(
        "restore", f"Put back {name}", owner=username or None, title_id="jobs.t.put_back", title_params={"name": name}
    )
    record = {
        "state": "running",
        "at": time.time(),
        "by": username,
        "how": "replace" if overwrite else "beside",
        "job": job.id,
        "found": entry.get("found_at"),
        "process": _PROCESS,
    }
    _note_put_back(entry["id"], record)

    def on_try(src: dict[str, Any], n: int, total: int) -> None:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(src["when"])) if src["when"] else ""
        job_manager.update(
            job.id,
            percent=round(100.0 * n / max(1, total), 1),
            detail=f"Trying the copy from {when}",
            detail_id="dmf.job_trying",
            detail_params={"when": when},
        )

    def work() -> None:
        result: dict[str, Any] = {"state": "failed", "error": "broken", "tried": 0}
        try:
            if _same_file(entry):
                result = put_back(path, overwrite, bad, on_try, expected_inode=entry.get("inode"))
        except (OSError, RuntimeError, ValueError, LookupError, TypeError) as e:
            logger.warning("[Damaged] putting back %s failed: %s", path, e)
        finally:  # the job and the list say it ended, whatever broke
            _note_put_back(entry["id"], {**record, **result, "at": time.time()})
            if result["state"] == "done":
                job_manager.finish(job.id, "done")
            else:
                why = result["error"]
                job_manager.finish(job.id, "error", error=f"Nothing was put back ({why})", error_id=f"dmf.e_{why}")
        if done:
            done(result)

    _spawn(work)
    return job.id
