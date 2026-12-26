"""The video player's file routes: subtitles as WebVTT, posters, seek previews, HLS and
OpenSubtitles. Every route reads a file the person may open (the same rule as /fs/stream).

Part of backend/api/fs.py (registered with the file API's areas)."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from backend import page_key
from backend.api.files.common import contained
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.encrypted_places import inside_encrypted
from backend.errors import ApiError, said
from backend.services import (
    hls,
    media_art,
    media_info,
    media_sidecars,
    subtitles,
    thumbs,
    tmdb,
    trickplay,
    video_intros,
    video_pipeline,
)
from backend.services.path_access import check_user_path_access

router = APIRouter()
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
VTT = "text/vtt; charset=utf-8"


def readable_file(path: str, principal: AuthenticatedPrincipal) -> str:
    """The real path of a file the person may open (403/404 otherwise, 400 for a folder)."""
    check_user_path_access(path, principal)
    check_rating(path, principal)
    target = contained(path, must_exist=True)
    if os.path.isdir(target):
        raise HTTPException(status_code=400, detail="Not a file")
    return target


def check_rating(path: str, principal: AuthenticatedPrincipal) -> None:
    """403 for a video above the person's age limit, or without a rating when their limit hides
    those (video_ratings.py); nothing for people without a limit, and for files that are not videos."""
    from backend.services import video_library, video_ratings

    if principal.is_system:
        return
    video = os.path.normpath(str(path))
    if not video_library.is_video(video):  # a subtitle or .nfo is judged as its video (FM-20)
        packed = video.lower().endswith(video_ratings.PACKED_EXTS)
        if not packed and os.path.splitext(video)[1].lower() not in video_ratings.SIDECAR_EXTS:
            return
        if video_ratings.limit_for(principal.username or "") is None:
            return
        if packed:  # an archive or disc image, by its own name (FM-8)
            _check_packed(video, principal.username or "")
            return
        video = video_ratings.sidecar_video(video) or ""
        if not video:
            return
    if not video_ratings.allows_path(principal.username or "", video):
        raise ApiError(
            403, "This video is not allowed by your age limit.", "video_rating_limit", text=said("video_rating_limit")
        )


def _check_packed(path: str, username: str) -> None:
    """403 for an archive or disc image named like a film or episode the person's age limit hides."""
    from backend.services import video_ratings

    stand_in = video_ratings.packed_video(path)
    if stand_in and not video_ratings.allows_path(username, stand_in):
        raise ApiError(
            403,
            "Your age limit doesn't allow this file: its name is that of a film or show the limit hides.",
            "video_rating_packed",
            text=said("video_rating_packed"),
        )


MAX_CHECKED = 20000  # files looked at below one folder; past that the index's videos alone are checked


def refuse_rated_copies(paths: list[str], principal: AuthenticatedPrincipal) -> None:
    """403 for a person with an age limit who copies, moves or renames a video their limit refuses,
    or a folder holding one (FM-9): the limit goes by the video's name and folder, so a new name, a
    copy or a move into a "Home videos" folder would let them play it. Nothing for everyone else."""
    from backend.services import video_ratings

    if principal.is_system:
        return
    check = video_ratings.path_check(principal.username or "")
    if check is None:
        return
    for path in paths:
        if any(not check(video) for video in _videos_in(os.path.normpath(str(path)))):
            raise ApiError(
                403,
                "Your age limit doesn't allow copying, moving or renaming this video.",
                "video_rating_limit_move",
                text=said("video_rating_limit_move"),
            )


def _videos_in(path: str) -> list[str]:
    """The videos a path is or holds: the index's (no drive read) and, below a folder, those on disk
    up to MAX_CHECKED files (a video not in the index yet)."""
    from backend.services import video_catalog, video_library

    if not os.path.isdir(path):
        if video_library.is_video(path):
            return [path]
        from backend.services import video_ratings

        packed = video_ratings.packed_video(path)  # an archive or disc image named like a film (FM-8)
        return [packed] if packed else []
    top = path.rstrip("/") + "/"
    found = {e["path"] for e in video_catalog.entries() if str(e.get("path") or "").startswith(top)}
    seen = 0
    for root, _dirs, names in os.walk(path):
        for name in names:
            seen += 1
            if seen > MAX_CHECKED:
                return sorted(found)
            full = os.path.join(root, name)
            if video_library.is_video(full):
                found.add(full)
    return sorted(found)


