"""Apps that follow a Git repository (ADR 0011): connect, look for a change, apply the commit the
person saw, change how it follows, stop following; and the webhook a push may call (off by
default, home network only)."""

import asyncio
import functools
import ipaddress
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import (
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    is_ip_in_trusted_proxies,
    require_scope,
)
from backend.errors import ApiError, SaidError, said

router = APIRouter(tags=["Docker Containers & Stacks"])
READ = Depends(require_scope("containers:read", "containers:manage"))  # not system:view: ADR 0010
MANAGE = Depends(require_scope("containers:manage"))
_NAME = re.compile(r"^[a-zA-Z0-9_.-]{1,128}$")
# a request that came through a tunnel or a public link carries one of these
_FORWARDED = ("x-forwarded-for", "forwarded", "x-real-ip", "cf-connecting-ip", "true-client-ip")
_FROM_OUTSIDE = ("cf-ray", "tailscale-funnel-request")
_TAILNET = ipaddress.ip_network("100.64.0.0/10")


class GitConnect(BaseModel):
    url: str = Field(max_length=500)
    ref: str = Field(default="", max_length=200)
    path: str = Field(default="compose.yaml", max_length=255)
    also: list[str] = Field(default_factory=list, max_length=10)
    username: str = Field(default="", max_length=100)
    token: str = Field(default="", max_length=500)
    poll: int = Field(default=0, ge=0, le=1440)
    policy: str = Field(default="tell", max_length=20)
    private_ok: bool = False


class GitChange(BaseModel):
    poll: int | None = Field(default=None, ge=0, le=1440)
    policy: str | None = Field(default=None, max_length=20)
    ref: str | None = Field(default=None, max_length=200)
    username: str = Field(default="", max_length=100)
    token: str = Field(default="", max_length=500)
    webhook: bool | None = None


class GitApply(BaseModel):
    commit: str = Field(min_length=1, max_length=64)
    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=32)
    admin_name: str = Field(default="", max_length=128)  # not an administrator: whose password it is


def _name_ok(app: str) -> None:
    if not _NAME.match(app or ""):
        raise HTTPException(status_code=400, detail="Invalid app name")


def _refused(e: SaidError, status: int = 400) -> ApiError:
    slug = str(e.text.get("msg_key") or "srv.git_refused").removeprefix("srv.")
    return ApiError(status, str(e), slug, text=e.text)


@router.get("/docker/apps/{app}/git", dependencies=[READ])
async def get_app_git(app: str) -> dict[str, Any]:
    """Whether the app follows a repository, and how ({git: null} when it does not); `diff`: what a
    commit that waits changes in the file."""
    _name_ok(app)
    from backend.services import git_source, git_stacks

    view = git_stacks.view(app)
    diff = await asyncio.to_thread(git_stacks.pending_diff, app) if view and view.get("pending") else ""
    return {"git": view, "git_here": git_source.available(), "diff": diff}


@router.post("/docker/apps/{app}/git", dependencies=[MANAGE])
async def post_app_git(app: str, body: GitConnect) -> dict[str, Any]:
    """Follows a repository: fetched once and shown with what applying it would do; nothing runs
    until Apply. 409 git_url_private: the address is on the home network; ask, then send private_ok."""
    _name_ok(app)
    from backend.services import git_source, git_stacks

    try:
        return await asyncio.to_thread(git_stacks.connect, app, body.model_dump())
    except git_source.PrivateAddress as e:
        raise _refused(e, 409) from None
    except SaidError as e:
        raise _refused(e) from None


@router.post("/docker/apps/{app}/git/check", dependencies=[MANAGE])
async def post_app_git_check(app: str) -> dict[str, Any]:
    """Looks whether the branch or tag moved; when it did: the commit, the difference and the plan."""
    _name_ok(app)
    from backend.services import git_stacks

    try:
        return await asyncio.to_thread(git_stacks.check, app)
    except SaidError as e:
        raise _refused(e) from None


