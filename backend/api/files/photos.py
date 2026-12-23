"""The picture viewer's routes: formats, picture copies, deep zoom, turning a photo, XMP sidecars,
what Kib knows about a photo, photos that belong together, the timeline, look-alikes and edits.

The work is in backend/services/photo_*.py; every route checks the person may open (or, to
change something, write) the path, and runs file work off the event loop.
"""

import asyncio
import mimetypes
import os
import re
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, model_validator

from backend.api.files import common
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError, said
from backend.services import (
    kib_favorites,
    photo_edits_beside,
    photo_formats,
    photo_index,
    photo_library,
    photo_lookalikes,
    photo_meta,
    photo_pairs,
    photo_rotate,
    photo_screen,
    photo_sidecar_turn,
    photo_tiles,
    photo_timeline,
    photo_xmp,
    raw_adjust,
    raw_develop,
    raw_look,
    sleep_wait,
)
from backend.services.path_access import check_user_path_access

router = APIRouter(tags=["File System & Shares"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
WRITE = Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))


def _user(principal: AuthenticatedPrincipal | None) -> str:
    return str(getattr(principal, "username", "") or "").lower()


def _check(path: str, principal: AuthenticatedPrincipal, write: bool, folder: bool = False) -> str:
    """The contained path, once the person may open it (or write it) and it is a file (or folder)."""
    check_user_path_access(path, principal, write=write)
    target = common.contained(path, must_exist=True)
    if os.path.isdir(target) != folder:
        raise HTTPException(status_code=400, detail="Not a folder" if folder else "Not a file")
    return target


async def _file(path: str, principal: AuthenticatedPrincipal, write: bool = False) -> str:
    target = await asyncio.to_thread(_check, path, principal, write)
    if not photo_formats.is_image(target):
        raise ApiError(415, "Not a picture", "not_a_picture", text=said("photo_not_picture"))
    return target


async def _folder(folder: str, principal: AuthenticatedPrincipal) -> str:
    return await asyncio.to_thread(_check, folder, principal, False, True)


def _q(path: str) -> str:
    return quote(path, safe="/")


def _cache_control(version: str | None, target: str = "") -> str:
    if target and photo_formats.is_raw(target):
        return "private, no-cache"  # its look follows its XMP sidecar's turn, not the file's time
    return "private, max-age=31536000, immutable" if version else "private, max-age=86400"


def _attachment(name: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(name)}"


# ---------- the preview's picture part (called by /fs/preview) ----------


def _image_facts(target: str) -> dict[str, Any]:
    if sleep_wait.path_asleep(target):
        return {"metadata_deferred": True}  # its drive sleeps: asked again once the picture loaded
    facts = photo_meta.extract_image_metadata(target)
    hdr = photo_screen.hdr_info(target)
    if hdr:
        facts["hdr"] = hdr
    w, h = int(facts.get("width") or 0), int(facts.get("height") or 0)
    if w * h >= photo_tiles.MIN_PIXELS and not photo_screen.encrypted(target):
        facts["tiles_url"] = f"/api/fs/image/tiles?path={_q(target)}"
    if max(w, h) > photo_screen.FULL_CAP and photo_formats.server_copy(target):
        facts["full_capped_at"] = photo_screen.FULL_CAP
    return facts


async def image_preview(target: str, filename: str, ext: str, size: int) -> dict[str, Any]:
    """/fs/preview's answer for a picture: where to get it and what it is. The metadata is read
    off the event loop, and not at all while the picture's drive sleeps."""
    copy = photo_formats.server_copy(target)
    result: dict[str, Any] = {
        "status": "ok",
        "type": "image",
        "path": target,
        "name": filename,
        "size": size,
        "ext": ext,
        "url": f"/api/fs/preview/image?path={target}" if copy else f"/api/fs/download?path={target}",
        "download_url": f"/api/fs/download?path={target}",
        "screen_url": f"/api/fs/image?path={_q(target)}&size=screen",
        "full_url": f"/api/fs/image?path={_q(target)}&size=full",
        "server_copy": copy,
        "raw": photo_formats.is_raw(target),
        "animated": False,
    }
    result.update(await asyncio.to_thread(_image_facts, target))
    return result


# ---------- formats and copies ----------


@router.get("/fs/formats", dependencies=[READ])
def fs_formats() -> dict[str, Any]:
    """The picture formats the viewer knows and how each is shown: as it is, through a copy the
    server makes, or a RAW file's embedded preview (backend/services/photo_formats.py)."""
    return photo_formats.table()


