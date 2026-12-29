"""System-disk SQLite store + Files share archiving for the Wave 2 Papers app.

Architecture invariants:
- All metadata, OCR text, tags, custom fields, ASN, SHA-256 hashes, rules, saved views,
  expiry dates, and FTS5 search live in `DATA_DIR/papers.db` (WAL mode, system disk) so
  browsing, filtering, summary analytics, duplicate checks, metadata-only rule/reprocess runs,
  CSV export, expiry alerts, and searching NEVER wake sleeping HDDs.
- Uploaded binaries stage in `DATA_DIR/papers_inbox` (0o600) and move/copy atomically on
  filing into `Papers/<YYYY>/<Category>/<safe_filename>` inside a user-authorized Files share
  (resolved strictly via `backend.fsutil.resolve_within` + `no_link_below`, checked with
  `path_access.check_user_path_access` / `refuse_system_folder` / `refuse_encrypted_mount`,
  and chowned via `backend.owned`), falling back gracefully to `DATA_DIR/papers_filed` when
  no authorized share root is mounted.
- Access & privacy: guests excluded (403); personal scope strictly isolated per `user_id`
  (even admins cannot see another person's personal papers); household scope readable by
  all signed-in family members, kids read-only (403 on writes).
- Never log document titles, senders, amounts, OCR text, rule match strings, or custom field values.
"""

from __future__ import annotations

import contextlib
import csv
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
import uuid
import zipfile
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
_DEFAULT_THUMBS_DIR = os.path.join(DATA_DIR, "papers_thumbs")
THUMBS_DIR = _DEFAULT_THUMBS_DIR
MAX_THUMBS_CACHE_BYTES = 200 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

DEFAULT_AUTO_FILE_THRESHOLD = 0.85
MAX_PAPERS_PER_USER = 25_000
MAX_MERGE_DOCS = 20
MAX_BULK_DOCS = 100
MAX_RULES_PER_USER = 100
MAX_VIEWS_PER_USER = 30
MAX_ASN = 9_999_999
MAX_CUSTOM_FIELDS = 12
MAX_CUSTOM_KEY_LEN = 40
MAX_CUSTOM_VAL_LEN = 200
MAX_FACETS = 50
MAX_EXPORT_ZIP_BYTES = 200 * 1024 * 1024  # 200 MB

RULE_MATCH_FIELDS: tuple[str, ...] = ("any", "title", "sender", "filename", "ocr_text")
RULE_MATCH_MODES: tuple[str, ...] = ("contains", "all_words", "any_word", "exact")
SORT_FIELDS: tuple[str, ...] = ("updated", "doc_date", "amount", "expiry_date", "title", "asn")
BULK_ACTIONS: tuple[str, ...] = ("file", "update", "tag_add", "tag_remove", "delete")

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "asn",
    "title",
    "sender",
    "category",
    "doc_date",
    "amount",
    "currency",
    "expiry_date",
    "status",
    "scope",
    "tags",
    "custom_fields",
    "display_path",
    "original_filename",
    "notes",
)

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
        sha256 TEXT NOT NULL DEFAULT '',
        asn INTEGER,
        custom_fields TEXT NOT NULL DEFAULT '{}',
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

_MIGRATION_TABLES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS papers_sha256 ON papers (sha256)",
    "CREATE INDEX IF NOT EXISTS papers_asn ON papers (asn)",
    """CREATE TABLE IF NOT EXISTS papers_rules (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        priority INTEGER NOT NULL DEFAULT 100,
        match_field TEXT NOT NULL DEFAULT 'any',
        match_mode TEXT NOT NULL DEFAULT 'contains',
        match_text TEXT NOT NULL,
        set_sender TEXT NOT NULL DEFAULT '',
        set_category TEXT NOT NULL DEFAULT '',
        add_tags TEXT NOT NULL DEFAULT '[]',
        set_scope TEXT NOT NULL DEFAULT '',
        auto_file INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS papers_rules_owner ON papers_rules (owner_id, priority, created_at)",
    """CREATE TABLE IF NOT EXISTS papers_views (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL,
        filters TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS papers_views_owner ON papers_views (owner_id, created_at DESC)",
)


class PapersError(Exception):
    """Domain error with an HTTP status code, user-safe message, and optional extra body fields."""

    def __init__(
        self,
        status: int,
        detail: str,
        *,
        error: str | None = None,
        extra: dict[str, Any] | None = None,
    ):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.error = error
        self.extra = extra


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


def _ensure_migrations(conn: sqlite3.Connection) -> None:
    """Idempotently upgrades legacy papers.db schemas to include sha256, asn, custom_fields, rules, and views."""
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(papers)").fetchall()}
    if "sha256" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN sha256 TEXT NOT NULL DEFAULT ''")
    if "asn" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN asn INTEGER")
    if "custom_fields" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN custom_fields TEXT NOT NULL DEFAULT '{}'")
    for stmt in _MIGRATION_TABLES:
        conn.execute(stmt)


def _needs_migration(conn: sqlite3.Connection) -> bool:
    cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(papers)").fetchall()}
    if not {"sha256", "asn", "custom_fields"}.issubset(cols):
        return True
    tables = {
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('papers_rules', 'papers_views')"
        ).fetchall()
    }
    return len(tables) < 2


_SCHEMA_READY: set[tuple[str, int]] = set()


def _file_key(path: str) -> tuple[str, int]:
    abs_p = os.path.abspath(path)
    try:
        ino = os.stat(abs_p).st_ino
    except OSError:
        ino = 0
    return (abs_p, ino)


def _ensure_schema() -> None:
    """Initializes or migrates the database once per `(abs_path, st_ino)` under `_WRITE_LOCK`."""
    key = _file_key(DB_PATH)
    if key[1] != 0 and key in _SCHEMA_READY:
        return
    from backend.sqlite_conn import connect

    with _WRITE_LOCK:
        key = _file_key(DB_PATH)
        if key[1] != 0 and key in _SCHEMA_READY:
            return
        conn: sqlite3.Connection = connect("papers", DB_PATH, readonly=False)
        try:
            for stmt in SCHEMA:
                conn.execute(stmt)
            _ensure_migrations(conn)
            conn.commit()
        finally:
            conn.close()
        new_key = _file_key(DB_PATH)
        if new_key[1] != 0:
            _SCHEMA_READY.add(new_key)


def _open(write: bool) -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    _ensure_schema()
    return connect("papers", DB_PATH, readonly=not write)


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


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65_536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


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


def _parse_custom_fields(raw_cf: Any, *, strict: bool = False) -> dict[str, str]:
    if raw_cf is None or raw_cf == "":
        return {}
    if isinstance(raw_cf, str):
        try:
            parsed = json.loads(raw_cf)
        except ValueError as exc:
            if strict:
                raise PapersError(400, "Custom fields must be a JSON object.") from exc
            return {}
    elif isinstance(raw_cf, dict):
        parsed = raw_cf
    else:
        if strict:
            raise PapersError(400, "Custom fields must be a key-value mapping.")
        return {}
    if not isinstance(parsed, dict):
        if strict:
            raise PapersError(400, "Custom fields must be a key-value mapping.")
        return {}
    out: dict[str, str] = {}
    for k, v in parsed.items():
        clean_k = re.sub(r"\s+", " ", str(k or "").strip())
        if not clean_k:
            if strict:
                raise PapersError(400, "Custom field name cannot be empty.")
            continue
        if strict and len(clean_k) > MAX_CUSTOM_KEY_LEN:
            raise PapersError(400, f"Custom field names must be {MAX_CUSTOM_KEY_LEN} characters or fewer.")
        clean_k = clean_k[:MAX_CUSTOM_KEY_LEN]
        clean_v = str(v if v is not None else "").strip()
        if strict and len(clean_v) > MAX_CUSTOM_VAL_LEN:
            raise PapersError(400, f"Custom field values must be {MAX_CUSTOM_VAL_LEN} characters or fewer.")
        clean_v = clean_v[:MAX_CUSTOM_VAL_LEN]
        if clean_k not in out and len(out) >= MAX_CUSTOM_FIELDS:
            if strict:
                raise PapersError(400, f"At most {MAX_CUSTOM_FIELDS} custom fields are allowed per paper.")
            break
        out[clean_k] = clean_v
    return out


def _validate_asn(raw_asn: Any) -> int | None:
    if raw_asn is None or raw_asn == "":
        return None
    if isinstance(raw_asn, bool):
        raise PapersError(400, "Archive serial number must be a whole number.")
    try:
        val = int(raw_asn)
    except (TypeError, ValueError) as exc:
        raise PapersError(400, "Archive serial number must be a whole number.") from exc
    if val < 1 or val > MAX_ASN:
        raise PapersError(400, f"Archive serial number must be between 1 and {MAX_ASN}.")
    return val


def _check_asn_unique(
    conn: sqlite3.Connection,
    *,
    owner_id: str,
    scope: str,
    asn: int | None,
    exclude_id: str = "",
) -> None:
    if asn is None:
        return
    if scope == "household":
        row = conn.execute(
            "SELECT id FROM papers WHERE scope = 'household' AND asn = ? AND id != ? LIMIT 1",
            (asn, exclude_id),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id FROM papers WHERE owner_id = ? AND scope = 'personal' AND asn = ? AND id != ? LIMIT 1",
            (owner_id, asn, exclude_id),
        ).fetchone()
    if row is not None:
        raise PapersError(409, f"Archive serial number ASN-{asn} is already in use.")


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


def _validate_year(val: str | None) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if not re.fullmatch(r"\d{4}", s):
        raise PapersError(400, "Year must be a 4-digit year.")
    return s


def _days_until(expiry_date: str) -> int | None:
    if not expiry_date:
        return None
    try:
        target = datetime.date.fromisoformat(expiry_date)
    except ValueError:
        return None
    return (target - datetime.date.today()).days


def _row_to_dict(
    row: sqlite3.Row,
    who: Who,
    *,
    include_ocr: bool = False,
    duplicates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    tags = _parse_tags(row["tags"])
    expiry = str(row["expiry_date"] or "")
    ocr = str(row["ocr_text"] or "")
    keys = row.keys()
    sha = str(row["sha256"] or "") if "sha256" in keys else ""
    raw_asn = row["asn"] if "asn" in keys else None
    asn = int(raw_asn) if raw_asn is not None else None
    custom_fields = _parse_custom_fields(row["custom_fields"] if "custom_fields" in keys else "{}")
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
        "sha256": sha,
        "asn": asn,
        "custom_fields": custom_fields,
        "ocr_preview": ocr[:240],
        "is_pdf": str(row["mime_type"]) == "application/pdf",
        "can_edit": can_write_paper(who, str(row["owner_id"]), str(row["scope"])),
        "created_at": float(row["created_at"] or 0.0),
        "updated_at": float(row["updated_at"] or 0.0),
        "filed_at": float(row["filed_at"]) if row["filed_at"] is not None else None,
    }
    if include_ocr:
        out["ocr_text"] = ocr
    if duplicates is not None:
        out["duplicates"] = duplicates
    return out


