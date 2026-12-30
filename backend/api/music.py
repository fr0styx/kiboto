"""First-party Music web app API (/api/music/*).

Zero-wake SQLite-backed library browse, search, album/artist views, playlists CRUD, starring,
scrobbling, LRCLIB synced/plain lyrics, cached cover art, and Range-capable audio streaming.

Every endpoint enforces the signed-in person's folder rights, private Music folder isolation,
and kids' Hide-explicit rules through the same View/readable pipeline as /rest/ (subsonic.py).
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.errors import ApiError, SaidError
from backend.services import (
    cast,
    cast_session,
    music_extras,
    music_folders,
    music_library,
    music_now,
    music_phones,
    music_stream,
)
from backend.services import subsonic_view as sv

router = APIRouter(prefix="/music", tags=["Music"])
READ = [Depends(require_scope("shares:read", "storage:read", "system:view"))]
NATIVE_WEB_SUFFIXES = frozenset({"mp3", "flac", "m4a", "aac", "ogg", "oga", "opus", "wav"})
MAX_PAGE = 200
ALBUM_SORTS = frozenset(
    {"newest", "alphabeticalByName", "alphabeticalByArtist", "frequent", "recent", "starred", "random", "byGenre"}
)


class StarBody(BaseModel):
    starred: bool | None = Field(None, description="Explicit star state; omit to toggle")


class TrackCastBody(BaseModel):
    device: str = Field(..., min_length=1, max_length=40)
    start: float = Field(default=0.0, ge=0, le=7 * 24 * 3600)


class ScrobbleBody(BaseModel):
    submission: bool = Field(True, description="True to record a completed play; False for now-playing only")


class PlaylistCreateBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    comment: str = Field("", max_length=500)
    song_ids: list[str] = Field(default_factory=list)


class PlaylistUpdateBody(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    comment: str | None = Field(None, max_length=500)
    song_ids: list[str] | None = None
    add_song_ids: list[str] | None = None
    remove_indexes: list[int] | None = None
    shared: bool | None = None


def _is_admin(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal.is_system or principal.has_any_scope("system:config"))


def _person(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    if not music_phones.is_on():
        raise ApiError(404, "Kiboto's music server is off.", "music_server_off")
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "This account cannot use the Music library.", "music_forbidden")
    return {
        "user_id": principal.user_id,
        "username": principal.username,
        "role_id": principal.role_id,
        "role_scopes": list(principal.scopes),
    }


def _ctx(principal: AuthenticatedPrincipal) -> tuple[dict[str, Any], sv.View, sv.Mine]:
    person = _person(principal)
    readable = music_phones.readable(person)
    view = sv.library_for(person, readable)
    mine = sv.Mine(str(person["user_id"]), extras=music_phones.extras_on(person))
    return person, view, mine


def _track_out(s: sv.Song, mine: sv.Mine) -> dict[str, Any]:
    more = s.more_d
    plays_row = mine.plays.get(s.id)
    return {
        "id": s.id,
        "title": s.title,
        "artist": s.artist or s.album_artist or sv.UNKNOWN_ARTIST,
        "artist_id": s.artist_id,
        "album": s.album or sv.UNKNOWN_ALBUM,
        "album_id": s.album_id,
        "track": s.track,
        "disc": s.disc,
        "year": s.year,
        "genre": s.genre or "",
        "genres": list(s.genre_list),
        "duration": int(s.duration),
        "bitrate": s.bitrate or 0,
        "suffix": s.suffix,
        "size": s.size,
        "cover_id": s.cover_id or (s.album_id if mine.extras else "") or "",
        "starred": s.id in mine.stars,
        "play_count": plays_row[0] if plays_row else 0,
        "rating": mine.ratings.get(s.id, 0),
        "replay_gain": more.get("replay_gain") or None,
        "explicit": s.explicit or "",
    }


def _album_out(view: sv.View, al: sv.Album, mine: sv.Mine) -> dict[str, Any]:
    lib = view.lib
    whole = view.counts[al.idx] == len(al.songs)
    songs = [lib.songs[i] for i in al.songs] if whole else view.songs_of(al)
    return {
        "id": al.id,
        "name": al.name,
        "artist": al.artist,
        "artist_id": al.artist_id,
        "cover_id": al.cover or (al.id if mine.extras else "") or "",
        "song_count": len(songs),
        "duration": al.duration if whole else int(sum(s.duration for s in songs)),
        "year": al.year or None,
        "genre": al.genre or "",
        "starred": al.id in mine.stars,
        "added": al.added,
        "compilation": al.compilation,
    }


def _artist_out(view: sv.View, ar: sv.Artist, mine: sv.Mine) -> dict[str, Any]:
    albums = view.albums_of(ar)
    cover = next((a.cover for a in albums if a.cover), "")
    song_count = sum(view.counts[a.idx] for a in albums)
    return {
        "id": ar.id,
        "name": ar.name,
        "album_count": len(albums),
        "song_count": song_count,
        "cover_id": cover,
        "starred": ar.id in mine.stars,
    }


def _public_songs(songs: list[sv.Song]) -> bool:
    private = music_folders.private()
    return any(s.root not in private for s in songs)


def _playlist_summary(
    view: sv.View,
    pl: dict[str, Any],
    owner_name: str,
    editable: bool,
    mine: sv.Mine,
) -> dict[str, Any] | None:
    songs = [s for sid in pl["songs"] if (s := view.song(sid)) is not None]
    if not editable and not songs:
        return None
    cover_id = next((s.cover_id for s in songs if s.cover_id), "")
    return {
        "id": pl["id"],
        "name": pl["name"],
        "comment": pl["comment"],
        "owner": owner_name,
        "shared": bool(pl.get("public")),
        "editable": editable,
        "song_count": len(songs),
        "duration": int(sum(s.duration for s in songs)),
        "cover_id": cover_id,
        "changed": pl["changed"],
        "created": pl["created"],
        "_songs": songs,
        "_mine": mine,
    }


def _user_playlists(person: dict[str, Any], view: sv.View, mine: sv.Mine) -> list[dict[str, Any]]:
    uid = str(person["user_id"])
    uname = str(person["username"])
    out: list[dict[str, Any]] = []
    for pl in music_library.playlists(uid):
        row = _playlist_summary(view, pl, uname, True, mine)
        if row is not None:
            out.append(row)
    shared = music_library.shared_playlists(but=uid)
    owner_map = music_phones.owners({p["user"] for p in shared})
    for pl in shared:
        owner_name = owner_map.get(pl["user"])
        if not owner_name:
            continue
        row = _playlist_summary(view, pl, owner_name, False, mine)
        if row is not None:
            out.append(row)
    return out


def _strip_internal(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith("_")}


@router.get("/status", dependencies=READ)
async def music_status(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Zero-wake status of the Music library for the signed-in user (SQLite & config only)."""

    def _run() -> dict[str, Any]:
        may = music_phones.may_use(principal.role_id)
        summary = music_library.summary()
        counts = music_library.root_counts()
        on = music_phones.is_on()
        out: dict[str, Any] = {
            "on": on,
            "may_use": may,
            "admin": _is_admin(principal),
            "songs": 0,
            "albums": 0,
            "artists": 0,
            "genres": 0,
            "has_folders": bool(counts) or bool(music_folders.added()),
            "scanning": bool(summary.get("scanning")),
            "scanned_at": summary.get("scanned_at"),
            "extras_on": False,
        }
        if on and may:
            person, view, _mine = _ctx(principal)
            visible_artists = [ar for ar in view.lib.artists if view.artist(ar.id) is not None]
            visible_albums = sum(1 for _ in view.albums())
            out["songs"] = len(view.visible())
            out["albums"] = visible_albums
            out["artists"] = len(visible_artists)
            out["genres"] = len(sv.genres(view))
            out["extras_on"] = music_phones.extras_on(person)
        return out

    return await asyncio.to_thread(_run)


