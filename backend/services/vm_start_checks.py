"""Why a machine may not start now: one set of checks for every start, the VM page's Start, the
automatic start with the NAS and the shared start order (ADR 0012). The automatic starts had their
own, shorter copy: a USB or PCI device another running machine held was not looked at, and memory
was counted against what running machines were given instead of what is really free, so a machine
could start at boot that the page's Start refuses."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.services import vm_clone, vm_devices, vm_host, vm_store

SRV = "srv."  # the server texts' key prefix in the locale files


def start_problem(vm: dict[str, Any], vms: list[dict[str, Any]], alive: Callable[[str], bool]) -> dict[str, Any] | None:
    """None when the machine may start, else {"slug", "text", "text_key", "params"}: its disks are
    still being copied, its main disk file is not in the format it reads it as, a device it is given
    is in use by another running machine, or there is not enough free memory or disk space. `text`
    is the English sentence; `text_key` and `params` word it in the reader's language ("" when the
    sentence has no key of its own)."""
    if vm_clone.still_copying(vm):
        return {
            "slug": "vm_still_copying",
            "text": "Its disks are still being copied. It can start when the job is done.",
            "text_key": SRV + "vmx_still_copying",
            "params": {},
        }
    wrong = _disk_format_problem(vm)
    if wrong:
        return {"slug": "vm_disk_format", "text": wrong, "text_key": "", "params": {}}
    held = vm_devices.conflict(vm, vms, alive)
    if held:
        return {"slug": "vm_device_in_use", **held}
    total = vm_host._get_host_memory_bytes()
    others = [v for v in vms if v.get("id") != vm.get("id")]
    why = vm_host.start_refusal(vm, vms, total, vm_host.disk_free_bytes(), vm_host.real_available_bytes(others, total))
    if why:
        return {"slug": "vm_start_refused", "text": why, "text_key": "", "params": {}}
    return None


def _disk_format_problem(vm: dict[str, Any]) -> str | None:
    """The main disk file is in another format than the machine reads it as (a qcow2 file read as
    raw). Only a disk inside the VM or storage folders is read; the start refuses any other."""
    try:
        path = vm.get("disk_path") or vm_store.vm_file(vm.get("id"), "disk.qcow2")
    except ValueError:
        return None
    if not vm_store._confined(path, vm_store._vm_disk_roots(), "file"):
        return None
    return vm_store.disk_format_problem(vm, path)
