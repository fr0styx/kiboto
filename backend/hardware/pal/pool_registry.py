"""The pools this system is expected to have.

Kiboto writes a pool down when it makes or imports one: its name, kind, the file system's own id,
its drives and where it is mounted. The record answers three things the tools cannot once a pool is
not there: that it should be (so it is listed as missing, with an alert, and not forgotten), how to
bring it back at start (btrfs and ext4 pools are mounted by nothing else), and that it was ejected
on purpose (so it is neither mounted again nor reported).

A pool's folder is also made unwritable while nothing is mounted on it, so that a share or an app
writing there when the pool is away fails at once and does not fill the system disk."""

import contextlib
import json
import os
import re
import time
from collections.abc import Callable
from typing import Any

from backend import config
from backend.config import DATA_DIR, logger
from backend.fsutil import locked_json, read_data_file, write_data_json
from backend.hardware import findmnt_said

Runner = Callable[[list[str]], tuple[int, str, str]]
ST_NOSUID = getattr(os, "ST_NOSUID", 2)
ST_NODEV = getattr(os, "ST_NODEV", 4)  # Linux's value where Python doesn't name it
KINDS = ("zfs", "btrfs", "ext4", "xfs")  # xfs: only ever imported, never made
BTRFS_SURVIVES_A_DRIVE = ("raid1", "raid1c3", "raid1c4", "raid10")

# The record is a file in the data folder, which the web process can write; bring_back runs as root
# in the host door (ADR 0006). So a record is checked before anything of it reaches a command: a
# name or id cannot be an option, a mount cannot cover a system folder or allow set-user-ID files
# or devices. Kiboto's own records always pass (generic_linux.py writes them).
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,254}")
_UUID = re.compile(r"[0-9A-Za-z][0-9A-Za-z-]{0,63}")  # a guid or UUID: never an option
_OPTION = re.compile(r"[a-z0-9_]+(=[A-Za-z0-9_:./-]+)?")
_UNSAFE_OPTIONS = {"suid", "dev", "exec"}  # the defaults: never asked for by name in a record
# No set-user-ID files and no device nodes on any pool (DOOR-19): a file put on a share or written
# by an app can't become a way to root or to the drives. Apps get their devices from the host's
# /dev and run from Docker's own folder on the system disk, so none of the app catalog needs either.
SAFE_OPTIONS = ("nosuid", "nodev")
ZFS_SAFE = {"setuid": "off", "devices": "off"}
_UNSAFE_OPTION_NAMES = {"subvol", "subvolid"}  # another part of a btrfs (the system disk's own) is no pool
_SYSTEM_DIRS = (
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/lib",
    "/lib32",
    "/lib64",
    "/opt",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/sys",
    "/usr",
    "/var",
)


def unsafe(row: dict[str, Any]) -> str:
    """Why this record must not be acted on as root ("" when it may): see the note above."""
    if not _NAME.fullmatch(str(row.get("name") or "")):
        return "its name is not a pool name"
    uuid = str(row.get("uuid") or "")
    if uuid and not _UUID.fullmatch(uuid):
        return "its id is not a pool id"
    if "/-" in str(row.get("mountpoint") or ""):
        return "its folder is not a folder for a pool"
    if row.get("fs_type") != "zfs":  # ZFS mounts where its own pool says
        mp = str(row.get("mountpoint") or "")
        if not mp.startswith("/") or os.path.normpath(mp) != mp or mp.count("/") < 2:
            return "its folder is not a folder for a pool"
        if any(mp == d or mp.startswith(d + "/") for d in _SYSTEM_DIRS):
            return "its folder is a system folder"
        root = os.path.normpath(config.POOL_PATH)
        if not mp.startswith(root.rstrip("/") + "/"):
            return "its folder is not inside the storage folder"
        for opt in filter(None, str(row.get("options") or "").split(",")):
            if not _OPTION.fullmatch(opt) or opt in _UNSAFE_OPTIONS or opt.split("=")[0] in _UNSAFE_OPTION_NAMES:
                return f"its mount option {opt!r} is not one Kiboto uses"
    luks = row.get("luks")
    if luks is not None and (
        not isinstance(luks, list) or not all(isinstance(u, str) and _UUID.fullmatch(u) for u in luks)
    ):
        return "its encrypted drives are not named as Kiboto names them"
    if row.get("luks_copy") is not None:
        from backend.hardware.pal import pool_luks

        try:
            pool_luks.copy_of(row)
        except (ValueError, TypeError, AttributeError):
            return "the drive it copies is not named as Kiboto names it"
    return ""


