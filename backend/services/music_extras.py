"""Kiboto's own music server, music-8: online extras for a person's players, off until they turn them on.

Who: each person turns "Online extras" on for themselves (Settings › Apps › Music; music_phones.extras_on).
Never a kid, a guest or a helper: the switch is not offered to them and the server refuses it.

Where from, and nothing else (no keys, no accounts):
- MusicBrainz (musicbrainz.org): an artist's and an album's MusicBrainz entry, for a short biography and
  album notes. Its rule of one request a second is kept by one gate for the whole process.
- Cover Art Archive (coverartarchive.org, which hands the picture over from archive.org): an album's
  front cover, for an album with no picture of its own.
- LRCLIB (lrclib.net): a song's lyrics, timed when it has them.

What is sent: artist, album and song names, or a MusicBrainz id read from the song's own tags; never a
path, a file, a length, the person or anything about the household. The User-Agent names Kiboto and its
project page only, as MusicBrainz asks. Nothing is asked about a song, album or artist that is only in
someone's own private Music folder.

Answers are kept on disk (data/cache/music-extras, shared by everyone: they say nothing about who asked),
a found answer for 90 days, "nothing there" for 14, so each item is asked about once (an album's cover
uses the album's kept answer, never the same MusicBrainz question again; nor for a while after that
question failed, whichever of the two asked it). When MusicBrainz answers 503 or
429 (its rate limit) nothing more is sent to it for the time it asks (Retry-After, at most an hour).
The journal names the service and a short id of each request, never the names asked about. One worker thread
asks, one item at a time; a player waits a few seconds for an answer and gets one at its next look when
the worker is slower. The kept answers go when the server is turned off.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import os
import queue
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

import httpx

from backend import __version__, config
from backend.config import logger

MUSICBRAINZ = "https://musicbrainz.org/ws/2"
COVER_ART = "https://coverartarchive.org"
LRCLIB = "https://lrclib.net/api"
ART_HOSTS = ("coverartarchive.org", "archive.org")  # the Cover Art Archive answers from archive.org
USER_AGENT = f"Kiboto/{__version__} ( https://github.com/fr0styx/kiboto )"
TIMEOUT_S = 10.0
GAP_S = 1.1  # MusicBrainz: at most one request a second (with a margin: it counts by its own clock)
SLOW_DOWN_S = 30.0  # MusicBrainz said 503 or 429 without a Retry-After: nothing more to it for this long
SLOW_DOWN_MAX_S = 3600.0
WAIT_IN_GATE_S = 5.0  # a shorter wait it asked for is waited out; a longer one fails the item (asked again later)
FOUND_TTL_S = 90 * 86400
NONE_TTL_S = 14 * 86400
FAILED_S = 600.0  # a service that did not answer is not asked about that item again for this long
WAIT_S = 4.0  # a player waits this long for an answer not kept yet
MAX_WAITING = 200
MAX_ANSWER = 2 * 1024 * 1024
MAX_PICTURE = 6 * 1024 * 1024
ART_SIDE = 600
MAX_LYRICS = 200_000
MIN_SCORE = 90
CACHE_DIR = ""  # tests point it at their own folder; else data/cache/music-extras
CACHE_CAP = 300 * 1024 * 1024
TRIM_EVERY = 50
# tests put an httpx.MockTransport here (tests/conftest.py refuses every request unless a test sets one)
TRANSPORT: httpx.BaseTransport | None = None

_GATE = threading.Lock()
_LAST = {"at": 0.0, "written": 0}
_UNTIL = {"at": 0.0}  # MusicBrainz asked to wait until then (monotonic)
HOSTS = ("musicbrainz.org", "coverartarchive.org", "archive.org", "lrclib.net")
_LOCK = threading.Lock()
_JOBS: dict[str, _Job] = {}
_FAILED: dict[str, float] = {}
_QUEUE: queue.Queue[str] = queue.Queue()
_WORKER: dict[str, threading.Thread | None] = {"thread": None}
NOT_ANSWERED = (httpx.HTTPError, OSError, ValueError, LookupError)  # not kept: asked again later
_LUCENE = re.compile(r'([+\-!(){}\[\]^"~*?:\\/&|])')
_LRC_LINE = re.compile(r"^\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\](.*)$")


class _Job:
    __slots__ = ("ask", "done", "result")

    def __init__(self, ask: Callable[[], Any]):
        self.ask, self.done, self.result = ask, threading.Event(), None


def cache_dir() -> str:
    return CACHE_DIR or os.path.join(config.DATA_DIR, "cache", "music-extras")


def drop_cache() -> None:
    """The server was turned off: the kept answers and covers go."""
    import shutil

    shutil.rmtree(cache_dir(), ignore_errors=True)
    with _LOCK:
        _FAILED.clear()


def forget() -> None:
    """Tests: nothing waiting, nothing failed."""
    with _LOCK:
        _JOBS.clear()
        _FAILED.clear()


def _fold(text: Any) -> str:
    from backend.services.subsonic_view import fold

    return " ".join(fold(str(text or "")).split())


def key_of(kind: str, *words: str) -> str:
    raw = "\0".join([kind, *(_fold(w) for w in words)])
    return kind + "-" + hashlib.blake2b(raw.encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()


# --- kept answers ---------------------------------------------------------------------------------


def _kept(key: str) -> dict[str, Any] | None:
    """{"found": bool, "data": ...} when kept and still fresh, else None."""
    path = os.path.join(cache_dir(), key + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    ttl = FOUND_TTL_S if rec.get("found") else NONE_TTL_S
    if time.time() - float(rec.get("at") or 0) > ttl:
        return None
    return rec


def _write(name: str, data: bytes) -> None:
    folder = cache_dir()
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        part = os.path.join(folder, f".{name}.{threading.get_ident()}.part")
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, os.path.join(folder, name))
    except OSError:
        logger.debug("[Music] an online extra was not kept", exc_info=True)
        return
    _LAST["written"] += 1
    if _LAST["written"] % TRIM_EVERY == 0:
        trim()


def _keep(key: str, data: Any) -> None:
    rec = {"at": time.time(), "found": data is not None, "data": data}
    _write(key + ".json", json.dumps(rec, ensure_ascii=False).encode("utf-8"))


def trim(cap: int | None = None) -> int:
    """Drops the oldest kept answers until the folder is under 90% of its cap; how many went."""
    cap = CACHE_CAP if cap is None else cap
    try:
        with os.scandir(cache_dir()) as it:
            files = [(e.stat().st_mtime, e.stat().st_size, e.path) for e in it if e.is_file(follow_symlinks=False)]
    except OSError:
        return 0
    total, gone = sum(size for _, size, _ in files), 0
    for _at, size, path in sorted(files):
        if total <= cap * 0.9:
            break
        with contextlib.suppress(OSError):  # gone already: nothing to drop
            os.remove(path)
            total -= size
            gone += 1
    return gone


# --- asking, one at a time ------------------------------------------------------------------------


def _failed_lately(key: str) -> bool:
    failed = _FAILED.get(key)
    return failed is not None and time.monotonic() - failed < FAILED_S


def _work() -> None:
    while True:
        try:
            key = _QUEUE.get(timeout=60)
        except queue.Empty:
            with _LOCK:
                if _QUEUE.empty():
                    _WORKER["thread"] = None
                    return
            continue
        with _LOCK:
            job = _JOBS.get(key)
        if job is None:
            continue
        try:
            job.result = job.ask()
            _keep(key, job.result)
        except NOT_ANSWERED as e:
            logger.info("[Music] an online extra could not be fetched: %s", type(e).__name__)
            with _LOCK:
                _FAILED[key] = time.monotonic()
        finally:
            job.done.set()
            with _LOCK:
                _JOBS.pop(key, None)


def ask(key: str, fetch: Callable[[], Any], wait: float = WAIT_S) -> Any:
    """The answer kept for key, else fetch's (None for "nothing there"), asked by the worker; None when it
    takes longer than wait (the next look finds it kept)."""
    rec = _kept(key)
    if rec is not None:
        return rec.get("data") if rec.get("found") else None
    with _LOCK:
        if _failed_lately(key):
            return None
        job = _JOBS.get(key)
        if job is None:
            if len(_JOBS) >= MAX_WAITING:
                return None
            job = _JOBS[key] = _Job(fetch)
            _QUEUE.put(key)
            if _WORKER["thread"] is None:
                _WORKER["thread"] = threading.Thread(target=_work, name="music-extras", daemon=True)
                _WORKER["thread"].start()
    if wait > 0 and job.done.wait(wait):
        return job.result
    return None


# --- the services ---------------------------------------------------------------------------------


def _ours(host: str) -> bool:
    host = (host or "").lower()
    return any(host == h or host.endswith("." + h) for h in HOSTS)


class _NoNames(logging.Filter):
    """httpx's own line about a request names its whole address, with artist, album and song names in it: left out
    for these services (_said writes the service and a short id instead)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        return not any(isinstance(a, httpx.URL) and _ours(a.host) for a in args)


