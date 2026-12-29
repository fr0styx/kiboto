"""The Videos app: its home (Up next, new episodes, films and home videos, the person's lists), the
sections (Films, TV shows and a show's seasons, Home videos, folders inside folders), a film's
detail page, a search by title and show name, and the Library view (which folders feed Videos and
how reading them goes), all read from Kib's index and the watch-progress database without listing a
folder or opening a video; posters that never wake a sleeping drive; and captions made by Kib on
request (P1).

backend/services/video_library.py, video_catalog.py, video_sections.py, video_sources.py and
auto_captions.py do the work; marks and lists are in videos_lists.py."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from backend.auth import KIB_MANAGE, AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError, said
from backend.ignored_errors import ignored
from backend.services import (
    ai_access,
    auto_captions,
    video_catalog,
    video_intros,
    video_library,
    video_lists,
    video_ratings,
    video_sections,
    video_sources,
    watch_progress,
)
from backend.services.path_access import indexed_path_checker

router = APIRouter(tags=["Videos"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
LIST_PREVIEW = 20


def _user(principal: AuthenticatedPrincipal) -> str:
    return (principal.username or "").lower()


def clean_path(path: str) -> str:
    norm = os.path.normpath(str(path or "")).replace("\\", "/")
    if not norm.startswith("/") or "\x00" in norm:
        raise HTTPException(status_code=400, detail="An absolute path is needed")
    return norm


def can_manage(principal: AuthenticatedPrincipal) -> bool:
    """Whether the person chooses the folders Kib reads (and so what feeds Videos)."""
    return bool(principal.is_system or principal.has_any_scope(KIB_MANAGE))


def allowed(principal: AuthenticatedPrincipal, item: dict[str, Any]) -> bool:
    """Whether an item may be shown to this person beyond their folder rights: their age limit,
    when an administrator gave them one (video_ratings.py; everyone else sees what folders allow)."""
    check = video_ratings.gate(_user(principal))
    return check is None or check(item)


def _visible(principal: AuthenticatedPrincipal, readable: Any) -> list[dict[str, Any]]:
    """The videos of the index this person may open and, with an age limit, may watch."""
    vis = video_catalog.visible(readable)
    check = video_ratings.gate(_user(principal))
    return vis if check is None else [e for e in vis if check(e)]


def places_for(principal: AuthenticatedPrincipal) -> video_sections.Places:
    """Where the person stopped in each video; with an age limit, only in videos they may watch."""
    places = video_library.places(_user(principal))
    check = video_ratings.gate(_user(principal))
    if check is None:
        return places
    return {p: v for p, v in places.items() if check(video_sections.entry_for(p))}


def _continue(principal: AuthenticatedPrincipal, readable: Any, places: video_sections.Places) -> list[dict[str, Any]]:
    rows = watch_progress.recent_unfinished(_user(principal), readable, 20)
    out = []
    for r in rows:
        if video_library.is_video(r["path"]) and allowed(principal, video_sections.entry_for(r["path"])):
            it = video_sections.item(video_sections.entry_for(r["path"]), places)
            out.append({**it, **{k: r[k] for k in ("position", "duration", "finished", "updated")}})
    return out


def _list_items(
    principal: AuthenticatedPrincipal, readable: Any, places: video_sections.Places, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        path = row["path"]
        if not video_library.is_video(path) or video_library._left_out(path) or not readable(path):
            continue
        it = video_sections.item(video_sections.entry_for(path), places)
        if allowed(principal, it):
            out.append({**it, "added": row.get("added")})
    return out


def lists_for(principal: AuthenticatedPrincipal, readable: Any, places: video_sections.Places, preview: int = 0):
    """My list and the family lists, each with only the videos this person may open."""
    adult = video_lists.adult(principal.role_id)
    out = []
    for lst in video_lists.lists(_user(principal)):
        items = _list_items(principal, readable, places, lst["items"])
        out.append(
            {
                "id": lst["id"],
                "name": lst["name"],
                "family": lst["family"],
                "count": len(items),
                "can_edit": adult or not lst["family"],
                "items": items[:preview] if preview else items,
            }
        )
    return out


def _with_plot(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The first Up next card (Home's banner) with its plot, when TMDb or the video's .nfo gave one."""
    if not items:
        return items
    first = items[0]
    plot = video_sections.provided_details(first).get("plot")
    plot = plot or video_sections.indexed_details(first["path"]).get("plot")
    return [{**first, "plot": str(plot or "")[:400]}, *items[1:]]


