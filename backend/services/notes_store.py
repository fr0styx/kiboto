"""Built-in Notes store on the system disk (DATA_DIR / "notes.db").

Hybrid storage design:
- Notebooks, notes, tags, interactive Markdown checklists, revision history (last 20),
  30-day Recently Deleted, and an FTS5 full-text search index live in SQLite (WAL mode)
  on the system disk — zero storage-pool or HDD wakes on read, search, or normal editing.
- Optional per-notebook Markdown mirroring writes sanitized `.md` files atomically into a
  user-chosen share subfolder ONLY when the user explicitly enables mirroring and saves or
  syncs that notebook.

Privacy & roles:
- `personal` ("My Notes"): strictly private to `owner_id == who.uid` — never visible to
  admins or other users.
- `household` ("Household"): shared across household members; `kid` is read-only, `adult`
  and `admin` can edit, and `guest` has no access at all (403).
"""

from __future__ import annotations

import contextlib
import difflib
import errno
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import stat
import struct
import tempfile
import threading
import time
import uuid
import zipfile
from collections.abc import Callable, Iterator
from typing import Any

from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import owned, places
from backend.config import DATA_DIR, logger
from backend.fsutil import child_path, no_link_below, resolve_within
from backend.ignored_errors import ignored
from backend.services import remote_guard
from backend.services.calendar_store import Who
from backend.services.path_access import (
    ALLOWED_BROWSE_ROOTS,
    check_user_path_access,
    refuse_encrypted_mount,
    refuse_private_inside,
    refuse_system_folder,
)

DB_PATH = os.path.join(DATA_DIR, "notes.db")
MINE = "personal"
HOUSEHOLD = "household"
SCOPES = (MINE, HOUSEHOLD)

KEEP_DELETED_S = 30 * 86400
MAX_REVISIONS = 20
MAX_NOTES_PER_USER = 10_000
MAX_NOTE_BYTES = 512 * 1024
MAX_NOTEBOOKS_PER_SCOPE = 200
MAX_TAGS_PER_NOTE = 30
MAX_TAG_LEN = 40
MAX_TITLE_LEN = 240
MAX_NOTEBOOK_NAME_LEN = 80
MAX_TEMPLATES_PER_SCOPE = 50
MAX_TEMPLATE_NAME_LEN = 80
MAX_IMPORT_FILES = 50
MAX_IMPORT_TOTAL_BYTES = 10 * 1024 * 1024
ALLOWED_IMPORT_EXTS = (".md", ".markdown", ".txt")
MAX_WIKI_LINKS_PER_NOTE = 200
MAX_DIFF_ROWS = 400
MAX_DIFF_SLICE = 2_000
DIFF_CONTEXT_LINES = 2
MAX_IMAGE_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_DIM = 2048
MAX_IMAGES_PER_NOTE = 30
MAX_ASSETS_PER_USER = 500
IMAGE_WEBP_QUALITY = 85
_ALLOWED_IMAGE_FORMATS = frozenset({"PNG", "JPEG", "MPO", "WEBP", "GIF", "HEIF", "HEIC"})
_ASSET_ID_RE = re.compile(r"^[a-f0-9]{16,32}$")
_HEIF_LOCK = threading.Lock()
_HEIF_READY = False
_SNIPPET_START = "\x02"
_SNIPPET_END = "\x03"

MIRROR_WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin", "system:config")

_WRITE = threading.Lock()
_RAG_HOOKS: list[Callable[[dict[str, Any]], None]] = []
_DELETE_NOTEBOOK_HOOKS: list[Callable[[str], None]] = []


def on_notebook_deleted(hook: Callable[[str], None]) -> None:
    if hook not in _DELETE_NOTEBOOK_HOOKS:
        _DELETE_NOTEBOOK_HOOKS.append(hook)


