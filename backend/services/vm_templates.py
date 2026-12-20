"""Machine templates: a stopped machine made into a template, and new machines made from one.

A template is a machine with "template" set. It never starts (vm_start_checks and the engine's
own check, vm_qemu), and its disks don't change: snapshots, going back to one and growing a disk
are refused (backend/api/vms.py). Its system disk is the immutable base of the linked machines
made from it: the first linked one turns it into the read-only base they share (vm_clone: a qcow2
base in the machines' _bases folder, or a ZFS clone or btrfs snapshot of its dataset or
subvolume), and later ones share the same base.

Making a template asks first. The safer choice makes a full copy as the template and keeps the
original as it was. The other turns the machine itself into the template; a machine whose disk
already sits on a shared base (an original or a copy of linked clones) can't be, as its own
changes would not reach the machines made from it: it is made as a copy instead.

A machine made from a template is a linked clone (the default) or a full copy with its own id,
name and network address, as any copy. A Linux machine made with cloud-init also gets a new seed
disc: a new instance-id and host name, so cloud-init sets it up as a new machine at its first start
(vm_cloudinit.fresh_files). Windows has nothing like it here: sysprep, run inside before the
machine became a template, does the same. A template can't be deleted while linked machines made
from it are there.
"""

from __future__ import annotations

import os
import time
from typing import Any

from backend.config import logger
from backend.services import vm_clone, vm_cloudinit, vm_store

CopyRefused = vm_clone.CopyRefused

ON_BASE_SAID = (
    "This machine shares its disk with linked copies, so its own changes would not reach the machines "
    "made from the template. Make a template copy instead."
)
SEED_SAID = "Its new cloud-init disc was not made, so it starts as the template was set up: {error}"


def is_template(vm: dict[str, Any]) -> bool:
    return bool(vm.get("template"))


def _cloud_init(vm: dict[str, Any]) -> bool:
    """The machine was made from a cloud image with Kiboto's cloud-init disc (Linux)."""
    if str(vm.get("os_family") or "").lower() == "windows":
        return False
    return bool(vm.get("cloud_init_user")) or vm.get("preset") == "cloud"


def make(
    vm: dict[str, Any],
    vms: list[dict[str, Any]],
    keep_original: bool,
    name: str,
    running: bool,
    owner: str | None,
    save,
) -> dict[str, Any]:
    """The machine made into a template: {"vm_id" (the template), "job_id"}. keep_original makes a
    full copy named `name` as the template (a job) and leaves the machine as it was; else the
    machine itself becomes the template. Refused while it runs or its disks are being copied."""
    if is_template(vm):
        raise CopyRefused("It is a template already.", "")
    if running:
        raise CopyRefused(
            "Shut the machine down first: its disks must hold still while they are copied.", "srv.vmx_must_be_off"
        )
    if vm_clone.still_copying(vm):
        raise CopyRefused(
            "Its disks are still being copied. It can start when the job is done.", "srv.vmx_still_copying"
        )
    now = int(time.time())
    if keep_original:

        def as_template(new: dict[str, Any]) -> None:
            save({**new, "template": True, "template_at": now, "autostart": False})

        return vm_clone.clone(vm, vms, name, False, False, owner, as_template)
    if vm.get("disk_base"):
        raise CopyRefused(ON_BASE_SAID, "srv.vmtpl_on_base")
    from backend.services import vm_qemu, vm_snapshots

    vm_qemu.save_fields(str(vm["id"]), {"template": True, "template_at": now, "autostart": False})
    vm_snapshots.delete_schedule(str(vm["id"]))  # its disks don't change any more
    return {"vm_id": vm["id"], "job_id": None}


def new_from(
    tpl: dict[str, Any], vms: list[dict[str, Any]], name: str, linked: bool, owner: str | None, save
) -> dict[str, Any]:
    """A new machine made from the template: {"vm_id", "job_id", "fresh", "warning"}. linked (the
    default on the page) shares the template's disk; a full copy has disks of its own (a job). fresh
    says how it gets its own identity inside: "cloud-init" (a new seed disc), "sysprep" (Windows:
    the template was to be sysprepped) or "" (nothing Kiboto can do)."""
    if not is_template(tpl):
        raise CopyRefused("This machine is not a template.", "")
    cloud = _cloud_init(tpl)

    def made(new: dict[str, Any]) -> None:
        if linked:
            new["template_link"] = True  # the template can't be deleted while it is there
        if cloud:
            new["iso_path"] = vm_store.vm_file(str(new["id"]), "seed.iso")
        save(new)

    res = vm_clone.clone(tpl, vms, name, linked, False, owner, made)
    out = {**res, "fresh": "cloud-init" if cloud else "", "warning": ""}
    if str(tpl.get("os_family") or "").lower() == "windows":
        out["fresh"] = "sysprep"
    if cloud:
        out["warning"] = _fresh_seed(str(res["vm_id"]), name)
    return out


def _fresh_seed(vm_id: str, name: str) -> str:
    """Writes the new machine's own seed disc; "" when it was, else why not (the disc is taken out:
    the template's own would set it up as the template)."""
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu.load_vms() if v.get("id") == vm_id), {"id": vm_id, "name": name})
    seed = vm_store.vm_file(vm_id, "seed.iso")
    try:
        os.makedirs(os.path.dirname(seed), exist_ok=True)
        vm_cloudinit.write_seed(seed, vm_cloudinit.fresh_files(vm))
    except (OSError, RuntimeError) as e:
        logger.warning("[VM template] the seed disc of %s was not made: %s", vm_id, e)
        vm_qemu.save_fields(vm_id, {"iso_path": None})
        return SEED_SAID.format(error=e)
    return ""


def linked_machines(tpl_id: str, vms: list[dict[str, Any]]) -> list[str]:
    """The names of the linked machines made from this template: while one is there, it stays."""
    return [str(v.get("name") or v.get("id")) for v in vms if v.get("cloned_from") == tpl_id and v.get("template_link")]
