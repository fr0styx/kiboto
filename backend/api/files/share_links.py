"""Share links: create, list, revoke, and the public pages and downloads behind them.

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import contextlib
import mimetypes
import os
import secrets
import threading
import time
import zipfile
from typing import IO, Any, Literal, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import backend.config as config
from backend.api.files import upload_links
from backend.api.files.common import _contained, _user_file_headers
from backend.api.files.media_player import check_rating
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.disposition import disposition
from backend.errors import ApiError, said
from backend.fsutil import atomic_write_json, prune_download, read_json, resolve_within
from backend.passwords import hash_password, verify_password
from backend.rate_limit import rate_limit
from backend.services import outside_page, public_links
from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access, files_admin, user_can_access_path
from backend.services.private_pass import holds_homes, link_owner

router = APIRouter()


SHARE_LINKS_FILE = os.path.join(config.DATA_DIR, "shared_links.json")


_SHARE_LOCK = asyncio.Lock()


def _load_share_links() -> dict[str, Any]:
    try:
        return read_json(SHARE_LINKS_FILE, {})
    except Exception:
        return {}


EXPIRED_KEPT_S = 7 * 86400


def _drop_long_expired(links: dict[str, Any], now: float) -> dict[str, Any]:
    """Links that ended more than a week ago leave the file (SET-01); until then the list shows
    them as ended."""
    return {
        token: item
        for token, item in links.items()
        if not (item.get("expires_at") and now - float(item["expires_at"]) > EXPIRED_KEPT_S)
    }


def _save_share_links(links: dict[str, Any]) -> None:
    """Saves share links; a failure is an error the caller sees, never a silent "ok" (SEC-10)."""
    try:
        atomic_write_json(SHARE_LINKS_FILE, links)
    except Exception as e:
        logger.error("[FS] Failed to persist share links: %s", e)
        raise HTTPException(
            status_code=500, detail="The share links could not be saved (is the disk full?). Nothing was changed."
        ) from e


# the longest end a link may have (files_settings.LINK_DAYS' longest, 30 days); past it only "no end",
# which needs a password and the household's leave
LINK_MAX_HOURS = 30 * 24


class CreateShareLinkRequest(BaseModel):
    path: str
    # -1 (nothing said): the household's default, 7 days unless Files' Settings says otherwise; null or 0
    # asks for a link that never ends, which needs a password and the household's leave (filesui-c);
    # at most the longest end Files offers (A11-SEC-1): longer is "no end", with its rules
    expires_hours: int | None = Field(default=-1, ge=-1, le=LINK_MAX_HOURS)
    max_downloads: int | None = None
    password: str | None = None
    label: str | None = None
    # "upload": a send-me-files link on a folder (NFEAT-2), at most max_upload_mb in all
    kind: Literal["download", "upload"] = "download"
    max_upload_mb: int | None = Field(default=None, ge=1, le=1024 * 1024)


# Sliding-window rate limiter for shared link password attempts: IP (IPv6 per /64) -> list of timestamps
_SHARE_PWD_ATTEMPTS: dict[str, list[float]] = {}
# Wrong passwords per link, from any address (OS9-SECURITY-8): token -> {"fails": [times], "until": locked until}
_LINK_PWD_TRIES: dict[str, dict[str, Any]] = {}
LINK_FAIL_LIMIT = 50
LINK_FAIL_WINDOW_S = 3600
LINK_LOCK_S = 15 * 60


_SHARE_PWD_LOCK = asyncio.Lock()


def _get_client_ip(request: Request) -> str:
    from backend.auth import counter_ip

    return counter_ip(request)


def _pw_key(ip: str) -> str:
    """The key wrong passwords are counted under: the address, IPv6 per /64 (one home or one
    attacker owns the whole block, OS9-SECURITY-8); "" (not counted) for a container bridge's
    address, which every visitor behind a tunnel app shares (OS9-SECURITY-7)."""
    from backend import bridge_peers
    from backend.api.auth import ip_key

    return "" if bridge_peers.on_bridge(ip) else ip_key(ip)


def _link_locked(token: str, now: float) -> bool:
    entry = _LINK_PWD_TRIES.get(token)
    return bool(entry and entry.get("until", 0.0) > now)


def _link_failed(token: str, now: float) -> bool:
    """Counts a wrong password for the link; True when this one locks it."""
    entry = _LINK_PWD_TRIES.setdefault(token, {"fails": [], "until": 0.0})
    entry["fails"] = [t for t in entry["fails"] if now - t < LINK_FAIL_WINDOW_S] + [now]
    if len(entry["fails"]) < LINK_FAIL_LIMIT:
        return False
    entry.update(fails=[], until=now + LINK_LOCK_S)
    return True


def _tell_link_maker(item: dict[str, Any]) -> None:
    from backend import i18n
    from backend.services.notifications import alert_text, notify_person

    named = item.get("label") or os.path.basename(str(item.get("path") or ""))
    label = named or "a file or folder"
    logger.warning("[ShareLink] %s locked after %s wrong passwords", label, LINK_FAIL_LIMIT)
    minutes = LINK_LOCK_S // 60
    notify_person(
        str(item.get("created_by") or ""),
        "A share link was locked",
        f"Your share link for {label} got {LINK_FAIL_LIMIT} wrong passwords within an hour, so it is locked "
        f"for {minutes} minutes. If you did not expect this, delete the link or give it a longer password.",
        text=alert_text(
            "link_locked",
            label=named or i18n.ref("alert.link_locked.unnamed", label),
            n=LINK_FAIL_LIMIT,
            minutes=minutes,
        ),
    )


def _refuse_if_link_locked(token: str) -> None:
    if _link_locked(token, time.time()):
        raise HTTPException(
            status_code=429,
            detail="This link is locked for a while after too many wrong passwords. Try again later.",
        )


async def _count_link_failure(token: str, item: dict[str, Any]) -> None:
    if _link_failed(token, time.time()):
        await asyncio.to_thread(_tell_link_maker, item)


async def _check_share_rate_limit(ip: str):
    now = time.time()
    ip = _pw_key(ip)
    if not ip:
        return
    async with _SHARE_PWD_LOCK:
        attempts = _SHARE_PWD_ATTEMPTS.get(ip, [])
        attempts = [t for t in attempts if now - t < 600]
        _SHARE_PWD_ATTEMPTS[ip] = attempts
        if len(attempts) >= 5:
            raise HTTPException(
                status_code=429,
                detail="Too many failed password attempts. Please wait 10 minutes before retrying.",
            )


async def _record_failed_share_attempt(ip: str):
    now = time.time()
    ip = _pw_key(ip)
    if not ip:
        return
    async with _SHARE_PWD_LOCK:
        attempts = _SHARE_PWD_ATTEMPTS.get(ip, [])
        attempts = [t for t in attempts if now - t < 600]
        attempts.append(now)
        _SHARE_PWD_ATTEMPTS[ip] = attempts


async def _reset_share_rate_limit(ip: str):
    async with _SHARE_PWD_LOCK:
        _SHARE_PWD_ATTEMPTS.pop(_pw_key(ip), None)


@router.post(
    "/fs/share-links",
    dependencies=[
        Depends(require_scope("files:write", "shares:user_write", "storage:admin")),
        Depends(rate_limit("share.create", 30, 3600)),
    ],
)
@router.post(
    "/share-links",
    dependencies=[
        Depends(require_scope("files:write", "shares:user_write", "storage:admin")),
        Depends(rate_limit("share.create", 30, 3600)),
    ],
)
async def create_share_link(
    req: CreateShareLinkRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Generates a secure, temporary or password-protected public share link for a file or folder."""
    target_path = req.path.strip()
    await asyncio.to_thread(may_link, principal, target_path, req.kind)
    real_target = _contained(target_path, must_exist=True)
    if await asyncio.to_thread(holds_homes, real_target):  # every person's private folder would go out (FM-1)
        raise HTTPException(
            status_code=403,
            detail="This folder holds everyone's private folders. Share a folder inside it instead.",
        )
    await asyncio.to_thread(refuse_others_private, real_target, principal.username or "")
    # a video above the maker's own age limit can't be handed out (OS9-FILESMEDIA-2)
    await asyncio.to_thread(check_rating, real_target, principal)

    if resolve_within(real_target, ALLOWED_BROWSE_ROOTS) is None:
        raise HTTPException(status_code=403, detail="Path outside allowed folders")

    is_dir = await asyncio.to_thread(os.path.isdir, real_target)
    if req.kind == "upload" and not is_dir:
        raise HTTPException(status_code=400, detail="Only a folder can receive files.")
    if req.kind == "upload" and not await asyncio.to_thread(upload_links.writable, real_target):
        raise upload_links.unwritable()  # every file sent would fail (T20-3)
    token = secrets.token_urlsafe(24)
    now = time.time()
    expires_at, rules = link_end(req.expires_hours, req.password, now)
    if req.kind == "upload":
        req.max_upload_mb = upload_size(req.max_upload_mb, rules)

    password_hash = None
    if req.password and req.password.strip():
        password_hash = await asyncio.to_thread(hash_password, req.password.strip())

    link_data = {
        "token": token,
        "path": target_path,
        "is_dir": is_dir,
        "filename": os.path.basename(real_target),
        "real": real_target,  # what it is now: a link put in its place later is refused (OS10-SEC-12)
        "label": req.label or os.path.basename(real_target),
        "created_by": principal.username,
        "created_by_id": principal.user_id,  # the maker is this account, never a later one of the same name
        "created_at": now,
        "expires_at": expires_at,
        "max_downloads": req.max_downloads if req.max_downloads and req.max_downloads > 0 else None,
        "download_count": 0,
        "has_password": password_hash is not None,
        "password_hash": password_hash,
    }
    if req.kind == "upload":
        link_data.update(
            kind="upload",
            max_downloads=None,
            max_upload_mb=req.max_upload_mb or upload_links.DEFAULT_LIMIT_MB,  # the household's (upload_size)
            received_bytes=0,
            received_count=0,
        )

    async with _SHARE_LOCK:
        links = _drop_long_expired(_load_share_links(), now)
        links[token] = link_data
        _save_share_links(links)
    _note_link(real_target, expires_at)

    sanitized = dict(link_data)
    sanitized.pop("password_hash", None)
    sanitized.pop("real", None)
    sanitized["url"] = f"/api/fs/shared/{token}"
    sanitized["public_url"] = public_links.public_url(token)  # from anywhere, when that is on (NFEAT-2)
    return sanitized


