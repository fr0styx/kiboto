"""Kiboto's own music server (mkt-s): the household switch and each person's music phone passwords.

    GET    /music/own                   whether it is on, the user name and address a player is given,
                                        the person's phone passwords; for administrators the library's
                                        counts, the Music folders, the last scan and walk, and the
                                        change watch (music-5)
    PUT    /music/own                   the household switch (administrators; off by default)
    POST   /music/own/scan              looks through the Music folders now (administrators)
    POST   /music/own/passwords         a new music phone password, shown this once
    DELETE /music/own/passwords/{id}    removes one of them
    PUT    /music/own/format            the person's own format for converted songs (music-4)
    PUT    /music/own/conversions       how much of the converted songs is kept (administrators)
    POST   /music/own/keys              a new music key for a player that signs in with one (music-6)
    DELETE /music/own/keys/{id}         removes one of them
    POST   /music/own/folders           adds or removes a folder of the library (administrators; music-6)
    PUT    /music/own/home              the person's own Music folder in the library, or not (music-6)
    PUT    /music/own/playlists/{id}    shares one of the person's playlists with the household, or stops
                                        sharing it; an administrator may stop sharing anyone's (music-7)
    GET    /music/own/import            where Navidrome's data is, whether an import runs, the last result
                                        (administrators; music-8)
    POST   /music/own/import            brings over Navidrome's playlists, stars, play counts and ratings
                                        (administrators; a copy of its database is read, Navidrome untouched)
    PUT    /music/own/extras            the person's own online extras (MusicBrainz, Cover Art Archive,
                                        LRCLIB), off until they turn them on; never for kids (music-8)

Players themselves sign in at /rest/ (backend/api/subsonic.py) with a music phone password or a music
key, never the account password. Navidrome (navidrome_phone.py) is a separate, optional catalog app.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.config import logger
from backend.errors import ApiError
from backend.services import (
    music_extras,
    music_folders,
    music_import,
    music_library,
    music_now,
    music_phones,
    music_stream,
    music_watch,
    subsonic_view,
)

router = APIRouter(prefix="/music/own", tags=["Music"])
READ = [Depends(require_scope("shares:read", "storage:read", "system:view"))]
ADMIN = [Depends(require_scope("system:config"))]
REST_PATH = "/rest"
OFF = "Kiboto's own music server is off. An administrator can turn it on."


class MusicOwnOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    on: bool = Field(description="Whether the household's own music server answers players")
    admin: bool = False
    may_use: bool = Field(description="Whether this person may make music phone passwords")
    user: str = Field(description="The user name a player signs in with")
    path: str = Field(description="The address on this server players are given (Subsonic)")
    passwords: list[dict[str, Any]] = []
    folders: list[str] = Field([], description="The Music folders (administrators)")
    songs: int = 0
    albums: int = 0
    scanned_at: float | None = None
    scanning: bool = False
    format: str = Field("", description="The person's own format for converted songs; empty: MP3")
    formats: list[str] = Field([], description="The formats a person may choose")
    conv_bytes: int = Field(0, description="What kept conversions use now (administrators)")
    conv_cap_mb: int = Field(0, description="How much of them is kept, in MB (administrators)")
    conv_caps_mb: list[int] = Field([], description="The caps an administrator may choose (administrators)")
    conv_slots: int = Field(0, description="Conversions at once (administrators)")
    missing_formats: list[str] = Field([], description="Formats this NAS can't convert to (administrators)")
    walked_at: float | None = Field(None, description="The last walk through the Music folders (administrators)")
    watch: dict[str, Any] = Field(
        {}, description="Whether changes are watched, how many folders, or why the walk looks instead (administrators)"
    )
    keys: list[dict[str, Any]] = Field([], description="The person's music keys (never the key itself; music-6)")
    home: dict[str, Any] = Field(
        {}, description="The person's own Music folder: whether it is in the library and its songs (music-6)"
    )
    library_folders: list[dict[str, Any]] = Field(
        [], description="The library's shared folders: name, path, place (share, folders), kind, songs (administrators)"
    )
    playlists: list[dict[str, Any]] = Field(
        [], description="The person's own playlists: id, name, songs (how many), shared (music-7)"
    )
    shared_playlists: list[dict[str, Any]] = Field(
        [],
        description="Every playlist shared with the household: id, name, owner, changed; never its songs (administrators)",
    )
    extras: bool = Field(False, description="The person's own online extras are on (music-8)")
    may_extras: bool = Field(False, description="Whether this person may turn online extras on (never a kid)")


class MusicOwnExtrasIn(BaseModel):
    on: bool


class MusicOwnImportOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    found: bool = Field(description="Whether Navidrome's data was found")
    folder: str = Field("", description="Navidrome's data folder, when found")
    why: str = Field("", description="Why it was not found: a code the page words")
    running: bool = Field(False, description="An import runs now")
    error: str = Field("", description="Why the last import stopped, as a code (empty when it did not)")
    last: dict[str, Any] | None = Field(
        None,
        description="The last import: at, by, per person (name, stars, plays, ratings, playlists_*, missing), "
        "nobody (Navidrome accounts with no person here), matched (path, tags, missing), missing (at most 50 songs)",
    )


class MusicOwnShareIn(BaseModel):
    shared: bool = Field(description="Shared with the household (Subsonic's public), or not")


class MusicOwnFolderIn(BaseModel):
    action: str = Field(..., pattern="^(add|remove)$", description="add or remove")
    path: str = Field(..., min_length=1, max_length=4096, description="The folder, as the folder browser gives it")


class MusicOwnHomeIn(BaseModel):
    on: bool


class MusicOwnKeyMadeOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    key: str = Field(description="The music key, shown this once")
    item: dict[str, Any]


class MusicOwnSwitchIn(BaseModel):
    on: bool


class MusicOwnPhoneIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64, description="What the phone is called, as Sam's phone")


class MusicOwnPhoneMadeOut(BaseModel):
    model_config = ConfigDict(extra="allow")
    password: str = Field(description="The music phone password, shown this once")
    item: dict[str, Any]


class MusicOwnDoneOut(BaseModel):
    status: str = "ok"


class MusicOwnFormatIn(BaseModel):
    format: str = Field("", max_length=8, description="mp3, opus, aac or m4a; empty for MP3")


class MusicOwnConversionsIn(BaseModel):
    cap_mb: int = Field(..., description="256, 512, 1024 or 2048")


def _log(event: str, principal: AuthenticatedPrincipal, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(
            event, "success", actor_id=principal.user_id, actor_username=principal.username, details=details
        )
    except (sqlite3.Error, OSError, ValueError):  # the audit log never stops the change it records
        logger.debug("[Music] not recorded in the security log", exc_info=True)


def _is_admin(principal: AuthenticatedPrincipal) -> bool:
    return bool(principal.is_system or principal.has_any_scope("system:config"))


def _state(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    out: dict[str, Any] = {
        "on": music_phones.is_on(),
        "admin": _is_admin(principal),
        "may_use": music_phones.may_use(principal.role_id),
        "user": principal.username,
        "path": REST_PATH,
        "passwords": music_phones.listing(principal.user_id) if principal.user_id else [],
        "format": music_phones.preferred_format(principal.user_id),
        "formats": [f for f in music_phones.FORMATS if music_stream.usable(f)],
        "keys": music_phones.keys(principal.user_id) if principal.user_id else [],
        "may_extras": music_phones.may_have_extras(principal.role_id),
        "extras": bool(principal.user_id) and principal.user_id in music_phones.extras_people(),
    }
    out["extras"] = out["extras"] and out["may_extras"]
    counts = music_library.root_counts()
    own = dict(music_folders.homes_of(principal.user_id)) if principal.user_id else {}
    folder = music_folders.home_folder(principal.user_id) if principal.user_id else ""
    out["home"] = {"on": bool(folder), "folder": folder, "songs": sum(counts.get(p, 0) for p in own.values())}
    if principal.user_id and out["may_use"]:
        out["playlists"] = [
            {"id": p["id"], "name": p["name"], "songs": len(p["songs"]), "shared": p["public"]}
            for p in music_library.playlists(principal.user_id)
        ]
    if out["admin"]:
        out["shared_playlists"] = _shared_playlists()
        out["library_folders"] = _library_folders(counts)
        out["folders"] = [f["name"] for f in out["library_folders"]]
        out.update(music_library.summary())
        out["conv_bytes"] = music_stream.conv_bytes()
        out["conv_cap_mb"] = music_stream.conv_cap() // (1024 * 1024)
        out["conv_caps_mb"] = list(music_phones.CAP_CHOICES_MB)
        out["conv_slots"] = music_stream.MAX_CONVERSIONS
        out["missing_formats"] = music_stream.missing_formats()
        out["watch"] = music_watch.status()
    return out


def _library_folders(counts: dict[str, int]) -> list[dict[str, Any]]:
    """The library's shared folders for administrators (people's own Music folders are not listed)."""
    private = music_folders.private()
    added = set(music_folders.added())
    return [
        {
            "name": name,
            "path": path,
            "place": music_folders.place(path),
            "kind": "added" if path in added else "named",
            "songs": counts.get(path, 0),
        }
        for name, path in music_library.music_roots()
        if path not in private
    ]


def _shared_playlists() -> list[dict[str, Any]]:
    """music-7: the playlists shared with the household, for administrators to stop a share: the playlist's
    name and owner only (never a song, a count or a cover: those are each person's to hear or not)."""
    lists = music_library.shared_playlists()
    names = music_phones.owners({p["user"] for p in lists})
    return [
        {"id": p["id"], "name": p["name"], "owner": names[p["user"]], "changed": p["changed"]}
        for p in lists
        if p["user"] in names
    ]


def _sync_soon(new: list[str]) -> None:
    """music-6: the library follows its folders (songs of a folder that went out, a new one scanned),
    then the change watch, in its own thread."""
    threading.Thread(target=music_watch.folders_changed, args=(new,), name="music-folders", daemon=True).start()


def _scan_soon() -> None:
    """A full scan in its own thread, then the change watch (music-5)."""
    threading.Thread(target=music_watch.scan_and_watch, name="music-scan", daemon=True).start()


@router.get("", response_model=MusicOwnOut, dependencies=READ)
async def music_own(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Kiboto's own music server: whether it is on, what a player is given, and the person's own
    music phone passwords (names, when and from where each was last used; never the password)."""
    refuse_unless_person(principal)
    return await asyncio.to_thread(_state, principal)


@router.put("", response_model=MusicOwnOut, dependencies=ADMIN)
async def music_own_switch(body: MusicOwnSwitchIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Turns the household's own music server on (it then looks through the Music folders) or off
    (/rest/ answers 404; the phone passwords stay and work again once it is on)."""
    refuse_unless_person(principal)
    await asyncio.to_thread(music_phones.set_on, body.on, principal.username)
    _log("music.server.on" if body.on else "music.server.off", principal, {})
    if body.on:
        _scan_soon()
    else:  # what it kept of people's music (covers, the library in memory) goes, and the watch stops
        await asyncio.to_thread(music_stream.drop_caches)
        await asyncio.to_thread(music_extras.drop_cache)  # music-8: kept online answers and covers
        await asyncio.to_thread(music_watch.stop)
        subsonic_view.forget()
        music_now.forget()  # music-7: what people's players were playing
    return await asyncio.to_thread(_state, principal)


@router.post("/scan", response_model=MusicOwnOut, dependencies=ADMIN)
async def music_own_scan(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Looks through the Music folders now (those on sleeping drives wait for a later scan)."""
    refuse_unless_person(principal)
    if not await asyncio.to_thread(music_phones.is_on):
        raise ApiError(409, OFF, "music_server_off")
    _scan_soon()
    return await asyncio.to_thread(_state, principal)


@router.post("/passwords", response_model=MusicOwnPhoneMadeOut, dependencies=READ)
async def music_own_password(body: MusicOwnPhoneIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A music phone password for one player: it opens the songs of the Music folders the person may
    open, at /rest/ and nothing else. Shown this once; made only from a person's own sign-in, while
    the server is on."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    if not await asyncio.to_thread(music_phones.is_on):
        raise ApiError(409, OFF, "music_server_off")
    if not body.name.strip():
        raise ApiError(422, "Give the phone a name.", "bad_request")
    try:
        password, item = await asyncio.to_thread(music_phones.make, principal.user_id, body.name)
    except ValueError as e:
        raise ApiError(409, str(e), "music_phones_full") from e
    _log("api_token.created", principal, {"name": item["name"], "scopes": [music_phones.SCOPE]})
    return {"password": password, "item": item}


@router.delete("/passwords/{token_id}", response_model=MusicOwnDoneOut, dependencies=READ)
async def music_own_password_remove(token_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Removes one of the person's music phone passwords: that player stops at its next try. The
    security log records it, as it records making one."""
    refuse_unless_person(principal)
    mine = await asyncio.to_thread(music_phones.listing, principal.user_id)
    name = next((str(p["name"]) for p in mine if p["token_id"] == token_id), "")
    if not await asyncio.to_thread(music_phones.remove, principal.user_id, token_id):
        raise ApiError(404, "No such phone password.", "not_found")
    _log("api_token.removed", principal, {"name": name, "scopes": [music_phones.SCOPE]})
    return {"status": "ok"}


@router.put("/format", response_model=MusicOwnOut, dependencies=READ)
async def music_own_format(body: MusicOwnFormatIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's own format for converted songs, used when a player asks for a lower bit rate but
    names no format: MP3 (empty, every player plays it), Opus (smaller; Android and computer players),
    AAC or M4A (iPhone players)."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    fmt = body.format.strip().lower()
    if fmt and not music_stream.usable(fmt):
        raise ApiError(422, "This NAS can't convert songs to that format.", "bad_request")
    try:
        await asyncio.to_thread(music_phones.set_preferred_format, principal.user_id, fmt)
    except ValueError as e:
        raise ApiError(422, str(e), "bad_request") from e
    return await asyncio.to_thread(_state, principal)


@router.put("/conversions", response_model=MusicOwnOut, dependencies=ADMIN)
async def music_own_conversions(
    body: MusicOwnConversionsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """How much of the converted songs Kiboto keeps on the system disk (2 GB unless an administrator
    chooses less); the least recently played go first."""
    refuse_unless_person(principal)
    try:
        await asyncio.to_thread(music_phones.set_conv_cap_mb, body.cap_mb)
    except ValueError as e:
        raise ApiError(422, str(e), "bad_request") from e
    await asyncio.to_thread(music_stream.trim_conversions)
    return await asyncio.to_thread(_state, principal)


# --- music keys, the library's folders, one's own Music folder (music-6) ---------------------------


@router.post("/keys", response_model=MusicOwnKeyMadeOut, dependencies=READ)
async def music_own_key(body: MusicOwnPhoneIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """A music key for one player that signs in with an API key (OpenSubsonic): the key alone opens the
    songs the person may hear, at /rest/ and nothing else. Shown this once; made only from a person's
    own sign-in, while the server is on."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    if not await asyncio.to_thread(music_phones.is_on):
        raise ApiError(409, OFF, "music_server_off")
    if not body.name.strip():
        raise ApiError(422, "Give the phone a name.", "bad_request")
    try:
        key, item = await asyncio.to_thread(music_phones.make_key, principal.user_id, body.name)
    except ValueError as e:
        raise ApiError(409, "At most 20 music keys each. Remove one you no longer use first.", "music_keys_full") from e
    _log("api_token.created", principal, {"name": item["name"], "scopes": [music_phones.KEY_SCOPE]})
    return {"key": key, "item": item}


@router.delete("/keys/{token_id}", response_model=MusicOwnDoneOut, dependencies=READ)
async def music_own_key_remove(token_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Removes one of the person's music keys: that player stops at its next try."""
    refuse_unless_person(principal)
    mine = await asyncio.to_thread(music_phones.keys, principal.user_id)
    name = next((str(p["name"]) for p in mine if p["token_id"] == token_id), "")
    if not await asyncio.to_thread(music_phones.remove_key, principal.user_id, token_id):
        raise ApiError(404, "No such music key.", "not_found")
    _log("api_token.removed", principal, {"name": name, "scopes": [music_phones.KEY_SCOPE]})
    return {"status": "ok"}


@router.post("/folders", response_model=MusicOwnOut, dependencies=ADMIN)
async def music_own_folders(body: MusicOwnFolderIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Adds a shared folder, or a folder inside one, to the library (never a private folder, a link, the
    system's folders or one already in it), or removes an added one: its songs leave the library.
    Each person hears what their folder rights open there."""
    refuse_unless_person(principal)
    if body.action == "add":
        try:
            path = await asyncio.to_thread(music_folders.add, body.path)
        except music_folders.Refused as e:
            raise ApiError(422, str(e), e.code, extra={"params": e.params}) from e
        _log("music.folder.added", principal, {"folder": path})
        new = [path]
    else:
        path = body.path
        if not await asyncio.to_thread(music_folders.remove, path):
            raise ApiError(404, "That folder was not added to the library.", "not_found")
        _log("music.folder.removed", principal, {"folder": path})
        new = []
    if await asyncio.to_thread(music_phones.is_on):
        _sync_soon(new)
    return await asyncio.to_thread(_state, principal)


@router.put("/home", response_model=MusicOwnOut, dependencies=READ)
async def music_own_home(body: MusicOwnHomeIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's own Music folder (a folder named Music in their private folder) in their library, or
    not (off for everyone until they turn it on). Only they ever hear its songs."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    folder = ""
    if body.on:
        folder = await asyncio.to_thread(music_folders.own_folder, principal.username)
        if not folder:
            raise ApiError(
                409,
                "There is no folder named Music in your own folder yet. Make one in Files, then turn this on.",
                "music_no_own_folder",
            )
    await asyncio.to_thread(music_folders.set_home, principal.user_id, folder)
    if await asyncio.to_thread(music_phones.is_on):
        new = [p for p in dict(await asyncio.to_thread(music_folders.homes_of, principal.user_id)).values()]
        _sync_soon(new)
    return await asyncio.to_thread(_state, principal)


# --- shared household playlists (music-7) ----------------------------------------------------------


@router.put("/playlists/{playlist_id}", response_model=MusicOwnOut, dependencies=READ)
async def music_own_playlist_share(
    playlist_id: str, body: MusicOwnShareIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Shares one of the person's own playlists with the household, or stops sharing it (each playlist is
    off until its owner shares it). Everyone else then sees it in their players, read only, with only the
    songs their own folder rights let them hear. An administrator can stop sharing anyone's playlist."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    pl = await asyncio.to_thread(music_library.playlist, playlist_id)
    admin = _is_admin(principal)
    if pl is None or (pl["user"] != principal.user_id and not (admin and pl["public"])):
        raise ApiError(404, "No such playlist.", "not_found")  # another person's own playlists stay theirs
    details: dict[str, Any] = {"playlist": pl["name"]}
    if pl["user"] == principal.user_id:
        await asyncio.to_thread(music_library.set_public, pl["id"], body.shared, principal.user_id)
    elif body.shared:
        raise ApiError(403, "Only its owner can share a playlist.", "music_playlist_not_yours")
    else:  # an administrator stops another person's share
        await asyncio.to_thread(music_library.set_public, pl["id"], False)
        names = await asyncio.to_thread(music_phones.owners, {pl["user"]})
        details["owner"] = names.get(pl["user"], "")
    _log("music.playlist.shared" if body.shared else "music.playlist.unshared", principal, details)
    return await asyncio.to_thread(_state, principal)


# --- a one-time import from Navidrome, online extras (music-8) ----------------------------------------


def _import_soon(by: str) -> None:
    """The import in its own thread (a large library takes a while); the page asks how it went."""
    threading.Thread(target=music_import.run_quietly, args=(by,), name="music-import", daemon=True).start()


@router.get("/import", response_model=MusicOwnImportOut, dependencies=ADMIN)
async def music_own_import_state(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Where Navidrome's data is (or why it is not there), whether an import runs, and the last result."""
    refuse_unless_person(principal)
    return await asyncio.to_thread(music_import.status)


@router.post("/import", response_model=MusicOwnImportOut, dependencies=ADMIN)
async def music_own_import(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Brings over what the installed Navidrome kept for each person of the same name: playlists, stars,
    play counts and ratings, songs matched by path, then by tags. A copy of Navidrome's database is read;
    Navidrome is never changed or stopped. Safe to run again: nothing is brought over twice."""
    refuse_unless_person(principal)
    if not await asyncio.to_thread(music_phones.is_on):
        raise ApiError(409, OFF, "music_server_off")
    if music_import.running():
        raise ApiError(409, "An import from Navidrome is running already.", "music_import_running")
    try:
        await asyncio.to_thread(music_import.find)
    except music_import.NotFound as e:
        raise ApiError(409, str(e), e.code) from e
    _log("music.import.navidrome", principal, {})
    _import_soon(principal.username)
    return {**await asyncio.to_thread(music_import.status), "running": True}


@router.put("/extras", response_model=MusicOwnOut, dependencies=READ)
async def music_own_extras(body: MusicOwnExtrasIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's own online extras: artist and album notes from MusicBrainz, missing album covers from the
    Cover Art Archive and lyrics from LRCLIB, for their players. Only artist, album and song names are sent.
    Off until they turn it on; never for kids, guests or helpers."""
    refuse_unless_person(principal)
    if not music_phones.may_use(principal.role_id):
        raise ApiError(403, "Guests and helpers don't use the music server.", "music_not_for_you")
    if body.on and not music_phones.may_have_extras(principal.role_id):
        raise ApiError(403, "Online extras are not for kids' accounts.", "music_extras_not_for_kids")
    await asyncio.to_thread(music_phones.set_extras, principal.user_id, body.on)
    return await asyncio.to_thread(_state, principal)


# --- Hide explicit, per kid (Settings › People › Kids' rules) -------------------------------------

PEOPLE = [Depends(require_scope("users:write"))]


class MusicKidsOut(BaseModel):
    hide_explicit: list[str] = Field(description="The kids' account ids whose music leaves out explicit songs")


class MusicKidIn(BaseModel):
    hide_explicit: bool


class MusicKidOut(BaseModel):
    user_id: str
    hide_explicit: bool


@router.get("/kids", response_model=MusicKidsOut, dependencies=PEOPLE)
async def music_own_kids(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Which kids hear no song tagged explicit (off for each kid until an adult turns it on)."""
    refuse_unless_person(principal)
    return {"hide_explicit": await asyncio.to_thread(music_phones.hiding_explicit)}


@router.put("/kids/{user_id}", response_model=MusicKidOut, dependencies=PEOPLE)
async def music_own_kid(
    user_id: str, body: MusicKidIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Turns a kid's Hide explicit on or off: on, their library, search, lists and players' answers
    leave out every song tagged explicit, and such a song can't be played or downloaded."""
    from backend.users_db import get_user_by_id

    refuse_unless_person(principal)
    user = await asyncio.to_thread(get_user_by_id, user_id)
    if not user:
        raise ApiError(404, "No such person.", "not_found")
    if str(user.get("role_id") or "") != music_phones.KID:
        raise ApiError(409, "Only a kid's music can leave out explicit songs.", "music_not_a_kid")
    await asyncio.to_thread(music_phones.set_hide_explicit, str(user["id"]), body.hide_explicit)
    _log(
        "music.explicit.hidden" if body.hide_explicit else "music.explicit.shown",
        principal,
        {"person": str(user.get("username") or "")},
    )
    return {"user_id": str(user["id"]), "hide_explicit": body.hide_explicit}
