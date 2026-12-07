"""
Kiboto - SFTP Management REST API
Exposes status, toggles, configuration, and user permissions for inbound SFTP file sharing.
"""

import asyncio
import logging
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import require_scope
from backend.errors import ApiError, SaidError
from backend.services.sftp_engine import SFTPStatus, SFTPUser, get_sftp_engine

logger = logging.getLogger("Kiboto.SFTPApi")

router = APIRouter(tags=["SFTP File Sharing"])


class SFTPToggleRequest(BaseModel):
    enabled: bool


class SFTPUserCreateRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=32)
    display_name: str = ""
    password: str | None = None
    pubkey: str | None = None
    shares: list[str] = Field(default_factory=list)
    read_only: bool = False


@router.get(
    "/sftp/status",
    response_model=SFTPStatus,
    dependencies=[Depends(require_scope("shares:manage", "storage:read", "system:view"))],
)
async def get_sftp_status():
    """Returns operational status, port, sidecar state, and quick-connect info for SFTP."""
    engine = get_sftp_engine()
    return await asyncio.to_thread(engine.get_status)


@router.post(
    "/sftp/toggle",
    response_model=SFTPStatus,
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def toggle_sftp(req: SFTPToggleRequest):
    """Enables or disables the inbound SFTP service."""
    engine = get_sftp_engine()
    if req.enabled:
        try:
            return await asyncio.to_thread(engine.start)
        except SaidError as e:  # not on Kiboto OS yet
            raise ApiError(409, str(e), "not_on_kiboto_os", text=e.text) from e
    else:
        return await asyncio.to_thread(engine.stop)


class SFTPSettings(BaseModel):
    """What people set in the SFTP dialog (E11): the port and the ways to sign in."""

    port: int | None = Field(None, ge=1024, le=65535)
    allow_password_auth: bool | None = None
    allow_pubkey_auth: bool | None = None


SETTINGS_SHOWN = (
    "port",
    "allow_password_auth",
    "allow_pubkey_auth",
)


def _settings(cfg: dict[str, Any]) -> dict[str, Any]:
    return {name: cfg.get(name) for name in SETTINGS_SHOWN}


@router.get(
    "/sftp/config",
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def get_sftp_config():
    """The port and the ways to sign in."""
    engine = get_sftp_engine()
    return _settings(await asyncio.to_thread(engine.get_config))


@router.post(
    "/sftp/config",
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def update_sftp_config(req: SFTPSettings):
    """Saves the port and the ways to sign in. At least one way stays on, or nobody could sign in.
    A server that is on starts again: on the new port, and without the sign-ins rclone keeps."""
    engine = get_sftp_engine()
    updates = req.model_dump(exclude_none=True)
    merged = {**await asyncio.to_thread(engine.get_config), **updates}
    if not merged.get("allow_password_auth") and not merged.get("allow_pubkey_auth"):
        raise HTTPException(status_code=400, detail="Keep passwords or keys on: with both off, nobody could sign in.")
    cfg = await asyncio.to_thread(engine.save_config, updates)
    restarted = await asyncio.to_thread(engine.forget_sign_ins)
    return {"status": "ok", "config": _settings(cfg), "restarted": restarted}


@router.get(
    "/sftp/users",
    # the names are sign-in names: only for people who manage shares (SET-01)
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def list_sftp_users():
    """Lists configured SFTP users, authorized shares, and access levels."""
    engine = get_sftp_engine()
    users = await asyncio.to_thread(engine.list_users)
    # Mask passwords in response
    safe_users = []
    for u in users:
        item = dict(u)
        if item.get("password"):
            item["password"] = "********"
        safe_users.append(item)
    return safe_users


@router.post(
    "/sftp/users",
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def create_sftp_user(req: SFTPUserCreateRequest):
    """Creates a new dedicated SFTP user with designated share access."""
    engine = get_sftp_engine()
    if req.password:
        from backend.password_policy import password_problem

        problem = password_problem(req.password)
        if problem:
            raise ApiError(400, problem, error="weak_password", text=getattr(problem, "text", None))
    try:
        user = await asyncio.to_thread(engine.add_user, req.model_dump())
        item = dict(user)
        if item.get("password"):
            item["password"] = "********"
        return {"status": "ok", "user": item}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.error(f"[SFTP] Failed to add user: {e}")
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.delete(
    "/sftp/users/{username}",
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def delete_sftp_user(username: str):
    """Deletes an SFTP user and revokes their file transfer credentials."""
    engine = get_sftp_engine()
    ok = await asyncio.to_thread(engine.delete_user, username)
    if not ok:
        raise HTTPException(status_code=404, detail="User not found")
    from backend.services import file_sign_ins

    file_sign_ins.forget(username)  # rclone keeps a sign-in for minutes: the account would still open
    return {"status": "ok", "deleted": True}
