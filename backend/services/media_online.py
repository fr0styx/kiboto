"""
Each person's switches for the player's two outside services, both off until they turn them on:

- TMDb (themoviedb.org): posters, backdrops and plot for films and episodes with no art of their
  own, looked up by the title and year (or season and episode) read from the file name.
- OpenSubtitles (opensubtitles.com): finding and saving subtitles for a video.

Each needs the person's own API key (and for OpenSubtitles optionally their account, for a larger
download allowance). Keys and passwords are sealed (secret_box) in data/media_online.json and never
shown again; the page only learns that one is set. Kids and guests can't turn them on, as they
can't use Kib's web search. What each service is sent is in docs/PRIVACY.md.
"""

from __future__ import annotations

import os
import threading
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, read_json

STATE_FILE = os.path.join(DATA_DIR, "media_online.json")
SERVICES = ("tmdb", "opensubtitles")
NO_OUTSIDE_ROLES = ("kid", "guest")
_lock = threading.Lock()


def _file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "media_online.json")


def _raw() -> dict[str, Any]:
    data = read_json(_file(), {})
    return data if isinstance(data, dict) else {}


def _person(data: dict[str, Any], username: str) -> dict[str, Any]:
    people = data.setdefault("people", {})
    return people.setdefault(username.lower(), {})


def public(username: str) -> dict[str, Any]:
    me = _raw().get("people", {}).get(username.lower(), {})
    tm, osub = me.get("tmdb", {}), me.get("opensubtitles", {})
    return {
        "tmdb": {"enabled": bool(tm.get("enabled")), "key_set": bool(tm.get("key"))},
        "opensubtitles": {
            "enabled": bool(osub.get("enabled")),
            "key_set": bool(osub.get("key")),
            "username": osub.get("username", ""),
            "password_set": bool(osub.get("password")),
        },
    }


def _seal(value: str) -> str:
    from backend.secret_box import seal

    return seal(value.strip()) if value.strip() else ""


def save(username: str, changes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Applies {"tmdb": {...}, "opensubtitles": {...}}: enabled, key, username, password.
    A key or password left out (None) stays as it was; "" clears it."""
    from backend.errors import SaidError

    with _lock:
        data = _raw()
        me = _person(data, username)
        for service in SERVICES:
            change = changes.get(service)
            if not change:
                continue
            cur = me.setdefault(service, {})
            for secret in ("key", "password"):
                if change.get(secret) is not None:
                    cur[secret] = _seal(str(change[secret]))
            if change.get("username") is not None:
                cur["username"] = str(change["username"]).strip()[:100]
            if change.get("enabled") is not None:
                if change["enabled"] and not cur.get("key"):
                    raise SaidError("Enter your API key before turning this on.", "media_online_key")
                cur["enabled"] = bool(change["enabled"])
        atomic_write_json(_file(), data)
    return public(username)


def _unseal(value: str) -> str:
    from backend.secret_box import SecretBoxError, unseal

    try:
        return unseal(value or "")
    except SecretBoxError:
        return ""


def credentials(username: str, service: str) -> dict[str, str] | None:
    """The service's key (and account) when the person turned it on, else None."""
    me = _raw().get("people", {}).get((username or "").lower(), {})
    cur = me.get(service, {})
    if not cur.get("enabled") or not cur.get("key"):
        return None
    key = _unseal(cur["key"])
    if not key:
        return None
    return {"key": key, "username": cur.get("username", ""), "password": _unseal(cur.get("password", ""))}
