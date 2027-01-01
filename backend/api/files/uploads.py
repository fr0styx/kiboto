"""Single-file downloads, the phone's share sheet and uploads (whole and chunked).

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import hashlib
import mimetypes
import os
import secrets
import shutil
import stat
import time
from typing import Any

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend import owned, places
from backend.api.files.common import _contained, _observe, _safe_fs_target, _user_file_headers, record_activity
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.fsutil import move_to_free_name, new_file, new_folders, resolve_within
from backend.ignored_errors import ignored
from backend.services import malware_scan, photo_folders, photo_settings, recycle_bin, remote_guard, upload_sessions
from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access
from backend.state import add_event, event_text

router = APIRouter()


# HEAD: the same checks and headers, no body (FileResponse sends none for HEAD; PK-4)
@router.head(
    "/fs/download",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
    include_in_schema=False,
)
@router.get("/fs/download", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))])
def fs_download(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.api.files.media_player import check_rating
    from backend.services.standby_paths import guard_bin_read

    guard_bin_read(path)
    check_user_path_access(path, principal)
    check_rating(path, principal)  # a video over the person's age limit (Videos P2)
    remote_guard.require_reachable(path)  # a cloud that stopped answering never hangs the page (ADR 0021)
    target = _contained(path, must_exist=True)
    if os.path.isdir(target):
        raise HTTPException(status_code=400, detail="Cannot download a directory")
    return FileResponse(
        target, filename=os.path.basename(target), headers=_user_file_headers(mimetypes.guess_type(target)[0])
    )


PHONE_UPLOADS = photo_settings.PHONE_UPLOADS


def _inbox_dir(principal: AuthenticatedPrincipal) -> str:
    """Where files shared from a phone land (M1, F19): <home>/Phone uploads, the folder the web
    uploader sends a phone's photos to (ADR 0023). It was <home>/Inbox; files already there stay."""
    from backend.users_db import get_user_by_username

    rec = get_user_by_username(principal.username) or {}
    home = rec.get("home_directory") or os.path.join(places.homes_root(), principal.username)
    inbox = os.path.join(home, PHONE_UPLOADS)
    canonical = resolve_within(inbox, ALLOWED_BROWSE_ROOTS)
    if canonical is None:
        raise HTTPException(status_code=400, detail="Your home folder is outside the allowed folders")
    return canonical


