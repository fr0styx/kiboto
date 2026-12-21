"""Scheduled scripts: an administrator's own scripts, run on a timer (Settings › System ›
Scheduled tasks).

Every route is for the full administrator only: a script runs with Kiboto's rights. Saving a new
script, or another text, schedule or folder limit for one, asks for their password again (the same
check as an app's passwords, elevation_auth.check_for), so a stray request, an API token or an AI
tool call cannot plant one. Pausing a script needs nothing; letting one run again that was off
before the update asks the password once."""

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, require_scope
from backend.errors import ApiError, said
from backend.services import user_scripts

router = APIRouter(tags=["Scripts"])
ADMIN = Depends(require_scope("*"))


class ScheduleIn(BaseModel):
    kind: str = "manual"
    at: str | None = Field(default=None, max_length=5)
    minute: int | None = None
    days: list[int] | None = None


class Password(BaseModel):
    """The administrator's own password (and the code of their second sign-in step), asked again."""

    current_password: str = Field(default="", max_length=256)
    mfa_code: str = Field(default="", max_length=32)


class ScriptIn(Password):
    name: str = Field(..., max_length=200)
    body: str = Field(..., max_length=user_scripts.MAX_BODY_BYTES * 2)
    schedule: ScheduleIn = ScheduleIn(kind="manual")
    # runs on its schedule (true) or is paused; a change that leaves it out keeps it as it was
    enabled: bool | None = None
    limit_folder: str = Field("", max_length=4096)
    timeout_min: int = user_scripts.DEFAULT_TIMEOUT_MIN


class PausedIn(Password):
    paused: bool


def _refused(e: Exception, status: int = 400) -> ApiError:
    key = getattr(e, "key", "bad")
    return ApiError(status, str(e), f"script_{key}", text=said(f"script_{key}", **getattr(e, "params", {})))


def _missing() -> ApiError:
    return ApiError(404, "There is no such script.", "script_not_found", text=said("script_not_found"))


def _one(script: dict[str, Any], busy: dict[str, dict[str, Any]]) -> dict[str, Any]:
    last = user_scripts.last_run(script["id"])
    return {
        **script,
        "next_run": user_scripts.next_run(script),
        "running": busy.get(script["id"]),
        "last_run": {k: v for k, v in last.items() if k != "output"} if last else None,
    }


def _view() -> dict[str, Any]:
    busy = user_scripts.running()
    return {
        "can_limit": user_scripts.limit_available(),
        "max_scripts": user_scripts.MAX_SCRIPTS,
        "max_timeout_min": user_scripts.MAX_TIMEOUT_MIN,
        "scripts": [_one(s, busy) for s in user_scripts.scripts()],
    }


def _note(principal: AuthenticatedPrincipal, request: Request, what: str, **details: Any) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        f"scripts.{what}",
        "success",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details=details,
    )


def _asked(principal: AuthenticatedPrincipal) -> ApiError:
    """409: the page asks for the password (elevation-password.js) and sends the request again."""
    from backend.services import elevation_password

    return ApiError(
        409,
        "Confirm with your password: a script runs with Kiboto's rights.",
        elevation_password.ERROR,
        text=said("script_needs_password"),
        extra={
            "reasons": [],
            "code_needed": elevation_password.has_code(principal.user_id) if principal.user_id else False,
            "admin_name_needed": False,
        },
    )


def _password(principal: AuthenticatedPrincipal, req: Password) -> None:
    """The administrator's own password, asked again: 409 when none came, 403 when it is wrong (and
    429 after too many), as for an app's passwords. Never another administrator's: only the main
    administrator reaches these routes, and it is their own scripts."""
    if not req.current_password:
        raise _asked(principal)
    from backend.api.elevation_auth import check_for
    from backend.services import elevation_password

    reauth = check_for(principal, req.current_password, req.mfa_code, "")
    elevation_password.used(reauth)  # a recovery code given is used up


@router.get("/scripts", dependencies=[ADMIN])
def list_scripts() -> dict[str, Any]:
    """Whether this system can limit a script to a folder, and the scripts."""
    return _view()


