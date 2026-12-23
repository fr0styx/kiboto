"""Root's work for a light machine's further settings (lxc_options) that touch files on this
Kiboto: its disk's size limit, its extra disks, the owner numbers of its files when Privileged
changes, its own copies of the devices it is given, and its keyctl-free seccomp list.

Runs as root (the host door on Kiboto OS, Kiboto itself in Companion). Every path comes from root's
own record (lxc_host), never from the web process; nothing here follows a link. `run` is
lxc_host._run (the door's own runner), `mount_of` lxc_host._mount_of.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import struct
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import lxc_options, lxc_rules
from backend.services.lxc_options import Refused

Run = Callable[..., Any]
GB = 1 << 30
SEC_COMMON = "/usr/share/lxc/config/common.seccomp"
CAPS = "security.capability"
ACLS = ("system.posix_acl_access", "system.posix_acl_default")  # gitleaks:allow (names, not a secret)
SUBVOLUME_INO = 256


def first_id(rec: dict[str, Any]) -> int:
    """The host number of the machine's root: 0 when Privileged, else the start of its own slice."""
    if lxc_options.options_of(rec["spec"])["privileged"]:
        return 0
    return int(rec["id_base"]) + int(rec["id_index"]) * lxc_rules.SLICE


def _must(run: Run, cmd: list[str], timeout: float, what: str) -> str:
    done = run(cmd, timeout)
    if done.returncode != 0:
        raise RuntimeError(f"{what} failed: {((done.stderr or '') + (done.stdout or '')).strip()[-300:]}")
    return str(done.stdout or "")


# --- size limits (ZFS only) ---------------------------------------------------------------------


def set_limit(disk: dict[str, Any], gb: int, run: Run) -> None:
    """The disk's size limit (refquota): only a ZFS pool can hold one; 0 takes it away. A limit
    below what the disk holds now is refused, so nothing it has is cut off."""
    if disk.get("backing") != "zfs":
        if gb:
            raise Refused("Only a disk on a ZFS pool can have a size limit.")
        return
    ds = str(disk.get("dataset") or "")
    if gb:
        used = _must(run, ["zfs", "get", "-Hp", "-o", "value", "referenced", ds], 30, "zfs get").strip()
        if used.isdecimal() and int(used) > gb * GB:
            raise Refused(f"The disk holds {int(used) / GB:.1f} GB already: give it more than that.")
    _must(run, ["zfs", "set", f"refquota={f'{gb}G' if gb else 'none'}", ds], 30, "zfs set")


# --- extra disks ----------------------------------------------------------------------------------


def _extra_of(rec: dict[str, Any], did: str) -> dict[str, str]:
    """Where extra disk `did` lives: beside the machine's own disk, named <disk>.<did> (a machine's
    name has no dot, so it can never be another machine's)."""
    if not lxc_options.DISK_ID.fullmatch(did):
        raise Refused("That disk is not one of this light machine's.")
    disk = rec["disk"]
    out = {"path": f"{disk['rootfs']}.{did}", "backing": str(disk.get("backing") or "dir"), "dataset": ""}
    if out["backing"] == "zfs":
        out["dataset"] = f"{disk['dataset']}.{did}"
    return out


def make_extra(rec: dict[str, Any], did: str, gb: int, run: Run) -> dict[str, str]:
    """A new empty extra disk, its top folder the machine root's own."""
    place = _extra_of(rec, did)
    path = place["path"]
    if os.path.lexists(path):
        raise Refused(f"{path} is there already (kept from before): remove it first.")
    if place["backing"] == "zfs":
        _must(run, ["zfs", "create", *(["-o", f"refquota={gb}G"] if gb else []), place["dataset"]], 60, "zfs create")
    elif gb:
        raise Refused("Only a disk on a ZFS pool can have a size limit.")
    elif place["backing"] == "btrfs":
        _must(run, ["btrfs", "subvolume", "create", path], 60, "btrfs subvolume create")
    else:
        os.mkdir(path, 0o755)
        no_handed_down(path)
    if os.path.islink(path) or not os.path.isdir(path) or os.path.realpath(path) != path:
        raise Refused(f"{path} is not a plain folder.")
    first = first_id(rec)
    os.chown(path, first, first, follow_symlinks=False)
    os.chmod(path, 0o755)
    return place


def drop_extra(rec: dict[str, Any], did: str, run: Run) -> None:
    """Erases extra disk `did`, as root's record of it says, nothing else."""
    place = _extra_of(rec, did)
    path = place["path"]
    if place["backing"] == "zfs":
        _must(run, ["zfs", "destroy", "-r", place["dataset"]], 600, "zfs destroy")
    elif not os.path.lexists(path):
        return
    elif os.path.realpath(path) != path or not stat.S_ISDIR(os.lstat(path).st_mode):
        raise Refused(f"{path} is not a plain folder.")
    elif place["backing"] == "btrfs":
        _must(run, ["btrfs", "subvolume", "delete", path], 600, "btrfs subvolume delete")
    else:
        shutil.rmtree(path)