_HOME_CACHE_MAX = 16
_SECTION_CACHE_MAX = 16
_CACHE_TTL_S = 60.0
_CACHE_LOCK = threading.Lock()
_HOME_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_SECTION_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()


def forget_response_cache() -> None:
    """Clears cached /videos/home and /videos/section payloads (tests)."""
    with _CACHE_LOCK:
        _HOME_CACHE.clear()
        _SECTION_CACHE.clear()


def _clone_payload(val: Any) -> Any:
    if isinstance(val, dict):
        return {k: _clone_payload(x) for k, x in val.items()}
    if isinstance(val, list):
        return [_clone_payload(x) for x in val]
    return val


def _stat_stamp(path: str) -> tuple[int, int] | None:
    if not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _progress_stamp() -> Any:
    db = watch_progress.db_path()
    file_stamp = (_stat_stamp(db), _stat_stamp(db + "-wal"), id(watch_progress.places), id(video_lists.lists))
    if not os.path.exists(db):
        return (file_stamp, None)
    try:
        conn = watch_progress.connect()
        try:
            row = conn.execute(
                "SELECT"
                " (SELECT COUNT(*) || ':' || COALESCE(MAX(updated), 0) FROM progress),"
                " (SELECT COUNT(*) || ':' || COALESCE(MAX(updated), 0) || ':' || COALESCE(SUM(hidden), 0) FROM marks),"
                " (SELECT COUNT(*) || ':' || COALESCE(MAX(updated), 0) FROM video_lists),"
                " (SELECT COUNT(*) || ':' || COALESCE(MAX(added), 0) FROM video_list_items),"
                " (SELECT COUNT(*) || ':' || COALESCE(MAX(seen), 0) FROM first_seen),"
                # Even six recent timestamps overflow SUM(mtime_ns). Keep seconds and the
                # remainder separate so a one-nanosecond edit still changes the cache key.
                " (SELECT COUNT(*) || ':' || COALESCE(SUM(mtime_ns / 1000000000), 0)"
                " || ':' || COALESCE(SUM(mtime_ns % 1000000000), 0) FROM video_sizes)"
            ).fetchone()
        finally:
            conn.close()
        return (file_stamp, tuple(row) if row else None)
    except (sqlite3.Error, OSError):
        ignored("backend.api.videos._progress_stamp")
        return (file_stamp, time.monotonic_ns())


def _cache_stamp(principal: AuthenticatedPrincipal) -> tuple[Any, ...]:
    from backend import config, encrypted_places
    from backend.services import path_access, video_meta, video_online

    data_dir = config.DATA_DIR
    enc_file = encrypted_places._file()
    entries = video_catalog.entries()
    idx_path = video_library.index_path()
    meta_db = os.path.join(video_meta.cache_dir(), "meta.db")
    meta_rows = video_meta.rows()
    limit = video_ratings.limit_for(_user(principal))
    return (
        data_dir,
        path_access.who_key(principal),
        can_manage(principal),
        (id(entries), len(entries)),
        idx_path,
        _stat_stamp(idx_path),
        _stat_stamp(idx_path + "-wal"),
        _stat_stamp(video_catalog.kinds_file()),
        tuple(sorted(video_catalog.folder_kinds().items())),
        _stat_stamp(os.path.join(data_dir, "videos_ratings.json")),
        json.dumps(limit, sort_keys=True) if limit is not None else None,
        _stat_stamp(os.path.join(data_dir, "videos_online.json")),
        video_online.country(),
        _stat_stamp(os.path.join(data_dir, "media_folder_apps.json")),
        _stat_stamp(os.path.join(data_dir, "share_access.json")),
        _stat_stamp(os.path.join(data_dir, "groups.json")),
        enc_file,
        _stat_stamp(enc_file),
        tuple(sorted(encrypted_places.roots())),
        _progress_stamp(),
        _stat_stamp(meta_db),
        _stat_stamp(meta_db + "-wal"),
        id(meta_rows),
        id(indexed_path_checker),
        id(video_catalog.visible),
        id(video_ratings.gate),
        id(video_meta.for_entry),
        id(video_meta.certs_for),
        id(video_meta.episode_name),
    )


