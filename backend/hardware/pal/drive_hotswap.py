"""Drive hot-swap detection, safe unplug (spin down & kernel detach), and SCSI/SATA bus rescan.

All detection and rescan paths uphold the zero-wake invariant:
- hot_swap_said() and resolve_port_path() read only tiny sysfs files and symlinks (no disk I/O).
- rescan_here() writes "- - -" ONLY to SATA/SAS/AHCI/SCSI storage hosts (never USB/iSCSI) and
  never issues SMART or sector reads to already-present sleeping drives.
- detach_here() re-binds the device name from an OS-sourced /sys/block allowlist, refuses to
  detach the system disk, any mounted filesystem, active swap, active device-mapper/crypt/LVM/
  RAID descendants or sysfs holders, or any active ZFS/Btrfs/mdadm member (failing closed when
  ZFS/Btrfs kernel modules are loaded), and verifies an exact unique serial match.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable
from typing import Any

from backend import door
from backend.config import HOST_SYS, logger
from backend.fsutil import resolve_within
from backend.ignored_errors import ignored

Runner = Callable[[list[str]], tuple[int, str, str]]

# Linux kernel drivers/ata/ahci.h PORT_CMD bits:
#   PORT_CMD_HPCP = (1 << 18) = 0x00040000 (Hot Plug Capable Port)
#   PORT_CMD_ESP  = (1 << 21) = 0x00200000 (External SATA Port)
AHCI_PORT_CMD_HPCP = 1 << 18
AHCI_PORT_CMD_ESP = 1 << 21

# Known SAS HBA and hot-plug SCSI storage drivers whose bays support live drive swaps.
SAS_HBA_DRIVERS = frozenset(
    {
        "mpt3sas",
        "mpt2sas",
        "mptsas",
        "hpsa",
        "smartpqi",
        "megaraid_sas",
        "isci",
        "mvsas",
        "pm80xx",
    }
)

# SCSI host drivers eligible for zero-wake bus rescan (SATA/AHCI/SAS/Virtio-SCSI only; never USB/iSCSI).
RESCAN_SCSI_DRIVERS = SAS_HBA_DRIVERS | frozenset(
    {
        "ahci",
        "ahci_platform",
        "ata_piix",
        "libata",
        "virtio_scsi",
        "pdc_adma",
        "sata_mv",
        "sata_nv",
        "sata_promise",
        "sata_qstor",
        "sata_sil",
        "sata_sil24",
        "sata_sis",
        "sata_svw",
        "sata_sx4",
        "sata_uli",
        "sata_via",
        "sata_vsc",
    }
)

# lsblk descendant types that indicate an active layered holder (LUKS, LVM, dm, multipath, md RAID).
ACTIVE_DESCENDANT_TYPES = frozenset(
    {"crypt", "lvm", "dm", "mpath", "raid0", "raid1", "raid5", "raid6", "raid10", "linear"}
)

SCSI_DISK_RE = re.compile(r"^sd[a-z]+$")
DEV_NAME_RE = re.compile(r"^[a-z][a-z0-9]{0,15}$")
SERIAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,63}$")
HOST_PART_RE = re.compile(r"^host\d+$")

ZFS_INACTIVE_STATES = frozenset({"OFFLINE", "REMOVED", "UNAVAIL"})


class HotswapError(ValueError):
    """Why a drive detach or rescan was refused; `key` is a stable machine code."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key
        self.reason = message


def _sys_root(sys_root: str | None = None) -> str:
    if sys_root is not None:
        return sys_root
    return HOST_SYS if os.path.exists(HOST_SYS) else "/sys"