def may_link(principal: AuthenticatedPrincipal, path: str, kind: str | None) -> None:
    """Refuses (ApiError, HTTPException) a person who may not hand `path` out by a link now: kids and
    guests never (SEC-6, like album links); a public link hands the folder to anyone with the link, so
    it needs write there (B11, SEC-30), unless the household lets everyone who can open a folder make
    links (Files' Settings, filescv-c). Asked again when a link is changed (A11-SEC-1)."""
    check_user_path_access(path, principal, write=may_make_links(principal, kind))


def may_make_links(principal: AuthenticatedPrincipal, kind: str | None = None) -> bool:
    """Refuses (ApiError) a person the household's rules keep from making links for outsiders: kids
    and guests never (SEC-6), everyone but administrators when links are for administrators only.
    Returns whether the link needs write where it points (_link_needs_write). Files links and Photos
    album links ask this same check (A11-QA-1)."""
    if getattr(principal, "role_id", "") in NO_LINK_ROLES:
        raise ApiError(
            403, "Kids and guests can't make links for outsiders.", "share_link_role", text=said("share_link_role")
        )
    return _link_needs_write(principal, kind)


def upload_size(asked: int | None, rules: dict[str, Any]) -> int:
    """How much a new upload link takes in all: the household's "Upload links take up to" when none
    is chosen, and never more than it (A11-QA-2): the rule keeps outsiders from filling the pool."""
    cap = int(rules["upload_mb"])
    if asked and asked > cap:
        raise ApiError(400, "Your household lets an upload link take less than that.", "link_upload_over")
    return asked or cap


