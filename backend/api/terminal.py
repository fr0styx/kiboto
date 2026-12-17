"""Admin-gated Terminal API (Wave 1: Terminal app).

Provides target discovery (host shell + running containers), opt-in Companion host-shell
settings, password/MFA-elevated single-use host-shell permits, and the interactive host PTY
WebSocket endpoint with History security audit logging.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import BaseModel, Field

from backend import docker_client, page_key, runtime
from backend.auth import (
    CLIENT_IP_CTX,
    CLIENT_UA_CTX,
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    get_current_session,
    is_person_session,
    query_credential_allowed,
    refuse_unless_person,
    require_scope,
    session_cookie,
    validate_websocket_origin,
    websocket_held_back,
)
from backend.errors import ApiError, error_response
from backend.services import elevation_password, host_terminal, terminal_snippets
from backend.services.operator_mounts import is_admin
from backend.users_db import log_security_event

router = APIRouter(tags=["Terminal"])

ADMIN = Depends(require_scope("system:config"))


class TerminalContainerTarget(BaseModel):
    id: str
    name: str
    image: str = ""
    status: str = ""
    state: str = ""


class QuickCheckItem(BaseModel):
    id: str
    label: str
    cmd: str
    scope: str = "both"


class TerminalTargetsResponse(BaseModel):
    edition: str
    host_shell_available: bool
    host_shell_enabled: bool
    idle_timeout_seconds: int
    max_tabs: int
    containers: list[TerminalContainerTarget] = Field(default_factory=list)
    quick_checks: list[QuickCheckItem] = Field(default_factory=list)


class TerminalSettingsRequest(BaseModel):
    host_shell_enabled: bool | None = None
    idle_timeout_seconds: int | None = Field(default=None, ge=60, le=3600)
    current_password: str = ""
    mfa_code: str = ""


class TerminalSettingsResponse(BaseModel):
    host_shell_enabled: bool
    idle_timeout_seconds: int


class HostPermitRequest(BaseModel):
    current_password: str = ""
    mfa_code: str = ""


class HostPermitResponse(BaseModel):
    permit: str
    expires_in: int = host_terminal.PERMIT_SECONDS


class TerminalSnippetItem(BaseModel):
    id: str
    title: str
    cmd: str
    scope: str = "both"
    created_at: int = 0
    updated_at: int = 0


class TerminalSnippetsResponse(BaseModel):
    snippets: list[TerminalSnippetItem] = Field(default_factory=list)
    max_snippets: int = terminal_snippets.MAX_SNIPPETS_PER_USER


class TerminalSnippetRequest(BaseModel):
    title: str
    cmd: str
    scope: str = "both"


class TerminalSnippetDeleteResponse(BaseModel):
    deleted: bool = True
    id: str


def _is_terminal_admin(principal: AuthenticatedPrincipal | None, *, allow_stream_ticket: bool = False) -> bool:
    if not principal:
        return False
    raw = getattr(principal, "raw_data", None) or {}
    if (
        getattr(principal, "is_api_token", False)
        or raw.get("is_api_token")
        or getattr(principal, "is_system", False)
        or raw.get("is_system")
        or getattr(principal, "is_console_ticket", False)
        or raw.get("is_console_ticket")
    ):
        return False
    if not allow_stream_ticket and not is_person_session(principal):
        return False
    if not is_admin(principal):
        return False
    return getattr(principal, "role_id", "") == "admin" or principal.has_scope("*")


def _require_admin(principal: AuthenticatedPrincipal) -> None:
    refuse_unless_person(principal)
    if not _is_terminal_admin(principal):
        raise HTTPException(status_code=403, detail="Only administrators can open Terminal.")


def _needs_password_response(principal: AuthenticatedPrincipal, app_label: str, reason: str) -> Any:
    return error_response(
        409,
        reason,
        error="elevation_needs_password",
        extra={
            "app": app_label,
            "reasons": [reason],
            "code_needed": elevation_password.has_code(principal.user_id),
        },
    )


def _list_running_containers() -> list[TerminalContainerTarget]:
    try:
        status, payload = docker_client.request("GET", "/containers/json?all=0", timeout=4.0)
    except docker_client.DockerUnavailable:
        return []
    if status != 200 or not isinstance(payload, list):
        return []
    out: list[TerminalContainerTarget] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("Id") or "")[:12]
        names = item.get("Names") or []
        raw_name = str(names[0] if isinstance(names, list) and names else cid).lstrip("/")
        if not cid:
            continue
        out.append(
            TerminalContainerTarget(
                id=cid,
                name=raw_name or cid,
                image=str(item.get("Image") or ""),
                status=str(item.get("Status") or ""),
                state=str(item.get("State") or "running"),
            )
        )
    out.sort(key=lambda c: c.name.lower())
    return out


async def _authenticate_ws(websocket: WebSocket) -> Any:
    raw_query = websocket.query_params.get("ticket") or websocket.query_params.get("token") or ""
    allowed_query = query_credential_allowed(raw_query)
    # Accept only short-lived single-use stream tickets (zst_) in query params (SEC-16 / ADR 0025);
    # reject long-lived session tokens and VM console tickets.
    query_token = allowed_query if allowed_query.startswith("zst_") else ""
    cookie_token = (
        session_cookie(websocket.cookies)
        or websocket.cookies.get("session_token")
        or websocket.cookies.get("zat_token")
        or ""
    )
    token = query_token or cookie_token
    if not token:
        return None
    is_cookie_auth = bool(not query_token and cookie_token)

    if not validate_websocket_origin(websocket, is_cookie_auth=is_cookie_auth):
        return None
    if page_key.websocket_refused(token, is_cookie_auth):
        return None

    # Use get_current_session only so signin_hours (COMP-13) is strictly enforced.
    sess = await asyncio.to_thread(get_current_session, token)
    if not sess:
        return None
    principal = AuthenticatedPrincipal(sess)
    if not _is_terminal_admin(principal, allow_stream_ticket=True):
        return None
    return await websocket_held_back(websocket, sess) or principal


@router.get("/terminal/targets", dependencies=[ADMIN], response_model=TerminalTargetsResponse)
async def get_terminal_targets(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalTargetsResponse:
    """Lists available shell targets (host shell + running containers) for the Terminal app."""
    _require_admin(principal)
    cfg = await asyncio.to_thread(host_terminal.load_settings)
    containers = await asyncio.to_thread(_list_running_containers)
    return TerminalTargetsResponse(
        edition=runtime.edition(),
        host_shell_available=True,
        host_shell_enabled=bool(cfg["host_shell_enabled"]),
        idle_timeout_seconds=int(cfg["idle_timeout_seconds"]),
        max_tabs=host_terminal.MAX_TABS,
        containers=containers,
        quick_checks=[QuickCheckItem(**c) for c in host_terminal.QUICK_CHECKS],
    )


@router.put("/terminal/settings", dependencies=[ADMIN], response_model=TerminalSettingsResponse)
async def put_terminal_settings(
    req: TerminalSettingsRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Updates opt-in host shell availability and idle timeout (enabling requires admin re-auth)."""
    _require_admin(principal)
    cur = await asyncio.to_thread(host_terminal.load_settings)
    next_enabled = cur["host_shell_enabled"] if req.host_shell_enabled is None else bool(req.host_shell_enabled)
    next_idle = cur["idle_timeout_seconds"] if req.idle_timeout_seconds is None else int(req.idle_timeout_seconds)

    if next_enabled and not cur["host_shell_enabled"]:
        if not req.current_password:
            return _needs_password_response(
                principal,
                "Terminal",
                "Enabling the host shell requires your administrator password.",
            )
        from backend.api.elevation_auth import check_person

        await asyncio.to_thread(check_person, principal, req.current_password, req.mfa_code)

    saved = await asyncio.to_thread(host_terminal.save_settings, next_enabled, next_idle)
    await asyncio.to_thread(
        log_security_event,
        "terminal.settings.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details=saved,
    )
    return TerminalSettingsResponse(**saved)


