"""Bounded text and config editor API for Files (Wave 1: Editor app).

Reads and atomically saves text files up to MAX_EDITOR_BYTES inside allowed browse roots,
enforcing per-user share/folder access, symlink rejection, remote-mount guards, optimistic-lock
ETag conflict checks, multi-encoding detection/reopen/save, stateless config validation/formatting,
and Kiboto OS ownership preservation (owned.like_before).
"""

from __future__ import annotations

import asyncio
import configparser
import errno
import hashlib
import json
import os
import re
import secrets
import stat
import tomllib
import xml.etree.ElementTree as ET
from typing import Any, Literal
from xml.parsers import expat

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import owned
from backend.api.files.common import changed, contained, parent_of, record_activity
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.fsutil import child_path, no_link_below, resolve_within
from backend.ignored_errors import ignored
from backend.logging_config import one_line
from backend.services import remote_guard
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    refuse_encrypted_mount,
    refuse_private_inside,
    refuse_system_folder,
)
from backend.services.standby_paths import asleep_by_words, raise_drive_asleep

router = APIRouter(tags=["Editor"])

READ_SCOPES = ("shares:read", "storage:read", "system:view")
WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin")
READ = Depends(require_scope(*READ_SCOPES))
WRITE = Depends(require_scope(*WRITE_SCOPES))

MAX_EDITOR_BYTES = 2 * 1024 * 1024  # 2 MiB ceiling for browser text editing
SEARCH_MAX_FILES = 200
SEARCH_MAX_FILE_BYTES = 256 * 1024  # 256 KiB per-file cap for folder search
SEARCH_MAX_MATCHES = 200
SEARCH_MAX_DEPTH = 4
_SEARCH_SKIP_DIRS: frozenset[str] = frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})
MAX_YAML_ALIASES = 100
MAX_FORMAT_DEPTH = 128
MAX_PARSE_DEPTH = 256

EncodingName = Literal["utf-8", "utf-8-sig", "cp1252", "iso-8859-1", "utf-16-le", "utf-16-be"]
SUPPORTED_ENCODINGS: tuple[EncodingName, ...] = (
    "utf-8",
    "utf-8-sig",
    "cp1252",
    "iso-8859-1",
    "utf-16-le",
    "utf-16-be",
)
_UTF16_ENCODINGS: frozenset[str] = frozenset({"utf-16-le", "utf-16-be"})

CheckLanguage = Literal["json", "jsonc", "yaml", "toml", "xml", "ini", "systemd"]

_TOML_POS_RE = re.compile(r"\(at line (\d+), column (\d+)\)")
_XML_UNSAFE_DECL_RE = re.compile(r"<!\s*(?:ENTITY|DOCTYPE)\b", re.IGNORECASE)

_EXT_LANGUAGE: dict[str, str] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".mdx": "markdown",
    ".txt": "plaintext",
    ".text": "plaintext",
    ".log": "log",
    ".json": "json",
    ".jsonc": "jsonc",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".ini": "ini",
    ".cfg": "ini",
    ".conf": "plaintext",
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
    ".service": "systemd",
    ".timer": "systemd",
    ".socket": "systemd",
    ".mount": "systemd",
    ".caddyfile": "plaintext",
}