_NO_NAMES = _NoNames()
logging.getLogger("httpx").addFilter(_NO_NAMES)


def _said(url: str, status: int) -> None:
    """The journal's line for a request: the service and a short id of the request, never what was asked."""
    host = urllib.parse.urlsplit(url).hostname or ""
    short = hashlib.blake2b(url.encode("utf-8", "replace"), digest_size=4).hexdigest()
    logger.info("[Music] online extras: %s answered %s (request %s)", host, status, short)


def _client() -> httpx.Client:
    return httpx.Client(
        transport=TRANSPORT, timeout=TIMEOUT_S, follow_redirects=False, headers={"User-Agent": USER_AGENT}
    )


def _gate() -> None:
    """MusicBrainz's rule: one request a second from this machine."""
    with _GATE:
        told = _UNTIL["at"] - time.monotonic()
        if told > WAIT_IN_GATE_S:
            raise ValueError("MusicBrainz asked to wait")
        left = max(GAP_S - (time.monotonic() - _LAST["at"]), told)
        if left > 0:
            time.sleep(left)
        _LAST["at"] = time.monotonic()


def _slow_down(r: httpx.Response) -> None:
    """MusicBrainz's 503 or 429: no request to it until the time it asked for (Retry-After in seconds)."""
    try:
        wait = float(r.headers.get("retry-after") or SLOW_DOWN_S)
    except ValueError:
        wait = SLOW_DOWN_S
    with _GATE:
        _UNTIL["at"] = max(_UNTIL["at"], time.monotonic() + min(max(wait, GAP_S), SLOW_DOWN_MAX_S))