_NOT_DEVELOPED = {  # raw_develop.NotDeveloped's codes a person is told about (others: the preview)
    "busy": (503, "raw_busy"),
    "too_large": (413, "raw_too_large"),
    "failed": (422, "raw_failed"),
}


def _develop_here(target: str, asked: bool) -> bool:
    """Whether a RAW file's picture is its development on this NAS (asked, the household's switch
    on, LibRaw here, not in an encrypted or cloud folder); else its preview, as before."""
    return asked and photo_formats.is_raw(target) and raw_develop.enabled() and not raw_develop.left_alone(target)


def _copy_response(
    target: str, limit: int, edit: dict[str, Any] | None, download: bool, v: str | None, develop: bool = False
) -> Response:
    try:
        found = photo_screen.copy(target, limit, edit, develop)
    except photo_screen.TooLarge as e:
        raise ApiError(413, str(e), "picture_too_large", text=said("photo_too_large")) from e
    except raw_develop.NotDeveloped as e:
        status, key = _NOT_DEVELOPED.get(e.code, (422, "raw_failed"))
        err = ApiError(status, e.detail, key)  # Photos says it in the reader's language (rawd.err_*)
        if e.code == "busy":
            err.headers = {"Retry-After": "5"}
        raise err from e
    if found is None:
        raise ApiError(415, "This picture can't be shown", "no_preview", text=said("photo_no_preview"))
    data, mime = found
    headers = {"ETag": photo_screen.etag(target, limit, edit, develop), "Cache-Control": _cache_control(v, target)}
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Kiboto-Developed"] = "1" if develop else "0"
    if limit == 0 and photo_screen.capped(target):
        headers["X-Kiboto-Capped"] = str(photo_screen.FULL_CAP)
    if download:
        stem = os.path.splitext(os.path.basename(target))[0]
        words = "" if photo_formats.is_raw(target) and not edit else " (edited)"
        headers["Content-Disposition"] = _attachment(f"{stem}{words}{'.jpg' if mime == 'image/jpeg' else '.webp'}")
    return Response(content=data, media_type=mime, headers=headers)