_INLINE_TAG_RE = re.compile(r"(?<![\w/#])#([^\W_][\w-]{0,39})", re.UNICODE)
_CHECKLIST_RE = re.compile(r"^(\s*[-*+]\s+\[)([ xX])(\]\s*.*)$")
_FENCE_RE = re.compile(r"^\s*```")
_SLUG_BAD_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_FTS_TOKEN_RE = re.compile(r"[\w\u00c0-\u024f\u4e00-\u9fff]+", re.UNICODE)
_WIKI_LINK_RE = re.compile(r"\[\[([^\[\]|\r\n]{1,240})(?:\|([^\[\]\r\n]{0,240}))?\]\]")
_INLINE_CODE_RE = re.compile(r"`[^`\r\n]+`")

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS notebooks (
        id TEXT PRIMARY KEY,
        scope TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL,
        mirror_path TEXT NOT NULL DEFAULT '',
        mirror_enabled INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_notebooks_scope_owner ON notebooks (scope, owner_id)",
    """CREATE TABLE IF NOT EXISTS notes (
        id TEXT PRIMARY KEY,
        notebook_id TEXT NOT NULL,
        notebook_name TEXT NOT NULL DEFAULT '',
        scope TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        created_by TEXT NOT NULL,
        updated_by TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT '',
        tags_json TEXT NOT NULL DEFAULT '[]',
        pinned INTEGER NOT NULL DEFAULT 0,
        etag TEXT NOT NULL,
        mirror_filename TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL,
        deleted_at REAL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_notes_scope_owner ON notes (scope, owner_id, deleted_at)",
    "CREATE INDEX IF NOT EXISTS idx_notes_notebook ON notes (notebook_id, deleted_at)",
    """CREATE TABLE IF NOT EXISTS note_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        body TEXT NOT NULL,
        tags_json TEXT NOT NULL,
        saved_by TEXT NOT NULL,
        saved_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_note_revisions_note ON note_revisions (note_id, id DESC)",
    """CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
        note_id UNINDEXED,
        title,
        body,
        tags,
        tokenize='unicode61'
    )""",
    """CREATE TABLE IF NOT EXISTS note_links (
        source_note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        target_title_norm TEXT NOT NULL,
        display_title TEXT NOT NULL,
        PRIMARY KEY (source_note_id, target_title_norm)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_note_links_target ON note_links (target_title_norm)",
    """CREATE TABLE IF NOT EXISTS note_templates (
        id TEXT PRIMARY KEY,
        scope TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL,
        title_template TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT '',
        tags_json TEXT NOT NULL DEFAULT '[]',
        created_by TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_note_templates_scope_owner ON note_templates (scope, owner_id)",
    # Locked notebooks (notes_locked.py): the notebook's key sealed under its passphrase, and its notes
    # sealed under that key. A locked note is never in `notes`, so search, links, Kib and exports of
    # the plain notes never meet it; only its id, notebook and times are readable here.
    """CREATE TABLE IF NOT EXISTS notebook_locks (
        notebook_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        box TEXT NOT NULL,
        locked_at REAL NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS locked_notes (
        id TEXT PRIMARY KEY,
        notebook_id TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        sealed TEXT NOT NULL,
        etag TEXT NOT NULL,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_locked_notes_notebook ON locked_notes (notebook_id)",
    "CREATE INDEX IF NOT EXISTS idx_notes_scope_owner_list ON notes (scope, owner_id, deleted_at, pinned DESC, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_notes_owner_deleted ON notes (owner_id, deleted_at)",
    "CREATE INDEX IF NOT EXISTS idx_locked_notes_owner ON locked_notes (owner_id)",
    """CREATE TABLE IF NOT EXISTS note_assets (
        id TEXT PRIMARY KEY,
        note_id TEXT NOT NULL,
        notebook_id TEXT NOT NULL,
        scope TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        uploaded_by TEXT NOT NULL DEFAULT '',
        filename TEXT NOT NULL DEFAULT '',
        mime_type TEXT NOT NULL DEFAULT 'image/webp',
        size_bytes INTEGER NOT NULL DEFAULT 0,
        width INTEGER NOT NULL DEFAULT 0,
        height INTEGER NOT NULL DEFAULT 0,
        sha256 TEXT NOT NULL DEFAULT '',
        created_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_note_assets_note ON note_assets (note_id, created_at ASC)",
    "CREATE INDEX IF NOT EXISTS idx_note_assets_notebook ON note_assets (notebook_id)",
    "CREATE INDEX IF NOT EXISTS idx_note_assets_owner ON note_assets (owner_id)",
    "CREATE INDEX IF NOT EXISTS idx_note_assets_uploaded_by ON note_assets (uploaded_by)",
    """CREATE TABLE IF NOT EXISTS locked_note_assets (
        id TEXT PRIMARY KEY,
        notebook_id TEXT NOT NULL,
        note_id TEXT NOT NULL,
        size_bytes INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_locked_note_assets_note ON locked_note_assets (note_id, created_at ASC)",
    "CREATE INDEX IF NOT EXISTS idx_locked_note_assets_notebook ON locked_note_assets (notebook_id)",
)
_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY: set[tuple[str, int]] = set()


class Refused(Exception):
    """Domain refusal mapped cleanly to HTTP responses by backend.api.notes."""

    def __init__(self, status: int, code: str = "", message: str = ""):
        super().__init__(message or f"{status} {code}")
        self.status = status
        self.code = code
        self.message = message


def _file_key(path: str) -> tuple[str, int]:
    abs_p = os.path.abspath(path)
    try:
        ino = os.stat(abs_p).st_ino
    except OSError:
        ino = 0
    return (abs_p, ino)


def _ensure_schema(path: str) -> None:
    key = _file_key(path)
    if key[1] != 0 and key in _SCHEMA_READY:
        return
    from backend.sqlite_conn import connect

    with _SCHEMA_LOCK:
        key = _file_key(path)
        if key[1] != 0 and key in _SCHEMA_READY:
            return
        fresh = key[1] == 0
        conn = connect("notes", path, readonly=False)
        try:
            for stmt in SCHEMA:
                conn.execute(stmt)
            asset_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(note_assets)").fetchall()}
            if asset_cols and "uploaded_by" not in asset_cols:
                conn.execute("ALTER TABLE note_assets ADD COLUMN uploaded_by TEXT NOT NULL DEFAULT ''")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_note_assets_uploaded_by ON note_assets (uploaded_by)")
            conn.commit()
            if fresh:
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    ignored("notes_store._open.chmod")
        finally:
            conn.close()
        new_key = _file_key(path)
        if new_key[1] != 0:
            _SCHEMA_READY.add(new_key)


def _open(write: bool) -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    _ensure_schema(DB_PATH)
    return connect("notes", DB_PATH, readonly=not write)


@contextlib.contextmanager
def _ro() -> Iterator[sqlite3.Connection]:
    if not os.path.exists(DB_PATH):
        with _WRITE:
            conn = _open(True)
            conn.close()
    conn = _open(False)
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
        " AND name IN ('note_links', 'note_templates', 'notebook_locks', 'locked_notes')"
    ).fetchall()
    if len(tables) < 4:
        conn.close()
        with _WRITE:
            wconn = _open(True)
            wconn.close()
        conn = _open(False)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def _rw() -> Iterator[sqlite3.Connection]:
    with _WRITE:
        conn = _open(True)
        try:
            with conn:
                yield conn
        finally:
            conn.close()


def reading() -> contextlib.AbstractContextManager[sqlite3.Connection]:
    """A read-only connection to notes.db, as this module's own readers use (notes_locked.py)."""
    return _ro()


def writing() -> contextlib.AbstractContextManager[sqlite3.Connection]:
    """A connection to notes.db in one transaction, under this module's write lock (notes_locked.py)."""
    return _rw()


def locked_notebook_ids(conn: sqlite3.Connection) -> set[str]:
    """The notebooks a person has locked with a passphrase (notes_locked.py)."""
    return {str(r["notebook_id"]) for r in conn.execute("SELECT notebook_id FROM notebook_locks").fetchall()}


def _refuse_locked(conn: sqlite3.Connection, notebook_id: str) -> None:
    """Plain notes never go into a locked notebook: a note there exists only sealed (notes_locked.py)."""
    if conn.execute("SELECT 1 FROM notebook_locks WHERE notebook_id = ?", (notebook_id,)).fetchone():
        raise Refused(
            409,
            "notebook_locked",
            "This notebook is locked. Notes can't be moved, copied or imported into it: open it and write them there.",
        )


def new_id() -> str:
    return _new_id()


def _new_id() -> str:
    return uuid.uuid4().hex[:16]


def _etag(title: str, body: str, tags: list[str], pinned: bool, notebook_id: str) -> str:
    payload = json.dumps([title, body, tags, bool(pinned), notebook_id], separators=(",", ":"), ensure_ascii=False)
    return f'"{hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]}"'


def _require_person(who: Who) -> None:
    if not who.uid or who.kind == "guest":
        raise Refused(403, "notes_forbidden", "Guests do not have access to Notes.")


def can_read(who: Who, scope: str, owner_id: str) -> bool:
    if not who.uid or who.kind == "guest":
        return False
    if scope == MINE:
        return owner_id == who.uid
    if who.kind == "auditor":
        return False
    return scope == HOUSEHOLD


def can_write(who: Who, scope: str, owner_id: str) -> bool:
    if not who.uid or who.kind in ("guest", "auditor"):
        return False
    if scope == MINE:
        return owner_id == who.uid
    if scope == HOUSEHOLD:
        return who.kind in ("adult", "admin")
    return False


def _owner_for_scope(who: Who, scope: str) -> str:
    if scope not in SCOPES:
        raise Refused(400, "invalid_scope", "Unknown notebook scope.")
    return who.uid if scope == MINE else ""


def _split_md_lines(text: str) -> list[str]:
    """Normalizes CRLF/CR to LF and splits strictly on '\n' (matching JS line indices)."""
    return re.sub(r"\r\n?", "\n", str(text or "")).split("\n")


def _iter_fence_lines(lines: list[str]) -> Iterator[tuple[int, str, bool]]:
    """Yields `(index, line, in_fence)` tracking indented and unindented fenced code blocks."""
    in_fence = False
    for idx, line in enumerate(lines):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            yield idx, line, True
            continue
        yield idx, line, in_fence


def extract_inline_tags(body: str) -> list[str]:
    """Extracts `#tag` tokens from Markdown body outside fenced code blocks."""
    out: list[str] = []
    seen: set[str] = set()
    for _idx, line, in_fence in _iter_fence_lines(_split_md_lines(body)):
        if in_fence:
            continue
        for match in _INLINE_TAG_RE.finditer(line):
            tag = match.group(1).strip().lower()
            if tag and tag not in seen:
                seen.add(tag)
                out.append(tag)
    return out


def normalize_tags(explicit: list[str] | None, body: str = "") -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw_tag in list(explicit or []) + extract_inline_tags(body):
        clean = str(raw_tag or "").strip().lstrip("#").strip().lower()
        clean = re.sub(r"[^\w-]+", "-", clean, flags=re.UNICODE).strip("-")
        if not clean or len(clean) > MAX_TAG_LEN or clean in seen:
            continue
        seen.add(clean)
        out.append(clean)
        if len(out) >= MAX_TAGS_PER_NOTE:
            break
    return out


def _checklist_stats(body: str) -> tuple[int, int]:
    total = 0
    done = 0
    for _idx, line, in_fence in _iter_fence_lines(_split_md_lines(body)):
        if in_fence:
            continue
        m = _CHECKLIST_RE.match(line)
        if m:
            total += 1
            if m.group(2).lower() == "x":
                done += 1
    return done, total


def _excerpt(body: str, limit: int = 140) -> str:
    lines = []
    for raw_line in str(body or "").splitlines():
        stripped = re.sub(r"^(\s*#{1,6}\s+|\s*[-*+]\s+\[[ xX]\]\s*|\s*[-*+]\s+|\s*>\s*)", "", raw_line).strip()
        if stripped and not stripped.startswith("```"):
            lines.append(stripped)
        if sum(len(x) for x in lines) >= limit:
            break
    joined = " ".join(lines).strip()
    return joined[:limit] + ("…" if len(joined) > limit else "")


def checklist_stats(body: str) -> tuple[int, int]:
    """(done, total) checklist items outside code blocks."""
    return _checklist_stats(body)


def excerpt(body: str, limit: int = 140) -> str:
    """A note's first words for its card in the list."""
    return _excerpt(body, limit)


def toggled_checklist_body(body: str, line_index: int, checked: bool | None) -> str:
    """The body with one `- [ ]` line ticked or cleared; Refused when that line is no checklist item."""
    lines = _split_md_lines(body)
    if line_index < 0 or line_index >= len(lines):
        raise Refused(400, "invalid_checklist_line", "Checklist line not found.")
    for idx, _ln, in_fence in _iter_fence_lines(lines):
        if idx == line_index and in_fence:
            raise Refused(400, "not_checklist_line", "Checklist items inside code blocks cannot be toggled.")
    m = _CHECKLIST_RE.match(lines[line_index])
    if not m:
        raise Refused(400, "not_checklist_line", "Selected line is not a checklist item.")
    want = (m.group(2).lower() != "x") if checked is None else bool(checked)
    lines[line_index] = f"{m.group(1)}{'x' if want else ' '}{m.group(3)}"
    return "\n".join(lines)


def bulk_checklist_body(body: str, action: str) -> str:
    """The body after `uncheck_all`, `check_all` or `clear_completed`, leaving code blocks alone."""
    if action not in ("uncheck_all", "check_all", "clear_completed"):
        raise Refused(400, "invalid_checklist_action", "Unknown checklist action.")
    out: list[str] = []
    for _idx, line, in_fence in _iter_fence_lines(_split_md_lines(body)):
        m = None if in_fence else _CHECKLIST_RE.match(line)
        if not m:
            out.append(line)
        elif action == "uncheck_all":
            out.append(f"{m.group(1)} {m.group(3)}")
        elif action == "check_all":
            out.append(f"{m.group(1)}x{m.group(3)}")
        elif m.group(2).lower() != "x":
            out.append(line)
    return "\n".join(out)


def _notebook_dict(row: sqlite3.Row, who: Who, note_count: int = 0) -> dict[str, Any]:
    scope = str(row["scope"])
    owner_id = str(row["owner_id"])
    return {
        "id": str(row["id"]),
        "scope": scope,
        "name": str(row["name"]),
        "note_count": int(note_count),
        "can_edit": can_write(who, scope, owner_id),
        "mirror_enabled": bool(row["mirror_enabled"]),
        "mirror_path": str(row["mirror_path"] or ""),
        "created_at": float(row["created_at"]),
        "updated_at": float(row["updated_at"]),
        "locked": False,
    }


def _note_dict(
    row: sqlite3.Row,
    who: Who,
    notebook_name: str = "",
    *,
    include_body: bool = True,
    asset_count: int = 0,
) -> dict[str, Any]:
    scope = str(row["scope"])
    owner_id = str(row["owner_id"])
    try:
        tags = json.loads(str(row["tags_json"] or "[]"))
        if not isinstance(tags, list):
            tags = []
    except (ValueError, TypeError):
        tags = []
    body = str(row["body"] or "")
    done, total = _checklist_stats(body)
    out: dict[str, Any] = {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "notebook_name": notebook_name or str(row["notebook_name"] or ""),
        "scope": scope,
        "title": str(row["title"] or ""),
        "excerpt": _excerpt(body),
        "tags": [str(t) for t in tags],
        "pinned": bool(row["pinned"]),
        "etag": str(row["etag"]),
        "checklist_done": done,
        "checklist_total": total,
        "can_edit": can_write(who, scope, owner_id),
        "created_by": str(row["created_by"]),
        "updated_by": str(row["updated_by"]),
        "created_at": float(row["created_at"]),
        "updated_at": float(row["updated_at"]),
        "deleted_at": float(row["deleted_at"]) if row["deleted_at"] is not None else None,
        "asset_count": int(asset_count),
    }
    if include_body:
        out["body"] = body
    return out


def _strip_snippet_sentinels(val: str) -> str:
    return str(val or "").replace(_SNIPPET_START, "").replace(_SNIPPET_END, "")


def _sync_fts(conn: sqlite3.Connection, note_id: str, title: str, body: str, tags: list[str], active: bool) -> None:
    conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (note_id,))
    if active:
        conn.execute(
            "INSERT INTO notes_fts (note_id, title, body, tags) VALUES (?, ?, ?, ?)",
            (
                note_id,
                _strip_snippet_sentinels(title),
                _strip_snippet_sentinels(body),
                _strip_snippet_sentinels(" ".join(tags)),
            ),
        )


def _norm_wiki_title(title: str) -> str:
    return re.sub(r"\s+", " ", str(title or "").strip()).casefold()


def _extract_wiki_links(body: str) -> list[tuple[str, str]]:
    """Extracts `[[Target]]` / `[[Target|Alias]]` targets outside fenced and inline code."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for _idx, line, in_fence in _iter_fence_lines(_split_md_lines(body)):
        if in_fence:
            continue
        cleaned = _INLINE_CODE_RE.sub("", line)
        for match in _WIKI_LINK_RE.finditer(cleaned):
            display = match.group(1).strip()[:MAX_TITLE_LEN]
            norm = _norm_wiki_title(display)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            out.append((norm, display))
            if len(out) >= MAX_WIKI_LINKS_PER_NOTE:
                return out
    return out


def _sync_links(conn: sqlite3.Connection, note_id: str, body: str, active: bool) -> None:
    conn.execute("DELETE FROM note_links WHERE source_note_id = ?", (note_id,))
    if not active:
        return
    for norm, display in _extract_wiki_links(body):
        conn.execute(
            "INSERT OR IGNORE INTO note_links (source_note_id, target_title_norm, display_title) VALUES (?, ?, ?)",
            (note_id, norm, display),
        )


def _prune_expired_deleted(conn: sqlite3.Connection, now: float | None = None) -> int:
    cutoff = (now if now is not None else time.time()) - KEEP_DELETED_S
    rows = conn.execute("SELECT id FROM notes WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,)).fetchall()
    asset_ids: list[str] = []
    for row in rows:
        nid = str(row["id"])
        asset_ids.extend(_delete_plain_assets_for_note(conn, nid))
        conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (nid,))
        conn.execute("DELETE FROM note_links WHERE source_note_id = ?", (nid,))
        conn.execute("DELETE FROM notes WHERE id = ?", (nid,))
    for aid in asset_ids:
        unlink_asset_file(aid, locked=False)
    return len(rows)


def _ensure_default_notebooks(conn: sqlite3.Connection, who: Who) -> tuple[str, str]:
    """Ensures the caller has at least one personal notebook and a shared Household notebook exists."""
    now = time.time()
    p_row = conn.execute(
        """SELECT id FROM notebooks WHERE scope = ? AND owner_id = ?
             AND id NOT IN (SELECT notebook_id FROM notebook_locks)
           ORDER BY created_at ASC LIMIT 1""",
        (MINE, who.uid),
    ).fetchone()  # a locked notebook is never where a new or brought-back note lands
    if p_row:
        personal_id = str(p_row["id"])
    else:
        personal_id = _new_id()
        conn.execute(
            "INSERT INTO notebooks (id, scope, owner_id, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (personal_id, MINE, who.uid, "General", now, now),
        )

    h_row = conn.execute(
        "SELECT id FROM notebooks WHERE scope = ? AND owner_id = '' ORDER BY created_at ASC LIMIT 1",
        (HOUSEHOLD,),
    ).fetchone()
    if h_row:
        household_id = str(h_row["id"])
    else:
        household_id = _new_id()
        conn.execute(
            "INSERT INTO notebooks (id, scope, owner_id, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (household_id, HOUSEHOLD, "", "Household", now, now),
        )
    return personal_id, household_id


def add_open_notebook(conn: sqlite3.Connection, who: Who) -> str:
    """A new empty notebook under Mine, for when the person's last open one is being locked
    (notes_locked.py): new notes land there, as in "General" on first use. Named "General", or
    "General 2" and so on when a notebook of that name is already there."""
    taken = {
        str(r["name"]).lower()
        for r in conn.execute("SELECT name FROM notebooks WHERE scope = ? AND owner_id = ?", (MINE, who.uid))
    }
    name, i = "General", 1
    while name.lower() in taken:
        i += 1
        name = f"General {i}"
    nb_id, now = _new_id(), time.time()
    conn.execute(
        "INSERT INTO notebooks (id, scope, owner_id, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (nb_id, MINE, who.uid, name, now, now),
    )
    return nb_id


def _record_revision(
    conn: sqlite3.Connection, note_id: str, title: str, body: str, tags_json: str, saved_by: str, saved_at: float
) -> None:
    conn.execute(
        "INSERT INTO note_revisions (note_id, title, body, tags_json, saved_by, saved_at) VALUES (?, ?, ?, ?, ?, ?)",
        (note_id, title, body, tags_json, saved_by, saved_at),
    )
    conn.execute(
        """DELETE FROM note_revisions
           WHERE note_id = ? AND id NOT IN (
               SELECT id FROM note_revisions WHERE note_id = ? ORDER BY id DESC LIMIT ?
           )""",
        (note_id, note_id, MAX_REVISIONS),
    )


# --- Markdown export & optional folder mirroring --------------------------------------------------


def safe_markdown_filename(title: str, note_id: str) -> str:
    raw = str(title or "").strip().lower()
    slug = _SLUG_BAD_RE.sub("-", raw).strip(".-")
    slug = slug[:60].strip(".-")
    short_id = re.sub(r"[^a-zA-Z0-9]", "", str(note_id or ""))[:8] or "note"
    if not slug:
        return f"note-{short_id}.md"
    return f"{slug}-{short_id}.md"


def _yaml_escape(val: str) -> str:
    return val.replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")


def render_note_markdown(note: dict[str, Any]) -> str:
    title = str(note.get("title") or "").strip() or "Untitled"
    notebook = str(note.get("notebook_name") or "").strip()
    tags = [str(t) for t in (note.get("tags") or [])]
    updated = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(note.get("updated_at") or time.time())))
    front = [
        "---",
        f'title: "{_yaml_escape(title)}"',
        f'notebook: "{_yaml_escape(notebook)}"',
        f'scope: "{_yaml_escape(str(note.get("scope") or MINE))}"',
        f"tags: [{', '.join(json.dumps(t) for t in tags)}]",
        f'updated: "{updated}"',
        "---",
        "",
    ]
    body = str(note.get("body") or "")
    if not body.lstrip().startswith("# "):
        front.append(f"# {title}")
        front.append("")
    front.append(body)
    text = "\n".join(front)
    return text if text.endswith("\n") else text + "\n"


def _principal_can_write_path(canonical: str, principal: Any) -> bool:
    if principal is None:
        return False
    has_any = getattr(principal, "has_any_scope", None)
    if callable(has_any):
        if not has_any(*MIRROR_WRITE_SCOPES):
            return False
    else:
        has_scope = getattr(principal, "has_scope", lambda _s: False)
        if not any(has_scope(s) for s in MIRROR_WRITE_SCOPES):
            return False
    try:
        check_user_path_access(canonical, principal, write=True)
        refuse_encrypted_mount(canonical)
        refuse_system_folder(canonical)
        refuse_private_inside(canonical, principal)
    except StarletteHTTPException:
        return False
    return True


def _is_under_homes(path: str, raw_path: str) -> bool:
    for home_root in places.homes_roots(resolve=True):
        prefix = home_root.rstrip("/")
        if path == prefix or path.startswith(prefix + "/"):
            return True
    norm_raw = os.path.normpath(raw_path)
    for home_root in places.homes_roots(resolve=False):
        prefix = home_root.rstrip("/")
        if norm_raw == prefix or norm_raw.startswith(prefix + "/"):
            return True
    return False


def validate_mirror_folder(folder_path: str, principal: Any, *, scope: str = MINE) -> str:
    """Validates a user-chosen share subfolder for optional `.md` mirroring."""
    cleaned = str(folder_path or "").strip()
    if not cleaned or "\x00" in cleaned:
        raise Refused(400, "invalid_mirror_path", "Choose a valid share folder path.")
    if ".." in cleaned.replace("\\", "/").split("/"):
        raise Refused(400, "invalid_mirror_path", "Folder path cannot contain parent traversal.")
    raw_path = cleaned.rstrip("/") or "/"
    try:
        remote_guard.require_reachable(raw_path)
    except StarletteHTTPException as exc:
        raise Refused(exc.status_code, "mirror_unreachable", str(exc.detail)) from exc
    if os.path.islink(raw_path):
        raise Refused(403, "mirror_symlink", "Symbolic links cannot be used as mirror folders.")
    canonical = resolve_within(raw_path, ALLOWED_BROWSE_ROOTS)
    if canonical is None:
        raise Refused(403, "mirror_outside_roots", "Mirror folder must be inside an allowed share.")
    if not any(no_link_below(root, raw_path) for root in ALLOWED_BROWSE_ROOTS):
        raise Refused(403, "mirror_symlink", "Symbolic links cannot be used as mirror folders.")
    if scope == HOUSEHOLD and _is_under_homes(canonical, raw_path):
        raise Refused(403, "mirror_private_home", "Household notebooks cannot mirror into a private home folder.")
    if not _principal_can_write_path(canonical, principal):
        raise Refused(403, "mirror_forbidden", "You do not have permission to write to this folder.")
    if not os.path.isdir(canonical):
        raise Refused(400, "mirror_not_dir", "Mirror target must be an existing folder.")
    if not os.access(canonical, os.W_OK | os.X_OK):
        raise Refused(403, "mirror_not_writable", "Mirror folder is not writable.")
    return canonical


def _atomic_write_md(folder: str, filename: str, content: str) -> str:
    try:
        target_raw = child_path(folder, filename)
    except ValueError as exc:
        raise Refused(400, "invalid_mirror_file", "Invalid mirror filename.") from exc
    target = resolve_within(target_raw, ALLOWED_BROWSE_ROOTS)
    if target is None or os.path.dirname(target) != folder:
        raise Refused(403, "mirror_outside_roots", "Mirrored file path is outside the allowed share.")
    if os.path.islink(target):
        raise Refused(403, "mirror_symlink", "Refusing to overwrite a symbolic link.")

    tmp_name = f".kiboto-note-{secrets.token_hex(8)}.tmp"
    tmp_raw = child_path(folder, tmp_name)
    tmp_path = resolve_within(tmp_raw, ALLOWED_BROWSE_ROOTS)
    if tmp_path is None:
        raise Refused(403, "mirror_outside_roots", "Temporary mirror path is outside the allowed share.")

    data = content.encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, flags, 0o600)
    try:
        view = memoryview(data)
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
    owned.like_folder(target)
    return target


def _remove_mirrored_file(folder: str, filename: str) -> None:
    if not folder or not filename:
        return
    try:
        raw = child_path(folder, filename)
    except ValueError:
        return
    target = resolve_within(raw, ALLOWED_BROWSE_ROOTS)
    if target is None or os.path.dirname(target) != folder or os.path.islink(target):
        return
    try:
        if os.path.isfile(target):
            os.unlink(target)
    except OSError:
        ignored("notes_store._remove_mirrored_file")


def _mirror_note_if_enabled(
    notebook_row: sqlite3.Row | dict[str, Any],
    note: dict[str, Any],
    old_filename: str,
    principal: Any,
) -> str:
    """Writes a single note to its notebook's mirror folder if mirroring is explicitly enabled."""
    if not notebook_row or not bool(notebook_row["mirror_enabled"]):
        return old_filename
    folder_raw = str(notebook_row["mirror_path"] or "").strip()
    if not folder_raw or principal is None:
        return old_filename
    try:
        folder = validate_mirror_folder(folder_raw, principal, scope=str(notebook_row["scope"]))
        new_name = safe_markdown_filename(str(note.get("title") or ""), str(note["id"]))
        if note.get("deleted_at") is not None:
            _remove_mirrored_file(folder, old_filename or new_name)
            return ""
        _atomic_write_md(folder, new_name, render_note_markdown(note))
        if old_filename and old_filename != new_name:
            _remove_mirrored_file(folder, old_filename)
        return new_name
    except (Refused, OSError):
        ignored("notes_store._mirror_note_if_enabled")
        return old_filename


# --- Kib RAG integration hooks --------------------------------------------------------------------


def register_rag_hook(callback: Callable[[dict[str, Any]], None]) -> None:
    """Registers a best-effort non-blocking callback invoked when notes change."""
    if callback not in _RAG_HOOKS:
        _RAG_HOOKS.append(callback)


def unregister_rag_hook(callback: Callable[[dict[str, Any]], None]) -> None:
    if callback in _RAG_HOOKS:
        _RAG_HOOKS.remove(callback)


def index_note_for_rag(note: dict[str, Any]) -> bool:
    """Best-effort, non-blocking Kib RAG hook respecting strict per-user privacy.

    Notes are indexed in the system-disk `notes_fts` table (never exposed across users).
    Registered RAG listeners receive a privacy-tagged document dict carrying `scope` and
    `owner_id` so personal notes stay strictly scoped to their owner.
    """
    try:
        payload = {
            "kind": "note",
            "id": str(note.get("id") or ""),
            "scope": str(note.get("scope") or MINE),
            "owner_id": str(note.get("owner_id") or "") if note.get("scope") == MINE else "",
            "title": str(note.get("title") or ""),
            "body": str(note.get("body") or ""),
            "tags": list(note.get("tags") or []),
            "deleted": note.get("deleted_at") is not None,
            "updated_at": float(note.get("updated_at") or time.time()),
        }
        for hook in list(_RAG_HOOKS):
            try:
                hook(payload)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error):
                ignored("notes_store.index_note_for_rag.hook")
        return True
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, sqlite3.Error):
        ignored("notes_store.index_note_for_rag")
        return False


