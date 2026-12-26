"""The Videos sections, built on Kib's index (video_catalog) and the person's places: Home's rows
(Up next: one card per show, from what the person started (watch_progress) and the episode after
the last one they finished; new episodes grouped by show, new films and new home videos), Films, TV
shows and one show's seasons, Home videos by month, folders inside folders, and a search by title
and show name (P1-2 to P1-7). No folder is listed and no video opened, so nothing wakes a drive.

Each card says what its picture is (`art`): "poster" for a real poster (TMDb's, or a poster picture
the index knows beside the video or in its show's folder), "frame" for a frame grab. An episode
shows its show's cached poster when there is one, never a frame of an episode the person has not
seen; `backdrop_url` is the cached wide picture, when TMDb gave one.

Online details (Videos P2, video_meta.py): when TMDb knew a film or show, its card shows TMDb's
poster and its age rating, and an episode without a name of its own takes TVmaze's. They come from
Kiboto's own cache, never from the internet while a list is made. DETAILS_PROVIDERS adds a poster,
backdrop, plot, genres and ratings to the detail page; the routes filter by age limits
(video_ratings.py) before anything here runs.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from backend.ignored_errors import ignored
from backend.services import video_library

NEXT_UP_DAYS = 60
UP_NEXT_MAX = 20
RECENT_MAX = 24
NEW_BATCH_DAYS = 14  # a show's episodes Kiboto first saw this close to its newest are "new" together
SEARCH_MAX = 100
SPOKEN_MAX = 30
Places = dict[str, dict[str, Any]]
Entry = dict[str, Any]


def _online_details(it: dict[str, Any]) -> dict[str, Any] | None:
    from backend.services import video_meta

    return video_meta.details(it)


# Each provider takes an item (path, kind, title, year, show, season, episode) and returns extra
# details for its detail page ({poster_url, backdrop_url, plot, genres, certs, source}) or None.
DETAILS_PROVIDERS: list[Callable[[dict[str, Any]], dict[str, Any] | None]] = [_online_details]


def _country() -> str:
    from backend.services import video_online

    return video_online.country()


def _online_from_hit(hit: dict[str, Any] | None, cc: str) -> tuple[str | None, str | None, str | None]:
    if not hit:
        return None, None, None
    from backend.services import video_meta, video_ratings

    rating = video_ratings.shown(hit.get("certs") or {}, cc)
    return video_meta.art_url(hit, "poster"), rating, video_meta.art_url(hit, "backdrop")


def _online(e: Entry) -> tuple[str | None, str | None, str | None]:
    """(TMDb's poster address, the rating a card shows, TMDb's backdrop address) for an entry's
    title (an episode's show), from the cache."""
    from backend.services import video_meta

    return _online_from_hit(video_meta.for_entry(e), _country())


def _age_of(rating: str | None, cc: str) -> int | None:
    if not rating:
        return None
    from backend.services import video_ratings

    return video_ratings.age_of(rating, cc)


def _age(rating: str | None) -> int | None:
    """The youngest age the rating a card shows suits (the browse grids sort by it), else None."""
    return _age_of(rating, _country()) if rating else None


def _genres_from_hit(hit: dict[str, Any] | None) -> list[str]:
    return [str(g) for g in (hit.get("genres") or [])][:4] if hit else []


def _genres(e: Entry) -> list[str]:
    """A film's or show's genres from the cached online details (the browse grids filter by them)."""
    from backend.services import video_meta

    return _genres_from_hit(video_meta.for_entry(e))


_ORIG_ONLINE = _online
_ORIG_AGE = _age
_ORIG_GENRES = _genres


def _online_fast(
    e: Entry, cc: str, hit: Any = None, has_hit: bool = False
) -> tuple[str | None, str | None, str | None]:
    if _online is _ORIG_ONLINE:
        if not has_hit:
            from backend.services import video_meta

            hit = video_meta.for_entry(e)
        return _online_from_hit(hit, cc)
    return _online(e)


def _age_fast(rating: str | None, cc: str) -> int | None:
    if not rating:
        return None
    return _age_of(rating, cc) if _age is _ORIG_AGE else _age(rating)


def _genres_fast(e: Entry, hit: Any = None, has_hit: bool = False) -> list[str]:
    if _genres is _ORIG_GENRES:
        if not has_hit:
            from backend.services import video_meta

            hit = video_meta.for_entry(e)
        return _genres_from_hit(hit)
    return _genres(e)


def _progress(place: dict[str, Any] | None) -> dict[str, Any] | None:
    if not place:
        return None
    return {k: place.get(k) for k in ("position", "duration", "finished", "updated")}


def item(e: Entry, places: Places, *, country: str | None = None) -> dict[str, Any]:
    """What a card and a row need of one video."""
    from backend.services import video_meta

    cc = _country() if country is None else country
    hit = (
        video_meta.for_entry(e)
        if (_online is _ORIG_ONLINE or (_genres is _ORIG_GENRES and e["kind"] == "film"))
        else None
    )
    has_hit = _online is _ORIG_ONLINE or (_genres is _ORIG_GENRES and e["kind"] == "film")
    out = {
        "path": e["path"],
        "name": e["name"],
        "kind": e["kind"],
        "title": e.get("title") or e["name"],
        "year": e.get("year"),
        "size": e.get("size"),
        "mtime": e.get("mtime"),
        "seen": e.get("seen"),
        "poster_url": video_library.poster_url(e["path"], e.get("mtime_ns")),
        "rating": None,
        "indexed": e.get("indexed") is True,  # age limits judge an item as they judge its entry
    }
    online_poster, out["rating"], backdrop = _online_fast(e, cc, hit, has_hit)
    if online_poster and e["kind"] != "home":  # an episode shows its show's poster, not a frame of it
        out["poster_url"] = online_poster
    real = bool(online_poster) or (e.get("poster_file") is True and e["kind"] != "home")
    out["art"] = "poster" if real else "frame"
    if backdrop and e["kind"] != "home":
        out["backdrop_url"] = backdrop
    out["age"] = _age_fast(out["rating"], cc)
    if e["kind"] == "film":
        out["genres"] = _genres_fast(e, hit, has_hit)
    elif e["kind"] == "episode":
        out.update(show=e.get("show"), show_key=e.get("show_key"), season=e.get("season"), episode=e.get("episode"))
        if not e.get("title") or e.get("title") == e["name"]:
            from backend.services import video_meta

            out["title"] = video_meta.episode_name(e) or out["title"]
    elif e["kind"] == "home":
        from backend.services import video_names

        out.update(
            month=e.get("month") or "",
            home_by=e.get("home_by") or "guess",
            taken=video_names.home_taken(e["name"], e.get("mtime")),  # its tile is titled by this date
            auto_name=video_names.machine_named(e["name"]),  # a camera's name, not a title
        )
    progress = _progress(places.get(e["path"]))
    if progress:
        out["progress"] = progress
    return out


def entry_for(path: str) -> Entry:
    """The catalogue's entry for a path, or one made from the path alone (a video the person
    watched that the index doesn't know: `indexed` False, so it never counts as a home video for
    age limits)."""
    from backend.services import video_catalog, video_names

    found = video_catalog.by_path(path)
    if found:
        return found
    name = path.rsplit("/", 1)[-1]
    return {
        "path": path,
        "folder": path.rsplit("/", 1)[0],
        "name": name,
        "mtime_ns": None,
        **video_names.classify(path, video_catalog.folder_kinds()),
        "indexed": False,
    }


def _natural(name: str) -> list:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", name)]


def counts(vis: list[Entry]) -> dict[str, int]:
    """How many films, shows and home videos the person has (empty sections are hidden)."""
    return {
        "films": sum(1 for e in vis if e["kind"] == "film"),
        "shows": len({e["show_key"] for e in vis if e["kind"] == "episode"}),
        "home": sum(1 for e in vis if e["kind"] == "home"),
    }


def films(vis: list[Entry], places: Places) -> list[dict[str, Any]]:
    cc = _country()
    return [
        item(e, places, country=cc)
        for e in sorted((e for e in vis if e["kind"] == "film"), key=lambda e: _natural(e["title"]))
    ]


def home_videos(vis: list[Entry], places: Places) -> list[dict[str, Any]]:
    """Home videos, the newest month first (the date in a phone's name, else the file's date)."""
    cc = _country()
    clips = sorted((e for e in vis if e["kind"] == "home"), key=lambda e: _natural(e["name"]))
    clips.sort(key=lambda e: e.get("month") or "", reverse=True)
    return [item(e, places, country=cc) for e in clips]


def _order(e: Entry) -> tuple:
    """Episodes in watching order: by season (Specials last), number, then name."""
    season = e.get("season")
    return (1000 if season == 0 else (season or 0), e.get("episode") or 10_000, _natural(e["name"]))


def _by_show(vis: list[Entry]) -> dict[str, list[Entry]]:
    out: dict[str, list[Entry]] = {}
    for e in vis:
        if e["kind"] == "episode":
            out.setdefault(e["show_key"], []).append(e)
    for eps in out.values():
        eps.sort(key=_order)
    return out


def _done(places: Places, path: str) -> bool:
    return bool((places.get(path) or {}).get("finished"))


def _started(places: Places, path: str) -> bool:
    p = places.get(path) or {}
    return not p.get("finished") and (p.get("position") or 0) >= 15


def shows(vis: list[Entry], places: Places) -> list[dict[str, Any]]:
    """One card per show: name, year, poster (its first episode's, which is the show's poster
    when one lies in its folder), seasons, episodes and how many are watched."""
    from backend.services import video_meta

    cc = _country()
    out = []
    for key, eps in _by_show(vis).items():
        first = eps[0]
        watched = sum(1 for e in eps if _done(places, e["path"]))
        last_watched = max(((places.get(e["path"]) or {}).get("updated") or 0 for e in eps), default=0)
        has_hit = _online is _ORIG_ONLINE or _genres is _ORIG_GENRES
        hit = video_meta.for_entry(first) if has_hit else None
        online_poster, rating, _backdrop = _online_fast(first, cc, hit, has_hit)
        out.append(
            {
                "key": key,
                "name": first.get("show") or first["name"],
                "year": next((e.get("year") for e in eps if e.get("year")), None),
                "poster_url": online_poster or video_library.poster_url(first["path"], first.get("mtime_ns")),
                "count": len(eps),
                "watched": watched,
                "seasons": sorted({e.get("season") or 0 for e in eps}, key=lambda s: 1000 if s == 0 else s),
                "seen": max((e.get("seen") or 0) for e in eps),
                "last_watched": last_watched or None,
                "rating": rating,
                "age": _age_fast(rating, cc),
                "genres": _genres_fast(first, hit, has_hit),
                "art": "poster" if online_poster or first.get("poster_file") is True else "frame",
            }
        )
    return sorted(out, key=lambda s: _natural(s["name"]))


def _next_after(eps: list[Entry], places: Places, after: int) -> Entry | None:
    for e in eps[after + 1 :]:
        if e.get("season") != 0 and not _done(places, e["path"]):
            return e
    return None


def _show_next(eps: list[Entry], places: Places) -> tuple[Entry | None, str]:
    """The episode the big button plays: one in progress, else the one after the latest finished,
    else the first not watched ("resume", "next", "start")."""
    started = [e for e in eps if _started(places, e["path"])]
    if started:
        return max(started, key=lambda e: (places.get(e["path"]) or {}).get("updated") or 0), "resume"
    finished = [(places[e["path"]].get("updated") or 0, i) for i, e in enumerate(eps) if _done(places, e["path"])]
    if finished:
        nxt = _next_after(eps, places, max(finished)[1])
        if nxt:
            return nxt, "next"
    first = next((e for e in eps if e.get("season") != 0 and not _done(places, e["path"])), None)
    return (first, "start") if first else (eps[0] if eps else None, "again")


def _new_since(eps: list[Entry], now: float) -> float | None:
    """When the show's newest episodes came (the same batch Home's New episodes counts), or None
    when that was more than two weeks ago: only then are its unplayed episodes "New"."""
    newest = max((e.get("seen") or 0) for e in eps)
    return newest - NEW_BATCH_DAYS * 86400 if newest >= now - NEW_BATCH_DAYS * 86400 else None


def _resolution(eps: list[Entry]) -> str:
    """The show's picture size as most of its episodes the indexer read have it ("1080p"), else ''."""
    from collections import Counter

    from backend.services.video_sizes import label

    found = Counter(label(e.get("w"), e.get("h")) for e in eps if e.get("w"))
    found.pop("", None)
    return found.most_common(1)[0][0] if found else ""


def _episode(
    e: Entry,
    places: Places,
    since: float | None,
    local_ep: dict[str, Any] | None = None,
    *,
    country: str | None = None,
) -> dict[str, Any]:
    """One episode's row: its card, its own name and picture, length (from the indexer's read when
    nobody played it yet), local .nfo or online air date and summary, and whether it is New."""
    from backend.services import video_meta

    place = places.get(e["path"]) or {}
    info = video_meta.episode_info(e)
    loc = local_ep or {}
    fresh = since is not None and (e.get("seen") or 0) >= since and not place.get("finished")
    return item(e, places, country=country) | {
        "ep_title": e.get("title") or loc.get("title") or video_meta.episode_name(e) or "",
        # its own 16:9 picture (a cached frame, or one made while the drive is awake), not the show's poster
        "still_url": video_library.poster_url(e["path"], e.get("mtime_ns")),
        "secs": e.get("secs") or None,
        "aired": loc.get("aired") or info.get("aired", ""),
        "summary": loc.get("plot") or info.get("plot", ""),
        "new": bool(fresh and not (place.get("position") or 0)),
    }


def show(key: str, vis: list[Entry], places: Places, now: float | None = None) -> dict[str, Any] | None:
    """One show: its seasons (Specials last) with their episodes, and what to play next."""
    from backend.services import video_meta

    eps = _by_show(vis).get(key)
    if not eps:
        return None
    cc = _country()
    since = _new_since(eps, time.time() if now is None else now)
    local_show, local_eps = indexed_show_details(eps)
    seasons: dict[int, list[dict[str, Any]]] = {}
    for e in eps:
        seasons.setdefault(e.get("season") or 0, []).append(
            _episode(e, places, since, local_eps.get(e["path"]), country=cc)
        )
    nxt, how = _show_next(eps, places)
    first = eps[0]
    online_poster, rating, _backdrop = _online_fast(first, cc)
    online = video_meta.details(first) or {}
    local_bg = indexed_backdrop_url(first["path"], first.get("mtime_ns"), show_root=_show_root(first["path"]))
    return {
        "key": key,
        "name": first.get("show") or first["name"],
        "year": next((e.get("year") for e in eps if e.get("year")), None)
        or local_show.get("year")
        or online.get("online_year"),
        "poster_url": online_poster or video_library.poster_url(first["path"], first.get("mtime_ns")),
        "art": "poster" if online_poster or first.get("poster_file") is True else "frame",
        "backdrop_url": online.get("backdrop_url") or local_bg,
        "plot": local_show.get("plot") or online.get("plot") or "",
        "genres": local_show.get("genres") or online.get("genres") or [],
        "source": online.get("source") or "",
        "seasons": [
            {"season": s, "episodes": seasons[s]} for s in sorted(seasons, key=lambda s: 1000 if s == 0 else s)
        ],
        "next": item(nxt, places, country=cc) if nxt else None,
        "next_how": how,
        "rating": rating or local_show.get("rating"),
        "resolution": _resolution(eps),
    }


def next_up(vis: list[Entry], places: Places, now: float | None = None) -> list[dict[str, Any]]:
    """For each show the person finished an episode of in the last 60 days, the episode after it,
    unless that one is already started (it is in Continue watching then). The newest first."""
    cc = _country()
    since = (now or time.time()) - NEXT_UP_DAYS * 86400
    found: list[tuple[float, dict[str, Any]]] = []
    for eps in _by_show(vis).values():
        done = [
            ((places[e["path"]].get("updated") or 0), i)
            for i, e in enumerate(eps)
            if _done(places, e["path"]) and (places[e["path"]].get("updated") or 0) >= since
        ]
        if not done:
            continue
        when, last = max(done)
        nxt = _next_after(eps, places, last)
        if nxt and not _started(places, nxt["path"]):
            found.append((when, item(nxt, places, country=cc)))
    return [i for _w, i in sorted(found, key=lambda x: -x[0])]


def recent(vis: list[Entry], places: Places, limit: int = RECENT_MAX) -> list[dict[str, Any]]:
    """The videos Kiboto saw first most recently (not the files' own dates), newest first. Kept for
    one release beside new_shows / new_of, which Home reads now."""
    cc = _country()
    return [item(e, places, country=cc) for e in sorted(vis, key=lambda e: -(e.get("seen") or 0))[:limit]]


def _last_watched(eps: list[Entry], places: Places) -> Entry | None:
    """The show's episode the person played most recently (a mark alone is not playing)."""
    played = [e for e in eps if ((places.get(e["path"]) or {}).get("updated") or 0) > 0]
    return max(played, key=lambda e: places[e["path"]].get("updated") or 0) if played else None


def up_next(
    started: list[dict[str, Any]], vis: list[Entry], places: Places, now: float | None = None, limit: int = UP_NEXT_MAX
) -> list[dict[str, Any]]:
    """Home's Up next: one card per show, the films and home videos the person started as they are,
    the most recently watched first. A show with an episode in progress gives that episode; a show
    whose last watched episode was finished (in the last 60 days) gives the next one not watched
    (`next`: True). A card taken off the row (the hide mark) keeps its show off until the person
    watches one of its episodes again. `started` is the person's unfinished videos, newest first,
    already checked for what they may open (Continue watching)."""
    cc = _country()
    since = (now or time.time()) - NEXT_UP_DAYS * 86400
    by_show = _by_show(vis)
    off = set()
    for key, eps in by_show.items():
        last = _last_watched(eps, places)
        if last is not None and (places.get(last["path"]) or {}).get("hidden"):
            off.add(key)  # the show was taken off the row and not watched since
    found: list[tuple[float, dict[str, Any]]] = []
    shown: set[str] = set()
    for it in started:
        key = it.get("show_key") if it.get("kind") == "episode" else None
        if key and (key in shown or key in off):
            continue
        if key:
            shown.add(key)
        found.append((it.get("updated") or 0, it))
    for key, eps in by_show.items():
        if key in shown or key in off:
            continue
        last = _last_watched(eps, places)
        if last is None or not _done(places, last["path"]):
            continue
        when = places[last["path"]].get("updated") or 0
        if when < since:
            continue
        nxt = _next_after(eps, places, eps.index(last))
        if nxt and not _started(places, nxt["path"]) and not (places.get(nxt["path"]) or {}).get("hidden"):
            found.append((when, item(nxt, places, country=cc) | {"next": True}))
    found.sort(key=lambda x: -x[0])
    return [i for _w, i in found[:limit]]


def _se(e: Entry) -> dict[str, Any]:
    return {"season": e.get("season"), "episode": e.get("episode")}


def new_shows(vis: list[Entry], places: Places, limit: int = RECENT_MAX) -> list[dict[str, Any]]:
    """Home's New episodes: one card per show whose episodes Kiboto saw first recently, newest first:
    how many came together (those first seen within two weeks of the show's newest), the first and
    last of them, how many of those the person has not watched, and the show's picture (its cached
    poster, else the first episode's picture, never a frame of a new episode)."""
    cc = _country()
    groups = []
    for key, eps in _by_show(vis).items():
        newest = max((e.get("seen") or 0) for e in eps)
        batch = [e for e in eps if (e.get("seen") or 0) >= newest - NEW_BATCH_DAYS * 86400]
        first = eps[0]
        online_poster, rating, backdrop = _online_fast(first, cc)
        groups.append(
            {
                "key": key,
                "kind": "show",
                "name": first.get("show") or first["name"],
                "count": len(batch),
                "unwatched": sum(1 for e in batch if not _done(places, e["path"])),
                "first": _se(batch[0]),
                "last": _se(batch[-1]),
                "seen": newest,
                "poster_url": online_poster or video_library.poster_url(first["path"], first.get("mtime_ns")),
                "backdrop_url": backdrop,
                "art": "poster" if online_poster or first.get("poster_file") is True else "frame",
                "rating": rating,
            }
        )
    groups.sort(key=lambda g: -g["seen"])
    return groups[:limit]


def new_of(vis: list[Entry], places: Places, kind: str, limit: int = RECENT_MAX) -> list[dict[str, Any]]:
    """Home's New films or New home videos: the ones Kiboto saw first most recently, newest first."""
    cc = _country()
    mine = [e for e in vis if e["kind"] == kind]
    return [item(e, places, country=cc) for e in sorted(mine, key=lambda e: -(e.get("seen") or 0))[:limit]]


# --- folders inside folders -------------------------------------------------------------------------


def _within(path: str, folder: str) -> bool:
    return path.startswith(folder.rstrip("/") + "/")


def _folder_card(path: str, count: int, newest: Entry | None) -> dict[str, Any]:
    parent = path.rstrip("/").rsplit("/", 1)[0]
    return {
        "path": path,
        "name": path.rstrip("/").rsplit("/", 1)[-1] or path,
        "parent": parent.rsplit("/", 1)[-1] if parent else "",
        "count": count,
        "poster_url": video_library.poster_url(newest["path"], newest.get("mtime_ns")) if newest else None,
    }


def _cards(groups: dict[str, list[Entry]]) -> list[dict[str, Any]]:
    cards = [_folder_card(p, len(es), max(es, key=lambda e: e.get("seen") or 0)) for p, es in groups.items()]
    return sorted(cards, key=lambda c: _natural(c["name"]))


def roots(vis: list[Entry], places: Places, watched: list[str], readable: Callable[[str], bool]) -> list[dict]:
    """The top of the Folders section: each folder Kib reads that holds the person's videos, and
    for videos outside them (known from what the person watched) their own folders."""
    groups: dict[str, list[Entry]] = {}
    tops = sorted({w.rstrip("/") for w in watched if w}, key=len)
    for e in vis:
        top = next((w for w in tops if _within(e["path"], w)), e["folder"])
        groups.setdefault(top, []).append(e)
    known = {e["path"] for e in vis}
    for path in places:
        if path in known or not video_library.is_video(path) or video_library._left_out(path) or not readable(path):
            continue
        top = next((w for w in tops if _within(path, w)), path.rsplit("/", 1)[0])
        groups.setdefault(top, []).append({"path": path, "seen": 0, "mtime_ns": None})
    return _cards(groups)


def folder(path: str, vis: list[Entry], places: Places, readable: Callable[[str], bool]) -> dict[str, Any]:
    """One folder: the folders inside it that hold videos (at any depth) and its own videos."""
    cc = _country()
    base = path.rstrip("/") or "/"
    subs: dict[str, list[Entry]] = {}
    own: dict[str, dict[str, Any]] = {}
    for e in vis:
        if e["folder"] == base:
            own[e["path"]] = item(e, places, country=cc)
        elif _within(e["path"], base):
            nxt = e["path"][len(base.rstrip("/")) + 1 :].split("/", 1)[0]
            subs.setdefault(f"{base.rstrip('/')}/{nxt}", []).append(e)
    for p in places:  # videos the person watched there that the index doesn't know yet
        if p not in own and p.rsplit("/", 1)[0] == base and video_library.is_video(p):
            if not video_library._left_out(p) and readable(p):
                name = p.rsplit("/", 1)[-1]
                entry = {"path": p, "name": name, "kind": "home", "title": name, "home_by": "guess", "indexed": False}
                own[p] = item(entry, places, country=cc)
    items = sorted(own.values(), key=lambda i: _natural(i["name"]))
    return {"folders": _cards(subs), "items": items}


# --- search -----------------------------------------------------------------------------------------

_SEASON_WORD = re.compile(r"^(?:s|season|staffel|saison|temporada)(\d{1,2})(?:e(\d{1,3}))?$")


def _words(query: str) -> tuple[list[str], int | None, int | None]:
    season = episode = None
    rest = []
    for w in " ".join(str(query or "").lower().split())[:100].split():
        m = _SEASON_WORD.match(w)
        if m:
            season, episode = int(m.group(1)), int(m.group(2)) if m.group(2) else None
        else:
            rest.append(w)
    return rest, season, episode


def search(query: str, vis: list[Entry], places: Places) -> dict[str, list[dict[str, Any]]]:
    """Shows, films, episodes and home videos whose title, show name or file name hold the words;
    "office s2" finds the show and its second season's episodes."""
    cc = _country()
    words, season, episode = _words(query)
    out: dict[str, list[dict[str, Any]]] = {"shows": [], "films": [], "episodes": [], "home": []}
    if not words and season is None:
        return out
    shows_hit: set[str] = set()
    for e in vis:
        hay = f"{e['name']} {e.get('title') or ''} {e.get('show') or ''}".lower()
        if not all(w in hay for w in words):
            continue
        if season is not None and not (
            e["kind"] == "episode" and e.get("season") == season and (episode is None or e.get("episode") == episode)
        ):
            continue
        group = {"film": "films", "episode": "episodes", "home": "home"}[e["kind"]]
        if len(out[group]) < SEARCH_MAX:
            out[group].append(item(e, places, country=cc))
        if e["kind"] == "episode" and all(w in str(e.get("show") or "").lower() for w in words):
            shows_hit.add(e["show_key"])
    if shows_hit:
        out["shows"] = [s for s in shows(vis, places) if s["key"] in shows_hit][:SEARCH_MAX]
    return out


def _fts_words(query: str) -> str:
    words = re.findall(r"\w+", str(query or "").lower())[:8]
    return " ".join(f'chunk_text:"{w}"' for w in words)


def spoken(query: str, readable: Callable[[str], bool], where: video_library.Where, places: Places) -> list[dict]:
    """Videos whose spoken words (Kib's captions of them, when it made some) hold the words; none
    when Kib has not transcribed videos. Read from the index only."""
    from backend.services import video_catalog

    match = _fts_words(query)
    if not match:
        return []
    rows = video_library._rows(
        "SELECT DISTINCT f.canonical_path FROM rag_chunks_fts JOIN document_chunks c ON c.chunk_id = rag_chunks_fts.rowid"
        " JOIN indexed_files f ON f.file_id = c.file_id WHERE rag_chunks_fts MATCH ? AND f.modality = 'video'"
        " AND EXISTS (SELECT 1 FROM document_chunks t WHERE t.file_id = f.file_id"
        f" AND instr(t.chunk_text, 'Transcript of ') > 0) AND ({where[0]}) LIMIT ?",
        (match, *where[1], SPOKEN_MAX * 3),
    )
    cc = _country()
    out = []
    for (path,) in rows:
        e = video_catalog.by_path(path)
        if e and not e["left_out"] and readable(path):
            out.append(item(e, places, country=cc))
    return out[:SPOKEN_MAX]


# --- a film's details from the index (never the file) --------------------------------------------------

_PLOT = re.compile(r"(?:^|\n)Plot:\s*(.+?)(?:\n[A-Z][\w ]{1,20}:|\Z)", re.S)
_NFO_TAG = re.compile(r"<(title|plot|year|showtitle|premiered|aired|mpaa|genre|tagline)>(.*?)</\1>", re.S | re.I)
_SEASON_DIR = re.compile(r"^(?:season|staffel|saison|temporada|series)[ ._-]*\d+$|^s\d{1,2}$|^specials$", re.I)
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BACKDROP_NAMES = (
    "fanart.jpg",
    "fanart.jpeg",
    "fanart.png",
    "fanart.webp",
    "backdrop.jpg",
    "backdrop.jpeg",
    "backdrop.png",
    "backdrop.webp",
    "background.jpg",
    "background.png",
)


def _show_root(path: str) -> str | None:
    """The show's folder above a Season N folder (None if not inside a season subfolder)."""
    import os

    folder = os.path.dirname(path)
    base = os.path.basename(folder)
    parent = os.path.dirname(folder)
    if parent and parent != folder and _SEASON_DIR.match(base):
        return parent
    return None


def _parse_nfo_chunks(chunks: list[str]) -> dict[str, Any]:
    """Parse Kodi/Jellyfin .nfo XML tags from indexed text chunks into a clean dict."""
    import html

    out: dict[str, Any] = {}
    genres: list[str] = []
    for text in chunks:
        for tag, raw in _NFO_TAG.findall(text):
            key = tag.lower()
            val = html.unescape(raw).strip()
            if not val:
                continue
            if key == "genre":
                if val[:40] not in genres and len(genres) < 8:
                    genres.append(val[:40])
            elif key not in out:
                out[key] = val[:2000]
    if genres:
        out["genres"] = genres
    year_src = str(out.get("year") or out.get("premiered") or "")[:4]
    if year_src.isdigit() and year_src != "0000":
        out["year"] = int(year_src)
    else:
        out.pop("year", None)
    aired = str(out.get("aired") or "")[:10]
    if _DAY_RE.match(aired):
        out["aired"] = aired
    else:
        out.pop("aired", None)
    mpaa = str(out.get("mpaa") or "").strip()
    if mpaa:
        # Strip common "Rated " prefix from Kodi/Jellyfin NFOs (e.g. "Rated PG-13" -> "PG-13")
        cleaned = re.sub(r"^rated\s+", "", mpaa, flags=re.I).strip()[:12]
        if cleaned:
            out["rating"] = cleaned
    out.pop("mpaa", None)
    out.pop("premiered", None)
    return out


def indexed_backdrop_path(path: str, show_root: str | None = None) -> str | None:
    """An indexed fanart/backdrop image beside the video or in its show folder (index only, no disk)."""
    import os

    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0].lower()
    folders = [folder] + ([show_root] if show_root and show_root != folder else [])
    marks = ",".join("?" * len(folders))
    rows = video_library._rows(
        f"SELECT canonical_path, parent_dir, file_name FROM indexed_files"
        f" WHERE parent_dir IN ({marks}) AND lower(file_ext) IN ('.jpg', '.jpeg', '.png', '.webp') LIMIT 100",
        tuple(folders),
    )
    by_folder: dict[str, dict[str, str]] = {}
    for cpath, pdir, fname in rows:
        by_folder.setdefault(str(pdir), {})[str(fname).lower()] = str(cpath)
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        folder_files = by_folder.get(folder, {})
        hit = folder_files.get(f"{stem}-fanart{ext}") or folder_files.get(f"{stem}-backdrop{ext}")
        if hit:
            return hit
    for where in folders:
        files = by_folder.get(where, {})
        for candidate in _BACKDROP_NAMES:
            if candidate in files:
                return files[candidate]
    return None


