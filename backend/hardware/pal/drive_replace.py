"""Replacing a drive of a pool from the app, where Kiboto manages the pools (Kiboto OS, plain Linux).

The pool rebuilds onto the new drive with its own tool while it stays in use: ZFS with
`zpool replace`, btrfs with `btrfs replace start`. Only a pool that keeps a second copy of every
file can do that (a ZFS mirror or RAIDZ; btrfs RAID1, RAID1C3/4, RAID10, RAID5/6). A pool on one
drive, or one that spreads files without a copy, cannot: its files come back from a backup.

An mdadm array (RAID1, 4, 5, 6, 10) rebuilds with `mdadm --add` (a drive that is still working
is copied first with `--replace`, so the array keeps its copy throughout).

The new drive must be empty: a whole drive with no partitions, no file system, nothing mounted,
and at least as large as the one it replaces. A drive that was used before can be erased first
(`erase`), only when nothing uses it: not mounted, in no pool, array or LVM, not swap, and only
after the person typed its serial number (or its name when it has none).

`run` is the adapter's command runner: (code, stdout, stderr)."""

import contextlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.hardware.pal.scrub_parse import parse_zpool_last_rebuild

Run = Callable[..., tuple[int, str, str]]  # (cmd, feed=None): feed goes to stdin (a key, never in argv)
REDUNDANT_ZFS = re.compile(r"^(mirror|raidz[123]?)(-\d+)?$")
REDUNDANT_BTRFS = {"raid1", "raid1c3", "raid1c4", "raid10", "raid5", "raid6"}
# groups ZFS makes for a while around drives: one being replaced, a spare standing in. Not drives.
PASSING_ZFS = re.compile(r"^(replacing|spare)-\d+$")
_POOL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,254}$")


class ReplaceError(ValueError):
    """Why a replacement is not started; `key` names the sentence for the screen."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key
        self.reason = message


# --- the drives -----------------------------------------------------------------------------------
def free_drives(run: Run, at_least: int = 0) -> list[dict[str, Any]]:
    """Whole drives that hold nothing: no partition, no file system, not mounted. Sorted by size."""
    code, out, _ = run(["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,SERIAL,MODEL,ROTA,RO"])
    if code != 0:
        return []
    try:
        devices = json.loads(out or "{}").get("blockdevices") or []
    except ValueError:
        return []
    found = []
    for d in devices:
        if d.get("type") != "disk" or d.get("children") or d.get("fstype") or d.get("mountpoint"):
            continue
        if str(d.get("ro")) in ("1", "True", "true") or str(d.get("name", "")).startswith(("zram", "loop")):
            continue
        size = int(d.get("size") or 0)
        if size < max(at_least, 1):
            continue
        found.append(
            {
                "dev": d.get("name") or "",
                "path": d.get("path") or "",
                "size_bytes": size,
                "serial": d.get("serial") or "",
                "model": (d.get("model") or "").strip(),
                "rotational": str(d.get("rota")) in ("1", "True", "true"),
            }
        )
    return sorted(found, key=lambda d: d["size_bytes"])


LSBLK_TREE = ["lsblk", "-J", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,SERIAL,MODEL,ROTA,RO,UUID"]


def _tree(run: Run) -> list[dict[str, Any]]:
    code, out, _ = run(LSBLK_TREE)
    if code != 0:
        return []
    try:
        return json.loads(out or "{}").get("blockdevices") or []
    except ValueError:
        return []


def _walk(node: dict[str, Any]) -> list[dict[str, Any]]:
    """The node and everything below it (partitions, arrays, encrypted volumes)."""
    out = [node]
    for child in node.get("children") or []:
        out += _walk(child)
    return out


def _in_use_names(run: Run) -> tuple[set[str], set[str]]:
    """Device paths in an imported ZFS pool, and kernel names in a running mdadm array or used as
    swap: such a drive is never offered for erasing, mounted or not."""
    paths: set[str] = set()
    code, out, _ = run(["zpool", "status", "-P"])
    if code == 0:
        for m in re.finditer(r"(/dev/\S+)", out):
            real = os.path.realpath(_whole(m.group(1)))
            paths.update({m.group(1), real, os.path.realpath(m.group(1))})
    names: set[str] = set()
    for path, pattern in (("/proc/mdstat", r"\b([a-z]+[a-z0-9]*?)\[\d+\]"), ("/proc/swaps", r"^/dev/(\S+)")):
        try:
            with open(path, encoding="utf-8") as f:
                names.update(re.findall(pattern, f.read(), re.M))
        except OSError:
            continue
    return paths, names


def used_drives(run: Run, at_least: int = 0) -> list[dict[str, Any]]:
    """Whole drives that hold something but that nothing uses: what an earlier system, pool or NAS
    left on them. Each with what is on it (its file systems), offered for erasing."""
    devices = _tree(run)
    zfs_paths, busy_names = _in_use_names(run)
    mounted_uuids = {n.get("uuid") for d in devices for n in _walk(d) if n.get("mountpoint") and n.get("uuid")}
    from backend.hardware.pal import pool_registry

    mounted_uuids |= pool_registry.luks_uuids()  # a locked encrypted pool's drives are in use too
    # a recorded pool's drives too, mounted or not: one that failed to mount or import, or was
    # ejected, was offered for erasing (lsblk gives ZFS's pool id in decimal, btrfs's in lower case)
    known = pool_registry.pool_uuids()
    mounted_uuids |= {n.get("uuid") for d in devices for n in _walk(d) if str(n.get("uuid") or "").lower() in known}
    from backend.hardware.pal import pool_live

    live_devices, live_ids = pool_live.live_members(run)  # the pools mounted now, as the kernel says
    mounted_uuids |= live_ids
    found = []
    for d in devices:
        nodes = _walk(d)
        if d.get("type") != "disk" or not (d.get("children") or d.get("fstype")):
            continue
        if str(d.get("ro")) in ("1", "True", "true") or str(d.get("name", "")).startswith(("zram", "loop", "sr")):
            continue
        size = int(d.get("size") or 0)
        if size < max(at_least, 1):
            continue
        if any(
            n.get("mountpoint")
            or n.get("type") not in ("disk", "part")  # an array, encrypted volume or LVM on it: in use
            or n.get("fstype") == "LVM2_member"
            or (n.get("uuid") and n.get("uuid") in mounted_uuids)  # a member of a mounted btrfs pool
            or str(n.get("name") or "") in busy_names
            or str(n.get("path") or "") in zfs_paths
            or os.path.realpath(str(n.get("path") or "")) in zfs_paths
            or os.path.realpath(str(n.get("path") or "")) in live_devices
            for n in nodes
        ):
            continue
        found.append(
            {
                "dev": d.get("name") or "",
                "path": d.get("path") or "",
                "size_bytes": size,
                "serial": d.get("serial") or "",
                "model": (d.get("model") or "").strip(),
                "holds": sorted({str(n.get("fstype")) for n in nodes if n.get("fstype")}),
                "confirm": d.get("serial") or d.get("name") or "",
            }
        )
    return sorted(found, key=lambda d: d["size_bytes"])


def erase(path: str, confirm: str, run: Run) -> dict[str, Any]:
    """Erases a used drive that nothing uses (used_drives), after the person typed its serial (or
    its name). Every file-system and partition-table mark goes (wipefs on each partition, then the
    drive); the data itself is not overwritten, as a new pool writes over it."""
    drive = next((d for d in used_drives(run) if d["path"] == path), None)
    if drive is None:
        raise ReplaceError("not_erasable", "That drive is in use or holds nothing; it is not erased.")
    if not confirm or confirm.strip() != drive["confirm"]:
        raise ReplaceError("confirm", "Type the drive's serial number exactly to erase it.")
    tree = next((d for d in _tree(run) if d.get("path") == path), None) or {}
    parts = [str(n.get("path")) for n in _walk(tree)[1:] if n.get("path")]
    for part in reversed(parts):
        run(["wipefs", "-a", part])
    code, out, err = run(["wipefs", "-a", path])
    if code != 0:
        raise ReplaceError("failed", (err or out or "wipefs refused").strip().splitlines()[-1][:300])
    run(["blockdev", "--rereadpt", path])
    run(["udevadm", "settle", "--timeout=10"])
    logger.info("[Storage] Erased %s (%s %s) for a replacement", path, drive["model"], drive["serial"])
    return {"erased": True, "path": path}


def _drive_info(run: Run) -> dict[str, dict[str, Any]]:
    """Each device path (drives and their partitions, by real path) with the drive's serial number
    and model, so the screen can say which drive to take out."""
    info: dict[str, dict[str, Any]] = {}
    for d in _tree(run):
        disk = {"serial": d.get("serial") or "", "model": (d.get("model") or "").strip()}
        for n in _walk(d):
            if n.get("path"):
                info[os.path.realpath(str(n["path"]))] = {**disk, "size_bytes": int(n.get("size") or 0)}
    return info


def drive_info(run: Run) -> dict[str, dict[str, Any]]:
    """Each device path (by real path) with its drive's serial number, model and size."""
    return _drive_info(run)