def _build_fts_query(query: str) -> str:
    tokens = _FTS_TOKEN_RE.findall(str(query or "").strip())
    if not tokens:
        return ""
    return " AND ".join(f'"{tok}"*' for tok in tokens[:12])


_RAG_NOTE_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "what",
        "when",
        "where",
        "which",
        "about",
        "did",
        "does",
        "have",
        "has",
        "was",
        "were",
        "are",
        "you",
        "your",
        "my",
        "our",
        "note",
        "notes",
        "notebook",
        "write",
        "wrote",
        "written",
        "find",
        "show",
        "tell",
        "check",
        "look",
        "der",
        "die",
        "das",
        "und",
        "mit",
        "von",
        "wie",
        "mein",
        "meine",
        "notiz",
        "notizen",
        "que",
        "los",
        "las",
        "con",
        "por",
        "para",
        "una",
        "mis",
        "nota",
        "notas",
        "les",
        "des",
        "une",
        "pour",
        "avec",
        "dans",
        "mes",
        "sur",
    }
)


def notes_for_rag(
    user_id: str,
    query: str = "",
    limit: int = 10,
    *,
    include_household: bool = True,
    role: str = "",
) -> list[dict[str, Any]]:
    """Returns privacy-filtered active notes readable by `user_id` for Kib RAG grounding.

    Strictly refuses guests and auditors (`role in ("guest", "auditor")`) and enforces
    `(scope = 'personal' AND owner_id = user_id)` (plus `OR scope = 'household'` when
    `include_household` is True) and `deleted_at IS NULL`. Never reads `locked_notes`
    and never leaks private notes.
    """
    uid = str(user_id or "").strip()
    role_low = str(role or "").strip().lower()
    if not uid or role_low in ("guest", "auditor") or not os.path.exists(DB_PATH):
        return []
    lim = max(1, min(int(limit or 10), 50))
    q_raw = str(query or "").strip()
    fts_q = _build_fts_query(q_raw)
    if q_raw and not fts_q:
        return []
    scope_sql = (
        "((n.scope = ? AND n.owner_id = ?) OR n.scope = ?)" if include_household else "(n.scope = ? AND n.owner_id = ?)"
    )
    scope_params: tuple[Any, ...] = (MINE, uid, HOUSEHOLD) if include_household else (MINE, uid)
    with _ro() as conn:
        rows: list[sqlite3.Row] = []
        if fts_q:
            fts_sql = f"""SELECT n.id, n.notebook_name, n.scope, n.owner_id, n.title, n.body,
                               n.tags_json, n.updated_at
                        FROM notes_fts f
                        JOIN notes n ON n.id = f.note_id
                        WHERE notes_fts MATCH ?
                          AND n.deleted_at IS NULL
                          AND {scope_sql}
                        ORDER BY bm25(notes_fts), n.updated_at DESC
                        LIMIT ?"""
            try:
                rows = conn.execute(fts_sql, (fts_q, *scope_params, lim)).fetchall()
            except sqlite3.OperationalError:
                rows = []
            if not rows:
                tokens = [t.lower() for t in _FTS_TOKEN_RE.findall(q_raw)]
                meaningful = [t for t in tokens if len(t) >= 2 and t not in _RAG_NOTE_STOPWORDS][:8]
                if meaningful and len(meaningful) < len(tokens):
                    try:
                        rows = conn.execute(
                            fts_sql,
                            (" AND ".join(f'"{t}"*' for t in meaningful), *scope_params, lim),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
                if not rows and len(meaningful) >= 2:
                    try:
                        rows = conn.execute(
                            fts_sql,
                            (" OR ".join(f'"{t}"*' for t in meaningful), *scope_params, lim),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
        else:
            plain_scope_sql = (
                "((scope = ? AND owner_id = ?) OR scope = ?)" if include_household else "(scope = ? AND owner_id = ?)"
            )
            rows = conn.execute(
                f"""SELECT id, notebook_name, scope, owner_id, title, body, tags_json, updated_at
                    FROM notes
                    WHERE deleted_at IS NULL
                      AND {plain_scope_sql}
                    ORDER BY updated_at DESC
                    LIMIT ?""",
                (*scope_params, lim),
            ).fetchall()

    results: list[dict[str, Any]] = []
    for r in rows:
        try:
            tags = json.loads(str(r["tags_json"] or "[]"))
        except (ValueError, TypeError):
            tags = []
        results.append(
            {
                "id": str(r["id"]),
                "scope": str(r["scope"]),
                "notebook": str(r["notebook_name"] or ""),
                "title": str(r["title"] or ""),
                "body": str(r["body"] or ""),
                "excerpt": _excerpt(str(r["body"] or ""), 240),
                "tags": [str(t) for t in tags] if isinstance(tags, list) else [],
                "updated_at": float(r["updated_at"]),
            }
        )
    return results


# --- Notebooks CRUD -------------------------------------------------------------------------------


def _like_snippet(text: str, query: str, radius: int = 55) -> str:
    """Builds a non-HTML sentinel-marked excerpt around the first query match."""
    clean = str(text or "").replace(_SNIPPET_START, "").replace(_SNIPPET_END, "")
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return ""
    needle = str(query or "").strip()
    if not needle:
        return ""
    low = clean.casefold()
    pos = low.find(needle.casefold())
    match_len = len(needle)
    if pos < 0:
        for tok in _FTS_TOKEN_RE.findall(needle):
            p = low.find(tok.casefold())
            if p >= 0:
                pos = p
                match_len = len(tok)
                break
    if pos < 0:
        return ""
    start = max(0, pos - radius)
    end = min(len(clean), pos + match_len + radius)
    window = clean[start:end]
    rel_pos = pos - start
    marked = (
        window[:rel_pos]
        + _SNIPPET_START
        + window[rel_pos : rel_pos + match_len]
        + _SNIPPET_END
        + window[rel_pos + match_len :]
    )
    return ("…" if start > 0 else "") + marked + ("…" if end < len(clean) else "")


def _search_notes_with_snippets(conn: sqlite3.Connection, who: Who, q_clean: str) -> list[tuple[sqlite3.Row, str]]:
    """Searches active readable notes via FTS5 `snippet()` with `LIKE` fallback."""
    fts_q = _build_fts_query(q_clean)
    if fts_q:
        try:
            rows = conn.execute(
                """SELECT n.*,
                          snippet(notes_fts, 2, ?, ?, '…', 18) AS body_snip,
                          snippet(notes_fts, 1, ?, ?, '…', 12) AS title_snip
                   FROM notes_fts f
                   JOIN notes n ON n.id = f.note_id
                   WHERE notes_fts MATCH ?
                     AND n.deleted_at IS NULL
                     AND ((n.scope = ? AND n.owner_id = ?) OR n.scope = ?)
                   ORDER BY n.pinned DESC, bm25(notes_fts), n.updated_at DESC""",
                (_SNIPPET_START, _SNIPPET_END, _SNIPPET_START, _SNIPPET_END, fts_q, MINE, who.uid, HOUSEHOLD),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        if rows:
            results: list[tuple[sqlite3.Row, str]] = []
            for r in rows:
                if not can_read(who, str(r["scope"]), str(r["owner_id"])):
                    continue
                b_snip = str(r["body_snip"] or "")
                t_snip = str(r["title_snip"] or "")
                if _SNIPPET_START in b_snip:
                    snip = b_snip
                elif _SNIPPET_START in t_snip:
                    snip = t_snip
                else:
                    snip = _like_snippet(str(r["body"] or "") or str(r["title"] or ""), q_clean)
                results.append((r, snip))
            return results

    like = f"%{q_clean.lower()}%"
    like_rows = conn.execute(
        """SELECT * FROM notes
           WHERE deleted_at IS NULL
             AND ((scope = ? AND owner_id = ?) OR scope = ?)
             AND (LOWER(title) LIKE ? OR LOWER(body) LIKE ? OR LOWER(tags_json) LIKE ?)
           ORDER BY pinned DESC, updated_at DESC""",
        (MINE, who.uid, HOUSEHOLD, like, like, like),
    ).fetchall()
    out: list[tuple[sqlite3.Row, str]] = []
    for r in like_rows:
        if not can_read(who, str(r["scope"]), str(r["owner_id"])):
            continue
        snip = _like_snippet(str(r["body"] or ""), q_clean) or _like_snippet(str(r["title"] or ""), q_clean)
        out.append((r, snip))
    return out


def _backlink_counts(conn: sqlite3.Connection, who: Who, all_active: list[sqlite3.Row]) -> dict[str, int]:
    """Counts readable incoming wiki-links per active note id (strictly enforcing `can_read`)."""
    norm_to_ids: dict[str, list[str]] = {}
    for r in all_active:
        norm = _norm_wiki_title(str(r["title"] or ""))
        if norm:
            norm_to_ids.setdefault(norm, []).append(str(r["id"]))
    if not norm_to_ids:
        return {}
    link_rows = conn.execute(
        """SELECT l.source_note_id, l.target_title_norm, n.scope, n.owner_id
           FROM note_links l
           JOIN notes n ON n.id = l.source_note_id
           WHERE n.deleted_at IS NULL
             AND ((n.scope = ? AND n.owner_id = ?) OR n.scope = ?)""",
        (MINE, who.uid, HOUSEHOLD),
    ).fetchall()
    counts: dict[str, int] = {}
    for lr in link_rows:
        if not can_read(who, str(lr["scope"]), str(lr["owner_id"])):
            continue
        src_id = str(lr["source_note_id"])
        for tgt_id in norm_to_ids.get(str(lr["target_title_norm"]), ()):
            if tgt_id != src_id:
                counts[tgt_id] = counts.get(tgt_id, 0) + 1
    return counts


def _asset_counts_by_note(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        str(ar["note_id"]): int(ar["cnt"])
        for ar in conn.execute("SELECT note_id, COUNT(*) AS cnt FROM note_assets GROUP BY note_id").fetchall()
    }


def _overview_meta(
    who: Who,
    all_active: list[sqlite3.Row],
    nb_rows: list[sqlite3.Row],
    nb_counts: dict[str, int],
    locked_counts: dict[str, int],
    tag_counts: dict[str, int],
) -> tuple[list[dict[str, str]], list[dict[str, Any]], list[dict[str, Any]]]:
    link_targets = [
        {"id": str(r["id"]), "title": str(r["title"] or ""), "scope": str(r["scope"])}
        for r in all_active
        if str(r["title"] or "").strip()
    ]
    notebooks_out = [_notebook_dict(r, who, nb_counts.get(str(r["id"]), 0)) for r in nb_rows]
    for nb_out in notebooks_out:
        if nb_out["id"] in locked_counts:
            nb_out["locked"], nb_out["note_count"] = True, locked_counts[nb_out["id"]]
    tags_out = [{"name": k, "count": v} for k, v in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return link_targets, notebooks_out, tags_out


def overview(
    who: Who,
    *,
    scope: str | None = None,
    notebook_id: str | None = None,
    tag: str = "",
    pinned: bool = False,
    query: str = "",
    include_body: bool = False,
) -> dict[str, Any]:
    _require_person(who)
    if scope and scope not in SCOPES:
        raise Refused(400, "invalid_scope", "Unknown notebook scope.")

    with _rw() as conn:
        _prune_expired_deleted(conn)
        if who.kind != "auditor":
            _ensure_default_notebooks(conn, who)

        if who.kind == "auditor":
            nb_rows = conn.execute(
                """SELECT * FROM notebooks
                   WHERE scope = ? AND owner_id = ?
                   ORDER BY LOWER(name) ASC, created_at ASC""",
                (MINE, who.uid),
            ).fetchall()
        else:
            nb_rows = conn.execute(
                """SELECT * FROM notebooks
                   WHERE (scope = ? AND owner_id = ?) OR scope = ?
                   ORDER BY CASE WHEN scope = ? THEN 0 ELSE 1 END, LOWER(name) ASC, created_at ASC""",
                (MINE, who.uid, HOUSEHOLD, MINE),
            ).fetchall()
        nb_names = {str(r["id"]): str(r["name"]) for r in nb_rows}

        if who.kind == "auditor":
            count_rows = conn.execute(
                """SELECT notebook_id, COUNT(*) AS cnt FROM notes
                   WHERE deleted_at IS NULL
                     AND scope = ? AND owner_id = ?
                   GROUP BY notebook_id""",
                (MINE, who.uid),
            ).fetchall()
        else:
            count_rows = conn.execute(
                """SELECT notebook_id, COUNT(*) AS cnt FROM notes
                   WHERE deleted_at IS NULL
                     AND ((scope = ? AND owner_id = ?) OR scope = ?)
                   GROUP BY notebook_id""",
                (MINE, who.uid, HOUSEHOLD),
            ).fetchall()
        nb_counts = {str(r["notebook_id"]): int(r["cnt"]) for r in count_rows}
        locked_counts = {nb_id: 0 for nb_id in locked_notebook_ids(conn)}
        for r in conn.execute(
            "SELECT notebook_id, COUNT(*) AS cnt FROM locked_notes WHERE owner_id = ? GROUP BY notebook_id", (who.uid,)
        ).fetchall():
            locked_counts[str(r["notebook_id"])] = int(r["cnt"])

        if who.kind == "auditor":
            all_active = conn.execute(
                """SELECT * FROM notes
                   WHERE deleted_at IS NULL
                     AND scope = ? AND owner_id = ?
                   ORDER BY pinned DESC, updated_at DESC""",
                (MINE, who.uid),
            ).fetchall()
        else:
            all_active = conn.execute(
                """SELECT * FROM notes
                   WHERE deleted_at IS NULL
                     AND ((scope = ? AND owner_id = ?) OR scope = ?)
                   ORDER BY pinned DESC, updated_at DESC""",
                (MINE, who.uid, HOUSEHOLD),
            ).fetchall()

        all_count = len(all_active)
        pinned_count = sum(1 for r in all_active if int(r["pinned"]))
        tag_counts: dict[str, int] = {}
        for r in all_active:
            try:
                tlist = json.loads(str(r["tags_json"] or "[]"))
            except (ValueError, TypeError):
                tlist = []
            for tname in tlist:
                key = str(tname).strip().lower()
                if key:
                    tag_counts[key] = tag_counts.get(key, 0) + 1

        if can_write(who, HOUSEHOLD, ""):
            del_row = conn.execute(
                """SELECT COUNT(*) AS cnt FROM notes
                   WHERE deleted_at IS NOT NULL
                     AND ((scope = ? AND owner_id = ?) OR scope = ?)""",
                (MINE, who.uid, HOUSEHOLD),
            ).fetchone()
        else:
            del_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM notes WHERE deleted_at IS NOT NULL AND scope = ? AND owner_id = ?",
                (MINE, who.uid),
            ).fetchone()
        deleted_count = int(del_row["cnt"]) if del_row else 0
        bl_counts = _backlink_counts(conn, who, all_active)

        q_clean = str(query or "").strip()
        if q_clean:
            matched_pairs = _search_notes_with_snippets(conn, who, q_clean)
        else:
            matched_pairs = [(r, "") for r in all_active]
        asset_counts = _asset_counts_by_note(conn)

    tag_filter = str(tag or "").strip().lstrip("#").lower()
    notes_out: list[dict[str, Any]] = []
    for row, snip in matched_pairs:
        if scope and str(row["scope"]) != scope:
            continue
        if notebook_id and str(row["notebook_id"]) != notebook_id:
            continue
        if pinned and not int(row["pinned"]):
            continue
        nid = str(row["id"])
        item = _note_dict(
            row,
            who,
            nb_names.get(str(row["notebook_id"]), ""),
            include_body=include_body,
            asset_count=asset_counts.get(nid, 0),
        )
        if tag_filter and tag_filter not in item["tags"]:
            continue
        item["backlink_count"] = bl_counts.get(item["id"], 0)
        item["match_snippet"] = snip
        notes_out.append(item)

    link_targets, notebooks_out, tags_out = _overview_meta(
        who, all_active, nb_rows, nb_counts, locked_counts, tag_counts
    )
    return {
        "notebooks": notebooks_out,
        "notes": notes_out,
        "tags": tags_out,
        "link_targets": link_targets,
        "counts": {"all": all_count, "pinned": pinned_count, "deleted": deleted_count},
        "me": {
            "kind": who.kind,
            "admin": who.admin,
            "can_edit_household": can_write(who, HOUSEHOLD, ""),
        },
    }


def create_notebook(who: Who, scope: str, name: str) -> dict[str, Any]:
    _require_person(who)
    owner_id = _owner_for_scope(who, scope)
    if not can_write(who, scope, owner_id):
        raise Refused(403, "notebook_forbidden", "You cannot create notebooks in Household.")
    clean = str(name or "").strip()
    if not clean or len(clean) > MAX_NOTEBOOK_NAME_LEN:
        raise Refused(400, "invalid_notebook_name", "Notebook name must be 1 to 80 characters.")

    with _rw() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notebooks WHERE scope = ? AND owner_id = ?",
            (scope, owner_id),
        ).fetchone()
        if cnt and int(cnt["cnt"]) >= MAX_NOTEBOOKS_PER_SCOPE:
            raise Refused(507, "notebooks_quota_exceeded", "Notebook limit reached.")
        dup = conn.execute(
            "SELECT id FROM notebooks WHERE scope = ? AND owner_id = ? AND LOWER(name) = LOWER(?)",
            (scope, owner_id, clean),
        ).fetchone()
        if dup:
            raise Refused(409, "notebook_exists", "A notebook with that name already exists.")
        now = time.time()
        nb_id = _new_id()
        conn.execute(
            "INSERT INTO notebooks (id, scope, owner_id, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (nb_id, scope, owner_id, clean, now, now),
        )
        row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (nb_id,)).fetchone()
    return _notebook_dict(row, who, 0)


def rename_notebook(who: Who, notebook_id: str, name: str) -> dict[str, Any]:
    _require_person(who)
    clean = str(name or "").strip()
    if not clean or len(clean) > MAX_NOTEBOOK_NAME_LEN:
        raise Refused(400, "invalid_notebook_name", "Notebook name must be 1 to 80 characters.")

    with _rw() as conn:
        row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        if not can_write(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(403, "notebook_forbidden", "You cannot edit this notebook.")
        dup = conn.execute(
            "SELECT id FROM notebooks WHERE scope = ? AND owner_id = ? AND LOWER(name) = LOWER(?) AND id != ?",
            (row["scope"], row["owner_id"], clean, notebook_id),
        ).fetchone()
        if dup:
            raise Refused(409, "notebook_exists", "A notebook with that name already exists.")
        now = time.time()
        conn.execute("UPDATE notebooks SET name = ?, updated_at = ? WHERE id = ?", (clean, now, notebook_id))
        conn.execute("UPDATE notes SET notebook_name = ? WHERE notebook_id = ?", (clean, notebook_id))
        updated = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        is_locked = notebook_id in locked_notebook_ids(conn)
        if is_locked:
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM locked_notes WHERE notebook_id = ? AND owner_id = ?",
                (notebook_id, who.uid),
            ).fetchone()
        else:
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM notes WHERE notebook_id = ? AND deleted_at IS NULL",
                (notebook_id,),
            ).fetchone()
    out = _notebook_dict(updated, who, int(cnt_row["cnt"]) if cnt_row else 0)
    if is_locked:
        out["locked"] = True
    return out


