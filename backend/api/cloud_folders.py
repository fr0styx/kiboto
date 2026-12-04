"""Cloud folders and other servers in the File Explorer (ADR 0021).

- GET  /cloud/folders: what this person may open, with its state (connected, connects when opened,
  can't reach it), where deletes go, and whether they may connect an account of their own.
- POST /cloud/folders/open: mounts one when it is opened (unmounted again after 15 idle minutes).
- GET/PUT /cloud/folders/{name}/access: admins share a cloud folder with people and groups (F9).
- GET/PUT /cloud/kids: which kids may connect an account of their own (F11; off for each kid).
- /cloud/mine…: a person's own accounts, in their own settings file, signed in with the same
  OAuth flow as admins use (F10); never listed to anyone else.
- /cloud/servers…: other machines' NFS shares, Kiboto OS only (F12).
- POST /cloud/discover: "Look for computers on the network", home network only, on an admin's
  press (F13)."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.rate_limit import rate_limit
from backend.services import cloud_folders, path_access, remote_meta, remote_mounts

router = APIRouter(tags=["Cloud folders"])
ADMIN = Depends(require_scope("storage:admin", "shares:manage"))
READ = Depends(require_scope("shares:read", "storage:read", "storage:admin"))
OWN = Depends(require_scope("shares:user_write", "storage:admin", "shares:manage"))
NAME = r"^[a-zA-Z0-9_][a-zA-Z0-9_\-\.]{0,63}$"
OAUTH_PROVIDERS = ("drive", "onedrive", "dropbox", "box")


class CloudOpenRequest(BaseModel):
    name: str = Field(..., pattern=NAME)
    owner: str = Field("", max_length=64)


class CloudAccessRequest(BaseModel):
    access: dict[str, Any] = Field(default_factory=dict)
    auto_mount: bool = True
    read_only: bool = False


class CloudKidsRequest(BaseModel):
    allowed: list[str] = Field(default_factory=list, max_length=200)


class CloudMineRequest(BaseModel):
    name: str = Field(..., pattern=NAME)
    type: str = Field(..., pattern=r"^[a-z0-9]{1,16}$")
    parameters: dict[str, Any] = Field(default_factory=dict)


class CloudOAuthStart(BaseModel):
    provider_type: str = Field(..., pattern=r"^[a-z0-9]{1,16}$")


class CloudOAuthExchange(BaseModel):
    session_id: str = Field(..., max_length=128)
    redirect_url: str = Field(..., max_length=8192)


class CloudServerRequest(BaseModel):
    name: str = Field(..., pattern=NAME)
    server: str = Field(..., max_length=253)
    export: str = Field(..., max_length=1024)
    read_only: bool = False


def _who(principal: AuthenticatedPrincipal) -> tuple[str, str, bool]:
    return (
        (principal.username or "").lower(),
        str(principal.role_id or ""),
        path_access._is_files_admin(principal),
    )


@router.get("/cloud/folders", dependencies=[READ])
async def list_folders(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    from backend.services import nfs_client

    user, role, admin = _who(principal)
    folders = await asyncio.to_thread(cloud_folders.visible, user, role, admin)
    return {
        "folders": folders,
        "can_connect_own": remote_meta.may_connect_own(user, role),
        "is_admin": admin,
        "nfs_available": admin and nfs_client.available(),
        "idle_minutes": remote_mounts.IDLE_MINUTES,
    }


@router.post("/cloud/folders/open", dependencies=[READ])
async def open_folder(req: CloudOpenRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    user, role, admin = _who(principal)
    owner = req.owner.lower()
    if owner and owner != user:
        raise HTTPException(status_code=403, detail="This is another person's own cloud account.")
    if await asyncio.to_thread(cloud_folders.openable, user, role, admin, owner, req.name) == "none":
        raise HTTPException(status_code=404, detail="No cloud folder of that name is yours to open.")
    try:
        # a person's own account (not an admin's) is checked again before each mount (R5-SECSTORE-7)
        return await asyncio.to_thread(remote_mounts.open_remote, owner, req.name, admin)
    except (RuntimeError, ValueError, OSError) as e:
        raise remote_mounts.mount_error(req.name, e) from None


def _shared_exists(name: str) -> bool:
    import backend.config as config
    from backend.services.remote_guard import conf_sections

    return name in conf_sections(config.RCLONE_CONFIG_FILE) or remote_meta.server(name) is not None


@router.get("/cloud/folders/{name}/access", dependencies=[ADMIN])
async def get_access(name: str) -> dict[str, Any]:
    from backend.services.people_groups import list_groups
    from backend.users_db import list_users

    if not _shared_exists(name):
        raise HTTPException(status_code=404, detail="No cloud folder of that name.")
    rec = remote_meta.record(name)
    people = [
        {"username": str(u.get("username") or "").lower(), "role_id": str(u.get("role_id") or "")}
        for u in await asyncio.to_thread(list_users)
        if u.get("username")
    ]
    return {
        "name": name,
        "access": remote_meta.clean_access(rec.get("access")),
        "auto_mount": rec.get("auto_mount") is not False,
        "read_only": bool(rec.get("read_only")),
        "people": people,
        "groups": sorted(list_groups()),
    }


@router.put("/cloud/folders/{name}/access", dependencies=[ADMIN])
async def put_access(name: str, req: CloudAccessRequest) -> dict[str, Any]:
    from backend.services import share_access

    if not _shared_exists(name) or name == remote_meta.PEOPLE:
        raise HTTPException(status_code=404, detail="No cloud folder of that name.")

    def apply(data: dict[str, Any]) -> None:
        group = "servers" if name in data["servers"] else "remotes"
        entry = dict(data[group].get(name) or {})
        entry.update(access=remote_meta.clean_access(req.access), auto_mount=req.auto_mount, read_only=req.read_only)
        data[group][name] = entry

    await asyncio.to_thread(remote_meta.change, apply)
    share_access.invalidate()
    return {"status": "ok", "name": name, "access": remote_meta.clean_access(req.access)}


@router.get("/cloud/kids", dependencies=[ADMIN])
async def get_kids() -> dict[str, Any]:
    from backend.users_db import list_users

    allowed = set(remote_meta.load()["kids_allowed"])
    kids = [
        str(u.get("username") or "").lower() for u in await asyncio.to_thread(list_users) if u.get("role_id") == "kid"
    ]
    return {"kids": [{"username": k, "allowed": k in allowed} for k in sorted(kids) if k]}


@router.put("/cloud/kids", dependencies=[ADMIN])
async def put_kids(req: CloudKidsRequest) -> dict[str, Any]:
    from backend.services import share_access

    allowed = sorted({k.lower() for k in req.allowed if remote_meta.USER_NAME.fullmatch(k)})
    await asyncio.to_thread(remote_meta.change, lambda d: d.update(kids_allowed=allowed))
    share_access.invalidate()
    return {"status": "ok", "allowed": allowed}


def _may_own(principal: AuthenticatedPrincipal) -> str:
    user, role, _admin = _who(principal)
    if not remote_meta.may_connect_own(user, role):
        raise HTTPException(status_code=403, detail="An admin has not allowed you to connect a cloud account.")
    return user


def _own_token(params: dict[str, Any], user: str) -> dict[str, Any]:
    """The OAuth token of a sign-in this person started, never anyone else's."""
    import backend.api.remotes as remotes_api

    params = dict(params)
    tok = params.get("token")
    if isinstance(tok, str) and tok.startswith("********"):
        sid = tok.split("oauth_ref:", 1)[1].strip() if "oauth_ref:" in tok else ""
        session = remotes_api._ACTIVE_OAUTH_SESSIONS.get(sid) or {}
        if not sid or session.get("owner") != user or not session.get("token"):
            raise HTTPException(status_code=400, detail="Sign in to the cloud account again.")
        params["token"] = session["token"]
    return params