def drives_named(serial: str, run: Run) -> list[dict[str, Any]]:
    """The whole drives lsblk lists now with this serial number, each {"name": its kernel name,
    "paths": its own real path and every one below it}. Usually one; two drives in a dual dock or a
    cheap enclosure may both carry the bridge's serial (A11-SEC-3)."""
    out = []
    for d in _tree(run):
        if serial and str(d.get("serial") or "") == serial:
            paths = {os.path.realpath(str(n["path"])) for n in _walk(d) if n.get("path")}
            out.append({"name": str(d.get("name") or ""), "paths": paths})
    return out


def whole(path: str) -> str:
    """/dev/disk/by-id/x-part1 -> /dev/disk/by-id/x: the drive a partition is on."""
    return _whole(path)


def by_id(path: str, root: str = "/dev/disk/by-id") -> str:
    """The drive's lasting name (/dev/disk/by-id/...), so a pool never loses it when /dev names move."""
    real = os.path.realpath(path)
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return path
    ranked = sorted(
        (n for n in names if not re.search(r"-part\d+$", n) and os.path.realpath(os.path.join(root, n)) == real),
        key=lambda n: (not n.startswith("wwn-"), not n.startswith(("ata-", "nvme-", "scsi-")), n),
    )
    return os.path.join(root, ranked[0]) if ranked else path


# --- what each kind of pool says about its drives -------------------------------------------------
def zfs_leaves(status: str) -> tuple[list[dict[str, Any]], bool]:
    """The drives of a pool from `zpool status -P`: each with its state, the group it is in and
    the section (data, logs, cache, spares); and whether every data group keeps copies (a mirror,
    RAIDZ or dRAID). A missing drive shows as a number, with the path it "was"."""
    rows, in_config = [], False
    for line in status.splitlines():
        if re.match(r"^\s*NAME\s+STATE", line):
            in_config = True
            continue
        if not in_config:
            continue
        if not line.strip() or line.startswith("errors:"):
            if rows:
                break
            continue
        body = line.lstrip("\t")
        rows.append((len(body) - len(body.lstrip(" ")), body.split(), line))
    if not rows:
        return [], False
    top = rows[0][0]
    leaves: list[dict[str, Any]] = []
    groups: list[str] = []
    section, group = "data", ""
    for depth, parts, line in rows[1:]:
        name, state = parts[0], parts[1] if len(parts) > 1 else ""
        level = depth - top
        if level <= 0:  # logs, cache, spares, special, dedup
            section, group = name, ""
            continue
        if level == 2 and (REDUNDANT_ZFS.match(name) or name.startswith("draid")):
            group = name
            if section == "data":
                groups.append(name)
            continue
        if level == 2:  # a drive straight under the pool: its files have no copy
            group = ""
            if section == "data":
                groups.append("")
        if PASSING_ZFS.match(name):  # the drives in it follow, each with its own state
            continue
        was = re.search(r"was (\S+)", line)
        leaves.append(
            {"name": name, "state": state, "group": group, "section": section, "was": was.group(1) if was else ""}
        )
    copies = bool(groups) and all(g and (REDUNDANT_ZFS.match(g) or g.startswith("draid")) for g in groups)
    return leaves, copies


