"""People's pictures (My account): set, remove and show them (backend/services/avatars.py keeps them).

A person signed in to Kiboto (not an API token) changes their own picture: an upload from the
computer or the phone (the picture's bytes as the body), one of their own photos in Kiboto (a path
they may read; never another person's private folder, an administrator's included), or a
ready-made drawing. Kids may too; guests change nothing. An administrator may take a kid's picture
away (Users & roles). Any signed-in person sees the pictures; before sign-in there are none, and a
locked session sees only its own (backend/session_lock.py).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import stat
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from backend.auth import AuthenticatedPrincipal, get_current_principal, is_person_session, require_scope
from backend.errors import error_response
from backend.services import avatar_presets, avatars
from backend.users_db import get_user_by_id, log_security_event, set_avatar_url

router = APIRouter(tags=["Authentication & Security"])

# roles that change nothing of their own account (backend/services/path_access.READ_ONLY_ROLES)
NO_CHANGES = ("guest",)
_JSON_MAX = 16 * 1024
_SVG_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
}
_UPLOAD_DOC: dict[str, Any] = {
    "requestBody": {
        "description": "The picture's bytes (JPEG, PNG, WebP, GIF, HEIC, AVIF), with the crop in the query "
        "(x, y: the square's left and top edge as fractions of the upright picture's width and height; s: its "
        "side as a fraction of the shorter side). Or JSON: {photo_path} for one of the person's own photos "
        "(the same crop), or {preset} for a ready-made picture.",
        "content": {
            "image/*": {"schema": {"type": "string", "format": "binary"}},
            "application/json": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "photo_path": {"type": "string", "maxLength": 4096},
                        "preset": {"type": "string", "maxLength": 40},
                    },
                }
            },
        },
    }
}


class AvatarChoice(BaseModel):
    """One of the person's own photos in Kiboto, or a ready-made picture."""

    photo_path: str | None = Field(default=None, max_length=4096)
    preset: str | None = Field(default=None, max_length=40)


def _refusal(e: avatars.Refused):
    return error_response(e.status, e.message, error=e.error)


def _own_account(request: Request) -> tuple[dict[str, Any] | None, Any]:
    """(the signed-in person's account, None) when they may change their picture, else (None, refusal)."""
    from backend.api.auth import authenticated_user

    user = authenticated_user(request)
    if not user:
        return None, error_response(401, "Sign in first.", error="unauthorized")
    if not is_person_session(user):
        return None, error_response(403, "Change your picture while signed in to Kiboto.", error="session_required")
    if user.get("role_id") in NO_CHANGES:
        return None, error_response(403, "A guest account can't change its picture.", error="guest")
    return user, None


async def _read_body(request: Request, limit: int) -> bytes | None:
    """The request's bytes, or None when there are more than `limit`."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    got = bytearray()
    async for chunk in request.stream():
        got += chunk
        if len(got) > limit:
            return None
    return bytes(got)


def _photo_bytes(path: str, principal: AuthenticatedPrincipal) -> bytes:
    """The bytes of a photo the person may read: the File Explorer's read check, never another
    person's private folder (an administrator's own password opens those to Files, not to this),
    a plain file read as found (not through a link swapped in after the check)."""
    from backend import places
    from backend.api.files.common import contained
    from backend.services import photo_formats, remote_guard
    from backend.services.path_access import check_user_path_access

    if not path or not os.path.isabs(path) or not photo_formats.is_image(path):
        raise avatars.Refused(415, "not_a_picture", "Choose a photo.")
    try:
        check_user_path_access(path, principal)
        remote_guard.require_reachable(path)
        real = contained(path, must_exist=True)
    except HTTPException as e:
        raise avatars.Refused(e.status_code, "no_access", "You can't open this photo.") from None
    owner = places.home_owner(real)
    if owner not in (None, (principal.username or "").lower()):
        raise avatars.Refused(403, "no_access", "You can't open this photo.")
    try:
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise avatars.Refused(404, "no_access", "You can't open this photo.") from None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise avatars.Refused(415, "not_a_picture", "Choose a photo.")
        if st.st_size > avatars.MAX_PHOTO_BYTES:
            raise avatars.Refused(413, "too_large", "This photo is too large to use as a picture.")
        return f.read(avatars.MAX_PHOTO_BYTES + 1)


def _changed(request: Request, user: dict[str, Any], url: str, how: str) -> dict[str, Any]:
    set_avatar_url(user["id"], url)
    from backend.api.auth import client_ip

    log_security_event(
        "user.avatar.changed",
        "success",
        actor_id=user["id"],
        actor_username=user["username"],
        actor_ip=client_ip(request),
        details={"how": how},
    )
    return {"avatar_url": url, "preset": avatars.preset_of(user["id"])}


@router.post("/auth/me/avatar", openapi_extra=_UPLOAD_DOC)
async def set_my_avatar(
    request: Request, x: float | None = None, y: float | None = None, s: float | None = None
) -> Any:
    """The signed-in person's picture: an upload, one of their own photos, or a ready-made picture."""
    user, refused = _own_account(request)
    if refused is not None or user is None:
        return refused
    kind = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    try:
        crop = avatars.Crop.of(x, y, s)
        if kind == "application/json":
            raw = await _read_body(request, _JSON_MAX)
            if raw is None:
                return error_response(413, "The request is too large.", error="too_large")
            try:
                choice = AvatarChoice.model_validate(json.loads(raw or b"{}"))
            except (ValueError, ValidationError):
                return error_response(400, "Send a photo or a ready-made picture.", error="bad_request")
            if choice.preset:
                url = await run_in_threadpool(avatars.save_preset, user["id"], choice.preset)
                return _changed(request, user, url, "preset")
            if not choice.photo_path:
                return error_response(400, "Send a photo or a ready-made picture.", error="bad_request")
            principal = get_current_principal(request)
            data = await asyncio.to_thread(_photo_bytes, choice.photo_path, principal)
            how = "photo"
        else:
            data = await _read_body(request, avatars.MAX_UPLOAD_BYTES)
            if data is None:
                return error_response(413, "This picture is too large.", error="too_large")
            how = "upload"
        url = await run_in_threadpool(avatars.save, user["id"], data, crop)
    except avatars.Refused as e:
        return _refusal(e)
    return _changed(request, user, url, how)