def _sync_fts(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    conn.execute("DELETE FROM papers_fts WHERE paper_id = ?", (row["id"],))
    tags_str = " ".join(_parse_tags(row.get("tags")))
    cf = _parse_custom_fields(row.get("custom_fields"))
    cf_str = " ".join(f"{k} {v}" for k, v in cf.items() if k or v)
    asn_val = row.get("asn")
    asn_str = f"ASN-{asn_val} {asn_val}" if asn_val is not None else ""
    notes_indexed = " ".join(part for part in (str(row.get("notes", "") or ""), cf_str, asn_str) if part)
    conn.execute(
        "INSERT INTO papers_fts (paper_id, title, sender, category, tags, notes, ocr_text) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            row["id"],
            row.get("title", ""),
            row.get("sender", ""),
            row.get("category", ""),
            tags_str,
            notes_indexed,
            row.get("ocr_text", ""),
        ),
    )


def _fts_query(raw_q: str) -> str:
    tokens = re.findall(r"[\w]+", str(raw_q or ""), re.UNICODE)
    if not tokens:
        return ""
    return " ".join(f'"{tok}"*' for tok in tokens[:12])


def _find_duplicates(
    conn: sqlite3.Connection,
    who: Who,
    sha256: str,
    *,
    exclude_id: str = "",
) -> list[dict[str, Any]]:
    if not sha256:
        return []
    vis_sql, vis_params = _visibility_clause(who, "all")
    params: list[Any] = [*vis_params, sha256]
    extra_sql = ""
    if exclude_id:
        extra_sql = " AND p.id != ?"
        params.append(exclude_id)
    rows = conn.execute(
        f"""SELECT p.id, p.title, p.status, p.scope, p.display_path, p.doc_date, p.created_at
            FROM papers p
            WHERE {vis_sql} AND p.sha256 = ?{extra_sql}
            ORDER BY p.created_at DESC LIMIT 20""",
        params,
    ).fetchall()
    return [
        {
            "id": str(r["id"]),
            "title": str(r["title"]),
            "status": str(r["status"]),
            "scope": str(r["scope"]),
            "display_path": str(r["display_path"]),
            "doc_date": str(r["doc_date"] or ""),
            "created_at": float(r["created_at"] or 0.0),
        }
        for r in rows
    ]


# --- Settings -------------------------------------------------------------------------------------


def get_settings(who: Who) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute(
            "SELECT auto_file_enabled, auto_file_threshold, default_scope, share_root FROM papers_settings WHERE user_id = ?",
            (who.uid,),
        ).fetchone()
    ocr_st = proc.ocr_engine_status()
    if row is None:
        return {
            "auto_file_enabled": False,
            "auto_file_threshold": DEFAULT_AUTO_FILE_THRESHOLD,
            "default_scope": "personal",
            "share_root": "",
            "categories": list(proc.CATEGORIES),
            "pdf_tools_available": proc.pdf_tools_available(),
            "can_write_household": can_write_scope(who, "household"),
            **ocr_st,
        }
    return {
        "auto_file_enabled": bool(row["auto_file_enabled"]),
        "auto_file_threshold": float(row["auto_file_threshold"]),
        "default_scope": str(row["default_scope"] or "personal"),
        "share_root": str(row["share_root"] or ""),
        "categories": list(proc.CATEGORIES),
        "pdf_tools_available": proc.pdf_tools_available(),
        "can_write_household": can_write_scope(who, "household"),
        **ocr_st,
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


# --- Auto-Matching Rules (pure deterministic matching, zero regex) --------------------------------


def _rule_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "owner_id": str(row["owner_id"]),
        "name": str(row["name"]),
        "enabled": bool(row["enabled"]),
        "priority": int(row["priority"]),
        "match_field": str(row["match_field"]),
        "match_mode": str(row["match_mode"]),
        "match_text": str(row["match_text"]),
        "set_sender": str(row["set_sender"] or ""),
        "set_category": str(row["set_category"] or ""),
        "add_tags": _parse_tags(row["add_tags"]),
        "set_scope": str(row["set_scope"] or ""),
        "auto_file": bool(row["auto_file"]),
        "created_at": float(row["created_at"] or 0.0),
        "updated_at": float(row["updated_at"] or 0.0),
    }


