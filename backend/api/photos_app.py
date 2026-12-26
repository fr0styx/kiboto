"""The Photos app's routes: the library from Kib's index, people in photos, shared family albums
and the photos behind an album's share link.

The work is in backend/services/photo_library.py, photo_faces.py and photo_albums.py. Every
answer holds only photos the asking person may open, read from the index without waking a drive.
"""

import asyncio
import datetime
import secrets
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from backend.api.files import share_links
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.passwords import hash_password
from backend.rate_limit import rate_limit
from backend.services import (
    face_fetch,
    peer_link,
    photo_albums,
    photo_bursts,
    photo_faces,
    photo_folders,
    photo_library,
    photo_memories,
    photo_rule_store,
    photo_rules,
    photo_screen,
    photo_settings,
    photo_smart_albums,
    public_links,
    raw_develop,
)

router = APIRouter(tags=["Photos"])
READ = Depends(require_scope("shares:read", "storage:read", "system:view"))
ADMIN = Depends(require_scope("system:config"))
# changing names and albums: what a person may write to their own folders (guests and read-only tokens may not)
WRITE = Depends(require_scope("shares:user_write", "files:write", "storage:admin"))
LINK_SCOPES = ("files:write", "shares:user_write", "storage:admin")
NO_OUTSIDE_ROLES = ("kid", "guest")
NO_NAMING_ROLES = ("kid", "guest")  # names and hiding are the household's: kids and guests don't change them


def _user(principal: AuthenticatedPrincipal) -> str:
    return str(principal.username or "").lower()


def _refused(e: photo_albums.Refused) -> ApiError:
    return ApiError(e.status, str(e), e.code)