def btrfs_devices(show: str) -> list[dict[str, Any]]:
    """The devices of a btrfs pool from `btrfs filesystem show --raw`; a missing one has no path."""
    out = []
    for line in show.splitlines():
        # a missing drive prints "path  MISSING" (no path at all) or "path <missing disk #2> MISSING"
        m = re.search(r"devid\s+(\d+)\s+size\s+(\d+)\s+used\s+\d+\s+path(.*)$", line)
        if m:
            words = m.group(3).split()
            missing = not words or "MISSING" in words or words[0].startswith("<")
            out.append(
                {
                    "devid": int(m.group(1)),
                    "size_bytes": int(m.group(2)),
                    "path": "" if missing else words[0],
                    "missing": missing,
                }
            )
    return out


def complete_btrfs_devices(show: str, devices: list[dict[str, Any]]) -> bool:
    """Never infer health from the surviving rows of a partial device listing."""
    total = re.search(r"Total devices\s+(\d+)", show)
    paths = [os.path.realpath(d["path"]) for d in devices if not d["missing"]]
    return (
        bool(devices)
        and (not total or int(total.group(1)) == len(devices))
        and len(re.findall(r"^\s*devid\b", show, re.M)) == len(devices)
        and len({d["devid"] for d in devices}) == len(devices)
        and len(set(paths)) == len(paths)
        and all(d["missing"] or (d["size_bytes"] > 0 and os.path.isabs(d["path"])) for d in devices)
    )


def btrfs_profiles(df: str, kind: str = "Data") -> list[str]:
    """The profiles one kind of block group has in `btrfs filesystem df` ("Data", "Metadata", "System")."""
    return [m.lower() for m in re.findall(rf"^{kind},\s*([A-Za-z0-9]+)", df, re.M)]


def btrfs_profile(df: str) -> str:
    """The data profile from `btrfs filesystem df`: "raid1", "single", ... A mirror that was written to
    while a drive was missing also has single block groups: it is still the mirror it was made as."""
    found = btrfs_profiles(df)
    return next((p for p in found if p in REDUNDANT_BTRFS), found[0] if found else "")


_BLOCK_GROUPS = (("Data", "-dconvert"), ("Metadata", "-mconvert"), ("System", "-sconvert"))


def mirror_again(mount: str, df: str, run: Run) -> bool:
    """Block groups btrfs wrote as single while a drive was missing are made like the rest of their
    kind again (a soft balance: only those, at once when they are empty). True when one was started."""
    args = []
    for kind, flag in _BLOCK_GROUPS:
        found = btrfs_profiles(df, kind)
        want = next((p for p in found if p in REDUNDANT_BTRFS), "")
        if want and "single" in found:
            args.append(f"{flag}={want},soft")
    if not args:
        return False
    code, out, err = run(["btrfs", "balance", "start", "--bg", "-f", *args, mount])
    if code != 0:
        logger.warning(
            "[Storage] The single block groups of %s were not mirrored again: %s", mount, (err or out).strip()[:200]
        )
    return code == 0


# --- the plan, the start, the progress ------------------------------------------------------------
def zfs_progress(status: str) -> dict[str, Any]:
    m = re.search(r"resilver in progress.*?(\d+(?:\.\d+)?)% done", status, re.S)
    if m:
        return {"running": True, "percent": float(m.group(1))}
    return {"running": "resilver in progress" in status, "percent": None}


def btrfs_progress(said: str) -> dict[str, Any]:
    if "suspended" in said.lower():
        return {"running": True, "percent": None}  # still owns the target until resumed or canceled
    m = re.search(r"(\d+(?:\.\d+)?)% done", said)
    if m and "finished" not in said.lower():
        return {"running": True, "percent": float(m.group(1))}
    return {"running": False, "percent": 100.0 if "finished" in said.lower() else None}


def _finished_btrfs(said: str) -> bool:
    """A canceled replacement or a completed one with I/O errors is not a clean finish."""
    return bool(re.search(r"\bfinished\b", said, re.I)) and not re.search(
        r"\b[1-9]\d* (?:write|uncorr\. read) errs?", said, re.I
    )


def _mirror_status(mount: str, df: str, run: Run, tidy: bool) -> tuple[bool, bool]:
    """Return (fully mirrored, still balancing). A replace can finish before its soft balance."""
    code, status, _ = run(["btrfs", "balance", "status", mount])
    if code:
        return False, False
    if "is running" in status or "is paused" in status:
        return False, True
    if tidy and mirror_again(mount, df, run):
        return False, True
    for kind, _ in _BLOCK_GROUPS:
        profiles = btrfs_profiles(df, kind)
        if not profiles or not set(profiles).issubset(REDUNDANT_BTRFS):
            return False, False
    return True, False


def luks_members(row: dict[str, Any]) -> list[str] | None:
    """An encrypted pool's drives: the ones under its LUKS containers (the record's UUIDs, already
    switched by the replace or the copy), by their lasting names. None when one of them is not
    there now: the record then stays as it was."""
    from backend.hardware.pal import pool_luks

    try:
        ids = pool_luks.uuids(row)
    except ValueError:
        return None
    drives = []
    for u in ids:
        link = os.path.join(pool_luks.BY_UUID, u)
        if not os.path.exists(link):
            return None
        drives.append(by_id(os.path.realpath(link)))
    return drives or None


