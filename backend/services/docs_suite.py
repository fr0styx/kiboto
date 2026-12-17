"""Native Docs office suite service (Wave 3: Docs app).

Supports three native zero-RAM document formats stored directly in user shares:
  - Document (.kdoc.md, .md, .markdown, .txt): structured Markdown rich document
  - Spreadsheet (.ksheet.json, .csv, .tsv): grid + safe client-side formulas
  - Presentation (.kdeck.md): slide deck separated by standalone --- lines

Storage & spindown invariants:
  - Per-user recent list lives on the system disk (DATA_DIR / "docs_recent.json") written via
    atomic_write_json, so Docs Home and /status NEVER stat pool/share paths or wake sleeping HDDs.
  - All share file I/O enforces resolve_within, per-user path access, symlink refusal (O_NOFOLLOW),
    remote_guard reachability, optimistic ETag (mtime_ns:size) concurrency, and Kiboto OS
    ownership preservation (owned.like_folder / owned.like_before).
  - Heavy office engine detection (Collabora / OnlyOffice) inspects Docker container metadata
    read-only and makes zero network or socket calls in test mode.
"""

from __future__ import annotations

import csv
import errno
import io
import json
import math
import os
import re
import secrets
import stat
import threading
import time
from typing import Any, Literal

from fastapi import HTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import docker_client, owned
from backend.auth import AuthenticatedPrincipal
from backend.config import DATA_DIR, logger
from backend.errors import ApiError
from backend.fsutil import atomic_write_json, child_path, resolve_within
from backend.ignored_errors import ignored
from backend.logging_config import one_line
from backend.services import file_versions, remote_guard
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    refuse_encrypted_mount,
    refuse_private_inside,
    refuse_system_folder,
)

DocKind = Literal["doc", "sheet", "deck"]

MAX_DOC_BYTES = 2 * 1024 * 1024  # 2 MiB ceiling for native office files
MAX_RECENT_PER_USER = 30
MAX_SHEET_ROWS = 5000
MAX_SHEET_COLS = 100
DEFAULT_SHEET_ROWS = 12
DEFAULT_SHEET_COLS = 6

WRITE_SCOPES = ("system:config", "shares:user_write", "shares:manage", "storage:write", "storage:admin")

DOC_EXTS = (".kdoc.md", ".md", ".markdown", ".txt")
SHEET_EXTS = (".ksheet.json", ".csv", ".tsv")
DECK_EXTS = (".kdeck.md",)
ALL_SUPPORTED_EXTS = (*DECK_EXTS, *SHEET_EXTS, *DOC_EXTS)

DEFAULT_EXT: dict[DocKind, str] = {
    "doc": ".kdoc.md",
    "sheet": ".ksheet.json",
    "deck": ".kdeck.md",
}

HEAVY_OFFICE_EXTS = [".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp"]

# Overridable in tests so recent-doc persistence stays isolated from system DATA_DIR.
RECENT_FILE: str | None = None
_RECENT_LOCK = threading.Lock()


def recent_file_path() -> str:
    """Path to the system-disk recent documents JSON file."""
    return RECENT_FILE if RECENT_FILE is not None else os.path.join(DATA_DIR, "docs_recent.json")


def user_key(principal: AuthenticatedPrincipal) -> str:
    """Stable per-user key for recent-document isolation."""
    uid = str(principal.user_id or "").strip()
    if uid:
        return uid
    return str(principal.username or "").strip()


def detect_kind(name: str) -> DocKind:
    """Determines whether a filename is a document, spreadsheet, or presentation."""
    low = os.path.basename(name or "").lower()
    if low.endswith(".kdeck.md"):
        return "deck"
    if low.endswith(SHEET_EXTS):
        return "sheet"
    return "doc"


def is_supported_name(name: str) -> bool:
    """True when the filename has a supported native Docs extension."""
    low = os.path.basename(name or "").lower()
    return any(low.endswith(ext) for ext in ALL_SUPPORTED_EXTS)


