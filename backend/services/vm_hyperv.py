"""Windows speed settings: the Hyper-V enlightenments a Windows machine's processor shows it.

Without them Windows runs on a plain `-cpu host`: it spins on locks, reads its clock through
emulated timers and idles hot. With them it uses the paravirtual clock, timers, APIC and TLB
flushes Hyper-V offers, as Proxmox and Unraid give Windows machines by default.

The set (QEMU's own names; QEMU 10.0 in Debian 13 knows all of them):
- hv-relaxed, hv-vapic, hv-spinlocks=0x1fff, hv-time: any KVM.
- hv-vpindex, hv-runtime, hv-synic, hv-stimer: KVM by Linux 4.13.
- hv-frequencies (4.14), hv-tlbflush (4.18), hv-ipi (4.20).
QEMU refuses to start a machine with a flag its KVM lacks, so a host kernel older than 5.0 (a
Companion on an old NAS system) gets only the first four.

Left out on purpose: hv-evmcs (Intel only, and only for Hyper-V nested inside the guest),
hv-reenlightenment (a live move needs a fixed TSC frequency), hv-passthrough (copies whatever the
host has, so a saved machine may not load elsewhere), hv-reset and hv-vendor-id (current NVIDIA
drivers no longer need a vendor id to work in a machine). Nothing here depends on the processor's
maker, so Intel and AMD machines get the same argv.

Every flag in the set is saved with a machine's memory (live snapshots, the save at a NAS shutdown)
and loads back on the same QEMU: the SynIC, its timers, the VP index and runtime are in QEMU's saved
state. A change of the setting changes the processor the guest sees, so it is one of the machine's
hardware fields (api/vms._HARDWARE): a memory restore waiting for the next start is dropped then.

The setting is the machine's own `windows_speed`: on for new Windows machines, missing (off) on
machines made before, which keep the processor they were installed with until someone turns it on.
"""

from __future__ import annotations

import os
import re
from typing import Any

BASE = ("hv-relaxed", "hv-vapic", "hv-spinlocks=0x1fff", "hv-time")  # gitleaks:allow (QEMU flag names)
NEWER = ("hv-vpindex", "hv-runtime", "hv-synic", "hv-stimer", "hv-frequencies", "hv-tlbflush", "hv-ipi")
NEWER_FROM = (5, 0)  # every flag in NEWER is in KVM from Linux 4.20; 5.0 is the first release after


def kernel_version(release: str | None = None) -> tuple[int, int]:
    """(major, minor) of the host's kernel; (0, 0) when it cannot be read. A Companion container
    reports the host's kernel here, which is the one KVM runs in."""
    raw = release if release is not None else os.uname().release
    m = re.match(r"(\d+)\.(\d+)", raw or "")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def flags(release: str | None = None) -> list[str]:
    """The enlightenments this host's KVM can give."""
    return [*BASE, *NEWER] if kernel_version(release) >= NEWER_FROM else list(BASE)


def wanted(target_vm: dict[str, Any]) -> bool:
    """A Windows machine with its speed settings on."""
    return target_vm.get("os_family") == "windows" and bool(target_vm.get("windows_speed"))


def cpu_args(target_vm: dict[str, Any], has_kvm: bool, release: str | None = None) -> list[str]:
    """The accelerator and processor options for QEMU. Emulated (no KVM): qemu64 and no
    enlightenments, which need KVM."""
    if not has_kvm:
        return ["-accel", "tcg", "-cpu", "qemu64"]
    cpu = ",".join(["host", *flags(release)]) if wanted(target_vm) else "host"
    return ["-enable-kvm", "-cpu", cpu]


def default_for_new(os_family: str | None, sent: bool | None) -> bool:
    """A new machine's setting: what the request sent, else on for Windows."""
    return bool(sent) if sent is not None else os_family == "windows"
