import base64
import binascii
import io
import os
import re
import threading

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import MAX_WALLPAPER_BYTES, WALLPAPER_CONFIG_FILE, WALLPAPERS_DIR, logger
from backend.errors import error_response, said
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.ignored_errors import ignored
from backend.models.schemas import WallpaperRenameRequest, WallpaperSelectRequest
from backend.services import wallpaper_choice as wpc

router = APIRouter(tags=["Wallpapers"])

# Extension -> served media type. Only these may be stored or served.
ALLOWED_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
# Pillow-detected format -> canonical extension (the real type wins over the name).
FORMAT_EXT = {"PNG": ".png", "JPEG": ".jpg", "GIF": ".gif", "WEBP": ".webp"}
MAX_NAME_LEN = 100


def _safe_name(name):
    """Return a sanitized basename with an allowed image extension, or None."""
    if not name or not isinstance(name, str):
        return None
    name = os.path.basename(name.replace("\\", "/"))
    if name in ("", ".", "..") or name.startswith("."):
        return None
    if os.path.splitext(name)[1].lower() not in ALLOWED_TYPES:
        return None
    return name


def _path_for(name, base: str | None = None) -> tuple[str | None, str]:
    safe = _safe_name(name)
    return (safe, os.path.join(base or WALLPAPERS_DIR, safe)) if safe else (None, "")


_NOT_A_PERSON = ("is_api_token", "is_stream_ticket", "is_console_ticket", "is_system")
_own_lock = threading.Lock()  # the count of a person's own pictures is checked where one is added


def _is_person(principal: AuthenticatedPrincipal) -> bool:
    """A person's own sign-in, not an API token, a ticket or the internal token."""
    return bool(principal.user_id) and not any(principal.raw_data.get(f) for f in _NOT_A_PERSON)


def _can_manage(principal: AuthenticatedPrincipal) -> bool:
    """Who looks after the shared set and the household default: the admins."""
    return principal.has_scope("system:config")


def _can_upload(principal: AuthenticatedPrincipal) -> bool:
    """Who may add pictures of their own: the people who may write files (not guests)."""
    return _is_person(principal) and principal.has_any_scope("system:config", "shares:user_write")


def _own_dir(principal: AuthenticatedPrincipal) -> str | None:
    """The asking person's own pictures folder (only ever theirs), or None."""
    return wpc.person_dir(principal.user_id, WALLPAPERS_DIR) if _is_person(principal) else None


def _base_for(principal: AuthenticatedPrincipal, own: bool) -> tuple[str | None, JSONResponse | None]:
    """The folder a change goes to, or the refusal: the shared set is the admins', own pictures need a person."""
    if not own:
        if not _can_manage(principal):
            return None, _fail(403, "Only an admin changes everyone's pictures.")
        return WALLPAPERS_DIR, None
    base = _own_dir(principal)
    if not base:
        return None, _fail(400, "Sign in as a person to keep pictures of your own.")
    return base, None


def _listed(base: str | None) -> list[str]:
    if not base or not os.path.isdir(base):
        return []
    return sorted(f for f in os.listdir(base) if _safe_name(f) and os.path.isfile(os.path.join(base, f)))


def _version_of(base: str | None, name) -> int | None:
    safe, path = _path_for(name, base) if base else (None, "")
    return int(os.path.getmtime(path)) if safe and os.path.isfile(path) else None


def _file_url(route: str, base: str | None, name) -> str | None:
    """The address of a picture that is there, with its time so a changed picture is fetched again."""
    v = _version_of(base, name)
    return f"/api/wallpapers/{route}/{_safe_name(name)}?v={v}" if v is not None else None


def _choice_for(principal: AuthenticatedPrincipal) -> str | None:
    if not _is_person(principal):
        return None
    from backend.users_db import get_user_by_id

    choice = wpc.choice_of(get_user_by_id(principal.user_id))
    kind, name = wpc.parse(choice)
    return f"shared:{_now_named(name)}" if kind == "shared" and name else choice