def _link_needs_write(principal: AuthenticatedPrincipal, kind: str | None) -> bool:
    """The household's "Who may make links" (filescv-c): administrators only refuses everyone else;
    "everyone" lets a person who can only look at a folder make a link to it (a link that takes
    files in still needs write). Kids and guests never make one, whatever the rule (SEC-6)."""
    from backend.services import files_settings

    who = files_settings.load()["links"]["who"]
    if who == "admins" and not files_admin(principal):
        raise ApiError(403, "Only administrators make links in this household.", "share_link_admins")
    return who != "everyone" or kind == "upload"


def _note_link(real_target: str, expires_at: float | None) -> None:
    """Activity's words for the new link: the file or folder's name and when the link ends; nothing
    for one inside a home folder (homes are never recorded)."""
    from backend.services import change_record, file_activity

    if file_activity.in_private(real_target):
        return
    change_record.detail(name=os.path.basename(real_target.rstrip("/")), ends=int(expires_at) if expires_at else None)


def link_end(expires_hours: int | None, password: str | None, now: float) -> tuple[float | None, dict[str, Any]]:
    """When a new link stops, by the household's link rules (Files' Settings, filesui-c): its default
    when none is chosen (-1); "no end" (None or 0) only where the household allows it, and with a
    password; a password always where the household asks for one. Files links and Photos album
    links both ask it (A11-QA-1). Returns the end and the rules."""
    from backend.services import files_settings

    rules = files_settings.load()["links"]
    has_password = bool(password and password.strip())
    hours = rules["default_days"] * 24 if expires_hours == -1 else expires_hours
    if rules["always_password"] and not has_password:
        slug = "link_password_needed"  # gitleaks:allow (an error slug, no secret)
        raise ApiError(400, "Your household asks for a password on every link.", slug)
    if hours and hours > 0:
        return now + hours * 3600, rules
    if not rules["allow_no_end"]:
        raise ApiError(403, "Links in your household always end. Choose when this one stops.", "link_no_end_off")
    if not has_password:
        raise HTTPException(
            status_code=400,
            detail="A link that never ends needs a password. Choose when it ends, or set a password.",
        )
    return None, rules


