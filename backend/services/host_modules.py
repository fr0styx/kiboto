"""Read-only Linux loaded kernel modules & drivers inspector (`/proc/modules`).

Reads `/proc/modules` directly (no subprocesses, never wakes disks) and categorizes loaded
drivers (storage, filesystem, network, GPU/media, virtualization, USB/HID, security) so
administrators can verify ZFS/Btrfs/i915/xe/WireGuard/NIC/HBA kernel modules at a glance.
"""

from __future__ import annotations

import contextlib
from typing import Any

_PROC_MODULES = "/proc/modules"

_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "filesystem",
        (
            "zfs",
            "spl",
            "btrfs",
            "ext4",
            "xfs",
            "nfs",
            "cifs",
            "smb",
            "overlay",
            "fuse",
            "squashfs",
            "vfat",
            "exfat",
            "ntfs",
            "isofs",
        ),
    ),
    (
        "storage",
        (
            "nvme",
            "ahci",
            "libata",
            "sd_mod",
            "sg",
            "mpt3sas",
            "megaraid",
            "md_mod",
            "raid",
            "dm_",
            "scsi",
            "virtio_blk",
            "iscsi",
            "target_core",
        ),
    ),
    (
        "network",
        (
            "e1000",
            "igc",
            "igb",
            "ixgbe",
            "r8169",
            "r8125",
            "tg3",
            "bnx",
            "mlx",
            "virtio_net",
            "wireguard",
            "tun",
            "tap",
            "bridge",
            "bonding",
            "8021q",
            "veth",
            "nf_",
            "nft_",
            "ipt_",
            "xt_",
            "ip_tables",
            "br_netfilter",
        ),
    ),
    ("gpu", ("i915", "xe", "amdgpu", "radeon", "nouveau", "nvidia", "drm", "snd_", "video", "mei")),
    ("virtualization", ("kvm", "vhost", "vfio", "virtio", "xen")),
    ("usb", ("xhci", "ehci", "uhci", "usb", "uas", "hid", "usbhid", "btusb", "bluetooth")),
)


def _categorize_module(name: str) -> str:
    low = name.lower()
    for category, tokens in _CATEGORY_RULES:
        if any(tok in low for tok in tokens):
            return category
    return "kernel"


def parse_proc_modules(raw: str) -> list[dict[str, Any]]:
    """Parses `/proc/modules` lines (`name size refcount deps state addr`)."""
    modules: list[dict[str, Any]] = []
    for raw_line in (raw or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 5:
            continue
        name = parts[0]
        try:
            size_bytes = max(0, int(parts[1]))
            ref_count = max(0, int(parts[2]))
        except ValueError:
            continue
        deps_raw = parts[3]
        used_by = [d for d in deps_raw.split(",") if d and d != "-"]
        state = parts[4]
        modules.append(
            {
                "name": name,
                "size_bytes": size_bytes,
                "ref_count": ref_count,
                "used_by": used_by,
                "state": state,
                "category": _categorize_module(name),
            }
        )
    modules.sort(key=lambda m: (-int(m["size_bytes"]), str(m["name"])))
    return modules


def collect(modules_path: str = _PROC_MODULES) -> dict[str, Any]:
    """Reads loaded kernel modules from `/proc/modules`."""
    raw = ""
    with contextlib.suppress(OSError):
        with open(modules_path, encoding="utf-8", errors="replace") as fh:
            raw = fh.read()
    if not raw:
        return {"available": False, "total_count": 0, "total_bytes": 0, "modules": []}

    modules = parse_proc_modules(raw)
    total_bytes = sum(int(m["size_bytes"]) for m in modules)
    return {
        "available": True,
        "total_count": len(modules),
        "total_bytes": total_bytes,
        "modules": modules,
    }