def ensure_extension(name: str, kind: DocKind, format_hint: str = "") -> str:
    """Sanitizes a new document filename and ensures it carries a matching extension."""
    cleaned = str(name or "").strip()
    if not cleaned or "\x00" in cleaned or "/" in cleaned or "\\" in cleaned or cleaned in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid document name.")
    if cleaned.startswith("."):
        raise HTTPException(status_code=400, detail="Document name cannot start with a dot.")
    low = cleaned.lower()
    if kind == "deck":
        return cleaned if low.endswith(".kdeck.md") else f"{cleaned}.kdeck.md"
    if kind == "sheet":
        if low.endswith(SHEET_EXTS):
            return cleaned
        ext = ".csv" if format_hint == "csv" else (".tsv" if format_hint == "tsv" else ".ksheet.json")
        return f"{cleaned}{ext}"
    if low.endswith(DOC_EXTS):
        return cleaned
    ext = ".md" if format_hint == "md" else (".txt" if format_hint == "txt" else ".kdoc.md")
    return f"{cleaned}{ext}"


def _title_from_name(name: str) -> str:
    base = os.path.basename(name or "").strip()
    for ext in (".kdoc.md", ".kdeck.md", ".ksheet.json", ".markdown", ".md", ".txt", ".csv", ".tsv"):
        if base.lower().endswith(ext):
            base = base[: -len(ext)]
            break
    return base.replace("-", " ").replace("_", " ").strip() or "Untitled"


def starter_content(kind: DocKind, name: str, *, blank: bool = False) -> str:
    """Generates clean initial content for a newly created document, spreadsheet, or presentation."""
    title = _title_from_name(name)
    low = name.lower()
    if kind == "sheet":
        if blank:
            rows = [["" for _ in range(DEFAULT_SHEET_COLS)] for _ in range(DEFAULT_SHEET_ROWS)]
        else:
            rows = [
                ["Item", "Quantity", "Unit Price", "Total", "", ""],
                ["Sample item", "2", "15", "=B2*C2", "", ""],
                ["", "", "Grand Total", "=SUM(D2:D2)", "", ""],
            ]
        return serialize_sheet(rows, name)
    if kind == "deck":
        if blank:
            return f"# {title}\n"
        return (
            f"# {title}\n\n"
            "Subtitle or presenter notes\n\n"
            "---\n\n"
            "## Key Highlights\n\n"
            "- First point\n"
            "- Second point\n"
            "- Third point\n\n"
            "---\n\n"
            "## Next Steps\n\n"
            "1. Review draft\n"
            "2. Share with household\n"
        )
    if blank or low.endswith(".txt"):
        return f"{title}\n" if low.endswith(".txt") else f"# {title}\n\n"
    return f"# {title}\n\nWrite your notes, lists, tables, or callouts here.\n"


def normalize_sheet_rows(rows: list[list[Any]]) -> list[list[str]]:
    """Normalizes sheet rows into a bounded rectangular grid of strings."""
    if len(rows) > MAX_SHEET_ROWS:
        raise ApiError(413, f"Spreadsheet exceeds maximum of {MAX_SHEET_ROWS} rows.", "sheet_too_large")
    max_cols = max((len(r) for r in rows if isinstance(r, list)), default=0)
    if max_cols > MAX_SHEET_COLS:
        raise ApiError(413, f"Spreadsheet exceeds maximum of {MAX_SHEET_COLS} columns.", "sheet_too_large")
    cols = max(max_cols, 1)
    out: list[list[str]] = []
    for r in rows:
        if not isinstance(r, list):
            continue
        cells = ["" if v is None else str(v) for v in r[:cols]]
        if len(cells) < cols:
            cells.extend([""] * (cols - len(cells)))
        out.append(cells)
    if not out:
        out = [["" for _ in range(DEFAULT_SHEET_COLS)] for _ in range(DEFAULT_SHEET_ROWS)]
    return out