def delete_notebook(who: Who, notebook_id: str, principal: Any = None) -> dict[str, Any]:
    """Deletes a notebook and soft-deletes any active notes inside it into 30-day Recently Deleted."""
    _require_person(who)
    to_remove: list[tuple[str, str]] = []
    rag_notes: list[dict[str, Any]] = []
    locked_asset_ids: list[str] = []
    with _rw() as conn:
        row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        if not can_write(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(403, "notebook_forbidden", "You cannot delete this notebook.")

        siblings = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notebooks WHERE scope = ? AND owner_id = ?",
            (row["scope"], row["owner_id"]),
        ).fetchone()
        if siblings and int(siblings["cnt"]) <= 1:
            raise Refused(400, "last_notebook", "You cannot delete the last notebook in this section.")

        now = time.time()
        active_notes = conn.execute(
            "SELECT * FROM notes WHERE notebook_id = ? AND deleted_at IS NULL",
            (notebook_id,),
        ).fetchall()
        nb_scope = str(row["scope"])
        mirror_folder = str(row["mirror_path"] or "") if int(row["mirror_enabled"]) else ""
        for nr in active_notes:
            nid = str(nr["id"])
            conn.execute(
                "UPDATE notes SET deleted_at = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                (now, now, who.uid, nid),
            )
            _sync_fts(conn, nid, "", "", [], False)
            _sync_links(conn, nid, "", False)
            if mirror_folder and str(nr["mirror_filename"] or ""):
                to_remove.append((mirror_folder, str(nr["mirror_filename"])))
            rag_notes.append(
                {
                    "id": nid,
                    "scope": str(nr["scope"]),
                    "owner_id": str(nr["owner_id"]),
                    "deleted_at": now,
                    "updated_at": now,
                }
            )
        conn.execute("DELETE FROM notebooks WHERE id = ?", (notebook_id,))
        # a locked notebook's notes go with it for good: sealed, they can't wait in Recently Deleted
        locked_asset_ids = [
            str(ar["id"])
            for ar in conn.execute("SELECT id FROM locked_note_assets WHERE notebook_id = ?", (notebook_id,)).fetchall()
        ]
        conn.execute("DELETE FROM locked_note_assets WHERE notebook_id = ?", (notebook_id,))
        gone_locked = conn.execute("DELETE FROM locked_notes WHERE notebook_id = ?", (notebook_id,)).rowcount
        conn.execute("DELETE FROM notebook_locks WHERE notebook_id = ?", (notebook_id,))

    for aid in locked_asset_ids:
        unlink_asset_file(aid, locked=True)

    for hook in list(_DELETE_NOTEBOOK_HOOKS):
        try:
            hook(notebook_id)
        except (OSError, ValueError, RuntimeError, KeyError):
            ignored("notes_store.delete_notebook.hook")

    if principal is not None and to_remove:
        try:
            validated = validate_mirror_folder(to_remove[0][0], principal, scope=nb_scope)
            for _, fname in to_remove:
                _remove_mirrored_file(validated, fname)
        except Refused:
            ignored("notes_store.delete_notebook.mirror_cleanup")

    for rn in rag_notes:
        index_note_for_rag(rn)
    return {"status": "ok", "trashed_notes": len(rag_notes), "removed_locked_notes": int(gone_locked or 0)}


def configure_notebook_mirror(
    who: Who, notebook_id: str, *, enabled: bool, folder_path: str, principal: Any
) -> dict[str, Any]:
    _require_person(who)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        nb_scope = str(row["scope"])
        nb_owner = str(row["owner_id"])
        if not can_write(who, nb_scope, nb_owner):
            raise Refused(403, "notebook_forbidden", "You cannot change mirror settings for this notebook.")
        if enabled and notebook_id in locked_notebook_ids(conn):
            raise Refused(409, "notebook_locked", "A locked notebook can't be copied into a shared folder.")

    canonical = ""
    if enabled or folder_path.strip():
        canonical = validate_mirror_folder(folder_path, principal, scope=nb_scope)

    with _rw() as conn:
        row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        if not can_write(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(403, "notebook_forbidden", "You cannot change mirror settings for this notebook.")
        if enabled and notebook_id in locked_notebook_ids(conn):
            raise Refused(409, "notebook_locked", "A locked notebook can't be copied into a shared folder.")
        now = time.time()
        next_path = canonical if enabled else (canonical or str(row["mirror_path"] or ""))
        conn.execute(
            "UPDATE notebooks SET mirror_enabled = ?, mirror_path = ?, updated_at = ? WHERE id = ?",
            (1 if enabled else 0, next_path, now, notebook_id),
        )
        updated = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        cnt_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notes WHERE notebook_id = ? AND deleted_at IS NULL",
            (notebook_id,),
        ).fetchone()
    synced = 0
    if enabled:
        synced = sync_notebook_mirror(who, notebook_id, principal)["synced"]
    out = _notebook_dict(updated, who, int(cnt_row["cnt"]) if cnt_row else 0)
    out["synced"] = synced
    return out


