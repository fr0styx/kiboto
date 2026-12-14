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
import time
import urllib.request
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.logging_config import one_line
from backend.services import calendar_store, family_dav, ical, ical_items
from backend.services.ssrf_guard import validate_public_url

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


def _feed_target(url: str) -> tuple[str | None, str, str]:
    """Where a feed is read from and how: (address or None, safe_fetch context, why not).

    Feeds come from the internet, with one exception: the family calendar in the office suite
    on this NAS, which only its own subscription link reaches (NFEAT-7).
    """
    url = url.strip()
    family = family_dav.family_calendar_url(url)
    if family:
        return family, "lan", ""
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://") :]
    is_safe, err_msg = validate_public_url(url)
    return (url if is_safe else None), "public", err_msg


def _fetch_text(raw_url: str, where: str) -> str:
    """The calendar text at a feed's address (safe_fetch, at most 10 MB). Raises on an answer that
    is not 200."""
    from backend.services.safe_fetch import safe_fetch

    status, hdrs, body = safe_fetch(
        raw_url,
        context=where,
        headers={
            "User-Agent": "Kiboto-Calendar/1.0 (Home Cloud OS; +https://kiboto.local)",
            "Accept": "text/calendar, text/plain, */*",
        },
        timeout=12,
        max_bytes=10 * 1024 * 1024,
    )
    if status != 200:
        raise ValueError(f"HTTP {status}")
    ctype = hdrs.get("content-type", "")
    charset = ctype.split("charset=", 1)[1].split(";")[0].strip() if "charset=" in ctype else "utf-8"
    return body.decode(charset or "utf-8", errors="replace")


async def _sync_single_feed(feed: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Fetches and parses a single calendar feed securely.
    """
    if not feed.get("url", "").strip():
        feed["error"] = "Empty URL"
        return []
    raw_url, where, err_msg = await asyncio.to_thread(_feed_target, feed["url"])
    if not raw_url:
        feed["error"] = f"Security blocked: {err_msg}"
        return []

    try:
        ics_text = await asyncio.to_thread(_fetch_text, raw_url, where)
        events = _parse_ics_content(
            ics_text,
            feed_id=feed["id"],
            feed_name=feed.get("name", "Calendar"),
            feed_color=feed.get("color", "#00f0ff"),
        )
        feed["last_synced"] = time.time()
        feed["event_count"] = len(events)
        feed["error"] = None
        return events
    except Exception as exc:
        logger.warning(f"[Calendar] Sync failed for feed {one_line(feed.get('name'))}: {one_line(exc)}")
        feed["error"] = f"Failed fetching calendar: {str(exc)[:120]}"
        return []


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
    target, where, err_msg = await asyncio.to_thread(_feed_target, feed.url)
    if not target:
        raise HTTPException(status_code=400, detail=f"Invalid or disallowed calendar URL: {err_msg}")

    feed_item = {
        "id": "",
        "name": feed.name.strip(),
        "url": feed.url.strip(),
        "color": feed.color or "#00f0ff",
        "enabled": feed.enabled,
        "provider": "family" if where == "lan" else (feed.provider or "google"),
        "last_synced": feed.last_synced,
        "event_count": feed.event_count,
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
            feeds[idx] = feed_item
        else:
            feeds.append(feed_item)
        store["feeds"] = feeds
        return str(feed_item["id"])

    async with _calendar_lock:
        feed_id = await asyncio.to_thread(_mutate, save_feed)

    # Automatically trigger sync for the new/updated feed
    if feed.enabled:
        events = await _sync_single_feed(feed_item)

        def store_events(store: dict[str, Any]) -> None:
            # Remove previous events for this feed
            other_events = [ev for ev in store.get("feed_events", []) if ev.get("feed_id") != feed_id]
            store["feed_events"] = other_events + events
            # Update feed in list
            for f in store.get("feeds", []):
                if f.get("id") == feed_id:
                    f["last_synced"] = feed_item.get("last_synced")
                    f["event_count"] = len(events)
                    f["error"] = feed_item.get("error")
                    break

        async with _calendar_lock:
            await asyncio.to_thread(_mutate, store_events)

    return {"status": "ok", "message": "Calendar feed saved", "feed": _public_item(feed_item)}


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

    new_events: dict[str, list[dict[str, Any]]] = {}
    synced_count = 0

    for feed in feeds:
        if not feed.get("enabled", True):
            continue
        new_events[feed["id"]] = await _sync_single_feed(feed)
        synced_count += 1

    def store_synced(store: dict[str, Any]) -> None:
        synced = {f["id"]: f for f in feeds}
        store["feeds"] = [synced.get(f.get("id"), f) if _is_mine(f, principal) else f for f in store.get("feeds", [])]
        kept = [ev for ev in store.get("feed_events", []) if ev.get("feed_id") not in new_events]
        store["feed_events"] = kept + [ev for evs in new_events.values() for ev in evs]

    async with _calendar_lock:
        await asyncio.to_thread(_mutate, store_synced)

    total = sum(len(evs) for evs in new_events.values())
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
        text = await asyncio.to_thread(_fetch_text, url, "lan")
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
@router.get("/export")
async def export_calendar_ics(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """
    Exports the events and tasks of the caller's own calendars (My calendar and the others they
    made) as an RFC 5545 .ics file: repeats, dates taken out, places and reminders included.
    """
    async with _calendar_lock:
        store = await asyncio.to_thread(_load_calendar_store)

    who = calendar_store.who_of(principal)
    ids = {c["id"] for c in calendar_store.readable(store, who) if c.get("kind") == "personal"}
    events = [e for e in store.get("events", []) if e.get("calendar") in ids]
    tasks = [t for t in store.get("tasks", []) if t.get("calendar") in ids]
    content = ical_items.export_store(events, tasks)

    return Response(
        content=content,
        media_type="text/calendar",
        headers={"Content-Disposition": "attachment; filename=kiboto_calendar.ics"},
    )