def url(route: str, **params: Any) -> str:
    return f"/api{route}?" + urlencode({k: v for k, v in params.items() if v is not None})


def _version(path: str) -> str:
    st = os.stat(path)
    return f"{st.st_size:x}{st.st_mtime_ns:x}"


# --- what /fs/media/info adds -------------------------------------------------------------------


def _sidecars(target: str, username: str) -> list[dict[str, Any]]:
    from backend.services import opensubtitles

    out = []
    for s in media_sidecars.sidecar_subtitles(target):
        entry = {**s, "url": url("/fs/subtitles", path=s["path"])}
        if s["format"] in ("ass", "ssa"):
            entry["raw_url"] = url("/fs/subtitles", path=s["path"], raw=1)
        out.append(entry)
    for s in media_sidecars.picture_subtitles(target):  # drawn in the page (libpgs); VobSub made PGS first
        out.append(
            {
                **s,
                "picture": True,
                "picture_url": url("/fs/subtitles/picture", path=target, file=s["path"], track=s["track"]),
            }
        )
    found = [(n, True) for n in opensubtitles.saved_for(username, target)]
    found += [(n, False) for n in opensubtitles.shared_for(target) if (n, True) not in found]
    for name, _own in found:
        tokens = name[: -len(".srt")].split(".")
        lang = tokens[-1] if len(tokens) > 1 and not tokens[-1].isdigit() else (tokens[-2] if len(tokens) > 2 else "")
        out.append(
            {
                "path": target,
                "saved": name,
                "language": lang,
                "label": lang,
                "format": "srt",
                "forced": False,
                "url": url("/fs/subtitles", path=target, saved=name),
            }
        )
    return out


