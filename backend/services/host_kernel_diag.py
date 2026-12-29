"""Kernel hardware error diagnostics (`dmesg`) and BIOS/UEFI firmware summary.

Reads kernel release, DMI/BIOS/motherboard metadata from sysfs, Secure Boot / UEFI state,
and recent kernel error or warning messages (`dmesg --time-format=iso`) with subsystem
tagging (storage, memory/MCE, USB, network, thermal/PCIe). On Kiboto OS runs `dmesg`
through the host door (`host.kernel_diag`) since `dmesg_restrict=1` requires root. Only what the
kernel wrote itself, without audit records and without secrets (kernel_telemetry.kernels_own).
"""

import os
import platform
from collections.abc import Callable
from typing import Any

from backend import door, machine_key, runtime
from backend.config import HOST_SYS
from backend.fsutil import resolve_within
from backend.hardware.kernel_telemetry import kernels_own

Run = Callable[[list[str]], tuple[int, str, str]]

_SUBSYSTEM_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("storage", ("nvme", "ata", "sata", "scsi", "blk_update", "zfs", "btrfs", "ext4", "i/o error", "ahci", "mdadm")),
    ("memory", ("mce:", "hardware error", "edac", "out of memory", "oom-killer", "ecc", "page allocation failure")),
    ("network", ("eth", "enp", "eno", "igc", "e1000", "r8169", "ixgbe", "link is down", "tx hang", "netdev")),
    ("usb", ("usb ", "xhci", "ehci", "hub ", "device descriptor read")),
    ("thermal", ("thermal", "overheat", "throttl", "acpi", "pcie", "aer:")),
)


def _read_dmi(dmi_dir: str, field: str) -> str:
    base = os.path.realpath(dmi_dir)
    path = resolve_within(os.path.join(base, field), base)
    if not path or not path.startswith(base.rstrip(os.sep) + os.sep):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            val = f.read().strip()
    except OSError:
        return ""
    return "" if val.lower() in ("", "to be filled by o.e.m.", "default string", "not specified") else val


def read_firmware_info(sys_roots: tuple[str, ...] | None = None) -> dict[str, Any]:
    """Reads kernel release, architecture, UEFI presence, and DMI BIOS/board metadata."""
    roots = sys_roots or (HOST_SYS, "/sys")
    dmi_dir = ""
    uefi = False
    for root in roots:
        cand = os.path.join(root, "class", "dmi", "id")
        if os.path.isdir(cand) and not dmi_dir:
            dmi_dir = cand
        if os.path.isdir(os.path.join(root, "firmware", "efi")):
            uefi = True

    return {
        "kernel_release": platform.release(),
        "architecture": platform.machine(),
        "uefi": uefi,
        "bios_vendor": _read_dmi(dmi_dir, "bios_vendor") if dmi_dir else "",
        "bios_version": _read_dmi(dmi_dir, "bios_version") if dmi_dir else "",
        "bios_date": _read_dmi(dmi_dir, "bios_date") if dmi_dir else "",
        "product_name": _read_dmi(dmi_dir, "product_name") if dmi_dir else "",
        "board_name": _read_dmi(dmi_dir, "board_name") if dmi_dir else "",
    }


def classify_message(msg: str) -> str:
    low = (msg or "").lower()
    for tag, needles in _SUBSYSTEM_RULES:
        if any(n in low for n in needles):
            return tag
    return "kernel"


def parse_dmesg_iso(raw: str, limit: int = 80) -> list[dict[str, str]]:
    """Parses `dmesg --time-format=iso` lines newest-first with subsystem classification."""
    cap = max(1, min(200, int(limit)))
    entries: list[dict[str, str]] = []
    for line in (raw or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 1)
        if len(parts) == 2 and ("T" in parts[0] and "-" in parts[0]):
            ts, msg = parts[0], parts[1].strip()
        else:
            ts, msg = "", stripped
        entries.append({"timestamp": ts, "subsystem": classify_message(msg), "message": msg})
    entries.reverse()
    return entries[:cap]


def collect_here(
    include_warnings: bool = False,
    limit: int = 80,
    do: Run | None = None,
    sys_roots: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Collects firmware/kernel metadata and recent dmesg error (or warning) entries."""
    do = do or machine_key.run
    levels = "warn,err,crit,alert,emerg" if include_warnings else "err,crit,alert,emerg"
    code, out, err = do(["dmesg", "--kernel", f"--level={levels}", "--time-format=iso"])
    dmesg_available = code == 0
    entries = parse_dmesg_iso("\n".join(kernels_own(out)), limit=limit) if dmesg_available else []
    dmesg_note = "" if dmesg_available else (err or out or "dmesg restricted or unavailable").strip()
    storage_errors = sum(1 for e in entries if e["subsystem"] == "storage")
    memory_errors = sum(1 for e in entries if e["subsystem"] == "memory")

    return {
        "dmesg_available": dmesg_available,
        "dmesg_note": dmesg_note,
        "include_warnings": bool(include_warnings),
        "entry_count": len(entries),
        "storage_error_count": storage_errors,
        "memory_error_count": memory_errors,
        "entries": entries,
        "firmware": read_firmware_info(sys_roots),
    }


def collect(include_warnings: bool = False, limit: int = 80) -> dict[str, Any]:
    cap = max(1, min(200, int(limit)))
    if runtime.managed_host():
        return door.via("host.kernel_diag", collect_here, include_warnings=bool(include_warnings), limit=cap)
    return collect_here(include_warnings=bool(include_warnings), limit=cap)