def _cache_get(cache: OrderedDict[tuple[Any, ...], dict[str, Any]], key: tuple[Any, ...]) -> dict[str, Any] | None:
    now = time.monotonic()
    with _CACHE_LOCK:
        entry = cache.get(key)
        if entry is None:
            return None
        if now - entry["ts"] > _CACHE_TTL_S:
            cache.pop(key, None)
            return None
        cache.move_to_end(key)
        return entry


def _cache_put(
    cache: OrderedDict[tuple[Any, ...], dict[str, Any]], key: tuple[Any, ...], entry: dict[str, Any], max_items: int
) -> None:
    entry["ts"] = time.monotonic()
    with _CACHE_LOCK:
        cache[key] = entry
        cache.move_to_end(key)
        while len(cache) > max_items:
            cache.popitem(last=False)


@router.get("/videos/home", dependencies=[READ])
def videos_home(
    legacy: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Home's rows ({up_next, new_shows, new_films, new_home, lists, counts, status, indexed, why,
    can_manage, limited}): `up_next` has one card per show (an episode in progress, or the next one
    with `next` set), the first with its `plot` for the banner; `new_shows` groups new episodes by
    show; `counts` says how many films, shows and home videos there are (empty sections are hidden);
    `status` is the library line (folders, videos, folders whose drive sleeps, reading); `why` says
    why there is nothing yet (kib_off, no_folders, reading, not_read, no_videos) or is "".
    Pass `?legacy=1` to also include the superseded `continue`, `next_up`, and `recent` rows."""
    home_key = ("home", bool(legacy), *_cache_stamp(principal))
    cached = _cache_get(_HOME_CACHE, home_key)
    readable = indexed_path_checker(principal)
    if cached is not None:
        out = _clone_payload(cached["payload"])
        vis_len = cached["vis_len"]
        out["status"] = video_sources.status(readable, can_manage(principal), vis_len)
        out["indexed"] = video_library.indexed()
        out["why"] = video_sources.why(readable, vis_len)
        return out
    places = places_for(principal)
    vis = _visible(principal, readable)
    started = _continue(principal, readable, places)
    out = {
        "up_next": _with_plot(video_sections.up_next(started, vis, places)),
        "new_shows": video_sections.new_shows(vis, places),
        "new_films": video_sections.new_of(vis, places, "film"),
        "new_home": video_sections.new_of(vis, places, "home"),
        "status": video_sources.status(readable, can_manage(principal), len(vis)),
        "lists": lists_for(principal, readable, places, LIST_PREVIEW),
        "counts": video_sections.counts(vis),
        "indexed": video_library.indexed(),
        "why": video_sources.why(readable, len(vis)),
        "can_manage": can_manage(principal),
        "can_make_lists": video_lists.adult(principal.role_id),
        "limited": _limited(principal),
    }
    if legacy:
        out["continue"] = started
        out["next_up"] = video_sections.next_up(vis, places)
        out["recent"] = video_sections.recent(vis, places)
    _cache_put(_HOME_CACHE, home_key, {"payload": _clone_payload(out), "vis_len": len(vis)}, _HOME_CACHE_MAX)
    return out


def _limited(principal: AuthenticatedPrincipal) -> bool:
    """Whether an age limit hides some videos from this person (the page says so)."""
    return video_ratings.limit_for(_user(principal)) is not None


MAX_SECTION_PAGE = 1000


@router.get("/videos/section", dependencies=[READ])
def videos_section(
    kind: Literal["films", "shows", "home"],
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int | None, Query(ge=1, le=MAX_SECTION_PAGE)] = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """One section: films ({items}), TV shows ({shows}) or home videos ({items}, newest month first);
    `limited` says an age limit hides some videos from this person. With `limit`, one page of them
    from `offset` (A11-PERF-11), with `total` and `next_offset` (None after the last page); without
    it, all of them as before."""
    sec_key = ("section", kind, *_cache_stamp(principal))
    cached = _cache_get(_SECTION_CACHE, sec_key)
    row_key = "shows" if kind == "shows" else "items"
    if cached is not None:
        rows = cached["rows"]
        limited = cached["limited"]
        return {
            "kind": kind,
            row_key: _clone_payload(_paged(rows, offset, limit)),
            "limited": limited,
            **_pages(rows, offset, limit),
        }
    readable = indexed_path_checker(principal)
    places = places_for(principal)
    vis = _visible(principal, readable)
    if kind == "shows":
        rows = video_sections.shows(vis, places)
    else:
        rows = video_sections.films(vis, places) if kind == "films" else video_sections.home_videos(vis, places)
        rows = [i for i in rows if allowed(principal, i)]
    limited = _limited(principal)
    _cache_put(_SECTION_CACHE, sec_key, {"rows": _clone_payload(rows), "limited": limited}, _SECTION_CACHE_MAX)
    return {
        "kind": kind,
        row_key: _paged(rows, offset, limit),
        "limited": limited,
        **_pages(rows, offset, limit),
    }


def _paged(found: list[Any], offset: int, limit: int | None) -> list[Any]:
    return found if limit is None else found[offset : offset + limit]


def _pages(found: list[Any], offset: int, limit: int | None) -> dict[str, Any]:
    """total and next_offset of a section asked a page at a time (nothing when asked whole)."""
    if limit is None:
        return {}
    nxt = offset + limit
    return {"total": len(found), "offset": offset, "next_offset": nxt if nxt < len(found) else None}


@router.get("/videos/show", dependencies=[READ])
def videos_show(key: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """One TV show: its seasons with their episodes and what to play next ({key, name, seasons:
    [{season, episodes}], next, next_how})."""
    from backend.services import video_meta

    readable = indexed_path_checker(principal)
    found = video_sections.show(key, _visible(principal, readable), places_for(principal))
    if found is None:
        raise HTTPException(status_code=404, detail="No such show")
    if not found.get("source"):
        video_meta.prioritize(f"show|{key}")
    return found


@router.get("/videos/folder", dependencies=[READ])
def videos_folder(path: str = "", principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """A folder's videos and the folders inside it that hold videos ({path, name, items, folders,
    kind, can_manage}); without a path, the top folders. No folder is listed, so its drive stays
    asleep."""
    readable = indexed_path_checker(principal)
    places = places_for(principal)
    vis = _visible(principal, readable)
    manage = can_manage(principal)
    if not path:
        watched = video_sources.kib_config().get("watched_paths") or []
        folders = video_sections.roots(vis, places, [str(w) for w in watched], readable)
        return {"path": "", "name": "", "items": [], "folders": folders, "kind": "auto", "can_manage": manage}
    folder = clean_path(path)
    if not readable(folder):
        raise HTTPException(status_code=404, detail="No such folder")
    found = video_sections.folder(folder, vis, places, readable)
    kind = video_catalog.folder_kinds().get(folder.rstrip("/"), "auto")
    return {"path": folder, "name": folder.rsplit("/", 1)[-1] or folder, **found, "kind": kind, "can_manage": manage}


@router.get("/videos/item", dependencies=[READ])
def videos_item(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """A film's or episode's detail page ({item, folder, lists, asleep, details}): what the index
    and the person's records hold, and whether its drive sleeps (then the page says the file's
    tracks show once it is awake). `details` holds the title, year and plot Kib read from its .nfo,
    and what TMDb gave (poster_url, backdrop_url, plot, genres, certs, source: "tmdb") when the
    household turned online details on; .nfo values win. `subtitles_online` says whether subtitles
    can be searched online. `offline` is the person's copy to watch offline and its job ({copy,
    job}), null while an administrator has those copies off. `intro` is where Skip intro jumps from and
    to ({start, end, source: "marked" | "found"}) or null. Nothing is read from the video's drive."""
    target = clean_path(path)
    readable = indexed_path_checker(principal)
    if not video_library.is_video(target) or video_library._left_out(target) or not readable(target):
        raise HTTPException(status_code=404, detail="No such video")
    places = places_for(principal)
    entry = video_sections.entry_for(target)
    it = video_sections.item(entry, places)
    if not allowed(principal, it):
        raise HTTPException(status_code=404, detail="No such video")
    from backend.services import video_meta, video_sizes

    online = video_sections.provided_details(it)
    local = video_sections.indexed_details(target)
    ep_info = video_meta.episode_info(entry) if entry.get("kind") == "episode" else {}
    # local .nfo wins, then episode info, then show/film online
    details = {**online, **{k: v for k, v in ep_info.items() if v}, **local}
    if not details.get("backdrop_url"):
        local_bg = video_sections.indexed_backdrop_url(
            target, entry.get("mtime_ns"), show_root=video_sections._show_root(target)
        )
        if local_bg:
            details["backdrop_url"] = local_bg
    if not it.get("rating") and details.get("rating"):
        it["rating"] = details["rating"]
    res_label = video_sizes.label(entry.get("w"), entry.get("h")) if entry.get("w") else ""
    if res_label and not details.get("resolution"):
        details["resolution"] = res_label
    if not online.get("source"):
        video_meta.prioritize(entry)
    return {
        "item": it,
        "folder": target.rsplit("/", 1)[0],
        "known": video_catalog.by_path(target) is not None,
        "lists": video_lists.containing(_user(principal), target),
        "asleep": video_library.asleep(target),
        "details": details,
        "subtitles_online": _subtitles_on(principal),
        "offline": _offline(principal, target),
        "intro": video_intros.intro_for(target),
    }