@router.delete("/auth/me/avatar")
async def remove_my_avatar(request: Request) -> Any:
    """Back to the coloured initial."""
    user, refused = _own_account(request)
    if refused is not None or user is None:
        return refused
    await run_in_threadpool(avatars.remove, user["id"])
    return _changed(request, user, "", "removed")


@router.delete("/users/{user_id}/avatar")
def reset_kid_avatar(
    user_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_scope("users:write")),  # noqa: B008
) -> Any:
    """An administrator takes a kid's picture away (Users & roles); the kid sees their initial again."""
    from backend.api.auth import client_ip, role_within

    target = get_user_by_id(user_id)
    if not target:
        return error_response(404, "There is no such person.", error="not_found")
    if target.get("role_id") != "kid":
        return error_response(400, "Only a kid's picture is reset here.", error="not_a_kid")
    if not role_within(list(principal.scopes or []), target.get("role_id")):
        return error_response(403, "You can't change this account.", error="forbidden")
    avatars.remove(user_id)
    set_avatar_url(user_id, "")
    log_security_event(
        "user.avatar.reset",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(request),
        details={"username": target.get("username")},
    )
    return {"status": "ok", "avatar_url": ""}


@router.get("/auth/avatar/{user_id}")
def get_avatar(
    user_id: str,
    request: Request,
    size: int = 256,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> Any:
    """A person's picture for anyone signed in (404: none, the page shows the initial). The address
    names the version, so the browser keeps it; the ETag answers a recheck without the bytes."""
    small = size <= avatars.SMALL
    path = avatars.picture_file(user_id, small=small)
    preset = "" if path else avatars.preset_of(user_id)
    v = avatars.version(user_id)
    if v is None or not (path or preset):
        return error_response(404, "This person has no picture.", error="no_picture")
    etag = f'"av-{v}-{"p" if preset else (avatars.SMALL if small else avatars.BIG)}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    if preset:
        return Response(avatar_presets.svg_of(preset), media_type="image/svg+xml", headers={**headers, **_SVG_HEADERS})
    try:
        with open(str(path), "rb") as f:
            data = f.read(4 * 1024 * 1024)
    except OSError:
        return error_response(404, "This person has no picture.", error="no_picture")
    return Response(data, media_type="image/webp", headers=headers)


@router.get("/auth/avatar-presets")
def list_avatar_presets(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:  # noqa: B008
    """The ready-made pictures, in the order the picker shows them."""
    return {"presets": [{"id": k, "url": f"/api/auth/avatar-presets/{k}"} for k in avatar_presets.PRESETS]}


_PRESET_ETAG_CACHE: dict[str, tuple[bytes, str]] = {}


@router.get("/auth/avatar-presets/{preset_id}")
def get_avatar_preset(
    preset_id: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> Any:
    """One ready-made picture (SVG)."""
    cached = _PRESET_ETAG_CACHE.get(preset_id)
    if cached is None:
        svg = avatar_presets.svg_of(preset_id)
        if svg is None:
            return error_response(404, "There is no such ready-made picture.", error="unknown_preset")
        raw = svg.encode("utf-8") if isinstance(svg, str) else bytes(svg)
        etag = f'"{hashlib.blake2b(raw, digest_size=12).hexdigest()}"'
        cached = (raw, etag)
        _PRESET_ETAG_CACHE[preset_id] = cached
    raw, etag = cached
    headers = {"Cache-Control": "private, max-age=86400", "ETag": etag, **_SVG_HEADERS}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return Response(raw, media_type="image/svg+xml", headers=headers)