def _read_sysfs(path: str, allowed_root: str | None = None) -> str:
    target = resolve_within(path, allowed_root) if allowed_root else path
    if not target:
        return ""
    try:
        with open(target, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _scsi_host_dir(block_real: str, base: str) -> str | None:
    """Finds /sys/class/scsi_host/hostN (or the hostN dir in block_real) for a SCSI/SATA block device."""
    parts = block_real.split(os.sep)
    for idx in range(len(parts) - 1, -1, -1):
        part = parts[idx]
        if HOST_PART_RE.match(part):
            class_dir = os.path.join(base, "class", "scsi_host", part)
            if os.path.isdir(class_dir):
                return class_dir
            in_tree = os.sep.join(parts[: idx + 1])
            if os.path.isdir(in_tree):
                return in_tree
    return None


def _host_driver_name(host_dir: str, allowed_root: str | None = None) -> str:
    """Reads the SCSI host driver name from proc_name (or device/driver symlink fallback)."""
    proc = _read_sysfs(os.path.join(host_dir, "proc_name"), allowed_root).lower()
    if proc and proc != "(null)":
        return proc
    for rel in ("device/driver", "../driver"):
        drv_link = os.path.join(host_dir, rel)
        if os.path.exists(drv_link):
            try:
                return os.path.basename(os.path.realpath(drv_link)).lower()
            except OSError:
                ignored("backend.hardware.pal.drive_hotswap._host_driver_name")
    return ""


def _has_enclosure_or_sas(dev_dir: str, base: str) -> bool:
    """True when a SCSI device sits in a SES enclosure slot or on a SAS transport."""
    if not os.path.isdir(dev_dir):
        return False
    try:
        for entry in os.listdir(dev_dir):
            if entry.startswith("enclosure_device:"):
                return True
    except OSError:
        ignored("backend.hardware.pal.drive_hotswap._has_enclosure_or_sas")
    path = os.path.realpath(dev_dir)
    while path.startswith(base + os.sep) and path != base:
        if os.path.isdir(os.path.join(path, "sas_device")) or os.path.isdir(os.path.join(path, "sas_phy")):
            return True
        path = os.path.dirname(path)
    return False


def _lookup_block_name(name: str, root: str, pattern: re.Pattern[str]) -> str | None:
    """Re-binds a block device name from /sys/block directory entries (OS-sourced allowlist)."""
    if not name or not pattern.match(name):
        return None
    block_dir = os.path.join(root, "block")
    try:
        allowed = {entry: entry for entry in os.listdir(block_dir) if pattern.match(entry)}
    except OSError:
        return None
    return allowed.get(name)


def hot_swap_said(name: str, sys_root: str | None = None) -> bool | None:
    """Whether the host says this drive's port supports live hot-swap.

    Checks zero-wake sysfs signals in order:
    1. Explicit sysfs `removable == "removable"` (USB, Thunderbolt, ACPI _RMV, hotplug PCIe).
    2. SES enclosure bay link (`enclosure_device:*`) or SAS transport (`sas_device`/`sas_phy`).
    3. SATA AHCI `ahci_port_cmd` bit 18 (`HPCP`) or bit 21 (`ESP`); AHCI without either -> False.
    4. Known SAS HBA or Virtio-SCSI host driver (`proc_name`).
    5. Fallback to `"fixed"` -> False, or None when unknown (never guesses).
    """
    root = _sys_root(sys_root)
    safe_name = _lookup_block_name(name, root, DEV_NAME_RE)
    if not safe_name:
        return None
    base = os.path.realpath(root)
    block_link = os.path.join(root, "block", safe_name)
    block_real = resolve_within(block_link, base)
    if not block_real or block_real == base:
        return None

    said: bool | None = None
    path = block_real
    while path.startswith(base + os.sep) and path != base:
        word = _read_sysfs(os.path.join(path, "removable"), base)
        if word == "removable":
            return True
        if word == "fixed":
            said = False
        path = os.path.dirname(path)

    dev_dir = os.path.join(block_link, "device")
    if _has_enclosure_or_sas(dev_dir, base):
        return True

    host_dir = _scsi_host_dir(block_real, base)
    if host_dir:
        raw_cmd = _read_sysfs(os.path.join(host_dir, "ahci_port_cmd"), base)
        if raw_cmd:
            try:
                cmd = int(raw_cmd, 16)
            except ValueError:
                cmd = None
            if cmd is not None:
                if cmd & (AHCI_PORT_CMD_HPCP | AHCI_PORT_CMD_ESP):
                    return True
                said = False
        drv = _host_driver_name(host_dir, base)
        if drv in SAS_HBA_DRIVERS or drv == "virtio_scsi":
            return True

    return said


def resolve_port_path(dev_name: str, sys_root: str | None = None) -> str | None:
    """Stable physical port or SES enclosure slot identifier for bay-slot continuity (zero-wake)."""
    from backend.hardware.hal import DiskDiscoveryHAL

    return DiskDiscoveryHAL.resolve_port_path(dev_name, sys_root=_sys_root(sys_root))


def _default_run(cmd: list[str]) -> tuple[int, str, str]:
    from backend.hardware import usb_mount

    return usb_mount.run(cmd)


def _is_rescan_driver(driver: str) -> bool:
    d = driver.strip().lower()
    if not d or d in ("usb-storage", "uas", "iscsi_tcp", "ib_iser", "qla4xxx", "srp"):
        return False
    return d in RESCAN_SCSI_DRIVERS or d.startswith("sata_")


def _block_devices(sys_root: str) -> set[str]:
    block_dir = os.path.join(sys_root, "block")
    try:
        return {
            n
            for n in os.listdir(block_dir)
            if re.match(r"^(sd[a-z]+|nvme\d+n\d+|vd[a-z]+|mmcblk\d+)$", n)
            and not n.startswith(("mmcblk0boot", "mmcblk0rpmb", "mmcblk1boot", "mmcblk1rpmb"))
        }
    except OSError:
        return set()


def _write_sysfs_safe(path: str, allowed_root: str, payload: bytes) -> None:
    """Writes to a sysfs control file after canonicalizing inside allowed_root via resolve_within."""
    parent_real = resolve_within(os.path.dirname(path), allowed_root)
    if not parent_real:
        raise HotswapError("unsafe_sysfs_path", f"Refused sysfs write outside {os.path.realpath(allowed_root)}.")
    target = resolve_within(os.path.join(parent_real, os.path.basename(path)), allowed_root)
    if not target:
        raise HotswapError("unsafe_sysfs_path", f"Refused sysfs write outside {os.path.realpath(allowed_root)}.")
    flags = os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags)
    try:
        os.write(fd, payload)
    finally:
        os.close(fd)