def parse_sheet(content: str, name: str) -> dict[str, Any]:
    """Parses .ksheet.json, .csv, or .tsv text into a normalized spreadsheet payload."""
    low = os.path.basename(name or "").lower()
    if low.endswith(".ksheet.json"):
        try:
            parsed = json.loads(content or "{}")
        except json.JSONDecodeError as exc:
            raise ApiError(400, f"Invalid spreadsheet JSON: {exc.msg}", "invalid_sheet") from None
        if not isinstance(parsed, dict) or not isinstance(parsed.get("rows"), list):
            raise ApiError(400, "Spreadsheet JSON must contain a rows array.", "invalid_sheet")
        rows = normalize_sheet_rows(parsed["rows"])
        return {"format": "ksheet", "delimiter": ",", "rows": rows}
    delimiter = "\t" if low.endswith(".tsv") else ","
    reader = csv.reader(io.StringIO(content or ""), delimiter=delimiter)
    raw_rows: list[list[str]] = []
    try:
        for row in reader:
            raw_rows.append(row)
            if len(raw_rows) > MAX_SHEET_ROWS:
                raise ApiError(413, f"Spreadsheet exceeds maximum of {MAX_SHEET_ROWS} rows.", "sheet_too_large")
    except csv.Error as exc:
        raise ApiError(400, f"Invalid spreadsheet CSV: {exc}", "invalid_sheet") from None
    rows = (
        normalize_sheet_rows(raw_rows)
        if raw_rows
        else [["" for _ in range(DEFAULT_SHEET_COLS)] for _ in range(DEFAULT_SHEET_ROWS)]
    )
    fmt = "tsv" if delimiter == "\t" else "csv"
    return {"format": fmt, "delimiter": delimiter, "rows": rows}


_PURE_NUMBER_RE = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)$")


def safe_csv_cell(value: Any) -> str:
    """Neutralizes CSV formula/DDE triggers while preserving pure finite signed numbers."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    if text[0] in ("=", "+", "-", "@", "\t", "\r"):
        if text[0] in ("+", "-") and _PURE_NUMBER_RE.match(text) and math.isfinite(float(text)):
            return text
        return "'" + text
    return text


def serialize_sheet(
    rows: list[list[Any]],
    name: str,
    *,
    delimiter: str | None = None,
    sanitize_formulas: bool = False,
) -> str:
    """Serializes a 2D sheet grid into .ksheet.json, .tsv, or RFC 4180 .csv text."""
    norm = normalize_sheet_rows(rows)
    low = os.path.basename(name or "").lower()
    if low.endswith(".ksheet.json") and delimiter is None:
        return json.dumps({"version": 1, "rows": norm}, indent=2, ensure_ascii=False) + "\n"
    sep = delimiter if delimiter is not None else ("\t" if low.endswith(".tsv") else ",")
    out_rows = [[safe_csv_cell(c) for c in r] for r in norm] if sanitize_formulas else norm
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=sep, lineterminator="\n")
    writer.writerows(out_rows)
    result = buf.getvalue()
    if sanitize_formulas and len(result.encode("utf-8")) > MAX_DOC_BYTES:
        raise ApiError(413, "Exported CSV exceeds the 2 MB native Docs limit.", "file_too_large")
    return result


def split_slides(content: str) -> list[str]:
    """Splits a Markdown deck into slides on standalone --- separators outside fenced code blocks."""
    lines = (content or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    slides: list[str] = []
    cur: list[str] = []
    in_fence = False
    fence_char = ""
    for line in lines:
        stripped = line.strip()
        if not in_fence and (stripped.startswith("```") or stripped.startswith("~~~")):
            in_fence = True
            fence_char = stripped[:3]
            cur.append(line)
            continue
        if in_fence:
            if stripped.startswith(fence_char):
                in_fence = False
                fence_char = ""
            cur.append(line)
            continue
        if stripped == "---":
            slides.append("\n".join(cur).strip("\n"))
            cur = []
        else:
            cur.append(line)
    slides.append("\n".join(cur).strip("\n"))
    return slides if slides else [""]


def compute_etag(st: os.stat_result) -> str:
    """Optimistic concurrency ETag derived from mtime_ns and size."""
    return f"{st.st_mtime_ns}:{st.st_size}"


def _decode_utf8(raw: bytes) -> str:
    if b"\x00" in raw:
        raise ApiError(415, "Binary files cannot be opened in native Docs.", "binary_file")
    try:
        return raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ApiError(415, "File is not valid UTF-8 text.", "binary_file") from None


def _encode_utf8(content: str) -> bytes:
    raw = content.replace("\r\n", "\n").encode("utf-8")
    if len(raw) > MAX_DOC_BYTES:
        raise ApiError(413, "Document exceeds the 2 MB native Docs limit.", "file_too_large")
    return raw


def _safe_read_regular(target: str) -> tuple[bytes, os.stat_result]:
    """Reads a regular non-symlink file up to MAX_DOC_BYTES using O_NOFOLLOW | O_NONBLOCK."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(target, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise HTTPException(status_code=403, detail="Symbolic links cannot be opened in Docs.") from None
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise HTTPException(status_code=403, detail="Permission denied.") from None
        if exc.errno == errno.ENXIO:
            raise ApiError(400, "Only regular files can be opened in Docs.", "not_a_file") from None
        raise HTTPException(status_code=404, detail="Document does not exist.") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ApiError(400, "Only regular files can be opened in Docs.", "not_a_file")
        if st.st_size > MAX_DOC_BYTES:
            raise ApiError(413, "Document is too large for native Docs (2 MB limit).", "file_too_large")
        chunks: list[bytes] = []
        total = 0
        while True:
            part = os.read(fd, 65536)
            if not part:
                break
            total += len(part)
            if total > MAX_DOC_BYTES:
                raise ApiError(413, "Document is too large for native Docs (2 MB limit).", "file_too_large")
            chunks.append(part)
        return b"".join(chunks), st
    finally:
        os.close(fd)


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
    return not (os.path.exists(target) and not os.access(target, os.W_OK))