async def _albums(fn: Any, *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except photo_albums.Refused as e:
        raise _refused(e) from None


def _can_link(principal: AuthenticatedPrincipal) -> bool:
    """Whether the link buttons are offered: the route's scopes and the household's link rules, the
    same check the route makes (A11-QA-1)."""
    if principal.role_id in NO_OUTSIDE_ROLES or not any(principal.has_scope(s) for s in LINK_SCOPES):
        return False
    try:
        share_links.may_make_links(principal)
    except ApiError:
        return False
    return True


def _link_rules() -> dict[str, Any]:
    """The household's rules a new link follows, so the page asks for a password or picks an end the
    server will take."""
    from backend.services import files_settings

    rules = files_settings.load()["links"]
    return {k: rules[k] for k in ("always_password", "allow_no_end", "default_days")}


# ---------- the library ----------


def _collect_photos_overview(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    found = photo_library.overview(principal)
    admin = photo_albums.is_admin(principal)
    faces = photo_faces.status(False)
    me = _user(principal)
    return {
        **found,
        "favourites": photo_library.favourite_count(principal) if found["index"] else 0,
        "reading": photo_folders.reading(admin),
        "faces": faces,
        "is_admin": admin,
        "can_link": _can_link(principal),
        "link_rules": _link_rules(),
        "can_name": principal.role_id not in NO_NAMING_ROLES,
        "can_album": principal.role_id != "guest",
        "raw_develop": raw_develop.enabled(),  # the viewer asks for developed RAW photos
        "me": me,
        "prefs": photo_settings.prefs(me),
        "friends": peer_link.friends_enabled(),  # albums shared with friends' boxes (F9)
        "cast": _cast_on(),  # Play on TV: photo slideshows on a TV (cast_slides)
    }


@router.get("/photos/overview", dependencies=[READ])
async def photos_overview(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What the app starts from: whether Kib's index is there and how many photos it holds for this
    person, how many of them are their favourites, whether Kib reads now (the Library's status
    line), whether people grouping is on (and a face model is here), and what the person may do."""
    return await asyncio.to_thread(_collect_photos_overview, principal)


def _cast_on() -> bool:
    from backend.services import cast

    return bool(cast.settings()["enabled"])


@router.get("/photos/timeline", dependencies=[READ])
async def photos_timeline(
    offset: int = 0,
    limit: int = 200,
    group: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Every photo of the person's by the day (month or year, as they chose, or as `group` asks: the
    app's Days zoom asks for days) it was taken, newest first unless they chose oldest, a page at a
    time."""
    p = await asyncio.to_thread(photo_settings.prefs, _user(principal))
    by = group if group in photo_library.GROUP_LEN else p["group"]
    return await asyncio.to_thread(photo_library.timeline, principal, offset, limit, by, p["order"] == "oldest")


@router.get("/photos/timeline/months", dependencies=[READ])
async def photos_timeline_months(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The timeline's months in its order, each with its count, its places and up to five covers with
    a thumbnail Kib keeps: what the app's Years and Months zooms and its date scrubber are drawn
    from, before any photo of a month is loaded. From Kib's index alone (no drive wakes)."""
    p = await asyncio.to_thread(photo_settings.prefs, _user(principal))
    return await asyncio.to_thread(photo_library.months, principal, p["order"] == "oldest")


@router.get("/photos/folders", dependencies=[READ])
async def photos_folders(
    path: str = "",
    offset: int = 0,
    limit: int = 200,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The Folders view: the folders Photos reads (no path), or one of them with the folders below
    it and its own photos, from Kib's index alone (no drive wakes). 404 not_a_photo_folder for a
    folder that isn't one Photos reads or that the person may not open."""
    p = await asyncio.to_thread(photo_settings.prefs, _user(principal))
    try:
        return await asyncio.to_thread(
            photo_folders.folder, principal, path[:4096], offset, limit, p["group"], p["order"] == "oldest"
        )
    except photo_folders.NotAPhotoFolder as e:
        raise ApiError(404, str(e), "not_a_photo_folder") from None


@router.get("/photos/on-this-day", dependencies=[READ])
async def photos_on_this_day(
    date: str | None = None,
    year: int | None = Query(default=None, ge=1, le=9999),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Photos taken on this day (YYYY-MM-DD, today when left out) in earlier years, by year; with
    `year`, only that year, with every photo of the day (a memory opened in the viewer)."""
    try:
        day = datetime.date.fromisoformat(date) if date else datetime.date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail="date is YYYY-MM-DD") from None
    p = await asyncio.to_thread(photo_settings.prefs, _user(principal))
    skipped = not p["on_this_day"] or day.strftime("%m-%d") in p["skip_dates"]
    found = {"date": day.strftime("%m-%d"), "total": 0, "years": []}
    if not skipped:
        found = await asyncio.to_thread(photo_library.on_this_day, principal, day, year)
    want = p["year_albums"] and year is None  # one year's photos for the viewer need no year albums
    years = await asyncio.to_thread(photo_library.years, principal) if want else []
    return {**found, "skipped": skipped, "year_albums": years}


def _today(date: str | None) -> datetime.date:
    try:
        return datetime.date.fromisoformat(date) if date else datetime.date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail="date is YYYY-MM-DD") from None


@router.get("/photos/memories", dependencies=[READ])
async def photos_memories(date: str | None = None, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Memories beside On this day and trips: a month with many photos at one place, a named
    person's birthday (only when the household set it in People) and themed sets from Kib's labels.
    From the index alone, as the person: none when they turned Memories off."""
    day = _today(date)
    p = await asyncio.to_thread(photo_settings.prefs, _user(principal))
    if not p["memories"]:
        return {"memories": []}
    found = await asyncio.to_thread(photo_memories.memories, principal, day, set(p["hidden_people"]))
    return {"memories": found}


@router.get("/photos/memories/photos", dependencies=[READ])
async def photos_memory_photos(
    key: str = Query(max_length=300),
    date: str | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=photo_library.MAX_PAGE),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A memory's photos by day (its key from GET /photos/memories), read again as the person."""
    day = _today(date)
    p = await asyncio.to_thread(photo_settings.prefs, _user(principal))
    try:
        return await asyncio.to_thread(
            photo_memories.photos, principal, key, day, offset, limit, set(p["hidden_people"])
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


@router.get("/photos/albums", dependencies=[READ])
async def photos_smart_albums(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Smart albums: the places and the things the person's photos show (from Kib's index)."""
    return await asyncio.to_thread(photo_library.smart_albums, principal)


@router.get("/photos/album", dependencies=[READ])
async def photos_album(
    kind: str,
    key: str,
    offset: int = 0,
    limit: int = 200,
    cell: float | None = None,
    folder: str = Query(default="", max_length=4096),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The photos of one smart album: kind place, thing, cell (a map square, of the person's level
    of detail unless `cell` says) or year; `folder` (a map of one folder): only those inside it, 404
    not_a_photo_folder as the Folders view."""
    if cell is None:
        cell = photo_settings.cell(await asyncio.to_thread(photo_settings.prefs, _user(principal)))
    where = await _map_folder(folder, principal)
    try:
        return await asyncio.to_thread(photo_library.album, principal, kind, key, offset, limit, cell, where)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


async def _map_folder(folder: str, principal: AuthenticatedPrincipal) -> str:
    """The folder a map is limited to ("" for none), checked as the Folders view checks it."""
    if not folder:
        return ""
    try:
        return await asyncio.to_thread(photo_folders.checked, principal, folder)
    except photo_folders.NotAPhotoFolder as e:
        raise ApiError(404, str(e), "not_a_photo_folder") from None


@router.get("/photos/favourites", dependencies=[READ])
async def photos_favourites(
    offset: int = 0, limit: int = 200, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """The person's favourite photos (the viewer's star), by day, a page at a time: only photos in
    the index that their library shows, so no drive wakes."""
    return await asyncio.to_thread(photo_library.favourites, principal, offset, limit)


@router.get("/photos/map", dependencies=[READ])
async def photos_map(
    cell: float | None = None,
    folder: str = Query(default="", max_length=4096),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Where the photos were taken, in squares of `cell` degrees (the person's level of detail
    unless given), for the app's offline map; `folder`: only the photos inside that folder (a
    folder of the Folders view, 404 not_a_photo_folder otherwise), read with the same rights."""
    if cell is None:
        cell = photo_settings.cell(await asyncio.to_thread(photo_settings.prefs, _user(principal)))
    where = await _map_folder(folder, principal)
    return await asyncio.to_thread(photo_library.map_points, principal, cell, where)


@router.get("/photos/search", dependencies=[READ])
async def photos_search(
    q: str = "", offset: int = 0, limit: int = 200, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Photos whose caption, tags, place, file name or text read in them hold every word; with
    the household's Immich switch on, also the person's own Immich photos (when they connected)."""
    found = await asyncio.to_thread(photo_library.search, principal, q[:200], offset, limit)
    if offset == 0 and photo_settings.household()["immich"] and q.strip():
        from backend.services.immich_photos import smart_search

        found["immich"] = await asyncio.to_thread(smart_search, _user(principal), q[:200], 24)
    return found


# ---------- bursts and photo rules ----------


@router.get("/photos/bursts/{key}", dependencies=[READ])
async def photos_burst(key: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """{key, items}: the photos of one burst (photo_bursts.py) in the order they were taken, as the
    Library's stacked tile names it; only photos the person may open, from the index (no drive wakes)."""
    if not photo_bursts.KEY.match(key):
        raise ApiError(404, "No such burst.", "burst_not_found")

    def one() -> list[dict[str, Any]]:
        ids = photo_library.bursts(principal).get(key) or []
        found = photo_library.details(ids, principal)
        return [found[i] for i in ids if i in found]

    items = await asyncio.to_thread(one)
    if len(items) < 2:
        raise ApiError(404, "No such burst.", "burst_not_found")
    return {"key": key, "items": items}


class PhotoRuleIn(BaseModel):
    when: Literal["screenshot", "folder", "phone", "person"]
    value: str = Field(default="", max_length=photo_rule_store.MAX_VALUE)
    then: Literal["album", "favourite", "hide"]
    target: str = Field(default="", max_length=64)


class PhotoRulesOut(BaseModel):
    rules: list[dict[str, Any]]
    max: int
    me: str  # the person's own name: their own phone's rule reads "From my phone"


async def _rules_out(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    rules = await asyncio.to_thread(photo_rules.listed, principal)
    return {"rules": rules, "max": photo_rule_store.MAX_RULES, "me": _user(principal)}


def _rules_refused(e: photo_rules.Refused) -> ApiError:
    return ApiError(400, str(e), e.code)


@router.get("/photos/rules", dependencies=[READ], response_model=PhotoRulesOut)
async def photos_rules(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's photo rules (Photo settings › Bursts and rules), each with how many photos it matched."""
    return await _rules_out(principal)


@router.post("/photos/rules", dependencies=[WRITE], response_model=PhotoRulesOut)
async def photos_rule_add(req: PhotoRuleIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes a rule for the person's own new photos: when it is a screenshot, in a folder, from a
    person's phone, or shows a person, then add it to a shared album, mark it as a favourite or hide
    it from the Library. It acts on photos read from now on, never deletes one. Guests make none."""
    if principal.role_id == "guest":
        raise ApiError(403, "Guests can't make photo rules.", "rule_guest")
    try:
        await asyncio.to_thread(photo_rules.make, principal, req.when, req.value, req.then, req.target)
    except photo_rules.Refused as e:
        raise _rules_refused(e) from None
    photo_library.forget_snapshots()
    return await _rules_out(principal)


@router.delete("/photos/rules/{rule_id}", dependencies=[WRITE], response_model=PhotoRulesOut)
async def photos_rule_delete(rule_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes one of the person's rules; photos it hid show in the Library again."""
    if not await asyncio.to_thread(photo_rule_store.delete, _user(principal), rule_id[:32]):
        raise ApiError(404, "No such rule.", "rule_not_found")
    photo_library.forget_snapshots()
    return await _rules_out(principal)


# ---------- photo settings ----------


class PhotosPrefsIn(BaseModel):
    start: str | None = Field(default=None, max_length=16)
    order: str | None = Field(default=None, max_length=16)
    group: str | None = Field(default=None, max_length=16)
    people: bool | None = None
    hidden_people: list[int] | None = Field(default=None, max_length=photo_settings.MAX_HIDDEN)
    on_this_day: bool | None = None
    year_albums: bool | None = None
    skip_dates: list[str] | None = Field(default=None, max_length=photo_settings.MAX_SKIPS)
    map: bool | None = None
    map_detail: str | None = Field(default=None, max_length=16)
    my_uploads: bool | None = None
    link_days: int | None = None
    link_password: bool | None = None
    square: bool | None = None
    memories: bool | None = None
    bursts: bool | None = None
    folder: str | None = Field(default=None, max_length=photo_settings.MAX_FOLDER)
    album_sort: str | None = Field(default=None, max_length=16)
    sidecar: bool | None = None


class PhotosHouseholdIn(BaseModel):
    raw: bool | None = None
    jxl: bool | None = None
    immich: bool | None = None
    auto_add: bool | None = None
    develop: bool | None = Field(default=None, description="Develop RAW photos on this NAS (LibRaw)")
    develop_cache_mb: Literal[512, 1024, 2048, 4096, 8192] | None = Field(
        default=None, description="How much the developed RAW pictures may keep, in MB (oldest dropped first)"
    )


def _household_view(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """Household → what an administrator sees: the switches, the folder list with each folder's
    apps, and how far Kib got (all from settings and the index; no drive wakes)."""
    from backend.services import media_folders
    from backend.services.photo_formats import jxl_decoder

    try:
        watched = photo_folders._engine().get_config().get("watched_paths") or []
    except (OSError, ValueError, RuntimeError, AttributeError):
        watched = []
    tab = media_folders.table()
    paths = [str(p) for p in watched if str(p).strip()]
    states = photo_folders.folder_states(principal, paths)
    folders = [{"path": p, "apps": media_folders.apps_of(p, tab), **states[p]} for p in paths]
    return {
        **photo_settings.household(),
        "jxl_decoder": jxl_decoder(),
        "develop_ready": bool(raw_develop.program()),  # LibRaw is in this image (or Kiboto OS)
        "develop_used": raw_develop.used_bytes(),
        "folders": folders,
        "indexing": photo_folders.indexing(principal),
    }


def _settings_view(principal: AuthenticatedPrincipal) -> dict[str, Any]:
    from backend.services import immich_photos

    admin = photo_albums.is_admin(principal)
    cfg = immich_photos._cfg()
    mine = cfg["keys"].get(_user(principal))
    return {
        "me": photo_settings.prefs(_user(principal)),
        "is_admin": admin,
        "household": _household_view(principal) if admin else None,
        # whether the person connected their Immich (no look for its container: that asks Docker)
        "immich": {"on": photo_settings.household()["immich"], "connected": bool(cfg.get("url") and mine)},
    }


@router.get("/photos/settings", dependencies=[READ])
async def photos_settings(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Photo settings: the person's own ("For me"), and for an administrator the household's."""
    return await asyncio.to_thread(_settings_view, principal)


@router.put("/photos/settings/me", dependencies=[READ])
async def photos_settings_me(req: PhotosPrefsIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Changes the person's own photo settings (values Photos doesn't know are left as they were)."""
    changes = req.model_dump(exclude_none=True)
    me = await asyncio.to_thread(photo_settings.save_prefs, _user(principal), changes)
    photo_library.forget_snapshots()
    return {"me": me}


class LookAlikeHideIn(BaseModel):
    id: str = Field(..., pattern=r"^[0-9a-f]{16}$")  # a set's id from GET /media/duplicates?kind=photo
    hidden: bool = True  # false: shows the set again (the toast's Undo)


class LookAlikeHideOut(BaseModel):
    status: str
    hidden: int  # sets this person hides now


@router.post("/photos/look-alikes/hide", dependencies=[READ], response_model=LookAlikeHideOut)
async def photos_look_alike_hide(
    req: LookAlikeHideIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Not look-alikes: hides one set from this person's Look-alikes for good, or shows it again.
    Their own list only; no photo is touched."""
    n = await asyncio.to_thread(photo_settings.mark_not_alike, _user(principal), req.id, req.hidden)
    photo_library.forget_snapshots()
    return {"status": "ok", "hidden": n}


@router.put("/photos/settings/household", dependencies=[ADMIN])
async def photos_settings_household(
    req: PhotosHouseholdIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """An administrator changes the household's photo settings: RAW and JPEG XL photos read, RAW
    photos developed on this NAS and how much of them is kept, Immich's library in Photos, folders
    photos arrive in added by themselves."""
    await asyncio.to_thread(photo_settings.save_household, req.model_dump(exclude_none=True))
    photo_library.forget_snapshots()
    return await asyncio.to_thread(_household_view, principal)


@router.post("/photos/settings/scan", dependencies=[ADMIN])
async def photos_settings_scan(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Scan now: Kib reads Photos' folders on drives that are awake; the others wait for their
    drive to wake (no drive is woken for it)."""
    found = await asyncio.to_thread(photo_folders.scan_now, principal)
    photo_library.forget_snapshots()
    return {**found, "indexing": await asyncio.to_thread(photo_folders.indexing, principal)}


# ---------- people in photos ----------


class PhotosFacesIn(BaseModel):
    enabled: bool | None = None
    kids_allowed: list[str] | None = Field(default=None, max_length=200)


class PhotosForgetIn(BaseModel):
    delete_model: bool = False


class PhotosPersonIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    hidden: bool | None = None
    # "YYYY-MM-DD", "MM-DD" without the year, "" to clear (only for birthday memories)
    birthday: str | None = Field(default=None, max_length=10)


@router.get("/photos/faces", dependencies=[READ])
async def photos_faces(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Whether people grouping is on and which face model reads faces; for an administrator also
    the kids allowed and how far it got."""
    return await asyncio.to_thread(photo_faces.status, photo_albums.is_admin(principal))


@router.put("/photos/faces", dependencies=[ADMIN])
async def photos_faces_put(req: PhotosFacesIn):
    """An administrator turns people grouping on or off and chooses the kids whose photos may be read."""
    await asyncio.to_thread(photo_faces.save_settings, req.enabled, req.kids_allowed)
    photo_library.forget_snapshots()
    return await asyncio.to_thread(photo_faces.status, True)


@router.post("/photos/faces/forget", dependencies=[ADMIN])
async def photos_faces_forget(req: PhotosForgetIn | None = None):
    """Deletes every face, person and name found in photos, and turns people grouping off; with
    delete_model also the downloaded face model."""
    try:
        await asyncio.to_thread(photo_faces.forget_all, bool(req and req.delete_model))
    except face_fetch.FetchError as e:
        raise _fetch_refused(e) from None
    photo_library.forget_snapshots()
    return await asyncio.to_thread(photo_faces.status, True)


def _fetch_refused(e: face_fetch.FetchError) -> ApiError:
    return ApiError(409, str(e), e.code, extra={"params": e.params})


@router.post("/photos/faces/model", dependencies=[ADMIN])
async def photos_face_model_fetch():
    """Starts the one-time download of the face model (YuNet and SFace with OpenCV and NumPy, from
    fixed addresses, checked against fixed SHA-256 fingerprints) as a task in the Jobs centre."""
    try:
        await asyncio.to_thread(photo_faces.fetch_model)
    except face_fetch.FetchError as e:
        raise _fetch_refused(e) from None
    return await asyncio.to_thread(photo_faces.status, True)


@router.post("/photos/faces/model/cancel", dependencies=[ADMIN])
async def photos_face_model_cancel():
    """Stops the face model download; the part fetched so far is deleted."""
    await asyncio.to_thread(face_fetch.cancel)
    return await asyncio.to_thread(photo_faces.status, True)


@router.delete("/photos/faces/model", dependencies=[ADMIN])
async def photos_face_model_delete():
    """Deletes the downloaded face model files (faces already found stay until Forget everything);
    409 face_model_busy while a download is still stopping."""
    try:
        await asyncio.to_thread(face_fetch.delete_files)
    except face_fetch.FetchError as e:
        raise _fetch_refused(e) from None
    return await asyncio.to_thread(photo_faces.status, True)


def _faces_on() -> None:
    if not photo_faces.settings()["enabled"]:
        raise ApiError(409, "People in photos is off on this Kiboto.", "faces_off")


@router.get("/photos/people", dependencies=[READ])
async def photos_people(hidden: bool = False, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The people in photos this person may open (hidden=true: the people someone hid)."""
    await asyncio.to_thread(_faces_on)
    await asyncio.to_thread(photo_faces.start)
    found = await asyncio.to_thread(photo_faces.people, principal, hidden)
    mine = set((await asyncio.to_thread(photo_settings.prefs, _user(principal)))["hidden_people"])
    return {"people": [{**p, "hidden_by_me": p["person_id"] in mine} for p in found]}


@router.get("/photos/photo-people", dependencies=[READ])
async def photos_photo_people(
    file_id: int | None = None,
    path: str = Query(default="", max_length=4096),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The people found in one photo this person may open, for the viewer's details (Photos' by
    `file_id`, the Files picture viewer's by `path`): none while people grouping is off, and none
    of those this person hid from their People."""
    if file_id is None and not path:
        raise HTTPException(status_code=422, detail="Name the photo: file_id or path.")
    if not (await asyncio.to_thread(photo_faces.settings))["enabled"]:
        return {"enabled": False, "people": []}
    if file_id is None:
        file_id, found = await asyncio.to_thread(photo_faces.in_photo_at, path, principal)
    else:
        found = await asyncio.to_thread(photo_faces.in_photo, file_id, principal)
    mine = set((await asyncio.to_thread(photo_settings.prefs, _user(principal)))["hidden_people"])
    # file_id: the photo's id in the index, for the small picture each face is cut from
    return {"enabled": True, "file_id": file_id, "people": [p for p in found if p["person_id"] not in mine]}


@router.get("/photos/people/{person_id}", dependencies=[READ])
async def photos_person(
    person_id: int,
    offset: int = 0,
    limit: int = 200,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """The photos this person may open that show one person, by day."""
    await asyncio.to_thread(_faces_on)
    ids = await asyncio.to_thread(photo_faces.files_of, person_id, principal)
    return {"person_id": person_id, **await asyncio.to_thread(photo_library.of_ids, principal, ids, offset, limit)}


@router.put("/photos/people/{person_id}", dependencies=[WRITE])
async def photos_person_put(
    person_id: int, req: PhotosPersonIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Names a person for the whole household, or hides them from People. A name another person
    has puts the two together only when that person is in photos the namer may open too (else it
    is a plain rename, and nothing tells of the other). A birthday ("YYYY-MM-DD", "MM-DD", "" to
    clear) is the household's too, for birthday memories. Kids and guests can't."""
    if req.birthday is not None:
        try:
            photo_faces.birthday_of(req.birthday)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
    await asyncio.to_thread(_faces_on)
    if principal.role_id in NO_NAMING_ROLES:
        raise ApiError(403, "Kids and guests can't name or hide people.", "faces_guest")
    if not await asyncio.to_thread(photo_faces.files_of, person_id, principal):
        raise ApiError(404, "This person is not in photos you can open.", "person_not_found")
    out: dict[str, Any] = {"person_id": person_id}

    def seen(other: int) -> bool:
        return bool(photo_faces.files_of(other, principal))

    try:
        if req.name is not None:
            out = await asyncio.to_thread(photo_faces.name_person, person_id, req.name, _user(principal), seen)
        if req.hidden is not None:
            await asyncio.to_thread(photo_faces.hide_person, out["person_id"], req.hidden)
            out["hidden"] = req.hidden
        if req.birthday is not None:
            set_day = await asyncio.to_thread(photo_faces.set_birthday, out["person_id"], req.birthday)
            out = {**set_day, **out}
    except KeyError:
        raise ApiError(404, "This person is not in photos you can open.", "person_not_found") from None
    photo_library.forget_snapshots()
    return out


# ---------- shared family albums ----------


class PhotosAlbumIn(BaseModel):
    title: str = Field(max_length=200)
    users: list[str] = Field(default_factory=list, max_length=200)
    groups: list[str] = Field(default_factory=list, max_length=64)


class PhotosAlbumChange(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    users: list[str] | None = Field(default=None, max_length=200)
    groups: list[str] | None = Field(default=None, max_length=64)


class PhotosAlbumPaths(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=photo_albums.MAX_ADD)


class PhotosAlbumLinkIn(BaseModel):
    # as a Files link (A11-QA-1): -1 (nothing said) is the household's default end, null or 0 no end
    # (a password and the household's leave), at most the longest end a Files link may have
    expires_hours: int | None = Field(default=-1, ge=-1, le=share_links.LINK_MAX_HOURS)
    password: str | None = Field(default=None, max_length=200)
    # the maker's language: the album's page for outsiders is written in it
    language: str | None = Field(default=None, max_length=8)


@router.get("/photos/invitees", dependencies=[WRITE])
async def photos_invitees(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The people and groups an album can be shared with (names only), for those who make and
    change albums: guests and read-only tokens don't get the list of accounts."""

    def people() -> dict[str, Any]:
        from backend.services import people_groups
        from backend.users_db import list_users

        me = _user(principal)
        users = [
            {"username": str(u["username"]).lower(), "name": u.get("display_name") or u["username"]}
            for u in list_users()
            if u.get("status", "active") == "active" and str(u["username"]).lower() != me
        ]
        return {"users": users, "groups": sorted(people_groups.list_groups())}

    return await asyncio.to_thread(people)


class PhotoAlbumRef(BaseModel):
    id: str
    title: str


class PhotoInAlbumsOut(BaseModel):
    albums: list[PhotoAlbumRef]


@router.get("/photos/in-albums", dependencies=[READ], response_model=PhotoInAlbumsOut)
async def photos_in_albums(
    path: str = Query(..., max_length=4096), principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """The albums that hold one photo (the viewer's Details), of those this person sees in Albums:
    the ones they made or are invited to. Nothing for a photo they may not open."""
    return {"albums": await asyncio.to_thread(photo_albums.holding, path, principal)}


def _with_links(albums: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """Albums' cards say whether a link for outsiders works now: the newest live one of each album
    the person may share (when it ends, whether it asks a password; never its address). The others
    get None, so an invited person never learns of a maker's links."""
    ids = {a["id"] for a in albums if a.get("can_manage")}
    best: dict[str, dict[str, Any]] = {}
    for link in share_links._load_share_links().values() if ids else ():
        aid = link.get("album_id")
        if link.get("kind") != "album" or aid not in ids or share_links._stopped(link):
            continue
        if link.get("expires_at") and now > link["expires_at"]:
            continue
        if (link.get("created_at") or 0) >= (best.get(aid, {}).get("created_at") or 0):
            best[aid] = link
    for a in albums:
        live = best.get(a["id"])
        a["link"] = {"expires_at": live.get("expires_at"), "password": bool(live.get("has_password"))} if live else None
    return albums


@router.get("/photos/shared-albums", dependencies=[READ])
async def photos_shared_albums(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The albums this person made or is invited to, each with its live link for outsiders (makers)."""
    albums = await asyncio.to_thread(photo_albums.mine, principal)
    return {"albums": await asyncio.to_thread(_with_links, albums, time.time())}


@router.post("/photos/shared-albums", dependencies=[WRITE])
async def photos_shared_album_new(
    req: PhotosAlbumIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Makes an album and invites people and groups; everyone invited can add photos to it."""
    return await _albums(photo_albums.create, principal, req.title, req.users, req.groups)


@router.get("/photos/shared-albums/{album_id}", dependencies=[READ])
async def photos_shared_album(album_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """An album with the photos this person may open, by day; `hidden` counts the others."""
    return await _albums(photo_albums.view, album_id, principal)


@router.put("/photos/shared-albums/{album_id}", dependencies=[WRITE])
async def photos_shared_album_put(
    album_id: str, req: PhotosAlbumChange, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Renames the album or changes who is invited (its maker or an administrator)."""
    return await _albums(photo_albums.update, album_id, principal, req.title, req.users, req.groups)


@router.delete("/photos/shared-albums/{album_id}", dependencies=[WRITE])
async def photos_shared_album_delete(album_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes the album (never the photos in it) and its share links: its maker or an administrator."""
    await _albums(photo_albums.delete, album_id, principal)
    async with share_links._SHARE_LOCK:
        links = share_links._load_share_links()
        kept = {k: v for k, v in links.items() if not (v.get("kind") == "album" and v.get("album_id") == album_id)}
        if len(kept) != len(links):
            share_links._save_share_links(kept)
    return {"deleted": album_id}


@router.post("/photos/shared-albums/{album_id}/photos", dependencies=[WRITE])
async def photos_shared_album_add(
    album_id: str, req: PhotosAlbumPaths, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Adds photos the person may open; `skipped` says why the others were not added."""
    return await _albums(photo_albums.add, album_id, principal, req.paths)


@router.post("/photos/shared-albums/{album_id}/photos/remove", dependencies=[WRITE])
async def photos_shared_album_remove(
    album_id: str, req: PhotosAlbumPaths, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Takes photos out of the album (the files stay): your own, or any in an album you made."""
    return await _albums(photo_albums.remove, album_id, principal, req.paths)


# ---------- smart albums: saved searches that fill themselves ----------


class SmartRuleIn(BaseModel):
    kind: str = Field(max_length=16)
    id: int | None = None
    key: str | None = Field(default=None, max_length=200)
    q: str | None = Field(default=None, max_length=200)
    path: str | None = Field(default=None, max_length=4096)
    # "from" is a Python word: the field is named from_ and read and written as "from"
    from_: str | None = Field(default=None, max_length=10, alias="from")
    to: str | None = Field(default=None, max_length=10)

    model_config = ConfigDict(populate_by_name=True)

    def kept(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, exclude_none=True)


class SmartAlbumIn(BaseModel):
    title: str = Field(max_length=200)
    match: str = Field(default="all", max_length=8)
    rules: list[SmartRuleIn] = Field(min_length=1, max_length=photo_smart_albums.MAX_RULES)
    users: list[str] = Field(default_factory=list, max_length=200)
    groups: list[str] = Field(default_factory=list, max_length=64)


class SmartAlbumChange(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    match: str | None = Field(default=None, max_length=8)
    rules: list[SmartRuleIn] | None = Field(default=None, min_length=1, max_length=photo_smart_albums.MAX_RULES)
    users: list[str] | None = Field(default=None, max_length=200)
    groups: list[str] | None = Field(default=None, max_length=64)


class SmartAlbumsOut(BaseModel):
    albums: list[dict[str, Any]]


class SmartChoicesOut(BaseModel):
    people: list[dict[str, Any]]
    places: list[dict[str, Any]]
    things: list[dict[str, Any]]
    cameras: list[dict[str, Any]]
    folders: list[dict[str, Any]]


class SmartDeletedOut(BaseModel):
    deleted: str


@router.get("/photos/smart-albums", dependencies=[READ], response_model=SmartAlbumsOut)
async def photos_smart_album_list(
    bare: bool = False, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """The smart albums this person made or is invited to, each read as them (only photos they may
    open count); `bare`: their names and people only, nothing read (the sidebar's count)."""
    return {"albums": await asyncio.to_thread(photo_smart_albums.mine, principal, bare)}


@router.get("/photos/smart-albums/choices", dependencies=[READ], response_model=SmartChoicesOut)
async def photos_smart_album_choices(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What a rule can name, from this person's own library: people (named, when people in photos is
    on), places, things, cameras and folders, most photos first."""
    return await asyncio.to_thread(photo_smart_albums.choices, principal)


@router.post("/photos/smart-albums", dependencies=[WRITE], response_model=dict[str, Any])
async def photos_smart_album_new(req: SmartAlbumIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes a smart album: a name, rules (match all or any) and the people and groups invited."""
    rules = [r.kept() for r in req.rules]
    return await _albums(photo_smart_albums.create, principal, req.title, req.match, rules, req.users, req.groups)


@router.get("/photos/smart-albums/{album_id}", dependencies=[READ], response_model=dict[str, Any])
async def photos_smart_album(
    album_id: str,
    offset: int = 0,
    limit: int = 200,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A page of the photos the album's rules take that this person may open, by day."""
    return await _albums(photo_smart_albums.view, album_id, principal, offset, limit)


@router.put("/photos/smart-albums/{album_id}", dependencies=[WRITE], response_model=dict[str, Any])
async def photos_smart_album_put(
    album_id: str, req: SmartAlbumChange, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Renames the album, changes its rules or who is invited (its maker or an administrator)."""
    changes = req.model_dump(exclude_none=True, exclude={"rules"})
    if req.rules is not None:
        changes["rules"] = [r.kept() for r in req.rules]
    return await _albums(photo_smart_albums.update, album_id, principal, changes)


@router.delete("/photos/smart-albums/{album_id}", dependencies=[WRITE], response_model=SmartDeletedOut)
async def photos_smart_album_delete(album_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes the smart album (its maker or an administrator): no photo is touched."""
    await _albums(photo_smart_albums.delete, album_id, principal)
    return {"deleted": album_id}


@router.post(
    "/photos/shared-albums/{album_id}/link",
    dependencies=[Depends(require_scope(*LINK_SCOPES)), Depends(rate_limit("share.create", 30, 3600))],
)
async def photos_shared_album_link(
    album_id: str, req: PhotosAlbumLinkIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """A share link for outsiders (today's share links, listed and stopped with the others): it
    shows the album's photos its maker may open, as screen-size copies without their metadata. The
    household's link rules (Files' Settings) apply as to a Files link: the same checks (A11-QA-1)."""
    album = await _albums(photo_albums.album_for_link, album_id, principal)
    await asyncio.to_thread(share_links.may_make_links, principal)
    now = time.time()
    expires_at, _rules = await asyncio.to_thread(share_links.link_end, req.expires_hours, req.password, now)
    reach = await _albums(photo_albums.link_reach, album, principal)
    password = (req.password or "").strip()
    token = secrets.token_urlsafe(24)
    link = {
        "token": token,
        "kind": "album",
        "album_id": album["id"],
        "path": "",
        "is_dir": True,
        "filename": album["title"],
        "label": album["title"],
        "created_by": principal.username,
        "created_by_id": principal.user_id,  # the maker is this account, never a later one of the same name
        "created_at": now,
        "expires_at": expires_at,
        "max_downloads": None,
        "download_count": 0,
        "has_password": bool(password),
        "password_hash": await asyncio.to_thread(hash_password, password) if password else None,
        "language": _page_language(req.language),
    }
    async with share_links._SHARE_LOCK:
        links = share_links._drop_long_expired(share_links._load_share_links(), now)
        links[token] = link
        share_links._save_share_links(links)
    out = {k: v for k, v in link.items() if k != "password_hash"}
    return {**out, **reach, "url": f"/api/fs/shared/{token}", "public_url": public_links.public_url(token)}


def _page_language(asked: str | None) -> str:
    """The maker's language when it is one Kiboto speaks, else the household's."""
    from backend.i18n import LANGS
    from backend.services.notifications import alert_language

    return asked if asked in LANGS else alert_language()


def _album_link_photo(token: str, n: int, key: str, thumb: bool) -> tuple[bytes, str]:
    link = share_links._load_share_links().get(token)
    if not link or link.get("kind") != "album":
        raise HTTPException(status_code=404, detail="Share link not found or revoked")
    if link.get("expires_at") and time.time() > link["expires_at"]:
        raise HTTPException(status_code=410, detail="Share link has expired")
    if share_links._stopped(link):  # its maker was deleted, or is now a kid or a guest (SEC-6)
        raise HTTPException(status_code=410, detail="This share link is no longer available")
    if not photo_albums.view_key_ok(token, key):
        raise HTTPException(status_code=403, detail="Open the album's page again.")
    if thumb:  # the grid: the index's small picture, so the page wakes no drive
        small = photo_albums.link_thumb(link, n)
        if small is None:
            raise HTTPException(status_code=404, detail="This photo can't be shown.")
        return small, "image/webp" if small[:4] == b"RIFF" else "image/jpeg"
    real = photo_albums.link_photo(link, n)
    if real is None:
        raise HTTPException(status_code=404, detail="This photo is no longer in the album.")
    try:
        found = photo_screen.copy(real, photo_screen.SCREEN)
    except (OSError, photo_screen.TooLarge):
        found = None
    if found is None:
        raise HTTPException(status_code=404, detail="This photo can't be shown.")
    return found


@router.get("/fs/shared/{token}/photo/{n}")
@router.get("/shared/{token}/photo/{n}")
async def album_link_photo(token: str, n: int, request: Request, k: str = "", thumb: bool = False):
    """One photo of an album's share link (no account needed): a screen-size copy, or the index's
    small one for the page's grid. `k` is the key from the album's page."""
    from backend.rate_limit import hit as _rl_hit

    wait = _rl_hit(f"share.photo:{share_links._get_client_ip(request)}", 600, 60)
    if wait:
        raise HTTPException(status_code=429, detail=f"Too many requests. Try again in {wait}s.")
    data, mime = await asyncio.to_thread(_album_link_photo, token, n, k, thumb)
    return Response(
        content=data,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"},
    )