def _maker_account(item: dict[str, Any], users: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The account that made a link, whatever its state: by the id the link keeps; for a link made
    before ids were kept, the account of that name unless it was made after the link (then the
    maker's account was deleted and someone else took the name). None when the maker is gone.
    `users` caches the accounts by name for one listing."""
    from backend.users_db import get_user_by_username

    name = str(item.get("created_by") or "")
    if not name:
        return None
    if users is not None and name in users:
        user = users[name]
    else:
        user = get_user_by_username(name)
        if users is not None:
            users[name] = user
    if not user:
        return None
    maker_id = item.get("created_by_id")
    if maker_id:
        return user if user.get("id") == maker_id else None
    made = float(item.get("created_at") or 0)
    return None if made and float(user.get("created_at") or 0) > made else user


# kids and guests make no links for outsiders (SEC-6): one made before stops working and stays
# listed for an administrator, as a deleted maker's does
NO_LINK_ROLES = ("kid", "guest")


def _maker_may_not_share(item: dict[str, Any], users: dict[str, Any] | None = None) -> bool:
    """The link's maker is now a kid or a guest: the link is stopped."""
    maker = _maker_account(item, users) if item.get("created_by") else None
    return bool(maker) and maker.get("role_id") in NO_LINK_ROLES


def _stopped(item: dict[str, Any], users: dict[str, Any] | None = None) -> bool:
    """The link no longer works for its maker's sake: their account was deleted, or they may not share."""
    return _maker_deleted(item, users) or _maker_may_not_share(item, users)


def _maker_deleted(item: dict[str, Any], users: dict[str, Any] | None = None) -> bool:
    """A link whose maker's account was deleted: it stops working and stays listed for an
    administrator, who can delete it. Links saved before makers were recorded have none."""
    return bool(item.get("created_by")) and _maker_account(item, users) is None


def _made_by(item: dict[str, Any], principal: AuthenticatedPrincipal, users: dict[str, Any]) -> bool:
    """Whether this signed-in person made the link (not a later account with the maker's name)."""
    if item.get("created_by") != principal.username:
        return False
    maker = _maker_account(item, users)
    return maker is not None and maker.get("id") == principal.user_id


_OWN_LINKS = ("files:read", "shares:user_write", "storage:read", "storage:admin")


@router.get("/fs/share-links", dependencies=[Depends(require_scope(*_OWN_LINKS))])
@router.get("/share-links", dependencies=[Depends(require_scope(*_OWN_LINKS))])
def list_share_links(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Lists active public share links created by the current user or all if admin."""
    links = _load_share_links()
    is_admin = principal.has_scope("superadmin") or principal.has_scope("storage:admin") or principal.has_scope("*")
    now = time.time()

    results = []
    users: dict[str, Any] = {}
    for token, item in links.items():
        if not is_admin and not _made_by(item, principal, users):
            continue
        expired = item.get("expires_at") and now > item["expires_at"]
        limit_reached = item.get("max_downloads") and item.get("download_count", 0) >= item["max_downloads"]
        maker_deleted = _maker_deleted(item, users)
        maker_kid = not maker_deleted and _maker_may_not_share(item, users)

        res = dict(item)
        res.pop("password_hash", None)
        res.pop("created_by_id", None)
        res.pop("real", None)
        if _sealed_for(item, principal):
            res.update(token=sealed_id(token), url=None, public_url=None, path="", sealed=True)
        else:
            res["url"] = f"/api/fs/shared/{token}"
            res["public_url"] = public_links.public_url(token)
        res["is_expired"] = bool(expired)
        res["limit_reached"] = bool(limit_reached)
        res["maker_deleted"] = maker_deleted
        res["maker_may_not_share"] = maker_kid
        res["is_active"] = not expired and not limit_reached and not maker_deleted and not maker_kid
        # Valid, Expired or Broken, for the links page (filesui-c)
        res["state"] = _link_state(item, bool(expired or limit_reached), maker_deleted or maker_kid)
        res["target_gone"] = res["state"] == "broken" and not (maker_deleted or maker_kid)
        results.append(res)

    results.sort(key=lambda x: x.get("created_at", 0), reverse=True)
    return results


def _target_gone(item: dict[str, Any]) -> bool:
    """True when what a link hands out is no longer there. Asked only of an awake drive: a sleeping
    one is never woken to check, and its links count as there."""
    from backend.services.rag_standby import is_backing_disk_in_standby

    real = str(item.get("real") or item.get("path") or "")
    if not real:
        return False
    try:
        if is_backing_disk_in_standby(os.path.dirname(real)):
            return False
    except (OSError, ValueError):
        return False
    return not os.path.lexists(real)


def _link_state(item: dict[str, Any], ended: bool, maker_gone: bool) -> str:
    """'expired' once its time or downloads are used up; 'broken' when its maker can no longer
    share it or what it hands out is gone; 'valid' otherwise."""
    if ended:
        return "expired"
    if maker_gone or _target_gone(item):
        return "broken"
    return "valid"


def sealed_id(token: str) -> str:
    """What the list shows in place of a link's token when the link must not be opened from it: it
    stops the link, and opens nothing. The colon is never in a token."""
    import hashlib

    return "sealed:" + hashlib.sha256(token.encode()).hexdigest()[:32]


def _sealed_for(item: dict[str, Any], principal: AuthenticatedPrincipal) -> bool:
    """A link into another person's private folder, whose folder is shut to this administrator: the
    list shows its label, maker and end, and Stop sharing, but not its address. Its URL opened the
    file as the maker, past the password an administrator gives for that folder (OS10-SEC-11)."""
    from backend.services import private_pass

    owner = private_pass.others_owner(str(item.get("path") or ""), principal)
    return bool(owner) and not private_pass.has(principal, owner)


def _link_token(links: dict[str, Any], given: str) -> str:
    """The token a revoke names: the token itself, or the sealed id the list showed for it."""
    if given in links or not given.startswith("sealed:"):
        return given
    return next((t for t in links if sealed_id(t) == given), given)


_STOP_LINKS = ("files:write", "shares:user_write", "storage:admin")


@router.delete("/fs/share-links/{token}", dependencies=[Depends(require_scope(*_STOP_LINKS))])
@router.delete("/share-links/{token}", dependencies=[Depends(require_scope(*_STOP_LINKS))])
async def revoke_share_link(
    token: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Revokes and deletes an existing share link."""
    async with _SHARE_LOCK:
        links = _load_share_links()
        named, token = token, _link_token(links, token)
        if token not in links:
            raise HTTPException(status_code=404, detail="Share link not found")
        item = links[token]
        is_admin = principal.has_scope("superadmin") or principal.has_scope("storage:admin") or principal.has_scope("*")
        if not is_admin and not await asyncio.to_thread(_made_by, item, principal, {}):
            raise HTTPException(status_code=403, detail="Cannot revoke share link created by another user")
        del links[token]
        _save_share_links(_drop_long_expired(links, time.time()))

    return {"status": "ok", "revoked": named}  # as named: a sealed id never turns into the token


def _closed(page: bool, request: Request, reason: str, status: int, detail: str, maker: str = "") -> Response:
    """A link that can't be opened: a page for a browser (OS9-UI-7), else the API's error. The page is
    in the visitor's language, else in the language of the link's maker."""
    if page:
        return outside_page.notice(request.headers, reason, status, maker)
    raise HTTPException(status_code=status, detail=detail)


def _page_or_raise(page: bool, request: Request, reason: str, exc: HTTPException, maker: str = "") -> Response:
    """A refusal made for the API: for a browser, the page in the visitor's language instead of raw JSON (OS10-UI-5)."""
    if page:
        return outside_page.notice(request.headers, reason, exc.status_code, maker)
    raise exc


@router.post("/fs/shared/{token}")
@router.post("/shared/{token}")
async def access_shared_file_with_password(token: str, request: Request, info: bool = False):
    """Same as the GET route, with the password in a form or JSON body instead of the URL (SEC-21)."""
    password = ""
    ctype = request.headers.get("content-type", "")
    try:
        if "application/json" in ctype:
            password = str((await request.json()).get("password") or "")
        else:
            # urlencoded form from the password page (no python-multipart dependency)
            from urllib.parse import parse_qs

            body = (await request.body())[:4096].decode("utf-8", errors="replace")
            password = (parse_qs(body).get("password") or [""])[0]
    except Exception:
        password = ""
    return await _serve_shared_item(token, request, info, password)


@router.get("/fs/shared/{token}")
@router.get("/shared/{token}")
async def access_shared_file(
    token: str,
    request: Request,
    info: bool = False,
):
    """
    Public access endpoint for shared files and folders (no session needed).
    Allows streaming the file or downloading a zip of a folder. A password goes in
    the X-Share-Password header or a POST body, never in the URL; browsers get a
    small password form.
    """
    return await _serve_shared_item(token, request, info, request.headers.get("X-Share-Password") or "")


def _creator(created_by: str) -> AuthenticatedPrincipal | None:
    """The person who made a link, while their account is active."""
    from backend.users_db import get_user_by_username

    user = get_user_by_username(created_by)
    if not user or user.get("status") != "active":
        return None
    return AuthenticatedPrincipal(
        {
            "user_id": user["id"],
            "username": user["username"],
            "role_id": user.get("role_id"),
            "scopes": user.get("scopes") or [],
        }
    )


def refuse_others_private(real_target: str, maker: str) -> None:
    """No link reaches another person's private folder, not even an administrator's with that
    folder open (FM-5): a link is handed to people without an account and outlives the password
    entry. The files can be copied to a shared folder and shared from there."""
    owner = link_owner(real_target, maker)
    if owner:
        raise ApiError(
            403,
            f"Links can't reach {owner}'s private folder. Copy the files to a shared folder and share them from there.",
            "share_link_private",
            text=said("share_link_private", owner=owner),
        )


def _reaches_others_private(item: dict[str, Any]) -> bool:
    """A link (made before FM-5 too) whose folder or file is in another person's private folder."""
    path = str(item.get("path") or "")
    if path and not os.path.isabs(path):
        path = resolve_within(path, ALLOWED_BROWSE_ROOTS) or ""
    return bool(path) and bool(link_owner(path, str(item.get("created_by") or "")))


def _share_creator_can_read(created_by: str | None, real_target: str) -> bool:
    """A link works only while the person who made it is active and can still read the item.
    Links saved before creators were recorded (no created_by) keep working; none serves a folder
    that holds the private folders (FM-1)."""
    if holds_homes(real_target) or link_owner(real_target, created_by or ""):
        return False  # nor one in another person's private folder (FM-5)
    if not created_by:
        return True
    creator = _creator(created_by)
    return creator is not None and user_can_access_path(real_target, creator)


def _maker_age_check(created_by: str | None) -> Any:
    """For a link whose maker has an age limit, a check of a video path (True: it may go out), as
    the Videos app applies it to them; None when nothing is held back (OS9-FILESMEDIA-2)."""
    from backend.services import video_library, video_ratings

    rated = video_ratings.path_check(created_by) if created_by else None
    if rated is None:
        return None
    return lambda path: not video_library.is_video(path) or rated(os.path.normpath(path))


def _upload_folder(item: dict[str, Any]) -> str:
    """The folder a send-me-files link fills, while it is there and inside the allowed folders."""
    try:
        folder = _contained(item["path"], must_exist=True)
    except HTTPException:
        raise HTTPException(status_code=404, detail="The folder is no longer there.") from None
    if resolve_within(folder, ALLOWED_BROWSE_ROOTS) is None or not os.path.isdir(folder):
        raise HTTPException(status_code=404, detail="The folder is no longer there.")
    return folder


def _share_creator_can_write(created_by: str | None, real_target: str) -> bool:
    """A send-me-files link works only while its maker is active and may still write there."""
    creator = _creator(created_by) if created_by else None
    if creator is None:
        return False
    try:
        check_user_path_access(real_target, creator, write=True)
    except HTTPException:
        return False
    return True


SHARE_ZIP_LIMIT = 5 * 1024**3


SHARE_ZIP_MAX_RUNNING = 2


SHARE_ZIP_SLOT_TTL = 6 * 3600  # a download that never started (client gone) frees its slot later


_SHARE_ZIP_ACTIVE: dict[str, float] = {}


_SHARE_ZIP_LOCK = threading.Lock()


def _share_zip_slot() -> str | None:
    """A slot for one folder download, or None when two are already running."""
    now = time.time()
    with _SHARE_ZIP_LOCK:
        for k in [k for k, t in _SHARE_ZIP_ACTIVE.items() if now - t > SHARE_ZIP_SLOT_TTL]:
            _SHARE_ZIP_ACTIVE.pop(k, None)
        if len(_SHARE_ZIP_ACTIVE) >= SHARE_ZIP_MAX_RUNNING:
            return None
        slot = secrets.token_hex(8)
        _SHARE_ZIP_ACTIVE[slot] = now
        return slot


def _release_share_zip_slot(slot: str) -> None:
    with _SHARE_ZIP_LOCK:
        _SHARE_ZIP_ACTIVE.pop(slot, None)


def _folder_size_capped(folder: str, limit: int) -> int:
    """Total size of a folder; raises ValueError as soon as it passes `limit`."""
    total = 0
    for root_dir, sub_dirs, files in os.walk(folder):
        prune_download(root_dir, sub_dirs, files)
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root_dir, f))
            except OSError:
                continue
            if total > limit:
                raise ValueError("too large")
    return total


# Already-compressed files gain nothing from deflate; storing them saves a CPU core (PERF-17)
STORED_EXTS = frozenset(
    [
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".webp",
        ".heic",
        ".heif",
        ".avif",
        ".jxl",
        ".mp4",
        ".mov",
        ".mkv",
        ".avi",
        ".webm",
        ".m4v",
        ".mp3",
        ".m4a",
        ".aac",
        ".flac",
        ".ogg",
        ".opus",
        ".zip",
        ".7z",
        ".rar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".zst",
        ".pdf",
        ".docx",
        ".xlsx",
        ".pptx",
        ".odt",
        ".ods",
        ".epub",
        ".iso",
        ".dmg",
    ]
)


def zip_entry(fp: str, arcname: str) -> zipfile.ZipInfo:
    """A zip entry for a file: stored when it is already compressed, deflated otherwise."""
    info = zipfile.ZipInfo.from_file(fp, arcname=arcname)
    ext = os.path.splitext(fp)[1].lower()
    info.compress_type = zipfile.ZIP_STORED if ext in STORED_EXTS else zipfile.ZIP_DEFLATED
    return info


def _replaced(item: dict[str, Any], real_target: str) -> bool:
    """The link's file or folder is no longer what it shared: the path now leads somewhere else (a
    link put in its place, served with the maker's rights, OS10-SEC-12). A link made before the
    real path was stored is refused when its last step is a link."""
    real = item.get("real")
    if real:
        return os.path.normpath(str(real)) != real_target
    return os.path.islink(str(item.get("path") or ""))


def _held_file(real_target: str) -> int:
    """The shared file opened without following a link at its last step; 410 when it can't be, or
    is no plain file (swapped for a link or a folder since the check)."""
    import stat

    try:
        fd = os.open(real_target, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        raise HTTPException(status_code=410, detail="The shared file was replaced. Ask for a new link.") from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise HTTPException(status_code=410, detail="The shared file was replaced. Ask for a new link.")
    return fd


class HeldFile(FileResponse):
    """A file served from the file descriptor opened after the checks, not from its path again, so
    nothing swapped in between is read. Linux reaches the held file at /proc/self/fd/N (ranges
    still work); elsewhere (tests on other systems) the path. The descriptor is closed when sent."""

    def __init__(self, fd: int, path: str, **kw: Any) -> None:
        self._fd = fd
        held = f"/proc/self/fd/{fd}"
        super().__init__(held if os.path.exists(held) else path, stat_result=os.fstat(fd), **kw)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        # never pathsend: a server would open the path after the descriptor is closed
        ext = {k: v for k, v in (scope.get("extensions") or {}).items() if k != "http.response.pathsend"}
        try:
            await super().__call__({**scope, "extensions": ext}, receive, send)
        finally:
            with contextlib.suppress(OSError):
                os.close(self._fd)


def open_no_link(path: str) -> IO[bytes]:
    """Opens a file to read without following a link at its last step (O_NOFOLLOW): a link swapped in
    after the check fails to open (OSError) instead of being read through (OS9-FILESMEDIA-1)."""
    return os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb")


class _ZipSink:
    """A write-only stream for zipfile: the bytes written so far, handed out as they come."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.pos = 0

    def write(self, data: bytes, /) -> int:
        self.buf += data
        self.pos += len(data)
        return len(data)

    def tell(self) -> int:
        return self.pos

    def flush(self) -> None:
        return None

    def take(self) -> bytes:
        out = bytes(self.buf)
        self.buf.clear()
        return out


def _stream_folder_zip(folder: str, slot: str = ""):
    """Yields a zip of `folder` while it is built; never holds more than one read buffer (SEC-9)."""
    return _folder_zip(folder, slot)


def _folder_zip(folder: str, slot: str = "", age_ok: Any = None):
    """_stream_folder_zip(); `age_ok`: the link maker's age limit, whose refused videos are left out,
    as in their own downloads (OS9-FILESMEDIA-2)."""
    folder_abs = os.path.realpath(folder)
    sink = _ZipSink()
    try:
        # zipfile only writes, tells and flushes on a stream it was handed (never closes it)
        with zipfile.ZipFile(cast(IO[bytes], sink), mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for root_dir, sub_dirs, files in os.walk(folder):
                prune_download(root_dir, sub_dirs, files)
                for f in files:
                    fp = os.path.join(root_dir, f)
                    real_fp = os.path.realpath(fp)
                    if not (real_fp == folder_abs or real_fp.startswith(folder_abs + os.sep)):
                        logger.warning(f"[Share Download] Skipping symlink outside shared directory: {fp} -> {real_fp}")
                        continue
                    if age_ok is not None and not (age_ok(fp) and age_ok(real_fp)):
                        continue
                    rel = os.path.relpath(fp, os.path.dirname(folder))
                    try:
                        with (
                            open_no_link(real_fp) as src,
                            zf.open(zip_entry(real_fp, rel), "w", force_zip64=True) as dst,
                        ):
                            while block := src.read(1024 * 1024):
                                dst.write(block)
                                if len(sink.buf) >= 256 * 1024:
                                    yield sink.take()
                    except OSError:
                        logger.warning(f"[Share Download] Skipping unreadable file {fp}", exc_info=True)
                    if sink.buf:
                        yield sink.take()
        if sink.buf:
            yield sink.take()
    finally:
        _release_share_zip_slot(slot)


async def _album_answer(token: str, item: dict, info: bool):
    """A shared album's link (the Photos app): its facts, or its script-free page of photos."""
    from backend.services import photo_albums

    if info:
        return await asyncio.to_thread(photo_albums.link_info, token, item)
    page = await asyncio.to_thread(photo_albums.link_page, token, item)
    headers = {"Content-Security-Policy": photo_albums.CSP, "Cache-Control": "no-store"}
    return Response(content=page, media_type="text/html", headers=headers)


def _upload_info(token: str, item: dict[str, Any]) -> dict[str, Any]:
    """A send-me-files link's info: the documented fields, with nothing of the folder's contents."""
    return {
        "token": token,
        "kind": "upload",
        "filename": item.get("label") or "",
        "label": item.get("label") or "",
        "is_dir": True,
        "size_bytes": 0,
        "download_count": 0,
        "max_downloads": None,
        "has_password": bool(item.get("has_password")),
        "expires_at": item.get("expires_at"),
        "max_upload_mb": item.get("max_upload_mb"),
    }


def _file_info(token: str, item: dict[str, Any], real_target: str, is_dir: bool) -> dict[str, Any]:
    """A file or folder link's info, for the page before the download."""
    size = 0
    if not is_dir:
        with contextlib.suppress(OSError):
            size = os.path.getsize(real_target)
    return {
        "token": token,
        "filename": item.get("filename", os.path.basename(real_target)),
        "label": item.get("label"),
        "is_dir": is_dir,
        "size_bytes": size,
        "has_password": bool(item.get("has_password")),
        "expires_at": item.get("expires_at"),
        "download_count": item.get("download_count", 0),
        "max_downloads": item.get("max_downloads"),
    }


async def _serve_shared_item(token: str, request: Request, info: bool, provided_pwd: str):
    from backend.rate_limit import hit as _rl_hit

    # a browser gets a page in the visitor's language instead of the API's JSON (OS9-UI-7)
    page = outside_page.wants_page(request.headers) and not info
    asker = _get_client_ip(request)
    wait = _rl_hit(f"share.access:{asker}", 120, 60)
    if wait:
        busy = HTTPException(
            status_code=429, detail=f"Too many requests. Try again in {wait}s.", headers={"Retry-After": str(wait)}
        )
        return _page_or_raise(page, request, "busy", busy)
    links = _load_share_links()
    if token not in links:
        return _closed(page, request, "missing", 404, "Share link not found or revoked")

    item = links[token]
    now = time.time()
    maker = str(item.get("created_by") or "")  # the page's language when the browser asks for none of Kiboto's

    if item.get("expires_at") and now > item["expires_at"]:
        return _closed(page, request, "expired", 410, "Share link has expired", maker)
    # kept for an administrator, but stopped; or one into another person's private folder (FM-5)
    if await asyncio.to_thread(_stopped, item) or await asyncio.to_thread(_reaches_others_private, item):
        return _closed(page, request, "gone", 410, "This share link is no longer available")

    if item.get("kind") == "upload":  # a send-me-files page: the folder itself is never shown (NFEAT-2)
        if info:
            return _upload_info(token, item)
        return upload_links.page(token, item, outside_page.language(request.headers, maker))

    going_on = not info and _download_going_on(token, asker, request, now)
    if not going_on and item.get("max_downloads") and item.get("download_count", 0) >= item["max_downloads"]:
        return _closed(page, request, "used_up", 410, "Download limit reached for this share link", maker)

    client_ip = _get_client_ip(request)

    if item.get("has_password"):
        try:
            _refuse_if_link_locked(token)
        except HTTPException as e:
            return _page_or_raise(page, request, "locked", e, maker)
        try:
            await _check_share_rate_limit(client_ip)
        except HTTPException as e:
            return _page_or_raise(page, request, "busy", e, maker)
        if not provided_pwd:
            if page:
                return outside_page.password_form(request.headers, maker=maker)
            raise HTTPException(
                status_code=401,
                detail="Password required to access this share",
                headers={"WWW-Authenticate": "ShareLink realm='Shared Resource'"},
            )
        expected_hash = item.get("password_hash") or ""
        if not await asyncio.to_thread(verify_password, provided_pwd.strip(), expected_hash):
            await _count_link_failure(token, item)
            await _record_failed_share_attempt(client_ip)
            if page:  # the form again, saying the password was wrong
                return outside_page.password_form(request.headers, wrong=True, maker=maker)
            raise HTTPException(status_code=401, detail="Incorrect password for this share link")
        await _reset_share_rate_limit(client_ip)

    if item.get("kind") == "album":  # a shared family album of the Photos app: its own page
        return await _album_answer(token, item, info)

    target_path = item["path"]
    try:
        real_target = _contained(target_path, must_exist=True)
    except HTTPException:
        moved = HTTPException(status_code=404, detail="Underlying shared file or folder is no longer available")
        return _page_or_raise(page, request, "file_gone", moved, maker)

    if resolve_within(real_target, ALLOWED_BROWSE_ROOTS) is None:
        outside = HTTPException(status_code=403, detail="Target path is outside allowed system roots")
        return _page_or_raise(page, request, "gone", outside, maker)
    if _replaced(item, real_target):
        swapped = HTTPException(status_code=410, detail="The shared file was replaced. Ask for a new link.")
        return _page_or_raise(page, request, "gone", swapped, maker)
    if not _share_creator_can_read(item.get("created_by"), real_target):
        return _closed(page, request, "gone", 410, "This share link is no longer available", maker)

    is_dir = os.path.isdir(real_target)
    age_ok = await asyncio.to_thread(_maker_age_check, item.get("created_by"))
    if age_ok is not None and not is_dir and not age_ok(real_target):
        detail = "This video is not allowed by the age limit of the person who shared it."
        return _closed(page, request, "age_limit", 403, detail, maker)

    if info:
        return _file_info(token, item, real_target, is_dir)

    if is_dir:
        base_name = os.path.basename(real_target) or "shared_folder"
        # the size check walks the folder: in a thread, so a big folder never freezes the server
        try:
            await asyncio.to_thread(_folder_size_capped, real_target, SHARE_ZIP_LIMIT)
        except ValueError:
            detail = "Shared folder exceeds maximum download size limit (5 GB)."
            return _closed(page, request, "too_big", 400, detail, maker)
        slot = _share_zip_slot()
        if not slot:
            busy = HTTPException(
                status_code=429,
                detail="Too many folder downloads at once. Try again in a minute.",
                headers={"Retry-After": "60"},
            )
            return _page_or_raise(page, request, "busy", busy, maker)

    if is_dir or not going_on:
        if not await _count_download(token):
            if is_dir:
                _release_share_zip_slot(slot)
            return _closed(page, request, "used_up", 410, "Download limit reached for this share link", maker)
        if not is_dir:
            _DOWNLOADS[(token, asker)] = now  # the player's next pieces of this file go on with it

    if is_dir:
        return StreamingResponse(
            _folder_zip(real_target, slot, age_ok),
            media_type="application/zip",
            headers={"Content-Disposition": disposition(f"{base_name}.zip")},
        )
    return _one_file(real_target)


# A shared file's download is counted once: a video player or a download manager asks for it in
# many pieces (Range requests), and counting each one used up a link's download limit after one
# play. The first request counts; a Range request from the same address within DOWNLOAD_IDLE_S of
# the last piece goes on with that download. A request with no Range header is always a new one.
DOWNLOAD_IDLE_S = 30 * 60
_DOWNLOADS: dict[tuple[str, str], float] = {}  # (token, address) -> when its last piece was asked for


def _download_going_on(token: str, client_ip: str, request: Request, now: float) -> bool:
    """Whether this request is a further piece of a download already counted (and renews it)."""
    if len(_DOWNLOADS) > 2000:
        for key in [k for k, at in _DOWNLOADS.items() if now - at > DOWNLOAD_IDLE_S]:
            _DOWNLOADS.pop(key, None)
    last = _DOWNLOADS.get((token, client_ip))
    if not request.headers.get("range") or last is None or now - last > DOWNLOAD_IDLE_S:
        return False
    _DOWNLOADS[(token, client_ip)] = now
    return True


async def _count_download(token: str) -> bool:
    """One more download of the link; False when its limit is reached (checked again here:
    downloads started side by side all passed the check at the top)."""
    async with _SHARE_LOCK:
        cur_links = _load_share_links()
        cur = cur_links.get(token)
        if cur is None:
            return True
        if cur.get("max_downloads") and cur.get("download_count", 0) >= cur["max_downloads"]:
            return False
        cur["download_count"] = cur.get("download_count", 0) + 1
        try:
            _save_share_links(cur_links)
        except HTTPException:
            logger.warning("[FS] Download count not saved; serving the download anyway")
    return True


def _one_file(real_target: str) -> "HeldFile":
    """A single shared file, served from what was opened after the checks (OS10-SEC-12)."""
    media_type = mimetypes.guess_type(real_target)[0] or "application/octet-stream"
    fname = os.path.basename(real_target)
    return HeldFile(
        _held_file(real_target),
        real_target,
        media_type=media_type,
        filename=fname,
        headers={"Content-Disposition": disposition(fname, "inline"), **_user_file_headers(media_type)},
    )


@router.post("/fs/shared/{token}/upload")
@router.post("/shared/{token}/upload")
async def upload_to_shared_folder(token: str, request: Request):
    """A file sent through a send-me-files link (NFEAT-2): the body is the file, X-File-Name its
    name (URL-encoded), X-Share-Password the link's password when it has one."""
    from backend.rate_limit import hit as _rl_hit

    ip = _get_client_ip(request)
    wait = _rl_hit(f"share.upload:{ip}", 200, 3600)
    if wait:
        raise HTTPException(
            status_code=429, detail=f"Too many files. Try again in {wait}s.", headers={"Retry-After": str(wait)}
        )
    item = _load_share_links().get(token)
    if not item or item.get("kind") != "upload":
        raise HTTPException(status_code=404, detail="Share link not found or revoked")
    if item.get("expires_at") and time.time() > item["expires_at"]:
        raise HTTPException(status_code=410, detail="Share link has expired")
    if await asyncio.to_thread(_stopped, item):
        raise HTTPException(status_code=410, detail="This link is no longer available.")
    if item.get("has_password"):
        _refuse_if_link_locked(token)
        await _check_share_rate_limit(ip)
        given = (request.headers.get("X-Share-Password") or "").strip()
        if not given or not await asyncio.to_thread(verify_password, given, item.get("password_hash") or ""):
            await _count_link_failure(token, item)
            await _record_failed_share_attempt(ip)
            raise HTTPException(status_code=401, detail="The password is missing or wrong.")
        await _reset_share_rate_limit(ip)
    folder = await asyncio.to_thread(_upload_folder, item)
    if await asyncio.to_thread(_reaches_others_private, {**item, "path": folder}):  # FM-5
        raise HTTPException(status_code=410, detail="This link is no longer available.")
    if not await asyncio.to_thread(_share_creator_can_write, item.get("created_by"), folder):
        raise HTTPException(status_code=410, detail="This link is no longer available.")
    declared = request.headers.get("content-length") or ""
    if not declared.isdigit():
        raise HTTPException(status_code=411, detail="The upload needs its size (Content-Length).")
    with upload_links.room(token, item, int(declared), folder):  # held until it is counted
        name, size = await upload_links.receive(item, folder, request)
        async with _SHARE_LOCK:
            links = _load_share_links()
            if token in links:
                links[token] = upload_links.counted(links[token], size)
                _save_share_links(links)
    await asyncio.to_thread(upload_links.note, item, name, size, ip)
    return {"name": name, "size": size}
