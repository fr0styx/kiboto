"""Notes on an app, and how each person arranges the Apps page (folders, pinned apps, order).

Notes are the household's: plain text, at most NOTE_MAX_BYTES, one per app name (the app's
Compose project, or the container on its own). The arrangement is each person's own, by user name.
"""

from __future__ import annotations

import os
import re
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, json_locked, read_json

NOTES_FILE = os.path.join(DATA_DIR, "app_notes.json")
LAYOUT_FILE = os.path.join(DATA_DIR, "app_layout.json")
NOTE_MAX_BYTES = 4096
MAX_FOLDERS = 50
MAX_APPS = 500
NAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,128}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _notes_file() -> str:
    return NOTES_FILE


def _layout_file() -> str:
    return LAYOUT_FILE


def get_note(app: str) -> dict[str, Any]:
    notes = read_json(_notes_file(), {}) or {}
    entry = notes.get(app) if isinstance(notes, dict) else None
    entry = entry if isinstance(entry, dict) else {}
    return {
        "app": app,
        "text": str(entry.get("text") or ""),
        "updated_at": entry.get("updated_at"),
        "by": entry.get("by"),
    }


@json_locked(lambda *a, **k: _notes_file())
def set_note(app: str, text: str, by: str | None = None, now: float | None = None) -> dict[str, Any]:
    """Keeps the note (an empty one removes it). Raises ValueError over NOTE_MAX_BYTES."""
    import time

    clean = _CONTROL.sub("", str(text or "")).strip()
    if len(clean.encode("utf-8")) > NOTE_MAX_BYTES:
        raise ValueError(f"A note holds at most {NOTE_MAX_BYTES} bytes.")
    notes = read_json(_notes_file(), {}) or {}
    if not isinstance(notes, dict):
        notes = {}
    if clean:
        notes[app] = {"text": clean, "updated_at": time.time() if now is None else now, "by": by}
    else:
        notes.pop(app, None)
    atomic_write_json(_notes_file(), notes)
    return get_note(app)


def all_notes() -> dict[str, str]:
    notes = read_json(_notes_file(), {}) or {}
    return (
        {k: str(v.get("text") or "") for k, v in notes.items() if isinstance(v, dict)}
        if isinstance(notes, dict)
        else {}
    )


EMPTY_LAYOUT: dict[str, Any] = {"folders": [], "pinned": [], "order": []}


def _names(raw: Any, limit: int = MAX_APPS) -> list[str]:
    """App names, each once, valid only."""
    out: list[str] = []
    for item in raw if isinstance(raw, list) else []:
        name = str(item or "")
        if NAME_RE.match(name) and name not in out:
            out.append(name)
        if len(out) >= limit:
            break
    return out


def clean_layout(raw: Any) -> dict[str, Any]:
    """The arrangement as it is kept: folders with a name (≤ 60 characters, each once) and their
    apps, pinned apps and the order; anything else is dropped. Raises ValueError when it is no object."""
    if not isinstance(raw, dict):
        raise ValueError("The arrangement must be an object with folders, pinned and order.")
    folders: list[dict[str, Any]] = []
    seen: set[str] = set()
    listed = raw.get("folders")
    for f in listed if isinstance(listed, list) else []:
        if not isinstance(f, dict):
            continue
        name = _CONTROL.sub("", str(f.get("name") or "")).strip()[:60]
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        folders.append({"name": name, "apps": _names(f.get("apps"))})
        if len(folders) >= MAX_FOLDERS:
            break
    return {"folders": folders, "pinned": _names(raw.get("pinned")), "order": _names(raw.get("order"))}


def get_layout(person: str) -> dict[str, Any]:
    data = read_json(_layout_file(), {}) or {}
    mine = data.get(person) if isinstance(data, dict) else None
    try:
        return clean_layout(mine) if mine else dict(EMPTY_LAYOUT)
    except ValueError:
        return dict(EMPTY_LAYOUT)


@json_locked(lambda *a, **k: _layout_file())
def set_layout(person: str, raw: Any) -> dict[str, Any]:
    layout = clean_layout(raw)
    data = read_json(_layout_file(), {}) or {}
    if not isinstance(data, dict):
        data = {}
    data[person] = layout
    atomic_write_json(_layout_file(), data)
    return layout