def _verified_members(
    row: dict[str, Any], change: dict[str, Any], show: str, members: list[dict[str, Any]], run: Run
) -> list[str]:
    """Tie the completed job to this filesystem, slot and physical drive, even after a reboot."""
    fsid = re.search(r"\buuid:\s*(\S+)", show, re.I)
    total = re.search(r"Total devices\s+(\d+)", show)
    expected = change.get("expected_count", len(row["members"]))
    if not fsid or fsid.group(1) != row.get("uuid") or not total or len(members) != expected:
        return []
    serial = str(change.get("serial") or "")
    target = str(change.get("target") or "")
    if serial:
        named = drives_named(serial, run)
        if len(named) != 1:
            return []  # indistinguishable bridge serials, or the drive went away
        paths = named[0]["paths"]
    elif target.startswith("/dev/disk/by-id/"):
        paths = {os.path.realpath(target)}
    else:
        return []  # kernel and mapper names alone are reusable
    matches = [m for m in members if os.path.realpath(m["label"]) in paths]
    if len(matches) != 1 or (change.get("devid") and matches[0]["id"] != change["devid"]):
        return []
    if target.startswith("/dev/disk/by-id/"):
        # The by-id link names the physical drive; encrypted members use its mapper.
        expected_paths = paths if row.get("luks") else {os.path.realpath(matches[0]["label"])}
        if os.path.realpath(target) not in expected_paths:
            return []
    if row.get("luks"):
        names = luks_members(row) or []
    else:
        names = [by_id(m["label"]) for m in members]
    return names if len(set(names)) == len(members) else []


def _verify_change(
    mount: str,
    run: Run,
    row: dict[str, Any],
    show: str,
    members: list[dict[str, Any]],
    df: str,
    said: str,
    rebuilt: bool,
    progress: dict[str, Any],
) -> dict[str, Any]:
    """A historical successful replacement is insufficient. Verify this job and an idle balance."""
    change = row["pending_change"]
    if change["kind"] == "mirror":
        ready = (
            _all_online(members)
            and not progress["running"]
            and all(set(btrfs_profiles(df, kind)) == {"raid1"} for kind, _flag in _BLOCK_GROUPS)
            and (_finished_btrfs(said) or "never started" in said.lower())
        )
    else:
        ready = rebuilt
    if ready:
        code, balance, _ = run(["btrfs", "balance", "status", mount])
        if not code and balance.strip().lower().startswith("no balance found"):
            names = _verified_members(row, change, show, members, run)
            if names:
                return {"verified_change": change["started"], "verified_members": names}
    return {}


def _all_online(members: list[dict[str, Any]]) -> bool:
    return len(members) >= 2 and all(member["state"] == "ONLINE" for member in members)


LUKS_WORKING = (
    "On an encrypted pool a drive is replaced once it is gone: take it out (or restart without it), then replace it."
)


def for_the_page(p: dict[str, Any]) -> dict[str, Any]:
    """The plan as "Replace a drive" offers it: an encrypted pool rebuilds only in the place of a
    drive that is gone (_luks_target), so while every drive is there nothing is offered, with the
    reason the start would give. The copy to a spare reads plan() itself: it copies a drive that is
    still there."""
    members = p.get("members") or []
    if p.get("luks") and p.get("can") and not any(m.get("state") == "MISSING" for m in members):
        return {**p, "can": False, "why": "luks_working", "message": LUKS_WORKING}
    return p