def _validate_rule_payload(who: Who, data: dict[str, Any], *, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    base = existing or {
        "name": "",
        "enabled": True,
        "priority": 100,
        "match_field": "any",
        "match_mode": "contains",
        "match_text": "",
        "set_sender": "",
        "set_category": "",
        "add_tags": [],
        "set_scope": "",
        "auto_file": False,
    }
    name = str(data["name"] if "name" in data and data["name"] is not None else base["name"]).strip()[:100]
    if not name:
        raise PapersError(400, "Rule name cannot be empty.")
    enabled = bool(data["enabled"]) if "enabled" in data and data["enabled"] is not None else bool(base["enabled"])
    raw_prio = data["priority"] if "priority" in data and data["priority"] is not None else base["priority"]
    try:
        priority = int(raw_prio)
    except (TypeError, ValueError) as exc:
        raise PapersError(400, "Rule priority must be an integer.") from exc
    if priority < 0 or priority > 10_000:
        raise PapersError(400, "Rule priority must be between 0 and 10000.")
    match_field = str(
        data["match_field"] if "match_field" in data and data["match_field"] is not None else base["match_field"]
    ).strip()
    if match_field not in RULE_MATCH_FIELDS:
        raise PapersError(400, "Invalid rule match field.")
    match_mode = str(
        data["match_mode"] if "match_mode" in data and data["match_mode"] is not None else base["match_mode"]
    ).strip()
    if match_mode not in RULE_MATCH_MODES:
        raise PapersError(400, "Invalid rule match mode.")
    match_text = str(
        data["match_text"] if "match_text" in data and data["match_text"] is not None else base["match_text"]
    ).strip()[:200]
    if not match_text:
        raise PapersError(400, "Rule match text cannot be empty.")
    set_sender = str(
        data["set_sender"] if "set_sender" in data and data["set_sender"] is not None else base["set_sender"]
    ).strip()[:120]
    raw_cat = str(
        data["set_category"] if "set_category" in data and data["set_category"] is not None else base["set_category"]
    ).strip()
    set_category = proc.sanitize_segment(raw_cat, "General") if raw_cat else ""
    add_tags = (
        _parse_tags(data["add_tags"]) if "add_tags" in data and data["add_tags"] is not None else list(base["add_tags"])
    )
    set_scope = str(
        data["set_scope"] if "set_scope" in data and data["set_scope"] is not None else base["set_scope"]
    ).strip()
    if set_scope not in ("", "personal", "household"):
        raise PapersError(400, "Invalid rule target scope.")
    if set_scope == "household" and not can_write_scope(who, "household"):
        raise PapersError(403, "Kids cannot create rules targeting Household scope.")
    auto_file = (
        bool(data["auto_file"]) if "auto_file" in data and data["auto_file"] is not None else bool(base["auto_file"])
    )
    return {
        "name": name,
        "enabled": enabled,
        "priority": priority,
        "match_field": match_field,
        "match_mode": match_mode,
        "match_text": match_text,
        "set_sender": set_sender,
        "set_category": set_category,
        "add_tags": add_tags,
        "set_scope": set_scope,
        "auto_file": auto_file,
    }


def _norm_match_str(val: str) -> str:
    return " ".join(str(val or "").lower().split())


def _rule_matches(rule: dict[str, Any], doc: dict[str, Any]) -> bool:
    needle = _norm_match_str(rule.get("match_text", ""))
    if not needle:
        return False
    field = str(rule.get("match_field", "any"))
    mode = str(rule.get("match_mode", "contains"))
    if field == "title":
        candidates = [_norm_match_str(str(doc.get("title", "")))]
    elif field == "sender":
        candidates = [_norm_match_str(str(doc.get("sender", "")))]
    elif field == "filename":
        candidates = [_norm_match_str(str(doc.get("original_filename", "")))]
    elif field == "ocr_text":
        candidates = [_norm_match_str(str(doc.get("ocr_text", "")))]
    else:
        candidates = [
            _norm_match_str(str(doc.get("title", ""))),
            _norm_match_str(str(doc.get("sender", ""))),
            _norm_match_str(str(doc.get("original_filename", ""))),
            _norm_match_str(str(doc.get("ocr_text", ""))),
        ]
    joined = " ".join(c for c in candidates if c)
    if not joined:
        return False
    if mode == "exact":
        return any(c == needle for c in candidates if c)
    if mode == "contains":
        return any(needle in c for c in candidates if c)
    words = [w for w in needle.split(" ") if w]
    if not words:
        return False
    if mode == "all_words":
        return all(w in joined for w in words)
    if mode == "any_word":
        return any(w in joined for w in words)
    return False


def _load_enabled_rules(conn: sqlite3.Connection, owner_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT * FROM papers_rules
           WHERE owner_id = ? AND enabled = 1
           ORDER BY priority ASC, created_at ASC""",
        (owner_id,),
    ).fetchall()
    return [_rule_row_to_dict(r) for r in rows]


def _apply_rules_to_record(
    rules: list[dict[str, Any]],
    record: dict[str, Any],
    who: Who,
) -> tuple[bool, bool, bool]:
    """Applies enabled rules in priority order to `record` in place. Returns (matched, changed, auto_file)."""
    matched = False
    changed = False
    want_auto_file = False
    for rule in rules:
        if not _rule_matches(rule, record):
            continue
        matched = True
        if rule["set_sender"] and record.get("sender") != rule["set_sender"]:
            record["sender"] = rule["set_sender"]
            changed = True
        if rule["set_category"] and record.get("category") != rule["set_category"]:
            record["category"] = rule["set_category"]
            changed = True
        if rule["add_tags"]:
            cur_tags = _parse_tags(record.get("tags"))
            merged = list(cur_tags)
            for tag in rule["add_tags"]:
                if tag not in merged and len(merged) < 20:
                    merged.append(tag)
            if merged != cur_tags:
                record["tags"] = merged
                changed = True
        target_scope = str(rule.get("set_scope") or "")
        if target_scope and target_scope != record.get("scope") and can_write_scope(who, target_scope):
            if not (
                record.get("scope") == "household" and target_scope == "personal" and record.get("owner_id") != who.uid
            ):
                record["scope"] = target_scope
                changed = True
        if rule["auto_file"]:
            want_auto_file = True
    if changed:
        record["suggested_path"] = proc.suggest_filing_path(
            str(record.get("category") or "General"),
            str(record.get("doc_date") or ""),
            str(record.get("original_filename") or "document.pdf"),
        )
    return matched, changed, want_auto_file


def list_rules(who: Who) -> list[dict[str, Any]]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        rows = conn.execute(
            "SELECT * FROM papers_rules WHERE owner_id = ? ORDER BY priority ASC, created_at ASC",
            (who.uid,),
        ).fetchall()
    return [_rule_row_to_dict(r) for r in rows]


def create_rule(who: Who, data: dict[str, Any]) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    clean = _validate_rule_payload(who, data)
    rule_id = uuid.uuid4().hex[:16]
    now = time.time()
    with _WRITE_LOCK, _db(write=True) as conn:
        cnt = int(conn.execute("SELECT COUNT(*) FROM papers_rules WHERE owner_id = ?", (who.uid,)).fetchone()[0])
        if cnt >= MAX_RULES_PER_USER:
            raise PapersError(400, f"At most {MAX_RULES_PER_USER} rules are allowed per user.")
        conn.execute(
            """INSERT INTO papers_rules (
                   id, owner_id, name, enabled, priority, match_field, match_mode, match_text,
                   set_sender, set_category, add_tags, set_scope, auto_file, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rule_id,
                who.uid,
                clean["name"],
                int(clean["enabled"]),
                clean["priority"],
                clean["match_field"],
                clean["match_mode"],
                clean["match_text"],
                clean["set_sender"],
                clean["set_category"],
                json.dumps(clean["add_tags"]),
                clean["set_scope"],
                int(clean["auto_file"]),
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM papers_rules WHERE id = ?", (rule_id,)).fetchone()
    if row is None:
        raise PapersError(404, "Rule not found.")
    return _rule_row_to_dict(row)


def update_rule(who: Who, rule_id: str, data: dict[str, Any]) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _WRITE_LOCK, _db(write=True) as conn:
        row = conn.execute("SELECT * FROM papers_rules WHERE id = ? AND owner_id = ?", (rule_id, who.uid)).fetchone()
        if row is None:
            raise PapersError(404, "Rule not found.")
        clean = _validate_rule_payload(who, data, existing=_rule_row_to_dict(row))
        now = time.time()
        conn.execute(
            """UPDATE papers_rules SET
                   name = ?, enabled = ?, priority = ?, match_field = ?, match_mode = ?, match_text = ?,
                   set_sender = ?, set_category = ?, add_tags = ?, set_scope = ?, auto_file = ?, updated_at = ?
               WHERE id = ? AND owner_id = ?""",
            (
                clean["name"],
                int(clean["enabled"]),
                clean["priority"],
                clean["match_field"],
                clean["match_mode"],
                clean["match_text"],
                clean["set_sender"],
                clean["set_category"],
                json.dumps(clean["add_tags"]),
                clean["set_scope"],
                int(clean["auto_file"]),
                now,
                rule_id,
                who.uid,
            ),
        )
        updated = conn.execute("SELECT * FROM papers_rules WHERE id = ?", (rule_id,)).fetchone()
    if updated is None:
        raise PapersError(404, "Rule not found.")
    return _rule_row_to_dict(updated)


def delete_rule(who: Who, rule_id: str) -> None:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _WRITE_LOCK, _db(write=True) as conn:
        cur = conn.execute("DELETE FROM papers_rules WHERE id = ? AND owner_id = ?", (rule_id, who.uid))
        if cur.rowcount == 0:
            raise PapersError(404, "Rule not found.")


def apply_rules_to_inbox(who: Who, *, principal: Any = None) -> dict[str, int]:
    """Runs enabled rules against writable inbox papers. Metadata-only updates never wake storage pools."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    vis_sql, vis_params = _visibility_clause(who, "all")
    to_file: list[str] = []
    matched_count = 0
    updated_count = 0

    with _WRITE_LOCK, _db(write=True) as conn:
        rules = _load_enabled_rules(conn, who.uid)
        if not rules:
            return {"matched": 0, "updated": 0, "filed": 0}
        rows = conn.execute(
            f"SELECT * FROM papers p WHERE {vis_sql} AND p.status = 'inbox' ORDER BY p.created_at ASC",
            vis_params,
        ).fetchall()
        now = time.time()
        for row in rows:
            owner_id = str(row["owner_id"])
            scope = str(row["scope"])
            if not can_write_paper(who, owner_id, scope):
                continue
            rec: dict[str, Any] = {
                "id": str(row["id"]),
                "owner_id": owner_id,
                "scope": scope,
                "title": str(row["title"]),
                "original_filename": str(row["original_filename"]),
                "sender": str(row["sender"] or ""),
                "doc_date": str(row["doc_date"] or ""),
                "category": str(row["category"] or "General"),
                "tags": _parse_tags(row["tags"]),
                "notes": str(row["notes"] or ""),
                "ocr_text": str(row["ocr_text"] or ""),
                "suggested_path": str(row["suggested_path"] or ""),
                "asn": int(row["asn"]) if row["asn"] is not None else None,
                "custom_fields": _parse_custom_fields(row["custom_fields"]),
            }
            matched, changed, want_file = _apply_rules_to_record(rules, rec, who)
            if not matched:
                continue
            matched_count += 1
            if changed:
                if rec["scope"] != scope and rec["asn"] is not None:
                    try:
                        _check_asn_unique(
                            conn,
                            owner_id=owner_id,
                            scope=rec["scope"],
                            asn=rec["asn"],
                            exclude_id=rec["id"],
                        )
                    except PapersError:
                        rec["scope"] = scope
                actual_changed = (
                    rec["scope"] != scope
                    or rec["sender"] != str(row["sender"] or "")
                    or rec["category"] != str(row["category"] or "General")
                    or rec["tags"] != _parse_tags(row["tags"])
                )
                if actual_changed:
                    conn.execute(
                        """UPDATE papers SET
                               scope = ?, sender = ?, category = ?, tags = ?, suggested_path = ?, updated_at = ?
                           WHERE id = ?""",
                        (
                            rec["scope"],
                            rec["sender"],
                            rec["category"],
                            json.dumps(rec["tags"]),
                            rec["suggested_path"],
                            now,
                            rec["id"],
                        ),
                    )
                    _sync_fts(conn, rec)
                    updated_count += 1
            if want_file:
                to_file.append(rec["id"])

    filed_count = 0
    for pid in to_file:
        try:
            file_paper(who, pid, updates=None, principal=principal)
            filed_count += 1
        except PapersError:
            ignored("papers_store.apply_rules.auto_file")
    return {"matched": matched_count, "updated": updated_count, "filed": filed_count}


# --- Saved Smart Views (papers_views) -------------------------------------------------------------

_ALLOWED_VIEW_FILTER_KEYS = frozenset(
    {"view", "scope", "category", "year", "tag", "sender", "has_amount", "duplicates_only", "q", "sort", "order"}
)


def _sanitize_view_filters(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PapersError(400, "Saved view filters must be an object.")
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k not in _ALLOWED_VIEW_FILTER_KEYS or v is None or v == "":
            continue
        if (
            k == "view"
            and v in ("inbox", "filed", "expiring", "all")
            or k == "scope"
            and v in ("personal", "household", "all")
        ):
            out[k] = str(v)
        elif k == "year":
            out[k] = _validate_year(str(v))
        elif k == "sort" and v in SORT_FIELDS or k == "order" and v in ("asc", "desc"):
            out[k] = str(v)
        elif k in ("has_amount", "duplicates_only"):
            out[k] = bool(v)
        elif k in ("category", "tag", "sender", "q"):
            out[k] = str(v).strip()[:120]
    return out


def _view_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    try:
        filters = json.loads(str(row["filters"] or "{}"))
        if not isinstance(filters, dict):
            filters = {}
    except ValueError:
        filters = {}
    return {
        "id": str(row["id"]),
        "owner_id": str(row["owner_id"]),
        "name": str(row["name"]),
        "filters": filters,
        "created_at": float(row["created_at"] or 0.0),
        "updated_at": float(row["updated_at"] or 0.0),
    }


def list_views(who: Who) -> list[dict[str, Any]]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        rows = conn.execute(
            "SELECT * FROM papers_views WHERE owner_id = ? ORDER BY created_at DESC",
            (who.uid,),
        ).fetchall()
    return [_view_row_to_dict(r) for r in rows]


def create_view(who: Who, name: str, filters: dict[str, Any]) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    clean_name = str(name or "").strip()[:80]
    if not clean_name:
        raise PapersError(400, "Saved view name cannot be empty.")
    clean_filters = _sanitize_view_filters(filters)
    view_id = uuid.uuid4().hex[:16]
    now = time.time()
    with _WRITE_LOCK, _db(write=True) as conn:
        cnt = int(conn.execute("SELECT COUNT(*) FROM papers_views WHERE owner_id = ?", (who.uid,)).fetchone()[0])
        if cnt >= MAX_VIEWS_PER_USER:
            raise PapersError(400, f"At most {MAX_VIEWS_PER_USER} saved views are allowed per user.")
        conn.execute(
            "INSERT INTO papers_views (id, owner_id, name, filters, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (view_id, who.uid, clean_name, json.dumps(clean_filters), now, now),
        )
        row = conn.execute("SELECT * FROM papers_views WHERE id = ?", (view_id,)).fetchone()
    if row is None:
        raise PapersError(404, "Saved view not found.")
    return _view_row_to_dict(row)


def delete_view(who: Who, view_id: str) -> None:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _WRITE_LOCK, _db(write=True) as conn:
        cur = conn.execute("DELETE FROM papers_views WHERE id = ? AND owner_id = ?", (view_id, who.uid))
        if cur.rowcount == 0:
            raise PapersError(404, "Saved view not found.")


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
        os.chmod(tmp_path, 0o600)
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


def _visibility_clause(who: Who, scope: str, alias: str = "p") -> tuple[str, list[Any]]:
    if scope == "personal":
        return f"({alias}.scope = 'personal' AND {alias}.owner_id = ?)", [who.uid]
    if scope == "household":
        return f"({alias}.scope = 'household')", []
    return f"(({alias}.scope = 'personal' AND {alias}.owner_id = ?) OR {alias}.scope = 'household')", [who.uid]


def _build_order_sql(view: str, sort: str, order: str, *, has_fts: bool) -> str:
    direction = "ASC" if order == "asc" else "DESC"
    if not sort:
        if has_fts:
            return "bm25(papers_fts), p.updated_at DESC"
        if view == "expiring":
            return "p.expiry_date ASC, p.updated_at DESC"
        return "p.updated_at DESC"
    if sort == "updated":
        return f"p.updated_at {direction}"
    if sort == "doc_date":
        return f"(p.doc_date = '') ASC, p.doc_date {direction}, p.updated_at DESC"
    if sort == "amount":
        return f"(p.amount IS NULL) ASC, p.amount {direction}, p.updated_at DESC"
    if sort == "expiry_date":
        return f"(p.expiry_date = '') ASC, p.expiry_date {direction}, p.updated_at DESC"
    if sort == "title":
        return f"p.title COLLATE NOCASE {direction}, p.updated_at DESC"
    if sort == "asn":
        return f"(p.asn IS NULL) ASC, p.asn {direction}, p.updated_at DESC"
    return "p.updated_at DESC"


def _build_filter_query(
    who: Who,
    *,
    view: str = "all",
    scope: str = "all",
    category: str = "",
    year: str = "",
    tag: str = "",
    sender: str = "",
    has_amount: bool | None = None,
    duplicates_only: bool = False,
    q: str = "",
    expiring_days: int = 90,
    sort: str = "",
    order: str = "desc",
    limit: int | None = 200,
    offset: int = 0,
) -> tuple[str, list[Any], str]:
    if view not in ("inbox", "filed", "expiring", "all"):
        raise PapersError(400, "Invalid view filter.")
    if scope not in ("personal", "household", "all"):
        raise PapersError(400, "Invalid scope filter.")
    if sort and sort not in SORT_FIELDS:
        raise PapersError(400, "Invalid sort field.")
    if order not in ("asc", "desc"):
        raise PapersError(400, "Invalid sort order.")

    clean_year = _validate_year(year)
    cutoff_iso = (datetime.date.today() + datetime.timedelta(days=max(1, int(expiring_days)))).isoformat()
    scope_sql, scope_params = _visibility_clause(who, scope, "p")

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
    if clean_year:
        where_parts.append("substr(p.doc_date, 1, 4) = ?")
        params.append(clean_year)
    if tag and tag.strip():
        where_parts.append("EXISTS (SELECT 1 FROM json_each(p.tags) WHERE lower(value) = ?)")
        params.append(tag.strip().lower())
    if sender and sender.strip():
        where_parts.append("p.sender = ?")
        params.append(sender.strip())
    if has_amount is True:
        where_parts.append("p.amount IS NOT NULL")
    elif has_amount is False:
        where_parts.append("p.amount IS NULL")
    if duplicates_only:
        sub_sql, sub_params = _visibility_clause(who, scope, "p2")
        where_parts.append(
            f"p.sha256 != '' AND p.sha256 IN ("
            f"SELECT p2.sha256 FROM papers p2 WHERE {sub_sql} AND p2.sha256 != '' "
            "GROUP BY p2.sha256 HAVING COUNT(*) > 1)"
        )
        params.extend(sub_params)

    fts_expr = _fts_query(q)
    order_sql = _build_order_sql(view, sort, order, has_fts=bool(fts_expr))
    safe_offset = max(0, int(offset))
    if limit is not None:
        limit_sql = f" LIMIT {int(limit)} OFFSET {safe_offset}" if safe_offset else f" LIMIT {int(limit)}"
    else:
        limit_sql = ""

    if fts_expr:
        sql = (
            "SELECT p.* FROM papers p "
            "JOIN papers_fts f ON f.paper_id = p.id "
            f"WHERE {' AND '.join(where_parts)} AND papers_fts MATCH ? "
            f"ORDER BY {order_sql}{limit_sql}"
        )
        params.append(fts_expr)
    else:
        sql = f"SELECT p.* FROM papers p WHERE {' AND '.join(where_parts)} ORDER BY {order_sql}{limit_sql}"
    return sql, params, cutoff_iso


def _facets_for_scope(conn: sqlite3.Connection, who: Who, scope: str) -> dict[str, list[str]]:
    scope_sql, scope_params = _visibility_clause(who, scope, "p")
    year_rows = conn.execute(
        f"""SELECT DISTINCT substr(p.doc_date, 1, 4) AS y
            FROM papers p
            WHERE {scope_sql} AND length(p.doc_date) >= 4 AND substr(p.doc_date, 1, 4) GLOB '[0-9][0-9][0-9][0-9]'
            ORDER BY y DESC LIMIT {MAX_FACETS}""",
        scope_params,
    ).fetchall()
    tag_rows = conn.execute(
        f"""SELECT DISTINCT lower(j.value) AS tag
            FROM papers p, json_each(p.tags) j
            WHERE {scope_sql} AND j.value != ''
            ORDER BY tag ASC LIMIT {MAX_FACETS}""",
        scope_params,
    ).fetchall()
    sender_rows = conn.execute(
        f"""SELECT DISTINCT p.sender
            FROM papers p
            WHERE {scope_sql} AND p.sender != ''
            ORDER BY p.sender COLLATE NOCASE ASC LIMIT {MAX_FACETS}""",
        scope_params,
    ).fetchall()
    return {
        "years": [str(r["y"]) for r in year_rows if r["y"]],
        "tags": [str(r["tag"]) for r in tag_rows if r["tag"]],
        "senders": [str(r["sender"]) for r in sender_rows if r["sender"]],
    }


def list_papers(
    who: Who,
    *,
    view: str = "all",
    scope: str = "all",
    category: str = "",
    year: str = "",
    tag: str = "",
    sender: str = "",
    has_amount: bool | None = None,
    duplicates_only: bool = False,
    q: str = "",
    expiring_days: int = 90,
    sort: str = "",
    order: str = "desc",
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")

    safe_limit = max(1, min(500, int(limit)))
    safe_offset = max(0, int(offset))
    sql, params, cutoff_iso = _build_filter_query(
        who,
        view=view,
        scope=scope,
        category=category,
        year=year,
        tag=tag,
        sender=sender,
        has_amount=has_amount,
        duplicates_only=duplicates_only,
        q=q,
        expiring_days=expiring_days,
        sort=sort,
        order=order,
        limit=safe_limit,
        offset=safe_offset,
    )
    count_sql_full, count_params, _ = _build_filter_query(
        who,
        view=view,
        scope=scope,
        category=category,
        year=year,
        tag=tag,
        sender=sender,
        has_amount=has_amount,
        duplicates_only=duplicates_only,
        q=q,
        expiring_days=expiring_days,
        sort=sort,
        order=order,
        limit=None,
    )
    count_sql = f"SELECT COUNT(*) FROM ({count_sql_full})"
    scope_sql, scope_params = _visibility_clause(who, scope, "p")

    with _db(write=False) as conn:
        counts = _view_counts(conn, who, scope, cutoff_iso)
        cats_rows = conn.execute(
            f"SELECT DISTINCT p.category FROM papers p WHERE {scope_sql} ORDER BY p.category",
            scope_params,
        ).fetchall()
        used_categories = [str(r["category"]) for r in cats_rows if r["category"]]
        facets = _facets_for_scope(conn, who, scope)
        view_rows = conn.execute(
            "SELECT * FROM papers_views WHERE owner_id = ? ORDER BY created_at DESC",
            (who.uid,),
        ).fetchall()
        saved_views = [_view_row_to_dict(r) for r in view_rows]
        total = int(conn.execute(count_sql, count_params).fetchone()[0])
        rows = conn.execute(sql, params).fetchall()

    items = [_row_to_dict(r, who, include_ocr=False) for r in rows]
    return {
        "items": items,
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": safe_offset + len(items) < total,
        "counts": counts,
        "categories": used_categories,
        "all_categories": list(proc.CATEGORIES),
        "facets": facets,
        "saved_views": saved_views,
        "settings": get_settings(who),
    }


def _view_counts(conn: sqlite3.Connection, who: Who, scope: str, cutoff_iso: str) -> dict[str, int]:
    scope_sql, params = _visibility_clause(who, scope, "p")
    sub_sql, sub_params = _visibility_clause(who, scope, "p2")
    row = conn.execute(
        f"""SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN p.status = 'inbox' THEN 1 ELSE 0 END) AS inbox,
                SUM(CASE WHEN p.status = 'filed' THEN 1 ELSE 0 END) AS filed,
                SUM(CASE WHEN p.expiry_date != '' AND p.expiry_date <= ? THEN 1 ELSE 0 END) AS expiring,
                SUM(CASE WHEN p.sha256 != '' AND p.sha256 IN (
                    SELECT p2.sha256 FROM papers p2 WHERE {sub_sql} AND p2.sha256 != ''
                    GROUP BY p2.sha256 HAVING COUNT(*) > 1
                ) THEN 1 ELSE 0 END) AS duplicates
            FROM papers p WHERE {scope_sql}""",
        [cutoff_iso, *sub_params, *params],
    ).fetchone()
    return {
        "all": int(row["total"] or 0),
        "inbox": int(row["inbox"] or 0),
        "filed": int(row["filed"] or 0),
        "expiring": int(row["expiring"] or 0),
        "duplicates": int(row["duplicates"] or 0),
    }


def get_paper(who: Who, paper_id: str) -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(404, "Paper not found.")
        dups = _find_duplicates(conn, who, str(row["sha256"] or ""), exclude_id=paper_id)
    return _row_to_dict(row, who, include_ocr=True, duplicates=dups)


def get_download_meta(who: Who, paper_id: str) -> tuple[str, str, str, str]:
    """Pure-SQLite metadata lookup for download/304 (zero disk stat/wake): returns (stored_path, mime, filename, sha256)."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _db(write=False) as conn:
        row = conn.execute(
            "SELECT owner_id, scope, stored_path, mime_type, original_filename, sha256 FROM papers WHERE id = ?",
            (paper_id,),
        ).fetchone()
    if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(404, "Paper not found.")
    safe_name = proc.sanitize_filename(str(row["original_filename"]))
    return str(row["stored_path"]), str(row["mime_type"]), safe_name, str(row["sha256"] or "")


def verify_download_path(stored_path: str, *, principal: Any = None) -> str:
    """Verifies that a stored paper path is safe and present on disk before streaming."""
    return _verified_stored_path(stored_path, principal=principal, write=False)


def get_download_info(who: Who, paper_id: str, *, principal: Any = None) -> tuple[str, str, str]:
    """Returns (verified_file_path, mime_type, download_filename)."""
    stored_path, mime, safe_name, _sha256 = get_download_meta(who, paper_id)
    path = verify_download_path(stored_path, principal=principal)
    return path, mime, safe_name


# --- Spending & Tax Summary (100% SQLite, zero HDD wakes, strict per-currency grouping) -----------


def get_summary(who: Who, *, year: str = "", scope: str = "all") -> dict[str, Any]:
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    if scope not in ("personal", "household", "all"):
        raise PapersError(400, "Invalid scope filter.")
    clean_year = _validate_year(year)
    scope_sql, scope_params = _visibility_clause(who, scope, "p")

    where_parts = [scope_sql]
    params: list[Any] = list(scope_params)
    if clean_year:
        where_parts.append("substr(p.doc_date, 1, 4) = ?")
        params.append(clean_year)
    where_sql = " AND ".join(where_parts)

    with _db(write=False) as conn:
        year_rows = conn.execute(
            f"""SELECT DISTINCT substr(p.doc_date, 1, 4) AS y
                FROM papers p
                WHERE {scope_sql} AND length(p.doc_date) >= 4 AND substr(p.doc_date, 1, 4) GLOB '[0-9][0-9][0-9][0-9]'
                ORDER BY y DESC LIMIT {MAX_FACETS}""",
            scope_params,
        ).fetchall()
        years = [str(r["y"]) for r in year_rows if r["y"]]

        totals_row = conn.execute(
            f"""SELECT
                    COUNT(*) AS total_docs,
                    SUM(CASE WHEN p.amount IS NOT NULL THEN 1 ELSE 0 END) AS priced_docs,
                    SUM(CASE WHEN p.amount IS NULL THEN 1 ELSE 0 END) AS unpriced_docs
                FROM papers p WHERE {where_sql}""",
            params,
        ).fetchone()

        cur_rows = conn.execute(
            f"""SELECT upper(trim(p.currency)) AS cur, ROUND(SUM(p.amount), 2) AS total, COUNT(*) AS cnt
                FROM papers p
                WHERE {where_sql} AND p.amount IS NOT NULL
                GROUP BY cur
                ORDER BY total DESC, cur ASC""",
            params,
        ).fetchall()

        cat_rows = conn.execute(
            f"""SELECT p.category AS category, upper(trim(p.currency)) AS cur,
                       ROUND(SUM(p.amount), 2) AS total, COUNT(*) AS cnt
                FROM papers p
                WHERE {where_sql} AND p.amount IS NOT NULL
                GROUP BY p.category, cur
                ORDER BY total DESC, p.category ASC""",
            params,
        ).fetchall()

        month_rows = conn.execute(
            f"""SELECT substr(p.doc_date, 1, 7) AS ym, upper(trim(p.currency)) AS cur,
                       ROUND(SUM(p.amount), 2) AS total, COUNT(*) AS cnt
                FROM papers p
                WHERE {where_sql} AND p.amount IS NOT NULL AND length(p.doc_date) >= 7
                GROUP BY ym, cur
                ORDER BY ym DESC, cur ASC""",
            params,
        ).fetchall()

        sender_rows = conn.execute(
            f"""SELECT p.sender AS sender, upper(trim(p.currency)) AS cur,
                       ROUND(SUM(p.amount), 2) AS total, COUNT(*) AS cnt
                FROM papers p
                WHERE {where_sql} AND p.amount IS NOT NULL AND p.sender != ''
                GROUP BY p.sender, cur
                ORDER BY total DESC, p.sender COLLATE NOCASE ASC LIMIT 25""",
            params,
        ).fetchall()

    return {
        "year": clean_year,
        "years": years,
        "total_docs": int(totals_row["total_docs"] or 0),
        "priced_docs": int(totals_row["priced_docs"] or 0),
        "unpriced_docs": int(totals_row["unpriced_docs"] or 0),
        "by_currency": [
            {"currency": str(r["cur"] or ""), "total": round(float(r["total"] or 0.0), 2), "count": int(r["cnt"] or 0)}
            for r in cur_rows
        ],
        "by_category": [
            {
                "category": str(r["category"] or "General"),
                "currency": str(r["cur"] or ""),
                "total": round(float(r["total"] or 0.0), 2),
                "count": int(r["cnt"] or 0),
            }
            for r in cat_rows
        ],
        "by_month": [
            {
                "month": str(r["ym"]),
                "currency": str(r["cur"] or ""),
                "total": round(float(r["total"] or 0.0), 2),
                "count": int(r["cnt"] or 0),
            }
            for r in month_rows
        ],
        "top_senders": [
            {
                "sender": str(r["sender"]),
                "currency": str(r["cur"] or ""),
                "total": round(float(r["total"] or 0.0), 2),
                "count": int(r["cnt"] or 0),
            }
            for r in sender_rows
        ],
    }


# --- CSV & ZIP Exports ----------------------------------------------------------------------------


def _csv_safe(val: Any) -> str:
    s = str(val if val is not None else "")
    if not s:
        return ""
    stripped = s.lstrip()
    if (
        s[0] in _CSV_FORMULA_PREFIXES
        or s.lstrip(" ")[0:1] in _CSV_FORMULA_PREFIXES
        or (stripped and stripped[0] in _CSV_FORMULA_PREFIXES)
    ):
        return f"'{s}"
    return s


def _rows_to_csv(rows: list[sqlite3.Row]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(_CSV_COLUMNS)
    for r in rows:
        tags = "; ".join(_parse_tags(r["tags"]))
        cf = _parse_custom_fields(r["custom_fields"])
        cf_str = "; ".join(f"{k}={v}" for k, v in cf.items())
        amt_str = f"{float(r['amount']):.2f}" if r["amount"] is not None else ""
        asn_str = str(int(r["asn"])) if r["asn"] is not None else ""
        writer.writerow(
            [
                _csv_safe(r["id"]),
                asn_str,
                _csv_safe(r["title"]),
                _csv_safe(r["sender"]),
                _csv_safe(r["category"]),
                _csv_safe(r["doc_date"]),
                amt_str,
                _csv_safe(r["currency"]),
                _csv_safe(r["expiry_date"]),
                _csv_safe(r["status"]),
                _csv_safe(r["scope"]),
                _csv_safe(tags),
                _csv_safe(cf_str),
                _csv_safe(r["display_path"]),
                _csv_safe(r["original_filename"]),
                _csv_safe(r["notes"]),
            ]
        )
    return buf.getvalue()


def export_papers_csv(
    who: Who,
    *,
    view: str = "all",
    scope: str = "all",
    category: str = "",
    year: str = "",
    tag: str = "",
    sender: str = "",
    has_amount: bool | None = None,
    duplicates_only: bool = False,
    q: str = "",
    expiring_days: int = 90,
    sort: str = "",
    order: str = "desc",
) -> str:
    """Exports matching papers metadata to CSV directly from SQLite (zero HDD wakes)."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    sql, params, _ = _build_filter_query(
        who,
        view=view,
        scope=scope,
        category=category,
        year=year,
        tag=tag,
        sender=sender,
        has_amount=has_amount,
        duplicates_only=duplicates_only,
        q=q,
        expiring_days=expiring_days,
        sort=sort,
        order=order,
        limit=5000,
    )
    with _db(write=False) as conn:
        rows = conn.execute(sql, params).fetchall()
    return _rows_to_csv(rows)


def export_papers_zip(who: Who, paper_ids: list[str], *, principal: Any = None) -> str:
    """Builds a 0o600 temporary ZIP archive with index.csv + <YYYY>/<Category>/<safe_filename>."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    clean_ids: list[str] = []
    for pid in paper_ids:
        s = str(pid or "").strip()
        if s and s not in clean_ids:
            clean_ids.append(s)
    if not clean_ids or len(clean_ids) > MAX_BULK_DOCS:
        raise PapersError(400, f"Select between 1 and {MAX_BULK_DOCS} documents to export.")

    entries: list[tuple[sqlite3.Row, str]] = []
    total_bytes = 0
    with _db(write=False) as conn:
        for pid in clean_ids:
            row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
            if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
                raise PapersError(404, "One or more selected papers were not found.")
            verified = _verified_stored_path(str(row["stored_path"]), principal=principal, write=False)
            try:
                total_bytes += os.path.getsize(verified)
            except OSError as exc:
                raise PapersError(404, "Document file could not be found.") from exc
            if total_bytes > MAX_EXPORT_ZIP_BYTES:
                raise PapersError(413, "Selected documents exceed the 200 MB ZIP export limit.")
            entries.append((row, verified))

    fd, tmp_path = tempfile.mkstemp(prefix="papers-export-", suffix=".zip")
    os.close(fd)
    os.chmod(tmp_path, 0o600)
    ok = False
    try:
        used_arcnames: set[str] = {"index.csv"}
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("index.csv", _rows_to_csv([r for r, _ in entries]).encode("utf-8"))
            for row, verified_path in entries:
                doc_date = str(row["doc_date"] or "")
                yr = doc_date[:4] if len(doc_date) >= 4 and doc_date[:4].isdigit() else "Undated"
                cat = proc.sanitize_segment(str(row["category"] or "General"), "General")
                safe_name = proc.sanitize_filename(str(row["original_filename"]))
                stem, ext = os.path.splitext(safe_name)
                arcname = f"{yr}/{cat}/{safe_name}"
                idx = 1
                while arcname in used_arcnames:
                    arcname = f"{yr}/{cat}/{stem}-{idx}{ext}"
                    idx += 1
                used_arcnames.add(arcname)
                zf.write(verified_path, arcname=arcname)
        ok = True
        return tmp_path
    finally:
        if not ok:
            try:
                if os.path.lexists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                ignored("papers_store.export_zip.cleanup")


# --- Mutations ------------------------------------------------------------------------------------


def _insert_paper_row(conn: sqlite3.Connection, record: dict[str, Any]) -> None:
    conn.execute(
        """INSERT INTO papers (
               id, owner_id, scope, status, title, original_filename, stored_path, display_path,
               mime_type, size_bytes, page_count, sender, doc_date, amount, currency, category,
               expiry_date, tags, ocr_text, confidence, suggested_path, notes,
               sha256, asn, custom_fields, created_at, updated_at, filed_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
            record["sha256"],
            record["asn"],
            json.dumps(record["custom_fields"]),
            record["created_at"],
            record["updated_at"],
            record["filed_at"],
        ),
    )


def upload_paper(
    who: Who,
    *,
    filename: str,
    content: bytes,
    content_type: str = "",
    scope: str = "personal",
    title_override: str = "",
    allow_duplicate: bool = False,
    principal: Any = None,
    hints: dict[str, str] | None = None,
    auto_file: bool = True,
) -> tuple[dict[str, Any], bool]:
    """Validates and saves a document to inbox, detects duplicates, applies rules, and optionally auto-files.
    `hints` fill the sender and the document date when the file itself names none (an e-mail's sender
    and date, papers_mail); `auto_file=False` keeps the paper in the Inbox whatever the rules say."""
    if not can_write_scope(who, scope):
        raise PapersError(403, "You do not have permission to add papers in this scope.")
    try:
        ext, mime = proc.validate_upload(filename, content, content_type)
    except ValueError as exc:
        raise PapersError(400, str(exc)) from exc

    sha256 = _sha256_bytes(content)
    if not allow_duplicate:
        with _db(write=False) as conn:
            dups = _find_duplicates(conn, who, sha256)
        if dups:
            msg = "A paper with identical file contents already exists."
            raise PapersError(409, msg, error="duplicate_paper", extra={"message": msg, "duplicates": dups})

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
        os.chmod(tmp_path, 0o600)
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
    rule_auto_file = False
    try:
        ocr_text, page_count = proc.extract_text_and_pages(inbox_path, ext)
        _pregenerate_page1_thumb(inbox_path, ext, sha256)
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
            "sha256": sha256,
            "asn": None,
            "custom_fields": {},
            "created_at": now,
            "updated_at": now,
            "filed_at": None,
        }
        for field in ("sender", "doc_date"):
            if not record[field] and (hints or {}).get(field):
                record[field] = str((hints or {})[field])[:120]
        record["suggested_path"] = proc.suggest_filing_path(record["category"], record["doc_date"], safe_name, ext)

        with _WRITE_LOCK, _db(write=True) as conn:
            if not allow_duplicate:
                dups_locked = _find_duplicates(conn, who, sha256)
                if dups_locked:
                    msg = "A paper with identical file contents already exists."
                    raise PapersError(
                        409,
                        msg,
                        error="duplicate_paper",
                        extra={"message": msg, "duplicates": dups_locked},
                    )
            cnt = conn.execute("SELECT COUNT(*) FROM papers WHERE owner_id = ?", (who.uid,)).fetchone()[0]
            if int(cnt) >= MAX_PAPERS_PER_USER:
                raise PapersError(507, "Paper storage limit reached. Delete old papers first.")
            rules = _load_enabled_rules(conn, who.uid)
            if rules:
                _, _, rule_auto_file = _apply_rules_to_record(rules, record, who)
            _insert_paper_row(conn, record)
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
    if auto_file and (
        rule_auto_file
        or (settings["auto_file_enabled"] and float(record["confidence"]) >= float(settings["auto_file_threshold"]))
    ):
        filed = file_paper(who, paper_id, updates={}, principal=principal)
        return filed, True

    return get_paper(who, paper_id), False


def _relocate_filed_paper(
    who: Who,
    row: sqlite3.Row,
    *,
    new_scope: str,
    category: str,
    doc_date: str,
    principal: Any = None,
) -> tuple[str, str, str]:
    """Moves a filed paper on disk when its scope, category, or year changes.
    Returns `(stored_path, display_path, suggested_path)`."""
    suggested = proc.suggest_filing_path(category, doc_date, str(row["original_filename"]))
    cur_stored = str(row["stored_path"] or "")
    cur_display = str(row["display_path"] or "")
    old_year = str(row["doc_date"] or "")[:4]
    new_year = doc_date[:4]
    if str(row["status"]) != "filed" or (
        new_scope == str(row["scope"]) and category == str(row["category"] or "General") and new_year == old_year
    ):
        return cur_stored, cur_display, suggested

    src_path = _verified_stored_path(cur_stored, principal=principal, write=True)
    settings = get_settings(who)
    base_root = _resolve_filing_root(who, new_scope, principal=principal, configured_root=str(settings["share_root"]))
    year_seg = new_year if len(new_year) == 4 and new_year.isdigit() else str(datetime.date.today().year)
    safe_cat = proc.sanitize_segment(category or "General", "General")
    safe_name = proc.sanitize_filename(str(row["original_filename"]))
    rel_dir = os.path.join("Papers", year_seg, safe_cat)
    target_dir = resolve_within(os.path.join(base_root, rel_dir), [base_root])
    if target_dir and os.path.realpath(os.path.dirname(src_path)) == os.path.realpath(target_dir):
        return cur_stored, cur_display, suggested

    dest_path, rel_display = _unique_target_path(base_root, rel_dir, safe_name)
    _enforce_share_access(dest_path, principal, write=True)
    _move_file_atomically(src_path, base_root, dest_path)
    return dest_path, rel_display, rel_display


def _parse_paper_updates(
    conn: sqlite3.Connection, row: sqlite3.Row, updates: dict[str, Any], *, paper_id: str, new_scope: str
) -> dict[str, Any]:
    """Validates and merges partial metadata updates against an existing paper row."""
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
        _parse_tags(updates["tags"]) if "tags" in updates and updates["tags"] is not None else _parse_tags(row["tags"])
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
    asn = _validate_asn(updates["asn"]) if "asn" in updates else (int(row["asn"]) if row["asn"] is not None else None)
    _check_asn_unique(conn, owner_id=str(row["owner_id"]), scope=new_scope, asn=asn, exclude_id=paper_id)
    custom_fields = (
        _parse_custom_fields(updates["custom_fields"], strict=True)
        if "custom_fields" in updates and updates["custom_fields"] is not None
        else _parse_custom_fields(row["custom_fields"])
    )
    ocr_text = (
        str(updates["ocr_text"])[: proc.MAX_OCR_STORE_CHARS]
        if "ocr_text" in updates and updates["ocr_text"] is not None
        else str(row["ocr_text"] or "")
    )
    return {
        "title": title,
        "sender": sender,
        "doc_date": doc_date,
        "expiry_date": expiry_date,
        "category": category,
        "currency": currency,
        "notes": notes,
        "tags": tags,
        "amount": amount,
        "asn": asn,
        "custom_fields": custom_fields,
        "ocr_text": ocr_text,
    }


def update_paper(
    who: Who,
    paper_id: str,
    updates: dict[str, Any],
    *,
    principal: Any = None,
    _relocate_filed: bool = True,
) -> dict[str, Any]:
    """Updates metadata, ASN, custom fields, or OCR text on an inbox or filed paper.
    Relocates a filed document on disk when its scope (personal <-> household), category, or
    document year changes so share permissions and folder layout stay consistent."""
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

        f = _parse_paper_updates(conn, row, updates, paper_id=paper_id, new_scope=new_scope)
        if _relocate_filed:
            new_stored_path, new_display_path, suggested = _relocate_filed_paper(
                who, row, new_scope=new_scope, category=f["category"], doc_date=f["doc_date"], principal=principal
            )
        else:
            new_stored_path = str(row["stored_path"] or "")
            new_display_path = str(row["display_path"] or "")
            suggested = proc.suggest_filing_path(f["category"], f["doc_date"], str(row["original_filename"]))

        now = time.time()
        conn.execute(
            """UPDATE papers SET
                   scope = ?, title = ?, sender = ?, doc_date = ?, amount = ?, currency = ?,
                   category = ?, expiry_date = ?, tags = ?, notes = ?, ocr_text = ?,
                   asn = ?, custom_fields = ?, stored_path = ?, display_path = ?,
                   suggested_path = ?, updated_at = ?
               WHERE id = ?""",
            (
                new_scope,
                f["title"],
                f["sender"],
                f["doc_date"],
                f["amount"],
                f["currency"],
                f["category"],
                f["expiry_date"],
                json.dumps(f["tags"]),
                f["notes"],
                f["ocr_text"],
                f["asn"],
                json.dumps(f["custom_fields"]),
                new_stored_path,
                new_display_path,
                suggested,
                now,
                paper_id,
            ),
        )
        _sync_fts(conn, {"id": paper_id, **f})
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        dups = _find_duplicates(conn, who, str(updated["sha256"] or ""), exclude_id=paper_id) if updated else []
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(updated, who, include_ocr=True, duplicates=dups)


def assign_next_asn(who: Who, paper_id: str) -> dict[str, Any]:
    """Atomically assigns MAX(asn)+1 within the paper's visibility scope if not already assigned."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    with _WRITE_LOCK, _db(write=True) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(404, "Paper not found.")
        if not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(403, "You have read-only access to this paper.")
        if row["asn"] is not None:
            dups = _find_duplicates(conn, who, str(row["sha256"] or ""), exclude_id=paper_id)
            return _row_to_dict(row, who, include_ocr=True, duplicates=dups)
        scope = str(row["scope"])
        owner_id = str(row["owner_id"])
        if scope == "household":
            max_row = conn.execute("SELECT MAX(asn) FROM papers WHERE scope = 'household'").fetchone()
        else:
            max_row = conn.execute(
                "SELECT MAX(asn) FROM papers WHERE owner_id = ? AND scope = 'personal'",
                (owner_id,),
            ).fetchone()
        next_asn = int(max_row[0] or 0) + 1
        if next_asn > MAX_ASN:
            raise PapersError(400, f"Archive serial number limit ({MAX_ASN}) reached.")
        now = time.time()
        conn.execute("UPDATE papers SET asn = ?, updated_at = ? WHERE id = ?", (next_asn, now, paper_id))
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if updated is not None:
            _sync_fts(
                conn,
                {
                    "id": paper_id,
                    "title": str(updated["title"]),
                    "sender": str(updated["sender"] or ""),
                    "category": str(updated["category"] or "General"),
                    "tags": _parse_tags(updated["tags"]),
                    "notes": str(updated["notes"] or ""),
                    "ocr_text": str(updated["ocr_text"] or ""),
                    "asn": next_asn,
                    "custom_fields": _parse_custom_fields(updated["custom_fields"]),
                },
            )
            dups = _find_duplicates(conn, who, str(updated["sha256"] or ""), exclude_id=paper_id)
            return _row_to_dict(updated, who, include_ocr=True, duplicates=dups)
    raise PapersError(404, "Paper not found.")


def reprocess_paper(
    who: Who,
    paper_id: str,
    *,
    reread_file: bool = False,
    principal: Any = None,
) -> dict[str, Any]:
    """Re-runs metadata extraction and enabled rules on a paper. Default reread_file=False never wakes HDDs."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")

    reread_ocr: str | None = None
    reread_pages: int | None = None
    if reread_file:
        with _db(write=False) as conn:
            pre_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if pre_row is None or not can_read_paper(who, str(pre_row["owner_id"]), str(pre_row["scope"])):
            raise PapersError(404, "Paper not found.")
        if not can_write_paper(who, str(pre_row["owner_id"]), str(pre_row["scope"])):
            raise PapersError(403, "You have read-only access to this paper.")
        pre_name = str(pre_row["original_filename"])
        pre_ext = os.path.splitext(pre_name)[1].lower() or ".pdf"
        path = _verified_stored_path(str(pre_row["stored_path"]), principal=principal, write=False)
        reread_ocr, reread_pages = proc.extract_text_and_pages(path, pre_ext)

    with _WRITE_LOCK, _db(write=True) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(404, "Paper not found.")
        if not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(403, "You have read-only access to this paper.")

        orig_name = str(row["original_filename"])
        ext = os.path.splitext(orig_name)[1].lower() or ".pdf"
        ocr_text = reread_ocr if reread_ocr is not None else str(row["ocr_text"] or "")
        page_count = reread_pages if reread_pages is not None else int(row["page_count"] or 0)

        meta = proc.extract_metadata(ocr_text, orig_name, ext)
        existing_tags = _parse_tags(row["tags"])
        merged_tags = list(existing_tags)
        for tag in _parse_tags(meta["tags"]):
            if tag not in merged_tags and len(merged_tags) < 20:
                merged_tags.append(tag)

        record: dict[str, Any] = {
            "id": paper_id,
            "owner_id": str(row["owner_id"]),
            "scope": str(row["scope"]),
            "title": str(row["title"]) or str(meta["title"]),
            "original_filename": orig_name,
            "sender": str(meta["sender"] or row["sender"] or ""),
            "doc_date": str(meta["doc_date"] or row["doc_date"] or ""),
            "amount": meta["amount"]
            if meta["amount"] is not None
            else (float(row["amount"]) if row["amount"] is not None else None),
            "currency": str(meta["currency"] or row["currency"] or ""),
            "category": str(meta["category"] if meta["category"] != "General" else (row["category"] or "General")),
            "expiry_date": str(meta["expiry_date"] or row["expiry_date"] or ""),
            "tags": merged_tags,
            "notes": str(row["notes"] or ""),
            "ocr_text": ocr_text,
            "confidence": float(meta["confidence"]),
            "asn": int(row["asn"]) if row["asn"] is not None else None,
            "custom_fields": _parse_custom_fields(row["custom_fields"]),
        }

        rules = _load_enabled_rules(conn, who.uid)
        if rules:
            _apply_rules_to_record(rules, record, who)
        if record["scope"] != str(row["scope"]) and record["asn"] is not None:
            try:
                _check_asn_unique(
                    conn,
                    owner_id=record["owner_id"],
                    scope=record["scope"],
                    asn=record["asn"],
                    exclude_id=paper_id,
                )
            except PapersError:
                record["scope"] = str(row["scope"])
        suggested = proc.suggest_filing_path(record["category"], record["doc_date"], orig_name, ext)
        now = time.time()
        conn.execute(
            """UPDATE papers SET
                   scope = ?, sender = ?, doc_date = ?, amount = ?, currency = ?, category = ?,
                   expiry_date = ?, tags = ?, ocr_text = ?, page_count = ?, confidence = ?,
                   suggested_path = ?, updated_at = ?
               WHERE id = ?""",
            (
                record["scope"],
                record["sender"],
                record["doc_date"],
                record["amount"],
                record["currency"],
                record["category"],
                record["expiry_date"],
                json.dumps(record["tags"]),
                ocr_text,
                page_count,
                record["confidence"],
                suggested,
                now,
                paper_id,
            ),
        )
        _sync_fts(conn, record)
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        dups = _find_duplicates(conn, who, str(updated["sha256"] or ""), exclude_id=paper_id) if updated else []
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(updated, who, include_ocr=True, duplicates=dups)


def bulk_papers(
    who: Who,
    paper_ids: list[str],
    action: str,
    *,
    category: str | None = None,
    sender: str | None = None,
    scope: str | None = None,
    tags: list[str] | None = None,
    principal: Any = None,
) -> dict[str, Any]:
    """Executes a bulk action over 1..100 papers with per-paper write ACL checks."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    if action not in BULK_ACTIONS:
        raise PapersError(400, "Invalid bulk action.")
    clean_ids: list[str] = []
    for pid in paper_ids:
        s = str(pid or "").strip()
        if s and s not in clean_ids:
            clean_ids.append(s)
    if not clean_ids or len(clean_ids) > MAX_BULK_DOCS:
        raise PapersError(400, f"Select between 1 and {MAX_BULK_DOCS} papers.")

    clean_tags = _parse_tags(tags) if tags is not None else []
    processed = 0
    skipped = 0
    processed_ids: list[str] = []

    for pid in clean_ids:
        with _db(write=False) as conn:
            row = conn.execute("SELECT * FROM papers WHERE id = ?", (pid,)).fetchone()
        if row is None or not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
            skipped += 1
            continue
        try:
            if action == "delete":
                delete_paper(who, pid, principal=principal)
            elif action == "file":
                updates: dict[str, Any] = {}
                if category is not None:
                    updates["category"] = category
                if sender is not None:
                    updates["sender"] = sender
                if scope is not None:
                    updates["scope"] = scope
                if str(row["status"]) == "filed":
                    if updates:
                        update_paper(who, pid, updates, principal=principal)
                else:
                    file_paper(who, pid, updates=updates or None, principal=principal)
            elif action == "update":
                updates = {}
                if category is not None:
                    updates["category"] = category
                if sender is not None:
                    updates["sender"] = sender
                if scope is not None:
                    updates["scope"] = scope
                if updates:
                    update_paper(who, pid, updates, principal=principal)
            elif action == "tag_add":
                cur_tags = _parse_tags(row["tags"])
                merged = list(cur_tags)
                for tg in clean_tags:
                    if tg not in merged and len(merged) < 20:
                        merged.append(tg)
                update_paper(who, pid, {"tags": merged})
            elif action == "tag_remove":
                cur_tags = _parse_tags(row["tags"])
                remove_set = set(clean_tags)
                kept = [tg for tg in cur_tags if tg not in remove_set]
                update_paper(who, pid, {"tags": kept})
            processed += 1
            processed_ids.append(pid)
        except PapersError:
            skipped += 1

    return {"processed": processed, "skipped": skipped, "paper_ids": processed_ids}


def file_paper(
    who: Who,
    paper_id: str,
    updates: dict[str, Any] | None = None,
    *,
    principal: Any = None,
) -> dict[str, Any]:
    """1-click Accept & File: applies metadata updates and moves binary atomically into Papers/<YYYY>/<Category>/."""
    if updates:
        update_paper(who, paper_id, updates, principal=principal, _relocate_filed=False)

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
        dups = _find_duplicates(conn, who, str(updated["sha256"] or ""), exclude_id=paper_id) if updated else []
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(updated, who, include_ocr=True, duplicates=dups)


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
        try:
            conn.execute("DELETE FROM papers_mail_items WHERE paper_id = ?", (paper_id,))
        except sqlite3.OperationalError:
            ignored("papers_store.delete_paper.no_mail_items_table")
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

    new_sha = _sha256_file(path)
    _pregenerate_page1_thumb(path, ".pdf", new_sha)
    with _WRITE_LOCK, _db(write=True) as conn:
        conn.execute(
            "UPDATE papers SET page_count = ?, size_bytes = ?, sha256 = ?, updated_at = ? WHERE id = ?",
            (pages, size, new_sha, time.time(), paper_id),
        )
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        dups = _find_duplicates(conn, who, new_sha, exclude_id=paper_id) if updated else []
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return _row_to_dict(updated, who, include_ocr=True, duplicates=dups)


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
        os.chmod(stored_path, 0o600)
        sha256 = _sha256_file(stored_path)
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
            "sha256": sha256,
            "asn": None,
            "custom_fields": {},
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
                       sha256, asn, custom_fields, created_at, updated_at, filed_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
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
                    record["sha256"],
                    record["asn"],
                    json.dumps(record["custom_fields"]),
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


# --- System-Disk Page Preview Cache & Local OCR ---------------------------------------------------


def _thumbs_dir() -> str:
    """Returns the system-disk page preview cache directory, isolating automatically when DB_PATH is overridden in tests."""
    if THUMBS_DIR != _DEFAULT_THUMBS_DIR:
        return THUMBS_DIR
    db_dir = os.path.dirname(os.path.abspath(DB_PATH))
    if db_dir != os.path.abspath(DATA_DIR):
        return os.path.join(db_dir, "papers_thumbs")
    return THUMBS_DIR


def _thumb_cache_path(sha256: str, page_no: int, width: int) -> str | None:
    clean_sha = str(sha256 or "").strip().lower()
    if not _SHA256_RE.match(clean_sha):
        return None
    tdir = _thumbs_dir()
    os.makedirs(tdir, exist_ok=True)
    candidate = os.path.join(tdir, f"{clean_sha}_p{int(page_no)}_{int(width)}.webp")
    resolved = resolve_within(candidate, [tdir])
    if not resolved or not no_link_below(tdir, resolved):
        return None
    return resolved


def _prune_thumbs_cache(tdir: str, keep_path: str = "", max_bytes: int = MAX_THUMBS_CACHE_BYTES) -> None:
    """Evicts oldest cached WebP previews by mtime whenever cache size exceeds max_bytes."""
    try:
        entries: list[tuple[float, int, str]] = []
        total = 0
        with os.scandir(tdir) as it:
            for entry in it:
                if not entry.name.endswith(".webp") or entry.is_symlink():
                    continue
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, entry.path))
                total += st.st_size
        if total <= max_bytes:
            return
        keep_abs = os.path.abspath(keep_path) if keep_path else ""
        entries.sort(key=lambda item: item[0])
        for _mtime, size, path in entries:
            if total <= max_bytes:
                break
            if keep_abs and os.path.abspath(path) == keep_abs:
                continue
            try:
                os.unlink(path)
                total -= size
            except OSError:
                ignored("papers_store.prune_thumbs_cache.unlink")
    except OSError:
        ignored("papers_store.prune_thumbs_cache.scan")


def _write_thumb_cache(cache_path: str, data: bytes, *, max_bytes: int = MAX_THUMBS_CACHE_BYTES) -> None:
    tdir = os.path.dirname(os.path.abspath(cache_path))
    os.makedirs(tdir, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".thumb-", suffix=".tmp", dir=tdir)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, cache_path)
        replaced = True
    finally:
        if not replaced:
            try:
                if os.path.lexists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                ignored("papers_store.write_thumb_cache.cleanup")
    _prune_thumbs_cache(tdir, keep_path=cache_path, max_bytes=max_bytes)


def _pregenerate_page1_thumb(file_path: str, ext: str, sha256: str) -> None:
    """Non-fatally pre-generates the page-1 400px WebP thumbnail while the file is on the system disk."""
    ext_l = (ext or "").lower()
    if ext_l == ".txt":
        return
    try:
        cache_path = _thumb_cache_path(sha256, 1, proc.PREVIEW_WIDTH_THUMB)
        if not cache_path or os.path.isfile(cache_path):
            return
        data = proc.render_page_webp(file_path, ext_l, page_no=1, width=proc.PREVIEW_WIDTH_THUMB)
        _write_thumb_cache(cache_path, data)
    except (OSError, ValueError, RuntimeError, LookupError):
        ignored("papers_store.pregenerate_page1_thumb")


def get_page_preview_meta(who: Who, paper_id: str, page_no: int, width: int) -> dict[str, Any]:
    """Resolves paper preview metadata strictly from SQLite (zero pool/HDD wakes)."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")
    if page_no < 1:
        raise PapersError(400, "Page number must be at least 1.")
    with _db(write=False) as conn:
        row = conn.execute(
            "SELECT owner_id, scope, stored_path, original_filename, mime_type, page_count, sha256 FROM papers WHERE id = ?",
            (paper_id,),
        ).fetchone()
    if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
        raise PapersError(404, "Paper not found.")
    orig_name = str(row["original_filename"] or "")
    ext = os.path.splitext(orig_name)[1].lower()
    mime_l = str(row["mime_type"] or "").lower()
    if ext == ".txt" or mime_l.startswith("text/"):
        raise PapersError(400, "Page preview is not available for plain text files.")
    if not ext:
        ext = ".pdf" if mime_l == "application/pdf" else ".png"
    is_pdf = ext == ".pdf" or mime_l == "application/pdf"
    page_count = int(row["page_count"] or 0)
    if not is_pdf and page_no > 1:
        raise PapersError(404, "Page not found.")
    if is_pdf and page_count > 0 and page_no > page_count:
        raise PapersError(404, "Page not found.")

    norm_w = proc.normalize_preview_width(width)
    sha256 = str(row["sha256"] or "").strip().lower()
    etag = f'"{sha256}-p{page_no}-{norm_w}"' if _SHA256_RE.match(sha256) else ""
    cache_path = _thumb_cache_path(sha256, page_no, norm_w) if etag else None
    return {
        "stored_path": str(row["stored_path"] or ""),
        "ext": ext,
        "sha256": sha256,
        "page_no": int(page_no),
        "width": norm_w,
        "etag": etag,
        "cache_path": cache_path,
    }


def render_or_get_page_preview(
    meta: dict[str, Any],
    *,
    no_wake: bool = False,
    principal: Any = None,
) -> tuple[str | None, bytes | None]:
    """Serves a cached system-disk WebP preview without waking pool drives, rendering on cache miss."""
    cache_path = meta.get("cache_path")
    if isinstance(cache_path, str) and cache_path:
        try:
            fd = os.open(cache_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                st = os.fstat(fd)
                if stat.S_ISREG(st.st_mode):
                    if time.time() - st.st_mtime > 60:
                        try:
                            os.utime(fd, None)
                        except OSError:
                            ignored("papers_store.render_or_get_page_preview.utime")
                    with os.fdopen(fd, "rb") as fh:
                        fd = -1
                        return None, fh.read()
            finally:
                if fd >= 0:
                    os.close(fd)
        except OSError:
            ignored("papers_store.render_or_get_page_preview.cache_read")

    stored_path = str(meta.get("stored_path") or "")
    if no_wake and stored_path and not _is_internal_papers_dir(stored_path):
        from backend.services.standby_paths import asleep_by_words, raise_drive_asleep

        if asleep_by_words(stored_path):
            raise_drive_asleep(stored_path)

    path = _verified_stored_path(stored_path, principal=principal, write=False)
    try:
        webp = proc.render_page_webp(
            path,
            str(meta.get("ext") or ".pdf"),
            page_no=int(meta["page_no"]),
            width=int(meta["width"]),
        )
    except proc.PageOutOfRange as exc:
        raise PapersError(404, str(exc)) from exc
    except proc.PdfToolsUnavailable as exc:
        raise PapersError(501, str(exc)) from exc
    except ValueError as exc:
        raise PapersError(400, str(exc)) from exc

    if isinstance(cache_path, str) and cache_path:
        try:
            _write_thumb_cache(cache_path, webp)
        except OSError:
            ignored("papers_store.render_or_get_page_preview.cache_write")
    return None, webp


def _build_ocr_record(
    conn: sqlite3.Connection,
    who: Who,
    paper_id: str,
    row: sqlite3.Row,
    orig_name: str,
    ext: str,
    final_ocr: str,
    *,
    reextract_meta: bool,
) -> dict[str, Any]:
    """Builds the updated paper record after OCR, preserving non-empty user-edited fields."""
    existing_sender = str(row["sender"] or "")
    existing_category = str(row["category"] or "General")
    existing_tags = _parse_tags(row["tags"])
    existing_scope = str(row["scope"])
    existing_conf = float(row["confidence"] or 0.0)
    record: dict[str, Any] = {
        "id": paper_id,
        "owner_id": str(row["owner_id"]),
        "scope": existing_scope,
        "title": str(row["title"] or ""),
        "original_filename": orig_name,
        "sender": existing_sender,
        "doc_date": str(row["doc_date"] or ""),
        "amount": float(row["amount"]) if row["amount"] is not None else None,
        "currency": str(row["currency"] or ""),
        "category": existing_category,
        "expiry_date": str(row["expiry_date"] or ""),
        "tags": list(existing_tags),
        "notes": str(row["notes"] or ""),
        "ocr_text": final_ocr,
        "confidence": existing_conf,
        "asn": int(row["asn"]) if row["asn"] is not None else None,
        "custom_fields": _parse_custom_fields(row["custom_fields"]),
    }
    if not reextract_meta:
        return record

    meta = proc.extract_metadata(final_ocr, orig_name, ext)
    if not record["title"]:
        record["title"] = str(meta["title"])
    if not record["sender"]:
        record["sender"] = str(meta["sender"] or "")
    if not record["doc_date"]:
        record["doc_date"] = str(meta["doc_date"] or "")
    if record["amount"] is None and meta["amount"] is not None:
        record["amount"] = meta["amount"]
    if not record["currency"]:
        record["currency"] = str(meta["currency"] or "")
    if record["category"] == "General" and meta["category"] != "General":
        record["category"] = str(meta["category"])
    if not record["expiry_date"]:
        record["expiry_date"] = str(meta["expiry_date"] or "")
    merged_tags = list(existing_tags)
    for tag in _parse_tags(meta["tags"]):
        if tag not in merged_tags and len(merged_tags) < 20:
            merged_tags.append(tag)
    record["tags"] = merged_tags
    record["confidence"] = max(existing_conf, float(meta["confidence"]))

    rules = _load_enabled_rules(conn, who.uid)
    if rules:
        _apply_rules_to_record(rules, record, who)
        if existing_sender:
            record["sender"] = existing_sender
        if existing_category != "General":
            record["category"] = existing_category
    if record["scope"] != existing_scope and record["asn"] is not None:
        try:
            _check_asn_unique(
                conn,
                owner_id=record["owner_id"],
                scope=record["scope"],
                asn=record["asn"],
                exclude_id=paper_id,
            )
        except PapersError:
            record["scope"] = existing_scope
    return record


def ocr_paper(
    who: Who,
    paper_id: str,
    *,
    force: bool = False,
    max_pages: int = proc.DEFAULT_OCR_PAGES,
    reextract_meta: bool = True,
    no_wake: bool = False,
    principal: Any = None,
) -> dict[str, Any]:
    """Runs local Vision OCR on a PDF or image paper, updates FTS5, and optionally fills missing metadata."""
    if not who.uid or who.kind == "guest":
        raise PapersError(403, "Guests do not have access to Papers.")

    with _db(write=False) as conn:
        pre_row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if pre_row is None or not can_read_paper(who, str(pre_row["owner_id"]), str(pre_row["scope"])):
        raise PapersError(404, "Paper not found.")
    if not can_write_paper(who, str(pre_row["owner_id"]), str(pre_row["scope"])):
        raise PapersError(403, "You have read-only access to this paper.")

    orig_name = str(pre_row["original_filename"] or "")
    ext = os.path.splitext(orig_name)[1].lower()
    mime_l = str(pre_row["mime_type"] or "").lower()
    if ext == ".txt" or mime_l.startswith("text/"):
        raise PapersError(400, "Local OCR is only supported for PDF and image documents.")
    if not ext:
        ext = ".pdf" if mime_l == "application/pdf" else ".png"

    ocr_st = proc.ocr_engine_status()
    if not ocr_st.get("ocr_available"):
        msg = "No local vision model is configured for OCR. Configure one in Settings > AI."
        raise PapersError(503, msg, error="ocr_unavailable", extra={"message": msg})

    stored_path = str(pre_row["stored_path"] or "")
    if no_wake and stored_path and not _is_internal_papers_dir(stored_path):
        from backend.services.standby_paths import asleep_by_words, raise_drive_asleep

        if asleep_by_words(stored_path):
            raise_drive_asleep(stored_path)

    path = _verified_stored_path(stored_path, principal=principal, write=False)
    try:
        ocr_text, ocr_pages, ocr_engine = proc.ocr_document(path, ext, max_pages=max_pages, force=force)
    except proc.OcrUnavailable as exc:
        msg = str(exc)
        raise PapersError(503, msg, error="ocr_unavailable", extra={"message": msg}) from exc
    except proc.PdfToolsUnavailable as exc:
        raise PapersError(501, str(exc)) from exc
    except ValueError as exc:
        raise PapersError(400, str(exc)) from exc

    with _WRITE_LOCK, _db(write=True) as conn:
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None or not can_read_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(404, "Paper not found.")
        if not can_write_paper(who, str(row["owner_id"]), str(row["scope"])):
            raise PapersError(403, "You have read-only access to this paper.")

        final_ocr = ocr_text if ocr_text.strip() else str(row["ocr_text"] or "")
        record = _build_ocr_record(conn, who, paper_id, row, orig_name, ext, final_ocr, reextract_meta=reextract_meta)
        suggested = proc.suggest_filing_path(record["category"], record["doc_date"], orig_name, ext)
        conn.execute(
            """UPDATE papers SET
                   title = ?, scope = ?, sender = ?, doc_date = ?, amount = ?, currency = ?, category = ?,
                   expiry_date = ?, tags = ?, ocr_text = ?, confidence = ?, suggested_path = ?, updated_at = ?
               WHERE id = ?""",
            (
                record["title"],
                record["scope"],
                record["sender"],
                record["doc_date"],
                record["amount"],
                record["currency"],
                record["category"],
                record["expiry_date"],
                json.dumps(record["tags"]),
                final_ocr,
                record["confidence"],
                suggested,
                time.time(),
                paper_id,
            ),
        )
        _sync_fts(conn, record)
        updated = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        dups = _find_duplicates(conn, who, str(updated["sha256"] or ""), exclude_id=paper_id) if updated else []
    if updated is None:
        raise PapersError(404, "Paper not found.")
    return {
        "paper": _row_to_dict(updated, who, include_ocr=True, duplicates=dups),
        "ocr_pages": ocr_pages,
        "ocr_engine": ocr_engine,
    }
