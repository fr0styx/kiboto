"""Looking into pools that are not in use, without changing them.

After the system disk was replaced the pools are all there, but the new system knows none of
them, and what it needs to know is on them (services/pool_copy.py keeps a copy of the settings on
every pool). So each candidate is opened read-only at a folder of its own under PROBE_ROOT, looked
at, and closed again: a ZFS pool is imported read-only without mounting its datasets, and only its
root dataset is mounted; a btrfs or ext4 file system is mounted read-only without replaying its
journal. Nothing is written to any of them, and none stays open.

`run` is the storage command runner: (code, out, err)."""

import json
import os
import re
import shutil
from collections.abc import Callable
from typing import Any

from backend.config import logger

PROBE_ROOT = "/run/kiboto/probe"
READ_ONLY = {
    "ext4": "ro,noload,nosuid,nodev,noexec",
    "btrfs": "ro,rescue=nologreplay,nosuid,nodev,noexec",
    "xfs": "ro,norecovery,nosuid,nodev,noexec",
}
_ZFS_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,254}$")
_UUID = re.compile(r"^[0-9A-Fa-f-]{8,40}$")
Runner = Callable[..., tuple[int, str, str]]
PROBE_MAPPER = "kb-probe-{}"


def zfs_missing(code: int, err: str) -> bool:
    """What `zpool` answered says this machine has no working ZFS (ADR 0027: ZFS is added when it is
    first needed): the program is not there, or its module is not loaded."""
    return code == 127 or "ZFS modules" in (err or "")


def zfs_members(run: Runner) -> list[dict[str, Any]]:
    """ZFS pools on the drives, seen by the type the drives' own headers say (blkid's zfs_member, as
    lsblk reads it), without ZFS on this machine: {kind, name, id, needs_zfs}. Nothing is opened, so
    they can only be offered: ZFS is added first, then they are imported or looked into."""
    code, out, _ = run(["lsblk", "-J", "-o", "PATH,FSTYPE,UUID,LABEL"])
    try:
        nodes = _walk((json.loads(out) if code == 0 else {}).get("blockdevices") or [])
    except ValueError:
        return []
    found: dict[str, dict[str, Any]] = {}
    for node in nodes:
        guid = str(node.get("uuid") or "")
        if node.get("fstype") != "zfs_member" or not guid.isdigit() or len(guid) > 24 or guid in found:
            continue  # the drives of one pool count once, by the pool's id
        label = str(node.get("label") or "")
        found[guid] = {
            "kind": "zfs",
            "name": label if _ZFS_NAME.match(label) else guid[:8],
            "id": guid,
            "needs_zfs": True,
        }
    return list(found.values())


def _zfs_candidates(run: Runner) -> list[dict[str, Any]]:
    code, out, err = run(["zpool", "import"])
    if code != 0 and zfs_missing(code, err):
        return zfs_members(run)
    found: list[dict[str, Any]] = []
    name = ""
    for line in (out if code == 0 else "").splitlines():
        text = line.strip()
        if text.startswith("pool:"):
            name = text.split(":", 1)[1].strip()
        elif text.startswith("id:") and name:
            guid = text.split(":", 1)[1].strip()
            if _ZFS_NAME.match(name) and guid.isdigit():
                found.append({"kind": "zfs", "name": name, "id": guid})
            name = ""
    return found