def plan(pool: Any, run: Run, tidy: bool = True) -> dict[str, Any]:
    """What the screen offers for a pool: whether it can rebuild onto a new drive, its drives with
    their state, the empty drives that would fit, and a replacement that is running now. `tidy`
    False only reads: a btrfs pool's single block groups are not mirrored again (the copy to a
    spare decides from records, every few minutes, and must not set drives to work)."""
    fs = str(getattr(pool, "fs_type", "") or "")
    base: dict[str, Any] = {
        "pool": pool.id,
        "fs": fs,
        "can": False,
        "why": "",
        "members": [],
        "drives": [],
        "progress": {"running": False, "percent": None},
    }
    from backend.hardware.pal import pool_registry

    luks = pool_registry.on_luks(pool.id)
    if luks:
        if fs != "btrfs":
            return {**base, "why": "no_copy"}
        # an encrypted btrfs mirror: the new drive is encrypted with the pool's key first (B3-10)
        from backend.hardware.pal import pool_encryption

        base["luks"] = True
        base["needs_key"] = not pool_encryption.has_saved_key(pool.id)
    info = _drive_info(run)
    md = _md_device(pool)
    if md:
        code, out, _ = run(["mdadm", "--detail", md])
        if code != 0:
            return {**base, "fs": "md", "why": "no_status"}
        detail = md_detail(out)
        copies = detail["level"] in REDUNDANT_MD
        members = [
            {
                "id": m["path"] or f"slot:{m['slot']}",
                "label": m["path"] or f"missing drive {m['slot']}",
                "state": m["state"],
                "size_bytes": detail["used_bytes"],
                **_who(info, m["path"]),
            }
            for m in detail["members"]
            # a spare, or a failed drive with no slot (left behind by --replace), is no member to replace
            if m["state"] != "SPARE" and not (m["state"] == "FAULTY" and m["slot"] == "-")
        ]
        progress = detail["progress"]
        base["fs"] = "md"
        if not copies:
            return {**base, "members": members, "why": "no_copy"}
        return {
            **base,
            "can": True,
            "members": members,
            "rebuilt": detail["healthy"] and _all_online(members),
            "spares": [m["path"] for m in detail["members"] if m["state"] == "SPARE"],
            "drives": free_drives(run, detail["used_bytes"]),
            "used": used_drives(run, detail["used_bytes"]),
            "progress": progress,
        }
    if fs == "zfs":
        name = _zfs_name(pool)
        code, out, err = run(["zpool", "status", "-P", name])
        if code != 0:
            return {**base, "why": "no_status"}
        base["last_rebuild"] = parse_zpool_last_rebuild(out)  # the guide's swap time, or None
        leaves, copies = zfs_leaves(out)
        sizes = _sizes(run)  # by the name the pool knows each drive by (its by-id link)
        members = [
            {
                "id": leaf["name"],
                "label": leaf["was"] or leaf["name"],
                "state": leaf["state"],
                "size_bytes": sizes.get(os.path.realpath(_whole(leaf["name"])), 0),
                **_who(info, _whole(leaf["name"])),
            }
            for leaf in leaves
            if leaf["section"] == "data"
        ]
        progress = zfs_progress(out)
        rebuilt = bool(
            not progress["running"]
            and re.search(r"^\s*state:\s+ONLINE\b", out, re.M)
            and re.search(r"scan:\s+resilvered .* with 0 errors?\b", out)
        )
        if rebuilt and _all_online(members) and re.search(r"^\s*replacing-\d+\s", out, re.M):
            # A clean scan can predate this handoff. Don't block retries on a degraded pool.
            progress["running"] = True
            rebuilt = False
    elif fs == "btrfs":
        mount = str(getattr(pool, "mountpoint", "") or "")
        code, out, _ = run(["btrfs", "filesystem", "show", "--raw", mount])
        code2, df, _ = run(["btrfs", "filesystem", "df", mount])
        if code != 0 or code2 != 0:
            return {**base, "why": "no_status"}
        devices = btrfs_devices(out)
        copies = btrfs_profile(df) in REDUNDANT_BTRFS
        if copies and not complete_btrfs_devices(out, devices):
            return {**base, "why": "no_status"}
        members = [
            {
                "id": str(d["devid"]),
                "label": d["path"] or f"missing drive {d['devid']}",
                "state": "MISSING" if d["missing"] else "ONLINE",
                "size_bytes": d["size_bytes"],
                **_who(info, d["path"]),
            }
            for d in devices
        ]
        status, said, _ = run(["btrfs", "replace", "status", "-1", mount])
        if status != 0:
            return {**base, "members": members, "why": "no_status"}
        progress = btrfs_progress(said)
        row = pool_registry.find(pool.id) or {}
        change = row.get("pending_change") or {}
        converting = change.get("kind") == "mirror"
        rebuilt = False
        if (
            copies
            and not progress["running"]
            and _all_online(members)
            and (_finished_btrfs(said) or "never started" in said.lower())
        ):
            # A restart must not balance a different pool or a reused drive.
            can_tidy = not change or (
                not converting and _finished_btrfs(said) and bool(_verified_members(row, change, out, members, run))
            )
            mirrored, balancing = _mirror_status(mount, df, run, tidy and can_tidy)
            rebuilt = _finished_btrfs(said) and mirrored
            if balancing:
                progress = {"running": True, "percent": None}
        if change:
            base.update(_verify_change(mount, run, row, out, members, df, said, rebuilt, progress))
            # An idle tool can mean canceled, failed, or not yet verified. The watcher owns
            # completion. Never reuse that slot or offer a second replacement until it does.
            return {**base, "members": members, "why": "pending_change", "progress": progress, "rebuilt": False}
    else:
        return {**base, "why": "one_drive"}  # ext4 and the like: one drive, no copy to rebuild from
    if not copies:
        return {**base, "members": members, "why": "no_copy"}
    smallest = min((m["size_bytes"] for m in members if m["size_bytes"]), default=0)
    return {
        **base,
        "can": True,
        "members": members,
        "rebuilt": rebuilt and _all_online(members),
        "drives": free_drives(run, smallest),
        "used": used_drives(run, smallest),  # offered for erasing first
        "progress": progress,
    }


# --- mdadm arrays -------------------------------------------------------------------------------
REDUNDANT_MD = {"raid1", "raid4", "raid5", "raid6", "raid10"}
_MD_NAME = re.compile(r"^(md\d{1,3}|md/[A-Za-z0-9_.-]{1,64})$")
_MD_ROW = re.compile(r"^\s*(\d+|-)\s+\d+\s+\d+\s+(\d+|-)\s+(.*?)\s*(/dev/\S+)?\s*$")


def md_device(pool: Any) -> str:
    """/dev/mdN for a pool on an mdadm array, else "" (for the copy to a spare, spare_copy)."""
    return _md_device(pool)


def _md_device(pool: Any) -> str:
    """/dev/mdN for a pool on an mdadm array (Kiboto names such a pool by its array), else ""."""
    name = str(getattr(pool, "id", "") or "")
    if str(getattr(pool, "pool_type", "") or "").startswith("md_") or re.match(r"^md\d", name):
        name = name.removeprefix("/dev/")
        return f"/dev/{name}" if _MD_NAME.match(name) else ""
    return ""


def _field(pattern: str, out: str) -> str:
    m = re.search(pattern, out, re.M)
    return (m.group(1) if m else "").lower()


