"""PCIe and USB hardware inventory explorer across Companion and Kiboto OS.

Enumerates attached PCIe devices (GPUs, NVMe controllers, HBAs, NICs, USB controllers)
and USB peripherals (UPS, Zigbee/Z-Wave sticks, Coral TPUs, storage adapters) using
`lspci -mm` / `lsusb` when available, enriched with kernel driver and IOMMU group from
sysfs, with pure-sysfs fallback when CLI utilities are absent inside a container.
"""

import os
import re
import shlex
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.config import HOST_SYS
from backend.fsutil import resolve_within

Run = Callable[[list[str]], tuple[int, str, str]]

_LSUSB_RE = re.compile(r"^Bus\s+(\d+)\s+Device\s+(\d+):\s+ID\s+([0-9a-fA-F]{4}:[0-9a-fA-F]{4})\s*(.*)$")


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def _sysfs_pci_meta(sys_roots: tuple[str, ...]) -> dict[str, dict[str, str]]:
    """Reads kernel driver & IOMMU group for each PCI slot from sysfs."""
    for base in sys_roots:
        sys_root = os.path.realpath(base)
        pci_root = os.path.join(sys_root, "bus", "pci", "devices")
        try:
            entries = sorted(os.listdir(pci_root))
        except OSError:
            continue
        meta: dict[str, dict[str, str]] = {}
        for slot in entries:
            dev_dir = resolve_within(os.path.join(pci_root, slot), sys_root)
            if not dev_dir or not dev_dir.startswith(sys_root.rstrip(os.sep) + os.sep):
                continue
            drv_link = os.path.join(dev_dir, "driver")
            driver = os.path.basename(os.path.realpath(drv_link)) if os.path.islink(drv_link) else ""
            iommu_link = os.path.join(dev_dir, "iommu_group")
            iommu = os.path.basename(os.path.realpath(iommu_link)) if os.path.islink(iommu_link) else ""
            vendor = _read_text(os.path.join(dev_dir, "vendor")).removeprefix("0x")
            device = _read_text(os.path.join(dev_dir, "device")).removeprefix("0x")
            short_slot = slot[5:] if slot.startswith("0000:") else slot
            info = {
                "slot": slot,
                "driver": driver,
                "iommu_group": iommu,
                "pci_id": f"{vendor}:{device}" if vendor and device else "",
            }
            meta[slot] = info
            meta[short_slot] = info
        return meta
    return {}


def parse_lspci_mm(raw: str, pci_meta: dict[str, dict[str, str]] | None = None) -> list[dict[str, str]]:
    """Parses `lspci -mm` machine-readable output into structured PCIe device rows."""
    meta = pci_meta or {}
    rows: list[dict[str, str]] = []
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            tokens = shlex.split(stripped)
        except ValueError:
            continue
        if len(tokens) < 4:
            continue
        slot, dev_class, vendor, device = tokens[0], tokens[1], tokens[2], tokens[3]
        extra = meta.get(slot) or meta.get(f"0000:{slot}") or {}
        rows.append(
            {
                "slot": slot,
                "device_class": dev_class,
                "vendor": vendor,
                "device": device,
                "driver": extra.get("driver", ""),
                "iommu_group": extra.get("iommu_group", ""),
            }
        )
    return rows


def parse_lsusb(raw: str) -> list[dict[str, str]]:
    """Parses `lsusb` output into structured USB device rows."""
    rows: list[dict[str, str]] = []
    for line in (raw or "").splitlines():
        m = _LSUSB_RE.match(line.strip())
        if not m:
            continue
        rows.append(
            {
                "bus": m.group(1),
                "device": m.group(2),
                "usb_id": m.group(3).lower(),
                "description": m.group(4).strip() or m.group(3).lower(),
            }
        )
    return rows


def _sysfs_usb_fallback(sys_roots: tuple[str, ...]) -> list[dict[str, str]]:
    """Enumerates USB devices directly from sysfs when `lsusb` is unavailable."""
    for base in sys_roots:
        sys_root = os.path.realpath(base)
        usb_root = os.path.join(sys_root, "bus", "usb", "devices")
        try:
            entries = sorted(os.listdir(usb_root))
        except OSError:
            continue
        rows: list[dict[str, str]] = []
        for entry in entries:
            if ":" in entry:
                continue
            dev_dir = resolve_within(os.path.join(usb_root, entry), sys_root)
            if not dev_dir or not dev_dir.startswith(sys_root.rstrip(os.sep) + os.sep):
                continue
            vid = _read_text(os.path.join(dev_dir, "idVendor"))
            pid = _read_text(os.path.join(dev_dir, "idProduct"))
            if not vid or not pid:
                continue
            bus = _read_text(os.path.join(dev_dir, "busnum")).zfill(3)
            dev = _read_text(os.path.join(dev_dir, "devnum")).zfill(3)
            mfg = _read_text(os.path.join(dev_dir, "manufacturer"))
            prod = _read_text(os.path.join(dev_dir, "product"))
            desc = " ".join(p for p in (mfg, prod) if p) or f"{vid}:{pid}"
            rows.append({"bus": bus, "device": dev, "usb_id": f"{vid}:{pid}".lower(), "description": desc})
        return rows
    return []


def _sysfs_pci_fallback(pci_meta: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    seen: set[str] = set()
    rows: list[dict[str, str]] = []
    for info in pci_meta.values():
        slot = info["slot"]
        if slot in seen:
            continue
        seen.add(slot)
        rows.append(
            {
                "slot": slot,
                "device_class": "PCI device",
                "vendor": "",
                "device": info.get("pci_id", slot),
                "driver": info.get("driver", ""),
                "iommu_group": info.get("iommu_group", ""),
            }
        )
    rows.sort(key=lambda r: r["slot"])
    return rows


def collect(do: Run | None = None, sys_roots: tuple[str, ...] | None = None) -> dict[str, Any]:
    """Collects attached PCIe and USB hardware inventory with driver & IOMMU metadata."""
    roots = sys_roots or (HOST_SYS, "/sys")
    do = do or machine_key.run
    pci_meta = _sysfs_pci_meta(roots)

    code_pci, out_pci, _ = do(["lspci", "-mm"])
    pci_devices = (
        parse_lspci_mm(out_pci, pci_meta) if code_pci == 0 and out_pci.strip() else _sysfs_pci_fallback(pci_meta)
    )

    code_usb, out_usb, _ = do(["lsusb"])
    usb_devices = parse_lsusb(out_usb) if code_usb == 0 and out_usb.strip() else _sysfs_usb_fallback(roots)

    return {
        "pci_count": len(pci_devices),
        "usb_count": len(usb_devices),
        "pci_devices": pci_devices,
        "usb_devices": usb_devices,
    }