def _walk(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for node in nodes or []:
        out.append(node)
        out += _walk(node.get("children") or [])
    return out


def _fs_candidates(run: Runner) -> list[dict[str, Any]]:
    """btrfs, ext4, and xfs file systems that are mounted nowhere; the drives of one btrfs pool count once."""
    code, out, _ = run(["lsblk", "-J", "-o", "PATH,FSTYPE,UUID,LABEL,MOUNTPOINTS"])
    try:
        nodes = _walk((json.loads(out) if code == 0 else {}).get("blockdevices") or [])
    except ValueError:
        return []
    found: dict[str, dict[str, Any]] = {}
    in_use = {n.get("uuid") for n in nodes if any(n.get("mountpoints") or [])}
    for node in nodes:
        kind, uuid = node.get("fstype"), str(node.get("uuid") or "")
        if kind in READ_ONLY and _UUID.match(uuid) and uuid not in in_use and uuid not in found:
            found[uuid] = {"kind": kind, "name": str(node.get("label") or "")[:64] or uuid[:8], "id": uuid}
    return list(found.values())


def foreign_filesystems(run: Runner) -> list[dict[str, Any]]:
    """Unmounted foreign btrfs, ext4, xfs, and assembled mdadm filesystems off the system disk.
    Multi-device btrfs pools and assembled mdadm arrays appearing under multiple member disks are
    grouped once by filesystem UUID, carrying every member block device path."""
    from backend.hardware.pal import pool_live

    code, out, _ = run(["lsblk", "-J", "-o", "PATH,FSTYPE,UUID,LABEL,MOUNTPOINTS,TYPE"])
    try:
        nodes = _walk((json.loads(out) if code == 0 else {}).get("blockdevices") or [])
    except ValueError:
        return []
    if not nodes:
        return []
    sys_uuids = pool_live.system_uuids(run)
    sys_devs = pool_live.system_devices(run)
    in_use = {str(n.get("uuid") or "") for n in nodes if any(n.get("mountpoints") or [])}
    grouped: dict[str, dict[str, Any]] = {}
    for node in nodes:
        kind = str(node.get("fstype") or "")
        uuid = str(node.get("uuid") or "")
        path = str(node.get("path") or "")
        if kind not in READ_ONLY or not _UUID.match(uuid):
            continue
        if uuid in in_use or uuid in sys_uuids:
            continue
        if path and os.path.realpath(path) in sys_devs:
            continue
        ntype = str(node.get("type") or "").lower()
        is_md = ntype.startswith("raid") or path.startswith("/dev/md")
        entry = grouped.get(uuid)
        if entry is None:
            label = str(node.get("label") or "").strip()[:64]
            entry = {
                "uuid": uuid,
                "fs_type": kind,
                "label": label,
                "disks": [],
                "foreign": True,
                "md_array": is_md,
            }
            grouped[uuid] = entry
        elif is_md:
            entry["md_array"] = True
        if path and path not in entry["disks"]:
            entry["disks"].append(path)
    return list(grouped.values())


def candidates(run: Runner) -> list[dict[str, Any]]:
    """Every pool or file system here that this system is not using: {kind, name, id}."""
    return _zfs_candidates(run) + _fs_candidates(run)


def open_locked_drives(run: Runner, recovery_key: str) -> list[str]:
    """Encrypted (LUKS) drives that nothing has opened, whose key box (A1) the machine's recovery
    key opens: opened read-only as kb-probe-<n>, so the file systems on them become candidates.
    Returns the names opened, for close_drives."""
    from backend.hardware.pal import pool_keybox

    # one left open by a look that was cut short (the door stopped): closed first, or every later
    # look and that pool's own unlock find the drive busy
    try:
        stale = [n for n in os.listdir("/dev/mapper") if n.startswith(PROBE_MAPPER.format(""))]
    except OSError:
        stale = []
    close_drives(stale, run)
    code, out, _ = run(["lsblk", "-J", "-o", "PATH,FSTYPE"])
    try:
        nodes = _walk((json.loads(out) if code == 0 else {}).get("blockdevices") or [])
    except ValueError:
        return []
    opened: list[str] = []
    for node in nodes:
        if node.get("fstype") != "crypto_LUKS" or node.get("children"):
            continue
        key = pool_keybox.open_box(pool_keybox.luks_read(str(node.get("path") or ""), run), recovery_key)
        if not key:
            continue
        name = PROBE_MAPPER.format(len(opened))
        if run(["cryptsetup", "open", "--readonly", "--key-file=-", str(node["path"]), name], feed=key)[0] == 0:
            opened.append(name)
    return opened


def close_drives(names: list[str], run: Runner) -> None:
    for name in names:
        if run(["cryptsetup", "close", name])[0] != 0:
            logger.warning("[Probe] %s stayed open after looking", name)


def look_into(found: dict[str, Any], run: Runner, read: Callable[[str], Any], recovery_key: str = "") -> Any:
    """Opens one candidate read-only, hands its root folder to `read`, and closes it again.
    Returns what `read` returned; None when it could not be opened. With the machine's recovery
    key, a locked encrypted ZFS pool is opened by its key box (A1). A ZFS pool seen while this
    machine has no ZFS yet (needs_zfs) is not opened: ZFS is added first."""
    if found.get("needs_zfs"):
        return None
    spot = os.path.join(PROBE_ROOT, re.sub(r"[^A-Za-z0-9]", "", str(found["id"]))[:40] or "x")
    os.makedirs(spot, mode=0o700, exist_ok=True)
    try:
        if found["kind"] == "zfs":
            return _look_into_zfs(found, spot, run, read, recovery_key)
        return _look_into_fs(found, spot, run, read)
    finally:
        shutil.rmtree(spot, ignore_errors=True)  # an empty folder by now: everything below was closed


def _under(spot: str, where: str) -> str:
    """The root dataset's folder. Imported with -R, ZFS already gives its mountpoint under spot
    (spot/mnt/storage/tank); joining spot again pointed at a folder that is not there, so a ZFS
    pool's settings copy was never found."""
    if where == spot or where.startswith(spot.rstrip("/") + "/"):
        return where
    return os.path.join(spot, where.lstrip("/"))


def _load_key_by_box(name: str, run: Runner, recovery_key: str) -> None:
    """A locked encrypted ZFS pool's key, from its box opened by the machine's recovery key (A1)."""
    from backend.hardware.pal import pool_keybox

    code, status, _ = run(["zfs", "get", "-H", "-o", "value", "keystatus", name])
    if code != 0 or status.strip() != "unavailable":
        return
    key = pool_keybox.open_box(pool_keybox.zfs_read(name, run), recovery_key)
    if key and run(["zfs", "load-key", name], feed=key + "\n")[0] != 0:
        logger.info("[Probe] The key box of %s did not open it", name)


def _look_into_zfs(
    found: dict[str, Any], spot: str, run: Runner, read: Callable[[str], Any], recovery_key: str = ""
) -> Any:
    name = found["name"]
    # -f: the system that used it last is the one that is gone. Read-only, so forcing changes nothing on it.
    code, _, err = run(
        ["zpool", "import", "-f", "-N", "-o", "readonly=on", "-o", "cachefile=none", "-R", spot, found["id"]]
    )
    if code != 0:
        logger.info("[Probe] The ZFS pool %s could not be opened to look into: %s", name, err)
        return None
    try:
        if recovery_key:
            _load_key_by_box(name, run, recovery_key)
        code, where, _ = run(["zfs", "get", "-H", "-o", "value", "mountpoint", name])
        if code != 0 or not where.startswith("/") or run(["zfs", "mount", name])[0] != 0:
            return None
        return read(_under(spot, where.strip()))
    finally:
        if run(["zpool", "export", name])[0] != 0:
            logger.warning("[Probe] The ZFS pool %s stayed open read-only after looking into it", name)


def _look_into_fs(found: dict[str, Any], spot: str, run: Runner, read: Callable[[str], Any]) -> Any:
    kind = found["kind"]
    if kind == "btrfs":
        run(["btrfs", "device", "scan"])  # all drives of a pool must be known before it mounts
    source = f"UUID={found['id']}"
    code, _, err = run(["mount", "-t", kind, "-o", READ_ONLY[kind], source, spot])
    if code != 0 and kind in ("btrfs", "xfs"):  # older kernel without rescue=/norecovery: plain read-only then
        code, _, err = run(["mount", "-t", kind, "-o", "ro,nosuid,nodev,noexec", source, spot])
    if code != 0:
        logger.info("[Probe] The %s file system %s could not be opened to look into: %s", kind, found["name"], err)
        return None
    try:
        return read(spot)
    finally:
        if run(["umount", spot])[0] != 0:
            run(["umount", "-l", spot])