def _household_url(active: object) -> str | None:
    if not isinstance(active, str) or not active:
        return None
    kind, name = wpc.parse(active)
    if kind == "preset":
        return wpc.preset_url(name)
    return _file_url("download", WALLPAPERS_DIR, active)


def _url_for(principal: AuthenticatedPrincipal) -> str | None:
    """The picture this person's desktop shows: their own choice, else the household default."""
    kind, name = wpc.parse(_choice_for(principal))
    if kind == "none":
        return None
    url = None
    if kind == "preset":
        url = wpc.preset_url(name)
    elif kind == "shared":
        url = _file_url("download", WALLPAPERS_DIR, name)
    elif kind == "mine":
        url = _file_url("mine", _own_dir(principal), name)
    return url or _household_url(_get_active())


def _fail(status, detail, **extra):
    return error_response(status, detail, success=False, **extra)


def _config() -> dict:
    cfg = read_json(WALLPAPER_CONFIG_FILE, {})
    return cfg if isinstance(cfg, dict) else {}


def _get_active():
    return _config().get("active")


def _set_active(name):
    with locked_json(WALLPAPER_CONFIG_FILE):
        atomic_write_json(WALLPAPER_CONFIG_FILE, {**_config(), "active": name})


RENAMED_MAX = 500  # the old names of shared pictures kept (wallpaper_config.json "renamed")


def _renamed() -> dict[str, str]:
    raw = _config().get("renamed")
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(raw, dict) else {}


def _now_named(name: str) -> str:
    """A shared picture's name now: renaming it keeps everyone's choice of it. A picture that has
    the old name again (a new one uploaded) is that one."""
    safe = _safe_name(name)
    if safe and os.path.isfile(os.path.join(WALLPAPERS_DIR, safe)):
        return name
    return _renamed().get(name, name)


def _remember_rename(old: str, new: str) -> None:
    """old now goes by new; older names of it follow too (the map stays one step deep)."""
    with locked_json(WALLPAPER_CONFIG_FILE):
        renamed = {k: (new if v == old else v) for k, v in _renamed().items()}
        renamed[old] = new
        renamed = {k: v for k, v in renamed.items() if k != v}
        cfg = _config()
        if cfg.get("active") == old:
            cfg["active"] = new
        cfg["renamed"] = dict(list(renamed.items())[-RENAMED_MAX:])
        atomic_write_json(WALLPAPER_CONFIG_FILE, cfg)


