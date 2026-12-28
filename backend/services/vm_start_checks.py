"""Why a machine may not start now: one set of checks for every start, the VM page's Start, the
automatic start with the NAS and the shared start order (ADR 0012). The automatic starts had their
own, shorter copy: a USB or PCI device another running machine held was not looked at, and memory
was counted against what running machines were given instead of what is really free, so a machine
could start at boot that the page's Start refuses."""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable
from typing import Any

from backend.services import vm_clone, vm_devices, vm_host, vm_net, vm_places, vm_store, vm_tools

SRV = "srv."  # the server texts' key prefix in the locale files


def start_problem(vm: dict[str, Any], vms: list[dict[str, Any]], alive: Callable[[str], bool]) -> dict[str, Any] | None:
    """None when the machine may start, else {"slug", "text", "text_key", "params"}: it is a
    template, its folder is being moved or restored (asked first: the other checks read files a move
    is changing), its disks are still being copied, its main disk has the wrong format, the disc
    that sets it up is gone before its first start, its only boot sources are empty disks, a device it is given is in use by another running machine, or
    there is not enough free memory or disk space.
    `text` is the English sentence; `text_key` and `params` word it in the reader's language (""
    when the sentence has no key of its own). A move or "Free N GB" both holds the machine and
    marks its disks as being copied: said as the latter, which has words in every language."""
    if vm.get("template"):  # its disk is the base of the machines made from it (vm_templates)
        return {
            "slug": "vm_is_template",
            "text": vm_store.TEMPLATE_START_SAID,
            "text_key": SRV + "vmtpl_no_start",
            "params": {},
        }
    if vm_clone.still_copying(vm):  # reads no file
        return {
            "slug": "vm_still_copying",
            "text": "Its disks are still being copied. It can start when the job is done.",
            "text_key": SRV + "vmx_still_copying",
            "params": {},
        }
    held = held_problem(vm) or encrypted_share_problem(vm)
    if held:
        return held
    wrong = _disk_format_problem(vm)
    if wrong:
        return {"slug": "vm_disk_format", "text": wrong, "text_key": "", "params": {}}
    if disc := setup_disc_lost(vm):
        return {
            "slug": "vm_setup_disc_missing",
            "text": f"Its setup disc is missing at {disc}, so it would start without the user and settings chosen "
            "for it. It has never run. If the storage it is on is away, bring that back; otherwise delete the "
            "machine and create it again.",
            "text_key": SRV + "vm_setup_disc_missing",
            "params": {"path": disc},
        }
    if empty_boot_disks(vm):
        return {
            "slug": "vm_no_boot_media",
            "text": "The virtual disks are empty. Attach an installer ISO or a disk with an operating system before starting.",
            "text_key": SRV + "vm_no_boot_media",
            "params": {},
        }
    held = vm_devices.conflict(vm, vms, alive)
    if held:
        return {"slug": "vm_device_in_use", **held}
    total = vm_host._get_host_memory_bytes()
    others = [v for v in vms if v.get("id") != vm.get("id")]
    sized = _with_screen_memory(vm)
    why = vm_host.start_refusal(
        sized, vms, total, vm_host.disk_free_bytes(), vm_host.real_available_bytes(others, total)
    )
    if why:
        return {"slug": "vm_start_refused", "text": why, "text_key": "", "params": {}}
    return None


def _with_screen_memory(vm: dict[str, Any]) -> dict[str, Any]:
    """The machine as the memory check sees it: with the memory of the extra QXL cards its SPICE
    screens take (ADR 0031 B4; none for most machines)."""
    from backend.services import vm_gpu, vm_spice

    extra = vm_spice.screen_memory_gb(vm, bool(vm_gpu.primary_card(vm)))
    return {**vm, "ram_gb": round(float(vm.get("ram_gb") or 0) + extra, 3)} if extra else vm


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


def encrypted_share_problem(vm: dict[str, Any]) -> dict[str, Any] | None:
    """A shared folder of the machine is inside an encrypted folder (one made encrypted after it was
    given): it does not start until that folder is taken off it (encrypted_places)."""
    from backend import encrypted_places

    for sh in vm.get("host_shares") or []:
        path = str(sh.get("host_path") or "") if isinstance(sh, dict) else ""
        why = encrypted_places.refused_for_programs(path)
        if why:
            text = f"{why} Take it off the machine's shared folders to start it."
            return {"slug": "vm_encrypted_share", "text": text, "text_key": "", "params": {}}
    return None