_NAME_LANGUAGE: dict[str, str] = {
    "dockerfile": "dockerfile",
    "makefile": "shell",
    "caddyfile": "plaintext",
    "nginx.conf": "plaintext",
    "compose.yaml": "yaml",
    "compose.yml": "yaml",
    ".env": "ini",
    ".gitignore": "plaintext",
    ".dockerignore": "plaintext",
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
    encoding: EncodingName = "utf-8"
    writable: bool
    language: str


class EditorSaveRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    content: str = Field(default="")
    expected_etag: str | None = None
    force: bool = False
    create_only: bool = False
    eol: Literal["lf", "crlf"] | None = None
    encoding: EncodingName | None = None


class EditorSaveResponse(BaseModel):
    status: str = "ok"
    path: str
    name: str
    size: int
    mtime_ns: int
    etag: str
    eol: Literal["lf", "crlf"]
    encoding: EncodingName = "utf-8"
    language: str
    dirs: list[str] = Field(default_factory=list)


class EditorCheckRequest(BaseModel):
    content: str = Field(default="")
    language: CheckLanguage
    format: bool = False
    indent: Literal[2, 4] = 2


class EditorCheckResponse(BaseModel):
    valid: bool
    error: str | None = None
    line: int | None = None
    col: int | None = None
    formatted: str | None = None


class _YamlAliasLimitError(yaml.YAMLError):
    """Raised when a YAML payload exceeds the safe alias expansion ceiling."""


class _YamlDepthLimitError(yaml.YAMLError):
    """Raised when a YAML payload exceeds the safe nesting depth ceiling."""


class _BoundedSafeLoader(yaml.SafeLoader):
    """SafeLoader that caps alias expansions and nesting depth against DoS."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self._alias_count = 0
        self._depth = 0

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            self._alias_count += 1
            if self._alias_count > MAX_YAML_ALIASES:
                raise _YamlAliasLimitError(f"Too many YAML aliases (limit {MAX_YAML_ALIASES}).")
        self._depth += 1
        if self._depth > MAX_PARSE_DEPTH:
            raise _YamlDepthLimitError("Nesting depth exceeds safe limit.")
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1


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


def _offset_to_line_col(text: str, offset: int) -> tuple[int, int]:
    prefix = text[: max(0, offset)]
    line = prefix.count("\n") + 1
    last_nl = prefix.rfind("\n")
    col = len(prefix) - last_nl
    return line, col


def _safe_read_regular(target: str) -> tuple[bytes, os.stat_result]:
    """Reads a regular non-symlink file up to MAX_EDITOR_BYTES using O_NOFOLLOW | O_NONBLOCK."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NONBLOCK", 0)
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


def _decode_with_encoding(raw: bytes, encoding: EncodingName) -> str:
    if encoding not in _UTF16_ENCODINGS and b"\x00" in raw:
        raise ApiError(415, "Binary files cannot be opened in Editor.", "binary_file")
    payload = raw
    if (
        encoding == "utf-16-le"
        and payload.startswith(b"\xff\xfe")
        or encoding == "utf-16-be"
        and payload.startswith(b"\xfe\xff")
    ):
        payload = payload[2:]
    try:
        return payload.decode(encoding)
    except UnicodeDecodeError:
        raise ApiError(415, f"File could not be decoded as {encoding}.", "binary_file") from None


def _decode_text(raw: bytes, encoding: EncodingName | None = None) -> tuple[str, Literal["lf", "crlf"], EncodingName]:
    if encoding is not None:
        text = _decode_with_encoding(raw, encoding)
        detected: EncodingName = encoding
    elif raw.startswith(b"\xef\xbb\xbf"):
        text = _decode_with_encoding(raw, "utf-8-sig")
        detected = "utf-8-sig"
    elif raw.startswith(b"\xff\xfe") and not raw.startswith(b"\xff\xfe\x00\x00"):
        text = _decode_with_encoding(raw, "utf-16-le")
        detected = "utf-16-le"
    elif raw.startswith(b"\xfe\xff"):
        text = _decode_with_encoding(raw, "utf-16-be")
        detected = "utf-16-be"
    else:
        if b"\x00" in raw:
            raise ApiError(415, "Binary files cannot be opened in Editor.", "binary_file")
        try:
            text = raw.decode("utf-8")
            detected = "utf-8"
        except UnicodeDecodeError:
            c0_count = sum(1 for b in raw if b < 0x20 and b not in (9, 10, 13))
            if not raw or (c0_count / len(raw)) >= 0.01:
                raise ApiError(415, "File is not valid text.", "binary_file") from None
            try:
                text = raw.decode("cp1252")
                detected = "cp1252"
            except UnicodeDecodeError:
                raise ApiError(415, "File is not valid text.", "binary_file") from None
    eol: Literal["lf", "crlf"] = "crlf" if "\r\n" in text else "lf"
    return text.replace("\r\n", "\n"), eol, detected