ADOPT_FLAG = ".adopt-restored-pools"  # left in the data folder by a settings restore; read once at the next start


_LARGEST = 32 * 1024 * 1024


def _file() -> str:
    return os.path.join(DATA_DIR, "storage", "pools.json")


def _place() -> tuple[str, str]:
    """(the data folder, the record's way from there), for what root reads and writes in it (fsutil)."""
    folder, name = os.path.split(_file())
    return os.path.dirname(folder), os.path.join(os.path.basename(folder), name)


def load(*, strict: bool = False) -> list[dict[str, Any]]:
    """Every recorded pool, oldest first. A file that cannot be read is no pools, and says so."""
    try:
        rows = json.loads(read_data_file(*_place(), _LARGEST))  # root reads it too: never through a link
        if not isinstance(rows, list):
            raise ValueError("Invalid storage pool list.")
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        if strict:
            raise
        logger.error("[Storage] The record of pools could not be read: %s", e)
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("name") and r.get("fs_type") in KINDS]


def _save(rows: list[dict[str, Any]]) -> None:
    """The record belongs to whoever owns Kiboto's data folder. The root service writes it when it
    makes a pool; as root's file, a web process under its own user could not read it until the next
    start handed the data folder over, so a new pool looked like the system disk and no shared
    folder could go on it. The root service checks every row before it acts on one (_problem)."""
    write_data_json(*_place(), rows, indent=1)


def find(name: str) -> dict[str, Any] | None:
    return next((r for r in load() if r["name"] == name), None)


def record(
    name: str,
    fs_type: str,
    profile: str,
    uuid: str,
    members: list[str],
    mountpoint: str,
    options: str = "",
    origin: str = "created",
    luks: list[str] | None = None,
) -> dict[str, Any]:
    """Writes a pool down, in place of an older record of the same name. `luks`: the LUKS UUIDs of
    its drives, for btrfs or ext4 on encrypted drives (B16)."""
    row = {
        "name": name,
        "fs_type": fs_type,
        "profile": profile,
        "uuid": uuid,
        "members": list(members),
        "mountpoint": mountpoint,
        "options": options,
        "origin": origin,
        "ejected": False,
        "recorded_at": time.time(),
    }
    if luks:
        row["luks"] = list(luks)
    # Only a missing list means a first pool. Never replace an unreadable list with just the new pool.
    with locked_json(_file()):
        _save([r for r in load(strict=True) if r["name"] != name] + [row])
    return row


def on_luks(pool_id: str) -> bool:
    """Whether the record says this pool stands on LUKS drives (B16)."""
    row = find(str(pool_id or ""))
    return bool(row and row.get("luks"))


def luks_uuids() -> set[str]:
    """The LUKS UUIDs of every recorded pool: a closed container of one is not an unused drive."""
    found = {u for r in load() for u in (r.get("luks") or []) if isinstance(u, str)}
    copies = (r.get("luks_copy") for r in load())  # a spare being filled is the pool's too (ADR 0018)
    return found | {c["uuid"] for c in copies if isinstance(c, dict) and isinstance(c.get("uuid"), str)}


def pool_uuids() -> set[str]:
    """The file system (or ZFS pool) UUID of every recorded pool, lower case: a drive that carries
    one belongs to a pool Kiboto knows, mounted or not (it failed to come up, or was ejected)."""
    return {str(r.get("uuid")).strip().lower() for r in load() if str(r.get("uuid") or "").strip()}


def forget(name: str) -> bool:
    rows = load()
    kept = [r for r in rows if r["name"] != name]
    if len(kept) != len(rows):
        _save(kept)
    return len(kept) != len(rows)


def set_ejected(name: str, ejected: bool) -> None:
    """An ejected pool is away on purpose: not mounted at start, not listed as missing."""
    rows = load()
    for r in rows:
        if r["name"] == name and bool(r.get("ejected")) != ejected:
            r["ejected"] = ejected
            _save(rows)
            return