def _detect_image_format(data: bytes):
    """Validate the payload really is an image; return its canonical extension."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = img.format
            img.verify()
    except Exception:
        return None
    return FORMAT_EXT.get(fmt or "")


def _clean_cache_for(safe: str, base: str | None = None):
    if not safe:
        return
    cache_dir = os.path.join(base or WALLPAPERS_DIR, ".cache")
    for fname in [f"{safe}.webp", f"thumb_{safe}.webp"]:
        try:
            cache_path = os.path.join(cache_dir, fname)
            if os.path.isfile(cache_path):
                os.remove(cache_path)
        except Exception:
            ignored("backend.api.wallpapers._clean_cache_for")


def _get_thumbnail_wallpaper_path(safe: str, wp_path: str) -> tuple[str, str]:
    ext = os.path.splitext(safe)[1].lower()
    if ext == ".gif":
        return wp_path, ALLOWED_TYPES.get(ext, "image/gif")

    cache_dir = os.path.join(os.path.dirname(wp_path), ".cache")
    thumb_path = os.path.join(cache_dir, f"thumb_{safe}.webp")

    try:
        src_mtime = os.path.getmtime(wp_path)
        if os.path.exists(thumb_path) and os.path.getmtime(thumb_path) >= src_mtime:
            return thumb_path, "image/webp"

        from PIL import Image

        os.makedirs(cache_dir, exist_ok=True)
        with Image.open(wp_path) as im:
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            # Downscale thumbnail to 360x202 (16:9 standard card preview)
            im.thumbnail((360, 202), Image.Resampling.LANCZOS)
            im.save(thumb_path, "WEBP", quality=80, method=4)
        return thumb_path, "image/webp"
    except Exception as e:
        logger.warning("[WALLPAPER] Thumbnail fallback to original for %s: %s", safe, e)
        return wp_path, ALLOWED_TYPES.get(ext, "image/jpeg")


def _get_optimized_wallpaper_path(safe: str, wp_path: str) -> tuple[str, str]:
    ext = os.path.splitext(safe)[1].lower()
    if ext == ".gif":
        return wp_path, ALLOWED_TYPES.get(ext, "image/gif")

    cache_dir = os.path.join(os.path.dirname(wp_path), ".cache")
    opt_path = os.path.join(cache_dir, f"{safe}.webp")

    try:
        src_mtime = os.path.getmtime(wp_path)
        if os.path.exists(opt_path) and os.path.getmtime(opt_path) >= src_mtime:
            return opt_path, "image/webp"

        from PIL import Image

        os.makedirs(cache_dir, exist_ok=True)
        with Image.open(wp_path) as im:
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            # Downscale if wider or taller than 2560x1440
            max_w, max_h = 2560, 1440
            if im.width > max_w or im.height > max_h:
                im.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
            im.save(opt_path, "WEBP", quality=82, method=6)
        return opt_path, "image/webp"
    except Exception as e:
        logger.warning("[WALLPAPER] Optimization fallback to original for %s: %s", safe, e)
        return wp_path, ALLOWED_TYPES.get(ext, "image/jpeg")


@router.get("/wallpaper_url")
def get_wallpaper_url(principal: AuthenticatedPrincipal = Depends(get_current_principal)):  # noqa: B008
    """The picture the asking person's desktop shows: their own choice, else the household default."""
    return {"url": _url_for(principal)}


@router.get("/wallpapers")
def list_wallpapers(principal: AuthenticatedPrincipal = Depends(get_current_principal)):  # noqa: B008
    """The shared set and the household default, and the asking person's own pictures and choice.
    `active` stays the household default (an admin's choice for everyone)."""
    os.makedirs(WALLPAPERS_DIR, exist_ok=True)
    active = _get_active()
    own = _own_dir(principal)
    mine = _listed(own)
    return {
        "files": _listed(WALLPAPERS_DIR),
        "active": active,
        "version": _version_of(WALLPAPERS_DIR, active) if active and not str(active).startswith("preset:") else None,
        "household": active,
        "mine": mine,
        "mine_version": max((_version_of(own, f) or 0 for f in mine), default=None),
        # each picture's own version, the `v` of its one fixed address (cached for good, see _serve)
        "versions": {f: _version_of(WALLPAPERS_DIR, f) for f in _listed(WALLPAPERS_DIR)},
        "mine_versions": {f: _version_of(own, f) for f in mine},
        "choice": _choice_for(principal),
        "can_manage": _can_manage(principal),
        "can_upload": _can_upload(principal),
        "max_own": wpc.MAX_OWN,
    }


_SHARED_CACHE = "public, max-age=604800, stale-while-revalidate=86400"
_OWN_CACHE = "private, max-age=604800"
# An address with the picture's own version (`?v=`, its time) names those bytes for good: a changed picture
# gets another address, so the browser keeps it a year without asking again (no wallpaper flash on a refresh)
_YEAR = "max-age=31536000, immutable"


def _within_wallpapers(path: str) -> str:
    """The path, normalised, when it lies inside the wallpapers folder (shared pictures, each person's
    own folder and the cached copies are all below it); anything else is refused with ValueError."""
    root = os.path.normpath(WALLPAPERS_DIR)
    normal = os.path.normpath(path)
    if not normal.startswith(root + os.sep):
        raise ValueError("not a wallpaper path")
    return normal


def _cache_for(request: Request, wp_path: str, cache: str) -> str:
    v = request.query_params.get("v")
    try:
        fixed = v is not None and v == str(int(os.path.getmtime(_within_wallpapers(wp_path))))
    except (OSError, ValueError):
        fixed = False
    return f"{cache.split(',')[0]}, {_YEAR}" if fixed else cache


