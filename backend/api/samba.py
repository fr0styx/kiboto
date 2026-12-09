"""
Kiboto - Samba Management API Routes
Provides REST endpoints to query and manage Samba (SMB/CIFS) service,
shares, configuration, and macOS Time Machine integration.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, require_scope
from backend.confirmations import require_confirmation
from backend.errors import ApiError, SaidError
from backend.hardware.pal_storage import (
    PlatformType,
    StoragePlatformDetector,
    get_storage_platform,
)
from backend.services import nas_name
from backend.services.samba_engine import (
    SambaShareConfig,
    SambaStatus,
    get_samba_engine,
)

router = APIRouter(prefix="/samba", tags=["Samba File Sharing"])


@router.get(
    "/status",
    response_model=SambaStatus,
    dependencies=[Depends(require_scope("shares:manage", "storage:read", "system:view"))],
)
def get_samba_status(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> SambaStatus:
    """Returns current runtime status of Samba service and sidecar; after settings came back on
    Kiboto OS, who can't use the shares from other computers yet (names for those who manage people)."""
    engine = get_samba_engine()
    status = engine.get_status()
    from backend.services import smb_after_move

    waiting = smb_after_move.waiting()
    if waiting:
        if principal.has_scope("users:read"):
            status.after_restore_waiting = waiting
        if principal.username in waiting:
            from backend.users_db import get_user_by_username

            user = get_user_by_username(principal.username) or {"username": principal.username}
            status.after_restore_me = smb_after_move.note_for(user)
    return status


@router.get(
    "/shares",
    response_model=list[SambaShareConfig],
    dependencies=[Depends(require_scope("shares:manage", "storage:read"))],
)
def get_samba_shares() -> list[SambaShareConfig]:
    """Returns all configured Samba shares."""
    engine = get_samba_engine()
    return engine.list_shares()


@router.post("/shares", response_model=SambaShareConfig, dependencies=[Depends(require_scope("shares:manage"))])
def create_or_update_samba_share(share: SambaShareConfig) -> SambaShareConfig:
    """Creates or updates a Samba share."""
    pal = get_storage_platform()
    if pal.get_capabilities().is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Observer Mode active: Samba shares on {pal.get_platform_type().value} must be configured in host OS.",
        )
    from backend.hardware.pal import system_disk

    try:
        engine = get_samba_engine()
        problem = system_disk.new_share_problem(share.path) if engine.get_share(share.name) is None else None
        if problem:
            raise SaidError(*problem)
        saved = engine.add_or_update_share(share)
        nas_name.refresh()  # a Time Machine share is announced to Macs (FEAT-09)
        return saved
    except SaidError as e:  # in the reader's language (a share over private folders, FM-25a)
        raise ApiError(400, str(e), "invalid_share", text=e.text) from e
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete(
    "/shares/{name}",
    dependencies=[Depends(require_scope("shares:manage")), Depends(require_confirmation("share.delete"))],
)
def delete_samba_share(name: str) -> dict[str, Any]:
    """Deletes a configured Samba share."""
    pal = get_storage_platform()
    if pal.get_capabilities().is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Observer Mode active: Modifying host shares on {pal.get_platform_type().value} from container is forbidden.",
        )
    engine = get_samba_engine()
    if engine.remove_share(name):
        nas_name.refresh()
        return {"status": "deleted", "name": name}
    raise HTTPException(status_code=404, detail=f"Share '{name}' not found")


@router.get("/config", dependencies=[Depends(require_scope("shares:manage", "storage:admin"))])
def get_samba_config() -> Response:
    """Returns current smb.conf text."""
    engine = get_samba_engine()
    conf_text = engine.get_config_text()
    return Response(content=conf_text, media_type="text/plain")


@router.post("/reload", dependencies=[Depends(require_scope("shares:manage"))])
def reload_samba_service() -> dict[str, Any]:
    """Reloads Samba service configuration."""
    engine = get_samba_engine()
    success = engine.reload_service()
    return {"status": "reloaded" if success else "triggered", "success": success}


@router.get(
    "/sessions",
    dependencies=[Depends(require_scope("shares:manage", "storage:read"))],
)
def get_samba_sessions() -> dict[str, Any]:
    """Returns active SMB client sessions, connected shares, protocol/encryption, and open files."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import smb_sessions

    pal = get_storage_platform()
    caps = pal.get_capabilities()
    if caps.is_observer_mode:
        return {
            "supported": False,
            "editable": False,
            "version": "",
            "session_count": 0,
            "open_file_count": 0,
            "sessions": [],
            "open_files": [],
        }
    try:
        data = smb_sessions.list_sessions()
    except RuntimeError as e:
        logger.error("[SambaAPI] List SMB sessions failed: %s", one_line(str(e)))
        raise HTTPException(status_code=500, detail="Could not read active SMB sessions.") from e
    data["editable"] = bool(data.get("supported") and caps.can_manage_shares)
    return data


@router.post(
    "/sessions/{pid}/disconnect",
    dependencies=[Depends(require_scope("shares:manage"))],
)
def disconnect_samba_session(
    pid: int,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Disconnects an active SMB client session by verified smbd PID."""
    from backend.config import logger
    from backend.logging_config import one_line
    from backend.services import smb_sessions
    from backend.users_db import log_security_event

    pal = get_storage_platform()
    if pal.get_capabilities().is_observer_mode:
        raise HTTPException(
            status_code=403,
            detail=f"Observer Mode active: SMB sessions on {pal.get_platform_type().value} are managed by the host OS.",
        )
    try:
        res = smb_sessions.disconnect_session(pid)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        logger.error("[SambaAPI] Disconnect SMB session failed: %s", one_line(str(e)))
        raise HTTPException(status_code=409, detail="Could not disconnect SMB session.") from e
    res["editable"] = True
    log_security_event(
        "samba.session_disconnect",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"pid": pid},
    )
    return res
