"""Files › Shared by me (filescv-d): the shared folders opened to people at home, and the four link
settings the page's side panel changes (when a link stops working and its password).

Part of backend/api/fs.py's file API. A link is changed only by the person who made it, only while
it works, and only within the household's link rules (Files' Settings), as a new link would be."""

import asyncio
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.files import share_links
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.passwords import hash_password
from backend.rate_limit import rate_limit

router = APIRouter()


@router.get("/fs/shared-by-me", dependencies=[Depends(require_scope(*share_links._OWN_LINKS))])
def shared_by_me(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The shared folders opened to people by name or by group, with who and what they can do. Only
    the people who decide that (Files' sharing with people at home) get them; for anyone else the
    list is empty. Reads settings only: no drive wakes."""
    if not principal.has_scope("shares:manage"):
        return {"folders": [], "can_change": False}
    from backend.services.share_access import opened_to_people
    from backend.users_db import list_users

    return {"folders": opened_to_people(list_users()), "can_change": True}


class ChangeShareLinkRequest(BaseModel):
    # -1 (nothing said): the end stays; null or 0: no end (a password and the household's leave);
    # more: that many hours from now, at most the longest end a new link may have (A11-SEC-1)
    expires_hours: int | None = Field(default=-1, ge=-1, le=share_links.LINK_MAX_HOURS)
    password: str | None = None  # a new password
    password_off: bool = False


def _ended(item: dict[str, Any], now: float) -> bool:
    used = item.get("max_downloads") and item.get("download_count", 0) >= item["max_downloads"]
    return bool((item.get("expires_at") and now > float(item["expires_at"])) or used)


def _new_end(req: ChangeShareLinkRequest, item: dict[str, Any], rules: dict[str, Any], now: float) -> float | None:
    """When the link stops after the change, by the household's rules (filesui-c), as for a new one."""
    if req.expires_hours == -1:
        return item.get("expires_at")
    if req.expires_hours and req.expires_hours > 0:
        return now + req.expires_hours * 3600
    if not rules["allow_no_end"]:
        raise ApiError(403, "Links in your household always end. Choose when this one stops.", "link_no_end_off")
    return None


@router.patch(
    "/fs/share-links/{token}",
    dependencies=[Depends(require_scope(*share_links._STOP_LINKS)), Depends(rate_limit("share.change", 60, 3600))],
)
async def change_share_link(
    token: str,
    req: ChangeShareLinkRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Changes when a link stops working and whether it asks for a password. Only its maker may,
    only while it works and only while they may still make it (the household's link rules and their
    access to what it shares); an administrator stops other people's links but does not change them."""
    from backend.services import files_settings

    rules = files_settings.load()["links"]
    typed = (req.password or "").strip()
    new_hash = await asyncio.to_thread(hash_password, typed) if typed else None
    async with share_links._SHARE_LOCK:
        links = share_links._load_share_links()
        item = links.get(token)
        if not item:
            raise HTTPException(status_code=404, detail="Share link not found")
        if not await asyncio.to_thread(share_links._made_by, item, principal, {}):
            raise HTTPException(status_code=403, detail="Only the person who made a link changes it.")
        # the household's "who may make links" and the maker's access now, as for a new link: a rule
        # tightened since (administrators only, write taken away) is never got round by a change
        await asyncio.to_thread(share_links.may_link, principal, item.get("real") or item["path"], item.get("kind"))
        now = time.time()
        if _ended(item, now):
            raise HTTPException(status_code=409, detail="This link has ended. Make a new one instead.")
        has_password = bool(item.get("has_password")) and not req.password_off or bool(new_hash)
        if rules["always_password"] and not has_password:
            slug = "link_password_needed"  # gitleaks:allow (an error slug, no secret)
            raise ApiError(400, "Your household asks for a password on every link.", slug)
        expires_at = _new_end(req, item, rules, now)
        if expires_at is None and not has_password:
            raise HTTPException(
                status_code=400,
                detail="A link that never ends needs a password. Choose when it ends, or set a password.",
            )
        item["expires_at"] = expires_at
        if new_hash:
            item["password_hash"] = new_hash
        elif req.password_off:
            item["password_hash"] = None
        item["has_password"] = has_password
        share_links._save_share_links(links)
    return {"status": "ok", "token": token, "expires_at": expires_at, "has_password": has_password}