@router.get("/browse", dependencies=READ)
async def music_browse(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """Home overview: recently added, recently played, most played, starred tracks, genres, counts."""

    def _run() -> dict[str, Any]:
        person, view, mine = _ctx(principal)
        newest = sv.album_list(view, mine, "newest", {}, 12)[:12]
        recent = sv.album_list(view, mine, "recent", {}, 12)[:12]
        frequent = sv.album_list(view, mine, "frequent", {}, 12)[:12]
        starred_ids = sorted(
            (sid for sid in mine.stars if sid.startswith("tr-")),
            key=lambda sid: -mine.stars[sid],
        )
        starred_songs = [s for sid in starred_ids if (s := view.song(sid)) is not None][:20]
        all_genres = sv.genres(view)
        visible_artists = sum(1 for ar in view.lib.artists if view.artist(ar.id) is not None)
        playlists = _user_playlists(person, view, mine)
        return {
            "recently_added": [_album_out(view, a, mine) for a in newest],
            "recently_played": [_album_out(view, a, mine) for a in recent],
            "frequent": [_album_out(view, a, mine) for a in frequent],
            "starred_tracks": [_track_out(s, mine) for s in starred_songs],
            "genres": [
                {"name": g["value"], "song_count": g["songCount"], "album_count": g["albumCount"]}
                for g in all_genres[:24]
            ],
            "stats": {
                "songs": len(view.visible()),
                "albums": sum(1 for _ in view.albums()),
                "artists": visible_artists,
                "playlists": len(playlists),
            },
        }

    return await asyncio.to_thread(_run)


@router.get("/albums", dependencies=READ)
async def music_albums(
    sort: str = Query("newest"),
    genre: str = Query(""),
    q: str = Query(""),
    offset: int = Query(0, ge=0),
    limit: int = Query(48, ge=1, le=MAX_PAGE),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Paginated albums list from SQLite View."""

    def _run() -> dict[str, Any]:
        _person_d, view, mine = _ctx(principal)
        kind = sort if sort in ALBUM_SORTS else "newest"
        if kind == "byGenre" and not genre.strip():
            kind = "alphabeticalByName"
        want = limit if kind == "random" else max(len(view.lib.albums), 1)
        items = sv.album_list(view, mine, kind, {"genre": genre}, want)
        if q.strip():
            needle = sv.fold(q.strip())
            items = [a for a in items if needle in sv.fold(a.name) or needle in sv.fold(a.artist)]
        total = len(items)
        page = items[offset : offset + limit]
        return {
            "items": [_album_out(view, a, mine) for a in page],
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    return await asyncio.to_thread(_run)


@router.get("/albums/{album_id}", dependencies=READ)
async def music_album_detail(
    album_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Single album details and ordered tracks."""

    def _run() -> dict[str, Any]:
        _person_d, view, mine = _ctx(principal)
        al = view.album(album_id)
        if al is None:
            raise ApiError(404, "Album not found", "music_album_not_found")
        songs = view.songs_of(al)
        return {
            "album": _album_out(view, al, mine),
            "tracks": [_track_out(s, mine) for s in songs],
        }

    return await asyncio.to_thread(_run)


@router.get("/artists", dependencies=READ)
async def music_artists(
    q: str = Query(""),
    offset: int = Query(0, ge=0),
    limit: int = Query(60, ge=1, le=MAX_PAGE),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Paginated visible artists list."""

    def _run() -> dict[str, Any]:
        _person_d, view, mine = _ctx(principal)
        artists = [ar for ar in view.lib.artists if view.artist(ar.id) is not None]
        if q.strip():
            needle = sv.fold(q.strip())
            artists = [ar for ar in artists if needle in sv.fold(ar.name)]
        artists.sort(key=lambda ar: (sv.sort_name(ar.sort or ar.name), ar.name.casefold()))
        total = len(artists)
        page = artists[offset : offset + limit]
        return {
            "items": [_artist_out(view, ar, mine) for ar in page],
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    return await asyncio.to_thread(_run)


@router.get("/artists/{artist_id}", dependencies=READ)
async def music_artist_detail(
    artist_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Single artist details with albums, top tracks, and similar tracks."""

    def _run() -> dict[str, Any]:
        _person_d, view, mine = _ctx(principal)
        ar = view.artist(artist_id)
        if ar is None:
            raise ApiError(404, "Artist not found", "music_artist_not_found")
        albums = view.albums_of(ar)
        top = sv.top_songs(view, mine, ar.name, 10)
        similar = sv.similar_songs(view, ar.id, 12)
        return {
            "artist": _artist_out(view, ar, mine),
            "albums": [_album_out(view, a, mine) for a in albums],
            "top_tracks": [_track_out(s, mine) for s in top],
            "similar_tracks": [_track_out(s, mine) for s in similar],
        }

    return await asyncio.to_thread(_run)


@router.get("/tracks", dependencies=READ)
async def music_tracks(
    filter: str = Query("all"),
    genre: str = Query(""),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=MAX_PAGE),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Paginated tracks by filter (all, starred, recent, genre, random)."""

    def _run() -> dict[str, Any]:
        _person_d, view, mine = _ctx(principal)
        lib = view.lib
        if filter == "starred":
            ids = sorted((sid for sid in mine.stars if sid.startswith("tr-")), key=lambda sid: -mine.stars[sid])
            songs = [s for sid in ids if (s := view.song(sid)) is not None]
        elif filter == "recent":
            ids = sorted(mine.plays.keys(), key=lambda sid: -mine.plays[sid][1])
            songs = [s for sid in ids if (s := view.song(sid)) is not None]
        elif filter == "genre" and genre.strip():
            songs = sv.songs_by_genre(view, genre.strip(), None, 0, offset + limit + 1)
        elif filter == "random":
            songs = sv.random_songs(view, {"genre": genre} if genre.strip() else {}, limit)
            return {"items": [_track_out(s, mine) for s in songs], "total": len(songs), "offset": 0, "limit": limit}
        else:
            songs = [lib.songs[i] for i in view.visible()]
        total = len(songs)
        page = songs[offset : offset + limit]
        return {"items": [_track_out(s, mine) for s in page], "total": total, "offset": offset, "limit": limit}

    return await asyncio.to_thread(_run)


@router.get("/search", dependencies=READ)
async def music_search(
    q: str = Query(""),
    limit: int = Query(20, ge=1, le=100),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """FTS5-backed zero-wake search across artists, albums, and tracks."""

    def _run() -> dict[str, Any]:
        _person_d, view, mine = _ctx(principal)
        query = q.strip()
        if not query:
            return {"artists": [], "albums": [], "tracks": []}
        artists, albums, songs = sv.search(view, query, None)
        return {
            "artists": [_artist_out(view, ar, mine) for ar in artists[:limit]],
            "albums": [_album_out(view, al, mine) for al in albums[:limit]],
            "tracks": [_track_out(s, mine) for s in songs[:limit]],
        }

    return await asyncio.to_thread(_run)


class _WebStreamed(Response):
    """Streaming response that cleanly releases the user's stream hold when finished."""

    def __init__(
        self,
        request: Request,
        song: sv.Song,
        ticket: music_stream.Ticket | None,
        give_back: Any,
    ):
        super().__init__(status_code=200)
        self._request = request
        self._song = song
        self._ticket = ticket
        self._give_back = give_back

    async def _inner(self) -> Response:
        ticket = self._ticket
        got = await ticket.ready(whole="range" in self._request.headers) if ticket else None
        if got is None or ticket is None:
            path = music_stream.checked(self._song.path)
            if not path:
                raise ApiError(404, "Song file not found", "music_file_missing")
            mime = music_library.AUDIO.get("." + self._song.suffix, "application/octet-stream")
            return FileResponse(
                path,
                media_type=mime,
                headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"},
            )
        if got.path:
            return FileResponse(
                got.path,
                media_type=got.media,
                headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=86400"},
            )
        return StreamingResponse(got.chunks(0), media_type=got.media, headers={"Cache-Control": "no-store"})

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            inner = await self._inner()
            await inner(scope, receive, send)
        finally:
            self._give_back()


@router.get("/track/{track_id}/stream", dependencies=READ)
async def music_stream_track(
    track_id: str,
    request: Request,
    format: str = Query(""),
    maxBitRate: int = Query(0, ge=0, le=10_000),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """RBAC-checked audio stream with HTTP Range/206 support and optional transcoding."""

    def _prepare() -> tuple[sv.Song, music_stream.Ticket | None, Any]:
        person = _person(principal)
        readable = music_phones.readable(person)
        song = sv.one_song(track_id, readable)
        if song is None:
            raise ApiError(404, "Track not found", "music_track_not_found")
        req_fmt = format.strip().lower()
        if not req_fmt and song.suffix.lower() not in NATIVE_WEB_SUFFIXES:
            req_fmt = music_phones.preferred_format(principal.user_id) or "mp3"
        wanted = music_stream.plan(
            {"suffix": song.suffix, "bitrate": song.bitrate},
            maxBitRate,
            req_fmt,
            music_phones.preferred_format(principal.user_id),
        )
        if wanted is None and not music_stream.checked(song.path):
            raise ApiError(404, "Track file is unavailable", "music_file_unavailable")
        give_back = music_stream.hold_stream(str(person["user_id"]))
        if give_back is None:
            raise ApiError(
                429,
                f"Too many streams at once: at most {music_stream.MAX_STREAMS} tracks at a time.",
                "music_stream_limit",
            )
        acquired_ok = False
        try:
            ticket = music_stream.start_conversion(song.path, *wanted) if wanted else None
            music_now.playing(str(person["user_id"]), "web", song.id, song.duration, said=False)
            acquired_ok = True
        finally:
            if not acquired_ok:
                give_back()
        return song, ticket, give_back

    song, ticket, give_back = await asyncio.to_thread(_prepare)
    return _WebStreamed(request, song, ticket, give_back)


@router.get("/cover/{cover_id}", dependencies=READ)
async def music_cover(
    cover_id: str,
    request: Request,
    size: int = Query(300, ge=0, le=2000),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """RBAC-checked cached album art with ETag/304 and zero-wake cache hits."""

    def _run() -> tuple[bytes | None, str, str]:
        person = _person(principal)
        readable = music_phones.readable(person)
        source = sv.cover_source(cover_id, readable)
        has = str(request.headers.get("if-none-match") or "")
        got = music_stream.cover(source, size, has) if source else None
        if not got and source is None and music_phones.extras_on(person):
            view = sv.library_for(person, readable)
            al_id = cover_id
            if cover_id.startswith("tr-"):
                s = sv.one_song(cover_id, readable)
                al_id = s.album_id if s else ""
            al = view.album(al_id) if al_id.startswith("al-") else None
            if al is not None and _public_songs(view.songs_of(al)):
                words = al.mbid or f"{al.artist}\0{al.name}"
                tag = '"' + music_extras.key_of("art", words) + f'-{size}"'
                if has and tag in has:
                    return None, "", tag
                data = music_extras.album_art(al.artist, al.name, al.mbid)
                if data:
                    small, kind = music_stream.resized(data, "image/jpeg", size)
                    got = (small, kind, tag)
        if not got:
            raise ApiError(404, "Cover art not found", "music_cover_not_found")
        return got

    data, kind, tag = await asyncio.to_thread(_run)
    headers = {"Cache-Control": "private, max-age=86400", "ETag": tag}
    if data is None:
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=kind, headers=headers)


@router.get("/track/{track_id}/lyrics", dependencies=READ)
async def music_track_lyrics(
    track_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Synced LRC and plain lyrics from LRCLIB (when online extras are enabled for this user)."""

    def _run() -> dict[str, Any]:
        person = _person(principal)
        readable = music_phones.readable(person)
        song = sv.one_song(track_id, readable)
        if song is None:
            raise ApiError(404, "Track not found", "music_track_not_found")
        extras = music_phones.extras_on(person)
        if not extras or not _public_songs([song]):
            return {
                "available": False,
                "extras_enabled": extras,
                "instrumental": False,
                "synced": [],
                "plain": "",
            }
        got = music_extras.lyrics(song.artist or song.album_artist, song.title, song.album, song.duration)
        if not got:
            return {
                "available": False,
                "extras_enabled": True,
                "instrumental": False,
                "synced": [],
                "plain": "",
            }
        synced = [{"start_ms": int(ms), "text": str(words)} for ms, words in (got.get("synced") or [])]
        plain = str(got.get("plain") or "")
        instrumental = bool(got.get("instrumental"))
        return {
            "available": bool(synced or plain or instrumental),
            "extras_enabled": True,
            "instrumental": instrumental,
            "synced": synced,
            "plain": plain,
        }

    return await asyncio.to_thread(_run)


@router.post("/track/{track_id}/star", dependencies=READ)
async def music_star_track(
    track_id: str,
    body: StarBody | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Star or unstar a track (or toggle when body.starred is omitted)."""
    refuse_unless_person(principal)

    def _run() -> dict[str, Any]:
        person = _person(principal)
        readable = music_phones.readable(person)
        song = sv.one_song(track_id, readable)
        if song is None:
            raise ApiError(404, "Track not found", "music_track_not_found")
        uid = str(person["user_id"])
        currently = track_id in music_library.stars(uid)
        target = (not currently) if (body is None or body.starred is None) else bool(body.starred)
        music_library.set_stars(uid, [track_id], target)
        return {"id": track_id, "starred": target}

    return await asyncio.to_thread(_run)


@router.post("/track/{track_id}/scrobble", dependencies=READ)
async def music_scrobble_track(
    track_id: str,
    body: ScrobbleBody | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Record a track play or now-playing state."""
    refuse_unless_person(principal)

    def _run() -> dict[str, Any]:
        person = _person(principal)
        readable = music_phones.readable(person)
        song = sv.one_song(track_id, readable)
        if song is None:
            raise ApiError(404, "Track not found", "music_track_not_found")
        uid = str(person["user_id"])
        submit = True if body is None else bool(body.submission)
        if submit:
            music_library.played(uid, song.id, time.time())
        else:
            music_now.playing(uid, "web", song.id, song.duration, said=True)
        return {"ok": True, "id": song.id, "submitted": submit}

    return await asyncio.to_thread(_run)


@router.post("/track/{track_id}/cast", dependencies=READ)
async def music_cast_track(
    track_id: str,
    body: TrackCastBody,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Send a readable track to a discovered Cast speaker or TV via cast_session.start."""
    refuse_unless_person(principal)

    def _run() -> dict[str, Any]:
        person = _person(principal)
        if not cast.settings().get("enabled"):
            raise ApiError(409, "Casting is off.", "cast_disabled")
        readable = music_phones.readable(person)
        song = sv.one_song(track_id, readable)
        if song is None:
            raise ApiError(404, "Track not found", "music_track_not_found")
        real_path = music_stream.checked(song.path)
        if not real_path:
            raise ApiError(404, "Track file is unavailable", "music_file_unavailable")
        name = song.title or os.path.basename(real_path)
        try:
            return cast_session.start(body.device, real_path, name, principal.username, body.start, song.path)
        except SaidError as err:
            slug = str(err.text.get("msg_key") or "srv.cast_refused").removeprefix("srv.")
            raise ApiError(409, str(err), slug, text=err.text) from None

    return await asyncio.to_thread(_run)


@router.get("/playlists", dependencies=READ)
async def music_playlists(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """List the user's playlists and household shared playlists (RBAC-filtered)."""

    def _run() -> dict[str, Any]:
        person, view, mine = _ctx(principal)
        rows = _user_playlists(person, view, mine)
        return {"items": [_strip_internal(r) for r in rows]}

    return await asyncio.to_thread(_run)


@router.get("/playlists/{playlist_id}", dependencies=READ)
async def music_playlist_detail(
    playlist_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Get a single playlist and its visible tracks."""

    def _run() -> dict[str, Any]:
        person, view, mine = _ctx(principal)
        uid = str(person["user_id"])
        pl = music_library.playlist(playlist_id)
        if pl is None:
            raise ApiError(404, "Playlist not found", "music_playlist_not_found")
        editable = pl["user"] == uid
        if editable:
            owner_name = str(person["username"])
        else:
            if not pl.get("public"):
                raise ApiError(404, "Playlist not found", "music_playlist_not_found")
            owner_map = music_phones.owners({pl["user"]})
            owner_name = owner_map.get(pl["user"], "")
            if not owner_name:
                raise ApiError(404, "Playlist not found", "music_playlist_not_found")
        row = _playlist_summary(view, pl, owner_name, editable, mine)
        if row is None:
            raise ApiError(404, "Playlist not found", "music_playlist_not_found")
        return {
            "playlist": _strip_internal(row),
            "tracks": [_track_out(s, mine) for s in row["_songs"]],
        }

    return await asyncio.to_thread(_run)


@router.post("/playlists", dependencies=READ)
async def music_create_playlist(
    body: PlaylistCreateBody,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Create a new playlist owned by the signed-in user."""
    refuse_unless_person(principal)

    def _run() -> dict[str, Any]:
        person, view, mine = _ctx(principal)
        uid = str(person["user_id"])
        name = body.name.strip()
        if not name:
            raise ApiError(400, "Playlist name is required", "music_playlist_name_required")
        valid_ids = [sid for sid in body.song_ids if view.song(sid) is not None]
        try:
            pl_id = music_library.save_playlist(
                uid,
                "",
                {"name": name, "comment": body.comment.strip(), "songs": valid_ids},
            )
        except ValueError as err:
            raise ApiError(400, str(err), "music_playlist_invalid") from err
        pl = music_library.playlist(pl_id)
        if pl is None:
            raise ApiError(500, "Playlist could not be saved", "music_playlist_save_failed")
        row = _playlist_summary(view, pl, str(person["username"]), True, mine)
        assert row is not None
        return {"playlist": _strip_internal(row), "tracks": [_track_out(s, mine) for s in row["_songs"]]}

    return await asyncio.to_thread(_run)


@router.put("/playlists/{playlist_id}", dependencies=READ)
async def music_update_playlist(
    playlist_id: str,
    body: PlaylistUpdateBody,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Update a playlist owned by the signed-in user (name, comment, tracks, sharing)."""
    refuse_unless_person(principal)

    def _run() -> dict[str, Any]:
        person, view, mine = _ctx(principal)
        uid = str(person["user_id"])
        pl = music_library.playlist(playlist_id)
        if pl is None or pl["user"] != uid:
            raise ApiError(404, "Playlist not found", "music_playlist_not_found")
        changes: dict[str, Any] = {}
        if body.name is not None:
            trimmed = body.name.strip()
            if not trimmed:
                raise ApiError(400, "Playlist name is required", "music_playlist_name_required")
            changes["name"] = trimmed
        if body.comment is not None:
            changes["comment"] = body.comment.strip()
        if body.song_ids is not None:
            changes["songs"] = [sid for sid in body.song_ids if view.song(sid) is not None]
        elif body.add_song_ids or body.remove_indexes:
            current = list(pl["songs"])
            if body.remove_indexes:
                visible_positions = [idx for idx, sid in enumerate(current) if view.song(sid) is not None]
                drop = {visible_positions[int(i)] for i in body.remove_indexes if 0 <= int(i) < len(visible_positions)}
                current = [sid for idx, sid in enumerate(current) if idx not in drop]
            if body.add_song_ids:
                current.extend(sid for sid in body.add_song_ids if view.song(sid) is not None)
            changes["songs"] = current
        try:
            if changes:
                music_library.save_playlist(uid, playlist_id, changes)
            if body.shared is not None:
                music_library.set_public(playlist_id, bool(body.shared), user=uid)
        except ValueError as err:
            raise ApiError(400, str(err), "music_playlist_invalid") from err
        updated = music_library.playlist(playlist_id)
        if updated is None:
            raise ApiError(404, "Playlist not found", "music_playlist_not_found")
        row = _playlist_summary(view, updated, str(person["username"]), True, mine)
        assert row is not None
        return {"playlist": _strip_internal(row), "tracks": [_track_out(s, mine) for s in row["_songs"]]}

    return await asyncio.to_thread(_run)


@router.delete("/playlists/{playlist_id}", dependencies=READ)
async def music_delete_playlist(
    playlist_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Delete a playlist owned by the signed-in user."""
    refuse_unless_person(principal)

    def _run() -> dict[str, Any]:
        person = _person(principal)
        if not music_library.delete_playlist(str(person["user_id"]), playlist_id):
            raise ApiError(404, "Playlist not found", "music_playlist_not_found")
        return {"ok": True, "id": playlist_id}

    return await asyncio.to_thread(_run)
