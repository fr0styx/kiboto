"""System-disk SQLite store + Files share archiving for the Wave 2 Papers app.

Architecture invariants:
- All metadata, OCR text, tags, expiry dates, and FTS5 search live in `DATA_DIR/papers.db`
  (WAL mode, system disk) so browsing, filtering, expiry alerts, and searching NEVER wake
  sleeping HDDs.
- Uploaded binaries stage in `DATA_DIR/papers_inbox` and move/copy atomically on filing into
  `Papers/<YYYY>/<Category>/<safe_filename>` inside a user-authorized Files share
  (resolved strictly via `backend.fsutil.resolve_within` + `no_link_below`, checked with
  `path_access.check_user_path_access` / `refuse_system_folder` / `refuse_encrypted_mount`,
  and chowned via `backend.owned`), falling back gracefully to `DATA_DIR/papers_filed` when
  no authorized share root is mounted.
- Access & privacy: guests excluded (403); personal scope strictly isolated per `user_id`
  (even admins cannot see another person's personal papers); household scope readable by
  all signed-in family members, kids read-only (403 on writes).
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

from backend import owned
from backend.config import DATA_DIR, logger
from backend.fsutil import no_link_below, resolve_within
from backend.ignored_errors import ignored
from backend.services import papers_processor as proc
from backend.services.calendar_store import Who

DB_PATH = os.path.join(DATA_DIR, "papers.db")
INBOX_DIR = os.path.join(DATA_DIR, "papers_inbox")
FILED_FALLBACK_DIR = os.path.join(DATA_DIR, "papers_filed")

DEFAULT_AUTO_FILE_THRESHOLD = 0.85
MAX_PAPERS_PER_USER = 25_000
MAX_MERGE_DOCS = 20

_WRITE_LOCK = threading.RLock()

SCHEMA: tuple[str, ...] = (
    """CREATE TABLE IF NOT EXISTS papers (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        scope TEXT NOT NULL,
        status TEXT NOT NULL,
        title TEXT NOT NULL,
        original_filename TEXT NOT NULL,
        stored_path TEXT NOT NULL,
        display_path TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        page_count INTEGER NOT NULL DEFAULT 0,
        sender TEXT NOT NULL DEFAULT '',
        doc_date TEXT NOT NULL DEFAULT '',
        amount REAL,
        currency TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'General',
        expiry_date TEXT NOT NULL DEFAULT '',
        tags TEXT NOT NULL DEFAULT '[]',
        ocr_text TEXT NOT NULL DEFAULT '',
        confidence REAL NOT NULL DEFAULT 0.0,
        suggested_path TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        filed_at REAL
    )""",
    "CREATE INDEX IF NOT EXISTS papers_owner_scope ON papers (owner_id, scope, status)",
    "CREATE INDEX IF NOT EXISTS papers_scope_status ON papers (scope, status, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS papers_expiry ON papers (expiry_date)",
    """CREATE VIRTUAL TABLE IF NOT EXISTS papers_fts USING fts5(
        paper_id UNINDEXED,
        title,
        sender,
        category,
        tags,
        notes,
        ocr_text
    )""",
    """CREATE TABLE IF NOT EXISTS papers_settings (
        user_id TEXT PRIMARY KEY,
        auto_file_enabled INTEGER NOT NULL DEFAULT 0,
        auto_file_threshold REAL NOT NULL DEFAULT 0.85,
        default_scope TEXT NOT NULL DEFAULT 'personal',
        share_root TEXT NOT NULL DEFAULT '',
        updated_at REAL NOT NULL
    )""",
)


class PapersError(Exception):
    """Domain error with an HTTP status code and user-safe message."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def can_read_paper(who: Who, owner_id: str, scope: str) -> bool:
    if not who.uid or who.kind == "guest":
        return False
    if scope == "household":
        return True
    return owner_id == who.uid


def can_write_scope(who: Who, scope: str) -> bool:
    if not who.uid or who.kind == "guest":
        return False
    if scope == "household":
        return who.kind != "kid"
    return scope == "personal"


def can_write_paper(who: Who, owner_id: str, scope: str) -> bool:
    if not can_read_paper(who, owner_id, scope):
        return False
    return can_write_scope(who, scope)


def _ensure_schema() -> None:
    """Initializes a brand-new database under `_WRITE_LOCK` so concurrent opens never race."""
    from backend.sqlite_conn import connect

    with _WRITE_LOCK:
        if os.path.exists(DB_PATH):
            return
        conn: sqlite3.Connection = connect("papers", DB_PATH, readonly=False)
        try:
            for stmt in SCHEMA:
                conn.execute(stmt)
            conn.commit()
        finally:
            conn.close()


def _open(write: bool) -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    if not os.path.exists(DB_PATH):
        _ensure_schema()
    conn: sqlite3.Connection = connect("papers", DB_PATH, readonly=not write)
    if write:
        for stmt in SCHEMA:
            conn.execute(stmt)
    return conn


@contextlib.contextmanager
def _db(*, write: bool = False) -> Iterator[sqlite3.Connection]:
    conn = _open(write)
    committed = False
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        if write:
            conn.commit()
            committed = True
    finally:
        if write and not committed:
            conn.rollback()
        conn.close()


