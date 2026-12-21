"""Virtual machines, the rebuilt page's routes: networks, the USB and shared-folder pickers, jobs,
eject, typing and the clipboard, clone, export and import.

Included before backend/api/vms.py, so /vms/networks and the like are matched before /vms/{vm_id}.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, field_validator

from backend.api.pool_first import no_move_under_way, pool_first
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import vm_clone, vm_qemu
from backend.state import add_event, event_text

SRV = "srv."  # the server texts' key prefix in the locale files

VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
READ = [Depends(require_scope("vms:read", "system:config"))]
MANAGE = [Depends(require_scope("vms:manage", "system:config"))]
CONSOLE = [Depends(require_scope("vms:write", "vms:manage", "system:config"))]


def _said(status: int, e: Exception, slug: str) -> ApiError:
    """A refusal from a service with its sentence key (text_key, params) for the reader's language."""
    from backend.services import vm_view

    key = getattr(e, "text_key", "")
    if not key:
        return ApiError(status, str(e), slug)
    return vm_view.refusal(status, str(e), slug, key, getattr(e, "params", {}))


def _vm(vm_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    vms = vm_qemu.load_vms()
    target = next((v for v in vms if v.get("id") == vm_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    return target, vms


def _add(new: dict[str, Any]) -> None:
    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([*vm_qemu.load_vms(), new])


# ---- pickers ----


@router.get("/networks", dependencies=READ)
def list_vm_networks():
    """The networks a machine can join: "nat" (private, reaches out only) and each real bridge, the
    home bridge first (kind "home"). Docker's own bridges are not offered."""
    from backend.services import vm_net

    return vm_net.networks()


@router.get("/usb-picker", dependencies=READ)
def usb_picker():
    """USB devices a machine can be given, with their names; Zigbee and Z-Wave sticks marked by their
    known ids ("radio"), others that may be one ("maybe_radio"). Hubs and the NAS's disks are left out."""
    from backend.services import vm_devices, vm_host

    return vm_devices.picker(vm_host.scan_host_usb_devices())


def _host_name() -> str:
    from backend.services import nas_name, vm_host

    cfg = nas_name.config()
    return str(cfg["name"]) if cfg.get("enabled") else vm_host._get_host_ip()


@router.get("/share-folders", dependencies=READ)
def share_folders(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The NAS's shared folders a machine can be given, and how a machine made now by this person
    shares them (method: virtiofs, or virtio 9p), with the Linux mount command for that. A Windows guest
    reaches them over the network too, as windows_hint says (\\\\nas\\share)."""
    from backend import encrypted_places
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import vm_store, vm_virtiofs

    host = _host_name()
    # how a machine this person makes now shares them (vm_virtiofs.for_new), and so the mount command
    method = vm_virtiofs.for_new(None, principal.has_scope("system:config"))
    roots = vm_store._vm_share_roots()
    out = []
    for share in get_storage_platform().list_shares():
        path = share.mountpoint
        if not path or not vm_store._confined(path, roots, "dir") or encrypted_places.refused_for_programs(path):
            continue  # never an encrypted one
        tag = "".join(c if c.isalnum() or c in "_-" else "_" for c in share.name)[:31]
        out.append(
            {
                "name": share.name,
                "path": path,
                "mount_tag": tag,
                "smb": bool(share.export_smb),
                "linux_hint": f"sudo mount -t virtiofs {tag} /mnt/{tag}"
                if method == vm_virtiofs.VIRTIOFS
                else f"sudo mount -t 9p -o trans=virtio,version=9p2000.L {tag} /mnt/{tag}",
                "windows_hint": f"\\\\{host}\\{share.name}" if share.export_smb else "",
            }
        )
    return {"host": host, "method": method, "folders": out}


@router.get("/jobs/{job_id}", dependencies=READ)
def vm_job(job_id: str):
    """A backup, clone, export or import job: status, percent, detail, error."""
    from backend.services.jobs import job_manager

    jobs = job_manager.list(everyone=True)
    hit = next((j for j in [*jobs["active"], *jobs["history"]] if j.get("id") == job_id), None)
    if not hit or not str(hit.get("kind") or "").startswith("vm_"):
        raise HTTPException(status_code=404, detail="No such job.")
    return hit


# ---- eject ----


def _installer_drive(vm_id: str) -> str:
    """The drive the installer disc is in (-cdrom: ide1-cd0 on the pc chipset, ide2-cd0 on q35),
    never the driver disc beside it."""
    res = vm_qemu.qmp_engine.execute(vm_id, "query-block", None, 5.0)
    for d in res.get("return") or []:
        name = str(d.get("device") or "")
        if d.get("removable") and d.get("inserted") and name != "drivercd" and "-cd" in name:
            return name
    return ""


@router.post("/{vm_id}/eject", dependencies=MANAGE)
@vm_qemu.locked
def eject_iso(vm_id: VmId):
    """Takes the installer disc out and boots from the disk: at once in a running machine (the
    monitor's eject), and for every start after."""
    target, vms = _vm(vm_id)
    target["iso_path"] = None
    target["boot_order"] = "disk"
    vm_qemu.save_vms(vms)
    ejected_now = False
    if vm_qemu.is_qemu_process_alive(vm_id):
        device = _installer_drive(vm_id)
        if device:
            res = vm_qemu.qmp_engine.execute(vm_id, "eject", {"device": device, "force": True}, 5.0)
            ejected_now = "return" in res
    return {"status": "ok", "vm_id": vm_id, "ejected_now": ejected_now, "boot_order": "disk"}


# ---- typing, clipboard ----


class VmTypeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    layout: str = Field("en-us", pattern="^(en-us|de|fr|es)$")


@router.post("/{vm_id}/type", dependencies=CONSOLE)
async def type_text(vm_id: VmId, req: VmTypeRequest):
    """Types the text on the machine's keyboard as key presses, for the keyboard layout the guest
    uses (en-us, de, fr, es). Characters that layout cannot type are refused, nothing sent. Answers
    when all is typed, or stopped (POST .../type/stop); GET .../type shows how far it has got."""
    from backend.services import vm_keys

    target, _ = await asyncio.to_thread(_vm, vm_id)
    if not await asyncio.to_thread(vm_qemu.is_qemu_process_alive, vm_id):
        raise HTTPException(status_code=409, detail="The machine is not running.")
    try:
        total = len(vm_keys.presses(req.text, req.layout, str(target.get("os_family") or "linux")))
    except vm_keys.NotTypable as e:
        from backend.services import vm_view

        raise vm_view.refusal(
            400,
            str(e),
            "vm_type_unsupported",
            SRV + "vmx_type_unsupported",
            {"chars": " ".join(e.chars[:10]), "layout": e.layout},
        ) from e
    try:
        sent = await asyncio.to_thread(
            vm_keys.type_text,
            vm_id,
            req.text,
            req.layout,
            str(target.get("os_family") or "linux"),
            vm_qemu.qmp_engine.execute,
        )
    except vm_keys.AlreadyTyping as e:
        raise HTTPException(status_code=409, detail="Text is already being typed into this machine.") from e
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=f"The machine did not take the keys: {e}") from e
    return {"status": "ok", "keys_sent": sent, "total": total, "stopped": sent < total}


@router.get("/{vm_id}/type", dependencies=CONSOLE)
def typing_progress(vm_id: VmId):
    """How far the text being typed into the machine has got: presses sent of how many."""
    from backend.services import vm_keys

    return vm_keys.progress(vm_id)


@router.post("/{vm_id}/type/stop", dependencies=CONSOLE)
def stop_typing(vm_id: VmId):
    """Stops the text being typed into the machine after the key press under way."""
    from backend.services import vm_keys

    return {"status": "ok", "stopped": vm_keys.stop(vm_id)}


class VmClipboardRequest(BaseModel):
    text: str = Field(..., max_length=65536)
    action: str = Field("set", pattern="^set$")


@router.get("/{vm_id}/agent/clipboard", dependencies=CONSOLE)
async def clipboard_get(vm_id: VmId):
    """The guest's clipboard cannot be read on demand: QEMU's agent has no such command, and its
    vdagent channel sends the clipboard to the console only when it changes. Refused with the
    reason (text_key), so nothing empty is taken for the guest's clipboard."""
    from backend.services import vm_view

    await asyncio.to_thread(_vm, vm_id)
    raise vm_view.refusal(
        409,
        "The machine's clipboard comes to the console when it changes: copy in the machine, then paste from the console.",
        "vm_clipboard_read",
        SRV + "vmx_clip_get_console",
    )


@router.post("/{vm_id}/agent/clipboard", dependencies=CONSOLE)
async def clipboard(vm_id: VmId, req: VmClipboardRequest):
    """Puts text on the guest's clipboard through the machine's clipboard channel (spice-vdagent in
    the guest)."""
    from backend.services import vm_clipboard, vm_view

    target, _ = await asyncio.to_thread(_vm, vm_id)
    if not await asyncio.to_thread(vm_qemu.is_qemu_process_alive, vm_id):
        raise HTTPException(status_code=409, detail="The machine is not running.")
    if not target.get("clipboard_channel"):
        raise vm_view.refusal(
            409,
            "Turn on the clipboard channel in the machine's settings and restart it (spice-vdagent in the guest).",
            "vm_clipboard_off",
            SRV + "vmx_clip_needs_channel",
        )
    try:
        sent = await asyncio.to_thread(vm_clipboard.set_text, vm_qemu.vnc_socket(vm_id), req.text)
    except vm_clipboard.ClipboardError as e:
        raise _said(400 if e.text_key != SRV + "vmx_clip_no_screen" else 502, e, "vm_clipboard_failed") from e
    return {"supported": True, "status": "ok", "bytes": sent}


# ---- clone, export, import ----


def _name_rule(value: str | None) -> str | None:
    """A machine's name by vm_names' rule (spaces are fine), as a new machine's; a 422 otherwise."""
    from backend.services import vm_names

    return None if value is None else vm_names.checked(value)


class VmCloneRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=64, description='Spaces are fine; not / \\ < > " or `.')
    linked: bool = False

    @field_validator("name")
    @classmethod
    def _name_ok(cls, value: str) -> str:
        return str(_name_rule(value))


@router.post("/{vm_id}/clone", dependencies=[*MANAGE, Depends(pool_first), Depends(no_move_under_way)])
async def clone_vm(
    vm_id: VmId, req: VmCloneRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """A copy of the machine with its own name and network address ({"vm_id", "job_id"}). linked
    shares the system disk with the original (both write to small disks of their own); a full
    clone copies every disk in a job. A copy of a template is a new machine made from it, with its
    own identity inside where Kiboto can give one (vm_templates.new_from: "fresh", "warning")."""
    target, vms = await asyncio.to_thread(_vm, vm_id)
    running = await asyncio.to_thread(vm_qemu.is_qemu_process_alive, vm_id)
    from backend.services import vm_templates

    try:
        if vm_templates.is_template(target):  # "New from template": fresh identifiers too
            res = await asyncio.to_thread(
                vm_templates.new_from, target, vms, req.name, req.linked, principal.username, _add
            )
        else:
            res = await asyncio.to_thread(
                vm_clone.clone, target, vms, req.name, req.linked, running, principal.username, _add
            )
    except vm_clone.CopyRefused as e:
        raise _said(
            409 if e.text_key in ("srv.vmx_must_be_off", "srv.vmx_name_taken") else 400, e, "vm_clone_refused"
        ) from e
    add_event(
        "info",
        "VM Cloned",
        f"{target.get('name')} was cloned as {req.name}.",
        event_text("vm_cloned", name=str(target.get("name")), copy=req.name),
    )
    return {"status": "started" if res["job_id"] else "ok", **res}


class VmTemplateRequest(BaseModel):
    keep_original: bool = True  # the safer choice: the template is a full copy
    name: str | None = Field(None, min_length=2, max_length=64, description="The template copy's name.")

    @field_validator("name")
    @classmethod
    def _name_ok(cls, value: str | None) -> str | None:
        return _name_rule(value)


@router.post("/{vm_id}/template", dependencies=[*MANAGE, Depends(pool_first), Depends(no_move_under_way)])
async def make_template(
    vm_id: VmId, req: VmTemplateRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Makes a stopped machine a template ({"vm_id": the template, "job_id"}): a full copy named
    `name` while the machine stays as it was (keep_original, the default), or the machine itself. A
    template can't start and its disks don't change; new machines are made from it with /clone."""
    from backend.services import vm_templates

    target, vms = await asyncio.to_thread(_vm, vm_id)
    running = await asyncio.to_thread(vm_qemu.is_qemu_process_alive, vm_id)
    name = req.name or f"{target.get('name')} template"[:64]
    try:
        res = await asyncio.to_thread(
            vm_templates.make, target, vms, req.keep_original, name, running, principal.username, _add
        )
    except vm_clone.CopyRefused as e:
        raise _said(409, e, "vm_template_refused") from e
    shown = name if req.keep_original else str(target.get("name"))
    add_event(
        "info",
        "VM Template Made",
        f"{shown} is a template now.",
        event_text("vm_template", name=shown),
    )
    return {"status": "started" if res["job_id"] else "ok", **res}


class VmExportRequest(BaseModel):
    format: str = Field("ova", pattern="^(ova|qcow2)$")


@router.post("/{vm_id}/export", dependencies=MANAGE)
async def export_vm(
    vm_id: VmId, req: VmExportRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Writes the machine into the ISO folder's exports as an OVA (for VMware, VirtualBox, Proxmox)
    or qcow2 disks, as a job ({"job_id", "path"})."""
    target, _ = await asyncio.to_thread(_vm, vm_id)
    running = await asyncio.to_thread(vm_qemu.is_qemu_process_alive, vm_id)
    try:
        res = await asyncio.to_thread(vm_clone.export, target, req.format, running, principal.username)
    except vm_clone.CopyRefused as e:
        raise _said(409, e, "vm_export_refused") from e
    return {"status": "started", **res}


class VmImportRequest(BaseModel):
    path: str = Field(..., min_length=2, max_length=4096)
    name: str | None = Field(None, min_length=2, max_length=64, description='Spaces are fine; not / \\ < > " or `.')
    vcpus: int | None = Field(None, ge=1, le=128)
    ram_gb: float | None = Field(None, ge=0.5, le=1024.0)
    bridge: str | None = Field(None, min_length=2, max_length=15, pattern=r"^[A-Za-z0-9_.-]{2,15}$")
    autostart: bool = False

    @field_validator("name")
    @classmethod
    def _name_ok(cls, value: str | None) -> str | None:
        return _name_rule(value)


@router.post("/import", dependencies=[*MANAGE, Depends(pool_first), Depends(no_move_under_way)])
async def import_vm(req: VmImportRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A new machine from a file in the ISO folders: OVA or OVF (VMware, VirtualBox), or a disk
    (vmdk, vdi, vhdx, qcow2, raw), its format read from the file. The disks are converted to qcow2
    in a job ({"vm_id", "job_id"}); the file itself stays."""
    from backend.services import vm_net, vm_store

    # the person's own access to the file, as in File Explorer (OS10-APPSVM-10)
    await asyncio.to_thread(vm_store.attach_access, principal, None, [("The file", req.path)])
    vms = await asyncio.to_thread(vm_qemu.load_vms)
    defaults = {
        "description": "",
        "state": "stopped",
        "disk_size_gb": 32,
        "disk_bus": "virtio",
        "bridge": req.bridge or await asyncio.to_thread(vm_net.default_network),
        "autostart": req.autostart,
        "uptime_seconds": 0,
        "ip_address": "",
        "override_active": False,
        "host_shares": [],
        "video_adapter": "virtio-gpu",
        "tpm_enabled": False,
        "usb_passthrough": [],
        "pci_passthrough": [],
    }
    try:
        sizes = {k: v for k, v in (("vcpus", req.vcpus), ("ram_gb", req.ram_gb)) if v is not None}
        res = await asyncio.to_thread(
            vm_clone.import_vm, req.path, req.name, vms, principal.username, _add, defaults, sizes
        )
    except vm_clone.CopyRefused as e:
        raise _said(400, e, "vm_import_refused") from e
    except (OSError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=f"The file could not be read: {e}") from e
    return {"status": "started", **res}
