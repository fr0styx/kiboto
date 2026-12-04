"""Console share links (ADR 0016): the machine's people make, list and stop them (`router`, under
/api), and the person who got one opens it (`public_router`, under /console-share, beside the page
of the same path: the link's cookie is limited to that path and reaches nothing else)."""

from __future__ import annotations

import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from backend import rate_limit
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.confirmations import confirm_or_raise
from backend.errors import ApiError, said
from backend.services import console_shares

router = APIRouter(tags=["Virtual Machines"])
public_router = APIRouter(prefix="/console-share", include_in_schema=False)
SHARE_SCOPES = ("vms:manage", "vms:console", "system:config")
FAIL_LIMIT, FAIL_WINDOW = 10, 600.0  # wrong links or PINs from one address
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
ShareId = Annotated[str, Path(pattern=r"^[0-9a-f]{16}$")]


class VmConsoleShareSettings(BaseModel):
    allowed: bool


class VmConsoleShareCreate(BaseModel):
    mode: str = Field("view", pattern="^(view|control)$")
    minutes: int = Field(console_shares.DEFAULT_MINUTES, ge=5, le=console_shares.MAX_MINUTES)
    pin: str = Field("", pattern=r"^(\d{6})?$")
    current_password: str = Field("", max_length=256)


class VmConsoleShareOpen(BaseModel):
    token: str = Field(..., max_length=128)
    pin: str = Field("", max_length=6)


def _machine(vm_id: str) -> dict[str, Any]:
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu._load_vms() if v["id"] == vm_id), None)
    if not vm:
        raise ApiError(404, "Virtual machine not found.", "not_found")
    return vm


def _check_password(principal: AuthenticatedPrincipal, password: str) -> None:
    """A control link is made only with the maker's own password, asked again (owner's answer V11)."""
    from backend.passwords import verify_password
    from backend.services import login_lockout
    from backend.users_db import get_user_by_id

    user = get_user_by_id(principal.user_id) if principal.user_id else None
    if not user:
        raise ApiError(403, "Sign in again first.", "reauth_failed", text=said("vmshare_signin"))
    key = f"console-share:{user['id']}"
    if login_lockout.remaining(key) > 0:
        raise ApiError(429, "Too many wrong passwords: wait a few minutes.", "rate_limited", text=said("vmshare_wait"))
    stored = user.get("password_hash") or ""
    if not (password and stored and verify_password(password, stored)):
        login_lockout.register_failure(key)
        console_shares.audit("console_share.password", "failure", actor=principal.username)
        raise ApiError(403, "That password isn't right.", "reauth_failed", text=said("vmshare_password"))
    login_lockout.clear(key)


@router.get("/console-share/settings", dependencies=[Depends(require_scope(*SHARE_SCOPES))])
def get_share_settings() -> dict[str, Any]:
    """Whether console share links are allowed, the longest a link lives and how many are live."""
    return {
        "allowed": console_shares.allowed(),
        "max_minutes": console_shares.MAX_MINUTES,
        "live": console_shares.live_count(),
    }