def begin_change(name: str, kind: str, target: str, serial: str, devid: str = "") -> dict[str, Any] | None:
    """Reserve a recorded pool before dispatch. An interrupted command has an unknown outcome."""
    with locked_json(_file()):
        rows = load(strict=True)
        for row in rows:
            if row["name"] != name or row["fs_type"] != "btrfs":
                continue
            if row.get("pending_change"):
                raise ValueError("The previous drive change has not been verified.")
            change = {
                "kind": kind,
                "target": target,
                "serial": serial,
                "devid": devid,
                "started": time.time_ns(),
                "expected_count": len(row["members"]) + int(kind == "mirror"),
            }
            row["pending_change"] = change
            _save(rows)
            return change
    return None  # an externally managed pool has no Kiboto membership record


def record_dispatch(name: str, change: dict[str, Any] | None, accepted: bool) -> None:
    """Record a confirmed add or explicit refusal. No response leaves the reservation intact."""
    if not change:
        return
    with locked_json(_file()):
        rows = load(strict=True)
        for row in rows:
            if row["name"] != name or row.get("pending_change") != change:
                continue
            if not accepted:
                row.pop("pending_change")
            elif change["kind"] == "mirror":
                row["profile"] = "single"
                if change["target"] not in row["members"]:
                    row["members"].append(change["target"])
            _save(rows)
            return


def finish_change(name: str, change: dict[str, Any], members: list[str]) -> bool:
    """An older watcher must never complete a subsequent job or notify twice."""
    with locked_json(_file()):
        rows = load()
        for row in rows:
            if row["name"] == name and row.get("pending_change") == change:
                row.pop("pending_change")
                row["members"] = members
                if change["kind"] == "mirror":
                    row["profile"] = "raid1"
                _save(rows)
                return True
    return False


def set_options(name: str, options: str) -> bool:
    """Updates only a recorded pool's mount options in place, preserving all other fields
    (such as luks_copy, pending_change, root_mounts, and ejected)."""
    with locked_json(_file()):
        rows = load(strict=True)
        for row in rows:
            if row["name"] == name:
                row["options"] = str(options or "")
                _save(rows)
                return True
    return False


def set_members(name: str, members: list[str], profile: str = "") -> None:
    """The drives a pool is on now: after one was replaced or added from the app. `profile` when the
    pool's kind changed with it (a btrfs drive made a mirror)."""
    rows = load()
    for r in rows:
        if r["name"] == name and (r.get("members") != members or (profile and r.get("profile") != profile)):
            r["members"] = list(members)
            if profile:
                r["profile"] = profile
            _save(rows)
            return


# ---- lasting drive names: a kernel name (/dev/vde, /dev/sdb1) can belong to another drive after a
# restart; the by-id link (made from the drive's model and serial) stays with the drive
BY_ID = "/dev/disk/by-id"
_KERNEL_NAME = re.compile(r"/dev/(sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|nvme\d+n\d+|mmcblk\d+)(p?\d+)?")


def lasting_name(path: str, root: str = "") -> str:
    """The by-id name of a drive or partition given by its kernel name; `path` itself when it is
    no kernel name or no by-id link leads to it."""
    if not _KERNEL_NAME.fullmatch(path):
        return path
    root = root or BY_ID
    real = os.path.realpath(path)
    try:
        names = os.listdir(root)
    except OSError:
        return path
    found = sorted(
        (
            n
            for n in names
            if not n.startswith(("dm-", "md-", "lvm-")) and os.path.realpath(os.path.join(root, n)) == real
        ),
        key=lambda n: (not n.startswith("wwn-"), not n.startswith(("ata-", "nvme-", "scsi-")), n),
    )
    return os.path.join(root, found[0]) if found else path


def lasting_members(row: dict[str, Any], run: Runner) -> list[str] | None:
    """Once, for a pool recorded with kernel names (an import before they were made lasting): the
    by-id names of the drives that carry its file system now, found by its UUID (lsblk reads what
    udev knows, no drive is read), so a name that moved to another drive is not taken. None when
    nothing is to change or it can't be told yet (the pool away, a drive without a by-id link)."""
    members = [str(m) for m in row.get("members") or []]
    uuid = str(row.get("uuid") or "")
    if row.get("fs_type") == "zfs" or row.get("luks") or row.get("pending_change") or not uuid:
        return None
    if not any(_KERNEL_NAME.fullmatch(m) for m in members):
        return None
    code, out, _e = run(["lsblk", "-rnpo", "NAME,UUID"])
    if code != 0:
        return None
    carrying = [p[0] for p in (line.split() for line in out.splitlines()) if len(p) == 2 and p[1] == uuid]
    # only plain drives standing in for the drives recorded, one for one: a file system on md RAID or LVM
    # shows its UUID on /dev/md0 or /dev/mapper/..., which must not replace the drives under it
    if len(carrying) != len(set(members)) or not all(_KERNEL_NAME.fullmatch(d) for d in carrying):
        return None
    lasting = [lasting_name(d) for d in carrying]
    if not lasting or any(_KERNEL_NAME.fullmatch(d) for d in lasting):
        return None
    return sorted(dict.fromkeys(lasting))


