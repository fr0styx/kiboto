"""Bounded UTF-8 text and config editor API for Files (Wave 1: Editor app).

Reads and atomically saves UTF-8 text files up to MAX_EDITOR_BYTES inside allowed browse roots,
enforcing per-user share/folder access, symlink rejection, remote-mount guards, optimistic-lock
ETag conflict checks, and Kiboto OS ownership preservation (owned.like_before).
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import os
import secrets
import stat
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import owned
from backend.api.files.common import changed, contained, parent_of, record_activity
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.fsutil import child_path, resolve_within
from backend.logging_config import one_line
from backend.services import remote_guard
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    refuse_encrypted_mount,
    refuse_private_inside,
    refuse_system_folder,
)

router = APIRouter(tags=["Editor"])

READ_SCOPES = ("shares:read", "storage:read", "system:view")
WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin")
READ = Depends(require_scope(*READ_SCOPES))
WRITE = Depends(require_scope(*WRITE_SCOPES))

MAX_EDITOR_BYTES = 2 * 1024 * 1024  # 2 MiB ceiling for browser text editing

_EXT_LANGUAGE: dict[str, str] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".mdx": "markdown",
    ".txt": "plaintext",
    ".text": "plaintext",
    ".log": "log",
    ".json": "json",
    ".jsonc": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".ini": "ini",
    ".cfg": "ini",
    ".conf": "ini",
    ".env": "ini",
    ".properties": "ini",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".fish": "shell",
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".tsx": "typescript",
    ".css": "css",
    ".scss": "css",
    ".html": "html",
    ".htm": "html",
    ".xml": "xml",
    ".svg": "xml",
    ".sql": "sql",
    ".csv": "csv",
    ".tsv": "csv",
    ".dockerfile": "dockerfile",
    ".service": "ini",
    ".timer": "ini",
    ".socket": "ini",
    ".mount": "ini",
    ".caddyfile": "ini",
}

_NAME_LANGUAGE: dict[str, str] = {
    "dockerfile": "dockerfile",
    "makefile": "shell",
    "caddyfile": "ini",
    "compose.yaml": "yaml",
    "compose.yml": "yaml",
    ".env": "ini",
    ".gitignore": "ini",
    ".dockerignore": "ini",
    ".editorconfig": "ini",
}


class EditorReadResponse(BaseModel):
    path: str
    name: str
    content: str
    size: int
    mtime_ns: int
    etag: str
    eol: Literal["lf", "crlf"]
    encoding: str = "utf-8"
    writable: bool
    language: str


class EditorSaveRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    content: str = Field(default="")
    expected_etag: str | None = None
    force: bool = False
    create_only: bool = False
    eol: Literal["lf", "crlf"] | None = None


class EditorSaveResponse(BaseModel):
    status: str = "ok"
    path: str
    name: str
    size: int
    mtime_ns: int
    etag: str
    eol: Literal["lf", "crlf"]
    language: str
    dirs: list[str] = Field(default_factory=list)


def detect_language(name: str) -> str:
    """Maps a filename or extension to an Editor syntax highlighting mode."""
    base = os.path.basename(name or "").lower()
    if base in _NAME_LANGUAGE:
        return _NAME_LANGUAGE[base]
    if base.startswith(".env."):
        return "ini"
    _, ext = os.path.splitext(base)
    return _EXT_LANGUAGE.get(ext, "plaintext")


def _etag_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _safe_read_regular(target: str) -> tuple[bytes, os.stat_result]:
    """Reads a regular non-symlink file up to MAX_EDITOR_BYTES using O_NOFOLLOW | O_NONBLOCK."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(target, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise HTTPException(status_code=403, detail="Symbolic links cannot be edited directly.") from None
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise HTTPException(status_code=403, detail="Permission denied.") from None
        if exc.errno == errno.ENXIO:
            raise ApiError(400, "Only regular files can be opened in Editor.", "not_a_file") from None
        raise HTTPException(status_code=404, detail="Path does not exist.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ApiError(400, "Only regular files can be opened in Editor.", "not_a_file")
        if st.st_size > MAX_EDITOR_BYTES:
            raise ApiError(413, "File is too large to open in Editor (2 MB limit).", "file_too_large")
        chunks: list[bytes] = []
        total = 0
        while True:
            part = os.read(fd, 65536)
            if not part:
                break
            total += len(part)
            if total > MAX_EDITOR_BYTES:
                raise ApiError(413, "File is too large to open in Editor (2 MB limit).", "file_too_large")
            chunks.append(part)
        return b"".join(chunks), st
    finally:
        os.close(fd)


def _decode_text(raw: bytes) -> tuple[str, Literal["lf", "crlf"]]:
    if b"\x00" in raw:
        raise ApiError(415, "Binary files cannot be opened in Editor.", "binary_file")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ApiError(415, "File is not valid UTF-8 text.", "binary_file") from None
    eol: Literal["lf", "crlf"] = "crlf" if "\r\n" in text else "lf"
    return text.replace("\r\n", "\n"), eol


def _encode_text(content: str, eol: Literal["lf", "crlf"]) -> bytes:
    normalized = content.replace("\r\n", "\n")
    if eol == "crlf":
        normalized = normalized.replace("\n", "\r\n")
    raw = normalized.encode("utf-8")
    if len(raw) > MAX_EDITOR_BYTES:
        raise ApiError(413, "File exceeds the 2 MB Editor limit.", "file_too_large")
    return raw


def _can_write(path: str, parent: str, target: str, principal: AuthenticatedPrincipal) -> bool:
    if not principal.has_any_scope(*WRITE_SCOPES):
        return False
    try:
        check_user_path_access(path, principal, write=True)
        refuse_encrypted_mount(target)
        refuse_system_folder(target)
    except StarletteHTTPException:
        return False
    return os.access(parent, os.W_OK | os.X_OK) and os.access(target, os.W_OK)


def _resolve_parent_and_child(raw_path: str, principal: AuthenticatedPrincipal, *, write: bool) -> tuple[str, str, str]:
    cleaned = str(raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        raise HTTPException(status_code=400, detail="Invalid path.")
    remote_guard.require_reachable(cleaned)
    norm = os.path.normpath(cleaned)
    parent_req = os.path.dirname(norm)
    name = os.path.basename(norm)
    if not name or not parent_req or name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid file name.")
    check_user_path_access(parent_req, principal, write=write)
    check_user_path_access(norm, principal, write=write)
    refuse_private_inside(norm, principal)
    parent = contained(parent_req, must_exist=True)
    if not os.path.isdir(parent):
        raise HTTPException(status_code=400, detail="Parent path is not a folder.")
    try:
        target = child_path(parent, name)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid file name.") from None
    if os.path.islink(target):
        raise HTTPException(status_code=403, detail="Symbolic links cannot be edited directly.")
    canonical = resolve_within(target, ALLOWED_BROWSE_ROOTS)
    if canonical is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    if write:
        refuse_encrypted_mount(canonical)
        refuse_system_folder(canonical)
    return parent, canonical, name


def _read_sync(path: str, principal: AuthenticatedPrincipal) -> EditorReadResponse:
    parent, target, name = _resolve_parent_and_child(path, principal, write=False)
    raw, st = _safe_read_regular(target)
    text, eol = _decode_text(raw)
    return EditorReadResponse(
        path=target,
        name=name,
        content=text,
        size=len(raw),
        mtime_ns=st.st_mtime_ns,
        etag=_etag_bytes(raw),
        eol=eol,
        writable=_can_write(path, parent, target, principal),
        language=detect_language(name),
    )


def _check_save_conflict(
    target: str, req: EditorSaveRequest
) -> tuple[bool, int, Literal["lf", "crlf"], os.stat_result | None]:
    exists = os.path.exists(target)
    if req.create_only and exists:
        raise ApiError(409, "Destination already exists.", "name_taken")
    if not exists:
        return False, 0o600, req.eol or "lf", None
    cur_raw, cur_st = _safe_read_regular(target)
    cur_etag = _etag_bytes(cur_raw)
    if not req.force and req.expected_etag is not None and req.expected_etag != cur_etag:
        raise ApiError(
            409,
            "File changed on disk since you opened it.",
            "editor_conflict",
            extra={
                "current_etag": cur_etag,
                "current_mtime_ns": cur_st.st_mtime_ns,
                "current_size": len(cur_raw),
            },
        )
    cur_eol: Literal["lf", "crlf"] = "crlf" if b"\r\n" in cur_raw else "lf"
    mode = stat.S_IMODE(cur_st.st_mode) or 0o600
    return True, mode, req.eol or cur_eol, cur_st


def _atomic_write(parent: str, target: str, raw: bytes, mode: int, before_st: os.stat_result | None) -> os.stat_result:
    tmp_name = f".kiboto-ed-{secrets.token_hex(8)}.tmp"
    tmp_raw = child_path(parent, tmp_name)
    tmp_path = resolve_within(tmp_raw, ALLOWED_BROWSE_ROOTS)
    if tmp_path is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, flags, mode)
    try:
        view = memoryview(raw)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    except OSError:
        os.close(fd)
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    os.close(fd)
    try:
        os.replace(tmp_path, target)
    except OSError:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    owned.like_before(target, before_st)
    return os.stat(target)


def _observe_write(path: str, principal: AuthenticatedPrincipal) -> None:
    from backend.auth import CLIENT_IP_CTX
    from backend.services.ransomware_guard import get_guard

    get_guard().observe("write", path, user=getattr(principal, "username", "") or "", ip=CLIENT_IP_CTX.get())


def _save_sync(req: EditorSaveRequest, principal: AuthenticatedPrincipal) -> EditorSaveResponse:
    parent, target, name = _resolve_parent_and_child(req.path, principal, write=True)
    existed, mode, eol, before_st = _check_save_conflict(target, req)
    raw = _encode_text(req.content, eol)
    try:
        st = _atomic_write(parent, target, raw, mode, before_st)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise HTTPException(status_code=403, detail="Permission denied or folder is read-only.") from None
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise HTTPException(status_code=507, detail="Not enough free space to save this file.") from None
        logger.warning("[Editor] Failed to save %s: %s", one_line(name), one_line(exc))
        raise HTTPException(status_code=500, detail="Unable to save file.") from None
    _observe_write(target, principal)
    record_activity("write" if existed else "new_file", target, principal)
    dirs = changed([parent_of(target)], principal)
    return EditorSaveResponse(
        path=target,
        name=name,
        size=len(raw),
        mtime_ns=st.st_mtime_ns,
        etag=_etag_bytes(raw),
        eol=eol,
        language=detect_language(name),
        dirs=dirs,
    )


@router.get("/fs/editor/read", dependencies=[READ], response_model=EditorReadResponse)
async def fs_editor_read(
    path: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> EditorReadResponse:
    """Reads a bounded UTF-8 text file for the built-in Editor app."""
    return await asyncio.to_thread(_read_sync, path, principal)


@router.put("/fs/editor/save", dependencies=[WRITE], response_model=EditorSaveResponse)
async def fs_editor_save(
    req: EditorSaveRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> EditorSaveResponse:
    """Atomically saves a UTF-8 text file with ETag conflict detection."""
    return await asyncio.to_thread(_save_sync, req, principal)
