"""Online details for Videos (Videos P2): posters, backdrops, plots, genres and age ratings from
TMDb with the household key (video_online.py), and optionally episode names from TVmaze.

Fetched in the background, a few titles at a time, for the films and shows in Kib's index, and
only from what the index already knows: the title and year video_names guessed from the file and
folder names (for an episode, its show's name). Nothing here opens a video, lists a folder or
touches a drive with videos on it, so no sleeping drive wakes. Nothing is written next to the
videos either (no .nfo, no pictures): answers live in a small SQLite file and the pictures in a
folder beside it, in Kiboto's own data folder (data/cache/videos_online), with a size cap; the
oldest pictures go first when it is reached.

What is sent: the title and year (or the show's name) and the key, to api.themoviedb.org; the
picture's name to image.tmdb.org; the show's name to api.tvmaze.com. Never a path or anything about
a person, and nothing from a person's private folder. Only those three hosts are ever asked (every address is built here from fixed host names,
and a redirect elsewhere is refused). TMDb's and TVmaze's limits are kept by spacing requests; an
answer of "too many requests" pauses fetching for as long as the service asks.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("kiboto.video_meta")

HOSTS = {
    "tmdb": "api.themoviedb.org",
    "img": "image.tmdb.org",
    "tvmaze": "api.tvmaze.com",
    "tvmaze_img": "static.tvmaze.com",
}
GAP_S = {"tmdb": 0.25, "img": 0.1, "tvmaze": 0.6, "tvmaze_img": 0.1}  # TMDb ~40/s, TVmaze 20/10s
TIMEOUT = 15
MAX_JSON = 2 * 1024 * 1024
MAX_IMAGE = 3 * 1024 * 1024
POSTER_SIZE, BACKDROP_SIZE = "w342", "w780"
RUN_MAX = 200  # titles asked in one run
INTERVAL_S = 6 * 3600
START_DELAY_S = 120
NOT_FOUND_AGAIN_S = 7 * 86400
REFRESH_S = 60 * 86400
SEASONS_MAX = 12  # a show's seasons asked for their episodes' air dates and summaries (its newest in the index)
EP_PLOT_MAX = 1200
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
GONE_S = 30 * 86400  # a title no longer in the index is forgotten after this long
CACHE_CAP = 256 * 1024 * 1024
_IMG_PATH = re.compile(r"^/[A-Za-z0-9_-]{1,80}\.(?:jpg|jpeg|png)$")
_TVMAZE_IMG_PATH = re.compile(r"^/uploads/images/(?:medium|original)_portrait/\d{1,6}/\d{1,12}\.(?:jpg|jpeg|png)$")
_HTML_TAG = re.compile(r"<[^>]+>")
_ID = re.compile(r"^[0-9a-f]{16}$")

# (url, headers) -> (status, response headers, body); replaced in tests
Http = Callable[[str, dict[str, str]], tuple[int, dict[str, str], bytes]]


class RateLimited(RuntimeError):
    def __init__(self, retry_after: int):
        super().__init__("asked to wait")
        self.retry_after = retry_after


class KeyRefused(RuntimeError):
    pass


class Unreachable(RuntimeError):
    pass


_lock = threading.Lock()
_gap_lock = threading.Lock()
_last: dict[str, float] = {}
_wake = threading.Event()
_mem: dict[str, Any] = {"stamp": None, "checked": 0.0, "rows": {}, "by_id": {}}
_state: dict[str, Any] = {"running": False, "last_run": None, "error": "", "backoff_until": 0.0, "done": 0}
_priority: list[str] = []


# --- fixed hosts only ---------------------------------------------------------------------------


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 (urllib's hook)
        raise urllib.error.HTTPError(newurl, code, "redirects are not followed", headers, fp)


def _http(url: str, headers: dict[str, str]) -> tuple[int, dict[str, str], bytes]:
    opener = urllib.request.build_opener(_NoRedirects)
    req = urllib.request.Request(url, headers={"User-Agent": "Kiboto", **headers})
    try:
        with opener.open(req, timeout=TIMEOUT) as r:  # noqa: S310 (https to HOSTS only, built in _url)
            return r.status, dict(r.headers.items()), r.read(MAX_IMAGE + 1)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()) if e.headers else {}, b""
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Unreachable(str(e)) from e


def _url(host: str, path: str, params: dict[str, Any] | None = None) -> str:
    """An address on one of the fixed hosts; the path is quoted, so nothing else picks the host."""
    query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")})
    return f"https://{HOSTS[host]}{urllib.parse.quote(path, safe='/')}" + (f"?{query}" if query else "")


def _spaced(host: str) -> None:
    with _gap_lock:
        wait = _last.get(host, 0.0) + GAP_S.get(host, 0.25) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[host] = time.monotonic()


def _ask(host: str, path: str, params: dict[str, Any] | None, headers: dict[str, str], http: Http) -> bytes | None:
    """The body of a 200 answer, None for 404; raises on too many requests, a refused key or no network."""
    _spaced(host)
    status, resp, body = http(_url(host, path, params), headers)
    if status == 429:
        retry = {k.lower(): v for k, v in resp.items()}.get("retry-after", "")
        raise RateLimited(min(3600, max(10, int(retry)))) if str(retry).isdigit() else RateLimited(60)
    if status == 401 and host == "tmdb":
        raise KeyRefused("TMDb refused the key")
    if status != 200:
        if status >= 500:
            raise Unreachable(f"{host} answered {status}")
        return None
    return body


def _json(host: str, path: str, params: dict[str, Any] | None, headers: dict[str, str], http: Http) -> Any:
    body = _ask(host, path, params, headers, http)
    if not body or len(body) > MAX_JSON:
        return None
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


# --- TMDb and TVmaze ----------------------------------------------------------------------------


def _tmdb(path: str, params: dict[str, Any], key: str, http: Http) -> dict[str, Any] | None:
    from backend.services.tmdb import auth

    params, headers = auth(key, {**params, "language": "en-US"})
    found = _json("tmdb", f"/3{path}", params, {"Accept": "application/json", **headers}, http)
    return found if isinstance(found, dict) else None


def norm(text: Any) -> str:
    return " ".join(re.sub(r"[^\w]+", " ", str(text or "").lower()).split())


def _year(date: Any) -> int | None:
    s = str(date or "")[:4]
    return int(s) if s.isdigit() and s != "0000" else None


def _best(hits: list[dict[str, Any]], title: str, year: int | None, name: str, date: str) -> dict[str, Any] | None:
    """The hit whose title and year fit best (TMDb's own order breaks ties)."""
    want = norm(title)

    def score(h: dict[str, Any]) -> int:
        s = 2 if want and want in (norm(h.get(name)), norm(h.get(f"original_{name}"))) else 0
        y = _year(h.get(date))
        if year and y:
            s += 2 if y == year else (1 if abs(y - year) == 1 else 0)
        return s

    hits = [h for h in hits[:10] if isinstance(h, dict) and h.get("id")]
    return max(hits, key=score) if hits else None


def _film_certs(details: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for r in (details.get("release_dates") or {}).get("results") or []:
        dates = sorted(r.get("release_dates") or [], key=lambda d: d.get("type") != 3)  # cinema first
        cert = next((str(d.get("certification") or "").strip() for d in dates if d.get("certification")), "")
        if cert and r.get("iso_3166_1"):
            out[str(r["iso_3166_1"]).upper()[:2]] = cert[:12]
    return out


def _show_certs(details: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for r in (details.get("content_ratings") or {}).get("results") or []:
        if r.get("rating") and r.get("iso_3166_1"):
            out[str(r["iso_3166_1"]).upper()[:2]] = str(r["rating"]).strip()[:12]
    return out


def lookup(query: dict[str, Any], key: str, http: Http) -> dict[str, Any]:
    """TMDb's details for a film {kind: film, title, year} or a show {kind: show, title, year}:
    {found, tmdb_id, title, year, plot, genres, certs, poster, backdrop}."""
    film = query["kind"] == "film"
    kind, name, date = ("movie", "title", "release_date") if film else ("tv", "name", "first_air_date")
    year_param = "year" if film else "first_air_date_year"
    hits = (_tmdb(f"/search/{kind}", {"query": query["title"], year_param: query.get("year")}, key, http) or {}).get(
        "results"
    ) or []
    if not hits and query.get("year"):
        hits = (_tmdb(f"/search/{kind}", {"query": query["title"]}, key, http) or {}).get("results") or []
    hit = _best(hits, query["title"], query.get("year"), name, date)
    if hit is None:
        return {"found": False}
    extra = "release_dates" if film else "content_ratings"
    details = _tmdb(f"/{kind}/{int(hit['id'])}", {"append_to_response": extra}, key, http) or hit
    return {
        "found": True,
        "tmdb_id": int(hit["id"]),
        "title": str(details.get(name) or hit.get(name) or "")[:300],
        "year": _year(details.get(date) or hit.get(date)),
        "plot": str(details.get("overview") or "")[:3000],
        "genres": [str(g.get("name")) for g in details.get("genres") or [] if isinstance(g, dict) and g.get("name")][
            :8
        ],
        "certs": _film_certs(details) if film else _show_certs(details),
        "poster": details.get("poster_path") or hit.get("poster_path"),
        "backdrop": details.get("backdrop_path") or hit.get("backdrop_path"),
    }


def _strip_html(text: Any, limit: int = 3000) -> str:
    """Clean plain text from TVmaze's short HTML summaries."""
    import html as _html

    raw = str(text or "")
    if not raw:
        return ""
    plain = _html.unescape(_HTML_TAG.sub(" ", raw))
    return " ".join(plain.split())[:limit]


def _tvmaze_poster_path(image: Any) -> str | None:
    """Extract a validated static.tvmaze.com path from TVmaze's image object, or None."""
    if not isinstance(image, dict):
        return None
    for key in ("original", "medium"):
        raw = image.get(key)
        if not isinstance(raw, str):
            continue
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme == "https" and parsed.hostname == HOSTS["tvmaze_img"] and _TVMAZE_IMG_PATH.match(parsed.path):
            return parsed.path
    return None


def tvmaze_show(show: str, http: Http) -> dict[str, Any]:
    """Full TV show and episode details from TVmaze (no API key): show plot, year, genres, poster
    path on static.tvmaze.com, episode names, air dates and episode summaries."""
    found = _json(
        "tvmaze", "/singlesearch/shows", {"q": show, "embed": "episodes"}, {"Accept": "application/json"}, http
    )
    if not isinstance(found, dict):
        return {"found": False}
    eps = (found.get("_embedded") or {}).get("episodes")
    names: dict[str, str] = {}
    ep_info: dict[str, dict[str, str]] = {}
    for e in eps or []:
        if not isinstance(e, dict) or not isinstance(e.get("season"), int) or not isinstance(e.get("number"), int):
            continue
        se = f"{e['season']}:{e['number']}"
        name = str(e.get("name") or "")[:200]
        if name:
            names[se] = name
        aired = str(e.get("airdate") or "")
        ep_info[se] = {
            "name": name,
            "aired": aired if _DAY.match(aired) else "",
            "plot": _strip_html(e.get("summary"), EP_PLOT_MAX),
        }
    return {
        "found": True,
        "tmdb_id": None,
        "title": str(found.get("name") or show)[:300],
        "year": _year(found.get("premiered")),
        "plot": _strip_html(found.get("summary"), 3000),
        "genres": [str(g).strip()[:40] for g in (found.get("genres") or []) if isinstance(g, str) and g.strip()][:8],
        "certs": {},
        "tvmaze_poster": _tvmaze_poster_path(found.get("image")),
        "episodes": names,
        "ep_info": ep_info,
    }


def tvmaze_episodes(show: str, http: Http) -> dict[str, str]:
    """Episode names by "season:episode" from TVmaze (no key), {} when it doesn't know the show."""
    got = tvmaze_show(show, http)
    return dict(got.get("episodes") or {}) if got.get("found") else {}


def season_episodes(tmdb_id: int, seasons: list[int], key: str, http: Http) -> dict[str, dict[str, str]]:
    """Each episode's name, air date and summary by "season:episode", for the seasons the index holds
    (one TMDb request a season, at most SEASONS_MAX; a season TMDb doesn't know gives nothing)."""
    out: dict[str, dict[str, str]] = {}
    for n in sorted(set(seasons))[-SEASONS_MAX:]:
        found = _tmdb(f"/tv/{int(tmdb_id)}/season/{int(n)}", {}, key, http) or {}
        for ep in found.get("episodes") or []:
            if not isinstance(ep, dict) or not isinstance(ep.get("episode_number"), int):
                continue
            aired = str(ep.get("air_date") or "")
            out[f"{int(n)}:{ep['episode_number']}"] = {
                "name": str(ep.get("name") or "")[:200],
                "aired": aired if _DAY.match(aired) else "",
                "plot": str(ep.get("overview") or "")[:EP_PLOT_MAX],
            }
    return out


# --- the cache ----------------------------------------------------------------------------------


def cache_dir() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "videos_online")


def _db_path() -> str:
    return os.path.join(cache_dir(), "meta.db")


_SCHEMA_LOCK = threading.Lock()
_SCHEMA_READY: set[tuple[str, int]] = set()


def _file_key(path: str) -> tuple[str, int]:
    abs_p = os.path.abspath(path)
    try:
        ino = os.stat(abs_p).st_ino
    except OSError:
        ino = 0
    return (abs_p, ino)


def _ensure_ready(path: str) -> None:
    key = _file_key(path)
    if key[1] != 0 and key in _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        key = _file_key(path)
        if key[1] != 0 and key in _SCHEMA_READY:
            return
        os.makedirs(os.path.join(cache_dir(), "img"), exist_ok=True)
        conn = sqlite3.connect(path, timeout=10)
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS titles (qkey TEXT PRIMARY KEY, id TEXT UNIQUE, kind TEXT, found INTEGER,"
                " tmdb_id INTEGER, title TEXT, year INTEGER, plot TEXT, genres TEXT, certs TEXT, poster TEXT,"
                " backdrop TEXT, episodes TEXT, fetched REAL, wanted REAL, ep_info TEXT DEFAULT NULL)"
            )
            from backend.db_schema import ensure_columns

            ensure_columns(conn, "videos_meta.db")  # the episodes' details, on a cache from before them
            conn.commit()
        finally:
            conn.close()
        new_key = _file_key(path)
        if new_key[1] != 0:
            _SCHEMA_READY.add(new_key)


def _connect(*, readonly: bool = False) -> sqlite3.Connection:
    path = _db_path()
    _ensure_ready(path)
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        conn.execute("PRAGMA query_only=ON;")
    else:
        conn = sqlite3.connect(path, timeout=10)
        conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA temp_store=MEMORY;")
    conn.execute("PRAGMA cache_size=-16000;")
    return conn


def title_id(qkey: str) -> str:
    return hashlib.sha256(qkey.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def qkey_of(e: dict[str, Any]) -> str | None:
    """Which title an entry or item belongs to: a film by its title and year, an episode by its show."""
    if e.get("kind") == "film":
        return f"film|{norm(e.get('title') or e.get('name') or '')}|{e.get('year') or ''}"
    if e.get("kind") == "episode" and e.get("show_key"):
        return f"show|{e['show_key']}"
    return None


def _row(r: sqlite3.Row) -> dict[str, Any]:
    d = dict(r)
    for col, empty in (("genres", []), ("certs", {}), ("episodes", {})):
        try:
            d[col] = json.loads(d.get(col) or "null") or empty
        except ValueError:
            d[col] = empty
    try:  # None: a show fetched before episodes' details were kept (asked again once, see _due)
        d["ep_info"] = json.loads(d["ep_info"]) if d.get("ep_info") is not None else None
    except ValueError:
        d["ep_info"] = {}
    return d


def rows() -> dict[str, dict[str, Any]]:
    """Every fetched title by its key, read again when the file changed (looked at once a second)."""
    now = time.monotonic()
    with _lock:
        if now - _mem["checked"] < 1.0:
            return _mem["rows"]
    try:
        st = os.stat(_db_path())
        stamp: Any = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = None
    with _lock:
        if stamp == _mem["stamp"]:
            _mem["checked"] = now
            return _mem["rows"]
    found: dict[str, dict[str, Any]] = {}
    if stamp is not None:
        try:
            conn = _connect(readonly=True)
            conn.row_factory = sqlite3.Row
            try:
                found = {r["qkey"]: _row(r) for r in conn.execute("SELECT * FROM titles")}
            finally:
                conn.close()
        except sqlite3.Error:
            logger.debug("[Videos] online details could not be read", exc_info=True)
    with _lock:
        _mem.update(stamp=stamp, checked=now, rows=found, by_id={r["id"]: r for r in found.values()})
    return found


def forget_memory() -> None:
    with _lock:
        _mem.update(stamp=None, checked=0.0, rows={}, by_id={})


def for_entry(e: dict[str, Any]) -> dict[str, Any] | None:
    """The fetched details of an entry's title, when TMDb knew it."""
    k = qkey_of(e)
    hit = rows().get(k) if k else None
    return hit if hit and hit.get("found") else None


def certs_for(e: dict[str, Any]) -> dict[str, str]:
    """The age ratings of an entry's title by country ({} when none is known)."""
    hit = for_entry(e)
    return dict(hit.get("certs") or {}) if hit else {}


def certs_by_id(tid: str) -> dict[str, str]:
    """The age ratings of a title by its id ({} when none is known)."""
    rows()
    with _lock:
        hit = _mem["by_id"].get(str(tid or ""))
    return dict(hit.get("certs") or {}) if hit and hit.get("found") else {}


def art_file(tid: str, kind: str) -> str | None:
    """The cached picture of a title (kind: poster or backdrop), or None."""
    if not _ID.match(tid or "") or kind not in ("poster", "backdrop"):
        return None
    rows()
    with _lock:
        hit = _mem["by_id"].get(tid)
    name = (hit or {}).get(kind)
    if not name:
        return None
    path = os.path.join(cache_dir(), "img", os.path.basename(str(name)))
    return path if os.path.isfile(path) else None


def art_url(hit: dict[str, Any], kind: str) -> str | None:
    if not hit.get(kind):
        return None
    return f"/api/videos/art?id={hit['id']}&kind={kind}&v={int(hit.get('fetched') or 0)}"


def details(e: dict[str, Any]) -> dict[str, Any] | None:
    """What a detail page adds from TMDb: {poster_url, backdrop_url, plot, genres, certs, online_title,
    online_year, source}. Episodes get their show's poster and plot (and its name from TVmaze)."""
    hit = for_entry(e)
    if not hit:
        return None
    out: dict[str, Any] = {
        "poster_url": art_url(hit, "poster"),
        "backdrop_url": art_url(hit, "backdrop"),
        "plot": hit.get("plot") or "",
        "genres": hit.get("genres") or [],
        "certs": hit.get("certs") or {},
        "online_title": hit.get("title") or "",
        "online_year": hit.get("year"),
        "source": "tmdb" if hit.get("tmdb_id") else "tvmaze",
    }
    name = episode_name(e)
    if name:
        out["episode_name"] = name
    return {k: v for k, v in out.items() if v not in (None, "", [], {})}


def episode_name(e: dict[str, Any]) -> str:
    """The episode's name from TVmaze, else from TMDb's season ('' when neither knew it)."""
    if e.get("kind") != "episode" or e.get("season") is None or e.get("episode") is None:
        return ""
    hit = rows().get(qkey_of(e) or "") or {}
    se = f"{e['season']}:{e['episode']}"
    return str((hit.get("episodes") or {}).get(se) or ((hit.get("ep_info") or {}).get(se) or {}).get("name") or "")


def episode_info(e: dict[str, Any]) -> dict[str, str]:
    """An episode's air date ("2023-03-12") and summary from TMDb's season, {} when not known or
    while online details are off (A11-QA-24: the cache stays, for when they are turned on again)."""
    if e.get("kind") != "episode" or e.get("season") is None or e.get("episode") is None:
        return {}
    from backend.services import video_online

    if not video_online.any_fetch_on():
        return {}
    hit = rows().get(qkey_of(e) or "") or {}
    got = (hit.get("ep_info") or {}).get(f"{e['season']}:{e['episode']}") or {}
    return {k: str(got[k]) for k in ("aired", "plot") if got.get(k)}


def _to_webp(body: bytes) -> bytes | None:
    """Convert JPEG/PNG image bytes to WebP (q=80, method=4), or None if unavailable/unreadable."""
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


def art_media_type(path: str) -> str:
    """Content-Type for a cached poster/backdrop based on magic bytes, then extension."""
    base = os.path.realpath(cache_dir())
    safe_path = os.path.realpath(path)
    if not safe_path.startswith(base.rstrip(os.sep) + os.sep):
        return "image/jpeg"
    try:
        with open(safe_path, "rb") as f:
            head = f.read(12)
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp"
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if head[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
    except OSError:
        logger.debug("Could not sniff cached video art header")
    low = safe_path.lower()
    if low.endswith(".webp"):
        return "image/webp"
    if low.endswith(".png"):
        return "image/png"
    return "image/jpeg"


def _write_img(body: bytes | None, tid: str, suffix: str) -> str | None:
    if not body or len(body) > MAX_IMAGE:
        return None
    is_jpeg = body[:3] == b"\xff\xd8\xff"
    is_png = body[:8] == b"\x89PNG\r\n\x1a\n"
    is_webp = len(body) >= 12 and body[:4] == b"RIFF" and body[8:12] == b"WEBP"
    if not (is_jpeg or is_png or is_webp):
        return None
    webp = _to_webp(body)
    if webp and len(webp) <= MAX_IMAGE:
        name, payload = f"{tid}-{suffix}.webp", webp
    else:
        name, payload = f"{tid}-{suffix}.jpg", body
    target = os.path.join(cache_dir(), "img", name)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = f"{target}.{threading.get_ident()}.tmp"
    with open(tmp, "wb") as f:
        f.write(payload)
    os.replace(tmp, target)
    return name


def _image(rel: Any, size: str, tid: str, suffix: str, http: Http) -> str | None:
    if not isinstance(rel, str) or not _IMG_PATH.match(rel):
        return None
    body = _ask("img", f"/t/p/{size}{rel}", None, {"Accept": "image/*"}, http)
    return _write_img(body, tid, suffix)


def _tvmaze_image(rel: Any, tid: str, suffix: str, http: Http) -> str | None:
    if not isinstance(rel, str) or not _TVMAZE_IMG_PATH.match(rel):
        return None
    body = _ask("tvmaze_img", rel, None, {"Accept": "image/*"}, http)
    return _write_img(body, tid, suffix)


def _save(conn: sqlite3.Connection, k: str, kind: str, got: dict[str, Any], now: float) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO titles (qkey, id, kind, found, tmdb_id, title, year, plot, genres, certs, poster,"
        " backdrop, episodes, fetched, wanted, ep_info) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            k,
            title_id(k),
            kind,
            1 if got.get("found") else 0,
            got.get("tmdb_id"),
            got.get("title"),
            got.get("year"),
            got.get("plot"),
            json.dumps(got.get("genres") or []),
            json.dumps(got.get("certs") or {}),
            got.get("poster_file"),
            got.get("backdrop_file"),
            json.dumps(got.get("episodes") or {}),
            now,
            now,
            json.dumps(got["ep_info"]) if "ep_info" in got else None,
        ),
    )
    conn.commit()


# --- the background pass ------------------------------------------------------------------------


def wanted(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The titles the index holds: films by title and year, shows by name (with a year when a
    folder gave one). Home videos are never looked up, nor anything in a private folder (FM-10)."""
    out: dict[str, dict[str, Any]] = {}
    from backend.services.file_activity import private_check

    private = private_check()  # their names are about the person ("Emma birthday 2019")
    for e in entries:
        if e.get("left_out") or private(str(e.get("path") or "")):
            continue
        k = qkey_of(e)
        if not k:
            continue
        if e["kind"] == "film" and (e.get("title") or "").strip():
            out.setdefault(k, {"kind": "film", "title": e["title"].strip(), "year": e.get("year")})
        elif e["kind"] == "episode" and (e.get("show") or "").strip():
            q = out.setdefault(k, {"kind": "show", "title": e["show"].strip(), "year": None, "seasons": []})
            q["year"] = q["year"] or e.get("year")
            if isinstance(e.get("season"), int) and e["season"] not in q["seasons"]:
                q["seasons"].append(e["season"])
    return out


def _due(row: dict[str, Any] | None, now: float, *, tmdb_on: bool = False) -> bool:
    if row is None:
        return True
    if tmdb_on and row.get("found") and row.get("tmdb_id") is None:
        return True  # fetched from TVmaze before a TMDb key was added: upgrade once
    if row.get("found") and row.get("kind") == "show" and row.get("ep_info") is None:
        return True  # fetched before episodes' air dates and summaries were kept: once more
    age = now - float(row.get("fetched") or 0)
    return age > (REFRESH_S if row.get("found") else NOT_FOUND_AGAIN_S)


def _merge_ep_info(base: dict[str, dict[str, str]], extra: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    out = {k: dict(v) for k, v in base.items()}
    for se, info in extra.items():
        cur = out.setdefault(se, {"name": "", "aired": "", "plot": ""})
        for field in ("name", "aired", "plot"):
            if not cur.get(field) and info.get(field):
                cur[field] = info[field]
    return out


def _fetch_one(q: dict[str, Any], tid: str, key: str, http: Http) -> dict[str, Any]:
    from backend.services import video_online

    if not key:
        if q["kind"] != "show" or not video_online.tvmaze_on():
            return {"found": False}
        got = tvmaze_show(q["title"], http)
        if got.get("found") and got.get("tvmaze_poster"):
            try:
                got["poster_file"] = _tvmaze_image(got["tvmaze_poster"], tid, "p", http)
            except Unreachable:
                got["poster_file"] = None
        return got
    got = lookup(q, key, http)
    if not got.get("found"):
        return got
    if q["kind"] == "show":
        got["ep_info"] = season_episodes(got["tmdb_id"], q.get("seasons") or [], key, http)
    if q["kind"] == "show" and video_online.tvmaze_on():
        try:
            tv = tvmaze_show(q["title"], http)
            got["episodes"] = tv.get("episodes") or {}
            if tv.get("ep_info"):
                got["ep_info"] = _merge_ep_info(got.get("ep_info") or {}, tv["ep_info"])
        except Unreachable:
            got["episodes"] = {}
    got["poster_file"] = _image(got.get("poster"), POSTER_SIZE, tid, "p", http)
    got["backdrop_file"] = _image(got.get("backdrop"), BACKDROP_SIZE, tid, "b", http)
    return got


def prioritize(target: str | dict[str, Any] | None) -> bool:
    """Queue one title ahead of the periodic pass when online details are enabled and it is due."""
    from backend.services import video_online

    if not video_online.any_fetch_on():
        return False
    k = target if isinstance(target, str) else (qkey_of(target) if isinstance(target, dict) else None)
    if not k:
        return False
    tmdb_on = video_online.fetch_on()
    if not tmdb_on and not k.startswith("show|"):
        return False
    if not _due(rows().get(k), time.time(), tmdb_on=tmdb_on):
        return False
    with _lock:
        if k in _priority:
            _priority.remove(k)
        _priority.insert(0, k)
        del _priority[32:]
    kick()
    return True


def _pop_priorities() -> list[str]:
    with _lock:
        out = list(_priority)
        _priority.clear()
        return out


def run_once(http: Http | None = None, now: float | None = None, limit: int = RUN_MAX) -> dict[str, Any]:
    """One pass: asks for the titles not fetched yet (or long ago), at most `limit`, then prunes.
    Stops at the first "too many requests", a refused key or no network, and says so in status()."""
    from backend.services import video_catalog, video_online

    http = http or _http
    now = time.time() if now is None else now
    if not video_online.any_fetch_on() or now < _state["backoff_until"]:
        return status()
    tmdb_on = video_online.fetch_on()
    key = video_online.tmdb_key() if tmdb_on else ""
    want = wanted(video_catalog.entries())
    eligible = want if tmdb_on else {k: v for k, v in want.items() if v.get("kind") == "show"}
    have = rows()
    prio = [k for k in _pop_priorities() if k in eligible and _due(have.get(k), now, tmdb_on=tmdb_on)]
    prio_set = set(prio)
    rest = [k for k in eligible if k not in prio_set and _due(have.get(k), now, tmdb_on=tmdb_on)]
    todo = (prio + rest)[:limit]
    _state.update(running=True, error="", done=0)
    conn = _connect()
    try:
        conn.executemany("UPDATE titles SET wanted = ? WHERE qkey = ?", [(now, k) for k in want if k in have])
        conn.commit()
        for k in todo:
            try:
                got = _fetch_one(want[k], title_id(k), key, http)
            except RateLimited as e:
                _state.update(error="rate_limited", backoff_until=now + e.retry_after)
                break
            except KeyRefused:
                _state["error"] = "key_refused"
                break
            except Unreachable:
                _state["error"] = "unreachable"
                break
            _save(conn, k, want[k]["kind"], got, now)
            _state["done"] += 1
        prune(conn, now)
    finally:
        conn.close()
        forget_memory()
        _state.update(running=False, last_run=now)
    return status()


def _img_sizes() -> dict[str, int]:
    folder = os.path.join(cache_dir(), "img")
    out = {}
    with contextlib.suppress(OSError):  # no cache folder yet: nothing kept
        with os.scandir(folder) as it:
            for f in it:
                if f.is_file() and not f.name.endswith(".tmp"):
                    out[f.name] = f.stat().st_size
    return out


def prune(conn: sqlite3.Connection, now: float, cap: int | None = None) -> int:
    """Forgets titles gone from the index for a month, deletes pictures no title uses, and keeps the
    pictures under the cap (backdrops of the oldest fetched titles first, then their posters).
    Returns the bytes the pictures take afterwards."""
    cap = CACHE_CAP if cap is None else cap
    conn.execute("DELETE FROM titles WHERE COALESCE(wanted, fetched, 0) < ?", (now - GONE_S,))
    conn.commit()
    used = {
        n
        for row in conn.execute("SELECT poster, backdrop FROM titles")
        for n in row
        if n  # the names still in use
    }
    sizes = _img_sizes()
    folder = os.path.join(cache_dir(), "img")
    for name in [n for n in sizes if n not in used]:
        with contextlib.suppress(OSError):  # already gone
            os.remove(os.path.join(folder, name))
        sizes.pop(name, None)
    total = sum(sizes.values())
    if total <= cap:
        return total
    for col in ("backdrop", "poster"):
        for qkey, name in conn.execute(
            f"SELECT qkey, {col} FROM titles WHERE {col} IS NOT NULL ORDER BY fetched"
        ).fetchall():
            if total <= cap:
                break
            with contextlib.suppress(OSError):  # already gone
                os.remove(os.path.join(folder, name))
            total -= sizes.pop(name, 0)
            conn.execute(f"UPDATE titles SET {col} = NULL WHERE qkey = ?", (qkey,))
    conn.commit()
    return total


def status() -> dict[str, Any]:
    """How fetching goes, for the settings page: {running, last_run, error, backoff_until, titles,
    matched, not_found, waiting, cache_bytes, cache_cap}."""
    from backend.services import video_catalog

    have = rows()
    want = wanted(video_catalog.entries())
    known = [have[k] for k in want if k in have]
    return {
        "running": bool(_state["running"]),
        "last_run": _state["last_run"],
        "error": _state["error"],
        "backoff_until": _state["backoff_until"] or None,
        "titles": len(want),
        "matched": sum(1 for r in known if r.get("found")),
        "not_found": sum(1 for r in known if not r.get("found")),
        "waiting": len(want) - len(known),
        "cache_bytes": sum(_img_sizes().values()),
        "cache_cap": CACHE_CAP,
    }


def kick() -> None:
    """Fetch soon (a key was just set, or the switch turned on)."""
    _state["backoff_until"] = 0.0 if _state["error"] == "key_refused" else _state["backoff_until"]
    if _state["error"] == "key_refused":
        _state["error"] = ""
    _wake.set()


def daemon() -> None:
    """The background pass, every few hours and soon after a key or TVmaze is turned on."""
    _wake.wait(START_DELAY_S)
    _wake.clear()
    while True:
        try:
            run_once()
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
            logger.warning("[Videos] fetching online details failed", exc_info=True)
            _state.update(running=False, error="failed")
        _wake.wait(INTERVAL_S)
        _wake.clear()
