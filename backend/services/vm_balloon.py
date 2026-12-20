"""Memory give-back (vmballoon-1): an idle machine hands the memory it does not use back to the NAS,
where the ZFS cache (ARC) and the NAS's own work can use it.

A machine with the setting on gets a virtio balloon device with free-page reporting: the guest's
balloon driver tells QEMU which pages it freed, and QEMU gives them back to the host, so the QEMU
process's resident memory shrinks while the guest keeps its full size. Nothing is inflated and no
target is set; deflate-on-oom lets the guest take pages back first if it ever runs short. Linux has
the driver built in; Windows needs the Balloon driver and service from the virtio-win guest tools.

New machines get it on; machines made before keep what they had (their record has no such field,
which reads as off) until someone turns it on. A machine with a PCI device passed through never
gets the device: VFIO pins all of the guest's memory, so nothing could be given back.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from typing import Any

FIELD = "memory_give_back"
MIN_QEMU = (5, 1)  # free-page-reporting on virtio-balloon
DEVICE = "virtio-balloon-pci,id=balloon0,free-page-reporting=on,deflate-on-oom=on"
ALIVE = ("running", "paused")
REFUSED_WITH_PCI = (
    "A machine with a PCI device passed through can't give memory back to the NAS: "
    "the device needs all of the machine's memory held in place."
)


def has_pci(vm: dict[str, Any]) -> bool:
    """The machine has a PCI device passed through (its memory is pinned then)."""
    return any(isinstance(d, dict) and d.get("slot") for d in vm.get("pci_passthrough") or [])


def wanted(vm: dict[str, Any]) -> bool:
    """The setting is on and nothing stops it."""
    return bool(vm.get(FIELD)) and not has_pci(vm)


def for_new(asked: bool | None, pci: Any) -> bool:
    """The setting for a new machine: on unless asked off, or a PCI device is passed through.
    ValueError when it is asked on together with a PCI device."""
    blocked = has_pci({"pci_passthrough": pci})
    if asked and blocked:
        raise ValueError(REFUSED_WITH_PCI)
    return not blocked if asked is None else bool(asked)


def supported(qemu_bin: str = "") -> bool:
    """This NAS's QEMU knows free-page reporting (QEMU 5.1 and newer; Debian 13 has 10.0)."""
    from backend.services import vm_virtiofs  # its QEMU version, asked once per path

    version = vm_virtiofs.qemu_version(qemu_bin or shutil.which("qemu-system-x86_64") or "/usr/bin/qemu-system-x86_64")
    return version is not None and version >= MIN_QEMU


def qemu_args(vm: dict[str, Any], qemu_bin: str) -> list[str]:
    """The balloon device for a machine that gives memory back, or nothing. It goes after every
    other device, so turning it on moves no other device to a new PCI slot inside the guest."""
    if not wanted(vm) or not supported(qemu_bin):
        return []
    return ["-device", DEVICE]


def given_back_bytes(vms: list[dict[str, Any]], rss_of: Callable[[dict[str, Any]], int]) -> int:
    """What running machines that give memory back hold less than their size: the part the NAS has
    back now. rss_of gives a machine's QEMU resident memory (0 when it can't be read: counted as
    nothing given back, never as all of it)."""
    total = 0
    for vm in vms:
        if vm.get("state") not in ALIVE or not wanted(vm):
            continue
        rss = int(rss_of(vm) or 0)
        if rss > 0:
            total += max(0, int(float(vm.get("ram_gb") or 0) * 1024**3) - rss)
    return total
