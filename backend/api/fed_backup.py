"""Friends' backups (Friends' Kiboto F4, ADR 0028), on Away from home: the space this box gives friends'
boxes for their encrypted backups, and this box's own backups on friends' boxes. The rules are
services/fed_backup.py (giving) and services/fed_backup_guest.py (backing up).

Reading needs system:view; every change system:config. Nothing is given or sent until an
administrator does it here, and nothing runs while Friends' Kiboto is off."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import fed_backup, fed_backup_guest, offsite_backup, peer_link
from backend.services.peer_link import LinkError

router = APIRouter(prefix="/federation/backups", tags=["Federation"])
VIEW = [Depends(require_scope("system:view"))]
CHANGE = [Depends(require_scope("system:config"))]
PEER = r"^[a-f0-9]{16}$"
STATUS = {
    "off": 409,
    "no_trust": 409,
    "not_given": 404,
    "not_found": 404,
    "still_given": 409,
    "has_backup": 409,
    "busy": 409,
    "exists": 409,
    "not_due": 409,
    "no_snapshot": 409,
    "not_seeding": 409,
    "not_taken_in": 409,
    "ended": 409,
    "too_many": 409,
    "backup_server": 503,
    "backup_copy": 503,
    "no_docker": 503,
    "unreachable": 502,
    "refused": 502,
    "tidy_failed": 502,
}


class FriendBackupHours(BaseModel):
    from_hour: int = Field(..., alias="from", ge=0, le=23)
    to_hour: int = Field(..., alias="to", ge=0, le=23)
    model_config = ConfigDict(populate_by_name=True)

    def plain(self) -> dict[str, int]:
        return {"from": self.from_hour, "to": self.to_hour}


class FriendBackupGiveIn(BaseModel):
    gb: int = Field(..., ge=1, le=fed_backup.MAX_GB, description="The space given, in GB")
    pool: str = Field(default="", max_length=128, description="The pool (only when giving the first time)")
    window: FriendBackupHours | None = Field(default=None, description="The hours backups are taken in; none: any time")
    mbit: int = Field(default=0, ge=0, le=fed_backup.MAX_MBIT, description="At most this speed; 0: no limit")
    untidy_ok: bool = Field(default=False, description="Open the tidy window on a pool that keeps no snapshots")


class FriendBackupPauseIn(BaseModel):
    on: bool


class FriendBackupSnapshotIn(BaseModel):
    snapshot: str = Field(..., min_length=3, max_length=200)


class FriendBackupDiskIn(BaseModel):
    path: str = Field(..., min_length=11, max_length=1024, description="A USB disk under /mnt/disks")


class FriendBackupStartIn(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=200, description="Folders on the storage")
    apps: bool = False
    window: FriendBackupHours | None = None
    mbit: int = Field(default=0, ge=0, le=fed_backup.MAX_MBIT)
    keep: dict[str, int] | None = None
    seed_disk: str = Field(default="", max_length=1024, description="A USB disk for the first copy")


def _refused(e: LinkError) -> ApiError:
    return ApiError(STATUS.get(e.key, 400), str(e), f"fed_{e.key}")


async def _run(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except LinkError as e:
        raise _refused(e) from None
    except (ValueError, KeyError) as e:
        raise ApiError(400, str(e).strip("'"), "fed_bad_backup") from None


def _actor(principal: AuthenticatedPrincipal) -> str:
    return getattr(principal, "username", "") or ""


def _friends() -> list[dict[str, Any]]:
    out = []
    for row in peer_link.status()["links"]:
        rec = peer_link.link(str(row.get("id") or ""))
        if rec is None or rec.get("origin") != "friend":
            continue
        out.append(
            {"id": row["id"], "name": rec.get("name") or "", "backups_here": peer_link.allowed(rec, fed_backup.NEED)}
        )
    return sorted(out, key=lambda f: str(f["name"]).lower())


def _status() -> dict[str, Any]:
    from backend.services import usb_copy

    on = peer_link.friends_enabled()
    if not on:
        return {"on": False, "friends": [], "given": [], "to": [], "pools": [], "disks": []}
    disks = [{"path": d["path"], "name": d["name"], "free_bytes": d.get("free_bytes")} for d in usb_copy.disks()]
    return {
        "on": True,
        "friends": _friends(),
        "given": fed_backup.status(),
        "to": fed_backup_guest.status(),
        "pools": fed_backup.pools(),
        "disks": disks,
    }


@router.get("", dependencies=VIEW)
async def friends_backups():
    """The friends' boxes, the space given to each, this box's backups on theirs, the pools a space may
    go on and the USB disks plugged in (for a first copy or a copy out)."""
    return await _run(_status)


@router.put("/given/{peer}", dependencies=CHANGE)
async def friends_backups_give(
    body: FriendBackupGiveIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Gives a friend's box space here, or changes its size, hours, speed and tidying. 409 fed_no_trust
    when this box does not allow that box to keep backups here."""
    window = body.window.plain() if body.window else None
    args = (peer, body.gb, body.pool, window, body.mbit, body.untidy_ok, _actor(principal))
    return {"given": await _run(fed_backup.give, *args)}