def indexed_backdrop_url(path: str, mtime_ns: int | None = None, show_root: str | None = None) -> str | None:
    """Serve URL for an indexed local backdrop image (None when no local fanart is indexed)."""
    found = indexed_backdrop_path(path, show_root=show_root)
    return video_library.backdrop_url(path, mtime_ns) if found else None


def indexed_details(path: str) -> dict[str, Any]:
    """Title, year, plot, genres, rating and air date as Kib read them from the video's .nfo (and
    tvshow.nfo above a season folder) when it indexed the folder ({} when it did not): read from
    the index, so a sleeping drive stays asleep."""
    import os

    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0]
    root = _show_root(path)
    candidates = [path, f"{folder}/{stem}.nfo", f"{folder}/movie.nfo", f"{folder}/tvshow.nfo"]
    if root:
        candidates.append(f"{root}/tvshow.nfo")
    marks = ",".join("?" * len(candidates))
    rows = video_library._rows(
        f"SELECT f.canonical_path, c.chunk_text FROM indexed_files f JOIN document_chunks c ON c.file_id = f.file_id"
        f" WHERE f.canonical_path IN ({marks}) ORDER BY c.chunk_index LIMIT 30",
        tuple(candidates),
    )
    by_path: dict[str, list[str]] = {}
    for where, text in rows:
        by_path.setdefault(str(where), []).append(str(text or ""))
    # Merge show-level tvshow.nfo first, then item-specific .nfo (item wins over show)
    out: dict[str, Any] = {}
    for show_nfo in ([f"{root}/tvshow.nfo"] if root else []) + [f"{folder}/tvshow.nfo"]:
        if show_nfo in by_path:
            parsed = _parse_nfo_chunks(by_path[show_nfo])
            for k, v in parsed.items():
                if k != "title":  # never overwrite an episode's title with tvshow.nfo's show title
                    out.setdefault(k, v)
    for item_nfo in (f"{folder}/{stem}.nfo", f"{folder}/movie.nfo"):
        if item_nfo in by_path:
            out.update(_parse_nfo_chunks(by_path[item_nfo]))
            break
    if path in by_path:
        for text in by_path[path]:
            m = _PLOT.search(text)
            if m:
                out["plot"] = m.group(1).strip()[:2000]
                break
    return out


