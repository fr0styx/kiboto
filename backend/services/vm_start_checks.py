"""Why a machine may not start now: one set of checks for every start, the VM page's Start, the
automatic start with the NAS and the shared start order (ADR 0012). The automatic starts had their
own, shorter copy: a USB or PCI device another running machine held was not looked at, and memory
was counted against what running machines were given instead of what is really free, so a machine
could start at boot that the page's Start refuses."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.services import vm_clone, vm_devices, vm_host, vm_places, vm_store

SRV = "srv."  # the server texts' key prefix in the locale files


def start_problem(vm: dict[str, Any], vms: list[dict[str, Any]], alive: Callable[[str], bool]) -> dict[str, Any] | None:
    """None when the machine may start, else {"slug", "text", "text_key", "params"}: its folder is
    being moved or restored (asked first: the other checks read files a move is changing), its disks
    are still being copied, its main disk file is not in the format it reads it as, a device it is
    given is in use by another running machine, or there is not enough free memory or disk space.
    `text` is the English sentence; `text_key` and `params` word it in the reader's language (""
    when the sentence has no key of its own). A move or "Free N GB" both holds the machine and
    marks its disks as being copied: said as the latter, which has words in every language."""
    if vm_clone.still_copying(vm):  # reads no file
        return {
            "slug": "vm_still_copying",
            "text": "Its disks are still being copied. It can start when the job is done.",
            "text_key": SRV + "vmx_still_copying",
            "params": {},
        }
    held = held_problem(vm)
    if held:
        return held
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


def held_problem(vm: dict[str, Any]) -> dict[str, Any] | None:
    """The machine is held: its folder is being moved (into a dataset of its own, the machines'
    folder into one, or off the system disk) or restored, or a restore of it was cut off. The
    start then says why (409), never a failed start: asked after the other checks, they read its
    disk mid-move, and the engine's own refusal came back as a server error (500)."""
    vm_id = str(vm.get("id") or "")
    if vm_id in vm_store.MOVING:
        said = vm_store.HELD_SAID.get(vm_id, vm_store.MOVING_SAID)
        return {"slug": "vm_start_refused", "text": said, "text_key": "", "params": {}}
    if vm.get("restore_kept"):
        return {"slug": "vm_start_refused", "text": vm_store.RESTORE_CUT_SAID, "text_key": "", "params": {}}
    return None


def is_held_text(text: str | None) -> bool:
    """A start the engine refused because the machine is held (a move or restore that began after
    the start checks): said as such, not as a failed start."""
    return bool(text) and (
        text in (vm_store.MOVING_SAID, vm_places.TOP_SAID, vm_store.RESTORE_CUT_SAID)
        or text in vm_store.HELD_SAID.values()
    )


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