def enrich(info: dict[str, Any], target: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """Subtitles (with their WebVTT addresses), art, details and conversions for the player."""
    from backend.services import video_compat

    username = principal.username or ""
    out = dict(info)
    out["subtitle_streams"] = [
        {
            **s,
            **(
                {"url": url("/fs/subtitles", path=target, stream=s["index"])}
                | (
                    {"raw_url": url("/fs/subtitles", path=target, stream=s["index"], raw=1)}
                    if s["codec"] in ("ass", "ssa")
                    else {}
                )
                if s["kind"] == "text"
                else {}
            ),
        }
        for s in info.get("subtitle_streams") or []
    ]
    out["sidecar_subtitles"] = _sidecars(target, username) if info.get("video") else []
    # the film's own fonts, for its styled subtitles (loaded by the page only when one is shown)
    out["fonts"] = (
        [{**f, "url": url("/fs/subtitles/font", path=target, index=f["index"])} for f in info.get("fonts") or []]
        if info.get("video")
        else []
    )
    version = _version(target)
    for kind in media_art.KINDS:
        found = media_art.source(target, kind, username, info)
        out[f"{kind}_url"] = url("/fs/media/art", path=target, kind=kind, v=version) if found else None
    details = media_sidecars.details(target)
    if info.get("kind") == "audio":
        tags = info.get("tags") or {}
        details = {
            **details,
            "title": tags.get("title") or details["title"],
            "artist": tags.get("artist"),
            "album": tags.get("album"),
        }
    online = tmdb.cached_details(target, username) if info.get("video") else None
    if online:
        details = {
            **details,
            "title": details["title"] if details.get("source") == "nfo" else online.get("title") or details["title"],
            "year": details.get("year") or online.get("year"),
            "plot": details.get("plot") or online.get("plot") or "",
            "online": "tmdb",
        }
    elif info.get("video") and tmdb.lookup_later(target, username):
        details = {**details, "online": "pending"}
    out["details"] = details
    if info.get("video"):
        keep = not inside_encrypted(target)  # nothing of a video in an encrypted folder is kept (NSEC-3)
        out["keep"] = keep  # false: no kept copy and no HLS, the player streams it live
        out["converted"] = video_compat.ready(target) if keep else {video_compat.COPY: False, video_compat.FULL: False}
        out["conversion"] = video_compat.capabilities()  # encoder, GPU decoding, tone mapping
        out["hls"] = keep and bool(info.get("duration"))  # POST /fs/hls makes a session for it
        out["subtitle_search"] = search_on(username)
        out["intro"] = video_intros.intro_for(target)  # Skip intro: marked by hand or found (vidcv-f)
    return out


def search_on(username: str) -> bool:
    """Whether this person turned OpenSubtitles on, or the household has an account (the player then
    offers "Find subtitles online")."""
    from backend.services import media_online, video_online

    if username and media_online.public(username)["opensubtitles"]["enabled"]:
        return True
    return video_online.public()["opensubtitles"]["key_set"]


# --- subtitles ----------------------------------------------------------------------------------


def _vtt_response(text: str) -> Response:
    return Response(
        content=text.encode("utf-8"),
        media_type=VTT,
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


def _ssa_response(text: str) -> Response:
    return Response(
        content=text.encode("utf-8"),
        media_type="text/x-ssa; charset=utf-8",
        headers={"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"},
    )


def _embedded(target: str, stream: int, offset: float, raw: bool) -> Response:
    try:
        if raw:
            info = media_info.probe(target) or {}
            codec = next((s["codec"] for s in info.get("subtitle_streams") or [] if s["index"] == stream), "")
            if codec in ("ass", "ssa"):
                return _ssa_response(subtitles.shift_ass(subtitles.track_ass(target, stream), offset))
        return _vtt_response(subtitles.to_vtt(subtitles.track_cues(target, stream), offset))
    except subtitles.NotText as e:
        raise ApiError(
            415,
            "These subtitles are pictures. Choose them while converting to burn them in.",
            "subtitles_are_pictures",
            text=said("media_subs_picture"),
        ) from e
    except LookupError as e:
        raise ApiError(
            404, "There is no such subtitle track.", "no_subtitle_track", text=said("media_subs_none")
        ) from e


def _from_file(path: str, offset: float, raw: bool) -> Response:
    fmt = subtitles.format_of(path)
    if fmt is None:
        raise HTTPException(status_code=415, detail="Not a subtitle file")
    try:
        if raw and fmt in ("ass", "ssa"):
            return _ssa_response(subtitles.shift_ass(subtitles.read_text(path), offset))
        return _vtt_response(subtitles.to_vtt(subtitles.file_cues(path), offset))
    except ValueError as e:
        raise HTTPException(status_code=415, detail="This subtitle file can't be read") from e


@router.get("/fs/subtitles", dependencies=[READ])
def fs_subtitles(
    path: str,
    stream: int | None = None,
    offset: float = 0.0,
    raw: int = 0,
    saved: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Subtitles as WebVTT: a text track inside the video (stream=N), a subtitle file next to it
    (path=the file) or one saved from OpenSubtitles (saved=name). raw=1 gives ASS/SSA as they are,
    for a renderer that keeps their styling. offset moves every cue that many seconds earlier, for a
    converted stream that starts later than 0."""
    target = readable_file(path, principal)
    offset = max(0.0, min(float(offset), 7 * 24 * 3600))
    if stream is not None:
        return _embedded(target, stream, offset, bool(raw))
    if saved is not None:
        from backend.services import opensubtitles

        if saved in opensubtitles.saved_for(principal.username or "", target):
            folder = opensubtitles.saved_dir(principal.username or "", target)
        elif saved in opensubtitles.shared_for(target):
            folder = opensubtitles.shared_dir(target)
        else:
            raise HTTPException(status_code=404, detail="No such saved subtitle")
        return _from_file(os.path.join(folder, saved), offset, False)
    return _from_file(target, offset, bool(raw))


@router.get("/fs/subtitles/picture", dependencies=[READ])
def fs_subtitles_picture(
    path: str, file: str, track: int = 0, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Response:
    """A picture subtitle file beside the video `path` (file = its path, as /fs/media/info lists it)
    as Blu-ray PGS, for the page to draw: a .sup as it is, a DVD .idx (with its .sub) made PGS here
    (track = which of its languages). Only a file that belongs to the video and that the person may
    open is given."""
    from backend.services import picture_subs

    video = readable_file(path, principal)
    wanted = os.path.realpath(str(file))  # as readable_file gives the video: links resolved
    entry = next(
        (
            s
            for s in media_sidecars.picture_subtitles(video)
            if os.path.realpath(s["path"]) == wanted and s["track"] == track
        ),
        None,
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="No such subtitle file beside this video")
    target = readable_file(entry["path"], principal)
    headers = {"Cache-Control": "private, max-age=300", "X-Content-Type-Options": "nosniff"}
    if entry["format"] == "pgs":
        return FileResponse(target, media_type="application/octet-stream", headers=headers)
    try:
        data = picture_subs.vobsub_to_pgs(target, track)
    except picture_subs.Unreadable as e:
        raise HTTPException(status_code=415, detail="These DVD subtitles can't be read") from e
    return Response(content=data, media_type="application/octet-stream", headers=headers)


MAX_FONT_BYTES = 32 * 1024 * 1024  # one font; CJK fonts reach 20 MB


@router.get("/fs/subtitles/font", dependencies=[READ])
def fs_subtitle_font(
    path: str, index: int, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> Response:
    """A font the video carries as an attachment (index = its stream), for drawing its styled ASS/SSA
    subtitles in the page. Read from the file each time; nothing is kept."""
    target = readable_file(path, principal)
    try:
        data, mime = media_info.font_data(target, index)
    except LookupError as e:
        raise HTTPException(status_code=404, detail="No such font") from e  # JASSUB's worker asks; nobody reads it
    if len(data) > MAX_FONT_BYTES:
        raise HTTPException(status_code=413, detail="This font is too large")
    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )


# --- art ----------------------------------------------------------------------------------------


@router.get("/fs/media/art", dependencies=[READ])
async def fs_media_art(
    path: str,
    request: Request,
    kind: str = "poster",
    size: int | None = None,
    v: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A video's or song's poster or backdrop as WebP: a picture next to it, the cover inside it,
    TMDb's when the person turned that on, else (posters of videos) a frame from about 10% in."""
    if kind not in media_art.KINDS:
        raise HTTPException(status_code=400, detail="kind is poster or backdrop")
    target = await asyncio.to_thread(readable_file, path, principal)
    etag = (
        '"'
        + hashlib.md5(f"{target}|{_version(target)}|{kind}|{size}".encode("utf-8", "surrogateescape")).hexdigest()
        + '"'
    )
    cache = "private, max-age=31536000, immutable" if v else "private, max-age=3600"
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
    data = await asyncio.to_thread(media_art.render, target, kind, size, principal.username or "")
    if data is None:
        raise HTTPException(status_code=404, detail="No picture for this file")
    return Response(content=data, media_type="image/webp", headers={"ETag": etag, "Cache-Control": cache})


# --- seek previews ------------------------------------------------------------------------------


def _video_file(path: str, principal: AuthenticatedPrincipal) -> str:
    target = readable_file(path, principal)
    if thumbs.kind(target) != "video":
        raise ApiError(415, "This file is not a video.", "not_a_video", text=said("media_not_video"))
    return target


@router.get("/fs/trickplay", dependencies=[READ])
def fs_trickplay(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """{vtt_url} of the video's seek previews; 404 while they are being made (asking starts that).
    vtt_url is null for a video inside an encrypted folder: none are made there."""
    target = _video_file(path, principal)
    if not trickplay.offered(target):
        return {"vtt_url": None}
    if trickplay.manifest(target) is None:
        trickplay.queue(target)
        raise HTTPException(status_code=404, detail="Seek previews are being made")
    return {"vtt_url": url("/fs/trickplay/vtt", path=target, v=_version(target))}


@router.get("/fs/trickplay/vtt", dependencies=[READ])
def fs_trickplay_vtt(path: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The seek previews' WebVTT index: each cue names a tile of a sheet (#xywh=)."""
    target = _video_file(path, principal)
    version = _version(target)
    text = trickplay.vtt(target, lambda n: url("/fs/trickplay/sheet", path=target, n=n, v=version))
    if text is None:
        raise HTTPException(status_code=404, detail="Seek previews are being made")
    return _vtt_response(text)


@router.get("/fs/trickplay/sheet", dependencies=[READ])
def fs_trickplay_sheet(path: str, n: int, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """One sheet of seek previews (WebP or JPEG)."""
    target = _video_file(path, principal)
    sheet = trickplay.sheet_file(target, n)
    if sheet is None:
        raise HTTPException(status_code=404, detail="No such sheet")
    cache_root = os.path.realpath(trickplay.cache_dir())
    safe_sheet = os.path.realpath(sheet)
    if not safe_sheet.startswith(cache_root.rstrip(os.sep) + os.sep) or not os.path.exists(safe_sheet):
        raise HTTPException(status_code=404, detail="No such sheet")
    return FileResponse(
        safe_sheet,
        media_type=trickplay.sheet_media_type(safe_sheet),
        headers={"Cache-Control": "private, max-age=86400"},
    )


# --- HLS ----------------------------------------------------------------------------------------


class HlsRequest(BaseModel):
    path: str
    audio: int | None = None
    channels: int = 2
    burn: int | None = None
    q: str | None = None
    night: bool = False
    all_audio: bool = False  # every audio track as its own rendition (the person's Videos setting)


def _busy(retry_after: int = 5) -> ApiError:
    err = ApiError(
        503,
        "Too many videos are being converted right now. Try again in a moment.",
        "video_busy",
        text=said("media_busy"),
    )
    err.headers = {"Retry-After": str(retry_after)}
    return err


@router.post("/fs/hls", dependencies=[READ])
def fs_hls_start(req: HlsRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Starts converted playback as HLS: returns the session and its playlist's address. The audio
    track, 5.1 (channels=6), a burned-in picture subtitle (burn=N), the quality (q) and night mode
    (night) are fixed for the session; choose again with a new session. With all_audio, a film with
    two or more audio tracks gets a master playlist with each track as a rendition the player
    switches between at once (audio_tracks lists them; audio is the one it starts with)."""
    target = _video_file(req.path, principal)
    try:
        opts = video_pipeline.options("full", req.audio, req.channels, req.burn, req.q, req.night)
        session = hls.create(target, (principal.username or "").lower(), opts, all_audio=req.all_audio)
    except hls.Busy as e:
        raise _busy(e.retry_after) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {**session.public(), "playlist_url": f"/api/fs/hls/{session.id}/index.m3u8"}


def _session(session: str, principal: AuthenticatedPrincipal) -> hls.Session:
    try:
        return hls.get(session, (principal.username or "").lower())
    except LookupError as e:
        raise HTTPException(status_code=404, detail="This playback has ended. Open the video again.") from e


def _signed_pieces(text: str, request: Request) -> str:
    """The playlist with each piece's address signed for a keyed session (ADR 0025): the browser
    asks for the pieces by itself, without the page key, so the playlist hands them their signature."""
    token = str(getattr(request.state, "token", "") or "")
    folder = (request.scope.get("path") or request.url.path).rsplit("/", 1)[0]
    if not page_key.keyed(token):
        return text

    def signed(name: str) -> str:
        return f"{name}?{page_key.URL_PARAM}={page_key.signature(token, f'{folder}/{name}')}"

    lines = []
    for line in text.split("\n"):
        if re.fullmatch(r"(a\d{1,2}-)?\d{1,6}\.ts|" + _PLAYLIST, line):
            line = signed(line)
        elif line.startswith("#EXT-X-MEDIA:"):  # an audio rendition's playlist (all audio tracks in one stream)
            line = re.sub(r'URI="(a\d{1,2}\.m3u8)"', lambda m: f'URI="{signed(m.group(1))}"', line)
        lines.append(line)
    return "\n".join(lines)


_PLAYLIST = r"(video|a(\d{1,2}))\.m3u8"


@router.get("/fs/hls/{session}/index.m3u8", dependencies=[READ])
def fs_hls_playlist(session: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The session's playlist: every six-second segment of the film, or with all audio tracks in one
    stream the master playlist naming the picture's and each audio track's own playlists."""
    s = _session(session, principal)
    return _playlist_response(hls.master(s) if s.tracks else hls.playlist(s), request)


def _playlist_response(text: str, request: Request) -> Response:
    return Response(
        content=_signed_pieces(text, request).encode(),
        media_type="application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/fs/hls/{session}/{segment}", dependencies=[READ])
def fs_hls_segment(
    session: str, segment: str, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """One segment (MPEG-TS), converted when it is first asked for. With all audio tracks in one
    stream also the picture's playlist (video.m3u8), each audio track's (a<track>.m3u8) and their
    segments (a<track>-<n>.ts)."""
    m = re.fullmatch(r"(?:a(\d{1,2})-)?(\d{1,6})\.ts", segment)
    named = re.fullmatch(_PLAYLIST, segment)
    if not m and not named:
        raise HTTPException(status_code=404, detail="No such segment")
    s = _session(session, principal)
    try:
        if named or m is None:
            if not s.tracks or named is None:
                raise LookupError("no renditions")
            track = named.group(2)
            return _playlist_response(hls.audio_playlist(s, int(track)) if track else hls.playlist(s), request)
        f = hls.segment(s.rendition(int(m.group(1))) if m.group(1) else s, int(m.group(2)))
    except LookupError as e:
        raise HTTPException(status_code=404, detail="No such segment") from e
    except TimeoutError as e:
        raise _busy(2) from e
    except RuntimeError as e:
        if str(e) == "busy":
            raise _busy() from e
        raise HTTPException(status_code=500, detail="The video could not be converted") from e
    return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/fs/hls/{session}", dependencies=[READ])
def fs_hls_stop(session: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Ends the session now (the player closed); its segments are removed."""
    try:
        hls.close(session, (principal.username or "").lower())
    except LookupError:
        return {"status": "ok"}
    return {"status": "ok"}


# --- OpenSubtitles ------------------------------------------------------------------------------


class SubtitleSearch(BaseModel):
    path: str
    language: str = "en"


class SubtitleDownload(BaseModel):
    path: str
    file_id: int
    language: str = ""


def os_creds(principal: AuthenticatedPrincipal) -> dict[str, str]:
    """The person's own OpenSubtitles account, else the household's (409 when neither is set)."""
    from backend.services import video_online

    creds = video_online.subtitle_creds(principal.username or "")
    if creds is None:
        raise ApiError(
            409,
            "Turn on OpenSubtitles in My account first.",
            "opensubtitles_off",
            text=said("media_online_off"),
        )
    return creds


def os_error(e: Exception) -> ApiError:
    from backend.services import opensubtitles

    if isinstance(e, opensubtitles.RateLimited):
        err = ApiError(
            429,
            f"OpenSubtitles asks to wait {e.retry_after} seconds.",
            "opensubtitles_wait",
            text=said("media_online_wait", seconds=e.retry_after),
        )
        err.headers = {"Retry-After": str(e.retry_after)}
        return err
    return ApiError(
        502,
        "OpenSubtitles could not be reached or refused the request.",
        "opensubtitles_failed",
        text=said("media_online_failed"),
    )


@router.post("/fs/subtitles/search", dependencies=[READ])
def fs_subtitles_search(req: SubtitleSearch, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Subtitles OpenSubtitles has for this video in a language (by the file's hash and name)."""
    from backend.services import opensubtitles

    target = _video_file(req.path, principal)
    creds = os_creds(principal)
    try:
        return {"results": opensubtitles.search(target, req.language, creds)}
    except (opensubtitles.RateLimited, opensubtitles.Refused, OSError) as e:
        raise os_error(e) from e


def _save_subtitle(target: str, data: bytes, language: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    from backend import owned
    from backend.services import opensubtitles

    folder = os.path.dirname(target)
    try:
        check_user_path_access(folder, principal, write=True)
        next_to_video = os.access(folder, os.W_OK)
    except HTTPException:
        next_to_video = False
    if not next_to_video:
        folder = opensubtitles.saved_dir(principal.username or "", target)
        os.makedirs(folder, exist_ok=True)
    name = opensubtitles.target_name(target, language, lambda n: os.path.exists(os.path.join(folder, n)))
    dest = os.path.join(folder, name)
    tmp = os.path.join(folder, f".{name}.part")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)
    if next_to_video:
        owned.like_folder(dest)
        return {"path": dest, "next_to_video": True, "url": url("/fs/subtitles", path=dest)}
    return {"path": target, "saved": name, "next_to_video": False, "url": url("/fs/subtitles", path=target, saved=name)}


save_subtitle = _save_subtitle  # also for the captions Kib makes (backend/api/videos.py)


def download_shared(target: str, file_id: int, language: str, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """Downloads a found subtitle into the video's cache folder in Kiboto's data folder (never next
    to the video) and says where, with its WebVTT address."""
    from backend.services import opensubtitles

    creds = os_creds(principal)
    try:
        data, quota = opensubtitles.download(file_id, creds)
    except (opensubtitles.RateLimited, opensubtitles.Refused, OSError) as e:
        raise os_error(e) from e
    from backend.services import video_lists

    if principal.is_system or video_lists.adult(principal.role_id):
        name = opensubtitles.save_shared(target, data, language)
    else:  # what a kid or a guest finds is theirs alone, never in the household's list
        name = opensubtitles.save_own(principal.username or "", target, data, language)
    return {
        "status": "ok",
        "path": target,
        "saved": name,
        "language": language,
        "next_to_video": False,
        "url": url("/fs/subtitles", path=target, saved=name),
        **quota,
    }


@router.post("/fs/subtitles/download", dependencies=[READ])
def fs_subtitles_download(req: SubtitleDownload, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Saves a found subtitle as name.<language>.srt in Kiboto's data folder, kept by the video's
    path for everyone who may open it (nothing is written next to the video), and returns where,
    with its WebVTT address."""
    target = _video_file(req.path, principal)
    return download_shared(target, req.file_id, req.language, principal)