def _parse_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, list):
        items = raw_tags
    elif isinstance(raw_tags, str):
        try:
            parsed = json.loads(raw_tags)
            items = parsed if isinstance(parsed, list) else []
        except ValueError:
            items = [part.strip() for part in raw_tags.split(",") if part.strip()]
    else:
        items = []
    out: list[str] = []
    for item in items:
        clean = re.sub(r"\s+", " ", str(item or "").strip()).lower()[:40]
        if clean and clean not in out:
            out.append(clean)
        if len(out) >= 20:
            break
    return out


def _validate_iso_date(val: str | None) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        raise PapersError(400, "Dates must use YYYY-MM-DD format.")
    try:
        datetime.date.fromisoformat(s)
    except ValueError as exc:
        raise PapersError(400, "Invalid calendar date.") from exc
    return s


def _days_until(expiry_date: str) -> int | None:
    if not expiry_date:
        return None
    try:
        target = datetime.date.fromisoformat(expiry_date)
    except ValueError:
        return None
    return (target - datetime.date.today()).days


def _row_to_dict(row: sqlite3.Row, who: Who, *, include_ocr: bool = False) -> dict[str, Any]:
    tags = _parse_tags(row["tags"])
    expiry = str(row["expiry_date"] or "")
    ocr = str(row["ocr_text"] or "")
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "owner_id": str(row["owner_id"]),
        "scope": str(row["scope"]),
        "status": str(row["status"]),
        "title": str(row["title"]),
        "original_filename": str(row["original_filename"]),
        "display_path": str(row["display_path"]),
        "mime_type": str(row["mime_type"]),
        "size_bytes": int(row["size_bytes"] or 0),
        "page_count": int(row["page_count"] or 0),
        "sender": str(row["sender"] or ""),
        "doc_date": str(row["doc_date"] or ""),
        "amount": float(row["amount"]) if row["amount"] is not None else None,
        "currency": str(row["currency"] or ""),
        "category": str(row["category"] or "General"),
        "expiry_date": expiry,
        "days_until_expiry": _days_until(expiry),
        "tags": tags,
        "confidence": float(row["confidence"] or 0.0),
        "suggested_path": str(row["suggested_path"] or ""),
        "notes": str(row["notes"] or ""),
        "ocr_preview": ocr[:240],
        "is_pdf": str(row["mime_type"]) == "application/pdf",
        "can_edit": can_write_paper(who, str(row["owner_id"]), str(row["scope"])),
        "created_at": float(row["created_at"] or 0.0),
        "updated_at": float(row["updated_at"] or 0.0),
        "filed_at": float(row["filed_at"]) if row["filed_at"] is not None else None,
    }
    if include_ocr:
        out["ocr_text"] = ocr
    return out


def _sync_fts(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    conn.execute("DELETE FROM papers_fts WHERE paper_id = ?", (row["id"],))
    tags_str = " ".join(_parse_tags(row.get("tags")))
    conn.execute(
        "INSERT INTO papers_fts (paper_id, title, sender, category, tags, notes, ocr_text) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            row["id"],
            row.get("title", ""),
            row.get("sender", ""),
            row.get("category", ""),
            tags_str,
            row.get("notes", ""),
            row.get("ocr_text", ""),
        ),
    )


def _fts_query(raw_q: str) -> str:
    tokens = re.findall(r"[\w]+", str(raw_q or ""), re.UNICODE)
    if not tokens:
        return ""
    return " ".join(f'"{tok}"*' for tok in tokens[:12])


# --- Settings -------------------------------------------------------------------------------------


def get_settings(who: Who) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute(
            "SELECT auto_file_enabled, auto_file_threshold, default_scope, share_root FROM papers_settings WHERE user_id = ?",
            (who.uid,),
        ).fetchone()
    if row is None:
        return {
            "auto_file_enabled": False,
            "auto_file_threshold": DEFAULT_AUTO_FILE_THRESHOLD,
            "default_scope": "personal",
            "share_root": "",
            "categories": list(proc.CATEGORIES),
            "pdf_tools_available": proc.pdf_tools_available(),
            "can_write_household": can_write_scope(who, "household"),
        }
    return {
        "auto_file_enabled": bool(row["auto_file_enabled"]),
        "auto_file_threshold": float(row["auto_file_threshold"]),
        "default_scope": str(row["default_scope"] or "personal"),
        "share_root": str(row["share_root"] or ""),
        "categories": list(proc.CATEGORIES),
        "pdf_tools_available": proc.pdf_tools_available(),
        "can_write_household": can_write_scope(who, "household"),
    }