def _answer(request: Request, serve_path: str, media_type: str, cache: str, vary: bool = False) -> Response:
    """The file, or 304 when the browser already holds these bytes (its If-None-Match is their ETag):
    Starlette's FileResponse sends the ETag but always sends the whole file."""
    try:
        serve_path = _within_wallpapers(serve_path)
    except ValueError:
        return error_response(404, "Wallpaper not found.")
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": cache}
    if vary:
        headers["Vary"] = "Accept"  # WebP or the original, by what the browser takes
    answer = FileResponse(serve_path, media_type=media_type, headers=headers, stat_result=os.stat(serve_path))
    etag = answer.headers.get("etag", "")
    held = request.headers.get("if-none-match", "")
    if etag and etag in [h.strip().removeprefix("W/") for h in held.split(",")]:
        return Response(status_code=304, headers={**headers, "ETag": etag})
    return answer


async def _serve(safe: str, wp_path: str, request: Request, cache: str):
    accept = request.headers.get("accept", "")
    wants_webp = "image/webp" in accept
    file_sz = os.path.getsize(wp_path)

    # Deliver optimized WebP if accepted by client and original is large (> 300KB)
    if wants_webp and file_sz > 300 * 1024:
        serve_path, media_type = await run_in_threadpool(_get_optimized_wallpaper_path, safe, wp_path)
    else:
        serve_path = wp_path
        media_type = ALLOWED_TYPES.get(os.path.splitext(safe)[1].lower(), "application/octet-stream")
    return _answer(request, serve_path, media_type, _cache_for(request, wp_path, cache), vary=True)


async def _serve_thumb(safe: str, wp_path: str, request: Request, cache: str):
    serve_path, media_type = await run_in_threadpool(_get_thumbnail_wallpaper_path, safe, wp_path)
    return _answer(request, serve_path, media_type, _cache_for(request, wp_path, cache))


@router.get("/wallpapers/download/{filename}")
async def download_wallpaper(filename: str, request: Request):
    """A picture of the shared set (public: the sign-in page shows the household default)."""
    safe, wp_path = _path_for(filename)
    if not safe or not os.path.isfile(wp_path):
        return error_response(404, "Wallpaper not found.")
    return await _serve(safe, wp_path, request, _SHARED_CACHE)


@router.get("/wallpapers/thumb/{filename}")
async def get_wallpaper_thumbnail(filename: str, request: Request):
    safe, wp_path = _path_for(filename)
    if not safe or not os.path.isfile(wp_path):
        return error_response(404, "Wallpaper not found.")
    return await _serve_thumb(safe, wp_path, request, _SHARED_CACHE)


def _own_file(principal: AuthenticatedPrincipal, filename: str) -> tuple[str | None, str]:
    own = _own_dir(principal)
    safe, path = _path_for(filename, own) if own else (None, "")
    return (safe, path) if safe and os.path.isfile(path) else (None, "")