def apply_disks(rec: dict[str, Any], old: dict[str, Any], new: dict[str, Any], running: bool, run: Run) -> None:
    """The disk sizes and the extra disks of `new`: limits set, new disks made, removed ones erased
    (only while the machine is off, and never when it is protected). rec["extra"] follows."""
    o, n = lxc_options.options_of(old), lxc_options.options_of(new)
    if n["disk_gb"] != o["disk_gb"]:
        set_limit(rec["disk"], n["disk_gb"], run)
    extra = rec.setdefault("extra", {})  # in root's record as each disk is made or erased
    keep = {d["id"] for d in n["disks"]}
    gone = [d for d in o["disks"] if d["id"] not in keep]
    if gone and running:
        raise Refused("Shut the light machine down first to remove a disk.")
    if gone and n["protection"]:
        raise Refused("This light machine is protected: turn Protection off to remove a disk.")
    for d in gone:
        drop_extra(rec, d["id"], run)
        extra.pop(d["id"], None)
    sizes = {d["id"]: d["size_gb"] for d in o["disks"]}
    for d in n["disks"]:
        if d["id"] not in extra:
            extra[d["id"]] = make_extra(rec, d["id"], d["size_gb"], run)
        elif sizes.get(d["id"]) != d["size_gb"]:
            set_limit(extra[d["id"]], d["size_gb"], run)


def drop_all_extra(rec: dict[str, Any], run: Run) -> None:
    for did in sorted(rec.get("extra") or {}):
        drop_extra(rec, did, run)


# --- access lists a pool hands down -----------------------------------------------------------------
# A pool's top folder has a default access list for Kiboto's web user (web_user.let_into_pools). On a pool of
# plain folders (ext4 and the like) a machine's disk made in it took that list, and so did every file put in the
# disk afterwards: a host account number the machine does not have. The machine's own programs then fail where
# they copy a file with its permissions (cp -a, in package scripts: "preserving permissions ... Invalid argument"),
# and the web user could read inside the machine. A new disk folder starts without it (no_handed_down); a disk
# made before is tidied (tidy_acls) at the machine's next start and before a desktop is added.

ACL_USER, ACL_GROUP_OBJ, ACL_GROUP, ACL_MASK = 0x02, 0x04, 0x08, 0x10


def no_handed_down(path: str) -> None:
    """A disk folder root just made: without the access lists its pool's folder handed down to it."""
    drop = getattr(os, "removexattr", None)
    if drop is None:
        return
    for name in ACLS:
        with contextlib.suppress(OSError):  # none there, or a file system without access lists
            drop(path, name, follow_symlinks=False)


def kept_acl(raw: bytes, lo: int, hi: int, *, default: bool) -> bytes | None:
    """A POSIX access list (as Linux stores it) without its named users and groups outside lo..hi-1 (numbers the
    machine does not have). None: nothing to change. b"": the list goes (a default list with no one named left).
    An access list with no one named left keeps the rights its group had (group & mask): the kernel turns it back
    into plain mode bits."""
    if len(raw) < 4 or (len(raw) - 4) % 8:
        return None
    entries = [struct.unpack_from("<HHI", raw, at) for at in range(4, len(raw), 8)]
    kept = [e for e in entries if e[0] not in (ACL_USER, ACL_GROUP) or lo <= e[2] < hi]
    if len(kept) == len(entries):
        return None
    if any(e[0] in (ACL_USER, ACL_GROUP) for e in kept):
        out = kept
    elif default:
        return b""
    else:
        mask = next((e[1] for e in entries if e[0] == ACL_MASK), 0o7)
        out = [(t, p & mask if t == ACL_GROUP_OBJ else p, i) for t, p, i in kept if t != ACL_MASK]
    return raw[:4] + b"".join(struct.pack("<HHI", *e) for e in out)


def _tidy_one(target: str | int, names: tuple[str, ...], lo: int, hi: int) -> int:
    """`target`'s lists tidied (a held folder's descriptor, or a path whose last part is never followed)."""
    get, put, drop = (getattr(os, f, None) for f in ("getxattr", "setxattr", "removexattr"))
    if get is None or put is None or drop is None:
        return 0
    how = {} if isinstance(target, int) else {"follow_symlinks": False}  # a descriptor is never a link
    changed = 0
    for name in names:
        try:
            new = kept_acl(get(target, name, **how), lo, hi, default=name == ACLS[1])
            if new is None:
                continue
            if new:
                put(target, name, new, **how)
            else:
                drop(target, name, **how)
            changed += 1
        except OSError:  # no list, a link, or gone meanwhile
            continue
    return changed