def update_settings(
    who: Who,
    *,
    principal: Any = None,
    auto_file_enabled: bool | None = None,
    auto_file_threshold: float | None = None,
    default_scope: str | None = None,
    share_root: str | None = None,
) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    cur = get_settings(who)
    new_auto = cur["auto_file_enabled"] if auto_file_enabled is None else bool(auto_file_enabled)
    new_thresh = cur["auto_file_threshold"] if auto_file_threshold is None else float(auto_file_threshold)
    if not (0.5 <= new_thresh <= 1.0):
        raise PapersError(400, "Auto-file threshold must be between 0.50 and 1.00.")
    new_scope = cur["default_scope"] if default_scope is None else str(default_scope)
    if new_scope not in ("personal", "household"):
        raise PapersError(400, "Default scope must be 'personal' or 'household'.")
    if new_scope == "household" and not can_write_scope(who, "household"):
        raise PapersError(403, "Kids have read-only access to Household papers.")
    new_root = cur["share_root"] if share_root is None else str(share_root).strip()
    if new_root:
        if os.path.islink(new_root):
            raise PapersError(400, "Symbolic links are not allowed as a share folder.")
        allowed = _allowed_share_roots()
        matched_root, resolved = _match_root_no_symlink(new_root, allowed)
        if not matched_root or not resolved:
            raise PapersError(400, "Share folder must be inside an allowed storage root.")
        _enforce_share_access(resolved, principal, write=True)
        new_root = resolved
    with _WRITE_LOCK, _db(write=True) as conn:
        conn.execute(
            """INSERT INTO papers_settings (user_id, auto_file_enabled, auto_file_threshold, default_scope, share_root, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET
                   auto_file_enabled = excluded.auto_file_enabled,
                   auto_file_threshold = excluded.auto_file_threshold,
                   default_scope = excluded.default_scope,
                   share_root = excluded.share_root,
                   updated_at = excluded.updated_at""",
            (who.uid, int(new_auto), round(new_thresh, 2), new_scope, new_root, time.time()),
        )
    return get_settings(who)


# --- Share root, symlink & ACL containment (ONLY invoked on write/file/download/delete) -----------


def _allowed_share_roots() -> list[str]:
    from backend import config

    roots = [
        str(r)
        for r in [getattr(config, "POOL_PATH", "") or "", *(getattr(config, "ALLOWED_BROWSE_ROOTS", []) or [])]
        if r
    ]
    seen: list[str] = []
    for r in roots:
        if r not in seen:
            seen.append(r)
    return seen


def _all_allowed_file_roots() -> list[str]:
    return [INBOX_DIR, FILED_FALLBACK_DIR, *_allowed_share_roots()]


def _is_internal_papers_dir(path: str) -> bool:
    """True when `path` lies inside Kiboto's own DATA_DIR/papers_inbox or DATA_DIR/papers_filed."""
    for base in (INBOX_DIR, FILED_FALLBACK_DIR):
        if resolve_within(path, [base]) is not None and no_link_below(base, path):
            return True
    return False


def _enforce_share_access(path: str, principal: Any, *, write: bool) -> None:
    """Enforces Files-share ACLs and system/encrypted-mount guards for paths outside DATA_DIR/papers_*."""
    if _is_internal_papers_dir(path):
        return
    if principal is None:
        raise PapersError(403, "Share access requires an authenticated user.")
    from fastapi import HTTPException

    from backend.services import path_access

    try:
        path_access.refuse_encrypted_mount(path)
        path_access.refuse_system_folder(path)
        path_access.check_user_path_access(path, principal, write=write)
    except HTTPException as exc:
        raise PapersError(exc.status_code, str(exc.detail)) from exc


def _match_root_no_symlink(path: str, roots: list[str]) -> tuple[str | None, str | None]:
    """Finds a root containing `path` with NO symlinks along the relative path below that root."""
    if not path or os.path.islink(path):
        return None, None
    saw_symlink = False
    for root in roots:
        if not root:
            continue
        resolved = resolve_within(path, [root])
        if resolved is None:
            continue
        if not no_link_below(root, path):
            saw_symlink = True
            continue
        return root, resolved
    if saw_symlink:
        raise PapersError(400, "Symbolic links are not allowed.")
    return None, None


def _verified_stored_path(path: str, *, principal: Any = None, write: bool = False) -> str:
    """Verifies `path` is a non-symlink regular file inside allowed roots and enforces share ACLs."""
    if not path:
        raise PapersError(404, "Document file could not be found.")
    if os.path.islink(path):
        raise PapersError(400, "Symbolic links are not allowed.")
    matched_root, resolved = _match_root_no_symlink(path, _all_allowed_file_roots())
    if not matched_root or not resolved or not os.path.isfile(resolved):
        raise PapersError(404, "Document file could not be found.")
    _enforce_share_access(resolved, principal, write=write)
    return resolved


def _usable_share_root(candidate: str, allowed: list[str], principal: Any) -> str | None:
    """Returns canonical `candidate` only when it is an authorized, writable, non-system share folder."""
    if not candidate or os.path.islink(candidate):
        return None
    try:
        matched, resolved = _match_root_no_symlink(candidate, allowed)
    except PapersError:
        return None
    if not matched or not resolved or not os.path.isdir(resolved) or not os.access(resolved, os.W_OK):
        return None
    try:
        _enforce_share_access(resolved, principal, write=True)
    except PapersError:
        return None
    return resolved


