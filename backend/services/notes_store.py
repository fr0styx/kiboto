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
import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import owned, places
from backend.config import DATA_DIR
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

MIRROR_WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin", "system:config")

_WRITE = threading.Lock()
_RAG_HOOKS: list[Callable[[dict[str, Any]], None]] = []

_INLINE_TAG_RE = re.compile(r"(?<![A-Za-z0-9_/#])#([A-Za-z0-9][A-Za-z0-9_-]{0,39})")
_CHECKLIST_RE = re.compile(r"^(\s*[-*+]\s+\[)([ xX])(\]\s*.*)$")
_FENCE_RE = re.compile(r"^\s*```")
_SLUG_BAD_RE = re.compile(r"[^a-zA-Z0-9._-]+")
_FTS_TOKEN_RE = re.compile(r"[\w\u00c0-\u024f\u4e00-\u9fff]+", re.UNICODE)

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
)


class Refused(Exception):
    """Domain refusal mapped cleanly to HTTP responses by backend.api.notes."""

    def __init__(self, status: int, code: str = "", message: str = ""):
        super().__init__(message or f"{status} {code}")
        self.status = status
        self.code = code
        self.message = message


def _open(write: bool) -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    fresh = not os.path.exists(DB_PATH)
    conn = connect("notes", DB_PATH, readonly=not write and not fresh)
    if write or fresh:
        for stmt in SCHEMA:
            conn.execute(stmt)
        conn.commit()
        if not write:
            conn.close()
            return connect("notes", DB_PATH, readonly=True)
    return conn


@contextlib.contextmanager
def _ro() -> Iterator[sqlite3.Connection]:
    if not os.path.exists(DB_PATH):
        with _WRITE:
            conn = _open(True)
            conn.close()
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
    return scope == HOUSEHOLD


def can_write(who: Who, scope: str, owner_id: str) -> bool:
    if not who.uid or who.kind == "guest":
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
        clean = re.sub(r"[^a-z0-9_-]+", "-", clean).strip("-")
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
    }


def _note_dict(row: sqlite3.Row, who: Who, notebook_name: str = "") -> dict[str, Any]:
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
    return {
        "id": str(row["id"]),
        "notebook_id": str(row["notebook_id"]),
        "notebook_name": notebook_name or str(row["notebook_name"] or ""),
        "scope": scope,
        "title": str(row["title"] or ""),
        "body": body,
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
    }


def _sync_fts(conn: sqlite3.Connection, note_id: str, title: str, body: str, tags: list[str], active: bool) -> None:
    conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (note_id,))
    if active:
        conn.execute(
            "INSERT INTO notes_fts (note_id, title, body, tags) VALUES (?, ?, ?, ?)",
            (note_id, title, body, " ".join(tags)),
        )


def _prune_expired_deleted(conn: sqlite3.Connection, now: float | None = None) -> int:
    cutoff = (now if now is not None else time.time()) - KEEP_DELETED_S
    rows = conn.execute("SELECT id FROM notes WHERE deleted_at IS NOT NULL AND deleted_at < ?", (cutoff,)).fetchall()
    for row in rows:
        nid = str(row["id"])
        conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (nid,))
        conn.execute("DELETE FROM notes WHERE id = ?", (nid,))
    return len(rows)


def _ensure_default_notebooks(conn: sqlite3.Connection, who: Who) -> tuple[str, str]:
    """Ensures the caller has at least one personal notebook and a shared Household notebook exists."""
    now = time.time()
    p_row = conn.execute(
        "SELECT id FROM notebooks WHERE scope = ? AND owner_id = ? ORDER BY created_at ASC LIMIT 1",
        (MINE, who.uid),
    ).fetchone()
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
    fd = os.open(tmp_path, flags, 0o644)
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


