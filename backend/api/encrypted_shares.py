"""Shared folders encrypted as a whole (services/encrypted_shares.py, gocryptfs on pools that are not
ZFS): made from the new-shared-folder form by an administrator, then locked and unlocked from the
share list.

Who may unlock, lock and change the password of one: an administrator who manages shares, or a
person on the folder's own list (its maker and the people chosen when it was made). Opening it
needs its password or its recovery key: an administrator's own password never opens it."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.rate_limit import rate_limit

router = APIRouter(prefix="/storage/shares", tags=["Storage"])
WRITE = Depends(require_scope("files:write", "shares:manage", "shares:user_write", "storage:write", "storage:admin"))


class EncryptedShareSecretIn(BaseModel):
    secret: str = Field(min_length=1, max_length=256)  # the password, or the recovery key


class EncryptedSharePasswordIn(BaseModel):
    secret: str = Field(min_length=1, max_length=256)  # the old password, or the recovery key
    new_password: str = Field(min_length=1, max_length=256)


def _may(principal: AuthenticatedPrincipal, name: str) -> None:
    from backend.services import encrypted_share_state as st

    r = st.record().get(name)
    if not r:
        raise HTTPException(status_code=404, detail="There is no such encrypted shared folder.")
    if principal.has_scope("shares:manage") or principal.has_scope("*"):
        return
    people = r.get("people")
    me = (principal.username or "").lower()
    if isinstance(people, list) and me and any(str(p).lower() == me for p in people):
        return
    raise HTTPException(status_code=403, detail="You can't open or lock this folder.")


def _errors(fn: Any, *args: Any) -> Any:
    from backend.services.encrypted_shares import EncryptedShareError

    try:
        return fn(*args)
    except KeyError:
        raise HTTPException(status_code=404, detail="There is no such encrypted shared folder.") from None
    except ValueError as e:
        raise ApiError(400, str(e), "encshare_invalid") from None
    except EncryptedShareError as e:
        status = 429 if e.key == "rate_limited" else 403 if e.key == "wrong_secret" else 409
        raise ApiError(status, str(e), f"encshare_{e.key}") from None


@router.post("/{name}/unlock", dependencies=[WRITE, Depends(rate_limit("encshare.unlock", 5, 60))])
async def post_unlock(
    name: str, req: EncryptedShareSecretIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Opens it with its password or its recovery key."""
    from backend.services import encrypted_shares as es

    _may(principal, name)
    return await asyncio.to_thread(_errors, es.unlock, name, req.secret)


@router.post("/{name}/lock", dependencies=[WRITE])
async def post_lock(name: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Locks it: SMB stops serving it, then it is unmounted (refused while a file in it is open)."""
    from backend.services import encrypted_shares as es

    _may(principal, name)
    return await asyncio.to_thread(_errors, es.lock, name)


@router.post("/{name}/encryption-password", dependencies=[WRITE, Depends(rate_limit("encshare.password", 5, 60))])
async def post_password(
    name: str, req: EncryptedSharePasswordIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """A new password, given the old one or the recovery key."""
    from backend.services import encrypted_shares as es

    _may(principal, name)
    return await asyncio.to_thread(_errors, es.change_password, name, req.secret, req.new_password)


# --- for the new-shared-folder route (api/storage.py) ---------------------------------------------------
def ready(adapter: Any, req: Any, username: str) -> dict[str, Any]:
    """Before the shared folder is made: everything checked, and the folder registered as encrypted.
    {"name", "path", "password", "quota_bytes"} for finish()."""
    from backend.services import encrypted_shares as es

    if req.security == "public":
        raise ApiError(400, "An encrypted shared folder can't be open to guests.", "encshare_guests")
    default = getattr(adapter, "_default_share_folder", None)
    try:
        path = req.path or (default(req.name) if default else "")
        if not path:
            raise ValueError("Choose a folder on a pool for the encrypted shared folder.")
        es.refuse_new(path, nfs=req.export_nfs, timemachine=req.timemachine)
        es.check_password(req.encrypt_password)
    except ValueError as e:
        raise ApiError(400, str(e), f"encshare_{getattr(e, 'key', 'invalid')}") from None
    chosen = [u for u, p in (req.user_permissions or {}).items() if p in ("rw", "ro")]
    people = list(dict.fromkeys([u for u in (username, *chosen) if u]))
    try:
        es.prepare(req.name, path, people or None)
    except ValueError as e:
        raise ApiError(400, str(e), "encshare_taken") from None
    return {"name": req.name, "path": path, "password": req.encrypt_password, "quota_bytes": (req.quota_gb or 0) << 30}


def abandon(enc: dict[str, Any] | None) -> None:
    if enc:
        from backend.services import encrypted_shares as es

        es.abandon(enc["name"])


def finish(adapter: Any, enc: dict[str, Any]) -> dict[str, Any]:
    """Once the shared folder is made: its encrypted files, key box and first opening. The answer
    carries its recovery key, shown this once. A making that fails takes the share off again."""
    from backend.services import encrypted_shares as es

    try:
        made = es.create(enc["name"], enc["password"], int(enc["quota_bytes"]))
    except (OSError, ValueError, RuntimeError, KeyError, es.EncryptedShareError) as e:
        es.abandon(enc["name"])
        try:
            adapter.delete_share(name=enc["name"])
        except (OSError, ValueError, RuntimeError) as gone:
            from backend.config import logger

            logger.warning("[Encrypted shares] %s stays listed after a failed making: %s", enc["name"], gone)
        raise ApiError(500, f"The encrypted shared folder was not made: {e}", "encshare_failed") from None
    return {"recovery_key": made["recovery_key"], "encryption": es.state(enc["name"]), **made}
