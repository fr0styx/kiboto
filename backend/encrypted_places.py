"""Where encrypted folders' readable files are: the one answer to "is this path inside an encrypted
folder, open or locked?".

Nothing read inside one is kept outside it: no index rows, thumbnails, previews, caches, undo copies
or file names on the system disk (NSEC-3), and Photos, Videos and Kib never read one (owner decision,
20 Dec). Every such check calls inside_encrypted() or place_of(); tests/test_fenc1_encrypted_places.py
fails on code that compares a path with the encrypted roots itself.

Two kinds of place:
- folders opened below fsutil.ENCRYPTED_ROOT (/mnt/encrypted/<name>): FEAT-13's, and any engine's that
  opens its readable view there;
- shared folders encrypted as a whole, whose readable files sit at the share's own path: the engine
  that encrypts one registers its path here before the first readable file can appear, and takes it
  off only once the folder is gone. A locked folder stays registered.

The register lives in DATA_DIR (the web process's): only the web process writes it, never the host
door. Another process sees a change within a second.
"""

from __future__ import annotations

import os
import re
from typing import Any

from backend import fsutil

PLACES_FILE = ""  # tests point it elsewhere; "" = DATA_DIR/encrypted_places.json
ENGINES = ("zfs", "gocryptfs")
_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FRESH_SECS = 1.0


def _file() -> str:
    from backend.config import DATA_DIR

    return PLACES_FILE or os.path.join(DATA_DIR, "encrypted_places.json")


def _root() -> str:
    return fsutil.ENCRYPTED_ROOT  # read at call time: tests move it


def places(fresh: bool = False) -> dict[str, dict[str, Any]]:
    """{path: {"engine", "id", "real", "people"}} of the shared folders encrypted as a whole.
    fresh=True reads the file itself (a change made under its lock must start from it)."""
    if fresh:
        try:
            data = fsutil.read_json(_file(), {})
        except (OSError, ValueError):
            data = {}
    else:
        data = fsutil.read_json_cached(_file(), {}, max_age=_FRESH_SECS)
    found = data.get("places") if isinstance(data, dict) else None
    if not isinstance(found, dict):
        return {}
    return {str(p): v for p, v in found.items() if isinstance(v, dict) and os.path.isabs(str(p))}


def _tops() -> list[str]:
    """Every registered place, as stored and as it was resolved when registered."""
    out: list[str] = []
    for path, info in places().items():
        for p in (path, str(info.get("real") or "")):
            if p and p not in out:
                out.append(p)
    return out


def _below(path: str, top: str) -> bool:
    return path == top or path.startswith(top.rstrip(os.sep) + os.sep)


def place_of(path: str, resolve: bool = True) -> str | None:
    """The encrypted folder holding `path` (or `path` itself when it is one): <root>/<name>, or a
    registered shared folder; None outside every one. resolve=False reads the path's words only
    and touches no disk (stored index paths; a drive that may sleep)."""
    if not path:
        return None
    norm = os.path.realpath(path) if resolve else os.path.normpath(str(path))
    root = _root().rstrip(os.sep)
    if norm.startswith(root + os.sep):
        return os.path.join(root, norm[len(root) + 1 :].split(os.sep)[0])
    for top in sorted(_tops(), key=len, reverse=True):
        if _below(norm, top):
            return top
    return None


def inside_encrypted(path: str, resolve: bool = True) -> bool:
    """Whether `path` is inside an encrypted folder, open or locked (the root of the opened views
    itself holds only their names, so it is not)."""
    return place_of(path, resolve) is not None


NOT_FOR_PROGRAMS = "Apps, virtual machines and light machines can't use an encrypted folder."


def refused_for_programs(path: str, shown: str = "") -> str:
    """Why `path` can't be given to an app, a virtual machine or a light machine: "" when it can.
    None of them gets a folder inside an encrypted one, open or locked (owner decision, 20 Dec):
    what such a program reads there would leave the folder unencrypted, and a locked folder's
    empty place would take its writes. `shown` names it in the sentence (its share's name)."""
    if not path or not inside_encrypted(path):
        return ""
    return f"{shown or path} is encrypted. {NOT_FOR_PROGRAMS}"


def roots() -> list[str]:
    """Every encrypted top as a "<path>/" prefix, for prefix filters on stored paths (a file never
    sits at a top itself)."""
    return [_root().rstrip(os.sep) + os.sep, *(t.rstrip(os.sep) + os.sep for t in _tops())]


def _checked(path: str, engine: str, folder_id: str) -> str:
    norm = os.path.normpath(str(path or ""))
    if not os.path.isabs(norm) or norm == os.sep or "\x00" in norm:
        raise ValueError("an encrypted folder's place is a full path below the storage")
    root = _root().rstrip(os.sep)
    if _below(root, norm):
        raise ValueError("that place holds the encrypted folders' own root")
    if engine not in ENGINES:
        raise ValueError(f"unknown encryption engine: {engine}")
    if not _ID.match(str(folder_id or "")):
        raise ValueError("an encrypted folder's id is 1-64 letters, digits, dots, dashes or underscores")
    return norm


def _people(people: list[str] | None) -> list[str] | None:
    return None if people is None else [str(p) for p in people if str(p).strip()]


def _save(found: dict[str, dict[str, Any]]) -> None:
    fsutil.atomic_write_json(_file(), {"version": 1, "places": found})  # and forgets its cached copy


def register(path: str, engine: str, folder_id: str, people: list[str] | None = None) -> None:
    """Marks a shared folder as encrypted, before its first readable file can appear. Again for
    the same path: updated."""
    norm = _checked(path, engine, folder_id)
    with fsutil.locked_json(_file()):
        found = places(fresh=True)
        found[norm] = {"engine": engine, "id": folder_id, "real": os.path.realpath(norm), "people": _people(people)}
        _save(found)


def unregister(path: str) -> bool:
    """Takes a folder off, once it is gone for good (never while its files can still be read)."""
    norm = os.path.normpath(str(path or ""))
    with fsutil.locked_json(_file()):
        found = places(fresh=True)
        if found.pop(norm, None) is None:
            return False
        _save(found)
        return True


def set_people(path: str, people: list[str] | None) -> None:
    """Who may browse a registered folder in Kiboto (None: everyone who may use its share)."""
    norm = os.path.normpath(str(path or ""))
    with fsutil.locked_json(_file()):
        found = places(fresh=True)
        if norm not in found:
            raise KeyError(norm)
        found[norm]["people"] = _people(people)
        _save(found)


def sync_engine(engine: str, wanted: dict[str, str]) -> None:
    """Makes one engine's registered folders exactly `wanted` ({path: folder id}), from the engine's
    own record at start. People lists of the folders that stay are kept."""
    checked = {_checked(p, engine, i): i for p, i in wanted.items()}
    with fsutil.locked_json(_file()):
        found = places(fresh=True)
        kept = {p: v for p, v in found.items() if v.get("engine") != engine}
        for norm, folder_id in checked.items():
            before = found.get(norm) or {}
            people = before.get("people") if before.get("engine") == engine else None
            kept[norm] = {"engine": engine, "id": folder_id, "real": os.path.realpath(norm), "people": people}
        if kept != found:
            _save(kept)
