"""
Kiboto - Calendar: outside calendars (feeds), the .ics export and the desktop widget's list.
Calendar's own calendars, events, tasks and notes are backend/api/calendar_app.py and
backend/services/calendar_store.py (calcv-a); both keep their data in calendar_data.json.
Adheres strictly to AGENTS.md §1.2 Spindown-Safe and §1.4 Cryptographic Security & SSRF Invariants.
"""

import asyncio
import dataclasses
import datetime as dt
import http.client
import logging
import re
import uuid
from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator

from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.errors import ApiError
from backend.logging_config import one_line
from backend.services import calendar_feeds, calendar_store, family_dav, ical, ical_items

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/calendar", tags=["Calendar & Notes"])

# In-memory lock for thread-safe access
_calendar_lock = asyncio.Lock()


# -------------------------------------------------------------------------
# Pydantic Models
# -------------------------------------------------------------------------
class CalendarFeedModel(BaseModel):
    id: str | None = None
    name: str = Field(..., min_length=1, max_length=128)
    url: str = Field(..., min_length=5, max_length=1024, description="iCal / WebCal feed URL (e.g. Google Calendar)")
    color: str = Field(default="#00f0ff", max_length=32)
    enabled: bool = True
    provider: str | None = Field(default="google", description="google | apple | outlook | nextcloud | generic")
    last_synced: float | None = None
    event_count: int = 0
    error: str | None = None


