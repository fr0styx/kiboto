"""
Finding and saving subtitles from OpenSubtitles (api.opensubtitles.com), for a person who turned
it on with their own API key and, optionally, their account (media_online.py), or with the
household's account an administrator set (video_online.py).

A search sends the video's OpenSubtitles hash (64 bits made from its size and its first and last
64 KB: it identifies the release, not the person; left out while the video's drive sleeps), the
words of its file name and the language asked for. A download sends the chosen subtitle's id. The
saved file is kept in Kiboto's data folder (data/cache/subtitles, by the video's path), never next
to the video, for everyone who may open it; files saved earlier into data/subtitles are still listed.
Searches use the person's own account (My account) or else the household's (video_online.py). OpenSubtitles allows at most 5 requests a second and a daily number of downloads:
requests are spaced, and a refusal for too many requests is passed on with its waiting time.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode, urlparse

from backend.fsutil import new_file, new_folders
from backend.logging_config import one_line

logger = logging.getLogger("kiboto.opensubtitles")

API = "https://api.opensubtitles.com/api/v1"
USER_AGENT = "Kiboto v2"
TIMEOUT = 15
MIN_GAP_S = 0.25  # at most 4 requests a second, under their limit of 5
MAX_SUB_BYTES = 4 * 1024 * 1024
_TOKEN_TTL_S = 12 * 3600

# (method, url, headers, body) -> (status, headers, body); replaced in tests
Http = Callable[[str, str, dict[str, str], bytes | None], tuple[int, dict[str, str], bytes]]
_gap_lock = threading.Lock()
_last_call = [0.0]
_tokens: dict[str, tuple[str, float]] = {}


class RateLimited(RuntimeError):
    def __init__(self, retry_after: int):
        super().__init__("OpenSubtitles asks to wait")
        self.retry_after = retry_after


class Refused(RuntimeError):
    def __init__(self, status: int, message: str = ""):
        super().__init__(message or f"OpenSubtitles answered {status}")
        self.status = status


def _http(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 (fixed https host / its download links)
            return r.status, dict(r.headers.items()), r.read(MAX_SUB_BYTES + 1)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()) if e.headers else {}, e.read(65536)


def movie_hash(path: str) -> str:
    """OpenSubtitles' hash: the size plus every 64-bit word of the first and last 64 KB, mod 2^64."""
    size = os.path.getsize(path)
    if size < 131072:
        raise ValueError("file too small for a hash")
    total = size
    with open(path, "rb") as f:
        for offset in (0, size - 65536):
            f.seek(offset)
            for (word,) in struct.iter_unpack("<Q", f.read(65536)):
                total = (total + word) & 0xFFFFFFFFFFFFFFFF
    return f"{total:016x}"


def _spaced() -> None:
    with _gap_lock:
        wait = _last_call[0] + MIN_GAP_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.monotonic()


