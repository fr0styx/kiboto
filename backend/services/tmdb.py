"""
Posters, backdrops and plots from TMDb (api.themoviedb.org, image.tmdb.org) for videos with no
art of their own, only for a person who turned it on with their own API key (media_online.py).

What is sent: the title and year read from the file name (for an episode the show's title,
season and episode number) and the key. Never the path, the file or anything about the person,
and nothing for a video in a private folder.
Answers and pictures are kept in data/cache/tmdb, shared by everyone on the NAS (they say nothing
about who asked), so a film is looked up once.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("kiboto.tmdb")

API = "https://api.themoviedb.org/3"
IMAGES = "https://image.tmdb.org/t/p"
TIMEOUT = 10
MAX_IMAGE_BYTES = 8 * 1024 * 1024
NOT_FOUND_TTL_S = 7 * 86400

# (url, headers) -> (status, body bytes); replaced in tests
Http = Callable[[str, dict[str, str]], tuple[int, bytes]]
_inflight: set[str] = set()
_lock = threading.Lock()


def _http(url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "Kiboto", "Accept": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 (fixed https hosts only)
            return r.status, r.read(MAX_IMAGE_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, b""


def cache_dir() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "tmdb")


def query_for(path: str) -> dict[str, Any]:
    """What would be asked for this file: title and year, or show, season and episode."""
    from backend.services import media_sidecars
    from backend.services.file_activity import private_check

    if private_check()(path):  # nothing from a private folder is sent (FM-10)
        return {"kind": "movie", "title": "", "year": None}
    d = media_sidecars.details(path)
    if d.get("season") is not None and d.get("episode") is not None and d.get("show"):
        return {"kind": "tv", "title": d["show"], "season": d["season"], "episode": d["episode"]}
    return {"kind": "movie", "title": d.get("title") or "", "year": d.get("year")}


def _key(query: dict[str, Any]) -> str:
    raw = json.dumps(query, sort_keys=True).lower()
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def auth(key: str, params: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """A v4 read token goes in a header; a v3 key is a query parameter (the only way TMDb takes it)."""
    if key.startswith("eyJ"):
        return params, {"Authorization": f"Bearer {key}"}
    return {**params, "api_key": key}, {}


def _get(path: str, params: dict[str, Any], key: str, http: Http) -> dict[str, Any] | None:
    params, headers = auth(key, {k: v for k, v in params.items() if v not in (None, "")})
    status, body = http(f"{API}{path}?{urllib.parse.urlencode(params)}", headers)
    if status != 200:
        logger.info("TMDb answered %s for %s", status, path)
        return None
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _lookup(query: dict[str, Any], key: str, http: Http) -> dict[str, Any]:
    if query["kind"] == "tv":
        found = _get("/search/tv", {"query": query["title"]}, key, http)
        hits = (found or {}).get("results") or []
        if not hits:
            return {"found": False}
        show = hits[0]
        ep = _get(f"/tv/{int(show['id'])}/season/{int(query['season'])}/episode/{int(query['episode'])}", {}, key, http)
        return {
            "found": True,
            "title": (ep or {}).get("name") or show.get("name"),
            "show": show.get("name"),
            "year": int(str(show.get("first_air_date") or "0")[:4] or 0) or None,
            "plot": (ep or {}).get("overview") or show.get("overview") or "",
            "poster": show.get("poster_path"),
            "backdrop": (ep or {}).get("still_path") or show.get("backdrop_path"),
        }
    found = _get("/search/movie", {"query": query["title"], "year": query.get("year")}, key, http)
    hits = (found or {}).get("results") or []
    if not hits:
        return {"found": False}
    m = hits[0]
    return {
        "found": True,
        "title": m.get("title"),
        "year": int(str(m.get("release_date") or "0")[:4] or 0) or None,
        "plot": m.get("overview") or "",
        "poster": m.get("poster_path"),
        "backdrop": m.get("backdrop_path"),
    }


def _to_webp(body: bytes) -> bytes | None:
    if len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return body
    from PIL import Image, UnidentifiedImageError, features

    if not features.check("webp"):
        return None
    try:
        with Image.open(io.BytesIO(body)) as img:
            if img.mode not in ("RGB", "RGBA"):
                has_alpha = "A" in img.mode or img.info.get("transparency") is not None
                img = img.convert("RGBA" if has_alpha else "RGB")
            buf = io.BytesIO()
            img.save(buf, format="WEBP", quality=80, method=4)
            return buf.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, KeyError):
        return None


def _image(rel: str | None, size: str, http: Http) -> str | None:
    if not rel or not str(rel).startswith("/") or ".." in rel:
        return None
    stem = hashlib.sha256(f"{size}{rel}".encode()).hexdigest()[:32]
    img_dir = os.path.join(cache_dir(), "img")
    for ext in (".webp", ".jpg"):
        existing = os.path.join(img_dir, stem + ext)
        if os.path.exists(existing):
            return existing
    status, body = http(f"{IMAGES}/{size}{rel}", {})
    if status != 200 or not body or len(body) > MAX_IMAGE_BYTES:
        return None
    webp = _to_webp(body)
    if webp and len(webp) <= MAX_IMAGE_BYTES:
        target, payload = os.path.join(img_dir, stem + ".webp"), webp
    else:
        target, payload = os.path.join(img_dir, stem + ".jpg"), body
    os.makedirs(img_dir, exist_ok=True)
    tmp = f"{target}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        f.write(payload)
    os.replace(tmp, target)
    return target


def _cached(query: dict[str, Any]) -> dict[str, Any] | None:
    import time

    try:
        with open(os.path.join(cache_dir(), _key(query) + ".json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not data.get("found") and time.time() - data.get("at", 0) > NOT_FOUND_TTL_S:
        return None  # not found a week ago: ask again
    return data


def lookup(path: str, username: str, http: Http | None = None) -> dict[str, Any] | None:
    """The TMDb details for the video (from the cache, else asked now); None when TMDb is off for
    this person or the file name gives nothing to look up."""
    import time

    from backend.services import media_online

    http = http or _http
    creds = media_online.credentials(username, "tmdb")
    query = query_for(path)
    if creds is None or not query.get("title"):
        return None
    hit = _cached(query)
    if hit is not None:
        return hit
    k = _key(query)
    with _lock:
        if k in _inflight:
            return None
        _inflight.add(k)
    try:
        data = _lookup(query, creds["key"], http)
        if data.get("found"):
            data["poster_file"] = _image(data.get("poster"), "w500", http)
            data["backdrop_file"] = _image(data.get("backdrop"), "w1280", http)
        data["at"] = time.time()
        from backend.fsutil import atomic_write_json

        os.makedirs(cache_dir(), exist_ok=True)
        atomic_write_json(os.path.join(cache_dir(), k + ".json"), data)
        return data
    except (OSError, ValueError, KeyError, TypeError) as e:
        logger.info("TMDb lookup failed: %s", e)
        return None
    finally:
        with _lock:
            _inflight.discard(k)


def lookup_later(path: str, username: str) -> bool:
    """Starts a lookup in the background (the player shows local details meanwhile)."""
    from backend.services import media_online

    query = query_for(path)
    if media_online.credentials(username, "tmdb") is None or not query.get("title") or _cached(query) is not None:
        return False
    threading.Thread(target=lookup, args=(path, username), name="tmdb", daemon=True).start()
    return True


def cached_details(path: str, username: str) -> dict[str, Any] | None:
    """What a lookup already found for this file, for a person with TMDb on; never asks now."""
    from backend.services import media_online

    if media_online.credentials(username, "tmdb") is None:
        return None
    hit = _cached(query_for(path))
    return hit if hit and hit.get("found") else None


def cached_image(path: str, kind: str, username: str) -> str | None:
    hit = cached_details(path, username)
    if not hit:
        return None
    found = hit.get("poster_file" if kind == "poster" else "backdrop_file")
    return found if found and os.path.exists(found) else None