def set_luks(name: str, luks: list[str]) -> None:
    """The LUKS UUIDs of a pool's drives now: after a dead drive of an encrypted mirror was replaced
    with a new encrypted one, in the same place of the list (B3-10)."""
    rows = load()
    for r in rows:
        if r["name"] == name and r.get("luks") != luks:
            r["luks"] = list(luks)
            _save(rows)
            return


def set_luks_copy(name: str, copy: dict[str, Any] | None) -> bool:
    """Names the spare a failing drive of an encrypted pool is copied onto (ADR 0018), beside the
    list of its drives, which keeps the old drive until the copy is verified; None takes it away.
    One atomic write. False when there is no such pool."""
    with locked_json(_file()):
        rows = load()
        for r in rows:
            if r["name"] == name:
                if copy is None:
                    r.pop("luks_copy", None)
                else:
                    r["luks_copy"] = dict(copy)
                _save(rows)
                return True
    return False


def switch_luks_copy(name: str) -> bool:
    """After a verified copy: the spare takes the failing drive's place in the list and the note of
    the copy goes, in one atomic write, so the next start opens the spare and never the old drive.
    Only when the place still holds the drive the copy was started from. True when it switched."""
    with locked_json(_file()):
        rows = load()
        for r in rows:
            copy, ids = r.get("luks_copy"), list(r.get("luks") or [])
            if r["name"] != name or not isinstance(copy, dict):
                continue
            slot = copy.get("slot")
            if not isinstance(slot, int) or not 0 <= slot < len(ids) or ids[slot] != copy.get("old"):
                return False
            ids[slot] = copy["uuid"]
            r["luks"] = ids
            del r["luks_copy"]
            _save(rows)
            return True
    return False


def rename(old: str, new: str) -> None:
    rows = load()
    for r in rows:
        if r["name"] == old:
            r["name"] = new
            _save(rows)
            return


def read_uuid(fs_type: str, name: str, device: str, run: Runner) -> str:
    """The id the file system gave itself: a ZFS pool's guid, else the UUID on the first drive."""
    if fs_type == "zfs":
        code, out, _ = run(["zpool", "get", "-Hp", "-o", "value", "guid", name])
    else:
        code, out, _ = run(["blkid", "-o", "value", "-s", "UUID", device])
    return out.strip() if code == 0 else ""


def is_there(row: dict[str, Any], run: Runner) -> bool:
    """True when this very pool is in use now: imported (ZFS) or mounted on its folder."""
    if unsafe(row):
        return False
    if row["fs_type"] == "zfs":
        code, out, _ = run(["zpool", "get", "-Hp", "-o", "value", "guid", row["name"]])
        return code == 0 and (not row.get("uuid") or out.strip() == row["uuid"])
    code, out, _ = run(["findmnt", "-rno", "UUID", "-M", row["mountpoint"]])
    uuid = findmnt_said.top(out)  # a pool mounted after Kiboto started is listed twice in its namespace
    if code == 0 and not uuid:
        uuid = _uuid_unseen(row, run)
    return code == 0 and bool(uuid) and (not row.get("uuid") or uuid == row["uuid"])