def md_detail(out: str) -> dict[str, Any]:
    """The level, the members with their state, the size each member must have and a rebuild that
    runs, from `mdadm --detail`. A member's state: ONLINE, FAULTY, MISSING (a removed slot), SPARE or
    REBUILDING (a new drive being filled)."""
    level = _field(r"Raid Level\s*:\s*(\S+)", out)
    used = re.search(r"Used Dev Size\s*:\s*(\d+)", out)
    rebuild = re.search(r"(?:Rebuild|Resync|Reshape) Status\s*:\s*(\d+)%", out)
    members, in_table = [], False
    for line in out.splitlines():
        if re.match(r"^\s*Number\s+Major\s+Minor\s+RaidDevice\s+State", line):
            in_table = True
            continue
        m = _MD_ROW.match(line) if in_table else None
        if not m:
            continue
        words, path = m.group(3).lower(), m.group(4) or ""
        if "faulty" in words:
            state = "FAULTY"
        elif "removed" in words:
            state = "MISSING"
        elif "rebuilding" in words:
            state = "REBUILDING"
        elif "spare" in words:
            state = "SPARE"
        else:
            state = "ONLINE"
        members.append({"slot": m.group(2), "state": state, "path": path})
    state = _field(r"^\s*State\s*:\s*(.+)$", out)
    # just after --add the new drive shows as a spare for a moment before md starts filling it: a
    # degraded array with a spare is rebuilding too, or the rebuild would be called done too early
    busy = bool(rebuild) or any(w in state for w in ("recovering", "resyncing", "reshaping"))
    busy = busy or ("degraded" in state and any(m["state"] == "SPARE" for m in members))
    return {
        "level": level,
        "healthy": state in ("clean", "active") and not busy,
        "used_bytes": int(used.group(1)) * 1024 if used else 0,  # mdadm counts 1 KiB blocks
        "members": members,
        "progress": {"running": busy, "percent": float(rebuild.group(1)) if rebuild else None},
    }


def _who(info: dict[str, dict[str, Any]], path: str) -> dict[str, Any]:
    """A member's drive by serial and model, so the screen says which one to take out."""
    found = info.get(os.path.realpath(path)) if path else None
    return {"serial": (found or {}).get("serial", ""), "model": (found or {}).get("model", "")}


def _md_start(md: str, member: dict[str, Any], target: str, run: Run) -> None:
    """A working drive is copied onto the new one first (`--replace`: the array keeps its copy all
    along); a failed one is taken out; a missing one's slot is filled."""
    steps: list[list[str]] = []
    if member["state"] == "FAULTY":
        steps.append(["mdadm", "--manage", md, "--remove", member["id"]])
    steps.append(["mdadm", "--manage", md, "--add", target])
    if member["state"] == "ONLINE":
        steps.append(["mdadm", "--manage", md, "--replace", member["id"], "--with", target])
    for cmd in steps:
        code, out, err = run(cmd)
        if code != 0:
            lines = (err or out or "").strip().splitlines()
            raise ReplaceError("failed", lines[-1][:300] if lines else "mdadm refused the replacement.")


START_WAIT = 6.0  # seconds a btrfs replacement has to show that it runs


def _read_only(mount: str) -> bool:
    try:
        return bool(os.statvfs(mount).f_flag & os.ST_RDONLY)
    except OSError:
        return False


def _btrfs_started(mount: str, devid: str, before: str, run: Run) -> None:
    """`btrfs replace start` goes on in the background and returns at once, also when the kernel then
    refuses: it is checked here that the replacement runs, or is already done (the drive with that
    number is there now, on another path)."""
    end = time.monotonic() + START_WAIT
    while True:
        said = run(["btrfs", "replace", "status", "-1", mount])[1]
        if btrfs_progress(said)["running"]:
            return
        now = next(
            (
                d
                for d in btrfs_devices(run(["btrfs", "filesystem", "show", "--raw", mount])[1])
                if str(d["devid"]) == devid
            ),
            None,
        )
        if now and not now["missing"] and now["path"] != before:
            return
        if time.monotonic() >= end:
            raise ReplaceError("failed", f"btrfs did not start the replacement. {said.strip()[:200]}".strip())
        time.sleep(0.5)


def _luks_target(pool: Any, member: dict[str, Any], disk: str, key: str, run: Run) -> tuple[str, list[str]]:
    """An encrypted btrfs mirror (B3-10): the new drive made a LUKS2 container with the pool's key and
    opened in the place of the drive that is gone, and the pool's record told its LUKS UUID. Returns
    the opened device and the record's UUIDs of before (to put back if the rebuild does not start)."""
    from backend.hardware.pal import pool_encryption, pool_keybox, pool_luks, pool_registry
    from backend.hardware.pal import pool_key_rotation as rot

    if member["state"] != "MISSING":
        raise ReplaceError("luks_working", LUKS_WORKING)
    if rot.read(pool_encryption.KEY_DIR, pool.id) is not None:
        # the new drive would take only the old key, and the confirm, which knows only the drives in
        # its note, would leave it opening with a key that no longer works (OS9-STORAGE-3)
        raise ReplaceError(
            "busy_key", "A new recovery key for this pool waits to be confirmed. Confirm or cancel it first."
        )
    row = pool_registry.find(pool.id) or {}
    before = pool_luks.uuids(row)
    gone = [n for n, u in enumerate(before) if not os.path.exists(os.path.join(pool_luks.BY_UUID, u))]
    if len(gone) != 1:
        raise ReplaceError("luks_gone", "Exactly one of this pool's encrypted drives must be gone to replace it here.")
    n = gone[0]
    if os.path.exists(pool_luks.mapped(pool.id, n)):
        raise ReplaceError(
            "luks_open", "The drive that is gone is still open: restart the machine first; the pool opens without it."
        )
    if not key and pool_encryption.has_saved_key(pool.id):
        key = pool_encryption.unseal_key(pool.id, run)
    if not key:
        raise ReplaceError("needs_key", "Type the pool's recovery key: the new drive is encrypted with it.")
    present = os.path.join(pool_luks.BY_UUID, next(u for i, u in enumerate(before) if i != n))

    def fits(k: str) -> bool:
        return bool(k) and run(["cryptsetup", "open", "--test-passphrase", "--key-file=-", present], feed=k)[0] == 0

    box = pool_keybox.from_pool(row, run)
    if not fits(key):  # the machine's recovery key stands in for the pool's, as at Unlock (OS9-STORAGE-24)
        key = pool_keybox.open_box(box, key) if box else ""
        if not fits(key):
            raise ReplaceError("wrong_key", "That is not this pool's recovery key.")
    had_box = bool(box)
    code, out, err = run(
        ["cryptsetup", "luksFormat", "--type", "luks2", "--batch-mode", "--key-file=-", disk], feed=key
    )
    if code != 0:
        raise ReplaceError("failed", f"The new drive could not be encrypted: {(err or out).strip()[:200]}")
    code, out, err = run(["cryptsetup", "luksUUID", disk])
    new_id = out.strip()
    if code != 0 or not new_id:
        raise ReplaceError("failed", "The new drive's encryption could not be read back.")
    code, out, err = run(["cryptsetup", "open", "--key-file=-", disk, pool_luks.mapper_name(pool.id, n)], feed=key)
    if code != 0:
        raise ReplaceError("failed", f"The new drive could not be opened: {(err or out).strip()[:200]}")
    after = [new_id if i == n else u for i, u in enumerate(before)]
    pool_registry.set_luks(pool.id, after)
    if had_box:  # the machine's recovery key opens the new drive too (A1)
        with contextlib.suppress(OSError, ValueError, RuntimeError):
            pool_keybox.store({**row, "luks": after}, key, run)
    return pool_luks.mapped(pool.id, n), before