def _call(method: str, path: str, creds: dict[str, str], http: Http, body: Any = None, token: str = "") -> Any:
    _spaced()
    headers = {"Api-Key": creds["key"], "User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    status, resp_headers, raw = http(method, f"{API}{path}", headers, data)
    if status == 429:
        retry = {k.lower(): v for k, v in resp_headers.items()}.get("retry-after", "10")
        raise RateLimited(int(retry) if str(retry).isdigit() else 10)
    if status >= 400:
        raise Refused(status)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise Refused(status, "unreadable answer") from e


def _token(creds: dict[str, str], http: Http) -> str:
    """A signed-in session for a person who gave their account (larger daily download allowance)."""
    if not creds.get("username") or not creds.get("password"):
        return ""
    # one session per key, account and password: a changed password or another key signs in again
    sealed = hashlib.sha256(creds["password"].encode("utf-8", "surrogateescape")).hexdigest()
    held = f"{creds.get('key', '')}|{creds['username']}|{sealed}"
    cached = _tokens.get(held)
    if cached and time.time() - cached[1] < _TOKEN_TTL_S:
        return cached[0]
    data = _call("POST", "/login", creds, http, {"username": creds["username"], "password": creds["password"]})
    token = str(data.get("token") or "")
    if token:
        _tokens[held] = (token, time.time())
    return token


def search(
    path: str, language: str, creds: dict[str, str], http: Http | None = None, use_hash: bool = True
) -> list[dict[str, Any]]:
    """use_hash=False searches by the name alone, so the file is not read (its drive sleeps)."""
    http = http or _http
    lang = re.sub(r"[^a-zA-Z,-]", "", language or "en")[:20].lower() or "en"
    params: dict[str, str] = {"languages": lang, "query": os.path.splitext(os.path.basename(path))[0][:200]}
    try:
        if use_hash:
            params["moviehash"] = movie_hash(path)
    except (OSError, ValueError):
        logger.debug("No hash for %s", one_line(os.path.basename(path)), exc_info=True)
    data = _call("GET", "/subtitles?" + urlencode(sorted(params.items())), creds, http)
    out = []
    for item in (data or {}).get("data") or []:
        attrs = item.get("attributes") or {}
        for f in attrs.get("files") or []:
            out.append(
                {
                    "file_id": f.get("file_id"),
                    "name": f.get("file_name") or attrs.get("release") or "",
                    "language": attrs.get("language") or lang,
                    "release": attrs.get("release") or "",
                    "hash_match": bool(attrs.get("moviehash_match")),
                    "downloads": attrs.get("download_count") or 0,
                    "hearing_impaired": bool(attrs.get("hearing_impaired")),
                    "forced": bool(attrs.get("foreign_parts_only")),
                }
            )
    out.sort(key=lambda r: (not r["hash_match"], -int(r["downloads"] or 0)))
    return out[:50]


def download(file_id: int, creds: dict[str, str], http: Http | None = None) -> tuple[bytes, dict[str, Any]]:
    """(subtitle bytes, {"remaining": downloads left today, ...})."""
    http = http or _http
    token = _token(creds, http)
    data = _call("POST", "/download", creds, http, {"file_id": int(file_id), "sub_format": "srt"}, token=token)
    link = str((data or {}).get("link") or "")
    host = urlparse(link).hostname or ""
    if not link.startswith("https://") or not (host == "opensubtitles.com" or host.endswith(".opensubtitles.com")):
        raise Refused(502, "unexpected download link")
    _spaced()
    status, _h, raw = http("GET", link, {"User-Agent": USER_AGENT}, None)
    if status != 200 or not raw or len(raw) > MAX_SUB_BYTES:
        raise Refused(status or 502, "download failed")
    return raw, {"remaining": data.get("remaining"), "reset_time": data.get("reset_time")}


def saved_dir(username: str, video: str) -> str:
    """Where a subtitle goes when the person can't write next to the video."""
    import hashlib

    from backend import config

    key = hashlib.sha256(video.encode("utf-8", "surrogateescape")).hexdigest()[:24]
    return os.path.join(config.DATA_DIR, "subtitles", username.lower(), key)


def shared_dir(video: str) -> str:
    """The household's subtitle cache for one video, keyed by its path (Videos P2): subtitles found
    online are kept here for everyone who may open the video, never next to the video."""
    import hashlib

    from backend import config

    key = hashlib.sha256(video.encode("utf-8", "surrogateescape")).hexdigest()[:24]
    return os.path.join(config.DATA_DIR, "cache", "subtitles", key)


def shared_for(video: str) -> list[str]:
    try:
        return sorted(n for n in os.listdir(shared_dir(video)) if n.lower().endswith(".srt"))
    except OSError:
        return []


def save_shared(video: str, data: bytes, language: str) -> str:
    """Keeps a downloaded subtitle in the video's cache folder; returns its name there."""
    return _keep(shared_dir(video), video, data, language)


def save_own(username: str, video: str, data: bytes, language: str) -> str:
    """Keeps a downloaded subtitle for this person alone; returns its name there."""
    return _keep(saved_dir(username, video), video, data, language)


def _keep(folder: str, video: str, data: bytes, language: str) -> str:
    new_folders(folder)
    name = target_name(video, language, lambda n: os.path.exists(os.path.join(folder, n)))
    tmp = os.path.join(folder, f".{name}.part")
    with open(tmp, "wb", opener=new_file) as f:
        f.write(data)
    os.replace(tmp, os.path.join(folder, name))
    return name


def saved_for(username: str, video: str) -> list[str]:
    folder = saved_dir(username, video)
    try:
        return sorted(n for n in os.listdir(folder) if n.lower().endswith(".srt"))
    except OSError:
        return []


def target_name(video: str, language: str, taken: Callable[[str], bool]) -> str:
    base = os.path.splitext(os.path.basename(video))[0]
    lang = re.sub(r"[^a-zA-Z-]", "", language or "")[:10].lower() or "und"
    name = f"{base}.{lang}.srt"
    n = 2
    while taken(name):
        name = f"{base}.{lang}.{n}.srt"
        n += 1
    return name
