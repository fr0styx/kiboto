"""The checks for a new drive: started by hand and only on a drive that is not in use. The plain
check only reads; the full check (burn-in) adds the drive's own long self-tests and, on Kiboto OS
and only when chosen with the drive's serial number typed, a write pass that erases it. Starting
either is confirmed: it keeps the drive awake and busy for hours. Also the replacement guide."""

from typing import Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, refuse_unless_person, require_scope
from backend.confirmations import confirm_or_raise, require_confirmation
from backend.errors import ApiError, said
from backend.services import drive_burn_in, drive_check, drive_replace_guide, drive_write_pass

router = APIRouter(tags=["Drive Health"])
DEV = Path(..., pattern=r"^(sd[a-z]{1,2}|nvme[0-9]+n[0-9]+)$")


@router.get("/drives/check", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drive_checks() -> dict[str, Any]:
    """Every drive with whether it may be checked, the check that is going, its last result, its
    full new-drive check and certificates, and whether erasing would be offered. Never wakes a drive."""
    return drive_burn_in.view()


@router.post(
    "/drives/{dev}/check",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("disk.surface_check"))],
)
def start_drive_check(
    dev: str = DEV, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Starts reading the whole surface of a drive that is not in use. It only reads."""
    try:
        check = drive_check.start(dev, principal.username or "", also_running=drive_burn_in.running_devs)
        return {"status": "started", "check": check}
    except drive_check.NotNow as e:
        raise ApiError(409, str(e), f"drive_check_{e.key}", text=said(f"drive_check_{e.key}")) from e


@router.post("/drives/{dev}/check/stop", dependencies=[Depends(require_scope("storage:admin"))])
def stop_drive_check(dev: str = DEV) -> dict[str, Any]:
    """Stops a check that is going. What it found so far is kept as an unfinished result."""
    return {"stopped": drive_check.stop(dev)}


# --- the full new-drive check (burn-in) -----------------------------------------------------------
class BurnInRequest(BaseModel):
    confirm: str = Field(default="", max_length=128, description="The drive's serial number (or model), typed")


class DiscardRequest(BaseModel):
    key: str = Field(..., min_length=1, max_length=160)


def _refused(e: ValueError) -> ApiError:
    key = drive_write_pass.refusal_key(e) or "refused"
    text = getattr(e, "text", None)
    return ApiError(409, str(e), f"burn_in_{key}", text=text if isinstance(text, dict) else said(f"burn_in_{key}"))


@router.post(
    "/drives/{dev}/burn-in",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("disk.burn_in"))],
)
def start_burn_in(dev: str = DEV, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Starts the full check of a drive that is not in use: SMART, long self-test, full read, long
    self-test, SMART again, then a result and a certificate. Nothing is written to the drive."""
    try:
        return {"status": "started", "run": drive_burn_in.start(dev, principal.username or "")}
    except ValueError as e:
        raise _refused(e) from e


@router.post(
    "/drives/{dev}/burn-in/erase",
    dependencies=[Depends(require_scope("storage:admin")), Depends(require_confirmation("disk.burn_in_erase"))],
)
def start_burn_in_erasing(
    req: BurnInRequest, dev: str = DEV, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """The full check with a write pass that erases the drive: Kiboto OS only, a drive in no pool
    with nothing on it, and only with its serial number (or model) typed in `confirm`."""
    try:
        run = drive_burn_in.start(dev, principal.username or "", erase=True, confirm=req.confirm)
    except ValueError as e:
        raise _refused(e) from e
    return {"status": "started", "run": run}


@router.post("/drives/{dev}/burn-in/resume", dependencies=[Depends(require_scope("storage:admin"))])
def resume_burn_in(
    req: BurnInRequest,
    request: Request,
    dev: str = DEV,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Goes on with a paused check from its step and place; when erasing is still ahead, only with
    the serial number typed again. Confirmed with the erasing question when the write pass is still
    ahead (disk.burn_in_erase), with the plain one otherwise (disk.burn_in)."""
    confirm_or_raise(
        request, principal, "disk.burn_in_erase" if drive_burn_in.erasing_ahead(dev) else "disk.burn_in", dev
    )
    try:
        return {"status": "resumed", "run": drive_burn_in.resume(dev, principal.username or "", req.confirm)}
    except ValueError as e:
        raise _refused(e) from e


@router.post("/drives/{dev}/burn-in/stop", dependencies=[Depends(require_scope("storage:admin"))])
def stop_burn_in(dev: str = DEV) -> dict[str, Any]:
    """Pauses the full check of this drive where it is (a running self-test is broken off)."""
    return {"stopped": drive_burn_in.stop(dev)}


@router.post("/drives/burn-in/discard", dependencies=[Depends(require_scope("storage:admin"))])
def discard_burn_in(req: DiscardRequest) -> dict[str, Any]:
    """Forgets a paused check, also one of a drive that is no longer connected."""
    return {"discarded": drive_burn_in.discard(req.key)}


@router.get("/drives/{dev}/replace-guide", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def replace_guide(dev: str = DEV, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """What "Replace this drive" shows: its bay, its pool and what the pool's copies mean now, an
    empty drive to take its place, and a replacement under way; whether the drive is out of use and
    whether this person may take it out (`out.may`: administrators). Never wakes a drive."""
    try:
        guide = drive_replace_guide.build(dev)
    except LookupError as e:
        raise ApiError(404, str(e), "drive_not_found", text=said("burn_in_no_drive")) from e
    out = {**(guide.get("out") or {}), "may": principal.has_scope("*")}
    return {**guide, "out": out, "copy_offer": _copy_offer(guide["dev"])}


class DriveUseAnswer(BaseModel):
    out: bool = Field(description="Whether the drive is out of use now.")
    since: float | None = Field(default=None, description="When it was taken out of use (server time).")
    pool: str = Field(description="The pool it belongs to.")
    already: bool = Field(default=False, description="It was already so: nothing was changed.")
    member: str = Field(
        default="", description="The pool member the pool's tool acted on (empty when nothing changed)."
    )


def _use(dev: str, out: bool, request: Request, principal: AuthenticatedPrincipal) -> DriveUseAnswer:
    from backend.hardware.pal.base import PlatformCapabilityError
    from backend.users_db import log_security_event

    refuse_unless_person(principal)
    event = "storage.drive_out_of_use" if out else "storage.drive_back_in_use"

    def log(status: str, **details: Any) -> None:
        log_security_event(
            event,
            status,
            actor_id=getattr(principal, "user_id", None),
            actor_username=principal.username,
            actor_ip=client_ip(request),
            details={"dev": dev, **details},
        )

    try:
        done = drive_replace_guide.use_drive(dev, out)
    except LookupError as e:
        raise ApiError(404, str(e), "drive_not_found", text=said("burn_in_no_drive")) from e
    except PlatformCapabilityError as e:
        raise ApiError(403, str(e), "drive_out_elsewhere") from e
    except drive_replace_guide.OutRefused as e:
        log("failure", why=e.key)  # nothing changed, or put back as it was (a drive that does not answer)
        raise ApiError(409, str(e), f"drive_out_{e.key}") from e
    # a repeat is logged as one, not as a second change
    log(
        "unchanged" if done.get("already") else "success",
        pool=done["pool"],
        already=bool(done.get("already")),
        member=str(done.get("member") or ""),
    )
    return DriveUseAnswer(**done)


@router.post(
    "/drives/{dev}/out-of-use",
    response_model=DriveUseAnswer,
    dependencies=[Depends(require_scope("*")), Depends(require_confirmation("storage.drive.out_of_use"))],
)
def take_drive_out_of_use(
    request: Request, dev: str = DEV, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> DriveUseAnswer:
    """Takes a pool's drive out of use before it is pulled; the pool keeps working from its other
    drives. Administrators only. Refused when the pool would have no copy left (one drive, a stripe,
    a mirror or RAID already missing a drive, a rebuild running), for btrfs pools and the system's
    drive. Nothing is erased; "back-in-use" undoes it while the drive is still in."""
    return _use(dev, True, request, principal)


@router.post("/drives/{dev}/back-in-use", response_model=DriveUseAnswer, dependencies=[Depends(require_scope("*"))])
def put_drive_back_in_use(
    request: Request, dev: str = DEV, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> DriveUseAnswer:
    """Puts a drive taken out of use back in its pool, while it is still in the machine (ZFS online;
    an mdadm array takes it back, refilling it from the others where it keeps no bitmap)."""
    return _use(dev, False, request, principal)


@router.get("/drives/arrivals", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def drive_arrivals(since: float = Query(..., ge=0)) -> dict[str, Any]:
    """The drives that came in after `since` (the replacement guide's checked_at), each with its
    model, serial, size and Drive Health verdict. A drive is read once and only while awake: a
    sleeping one comes back with asleep true and no health."""
    return {"drives": drive_replace_guide.arrivals(since)}


def _copy_offer(dev: str) -> dict[str, Any] | None:
    """The copy to a spare offered for this drive, or one that runs or has just ended (ADR 0018)."""
    from backend.services import spare_copy

    try:
        return spare_copy.offer(dev)
    except LookupError:
        return None