def _resolve_filing_root(who: Who, scope: str, *, principal: Any = None, configured_root: str = "") -> str:
    """Chooses an authorized share root for filing binaries, falling back to DATA_DIR/papers_filed."""
    allowed = _allowed_share_roots()
    if configured_root and allowed:
        ok = _usable_share_root(configured_root, allowed, principal)
        if ok:
            return ok
    username = str(getattr(principal, "username", "") or "")
    if scope == "personal" and username and allowed:
        try:
            from backend.users_db import get_user_by_username

            rec = get_user_by_username(username) or {}
            home = str(rec.get("home_directory") or "")
            if home:
                ok_home = _usable_share_root(home, allowed, principal)
                if ok_home:
                    return ok_home
        except (OSError, sqlite3.Error, RuntimeError, ValueError, KeyError):
            ignored("papers_store.resolve_filing_root.home")
    for root in allowed:
        ok_root = _usable_share_root(root, allowed, principal)
        if ok_root:
            return ok_root
    os.makedirs(FILED_FALLBACK_DIR, exist_ok=True)
    return os.path.realpath(FILED_FALLBACK_DIR)


def _unique_target_path(base_root: str, rel_dir: str, safe_name: str) -> tuple[str, str]:
    """Resolves a collision-free destination inside `base_root` with strict traversal & symlink guards."""
    dest_dir_raw = os.path.join(base_root, rel_dir)
    resolved_dir = resolve_within(dest_dir_raw, [base_root])
    if not resolved_dir:
        raise PapersError(400, "Target filing folder lies outside the allowed storage root.")
    owned.make_dirs(resolved_dir)
    if not no_link_below(base_root, resolved_dir):
        raise PapersError(400, "Target filing folder contains a disallowed symbolic link.")

    stem, ext = os.path.splitext(safe_name)
    candidate_name = safe_name
    for idx in range(0, 500):
        if idx > 0:
            candidate_name = f"{stem}-{idx}{ext}"
        cand_raw = os.path.join(resolved_dir, candidate_name)
        resolved_target = resolve_within(cand_raw, [base_root])
        if not resolved_target or not no_link_below(base_root, resolved_target):
            raise PapersError(400, "Target file path lies outside the allowed storage root.")
        if not os.path.lexists(resolved_target):
            rel_display = os.path.relpath(resolved_target, os.path.realpath(base_root)).replace(os.sep, "/")
            return resolved_target, rel_display
    raise PapersError(409, "Could not find an unused filename in the filing folder.")


def _move_file_atomically(src_path: str, base_root: str, dest_path: str) -> None:
    """Moves or copies `src_path` atomically (with fsync) to `dest_path` and applies share folder ownership."""
    parent = os.path.dirname(dest_path)
    fd, tmp_path = tempfile.mkstemp(prefix=".papers-file-", suffix=".tmp", dir=parent)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as dst_fh, open(src_path, "rb") as src_fh:
            shutil.copyfileobj(src_fh, dst_fh)
            dst_fh.flush()
            os.fsync(dst_fh.fileno())
        os.replace(tmp_path, dest_path)
        replaced = True
        owned.below(base_root, dest_path)
    finally:
        if not replaced:
            try:
                if os.path.lexists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                ignored("papers_store.move_file.cleanup")
    if os.path.realpath(src_path) != os.path.realpath(dest_path):
        try:
            os.unlink(src_path)
        except OSError:
            ignored("papers_store.move_file.unlink_src")


# --- Queries (100% SQLite on system disk, zero HDD wakes) -----------------------------------------


def list_papers(
    who: Who,
    *,
    view: str = "all",
    scope: str = "all",
    category: str = "",
    q: str = "",
    expiring_days: int = 90,
) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    if view not in ("inbox", "filed", "expiring", "all"):
        raise PapersError(400, "Invalid view filter.")
    if scope not in ("personal", "household", "all"):
        raise PapersError(400, "Invalid scope filter.")

    cutoff_iso = (datetime.date.today() + datetime.timedelta(days=max(1, int(expiring_days)))).isoformat()

    scope_sql, scope_params = _visibility_clause(who, scope)

    with _db(write=False) as conn:
        counts = _view_counts(conn, who, scope, cutoff_iso)
        cats_rows = conn.execute(
            f"SELECT DISTINCT p.category FROM papers p WHERE {scope_sql} ORDER BY p.category",
            scope_params,
        ).fetchall()
        used_categories = [str(r["category"]) for r in cats_rows if r["category"]]

        where_parts = [scope_sql]
        params: list[Any] = list(scope_params)

        if view == "inbox":
            where_parts.append("p.status = 'inbox'")
        elif view == "filed":
            where_parts.append("p.status = 'filed'")
        elif view == "expiring":
            where_parts.append("p.expiry_date != '' AND p.expiry_date <= ?")
            params.append(cutoff_iso)

        if category and category.strip():
            where_parts.append("p.category = ?")
            params.append(category.strip())

        fts_expr = _fts_query(q)
        if fts_expr:
            sql = (
                "SELECT p.* FROM papers p "
                "JOIN papers_fts f ON f.paper_id = p.id "
                f"WHERE {' AND '.join(where_parts)} AND papers_fts MATCH ? "
                "ORDER BY bm25(papers_fts), p.updated_at DESC LIMIT 200"
            )
            params.append(fts_expr)
        elif view == "expiring":
            sql = f"SELECT p.* FROM papers p WHERE {' AND '.join(where_parts)} ORDER BY p.expiry_date ASC, p.updated_at DESC LIMIT 200"
        else:
            sql = f"SELECT p.* FROM papers p WHERE {' AND '.join(where_parts)} ORDER BY p.updated_at DESC LIMIT 200"

        rows = conn.execute(sql, params).fetchall()

    items = [_row_to_dict(r, who, include_ocr=False) for r in rows]
    return {
        "items": items,
        "counts": counts,
        "categories": used_categories,
        "all_categories": list(proc.CATEGORIES),
        "settings": get_settings(who),
    }