def _json(url: str, params: dict[str, str], gate: bool) -> Any:
    """A JSON answer, or None for "not found"; raises for anything else (not kept, asked again later)."""
    if gate:
        _gate()
    with _client() as client:
        r = client.get(url, params=params, headers={"Accept": "application/json"})
    _said(str(r.request.url), r.status_code)
    if gate and r.status_code in (429, 503):
        _slow_down(r)
    if r.status_code == 404:
        return None
    if r.status_code != 200 or len(r.content) > MAX_ANSWER:
        raise ValueError(f"answered {r.status_code}")
    return r.json()


def _quoted(text: str) -> str:
    return '"' + _LUCENE.sub(r"\\\1", str(text)) + '"'


def _best(found: list[Any], name: str, field: str = "name") -> dict[str, Any] | None:
    """The first match MusicBrainz is sure of whose name is the one asked for."""
    want = _fold(name)
    for item in found:
        if isinstance(item, dict) and int(item.get("score") or 0) >= MIN_SCORE and _fold(item.get(field)) == want:
            return item
    return None


def _span(life: Any) -> str:
    life = life if isinstance(life, dict) else {}
    begin, end = str(life.get("begin") or "")[:4], str(life.get("end") or "")[:4]
    if begin and end:
        return f"{begin} – {end}"
    return f"since {begin}" if begin and not life.get("ended") else begin


def _first_up(text: str) -> str:
    return text[:1].upper() + text[1:]


def _genres(item: dict[str, Any]) -> str:
    found = [g for g in item.get("genres") or [] if isinstance(g, dict) and g.get("name")]
    found.sort(key=lambda g: -int(g.get("count") or 0))
    return ", ".join(str(g["name"]) for g in found[:3])


def _artist_text(a: dict[str, Any]) -> str:
    """A short biography from what MusicBrainz knows: kind, place, years, genres."""
    kind, area = str(a.get("type") or ""), str((a.get("area") or {}).get("name") or "")
    first = f"{kind} from {area}" if kind and area else kind or (f"From {area}" if area else "")
    span = _span(a.get("life-span"))
    parts = [", ".join(p for p in (first, span) if p)]
    if a.get("disambiguation"):
        parts.append(_first_up(str(a["disambiguation"])[:200]))
    genres = _genres(a)
    if genres:
        parts.append(f"Genres: {genres}")
    return ". ".join(p for p in parts if p) + ("." if any(parts) else "")