def is_held_text(text: str | None) -> bool:
    """A start the engine refused because the machine is held (a move or restore that began after
    the start checks): said as such, not as a failed start."""
    return bool(text) and (
        text in (vm_store.MOVING_SAID, vm_places.TOP_SAID, vm_store.RESTORE_CUT_SAID, vm_store.TEMPLATE_START_SAID)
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


def _blank_disk(path: str, fmt: str, roots: list[str]) -> bool:
    """Require a complete map of one unallocated zero range. Never infer emptiness from size."""
    if not isinstance(path, str) or not path:
        return False
    fmt = fmt or ("raw" if path.endswith((".raw", ".img")) else "qcow2")
    if fmt != "qcow2" or not (safe := vm_store._confined(path, roots, "file")):
        return False
    try:
        # Bound the work on Start. A freshly created qcow2 usually has only ~200 KiB of metadata.
        before = os.stat(safe)
        if not stat.S_ISREG(before.st_mode) or before.st_size > 1024 * 1024:
            return False
        with open(safe, "rb") as file:
            header = file.read(104)
        if len(header) != 104 or header[:4] != b"QFI\xfb" or int.from_bytes(header[4:8], "big") not in (2, 3):
            return False
        # Skip overlays, snapshots and incompatible features including an external data file.
        if any(header[8:20]) or any(header[60:64]) or any(header[72:80]):
            return False
        size = int.from_bytes(header[24:32], "big")
        if not size:
            return False
        rows = json.loads(vm_tools.run([vm_tools.qemu_img(), "map", "--output=json", "-f", "qcow2", safe], timeout=2))
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            return False
        row = rows[0]
        after = os.stat(safe)
        return (
            os.path.samestat(before, after)
            and before.st_mtime_ns == after.st_mtime_ns
            and before.st_size == after.st_size
            and row.get("start") == 0
            and row.get("length") == size
            and row.get("depth") == 0
            and row.get("zero") is True
            and row.get("data") is False
        )
    except (OSError, ValueError, vm_tools.ToolError):
        return False  # Unknown: let the ordinary disk and launch checks decide.


def setup_disc_lost(vm: dict[str, Any]) -> str:
    """Where the disc that gives a machine its user and settings (cloud-init, Install Windows for me)
    should be, when it is not there and the machine never started; "" otherwise. Its disk is made at
    its first start: once there is one, the machine starts without the disc as before (Windows' is
    removed when Setup is done, and a copied or restored machine is set up inside)."""
    from backend.services import vm_qemu, vm_unattend

    try:
        disk = vm_store.vm_file(vm.get("id"), "disk.qcow2")
        seed = vm_store.vm_file(vm.get("id"), "seed.iso")
        if vm.get("unattend"):
            seed = vm_unattend.seed_path(str(vm.get("id")))
        elif vm.get("iso_path") != seed:
            return ""
    except ValueError:
        return ""
    if os.path.lexists(seed) or vm_qemu.has_run(vm, os.path.dirname(disk)):
        return ""
    return "" if os.path.lexists(vm.get("disk_path") or disk) else seed


def _would_create_blank(vm: dict[str, Any], path: str, folder: str) -> bool:
    """Match the launcher's lazy creation for a new machine. An old missing disk keeps its own error."""
    from backend.services import vm_qemu

    if not vm.get("created_at") or not vm.get("disk_size_gb") or vm.get("last_on_at") or vm.get("disk_image_path"):
        return False
    if vm_store._primary_disk_problem(vm, path) or vm_qemu.has_run(vm, folder):
        return False
    try:
        os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def empty_boot_disks(vm: dict[str, Any]) -> bool:
    """Only a cold start without another boot source. Never probe from the machine list."""
    if vm.get("state", "stopped") not in ("stopped", "shutoff"):
        return False
    # A real bridge may provide network boot. Legacy choices can name a Docker bridge
    # which the launcher always excludes, leaving only the private user network.
    bridge = str(vm.get("bridge") or vm_net.NAT)
    if bridge != vm_net.NAT and ("/" in bridge or not vm_net.is_container_bridge(bridge)):
        return False
    if vm.get("network_mode") == "bridge" or any(
        vm.get(k) for k in ("disk_base", "loadvm_next_start", "usb_passthrough", "pci_passthrough")
    ):
        return False
    for slot in ("iso_path", "driver_iso_path"):
        if vm.get(slot):
            iso = vm_store._confined(vm[slot], vm_store._vm_iso_roots(), "file")
            if iso and os.path.isfile(iso):
                return False
    try:
        default = vm_store.vm_file(vm.get("id"), "disk.qcow2")
    except ValueError:
        return False
    path = vm.get("disk_path") or default
    extra = vm.get("secondary_disks") or []
    if not isinstance(extra, list) or len(extra) > 8:
        return False
    if not extra and _would_create_blank(vm, path, os.path.dirname(default)):
        return True
    roots = vm_store._vm_disk_roots()
    if not _blank_disk(path, vm.get("disk_format") or "", roots):
        return False
    return all(isinstance(d, dict) and _blank_disk(d.get("path") or "", d.get("format") or "", roots) for d in extra)