def sync_notebook_mirror(who: Who, notebook_id: str, principal: Any) -> dict[str, Any]:
    _require_person(who)
    with _ro() as conn:
        nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        if not nb or not can_read(who, str(nb["scope"]), str(nb["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        if not can_write(who, str(nb["scope"]), str(nb["owner_id"])):
            raise Refused(403, "notebook_forbidden", "You cannot sync this notebook.")
        if not int(nb["mirror_enabled"]) or not str(nb["mirror_path"] or "").strip():
            raise Refused(400, "mirror_disabled", "Folder mirroring is not enabled for this notebook.")
        if notebook_id in locked_notebook_ids(conn):
            raise Refused(409, "notebook_locked", "A locked notebook can't be copied into a shared folder.")
        folder = validate_mirror_folder(str(nb["mirror_path"]), principal, scope=str(nb["scope"]))
        nb_name = str(nb["name"])
        rows = conn.execute(
            "SELECT * FROM notes WHERE notebook_id = ? AND deleted_at IS NULL",
            (notebook_id,),
        ).fetchall()

    updates: list[tuple[str, str]] = []
    synced = 0
    for r in rows:
        note = _note_dict(r, who, nb_name)
        new_name = safe_markdown_filename(note["title"], note["id"])
        old_name = str(r["mirror_filename"] or "")
        _atomic_write_md(folder, new_name, render_note_markdown(note))
        if old_name and old_name != new_name:
            _remove_mirrored_file(folder, old_name)
        updates.append((new_name, note["id"]))
        synced += 1

    if updates:
        with _rw() as conn:
            for fname, nid in updates:
                conn.execute("UPDATE notes SET mirror_filename = ? WHERE id = ?", (fname, nid))
    return {"status": "ok", "synced": synced, "folder": folder}


# --- Notes CRUD, Checklists, Revisions & 30-day Trash ---------------------------------------------


def create_note(
    who: Who,
    *,
    notebook_id: str | None = None,
    scope: str = MINE,
    title: str = "",
    body: str = "",
    tags: list[str] | None = None,
    pinned: bool = False,
    principal: Any = None,
) -> dict[str, Any]:
    _require_person(who)
    if len(body.encode("utf-8")) > MAX_NOTE_BYTES:
        raise Refused(413, "note_too_large", "Note exceeds the 512 KB size limit.")
    clean_title = str(title or "").strip()[:MAX_TITLE_LEN]
    norm_tags = normalize_tags(tags, body)
    tags_json = json.dumps(norm_tags, ensure_ascii=False)

    with _rw() as conn:
        personal_id, household_id = _ensure_default_notebooks(conn, who)
        target_nb_id = notebook_id or (household_id if scope == HOUSEHOLD else personal_id)
        nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (target_nb_id,)).fetchone()
        if not nb or not can_read(who, str(nb["scope"]), str(nb["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        nb_scope = str(nb["scope"])
        nb_owner = str(nb["owner_id"])
        if not can_write(who, nb_scope, nb_owner):
            raise Refused(403, "note_forbidden", "You cannot create notes in this notebook.")
        _refuse_locked(conn, target_nb_id)

        if notes_created_by(conn, who.uid) >= MAX_NOTES_PER_USER:
            raise Refused(507, "notes_quota_exceeded", "Note limit reached. Permanently delete old notes first.")

        now = time.time()
        nid = _new_id()
        et = _etag(clean_title, body, norm_tags, pinned, target_nb_id)
        nb_name = str(nb["name"])
        conn.execute(
            """INSERT INTO notes (
                id, notebook_id, notebook_name, scope, owner_id, created_by, updated_by,
                title, body, tags_json, pinned, etag, mirror_filename, created_at, updated_at, deleted_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, NULL)""",
            (
                nid,
                target_nb_id,
                nb_name,
                nb_scope,
                nb_owner,
                who.uid,
                who.uid,
                clean_title,
                body,
                tags_json,
                1 if pinned else 0,
                et,
                now,
                now,
            ),
        )
        _sync_fts(conn, nid, clean_title, body, norm_tags, True)
        _sync_links(conn, nid, body, True)
        row = conn.execute("SELECT * FROM notes WHERE id = ?", (nid,)).fetchone()
        nb_snap = dict(nb)
        note_out = _note_dict(row, who, nb_name)

    mirrored = _mirror_note_if_enabled(nb_snap, note_out, "", principal)
    if mirrored:
        with _rw() as conn:
            conn.execute("UPDATE notes SET mirror_filename = ? WHERE id = ?", (mirrored, nid))
    index_note_for_rag({**note_out, "owner_id": nb_owner})
    return note_out


def get_note(who: Who, note_id: str) -> dict[str, Any]:
    _require_person(who)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        nb = conn.execute("SELECT name FROM notebooks WHERE id = ?", (row["notebook_id"],)).fetchone()
        nb_name = str(nb["name"]) if nb else str(row["notebook_name"] or "")
        ac_row = conn.execute("SELECT COUNT(*) AS cnt FROM note_assets WHERE note_id = ?", (note_id,)).fetchone()
    return _note_dict(row, who, nb_name, asset_count=int(ac_row["cnt"] if ac_row else 0))


def update_note(
    who: Who,
    note_id: str,
    *,
    title: str | None = None,
    body: str | None = None,
    tags: list[str] | None = None,
    pinned: bool | None = None,
    notebook_id: str | None = None,
    if_match: str = "",
    principal: Any = None,
) -> dict[str, Any]:
    _require_person(who)
    if body is not None and len(body.encode("utf-8")) > MAX_NOTE_BYTES:
        raise Refused(413, "note_too_large", "Note exceeds the 512 KB size limit.")

    old_mirror_info: tuple[dict[str, Any] | None, str] = (None, "")
    with _rw() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        cur_scope = str(row["scope"])
        cur_owner = str(row["owner_id"])
        if not can_write(who, cur_scope, cur_owner):
            raise Refused(403, "note_forbidden", "You cannot edit this note.")
        if if_match and if_match != str(row["etag"]):
            raise Refused(409, "note_conflict", "This note was changed elsewhere. Reload and try again.")

        old_nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (row["notebook_id"],)).fetchone()
        old_nb_dict = dict(old_nb) if old_nb else None
        old_fname = str(row["mirror_filename"] or "")

        new_nb_id = str(row["notebook_id"])
        new_nb_name = str(old_nb["name"]) if old_nb else str(row["notebook_name"] or "")
        new_scope = cur_scope
        new_owner = cur_owner
        target_nb_dict = old_nb_dict

        if notebook_id is not None and notebook_id != new_nb_id:
            target_nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
            if not target_nb or not can_read(who, str(target_nb["scope"]), str(target_nb["owner_id"])):
                raise Refused(404, "notebook_not_found", "Target notebook not found.")
            if not can_write(who, str(target_nb["scope"]), str(target_nb["owner_id"])):
                raise Refused(403, "note_forbidden", "You cannot move notes into that notebook.")
            _refuse_locked(conn, notebook_id)
            new_nb_id = str(target_nb["id"])
            new_nb_name = str(target_nb["name"])
            new_scope = str(target_nb["scope"])
            new_owner = str(target_nb["owner_id"])
            target_nb_dict = dict(target_nb)
            if old_nb_dict and old_fname:
                old_mirror_info = (old_nb_dict, old_fname)

        cur_title = str(row["title"] or "")
        cur_body = str(row["body"] or "")
        cur_tags_json = str(row["tags_json"] or "[]")
        try:
            cur_tags = json.loads(cur_tags_json)
            if not isinstance(cur_tags, list):
                cur_tags = []
        except (ValueError, TypeError):
            cur_tags = []

        new_title = cur_title if title is None else str(title).strip()[:MAX_TITLE_LEN]
        new_body = cur_body if body is None else str(body)
        if tags is not None:
            new_tags = normalize_tags(tags, new_body)
        elif body is not None:
            new_tags = normalize_tags([str(t) for t in cur_tags], new_body)
        else:
            new_tags = [str(t) for t in cur_tags]
        new_tags_json = json.dumps(new_tags, ensure_ascii=False)
        new_pinned = bool(row["pinned"]) if pinned is None else bool(pinned)

        now = time.time()
        meaningful_change = (new_title != cur_title) or (new_body != cur_body) or (new_tags_json != cur_tags_json)
        if meaningful_change:
            _record_revision(
                conn, note_id, cur_title, cur_body, cur_tags_json, str(row["updated_by"]), float(row["updated_at"])
            )

        et = _etag(new_title, new_body, new_tags, new_pinned, new_nb_id)
        conn.execute(
            """UPDATE notes
               SET notebook_id = ?, notebook_name = ?, scope = ?, owner_id = ?,
                   title = ?, body = ?, tags_json = ?, pinned = ?, etag = ?,
                   updated_by = ?, updated_at = ?
               WHERE id = ?""",
            (
                new_nb_id,
                new_nb_name,
                new_scope,
                new_owner,
                new_title,
                new_body,
                new_tags_json,
                1 if new_pinned else 0,
                et,
                who.uid,
                now,
                note_id,
            ),
        )
        if new_nb_id != str(row["notebook_id"]) or new_scope != cur_scope or new_owner != cur_owner:
            conn.execute(
                "UPDATE note_assets SET notebook_id = ?, scope = ?, owner_id = ? WHERE note_id = ?",
                (new_nb_id, new_scope, new_owner, note_id),
            )
        _sync_fts(conn, note_id, new_title, new_body, new_tags, True)
        _sync_links(conn, note_id, new_body, True)
        updated = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        ac_row = conn.execute("SELECT COUNT(*) AS cnt FROM note_assets WHERE note_id = ?", (note_id,)).fetchone()
        note_out = _note_dict(updated, who, new_nb_name, asset_count=int(ac_row["cnt"] if ac_row else 0))

    if old_mirror_info[0] and bool(old_mirror_info[0].get("mirror_enabled")) and principal is not None:
        try:
            old_folder = validate_mirror_folder(
                str(old_mirror_info[0].get("mirror_path") or ""),
                principal,
                scope=str(old_mirror_info[0].get("scope") or MINE),
            )
            _remove_mirrored_file(old_folder, old_mirror_info[1])
        except Refused:
            ignored("notes_store.update_note.old_mirror_cleanup")

    if target_nb_dict:
        new_fname = _mirror_note_if_enabled(
            target_nb_dict, note_out, "" if old_mirror_info[0] else old_fname, principal
        )
        if new_fname != old_fname:
            with _rw() as conn:
                conn.execute("UPDATE notes SET mirror_filename = ? WHERE id = ?", (new_fname, note_id))

    index_note_for_rag({**note_out, "owner_id": new_owner})
    return note_out


def toggle_checklist(
    who: Who, note_id: str, line_index: int, *, checked: bool | None = None, principal: Any = None
) -> dict[str, Any]:
    """Atomically toggles `- [ ]` <-> `- [x]` at `line_index` outside fenced code blocks."""
    _require_person(who)
    nb_dict: dict[str, Any] | None = None
    old_fname = ""
    cur_owner = ""
    with _rw() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        cur_scope = str(row["scope"])
        cur_owner = str(row["owner_id"])
        if not can_write(who, cur_scope, cur_owner):
            raise Refused(403, "note_forbidden", "You cannot edit this note.")

        cur_body = str(row["body"] or "")
        lines = _split_md_lines(cur_body)
        if line_index < 0 or line_index >= len(lines):
            raise Refused(400, "invalid_checklist_line", "Checklist line not found.")

        target_in_fence = False
        for idx, _ln, in_fence in _iter_fence_lines(lines):
            if idx == line_index:
                target_in_fence = in_fence
                break
        if target_in_fence:
            raise Refused(400, "not_checklist_line", "Checklist items inside code blocks cannot be toggled.")

        m = _CHECKLIST_RE.match(lines[line_index])
        if not m:
            raise Refused(400, "not_checklist_line", "Selected line is not a checklist item.")

        was_checked = m.group(2).lower() == "x"
        want = (not was_checked) if checked is None else bool(checked)
        lines[line_index] = f"{m.group(1)}{'x' if want else ' '}{m.group(3)}"
        new_body = "\n".join(lines)

        cur_title = str(row["title"] or "")
        cur_tags_json = str(row["tags_json"] or "[]")
        try:
            cur_tags = json.loads(cur_tags_json)
            if not isinstance(cur_tags, list):
                cur_tags = []
        except (ValueError, TypeError):
            cur_tags = []
        new_tags = normalize_tags([str(t) for t in cur_tags], new_body)
        new_tags_json = json.dumps(new_tags, ensure_ascii=False)
        now = time.time()
        if new_body != cur_body:
            _record_revision(
                conn, note_id, cur_title, cur_body, cur_tags_json, str(row["updated_by"]), float(row["updated_at"])
            )
        et = _etag(cur_title, new_body, new_tags, bool(row["pinned"]), str(row["notebook_id"]))
        conn.execute(
            """UPDATE notes
               SET body = ?, tags_json = ?, etag = ?, updated_by = ?, updated_at = ?
               WHERE id = ?""",
            (new_body, new_tags_json, et, who.uid, now, note_id),
        )
        _sync_fts(conn, note_id, cur_title, new_body, new_tags, True)
        _sync_links(conn, note_id, new_body, True)
        nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (row["notebook_id"],)).fetchone()
        nb_dict = dict(nb) if nb else None
        nb_name = str(nb["name"]) if nb else str(row["notebook_name"] or "")
        old_fname = str(row["mirror_filename"] or "")
        updated = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        note_out = _note_dict(updated, who, nb_name)

    if nb_dict:
        new_fname = _mirror_note_if_enabled(nb_dict, note_out, old_fname, principal)
        if new_fname != old_fname:
            with _rw() as conn:
                conn.execute("UPDATE notes SET mirror_filename = ? WHERE id = ?", (new_fname, note_id))
    index_note_for_rag({**note_out, "owner_id": cur_owner})
    return note_out


def list_revisions(who: Who, note_id: str) -> list[dict[str, Any]]:
    _require_person(who)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        revs = conn.execute(
            "SELECT * FROM note_revisions WHERE note_id = ? ORDER BY id DESC LIMIT ?",
            (note_id, MAX_REVISIONS),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in revs:
        try:
            tags = json.loads(str(r["tags_json"] or "[]"))
        except (ValueError, TypeError):
            tags = []
        body = str(r["body"] or "")
        out.append(
            {
                "id": int(r["id"]),
                "note_id": str(r["note_id"]),
                "title": str(r["title"] or ""),
                "body": body,
                "excerpt": _excerpt(body, 120),
                "tags": [str(t) for t in tags] if isinstance(tags, list) else [],
                "saved_by": str(r["saved_by"]),
                "saved_at": float(r["saved_at"]),
            }
        )
    return out


def restore_revision(who: Who, note_id: str, rev_id: int, principal: Any = None) -> dict[str, Any]:
    _require_person(who)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        if not can_write(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(403, "note_forbidden", "You cannot restore revisions for this note.")
        rev = conn.execute(
            "SELECT * FROM note_revisions WHERE id = ? AND note_id = ?",
            (rev_id, note_id),
        ).fetchone()
        if not rev:
            raise Refused(404, "revision_not_found", "Revision not found.")
        try:
            rev_tags = json.loads(str(rev["tags_json"] or "[]"))
        except (ValueError, TypeError):
            rev_tags = []
        target_title = str(rev["title"] or "")
        target_body = str(rev["body"] or "")

    return update_note(
        who,
        note_id,
        title=target_title,
        body=target_body,
        tags=[str(t) for t in rev_tags] if isinstance(rev_tags, list) else [],
        principal=principal,
    )


def soft_delete_note(who: Who, note_id: str, principal: Any = None) -> dict[str, str]:
    _require_person(who)
    nb_dict: dict[str, Any] | None = None
    old_fname = ""
    owner_id = ""
    scope = MINE
    now = time.time()
    with _rw() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        scope = str(row["scope"])
        owner_id = str(row["owner_id"])
        if not can_write(who, scope, owner_id):
            raise Refused(403, "note_forbidden", "You cannot delete this note.")
        nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (row["notebook_id"],)).fetchone()
        nb_dict = dict(nb) if nb else None
        old_fname = str(row["mirror_filename"] or "")
        conn.execute(
            "UPDATE notes SET deleted_at = ?, updated_at = ?, updated_by = ?, mirror_filename = '' WHERE id = ?",
            (now, now, who.uid, note_id),
        )
        _sync_fts(conn, note_id, "", "", [], False)
        _sync_links(conn, note_id, "", False)

    if nb_dict and bool(nb_dict.get("mirror_enabled")) and old_fname:
        _mirror_note_if_enabled(nb_dict, {"id": note_id, "title": "", "deleted_at": now}, old_fname, principal)
    index_note_for_rag({"id": note_id, "scope": scope, "owner_id": owner_id, "deleted_at": now, "updated_at": now})
    return {"status": "ok"}


def list_deleted(who: Who) -> list[dict[str, Any]]:
    _require_person(who)
    with _rw() as conn:
        _prune_expired_deleted(conn)
        if can_write(who, HOUSEHOLD, ""):
            rows = conn.execute(
                """SELECT * FROM notes
                   WHERE deleted_at IS NOT NULL
                     AND ((scope = ? AND owner_id = ?) OR scope = ?)
                   ORDER BY deleted_at DESC""",
                (MINE, who.uid, HOUSEHOLD),
            ).fetchall()
        else:
            rows = conn.execute(
                """SELECT * FROM notes
                   WHERE deleted_at IS NOT NULL AND scope = ? AND owner_id = ?
                   ORDER BY deleted_at DESC""",
                (MINE, who.uid),
            ).fetchall()
    return [_note_dict(r, who) for r in rows]


def restore_deleted(who: Who, note_id: str, principal: Any = None) -> dict[str, Any]:
    _require_person(who)
    nb_dict: dict[str, Any] | None = None
    with _rw() as conn:
        _prune_expired_deleted(conn)
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NOT NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Deleted note not found.")
        scope = str(row["scope"])
        owner_id = str(row["owner_id"])
        if not can_write(who, scope, owner_id):
            raise Refused(403, "note_forbidden", "You cannot restore this note.")

        personal_id, household_id = _ensure_default_notebooks(conn, who)
        nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (row["notebook_id"],)).fetchone()
        if nb and str(nb["id"]) in locked_notebook_ids(conn):
            nb = None  # deleted before its notebook was locked: it comes back unlocked, in the first open notebook
        if nb:
            target_nb_id = str(nb["id"])
            target_nb_name = str(nb["name"])
            nb_dict = dict(nb)
        else:
            target_nb_id = household_id if scope == HOUSEHOLD else personal_id
            fallback_nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (target_nb_id,)).fetchone()
            target_nb_name = (
                str(fallback_nb["name"]) if fallback_nb else ("Household" if scope == HOUSEHOLD else "General")
            )
            nb_dict = dict(fallback_nb) if fallback_nb else None

        try:
            tags = json.loads(str(row["tags_json"] or "[]"))
        except (ValueError, TypeError):
            tags = []
        now = time.time()
        conn.execute(
            """UPDATE notes
               SET deleted_at = NULL, notebook_id = ?, notebook_name = ?, updated_at = ?, updated_by = ?
               WHERE id = ?""",
            (target_nb_id, target_nb_name, now, who.uid, note_id),
        )
        conn.execute("UPDATE note_assets SET notebook_id = ? WHERE note_id = ?", (target_nb_id, note_id))
        _sync_fts(conn, note_id, str(row["title"] or ""), str(row["body"] or ""), [str(t) for t in tags], True)
        _sync_links(conn, note_id, str(row["body"] or ""), True)
        restored = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        ac_row = conn.execute("SELECT COUNT(*) AS cnt FROM note_assets WHERE note_id = ?", (note_id,)).fetchone()
        note_out = _note_dict(restored, who, target_nb_name, asset_count=int(ac_row["cnt"] if ac_row else 0))

    if nb_dict:
        mirrored = _mirror_note_if_enabled(nb_dict, note_out, "", principal)
        if mirrored:
            with _rw() as conn:
                conn.execute("UPDATE notes SET mirror_filename = ? WHERE id = ?", (mirrored, note_id))
    index_note_for_rag({**note_out, "owner_id": owner_id})
    return note_out


def purge_deleted(who: Who, note_id: str | None = None) -> int:
    _require_person(who)
    asset_ids: list[str] = []
    removed = 0
    with _rw() as conn:
        _prune_expired_deleted(conn)
        if note_id is not None:
            row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NOT NULL", (note_id,)).fetchone()
            if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
                raise Refused(404, "note_not_found", "Deleted note not found.")
            if not can_write(who, str(row["scope"]), str(row["owner_id"])):
                raise Refused(403, "note_forbidden", "You cannot permanently delete this note.")
            asset_ids.extend(_delete_plain_assets_for_note(conn, note_id))
            conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (note_id,))
            conn.execute("DELETE FROM note_links WHERE source_note_id = ?", (note_id,))
            cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            removed = int(cur.rowcount)
        else:
            if can_write(who, HOUSEHOLD, ""):
                rows = conn.execute(
                    """SELECT id FROM notes
                       WHERE deleted_at IS NOT NULL
                         AND ((scope = ? AND owner_id = ?) OR scope = ?)""",
                    (MINE, who.uid, HOUSEHOLD),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id FROM notes WHERE deleted_at IS NOT NULL AND scope = ? AND owner_id = ?",
                    (MINE, who.uid),
                ).fetchall()
            for r in rows:
                nid = str(r["id"])
                asset_ids.extend(_delete_plain_assets_for_note(conn, nid))
                conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (nid,))
                conn.execute("DELETE FROM note_links WHERE source_note_id = ?", (nid,))
                conn.execute("DELETE FROM notes WHERE id = ?", (nid,))
            removed = len(rows)
    for aid in asset_ids:
        unlink_asset_file(aid, locked=False)
    return removed