@router.get("/fs/inbox", dependencies=[Depends(require_scope("shares:user_write", "storage:write", "storage:admin"))])
def fs_inbox(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    return {"path": _inbox_dir(principal)}


@router.post("/fs/inbox", dependencies=[Depends(require_scope("shares:user_write", "storage:write", "storage:admin"))])
async def fs_inbox_upload(
    request: Request, filename: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Saves one shared file, sent whole, into the person's Phone uploads under a name that doesn't
    overwrite anything (M1). The share sheet now sends files in pieces through the upload sessions;
    this stays for an older installed app."""
    inbox = _inbox_dir(principal)
    await asyncio.to_thread(check_user_path_access, inbox, principal, write=True)
    name = os.path.basename(str(filename or "").replace("\\", "/")).strip() or "shared-file"
    if name in (".", "..") or name.startswith("."):
        name = f"shared{name}"
    await asyncio.to_thread(owned.make_dirs, inbox)
    target = os.path.join(inbox, name)
    hold = secrets.token_hex(8)
    # the person's quota and the free-space floor, as every other upload (FM-16)
    allowed = await asyncio.to_thread(_hold_whole, principal, inbox, name, request, hold)
    staging = os.path.join(inbox, f".kiboto_tmp_{hold}")
    try:
        written = 0
        async with aiofiles.open(staging, "wb", opener=new_file) as f_out:
            async for chunk in request.stream():
                if chunk:
                    written += len(chunk)
                    if allowed is not None and written > allowed:
                        raise ApiError(507, "This upload would go over your space.", error="over_quota")
                    await f_out.write(chunk)
        landed = await asyncio.to_thread(move_to_free_name, staging, inbox, name)
        if landed is None:
            raise HTTPException(status_code=409, detail="Too many files with that name in Phone uploads.")
        target = landed
        owned.like_folder(target)
    finally:
        _release(principal, hold)
        if os.path.exists(staging):
            os.remove(staging)
    await asyncio.to_thread(_observe, "write", target, principal)
    await asyncio.to_thread(record_activity, "upload", target, principal, detail="to Phone uploads")
    malware_scan.queue_scan(target, "inbox", getattr(principal, "username", "") or "")  # NFEAT-11
    name = os.path.basename(target)
    return {"status": "ok", "path": target, "name": os.path.basename(target)}


def _hold_whole(principal: AuthenticatedPrincipal, folder: str, name: str, request: Request, hold: str) -> int | None:
    """For a file sent whole: its declared size held against the person's quota (released with
    _release) and checked against the free-space floor; how many bytes it may still write."""
    from backend.services.user_spaces import QuotaExceeded, check_upload, release_upload

    declared = int(request.headers.get("content-length") or 0)
    try:
        allowed = check_upload(principal.username, os.path.join(folder, name), declared, key=hold)
    except QuotaExceeded as e:
        raise ApiError(507, str(e), error="over_quota") from None
    try:
        _room_for(folder, declared)
    except ApiError:
        release_upload(principal.username, hold)
        raise
    return allowed


def _release(principal: AuthenticatedPrincipal, hold: str) -> None:
    from backend.services.user_spaces import release_upload

    release_upload(principal.username, hold)


# An upload onto a name that is taken (SET-05). It used to replace the file with no question and
# no copy in the Recycle Bin. "keep_both" saves it as "name (2)"; it is what a caller gets who
# says nothing. "ask" answers 409 "name_taken" before any byte is stored, so a page can ask the
# person. "replace" puts the old file in the Recycle Bin first.
ON_CONFLICT = ("keep_both", "ask", "replace")
NO_BIN_TO_REPLACE = "There is no Recycle Bin on this drive for the file there, so it was not replaced."


def _inside(folder: str, filename: str) -> str:
    """folder/filename, refused when the name would lead out of the folder (CodeQL py/path-injection;
    the routes already keep only a plain file name)."""
    root = os.path.normpath(folder)
    path = os.path.normpath(os.path.join(root, filename))
    if not path.startswith(root.rstrip(os.sep) + os.sep) or os.path.dirname(path) != root:
        raise HTTPException(status_code=400, detail="Invalid filename")
    return path


def _free_name(folder: str, filename: str) -> str:
    """ "name (2).ext", "name (3).ext"...: the first one nothing in the folder has."""
    stem, ext = os.path.splitext(filename)
    n, candidate = 1, filename
    while os.path.lexists(_inside(folder, candidate)):
        n += 1
        candidate = f"{stem} ({n}){ext}"
    return candidate


def _name_taken(filename: str, what: str = "file", target: str = "") -> HTTPException:
    exc = HTTPException(status_code=409, detail=f"A {what} named “{filename}” is already there.")
    exc.error = "name_taken"  # type: ignore[attr-defined]  # read by the error handler
    existing = _existing(target)
    if existing:
        exc.body_extra = {"existing": existing}  # type: ignore[attr-defined]  # the clash dialog's Existing side
    return exc


def _existing(target: str) -> dict[str, Any] | None:
    """What is at `target` now (size, date, folder or not), for the page's question; None when it
    can't be read. It is in the folder being uploaded to, on a drive that is awake for the upload."""
    if not target:
        return None
    try:
        st = os.lstat(target)
    except OSError:
        return None
    return {"size": st.st_size, "mtime": st.st_mtime, "is_dir": stat.S_ISDIR(st.st_mode)}


def _landing_name(folder: str, filename: str, on_conflict: str) -> str:
    """The name an upload will have in `folder`, before any byte of it is stored."""
    if on_conflict not in ON_CONFLICT:
        raise HTTPException(status_code=400, detail="on_conflict is keep_both, ask or replace.")
    target = _inside(folder, filename)
    if not os.path.lexists(target):
        return filename
    if on_conflict == "ask":
        raise _name_taken(filename, target=target)
    if on_conflict == "replace":
        if os.path.isdir(target) and not os.path.islink(target):
            raise _name_taken(filename, "folder", target)  # a file never replaces a folder
        return filename
    return _free_name(folder, filename)


def _land(staged: str, folder: str, filename: str, on_conflict: str, principal: Any) -> str:
    """Puts the finished upload in its place and returns its path. With "replace" the file that
    is there goes to the Recycle Bin first, where the disk has one; with "keep_both" a name taken
    while the bytes came in gets the next free one."""
    target = os.path.join(folder, filename)
    if on_conflict != "replace":
        # a name taken while the bytes came in, or by an upload of the same name finishing now
        landed = move_to_free_name(staged, folder, filename)
        if landed is None:
            raise _name_taken(filename)
        target = landed
    else:
        if os.path.lexists(target) and not os.path.islink(target):
            # a rename into a bin on the file's own disk, or no replace at all: never gone for good (A11-REL-8)
            if not recycle_bin.bin_by_rename(target, target):
                exc = HTTPException(status_code=409, detail=NO_BIN_TO_REPLACE)
                exc.error = "no_bin"  # type: ignore[attr-defined]  # read by the error handler
                raise exc
            record_activity("delete", target, principal, detail="to the Recycle Bin, replaced by an upload")
        os.replace(staged, target)
    owned.like_folder(target)  # the folder's people can change it over the network too
    return target


@router.post(
    "/fs/upload",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
async def fs_upload(
    request: Request,
    path: str,
    filename: str,
    on_conflict: str = "keep_both",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    await asyncio.to_thread(check_user_path_access, path, principal, write=True)
    target_unresolved, _, _ = _safe_fs_target(path)
    target_canonical = resolve_within(target_unresolved, ALLOWED_BROWSE_ROOTS)
    if target_canonical is None or not os.path.isdir(target_canonical):
        raise HTTPException(status_code=400, detail="Target path is not a valid directory within allowed folders")

    # Secure filename against traversal
    filename = os.path.basename(filename)
    if not filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")

    file_path = os.path.join(target_canonical, filename)
    await asyncio.to_thread(check_user_path_access, file_path, principal, write=True)
    if os.path.islink(file_path) and resolve_within(file_path, ALLOWED_BROWSE_ROOTS) is None:
        raise HTTPException(status_code=403, detail="Destination symlink points outside allowed folders")
    landing = _landing_name(target_canonical, filename, on_conflict)  # 409 "name_taken" comes before the bytes
    file_path = os.path.join(target_canonical, landing)

    # Personal space quota (Batch 6): refuse up front when the size is known, stop when it isn't
    from backend.services.user_spaces import QuotaExceeded, check_upload, release_upload

    declared = int(request.headers.get("content-length") or 0)
    hold = secrets.token_hex(8)  # the declared size is held against the quota until it lands
    try:
        allowed = check_upload(principal.username, file_path, declared, key=hold)
    except QuotaExceeded as e:
        raise ApiError(507, str(e), error="over_quota") from None
    try:
        await asyncio.to_thread(_room_for, target_canonical, declared)  # the free-space floor (FM-16)
    except ApiError:
        release_upload(principal.username, hold)
        raise

    staging_file = os.path.join(target_canonical, f".kiboto_tmp_{hold}_{filename}")
    try:
        written = 0
        async with aiofiles.open(staging_file, "wb", opener=new_file) as f_out:
            async for chunk in request.stream():
                if chunk:
                    written += len(chunk)
                    if allowed is not None and written > allowed:
                        raise QuotaExceeded(0, 0, written)
                    await f_out.write(chunk)

        file_path = await asyncio.to_thread(_land, staging_file, target_canonical, landing, on_conflict, principal)
        await asyncio.to_thread(record_activity, "upload", file_path, principal)
        malware_scan.queue_scan(file_path, "upload", getattr(principal, "username", "") or "")  # NFEAT-11
        name = os.path.basename(file_path)
        return {
            "status": "ok",
            "message": "File uploaded",
            "name": name,
            "path": file_path,
            "renamed": name != filename,
        }
    except QuotaExceeded:
        if os.path.exists(staging_file):
            os.remove(staging_file)
        raise ApiError(507, "This upload would go over your space.", error="over_quota") from None
    except HTTPException:  # said already (a name taken, no bin for Replace): the bytes go, the answer stays
        _remove_quietly(staging_file, "backend.api.fs.fs_upload")
        raise
    except Exception as e:
        if os.path.exists(staging_file):
            try:
                os.remove(staging_file)
            except Exception:
                ignored("backend.api.fs.fs_upload")
        logger.error(f"[FS] Upload failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to upload file") from e
    finally:
        release_upload(principal.username, hold)


UPLOAD_CHUNK_SIZE = 16 * 1024 * 1024
FINGERPRINT_SPAN = 1024 * 1024  # the page reads the first and the last MiB of a file to know it again


class ChunkChanged(Exception):
    """A stored piece is not the piece recorded when it arrived."""

    def __init__(self, idx: int):
        super().__init__(f"chunk {idx} changed")
        self.idx = idx


def _assemble(chunks: list[str], out_path: str, want: dict[int, str] | None = None) -> str:
    """Joins the chunk files into out_path in order and returns the SHA-256 of the whole. With
    `want` (piece number -> SHA-256 recorded when it arrived) each piece is checked on the way."""
    sha256 = hashlib.sha256()
    with open(out_path, "wb", opener=new_file) as f_out:
        for idx, chunk_file in enumerate(chunks):
            if not os.path.exists(chunk_file):
                raise HTTPException(status_code=400, detail=f"Chunk file {idx} missing on disk")
            piece = hashlib.sha256()
            with open(chunk_file, "rb") as f_in:
                while b := f_in.read(1024 * 1024):
                    sha256.update(b)
                    piece.update(b)
                    f_out.write(b)
            if want is not None and want.get(idx) != piece.hexdigest():
                raise ChunkChanged(idx)
    return sha256.hexdigest()


# An unfinished upload waits 72 hours after its last piece (ADR 0023; it was 24 hours from its start)
UPLOAD_SESSION_TTL = upload_sessions.TTL_S


UPLOAD_FREE_FLOOR = 1024**3  # an upload never fills the pool to the last gigabyte (SEC-7)
WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin")


class UploadInitRequest(BaseModel):
    # the File Explorer sends destination_dir; scripts send path
    path: str | None = None
    destination_dir: str | None = None
    filename: str
    total_size: int = Field(ge=0)
    total_chunks: int | None = Field(default=None, ge=1, le=1_000_000)
    chunk_size: int | None = Field(default=None, ge=1)
    on_conflict: str = "keep_both"  # keep_both, ask or replace: see ON_CONFLICT
    # ADR 0023: the page's fingerprint of the file (file_fingerprint), so a file already there is
    # skipped and a re-picked file finds its upload again; when the file was last changed (ms)
    fingerprint: str | None = Field(default=None, max_length=80)
    last_modified: float | None = Field(default=None, ge=0, le=4e12)
    sort_by_date: bool = False  # into <folder>/<year>/<month>/ by the date it was taken


class UploadCompleteRequest(BaseModel):
    upload_id: str
    expected_sha256: str | None = None


class UploadFindRequest(BaseModel):
    dir: str = Field(min_length=1, max_length=4096)
    filename: str = Field(min_length=1, max_length=1024)
    size: int = Field(ge=0)
    last_modified: float | None = None
    fingerprint: str = Field(min_length=8, max_length=80)


def file_fingerprint(path: str) -> str:
    """What the page computes for a file: SHA-256 of "<size>:", the first MiB and the last MiB."""
    size = os.path.getsize(path)
    h = hashlib.sha256(f"{size}:".encode())
    with open(path, "rb") as f:
        h.update(f.read(FINGERPRINT_SPAN))
        if size > FINGERPRINT_SPAN:
            f.seek(max(FINGERPRINT_SPAN, size - FINGERPRINT_SPAN))
            h.update(f.read(FINGERPRINT_SPAN))
    return "f1:" + h.hexdigest()


def _already_there(folder: str, filename: str, size: int, fingerprint: str | None) -> str | None:
    """The file in `folder` that is this upload already (same name, size and fingerprint)."""
    if not fingerprint:
        return None
    target = _inside(folder, filename)
    try:
        if os.path.isfile(target) and not os.path.islink(target) and os.path.getsize(target) == size:
            return target if file_fingerprint(target) == fingerprint else None
    except OSError:
        return None
    return None


def _plain_name(name: str) -> str:
    filename = os.path.basename(str(name or ""))
    if not filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    return filename


def _writable_folder(dest: str, principal: AuthenticatedPrincipal) -> str:
    check_user_path_access(dest, principal, write=True)
    target_unresolved, _, _ = _safe_fs_target(dest)
    target_canonical = resolve_within(target_unresolved, ALLOWED_BROWSE_ROOTS)
    if target_canonical is None or not os.path.isdir(target_canonical):
        raise HTTPException(status_code=400, detail="Target path is not a valid directory within allowed folders")
    return target_canonical


def _chunk_plan(req: UploadInitRequest) -> tuple[int, int]:
    """(pieces, size of every piece but the last). Phones send 4 MB pieces, other pages 16 MB."""
    size = int(req.total_size)
    fewest = max(1, -(-size // UPLOAD_CHUNK_SIZE))
    total = int(req.total_chunks or fewest)
    if not fewest <= total <= max(1, size):
        raise HTTPException(status_code=400, detail="The chunk count doesn't match the file size")
    piece = int(req.chunk_size or 0)
    if not (0 < piece <= UPLOAD_CHUNK_SIZE and max(1, -(-size // piece)) == total):
        piece = UPLOAD_CHUNK_SIZE if total == fewest else max(1, -(-size // total))  # as before when unsaid
    return total, piece


def _hidden_names(folder: str) -> bool:
    """A destination inside an open encrypted folder: its file names are not written outside it."""
    from backend.encrypted_places import inside_encrypted

    return inside_encrypted(folder)


def _per_person_limits(owner: str, size: int) -> None:
    """At most MAX_OPEN unfinished uploads per person, holding at most MAX_STAGED together. The
    byte cap is on uploads side by side: a file larger than it alone, with none of the person's
    others unfinished, is held only by the quota and the free-space rule (_hold_quota), as every
    other write is; one file over 20 GB could otherwise never be uploaded."""
    n, staged = upload_sessions.open_for(owner)
    if n >= upload_sessions.MAX_OPEN:
        raise ApiError(
            429, "You have 20 uploads that haven't finished. Let them finish or cancel some.", error="too_many_uploads"
        )
    if n and staged + size > upload_sessions.MAX_STAGED:
        raise ApiError(
            507,
            "Your unfinished uploads and this file come to more than 20 GB. Let them finish or cancel some.",
            error="too_much_staged",
        )


def _largest_file(size: int) -> None:
    """Files' household setting "Largest single file" (filescv-c): a file over it is refused before
    any piece is sent. Unset, an upload has no limit of its own, as before."""
    from backend.services import files_settings

    cap = files_settings.upload_cap_bytes()
    if cap is not None and size > cap:
        raise ApiError(
            413,
            f"This file is larger than {cap // 1024**3} GB, the largest an upload may be here.",
            error="file_too_large",
        )


_holds_back = [False]


def _restore_holds() -> None:
    """After a restart, uploads still going on hold their size against the quota again (once)."""
    if _holds_back[0]:
        return
    _holds_back[0] = True
    from backend.services.user_spaces import keep_hold

    for owner, upload_id, size in upload_sessions.all_open():
        keep_hold(owner, upload_id, size)


def _hold_quota(principal: AuthenticatedPrincipal, folder: str, filename: str, size: int, upload_id: str) -> None:
    from backend.services.user_spaces import QuotaExceeded, check_upload, release_upload

    try:  # held against the quota until the upload is finished, cancelled or expires
        check_upload(principal.username, os.path.join(folder, filename), size, key=upload_id)
    except QuotaExceeded as e:
        raise ApiError(507, str(e), error="over_quota") from None
    try:
        _room_for(folder, 2 * size)  # its pieces, then the file they are joined into (FM-10)
    except ApiError:
        release_upload(principal.username, upload_id)
        raise


def _room_for(folder: str, need: int) -> None:
    """507 unless `need` more bytes fit in the folder with UPLOAD_FREE_FLOOR left over. A chunked
    upload needs its size twice: the pieces stay until the file joined from them is complete."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return
    if free - need < UPLOAD_FREE_FLOOR:
        raise ApiError(
            507,
            "Not enough free space for this file: 1 GB of the pool always stays free.",
            error="disk_full",
        )


def room_for(folder: str, need: int) -> None:
    """_room_for for other writers that fill a folder as an upload does (a restored earlier version)."""
    _room_for(folder, need)


def _open_session(req: UploadInitRequest, principal: AuthenticatedPrincipal, folder: str, filename: str) -> dict:
    """Makes the staging folder, notes it and keeps the session; returns the session."""
    from backend.services import upload_staging

    total_chunks, piece = _chunk_plan(req)
    upload_id = secrets.token_hex(16)
    _hold_quota(principal, folder, filename, int(req.total_size or 0), upload_id)
    hidden = _hidden_names(folder)
    stem = upload_id if hidden else f"{upload_id}_{filename}"
    staging_dir = os.path.join(folder, f".kiboto_staging_{stem}")
    temp_name = os.path.join(folder, f".kiboto_tmp_{stem}")
    new_folders(staging_dir)
    # noted in the data folder, so what a cancelled or expired upload leaves is swept (NARC-9)
    upload_staging.note(upload_id, [staging_dir, temp_name])
    on_conflict = req.on_conflict
    if req.sort_by_date and on_conflict == "ask":
        on_conflict = "keep_both"  # its folder is known only at the end: two photos of one name both stay
    session = {
        "upload_id": upload_id,
        "owner": principal.username,
        "dest_dir": folder,
        "dest_asked": os.path.normpath(req.path or req.destination_dir or folder),
        "filename": filename,
        "hidden_name": hidden,
        "total_size": int(req.total_size),
        "chunk_size": piece,
        "total_chunks": total_chunks,
        "on_conflict": on_conflict,
        "fingerprint": req.fingerprint or "",
        "last_modified": req.last_modified,
        "sort_by_date": req.sort_by_date,
        "staging_dir": staging_dir,
        "temp_path": temp_name,
    }
    upload_sessions.create(session)
    return session


@router.post("/fs/upload/init", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
async def fs_upload_init(
    req: UploadInitRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Starts a chunked upload. A file that is there already (same name, size and fingerprint)
    is answered "already_there" and not sent again; a name that is taken with "ask" is answered
    409 "name_taken" before any piece is sent."""
    dest = req.path or req.destination_dir or ""
    if not dest:
        raise HTTPException(status_code=400, detail="Choose a folder to upload to")
    _chunk_plan(req)
    await _expire_uploads()
    await asyncio.to_thread(_restore_holds)
    folder = await asyncio.to_thread(_writable_folder, dest, principal)
    filename = _plain_name(req.filename)
    found = await asyncio.to_thread(_already_there, folder, filename, int(req.total_size), req.fingerprint)
    if found:
        return {"status": "already_there", "path": found, "name": os.path.basename(found)}
    if not req.sort_by_date:
        _landing_name(folder, filename, req.on_conflict)  # 409 "name_taken" before any chunk is sent
    await asyncio.to_thread(_largest_file, int(req.total_size))
    await asyncio.to_thread(_per_person_limits, principal.username, int(req.total_size))
    s = await asyncio.to_thread(_open_session, req, principal, folder, filename)
    return {
        "status": "ok",
        "upload_id": s["upload_id"],
        "chunk_size": s["chunk_size"],
        "total_chunks": s["total_chunks"],
        "expires_at": time.time() + upload_sessions.ttl_s(),
    }


def _asleep(folder: str) -> bool:
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(folder))
    except (ImportError, OSError, ValueError):
        return False


def _end_session(s: dict[str, Any], mind_sleep: bool = False) -> None:
    """Forgets an upload, lets go of its quota hold and removes its pieces. With `mind_sleep` (an
    upload that expired) pieces on a sleeping disk stay noted for the hourly sweep instead."""
    from backend.services import upload_staging
    from backend.services.user_spaces import release_upload

    upload_sessions.drop(s["upload_id"])
    release_upload(str(s.get("created_by") or ""), s["upload_id"])
    if mind_sleep and _asleep(s["target_dir"]):
        return
    shutil.rmtree(s.get("staging_dir") or "", True)
    temp = s.get("temp_path") or ""
    if temp and os.path.lexists(temp):
        os.remove(temp)
    upload_staging.forget(s["upload_id"])


async def _expire_uploads() -> None:
    """Uploads that heard nothing for UPLOAD_SESSION_TTL are removed with their pieces (SEC-7)."""
    for s in await asyncio.to_thread(upload_sessions.expired):
        try:
            await asyncio.to_thread(_end_session, s, True)
        except OSError as e:
            logger.warning("[FS] Could not remove the expired upload %s: %s", s["upload_id"], e)


def _own_session(upload_id: str, principal: AuthenticatedPrincipal, admin_too: bool = True, with_name: bool = False):
    _restore_holds()
    s = upload_sessions.get(upload_id, with_name=with_name)
    if not s:
        raise HTTPException(status_code=404, detail="Upload session not found or expired")
    if s["created_by"] != (principal.username or "").lower():
        if not admin_too:  # someone else's upload is not there for them
            raise HTTPException(status_code=404, detail="Upload session not found or expired")
        if not principal.has_scope("storage:admin"):
            raise HTTPException(status_code=403, detail="Not authorized to write to this upload")
    return s


def _arrived(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "upload_id": s["upload_id"],
        "received": sorted(s["chunks_received"]),
        "bytes": sum(s["chunk_bytes"].values()),
        "total_chunks": s["total_chunks"],
        "chunk_size": s["chunk_size"],
        "total_size": s["total_size"],
        "expires_at": s["expires_at"],
    }


@router.post("/fs/upload/find", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def fs_upload_find(req: UploadFindRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's own unfinished upload of a file chosen again (after the page was closed),
    known by its folder, name, size and fingerprint. Reads the upload database only."""
    _restore_holds()
    name = os.path.basename(req.filename.replace("\\", "/"))
    s = upload_sessions.find(principal.username or "", [os.path.normpath(req.dir)], name, req.size, req.fingerprint)
    if not s:
        return {"upload_id": None}
    # A reselected file must not silently inherit an earlier Replace or sorting choice.
    return {**_arrived(s), "on_conflict": s["on_conflict"], "sort_by_date": s["sort_by_date"]}


@router.get("/fs/upload/{upload_id}", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def fs_upload_status(upload_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Which pieces of the upload arrived, from the upload database only: asking never wakes the
    destination's disk."""
    return _arrived(_own_session(upload_id, principal, admin_too=False))


@router.delete("/fs/upload/{upload_id}", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
async def fs_upload_cancel(upload_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Cancels an upload: its pieces are removed and its quota hold is let go."""
    s = await asyncio.to_thread(_own_session, upload_id, principal)
    await asyncio.to_thread(_end_session, s)
    return {"status": "ok", "cancelled": upload_id}


async def _receive_piece(request: Request, chunk_path: str, allowed: int) -> tuple[int, str]:
    """Writes the piece beside its place and returns (bytes, SHA-256); a piece larger than
    `allowed` is refused. Each request writes its own part file, so the same piece sent twice at
    once (a second tab, a retry a proxy still feeds) can't mix the two into one file."""
    part = f"{chunk_path}.{secrets.token_hex(6)}.part"
    digest = hashlib.sha256()
    written = 0
    async with aiofiles.open(part, "wb", opener=new_file) as f_out:
        async for content in request.stream():
            if content:
                written += len(content)
                if written > allowed:
                    break
                digest.update(content)
                await f_out.write(content)
    if written > allowed:
        await asyncio.to_thread(os.remove, part)
        raise HTTPException(status_code=413, detail="This upload is larger than the size it announced.")
    want = (request.headers.get("x-chunk-sha256") or "").strip().lower()
    if want and want != digest.hexdigest():
        await asyncio.to_thread(os.remove, part)
        raise ApiError(422, "This piece arrived damaged. Send it again.", error="chunk_checksum")
    os.replace(part, chunk_path)  # a piece sent again replaces the one before
    return written, digest.hexdigest()


@router.post("/fs/upload/chunk", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
async def fs_upload_chunk(
    request: Request,
    upload_id: str,
    chunk_index: int,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """One piece. With X-Chunk-SHA256 a piece that arrived damaged is refused (422
    "chunk_checksum") so the page sends it again."""
    upload_info = await asyncio.to_thread(_own_session, upload_id, principal)
    staging_dir = upload_info["staging_dir"]
    if not os.path.isdir(staging_dir):
        raise HTTPException(status_code=404, detail="Staging directory missing for upload session")
    if not 0 <= chunk_index < int(upload_info["total_chunks"]):
        raise HTTPException(status_code=400, detail="Chunk number out of range")

    # This chunk may not exceed the chunk size, nor all chunks together the declared size (SEC-7)
    others = sum(b for i, b in upload_info["chunk_bytes"].items() if i != chunk_index)
    allowed = min(UPLOAD_CHUNK_SIZE, int(upload_info["total_size"]) - others)
    chunk_path = os.path.join(staging_dir, f"chunk_{chunk_index:06d}")
    # what is still to come, and the joined copy at the end, must fit (FM-10)
    total = int(upload_info["total_size"])
    await asyncio.to_thread(_room_for, staging_dir, total - others + total)
    written, sha = await _receive_piece(request, chunk_path, allowed)
    await asyncio.to_thread(upload_sessions.add_chunk, upload_id, chunk_index, written, sha)
    return {"status": "ok", "chunk_index": chunk_index, "sha256": sha}


def _dated_folder(folder: str, assembled: str, filename: str, last_modified: float | None) -> str:
    """<folder>/<year>/<month> by when the photo was taken (its EXIF), else when the file was
    last changed on the phone, else now; the way photo_import files them."""
    from backend.services import photo_import, thumbs

    when = None
    if thumbs.kind(filename) == "image":
        with open(assembled, "rb") as f:
            when = photo_import.exif_taken(f.read(256 * 1024))
    if when is None and last_modified:
        when = float(last_modified) / 1000.0
    local = time.localtime(time.time() if when is None else when)
    dated = os.path.join(folder, f"{local.tm_year:04d}", f"{local.tm_mon:02d}")
    owned.make_dirs(dated)
    return dated


def _check_complete(info: dict[str, Any]) -> None:
    total_chunks = int(info["total_chunks"])
    received = info["chunks_received"]
    if len(received) < total_chunks:
        missing = set(range(total_chunks)) - received
        raise HTTPException(status_code=400, detail=f"Upload incomplete. Missing {len(missing)} chunks")
    if sum(info.get("chunk_bytes", {}).values()) != int(info["total_size"]):
        raise HTTPException(status_code=400, detail="The uploaded size doesn't match the announced size")
    if not info.get("filename"):
        raise HTTPException(status_code=404, detail="Upload session not found or expired")


def _remove_quietly(path: str, where: str) -> None:
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            ignored(where)


# The phone's share sheet says so on its last request (X-Kiboto-Source: share): its files are
# scanned under "files shared from a phone" as they were when it posted them to /fs/inbox.
SHARE_SOURCE = "share"


def _scan_kind(request: Request) -> str:
    return "inbox" if request.headers.get("x-kiboto-source", "").strip().lower() == SHARE_SOURCE else "upload"


@router.post("/fs/upload/complete", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
async def fs_upload_complete(
    req: UploadCompleteRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    upload_info = await asyncio.to_thread(_own_session, req.upload_id, principal, True, True)
    _check_complete(upload_info)
    staging_dir = upload_info["staging_dir"]
    target_dir = upload_info["target_dir"]
    filename = str(upload_info["filename"])
    total_chunks = int(upload_info["total_chunks"])

    final_target = os.path.join(target_dir, filename)
    await asyncio.to_thread(check_user_path_access, final_target, principal, write=True)
    temp_assembly = upload_info["temp_path"]
    await asyncio.to_thread(_room_for, staging_dir, int(upload_info["total_size"]))  # the joined copy (FM-10)

    try:
        # joining and hashing every byte happens in a thread, not on the event loop (NPERF-3)
        chunks = [os.path.join(staging_dir, f"chunk_{idx:06d}") for idx in range(total_chunks)]
        try:
            computed_hash = await asyncio.to_thread(_assemble, chunks, temp_assembly, upload_info["chunk_sha256"])
        except ChunkChanged as e:
            _remove_quietly(temp_assembly, "backend.api.fs.fs_upload_complete")
            await asyncio.to_thread(upload_sessions.forget_chunk, req.upload_id, e.idx)
            raise ApiError(
                409, "A piece of this upload changed after it arrived. Send it again.", error="chunk_changed"
            ) from None
        if req.expected_sha256 and req.expected_sha256.lower().strip() != computed_hash.lower():
            _remove_quietly(temp_assembly, "backend.api.fs.fs_upload_complete")
            raise HTTPException(
                status_code=400,
                detail=f"SHA-256 integrity mismatch: expected {req.expected_sha256}, computed {computed_hash}",
            )
        if upload_info.get("sort_by_date"):
            target_dir = await asyncio.to_thread(
                _dated_folder, target_dir, temp_assembly, filename, upload_info.get("last_modified")
            )
        final_target = await asyncio.to_thread(
            _land, temp_assembly, target_dir, filename, upload_info.get("on_conflict", "keep_both"), principal
        )
        await asyncio.to_thread(_end_session, upload_info)  # it is on disk now: pieces and hold go

        final_size = os.path.getsize(final_target)
        await asyncio.to_thread(record_activity, "upload", final_target, principal)
        malware_scan.queue_scan(final_target, _scan_kind(request), getattr(principal, "username", "") or "")  # NFEAT-11
        name = os.path.basename(final_target)
        return {
            "status": "ok",
            "filename": name,
            "name": name,
            "path": final_target,
            "renamed": name != filename,
            "size_bytes": final_size,
            "sha256": computed_hash,
        }
    except (HTTPException, ApiError):
        raise
    except Exception as e:
        _remove_quietly(temp_assembly, "backend.api.fs.fs_upload_complete")
        logger.error(f"[FS] Chunked assembly failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to assemble uploaded chunks: {e}") from e


@router.get("/fs/phone-uploads", dependencies=[Depends(require_scope(*WRITE_SCOPES))])
def fs_phone_uploads(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's own "Phone uploads" folder in their home, made on first use: where photos
    chosen on a phone go unless the person picks another folder (ADR 0023)."""
    folder = _inbox_dir(principal)
    check_user_path_access(folder, principal, write=True)
    owned.make_dirs(folder)
    photo_folders.auto_add(folder)  # once, when the household has photo folders added by themselves
    return {"path": folder, "name": PHONE_UPLOADS}