def _fetch_artist(name: str, mbid: str) -> dict[str, Any] | None:
    if mbid:
        found = _json(f"{MUSICBRAINZ}/artist/{urllib.parse.quote(mbid)}", {"fmt": "json", "inc": "genres"}, True)
    else:
        listed = _json(
            f"{MUSICBRAINZ}/artist/", {"query": f"artist:{_quoted(name)}", "fmt": "json", "limit": "5"}, True
        )
        best = _best((listed or {}).get("artists") or [], name)
        found = (
            _json(f"{MUSICBRAINZ}/artist/{urllib.parse.quote(best['id'])}", {"fmt": "json", "inc": "genres"}, True)
            if best and best.get("id")
            else None
        )
    if not isinstance(found, dict) or not found.get("id"):
        return None
    return {"mbid": str(found["id"]), "bio": _artist_text(found)}


def artist_info(name: str, mbid: str = "", wait: float = WAIT_S) -> dict[str, Any] | None:
    """{"mbid", "bio"} for an artist, from MusicBrainz (by the id in the tags, else by name), or None."""
    if not (name or mbid) or name.startswith("["):  # [Unknown Artist]
        return None
    return ask(key_of("artist", mbid or name), lambda: _fetch_artist(name, mbid), wait)


def _album_text(rg: dict[str, Any]) -> str:
    kind, date = str(rg.get("primary-type") or "Album"), str(rg.get("first-release-date") or "")
    parts = [f"{kind}, first released {date}" if date else kind]
    if rg.get("disambiguation"):
        parts.append(_first_up(str(rg["disambiguation"])[:200]))
    genres = _genres(rg)
    if genres:
        parts.append(f"Genres: {genres}")
    return ". ".join(parts) + "."


def _fetch_album(artist: str, album: str, mbid: str) -> dict[str, Any] | None:
    """The album's release group (MusicBrainz): by the release id in the tags, else by names."""
    rg: Any = None
    if mbid:
        rel = _json(f"{MUSICBRAINZ}/release/{urllib.parse.quote(mbid)}", {"fmt": "json", "inc": "release-groups"}, True)
        rg = (rel or {}).get("release-group") if isinstance(rel, dict) else None
    if not isinstance(rg, dict):
        query = f"releasegroup:{_quoted(album)}" + (f" AND artist:{_quoted(artist)}" if artist else "")
        listed = _json(f"{MUSICBRAINZ}/release-group/", {"query": query, "fmt": "json", "limit": "5"}, True)
        rg = _best((listed or {}).get("release-groups") or [], album, "title")
    if not isinstance(rg, dict) or not rg.get("id"):
        return None
    return {"mbid": str(rg["id"]), "release": mbid, "notes": _album_text(rg)}


def _album_key(artist: str, album: str, mbid: str) -> str:
    return key_of("album", mbid or f"{artist}\0{album}")


def _album_kept(artist: str, album: str, mbid: str) -> dict[str, Any] | None:
    """The album's answer as album_info keeps it (asked and kept now when it is not kept yet): the cover never asks
    MusicBrainz the same question again, "nothing there" included. Raises when the album's question failed just now
    or lately, and remembers a failure under the album's own key: album_info doesn't ask it again either."""
    key = _album_key(artist, album, mbid)
    rec = _kept(key)
    if rec is not None:
        return rec.get("data") if rec.get("found") else None
    if _failed_lately(key):
        raise ValueError("the album's question failed a short while ago")
    try:
        found = _fetch_album(artist, album, mbid)
    except NOT_ANSWERED:
        with _LOCK:
            _FAILED[key] = time.monotonic()
        raise
    _keep(key, found)
    return found


def album_info(artist: str, album: str, mbid: str = "", wait: float = WAIT_S) -> dict[str, Any] | None:
    """{"mbid" (the release group), "release", "notes"} for an album, or None."""
    if not (album or mbid) or album.startswith("["):  # [Unknown Album]
        return None
    return ask(_album_key(artist, album, mbid), lambda: _fetch_album(artist, album, mbid), wait)


def _picture(url: str) -> bytes | None:
    """The Cover Art Archive's picture, following its redirect to archive.org only, made a JPEG of at most
    ART_SIDE pixels on the long side (any other content is refused)."""
    with _client() as client:
        for _hop in range(5):
            parts = urllib.parse.urlsplit(url)
            host = (parts.hostname or "").lower()
            if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in ART_HOSTS):
                raise ValueError("a picture outside the Cover Art Archive")
            r = client.get(url)
            _said(url, r.status_code)
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url = urllib.parse.urljoin(url, r.headers["location"])
                continue
            if r.status_code == 404:
                return None
            if r.status_code != 200 or len(r.content) > MAX_PICTURE:
                raise ValueError(f"answered {r.status_code}")
            return _jpeg(r.content)
    raise ValueError("too many redirects")


