"""Media pools (mkt-v): drives of any size, each with a file system of its own, shown as one folder by
mergerfs, with SnapRAID keeping a safety copy (parity) on one or two drives of their own.

What both sides share: the host door, which makes and changes a media pool as root
(services/snapraid_pool_door.py), and the web process, which shows it and plans the nightly work
(services/snapraid_pools.py). Kiboto OS only.

The door's own record of its media pools is /etc/kiboto/media/pools.json (root's; anyone may read it,
it holds no secret). Each pool's drives are mounted under MEDIA_ROOT/<pool>/<slot> by mount units the
door writes: data drives d1, d2, ... (their files in a folder "files" on each), safety drives p1 and p2.
mergerfs shows the data drives' "files" folders as one at the pool's folder in the storage root."""

from __future__ import annotations

import json
import os
import re
from typing import Any

MEDIA_ROOT = "/srv/kiboto-media"  # each drive's own mount, not inside the storage root (no share there)
ETC_DIR = "/etc/kiboto/media"  # the door's record of its media pools
CONF_DIR = "/etc/snapraid"  # SnapRAID's configuration, one file per pool
STATE_DIR = "/var/lib/kiboto-media"  # each pool's run state (and one content file), root's and Kiboto's group
UNIT_DIR = "/etc/systemd/system"
FSNAME = "kiboto-media-"  # mergerfs's name for a media pool's mount (door_places.live_pools knows it)
FILES = "files"  # the folder on each data drive that mergerfs joins and SnapRAID protects
MAX_DATA = 24
TWO_SAFETY_FROM = 5  # a second safety drive may be added from this many data drives on
SNAP_NAMES = {"p1": "parity", "p2": "2-parity"}  # SnapRAID's names for the safety drives
FS_KINDS = ("ext4", "xfs")  # a media pool's drives for files: ext4 (the default) or XFS
# ext4 holds no file over 16 TiB (4 KiB blocks), and a safety drive holds ONE file as large as the largest
# drive for files: a safety drive larger than that is made XFS, which has no such limit (SnapRAID's FAQ)
EXT4_LARGEST_FILE = 16 * 2**40
_SLOT = re.compile(r"(d[1-9][0-9]?|p[12])")
_DEV = re.compile(r"[a-z][a-z0-9]{1,31}")  # a drive's kernel name: sdb, nvme0n1, vdc


def slot_ok(slot: str) -> bool:
    return bool(_SLOT.fullmatch(slot or ""))


def snap_name(slot: str) -> str:
    """The name SnapRAID knows a drive by: d1 ... for data, parity / 2-parity for the safety drives."""
    return SNAP_NAMES.get(slot, slot)


def dev_ok(name: Any) -> bool:
    return isinstance(name, str) and bool(_DEV.fullmatch(name))


def safety_fs(size: int) -> str:
    """The file system of a safety drive of this size: ext4 (one big file, largefile4), XFS when one file
    could not fill it on ext4."""
    return "xfs" if size > EXT4_LARGEST_FILE else "ext4"


def label(pool: str, slot: str, fs: str) -> str:
    """The drive's file system label: the pool's name and the slot (XFS takes 12 characters, ext4 16)."""
    return f"{pool[: 8 if fs == 'xfs' else 12]}-{slot}"


def tb(size: int) -> str:
    """A drive's size as a shop says it: 4.0 TB, 500 GB."""
    return f"{size / 1e12:.1f} TB" if size >= 1e12 else f"{size / 1e9:.0f} GB"


def check_plan(data: list[tuple[str, int]], safety: list[tuple[str, int]]) -> list[str]:
    """What is wrong with these drives for a media pool, in plain words (empty when nothing is):
    at least one drive for files; one safety drive, or two from TWO_SAFETY_FROM drives for files on;
    every safety drive at least as large as the largest drive for files; no drive twice."""
    problems = []
    if not data:
        problems.append("Pick at least one drive for files.")
    if len(data) > MAX_DATA:
        problems.append(f"A media pool takes at most {MAX_DATA} drives for files.")
    allowed = 2 if len(data) >= TWO_SAFETY_FROM else 1
    if not safety:
        problems.append("Pick one drive for the safety copy.")
    elif len(safety) > allowed:
        problems.append(
            f"A second safety drive is for pools of {TWO_SAFETY_FROM} or more drives for files."
            if allowed == 1
            else "A media pool takes at most two safety drives."
        )
    names = [n for n, _ in data + safety]
    if len(set(names)) != len(names):
        problems.append("Each drive can be used once.")
    if data and safety:
        big_name, big = max(data, key=lambda d: d[1])
        for name, size in safety:
            if size < big:
                problems.append(
                    f"The safety drive {name} ({tb(size)}) is smaller than the largest drive for files, "
                    f"{big_name} ({tb(big)}). Each safety drive must be at least as large as it."
                )
    return problems


def space(data: list[tuple[str, int]]) -> int:
    """The space a media pool gives: all of its drives for files (the safety drives hold no files)."""
    return sum(size for _, size in data)


# --- paths ------------------------------------------------------------------------------------------
def slot_mount(pool: str, slot: str, root: str = "") -> str:
    return os.path.join(root or MEDIA_ROOT, pool, slot)