def _offline(principal: AuthenticatedPrincipal, target: str) -> dict[str, Any] | None:
    from backend.services import video_offline

    return video_offline.state(_user(principal), target) if video_offline.enabled() else None


def _subtitles_on(principal: AuthenticatedPrincipal) -> bool:
    """Whether the page offers "Find subtitles online" (the person's own account or the household's)."""
    from backend.api.files.media_player import search_on

    return search_on(principal.username or "")


@router.get("/videos/search", dependencies=[READ])
def videos_search(q: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The person's videos whose title, show name or file name hold the words, grouped ({groups:
    {shows, films, episodes, home}, items, spoken}); `spoken` holds videos whose spoken words hold
    them, when Kib made captions of videos and the person may use Kib."""
    readable = indexed_path_checker(principal)
    places = places_for(principal)
    vis = _visible(principal, readable)
    known = {e["path"] for e in vis}
    watched_only = [  # videos the person played that the index doesn't know
        video_sections.entry_for(p)
        for p in places
        if p not in known and video_library.is_video(p) and not video_library._left_out(p) and readable(p)
    ]
    groups = video_sections.search(q, vis + watched_only, places)
    for name in ("films", "episodes", "home"):
        groups[name] = [i for i in groups[name] if allowed(principal, i)]
    spoken: list[dict[str, Any]] = []
    if video_library.indexed() and ai_access.allowed(principal, video_sources.kib_config(), "search"):
        where = video_library.access_clause(principal, "f")
        spoken = [i for i in video_sections.spoken(q, readable, where, places) if allowed(principal, i)]
    return {"groups": groups, "items": groups["films"] + groups["episodes"] + groups["home"], "spoken": spoken}


@router.get("/videos/library", dependencies=[READ])
def videos_library(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Where the videos come from: the folders Kib reads (for Videos, Photos and search together)
    with each one's number of videos, state (reading, waiting for its drive, ok), last read and
    files it could not read; the folders it never reads; its reading progress; and why there is
    nothing yet. People who don't manage Kib see only folders they may open, and can't change them.
    No drive is woken. `can_set_online` and `can_set_limits` say whether the person may set the
    household's online services and people's age limits (Videos P2). For the person's own part of
    Video settings: `adult` (kids and guests can't keep their own online keys, make family lists or
    start Watch together) and `my_limit`, the age limit an administrator set for them, or null.
    `offline_on` says whether copies to watch offline are on (GET /api/videos/offline lists them).
    `intros` ({on, ready, found, marked}) is finding intros, for those who set the online services."""
    from backend.services import video_offline

    config = bool(principal.is_system or principal.has_any_scope("system:config"))
    return {
        **video_sources.library(indexed_path_checker(principal), can_manage(principal)),
        "can_set_online": config,
        "can_set_limits": bool(principal.is_system or principal.has_any_scope("users:write")),
        "adult": video_lists.adult(principal.role_id),
        "my_limit": video_ratings.own_limit(_user(principal)),
        "offline_on": video_offline.enabled(),
        "intros": video_intros.public() if config else None,
    }


class FolderKindIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    kind: Literal["auto", "films", "shows", "home"]


@router.put("/videos/library/kind", dependencies=[Depends(require_scope(KIB_MANAGE))])
def put_folder_kind(body: FolderKindIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What a folder holds, when Kiboto's guess from the names is wrong: films, TV shows, home
    videos, or auto (guess again). For the folder and every folder inside it. Kept in the data
    folder; no video file is touched."""
    folder = clean_path(body.path)
    if not indexed_path_checker(principal)(folder):
        raise HTTPException(status_code=404, detail="No such folder")
    return {"kinds": video_catalog.set_folder_kind(folder, body.kind)}


def _render_poster(
    path: str, principal: AuthenticatedPrincipal, kind: Literal["poster", "backdrop"] = "poster"
) -> bytes | None:
    from backend.api.files.media_player import readable_file
    from backend.services import media_art

    target = readable_file(path, principal)
    limit = 1280 if kind == "backdrop" else video_library.POSTER_SIZE
    return media_art.render(target, kind, limit, principal.username or "")


@router.get("/videos/poster", dependencies=[READ])
async def videos_poster(
    path: str,
    request: Request,
    v: str | None = None,
    kind: Literal["poster", "backdrop"] = "poster",
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A video's poster or local backdrop as WebP. While its drive sleeps only a picture already in
    the cache is given (404 otherwise, and the app shows a plain card), so the drive stays asleep.
    The age limit is checked from Kib's index first, asleep or awake (403 over the limit)."""
    from backend.api.files.media_player import check_rating

    norm = clean_path(path)
    if not indexed_path_checker(principal)(norm):
        raise HTTPException(status_code=404, detail="No picture for this file")
    await asyncio.to_thread(check_rating, norm, principal)
    if await asyncio.to_thread(video_library.asleep, norm):
        if kind == "backdrop":
            bg_path = await asyncio.to_thread(
                video_sections.indexed_backdrop_path, norm, video_sections._show_root(norm)
            )
            data = await asyncio.to_thread(video_library.cached_backdrop, bg_path)
        else:
            data = await asyncio.to_thread(video_library.cached_poster, norm)
        cache = "private, max-age=300"
    else:
        data = await asyncio.to_thread(_render_poster, norm, principal, kind)
        cache = "private, max-age=31536000, immutable" if v else "private, max-age=3600"
    if data is None:
        raise HTTPException(status_code=404, detail="No picture for this file")
    etag = '"' + hashlib.md5(data, usedforsecurity=False).hexdigest() + '"'
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
    return Response(content=data, media_type="image/webp", headers={"ETag": etag, "Cache-Control": cache})


# --- captions made by Kib (P1) ------------------------------------------------------------------


class CaptionsIn(BaseModel):
    path: str
    language: str = Field(default="", max_length=10)


def _film(path: str, principal: AuthenticatedPrincipal) -> str:
    from backend.api.files.media_player import readable_file

    target = readable_file(path, principal)
    if not video_library.is_video(target):
        raise ApiError(415, "Not a video", "not_a_video", text=said("captions_not_video"))
    return target


def _why_not(principal: AuthenticatedPrincipal) -> str:
    """Why this person may not have Kib make captions (off_for_you, no_server, not_here: the speech
    server is not on this NAS), or "" when they may."""
    if not ai_access.allowed(principal):
        return "off_for_you"
    return auto_captions.why_not()


@router.get("/videos/captions", dependencies=[READ])
def captions_state(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Whether Kib can make captions for this film for this person ({available, why}) and the
    film's captions job, if they asked for one ({job: {id, status, percent, language, sidecar,
    error, error_key} | null})."""
    target = _film(path, principal)
    why = _why_not(principal)
    return {"available": not why, "why": why, "job": auto_captions.state(target, _user(principal))}


def _saver(target: str, principal: AuthenticatedPrincipal) -> auto_captions.Saver:
    from backend.api.files.media_player import save_subtitle

    return lambda data, language: save_subtitle(target, data, language, principal)


@router.post("/videos/captions", dependencies=[READ], status_code=202)
def captions_start(body: CaptionsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Asks Kib to make captions for a film now, as a background job (Jobs centre); when done they
    are saved as name.<language>.srt next to it, or in the person's data folder when they can't
    write there. Only for people who may use Kib, and only when Kib has a speech model on this NAS."""
    target = _film(body.path, principal)
    if not ai_access.allowed(principal):
        ai_access.log_request(principal, "captions", "", False, "refused")
        raise ApiError(403, "Kib is turned off for your account.", "ai_off_for_role", text=said("captions_kib_off"))
    try:
        job = auto_captions.start(target, _user(principal), body.language, _saver(target, principal))
    except auto_captions.Refused as e:
        raise ApiError(409, str(e), e.key, text=said(e.key)) from e
    ai_access.log_request(principal, "captions", "", False, "answered")
    return {"job": job}


@router.delete("/videos/captions", dependencies=[READ])
def captions_cancel(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Stops the person's captions job for this film."""
    target = _film(path, principal)
    if not auto_captions.cancel(target, _user(principal)):
        raise HTTPException(status_code=404, detail="No captions are being made for this film")
    return {"status": "cancelling"}
