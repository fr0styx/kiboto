"""The household's online services for Videos (Videos P2), set by an administrator in the Videos
Library and off until then:

- TMDb (themoviedb.org): one household key. With it, Kiboto fetches posters, plots, genres and
  age ratings for the films and shows in Kib's index in the background (on by default once a key
  is set, with a switch to stop it); video_meta.py does that. TVmaze (no key) can add episode
  names for TV shows, behind a switch of its own that is off.
- OpenSubtitles: one household account (an API key, optionally a user name and password for a
  larger daily allowance). People who turned on their own account in My account keep using it.

The key and the password are sealed (secret_box) in data/videos_online.json, which a key rotation
seals again with the others (key_rotation reseals every data/*.json), and are never given back to
the browser: the page only learns that one is set. They are never logged.
"""

from __future__ import annotations

import os
import time
from typing import Any

from backend.fsutil import atomic_write_json, locked_json, read_json, read_json_cached

COUNTRY_DEFAULT = "US"


def _file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "videos_online.json")


def _raw() -> dict[str, Any]:
    data = read_json_cached(_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def _unseal(value: str) -> str:
    from backend.secret_box import SecretBoxError, unseal

    try:
        return unseal(value) if value else ""
    except SecretBoxError:
        return ""


def _seal(value: str) -> str:
    from backend.secret_box import seal

    return seal(value) if value else ""


def public() -> dict[str, Any]:
    """What the settings page may see: switches, the user name and whether each secret is set."""
    data = _raw()
    tm, osub = data.get("tmdb") or {}, data.get("opensubtitles") or {}
    return {
        "tmdb": {
            "key_set": bool(tm.get("key")),
            "fetch": tm.get("fetch", True) is not False,
            "tvmaze": bool(tm.get("tvmaze")),
            "country": str(tm.get("country") or COUNTRY_DEFAULT),
            "set_at": tm.get("set_at"),
        },
        "opensubtitles": {
            "key_set": bool(osub.get("key")),
            "username": str(osub.get("username") or ""),
            "password_set": bool(osub.get("password")),
        },
    }


def save(changes: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """Applies {"tmdb": {key, fetch, tvmaze, country}, "opensubtitles": {key, username, password}}.
    A secret left out (None) stays; "" removes it. Returns what changed, by service, for the
    security log: "key_set", "key_removed", "account_set", "account_removed", "switches"."""
    done: dict[str, list[str]] = {}
    with locked_json(_file()):
        data = read_json(_file(), {}) or {}
        if not isinstance(data, dict):
            data = {}
        tm = data.setdefault("tmdb", {})
        change = changes.get("tmdb") or {}
        if change.get("key") is not None:
            key = str(change["key"]).strip()
            tm["key"] = _seal(key)
            tm["set_at"] = time.time() if key else None
            done.setdefault("tmdb", []).append("key_set" if key else "key_removed")
        for switch in ("fetch", "tvmaze"):
            if change.get(switch) is not None:
                tm[switch] = bool(change[switch])
                done.setdefault("tmdb", []).append("switches")
        if change.get("country"):
            tm["country"] = str(change["country"]).upper()[:2]
            done.setdefault("tmdb", []).append("switches")
        osub = data.setdefault("opensubtitles", {})
        change = changes.get("opensubtitles") or {}
        if change.get("key") is not None:
            key = str(change["key"]).strip()
            osub["key"] = _seal(key)
            done.setdefault("opensubtitles", []).append("key_set" if key else "key_removed")
            if not key:  # removing the key forgets the whole account
                osub["username"], osub["password"] = "", ""
        if change.get("username") is not None:
            osub["username"] = str(change["username"]).strip()[:100]
            done.setdefault("opensubtitles", []).append("account_set" if osub["username"] else "account_removed")
        if change.get("password") is not None:
            osub["password"] = _seal(str(change["password"]))
            done.setdefault("opensubtitles", []).append("account_set" if change["password"] else "account_removed")
        atomic_write_json(_file(), data)
    return {k: sorted(set(v)) for k, v in done.items()}


def tmdb_key() -> str:
    """The household's TMDb key ("" while none is set)."""
    return _unseal(str((_raw().get("tmdb") or {}).get("key") or ""))


def fetch_on() -> bool:
    """Whether details are fetched in the background: a key is set and the switch is not off."""
    tm = _raw().get("tmdb") or {}
    return bool(tm.get("key")) and tm.get("fetch", True) is not False


def tvmaze_on() -> bool:
    """Whether TVmaze show and episode details are on (works with or without a TMDb key)."""
    tm = _raw().get("tmdb") or {}
    return bool(tm.get("tvmaze")) and tm.get("fetch", True) is not False


def any_fetch_on() -> bool:
    """Whether any online metadata source (TMDb with a key, or keyless TVmaze) is enabled."""
    return fetch_on() or tvmaze_on()


def country() -> str:
    """Whose age ratings the cards show (an administrator's choice; the United States by default)."""
    return str((_raw().get("tmdb") or {}).get("country") or COUNTRY_DEFAULT)


def opensubtitles_creds() -> dict[str, str] | None:
    """The household's OpenSubtitles account, or None while no key is set."""
    osub = _raw().get("opensubtitles") or {}
    key = _unseal(str(osub.get("key") or ""))
    if not key:
        return None
    return {
        "key": key,
        "username": str(osub.get("username") or ""),
        "password": _unseal(str(osub.get("password") or "")),
    }


def subtitle_creds(username: str) -> dict[str, str] | None:
    """The OpenSubtitles account a person's search uses: their own when they turned it on in My
    account, else the household's (None when neither is set)."""
    from backend.services import media_online

    return (username and media_online.credentials(username, "opensubtitles")) or opensubtitles_creds()
