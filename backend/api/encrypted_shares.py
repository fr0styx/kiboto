"""Shared folders encrypted as a whole: made from the new-shared-folder form by an administrator, then
locked and unlocked from the share list. Two engines answer: ZFS's own encryption on a ZFS pool
(services/folder_zfs_shares.py, a dataset of its own) and gocryptfs elsewhere
(services/encrypted_shares.py). Each route takes the shared folder's name; the engine whose record
holds it does the work.

Who may unlock, lock and change the password of one: an administrator who manages shares, or a
person on the folder's own list (its maker and the people chosen when it was made). Opening it
needs its password or its recovery key: an administrator's own password never opens it. Every
unlock, lock and key change is written to the security log, with its outcome and no secret."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, client_ip, get_current_principal, require_scope
from backend.errors import ApiError
from backend.rate_limit import count_failure, failed_tries

router = APIRouter(prefix="/storage/shares", tags=["Storage"])
WRITE = Depends(require_scope("files:write", "shares:manage", "shares:user_write", "storage:write", "storage:admin"))
# each route that takes the folder's secret has its own limit, of WRONG tries only (5 a minute per
# person): unlocking, then changing a password, never meets a limit another step used up
WRONG_SECRET = "encshare_wrong_secret"


class EncryptedShareSecretIn(BaseModel):
    secret: str = Field(min_length=1, max_length=256)  # the password, or the recovery key


class EncryptedSharePasswordIn(BaseModel):
    secret: str = Field(min_length=1, max_length=256)  # the old password, or the recovery key
    new_password: str = Field(min_length=1, max_length=256)


def _engine(name: str) -> Any:
    """The engine module whose record holds the encrypted shared folder `name`."""
    from backend.services import encrypted_shares, folder_zfs_shares

    return folder_zfs_shares if folder_zfs_shares.path_of(name) else encrypted_shares


def _record(name: str) -> dict[str, Any] | None:
    from backend.services import encrypted_share_state as st
    from backend.services import folder_zfs_shares, folder_zfs_state

    path = folder_zfs_shares.path_of(name)
    return folder_zfs_state.folders().get(path) if path else st.record().get(name)


def _may(principal: AuthenticatedPrincipal, name: str) -> None:
    r = _record(name)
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


def _logged(event: str, request: Request, principal: AuthenticatedPrincipal, name: str, ok: bool) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        event,
        "success" if ok else "failure",
        actor_id=getattr(principal, "user_id", None),
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"share": name},
    )


async def _run(
    event: str, request: Request, principal: AuthenticatedPrincipal, name: str, what: str, *args: Any
) -> Any:
    """The engine's `what` for the folder `name`, written to the security log either way."""
    from starlette.exceptions import HTTPException as Refused  # ApiError's base too

    try:
        _may(principal, name)
        done = await asyncio.to_thread(_errors, getattr(_engine(name), what), name, *args)
    except Refused as e:
        if getattr(e, "error", "") == WRONG_SECRET:
            count_failure(request)  # only wrong secrets count toward the route's limit
        await asyncio.to_thread(_logged, event, request, principal, name, False)
        raise
    await asyncio.to_thread(_logged, event, request, principal, name, True)
    return done