def tidy_tree(top: str, lo: int, hi: int) -> int:
    """Every file under `top` without named access-list entries outside lo..hi-1; how many lists changed. Only when
    `top` itself carries one (what was handed down is on the top folder too, which is tidied last, so a stop half-way
    is finished next time). Safe while the machine runs: folders are walked through held descriptors (os.fwalk, never
    through a link) and a file is opened from its held folder without following a link, then tidied through that descriptor (a file
    with a second name is left alone); nothing on another file system is entered."""
    try:
        st = os.lstat(top)
    except OSError:
        return 0
    if not stat.S_ISDIR(st.st_mode) or os.path.realpath(top) != top or not _tidy_needed(top, lo, hi):
        return 0
    changed = 0
    for path, dirs, files, dfd in os.fwalk(top, follow_symlinks=False):
        dirs[:] = [d for d in dirs if _own_folder(d, dfd, st.st_dev)]  # no link to a folder is even opened
        if path != top:
            changed += _tidy_one(dfd, ACLS, lo, hi)
        for f in files:
            changed += _tidy_file(f, dfd, lo, hi)
    fd = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        changed += _tidy_one(fd, ACLS, lo, hi)
    finally:
        os.close(fd)
    return changed


def _tidy_file(name: str, dfd: int, lo: int, hi: int) -> int:
    """One plain file's list tidied through a descriptor held on it: never a link, a device, a pipe or a socket, and
    never a file with a second name (a hard link could point at a household file the machine also sees through a
    shared folder on the same pool; its people's entries are not the machine's to change)."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY, dir_fd=dfd)
    except OSError:  # a link, gone meanwhile, or not ours to open
        return 0
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return 0
        return _tidy_one(fd, ACLS[:1], lo, hi)
    finally:
        os.close(fd)


def _own_folder(name: str, dfd: int, dev: int) -> bool:
    try:
        st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_dev == dev


def _tidy_needed(top: str, lo: int, hi: int) -> bool:
    get = getattr(os, "getxattr", None)
    if get is None:
        return False
    for name in ACLS:
        try:
            raw = get(top, name, follow_symlinks=False)
        except OSError:
            continue
        if kept_acl(raw, lo, hi, default=name == ACLS[1]) is not None:
            return True
    return False


def tidy_acls(rec: dict[str, Any]) -> int:
    """The machine's disk and extra disks without access-list entries for numbers it does not have (see above); a
    Privileged machine has the host's own numbers and is left alone. How many lists changed."""
    first = first_id(rec)
    if not first:
        return 0
    tops = [rec["disk"]["rootfs"], *(p["path"] for p in (rec.get("extra") or {}).values())]
    changed = sum(tidy_tree(top, first, first + lxc_rules.SLICE) for top in tops)
    if changed:
        logger.info("[Light machines] %s: %s access lists handed down by the pool were tidied", tops[0], changed)
    return changed


# --- owner numbers when Privileged changes --------------------------------------------------------


def _shift_id(n: int, old: int, new: int) -> int:
    return n - old + new if old <= n < old + lxc_rules.SLICE else n


def shift_caps(raw: bytes, new: int) -> bytes:
    """A file capability for the machine's new root: version 3 (with its root's number) in a user
    namespace, version 2 (the host's root) when Privileged."""
    if len(raw) < 20:
        return raw
    magic = struct.unpack_from("<I", raw)[0]
    flags = magic & 0x1
    body = raw[4:20]
    if new == 0:
        return struct.pack("<I", 0x02000000 | flags) + body
    return struct.pack("<I", 0x03000000 | flags) + body + struct.pack("<I", new)


def shift_acl(raw: bytes, old: int, new: int) -> bytes:
    """A POSIX ACL's named users and groups moved with the machine's numbers."""
    if len(raw) < 4 or (len(raw) - 4) % 8:
        return raw
    out = bytearray(raw)
    for at in range(4, len(raw), 8):
        tag, _perm, ident = struct.unpack_from("<HHI", raw, at)
        if tag in (0x02, 0x08):  # ACL_USER, ACL_GROUP
            struct.pack_into("<I", out, at + 4, _shift_id(ident, old, new))
    return bytes(out)


def _xattr(path: str, name: str) -> bytes | None:
    get = getattr(os, "getxattr", None)
    if get is None:
        return None
    try:
        return get(path, name, follow_symlinks=False)
    except OSError:
        return None


