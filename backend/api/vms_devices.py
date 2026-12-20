"""Virtual machines: the PCI and graphics card page (ADR 0013), a graphics card's own vBIOS (read
from the card on Kiboto OS or uploaded, vm_gpu), and USB devices attached to and taken from running
machines by a stable name (ADR 0014)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError, said
from backend.services import vm_gpu, vm_host, vm_pci, vm_qemu, vm_usb
from backend.services import vm_passthrough as vp

VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Slot = Annotated[str, Path(pattern=r"^(?:[0-9a-fA-F]{4}:)?[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]$")]
router = APIRouter(prefix="/vms", tags=["Virtual Machines"])
READ = [Depends(require_scope("vms:read", "system:config"))]
MANAGE = [Depends(require_scope("vms:manage", "system:config"))]
ADMIN = [Depends(require_scope("system:config"))]
PASSWORD_NEEDED = "vmpci_password_needed"  # gitleaks:allow (an error code)


class VmPasswordRequest(BaseModel):
    current_password: str | None = Field(default=None, max_length=256)
    mfa_code: str | None = Field(default=None, max_length=64)


class VmDeviceSwitchRequest(VmPasswordRequest):
    on: bool


class VmUsbKeyRequest(BaseModel):
    key: str = Field(..., pattern=r"^u[0-9a-f]{10}$")


def _refusal(e: Exception, slug: str) -> ApiError:
    text = getattr(e, "text", None)
    if isinstance(e, PermissionError):
        return ApiError(403, str(e), "reauth_failed", text=text or said("elevation_reauth"))
    if isinstance(e, RuntimeError):
        return ApiError(409, str(e), slug, text=said("vmpci_failed", error=str(e)[:200]))
    return ApiError(409, str(e), slug, text=text if isinstance(text, dict) else None)


def _confirmed(principal: AuthenticatedPrincipal, req: VmPasswordRequest) -> None:
    """Kiboto OS only, and the admin's own password (checked here, then again by the root service)."""
    from backend import runtime

    if not runtime.managed_host():
        raise ApiError(
            409,
            "Only Kiboto OS prepares the machine for passthrough itself.",
            "vmpci_only_os",
            text=said("vmpci_only_os"),
        )
    if not req.current_password:
        from backend.users_db import get_user_mfa

        mfa = get_user_mfa(principal.user_id or "") or {}
        raise ApiError(
            409,
            "Confirm with your password: this changes how the machine starts.",
            PASSWORD_NEEDED,
            text=said("vmpci_password"),
            extra={"code_needed": bool(mfa.get("mfa_secret"))},
        )
    from backend.api.elevation_auth import check_person

    check_person(principal, req.current_password, req.mfa_code or "")


# ---- PCI and graphics cards ----


@router.get("/devices/pci", dependencies=READ)
def pci_page() -> dict[str, Any]:
    """The PCI devices as the hardware groups them, with names, what each is used for, why one can't
    go to a machine, warnings, the checklist of what passthrough needs, and the cards kept for
    machines from the start. Read-only on the Companion ("managed": false)."""
    return vm_pci.page()


@router.post("/devices/iommu", dependencies=ADMIN)
def set_iommu(
    req: VmDeviceSwitchRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns the IOMMU on (or off) for the next start: fixed kernel flags and vfio-pci at boot. The
    NAS is never restarted here: the answer says a restart finishes it."""
    _confirmed(principal, req)
    try:
        return vm_pci.set_iommu(req.on, principal.user_id or "", req.current_password or "", req.mfa_code or "")
    except (ValueError, PermissionError, RuntimeError, OSError) as e:
        raise _refusal(e, "vmpci_iommu_refused") from e


@router.post("/devices/pci/{slot}/reserve", dependencies=ADMIN)
def reserve_pci(
    slot: Slot, req: VmDeviceSwitchRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """ "Keep this card for machines from the start" (off by default): vfio-pci claims the card and
    the rest of its group before their own drivers, from the next start."""
    _confirmed(principal, req)
    try:
        return vm_pci.set_reserved(
            slot, req.on, principal.user_id or "", req.current_password or "", req.mfa_code or ""
        )
    except (ValueError, PermissionError, RuntimeError, OSError) as e:
        raise _refusal(e, "vmpci_reserve_refused") from e


# ---- a graphics card's own vBIOS (vm_gpu) ----


def _card(vm_id: str, slot: str) -> tuple[dict[str, Any], str]:
    """The machine and the card's full address; 404 when the machine does not have the card."""
    vm, full = _vm(vm_id), vp.full_slot(slot)
    if not any(vp.full_slot(e["slot"]) == full for e in vm_host._sanitize_pci_list(vm.get("pci_passthrough"))):
        raise ApiError(
            404, "The machine does not have this card.", "vmgpu_not_its_card", text=said("vmgpu_not_its_card")
        )
    return vm, full


def _rom_marked(vm: dict[str, Any], slot: str, on: bool) -> dict[str, Any]:
    entries = vm_gpu.with_rom(vm.get("pci_passthrough"), slot, on)
    vm_qemu.save_fields(str(vm["id"]), {"pci_passthrough": entries})
    return {"slot": slot, "rom": on}


def _audit(request: Request, principal: AuthenticatedPrincipal, kind: str, status: str, vm_id: str, slot: str) -> None:
    """The security log: who read, uploaded or removed a card's vBIOS for which machine."""
    from backend.api.auth import client_ip
    from backend.users_db import log_security_event

    log_security_event(
        f"vm.gpu_rom.{kind}",
        status,
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"vm_id": vm_id, "slot": slot},
    )


