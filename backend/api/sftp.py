"""
Kiboto - SFTP Management REST API
Exposes status, toggles, configuration, and user permissions for inbound SFTP file sharing.
"""

import asyncio
import logging
import os
import re
import sqlite3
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
        item.update(_where(item))
        safe_users.append(item)
    return safe_users


def _is_person(name: str) -> bool:
    """Whether a Kiboto account has this name. An SFTP account named like a person shared their
    sign-in name, and one made before the person could open their folder (OS10-SEC-3)."""
    from backend.users_db import get_user_by_username

    clean = re.sub(r"[^a-zA-Z0-9_-]+", "", (name or "").strip().lower())  # as the account is stored
    try:
        return bool(clean and get_user_by_username(clean))
    except sqlite3.Error:
        return True  # can't tell: the name is refused rather than shadowing a person


def _where(user: dict) -> dict:
    """What the list shows of an account's folders: `home_dir`, where it lands; `covers_homes` for
    an account made before OS10-SEC-3 with a folder holding people's private folders, which is no
    longer served; `named_like_person` for one made before with no folders whose name a person now
    has, which lands in its own folder instead of homes/<name> (its files were not moved)."""
    from backend import config
    from backend.services import share_homes
    from backend.services.rclone_auth_proxy import sftp_no_folder_root

    pool = getattr(config, "POOL_PATH", "/mnt/user")
    shares = [str(s) for s in user.get("shares") or []]
    full = [s if os.path.isabs(s) else os.path.join(pool, s) for s in shares]
    shadows = not full and not user.get("own_folder") and _is_person(str(user.get("username") or ""))
    return {
        "home_dir": ", ".join(full) if full else sftp_no_folder_root(pool, user, shadows),
        "covers_homes": any(share_homes.covers(p) for p in full),
        "named_like_person": shadows,
    }


@router.post(
    "/sftp/users",
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def create_sftp_user(req: SFTPUserCreateRequest):
    """Creates a new dedicated SFTP user with designated share access."""
    engine = get_sftp_engine()
    if _is_person(req.username):
        raise HTTPException(
            status_code=400,
            detail="That is the name of a person in Kiboto. Choose another name: "
            "a person signs in to SFTP with their own Kiboto account.",
        )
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