def _luks_undo(pool: Any, target: str, before: list[str], run: Run) -> None:
    """The rebuild did not start: the new drive is closed and the record goes back as it was."""
    from backend.hardware.pal import pool_registry

    run(["cryptsetup", "close", os.path.basename(target)])
    pool_registry.set_luks(pool.id, before)


def start(pool: Any, old: str, new: str, run: Run, key: str = "", read_others: bool = False) -> dict[str, Any]:
    """Starts rebuilding `old` (a member id from plan) onto the empty drive `new` (a path from plan).
    `key`: an encrypted pool's recovery key, when the machine keeps none for it (B3-10).
    `read_others`: btrfs reads the drive being replaced only where no other copy exists (`-r`), for
    a failing drive copied while it still reads (ADR 0018)."""
    from backend.hardware.pal import pool_registry

    if (pool_registry.find(pool.id) or {}).get("pending_change"):
        raise ReplaceError("busy", "The previous drive change has not been verified. Check the pool first.")
    p = plan(pool, run)
    if not p["can"]:
        raise ReplaceError(p["why"] or "no_copy", "This pool cannot rebuild onto a new drive.")
    if p["progress"]["running"]:
        raise ReplaceError("busy", "A drive of this pool is being replaced already.")
    member = next((m for m in p["members"] if m["id"] == old), None)
    if member is None:
        raise ReplaceError("no_member", "That drive is not one of this pool's drives.")
    drive = next((d for d in p["drives"] if d["path"] == new), None)
    if drive is None:
        raise ReplaceError("not_free", "That drive is not an empty drive large enough for this pool.")
    target = by_id(drive["path"])
    mount = str(pool.mountpoint)
    if p["fs"] == "md":
        _md_start(_md_device(pool), member, target, run)
        return {"started": True, "pool": pool.id, "old": member["label"], "new": target}
    change = None
    if p["fs"] == "zfs":
        cmd = ["zpool", "replace", _zfs_name(pool), old, target]
    else:
        if member["state"] == "MISSING" and _read_only(mount):
            # a mirror that started without a drive is mounted read-only (pool_registry.bring_back); btrfs
            # replaces a drive only in a pool it can write to, so it is opened for writing for the rebuild
            code, out, err = run(["mount", "-o", "remount,rw,degraded", mount])
            if code != 0:
                raise ReplaceError(
                    "read_only", f"The pool could not be opened for writing: {(err or out).strip()[:200]}"
                )
        luks_before: list[str] | None = None
        if not read_others:  # copy-to-spare has its own durable job and verification
            try:
                change = pool_registry.begin_change(pool.id, "replace", target, drive.get("serial", ""), old)
            except (ValueError, OSError) as e:
                raise ReplaceError("busy", "The drive change could not be recorded. Check the pool first.") from e
        if p.get("luks"):
            try:
                target, luks_before = _luks_target(pool, member, target, key, run)
            except ReplaceError as e:
                if e.key != "failed":  # key and slot checks refused before formatting
                    pool_registry.record_dispatch(pool.id, change, accepted=False)
                raise
        cmd = ["btrfs", "replace", "start", "-f", *(["-r"] if read_others else []), old, target, mount]
    code, out, err = run(cmd)
    if code != 0:
        if p["fs"] == "btrfs" and p.get("luks") and luks_before is not None:
            _luks_undo(pool, target, luks_before, run)
        if code == 1:
            pool_registry.record_dispatch(pool.id, change, accepted=False)
        lines = (err or out or "").strip().splitlines()
        raise ReplaceError("failed", lines[-1][:300] if lines else "The pool's tool refused the replacement.")
    if p["fs"] == "btrfs":
        _btrfs_started(mount, old, member["label"] if member["state"] != "MISSING" else "", run)
        _watch_rebuild(mount, run)
        if not read_others:
            return {"started": True, "pool": pool.id, "old": member["label"], "new": target, "pending": True}
    return {"started": True, "pool": pool.id, "old": member["label"], "new": target}


def btrfs_replace(mount: str, devid: str, label: str, target: str, run: Run) -> None:
    """`btrfs replace start -r`: drive `devid` (now at `label`) copied onto `target`, read only where
    no other copy exists, checked that it runs and followed to its end (mirror_again). For an
    encrypted pool's spare opened beside the failing drive (spare_copy_luks). ReplaceError when
    btrfs refuses."""
    code, out, err = run(["btrfs", "replace", "start", "-f", "-r", devid, target, mount])
    if code != 0:
        lines = (err or out or "").strip().splitlines()
        raise ReplaceError("failed", lines[-1][:300] if lines else "The pool's tool refused the replacement.")
    _btrfs_started(mount, devid, label, run)
    _watch_rebuild(mount, run)


REBUILD_POLL = 15.0  # seconds between looks at a running btrfs replacement
REBUILD_LIMIT = 14 * 24 * 3600  # a rebuild that runs longer than this is left to the plan's own look