def _collect_tree_devices(node: dict[str, Any]) -> tuple[set[str], set[str], list[str], set[str]]:
    """Returns (kernel_names, device_paths, mountpoints, descendant_types) for a disk and all children."""
    names: set[str] = set()
    paths: set[str] = set()
    mounts: list[str] = []
    desc_types: set[str] = set()

    def walk(item: dict[str, Any], is_root: bool) -> None:
        n = str(item.get("name") or "").strip()
        p = str(item.get("path") or "").strip()
        t = str(item.get("type") or "").strip().lower()
        if n:
            names.add(n)
        if p:
            paths.add(p)
            paths.add(os.path.realpath(p))
        if not is_root and t:
            desc_types.add(t)
        for m in item.get("mountpoints") or []:
            if m:
                mounts.append(str(m))
        mp = item.get("mountpoint")
        if mp:
            mounts.append(str(mp))
        for child in item.get("children") or []:
            walk(child, False)

    walk(node, True)
    return names, paths, mounts, desc_types


def _has_sysfs_holders(dev: str, sys_root: str) -> bool:
    """True when /sys/block/<dev>/holders or any partition's holders directory is non-empty."""
    dev_block = resolve_within(os.path.join(sys_root, "block", dev), sys_root)
    if not dev_block or not os.path.isdir(dev_block):
        return False
    check_dirs = [os.path.join(dev_block, "holders")]
    try:
        for entry in os.listdir(dev_block):
            if entry.startswith(dev) and entry[len(dev) :].isdigit():
                check_dirs.append(os.path.join(dev_block, entry, "holders"))
    except OSError:
        ignored("backend.hardware.pal.drive_hotswap._has_sysfs_holders")
    for hdir in check_dirs:
        if os.path.isdir(hdir):
            try:
                if os.listdir(hdir):
                    return True
            except OSError:
                ignored("backend.hardware.pal.drive_hotswap._has_sysfs_holders")
    return False


def _name_matches_disk(candidate: str, dev: str, names: set[str]) -> bool:
    if candidate in names or candidate == dev:
        return True
    return bool(candidate.startswith(dev) and candidate[len(dev) :].isdigit())


def _path_matches_disk(src: str, dev: str, paths: set[str], names: set[str]) -> bool:
    real = os.path.realpath(src)
    return (
        src in paths
        or real in paths
        or _name_matches_disk(os.path.basename(src), dev, names)
        or _name_matches_disk(os.path.basename(real), dev, names)
    )