@router.post("/cloud/mine", dependencies=[OWN])
async def connect_mine(req: CloudMineRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services import rclone_engine, share_access

    user = _may_own(principal)
    params = _own_token(req.parameters, user)
    try:
        if not _who(principal)[2]:  # an admin's own account may reach this machine; nobody else's
            await asyncio.to_thread(rclone_engine.check_away_from_here, params)
        res = await asyncio.to_thread(rclone_engine.person_engine(user).create_remote, req.name, req.type, params)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    share_access.invalidate()
    return {**res, "path": remote_meta.personal_path(user, req.name)}


@router.delete("/cloud/mine/{name}", dependencies=[OWN])
async def remove_mine(name: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services import rclone_engine, share_access

    user, _role, _admin = _who(principal)
    if name not in remote_meta.person_remotes(user):
        raise HTTPException(status_code=404, detail="No cloud account of yours has that name.")
    res = await asyncio.to_thread(rclone_engine.person_engine(user).delete_remote, name)
    share_access.invalidate()
    return res


def _own_session(session_id: str, user: str) -> None:
    import backend.api.remotes as remotes_api

    if (remotes_api._ACTIVE_OAUTH_SESSIONS.get(session_id) or {}).get("owner") != user:
        raise HTTPException(status_code=404, detail="No sign-in of yours has that number.")


@router.post("/cloud/mine/oauth/start", dependencies=[OWN, Depends(rate_limit("cloud.oauth", 6, 600))])
async def oauth_start(req: CloudOAuthStart, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A sign-in of this person's own: it ends only their own earlier one, and waits (409) while
    someone else's is running (rclone's sign-in has one fixed port)."""
    import backend.api.remotes as remotes_api

    user = _may_own(principal)
    if req.provider_type not in OAUTH_PROVIDERS:
        raise HTTPException(status_code=400, detail="This kind of account signs in with its own fields.")
    return await remotes_api.start_session_for(
        remotes_api.OAuthStartRequest(provider_type=req.provider_type, client_id=None, client_secret=None),
        user,
        _who(principal)[2],  # an administrator's start ends a non-administrator's unfinished one
    )


@router.post("/cloud/mine/oauth/exchange", dependencies=[OWN])
async def oauth_exchange(req: CloudOAuthExchange, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    import backend.api.remotes as remotes_api

    _own_session(req.session_id, _may_own(principal))
    return await remotes_api._execute_code_exchange(req.session_id, req.redirect_url)


@router.get("/cloud/mine/oauth/status/{session_id}", dependencies=[OWN])
async def oauth_status(session_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    import backend.api.remotes as remotes_api

    _own_session(session_id, _may_own(principal))
    return await remotes_api.get_oauth_session_status(session_id)


@router.delete("/cloud/mine/oauth/{session_id}", dependencies=[OWN])
def oauth_cancel(session_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Ends a sign-in of this person's own that they gave up on (the dialog was closed)."""
    import backend.api.remotes as remotes_api

    _own_session(session_id, _may_own(principal))
    remotes_api._end_session(session_id)
    return {"status": "ok"}


def _nfs_or_refuse() -> Any:
    from backend.services import nfs_client

    if not nfs_client.available():
        raise HTTPException(status_code=400, detail="Folders of other computers by NFS need Kiboto OS.")
    return nfs_client


@router.post("/cloud/servers", dependencies=[ADMIN])
async def add_server(req: CloudServerRequest) -> dict[str, Any]:
    nfs = _nfs_or_refuse()
    try:
        name = nfs.check_name(req.name)
        host = await asyncio.to_thread(nfs.check_server, req.server)
        export = nfs.check_export(req.export)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if _shared_exists(name) and remote_meta.server(name) is None:
        raise HTTPException(status_code=409, detail="A cloud drive has this name already.")

    def apply(data: dict[str, Any]) -> None:
        old = data["servers"].get(name) or {}
        data["servers"][name] = {
            "kind": "nfs",
            "server": host,
            "export": export,
            "read_only": req.read_only,
            "access": remote_meta.clean_access(old.get("access")),
            "auto_mount": old.get("auto_mount") is not False,
        }

    await asyncio.to_thread(remote_meta.change, apply)
    return {"status": "ok", "name": name, "path": os.path.join(remote_meta.remotes_root(), name)}


@router.delete("/cloud/servers/{name}", dependencies=[ADMIN])
async def remove_server(name: str) -> dict[str, Any]:
    from backend.services import share_access

    nfs = _nfs_or_refuse()
    if remote_meta.server(name) is None:
        raise HTTPException(status_code=404, detail="No server of that name.")
    if await asyncio.to_thread(nfs.is_mounted, name):
        await asyncio.to_thread(nfs.unmount, name)

    def apply(data: dict[str, Any]) -> None:
        data["servers"].pop(name, None)
        data["mounted"] = [n for n in data["mounted"] if n != name]

    await asyncio.to_thread(remote_meta.change, apply)
    share_access.invalidate()
    return {"status": "ok", "deleted": name}


@router.get("/cloud/servers/exports", dependencies=[ADMIN])
async def server_exports(server: str) -> dict[str, Any]:
    nfs = _nfs_or_refuse()
    try:
        return {"server": server, "exports": await asyncio.to_thread(nfs.exports, server)}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.post("/cloud/discover", dependencies=[ADMIN])
async def discover() -> dict[str, Any]:
    from backend.services import net_discover

    return {"machines": await asyncio.to_thread(net_discover.discover)}
