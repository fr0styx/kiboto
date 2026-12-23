"""Admin-gated Terminal API (Wave 1: Terminal app).

Provides target discovery (host shell + running containers), opt-in Companion host-shell
settings, password/MFA-elevated single-use host-shell permits, and the interactive host PTY
WebSocket endpoint with History security audit logging.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, WebSocket
from pydantic import BaseModel, Field

from backend import docker_client, page_key, runtime, settings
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
from backend.config import logger
from backend.errors import ApiError, error_response
from backend.fsutil import resolve_within
from backend.logging_config import one_line
from backend.services import (
    elevation_password,
    host_terminal,
    light_pass,
    lxc_machines,
    lxc_rules,
    lxc_terminal,
    term_sessions,
    term_tmux,
    terminal_gate,
    terminal_snippets,
)
from backend.services.operator_mounts import is_admin
from backend.users_db import log_security_event

router = APIRouter(tags=["Terminal"])
term_sessions.register_hooks()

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


class LightMachineTarget(BaseModel):
    name: str
    state: str = ""
    distro: str = ""
    release: str = ""


class TerminalTargetsResponse(BaseModel):
    edition: str
    host_shell_available: bool
    host_shell_enabled: bool
    idle_timeout_seconds: int
    max_tabs: int
    containers: list[TerminalContainerTarget] = Field(default_factory=list)
    quick_checks: list[QuickCheckItem] = Field(default_factory=list)
    keep_sessions: bool = False
    background_limit_seconds: int = host_terminal.DEFAULT_KEEP_BACKGROUND
    keep_survives_restart: bool = False
    light_machines: list[LightMachineTarget] = Field(default_factory=list)
    light_ask_password: bool = True


class TerminalSettingsRequest(BaseModel):
    host_shell_enabled: bool | None = None
    idle_timeout_seconds: int | None = Field(default=None, ge=60, le=3600)
    keep_sessions: bool | None = None
    background_limit_seconds: int | None = None
    current_password: str = ""
    mfa_code: str = ""


class TerminalSettingsResponse(BaseModel):
    host_shell_enabled: bool
    idle_timeout_seconds: int
    keep_sessions: bool = False
    background_limit_seconds: int = host_terminal.DEFAULT_KEEP_BACKGROUND


class HostPermitRequest(BaseModel):
    current_password: str = ""
    mfa_code: str = ""


class HostPermitResponse(BaseModel):
    permit: str
    expires_in: int = host_terminal.PERMIT_SECONDS


class LightPermitRequest(HostPermitRequest):
    remember_seconds: int | None = Field(
        default=None, description="Remember the password in this browser session: 900, 3600 or 0 (until sign-out)."
    )
    purpose: Literal["terminal", "desktop", "screen"] = Field(
        default="terminal", description="What the permit opens: a terminal, Add or Remove the desktop, or Screen."
    )


class LightPermitResponse(HostPermitResponse):
    asked: bool = True
    remembered_until: float | None = None


class LightTerminalSettings(BaseModel):
    ask_password: bool = True
    remember_choices: list[int] = Field(default_factory=lambda: list(light_pass.REMEMBER_CHOICES))


class LightTerminalSettingsRequest(BaseModel):
    ask_password: bool
    current_password: str = ""
    mfa_code: str = ""


class TerminalSessionRow(BaseModel):
    id: str
    name: str
    kind: str
    app: str = ""
    container_id: str = ""
    holder: str = "pty"
    started_at: float = 0
    last_used_at: float = 0
    viewers: int = 0
    busy: str = ""
    background_left_s: int | None = None
    survives_restart: bool = False


class TerminalEndedRow(BaseModel):
    id: str = ""
    name: str = ""
    kind: str = ""
    app: str = ""
    reason: str = ""
    started_at: float = 0
    ended_at: float = 0
    by: str = ""


class TerminalOtherSession(BaseModel):
    id: str
    owner: str
    kind: str
    started_at: float = 0
    viewers: int = 0


class TerminalSessionsResponse(BaseModel):
    sessions: list[TerminalSessionRow] = Field(default_factory=list)
    ended: list[TerminalEndedRow] = Field(default_factory=list)
    others: list[TerminalOtherSession] = Field(default_factory=list)


class TerminalSessionRename(BaseModel):
    name: str = Field(min_length=1, max_length=term_sessions.NAME_MAX)


class TerminalSessionEnded(BaseModel):
    ended: bool = True
    id: str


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


def is_terminal_admin(principal: AuthenticatedPrincipal | None, *, allow_stream_ticket: bool = False) -> bool:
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
    if not is_terminal_admin(principal):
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
    if not is_terminal_admin(principal, allow_stream_ticket=True):
        return None
    return await websocket_held_back(websocket, sess) or principal


async def admin_websocket(websocket: WebSocket) -> Any:
    """The administrator behind a WebSocket (a light machine's Screen too): a principal, a (code, reason) to close
    with, or None."""
    return await _authenticate_ws(websocket)


@router.get("/terminal/targets", dependencies=[ADMIN], response_model=TerminalTargetsResponse)
async def get_terminal_targets(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalTargetsResponse:
    """Lists available shell targets (host shell + running containers) for the Terminal app."""
    _require_admin(principal)
    cfg = await asyncio.to_thread(host_terminal.load_settings)
    keep = await asyncio.to_thread(host_terminal.load_keep_settings)
    containers = await asyncio.to_thread(_list_running_containers)
    lights = await asyncio.to_thread(_list_running_lights)
    ask = await asyncio.to_thread(light_pass.ask_password)
    return TerminalTargetsResponse(
        edition=runtime.edition(),
        host_shell_available=True,
        host_shell_enabled=bool(cfg["host_shell_enabled"]),
        idle_timeout_seconds=int(cfg["idle_timeout_seconds"]),
        max_tabs=host_terminal.MAX_TABS,
        containers=containers,
        quick_checks=[QuickCheckItem(**c) for c in host_terminal.QUICK_CHECKS],
        keep_sessions=bool(keep["keep_sessions"]),
        background_limit_seconds=int(keep["background_limit_seconds"]),
        keep_survives_restart=term_sessions.make_host_holder().survives_restart,
        light_machines=lights,
        light_ask_password=ask,
    )


def _list_running_lights() -> list[LightMachineTarget]:
    """The running light machines a terminal can open into ([] where they are off, can't run or can't be read)."""
    try:
        lxc_machines.usable()
        rows = lxc_machines.containers()
    except (lxc_machines.Unavailable, OSError, RuntimeError, ValueError, LookupError):
        return []
    out = [
        LightMachineTarget(
            name=str(r.get("name") or ""),
            state=str(r.get("state") or ""),
            distro=str(r.get("distro") or ""),
            release=str(r.get("release") or ""),
        )
        for r in rows
        if r.get("state") == "running" and r.get("terminal") and lxc_rules.NAME.fullmatch(str(r.get("name") or ""))
    ]
    out.sort(key=lambda m: m.name)
    return out


@router.put("/terminal/settings", dependencies=[ADMIN], response_model=TerminalSettingsResponse)
async def put_terminal_settings(
    req: TerminalSettingsRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Updates opt-in host shell availability, idle timeout and kept sessions (turning the host shell or keeping on
    requires admin re-auth; turning either off ends the kept sessions it covers)."""
    _require_admin(principal)
    cur = await asyncio.to_thread(host_terminal.load_settings)
    keep_cur = await asyncio.to_thread(host_terminal.load_keep_settings)
    next_enabled = cur["host_shell_enabled"] if req.host_shell_enabled is None else bool(req.host_shell_enabled)
    next_idle = cur["idle_timeout_seconds"] if req.idle_timeout_seconds is None else int(req.idle_timeout_seconds)
    next_keep = keep_cur["keep_sessions"] if req.keep_sessions is None else bool(req.keep_sessions)
    next_limit = (
        keep_cur["background_limit_seconds"] if req.background_limit_seconds is None else req.background_limit_seconds
    )
    if next_limit not in host_terminal.KEEP_BACKGROUND_CHOICES:
        raise ApiError(400, "Choose 1 hour, 8 hours, 24 hours or 3 days.", "bad_background_limit")

    turning_on = (next_enabled and not cur["host_shell_enabled"]) or (next_keep and not keep_cur["keep_sessions"])
    if turning_on:
        if not req.current_password:
            return _needs_password_response(
                principal,
                "Terminal",
                "Enabling the host shell requires your administrator password."
                if next_enabled and not cur["host_shell_enabled"]
                else "Keeping sessions running requires your administrator password.",
            )
        from backend.api.elevation_auth import check_person

        await asyncio.to_thread(check_person, principal, req.current_password, req.mfa_code)

    saved = await asyncio.to_thread(host_terminal.save_settings, next_enabled, next_idle)
    keep_saved = keep_cur
    if (next_keep, next_limit) != (keep_cur["keep_sessions"], keep_cur["background_limit_seconds"]):
        keep_saved = await asyncio.to_thread(host_terminal.save_keep_settings, next_keep, next_limit)
    await asyncio.to_thread(
        log_security_event,
        "terminal.settings.updated",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=CLIENT_IP_CTX.get(),
        actor_user_agent=CLIENT_UA_CTX.get(),
        details={**saved, **keep_saved} if keep_saved is not keep_cur else saved,
    )
    who = {"by_id": principal.user_id, "by_name": principal.username, "ip": CLIENT_IP_CTX.get() or ""}
    if keep_cur["keep_sessions"] and not next_keep:
        await term_sessions.broker().end_all("keeping_off", **who)
    elif cur["host_shell_enabled"] and not next_enabled:
        await term_sessions.broker().end_all("host_shell_off", kind="host", **who)
    if (keep_cur["keep_sessions"] and not next_keep) or (cur["host_shell_enabled"] and not next_enabled):
        # Kiboto OS: no kept host shell may run on in the tmux service (its last one took the server along)
        await asyncio.to_thread(term_tmux.stop_server)
    return TerminalSettingsResponse(**saved, **keep_saved)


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


@router.post("/terminal/light/{name}/permit", dependencies=[ADMIN], response_model=LightPermitResponse)
async def post_light_permit(
    name: str, req: LightPermitRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """One administrator, one light machine, one connection. Never a host or Docker permit. Asks the password unless
    it is remembered in this browser session (remember_seconds) or the household turned the asking off (light_pass)."""
    _require_admin(principal)
    if not lxc_rules.NAME.fullmatch(name):
        raise ApiError(400, "Invalid light machine name.", "lxc_refused")
    try:
        await asyncio.to_thread(lxc_machines.usable)
    except lxc_machines.Unavailable as exc:
        raise ApiError(409, str(exc), "lxc_unavailable") from None
    if req.remember_seconds is not None and req.remember_seconds not in light_pass.REMEMBER_CHOICES:
        raise ApiError(400, "Choose 15 minutes, 1 hour or until you sign out.", "bad_remember")
    scope = light_pass.scope(name, req.purpose)
    ask = await asyncio.to_thread(light_pass.ask_password)
    if not ask or light_pass.has(principal):
        return LightPermitResponse(
            permit=terminal_gate.issue(principal.user_id, scope), expires_in=terminal_gate.PERMIT_SECONDS, asked=False
        )
    if not req.current_password:
        return light_password_needed(principal, name, req.purpose)
    from backend.api.elevation_auth import check_person

    confirmation = await asyncio.to_thread(check_person, principal, req.current_password, req.mfa_code)
    await asyncio.to_thread(elevation_password.used, confirmation)
    until: float | None = None
    if req.remember_seconds is not None:
        try:
            until = light_pass.grant(principal, req.remember_seconds)
        except ValueError:
            until = None  # an API token or a sign-in proxy: nothing to remember it in, asked again next time
        else:
            await asyncio.to_thread(
                log_security_event,
                "terminal.light.remembered",
                "success",
                actor_id=principal.user_id,
                actor_username=principal.username,
                actor_ip=CLIENT_IP_CTX.get(),
                actor_user_agent=CLIENT_UA_CTX.get(),
                details={
                    "minutes": req.remember_seconds // 60,
                    "until_sign_out": req.remember_seconds == 0,
                    "for": req.purpose,
                },
            )
    return LightPermitResponse(
        permit=terminal_gate.issue(principal.user_id, scope),
        expires_in=terminal_gate.PERMIT_SECONDS,
        remembered_until=until,
    )


LIGHT_ASKS = {
    "terminal": "Opening a light machine terminal requires your password.",
    "desktop": "Adding or removing a light machine's desktop requires your password.",
    "screen": "Opening a light machine's screen requires your password.",
}


def light_password_needed(principal: AuthenticatedPrincipal, name: str, purpose: str) -> Any:
    """The 409 the page answers with the password dialog (post_light_permit; Add a desktop and Screen too)."""
    return _needs_password_response(principal, name, LIGHT_ASKS[purpose])


@router.get("/terminal/light/settings", dependencies=[ADMIN], response_model=LightTerminalSettings)
async def get_light_terminal_settings(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> LightTerminalSettings:
    """Whether a light machine's terminal, Add or Remove the desktop and Screen ask the administrator's password (on
    by default)."""
    _require_admin(principal)
    return LightTerminalSettings(ask_password=await asyncio.to_thread(light_pass.ask_password))


@router.put("/terminal/light/settings", dependencies=[ADMIN], response_model=LightTerminalSettings)
async def put_light_terminal_settings(
    req: LightTerminalSettingsRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Any:
    """Turns the password before a light machine terminal, desktop and Screen on or off. Turning it off asks the
    administrator's password; either change is written to the security log (Activity)."""
    _require_admin(principal)
    was = await asyncio.to_thread(light_pass.ask_password)
    if was and not req.ask_password:
        if not req.current_password:
            return _needs_password_response(
                principal,
                "Light machines",
                "Turning off the password for light machine terminals, desktops and Screen needs your password.",
            )
        from backend.api.elevation_auth import check_person

        confirmation = await asyncio.to_thread(check_person, principal, req.current_password, req.mfa_code)
        await asyncio.to_thread(elevation_password.used, confirmation)
    if was != req.ask_password:
        await asyncio.to_thread(light_pass.set_ask_password, req.ask_password)
        await asyncio.to_thread(
            log_security_event,
            "terminal.light.ask_password",
            "success",
            actor_id=principal.user_id,
            actor_username=principal.username,
            actor_ip=CLIENT_IP_CTX.get(),
            actor_user_agent=CLIENT_UA_CTX.get(),
            details={"ask_password": req.ask_password},
        )
    return LightTerminalSettings(ask_password=req.ask_password)


@router.websocket("/terminal/light/{name}/ws")
async def websocket_light_terminal(websocket: WebSocket, name: str) -> None:
    """Ephemeral, administrator-only terminal. The root service checks the live record at attach."""
    principal = await _authenticate_ws(websocket)
    if isinstance(principal, tuple):
        await websocket.close(code=principal[0], reason=principal[1])
        return
    if not principal or not lxc_rules.NAME.fullmatch(name):
        await websocket.close(code=1008, reason="Unauthorized")
        return
    if websocket.query_params.get("keep") == "1" and await _keeping():
        await _serve_new_kept_light(websocket, principal, name)
        return
    if not host_terminal.acquire_slot(principal.user_id):
        await _refuse(websocket, "Too many open terminals")
        return
    opened = False
    actor = dict(actor_id=principal.user_id, actor_username=principal.username, actor_ip=client_ip(websocket))

    async def record_open() -> None:
        nonlocal opened
        await asyncio.to_thread(log_security_event, "terminal.light.opened", "success", **actor, details={"name": name})
        opened = True

    try:
        if not terminal_gate.take(websocket.query_params.get("permit") or "", principal.user_id, f"light/{name}"):
            await _refuse(websocket, "Administrator permission required")
            return
        await websocket.accept()
        try:
            await asyncio.to_thread(lxc_machines.usable)
            cfg = await asyncio.to_thread(host_terminal.load_settings)
            await lxc_terminal.stream(websocket, name, int(cfg["idle_timeout_seconds"]), on_ready=record_open)
        except (OSError, ValueError, RuntimeError) as exc:
            logger.warning("[Terminal] Light machine %s unavailable: %s", name, one_line(exc))
            await websocket.close(code=1011, reason="Light machine unavailable")
    finally:
        host_terminal.release_slot(principal.user_id)
        if opened:
            await asyncio.to_thread(
                log_security_event, "terminal.light.closed", "success", **actor, details={"name": name}
            )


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
    cwd = await asyncio.to_thread(_safe_cwd, websocket.query_params.get("cwd") or "")
    if websocket.query_params.get("keep") == "1" and await _keeping():
        await _serve_new_kept_host(websocket, principal, cwd=cwd)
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
        stream_kw: dict[str, Any] = {"idle_timeout_seconds": int(cfg["idle_timeout_seconds"])}
        if cwd:
            stream_kw["cwd"] = cwd
        duration = await host_terminal.stream_host_terminal(websocket, **stream_kw)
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


# ---- sessions that keep running after their tab closes (term_sessions; only while keeping is on) ----


async def _keeping() -> bool:
    keep = await asyncio.to_thread(host_terminal.load_keep_settings)
    return bool(keep["keep_sessions"])


def _sign_in_token(websocket: WebSocket) -> str:
    """The browser's own sign-in beside the ticket (memory only): a screen of a browser still signed in keeps its
    host session through "sign out everywhere" elsewhere."""
    return session_cookie(websocket.cookies) or websocket.cookies.get("session_token") or ""


async def _refuse(websocket: WebSocket, reason: str, code: int = 1008) -> None:
    # accepted first: a socket closed before the handshake reaches the page as a plain HTTP 403
    await websocket.accept()
    await websocket.close(code=code, reason=reason)


def _room_refusal(principal: AuthenticatedPrincipal, kind: str, ip: str) -> str:
    """Why no new kept session (or screen) may open now, before any permit is used up; "" when one may."""
    if not term_sessions.attach_allowed(principal.user_id, ip):
        return "Too many terminal openings in a minute. Wait a moment."
    if kind:
        try:
            term_sessions.broker().room_for(principal.user_id, kind)
        except term_sessions.SessionError as exc:
            return str(exc)
    return ""


async def _start_and_serve(
    websocket: WebSocket,
    principal: AuthenticatedPrincipal,
    *,
    kind: str,
    holder: term_sessions.Holder,
    name: str,
    container_id: str = "",
    container_name: str = "",
) -> None:
    ip = client_ip(websocket)
    brk = term_sessions.broker()
    try:
        session = await brk.create(
            owner_id=principal.user_id,
            owner_name=principal.username,
            kind=kind,
            holder=holder,
            name=name,
            container_id=container_id,
            container_name=container_name,
            ip=ip,
        )
    except term_sessions.SessionError as exc:
        await websocket.close(code=1008, reason=str(exc))
        return
    except OSError as exc:
        logger.warning("[Terminal] Could not start a kept %s shell: %s", kind, one_line(exc))
        test = kind == "host" and settings.test_mode()
        await websocket.send_bytes(
            b"\r\n[Host shell is disabled in test mode.]\r\n" if test else b"\r\n[Could not start the shell.]\r\n"
        )
        await websocket.close(code=1008 if test else 1011, reason="Could not start the shell")
        return
    await brk.serve(
        session,
        websocket,
        via="permit",
        user_id=principal.user_id,
        user_name=principal.username,
        ip=ip,
        sign_in_token=_sign_in_token(websocket),
    )


def _name_param(websocket: WebSocket) -> tuple[str, str]:
    """The session name the page asked for, checked: (name, why it can't be)."""
    raw = websocket.query_params.get("name") or ""
    if not raw:
        return "", ""
    try:
        return term_sessions.clean_name(raw), ""
    except term_sessions.SessionError as exc:
        return "", str(exc)


def _safe_cwd(raw_cwd: str) -> str:
    """Resolves an optional starting directory inside allowed browse roots; returns '' if invalid or not a folder."""
    cleaned = str(raw_cwd or "").strip()
    if not cleaned or "\x00" in cleaned:
        return ""
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS

    canonical = resolve_within(os.path.normpath(cleaned), ALLOWED_BROWSE_ROOTS)
    if canonical is None or not os.path.isdir(canonical):
        return ""
    return canonical


async def _serve_new_kept_host(websocket: WebSocket, principal: AuthenticatedPrincipal, *, cwd: str = "") -> None:
    name, bad = _name_param(websocket)
    refused = bad or _room_refusal(principal, "host", client_ip(websocket))
    if refused:
        await _refuse(websocket, refused)
        return
    if not host_terminal.take_permit(websocket.query_params.get("permit") or "", principal.user_id):
        await _refuse(websocket, "An administrator's password is needed for a host shell")
        return
    await websocket.accept()
    holder = term_sessions.make_host_holder(cwd=cwd) if cwd else term_sessions.make_host_holder()
    await _start_and_serve(websocket, principal, kind="host", holder=holder, name=name)


def _light_room() -> str:
    """Kept light sessions never take every one of the root service's terminal places (lxc_terminal.DOOR_SLOTS)."""
    live = [x for x in term_sessions.broker().sessions.values() if x.kind == "light" and not x.ended]
    if len(live) >= lxc_terminal.DOOR_SLOTS:
        return f"{lxc_terminal.DOOR_SLOTS} light machine sessions are running. End one under Sessions first."
    return ""


async def _serve_new_kept_light(websocket: WebSocket, principal: AuthenticatedPrincipal, machine: str) -> None:
    """A new light machine terminal as a kept session (keeping on): its permit as a tab's, held by the broker."""
    name, bad = _name_param(websocket)
    await term_sessions.broker().ensure_loaded()
    refused = bad or _room_refusal(principal, "light", client_ip(websocket)) or _light_room()
    if refused:
        await _refuse(websocket, refused)
        return
    if not terminal_gate.take(websocket.query_params.get("permit") or "", principal.user_id, f"light/{machine}"):
        await _refuse(websocket, "Administrator permission required")
        return
    await websocket.accept()
    try:
        await asyncio.to_thread(lxc_machines.usable)
    except lxc_machines.Unavailable:
        await websocket.close(code=1011, reason="Light machine unavailable")
        return
    await _start_and_serve(
        websocket,
        principal,
        kind="light",
        holder=lxc_terminal.LightHolder(machine),
        name=name,
        container_id=machine,
        container_name=machine,
    )


async def kept_app_allowed(principal: AuthenticatedPrincipal) -> bool:
    """Whether an app terminal this person opens is a kept session: administrators only, with keeping on."""
    return is_terminal_admin(principal, allow_stream_ticket=True) and await _keeping()


def kept_app_refusal(websocket: WebSocket, principal: AuthenticatedPrincipal) -> str:
    _name, bad = _name_param(websocket)
    return bad or _room_refusal(principal, "container", client_ip(websocket))


def _app_name(container_id: str) -> str:
    try:
        status, info = docker_client.request("GET", f"/containers/{container_id}/json", timeout=4.0)
    except docker_client.DockerUnavailable:
        return container_id
    raw = str(info.get("Name") or "") if status == 200 and isinstance(info, dict) else ""
    return raw.lstrip("/")[: term_sessions.NAME_MAX] or container_id


async def serve_new_kept_app(
    websocket: WebSocket, principal: AuthenticatedPrincipal, container_id: str, shell: str, user: str
) -> None:
    """An accepted app terminal WebSocket (its permit, where needed, already used) as a new kept session."""
    name, _bad = _name_param(websocket)
    app = await asyncio.to_thread(_app_name, container_id)
    await _start_and_serve(
        websocket,
        principal,
        kind="container",
        holder=term_sessions.make_app_holder(container_id, shell, user),
        name=name,
        container_id=container_id,
        container_name=app,
    )


@router.get("/terminal/sessions", dependencies=[ADMIN], response_model=TerminalSessionsResponse)
async def get_terminal_sessions(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalSessionsResponse:
    """The administrator's kept sessions, what of theirs ended today and why, and other administrators' sessions
    (owner, kind, started, screens only)."""
    _require_admin(principal)
    brk = term_sessions.broker()
    await brk.ensure_loaded()
    listing = brk.listing(principal.user_id)
    return TerminalSessionsResponse(**listing)


@router.patch("/terminal/sessions/{session_id}", dependencies=[ADMIN], response_model=TerminalSessionRow)
async def patch_terminal_session(
    session_id: str,
    req: TerminalSessionRename,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Renames one of the administrator's own kept sessions."""
    _require_admin(principal)
    brk = term_sessions.broker()
    await brk.ensure_loaded()
    try:
        await brk.rename(session_id, principal.user_id, principal.username, req.name, CLIENT_IP_CTX.get() or "")
    except term_sessions.SessionError as exc:
        raise ApiError(404 if exc.code == "not_found" else 400, str(exc), exc.code) from exc
    row = next(r for r in brk.listing(principal.user_id)["sessions"] if r["id"] == session_id)
    return TerminalSessionRow(**row)


@router.delete("/terminal/sessions/{session_id}", dependencies=[ADMIN], response_model=TerminalSessionEnded)
async def delete_terminal_session(
    session_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> TerminalSessionEnded:
    """Ends a kept session: the owner's own, or any administrator's (logged as ended by that administrator)."""
    _require_admin(principal)
    brk = term_sessions.broker()
    await brk.ensure_loaded()
    session = brk.get(session_id)
    if session is None:
        raise ApiError(404, "No such session.", "not_found")
    reason = "ended_by_owner" if session.owner_id == principal.user_id else "ended_by_admin"
    await brk.end(session.id, reason, by_id=principal.user_id, by_name=principal.username, ip=CLIENT_IP_CTX.get() or "")
    return TerminalSessionEnded(ended=True, id=session.id)


@router.websocket("/terminal/sessions/{session_id}/ws")
async def websocket_terminal_session(websocket: WebSocket, session_id: str) -> None:
    """Opens one of the administrator's own kept sessions on this screen: a host session with a fresh host permit
    (password), an app's with what its terminal asks today (terminal_gate), or either with this tab's resume token
    within two minutes of losing its connection."""
    principal = await _authenticate_ws(websocket)
    if isinstance(principal, tuple):
        await websocket.close(code=principal[0], reason=principal[1])
        return
    if not principal:
        await websocket.close(code=1008, reason="Unauthorized")
        return
    brk = term_sessions.broker()
    await brk.ensure_loaded()  # the first request after Kiboto's start may be this tab opening its session again
    session = brk.get(session_id)
    if session is None or session.owner_id != principal.user_id:
        await _refuse(websocket, "No such session")
        return
    ip = client_ip(websocket)
    refused = _room_refusal(principal, "", ip)
    if refused:
        await _refuse(websocket, refused)
        return
    via = await _attach_via(websocket, principal, session)
    if not via:
        await _refuse(websocket, "An administrator's password is needed to open this session")
        return
    await websocket.accept()
    await brk.serve(
        session,
        websocket,
        via=via,
        user_id=principal.user_id,
        user_name=principal.username,
        ip=ip,
        sign_in_token=_sign_in_token(websocket),
    )


async def _attach_via(websocket: WebSocket, principal: AuthenticatedPrincipal, session: term_sessions.Session) -> str:
    """How this screen may open the session ("resume", "permit", "admin"), "" when it may not."""
    resume = websocket.query_params.get("resume") or ""
    if resume and term_sessions.broker().take_resume(resume, principal.user_id, session.id):
        return "resume"
    permit = websocket.query_params.get("permit") or ""
    if session.kind == "host":
        return "permit" if host_terminal.take_permit(permit, principal.user_id) else ""
    if session.kind == "light":  # its permit as a new tab's: asked, or remembered (post_light_permit)
        return "permit" if terminal_gate.take(permit, principal.user_id, f"light/{session.container_id}") else ""

    needed, _reasons = await asyncio.to_thread(terminal_gate.needs_permit, session.container_id, principal)
    if not needed:
        return "admin"
    return "permit" if terminal_gate.take(permit, principal.user_id, session.container_id) else ""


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
