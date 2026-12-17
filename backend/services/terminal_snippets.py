"""Per-user saved command snippets storage for the built-in Terminal app.

Pure CRUD storage only — this service never executes snippet commands.
Snippets are stored per user under ``DATA_DIR/terminal_snippets/<safe_uid>.json``
with ``0o700`` directory permissions and ``0o600`` atomic JSON writes.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, resolve_within
from backend.ignored_errors import ignored
from backend.logging_config import one_line

MAX_SNIPPETS_PER_USER = 50
MAX_TITLE_LEN = 80
MAX_CMD_LEN = 1000
VALID_SCOPES = ("host", "container", "both")
_SNIPPET_ID_RE = re.compile(r"\A[a-zA-Z0-9_-]{1,64}\Z")

_lock = threading.Lock()


class SnippetLimitError(ValueError):
    """Raised when a user reaches MAX_SNIPPETS_PER_USER."""


def _snippets_dir() -> str:
    path = os.path.join(DATA_DIR, "terminal_snippets")
    os.makedirs(path, mode=0o700, exist_ok=True)
    try:
        os.chmod(path, 0o700)
    except OSError:
        ignored("backend.services.terminal_snippets._snippets_dir.chmod")
    return path


def safe_user_id(user_id: str) -> str:
    """Derives a safe, traversal-proof hex filename stem for ``user_id``."""
    raw = str(user_id or "").strip()
    if not raw:
        raise ValueError("User ID is required.")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def user_snippets_path(user_id: str) -> str:
    """Returns the resolved per-user snippet file path confined to terminal_snippets/."""
    base_dir = _snippets_dir()
    uid_stem = safe_user_id(user_id)
    candidate = os.path.join(base_dir, f"{uid_stem}.json")
    resolved = resolve_within(candidate, base_dir)
    if not resolved:
        raise ValueError("Invalid snippet storage path.")
    return resolved


def validate_snippet_id(snippet_id: str) -> str:
    if not isinstance(snippet_id, str) or not _SNIPPET_ID_RE.fullmatch(snippet_id):
        raise ValueError("Invalid snippet ID.")
    return snippet_id


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def validate_snippet_fields(title: str, cmd: str, scope: str = "both") -> tuple[str, str, str]:
    raw_title = str(title or "")
    if "\x00" in raw_title or "\r" in raw_title or "\n" in raw_title:
        raise ValueError("Snippet title cannot contain control characters.")
    clean_title = raw_title.strip()
    if not clean_title or len(clean_title) > MAX_TITLE_LEN:
        raise ValueError(f"Snippet title must be between 1 and {MAX_TITLE_LEN} characters.")

    raw_cmd = str(cmd or "")
    if "\x00" in raw_cmd:
        raise ValueError("Snippet command cannot contain NUL bytes.")
    clean_cmd = raw_cmd.replace("\r\n", "\n").replace("\r", "\n")
    if not clean_cmd.strip() or len(clean_cmd) > MAX_CMD_LEN:
        raise ValueError(f"Snippet command must be between 1 and {MAX_CMD_LEN} characters.")

    clean_scope = str(scope or "both").strip().lower()
    if clean_scope not in VALID_SCOPES:
        raise ValueError("Snippet scope must be host, container, or both.")

    return clean_title, clean_cmd, clean_scope


def _read_items_unlocked(path: str) -> list[dict[str, Any]]:
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            parsed = json.load(fh)
    except (OSError, ValueError):
        logger.warning("[Terminal] Could not read snippets file %s", one_line(os.path.basename(path)))
        return []
    raw_items = parsed.get("snippets") if isinstance(parsed, dict) else parsed
    if not isinstance(raw_items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        cmd = str(item.get("cmd") or "")
        scope = str(item.get("scope") or "both").strip().lower()
        if not sid or not title or not cmd or scope not in VALID_SCOPES:
            continue
        out.append(
            {
                "id": sid,
                "title": title[:MAX_TITLE_LEN],
                "cmd": cmd[:MAX_CMD_LEN],
                "scope": scope,
                "created_at": _safe_int(item.get("created_at"), 0),
                "updated_at": _safe_int(item.get("updated_at"), 0),
            }
        )
    return out[:MAX_SNIPPETS_PER_USER]


def _write_items_unlocked(path: str, items: list[dict[str, Any]]) -> None:
    atomic_write_json(path, {"version": 1, "snippets": items}, indent=2)
    try:
        os.chmod(path, 0o600)
    except OSError:
        ignored("backend.services.terminal_snippets._write_items_unlocked.chmod")


def list_snippets(user_id: str) -> list[dict[str, Any]]:
    path = user_snippets_path(user_id)
    with _lock:
        return _read_items_unlocked(path)


def create_snippet(user_id: str, title: str, cmd: str, scope: str = "both") -> dict[str, Any]:
    clean_title, clean_cmd, clean_scope = validate_snippet_fields(title, cmd, scope)
    path = user_snippets_path(user_id)
    now = int(time.time())
    with _lock:
        items = _read_items_unlocked(path)
        if len(items) >= MAX_SNIPPETS_PER_USER:
            raise SnippetLimitError(f"You can save at most {MAX_SNIPPETS_PER_USER} snippets.")
        item: dict[str, Any] = {
            "id": secrets.token_hex(8),
            "title": clean_title,
            "cmd": clean_cmd,
            "scope": clean_scope,
            "created_at": now,
            "updated_at": now,
        }
        items.append(item)
        _write_items_unlocked(path, items)
        return dict(item)


def update_snippet(user_id: str, snippet_id: str, title: str, cmd: str, scope: str = "both") -> dict[str, Any]:
    sid = validate_snippet_id(snippet_id)
    clean_title, clean_cmd, clean_scope = validate_snippet_fields(title, cmd, scope)
    path = user_snippets_path(user_id)
    now = int(time.time())
    with _lock:
        items = _read_items_unlocked(path)
        for idx, existing in enumerate(items):
            if existing["id"] == sid:
                updated: dict[str, Any] = {
                    "id": sid,
                    "title": clean_title,
                    "cmd": clean_cmd,
                    "scope": clean_scope,
                    "created_at": _safe_int(existing.get("created_at"), now) or now,
                    "updated_at": now,
                }
                items[idx] = updated
                _write_items_unlocked(path, items)
                return dict(updated)
    raise KeyError(sid)


def delete_snippet(user_id: str, snippet_id: str) -> bool:
    sid = validate_snippet_id(snippet_id)
    path = user_snippets_path(user_id)
    with _lock:
        items = _read_items_unlocked(path)
        remaining = [item for item in items if item["id"] != sid]
        if len(remaining) == len(items):
            return False
        _write_items_unlocked(path, remaining)
        return True