def conf_path(pool: str, conf_dir: str = "") -> str:
    return os.path.join(conf_dir or CONF_DIR, f"{pool}.conf")


def state_path(pool: str, state_dir: str = "") -> str:
    """Where a pool's run state is: inside the state folder, or "" for a name that would leave it."""
    root = os.path.realpath(state_dir or STATE_DIR)
    path = os.path.normpath(os.path.join(root, f"{pool}.json"))
    return path if path.startswith(root + os.sep) and os.path.dirname(path) == root else ""


def unit_name(path: str) -> str:
    """The name systemd gives the mount unit of `path` (systemd-escape --path --suffix=mount)."""
    parts = [p for p in os.path.normpath(path).split("/") if p]
    out = []
    for part in parts:
        esc = "".join(
            c if (c.isascii() and (c.isalnum() or c in ":_.")) and not (i == 0 and c == ".") else f"\\x{ord(c):02x}"
            for i, c in enumerate(part)
        )
        out.append(esc)
    return "-".join(out) + ".mount"


def snapraid_conf(pool: str, data: list[str], safety: list[str], root: str = "", state_dir: str = "") -> str:
    """SnapRAID's configuration for a pool: a safety file on each safety drive, the list of what is
    protected (the content file) on every data drive and once on the system disk, and each data
    drive's "files" folder."""
    lines = [f"# Written by Kiboto for the media pool {pool}. Do not edit: Kiboto writes it again."]
    for slot in safety:
        lines.append(f"{snap_name(slot)} {slot_mount(pool, slot, root)}/snapraid.{snap_name(slot)}")
    lines.append(f"content {os.path.join(state_dir or STATE_DIR, pool, 'snapraid.content')}")
    lines += [f"content {slot_mount(pool, slot, root)}/snapraid.content" for slot in data]
    lines += [f"data {slot} {slot_mount(pool, slot, root)}/{FILES}/" for slot in data]
    lines += ["exclude *.unrecoverable", "exclude /lost+found/", "autosave 500", ""]
    return "\n".join(lines)


def drive_unit(pool: str, slot: str, uuid: str, root: str = "", fs: str = "ext4") -> str:
    """The mount unit of one drive: by its file system's id, never with set-user-ID files or devices."""
    return "\n".join(
        [
            f"# Written by Kiboto: a drive of the media pool {pool}. Do not edit.",
            "[Unit]",
            f"Description=Kiboto media pool {pool}: drive {slot}",
            "Before=docker.service smbd.service nfs-server.service",
            "",
            "[Mount]",
            f"What=/dev/disk/by-uuid/{uuid}",
            f"Where={slot_mount(pool, slot, root)}",
            f"Type={fs if fs in FS_KINDS else 'ext4'}",
            "Options=nosuid,nodev,noatime",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )


MERGERFS_OPTIONS = (
    "allow_other,cache.files=off,category.create=mfs,moveonenospc=true,minfreespace=4G,dropcacheonclose=true"
)


def pool_unit(pool: str, data: list[str], target: str, root: str = "") -> str:
    """The mount unit of the pool's folder: mergerfs over the data drives' "files" folders, new files
    on the drive with the most free space. It needs every data drive: with one missing the folder
    stays unmounted (and unwritable), so nothing is written to the system disk in its place."""
    units = " ".join(unit_name(slot_mount(pool, s, root)) for s in data)
    return "\n".join(
        [
            f"# Written by Kiboto: the media pool {pool}. Do not edit.",
            "[Unit]",
            f"Description=Kiboto media pool {pool}",
            f"Requires={units}",
            f"After={units}",
            "Before=docker.service smbd.service nfs-server.service",
            "",
            "[Mount]",
            "What=" + ":".join(f"{slot_mount(pool, s, root)}/{FILES}" for s in data),
            f"Where={target}",
            "Type=fuse.mergerfs",
            f"Options={MERGERFS_OPTIONS},fsname={FSNAME}{pool},nosuid,nodev",
            "",
            "[Install]",
            "WantedBy=multi-user.target",
            "",
        ]
    )


# --- the door's record --------------------------------------------------------------------------------
def record_file(etc_dir: str = "") -> str:
    return os.path.join(etc_dir or ETC_DIR, "pools.json")


def records(etc_dir: str = "") -> list[dict[str, Any]]:
    """The media pools the door made, as it wrote them down; rows that are not well formed are left out."""
    try:
        with open(record_file(etc_dir), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    rows = data.get("pools") if isinstance(data, dict) else None
    return [r for r in rows or [] if _well_formed(r)]


def _well_formed(row: Any) -> bool:
    if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not isinstance(row.get("drives"), list):
        return False
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", row["name"]) or not isinstance(row.get("mount"), str):
        return False
    return all(isinstance(d, dict) and slot_ok(str(d.get("slot") or "")) for d in row["drives"])


def find(name: str, etc_dir: str = "") -> dict[str, Any] | None:
    return next((r for r in records(etc_dir) if r["name"] == name), None)


def mounts(etc_dir: str = "") -> list[str]:
    """The folders the media pools are shown at (inside the storage root)."""
    return [r["mount"] for r in records(etc_dir)]