@router.get("/fs/image", dependencies=[READ])
async def fs_image(
    path: str,
    request: Request,
    size: str = "screen",
    edited: bool = False,
    download: bool = False,
    developed: bool = False,
    v: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The picture for the viewer. A file every browser shows is sent as it is (animations and
    HDR stay); HEIC, TIFF, JPEG XL and RAW get a copy turned upright: size=screen (2048 px),
    full (the picture's own size, at most 12000 px; X-Kiboto-Capped says when it was scaled) or
    a pixel count rounded up to 1024/2048/3072. edited=1 applies the photo's saved edit;
    download=1 sends it as a file ("Download as JPEG" for a RAW file: download=1&size=full).
    developed=1 (a RAW file): developed on this NAS with LibRaw where the household turned it on
    (X-Kiboto-Developed: 1), else its preview as before (0). Only one RAW file is developed at a
    time: 503 raw_busy (Retry-After) while another is, 413 raw_too_large past the memory cap,
    422 raw_failed for a file LibRaw can't read."""
    target = await _file(path, principal)
    edit = (await asyncio.to_thread(photo_xmp.read, target)).get("edit") if edited else None
    if not edit and not photo_formats.server_copy(target):
        mime = mimetypes.guess_type(target)[0] or photo_formats.MIME.get(photo_formats.ext_of(target))
        headers = common.user_file_headers(mime)
        if download:
            headers["Content-Disposition"] = _attachment(os.path.basename(target))
        return FileResponse(target, media_type=mime, headers=headers)
    try:
        limit = photo_screen.bucket(size)
    except ValueError:
        raise HTTPException(status_code=400, detail="size is screen, full or a number of pixels") from None
    develop = await asyncio.to_thread(_develop_here, target, developed)
    tag = await asyncio.to_thread(photo_screen.etag, target, limit, edit, develop)
    if tag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers={"ETag": tag, "Cache-Control": _cache_control(v, target)})
    return await asyncio.to_thread(_copy_response, target, limit, edit, download, v, develop)


@router.get("/fs/image/tiles", dependencies=[READ])
async def fs_image_tiles(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deep zoom for a picture over 50 megapixels: the DZI descriptor (JSON) and where its tiles
    are (/fs/image/tiles/{level}/{col}_{row}.jpg?path=). {"tiles": false} for a smaller one."""
    target = await _file(path, principal)
    url = "/api/fs/image/tiles/"
    try:
        found = await asyncio.to_thread(photo_tiles.descriptor, target, url)
    except photo_screen.TooLarge as e:
        raise ApiError(413, str(e), "picture_too_large", text=said("photo_too_large")) from e
    if found is None:
        return {"tiles": False}
    query = f"?path={_q(target)}"
    return {"tiles": True, **found, "query": query, "tile_url": url + "{level}/{col}_{row}.jpg" + query}


@router.get("/fs/image/tiles/{level}/{name}", dependencies=[READ])
async def fs_image_tile(
    level: int, name: str, path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """One deep-zoom tile (JPEG). The first request makes the picture's tiles, once."""
    m = re.fullmatch(r"(\d{1,5})_(\d{1,5})\.jpg", name)
    if not m:
        raise HTTPException(status_code=404, detail="No such tile")
    target = await _file(path, principal)
    if not await asyncio.to_thread(photo_tiles.wanted, target):
        raise HTTPException(status_code=404, detail="This picture has no tiles")
    try:
        data = await asyncio.to_thread(photo_tiles.tile, target, level, int(m.group(1)), int(m.group(2)))
    except photo_screen.TooLarge as e:
        raise ApiError(413, str(e), "picture_too_large", text=said("photo_too_large")) from e
    if data is None:
        raise HTTPException(status_code=404, detail="No such tile")
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


# ---------- turning a photo in its file ----------


class PhotoRotateIn(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    turns: int = Field(1, ge=0, le=3, description="quarter turns clockwise")
    flip: Literal["h", "v"] | None = Field(None, description="h: mirror left to right, v: top to bottom")

    @model_validator(mode="after")
    def _something(self) -> "PhotoRotateIn":
        if not self.turns and not self.flip:
            raise ValueError("turn or flip the photo")
        return self


class PhotoUndoIn(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    token: str = Field(..., min_length=8, max_length=64)


def _refused(e: photo_rotate.Refused) -> ApiError:
    slug = "photo_edit_instead" if e.edit_instead else "photo_rotate_refused"
    return ApiError(e.status, e.detail, slug, text=said(e.key))


def _sidecar_refused(e: Exception) -> ApiError:
    """A RAW file's sidecar that can't be read or written: nothing was turned."""
    if isinstance(e, PermissionError):
        return ApiError(403, "The folder can't be written", "folder_read_only", text=said("photo_folder_read_only"))
    return ApiError(409, str(e), "sidecar_unreadable", text=said("photo_sidecar_unreadable"))


def _facts(target: str, version: str, undo: Any, method: str, orientation: int | None) -> dict[str, Any]:
    meta = photo_meta.extract_image_metadata(target)
    return {
        "status": "ok",
        "path": target,
        "method": method,
        "orientation": photo_meta.orientation_info(orientation) if orientation else None,
        "width": meta.get("width"),
        "height": meta.get("height"),
        "version": version,
        "undo": undo,
    }


def _rotate_raw(target: str, turns: int, flip: str | None, user: str) -> dict[str, Any]:
    """A RAW file turns in its XMP sidecar; the file itself is never written."""
    try:
        done = photo_sidecar_turn.turn(target, turns, flip, user)
    except (ValueError, PermissionError) as e:
        raise _sidecar_refused(e) from e
    version = f"{os.stat(target).st_mtime_ns}.{done['orientation']}"
    return _facts(target, version, done["undo"], "sidecar", done["orientation"])


def _turn_raws(raws: list[str], turns: int, flip: str | None, user: str) -> list[str]:
    """Turns the RAW files of a pair in their sidecars, all or none; returns the undo tokens."""
    tokens: list[str] = []
    try:
        for raw in raws:
            undo = photo_sidecar_turn.turn(raw, turns, flip, user)["undo"]
            if undo:
                tokens.append(undo["token"])
    except (ValueError, PermissionError) as e:
        _unturn(tokens, user)
        raise _sidecar_refused(e) from e
    return tokens


def _unturn(tokens: list[str], user: str) -> None:
    for token in tokens:
        try:
            photo_sidecar_turn.undo(None, token, user)
        except photo_rotate.Refused:
            logger.info("[Photos] a RAW file's turn could not be put back")


def _rotate(target: str, turns: int, flip: str | None, user: str, principal: Any = None) -> dict[str, Any]:
    pair = photo_library.pair_of(principal, target)
    if photo_formats.is_raw(target) and not pair:
        return _rotate_raw(target, turns, flip, user)
    if pair and pair["lead"] != target:  # the RAW of a pair: the pair turns as one, from its JPEG
        check_user_path_access(pair["lead"], principal, write=True)
        target = pair["lead"]
    data, orientation, method = photo_rotate.new_bytes(target, turns, flip)  # refused before anything changes
    raws = pair["raws"] if pair else []
    for raw in raws:  # the RAW of a pair turns with its JPEG (in its sidecar): the person must be allowed to write it
        check_user_path_access(raw, principal, write=True)
    linked = _turn_raws(raws, turns, flip, user)
    before = os.stat(target)
    token = photo_rotate.stash(target, before)  # streamed; none inside an encrypted folder
    try:
        after = photo_rotate.replace_file(target, data, before)
    except OSError:
        photo_rotate.drop_stash(token)
        _unturn(linked, user)
        raise
    undo = photo_rotate.keep_undo(token, target, after, user, also=linked) if token else None
    return {**_facts(target, str(after.st_mtime_ns), undo, method, orientation), "raws": raws}


@router.post("/fs/image/rotate", dependencies=[WRITE])
async def fs_image_rotate(req: PhotoRotateIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns or mirrors the photo without losing quality: the EXIF orientation tag for JPEG and
    TIFF, lossless re-writing for PNG, lossless WebP, BMP and single-frame GIF. A RAW file is never
    written: its turn goes in its XMP sidecar as tiff:Orientation (method "sidecar"). A RAW + JPEG
    pair turns as one, whichever file is sent: its JPEG as a JPEG, its RAW in its sidecar (`path`
    names the JPEG, `raws` the RAW files; undo with that path). Other formats are refused (error
    photo_edit_instead: save it as an edit instead). The change is kept for 10 minutes: POST
    /fs/image/rotate/undo with the token puts it back."""
    target = await _file(req.path, principal, write=True)
    common._observe("write", target, principal)
    try:
        return await asyncio.to_thread(_rotate, target, req.turns, req.flip, _user(principal), principal)
    except photo_rotate.Refused as e:
        raise _refused(e) from e


def _undo(target: str, token: str, user: str) -> str:
    if photo_formats.is_raw(target):
        value = photo_sidecar_turn.undo(target, token, user)
        return f"{os.stat(target).st_mtime_ns}.{value}"
    linked = photo_rotate.linked(token)
    after = photo_rotate.undo(target, token, user)
    _unturn(linked, user)
    return str(after.st_mtime_ns)


@router.post("/fs/image/rotate/undo", dependencies=[WRITE])
async def fs_image_rotate_undo(req: PhotoUndoIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Puts back the photo as it was before a turn (a RAW file's sidecar, and a pair's RAW with
    its JPEG), within 10 minutes, if it hasn't changed since."""
    target = await _file(req.path, principal, write=True)
    try:
        version = await asyncio.to_thread(_undo, target, req.token, _user(principal))
    except photo_rotate.Refused as e:
        raise _refused(e) from e
    return {"status": "ok", "path": target, "version": version}


# ---------- favourite, stars, label, tags, caption (XMP sidecar) ----------


class PhotoMetaIn(BaseModel):
    favourite: bool | None = None
    rating: int | None = Field(None, ge=0, le=5)
    label: Literal["red", "yellow", "green", "blue", "purple"] | None = None
    tags: list[str] | None = Field(None, max_length=200)
    caption: str | None = Field(None, max_length=2000)

    @model_validator(mode="after")
    def _clean_tags(self) -> "PhotoMetaIn":
        if self.tags is not None:
            seen = dict.fromkeys(t.strip()[:100] for t in self.tags if t and t.strip())
            self.tags = list(seen)
        return self


def _pair(target: str, principal: Any, write: bool = False) -> dict[str, Any] | None:
    """The RAW + JPEG pair the photo is part of (from the index's names), whose marks are one set in
    the shared <stem>.xmp; for a change, only when the person may write every file of it."""
    pair = photo_library.pair_of(principal, target)
    if pair and write:
        try:
            for member in (pair["lead"], *pair["raws"]):
                check_user_path_access(member, principal, write=True)
        except HTTPException:
            return None  # the photo's own sidecar then, as for a photo on its own
    return pair


def _with_pair(state: dict[str, Any], pair: dict[str, Any] | None) -> dict[str, Any]:
    """The photo's fields with the pair's marks (its edit stays its own)."""
    if not pair:
        return state
    shared = photo_xmp.read_pair(pair["lead"], pair["raws"])
    found = {k for k in state["found"] if k not in photo_xmp.MARKS} | {
        k for k in shared["found"] if k in photo_xmp.MARKS
    }
    out = {**state, **{k: shared[k] for k in photo_xmp.MARKS}, "found": sorted(found)}
    out["sidecar"] = photo_xmp.stem_sidecar_path(pair["lead"])
    out["pair"] = {"lead": pair["lead"], "raws": pair["raws"]}
    return out


def _meta_view(target: str, state: dict[str, Any], principal: Any, asked: str = "") -> dict[str, Any]:
    from_file = "favourite" in state.get("found", [])
    names = {target, os.path.normpath(asked)} if asked else {target}
    if state.get("pair"):
        names.add(state["pair"]["lead"])  # a pair's favourite is its JPEG's in Kib's list
    view = {k: state[k] for k in ("favourite", "rating", "label", "tags", "caption", "edit", "sources", "sidecar")}
    view["path"] = target
    view["favourite_from"] = "sidecar" if from_file else None
    if state.get("pair"):
        view["pair"] = state["pair"]
    if not from_file and names & set(kib_favorites.load(principal)):
        view["favourite"], view["favourite_from"] = True, "kib"  # until the photo's sidecar says
    return view


@router.get("/fs/photo/meta", dependencies=[READ])
async def fs_photo_meta(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The photo's favourite, stars (0-5), colour label, tags, caption and saved edit, from its XMP
    sidecar (<file>.xmp, as darktable and digiKam write it), Lightroom's <stem>.xmp and the XMP
    inside the photo. A RAW + JPEG pair's marks are one set (`pair`), kept in the shared <stem>.xmp."""
    target = await _file(path, principal)
    state = await asyncio.to_thread(photo_xmp.read, target)
    pair = await asyncio.to_thread(_pair, target, principal)
    return await asyncio.to_thread(_meta_view, target, _with_pair(state, pair), principal, path)


def _write_meta(target: str, changes: dict[str, Any], principal: Any) -> dict[str, Any]:
    pair = _pair(target, principal, write=True) if changes and set(changes) <= set(photo_xmp.MARKS) else None
    try:
        if pair:
            photo_xmp.write_pair(pair["lead"], pair["raws"], changes)
            state = _with_pair(photo_xmp.read(target), pair)
        else:
            state = photo_xmp.write(target, changes)
    except ValueError as e:
        raise ApiError(409, str(e), "sidecar_unreadable", text=said("photo_sidecar_unreadable")) from e
    except PermissionError as e:
        raise ApiError(
            403, "The folder can't be written", "folder_read_only", text=said("photo_folder_read_only")
        ) from e
    if "favourite" in changes:  # Kib's list follows the photo (a pair's JPEG)
        kib_favorites.set_to(principal, pair["lead"] if pair else target, bool(changes["favourite"]))
    return _meta_view(target, state, principal)


@router.put("/fs/photo/meta", dependencies=[WRITE])
async def fs_photo_meta_put(
    path: str, req: PhotoMetaIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Changes the fields sent (a null label, empty tags or caption remove them) in the photo's
    sidecar <file>.xmp, made beside it when missing; a RAW + JPEG pair's in their shared <stem>.xmp
    (when the person may write both). The photo itself is not written. The person's Kib favourites
    follow the favourite."""
    target = await _file(path, principal, write=True)
    changes = {k: getattr(req, k) for k in req.model_fields_set}
    if not changes:
        raise HTTPException(status_code=400, detail="Nothing to change")
    return await asyncio.to_thread(_write_meta, target, changes, principal)


class PhotoCrop(BaseModel):
    x: float = Field(..., ge=0, le=1)
    y: float = Field(..., ge=0, le=1)
    w: float = Field(..., gt=0, le=1)
    h: float = Field(..., gt=0, le=1)

    @model_validator(mode="after")
    def _inside(self) -> "PhotoCrop":
        if self.x + self.w > 1.0001 or self.y + self.h > 1.0001:
            raise ValueError("the crop reaches outside the picture")
        return self


class PhotoEditIn(BaseModel):
    crop: PhotoCrop | None = None
    straighten: float = Field(0, ge=-45, le=45, description="degrees, clockwise")
    rotate: Literal[0, 90, 180, 270] = Field(0, description="quarter turns clockwise, in degrees")


@router.put("/fs/photo/edit", dependencies=[WRITE])
async def fs_photo_edit(
    path: str, req: PhotoEditIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Saves a non-destructive edit in the photo's sidecar (kiboto: namespace): quarter turns, then
    straightening, then the crop (x, y, w, h as parts of the turned picture). {} takes the edit
    away. GET /fs/image?edited=1 draws it; the original file is never changed."""
    target = await _file(path, principal, write=True)
    mirror = await asyncio.to_thread(photo_edits_beside.keeps, _user(principal))
    before = (await asyncio.to_thread(photo_xmp.read, target)).get("edit") if mirror else None
    edit: dict[str, Any] = {}
    if req.crop and (req.crop.w < 0.9999 or req.crop.h < 0.9999):
        edit["crop"] = req.crop.model_dump()
    if abs(req.straighten) >= 0.01:
        edit["straighten"] = req.straighten
    if req.rotate:
        edit["rotate"] = req.rotate
    view = await asyncio.to_thread(_write_meta, target, {"edit": edit or None}, principal)
    view["edited_url"] = f"/api/fs/image?path={_q(target)}&edited=1" if edit else None
    if mirror:  # Photos' "Keep my edits in a file beside each photo": the standard fields too
        view["standard"] = await asyncio.to_thread(photo_edits_beside.mirror_edit, target, edit, before)
    return view


# ---------- the Photos viewer's marks, with "Keep my edits in a file beside each photo" ----------


class PhotoMarksIn(PhotoMetaIn):
    title: str | None = Field(None, max_length=500)


def _marks_view(target: str, principal: Any, asked: str = "") -> dict[str, Any]:
    state = _with_pair(photo_xmp.read(target), _pair(target, principal))
    base = {**_meta_view(target, state, principal, asked), "title": state.get("title", "")}
    return photo_edits_beside.view(base, _user(principal), target, _may_write(target, principal))


def _save_marks(target: str, changes: dict[str, Any], principal: Any) -> dict[str, Any]:
    user = _user(principal)
    if photo_edits_beside.keeps(user) and not _may_write(target, principal):
        photo_edits_beside.keep(user, target, changes)  # a folder they can't change: in Kiboto, for them
        if "favourite" in changes:
            kib_favorites.set_to(principal, target, bool(changes["favourite"]))
        return _marks_view(target, principal)
    check_user_path_access(target, principal, write=True)
    _write_meta(target, changes, principal)
    if photo_edits_beside.keeps(user):
        photo_edits_beside.drop(user, target)  # the file holds them now
        photo_edits_beside.note(target)
    return _marks_view(target, principal)


@router.get("/fs/photo/marks", dependencies=[READ])
async def fs_photo_marks(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The Photos viewer's marks of a photo: GET /fs/photo/meta's, its title (dc:title), whether the
    person keeps their edits in a file beside each photo (`keeps`, Photos' setting), whether they may
    change its folder (`may_write`) and where their edits go (`kept_in`: "file", or "kiboto" for a
    folder they can't change, where what they kept in Kiboto shows over the file's)."""
    target = await _file(path, principal)
    return await asyncio.to_thread(_marks_view, target, principal, path)


@router.put("/fs/photo/marks", dependencies=[WRITE])
async def fs_photo_marks_put(
    path: str, req: PhotoMarksIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Changes the fields sent as PUT /fs/photo/meta does, the title too. A person who keeps their
    edits beside their photos and may not change the photo's folder keeps them in Kiboto, for
    themselves alone; everyone else needs the folder written. The photo itself is never written."""
    target = await _file(path, principal)
    changes = {k: getattr(req, k) for k in req.model_fields_set}
    if not changes:
        raise HTTPException(status_code=400, detail="Nothing to change")
    return await asyncio.to_thread(_save_marks, target, changes, principal)


# ---------- a RAW file's adjustments: exposure, white balance, crop (crs: in its XMP sidecar) ----------

WhiteBalance = Literal["As Shot", "Auto", "Daylight", "Cloudy", "Shade", "Tungsten", "Fluorescent", "Flash", "Custom"]


class RawAdjustIn(BaseModel):
    exposure: float = Field(0, ge=-5, le=5, description="stops, as Lightroom's Exposure")
    white_balance: WhiteBalance = "As Shot"
    temperature: int | None = Field(None, ge=2000, le=50000, description="kelvin (a preset's when left out)")
    tint: int | None = Field(None, ge=-150, le=150, description="green (-) to magenta (+)")
    crop: PhotoCrop | None = Field(None, description="x, y, w, h: parts of the picture as it is shown")


class RawCrop(BaseModel):
    x: float
    y: float
    w: float
    h: float


class RawAdjustView(BaseModel):
    exposure: float
    white_balance: str
    temperature: int | None = None
    tint: int | None = None
    crop: RawCrop | None = None
    adjusted: bool


class RawAdjustOut(BaseModel):
    status: str = "ok"
    path: str
    adjust: RawAdjustView
    can_adjust: bool = Field(description="the household develops RAW photos and the person may write the folder")
    undo: dict[str, Any] | None = None


async def _raw(path: str, principal: AuthenticatedPrincipal, write: bool = False) -> str:
    target = await _file(path, principal, write=write)
    if not photo_formats.is_raw(target):
        raise ApiError(415, "Only a RAW file is adjusted here", "not_raw")
    return target


def _may_write(path: str, principal: Any) -> bool:
    try:
        check_user_path_access(path, principal, write=True)
    except HTTPException:
        return False
    return True


def _adjust_out(target: str, principal: Any, done: dict[str, Any] | None = None) -> dict[str, Any]:
    can = raw_develop.enabled() and not raw_develop.left_alone(target) and _may_write(target, principal)
    adjust = done["adjust"] if done else raw_adjust.state(target)
    return {"status": "ok", "path": target, "adjust": adjust, "can_adjust": can, "undo": (done or {}).get("undo")}


def _adjust_save(target: str, wanted: dict[str, Any] | None, principal: Any) -> dict[str, Any]:
    if not raw_develop.enabled():
        raise ApiError(409, "Developing RAW photos is off", "raw_develop_off")
    try:
        done = raw_adjust.save(target, wanted, _user(principal))
    except (ValueError, PermissionError) as e:
        raise _sidecar_refused(e) from e
    return _adjust_out(target, principal, done)


@router.get("/fs/photo/raw-adjust", dependencies=[READ], response_model=RawAdjustOut)
async def fs_photo_raw_adjust(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A RAW file's exposure, white balance and crop, as its XMP sidecar keeps them (Camera Raw crs:
    fields; the crop as parts of the picture shown), and whether the person may change them."""
    target = await _raw(path, principal)
    return await asyncio.to_thread(_adjust_out, target, principal)


@router.put("/fs/photo/raw-adjust", dependencies=[WRITE], response_model=RawAdjustOut)
async def fs_photo_raw_adjust_put(
    path: str, req: RawAdjustIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Saves a RAW file's exposure, white balance and crop ONLY in its XMP sidecar, as the Camera Raw
    fields Lightroom reads (crs:Exposure2012, WhiteBalance, Temperature, Tint, HasCrop, Crop*); every
    other byte of the sidecar stays, and the RAW file is never written. The developed picture, the
    thumbnails and "Download as JPEG" follow. Needs the household's "Develop RAW photos on this NAS"
    (409 raw_develop_off). Undo within 10 minutes: POST /fs/photo/raw-adjust/undo with the token."""
    target = await _raw(path, principal, write=True)
    common._observe("write", target, principal)
    wanted = req.model_dump()
    return await asyncio.to_thread(_adjust_save, target, wanted, principal)


@router.delete("/fs/photo/raw-adjust", dependencies=[WRITE], response_model=RawAdjustOut)
async def fs_photo_raw_adjust_reset(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Reset: takes the adjustments' crs: fields out of the RAW file's sidecar (the rest stays)."""
    target = await _raw(path, principal, write=True)
    common._observe("write", target, principal)
    return await asyncio.to_thread(_adjust_save, target, None, principal)


def _adjust_undo(target: str, token: str, principal: Any) -> dict[str, Any]:
    raw_adjust.undo(target, token, _user(principal))
    return _adjust_out(target, principal)


@router.post("/fs/photo/raw-adjust/undo", dependencies=[WRITE], response_model=RawAdjustOut)
async def fs_photo_raw_adjust_undo(
    req: PhotoUndoIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Puts the RAW file's sidecar back as it was before an adjustment or a reset, within 10 minutes,
    if it hasn't changed since."""
    target = await _raw(req.path, principal, write=True)
    try:
        return await asyncio.to_thread(_adjust_undo, target, req.token, principal)
    except photo_rotate.Refused as e:
        raise _refused(e) from e


def _draft(target: str, wanted: dict[str, Any], limit: int) -> bytes:
    import io

    img = raw_look.picture(target, limit, adjust=raw_adjust.stored(target, wanted), crop=False)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


@router.get("/fs/photo/raw-adjust/draft", dependencies=[READ])
async def fs_photo_raw_adjust_draft(
    path: str,
    exposure: float = 0,
    white_balance: WhiteBalance = "As Shot",
    temperature: int | None = None,
    tint: int | None = None,
    size: int = 1600,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The adjust panel's picture: the RAW file developed with the exposure and white balance asked
    (nothing saved), upright, uncropped (the panel draws the crop), at most `size` pixels (JPEG).
    Busy 503 raw_busy (Retry-After), 409 raw_develop_off, as /fs/image?developed=1."""
    target = await _raw(path, principal)
    if not await asyncio.to_thread(_develop_here, target, True):
        raise ApiError(409, "Developing RAW photos is off", "raw_develop_off")
    wanted = {
        "exposure": max(-5.0, min(5.0, exposure)),
        "white_balance": white_balance,
        "temperature": None if temperature is None else max(2000, min(50000, temperature)),
        "tint": None if tint is None else max(-150, min(150, tint)),
    }
    try:
        data = await asyncio.to_thread(_draft, target, wanted, max(256, min(2048, size)))
    except raw_develop.NotDeveloped as e:
        status, key = _NOT_DEVELOPED.get(e.code, (422, "raw_failed"))
        err = ApiError(status, e.detail, key)
        if e.code == "busy":
            err.headers = {"Retry-After": "5"}
        raise err from e
    return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# ---------- what Kib knows, and photos together ----------


@router.get("/fs/photo/insights", dependencies=[READ])
async def fs_photo_insights(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What Kib's photo index knows about the photo (caption, tags, text in it, place, date,
    look-alikes, copies, colours), read without waking a drive. {"indexed": false} when the
    index hasn't seen it."""
    target = await _file(path, principal)
    found = await asyncio.to_thread(photo_index.insights, target, principal)
    return found or {"indexed": False, "path": target}


@router.get("/fs/photo/pairs", dependencies=[READ])
async def fs_photo_pairs(folder: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The folder's photos that go together: RAW+JPEG, Live Photos, Motion Photos and bursts, as
    [{primary, members, kind}]. Nothing is read while the folder's drive sleeps."""
    target = await _folder(folder, principal)
    if await asyncio.to_thread(sleep_wait.path_asleep, target):
        return {"folder": target, "asleep": True, "groups": []}
    found = await asyncio.to_thread(photo_pairs.pairs, target)
    return {"folder": target, "asleep": False, **found}


def _ranged(path: str, start: int, length: int, request: Request, mime: str) -> Response:
    first, last = 0, length - 1
    status = 200
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", (request.headers.get("range") or "").strip())
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            first, last = int(m.group(1)), min(int(m.group(2) or last), last)
        else:
            first = max(0, length - int(m.group(2)))
        if first > last:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{length}"})
        status = 206

    def chunks():
        with open(path, "rb") as f:
            f.seek(start + first)
            left = last - first + 1
            while left > 0:
                block = f.read(min(left, 256 * 1024))
                if not block:
                    break
                left -= len(block)
                yield block

    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(last - first + 1),
        "Cache-Control": "private, max-age=3600",
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {first}-{last}/{length}"
    return StreamingResponse(chunks(), status_code=status, media_type=mime, headers=headers)


@router.get("/fs/photo/motion", dependencies=[READ])
async def fs_photo_motion(
    path: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """The clip of a Live Photo (the MOV/MP4 beside it) or of a Motion Photo (inside it), with
    range requests."""
    target = await _file(path, principal)
    found = await asyncio.to_thread(photo_pairs.motion_source, target)
    if found is None:
        raise ApiError(404, "This photo has no clip", "no_motion", text=said("photo_no_motion"))
    clip, start, length = found
    if clip != target:
        await asyncio.to_thread(check_user_path_access, clip, principal)
    mime = "video/quicktime" if clip.lower().endswith(".mov") else "video/mp4"
    return _ranged(clip, start, length, request, mime)


@router.get("/fs/photo/timeline", dependencies=[READ])
async def fs_photo_timeline(
    folder: str,
    recursive: bool = False,
    offset: int = 0,
    limit: int = 200,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The folder's photos by the day they were taken (EXIF date, else the file's date), newest
    first, a page at a time. From Kib's index while the drive sleeps; a scan is made in the
    background when it is awake (state: ready, scanning or asleep)."""
    target = await _folder(folder, principal)
    offset, limit = max(0, offset), max(1, min(limit, 1000))
    asleep = await asyncio.to_thread(sleep_wait.path_asleep, target)
    return await asyncio.to_thread(photo_timeline.timeline, target, recursive, principal, offset, limit, asleep)


@router.get("/fs/photo/lookalikes", dependencies=[READ])
async def fs_photo_lookalikes(
    folder: str, recursive: bool = False, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Photos in the folder that are the same picture (same file, or a look-alike by perceptual
    hash), each group with a suggested keeper: the largest picture, then the largest file, then
    the oldest. Nothing is deleted."""
    target = await _folder(folder, principal)
    awake = not await asyncio.to_thread(sleep_wait.path_asleep, target)
    found = await asyncio.to_thread(photo_lookalikes.lookalikes, target, recursive, principal, awake)
    return {"folder": target, **found}
