"""Copy to the spare (ADR 0018): a failing drive copied onto an empty drive in the machine while it
still reads. Whether it is offered for a drive (never wakes one), starting it (storage:admin, with
the server's confirmation naming the pool, the failing drive and the spare by serial number), and
the setting that lets Kiboto start it by itself for a checked spare (an administrator's, off by
default, turning it on is confirmed on its own)."""

from typing import Any

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError, said
from backend.hardware.disks import DRIVE_NAME_RE
from backend.services import spare_copy

router = APIRouter(tags=["Drive Health"])
DEV = Path(..., pattern=DRIVE_NAME_RE.pattern)  # a virtio disk (vda) is answered like any other
SERIAL = r"^[A-Za-z0-9][A-Za-z0-9 _.:/+-]{0,63}$"


class SpareCopyRequest(BaseModel):
    pool_id: str = Field(..., min_length=1, max_length=128)
    failing: str = Field(..., min_length=1, max_length=64, pattern=SERIAL, description="The failing drive's serial")
    spare: str = Field(..., min_length=1, max_length=64, pattern=SERIAL, description="The spare's serial")
    unchecked: bool = Field(False, description="Use a spare that has not passed the new-drive check (after a warning)")


class SpareCopyAutoRequest(BaseModel):
    auto: bool


def _note(principal: AuthenticatedPrincipal, request: Request, what: str, **details: Any) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        f"storage.{what}",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details=details,
    )


@router.get("/drives/{dev}/copy-to-spare", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def copy_offer(dev: str = DEV) -> dict[str, Any]:
    """Whether "Copy to the spare now" is offered for this drive and why not, its pool and what the
    pool's copies mean now, the spares (checked ones first), the time it would take, and a copy
    that runs or has just ended. From records only: no drive is woken."""
    try:
        return spare_copy.offer(dev)
    except LookupError as e:
        raise ApiError(404, str(e), "drive_not_found", text=said("burn_in_no_drive")) from e


@router.post("/drives/copy-to-spare", dependencies=[Depends(require_scope("storage:admin"))])
def start_copy(
    req: SpareCopyRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts copying the failing drive onto the spare. Every rule is checked again, on the machine
    too, and the spare is probed once more: one that got anything written on it is refused."""
    confirm_or_raise(request, principal, "storage.drive.copy_to_spare", f"{req.failing} ({req.pool_id}) → {req.spare}")
    try:
        done = spare_copy.start(req.pool_id, req.failing, req.spare, principal.username or "", unchecked=req.unchecked)
    except spare_copy.Refused as e:
        raise ApiError(409, str(e), f"spare_{e.key}", text=said(f"spare_{e.key}")) from e
    _note(principal, request, "copy_to_spare", pool=req.pool_id, failing=req.failing, spare=req.spare)
    return done


@router.get("/drives/spare-copy/settings", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def copy_settings(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Whether Kiboto copies a failing drive to a checked spare by itself, and whether this person
    may change that (administrators only)."""
    return {"auto": spare_copy.auto_on(), "may_change": bool(principal.has_scope("*"))}


@router.put("/drives/spare-copy/settings", dependencies=[Depends(require_scope("*"))])
def change_copy_settings(
    req: SpareCopyAutoRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Turns copying to a checked spare by itself on or off. Turning it on asks for confirmation;
    off never does."""
    if req.auto and not spare_copy.auto_on():
        confirm_or_raise(request, principal, "storage.drive.copy_to_spare_auto")
    spare_copy.set_auto(req.auto, principal.username or "")
    _note(principal, request, "copy_to_spare_auto", auto=req.auto)
    return {"auto": spare_copy.auto_on(), "may_change": True}