def resolve_doc_path(raw_path: str, principal: AuthenticatedPrincipal, *, write: bool) -> tuple[str, str, str]:
    """Resolves and authorizes a share document path strictly within ALLOWED_BROWSE_ROOTS."""
    cleaned = str(raw_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        raise HTTPException(status_code=400, detail="Invalid path.")
    parts = cleaned.replace("\\", "/").split("/")
    if ".." in parts:
        raise HTTPException(status_code=403, detail="Path traversal is not allowed.")
    remote_guard.require_reachable(cleaned)
    norm = os.path.normpath(cleaned)
    parent_req = os.path.dirname(norm)
    name = os.path.basename(norm)
    if not name or not parent_req or name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid file name.")
    check_user_path_access(parent_req, principal, write=write)
    check_user_path_access(norm, principal, write=write)
    refuse_private_inside(norm, principal)
    parent = resolve_within(parent_req, ALLOWED_BROWSE_ROOTS)
    if parent is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    if not os.path.isdir(parent):
        raise HTTPException(status_code=404, detail="Folder does not exist.")
    try:
        target = child_path(parent, name)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid file name.") from None
    if os.path.islink(target):
        raise HTTPException(status_code=403, detail="Symbolic links cannot be opened in Docs.")
    canonical = resolve_within(target, ALLOWED_BROWSE_ROOTS)
    if canonical is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    if write:
        refuse_encrypted_mount(canonical)
        refuse_system_folder(canonical)
    return parent, canonical, name


def _atomic_write(parent: str, target: str, raw: bytes, mode: int, before_st: os.stat_result | None) -> os.stat_result:
    tmp_name = f".kiboto-doc-{secrets.token_hex(8)}.tmp"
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
    if before_st is not None:
        owned.like_before(target, before_st)
    else:
        owned.like_folder(target)
    return os.stat(target)


def _versions_count(target: str) -> int:
    try:
        return len(file_versions.list_versions(target))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError):
        ignored("docs_suite.versions")
        return 0


def _observe_write(path: str, principal: AuthenticatedPrincipal) -> None:
    from backend.auth import CLIENT_IP_CTX
    from backend.services.ransomware_guard import get_guard

    get_guard().observe("write", path, user=getattr(principal, "username", "") or "", ip=CLIENT_IP_CTX.get())


def _read_recent_store() -> dict[str, list[dict[str, Any]]]:
    path = recent_file_path()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        users = data.get("users") if isinstance(data, dict) else None
        if isinstance(users, dict):
            return {str(k): list(v) for k, v in users.items() if isinstance(v, list)}
    except (OSError, ValueError, TypeError, KeyError):
        ignored("docs_suite.recent.read")
    return {}