def _encode_text(content: str, eol: Literal["lf", "crlf"], encoding: EncodingName = "utf-8") -> bytes:
    normalized = content.replace("\r\n", "\n")
    if eol == "crlf":
        normalized = normalized.replace("\n", "\r\n")
    try:
        if encoding == "utf-16-le":
            raw = b"\xff\xfe" + normalized.encode("utf-16-le")
        elif encoding == "utf-16-be":
            raw = b"\xfe\xff" + normalized.encode("utf-16-be")
        else:
            raw = normalized.encode(encoding)
    except UnicodeEncodeError:
        raise ApiError(
            422,
            f"Text contains characters that cannot be encoded as {encoding}.",
            "encoding_error",
        ) from None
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
    if not os.access(parent, os.W_OK | os.X_OK):
        return False
    if os.path.exists(target):
        try:
            st = os.stat(target, follow_symlinks=False)
        except OSError:
            return False
        if (stat.S_IMODE(st.st_mode) & 0o222) == 0:
            return False
        return os.access(target, os.W_OK)
    return True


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


def _read_sync(
    path: str,
    principal: AuthenticatedPrincipal,
    encoding: EncodingName | None = None,
    *,
    no_wake: bool = False,
) -> EditorReadResponse:
    if no_wake and asleep_by_words(path):
        raise_drive_asleep(path)
    parent, target, name = _resolve_parent_and_child(path, principal, write=False)
    raw, st = _safe_read_regular(target)
    text, eol, detected_encoding = _decode_text(raw, encoding)
    return EditorReadResponse(
        path=target,
        name=name,
        content=text,
        size=len(raw),
        mtime_ns=st.st_mtime_ns,
        etag=_etag_bytes(raw),
        eol=eol,
        encoding=detected_encoding,
        writable=_can_write(path, parent, target, principal),
        language=detect_language(name),
    )


def _check_save_conflict(
    target: str, req: EditorSaveRequest
) -> tuple[bool, int, Literal["lf", "crlf"], EncodingName, os.stat_result | None]:
    exists = os.path.exists(target)
    if req.create_only and exists:
        raise ApiError(409, "Destination already exists.", "name_taken")
    if not exists:
        return False, 0o600, req.eol or "lf", req.encoding or "utf-8", None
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
    try:
        _, cur_eol, cur_encoding = _decode_text(cur_raw)
    except ApiError:
        cur_eol = "crlf" if b"\r\n" in cur_raw else "lf"
        cur_encoding = "utf-8"
    mode = stat.S_IMODE(cur_st.st_mode) or 0o600
    return True, mode, req.eol or cur_eol, req.encoding or cur_encoding, cur_st


def _atomic_write(parent: str, target: str, raw: bytes, mode: int, before_st: os.stat_result | None) -> os.stat_result:
    tmp_name = f".kiboto-ed-{secrets.token_hex(8)}.tmp"
    tmp_raw = child_path(parent, tmp_name)
    tmp_path = resolve_within(tmp_raw, ALLOWED_BROWSE_ROOTS)
    if tmp_path is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, flags, mode)
    try:
        os.fchmod(fd, mode)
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
    existed, mode, eol, encoding, before_st = _check_save_conflict(target, req)
    if existed and not _can_write(req.path, parent, target, principal):
        raise HTTPException(status_code=403, detail="Permission denied or file is read-only.")
    if not existed and not os.access(parent, os.W_OK | os.X_OK):
        raise HTTPException(status_code=403, detail="Permission denied or folder is read-only.")
    raw = _encode_text(req.content, eol, encoding)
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
        encoding=encoding,
        language=detect_language(name),
        dirs=dirs,
    )


