"""The guests' page of watch together, served under /watch only.

Funnel publishes one path (/watch), so the page and every script it loads must be reachable under it.
The build writes the page to static/watch/index.html with its scripts in static/assets/; the page is
sent with its /assets/ addresses moved to /watch/assets/, and /watch/assets/ serves only the files that
page needs (its scripts and the ones they import, found by following the imports from the page),
never anything else of the build.
"""

from __future__ import annotations

import os
import re
import threading

from backend import config

_ASSET = re.compile(r"""(?:\./|/assets/|["']assets/)([A-Za-z0-9_.-]+\.(?:js|css))""")
_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.(?:js|css)$")
_lock = threading.Lock()
_cache: dict[str, tuple[float, str, frozenset[str]]] = {}


def _page_file() -> str:
    return os.path.join(config.STATIC_DIR, "watch", "index.html")


def _assets_dir() -> str:
    return os.path.join(config.STATIC_DIR, "assets")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _closure(first: set[str]) -> frozenset[str]:
    """The page's files and every file they import, transitively."""
    seen: set[str] = set()
    todo = list(first)
    while todo:
        name = todo.pop()
        if name in seen or not _NAME.match(name):
            continue
        path = os.path.join(_assets_dir(), name)
        if not os.path.isfile(path):
            continue
        seen.add(name)
        if name.endswith(".js"):
            todo.extend(_ASSET.findall(_read(path)))
    return frozenset(seen)


def _load() -> tuple[str, frozenset[str]]:
    page = _page_file()
    mtime = os.stat(page).st_mtime
    with _lock:
        hit = _cache.get(page)
        if hit and hit[0] == mtime:
            return hit[1], hit[2]
    text = _read(page)
    allowed = _closure(set(_ASSET.findall(text)))
    text = text.replace('"/assets/', '"/watch/assets/').replace("'/assets/", "'/watch/assets/")
    with _lock:
        _cache[page] = (mtime, text, allowed)
    return text, allowed


def page() -> str | None:
    """The page with its addresses under /watch; None when the build has none."""
    try:
        return _load()[0]
    except OSError:
        return None


def asset(name: str) -> str | None:
    """The file behind /watch/assets/<name> when the page needs it; None for anything else."""
    if not _NAME.match(name or ""):
        return None
    try:
        allowed = _load()[1]
    except OSError:
        return None
    return os.path.join(_assets_dir(), name) if name in allowed else None