@router.get("/wallpapers/mine/{filename}")
async def download_own_wallpaper(
    filename: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """One of the asking person's own pictures: only ever from their own folder."""
    safe, path = _own_file(principal, filename)
    if not safe:
        return error_response(404, "Wallpaper not found.")
    return await _serve(safe, path, request, _OWN_CACHE)


@router.get("/wallpapers/mine/thumb/{filename}")
async def get_own_wallpaper_thumbnail(
    filename: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    safe, path = _own_file(principal, filename)
    if not safe:
        return error_response(404, "Wallpaper not found.")
    return await _serve_thumb(safe, path, request, _OWN_CACHE)


def _decode_upload(body) -> tuple[bytes | None, str, JSONResponse | None]:
    """The picture's bytes and the name it was sent with, or the refusal."""
    image_data = body.get("image") if isinstance(body, dict) else None
    filename = body.get("filename", "upload.jpg") if isinstance(body, dict) else "upload.jpg"
    if not image_data or not isinstance(image_data, str):
        return None, "", _fail(400, "No image provided.")

    if "," in image_data:
        image_data = image_data.split(",", 1)[1]

    # Reject oversized payloads before decoding (base64 inflates by ~4/3).
    too_big = _fail(413, f"Image exceeds {MAX_WALLPAPER_BYTES // (1024 * 1024)} MB limit.")
    if len(image_data) > (MAX_WALLPAPER_BYTES * 4) // 3 + 4:
        return None, "", too_big
    try:
        binary_data = base64.b64decode(image_data, validate=False)
    except (binascii.Error, ValueError):
        return None, "", _fail(400, "Image data is not valid base64.")
    if len(binary_data) > MAX_WALLPAPER_BYTES:
        return None, "", too_big
    return binary_data, str(filename), None


def _own_bytes(base: str) -> int:
    """The size of the pictures in a person's own folder together."""
    total = 0
    for name in _listed(base):
        try:
            total += os.path.getsize(os.path.join(base, name))
        except OSError:
            logger.debug("[WALLPAPER] %s went while counting", name)
    return total


def _no_room(base: str, size: int, own: bool) -> JSONResponse | None:
    """The refusal when a person's own folder can't take a picture of `size` bytes: MAX_OWN
    pictures, or MAX_OWN_BYTES together (their pictures go into settings backups)."""
    if not own:
        return None
    if len(_listed(base)) >= wpc.MAX_OWN:
        return _fail(409, f"You can keep up to {wpc.MAX_OWN} pictures of your own. Delete one first.")
    if _own_bytes(base) + size > wpc.MAX_OWN_BYTES:
        mb = wpc.MAX_OWN_BYTES // (1024 * 1024)
        return _fail(
            409,
            f"Your own pictures can take up to {mb} MB together. Delete one first.",
            text=said("wallpaper_own_bytes", mb=mb),
        )
    return None


def _save_new(base: str, stem: str, ext: str, data: bytes, own: bool) -> tuple[str | None, JSONResponse | None]:
    """Writes the picture under a free name (made at once, so two uploads never share one);
    (None, the refusal) when the person's own folder has no room for it."""
    with _own_lock:
        os.makedirs(base, exist_ok=True)
        refused = _no_room(base, len(data), own)
        if refused is not None:
            return None, refused
        counter = 0
        while True:
            final_name = f"{stem}{ext}" if counter == 0 else f"{stem}_{counter}{ext}"
            try:
                with open(os.path.join(base, final_name), "xb") as f:
                    f.write(data)
                break
            except FileExistsError:
                counter += 1
    _clean_cache_for(final_name, base)
    return final_name, None


@router.post(
    "/wallpapers/upload",
    dependencies=[Depends(require_scope("system:config", "shares:user_write"))],
)
async def upload_wallpaper(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """Adds a picture: to the person's own pictures, or (an admin, with own=false) to the shared set.
    Adding a picture does not change anyone's choice; the household default stays as it is."""
    try:
        body = await request.json()
    except Exception:
        return _fail(400, "Invalid JSON body.")

    own_sent = body.get("own") if isinstance(body, dict) else None
    own = bool(own_sent) if isinstance(own_sent, bool) else not _can_manage(principal)
    base, refused = _base_for(principal, own)
    if refused is not None or not base:
        return refused
    binary_data, filename, refused = _decode_upload(body)
    if refused is not None or binary_data is None:
        return refused

    ext = await run_in_threadpool(_detect_image_format, binary_data)
    if not ext:
        return _fail(415, "Unsupported file. Allowed: PNG, JPEG, GIF, WEBP.")

    # Name comes from the user, extension comes from the detected content.
    stem = os.path.splitext(os.path.basename(filename.replace("\\", "/")))[0]
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", stem).strip("_")[:MAX_NAME_LEN] or "wallpaper"

    try:
        final_name, refused = await run_in_threadpool(_save_new, base, stem, ext, binary_data, own)
    except OSError as e:
        logger.error("[WALLPAPER] Upload failed: %s", e)
        return _fail(500, "Failed to save wallpaper.")
    if refused is not None or final_name is None:
        return refused

    route = "mine" if own else "download"
    return {"success": True, "url": f"/api/wallpapers/{route}/{final_name}", "filename": final_name, "own": own}


@router.post(
    "/wallpapers/select",
    dependencies=[Depends(require_scope("system:config"))],
)
def select_wallpaper(req: WallpaperSelectRequest):
    """The household default: what everyone sees who has not picked their own (admins only)."""
    try:
        name = req.name if req.name is not None else req.filename
        if not name:
            _set_active(None)
            return {"success": True}

        kind, preset_id = wpc.parse(name)
        if kind == "preset" and preset_id:
            preset_href = wpc.preset_url(preset_id)
            _set_active(f"preset:{preset_id}")
            return {"success": True, "url": preset_href}

        safe, wp_path = _path_for(name)
        if not safe or not os.path.isfile(wp_path):
            return _fail(404, "Wallpaper not found.")

        _set_active(safe)
        return {"success": True, "url": f"/api/wallpapers/download/{safe}"}
    except OSError as e:
        logger.error("[WALLPAPER] Select failed: %s", e)
        return _fail(500, "Failed to select wallpaper.")


@router.post(
    "/wallpapers/rename",
    dependencies=[Depends(require_scope("system:config", "shares:user_write"))],
)
def rename_wallpaper(
    req: WallpaperRenameRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """Renames a picture of the shared set (admins) or one of the person's own (own=true)."""
    base, refused = _base_for(principal, req.own)
    if refused is not None or not base:
        return refused
    old_safe, old_path = _path_for(req.old_name, base)
    if not old_safe or not req.new_name:
        return _fail(400, "Missing or invalid parameters.")

    old_ext = os.path.splitext(old_safe)[1].lower()
    new_base = os.path.basename(str(req.new_name).replace("\\", "/"))
    if os.path.splitext(new_base)[1].lower() in ALLOWED_TYPES:
        new_base = os.path.splitext(new_base)[0]
    new_base = re.sub(r"[^a-zA-Z0-9_-]", "_", new_base).strip("_")[:MAX_NAME_LEN]
    if not new_base:
        return _fail(400, "Invalid new name.")
    # Keep the original (content-verified) extension.
    new_name = f"{new_base}{old_ext}"
    new_path = os.path.join(base, new_name)

    try:
        if not os.path.isfile(old_path):
            return _fail(404, "Source file does not exist.")
        if os.path.exists(new_path) and old_path != new_path:
            return _fail(409, "A wallpaper with that name already exists.")

        os.rename(old_path, new_path)
        _clean_cache_for(old_safe, base)
        _clean_cache_for(new_name, base)
        if not req.own and old_safe != new_name:
            _remember_rename(old_safe, new_name)  # the household default and everyone's choice follow
    except OSError as e:
        logger.error("[WALLPAPER] Rename failed: %s", e)
        return _fail(500, "Failed to rename wallpaper.")

    return {"success": True, "new_name": new_name}


@router.delete(
    "/wallpapers/{filename}",
    dependencies=[Depends(require_scope("system:config", "shares:user_write"))],
)
def delete_wallpaper(
    filename: str,
    own: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
):
    """Deletes a picture of the shared set (admins) or one of the person's own (?own=true)."""
    base, refused = _base_for(principal, own)
    if refused is not None or not base:
        return refused
    safe, wp_path = _path_for(filename, base)
    if not safe:
        return _fail(400, "Invalid filename.")
    try:
        if os.path.isfile(wp_path):
            os.remove(wp_path)
        _clean_cache_for(safe, base)
        if not own and _get_active() == safe:
            _set_active(None)
    except OSError as e:
        logger.error("[WALLPAPER] Delete failed: %s", e)
        return _fail(500, "Failed to delete wallpaper.")
    return {"success": True}
