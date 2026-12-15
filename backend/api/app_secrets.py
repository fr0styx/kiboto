"""An app's passwords, shown on its page in App Center after an administrator's password (owner
14 Dec): the Compose file and .env of a stack, a container's Compose file, a container's
environment. Administrators and app managers only (containers:manage); see
backend/services/secrets_shown.py for what is kept (nothing) and logged (who, never what)."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from backend.auth import CLIENT_IP_CTX, CLIENT_UA_CTX, AuthenticatedPrincipal, get_current_principal, require_scope
from backend.services import secrets_shown

router = APIRouter(tags=["Docker Containers & Stacks"])
MANAGE = Depends(require_scope("containers:manage"))
_NAME = re.compile(r"^[a-zA-Z0-9_.-]{1,128}$")


class AdminPassword(BaseModel):
    """An administrator's password (and code); someone who is not an administrator names the
    administrator whose password it is. The same fields as a terminal's permit asks for."""

    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=32)
    admin_name: str = Field(default="", max_length=128)


def _answer(app: str, principal: Any):
    """The 409 the page knows (the administrator's password dialog), before any secret is sent."""
    from backend.errors import error_response
    from backend.services import elevation_password
    from backend.services.operator_mounts import is_admin

    own = is_admin(principal)
    return error_response(
        409,
        f"An administrator's password is needed to show the passwords of {app}.",
        error=elevation_password.ERROR,
        app=app,
        reasons=[],
        code_needed=elevation_password.has_code(principal.user_id) if own and principal.user_id else False,
        admin_name_needed=not own,
        headers=secrets_shown.NO_STORE,
    )


def _allowed(app: str, password: str, code: str, admin_name: str, principal: Any, ip: str = "", agent: str = ""):
    """None when the password is an administrator's (the security log then says who saw the passwords
    of which app, and who allowed it); otherwise the answer to send instead. A wrong password raises
    the 403 the dialog shows (check_for)."""
    from backend.api.elevation_auth import check_for
    from backend.services import elevation_password, operator_mounts
    from backend.users_db import log_security_event

    if password:
        reauth = check_for(principal, password, code, admin_name)
        if operator_mounts.admin_confirmed(reauth):
            elevation_password.used(reauth)  # a recovery code given is used up
            log_security_event(
                secrets_shown.EVENT,
                "success",
                actor_id=principal.user_id,
                actor_username=principal.username,
                actor_ip=ip or None,
                actor_user_agent=agent or None,
                details={"app": app, "allowed_by": reauth.user_id},
            )
            return None
    return _answer(app, principal)


def _name_ok(name: str, what: str) -> None:
    if not _NAME.match(name or ""):
        raise HTTPException(status_code=400, detail=f"Invalid {what}")


async def _gate(app: str, req: Any, principal: AuthenticatedPrincipal) -> Any:
    return await asyncio.to_thread(
        _allowed,
        app,
        req.current_password,
        req.mfa_code,
        req.admin_name,
        principal,
        CLIENT_IP_CTX.get() or "",
        CLIENT_UA_CTX.get() or "",
    )


@router.post("/docker/stacks/{stack_name}/shown", dependencies=[MANAGE])
async def post_stack_secrets_shown(
    stack_name: str,
    response: Response,
    req: AdminPassword | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> Any:
    """The stack's Compose file and .env as they are on disk, passwords included ({compose_yaml,
    env_content, secrets_shown}), after an administrator's password (409 asks for it). Never cached."""
    _name_ok(stack_name, "stack name")
    refused = await _gate(stack_name, req or AdminPassword(), principal)
    if refused is not None:
        return refused
    from backend.services.docker_stacks import get_stack_details

    details = await asyncio.to_thread(get_stack_details, stack_name)
    if not details.get("containers") and not details.get("has_real_file"):
        raise HTTPException(status_code=404, detail=f"Stack '{stack_name}' not found")
    response.headers.update(secrets_shown.NO_STORE)
    return {
        "compose_yaml": details.get("compose_yaml") or "",
        "env_content": details.get("env_content") or "",
        "secrets_shown": True,
    }


@router.post("/docker/containers/{container_id}/compose/shown", dependencies=[MANAGE])
async def post_container_compose_shown(
    container_id: str,
    response: Response,
    req: AdminPassword | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> Any:
    """The container's Compose file with its passwords (the file on disk when there is one), after an
    administrator's password (409 asks for it). Never cached."""
    _name_ok(container_id, "container ID or name")
    refused = await _gate(container_id, req or AdminPassword(), principal)
    if refused is not None:
        return refused
    from backend.services.compose_synthesizer import get_container_compose_data

    data = await asyncio.to_thread(get_container_compose_data, container_id, allow_unmasked=True)
    if "error" in data:
        raise HTTPException(status_code=404, detail=data["error"])
    response.headers.update(secrets_shown.NO_STORE)
    return data


@router.post("/docker/containers/{container_id}/details/shown", dependencies=[MANAGE])
async def post_container_env_shown(
    container_id: str,
    response: Response,
    req: AdminPassword | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> Any:
    """The container's environment and command with their passwords ({env, command}), after an
    administrator's password (409 asks for it). Never cached."""
    _name_ok(container_id, "container ID or name")
    refused = await _gate(container_id, req or AdminPassword(), principal)
    if refused is not None:
        return refused
    from backend.services.compose_synthesizer import get_container_full_details

    data = await asyncio.to_thread(get_container_full_details, container_id, allow_unmasked=True)
    if "error" in data:
        raise HTTPException(status_code=404, detail=data["error"])
    response.headers.update(secrets_shown.NO_STORE)
    return {"env": data.get("env") or [], "command": (data.get("overview") or {}).get("command", "")}