def _visibility_clause(who: Who, scope: str) -> tuple[str, list[Any]]:
    if scope == "personal":
        return "(p.scope = 'personal' AND p.owner_id = ?)", [who.uid]
    if scope == "household":
        return "(p.scope = 'household')", []
    return "((p.scope = 'personal' AND p.owner_id = ?) OR p.scope = 'household')", [who.uid]


def _view_counts(conn: sqlite3.Connection, who: Who, scope: str, cutoff_iso: str) -> dict[str, int]:
    scope_sql, params = _visibility_clause(who, scope)
    row = conn.execute(
        f"""SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN p.status = 'inbox' THEN 1 ELSE 0 END) AS inbox,
                SUM(CASE WHEN p.status = 'filed' THEN 1 ELSE 0 END) AS filed,
                SUM(CASE WHEN p.expiry_date != '' AND p.expiry_date <= ? THEN 1 ELSE 0 END) AS expiring
            FROM papers p WHERE {scope_sql}""",
        [cutoff_iso, *params],
    ).fetchone()
    return {
        "all": int(row["total"] or 0),
        "inbox": int(row["inbox"] or 0),
        "filed": int(row["filed"] or 0),
        "expiring": int(row["expiring"] or 0),
    }


def get_paper(who: Who, paper_id: str) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(row, who, include_ocr=True)


def get_download_info(who: Who, paper_id: str, *, principal: Any = None) -> tuple[str, str, str]:
    """Returns (verified_file_path, mime_type, download_filename)."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(404, "Paper not found.")
    path = _verified_stored_path(str(row["stored_path"]), principal=principal, write=False)
    safe_name = proc.sanitize_filename(str(row["original_filename"]))
    return path, str(row["mime_type"]), safe_name


# --- Mutations ------------------------------------------------------------------------------------


def upload_paper(
    who: Who,
    *,
    filename: str,
    content: bytes,
    content_type: str = "",
    scope: str = "personal",
    title_override: str = "",
    principal: Any = None,
) -> tuple[dict[str, Any], bool]:
    """Validates and saves a document to inbox, extracts text/metadata, and optionally auto-files."""
    if not can_write_scope(who, scope):
        raise PapersError(403, "You do not have permission to add papers in this scope.")
    try:
        ext, mime = proc.validate_upload(filename, content, content_type)
    except ValueError as exc:
        raise PapersError(400, str(exc)) from exc

    paper_id = uuid.uuid4().hex[:16]
    safe_name = proc.sanitize_filename(filename, ext)
    os.makedirs(INBOX_DIR, exist_ok=True)
    inbox_path_raw = os.path.join(INBOX_DIR, f"{paper_id}_{safe_name}")
    inbox_path = resolve_within(inbox_path_raw, [INBOX_DIR])
    if not inbox_path:
        raise PapersError(400, "Invalid upload destination.")

    fd, tmp_path = tempfile.mkstemp(prefix=".inbox-", suffix=".tmp", dir=INBOX_DIR)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, inbox_path)
        replaced = True
    finally:
        if not replaced:
            try:
                if os.path.lexists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                ignored("papers_store.upload.cleanup_tmp")

    saved_db = False
    try:
        ocr_text, page_count = proc.extract_text_and_pages(inbox_path, ext)
        meta = proc.extract_metadata(ocr_text, safe_name, ext)
        now = time.time()
        title = (title_override or "").strip()[:160] or str(meta["title"])
        record: dict[str, Any] = {
            "id": paper_id,
            "owner_id": who.uid,
            "scope": scope,
            "status": "inbox",
            "title": title,
            "original_filename": safe_name,
            "stored_path": inbox_path,
            "display_path": f"Inbox/{safe_name}",
            "mime_type": mime,
            "size_bytes": len(content),
            "page_count": page_count,
            "sender": str(meta["sender"]),
            "doc_date": str(meta["doc_date"]),
            "amount": meta["amount"],
            "currency": str(meta["currency"]),
            "category": str(meta["category"]),
            "expiry_date": str(meta["expiry_date"]),
            "tags": list(meta["tags"]),
            "ocr_text": ocr_text,
            "confidence": float(meta["confidence"]),
            "suggested_path": str(meta["suggested_path"]),
            "notes": "",
            "created_at": now,
            "updated_at": now,
            "filed_at": None,
        }

        with _WRITE_LOCK, _db(write=True) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM papers WHERE owner_id = ?", (who.uid,)).fetchone()[0]
            if int(cnt) >= MAX_PAPERS_PER_USER:
                raise PapersError(507, "Paper storage limit reached. Delete old papers first.")
            conn.execute(
                """INSERT INTO papers (
                       id, owner_id, scope, status, title, original_filename, stored_path, display_path,
                       mime_type, size_bytes, page_count, sender, doc_date, amount, currency, category,
                       expiry_date, tags, ocr_text, confidence, suggested_path, notes,
                       created_at, updated_at, filed_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record["id"],
                    record["owner_id"],
                    record["scope"],
                    record["status"],
                    record["title"],
                    record["original_filename"],
                    record["stored_path"],
                    record["display_path"],
                    record["mime_type"],
                    record["size_bytes"],
                    record["page_count"],
                    record["sender"],
                    record["doc_date"],
                    record["amount"],
                    record["currency"],
                    record["category"],
                    record["expiry_date"],
                    json.dumps(record["tags"]),
                    record["ocr_text"],
                    record["confidence"],
                    record["suggested_path"],
                    record["notes"],
                    record["created_at"],
                    record["updated_at"],
                    record["filed_at"],
                ),
            )
            _sync_fts(conn, record)
        saved_db = True
    finally:
        if not saved_db:
            try:
                if os.path.lexists(inbox_path):
                    os.unlink(inbox_path)
            except OSError:
                ignored("papers_store.upload.cleanup_inbox")

    settings = get_settings(who)
    if settings["auto_file_enabled"] and float(record["confidence"]) >= float(settings["auto_file_threshold"]):
        filed = file_paper(who, paper_id, updates={}, principal=principal)
        return filed, True

    return get_paper(who, paper_id), False