def _json_depth_exceeds(obj: Any, limit: int = MAX_FORMAT_DEPTH) -> bool:
    stack: list[tuple[Any, int]] = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(cur, dict):
            for val in cur.values():
                if isinstance(val, (dict, list)):
                    stack.append((val, depth + 1))
        elif isinstance(cur, list):
            for val in cur:
                if isinstance(val, (dict, list)):
                    stack.append((val, depth + 1))
    return False


def _xml_depth_exceeds(root: ET.Element, limit: int = MAX_FORMAT_DEPTH) -> bool:
    stack: list[tuple[ET.Element, int]] = [(root, 0)]
    while stack:
        el, depth = stack.pop()
        if depth > limit:
            return True
        for child in el:
            stack.append((child, depth + 1))
    return False


def _strip_jsonc_comments(text: str) -> str:
    """Strips // line comments and /* */ block comments outside JSON strings, preserving newlines for line accuracy."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i < n:
                if text[i] == "*" and i + 1 < n and text[i + 1] == "/":
                    i += 2
                    break
                if text[i] == "\n":
                    out.append("\n")
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _check_json(
    content: str, do_format: bool, indent: Literal[2, 4], *, allow_comments: bool = False
) -> EditorCheckResponse:
    payload = _strip_jsonc_comments(content) if allow_comments else content
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError as exc:
        return EditorCheckResponse(valid=False, error=exc.msg, line=exc.lineno, col=exc.colno)
    if _json_depth_exceeds(parsed, limit=MAX_PARSE_DEPTH):
        return EditorCheckResponse(valid=False, error="Nesting depth exceeds safe limit.")
    formatted: str | None = None
    if do_format and not allow_comments:
        if _json_depth_exceeds(parsed):
            return EditorCheckResponse(valid=False, error="Nesting depth exceeds formatting limit.")
        formatted = json.dumps(parsed, indent=indent, ensure_ascii=False) + "\n"
        if len(formatted.encode("utf-8")) > MAX_EDITOR_BYTES:
            raise ApiError(413, "Formatted output exceeds the 2 MB Editor limit.", "file_too_large")
    return EditorCheckResponse(valid=True, formatted=formatted)


def _check_yaml(content: str, do_format: bool = False, indent: Literal[2, 4] = 2) -> EditorCheckResponse:
    try:
        docs = list(yaml.load_all(content, Loader=_BoundedSafeLoader))
    except _YamlAliasLimitError:
        return EditorCheckResponse(valid=False, error=f"Too many YAML aliases (limit {MAX_YAML_ALIASES}).")
    except _YamlDepthLimitError:
        return EditorCheckResponse(valid=False, error="Nesting depth exceeds safe limit.")
    except yaml.YAMLError as exc:
        line: int | None = None
        col: int | None = None
        msg = "Invalid YAML syntax."
        if isinstance(exc, yaml.MarkedYAMLError) and exc.problem_mark is not None:
            line = exc.problem_mark.line + 1
            col = exc.problem_mark.column + 1
            if isinstance(exc.problem, str) and exc.problem:
                msg = exc.problem
        return EditorCheckResponse(valid=False, error=msg, line=line, col=col)
    formatted: str | None = None
    if do_format:
        if any(_json_depth_exceeds(doc) for doc in docs):
            return EditorCheckResponse(valid=False, error="Nesting depth exceeds formatting limit.")
        if not docs or (len(docs) == 1 and docs[0] is None):
            formatted = ""
        elif len(docs) == 1:
            formatted = yaml.safe_dump(docs[0], indent=indent, sort_keys=False, allow_unicode=True)
        else:
            formatted = yaml.safe_dump_all(docs, indent=indent, sort_keys=False, allow_unicode=True)
        if len(formatted.encode("utf-8")) > MAX_EDITOR_BYTES:
            raise ApiError(413, "Formatted output exceeds the 2 MB Editor limit.", "file_too_large")
    return EditorCheckResponse(valid=True, formatted=formatted)


def _check_toml(content: str) -> EditorCheckResponse:
    try:
        parsed = tomllib.loads(content)
    except tomllib.TOMLDecodeError as exc:
        match = _TOML_POS_RE.search(str(exc))
        line = int(match.group(1)) if match else None
        col = int(match.group(2)) if match else None
        return EditorCheckResponse(valid=False, error="Invalid TOML syntax.", line=line, col=col)
    if _json_depth_exceeds(parsed, limit=MAX_PARSE_DEPTH):
        return EditorCheckResponse(valid=False, error="Nesting depth exceeds safe limit.")
    return EditorCheckResponse(valid=True)


def _check_xml(content: str, do_format: bool, indent: Literal[2, 4]) -> EditorCheckResponse:
    unsafe = _XML_UNSAFE_DECL_RE.search(content)
    if unsafe:
        line, col = _offset_to_line_col(content, unsafe.start())
        return EditorCheckResponse(
            valid=False,
            error="DOCTYPE and ENTITY declarations are not allowed.",
            line=line,
            col=col,
        )
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        pos = getattr(exc, "position", None)
        line = pos[0] if isinstance(pos, tuple) and len(pos) >= 2 else None
        col = pos[1] + 1 if isinstance(pos, tuple) and len(pos) >= 2 else None
        err_msg = expat.ErrorString(exc.code) or "Invalid XML syntax."
        return EditorCheckResponse(valid=False, error=err_msg, line=line, col=col)
    formatted: str | None = None
    if do_format:
        if _xml_depth_exceeds(root):
            return EditorCheckResponse(valid=False, error="Nesting depth exceeds formatting limit.")
        ET.indent(root, space=" " * indent)
        has_decl = content.lstrip("\ufeff \t\r\n").startswith("<?xml")
        formatted = ET.tostring(root, encoding="unicode", xml_declaration=has_decl) + "\n"
        if len(formatted.encode("utf-8")) > MAX_EDITOR_BYTES:
            raise ApiError(413, "Formatted output exceeds the 2 MB Editor limit.", "file_too_large")
    return EditorCheckResponse(valid=True, formatted=formatted)


def _check_ini(content: str, *, strict: bool = True) -> EditorCheckResponse:
    def _parse(text: str) -> None:
        parser = configparser.ConfigParser(interpolation=None, strict=strict)
        parser.read_string(text)

    line_offset = 0
    try:
        _parse(content)
        return EditorCheckResponse(valid=True)
    except configparser.MissingSectionHeaderError:
        line_offset = 1
    except configparser.Error as exc:
        return _ini_error_response(exc, 0)

    try:
        _parse("[__kiboto_env_root__]\n" + content)
        return EditorCheckResponse(valid=True)
    except configparser.Error as exc:
        return _ini_error_response(exc, line_offset)


def _ini_error_response(exc: configparser.Error, line_offset: int) -> EditorCheckResponse:
    raw_line: int | None = None
    if isinstance(exc, configparser.ParsingError) and exc.errors:
        raw_line = exc.errors[0][0]
        msg = "Invalid INI syntax."
    elif isinstance(exc, configparser.DuplicateSectionError):
        raw_line = exc.lineno
        msg = "Duplicate section."
    elif isinstance(exc, configparser.DuplicateOptionError):
        raw_line = exc.lineno
        msg = "Duplicate key."
    else:
        msg = "Invalid INI syntax."
    line = max(1, raw_line - line_offset) if isinstance(raw_line, int) else None
    return EditorCheckResponse(valid=False, error=msg, line=line, col=1 if line is not None else None)


def _check_sync(req: EditorCheckRequest) -> EditorCheckResponse:
    if len(req.content.encode("utf-8")) > MAX_EDITOR_BYTES:
        raise ApiError(413, "File exceeds the 2 MB Editor limit.", "file_too_large")
    try:
        if req.language == "json":
            return _check_json(req.content, req.format, req.indent)
        if req.language == "jsonc":
            return _check_json(req.content, req.format, req.indent, allow_comments=True)
        if req.language == "yaml":
            return _check_yaml(req.content, req.format, req.indent)
        if req.language == "toml":
            return _check_toml(req.content)
        if req.language == "xml":
            return _check_xml(req.content, req.format, req.indent)
        if req.language == "systemd":
            return _check_ini(req.content, strict=False)
        return _check_ini(req.content, strict=True)
    except RecursionError:
        return EditorCheckResponse(valid=False, error="Nesting depth exceeds safe limit.")


@router.get("/fs/editor/read", dependencies=[READ], response_model=EditorReadResponse)
async def fs_editor_read(
    path: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    encoding: EncodingName | None = None,
    no_wake: bool = False,
) -> EditorReadResponse:
    """Reads a bounded text file for the built-in Editor app."""
    return await asyncio.to_thread(_read_sync, path, principal, encoding, no_wake=no_wake)


@router.put("/fs/editor/save", dependencies=[WRITE], response_model=EditorSaveResponse)
async def fs_editor_save(
    req: EditorSaveRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> EditorSaveResponse:
    """Atomically saves a text file with ETag conflict detection and encoding preservation."""
    return await asyncio.to_thread(_save_sync, req, principal)


@router.post("/fs/editor/check", dependencies=[READ], response_model=EditorCheckResponse)
async def fs_editor_check(req: EditorCheckRequest) -> EditorCheckResponse:
    """Stateless syntax validation and optional formatting for JSON, YAML, TOML, XML, and INI."""
    return await asyncio.to_thread(_check_sync, req)


class EditorSearchMatch(BaseModel):
    path: str
    name: str
    rel_path: str
    line: int
    col: int
    text: str


class EditorSearchResponse(BaseModel):
    folder: str
    query: str
    matches: list[EditorSearchMatch] = Field(default_factory=list)
    scanned_files: int = 0
    truncated: bool = False


def _read_bounded_search_file(target: str) -> bytes | None:
    """Reads up to SEARCH_MAX_FILE_BYTES from a regular non-symlink file, or returns None if skipped."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(target, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size == 0 or st.st_size > SEARCH_MAX_FILE_BYTES:
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            raw = fh.read(SEARCH_MAX_FILE_BYTES + 1)
    except OSError:
        return None
    finally:
        if fd != -1:
            try:
                os.close(fd)
            except OSError:
                ignored("editor.search.close")
    if len(raw) > SEARCH_MAX_FILE_BYTES or b"\x00" in raw[:8192]:
        return None
    return raw