def _uuid_unseen(row: dict[str, Any], run: Runner) -> str:
    """The UUID of what is mounted on the pool's folder when findmnt could not tell it: inside a
    container the mount's source (/dev/nvme0n1) is the host's name for the drive, which is only
    there as /host/dev/nvme0n1, and a mounted pool showed as Not found (#71). A btrfs pool: the
    kernel lists every mounted btrfs by its UUID. Else the drive is asked through the host's /dev."""
    from backend.config import HOST_DEV, HOST_SYS

    mp = row["mountpoint"]
    want = str(row.get("uuid") or "")
    if row.get("fs_type") == "btrfs" and want:
        _c, fstype, _e = run(["findmnt", "-rno", "FSTYPE", "-M", mp])
        if findmnt_said.top(fstype) == "btrfs" and any(
            os.path.isdir(os.path.join(base, "fs/btrfs", want)) for base in dict.fromkeys((HOST_SYS, "/sys"))
        ):
            return want
    _c, source, _e = run(["findmnt", "-rno", "SOURCE", "-M", mp])
    source = findmnt_said.top(source).split("[", 1)[0]  # btrfs adds the subvolume: /dev/sdb[/@shares]
    if not source.startswith("/dev/") or HOST_DEV.rstrip("/") in ("", "/dev"):
        return ""
    code, uuid, _e = run(["blkid", "-s", "UUID", "-o", "value", os.path.join(HOST_DEV, source[len("/dev/") :])])
    return uuid.strip() if code == 0 else ""


def away_pool_of(path: str, rows: list[dict[str, Any]] | None = None) -> str:
    """The recorded pool a folder is on, when that pool is not mounted now ("" otherwise). No drive
    is read: only whether something is mounted on the pool's folder."""
    if not path:
        return ""
    real = os.path.realpath(path)
    for row in rows if rows is not None else load():
        mp = os.path.realpath(row.get("mountpoint") or "")
        if mp not in ("", "/") and (real == mp or real.startswith(mp + os.sep)) and not os.path.ismount(mp):
            return str(row["name"])
    return ""


def protect(mountpoint: str, run: Runner) -> None:
    """Makes the empty folder a pool is mounted on unwritable, for the time nothing is mounted there.
    Where the file system below has no such flag, the folder stays as it is."""
    try:
        if os.path.ismount(mountpoint) or os.listdir(mountpoint):
            return
    except OSError:
        return
    code, _, err = run(["chattr", "+i", mountpoint])
    if code != 0:
        logger.info("[Storage] %s could not be made unwritable while empty: %s", mountpoint, err)


def protect_zfs_folder(mountpoint: str, run: Runner, root: str = "") -> None:
    """protect() for the folder of a ZFS pool Kiboto makes. ZFS makes its own folder and mounts over
    it, so the folder stayed writable on the system disk while the pool was away or locked, and apps
    filled it (B3). Only a folder strictly inside the storage folder (`root`, POOL_PATH by default),
    which itself must stay writable for the other pools' folders. A missing folder is made first:
    else Docker makes it, writable, for an app."""
    root = os.path.normpath(root or config.POOL_PATH or "/")
    mp = os.path.normpath(mountpoint or "/")
    if root == "/" or not mp.startswith(root + os.sep) or not os.path.isdir(os.path.dirname(mp)):
        return
    try:
        os.makedirs(mp, exist_ok=True)
    except OSError as e:
        logger.info("[Storage] %s could not be made: %s", mp, e)
        return
    protect(mp, run)


def protect_zfs(row: dict[str, Any] | None, run: Runner, root: str = "") -> None:
    """protect_zfs_folder() for a recorded ZFS pool. A pool taken in (every pool after a move from
    the Companion) only when its root dataset mounts on that folder itself: a root that does not
    (canmount=off or noauto) leaves the folder to its children, which need folders made inside it."""
    if not row or row.get("fs_type") != "zfs":
        return
    mountpoint = str(row.get("mountpoint") or "")
    if row.get("origin") == "imported":
        mountpoint = _taken_in_root_folder(row, run)
    protect_zfs_folder(mountpoint, run, root)


def _taken_in_root_folder(row: dict[str, Any], run: Runner) -> str:
    """The folder a taken-in pool's root dataset mounts on ("" when it mounts on none). Asked of ZFS
    while the pool is imported (locked or not) and written down, so a pool that is away at the next
    start is judged by what was seen last."""
    name = str(row.get("name") or "")
    code, out, _ = run(["zfs", "get", "-H", "-o", "value", "canmount,mountpoint", name]) if name else (1, "", "")
    seen = out.split()
    if code != 0 or len(seen) != 2:  # not imported: what was seen last, or nothing (never seen mounting)
        return str(row.get("mountpoint") or "") if row.get("root_mounts") is True else ""
    mounts = seen[0] == "on" and seen[1].startswith("/")
    if row.get("root_mounts") is not mounts or (mounts and row.get("mountpoint") != seen[1]):
        _set_root_mounts(name, mounts, seen[1] if mounts else "")
    return seen[1] if mounts else ""