def _jpeg(data: bytes) -> bytes | None:
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in ("JPEG", "PNG"):
                return None
            img.thumbnail((ART_SIDE, ART_SIDE))
            out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=88)
            return out.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return None


def _fetch_art(artist: str, album: str, mbid: str) -> str | None:
    """The kept file name of the album's front cover, or None."""
    data = _picture(f"{COVER_ART}/release/{urllib.parse.quote(mbid)}/front-500") if mbid else None
    if data is None:  # no picture for that release (or no id in the tags): the album's release group
        group = (_album_kept(artist, album, mbid) or {}).get("mbid")
        data = _picture(f"{COVER_ART}/release-group/{urllib.parse.quote(group)}/front-500") if group else None
    if not data:
        return None
    name = hashlib.blake2b(data, digest_size=12).hexdigest() + ".jpg"
    _write(name, data)
    return name


def album_art(artist: str, album: str, mbid: str = "", wait: float = WAIT_S) -> bytes | None:
    """The album's front cover from the Cover Art Archive (a JPEG), or None."""
    if not (album or mbid) or album.startswith("["):
        return None
    name = ask(key_of("art", mbid or f"{artist}\0{album}"), lambda: _fetch_art(artist, album, mbid), wait)
    if not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{24}\.jpg", name):
        return None
    try:
        with open(os.path.join(cache_dir(), name), "rb") as f:
            return f.read(MAX_PICTURE)
    except OSError:
        return None


def timed(text: str) -> list[tuple[int, str]]:
    """LRC lines ("[01:02.50] words") as (milliseconds, words), in order; lines without a time are left out."""
    out: list[tuple[int, str]] = []
    for raw in str(text or "").splitlines():
        m = _LRC_LINE.match(raw.strip())
        if m:
            minutes, seconds = int(m.group(1)), float(m.group(2).replace(":", "."))
            out.append((int(round((minutes * 60 + seconds) * 1000)), m.group(3).strip()))
    return sorted(out, key=lambda x: x[0])


def _pick_lyrics(found: Any, artist: str, title: str, duration: float) -> dict[str, Any] | None:
    """The best of LRCLIB's answers for this song: same title and artist, length within 3 s here (the
    length is compared on the NAS, never sent), timed lyrics before plain ones."""
    rows = [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []
    rows = [r for r in rows if _fold(r.get("trackName")) == _fold(title)]
    if artist:
        rows = [
            r
            for r in rows
            if _fold(artist) in _fold(r.get("artistName")) or _fold(r.get("artistName")) in _fold(artist)
        ]
    if duration:
        near = [r for r in rows if abs(float(r.get("duration") or 0) - duration) <= 3]
        rows = near or [r for r in rows if not r.get("duration")]
    rows.sort(key=lambda r: (not r.get("syncedLyrics"), not r.get("plainLyrics")))
    if not rows:
        return None
    r = rows[0]
    if r.get("instrumental"):
        return {"plain": "", "synced": [], "instrumental": True}
    plain, synced = str(r.get("plainLyrics") or "")[:MAX_LYRICS], timed(str(r.get("syncedLyrics") or "")[:MAX_LYRICS])
    if not plain and not synced:
        return None
    return {"plain": plain or "\n".join(w for _ms, w in synced), "synced": synced, "instrumental": False}


def _fetch_lyrics(artist: str, title: str, album: str, duration: float) -> dict[str, Any] | None:
    params = {"track_name": title, "artist_name": artist}
    if album and not album.startswith("["):
        got = _pick_lyrics(_json(f"{LRCLIB}/search", {**params, "album_name": album}, False), artist, title, duration)
        if got is not None:
            return got
    return _pick_lyrics(_json(f"{LRCLIB}/search", params, False), artist, title, duration)


def lyrics(
    artist: str, title: str, album: str = "", duration: float = 0.0, wait: float = WAIT_S
) -> dict[str, Any] | None:
    """{"plain", "synced": [(ms, words)], "instrumental"} for a song, from LRCLIB, or None."""
    if not title or not artist or artist.startswith("["):
        return None
    key = key_of("lyrics", artist, title, album, str(int(duration // 5)))
    got = ask(key, lambda: _fetch_lyrics(artist, title, album, duration), wait)
    if isinstance(got, dict):
        got["synced"] = [(int(ms), str(w)) for ms, w in got.get("synced") or []]
    return got