def indexed_show_details(eps: list[Entry]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Batched index lookup of tvshow.nfo and every episode's .nfo for a show page (zero disk touch)."""
    import os

    if not eps:
        return {}, {}
    show_nfos: list[str] = []
    ep_nfo_to_video: dict[str, str] = {}
    for e in eps:
        folder, name = os.path.split(e["path"])
        stem = os.path.splitext(name)[0]
        ep_nfo_to_video[f"{folder}/{stem}.nfo"] = e["path"]
        root = _show_root(e["path"])
        for cand in ([f"{root}/tvshow.nfo"] if root else []) + [f"{folder}/tvshow.nfo"]:
            if cand not in show_nfos:
                show_nfos.append(cand)
    wanted_paths = (show_nfos + list(ep_nfo_to_video.keys()))[:400]
    if not wanted_paths:
        return {}, {}
    marks = ",".join("?" * len(wanted_paths))
    rows = video_library._rows(
        f"SELECT f.canonical_path, c.chunk_text FROM indexed_files f JOIN document_chunks c ON c.file_id = f.file_id"
        f" WHERE f.canonical_path IN ({marks}) ORDER BY c.chunk_index LIMIT 600",
        tuple(wanted_paths),
    )
    by_path: dict[str, list[str]] = {}
    for where, text in rows:
        by_path.setdefault(str(where), []).append(str(text or ""))
    show_meta: dict[str, Any] = {}
    for cand in show_nfos:
        if cand in by_path:
            show_meta = _parse_nfo_chunks(by_path[cand])
            break
    ep_meta: dict[str, dict[str, Any]] = {}
    for nfo_path, video_path in ep_nfo_to_video.items():
        if nfo_path in by_path:
            ep_meta[video_path] = _parse_nfo_chunks(by_path[nfo_path])
    return show_meta, ep_meta


def provided_details(it: dict[str, Any]) -> dict[str, Any]:
    """What the details providers add for an item ({} while there are none)."""
    found: dict[str, Any] = {}
    for provider in DETAILS_PROVIDERS:
        try:
            extra = provider(it)
        except (ArithmeticError, AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError):
            # a provider never breaks the detail page
            ignored("backend.services.video_sections.provided_details")
            continue
        if extra:
            found.update({k: v for k, v in extra.items() if k not in found})
    return found