def list_recent(principal: AuthenticatedPrincipal) -> list[dict[str, Any]]:
    """Returns the signed-in user's recent documents from system disk (zero HDD wakes)."""
    ukey = user_key(principal)
    if not ukey:
        return []
    with _RECENT_LOCK:
        store = _read_recent_store()
        entries = store.get(ukey, [])
    return [dict(e) for e in entries[:MAX_RECENT_PER_USER]]


def record_recent(
    principal: AuthenticatedPrincipal,
    *,
    path: str,
    name: str,
    kind: DocKind,
    size: int,
) -> None:
    """Records a document in the user's system-disk recent list."""
    ukey = user_key(principal)
    if not ukey:
        return
    entry = {
        "path": path,
        "name": name,
        "kind": kind,
        "size": int(size),
        "updated_at": round(time.time(), 3),
    }
    with _RECENT_LOCK:
        store = _read_recent_store()
        items = [x for x in store.get(ukey, []) if isinstance(x, dict) and x.get("path") != path]
        items.insert(0, entry)
        store[ukey] = items[:MAX_RECENT_PER_USER]
        try:
            os.makedirs(os.path.dirname(recent_file_path()) or ".", exist_ok=True)
            atomic_write_json(recent_file_path(), {"version": 1, "users": store})
        except (OSError, ValueError, TypeError):
            ignored("docs_suite.recent.write")


def create_document(
    folder: str,
    name: str,
    kind: DocKind,
    principal: AuthenticatedPrincipal,
    *,
    content: str | None = None,
    format_hint: str = "",
    blank: bool = False,
) -> dict[str, Any]:
    """Creates a new document, spreadsheet, or presentation atomically inside a share folder."""
    filename = ensure_extension(name, kind, format_hint=format_hint)
    folder_clean = str(folder or "").strip()
    if not folder_clean or "\x00" in folder_clean:
        raise HTTPException(status_code=400, detail="Destination folder is required.")
    raw_target = os.path.join(folder_clean, filename)
    parent, target, final_name = resolve_doc_path(raw_target, principal, write=True)
    if os.path.exists(target):
        raise ApiError(409, "A file with that name already exists.", "docs_exists")
    text = starter_content(kind, final_name, blank=blank) if content is None else content
    if kind == "sheet":
        parse_sheet(text, final_name)
    raw = _encode_utf8(text)
    try:
        st = _atomic_write(parent, target, raw, 0o600, None)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise HTTPException(status_code=403, detail="Permission denied or folder is read-only.") from None
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise HTTPException(status_code=507, detail="Not enough free space to create document.") from None
        logger.warning("[Docs] Failed to create %s: %s", one_line(final_name), one_line(exc))
        raise HTTPException(status_code=500, detail="Unable to create document.") from None
    _observe_write(target, principal)
    record_recent(principal, path=target, name=final_name, kind=kind, size=st.st_size)
    return _build_doc_payload(target, final_name, kind, text, st, writable=True, versions_count=0)