@router.post("/{name}/unlock", dependencies=[WRITE, Depends(failed_tries("encshare.unlock", 5, 60))])
async def post_unlock(
    name: str,
    req: EncryptedShareSecretIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Opens it with its password or its recovery key."""
    return await _run("storage.encrypted_share_unlocked", request, principal, name, "unlock", req.secret)


@router.post("/{name}/lock", dependencies=[WRITE])
async def post_lock(
    name: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Locks it: SMB (and NFS, on ZFS) stop serving it, then it is closed (refused while a file in it
    is open)."""
    return await _run("storage.encrypted_share_locked", request, principal, name, "lock")


@router.post("/{name}/encryption-password", dependencies=[WRITE, Depends(failed_tries("encshare.password", 5, 60))])
async def post_password(
    name: str,
    req: EncryptedSharePasswordIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """A new password, given the old one or the recovery key."""
    return await _run(
        "storage.encrypted_share_password", request, principal, name, "change_password", req.secret, req.new_password
    )


@router.post("/{name}/recovery-key", dependencies=[WRITE, Depends(failed_tries("encshare.recovery", 5, 60))])
async def post_recovery_key(
    name: str,
    req: EncryptedShareSecretIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """A new recovery key, given the password or the current recovery key: shown this once, and the
    old one no longer opens the folder (copies of it made before, in snapshots and backups, still do).
    On a ZFS pool only."""
    from backend.services import folder_zfs_shares

    if not folder_zfs_shares.path_of(name) and _record(name):
        raise ApiError(
            409, "A new recovery key is made only for an encrypted folder on a ZFS pool.", "encshare_zfs_only"
        )
    return await _run("storage.encrypted_share_recovery", request, principal, name, "new_recovery", req.secret)


class OpenAtStartIn(BaseModel):
    on: bool
    secret: str = Field(default="", max_length=256)  # the password or the recovery key, to turn it on


@router.post(
    "/{name}/open-at-start",
    dependencies=[Depends(require_scope("shares:manage")), Depends(failed_tries("encshare.atstart", 5, 60))],
)
async def post_open_at_start(
    name: str,
    req: OpenAtStartIn,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Open at start on or off (administrators only): on, the folder's key is sealed to this
    machine's security chip (TPM) and it unlocks by itself when the machine starts, which needs its
    password or recovery key; off, it stays locked after a restart again."""
    if req.on and not req.secret:
        raise ApiError(400, "Type the folder's password or recovery key to turn this on.", "encshare_invalid")
    event = "storage.encrypted_share_open_at_start"
    return await _run(event, request, principal, name, "set_open_at_start", req.secret if req.on else "", req.on)


# --- for the new-shared-folder route (api/storage.py) ---------------------------------------------------
def ready(adapter: Any, req: Any, username: str) -> dict[str, Any]:
    """Before the shared folder is made: everything checked, and the folder registered as encrypted.
    {"name", "path", "password", "quota_bytes"} for finish()."""
    from backend.services import encrypted_shares as es

    if req.security == "public":
        raise ApiError(400, "An encrypted shared folder can't be open to guests.", "encshare_guests")
    default = getattr(adapter, "_default_share_folder", None)
    chosen = [u for u, p in (req.user_permissions or {}).items() if p in ("rw", "ro")]
    people = list(dict.fromkeys([u for u in (username, *chosen) if u]))
    try:
        path = req.path or (default(req.name) if default else "")
        if not path:
            raise ValueError("Choose a folder on a pool for the encrypted shared folder.")
        pool = _zfs_pool(path)
        if pool:
            return _ready_zfs(req, pool, path, people)
        es.refuse_new(path, nfs=req.export_nfs, timemachine=req.timemachine)
        es.check_password(req.encrypt_password)
    except ValueError as e:
        raise ApiError(400, str(e), f"encshare_{getattr(e, 'key', 'invalid')}") from None
    try:
        es.prepare(req.name, path, people or None)
    except ValueError as e:
        raise ApiError(400, str(e), "encshare_taken") from None
    return {"name": req.name, "path": path, "password": req.encrypt_password, "quota_bytes": (req.quota_gb or 0) << 30}


def _zfs_pool(path: str) -> str:
    """The ZFS pool the folder is made in by ZFS's own encryption; "" when gocryptfs makes it."""
    from backend.services import folder_zfs_shares

    return folder_zfs_shares.pool_for(path)


def _ready_zfs(req: Any, pool: str, path: str, people: list[str]) -> dict[str, Any]:
    """On a ZFS pool: the encrypted dataset made now, so the shared folder is made on it. NFS and
    snapshots work; Time Machine does not."""
    from backend.services import folder_zfs, folder_zfs_shares

    if req.timemachine:
        raise ValueError("A Time Machine folder can't be encrypted here: Time Machine encrypts its own backups.")
    name = os.path.basename(os.path.normpath(path))
    if name != req.name:
        raise ValueError("On a ZFS pool, an encrypted shared folder's folder has the shared folder's own name.")
    try:
        made = folder_zfs_shares.make(pool, name, req.encrypt_password, people or None)
    except (RuntimeError, LookupError) as e:
        raise ApiError(409, f"The encrypted shared folder was not made: {e}", "encshare_failed") from None
    except ValueError as e:
        if str(e) == folder_zfs.WRONG:  # never for a new folder; said plainly all the same
            raise ApiError(409, str(e), "encshare_failed") from None
        raise
    return {"engine": "zfs", "name": req.name, "path": made["path"], "recovery_key": made["recovery_key"]}


def abandon(enc: dict[str, Any] | None) -> None:
    if enc and enc.get("engine") == "zfs":
        # made but not shared: locked again, so its files are never readable without a share that
        # says so. It stays in the record, and its dataset in the pool (no folder is ever destroyed).
        from backend.services import folder_zfs_shares
        from backend.services.encrypted_shares import EncryptedShareError

        try:
            folder_zfs_shares.lock_path(enc["path"])
        except (KeyError, EncryptedShareError) as e:
            from backend.config import logger

            logger.warning("[Encrypted shares] %s stays open after a failed sharing: %s", enc["name"], e)
    elif enc:
        from backend.services import encrypted_shares as es

        es.abandon(enc["name"])


def finish(adapter: Any, enc: dict[str, Any]) -> dict[str, Any]:
    """Once the shared folder is made: its encrypted files, key box and first opening. The answer
    carries its recovery key, shown this once. A making that fails takes the share off again."""
    from backend.services import encrypted_shares as es

    if enc.get("engine") == "zfs":  # made and opened before the shared folder was
        from backend.services import folder_zfs_shares

        state = folder_zfs_shares.states().get(enc["name"])
        return {"recovery_key": enc["recovery_key"], "unlocked": True, "encryption": state, "name": enc["name"]}

    try:
        made = es.create(enc["name"], enc["password"], int(enc["quota_bytes"]))
    except (OSError, ValueError, RuntimeError, KeyError, es.EncryptedShareError) as e:
        es.abandon(enc["name"])
        try:
            adapter.delete_share(name=enc["name"])
        except (OSError, ValueError, RuntimeError) as gone:
            from backend.config import logger

            logger.warning("[Encrypted shares] %s stays listed after a failed making: %s", enc["name"], gone)
        raise _not_made(e) from None
    return {"recovery_key": made["recovery_key"], "encryption": es.state(enc["name"]), **made}


def _not_made(e: Exception) -> ApiError:
    """A making that stopped, with its plain reason and key for the screen (never a 500, whose
    sentence the reader is not shown). A disk's refusal says what the disk said, not its paths."""
    from backend.services.encrypted_shares import EncryptedShareError

    status, key, why = 409, "failed", str(e)
    if isinstance(e, EncryptedShareError):
        key = e.key
    elif isinstance(e, ValueError):
        status, key = 400, "invalid"
    elif isinstance(e, KeyError):
        why = "it was no longer waiting to be made. Try again."
    elif isinstance(e, OSError):
        why = e.strerror or "the disk refused."
    return ApiError(status, f"The encrypted shared folder was not made: {why}", f"encshare_{key}")