def update_paper(who: Who, paper_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Updates metadata fields on an inbox or filed paper."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _WRITE_LOCK, _db(write=True) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(404, "Paper not found.")
        if not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(403, "You have read-only access to this paper.")

        new_scope = str(updates.get("scope") or row["scope"])
        if new_scope not in ("personal", "household"):
            raise PapersError(400, "Invalid scope.")
        if new_scope != row["scope"]:
            if not can_write_scope(who, new_scope):
                raise PapersError(403, "You cannot move papers into Household.")
            if str(row["scope"]) == "household" and new_scope == "personal" and str(row["owner_id"]) != who.uid:
                raise PapersError(403, "Only the person who added a Household paper can move it to Personal.")

        title = (
            str(updates["title"]).strip()[:160]
            if "title" in updates and updates["title"] is not None
            else str(row["title"])
        )
        if not title:
            raise PapersError(400, "Title cannot be empty.")
        sender = (
            str(updates["sender"]).strip()[:120]
            if "sender" in updates and updates["sender"] is not None
            else str(row["sender"])
        )
        doc_date = (
            _validate_iso_date(updates["doc_date"])
            if "doc_date" in updates and updates["doc_date"] is not None
            else str(row["doc_date"])
        )
        expiry_date = (
            _validate_iso_date(updates["expiry_date"])
            if "expiry_date" in updates and updates["expiry_date"] is not None
            else str(row["expiry_date"])
        )
        category = (
            proc.sanitize_segment(str(updates["category"]), "General")
            if "category" in updates and updates["category"] is not None
            else str(row["category"])
        )
        currency = (
            str(updates["currency"]).strip().upper()[:8]
            if "currency" in updates and updates["currency"] is not None
            else str(row["currency"])
        )
        notes = (
            str(updates["notes"]).strip()[:8000]
            if "notes" in updates and updates["notes"] is not None
            else str(row["notes"])
        )
        tags = (
            _parse_tags(updates["tags"])
            if "tags" in updates and updates["tags"] is not None
            else _parse_tags(row["tags"])
        )

        if "amount" in updates:
            raw_amt = updates["amount"]
            if raw_amt is None or raw_amt == "":
                amount: float | None = None
            else:
                try:
                    amount = round(float(raw_amt), 2)
                except (TypeError, ValueError) as exc:
                    raise PapersError(400, "Invalid amount.") from exc
                if amount < 0:
                    raise PapersError(400, "Amount cannot be negative.")
        else:
            amount = float(row["amount"]) if row["amount"] is not None else None

        suggested = proc.suggest_filing_path(category, doc_date, str(row["original_filename"]))
        now = time.time()
        conn.execute(
            """UPDATE papers SET
                   scope = ?, title = ?, sender = ?, doc_date = ?, amount = ?, currency = ?,
                   category = ?, expiry_date = ?, tags = ?, notes = ?, suggested_path = ?, updated_at = ?
               WHERE id = ?""",
            (
                new_scope,
                title,
                sender,
                doc_date,
                amount,
                currency,
                category,
                expiry_date,
                json.dumps(tags),
                notes,
                suggested,
                now,
                paper_id,
            ),
        )
        _sync_fts(
            conn,
            {
                "id": paper_id,
                "title": title,
                "sender": sender,
                "category": category,
                "tags": tags,
                "notes": notes,
                "ocr_text": str(row["ocr_text"] or ""),
            },
        )
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(updated, who, include_ocr=True)


def file_paper(
    who: Who,
    paper_id: str,
    updates: dict[str, Any] | None = None,
    *,
    principal: Any = None,
) -> dict[str, Any]:
    """1-click Accept & File: applies metadata updates and moves binary atomically into Papers/<YYYY>/<Category>/."""
    if updates:
        update_paper(who, paper_id, updates)

    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")

    with _db(write=False) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(404, "Paper not found.")
    if not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(403, "You have read-only access to this paper.")

    src_path = _verified_stored_path(str(row["stored_path"]), principal=principal, write=True)
    settings = get_settings(who)
    base_root = _resolve_filing_root(
        who,
        str(row["scope"]),
        principal=principal,
        configured_root=str(settings["share_root"]),
    )

    doc_date = str(row["doc_date"] or "")
    year = doc_date[:4] if len(doc_date) >= 4 and doc_date[:4].isdigit() else str(datetime.date.today().year)
    safe_cat = proc.sanitize_segment(str(row["category"] or "General"), "General")
    safe_name = proc.sanitize_filename(str(row["original_filename"]))
    rel_dir = os.path.join("Papers", year, safe_cat)

    dest_path, rel_display = _unique_target_path(base_root, rel_dir, safe_name)
    _enforce_share_access(dest_path, principal, write=True)
    _move_file_atomically(src_path, base_root, dest_path)

    now = time.time()
    with _WRITE_LOCK, _db(write=True) as conn:
        conn.execute(
            """UPDATE papers SET status = 'filed', stored_path = ?, display_path = ?,
               suggested_path = ?, filed_at = ?, updated_at = ? WHERE id = ?""",
            (dest_path, rel_display, rel_display, now, now, paper_id),
        )
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(updated, who, include_ocr=True)


def delete_paper(who: Who, paper_id: str, *, principal: Any = None) -> None:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    unlink_path: str | None = None
    with _WRITE_LOCK, _db(write=True) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(404, "Paper not found.")
        if not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(403, "You have read-only access to this paper.")
        stored_path = str(row["stored_path"] or "")
        if stored_path and os.path.lexists(stored_path):
            if os.path.islink(stored_path):
                raise PapersError(400, "Symbolic links are not allowed.")
            matched_root, resolved = _match_root_no_symlink(stored_path, _all_allowed_file_roots())
            if matched_root and resolved:
                _enforce_share_access(resolved, principal, write=True)
                if os.path.isfile(resolved):
                    unlink_path = resolved
        conn.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
        conn.execute("DELETE FROM papers_fts WHERE paper_id = ?", (paper_id,))
    if unlink_path and not os.path.islink(unlink_path) and os.path.isfile(unlink_path):
        try:
            os.unlink(unlink_path)
        except OSError as exc:
            logger.debug("[Papers] Could not remove stored file on delete: %s", exc)


# --- PDF Tools ------------------------------------------------------------------------------------


def rotate_paper(who: Who, paper_id: str, angle: int, *, principal: Any = None) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(404, "Paper not found.")
    if not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(403, "You have read-only access to this paper.")
    if str(row["mime_type"]) != "application/pdf":
        raise PapersError(400, "Only PDF documents can be rotated.")
    path = _verified_stored_path(str(row["stored_path"]), principal=principal, write=True)
    try:
        pages, size = proc.rotate_pdf(path, angle)
    except proc.PdfToolsUnavailable as exc:
        raise PapersError(501, str(exc)) from exc
    except ValueError as exc:
        raise PapersError(400, str(exc)) from exc

    with _WRITE_LOCK, _db(write=True) as conn:
        conn.execute(
            "UPDATE papers SET page_count = ?, size_bytes = ?, updated_at = ? WHERE id = ?",
            (pages, size, time.time(), paper_id),
        )
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(updated, who, include_ocr=True)


def merge_papers(
    who: Who,
    paper_ids: list[str],
    title: str,
    scope: str = "personal",
    *,
    principal: Any = None,
) -> dict[str, Any]:
    if not can_write_scope(who, scope):
        raise PapersError(403, "You do not have permission to create papers in this scope.")
    clean_ids = [str(pid).strip() for pid in paper_ids if str(pid).strip()]
    if len(clean_ids) < 2 or len(clean_ids) > MAX_MERGE_DOCS:
        raise PapersError(400, f"Select between 2 and {MAX_MERGE_DOCS} PDF documents to merge.")

    src_paths: list[str] = []
    with _db(write=False) as conn:
        for pid in clean_ids:
            row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
            if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
                raise PapersError(404, "One or more selected papers were not found.")
            if str(row["mime_type"]) != "application/pdf":
                raise PapersError(400, "All selected documents must be PDFs to merge.")
            src_paths.append(_verified_stored_path(str(row["stored_path"]), principal=principal, write=False))

    clean_title = (title or "").strip()[:160] or "Merged document"
    new_id = uuid.uuid4().hex[:16]
    safe_name = proc.sanitize_filename(f"{clean_title}.pdf", ".pdf")
    os.makedirs(INBOX_DIR, exist_ok=True)
    out_path = resolve_within(os.path.join(INBOX_DIR, f"{new_id}_{safe_name}"), [INBOX_DIR])
    if not out_path:
        raise PapersError(400, "Invalid output destination.")

    try:
        pages, size = proc.merge_pdfs(src_paths, out_path)
    except proc.PdfToolsUnavailable as exc:
        raise PapersError(501, str(exc)) from exc
    except ValueError as exc:
        raise PapersError(400, str(exc)) from exc

    return _insert_derived_pdf(
        who,
        paper_id=new_id,
        scope=scope,
        title=clean_title,
        safe_name=safe_name,
        stored_path=out_path,
        size_bytes=size,
        page_count=pages,
    )


def split_paper(
    who: Who,
    paper_id: str,
    pages_spec: str,
    title: str = "",
    *,
    principal: Any = None,
) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(404, "Paper not found.")
    scope = str(row["scope"])
    if not can_write_scope(who, scope):
        raise PapersError(403, "You have read-only access to this scope.")
    if str(row["mime_type"]) != "application/pdf":
        raise PapersError(400, "Only PDF documents can be split.")

    src_path = _verified_stored_path(str(row["stored_path"]), principal=principal, write=False)
    clean_title = (title or "").strip()[:160] or f"{row['title']} ({pages_spec.strip()})"
    new_id = uuid.uuid4().hex[:16]
    safe_name = proc.sanitize_filename(f"{clean_title}.pdf", ".pdf")
    os.makedirs(INBOX_DIR, exist_ok=True)
    out_path = resolve_within(os.path.join(INBOX_DIR, f"{new_id}_{safe_name}"), [INBOX_DIR])
    if not out_path:
        raise PapersError(400, "Invalid output destination.")

    try:
        pages, size = proc.split_pdf(src_path, pages_spec, out_path)
    except proc.PdfToolsUnavailable as exc:
        raise PapersError(501, str(exc)) from exc
    except ValueError as exc:
        raise PapersError(400, str(exc)) from exc

    return _insert_derived_pdf(
        who,
        paper_id=new_id,
        scope=scope,
        title=clean_title,
        safe_name=safe_name,
        stored_path=out_path,
        size_bytes=size,
        page_count=pages,
        defaults={
            "sender": str(row["sender"] or ""),
            "category": str(row["category"] or "General"),
            "doc_date": str(row["doc_date"] or ""),
        },
    )


def _insert_derived_pdf(
    who: Who,
    *,
    paper_id: str,
    scope: str,
    title: str,
    safe_name: str,
    stored_path: str,
    size_bytes: int,
    page_count: int,
    defaults: dict[str, str] | None = None,
) -> dict[str, Any]:
    saved_db = False
    try:
        ocr_text, _ = proc.extract_text_and_pages(stored_path, ".pdf")
        meta = proc.extract_metadata(ocr_text, safe_name, ".pdf")
        sender = str(meta["sender"] or (defaults or {}).get("sender", ""))
        category = str(
            meta["category"] if meta["category"] != "General" else (defaults or {}).get("category", "General")
        )
        doc_date = str(meta["doc_date"] or (defaults or {}).get("doc_date", ""))
        suggested = proc.suggest_filing_path(category, doc_date, safe_name, ".pdf")
        now = time.time()
        record: dict[str, Any] = {
            "id": paper_id,
            "owner_id": who.uid,
            "scope": scope,
            "status": "inbox",
            "title": title,
            "original_filename": safe_name,
            "stored_path": stored_path,
            "display_path": f"Inbox/{safe_name}",
            "mime_type": "application/pdf",
            "size_bytes": size_bytes,
            "page_count": page_count,
            "sender": sender,
            "doc_date": doc_date,
            "amount": meta["amount"],
            "currency": str(meta["currency"]),
            "category": category,
            "expiry_date": str(meta["expiry_date"]),
            "tags": list(meta["tags"]),
            "ocr_text": ocr_text,
            "confidence": float(meta["confidence"]),
            "suggested_path": suggested,
            "notes": "",
            "created_at": now,
            "updated_at": now,
            "filed_at": None,
        }
        with _WRITE_LOCK, _db(write=True) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM papers WHERE owner_id = ?", (who.uid,)).fetchone()[0]
            if int(cnt) >= MAX_PAPERS_PER_USER:
                raise PapersError(507, "Paper storage limit reached. Delete old papers first.")
            conn.execute(
                """INSERT INTO papers (
                       id, owner_id, scope, status, title, original_filename, stored_path, display_path,
                       mime_type, size_bytes, page_count, sender, doc_date, amount, currency, category,
                       expiry_date, tags, ocr_text, confidence, suggested_path, notes,
                       created_at, updated_at, filed_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record["id"],
                    record["owner_id"],
                    record["scope"],
                    record["status"],
                    record["title"],
                    record["original_filename"],
                    record["stored_path"],
                    record["display_path"],
                    record["mime_type"],
                    record["size_bytes"],
                    record["page_count"],
                    record["sender"],
                    record["doc_date"],
                    record["amount"],
                    record["currency"],
                    record["category"],
                    record["expiry_date"],
                    json.dumps(record["tags"]),
                    record["ocr_text"],
                    record["confidence"],
                    record["suggested_path"],
                    record["notes"],
                    record["created_at"],
                    record["updated_at"],
                    record["filed_at"],
                ),
            )
            _sync_fts(conn, record)
        saved_db = True
    finally:
        if not saved_db:
            try:
                if os.path.lexists(stored_path) and not os.path.islink(stored_path):
                    os.unlink(stored_path)
            except OSError:
                ignored("papers_store.insert_derived_pdf.cleanup")
    return get_paper(who, paper_id)