def _mounted_in_proc(dev: str, paths: set[str], names: set[str], proc_mounts: str) -> bool:
    try:
        with open(proc_mounts, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = line.split()
                if not parts or not parts[0].startswith("/dev/"):
                    continue
                if _path_matches_disk(parts[0], dev, paths, names):
                    return True
    except OSError:
        ignored("backend.hardware.pal.drive_hotswap._mounted_in_proc")
    return False


def _active_in_swaps(dev: str, paths: set[str], names: set[str], proc_swaps: str) -> bool:
    try:
        with open(proc_swaps, encoding="utf-8", errors="replace") as f:
            for idx, line in enumerate(f):
                if idx == 0:
                    continue
                parts = line.split()
                if parts and _path_matches_disk(parts[0], dev, paths, names):
                    return True
    except OSError:
        ignored("backend.hardware.pal.drive_hotswap._active_in_swaps")
    return False


def _active_in_mdstat(dev: str, names: set[str], proc_mdstat: str) -> bool:
    try:
        with open(proc_mdstat, encoding="utf-8", errors="replace") as f:
            for line in f:
                if " : active " not in line:
                    continue
                for token in line.split():
                    member = token.split("[", 1)[0]
                    if _name_matches_disk(member, dev, names):
                        return True
    except OSError:
        ignored("backend.hardware.pal.drive_hotswap._active_in_mdstat")
    return False


def _active_in_zfs(dev: str, paths: set[str], names: set[str], run: Runner, sys_root: str) -> bool:
    code, out, _ = run(["zpool", "status", "-P"])
    if code != 0:
        if os.path.isdir(os.path.join(sys_root, "module", "zfs")):
            raise HotswapError(
                "probe_failed",
                "Could not verify ZFS pool membership while ZFS is loaded; refusing to detach.",
            )
        return False
    if not out:
        return False
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[0].startswith("/dev/"):
            continue
        dev_tok, state = parts[0], parts[1].upper()
        if state in ZFS_INACTIVE_STATES:
            continue
        if _path_matches_disk(dev_tok, dev, paths, names):
            return True
    return False


def _all_mounted_btrfs(run: Runner) -> tuple[set[str], set[str]]:
    """Returns (source_devs, fs_uuids) for EVERY mounted Btrfs filesystem on the host."""
    devs: set[str] = set()
    uuids: set[str] = set()
    code, out, _ = run(["findmnt", "-rno", "UUID,SOURCE", "-t", "btrfs"])
    if code != 0 or not out:
        return devs, uuids
    for line in out.splitlines():
        parts = line.split(None, 1)
        if not parts:
            continue
        if parts[0] and parts[0] != "-":
            uuids.add(parts[0].strip())
        if len(parts) > 1:
            src = parts[1].strip().split("[", 1)[0]
            if src.startswith("/dev/"):
                devs.add(src)
                devs.add(os.path.realpath(src))
    return devs, uuids


def _active_in_btrfs(dev: str, paths: set[str], names: set[str], run: Runner, proc_mounts: str, sys_root: str) -> bool:
    code, out, _ = run(["btrfs", "filesystem", "show"])
    if code != 0:
        if os.path.isdir(os.path.join(sys_root, "module", "btrfs")):
            raise HotswapError(
                "probe_failed",
                "Could not verify Btrfs pool membership while Btrfs is loaded; refusing to detach.",
            )
        return False
    if not out:
        return False
    from backend.hardware.pal import pool_live

    live_devs, live_uuids = pool_live.live_members(run)
    all_btrfs_devs, all_btrfs_uuids = _all_mounted_btrfs(run)
    live_devs = live_devs | all_btrfs_devs
    live_uuids = live_uuids | all_btrfs_uuids
    mounted_btrfs = _mounted_in_proc(dev, paths, names, proc_mounts)
    current_uuid = ""
    current_has_target = False
    current_devs: set[str] = set()

    def flush() -> bool:
        if not current_has_target:
            return False
        if mounted_btrfs or (current_uuid and current_uuid in live_uuids):
            return True
        return bool(current_devs & live_devs)

    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("Label:"):
            if flush():
                return True
            m = re.search(r"uuid:\s*([0-9a-fA-F-]+)", stripped)
            current_uuid = m.group(1) if m else ""
            current_has_target = False
            current_devs = set()
        elif "path /dev/" in stripped:
            m = re.search(r"path\s+(/dev/\S+)", stripped)
            if m:
                p = m.group(1)
                real = os.path.realpath(p)
                current_devs.add(p)
                current_devs.add(real)
                if _path_matches_disk(p, dev, paths, names):
                    current_has_target = True
    return flush()


def _resolve_disk_serial(dev: str, node: dict[str, Any]) -> str:
    serial = str(node.get("serial") or "").strip()
    if serial:
        return serial
    from backend.hardware.hal import DiskDiscoveryHAL

    _, filled = DiskDiscoveryHAL.resolve_identity(dev, node.get("model"), serial)
    return "" if filled == "Unknown" else filled


def _verify_detach_safe(
    safe_dev: str,
    target: dict[str, Any],
    run: Runner,
    root: str,
    proc_mounts: str,
    proc_swaps: str,
    proc_mdstat: str,
) -> None:
    names, paths, lsblk_mounts, desc_types = _collect_tree_devices(target)
    paths.add(f"/dev/{safe_dev}")
    paths.add(os.path.realpath(f"/dev/{safe_dev}"))

    from backend.hardware.pal import pool_live

    if paths & pool_live.system_devices(run):
        raise HotswapError("system_disk", "This is the system disk and cannot be detached.")
    if desc_types & ACTIVE_DESCENDANT_TYPES or _has_sysfs_holders(safe_dev, root):
        raise HotswapError(
            "in_use_holder",
            "Drive has active encryption, LVM, device-mapper, or RAID holders and cannot be detached.",
        )
    if lsblk_mounts or _mounted_in_proc(safe_dev, paths, names, proc_mounts):
        raise HotswapError("mounted", "Drive or one of its partitions is still mounted. Unmount it first.")
    if _active_in_swaps(safe_dev, paths, names, proc_swaps):
        raise HotswapError("swap_active", "Drive is in use as swap space and cannot be detached.")
    if _active_in_zfs(safe_dev, paths, names, run, root):
        raise HotswapError("zfs_active", "Drive is still an active ZFS pool member. Take it out of use first.")
    if _active_in_btrfs(safe_dev, paths, names, run, proc_mounts, root):
        raise HotswapError("btrfs_active", "Drive is still a member of a mounted Btrfs pool.")
    if _active_in_mdstat(safe_dev, names, proc_mdstat):
        raise HotswapError("md_active", "Drive is still a member of an active RAID array. Remove it first.")


def detach_here(
    dev: str,
    serial: str,
    do: Runner | None = None,
    *,
    sys_root: str | None = None,
    proc_mounts: str = "/proc/mounts",
    proc_swaps: str = "/proc/swaps",
    proc_mdstat: str = "/proc/mdstat",
) -> dict[str, Any]:
    """Safely flushes, spins down (HDD), and unregisters a SCSI/SATA drive via sysfs `device/delete`."""
    raw_dev = str(dev or "").strip()
    serial = str(serial or "").strip()
    if not DEV_NAME_RE.match(raw_dev) or not SCSI_DISK_RE.match(raw_dev):
        raise HotswapError(
            "unsupported_device",
            "Only whole SCSI/SATA drives (sd*) can be detached live; NVMe and virtual devices require a shutdown.",
        )
    if not SERIAL_RE.match(serial):
        raise HotswapError("invalid_serial", "A valid drive serial number is required before detaching.")

    run = do or _default_run
    root = _sys_root(sys_root)

    # Re-bind device name from OS-sourced /sys/block allowlist (breaks HTTP path taint for CodeQL)
    safe_dev = _lookup_block_name(raw_dev, root, SCSI_DISK_RE)
    if safe_dev is None:
        raise HotswapError("not_found", f"Drive {raw_dev} is not connected.")

    code, out, _ = run(["lsblk", "-J", "-o", "NAME,PATH,TYPE,SERIAL,MODEL,ROTA,MOUNTPOINTS"])
    if code != 0:
        raise HotswapError("probe_failed", "Could not read block devices to verify the drive.")
    try:
        tree = json.loads(out or "{}").get("blockdevices") or []
    except ValueError as e:
        raise HotswapError("probe_failed", "Block device list could not be parsed.") from e

    target: dict[str, Any] | None = None
    serial_matches: list[str] = []
    for disk in tree:
        if disk.get("type") != "disk":
            continue
        kname = str(disk.get("name") or "").strip()
        disk_serial = _resolve_disk_serial(kname, disk)
        if disk_serial == serial:
            serial_matches.append(kname)
        if kname == safe_dev:
            target = disk

    if target is None:
        raise HotswapError("not_found", f"Drive {safe_dev} is not connected.")
    actual_serial = _resolve_disk_serial(safe_dev, target)
    if actual_serial != serial:
        raise HotswapError(
            "serial_mismatch",
            f"Drive {safe_dev} serial does not match the requested drive; refusing to detach.",
        )
    if len(serial_matches) > 1:
        raise HotswapError(
            "ambiguous_serial",
            "Multiple drives report the same serial number; refusing to detach live.",
        )

    _verify_detach_safe(safe_dev, target, run, root, proc_mounts, proc_swaps, proc_mdstat)

    dev_path = f"/dev/{safe_dev}"
    fcode, _, ferr = run(["blockdev", "--flushbufs", dev_path])
    if fcode != 0:
        logger.warning("[HotSwap] blockdev --flushbufs %s exited %s: %s", dev_path, fcode, ferr.strip())

    rot_txt = _read_sysfs(os.path.join(root, "block", safe_dev, "queue", "rotational"), root)
    is_rot = rot_txt == "1" if rot_txt in ("0", "1") else target.get("rota") in (True, 1, "1")
    spun_down = False
    if is_rot:
        if do is not None or shutil.which("sdparm"):
            scode, _, _ = run(["sdparm", "--command=stop", dev_path])
            if scode == 0:
                spun_down = True
        if not spun_down and (do is not None or shutil.which("hdparm")):
            hcode, _, _ = run(["hdparm", "-Y", dev_path])
            if hcode == 0:
                spun_down = True

    delete_path = os.path.join(root, "block", safe_dev, "device", "delete")
    try:
        _write_sysfs_safe(delete_path, os.path.join(root, "devices"), b"1\n")
    except OSError as e:
        raise HotswapError("detach_failed", f"Kernel refused to detach {safe_dev}: {e}") from e

    from backend.hardware.hal import DiskDiscoveryHAL

    DiskDiscoveryHAL.clear_cache()
    return {"detached": True, "spun_down": spun_down, "dev": safe_dev, "serial": serial}


def detach(dev: str, serial: str, do: Runner | None = None) -> dict[str, Any]:
    """Safe drive detach; routes through the host door where it runs (ADR 0006)."""
    if do is None and door.available():
        try:
            res = door.call("disks.detach", dev=dev, serial=serial)
        except door.DoorError as e:
            key = "invalid_request" if e.kind == "value" else "door_error"
            raise HotswapError(key, str(e)) from e
        from backend.hardware.hal import DiskDiscoveryHAL

        DiskDiscoveryHAL.clear_cache()
        if isinstance(res, dict) and res.get("detached") is False:
            raise HotswapError(
                str(res.get("key") or "detach_failed"),
                str(res.get("error") or "Drive detach refused."),
            )
        return res
    return detach_here(dev, serial, do=do)


def rescan_here(do: Runner | None = None, *, sys_root: str | None = None) -> dict[str, Any]:
    """Zero-wake SCSI/SATA/SAS bus rescan: scans only eligible storage hosts, never USB/iSCSI."""
    run = do or _default_run
    root = _sys_root(sys_root)
    before = _block_devices(root)
    hosts_scanned: list[str] = []

    scsi_host_dir = os.path.join(root, "class", "scsi_host")
    if os.path.isdir(scsi_host_dir):
        for host_name in sorted(os.listdir(scsi_host_dir)):
            if not HOST_PART_RE.match(host_name):
                continue
            host_dir = os.path.join(scsi_host_dir, host_name)
            driver = _host_driver_name(host_dir, root)
            if not _is_rescan_driver(driver):
                continue
            scan_file = os.path.join(host_dir, "scan")
            if not os.path.exists(scan_file):
                continue
            try:
                _write_sysfs_safe(scan_file, root, b"- - -\n")
                hosts_scanned.append(host_name)
            except (OSError, HotswapError) as e:
                logger.debug("[HotSwap] Skipping scan of %s (%s): %s", host_name, driver, e)

    run(["udevadm", "settle", "--timeout=5"])
    after = _block_devices(root)
    added = sorted(after - before)

    from backend.hardware.hal import DiskDiscoveryHAL

    DiskDiscoveryHAL.clear_cache()
    return {"hosts_scanned": hosts_scanned, "added": added}


def rescan(do: Runner | None = None) -> dict[str, Any]:
    """Rescans SATA/SAS/SCSI hosts for newly inserted drives; routes through the host door (ADR 0006)."""
    if do is None and door.available():
        try:
            res = door.call("disks.rescan")
        except door.DoorError as e:
            raise HotswapError("door_error", str(e)) from e
        from backend.hardware.hal import DiskDiscoveryHAL

        DiskDiscoveryHAL.clear_cache()
        if isinstance(res, dict) and res.get("ok") is False:
            raise HotswapError(
                str(res.get("key") or "rescan_failed"),
                str(res.get("error") or "Drive rescan failed."),
            )
        return res
    return rescan_here(do=do)