def after_rebuild(mount: str, run: Run, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Waits for a btrfs replacement to end, then mirrors again what btrfs wrote as single while the
    drive was missing. The dialog does this too when it reads the plan after the end, but a rebuild
    takes hours and the dialog is closed long before: files written in the meantime kept one copy
    while the page called the pool protected. True when a balance was started."""
    waited = 0.0
    while True:
        code, status, _ = run(["btrfs", "replace", "status", "-1", mount])
        if code:
            return False
        if not btrfs_progress(status)["running"]:
            if not _finished_btrfs(status):
                return False
            break
        if waited >= REBUILD_LIMIT:
            return False
        sleep(REBUILD_POLL)
        waited += REBUILD_POLL
    sleep(REBUILD_POLL)  # block groups made at the very end show a moment later
    code, show, _ = run(["btrfs", "filesystem", "show", "--raw", mount])
    members = btrfs_devices(show)
    if code or len(members) < 2 or not complete_btrfs_devices(show, members) or any(d["missing"] for d in members):
        return False
    code, df, _ = run(["btrfs", "filesystem", "df", mount])
    return code == 0 and mirror_again(mount, df, run)


def _watch_rebuild(mount: str, run: Run) -> None:
    def watch() -> None:
        try:
            after_rebuild(mount, run)
        except (OSError, ValueError) as e:
            logger.warning("[Storage] The rebuild of %s was not followed to its end: %s", mount, e)

    threading.Thread(target=watch, name="RebuildWatch", daemon=True).start()


def zfs_name(pool: Any) -> str:
    """The ZFS pool's own name, checked (ReplaceError when it is not one)."""
    return _zfs_name(pool)


def _zfs_name(pool: Any) -> str:
    name = str(getattr(pool, "id", "") or "")
    name = name.split(":", 1)[1] if name.startswith(("zfs:", "zpool:")) else name
    if not _POOL_NAME.match(name):
        raise ReplaceError("no_member", "That is not a pool name.")
    return name


def _whole(path: str) -> str:
    """/dev/disk/by-id/x-part1 -> /dev/disk/by-id/x: the drive a partition is on."""
    return re.sub(r"-part\d+$", "", path)


def _sizes(run: Run) -> dict[str, int]:
    code, out, _ = run(["lsblk", "-J", "-b", "-d", "-o", "PATH,SIZE"])
    if code != 0:
        return {}
    try:
        return {
            os.path.realpath(d["path"]): int(d.get("size") or 0)
            for d in json.loads(out).get("blockdevices") or []
            if d.get("path")
        }
    except (ValueError, KeyError, TypeError):
        return {}


TELL_POLL = 60.0  # seconds between looks at a rebuild the person is told about when it ends


def _zfs_drive(member: str) -> str:
    """A ZFS data leaf can name either a whole disk or its partition."""
    from backend.hardware.pal.base import whole_disk

    path = os.path.realpath(_whole(member))
    folder, name = os.path.split(path)
    return os.path.join(folder, whole_disk(name)) if folder == "/dev" else path


def tell_when_rebuilt(
    pool_id: str,
    plan_of: Callable[[], dict[str, Any]],
    tell: Callable[[str], Any],
    sleep: Callable[[float], None] = time.sleep,
    *,
    expected: str = "",
) -> None:
    """Tells once when the rebuild onto the new drive has finished (ZFS resilver, btrfs replace,
    mdadm recovery): the dialog is long closed by then. Runs in the web process; `tell` sends the
    notification (the API passes it in) and the progress is read through the plan (the host door's,
    where it runs)."""

    from backend.hardware.pal import pool_registry

    change = (pool_registry.find(pool_id) or {}).get("pending_change")

    def watch() -> None:
        waited = 0.0
        if not change:
            sleep(TELL_POLL)
        while waited < REBUILD_LIMIT:
            try:
                if change and (pool_registry.find(pool_id) or {}).get("pending_change") != change:
                    return
                plan_now = plan_of()
                if change:
                    if plan_now.get("verified_change") == change["started"] and plan_now.get("verified_members"):
                        if (
                            pool_registry.finish_change(pool_id, change, plan_now["verified_members"])
                            and change["kind"] == "replace"
                        ):
                            tell(pool_id)
                        return
                    # The pool can still be locked, suspended or waiting for a balance.
                    sleep(TELL_POLL)
                    waited += TELL_POLL
                    continue
            except (OSError, ValueError, RuntimeError, LookupError) as e:
                if change:
                    sleep(TELL_POLL)
                    waited += TELL_POLL
                    continue
                logger.info("[Storage] The rebuild of %s is no longer followed: %s", pool_id, e)
                return
            if not (plan_now.get("progress") or {}).get("running"):
                if not plan_now.get("rebuilt"):
                    return
                if plan_now.get("fs") == "zfs":
                    # ONLINE plus a historical clean scan is possible even without this replacement.
                    target = os.path.realpath(expected) if expected else ""
                    if target and any(
                        m["state"] == "ONLINE" and _zfs_drive(m["id"]) == target for m in plan_now["members"]
                    ):
                        tell(pool_id)
                    return
                if plan_now.get("fs") == "btrfs":
                    return  # no durable evidence of which drive this job was for
                if plan_now.get("fs") != "md":
                    tell(pool_id)
                    return
                # mdadm can still report a clean array of the old drives after --add.
                # Follow the new drive through its temporary spare state into an active slot.
                target = os.path.realpath(expected) if expected else ""
                if target and any(
                    m["state"] == "ONLINE" and os.path.realpath(m["id"]) == target for m in plan_now["members"]
                ):
                    tell(pool_id)
                    return
                if not target or all(os.path.realpath(p) != target for p in plan_now.get("spares", [])):
                    return
            sleep(TELL_POLL)
            waited += TELL_POLL

    threading.Thread(target=watch, name="RebuildTell", daemon=True).start()
