"""Encrypting a shared folder that has files, by copying (services/folder_convert.py): check it and
its free space, start the copy with the new folder's password, go on, stop, switch over, or keep
the copy as a shared folder of its own. Administrators who manage shares only. Starting it and
switching over are written to the security log, with no secret."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, require_scope
from backend.errors import ApiError
from backend.rate_limit import rate_limit

router = APIRouter(prefix="/storage/shares", tags=["Storage"])
ADMIN = Depends(require_scope("shares:manage"))
SECRET_LIMIT = Depends(rate_limit("encshare.convert", 5, 60))


class EncryptCopyStartIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)  # the encrypted folder's own password


class EncryptCopyGoOnIn(BaseModel):
    secret: str = Field(default="", max_length=256)  # the copy's password or recovery key, when it is locked


def _call(fn: Any, *args: Any) -> Any:
    from backend.services.encrypted_shares import EncryptedShareError
    from backend.services.folder_convert import ConvertError

    try:
        return fn(*args)
    except KeyError:
        raise HTTPException(status_code=404, detail="There is no such shared folder.") from None
    except (ConvertError, EncryptedShareError) as e:
        status = 429 if e.key == "rate_limited" else 403 if e.key == "wrong_secret" else 409
        raise ApiError(status, str(e), f"encconv_{e.key}") from None
    except ValueError as e:
        raise ApiError(400, str(e), "encconv_invalid") from None


def _logged(event: str, request: Request, principal: AuthenticatedPrincipal, name: str, ok: bool) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        event,
        "success" if ok else "failure",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"share": name},
    )


async def _logged_call(event: str, request: Request, principal: AuthenticatedPrincipal, name: str, *call: Any) -> Any:
    from starlette.exceptions import HTTPException as Refused

    try:
        done = await asyncio.to_thread(_call, *call)
    except Refused:
        await asyncio.to_thread(_logged, event, request, principal, name, False)
        raise
    await asyncio.to_thread(_logged, event, request, principal, name, True)
    return done


@router.get("/{name}/encrypt-copy", dependencies=[ADMIN])
async def get_encrypt_copy(name: str) -> dict[str, Any]:
    """Where encrypting this shared folder by copying stands; {"state": ""} when it was never started."""
    from backend.services import folder_convert

    return await asyncio.to_thread(lambda: folder_convert.status(name) or {"state": ""})


@router.post("/{name}/encrypt-copy/check", dependencies=[ADMIN])
async def post_encrypt_copy_check(
    name: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Refuses what can't be encrypted, then counts the files and checks the pool has room for a copy
    (a job)."""
    from backend.services import folder_convert

    return await asyncio.to_thread(_call, folder_convert.start_check, name, principal.username or "")


@router.post("/{name}/encrypt-copy/start", dependencies=[ADMIN, SECRET_LIMIT])
async def post_encrypt_copy_start(
    name: str,
    req: EncryptCopyStartIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Makes the encrypted folder with this password and starts copying into it. The answer carries
    its recovery key, shown this once."""
    from backend.services import folder_convert

    by = principal.username or ""
    call = (folder_convert.begin, name, req.password, by)
    return await _logged_call("storage.share_encrypt_started", request, principal, name, *call)


@router.post("/{name}/encrypt-copy/continue", dependencies=[ADMIN, SECRET_LIMIT])
async def post_encrypt_copy_continue(
    name: str, req: EncryptCopyGoOnIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Goes on with a stopped or failed copy, unlocking the copy first when it is locked."""
    from backend.services import folder_convert

    return await asyncio.to_thread(_call, folder_convert.go_on, name, principal.username or "", req.secret)


@router.post("/{name}/encrypt-copy/switch", dependencies=[ADMIN])
async def post_encrypt_copy_switch(
    name: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Switches the shared folder over to its checked encrypted copy (a job). The old folder is kept."""
    from backend.services import folder_convert

    call = (folder_convert.switch, name, principal.username or "")
    return await _logged_call("storage.share_encrypt_switched", request, principal, name, *call)


@router.post("/{name}/encrypt-copy/cancel", dependencies=[ADMIN])
async def post_encrypt_copy_cancel(name: str) -> dict[str, Any]:
    """Stops what is running; the copy goes on later from where it stopped."""
    from backend.services import folder_convert

    return await asyncio.to_thread(_call, folder_convert.cancel, name)


@router.post("/{name}/encrypt-copy/keep", dependencies=[ADMIN])
async def post_encrypt_copy_keep(name: str) -> dict[str, Any]:
    """Keeps a copy that was not switched to as a shared folder of its own; nothing is deleted."""
    from backend.services import folder_convert

    return await asyncio.to_thread(_call, folder_convert.keep_copy, name)


@router.delete("/{name}/encrypt-copy", dependencies=[ADMIN])
async def delete_encrypt_copy(name: str) -> dict[str, Any]:
    """Puts away a check or a finished switch-over; a copy not switched to is never put away so."""
    from backend.services import folder_convert

    return {"dismissed": await asyncio.to_thread(_call, folder_convert.dismiss, name)}