def _shift_one(path: str, st: os.stat_result, old: int, new: int) -> None:
    uid, gid = _shift_id(st.st_uid, old, new), _shift_id(st.st_gid, old, new)
    if (uid, gid) == (st.st_uid, st.st_gid):
        return
    is_file = stat.S_ISREG(st.st_mode)
    caps = _xattr(path, CAPS) if is_file else None
    acls = {} if stat.S_ISLNK(st.st_mode) else {n: v for n in ACLS if (v := _xattr(path, n)) is not None}
    os.chown(path, uid, gid, follow_symlinks=False)
    if is_file and st.st_mode & (stat.S_ISUID | stat.S_ISGID):
        os.chmod(path, stat.S_IMODE(st.st_mode))  # chown cleared them
    put = getattr(os, "setxattr", None)
    if put is None:
        return
    if caps is not None:
        put(path, CAPS, shift_caps(caps, new), follow_symlinks=False)
    for name, value in acls.items():
        put(path, name, shift_acl(value, old, new), follow_symlinks=False)


def shift_tree(top: str, old: int, new: int, mount_of: Callable[[str], Any]) -> int:
    """Every file under `top` (the machine's disk, or one of its extra disks) moved from the numbers
    starting at `old` to those at `new`. Never through a link; into a Btrfs subvolume made inside
    (Docker makes them), never into anything else mounted there. Run again after a stop half-way,
    it finishes the work (files already moved are left alone). Returns how many changed."""
    if os.path.realpath(top) != top or not stat.S_ISDIR(os.lstat(top).st_mode):
        raise Refused(f"{top} is not a plain folder.")
    count = 0
    todo = [top]
    while todo:
        path = todo.pop()
        st = os.lstat(path)
        _shift_one(path, st, old, new)
        count += 1
        with os.scandir(path) as entries:
            for e in entries:
                est = e.stat(follow_symlinks=False)
                if not stat.S_ISDIR(est.st_mode):
                    _shift_one(e.path, est, old, new)
                    count += 1
                elif est.st_dev == st.st_dev or (est.st_ino == SUBVOLUME_INO and mount_of(e.path) is None):
                    todo.append(e.path)
    return count


def shift_all(rec: dict[str, Any], old_first: int, new_first: int, mount_of: Callable[[str], Any]) -> None:
    tops = [rec["disk"]["rootfs"], *(p["path"] for p in (rec.get("extra") or {}).values())]
    for top in tops:
        moved = shift_tree(top, old_first, new_first, mount_of)
        logger.info("[Light machines] %s: %s files moved to their new owner numbers", top, moved)


# --- devices, and the seccomp list ----------------------------------------------------------------


def place_devices(folder: str, rec: dict[str, Any]) -> dict[str, tuple[str, int, int, str]]:
    """Root's own copy of each device the machine is given, in its folder (never the NAS's own
    node), owned and moded as chosen inside the machine: {path: (kind, major, minor, copy)}. A
    device that is not here now is left out (the machine starts without it)."""
    where = os.path.join(folder, "devices")
    if os.path.lexists(where):
        shutil.rmtree(where)
    devices = lxc_options.options_of(rec["spec"])["devices"]
    if not devices:
        return {}
    os.mkdir(where, 0o711)
    first = first_id(rec)
    out: dict[str, tuple[str, int, int, str]] = {}
    for i, dev in enumerate(devices):
        real = os.path.realpath(dev["path"])
        try:
            st = os.stat(real)
        except OSError:
            logger.warning(
                "[Light machines] %s is not here now: %s starts without it", dev["path"], rec["spec"]["name"]
            )
            continue
        if not real.startswith("/dev/") or not stat.S_ISCHR(st.st_mode):
            raise Refused(f"{dev['path']} is not a character device.")
        copy = os.path.join(where, str(i))
        os.mknod(copy, stat.S_IFCHR | dev["mode"], st.st_rdev)
        os.chown(copy, first + dev["uid"], first + dev["gid"])
        os.chmod(copy, dev["mode"])
        out[dev["path"]] = ("c", os.major(st.st_rdev), os.minor(st.st_rdev), copy)
    return out


def write_seccomp(folder: str, spec: dict[str, Any], common: str | None = None) -> str:
    """The machine's seccomp list when keyctl is off ('' when it is on: LXC's own list)."""
    from backend.fsutil import atomic_write_text

    path = os.path.join(folder, "seccomp")
    if lxc_options.options_of(spec)["keyctl"]:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
        return ""
    try:
        with open(common or SEC_COMMON, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        raise Refused("This LXC has no seccomp list, so keyctl can't be turned off.") from None
    atomic_write_text(path, lxc_options.keyctl_blocked(text), 0o644)
    return path
