"""Previews, image thumbnails, media info, streaming and zip downloads.

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import calendar
import errno
import gzip
import hashlib
import io
import json
import mimetypes
import os
import stat
import tarfile
import time
import zipfile
import zlib
from email.utils import formatdate
from typing import IO, Any, cast
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask
from starlette.concurrency import iterate_in_threadpool

from backend.api.files import photos
from backend.api.files.common import _contained, _user_file_headers
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError, said
from backend.fsutil import no_link_below, prune_download, resolve_within
from backend.logging_config import one_line, sanitize_string
from backend.services import media_info, photo_formats, remote_guard, thumb_prefetch, thumbs, video_compat
from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access, refuse_private_inside
from backend.services.standby_paths import asleep_by_words, guard_bin_read, raise_drive_asleep

router = APIRouter()
READ_SCOPES = ("shares:read", "storage:read", "system:view")
MEDIA_EXTS = {
    ".mp4",
    ".m4v",
    ".mkv",
    ".webm",
    ".mov",
    ".avi",
    ".m2ts",
    ".mts",
    ".wmv",
    ".mpg",
    ".mpeg",
    ".3gp",
    ".ogv",
    ".mp3",
    ".wav",
    ".ogg",
    ".oga",
    ".opus",
    ".flac",
    ".aac",
    ".m4a",
}
# types the standard table lacks or gets wrong for playback
_MEDIA_TYPES = {
    ".mkv": "video/x-matroska",
    ".m4v": "video/mp4",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".mts": "video/mp2t",
    ".wmv": "video/x-ms-wmv",
    ".3gp": "video/3gpp",
    ".ogv": "video/ogg",
    ".opus": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
}


def media_type(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".ts" and not thumbs.is_mpeg_ts(path):
        return mimetypes.guess_type(path)[0] or "text/plain"
    return _MEDIA_TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def _extract_image_metadata(file_path: str) -> dict:
    """Size, color and EXIF details for the viewer's info panel (backend/services/photo_meta.py)."""
    from backend.services.photo_meta import extract_image_metadata

    return extract_image_metadata(file_path)