@router.put("/scripts/enabled", dependencies=[ADMIN], include_in_schema=False)
def switch_scripts() -> None:
    """Removed in 2.1.6: each script has its own pause switch (PUT /api/scripts/{id}/paused)."""
    raise ApiError(
        410, "The switch for all scripts was removed: pause each script with PUT /api/scripts/{id}/paused.", "removed"
    )


def _cleaned(req: ScriptIn, old: dict[str, Any] | None) -> dict[str, Any]:
    """The script as it would be kept (the password never goes further than the check)."""
    try:
        return user_scripts.cleaned(req.model_dump(exclude={"current_password", "mfa_code"}), old)
    except user_scripts.ScriptError as e:
        raise _refused(e) from e


def _save(req: ScriptIn, script_id: str | None, approved: bool) -> dict[str, Any]:
    try:
        return user_scripts.save(req.model_dump(exclude={"current_password", "mfa_code"}), script_id, approved)
    except user_scripts.ScriptError as e:
        raise _refused(e) from e
    except KeyError:
        raise _missing() from None


@router.post("/scripts", dependencies=[ADMIN])
def add_script(
    req: ScriptIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Adds a script, with the administrator's password (409 until it comes, 403 when wrong)."""
    _cleaned(req, None)  # what is wrong with it is said before the password is asked
    _password(principal, req)
    made = _save(req, None, True)
    _note(principal, request, "save", script=made["name"], new=True, limited_to=made["limit_folder"])
    return _view()


@router.put("/scripts/{script_id}", dependencies=[ADMIN])
def change_script(
    script_id: str,
    req: ScriptIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Changes a script: its text, its schedule, its folder limit or its time limit. Another text,
    schedule or folder limit asks for the administrator's password; a name or time limit does not."""
    old = user_scripts.get(script_id)
    if old is None:
        raise _missing()
    asks = user_scripts.needs_password(old, _cleaned(req, old))
    if asks:
        _password(principal, req)
    made = _save(req, script_id, asks)
    _note(principal, request, "save", script=made["name"], new=False, limited_to=made["limit_folder"])
    return _view()


@router.put("/scripts/{script_id}/paused", dependencies=[ADMIN])
def pause_script(
    script_id: str, req: PausedIn, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Pauses a script (it no longer runs on its schedule; Run now still works) or lets it run again.
    No password, except to let a script run that was off before the update (once)."""
    old = user_scripts.get(script_id)
    if old is None:
        raise _missing()
    if not req.paused and old.get("held"):
        _password(principal, req)
    try:
        done = user_scripts.set_paused(script_id, req.paused)
    except KeyError:
        raise _missing() from None
    _note(principal, request, "pause" if req.paused else "resume", script=done["name"])
    return _view()


@router.delete("/scripts/{script_id}", dependencies=[ADMIN])
def remove_script(
    script_id: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Takes a script away, with the record of its runs."""
    script = user_scripts.get(script_id)
    if script is None or not user_scripts.delete(script_id):
        raise _missing()
    _note(principal, request, "delete", script=script["name"])
    return _view()


@router.post("/scripts/{script_id}/run", dependencies=[ADMIN])
def run_script(script_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Starts a script now. Its end is written to the security log like a scheduled run's."""
    try:
        return {"status": "started", **user_scripts.start(script_id, "by_hand", principal.username or "")}
    except KeyError:
        raise _missing() from None
    except user_scripts.NotNow as e:
        raise _refused(e, 409) from e


@router.post("/scripts/{script_id}/stop", dependencies=[ADMIN])
def stop_script(script_id: str) -> dict[str, Any]:
    """Stops a run that is going, with everything the script started."""
    if user_scripts.get(script_id) is None:
        raise _missing()
    return {"stopped": user_scripts.stop(script_id)}


@router.get("/scripts/{script_id}/runs", dependencies=[ADMIN])
def script_runs(script_id: str) -> dict[str, Any]:
    """The last runs of a script, newest first, each with the end of what it printed."""
    if user_scripts.get(script_id) is None:
        raise _missing()
    return {"running": user_scripts.running().get(script_id), "runs": user_scripts.runs(script_id)}