def open_document(path: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """Opens a document, spreadsheet, or presentation from a share."""
    parent, target, name = resolve_doc_path(path, principal, write=False)
    raw, st = _safe_read_regular(target)
    text = _decode_utf8(raw)
    kind = detect_kind(name)
    writable = _can_write(path, parent, target, principal)
    versions_count = _versions_count(target)
    record_recent(principal, path=target, name=name, kind=kind, size=st.st_size)
    return _build_doc_payload(target, name, kind, text, st, writable=writable, versions_count=versions_count)


def save_document(
    path: str,
    principal: AuthenticatedPrincipal,
    *,
    content: str | None = None,
    rows: list[list[Any]] | None = None,
    expected_etag: str | None = None,
    force: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Saves changes to a document with optimistic ETag conflict detection and atomic writes."""
    parent, target, name = resolve_doc_path(path, principal, write=True)
    kind = detect_kind(name)
    exists = os.path.exists(target)
    before_st: os.stat_result | None = None
    mode = 0o600
    if exists:
        _, before_st = _safe_read_regular(target)
        cur_etag = compute_etag(before_st)
        if not force and expected_etag is not None and expected_etag != cur_etag:
            raise ApiError(
                409,
                "Document changed on disk since you opened it.",
                "docs_conflict",
                extra={
                    "current_etag": cur_etag,
                    "current_mtime_ns": before_st.st_mtime_ns,
                    "current_size": before_st.st_size,
                },
            )
        mode = stat.S_IMODE(before_st.st_mode) or 0o600

    if kind == "sheet" and rows is not None:
        text = serialize_sheet(rows, name)
    elif content is not None:
        text = content
    else:
        raise HTTPException(status_code=400, detail="Either content or rows must be provided.")

    raw = _encode_utf8(text)
    if kind == "sheet" and rows is None:
        parse_sheet(text, name)
    try:
        st = _atomic_write(parent, target, raw, mode, before_st)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            raise HTTPException(status_code=403, detail="Permission denied or folder is read-only.") from None
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            raise HTTPException(status_code=507, detail="Not enough free space to save document.") from None
        logger.warning("[Docs] Failed to save %s: %s", one_line(name), one_line(exc))
        raise HTTPException(status_code=500, detail="Unable to save document.") from None

    _observe_write(target, principal)
    versions_count = _versions_count(target)
    record_recent(principal, path=target, name=name, kind=kind, size=st.st_size)
    payload = _build_doc_payload(target, name, kind, text, st, writable=True, versions_count=versions_count)
    return payload, exists


def _build_doc_payload(
    target: str,
    name: str,
    kind: DocKind,
    text: str,
    st: os.stat_result,
    *,
    writable: bool,
    versions_count: int,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "path": target,
        "name": name,
        "kind": kind,
        "content": text,
        "size": st.st_size,
        "mtime_ns": st.st_mtime_ns,
        "etag": compute_etag(st),
        "writable": writable,
        "versions_count": versions_count,
        "sheet": None,
        "slides": None,
    }
    if kind == "sheet":
        out["sheet"] = parse_sheet(text, name)
    elif kind == "deck":
        out["slides"] = split_slides(text)
    return out


def _list_docker_containers() -> list[dict[str, Any]]:
    """Read-only Docker container listing. Zero socket or network calls in test mode."""
    if os.environ.get("TESTING") == "1" or os.environ.get("KIBOTO_TEST_MODE") == "1":
        return []
    try:
        status, data = docker_client.request("GET", "/containers/json?all=1", timeout=3.0)
        if status == 200 and isinstance(data, list):
            return [c for c in data if isinstance(c, dict)]
    except (docker_client.DockerError, OSError, RuntimeError, ValueError, TypeError):
        ignored("docs_suite.engine.docker")
    return []


def detect_office_engine() -> dict[str, Any]:
    """Detects whether Collabora Online, OnlyOffice, or Office suite is installed/running."""
    containers = _list_docker_containers()
    found: dict[str, Any] | None = None
    for c in containers:
        image = str(c.get("Image") or "").lower()
        names = [str(n).lstrip("/") for n in (c.get("Names") or []) if n]
        cname = names[0] if names else ""
        cname_low = cname.lower()
        raw_labels = c.get("Labels")
        labels: dict[str, Any] = raw_labels if isinstance(raw_labels, dict) else {}
        project = str(labels.get("com.docker.compose.project") or "").lower()
        running = str(c.get("State") or "").lower() == "running"

        engine: str | None = None
        label = ""
        if "collabora" in image or "collabora" in cname_low:
            engine = "collabora"
            label = "Collabora Online"
        elif "onlyoffice" in image or "onlyoffice" in cname_low:
            engine = "onlyoffice"
            label = "OnlyOffice"
        elif "office-suite" in cname_low or "office-suite" in project:
            engine = "office-suite"
            label = "Office suite (Nextcloud + Collabora)"

        if engine is not None:
            candidate = {
                "installed": True,
                "running": running,
                "engine": engine,
                "label": label,
                "container_name": cname,
            }
            if running:
                found = candidate
                break
            if found is None:
                found = candidate

    base: dict[str, Any] = {
        "installed": False,
        "running": False,
        "engine": None,
        "label": "",
        "container_name": "",
        "app_center_id": "office-suite",
        "supported_heavy_formats": list(HEAVY_OFFICE_EXTS),
    }
    if found is not None:
        base.update(found)
    return base