_FEED_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class CalendarFeedPatchModel(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    color: str | None = Field(default=None, max_length=32)
    enabled: bool | None = None


# -------------------------------------------------------------------------
# Helper Functions: Storage & Parsing
# -------------------------------------------------------------------------
def _load_calendar_store() -> dict[str, Any]:
    return calendar_store.load()


def _mutate(change: Any) -> Any:
    """Reads, changes and saves the store under the file's lock, so the reminder look (another
    thread) and a request never undo each other; returns what `change(store)` returned."""
    return calendar_store.transact(change)


def _parse_ics_content(ics_text: str, feed_id: str, feed_name: str, feed_color: str) -> list[dict[str, Any]]:
    """
    Parses RFC 5545 iCalendar content into event dictionaries (backend/services/ical_items.py): every
    start of a repeating event in the window the feed keeps, each time in the household's time zone.
    """
    return ical_items.feed_items(ics_text, feed_id, feed_name, feed_color)


async def _sync_single_feed(feed: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Reads one feed (calendar_feeds.read, in a thread): its events, or None when it could not be
    read (the feed's `error` says why; its last good events stay)."""
    return await asyncio.to_thread(calendar_feeds.read, feed)


# -------------------------------------------------------------------------
# Ownership: each person has their own notes and feeds
# -------------------------------------------------------------------------
def _owner_id(principal: AuthenticatedPrincipal) -> str:
    return principal.user_id


def _is_mine(item: dict[str, Any], principal: AuthenticatedPrincipal) -> bool:
    owner = item.get("owner")
    if owner:
        return owner == principal.user_id
    # Saved before notes had an owner: kept for administrators only.
    return principal.is_system or principal.has_scope("*")


def _my_feed_ids(store: dict[str, Any], principal: AuthenticatedPrincipal) -> set[str]:
    return {f.get("id") for f in store.get("feeds", []) if _is_mine(f, principal)}


def _my_feed_events(store: dict[str, Any], principal: AuthenticatedPrincipal) -> list[dict[str, Any]]:
    feed_ids = _my_feed_ids(store, principal)
    return [ev for ev in store.get("feed_events", []) if ev.get("feed_id") in feed_ids]


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k != "owner"}


# -------------------------------------------------------------------------
# The desktop widget's list: the person's items by day, and their feeds' events
# -------------------------------------------------------------------------
def _widget_items(
    store: dict[str, Any], principal: AuthenticatedPrincipal, lo: dt.date, hi: dt.date
) -> list[dict[str, Any]]:
    who = calendar_store.who_of(principal)
    if not who.uid or who.kind == "guest":
        return []
    hidden = set(calendar_store.prefs_of(store, who.uid).get("hidden") or [])
    ids = {c["id"] for c in calendar_store.readable(store, who) if c["id"] not in hidden}
    items: list[dict[str, Any]] = []
    for ev in store.get("events", []):
        if ev.get("calendar") in ids:
            for occ in calendar_store.occurrences(ev, lo, hi):
                items.append(
                    {
                        "id": ev["id"],
                        "date": occ["date"],
                        "time": occ["time"],
                        "title": occ["title"],
                        "type": "event",
                        "source": "local",
                        "calendar": ev["calendar"],
                    }
                )
    for task in store.get("tasks", []):
        if task.get("calendar") in ids and task.get("due") and lo.isoformat() <= task["due"] < hi.isoformat():
            items.append(
                {
                    "id": task["id"],
                    "date": task["due"],
                    "time": "",
                    "title": task.get("title", ""),
                    "type": "task",
                    "completed": bool(task.get("done")),
                    "source": "local",
                    "calendar": task["calendar"],
                }
            )
    for note in store.get("day_notes", []):
        if note.get("calendar") in ids and lo.isoformat() <= str(note.get("date")) < hi.isoformat():
            items.append(
                {
                    "id": note["id"],
                    "date": note["date"],
                    "time": "",
                    "title": str(note.get("text", "")).split("\n")[0][:120],
                    "type": "note",
                    "source": "local",
                    "calendar": note["calendar"],
                }
            )
    return items


@router.get("/events")
async def get_calendar_events(
    start_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str | None = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """
    The desktop widget's list: every date of the caller's events, tasks with a due day and day
    notes (their own calendars and the shared ones they are in, hidden ones left out), with the
    events of their synced feeds. Without dates: every feed event, and the person's own dates from
    a year back to a year ahead.
    """
    today = dt.date.today()
    try:
        lo = dt.date.fromisoformat(start_date) if start_date else today - dt.timedelta(days=366)
        hi = (dt.date.fromisoformat(end_date) if end_date else today + dt.timedelta(days=366)) + dt.timedelta(days=1)
    except ValueError as e:
        raise HTTPException(status_code=422, detail="start_date and end_date are days (YYYY-MM-DD).") from e
    if (hi - lo).days > 800:
        lo = hi - dt.timedelta(days=800)
    async with _calendar_lock:
        store = await asyncio.to_thread(_load_calendar_store)

    own = _widget_items(store, principal, lo, hi)
    feed_events = [
        _public_item(ev)
        for ev in _my_feed_events(store, principal)
        if (not start_date or ev.get("date", "") >= lo.isoformat())
        and (not end_date or ev.get("date", "") < hi.isoformat())
    ]
    all_items = own + feed_events
    # Sort primarily by date, then time
    all_items.sort(key=lambda x: (x.get("date", ""), x.get("time", "") or "99:99"))

    return {
        "status": "ok",
        "events": all_items,
        "count": len(all_items),
        "notes_count": len(own),
        "synced_count": len(feed_events),
    }


# -------------------------------------------------------------------------
# REST API Endpoints: Calendar Provider Sync (Google, Apple, Outlook, CalDAV)
# -------------------------------------------------------------------------
@router.get("/feeds")
async def list_calendar_feeds(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """
    Lists the caller's external calendar feeds and their sync status.
    """
    async with _calendar_lock:
        store = await asyncio.to_thread(_load_calendar_store)
    return {"status": "ok", "feeds": [_public_item(f) for f in store.get("feeds", []) if _is_mine(f, principal)]}


@router.post("/feeds", dependencies=[Depends(require_scope("system:config", "shares:user_write"))])
async def add_or_update_calendar_feed(
    feed: CalendarFeedModel, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """
    Adds a new calendar provider feed (e.g. Google Calendar iCal URL) or updates one of the caller's.
    """
    owner = _owner_id(principal)
    target, where, err_msg = await asyncio.to_thread(calendar_feeds.feed_target, feed.url)
    if not target:
        raise HTTPException(status_code=400, detail=f"Invalid or disallowed calendar URL: {err_msg}")

    feed_item = {
        "id": "",
        "name": feed.name.strip(),
        "url": feed.url.strip(),
        "color": feed.color or "#00f0ff",
        "enabled": feed.enabled,
        "provider": "family" if where == "lan" else (feed.provider or "google"),
        "last_synced": None,
        "event_count": 0,
        "error": None,
        "owner": owner,
    }

    def save_feed(store: dict[str, Any]) -> str:
        feeds = store.get("feeds", [])
        idx = next((i for i, f in enumerate(feeds) if feed.id and f.get("id") == feed.id), None)
        if idx is not None and not _is_mine(feeds[idx], principal):
            raise HTTPException(status_code=404, detail="Calendar feed not found")
        feed_item["id"] = feed.id if idx is not None and feed.id else str(uuid.uuid4())
        if idx is not None:
            old = feeds[idx]
            if old.get("url") == feed_item["url"]:  # the same link: its readings and events stay
                feed_item.update({k: old[k] for k in ("last_tried", "last_synced", "event_count", "error") if k in old})
            else:  # another address: the old one's events go
                store["feed_events"] = [ev for ev in store.get("feed_events", []) if ev.get("feed_id") != feed.id]
            feeds[idx] = feed_item
        else:
            if sum(1 for f in feeds if f.get("owner") == owner) >= calendar_feeds.MAX_FEEDS:
                raise HTTPException(status_code=409, detail=calendar_feeds.TOO_MANY_FEEDS)
            feeds.append(feed_item)
        store["feeds"] = feeds
        return str(feed_item["id"])

    async with _calendar_lock:
        await asyncio.to_thread(_mutate, save_feed)

    # read at once: a link that can't be read keeps the events of its last good reading
    if feed.enabled:
        events = await _sync_single_feed(feed_item)
        async with _calendar_lock:
            await asyncio.to_thread(_mutate, lambda store: calendar_feeds.keep(store, feed_item, events))

    return {"status": "ok", "message": "Calendar feed saved", "feed": _public_item(feed_item)}


@router.patch("/feeds/{feed_id}", dependencies=[Depends(require_scope("system:config", "shares:user_write"))])
async def update_calendar_feed(
    feed_id: str,
    patch: CalendarFeedPatchModel,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Renames, recolours, or toggles one of the caller's subscribed calendar feeds in place."""
    refuse_unless_person(principal)
    who = calendar_store.who_of(principal)
    if not who.uid or who.kind == "guest":
        raise HTTPException(status_code=403, detail="Guests have no calendar.")

    clean_name: str | None = None
    if patch.name is not None:
        clean_name = patch.name.strip()
        if not clean_name:
            raise HTTPException(status_code=422, detail="Feed name cannot be empty.")

    clean_color: str | None = None
    if patch.color is not None:
        cand = patch.color.strip()
        if cand not in calendar_store.COLOURS and not _FEED_HEX_RE.match(cand):
            raise HTTPException(
                status_code=422,
                detail=f"Feed colour must be one of {list(calendar_store.COLOURS)} or a #RRGGBB hex value.",
            )
        clean_color = cand

    def apply(store: dict[str, Any]) -> dict[str, Any]:
        feeds = store.get("feeds", [])
        target = next((f for f in feeds if f.get("id") == feed_id and _is_mine(f, principal)), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Calendar feed not found")
        return dict(
            calendar_feeds.update_meta(store, target, name=clean_name, color=clean_color, enabled=patch.enabled)
        )

    async with _calendar_lock:
        updated = await asyncio.to_thread(_mutate, apply)

    return {"status": "ok", "feed": _public_item(updated)}


@router.delete("/feeds/{feed_id}", dependencies=[Depends(require_scope("system:config", "shares:user_write"))])
async def delete_calendar_feed(feed_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """
    Removes one of the caller's calendar feeds and cleans up its cached events.
    """

    def remove(store: dict[str, Any]) -> None:
        feeds = store.get("feeds", [])
        if not any(f.get("id") == feed_id and _is_mine(f, principal) for f in feeds):
            raise HTTPException(status_code=404, detail="Calendar feed not found")
        store["feeds"] = [f for f in feeds if f.get("id") != feed_id]
        store["feed_events"] = [ev for ev in store.get("feed_events", []) if ev.get("feed_id") != feed_id]

    async with _calendar_lock:
        await asyncio.to_thread(_mutate, remove)

    return {"status": "ok", "message": "Calendar feed removed"}


@router.post("/sync", dependencies=[Depends(require_scope("system:config", "shares:user_write"))])
async def sync_all_calendar_feeds(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """
    Syncs the caller's enabled calendar feeds and updates their cached events.
    """
    async with _calendar_lock:
        store = await asyncio.to_thread(_load_calendar_store)
        feeds = [dict(f) for f in store.get("feeds", []) if _is_mine(f, principal)]

    total = synced_count = 0
    for feed in feeds:
        if not feed.get("enabled", True):
            continue
        events = await _sync_single_feed(feed)
        synced_count += 1
        total += len(events or [])
        async with _calendar_lock:
            await asyncio.to_thread(_mutate, lambda store, f=feed, evs=events: calendar_feeds.keep(store, f, evs))

    return {
        "status": "ok",
        "message": f"Successfully synced {synced_count} calendar feed(s)",
        "total_events": total,
        "feeds": [_public_item(f) for f in feeds],
    }


class OfficeCopyIn(BaseModel):
    feed_id: str = Field(
        ..., min_length=1, max_length=64, description="The caller's own link to the office suite's family calendar"
    )


class OfficeCopyOut(BaseModel):
    status: str = "ok"
    events: int = Field(description="Events that came into Family")
    tasks: int = Field(description="Tasks that came into Family")
    already: int = Field(description="Events and tasks whose UID was in Family already, left as they are")
    skipped: int = Field(description="Events and tasks Kiboto cannot keep, not copied")


@router.post("/office-copy", response_model=OfficeCopyOut, dependencies=[Depends(require_scope("system:config"))])
async def copy_office_family_calendar(
    body: OfficeCopyIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Copies the office suite's family calendar into Kiboto's Family calendar once (administrators;
    ADR 0026 step 5). It reads the office suite's own subscription link, which the caller added as a
    link in Calendar: read only, no password. Safe to run again: an event or task whose UID is in
    Family already (or in its Recently deleted) stays as it is."""
    from backend.services import calendar_office_copy

    who = calendar_store.who_of(principal)  # an administrator: the route asks for system:config
    if not who.uid:
        raise ApiError(403, "Calendar is for people signed in to Kiboto.", "calendar_person_only")
    async with _calendar_lock:
        store = await asyncio.to_thread(_load_calendar_store)
    feed = next((f for f in store.get("feeds", []) if f.get("id") == body.feed_id and _is_mine(f, principal)), None)
    if not feed:
        raise ApiError(404, "Calendar feed not found", "not_found")
    url = await asyncio.to_thread(family_dav.family_calendar_url, str(feed.get("url") or ""))
    if not url:
        raise ApiError(409, "This link is not the office suite's family calendar on this NAS.", "calendar_not_office")
    try:
        text = await asyncio.to_thread(calendar_feeds.fetch_text, url, "lan")
        cal = ical.parse(text, ical.FEED_LIMITS, lenient=True)
    except (OSError, ValueError, http.client.HTTPException) as exc:  # stopped, moved or not a calendar: nothing copied
        logger.warning("[Calendar] the office suite's family calendar was not read: %s", one_line(exc))
        raise ApiError(
            502, "The office suite's family calendar could not be read just now.", "calendar_office_unread"
        ) from None
    try:
        counts = await asyncio.to_thread(calendar_office_copy.copy, cal, who)
    except calendar_store.CalendarError as e:
        raise ApiError(e.status, str(e), e.code) from e
    logger.info(
        "[Calendar] copied the office suite's family calendar: %d events, %d tasks, %d already here, %d not kept",
        counts.events,
        counts.tasks,
        counts.already,
        counts.skipped,
    )
    return {"status": "ok", **dataclasses.asdict(counts)}


# -------------------------------------------------------------------------
# Export & Import
# -------------------------------------------------------------------------
MAX_ICS_IMPORT_BYTES = 5 * 1024 * 1024


class IcsImportIn(BaseModel):
    ics: str = Field(..., min_length=1, max_length=MAX_ICS_IMPORT_BYTES)
    calendar_id: str = Field(default="", max_length=64)


class IcsImportFileIn(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)
    calendar_id: str = Field(default="", max_length=64)


class IcsImportOut(BaseModel):
    status: str = "ok"
    calendar_id: str
    events: int
    tasks: int
    already: int
    skipped: int


def _import_ics_text(who: calendar_store.Who, ics_text: str, calendar_id: str) -> dict[str, Any]:
    from backend.services import calendar_office_copy

    raw = (ics_text or "").encode("utf-8")
    if len(raw) > MAX_ICS_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Calendar file exceeds the 5 MB import limit.")
    try:
        cal = ical.parse(ics_text, ical.FEED_LIMITS, lenient=True)
    except (ValueError, ical.ICalError) as exc:
        raise HTTPException(status_code=400, detail=f"Could not read .ics file: {exc}") from exc
    try:
        counts, target_id = calendar_office_copy.import_ics(cal, who, calendar_id)
    except calendar_store.CalendarError as exc:
        raise ApiError(exc.status, str(exc), exc.code) from exc
    return {"status": "ok", "calendar_id": target_id, **dataclasses.asdict(counts)}


@router.get("/export")
async def export_calendar_ics(
    calendar_id: Annotated[str | None, Query(max_length=64)] = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """
    Exports events and tasks as an RFC 5545 .ics file: by default the caller's personal calendars,
    or `calendar_id="all"` for all readable calendars, or a specific readable calendar (including
    Family and Shared calendars).
    """
    async with _calendar_lock:
        store = await asyncio.to_thread(_load_calendar_store)

    who = calendar_store.who_of(principal)
    readable_cals = calendar_store.readable(store, who)
    filename = "kiboto_calendar.ics"
    if not calendar_id or calendar_id == "personal":
        ids = {c["id"] for c in readable_cals if c.get("kind") == "personal"}
    elif calendar_id == "all":
        ids = {c["id"] for c in readable_cals}
    else:
        match = next((c for c in readable_cals if c.get("id") == calendar_id), None)
        if not match:
            raise HTTPException(status_code=404, detail="Calendar not found")
        ids = {match["id"]}
        slug = re.sub(r"[^a-z0-9]+", "_", str(match.get("name") or "calendar").lower()).strip("_") or "calendar"
        filename = f"kiboto_{slug}.ics"

    events = [e for e in store.get("events", []) if e.get("calendar") in ids]
    tasks = [t for t in store.get("tasks", []) if t.get("calendar") in ids]
    content = ical_items.export_store(events, tasks)

    return Response(
        content=content,
        media_type="text/calendar",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/import",
    response_model=IcsImportOut,
    dependencies=[Depends(require_scope("system:config", "shares:user_write"))],
)
async def import_calendar_ics(
    body: IcsImportIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Imports events and tasks from an RFC 5545 `.ics` document into a changeable calendar."""
    who = calendar_store.who_of(principal)
    if not who.uid:
        raise ApiError(403, "Calendar is for people signed in to Kiboto.", "calendar_person_only")
    return await asyncio.to_thread(_import_ics_text, who, body.ics, body.calendar_id)


@router.post(
    "/import-file",
    response_model=IcsImportOut,
    dependencies=[Depends(require_scope("system:config", "shares:user_write"))],
)
async def import_calendar_ics_file(
    body: IcsImportFileIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Imports an existing readable `.ics` file from the NAS into a changeable calendar."""
    who = calendar_store.who_of(principal)
    if not who.uid:
        raise ApiError(403, "Calendar is for people signed in to Kiboto.", "calendar_person_only")

    def _run() -> dict[str, Any]:
        import os

        from backend.config import ALLOWED_BROWSE_ROOTS
        from backend.fsutil import no_link_below, resolve_within
        from backend.services.path_access import check_user_path_access

        if os.path.islink(body.path):
            raise HTTPException(status_code=400, detail="Symbolic links are not allowed.")
        resolved = resolve_within(body.path, ALLOWED_BROWSE_ROOTS)
        if not resolved:
            raise HTTPException(status_code=403, detail="Path is outside allowed folders.")
        matched_root = next((r for r in ALLOWED_BROWSE_ROOTS if resolve_within(body.path, [r]) == resolved), None)
        if not matched_root or not no_link_below(matched_root, body.path):
            raise HTTPException(status_code=400, detail="Symbolic links are not allowed.")
        check_user_path_access(resolved, principal, write=False)
        if not os.path.isfile(resolved):
            raise HTTPException(status_code=404, detail="File not found.")
        try:
            if os.path.getsize(resolved) > MAX_ICS_IMPORT_BYTES:
                raise HTTPException(status_code=413, detail="Calendar file exceeds the 5 MB import limit.")
            with open(resolved, "rb") as fh:
                raw = fh.read(MAX_ICS_IMPORT_BYTES + 1)
        except OSError as exc:
            raise HTTPException(status_code=404, detail="File could not be read.") from exc
        if len(raw) > MAX_ICS_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="Calendar file exceeds the 5 MB import limit.")
        return _import_ics_text(who, raw.decode("utf-8", errors="replace"), body.calendar_id)

    return await asyncio.to_thread(_run)