def _search_folder_sync(
    raw_path: str,
    query: str,
    principal: AuthenticatedPrincipal,
    *,
    case_sensitive: bool = False,
    no_wake: bool = True,
) -> EditorSearchResponse:
    cleaned = str(raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        raise HTTPException(status_code=400, detail="Invalid path.")
    needle = str(query or "")
    if not needle or len(needle) > 200 or "\x00" in needle:
        raise HTTPException(status_code=400, detail="Invalid search query.")
    if no_wake and asleep_by_words(cleaned):
        raise_drive_asleep(cleaned)
    remote_guard.require_reachable(cleaned)
    norm = os.path.normpath(cleaned)
    check_user_path_access(norm, principal, write=False)
    refuse_private_inside(norm, principal)
    folder = contained(norm, must_exist=True)
    canonical_root = resolve_within(folder, ALLOWED_BROWSE_ROOTS)
    if canonical_root is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    matched_root = next((r for r in ALLOWED_BROWSE_ROOTS if resolve_within(norm, [r]) == canonical_root), None)
    if not matched_root or not no_link_below(matched_root, norm):
        raise HTTPException(status_code=403, detail="Symlinks are not allowed.")
    if no_wake and asleep_by_words(canonical_root):
        raise_drive_asleep(canonical_root)
    if os.path.islink(folder) or not os.path.isdir(folder):
        raise HTTPException(status_code=400, detail="Path is not a folder.")

    needle_cmp = needle if case_sensitive else needle.lower()
    matches: list[EditorSearchMatch] = []
    scanned_files = 0
    truncated = False
    stack: list[tuple[str, int]] = [(canonical_root, 0)]

    while stack and not truncated:
        cur_dir, depth = stack.pop()
        try:
            with os.scandir(cur_dir) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError:
            continue
        subdirs: list[tuple[str, int]] = []
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if no_wake and asleep_by_words(entry.path):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if depth >= SEARCH_MAX_DEPTH or entry.name in _SEARCH_SKIP_DIRS:
                        continue
                    sub = resolve_within(entry.path, [canonical_root])
                    if sub is None:
                        continue
                    try:
                        check_user_path_access(sub, principal, write=False)
                        refuse_private_inside(sub, principal)
                    except StarletteHTTPException:
                        continue
                    subdirs.append((sub, depth + 1))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue

            if scanned_files >= SEARCH_MAX_FILES:
                truncated = True
                break
            fpath = resolve_within(entry.path, [canonical_root])
            if fpath is None:
                continue
            try:
                check_user_path_access(fpath, principal, write=False)
                refuse_private_inside(fpath, principal)
            except StarletteHTTPException:
                continue

            raw = _read_bounded_search_file(fpath)
            if raw is None:
                continue
            scanned_files += 1
            text = raw.decode("utf-8", errors="replace")
            rel_path = os.path.relpath(fpath, canonical_root).replace(os.sep, "/")
            for line_no, line in enumerate(text.splitlines(), start=1):
                hay = line if case_sensitive else line.lower()
                idx = hay.find(needle_cmp)
                if idx == -1:
                    continue
                matches.append(
                    EditorSearchMatch(
                        path=fpath,
                        name=entry.name,
                        rel_path=rel_path,
                        line=line_no,
                        col=idx + 1,
                        text=line.strip()[:220],
                    )
                )
                if len(matches) >= SEARCH_MAX_MATCHES:
                    truncated = True
                    break
            if truncated:
                break
        if not truncated and subdirs:
            for item in reversed(subdirs):
                stack.append(item)

    return EditorSearchResponse(
        folder=canonical_root,
        query=needle,
        matches=matches,
        scanned_files=scanned_files,
        truncated=truncated,
    )


@router.get("/editor/search", dependencies=[READ], response_model=EditorSearchResponse)
async def editor_search_folder(
    path: str,
    q: str = Query(..., min_length=1, max_length=200),
    case_sensitive: bool = False,
    no_wake: bool = True,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> EditorSearchResponse:
    """Bounded plain-substring text search across files in a folder (symlink-safe, no_wake-safe)."""
    return await asyncio.to_thread(
        _search_folder_sync, path, q, principal, case_sensitive=case_sensitive, no_wake=no_wake
    )


# Editing together (backend/api/editor_live.py) reads, checks and writes through the same steps as these routes.
def live_target(path: str, principal: AuthenticatedPrincipal) -> str:
    """The file's real path when this person may change it; 403 otherwise."""
    parent, target, _name = _resolve_parent_and_child(path, principal, write=True)
    if not os.path.isfile(target):
        raise HTTPException(status_code=404, detail="Path does not exist.")
    if not _can_write(path, parent, target, principal):
        raise HTTPException(status_code=403, detail="You may not change this file.")
    return target


def read_for(path: str, principal: AuthenticatedPrincipal) -> EditorReadResponse:
    return _read_sync(path, principal)


def save_for(req: EditorSaveRequest, principal: AuthenticatedPrincipal) -> EditorSaveResponse:
    return _save_sync(req, principal)


def disk_mark(target: str) -> tuple[tuple[int, int], str] | None:
    """((modified time, size), etag) of the file as it is on disk now; None when it can't be read."""
    try:
        raw, st = _safe_read_regular(target)
    except (OSError, StarletteHTTPException):
        return None
    return (st.st_mtime_ns, len(raw)), _etag_bytes(raw)