@router.post("/docker/apps/{app}/git/apply", dependencies=[MANAGE])
async def post_app_git_apply(
    app: str,
    body: GitApply,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Any:
    """Applies the commit the person saw, as a job (followed like other applies). 409 git_moved:
    the branch moved since; host-level access needs a confirmation, and on Kiboto OS a password."""
    _name_ok(app)
    from backend.api.elevation_auth import check_for
    from backend.confirmations import confirm_or_raise
    from backend.services import elevation_password, git_stacks, operator_mounts

    try:
        found = await asyncio.to_thread(git_stacks.check_pending, app, body.commit)
        elevated = bool(found["plan"].get("elevated"))
        if elevated:
            confirm_or_raise(request, principal, "docker.stack.apply.elevated", app)
        reauth = (
            await asyncio.to_thread(check_for, principal, body.current_password, body.mfa_code, body.admin_name)
            if body.current_password
            else None
        )
        started = await asyncio.to_thread(
            functools.partial(
                git_stacks.apply,
                app,
                body.commit,
                elevated,
                getattr(principal, "username", None),
                reauth,
                mounts_check=functools.partial(operator_mounts.require, principal, reauth),
            )
        )
        elevation_password.used(reauth)
        return started
    except operator_mounts.AdminNeeded as e:
        return operator_mounts.answer(app, e.reasons)
    except elevation_password.PasswordNeeded as e:
        return elevation_password.answer(app, e.reasons, getattr(principal, "user_id", "") or "")
    except elevation_password.PasswordRefused as e:
        raise ApiError(403, str(e), "reauth_failed", text=said("elevation_reauth")) from None
    except SaidError as e:
        busy = e.text.get("msg_key") in ("srv.git_moved", "srv.apply_running")
        raise _refused(e, 409 if busy else 400) from None
    except ValueError as e:  # ComposeError
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.put("/docker/apps/{app}/git", dependencies=[MANAGE])
async def put_app_git(app: str, body: GitChange) -> dict[str, Any]:
    """How the app follows: look on a timer (minutes, 0 = off), tell or apply by itself when
    healthy, another branch or tag, a new token, the webhook. Turning the webhook on returns its
    secret address once (hook_path)."""
    _name_ok(app)
    from backend.services import git_stacks

    change = body.model_dump(exclude_none=True)
    try:
        out = await asyncio.to_thread(git_stacks.change, app, change)
    except SaidError as e:
        raise _refused(e) from None
    token = out.pop("hook_token", "")
    if token:
        out["hook_path"] = f"/api/v1/docker/git-hook/{token}"
    return out


@router.delete("/docker/apps/{app}/git", dependencies=[MANAGE])
async def delete_app_git(app: str) -> dict[str, Any]:
    """Stops following: the app and its current file stay, and the editor works again."""
    _name_ok(app)
    from backend.services import git_stacks

    try:
        return await asyncio.to_thread(git_stacks.disconnect, app)
    except SaidError as e:
        raise _refused(e, 404) from None


def from_home(request: Request) -> bool:
    """The webhook answers only the home network (and the tailnet): the caller's address is
    private, and nothing says the request came through a tunnel or a public link."""
    peer = request.client.host if request.client else ""
    headers = {k.lower() for k in request.headers}
    if any(h in headers for h in _FROM_OUTSIDE):
        return False
    if is_ip_in_trusted_proxies(peer):
        peer = client_ip(request)
    elif any(h in headers for h in _FORWARDED):
        return False
    try:
        ip = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or (ip.version == 4 and ip in _TAILNET)


@router.post("/docker/git-hook/{token}", status_code=202)
async def post_git_hook(token: str, request: Request) -> dict[str, Any]:
    """A push says the repository changed: Kiboto looks (at most every 30 seconds) and does what
    the app's choice says. The secret in the address is the credential; home network only."""
    from backend.services import git_stacks

    if not from_home(request):
        raise HTTPException(status_code=403, detail="This address answers the home network only.")
    app = await asyncio.to_thread(git_stacks.hook_app, token[:200])
    if not app:
        raise HTTPException(status_code=404, detail="Not found.")
    return {"ok": True, "looking": git_stacks.hook(app)}