def _set_root_mounts(name: str, mounts: bool, mountpoint: str) -> None:
    with locked_json(_file()):
        rows = load()
        for r in rows:
            if r["name"] == name:
                r["root_mounts"] = mounts
                if mountpoint:
                    r["mountpoint"] = mountpoint
                _save(rows)
                return


def unclaimed_folder(path: str) -> bool:
    """An empty folder nothing is mounted on and no recorded pool is mounted on: one made for a
    take-in that has not happened yet, which a refused or failed take-in removes again."""
    real = os.path.realpath(path)
    try:
        if os.path.ismount(real) or os.listdir(real):
            return False
    except OSError:
        return False
    return not any(os.path.realpath(r.get("mountpoint") or "/") == real for r in load())


def unprotect(mountpoint: str, run: Runner) -> None:
    if os.path.isdir(mountpoint) and not os.path.ismount(mountpoint):
        run(["chattr", "-i", mountpoint])


def safe_options(options: str = "") -> str:
    """Mount options with nosuid and nodev added (DOOR-19)."""
    have = [o for o in str(options or "").split(",") if o]
    return ",".join(have + [o for o in SAFE_OPTIONS if o not in have])


def _mount_flags(mountpoint: str) -> int | None:
    try:
        return os.statvfs(mountpoint).f_flag
    except OSError:
        return None


def make_safe(row: dict[str, Any], run: Runner) -> bool:
    """A pool that is there gets nosuid and nodev if it lacks them (DOOR-19): a ZFS pool by its own
    setuid and devices properties (kept by the pool, so Debian's import at boot honours them too),
    any other by a remount of its folder. True when something was changed now."""
    if row.get("fs_type") == "zfs":
        name = str(row.get("name") or "")
        code, out, _ = run(["zfs", "get", "-H", "-o", "property,value", ",".join(ZFS_SAFE), name])
        have = {k.strip(): v.strip() for k, _, v in (line.partition("\t") for line in out.splitlines())}
        if code != 0 or all(have.get(k) == v for k, v in ZFS_SAFE.items()):
            return False
        code, _, err = run(["zfs", "set", *(f"{k}={v}" for k, v in ZFS_SAFE.items()), name])
        if code != 0:
            logger.warning("[Storage] %s could not be set to allow no set-user-ID files or devices: %s", name, err)
        return code == 0
    mp = str(row.get("mountpoint") or "")
    flags = _mount_flags(mp) if mp and os.path.ismount(mp) else None
    if flags is None or (flags & ST_NOSUID and flags & ST_NODEV):
        return False
    code, _, err = run(["mount", "-o", "remount," + ",".join(SAFE_OPTIONS), "--", mp])
    if code != 0:
        logger.warning("[Storage] %s could not be remounted without set-user-ID files or devices: %s", mp, err)
    return code == 0


LUKS_LOCKED = "locked (encrypted)"  # a pool on LUKS drives waiting for its key: not a failure (B16)