@router.post("/{vm_id}/pci/{slot}/rom/read", dependencies=ADMIN)
def rom_read(
    vm_id: VmId,
    slot: Slot,
    req: VmPasswordRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Kiboto OS reads the card's vBIOS (the machine off, the card on vfio-pci) into the machine's
    folder; the machine gets it from its next start. The admin's password, checked again by root."""
    vm, full = _card(vm_id, slot)
    if _running(vm):
        raise ApiError(409, "Stop the machine first.", "vmgpu_rom_running", text=said("vmgpu_rom_running"))
    _confirmed(principal, req)
    try:
        done = vm_gpu.read_rom(vm_id, full, principal.user_id or "", req.current_password or "", req.mfa_code or "")
    except (ValueError, PermissionError, RuntimeError, OSError) as e:
        _audit(request, principal, "read", "failure", vm_id, full)
        raise _refusal(e, "vmgpu_rom_refused") from e
    _audit(request, principal, "read", "success", vm_id, full)
    return {**done, **_rom_marked(vm, full, True)}


async def _body(request: Request, limit: int) -> bytes | None:
    """The request's bytes, or None when there are more than `limit` (never read past it)."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    got = bytearray()
    async for chunk in request.stream():
        got += chunk
        if len(got) > limit:
            return None
    return bytes(got)


@router.post("/{vm_id}/pci/{slot}/rom", dependencies=ADMIN)
async def rom_upload(
    vm_id: VmId, slot: Slot, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A .rom file for the card (the request's body, at most 4 MB): its size, the 55 AA signature, the
    PCI data structure and the card's maker are checked; the machine gets it from its next start."""
    vm, full = await run_in_threadpool(_card, vm_id, slot)
    data = await _body(request, vm_gpu.ROM_MAX)
    if data is None:
        too_big = said("vmgpu_rom_size", low=16, high=4)
        raise ApiError(413, "A vBIOS file is 16 KB to 4 MB; this one is not.", "vmgpu_rom_refused", text=too_big)
    try:
        done = await run_in_threadpool(vm_gpu.save_upload, vm_id, full, data)
    except (ValueError, OSError) as e:
        raise _refusal(e, "vmgpu_rom_refused") from e
    _audit(request, principal, "uploaded", "success", vm_id, full)
    return {**done, **await run_in_threadpool(_rom_marked, vm, full, True)}


@router.delete("/{vm_id}/pci/{slot}/rom", dependencies=ADMIN)
def rom_remove(
    vm_id: VmId, slot: Slot, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """The machine starts with the card's own ROM again, from its next start."""
    vm, full = _card(vm_id, slot)
    try:
        vm_gpu.drop_rom(vm_id, full)
    except OSError as e:
        raise _refusal(e, "vmgpu_rom_refused") from e
    _audit(request, principal, "removed", "success", vm_id, full)
    return _rom_marked(vm, full, False)


# ---- USB devices of a running machine ----


def _vm(vm_id: str) -> dict[str, Any]:
    target = next((v for v in vm_qemu.load_vms() if v.get("id") == vm_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    return target


def _running(vm: dict[str, Any]) -> bool:
    return vm.get("state") in ("running", "paused") and vm_qemu.is_machine_running(str(vm.get("id")))


@router.get("/{vm_id}/usb", dependencies=READ)
def usb_status(vm_id: VmId) -> dict[str, Any]:
    """The machine's USB devices: how each is found, whether it is plugged in and attached, and the
    notes (converted entries, devices unplugged while it ran)."""
    vm = _vm(vm_id)
    return vm_usb.status(vm, _running(vm))


@router.post("/{vm_id}/usb/attach", dependencies=MANAGE)
def usb_attach(vm_id: VmId, req: VmUsbKeyRequest) -> dict[str, Any]:
    """Hands one of the machine's USB devices to it while it runs."""
    vm = _vm(vm_id)
    if not _running(vm):
        raise ApiError(409, "Start the machine first.", "vmusb_not_running", text=said("vmusb_not_running"))
    try:
        vm_usb.attach(vm, req.key)
    except (ValueError, PermissionError, RuntimeError, OSError) as e:
        raise _refusal(e, "vmusb_attach_refused") from e
    return vm_usb.status(vm, True)


@router.post("/{vm_id}/usb/detach", dependencies=MANAGE)
def usb_detach(vm_id: VmId, req: VmUsbKeyRequest) -> dict[str, Any]:
    """Takes one of the machine's USB devices from it while it runs."""
    vm = _vm(vm_id)
    if _running(vm):
        try:
            vm_usb.detach(vm, req.key)
        except (ValueError, RuntimeError, OSError) as e:
            raise _refusal(e, "vmusb_detach_refused") from e
    return vm_usb.status(vm, _running(vm))


@router.post("/{vm_id}/usb/rematch", dependencies=MANAGE)
def usb_rematch(vm_id: VmId, req: VmUsbKeyRequest) -> dict[str, Any]:
    """The entry follows the only device of its model plugged in now ("plugged in elsewhere?")."""
    vm = _vm(vm_id)
    try:
        entries = vm_usb.rematch(vm, req.key)
    except ValueError as e:
        raise _refusal(e, "vmusb_rematch_refused") from e
    saved = vm_qemu.save_fields(vm_id, {"usb_passthrough": entries}) or {**vm, "usb_passthrough": entries}
    return vm_usb.status(saved, _running(saved))
