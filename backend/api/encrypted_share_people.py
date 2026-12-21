"""Encrypted shared folders: who may open one, and the people's own passwords (owner, 20 Dec).

- GET /storage/encrypted-shares: the encrypted shared folders this person is on the list of (all of
  them for an administrator who manages shares), open or locked, for Files' lock card and the editor.
- PUT /storage/shares/{name}/encryption-people: a new list, by an administrator who manages shares,
  with the folder's password or recovery key (being an administrator is not enough). It may also
  take people's own passwords away (`forget_passwords`).
- PUT and DELETE /storage/shares/{name}/own-password: a person on the list adds, changes or removes a
  password of their own for the folder; adding one needs the folder's password or recovery key once.

Wrong secrets are limited as the unlock route's are, each route on its own count (per person, and
per folder in the service); right ones never count.
Every change and every refusal is written to the security log, with no secret. The work is
services/encrypted_share_people.py's; opening and locking stay the routes of api/encrypted_shares.py.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, require_scope
from backend.errors import ApiError
from backend.rate_limit import count_failure, failed_tries

router = APIRouter(prefix="/storage", tags=["Storage"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
WRITE = Depends(require_scope("files:write", "shares:manage", "shares:user_write", "storage:write", "storage:admin"))
# wrong secrets only, each route its own count (the unlock route's tries are its own too)
PEOPLE_GUESSES = Depends(failed_tries("encshare.people", 5, 60))
OWN_GUESSES = Depends(failed_tries("encshare.own", 5, 60))
STATUS = {"wrong_secret": 403, "rate_limited": 429}


class EncryptedSharePeopleIn(BaseModel):
    people: list[str] = Field(min_length=1, max_length=500)
    secret: str = Field(min_length=1, max_length=256)  # the folder's password or its recovery key
    forget_passwords: list[str] = Field(default_factory=list, max_length=500)


class EncryptedShareOwnPasswordIn(BaseModel):
    secret: str = Field(min_length=1, max_length=256)  # the folder's password, its recovery key or one's own
    new_password: str = Field(min_length=1, max_length=256)


def _manager(principal: AuthenticatedPrincipal) -> bool:
    return principal.has_scope("shares:manage") or principal.has_scope("*")


def _errors(fn: Callable[..., Any], *args: Any) -> Any:
    from backend.services.encrypted_shares import EncryptedShareError

    try:
        return fn(*args)
    except KeyError:
        raise HTTPException(status_code=404, detail="There is no such encrypted shared folder.") from None
    except PermissionError as e:
        raise ApiError(403, str(e), "encshare_not_listed") from None
    except LookupError as e:
        raise ApiError(404, str(e), "encshare_no_own_password") from None
    except ValueError as e:
        raise ApiError(400, str(e), "encshare_invalid") from None
    except EncryptedShareError as e:
        raise ApiError(STATUS.get(e.key, 409), str(e), f"encshare_{e.key}") from None


def _log(event: str, request: Request, principal: AuthenticatedPrincipal, details: dict[str, Any], ok: bool) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        event,
        "success" if ok else "failure",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details=details,
    )


async def _run(
    event: str,
    request: Request,
    principal: AuthenticatedPrincipal,
    name: str,
    said: Callable[[dict[str, Any]], dict[str, Any]],
    fn: Callable[..., Any],
    *args: Any,
) -> dict[str, Any]:
    """`fn(*args)` in a thread, written to the security log either way: what `said` picks from the
    answer when it worked (names only), why when it did not. Never the request's secrets."""
    from starlette.exceptions import HTTPException as Refused  # ApiError's base too

    try:
        done = await asyncio.to_thread(_errors, fn, *args)
    except Refused as e:
        if getattr(e, "error", "") == "encshare_wrong_secret":
            count_failure(request)
        why = {"share": name, "why": str(getattr(e, "error", "") or e.status_code)}
        await asyncio.to_thread(_log, event, request, principal, why, False)
        raise
    await asyncio.to_thread(_log, event, request, principal, {"share": name, **said(done)}, True)
    return done


@router.get("/encrypted-shares", dependencies=[READ])
async def get_encrypted_shares(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The encrypted shared folders this person is on the list of (every one, for an administrator
    who manages shares): open or locked, and whether they have a password of their own for it."""
    from backend.services import encrypted_share_people as esp

    found = await asyncio.to_thread(esp.listing, principal.username or "", _manager(principal))
    return {"folders": found}


@router.put("/shares/{name}/encryption-people", dependencies=[WRITE, PEOPLE_GUESSES])
async def put_people(
    name: str,
    req: EncryptedSharePeopleIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """A new list of who may open the folder, with its password or recovery key. Those taken off it
    lose it at once (SMB sessions included) with any password of their own for it."""
    from backend.services import encrypted_share_people as esp

    def change(*args: Any) -> dict[str, Any]:
        if not _manager(principal):
            raise PermissionError("Only an administrator who manages shared folders changes who may open one.")
        return esp.set_people(*args)

    def said(done: dict[str, Any]) -> dict[str, Any]:
        return {k: done.get(k) for k in ("added", "removed", "passwords_removed")}

    event = "storage.encrypted_share_people"
    return await _run(event, request, principal, name, said, change, name, req.people, req.secret, req.forget_passwords)


@router.put("/shares/{name}/own-password", dependencies=[WRITE, OWN_GUESSES])
async def put_own_password(
    name: str,
    req: EncryptedShareOwnPasswordIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """A password of one's own for the folder, given its password or recovery key once (to change
    it, one's own password as it is now does too). Only for the people on its list."""
    from backend.services import encrypted_share_people as esp

    def said(done: dict[str, Any]) -> dict[str, Any]:
        return {"person": done.get("person"), "action": "changed" if done.get("changed") else "added"}

    args = (name, principal.username or "", req.secret, req.new_password)
    return await _run("storage.encrypted_share_own_password", request, principal, name, said, esp.set_own, *args)


@router.delete("/shares/{name}/own-password", dependencies=[WRITE])
async def delete_own_password(
    name: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """One's own password for the folder taken away; its password and recovery key still open it."""
    from backend.services import encrypted_share_people as esp

    def said(done: dict[str, Any]) -> dict[str, Any]:
        return {"person": done.get("person"), "action": "removed"}

    args = (name, principal.username or "")
    return await _run("storage.encrypted_share_own_password", request, principal, name, said, esp.remove_own, *args)