def notes_for_rag(
    user_id: str,
    query: str = "",
    limit: int = 10,
    *,
    include_household: bool = True,
    role: str = "",
) -> list[dict[str, Any]]:
    """Returns privacy-filtered active notes readable by `user_id` for Kib RAG grounding.

    Strictly refuses guests (`role == "guest"`) and enforces
    `(scope = 'personal' AND owner_id = user_id)` (plus `OR scope = 'household'` when
    `include_household` is True) and `deleted_at IS NULL`. Never leaks private notes.
    """
    uid = str(user_id or "").strip()
    if not uid or str(role or "").strip().lower() == "guest" or not os.path.exists(DB_PATH):
        return []
    lim = max(1, min(int(limit or 10), 50))
    fts_q = _build_fts_query(query)
    scope_sql = (
        "((n.scope = ? AND n.owner_id = ?) OR n.scope = ?)" if include_household else "(n.scope = ? AND n.owner_id = ?)"
    )
    scope_params: tuple[Any, ...] = (MINE, uid, HOUSEHOLD) if include_household else (MINE, uid)
    with _ro() as conn:
        rows: list[sqlite3.Row] = []
        if fts_q:
            try:
                rows = conn.execute(
                    f"""SELECT n.id, n.notebook_name, n.scope, n.owner_id, n.title, n.body,
                               n.tags_json, n.updated_at
                        FROM notes_fts f
                        JOIN notes n ON n.id = f.note_id
                        WHERE notes_fts MATCH ?
                          AND n.deleted_at IS NULL
                          AND {scope_sql}
                        ORDER BY bm25(notes_fts), n.updated_at DESC
                        LIMIT ?""",
                    (fts_q, *scope_params, lim),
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


def overview(
    who: Who,
    *,
    scope: str | None = None,
    notebook_id: str | None = None,
    tag: str = "",
    pinned: bool = False,
    query: str = "",
) -> dict[str, Any]:
    _require_person(who)
    if scope and scope not in SCOPES:
        raise Refused(400, "invalid_scope", "Unknown notebook scope.")

    with _rw() as conn:
        _prune_expired_deleted(conn)
        _ensure_default_notebooks(conn, who)

        nb_rows = conn.execute(
            """SELECT * FROM notebooks
               WHERE (scope = ? AND owner_id = ?) OR scope = ?
               ORDER BY CASE WHEN scope = ? THEN 0 ELSE 1 END, LOWER(name) ASC, created_at ASC""",
            (MINE, who.uid, HOUSEHOLD, MINE),
        ).fetchall()
        nb_names = {str(r["id"]): str(r["name"]) for r in nb_rows}

        count_rows = conn.execute(
            """SELECT notebook_id, COUNT(*) AS cnt FROM notes
               WHERE deleted_at IS NULL
                 AND ((scope = ? AND owner_id = ?) OR scope = ?)
               GROUP BY notebook_id""",
            (MINE, who.uid, HOUSEHOLD),
        ).fetchall()
        nb_counts = {str(r["notebook_id"]): int(r["cnt"]) for r in count_rows}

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

        q_clean = str(query or "").strip()
        if q_clean:
            fts_q = _build_fts_query(q_clean)
            matched_rows: list[sqlite3.Row] = []
            if fts_q:
                try:
                    matched_rows = conn.execute(
                        """SELECT n.*
                           FROM notes_fts f
                           JOIN notes n ON n.id = f.note_id
                           WHERE notes_fts MATCH ?
                             AND n.deleted_at IS NULL
                             AND ((n.scope = ? AND n.owner_id = ?) OR n.scope = ?)
                           ORDER BY n.pinned DESC, bm25(notes_fts), n.updated_at DESC""",
                        (fts_q, MINE, who.uid, HOUSEHOLD),
                    ).fetchall()
                except sqlite3.OperationalError:
                    matched_rows = []
            if not matched_rows:
                like = f"%{q_clean.lower()}%"
                matched_rows = conn.execute(
                    """SELECT * FROM notes
                       WHERE deleted_at IS NULL
                         AND ((scope = ? AND owner_id = ?) OR scope = ?)
                         AND (LOWER(title) LIKE ? OR LOWER(body) LIKE ? OR LOWER(tags_json) LIKE ?)
                       ORDER BY pinned DESC, updated_at DESC""",
                    (MINE, who.uid, HOUSEHOLD, like, like, like),
                ).fetchall()
        else:
            matched_rows = list(all_active)

    tag_filter = str(tag or "").strip().lstrip("#").lower()
    notes_out: list[dict[str, Any]] = []
    for row in matched_rows:
        if scope and str(row["scope"]) != scope:
            continue
        if notebook_id and str(row["notebook_id"]) != notebook_id:
            continue
        if pinned and not int(row["pinned"]):
            continue
        item = _note_dict(row, who, nb_names.get(str(row["notebook_id"]), ""))
        if tag_filter and tag_filter not in item["tags"]:
            continue
        notes_out.append(item)

    notebooks_out = [_notebook_dict(r, who, nb_counts.get(str(r["id"]), 0)) for r in nb_rows]
    tags_out = [{"name": k, "count": v} for k, v in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return {
        "notebooks": notebooks_out,
        "notes": notes_out,
        "tags": tags_out,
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
        cnt_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notes WHERE notebook_id = ? AND deleted_at IS NULL",
            (notebook_id,),
        ).fetchone()
    return _notebook_dict(updated, who, int(cnt_row["cnt"]) if cnt_row else 0)


def delete_notebook(who: Who, notebook_id: str, principal: Any = None) -> dict[str, Any]:
    """Deletes a notebook and soft-deletes any active notes inside it into 30-day Recently Deleted."""
    _require_person(who)
    to_remove: list[tuple[str, str]] = []
    rag_notes: list[dict[str, Any]] = []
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

    if principal is not None and to_remove:
        try:
            validated = validate_mirror_folder(to_remove[0][0], principal, scope=nb_scope)
            for _, fname in to_remove:
                _remove_mirrored_file(validated, fname)
        except Refused:
            ignored("notes_store.delete_notebook.mirror_cleanup")

    for rn in rag_notes:
        index_note_for_rag(rn)
    return {"status": "ok", "trashed_notes": len(rag_notes)}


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

    canonical = ""
    if enabled or folder_path.strip():
        canonical = validate_mirror_folder(folder_path, principal, scope=nb_scope)

    with _rw() as conn:
        row = conn.execute("SELECT * FROM notebooks WHERE id = ?", (notebook_id,)).fetchone()
        if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(404, "notebook_not_found", "Notebook not found.")
        if not can_write(who, str(row["scope"]), str(row["owner_id"])):
            raise Refused(403, "notebook_forbidden", "You cannot change mirror settings for this notebook.")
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

        cnt = conn.execute("SELECT COUNT(*) AS cnt FROM notes WHERE created_by = ?", (who.uid,)).fetchone()
        if cnt and int(cnt["cnt"]) >= MAX_NOTES_PER_USER:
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
    return _note_dict(row, who, nb_name)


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
        _sync_fts(conn, note_id, new_title, new_body, new_tags, True)
        updated = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        note_out = _note_dict(updated, who, new_nb_name)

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
        _sync_fts(conn, note_id, str(row["title"] or ""), str(row["body"] or ""), [str(t) for t in tags], True)
        restored = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        note_out = _note_dict(restored, who, target_nb_name)

    if nb_dict:
        mirrored = _mirror_note_if_enabled(nb_dict, note_out, "", principal)
        if mirrored:
            with _rw() as conn:
                conn.execute("UPDATE notes SET mirror_filename = ? WHERE id = ?", (mirrored, note_id))
    index_note_for_rag({**note_out, "owner_id": owner_id})
    return note_out


def purge_deleted(who: Who, note_id: str | None = None) -> int:
    _require_person(who)
    with _rw() as conn:
        _prune_expired_deleted(conn)
        if note_id is not None:
            row = conn.execute("SELECT * FROM notes WHERE id = ? AND deleted_at IS NOT NULL", (note_id,)).fetchone()
            if not row or not can_read(who, str(row["scope"]), str(row["owner_id"])):
                raise Refused(404, "note_not_found", "Deleted note not found.")
            if not can_write(who, str(row["scope"]), str(row["owner_id"])):
                raise Refused(403, "note_forbidden", "You cannot permanently delete this note.")
            conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (note_id,))
            cur = conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            return int(cur.rowcount)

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
            conn.execute("DELETE FROM notes_fts WHERE note_id = ?", (nid,))
            conn.execute("DELETE FROM notes WHERE id = ?", (nid,))
        return len(rows)