@router.post("/terminal/host/permit", dependencies=[ADMIN], response_model=HostPermitResponse)
async def post_host_terminal_permit(
    req: HostPermitRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Verifies an administrator's password (+ MFA) and issues a 60-second host shell permit."""
    _require_admin(principal)
    cfg = await asyncio.to_thread(host_terminal.load_settings)
    if not cfg["host_shell_enabled"]:
        raise ApiError(
            403,
            "Host shell is turned off. Enable it in Terminal settings first.",
            "host_shell_disabled",
        )
    if not req.current_password:
        return _needs_password_response(
            principal,
            "Host shell",
            "Opening a host shell requires your administrator password.",
        )
    from backend.api.elevation_auth import check_person

    await asyncio.to_thread(check_person, principal, req.current_password, req.mfa_code)
    permit = host_terminal.issue_permit(principal.user_id)
    await asyncio.to_thread(
        log_security_event,
        "terminal.host.allowed",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details={"edition": runtime.edition()},
    )
    return HostPermitResponse(permit=permit, expires_in=host_terminal.PERMIT_SECONDS)


@router.websocket("/terminal/host/ws")
async def websocket_host_terminal(websocket: WebSocket) -> None:
    """Interactive admin host PTY terminal over WebSocket (ticket + elevated permit required)."""
    principal = await _authenticate_ws(websocket)
    if isinstance(principal, tuple):
        await websocket.close(code=principal[0], reason=principal[1])
        return
    if not principal:
        await websocket.close(code=1008, reason="Unauthorized")
        return

    cfg = await asyncio.to_thread(host_terminal.load_settings)
    if not cfg["host_shell_enabled"]:
        await websocket.accept()
        await websocket.close(code=1008, reason="Host shell is turned off")
        return

    # Acquire concurrency slot BEFORE consuming the single-use permit so a slot-cap
    # rejection does not burn a fresh administrator elevation permit.
    if not host_terminal.acquire_slot(principal.user_id):
        await websocket.accept()
        await websocket.close(code=1008, reason="Too many open host terminal tabs")
        return

    opened = False
    duration = 0.0
    ip = client_ip(websocket)
    try:
        permit = websocket.query_params.get("permit") or ""
        if not host_terminal.take_permit(permit, principal.user_id):
            await websocket.accept()
            await websocket.close(code=1008, reason="An administrator's password is needed for a host shell")
            return

        await websocket.accept()
        opened = True
        await asyncio.to_thread(
            log_security_event,
            "terminal.host.opened",
            "success",
            actor_id=principal.user_id,
            actor_username=principal.username,
            actor_ip=ip,
            details={"edition": runtime.edition()},
        )
        duration = await host_terminal.stream_host_terminal(
            websocket,
            idle_timeout_seconds=int(cfg["idle_timeout_seconds"]),
        )
    finally:
        host_terminal.release_slot(principal.user_id)
        if opened:
            await asyncio.to_thread(
                log_security_event,
                "terminal.host.closed",
                "success",
                actor_id=principal.user_id,
                actor_username=principal.username,
                actor_ip=ip,
                details={"duration_s": duration},
            )


@router.get("/terminal/snippets", dependencies=[ADMIN], response_model=TerminalSnippetsResponse)
async def get_terminal_snippets(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalSnippetsResponse:
    """Lists the signed-in administrator's saved command snippets."""
    _require_admin(principal)
    items = await asyncio.to_thread(terminal_snippets.list_snippets, principal.user_id)
    return TerminalSnippetsResponse(
        snippets=[TerminalSnippetItem(**item) for item in items],
        max_snippets=terminal_snippets.MAX_SNIPPETS_PER_USER,
    )


@router.post("/terminal/snippets", dependencies=[ADMIN], response_model=TerminalSnippetItem, status_code=201)
async def post_terminal_snippet(
    req: TerminalSnippetRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalSnippetItem:
    """Creates a saved command snippet for the signed-in administrator (never executes it)."""
    _require_admin(principal)
    try:
        item = await asyncio.to_thread(
            terminal_snippets.create_snippet,
            principal.user_id,
            req.title,
            req.cmd,
            req.scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await asyncio.to_thread(
        log_security_event,
        "terminal.snippets.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details={"action": "create", "snippet_id": item["id"], "scope": item["scope"]},
    )
    return TerminalSnippetItem(**item)


@router.put("/terminal/snippets/{snippet_id}", dependencies=[ADMIN], response_model=TerminalSnippetItem)
async def put_terminal_snippet(
    snippet_id: str,
    req: TerminalSnippetRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalSnippetItem:
    """Updates an existing saved command snippet for the signed-in administrator."""
    _require_admin(principal)
    try:
        item = await asyncio.to_thread(
            terminal_snippets.update_snippet,
            principal.user_id,
            snippet_id,
            req.title,
            req.cmd,
            req.scope,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Snippet not found.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await asyncio.to_thread(
        log_security_event,
        "terminal.snippets.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details={"action": "update", "snippet_id": item["id"], "scope": item["scope"]},
    )
    return TerminalSnippetItem(**item)


@router.delete("/terminal/snippets/{snippet_id}", dependencies=[ADMIN], response_model=TerminalSnippetDeleteResponse)
async def delete_terminal_snippet(
    snippet_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalSnippetDeleteResponse:
    """Deletes a saved command snippet for the signed-in administrator."""
    _require_admin(principal)
    try:
        sid = terminal_snippets.validate_snippet_id(snippet_id)
        deleted = await asyncio.to_thread(terminal_snippets.delete_snippet, principal.user_id, sid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Snippet not found.")
    await asyncio.to_thread(
        log_security_event,
        "terminal.snippets.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details={"action": "delete", "snippet_id": sid},
    )
    return TerminalSnippetDeleteResponse(deleted=True, id=sid)