@router.put("/console-share/settings", dependencies=[Depends(require_scope("system:config"))])
def put_share_settings(
    req: VmConsoleShareSettings, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Allows console share links (confirmed first: 428 until then) or stops them all."""
    if req.allowed:
        confirm_or_raise(request, principal, "vm.console_shares")
    console_shares.set_allowed(req.allowed, principal.username)
    return get_share_settings()


@router.get("/vms/{vm_id}/console-shares", dependencies=[Depends(require_scope(*SHARE_SCOPES))])
def list_console_shares(vm_id: VmId) -> dict[str, Any]:
    """The machine's links still in force: who made them, until when, opened or not, from where."""
    _machine(vm_id)
    return {"allowed": console_shares.allowed(), "links": console_shares.list_for(vm_id)}


@router.post("/vms/{vm_id}/console-shares", dependencies=[Depends(require_scope(*SHARE_SCOPES))])
def create_console_share(
    req: VmConsoleShareCreate, vm_id: VmId, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A new link to this machine's screen; the token is in the answer once and never again."""
    if not console_shares.allowed():
        raise ApiError(403, "An admin has to allow console share links first.", "forbidden", text=said("vmshare_off"))
    vm = _machine(vm_id)
    if req.mode == "control":
        _check_password(principal, req.current_password)
    made = console_shares.create(
        vm_id,
        vm.get("name", vm_id),
        req.mode,
        req.minutes,
        req.pin,
        {"id": principal.user_id, "username": principal.username},
    )
    return {**made, "path": f"{console_shares.COOKIE_PATH}/#{made['token']}"}


@router.delete("/vms/{vm_id}/console-shares/{share_id}", dependencies=[Depends(require_scope(*SHARE_SCOPES))])
def delete_console_share(
    vm_id: VmId,
    share_id: ShareId,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Stop sharing: the link stops at once and its open screen closes within a second."""
    if not console_shares.revoke(vm_id, share_id, principal.username):
        raise ApiError(404, "That link has already ended.", "not_found", text=said("vmshare_gone"))
    return {"status": "ok"}


# ---- the person who got a link ----


def _ip(request: Request) -> str:
    from backend.auth import client_ip

    return client_ip(request)


def _refuse(status: int, why: str, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail, "why": why}, status_code=status)


def _gate(request: Request) -> JSONResponse | None:
    """Same site, on (or answered as if there were nothing here), home network or tailnet only."""
    from backend.auth import same_origin

    if not same_origin(request):
        return _refuse(403, "cross_site", "Cross-site request blocked.")
    if not console_shares.allowed():
        return _refuse(404, "off", "Not found.")
    if not console_shares.request_from_home(request, _ip(request)):
        console_shares.audit("console_share.open", "failure", ip=_ip(request), why="outside")
        return _refuse(403, "outside", "Console links open only on the home network or the tailnet.")
    wait = rate_limit.waiting(f"cshare-fail:{_ip(request)}", FAIL_LIMIT, FAIL_WINDOW)
    if wait:
        return _refuse(429, "wait", f"Too many tries. Try again in {wait} seconds.")
    return None


@public_router.post("/open")
def open_console_share(req: VmConsoleShareOpen, request: Request) -> JSONResponse:
    """Opens the link in this browser (the first one keeps it) and sets its cookie."""
    from backend.auth import request_is_https

    refused = _gate(request)
    if refused is not None:
        return refused
    agent = request.headers.get("user-agent", "")[:300]
    try:
        share, cookie = console_shares.open_link(
            req.token, req.pin, request.cookies.get(console_shares.COOKIE, ""), _ip(request), agent
        )
    except console_shares.ShareRefused as e:
        if e.why in ("unknown", "pin_wrong"):
            rate_limit.hit(f"cshare-fail:{_ip(request)}", FAIL_LIMIT, FAIL_WINDOW)
        return _refuse(401 if e.why.startswith("pin") else 403, e.why, str(e))
    resp = JSONResponse({k: share[k] for k in ("mode", "vm_name", "expires_at")})
    resp.set_cookie(
        console_shares.COOKIE,
        cookie,
        max_age=max(1, int(float(share["expires_at"]) - time.time())),
        path=console_shares.COOKIE_PATH,
        httponly=True,
        secure=request_is_https(request),
        samesite="strict",
    )
    return resp


@public_router.post("/ticket")
def console_share_ticket(request: Request) -> JSONResponse:
    """A single-use screen ticket for the browser that opened the link."""
    refused = _gate(request)
    if refused is not None:
        return refused
    try:
        share = console_shares.by_cookie(request.cookies.get(console_shares.COOKIE, ""))
    except console_shares.ShareRefused as e:
        return _refuse(403, e.why, str(e))
    ticket = console_shares.issue_ticket(share)
    return JSONResponse(
        {
            "ws_path": f"/api/vms/{share['vm_id']}/console/ws?ticket={ticket}",
            "mode": share["mode"],
            "vm_name": share["vm_name"],
            "expires_at": share["expires_at"],
        }
    )