@router.get("/fs/preview", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))])
async def fs_preview(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Universal Quick Look preview generator.
    Redacts sensitive credentials from config/text files. Generates 1KB hex dumps for binaries.
    """
    await asyncio.to_thread(guard_bin_read, path)
    await asyncio.to_thread(check_user_path_access, path, principal)
    await asyncio.to_thread(remote_guard.require_reachable, path)  # a cloud that stopped answering (ADR 0021)
    target = _contained(path, must_exist=True)
    if os.path.isdir(target):
        raise HTTPException(status_code=400, detail="Cannot preview a directory")

    filename = os.path.basename(target)
    ext = os.path.splitext(filename)[1].lower()
    sz = os.path.getsize(target)

    # 1. Image formats: the picture viewer's part lives in backend/api/files/photos.py
    if photo_formats.is_image(ext):
        return await photos.image_preview(target, filename, ext, sz)

    # 2. Media (audio / video) formats; a .ts file is a video only when it is MPEG-TS (else TypeScript)
    if ext in MEDIA_EXTS or (ext == ".ts" and await asyncio.to_thread(thumbs.is_mpeg_ts, target)):
        return {
            "status": "ok",
            "type": "media",
            "path": target,
            "name": filename,
            "size": sz,
            "ext": ext,
            "stream_url": f"/api/fs/stream?path={target}",
        }

    # 3. PDF
    if ext == ".pdf":
        return {
            "status": "ok",
            "type": "pdf",
            "path": target,
            "name": filename,
            "size": sz,
            "ext": ext,
            "url": f"/api/fs/download?path={target}",
        }

    # 4. Text / Code / Config formats
    text_exts = {
        ".txt",
        ".md",
        ".json",
        ".js",
        ".mjs",
        ".ts",
        ".html",
        ".css",
        ".py",
        ".sh",
        ".yaml",
        ".yml",
        ".ini",
        ".cfg",
        ".conf",
        ".env",
        ".xml",
        ".csv",
        ".tsv",
        ".log",
        ".toml",
        ".sql",
        ".c",
        ".h",
        ".cpp",
        ".rs",
        ".go",
        ".dockerfile",
    }

    def _make_hex_dump(raw_bytes: bytes) -> list[str]:
        lines = []
        for i in range(0, len(raw_bytes), 16):
            chunk = raw_bytes[i : i + 16]
            hex_part = " ".join(f"{b:02x}" for b in chunk)
            ascii_part = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
            lines.append(f"{i:08x}  {hex_part:<48}  |{ascii_part}|")
        return lines

    def _read_preview_bytes(file_path: str, count: int) -> bytes:
        with open(file_path, "rb") as f:
            return f.read(count)

    if ext in text_exts or filename.startswith(".") or sz <= 1024 * 1024:
        try:
            head = await asyncio.to_thread(_read_preview_bytes, target, 65536)
            if b"\x00" not in head:
                text_content = head.decode("utf-8", errors="replace")
                sanitized = sanitize_string(text_content)
                lines = sanitized.splitlines()
                return {
                    "status": "ok",
                    "type": "text",
                    "path": target,
                    "name": filename,
                    "size": sz,
                    "ext": ext,
                    "content": sanitized,
                    "lines_count": len(lines),
                    "truncated": sz > 65536,
                }
        except Exception as e:
            logger.warning(f"[PREVIEW] Text read error for {target}: {e}")

    # 5. Binary Hex Preview (1KB)
    try:
        sample = await asyncio.to_thread(_read_preview_bytes, target, 1024)
        dump = _make_hex_dump(sample)
        return {
            "status": "ok",
            "type": "hex",
            "path": target,
            "name": filename,
            "size": sz,
            "ext": ext,
            "hex_dump": dump,
        }
    except Exception as e:
        logger.error(f"[PREVIEW] Hex dump error for {target}: {e}")
        raise HTTPException(status_code=500, detail="Unable to generate preview") from e


_PREVIEW_DIM_BUCKETS = (256, 512, 1024, 1600, 2048, 3072)


def _bucket_max_dim(max_dim: int) -> int:
    """Snaps requested max_dim up to a fixed cache bucket to avoid cache fragmentation across viewport sizes."""
    capped = max(1, min(int(max_dim), thumbs.MAX_SIZE))
    for bucket in _PREVIEW_DIM_BUCKETS:
        if capped <= bucket:
            return min(bucket, thumbs.MAX_SIZE)
    return min(_PREVIEW_DIM_BUCKETS[-1], thumbs.MAX_SIZE)


def _serve_preview_image(
    path: str,
    if_none_match: str,
    thumb: int | None,
    max_dim: int | None,
    v: str | None,
    wake: int | None,
    hdr: int | None,
    no_wake: bool,
    principal: AuthenticatedPrincipal,
) -> Response:
    from backend.api.files.media_player import check_rating

    if (no_wake or (thumb and not wake)) and asleep_by_words(path):
        raise_drive_asleep(path)
    check_user_path_access(path, principal)
    check_rating(path, principal)
    remote_guard.require_reachable(path)
    if (no_wake or (thumb and not wake)) and _drive_asleep(path):
        # filesui-c: a picture of a file only from a drive that is awake; Files shows its icon until then
        raise_drive_asleep(path)
    target = _contained(path, must_exist=True)
    if os.path.isdir(target):
        raise HTTPException(status_code=400, detail="Cannot preview a directory")

    mtime: float | str = os.path.getmtime(target)
    if v and v.startswith("bin-") and "/.RecycleBin/" in path:
        from backend.services.recycle_bin import item_version

        if item_version(os.lstat(path)) != v:
            raise HTTPException(status_code=404, detail="Trash item changed")
        mtime = v

    ext = os.path.splitext(target)[1].lower()
    is_heif = photo_formats.server_copy(target)  # HEIC, TIFF, RAW: browsers can't show the file itself
    if not thumb and not max_dim and not is_heif:
        return FileResponse(target, headers=_user_file_headers(mimetypes.guess_type(target)[0]))

    kind = thumbs.kind(target)
    if kind is None:
        if ext in {".svg", ".ico"}:
            return FileResponse(target, headers=_user_file_headers(mimetypes.guess_type(target)[0]))
        raise HTTPException(status_code=415, detail="No preview for this file type")

    limit = thumbs.THUMB_SIZE if thumb else (_bucket_max_dim(max_dim) if max_dim else 2560)
    turn = thumbs.turn_of(target)  # a RAW file turned in its sidecar
    etag = f'"{hashlib.md5(f"{target}:{mtime}:{limit}{turn}".encode()).hexdigest()}"'
    # a RAW file's picture follows its sidecar, not its time: the browser asks again each time
    cache = SIDECAR_LOOK if photo_formats.is_raw(target) else _cache_control(v)
    if etag in if_none_match:
        # the browser already has this picture: no thumbnail read, no bytes sent (PERF-26)
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
    if hdr and max_dim and not thumb:
        hdr_tag = f'"{hashlib.md5(f"{target}:{mtime}:{limit}:hdr".encode()).hexdigest()}"'
        if hdr_tag in if_none_match:
            return Response(status_code=304, headers={"ETag": hdr_tag, "Cache-Control": cache})
        made, final = _hdr_picture(target, limit)
        if made is not None:
            return Response(content=made, media_type="image/jpeg", headers={"Cache-Control": cache, "ETag": hdr_tag})
        cache = cache if final else LATER  # asked again later: the HDR picture may be made then
    data = _thumb(target, limit)
    if data is None:
        if kind == "image" and not is_heif:
            return FileResponse(target, headers=_user_file_headers(mimetypes.guess_type(target)[0]))
        raise HTTPException(status_code=415, detail="This file can't be previewed")
    return Response(
        content=data,
        media_type="image/webp",
        headers={"Cache-Control": cache, "ETag": etag},
    )


@router.get(
    "/fs/preview/image",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
async def fs_preview_image(
    path: str,
    request: Request,
    thumb: int | None = None,
    max_dim: int | None = None,
    v: str | None = None,
    wake: int | None = None,
    hdr: int | None = None,
    no_wake: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Thumbnails and screen-sized previews as WebP: photos (including Apple HEIC/HEIF) and
    video frames, cached on disk (backend/services/thumbs.py). Other files are served as they are.
    A request that names the file's version (v, its modification time) is kept by the browser for
    a year: an edited file gets a new address (NPERF-8). A video over the person's age limit is
    refused (403), its frames too. A thumbnail from a sleeping drive is refused (409) unless `wake`
    says the person chose pictures of files "Always" (Files' Settings, filescv-c). `hdr` (Photos'
    viewer on a screen that shows HDR): a JPEG with a gain map comes as an Ultra HDR JPEG of the
    screen's size instead (services/photo_hdr.py); every other file as without it.
    """
    return await asyncio.to_thread(
        _serve_preview_image,
        path,
        request.headers.get("if-none-match") or "",
        thumb,
        max_dim,
        v,
        wake,
        hdr,
        no_wake,
        principal,
    )


def _drive_asleep(path: str) -> bool:
    """Whether the drive under `path` sleeps, asked without waking it; a drive that can't be placed
    counts as awake (a picture is then made as before)."""
    from backend.hardware import power_state
    from backend.services import rag_standby

    try:
        return rag_standby.is_backing_disk_in_standby(os.path.dirname(path), unknown=power_state.CHECK)
    except (OSError, ValueError):
        return False


def _hdr_picture(target: str, limit: int) -> tuple[bytes | None, bool]:
    """The viewer's HDR picture of a photo with a gain map, and whether that answer stays; None
    (the usual picture) for any other file. A photo whose drive sleeps is not read for it."""
    from backend.services import photo_hdr

    if not photo_hdr.program():
        return None, True
    st = os.stat(target)
    return photo_hdr.picture(target, st.st_size, st.st_mtime_ns, limit, asleep=_drive_asleep(target))


def _thumb(target: str, limit: int) -> bytes | None:
    """A thumbnail; from a cloud folder at most two at a time (ADR 0021)."""
    try:
        with remote_guard.slot(target):
            return thumbs.get(target, limit)
    except remote_guard.RemoteBusy:
        raise HTTPException(status_code=503, detail="Busy making other pictures from this cloud folder.") from None


LATER = "private, max-age=300"  # a picture that may be made better soon (an HDR one, photo_hdr)
SIDECAR_LOOK = "private, no-cache"  # kept, but checked by its ETag each time (a RAW file's turn)


def _cache_control(version: str | None) -> str:
    if version:
        return "private, max-age=31536000, immutable"
    return "private, max-age=86400, stale-while-revalidate=3600"


class ThumbPrefetchRequest(BaseModel):
    path: str


@router.post(
    "/fs/thumbs/prefetch",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
async def fs_thumbs_prefetch(
    req: ThumbPrefetchRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Queues a folder's photo and video thumbnails, so they are ready before they scroll into view (NPERF-8)."""
    await asyncio.to_thread(check_user_path_access, req.path, principal)
    target = _contained(req.path, must_exist=True)
    queued = await asyncio.to_thread(_queue_folder, target)
    if queued is None:
        raise HTTPException(status_code=400, detail="Not a folder")
    return {"status": "ok", "queued": queued}


def _queue_folder(target: str) -> int | None:
    if remote_guard.is_remote(target):
        return 0  # made for the rows on screen only, never ahead (ADR 0021)
    return thumb_prefetch.queue_folder(target) if os.path.isdir(target) else None


@router.get(
    "/fs/media/info",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
async def fs_media_info(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Duration, resolution, codecs, frame rate and rotation of a video or audio file; every audio
    and subtitle track, subtitle files next to it, chapters, HDR, art and details (.nfo or the
    file name), and which converted copies are kept (NVID-1)."""
    from backend.api.files.media_player import enrich, readable_file

    target = await asyncio.to_thread(readable_file, path, principal)
    info = await asyncio.to_thread(media_info.probe, target)
    if info is None:
        raise HTTPException(status_code=415, detail="Not a video or audio file")
    return await asyncio.to_thread(enrich, info, target, principal)


def _busy(e: Exception) -> ApiError:
    """503 only when two other viewers' conversions really are running; the player retries."""
    err = ApiError(
        503,
        "Too many videos are being converted right now. Try again in a moment.",
        "video_busy",
        text=said("media_busy"),
    )
    err.headers = {"Retry-After": str(getattr(e, "retry_after", 5))}
    return err


def _options(
    mode: str, audio: int | None, channels: int, burn: int | None, q: str | None, night: bool = False
) -> video_compat.Options:
    try:
        return video_compat.options(mode, audio, channels, burn, q, night)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/fs/stream/compat", dependencies=[Depends(require_scope(*READ_SCOPES))])
def fs_stream_compat(
    path: str,
    start: float = 0.0,
    mode: str = "full",
    audio: int | None = None,
    channels: int = 2,
    burn: int | None = None,
    q: str | None = None,
    sid: str | None = None,
    night: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The video converted in fragmented MP4 while it plays, from `start` seconds: H.264/AAC
    (mode=full), or the video as it is with AAC audio (mode=copy, NVID-1). audio=N picks the audio
    track, channels=6 keeps 5.1, burn=N burns in a picture subtitle (full), q is original, 1080, 720
    or phone, night=1 is night mode (loud scenes quieter, voices clearer). The same viewer (sid, else the same person and file) seeking replaces their own stream.
    X-Kiboto-Start says where the stream really starts (copy mode lands on the keyframe before).
    A host watching this film together shares the session's one conversion with its guests, first."""
    from backend.services import watch_together

    target = _video_target(path, principal)
    opts = _options(mode, audio, channels, burn, q, night)
    viewer = f"{(principal.username or '').lower()}|{(sid or target)[:200]}"
    group = watch_together.host_group(principal.user_id, target)
    return compat_response(target, start, opts, viewer, group, lead=group is not None)


def compat_response(
    target: str,
    start: float,
    opts: video_compat.Options,
    viewer: str,
    group: str | None = None,
    lead: bool = False,
) -> StreamingResponse:
    """The live conversion of an already checked file as the answer; a `group` (one Watch together
    session) has one conversion at most, and video_compat.Taken says another viewer has it (the
    session's host, `lead`, takes it over)."""
    try:
        live = video_compat.open_stream(target, max(0.0, min(start, 7 * 24 * 3600)), opts, viewer, group, lead)
    except video_compat.Busy as e:
        raise _busy(e) from e
    begins = live.wait_start()
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    if begins is not None:
        headers["X-Kiboto-Start"] = f"{begins:.3f}"
    # halted also when the client went away before the body started (its generator never runs)
    return StreamingResponse(
        iterate_in_threadpool(live.chunks()),
        media_type="video/mp4",
        headers=headers,
        background=BackgroundTask(live.halt),
    )


@router.get("/fs/stream/compat/start", dependencies=[Depends(require_scope(*READ_SCOPES))])
def fs_stream_compat_start(
    path: str,
    start: float = 0.0,
    mode: str = "full",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """{start}: the second of the file where /fs/stream/compat with the same path, start and mode
    really begins (copy mode lands on the keyframe before), found without converting anything, so
    the player can put subtitles on the stream's clock."""
    target = _video_target(path, principal)
    if mode not in (video_compat.FULL, video_compat.COPY):
        raise HTTPException(status_code=400, detail="mode is full or copy")
    from av.error import FFmpegError

    asked = max(0.0, min(start, 7 * 24 * 3600))
    try:
        return {"start": video_compat.stream_start(target, asked, mode)}
    except (FFmpegError, ValueError, OSError) as e:
        logger.info("No stream start for %s: %s", one_line(os.path.basename(target)), one_line(e))
        return {"start": round(asked, 3)}


def video_target(path: str, principal: AuthenticatedPrincipal) -> str:
    """The video file at `path` once the person's access is checked (415 when it is no video)."""
    return _video_target(path, principal)


def _video_target(path: str, principal: AuthenticatedPrincipal) -> str:
    from backend.api.files.media_player import check_rating

    check_user_path_access(path, principal)
    check_rating(path, principal)
    target = _contained(path, must_exist=True)
    if os.path.isdir(target) or thumbs.kind(target) != "video":
        raise HTTPException(status_code=415, detail="Not a video file")
    return target


@router.get("/fs/video/converted", dependencies=[Depends(require_scope(*READ_SCOPES))])
def fs_video_converted(
    path: str,
    mode: str = "full",
    audio: int | None = None,
    channels: int = 2,
    burn: int | None = None,
    q: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The video converted once and kept, as a plain MP4 the browser buffers and seeks (NVID-1).
    A clip up to two minutes is converted now; a longer one not yet kept answers 202 and is
    converted in the background (it shows in the Jobs centre) while the viewer streams it live."""
    target = _video_target(path, principal)
    if not video_compat.keeps(target):  # the player streams it live instead (NSEC-3)
        raise HTTPException(status_code=409, detail="Videos in an encrypted folder are not kept converted.")
    opts = _options(mode, audio, channels, burn, q)
    kept = video_compat.cached(target, opts)
    if kept is None:
        duration = float(((media_info.probe(target) or {}).get("duration")) or 0)
        if duration > video_compat.SHORT_S:
            video_compat.prepare(target, opts, duration, principal.username or "")
            return Response(status_code=202, content=b'{"status":"preparing"}', media_type="application/json")
        try:
            kept = video_compat.convert_file(target, opts)
        except video_compat.Busy as e:
            raise _busy(e) from e
    return FileResponse(kept, media_type="video/mp4", headers={"Cache-Control": "private, max-age=3600"})


def _etag(st: os.stat_result) -> str:
    return f'"{st.st_size:x}-{st.st_mtime_ns:x}"'


def _byte_range(header: str, size: int) -> tuple[int, int] | None:
    """(first, last) of a single "bytes=" range, suffix ranges included (bytes=-500 is the last
    500 bytes); None when the header asks for something else (then the whole file is sent).
    Raises 416 for a range outside the file."""
    spec = header.strip()
    if not spec.lower().startswith("bytes=") or "," in spec:
        return None
    first_s, _, last_s = spec[6:].strip().partition("-")
    try:
        if first_s == "":
            length = int(last_s)
            if length <= 0:
                raise ValueError
            return max(0, size - length), size - 1
        first = int(first_s)
        last = int(last_s) if last_s else size - 1
    except ValueError:
        raise HTTPException(
            status_code=416, detail="Invalid range request", headers={"Content-Range": f"bytes */{size}"}
        ) from None
    last = min(size - 1, last)
    if first < 0 or first > last or first >= size:
        raise HTTPException(
            status_code=416, detail="Requested range not satisfiable", headers={"Content-Range": f"bytes */{size}"}
        )
    return first, last


def _read_span(target: str, first: int, length: int):
    with open(target, "rb") as f:
        f.seek(first)
        remaining = length
        while remaining > 0:
            data = f.read(min(remaining, 65536))
            if not data:
                break
            remaining -= len(data)
            yield data


def _span_answer(request: Request, target: str, first: int, length: int, **kw: Any) -> Response:
    """The bytes of a file from `first` on, or for a HEAD request the same answer without them (PK-4)."""
    if request.method == "HEAD":
        return Response(**kw)
    return StreamingResponse(_read_span(target, first, length), **kw)


@router.head("/fs/stream", dependencies=[Depends(require_scope(*READ_SCOPES))], include_in_schema=False)
@router.get("/fs/stream", dependencies=[Depends(require_scope(*READ_SCOPES))])
def fs_stream(
    path: str,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """HTTP 206 Partial Content Range streaming for video and audio playback: suffix ranges,
    ETag and If-Range (a range of a file that changed since gets the whole new file). A video above
    the person's age limit is refused (Videos P2)."""
    from backend.api.files.media_player import check_rating

    guard_bin_read(path)
    check_user_path_access(path, principal)
    check_rating(path, principal)
    remote_guard.require_reachable(path)
    target = _contained(path, must_exist=True)
    if os.path.isdir(target):
        raise HTTPException(status_code=400, detail="Cannot stream a directory")
    st = os.stat(target)
    file_size, etag = st.st_size, _etag(st)
    content_type = media_type(target)
    common = {
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "Last-Modified": formatdate(st.st_mtime, usegmt=True),
        **_user_file_headers(content_type),
    }
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=common)
    span = None
    range_header = request.headers.get("range")
    if range_header and file_size > 0:
        if_range = request.headers.get("if-range")
        if not if_range or if_range.strip() in (etag, common["Last-Modified"]):
            span = _byte_range(range_header, file_size)
    if span is None:
        return _span_answer(
            request,
            target,
            0,
            file_size,
            media_type=content_type,
            headers={"Content-Length": str(file_size), **common},
        )
    first, last = span
    return _span_answer(
        request,
        target,
        first,
        last - first + 1,
        status_code=206,
        media_type=content_type,
        headers={
            "Content-Range": f"bytes {first}-{last}/{file_size}",
            "Content-Length": str(last - first + 1),
            **common,
        },
    )


ZIP_MAX_PATHS = 1000
ZIP_BODY_MAX = 4 * 1024 * 1024


def zip_paths(values: list[str]) -> list[str]:
    """The items to zip (FM-1): one value per item (repeated `paths=`); a single value with commas
    is the older form, a comma-separated list, unless it names an item itself (a name with commas)."""
    values = [v.strip() for v in values if v and v.strip()]
    if len(values) == 1 and "," in values[0]:
        real = resolve_within(values[0], ALLOWED_BROWSE_ROOTS)
        if real is None or not os.path.lexists(real):
            values = [p.strip() for p in values[0].split(",") if p.strip()]
    return list(dict.fromkeys(values))[:ZIP_MAX_PATHS]


@router.get("/fs/download-zip", dependencies=[Depends(require_scope(*READ_SCOPES))])
def fs_download_zip(
    paths: list[str] = Query(...),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Streams a zip archive containing multiple selected files or folders without staging on disk.
    `paths` once per item (FM-1), or once as a comma-separated list (the older form)."""
    return zip_download(zip_paths(paths), principal)


async def _posted_paths(request: Request) -> list[str]:
    """`paths` from a JSON body {"paths": [...]} or a form (one `paths` field per item)."""
    raw = await request.body()
    if len(raw) > ZIP_BODY_MAX:
        raise HTTPException(status_code=413, detail="Too many items in one download.")
    if (request.headers.get("content-type") or "").startswith("application/json"):
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise HTTPException(status_code=400, detail="The body is not JSON.") from None
        got = body.get("paths") if isinstance(body, dict) else None
        if not isinstance(got, list) or not all(isinstance(p, str) for p in got):
            raise HTTPException(status_code=422, detail="paths must be a list of paths")
        return got
    return parse_qs(raw.decode("utf-8", "replace"), keep_blank_values=False).get("paths", [])


@router.post(
    "/fs/download-zip",
    dependencies=[Depends(require_scope(*READ_SCOPES))],
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "required": ["paths"],
                        "properties": {"paths": {"type": "array", "items": {"type": "string"}}},
                    }
                },
                "application/x-www-form-urlencoded": {
                    "schema": {
                        "type": "object",
                        "properties": {"paths": {"type": "array", "items": {"type": "string"}}},
                    }
                },
            },
        }
    },
)
async def fs_download_zip_post(request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The same zip for a selection too long for an address (FM-1): a JSON body {"paths": [...]},
    or a form with one `paths` field per item (a browser download without holding it in memory)."""
    path_list = zip_paths(await _posted_paths(request))
    return await asyncio.to_thread(zip_download, path_list, principal)


def zip_download(path_list: list[str], principal: AuthenticatedPrincipal) -> StreamingResponse:
    if not path_list:
        raise HTTPException(status_code=400, detail="No paths specified")

    from backend.api.files.media_player import check_rating
    from backend.services import video_library, video_ratings

    for p in path_list:
        check_user_path_access(p, principal)
        refuse_private_inside(p, principal)  # the homes folder or the pool: each private folder asks (FM-1)
        check_rating(p, principal)  # a video named on its own, over the age limit: refused
        target = _contained(p, must_exist=True)
        if resolve_within(target, ALLOWED_BROWSE_ROOTS) is None:
            raise HTTPException(status_code=403, detail="Path outside allowed folders")
    rated = None if principal.is_system else video_ratings.path_check(principal.username or "")

    def _age_ok(fp: str) -> bool:
        """Videos inside a folder that the person's age limit refuses are left out of the zip."""
        return rated is None or not video_library.is_video(fp) or rated(os.path.normpath(fp))

    from backend.api.files.share_links import (
        _release_share_zip_slot,
        _share_zip_slot,
        _ZipSink,
        open_no_link,
        zip_entry,
    )

    slot = _share_zip_slot()
    if slot is None:
        raise HTTPException(status_code=429, detail="Two downloads are already being prepared. Try again in a moment.")

    def _files():
        """(path, name in the zip) for every file the person may download."""
        for p in path_list:
            real_target = _contained(p, must_exist=True)
            base = os.path.basename(real_target)
            if os.path.isdir(real_target):
                for root_dir, sub_dirs, files in os.walk(real_target):
                    prune_download(root_dir, sub_dirs, files)
                    for f in files:
                        fp = os.path.join(root_dir, f)
                        # Ensure symlinks inside directories do not escape allowed roots or user bounds
                        if os.path.islink(fp):
                            resolved_sym = os.path.realpath(fp)
                            if resolve_within(resolved_sym, ALLOWED_BROWSE_ROOTS) is None:
                                continue
                            try:
                                check_user_path_access(resolved_sym, principal)
                            except HTTPException:
                                continue
                        real_fp = os.path.realpath(fp)  # a checked link is read at its real path
                        if not (_age_ok(fp) and _age_ok(real_fp)):
                            continue
                        yield real_fp, os.path.relpath(fp, os.path.dirname(real_target))
            else:
                if os.path.islink(real_target):
                    resolved_sym = os.path.realpath(real_target)
                    if resolve_within(resolved_sym, ALLOWED_BROWSE_ROOTS) is None:
                        continue
                    try:
                        check_user_path_access(resolved_sym, principal)
                    except HTTPException:
                        continue
                yield os.path.realpath(real_target), base

    def _zip_generator():
        """Sends the zip while it is built: nothing is staged on disk, at most ~1 MB in memory (PERF-17)."""
        sink = _ZipSink()
        try:
            with zipfile.ZipFile(cast(IO[bytes], sink), mode="w") as zf:
                for fp, arcname in _files():
                    try:
                        with open_no_link(fp) as src, zf.open(zip_entry(fp, arcname), "w", force_zip64=True) as dst:
                            while block := src.read(1024 * 1024):
                                dst.write(block)
                                if len(sink.buf) >= 256 * 1024:
                                    yield sink.take()
                    except OSError:
                        logger.warning(f"[Download] Skipping unreadable file {fp}", exc_info=True)
                    if sink.buf:
                        yield sink.take()
            if sink.buf:
                yield sink.take()
        finally:
            _release_share_zip_slot(slot)

    ts = int(time.time())
    zip_name = f"download_{ts}.zip"
    return StreamingResponse(
        _zip_generator(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


# shared with a file inside a disc image (ADR 0022)
byte_range = _byte_range
media_types = _MEDIA_TYPES


ARCHIVE_LIST_MAX = 500
ARCHIVE_MAX_SCAN_BYTES = 64 * 1024 * 1024


class _ScanLimitExceeded(Exception):
    """Raised when archive scanning exceeds ARCHIVE_MAX_SCAN_BYTES of stream data."""


class _BoundedStream(io.RawIOBase):
    """Wraps a readable binary stream and aborts once more than `limit` bytes are read."""

    def __init__(self, inner: Any, limit: int) -> None:
        self._inner = inner
        self._limit = limit
        self.seen = 0

    def readable(self) -> bool:
        return True

    def read(self, size: int = -1) -> bytes:
        data = self._inner.read(size)
        if data:
            self.seen += len(data)
            if self.seen > self._limit:
                raise _ScanLimitExceeded()
        return data

    def readinto(self, b: Any) -> int:
        data = self.read(len(b))
        n = len(data)
        b[:n] = data
        return n


class ArchiveEntryOut(BaseModel):
    name: str
    size: int
    compressed_size: int | None = None
    is_dir: bool = False
    mtime: float | None = None


class ArchiveListOut(BaseModel):
    status: str = "ok"
    path: str
    name: str
    format: str
    entries: list[ArchiveEntryOut]
    total_entries: int
    total_size: int
    truncated: bool = False


def _archive_kind(filename: str) -> str | None:
    low = filename.lower()
    if low.endswith(".tar.gz") or low.endswith(".tgz"):
        return "tgz"
    if low.endswith(".tar"):
        return "tar"
    if low.endswith(".zip"):
        return "zip"
    return None


def _clean_archive_name(raw: str) -> str:
    return "".join(ch for ch in str(raw or "") if ord(ch) >= 32 and ord(ch) != 127)


def _zip_mtime(dt: tuple[int, int, int, int, int, int]) -> float | None:
    try:
        return float(calendar.timegm((dt[0], dt[1], dt[2], dt[3], dt[4], dt[5], 0, 0, 0)))
    except (ValueError, OverflowError, TypeError):
        return None


def _list_archive_entries(path: str, no_wake: bool, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    if no_wake and asleep_by_words(path):
        raise_drive_asleep(path)
    check_user_path_access(path, principal)
    remote_guard.require_reachable(path)
    if no_wake and _drive_asleep(path):
        raise_drive_asleep(path)

    norm_path = os.path.normpath(str(path or "").strip())
    target = _contained(path, must_exist=True)
    matched_root = next((r for r in ALLOWED_BROWSE_ROOTS if resolve_within(norm_path, [r]) == target), None)
    if not matched_root or not no_link_below(matched_root, norm_path):
        raise HTTPException(status_code=403, detail="Symlinks are not allowed.")
    if os.path.isdir(norm_path):
        raise HTTPException(status_code=400, detail="Cannot list a directory as an archive.")
    kind = _archive_kind(norm_path)
    if not kind:
        raise HTTPException(status_code=400, detail="Unsupported archive format.")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(norm_path, flags)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise HTTPException(status_code=403, detail="Symlinks are not allowed.") from e
        raise HTTPException(status_code=404, detail="Path does not exist.") from e

    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            raise HTTPException(status_code=400, detail="Cannot list a directory as an archive.")
        if not stat.S_ISREG(st.st_mode):
            raise HTTPException(status_code=400, detail="Only regular archive files can be listed.")
    except HTTPException:
        os.close(fd)
        raise
    except OSError as e:
        os.close(fd)
        raise HTTPException(status_code=404, detail="Path does not exist.") from e

    entries: list[dict[str, Any]] = []
    total_entries = 0
    total_size = 0
    truncated = False
    try:
        with os.fdopen(fd, "rb") as fh:
            if kind == "zip":
                with zipfile.ZipFile(fh, "r") as zf:
                    infos = zf.infolist()
                    total_entries = len(infos)
                    truncated = total_entries > ARCHIVE_LIST_MAX
                    for info in infos:
                        size = max(0, int(info.file_size))
                        total_size += size
                        if len(entries) < ARCHIVE_LIST_MAX:
                            entries.append(
                                {
                                    "name": _clean_archive_name(info.filename),
                                    "size": size,
                                    "compressed_size": max(0, int(info.compress_size)),
                                    "is_dir": info.is_dir(),
                                    "mtime": _zip_mtime(info.date_time),
                                }
                            )
            else:
                raw_stream: Any = gzip.GzipFile(fileobj=fh, mode="rb") if kind == "tgz" else fh
                bounded = _BoundedStream(raw_stream, ARCHIVE_MAX_SCAN_BYTES)
                try:
                    with tarfile.open(fileobj=bounded, mode="r|") as tf:
                        for member in tf:
                            if len(entries) >= ARCHIVE_LIST_MAX:
                                truncated = True
                                total_entries += 1
                                break
                            size = max(0, int(member.size))
                            total_entries += 1
                            total_size += size
                            entries.append(
                                {
                                    "name": _clean_archive_name(member.name),
                                    "size": size,
                                    "compressed_size": None,
                                    "is_dir": member.isdir(),
                                    "mtime": float(member.mtime) if member.mtime else None,
                                }
                            )
                except _ScanLimitExceeded as e:
                    if entries:
                        truncated = True
                    else:
                        raise HTTPException(status_code=422, detail="Archive exceeds preview scan limit.") from e
                finally:
                    if kind == "tgz":
                        raw_stream.close()
    except HTTPException:
        raise
    except (zipfile.BadZipFile, tarfile.TarError, zlib.error, EOFError, OSError, ValueError) as e:
        raise HTTPException(status_code=422, detail="Archive could not be read.") from e

    return {
        "status": "ok",
        "path": target,
        "name": os.path.basename(target),
        "format": kind,
        "entries": entries,
        "total_entries": total_entries,
        "total_size": total_size,
        "truncated": truncated,
    }


@router.get(
    "/preview/archive-list",
    response_model=ArchiveListOut,
    dependencies=[Depends(require_scope(*READ_SCOPES))],
)
async def preview_archive_list(
    path: str,
    no_wake: bool = Query(False),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Zero-extract listing of a .zip, .tar, .tar.gz, or .tgz archive (capped at 500 entries)."""
    return await asyncio.to_thread(_list_archive_entries, path, no_wake, principal)