# --- Wiki Links & Backlinks -----------------------------------------------------------------------


def get_note_links(who: Who, note_id: str) -> dict[str, Any]:
    """Returns outgoing `[[links]]` and privacy-filtered incoming backlinks for a readable note."""
    _require_person(who)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")

        cur_scope = str(row["scope"])
        cur_title_norm = _norm_wiki_title(str(row["title"] or ""))

        nb_rows = conn.execute(
            "SELECT id, name FROM notebooks WHERE (scope = ? AND owner_id = ?) OR scope = ?",
            (MINE, who.uid, HOUSEHOLD),
        ).fetchall()
        nb_names = {str(r["id"]): str(r["name"]) for r in nb_rows}

        readable = conn.execute(
            """SELECT id, notebook_id, notebook_name, scope, owner_id, title, updated_at
               FROM notes
               WHERE deleted_at IS NULL
                 AND ((scope = ? AND owner_id = ?) OR scope = ?)
               ORDER BY updated_at DESC""",
            (MINE, who.uid, HOUSEHOLD),
        ).fetchall()
        by_norm: dict[str, sqlite3.Row] = {}
        for r in readable:
            if not can_read(who, str(r["scope"]), str(r["owner_id"])):
                continue
            norm = _norm_wiki_title(str(r["title"] or ""))
            if not norm:
                continue
            prev = by_norm.get(norm)
            if prev is None or (str(prev["scope"]) != cur_scope and str(r["scope"]) == cur_scope):
                by_norm[norm] = r

        out_rows = conn.execute(
            "SELECT target_title_norm, display_title FROM note_links WHERE source_note_id = ? ORDER BY rowid ASC",
            (note_id,),
        ).fetchall()
        outgoing: list[dict[str, Any]] = []
        for lr in out_rows:
            norm = str(lr["target_title_norm"])
            display = str(lr["display_title"])
            hit = by_norm.get(norm)
            if hit is not None:
                outgoing.append(
                    {
                        "target_title": display,
                        "resolved": True,
                        "note_id": str(hit["id"]),
                        "title": str(hit["title"] or display),
                        "scope": str(hit["scope"]),
                        "notebook_name": nb_names.get(str(hit["notebook_id"]), str(hit["notebook_name"] or "")),
                    }
                )
            else:
                outgoing.append(
                    {
                        "target_title": display,
                        "resolved": False,
                        "note_id": None,
                        "title": display,
                        "scope": None,
                        "notebook_name": "",
                    }
                )

        backlinks: list[dict[str, Any]] = []
        if cur_title_norm:
            bl_rows = conn.execute(
                """SELECT n.id, n.notebook_id, n.notebook_name, n.scope, n.owner_id,
                          n.title, n.body, n.updated_at
                   FROM note_links l
                   JOIN notes n ON n.id = l.source_note_id
                   WHERE l.target_title_norm = ?
                     AND n.deleted_at IS NULL
                     AND n.id != ?
                     AND ((n.scope = ? AND n.owner_id = ?) OR n.scope = ?)
                   ORDER BY n.updated_at DESC""",
                (cur_title_norm, note_id, MINE, who.uid, HOUSEHOLD),
            ).fetchall()
            for br in bl_rows:
                if not can_read(who, str(br["scope"]), str(br["owner_id"])):
                    continue
                backlinks.append(
                    {
                        "note_id": str(br["id"]),
                        "title": str(br["title"] or ""),
                        "scope": str(br["scope"]),
                        "notebook_name": nb_names.get(str(br["notebook_id"]), str(br["notebook_name"] or "")),
                        "excerpt": _excerpt(str(br["body"] or ""), 120),
                        "updated_at": float(br["updated_at"]),
                    }
                )

    return {"outgoing": outgoing, "backlinks": backlinks}


# --- Note Templates & Duplication -----------------------------------------------------------------


def _template_dict(row: sqlite3.Row, who: Who) -> dict[str, Any]:
    scope = str(row["scope"])
    owner_id = str(row["owner_id"])
    try:
        tags = json.loads(str(row["tags_json"] or "[]"))
        if not isinstance(tags, list):
            tags = []
    except (ValueError, TypeError):
        tags = []
    return {
        "id": str(row["id"]),
        "scope": scope,
        "name": str(row["name"]),
        "title_template": str(row["title_template"] or ""),
        "body": str(row["body"] or ""),
        "tags": [str(t) for t in tags],
        "can_edit": can_write(who, scope, owner_id),
        "created_by": str(row["created_by"]),
        "created_at": float(row["created_at"]),
        "updated_at": float(row["updated_at"]),
    }


def list_templates(who: Who) -> list[dict[str, Any]]:
    _require_person(who)
    with _ro() as conn:
        rows = conn.execute(
            """SELECT * FROM note_templates
               WHERE (scope = ? AND owner_id = ?) OR scope = ?
               ORDER BY CASE WHEN scope = ? THEN 0 ELSE 1 END, LOWER(name) ASC, created_at ASC""",
            (MINE, who.uid, HOUSEHOLD, MINE),
        ).fetchall()
    return [_template_dict(r, who) for r in rows if can_read(who, str(r["scope"]), str(r["owner_id"]))]