def bring_back(row: dict[str, Any], run: Runner, force: bool = False) -> str:
    """Imports or mounts one recorded pool. "" when it is there afterwards, else why not. `force`
    takes a ZFS pool that another system used last: right after that system's settings were restored."""
    why = unsafe(row)
    if not why and row.get("uuid"):
        from backend.hardware.pal import pool_live

        why = "it names the system disk" if row["uuid"] in pool_live.system_uuids(run) else ""
    if why:
        return f"its record was changed outside Kiboto: {why}"
    if is_there(row, run):
        # Debian's zfs-import-cache imports Kiboto's pools at boot: one that stays locked (encrypted,
        # no automatic unlock) has its empty folder made unwritable here (nothing when it is mounted)
        protect_zfs(row, run)
        make_safe(row, run)
        return ""
    if not row.get("uuid"):
        return "its record has no id to find it by"
    if row["fs_type"] == "zfs":
        protect_zfs(row, run)  # ZFS mounts over the unwritable folder like any mount
        code, out, err = run(["zpool", "import", row["uuid"]])
        if code != 0 and force and "another system" in (err + out):
            # the system that used it last is the one whose settings were just brought back here
            code, out, err = run(["zpool", "import", "-f", row["uuid"]])
        protect_zfs(row, run)  # imported but locked (encrypted) or not mounted
        if code == 0:
            make_safe(row, run)
        return "" if code == 0 else (err or out or "zpool import failed").strip()
    mp = row["mountpoint"]
    try:
        os.makedirs(mp, exist_ok=True)
    except OSError as e:
        return str(e)
    protect(mp, run)
    if row.get("luks"):
        from backend.hardware.pal import pool_luks

        if not pool_luks.is_open(row):  # opened with its key first (pool_encryption at start, or Unlock)
            return LUKS_LOCKED
    if row["fs_type"] == "btrfs":
        run(["btrfs", "device", "scan"])  # all drives of a pool must be known before it mounts
    cmd = ["mount", "-o", safe_options(row.get("options") or ""), "--", f"UUID={row['uuid']}", mp]
    code, out, err = run(cmd)
    if code != 0 and row["fs_type"] == "btrfs" and row.get("profile") in BTRFS_SURVIVES_A_DRIVE:
        # A mirror with a drive gone is what a mirror is for: its files stay readable. Read-only, so
        # nothing is written that the repair would have to sort out; the pool then shows as degraded.
        opts = ",".join((safe_options(row.get("options") or ""), "degraded", "ro"))
        code2, _out2, _err2 = run(["mount", "-o", opts, "--", f"UUID={row['uuid']}", mp])
        if code2 == 0:
            logger.warning("[Storage] Pool %s is mounted read-only with a drive missing", row["name"])
            return ""
    return "" if code == 0 else (err or out or "mount failed").strip()


DEBIAN_SCRUB = "org.debian:periodic-scrub"


def no_debian_scrub(row: dict[str, Any], run: Runner) -> bool:
    """Debian's zfsutils-linux cron scrubs every pool on the second Sunday of each month unless the
    pool's root dataset says `org.debian:periodic-scrub=disable`, while Kiboto showed scrubs off and a
    scrub keeps drives awake for hours (B5). Kiboto's scrubs are the ones chosen on the Protection
    page. True when the property was set now."""
    if row.get("fs_type") != "zfs":
        return False
    code, out, _ = run(["zfs", "get", "-H", "-o", "value", DEBIAN_SCRUB, row["name"]])
    if code != 0 or out.strip() == "disable":
        return False
    code, _, err = run(["zfs", "set", f"{DEBIAN_SCRUB}=disable", row["name"]])
    if code != 0:
        logger.info("[Storage] Debian's monthly scrub could not be turned off on %s: %s", row["name"], err)
    return code == 0


def bring_back_all(run: Runner) -> dict[str, str]:
    """At start: every expected pool that is not there is imported or mounted. {name: "" or why not}."""
    done: dict[str, str] = {}
    flag = os.path.join(DATA_DIR, ADOPT_FLAG)
    adopting = os.path.exists(flag)  # settings were brought back from a copy on the pools (services/pool_copy.py)
    for row in load():
        if row.get("ejected"):
            continue
        why = bring_back(row, run, force=adopting)
        done[row["name"]] = why
        if why == LUKS_LOCKED:  # opened with its key a moment later (unlock_all_at_boot), or waits for it
            logger.info("[Storage] Pool %s is locked (encrypted): it opens with its key", row["name"])
        elif why:
            logger.error("[Storage] Pool %s is not there and could not be brought back: %s", row["name"], why)
        else:
            logger.info("[Storage] Pool %s is there", row["name"])
            no_debian_scrub(row, run)  # pools made before 2.1.2 too
            lasting = lasting_members(row, run)  # pools taken in before 2.1.4 named their drives /dev/sdX
            if lasting is not None:
                set_members(row["name"], lasting)
                logger.info("[Storage] Pool %s now names its drives by id: %s", row["name"], ", ".join(lasting))
    # the mark stays until every pool came back: one failed start (the door not there yet, a drive
    # not powered) must not leave a restored pool refused as "in use from another system"
    # a LUKS pool waiting for its key is no failed start (B3-7: it kept the mark forever). The mark
    # goes only once Kiboto has started with it (.started): this runs as the pools unit, before
    # Kiboto, which drops the old install's index and starts the apps on seeing the mark
    if adopting and os.path.exists(flag + ".started") and not any(why and why != LUKS_LOCKED for why in done.values()):
        os.remove(flag)
        with contextlib.suppress(OSError):
            os.remove(flag + ".started")
    return done