@router.post("/given/{peer}/pause", dependencies=CHANGE)
async def friends_backups_pause(
    body: FriendBackupPauseIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Pauses (the server stops) or resumes a friend's space."""
    return {"given": await _run(fed_backup.pause, peer, body.on, _actor(principal))}


@router.delete("/given/{peer}", dependencies=CHANGE)
async def friends_backups_end(
    peer: str = Path(..., pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Stops giving that box space: its backup is kept 30 days, read only, then deleted."""
    return {"given": await _run(fed_backup.end, peer, "stopped", _actor(principal))}


@router.post("/given/{peer}/delete", dependencies=CHANGE)
async def friends_backups_delete(
    peer: str = Path(..., pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Deletes a friend's kept backup now (only after its space ended)."""
    await _run(fed_backup.delete_now, peer, _actor(principal))
    return {"status": "ok"}


@router.get("/given/{peer}/snapshots", dependencies=VIEW)
async def friends_backups_snapshots(peer: str = Path(..., pattern=PEER)):
    """The snapshots of that box's folder this box keeps (taken before each tidy, kept 30 days)."""
    return {"snapshots": await _run(fed_backup.snapshots, peer)}


@router.post("/given/{peer}/put-back", dependencies=CHANGE)
async def friends_backups_put_back(
    body: FriendBackupSnapshotIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Puts that box's backup back as it was in one of its snapshots, in a job."""
    return await _run(fed_backup.put_back, peer, body.snapshot, _actor(principal))


@router.post("/given/{peer}/take-in", dependencies=CHANGE)
async def friends_backups_take_in(
    body: FriendBackupDiskIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Takes in the first copy the friend made on a USB disk (only before its first backup), in a job."""
    return await _run(fed_backup.take_in, peer, body.path, _actor(principal))


@router.post("/given/{peer}/copy-out", dependencies=CHANGE)
async def friends_backups_copy_out(
    body: FriendBackupDiskIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Copies that box's backup (still encrypted) to a USB disk, to hand over, in a job."""
    return await _run(fed_backup.copy_out, peer, body.path, _actor(principal))


@router.put("/to/{peer}", dependencies=CHANGE)
async def friends_backups_start(
    body: FriendBackupStartIn,
    peer: str = Path(..., pattern=PEER),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Starts (or changes) this box's backup on a friend's box; with seed_disk the first copy goes to
    that USB disk. 404 fed_not_given when the friend's box gave no space."""
    window = body.window.plain() if body.window else None
    args = (peer, body.paths, body.apps, window, body.mbit, body.keep, body.seed_disk, _actor(principal))
    return {"to": await _run(fed_backup_guest.start, *args)}


@router.post("/to/{peer}/seeded", dependencies=CHANGE)
async def friends_backups_seeded(
    peer: str = Path(..., pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """The friend's box took in the first copy: the backup moves there and sends only changes."""
    return {"to": await _run(fed_backup_guest.seeded, peer, _actor(principal))}


@router.post("/to/{peer}/now", dependencies=CHANGE)
async def friends_backups_now(
    peer: str = Path(..., pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Starts a backup to that box now (outside its hours it stops at once and goes on in the next)."""
    try:
        return await asyncio.to_thread(offsite_backup.start_backup, fed_backup_guest.repo_id(peer), _actor(principal))
    except KeyError:
        raise ApiError(404, "No backup to that box here.", "fed_not_found") from None
    except offsite_backup.BusyError as e:
        raise ApiError(409, str(e), "fed_busy") from None


@router.post("/to/{peer}/tidy", dependencies=CHANGE)
async def friends_backups_tidy(peer: str = Path(..., pattern=PEER)):
    """Asks the friend's box for its tidy window and drops old versions there by this backup's rules.
    409 fed_not_due when the friend's box says it is not time yet."""
    return {"pruned": await _run(fed_backup_guest.tidy, peer)}


@router.delete("/to/{peer}", dependencies=CHANGE)
async def friends_backups_stop(
    peer: str = Path(..., pattern=PEER), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Stops backing up to that box (what it keeps stays until its owner ends the space)."""
    await _run(fed_backup_guest.stop, peer, _actor(principal))
    return {"status": "ok"}