def create_template(
    who: Who,
    *,
    scope: str = MINE,
    name: str,
    title_template: str = "",
    body: str = "",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    _require_person(who)
    owner_id = _owner_for_scope(who, scope)
    if not can_write(who, scope, owner_id):
        raise Refused(403, "template_forbidden", "You cannot create templates in Household.")
    clean_name = str(name or "").strip()
    if not clean_name or len(clean_name) > MAX_TEMPLATE_NAME_LEN:
        raise Refused(400, "invalid_template_name", "Template name must be 1 to 80 characters.")
    if len(body.encode("utf-8")) > MAX_NOTE_BYTES:
        raise Refused(413, "note_too_large", "Template exceeds the 512 KB size limit.")
    clean_title = str(title_template or "").strip()[:MAX_TITLE_LEN]
    norm_tags = normalize_tags(tags, body)
    tags_json = json.dumps(norm_tags, ensure_ascii=False)

    with _rw() as conn:
        cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM note_templates WHERE scope = ? AND owner_id = ?",
            (scope, owner_id),
        ).fetchone()
        if cnt and int(cnt["cnt"]) >= MAX_TEMPLATES_PER_SCOPE:
            raise Refused(507, "templates_quota_exceeded", "Template limit reached for this section.")
        now = time.time()
        tid = _new_id()
        conn.execute(
            """INSERT INTO note_templates (
                id, scope, owner_id, name, title_template, body, tags_json, created_by, created_at, updated_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (tid, scope, owner_id, clean_name, clean_title, body, tags_json, who.uid, now, now),
        )
        row = conn.execute("SELECT * FROM note_templates WHERE id = ?", (tid,)).fetchone()
    return _template_dict(row, who)


def delete_template(who: Who, template_id: str) -> dict[str, str]:
    _require_person(who)
    with _rw() as conn:
        row = conn.execute("SELECT * FROM note_templates WHERE id = ?", (template_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "template_not_found", "Template not found.")
        if not can_write(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(403, "template_forbidden", "You cannot delete this template.")
        conn.execute("DELETE FROM note_templates WHERE id = ?", (template_id,))
    return {"status": "ok"}


def duplicate_note(
    who: Who,
    note_id: str,
    *,
    notebook_id: str | None = None,
    principal: Any = None,
) -> dict[str, Any]:
    """Duplicates a readable note. Read-only Household notes duplicate into the caller's personal notebook."""
    _require_person(who)
    with _rw() as conn:
        personal_id, _household_id = _ensure_default_notebooks(conn, who)
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        src_scope = str(row["scope"])
        src_owner = str(row["owner_id"])
        src_nb_id = str(row["notebook_id"])
        src_title = str(row["title"] or "").strip()
        src_body = str(row["body"] or "")
        try:
            src_tags = json.loads(str(row["tags_json"] or "[]"))
            if not isinstance(src_tags, list):
                src_tags = []
        except (ValueError, TypeError):
            src_tags = []

        if notebook_id:
            target_nb_id = notebook_id
            target_scope = src_scope
        elif can_write(who, src_scope, src_owner):
            target_nb_id = src_nb_id
            target_scope = src_scope
        else:
            target_nb_id = personal_id
            target_scope = MINE

    new_title = f"{src_title} (Copy)"[:MAX_TITLE_LEN] if src_title else ""
    return create_note(
        who,
        notebook_id=target_nb_id,
        scope=target_scope,
        title=new_title,
        body=src_body,
        tags=[str(t) for t in src_tags],
        pinned=False,
        principal=principal,
    )


# --- Markdown Import & Bulk .zip Export -----------------------------------------------------------


def _unquote_yaml_scalar(val: str) -> str:
    s = val.strip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        inner = s[1:-1]
        if s[0] == '"':
            inner = inner.replace('\\"', '"').replace("\\\\", "\\")
        return inner
    return s


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Safe line-based YAML frontmatter parser (never invokes yaml.load)."""
    norm = re.sub(r"\r\n?", "\n", str(text or "").lstrip("\ufeff"))
    lines = norm.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, norm
    end_idx = -1
    for i in range(1, min(len(lines), 200)):
        if lines[i].strip() in ("---", "..."):
            end_idx = i
            break
    if end_idx < 0:
        return {}, norm

    meta: dict[str, Any] = {}
    in_tags_list = False
    tag_items: list[str] = []
    for raw_line in lines[1:end_idx]:
        if in_tags_list:
            bullet = re.match(r"^\s+-\s+(.*)$", raw_line)
            if bullet:
                item = _unquote_yaml_scalar(bullet.group(1))
                if item:
                    tag_items.append(item)
                continue
            in_tags_list = False
            meta["tags"] = tag_items

        kv = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", raw_line)
        if not kv:
            continue
        key = kv.group(1).strip().lower()
        val = kv.group(2).strip()
        if key == "tags":
            if not val:
                in_tags_list = True
                tag_items = []
            elif val.startswith("[") and val.endswith("]"):
                parts = [p.strip() for p in val[1:-1].split(",") if p.strip()]
                meta["tags"] = [_unquote_yaml_scalar(p) for p in parts]
            else:
                meta["tags"] = [_unquote_yaml_scalar(p) for p in val.split(",") if p.strip()]
        elif key == "pinned":
            meta["pinned"] = _unquote_yaml_scalar(val).lower() in ("true", "yes", "1")
        elif key == "title":
            meta["title"] = _unquote_yaml_scalar(val)
    if in_tags_list:
        meta["tags"] = tag_items

    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return meta, body


def _infer_import_title(meta: dict[str, Any], body: str, safe_name: str) -> str:
    if str(meta.get("title") or "").strip():
        return str(meta["title"]).strip()[:MAX_TITLE_LEN]
    for line in body.splitlines():
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^#\s+(.+)$", s)
        if m:
            return m.group(1).strip()[:MAX_TITLE_LEN]
        break
    stem = os.path.splitext(safe_name)[0].strip()
    return stem[:MAX_TITLE_LEN]


def import_markdown_files(
    who: Who,
    files: list[tuple[str, bytes]],
    *,
    notebook_id: str | None = None,
    scope: str = MINE,
    principal: Any = None,
) -> dict[str, Any]:
    """Imports up to 50 Markdown/text files (<=512 KB each, <=10 MB total) into a writable notebook."""
    _require_person(who)
    if len(files) > MAX_IMPORT_FILES:
        raise Refused(413, "too_many_files", "At most 50 files can be imported at once.")

    with _rw() as conn:
        personal_id, household_id = _ensure_default_notebooks(conn, who)
        target_nb_id = notebook_id or (household_id if scope == HOUSEHOLD else personal_id)
        nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (target_nb_id,)).fetchone()
        if not nb or not can_read(who, str(nb["scope"]), str(nb["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        nb_scope = str(nb["scope"])
        nb_owner = str(nb["owner_id"])
        if not can_write(who, nb_scope, nb_owner):
            raise Refused(403, "note_forbidden", "You cannot import notes into this notebook.")
        _refuse_locked(conn, target_nb_id)

    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    eligible: list[tuple[str, str]] = []
    total_bytes = 0

    for raw_name, raw_bytes in files:
        safe_name = os.path.basename(str(raw_name or "").replace("\\", "/")).strip() or "note.md"
        ext = os.path.splitext(safe_name)[1].lower()
        if ext not in ALLOWED_IMPORT_EXTS:
            skipped.append({"filename": safe_name, "reason": "unsupported_type"})
            continue
        if len(raw_bytes) > MAX_NOTE_BYTES:
            skipped.append({"filename": safe_name, "reason": "too_large"})
            continue
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append({"filename": safe_name, "reason": "invalid_encoding"})
            continue
        total_bytes += len(raw_bytes)
        if total_bytes > MAX_IMPORT_TOTAL_BYTES:
            raise Refused(413, "import_too_large", "Total import size exceeds the 10 MB limit.")
        eligible.append((safe_name, text))

    for safe_name, text in eligible:
        meta, body = _parse_frontmatter(text)
        title = _infer_import_title(meta, body, safe_name)
        raw_tags = meta.get("tags")
        tags = raw_tags if isinstance(raw_tags, list) else []
        pinned = bool(meta.get("pinned", False))
        created = create_note(
            who,
            notebook_id=target_nb_id,
            scope=nb_scope,
            title=title,
            body=body,
            tags=[str(t) for t in tags],
            pinned=pinned,
            principal=principal,
        )
        imported.append({"id": created["id"], "title": created["title"], "filename": safe_name})

    return {"imported": imported, "skipped": skipped}


def _safe_zip_segment(name: str, fallback: str) -> str:
    raw = str(name or "").strip().lower()
    slug = _SLUG_BAD_RE.sub("-", raw).strip(".-")
    slug = slug[:60].strip(".-")
    if not slug or slug in (".", ".."):
        return fallback
    return slug


def export_notes_zip(who: Who, notebook_id: str | None = None) -> tuple[bytes, str]:
    """Builds a zip-slip-proof `.zip` archive of active readable notes (one notebook or all)."""
    _require_person(who)
    with _ro() as conn:
        if notebook_id is not None:
            nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
            if not nb or not can_read(who, str(nb["scope"]), str(nb["owner_id"])):
                raise Refused(404, "notebook_not_found", "Notebook not found.")
            if notebook_id in locked_notebook_ids(conn):
                raise Refused(423, "notebook_locked", "This notebook is locked. Open it first to export its notes.")
            nb_names = {str(nb["id"]): str(nb["name"])}
            rows = conn.execute(
                "SELECT * FROM notes WHERE notebook_id = ? AND deleted_at IS NULL ORDER BY updated_at DESC",
                (notebook_id,),
            ).fetchall()
            zip_filename = f"kiboto-notes-{_safe_zip_segment(str(nb['name']), 'notebook')}.zip"
            include_scope_dir = False
        else:
            nb_rows = conn.execute(
                "SELECT id, name FROM notebooks WHERE (scope = ? AND owner_id = ?) OR scope = ?",
                (MINE, who.uid, HOUSEHOLD),
            ).fetchall()
            nb_names = {str(r["id"]): str(r["name"]) for r in nb_rows}
            rows = conn.execute(
                """SELECT * FROM notes
                   WHERE deleted_at IS NULL
                     AND ((scope = ? AND owner_id = ?) OR scope = ?)
                   ORDER BY scope ASC, notebook_name ASC, updated_at DESC""",
                (MINE, who.uid, HOUSEHOLD),
            ).fetchall()
            zip_filename = "kiboto-notes-export.zip"
            include_scope_dir = True

    buf = io.BytesIO()
    used_paths: set[str] = set()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for r in rows:
            if not can_read(who, str(r["scope"]), str(r["owner_id"])):
                continue
            nb_name = nb_names.get(str(r["notebook_id"]), str(r["notebook_name"] or "general"))
            note = _note_dict(r, who, nb_name)
            nb_seg = _safe_zip_segment(nb_name, "notebook")
            md_name = safe_markdown_filename(note["title"], note["id"])
            if include_scope_dir:
                scope_seg = "my-notes" if note["scope"] == MINE else "household"
                arc_path = f"{scope_seg}/{nb_seg}/{md_name}"
            else:
                arc_path = f"{nb_seg}/{md_name}"
            if arc_path in used_paths:
                arc_path = f"{arc_path[:-3]}-{secrets.token_hex(3)}.md"
            used_paths.add(arc_path)
            zf.writestr(arc_path, render_note_markdown(note).encode("utf-8"))

    return buf.getvalue(), zip_filename


# --- Visual Revision Diff & Bulk Checklist --------------------------------------------------------


def diff_revision(who: Who, note_id: str, rev_id: int) -> dict[str, Any]:
    """Computes a collapsed line-by-line diff between a saved revision and the current note."""
    _require_person(who)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        rev = conn.execute(
            "SELECT * FROM note_revisions WHERE id = ? AND note_id = ?",
            (rev_id, note_id),
        ).fetchone()
        if not rev:
            raise Refused(404, "revision_not_found", "Revision not found.")

    cur_title = str(row["title"] or "")
    rev_title = str(rev["title"] or "")
    try:
        cur_tags = [str(t) for t in json.loads(str(row["tags_json"] or "[]")) if str(t)]
    except (ValueError, TypeError):
        cur_tags = []
    try:
        rev_tags = [str(t) for t in json.loads(str(rev["tags_json"] or "[]")) if str(t)]
    except (ValueError, TypeError):
        rev_tags = []

    old_lines = _split_md_lines(str(rev["body"] or ""))
    new_lines = _split_md_lines(str(row["body"] or ""))

    # Trim common prefix & suffix in O(N) before SequenceMatcher to prevent O(N^2) CPU spikes.
    old_n = len(old_lines)
    new_n = len(new_lines)
    prefix = 0
    min_n = min(old_n, new_n)
    while prefix < min_n and old_lines[prefix] == new_lines[prefix]:
        prefix += 1
    suffix = 0
    max_suf = min_n - prefix
    while suffix < max_suf and old_lines[old_n - 1 - suffix] == new_lines[new_n - 1 - suffix]:
        suffix += 1

    base = max(0, prefix - DIFF_CONTEXT_LINES)
    end_old = min(old_n, old_n - suffix + DIFF_CONTEXT_LINES)
    end_new = min(new_n, new_n - suffix + DIFF_CONTEXT_LINES)
    mid_old = old_lines[base:end_old]
    mid_new = new_lines[base:end_new]

    truncated = False
    extra_removed = 0
    extra_added = 0
    if len(mid_old) > MAX_DIFF_SLICE:
        extra_removed = len(mid_old) - MAX_DIFF_SLICE
        mid_old = mid_old[:MAX_DIFF_SLICE]
        truncated = True
    if len(mid_new) > MAX_DIFF_SLICE:
        extra_added = len(mid_new) - MAX_DIFF_SLICE
        mid_new = mid_new[:MAX_DIFF_SLICE]
        truncated = True

    matcher = difflib.SequenceMatcher(None, mid_old, mid_new, autojunk=True)

    total_added = extra_added
    total_removed = extra_removed
    hunks: list[dict[str, Any]] = []
    emitted = 0

    for group in matcher.get_grouped_opcodes(DIFF_CONTEXT_LINES):
        hunk_rows: list[dict[str, Any]] = []
        old_start = base + group[0][1] + 1
        new_start = base + group[0][3] + 1
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for off in range(i2 - i1):
                    if emitted < MAX_DIFF_ROWS:
                        hunk_rows.append(
                            {
                                "kind": "ctx",
                                "old_line": base + i1 + off + 1,
                                "new_line": base + j1 + off + 1,
                                "text": mid_old[i1 + off],
                            }
                        )
                        emitted += 1
                    else:
                        truncated = True
            if tag in ("replace", "delete"):
                total_removed += i2 - i1
                for idx in range(i1, i2):
                    if emitted < MAX_DIFF_ROWS:
                        hunk_rows.append(
                            {"kind": "del", "old_line": base + idx + 1, "new_line": None, "text": mid_old[idx]}
                        )
                        emitted += 1
                    else:
                        truncated = True
            if tag in ("replace", "insert"):
                total_added += j2 - j1
                for idx in range(j1, j2):
                    if emitted < MAX_DIFF_ROWS:
                        hunk_rows.append(
                            {"kind": "add", "old_line": None, "new_line": base + idx + 1, "text": mid_new[idx]}
                        )
                        emitted += 1
                    else:
                        truncated = True
        if hunk_rows:
            hunks.append({"old_start": old_start, "new_start": new_start, "rows": hunk_rows})

    return {
        "revision": {
            "id": int(rev["id"]),
            "title": rev_title,
            "saved_by": str(rev["saved_by"]),
            "saved_at": float(rev["saved_at"]),
        },
        "title_changed": rev_title != cur_title,
        "current_title": cur_title,
        "tags_added": sorted(set(cur_tags) - set(rev_tags)),
        "tags_removed": sorted(set(rev_tags) - set(cur_tags)),
        "stats": {"added": total_added, "removed": total_removed},
        "hunks": hunks,
        "truncated": truncated,
    }


def bulk_checklist(
    who: Who,
    note_id: str,
    action: str,
    *,
    principal: Any = None,
) -> dict[str, Any]:
    """Applies a fence-safe bulk checklist transform (`uncheck_all`, `check_all`, `clear_completed`)."""
    _require_person(who)
    if action not in ("uncheck_all", "check_all", "clear_completed"):
        raise Refused(400, "invalid_checklist_action", "Unknown checklist action.")

    nb_dict: dict[str, Any] | None = None
    old_fname = ""
    cur_owner = ""
    with _rw() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        cur_scope = str(row["scope"])
        cur_owner = str(row["owner_id"])
        if not can_write(who, cur_scope, cur_owner):
            raise Refused(403, "note_forbidden", "You cannot edit this note.")

        cur_body = str(row["body"] or "")
        next_lines: list[str] = []
        for _idx, line, in_fence in _iter_fence_lines(_split_md_lines(cur_body)):
            if in_fence:
                next_lines.append(line)
                continue
            m = _CHECKLIST_RE.match(line)
            if not m:
                next_lines.append(line)
                continue
            if action == "uncheck_all":
                next_lines.append(f"{m.group(1)} {m.group(3)}")
            elif action == "check_all":
                next_lines.append(f"{m.group(1)}x{m.group(3)}")
            elif m.group(2).lower() != "x":
                next_lines.append(line)

        new_body = "\n".join(next_lines)
        cur_title = str(row["title"] or "")
        cur_tags_json = str(row["tags_json"] or "[]")
        try:
            cur_tags = json.loads(cur_tags_json)
            if not isinstance(cur_tags, list):
                cur_tags = []
        except (ValueError, TypeError):
            cur_tags = []
        new_tags = normalize_tags([str(t) for t in cur_tags], new_body)
        new_tags_json = json.dumps(new_tags, ensure_ascii=False)
        now = time.time()
        changed = new_body != cur_body
        if changed:
            _record_revision(
                conn, note_id, cur_title, cur_body, cur_tags_json, str(row["updated_by"]), float(row["updated_at"])
            )
            et = _etag(cur_title, new_body, new_tags, bool(row["pinned"]), str(row["notebook_id"]))
            conn.execute(
                """UPDATE notes
                   SET body = ?, tags_json = ?, etag = ?, updated_by = ?, updated_at = ?
                   WHERE id = ?""",
                (new_body, new_tags_json, et, who.uid, now, note_id),
            )
            _sync_fts(conn, note_id, cur_title, new_body, new_tags, True)
            _sync_links(conn, note_id, new_body, True)

        nb = conn.execute("SELECT * FROM notebooks WHERE id = ?", (row["notebook_id"],)).fetchone()
        nb_dict = dict(nb) if nb else None
        nb_name = str(nb["name"]) if nb else str(row["notebook_name"] or "")
        old_fname = str(row["mirror_filename"] or "")
        updated = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        note_out = _note_dict(updated, who, nb_name)

    if changed and nb_dict:
        new_fname = _mirror_note_if_enabled(nb_dict, note_out, old_fname, principal)
        if new_fname != old_fname:
            with _rw() as conn:
                conn.execute("UPDATE notes SET mirror_filename = ? WHERE id = ?", (new_fname, note_id))
    if changed:
        index_note_for_rag({**note_out, "owner_id": cur_owner})
    return note_out


# --- Locked notebooks: the plain store's side (notes_locked.py seals and opens) -------------------


def _tags_of(raw: Any) -> list[str]:
    try:
        tags = json.loads(str(raw or "[]"))
    except (ValueError, TypeError):
        return []
    return [str(t) for t in tags] if isinstance(tags, list) else []


def take_out_notes(conn: sqlite3.Connection, notebook_id: str) -> list[dict[str, Any]]:
    """Takes a notebook's notes out of the plain store, with their search words, links and earlier
    versions, and returns what each held, for notes_locked to seal in the same transaction. Notes
    already in Recently Deleted stay there as they are."""
    rows = conn.execute("SELECT * FROM notes WHERE notebook_id = ? AND deleted_at IS NULL", (notebook_id,)).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        nid = str(r["id"])
        out.append(
            {
                "id": nid,
                "title": str(r["title"] or ""),
                "body": str(r["body"] or ""),
                "tags": _tags_of(r["tags_json"]),
                "pinned": bool(r["pinned"]),
                "created_by": str(r["created_by"]),
                "updated_by": str(r["updated_by"]),
                "created_at": float(r["created_at"]),
                "updated_at": float(r["updated_at"]),
            }
        )
        conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (nid,))
        conn.execute("DELETE FROM note_links WHERE source_note_id = ?", (nid,))
        conn.execute("DELETE FROM note_revisions WHERE note_id = ?", (nid,))
        conn.execute("DELETE FROM notes WHERE id = ?", (nid,))
    if out:
        # The search index keeps a deleted note's words in its older segments (and in the delete
        # marks) until they merge: merging them all now leaves none of the sealed notes' words there.
        conn.execute("INSERT INTO notes_fts(notes_fts) VALUES ('optimize')")
    return out


def put_back_notes(conn: sqlite3.Connection, notebook: sqlite3.Row, notes: list[dict[str, Any]]) -> None:
    """The other way: the notebook's lock was removed, so its notes are plain notes again."""
    nb_id, nb_name = str(notebook["id"]), str(notebook["name"])
    scope, owner = str(notebook["scope"]), str(notebook["owner_id"])
    for n in notes:
        tags = normalize_tags(n.get("tags") or [], str(n.get("body") or ""))
        title, body, pinned = str(n.get("title") or ""), str(n.get("body") or ""), bool(n.get("pinned"))
        conn.execute(
            """INSERT INTO notes (
                id, notebook_id, notebook_name, scope, owner_id, created_by, updated_by,
                title, body, tags_json, pinned, etag, mirror_filename, created_at, updated_at, deleted_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, NULL)""",
            (
                n["id"],
                nb_id,
                nb_name,
                scope,
                owner,
                str(n.get("created_by") or owner),
                str(n.get("updated_by") or owner),
                title,
                body,
                json.dumps(tags, ensure_ascii=False),
                1 if pinned else 0,
                _etag(title, body, tags, pinned, nb_id),
                float(n.get("created_at") or time.time()),
                float(n.get("updated_at") or time.time()),
            ),
        )
        _sync_fts(conn, n["id"], title, body, tags, True)
        _sync_links(conn, n["id"], body, True)


def scrub() -> None:
    """Rewrites notes.db (VACUUM) and empties its write-ahead log, so no free page, unused space in a
    page or old log frame keeps the words of notes that were just sealed: locking a notebook leaves
    nothing readable. secure_delete (the notes profile in sqlite_conn) zeroes what is freed, the
    rewritten pages included. A reader still on the log makes the checkpoint wait for it (busy_timeout)."""
    with _WRITE:
        conn = _open(True)
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            conn.execute("VACUUM")
            busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if busy and int(busy[0]):
                logger.warning("[Notes] a reader kept the write-ahead log busy: it is emptied at its next checkpoint")
        finally:
            conn.close()


def notes_created_by(conn: sqlite3.Connection, uid: str) -> int:
    """How many notes a person has made, plain and locked: the one limit both count against."""
    row = conn.execute("SELECT COUNT(*) AS cnt FROM notes WHERE created_by = ?", (uid,)).fetchone()
    locked = conn.execute("SELECT COUNT(*) AS cnt FROM locked_notes WHERE owner_id = ?", (uid,)).fetchone()
    return int(row["cnt"] if row else 0) + int(locked["cnt"] if locked else 0)


# --- Inline Note Images (system-disk WebP assets, zero HDD/pool wakes) -----------------------------


def assets_dir() -> str:
    """System-disk folder for plain note image assets (sibling of notes.db)."""
    return os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "notes_assets")


