"""A disc image (.iso) opened as a read-only folder (ADR 0022): its folders, a file inside served
with Range, and copying entries out into a folder. Every request checks the image file itself:
who may read the image may read inside it, and nothing inside widens that."""

from __future__ import annotations

import asyncio
import mimetypes
import os
import zlib
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from backend.api.files.common import contained, user_file_headers
from backend.api.files.preview import READ_SCOPES, byte_range, media_types
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import disc_image
from backend.services.path_access import check_user_path_access

router = APIRouter()


def _image(path: str, principal: AuthenticatedPrincipal) -> str:
    from backend.api.files.media_player import check_rating

    check_user_path_access(path, principal)
    real = contained(path, must_exist=True)
    if os.path.isdir(real) or not disc_image.is_image_name(real):
        raise ApiError(409, "This is not a disc image.", error="not_an_image")
    check_rating(real, principal)  # an image named like a film the person's age limit hides (FM-8)
    return real


def _refused(e: disc_image.ImageError) -> ApiError:
    return ApiError(e.status, e.detail, error=e.code)


@router.get("/fs/image/browse", dependencies=[Depends(require_scope(*READ_SCOPES))])
async def fs_image_browse(
    request: Request,
    image: str,
    inner: str = "/",
    offset: int = 0,
    limit: int = 1000,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """One folder inside the image. Opening it reads the image, so an image on a sleeping disk
    asks first (428, folder.wake), as opening a folder there does; a directory already read is
    answered from memory without touching the disk. 429 "busy" when Kiboto is reading too many
    images at once, or this person's own readings fill their share."""
    real = await asyncio.to_thread(_image, image, principal)
    if not await asyncio.to_thread(disc_image.is_cached, real):
        from backend.api.files.browse import folder_asleep

        if await asyncio.to_thread(folder_asleep, os.path.dirname(real)):
            from backend.confirmations import confirm_or_raise

            confirm_or_raise(request, principal, "folder.wake", os.path.dirname(real))
    try:
        out = await asyncio.to_thread(disc_image.browse, real, inner, offset, limit, principal.username or "")
    except disc_image.ImageError as e:
        raise _refused(e) from None
    return {**out, "image": image, "can_write": False}


def _content_type(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    return media_types.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


@router.get("/fs/image/file", dependencies=[Depends(require_scope(*READ_SCOPES))])
def fs_image_file(
    request: Request,
    image: str,
    inner: str,
    download: Literal["0", "1"] = "0",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A file inside the image, as bytes of the image itself; a Range asks for part of it (video
    seeking, previews)."""
    real = _image(image, principal)
    try:
        row, extents = disc_image.readable_file(real, inner, principal.username or "")
    except disc_image.ImageError as e:
        raise _refused(e) from None
    size, name = int(row["size"]), str(row["name"])
    kind = _content_type(name)
    st = os.stat(real)
    common = {
        "Accept-Ranges": "bytes",
        "ETag": f'"{st.st_size:x}-{st.st_mtime_ns:x}-{zlib.crc32(str(inner).encode()):x}"',
        **user_file_headers(kind),
    }
    if download == "1":
        from urllib.parse import quote

        common["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(name)}"
    span = None
    if request.headers.get("range") and size > 0:
        span = byte_range(request.headers["range"], size)
    if size == 0:
        return Response(content=b"", media_type=kind, headers=common)
    if span is None:
        return StreamingResponse(
            disc_image.read_span(real, extents, 0, size),
            media_type=kind,
            headers={"Content-Length": str(size), **common},
        )
    first, last = span
    return StreamingResponse(
        disc_image.read_span(real, extents, first, last - first + 1),
        status_code=206,
        media_type=kind,
        headers={"Content-Range": f"bytes {first}-{last}/{size}", "Content-Length": str(last - first + 1), **common},
    )


class ImageExtractRequest(BaseModel):
    image: str
    inner_paths: list[str] = Field(min_length=1, max_length=1000)
    destination_dir: str
    on_conflict: Literal["keep_both", "skip"] = "keep_both"


@router.post(
    "/fs/image/extract",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def fs_image_extract(req: ImageExtractRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Copies entries out of the image into a folder the person may write to, as a transfer task.
    A name that is taken is kept beside (keep_both: "name (2)") or left out (skip). Refused (507)
    when the copy is larger than the folder's free space or the person's space, and (422) when the
    files claim more than the image can hold; the task stops when that changes on the way."""
    real = _image(req.image, principal)
    check_user_path_access(req.destination_dir, principal, write=True)
    dest = contained(req.destination_dir, must_exist=True)
    if not os.path.isdir(dest):
        raise HTTPException(status_code=400, detail="Choose a folder to copy into.")
    try:
        task = disc_image.start_copy_out(real, req.inner_paths, dest, req.on_conflict, principal.username or "")
    except disc_image.ImageError as e:
        raise _refused(e) from None
    return {"status": "ok", "task_id": task.id, "task": task.to_dict()}