def locked_assets_dir() -> str:
    """System-disk folder for AES-GCM encrypted locked-notebook image assets."""
    return os.path.join(assets_dir(), "locked")


def _ensure_private_dir(path: str) -> str:
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        ignored("notes_store._ensure_private_dir.chmod")
    return path


def validate_asset_id(asset_id: str) -> str:
    aid = str(asset_id or "").strip().lower()
    if not _ASSET_ID_RE.match(aid):
        raise Refused(404, "asset_not_found", "Image not found.")
    return aid


def asset_file_path(asset_id: str, *, locked: bool = False) -> str:
    aid = validate_asset_id(asset_id)
    base = locked_assets_dir() if locked else assets_dir()
    name = f"{aid}.enc" if locked else f"{aid}.webp"
    if os.path.islink(base):
        raise Refused(404, "asset_not_found", "Image not found.")
    try:
        candidate = child_path(base, name)
    except ValueError:
        raise Refused(404, "asset_not_found", "Image not found.") from None
    if not no_link_below(base, candidate):
        raise Refused(404, "asset_not_found", "Image not found.")
    resolved = resolve_within(candidate, base)
    if not resolved:
        raise Refused(404, "asset_not_found", "Image not found.")
    return resolved


def read_asset_bytes(asset_id: str, *, locked: bool = False) -> bytes:
    """Reads an asset file safely via O_NOFOLLOW + S_ISREG, refusing symlinks or non-regular files."""
    path = asset_file_path(asset_id, locked=locked)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise Refused(404, "asset_not_found", "Image not found.") from None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOENT, errno.ENOTDIR):
            raise Refused(404, "asset_not_found", "Image not found.") from None
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refused(404, "asset_not_found", "Image not found.")
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return fh.read()
    finally:
        if fd >= 0:
            os.close(fd)


def atomic_write_bytes(path: str, data: bytes) -> None:
    folder = _ensure_private_dir(os.path.dirname(path))
    if os.path.islink(folder):
        raise Refused(400, "invalid_asset_path", "Invalid image storage path.")
    candidate = child_path(folder, os.path.basename(path))
    if not no_link_below(folder, candidate):
        raise Refused(400, "invalid_asset_path", "Invalid image storage path.")
    target = resolve_within(candidate, folder)
    if not target:
        raise Refused(400, "invalid_asset_path", "Invalid image storage path.")
    fd, tmp_path = tempfile.mkstemp(prefix=".asset-", suffix=".tmp", dir=folder)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target)
        replaced = True
    finally:
        if not replaced:
            try:
                os.unlink(tmp_path)
            except OSError:
                ignored("notes_store.atomic_write_bytes.cleanup")


def unlink_asset_file(asset_id: str, *, locked: bool = False) -> None:
    try:
        path = asset_file_path(asset_id, locked=locked)
    except Refused:
        return
    if os.path.islink(path):
        return
    try:
        os.unlink(path)
    except FileNotFoundError:
        return
    except OSError:
        ignored("notes_store.unlink_asset_file")


def _delete_plain_assets_for_note(conn: sqlite3.Connection, note_id: str) -> list[str]:
    rows = conn.execute("SELECT id FROM note_assets WHERE note_id = ?", (note_id,)).fetchall()
    if not rows:
        return []
    conn.execute("DELETE FROM note_assets WHERE note_id = ?", (note_id,))
    return [str(r["id"]) for r in rows]


def _register_heif() -> None:
    global _HEIF_READY
    if _HEIF_READY:
        return
    with _HEIF_LOCK:
        if _HEIF_READY:
            return
        try:
            import pillow_heif

            pillow_heif.register_heif_opener()
        except ImportError:
            ignored("notes_store._register_heif.import")
        _HEIF_READY = True


def safe_asset_filename(filename: str) -> str:
    base = os.path.basename(str(filename or "").replace("\\", "/")).strip()
    stem = os.path.splitext(base)[0] if base else ""
    cleaned = _SLUG_BAD_RE.sub("-", stem).strip(".-_")[:80]
    return f"{cleaned or 'image'}.webp"


def safe_alt_text(alt: str, fallback: str = "image") -> str:
    raw = str(alt or "").replace("\r", " ").replace("\n", " ").strip()
    if not raw:
        raw = os.path.splitext(os.path.basename(str(fallback or "image")))[0]
    cleaned = re.sub(r"[\[\]()<>]+", " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:120]
    return cleaned or "image"


def _looks_like_svg(raw_bytes: bytes, filename: str, content_type: str) -> bool:
    low_name = str(filename or "").strip().lower()
    if low_name.endswith(".svg") or low_name.endswith(".svgz"):
        return True
    if "svg" in str(content_type or "").lower():
        return True
    head = raw_bytes[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(b"<svg") or b"<!doctype svg" in head:
        return True
    return head.startswith(b"<?xml") and b"<svg" in head


def sanitize_note_image(
    raw_bytes: bytes,
    *,
    filename: str = "",
    content_type: str = "",
) -> tuple[bytes, int, int, str, str]:
    """Validates, EXIF-transposes, metadata-strips, resizes (<=2048px), and encodes to WebP q=85."""
    if not raw_bytes:
        raise Refused(400, "image_empty", "Image file is empty.")
    if len(raw_bytes) > MAX_IMAGE_UPLOAD_BYTES:
        raise Refused(413, "image_too_large", "Image exceeds the 10 MB size limit.")
    if _looks_like_svg(raw_bytes, filename, content_type):
        raise Refused(400, "image_svg_rejected", "SVG images are not allowed in Notes.")

    _register_heif()
    from PIL import Image, ImageOps, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        with Image.open(io.BytesIO(raw_bytes)) as opened:
            fmt = str(opened.format or "").upper()
            if fmt not in _ALLOWED_IMAGE_FORMATS:
                raise Refused(
                    400,
                    "image_unsupported",
                    "Unsupported image format. Use PNG, JPEG, WebP, GIF, or HEIC.",
                )
            w0, h0 = opened.size
            if w0 <= 0 or h0 <= 0 or w0 * h0 > MAX_IMAGE_PIXELS:
                raise Refused(400, "image_too_many_pixels", "Image dimensions are too large.")
            opened.load()
            oriented = ImageOps.exif_transpose(opened)
            has_alpha = oriented.mode in ("RGBA", "LA", "PA") or (
                oriented.mode == "P" and "transparency" in oriented.info
            )
            converted = oriented.convert("RGBA" if has_alpha else "RGB")
            if max(converted.width, converted.height) > MAX_IMAGE_DIM:
                converted.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.Resampling.LANCZOS)
            # Reconstruct from raw pixel bytes so zero EXIF/GPS/XMP/ICC metadata survives.
            clean = Image.frombytes(converted.mode, converted.size, converted.tobytes())
            out_buf = io.BytesIO()
            clean.save(out_buf, format="WEBP", quality=IMAGE_WEBP_QUALITY, method=4)
            webp_bytes = out_buf.getvalue()
            width, height = clean.size
    except Refused:
        raise
    except Image.DecompressionBombError:
        raise Refused(400, "image_too_many_pixels", "Image dimensions are too large.") from None
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, struct.error):
        raise Refused(400, "image_invalid", "Uploaded file is not a valid image.") from None

    sha256_hex = hashlib.sha256(webp_bytes).hexdigest()
    return webp_bytes, int(width), int(height), sha256_hex, safe_asset_filename(filename)


def assets_count_for_user(conn: sqlite3.Connection, uid: str) -> int:
    """Total plain + locked image assets owned or uploaded by `uid` (counts Household uploads too)."""
    r1 = conn.execute(
        "SELECT COUNT(*) AS cnt FROM note_assets WHERE owner_id = ? OR uploaded_by = ?",
        (uid, uid),
    ).fetchone()
    r2 = conn.execute(
        """SELECT COUNT(*) AS cnt
           FROM locked_note_assets a
           JOIN notebooks n ON n.id = a.notebook_id
           WHERE n.owner_id = ?""",
        (uid,),
    ).fetchone()
    return int(r1["cnt"] if r1 else 0) + int(r2["cnt"] if r2 else 0)


def _asset_dict(row: sqlite3.Row, *, alt: str = "") -> dict[str, Any]:
    aid = str(row["id"])
    fname = str(row["filename"] or "image.webp")
    url = f"/api/notes/images/{aid}"
    clean_alt = safe_alt_text(alt, fname)
    return {
        "id": aid,
        "note_id": str(row["note_id"]),
        "notebook_id": str(row["notebook_id"]),
        "filename": fname,
        "mime_type": str(row["mime_type"] or "image/webp"),
        "size_bytes": int(row["size_bytes"] or 0),
        "width": int(row["width"] or 0),
        "height": int(row["height"] or 0),
        "sha256": str(row["sha256"] or ""),
        "created_at": float(row["created_at"]),
        "url": url,
        "markdown": f"![{clean_alt}]({url})",
    }


def create_note_image(
    who: Who,
    note_id: str,
    raw_bytes: bytes,
    *,
    filename: str = "",
    content_type: str = "",
    alt: str = "",
) -> dict[str, Any]:
    """Sanitizes and stores an inline WebP image for an active editable note on the system disk."""
    _require_person(who)
    with _ro() as conn:
        pre = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not pre or not can_read(who, str(pre["scope"]), str(pre["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        if not can_write(who, str(pre["scope"]), str(pre["owner_id"])):
            raise Refused(403, "note_forbidden", "You do not have permission to edit this note.")
        _refuse_locked(conn, str(pre["notebook_id"]))

    webp_bytes, width, height, sha256_hex, clean_name = sanitize_note_image(
        raw_bytes, filename=filename, content_type=content_type
    )
    asset_id = secrets.token_hex(12)
    now = time.time()
    wrote_file = False
    committed = False
    try:
        with _rw() as conn:
            row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
            if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
                raise Refused(404, "note_not_found", "Note not found.")
            if not can_write(who, str(row["scope"]), str(row["owner_id"])):
                raise Refused(403, "note_forbidden", "You do not have permission to edit this note.")
            nb_id = str(row["notebook_id"])
            _refuse_locked(conn, nb_id)
            per_note = conn.execute("SELECT COUNT(*) AS cnt FROM note_assets WHERE note_id = ?", (note_id,)).fetchone()
            if int(per_note["cnt"] if per_note else 0) >= MAX_IMAGES_PER_NOTE:
                raise Refused(507, "note_images_limit", f"A note can have at most {MAX_IMAGES_PER_NOTE} images.")
            if assets_count_for_user(conn, who.uid) >= MAX_ASSETS_PER_USER:
                raise Refused(507, "notes_assets_quota", "Image storage limit reached. Delete old images first.")
            target = asset_file_path(asset_id, locked=False)
            atomic_write_bytes(target, webp_bytes)
            wrote_file = True
            conn.execute(
                """INSERT INTO note_assets (
                    id, note_id, notebook_id, scope, owner_id, uploaded_by, filename, mime_type,
                    size_bytes, width, height, sha256, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, 'image/webp', ?, ?, ?, ?, ?)""",
                (
                    asset_id,
                    note_id,
                    nb_id,
                    str(row["scope"]),
                    str(row["owner_id"]),
                    who.uid,
                    clean_name,
                    len(webp_bytes),
                    width,
                    height,
                    sha256_hex,
                    now,
                ),
            )
            saved = conn.execute("SELECT * FROM note_assets WHERE id = ?", (asset_id,)).fetchone()
        committed = True
    finally:
        if wrote_file and not committed:
            unlink_asset_file(asset_id, locked=False)
    return _asset_dict(saved, alt=alt)


def list_note_images(who: Who, note_id: str) -> list[dict[str, Any]]:
    _require_person(who)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        rows = conn.execute(
            "SELECT * FROM note_assets WHERE note_id = ? ORDER BY created_at ASC",
            (note_id,),
        ).fetchall()
    return [_asset_dict(r) for r in rows]


def get_note_image(who: Who, asset_id: str) -> tuple[bytes, dict[str, Any]]:
    _require_person(who)
    aid = validate_asset_id(asset_id)
    with _ro() as conn:
        row = conn.execute("SELECT * FROM note_assets WHERE id = ?", (aid,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "asset_not_found", "Image not found.")
        meta = _asset_dict(row)
    data = read_asset_bytes(aid, locked=False)
    return data, meta


def delete_note_image(who: Who, note_id: str, asset_id: str) -> dict[str, str]:
    _require_person(who)
    aid = validate_asset_id(asset_id)
    with _rw() as conn:
        note = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NULL", (note_id,)).fetchone()
        if not note or not can_read(who, str(note["scope"]), str(note["owner_id"])):
            raise Refused(404, "note_not_found", "Note not found.")
        if not can_write(who, str(note["scope"]), str(note["owner_id"])):
            raise Refused(403, "note_forbidden", "You do not have permission to edit this note.")
        _refuse_locked(conn, str(note["notebook_id"]))
        existing = conn.execute(
            "SELECT id FROM note_assets WHERE id = ? AND note_id = ?",
            (aid, note_id),
        ).fetchone()
        if not existing:
            raise Refused(404, "asset_not_found", "Image not found.")
        conn.execute("DELETE FROM note_assets WHERE id = ? AND note_id = ?", (aid, note_id))
    unlink_asset_file(aid, locked=False)
    return {"status": "ok"}
