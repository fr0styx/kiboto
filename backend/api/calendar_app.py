"""Calendar's own routes (calcv-a): the week the window draws, events with repeats, reminders and
invitations, tasks, day notes, Recently deleted, each person's own settings and calendars, and the
household's shared calendars (administrators: their name and people, never their events).

The store and its rules are backend/services/calendar_store.py; the outside calendars (feeds), the
.ics export and the desktop widget's list stay in backend/api/calendar.py. Phones syncing over
CalDAV are backend/api/caldav.py and calendar_phones.py (ADR 0026); who may invite whom, and what
happens after (people at home told, e-mails to people outside), is services/calendar_invites.py.
Files attached to an event (a reference to a file in Kiboto, never a copy or a share link) and who
sees what of them are services/calendar_files.py; /files/{id} opens one, checking the person's own
rights to it again.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.errors import ApiError
from backend.services import calendar_files, calendar_imip, calendar_invites, calendar_looks, fed_calendar
from backend.services import calendar_store as cs
from backend.services.calendar_store import CalendarError, Who
from backend.services.path_access import check_user_path_access

router = APIRouter(prefix="/calendar", tags=["Calendar & Notes"])

WRITE = ("system:config", "shares:user_write")
MANAGE = ("system:config",)
CHANGED_ELSEWHERE = "This event was changed somewhere else since you opened it. Close it and open it again."
MOVE_ALONE = "Moving an event into or out of a friend's calendar is a step of its own (Move to calendar)."
MAX_WINDOW_DAYS = 62
DAY = r"^\d{4}-\d{2}-\d{2}$"


class _Out(BaseModel):
    model_config = ConfigDict(extra="allow")
    status: str = "ok"


class OverviewOut(_Out):
    calendars: list[dict[str, Any]]
    events: list[dict[str, Any]]
    tasks: list[dict[str, Any]]
    notes: list[dict[str, Any]]
    prefs: dict[str, Any]
    deleted: int
    me: dict[str, Any]
    phones: bool = Field(default=False, description="Whether phones sync calendars (they may change them too)")


class EventOut(_Out):
    event: dict[str, Any]


class TaskOut(_Out):
    task: dict[str, Any]


class NoteOut(_Out):
    note: dict[str, Any]


class CalendarOut(_Out):
    calendar: dict[str, Any]


class PeopleOut(_Out):
    people: list[dict[str, Any]]
    mail: str = Field(
        default="ok",
        description="Inviting by e-mail: ok, kid (kids invite nobody), no_mail (outgoing mail not set up) "
        "or no_reply_to (no account e-mail for the answers)",
    )


class DeletedOut(_Out):
    items: list[dict[str, Any]]


class PrefsOut(_Out):
    prefs: dict[str, Any]


class HouseholdOut(_Out):
    calendars: list[dict[str, Any]]
    people: list[dict[str, Any]]


class SearchOut(_Out):
    results: list[dict[str, Any]]


class FileOut(_Out):
    path: str = Field(description="Where the file is, for the file viewer")
    name: str


class FileIn(BaseModel):
    """A file on the event: one it has already, by id, or a new one, by its path in Files."""

    id: str = Field(default="", max_length=16, pattern=r"^([0-9a-f]{16})?$")
    path: str = Field(default="", max_length=4096)


class RepeatIn(BaseModel):
    freq: Literal["", "daily", "weekly", "monthly", "yearly"] = ""
    every: int = Field(default=1, ge=1, le=99)
    days: list[str] = Field(default_factory=list, max_length=7)
    until: str = Field(default="", max_length=10)
    count: int = Field(default=0, ge=0, le=999)


REMINDERS = 'Minutes before (30), or "N days before, at HH:MM" written 1d@09:00 (1 to 7 days)'
OUTSIDE = (
    "People outside the household, by e-mail address: each gets an invitation e-mail (the organizer only, "
    "an adult, while outgoing mail is set up; at most 50)"
)
FILES = (
    "Files from Kiboto on the event (at most 10): those it has by id, new ones by path; each a file the "
    "person may open. A reference, never a copy"
)
BOXES = (
    "Friends' boxes the event invites, by id: only boxes its calendar is shared with to change (Friends' "
    "Kiboto); their people answer from their box"
)


class EventIn(BaseModel):
    calendar: str = Field(default="", max_length=64, description="The calendar's id; empty: My calendar")
    title: str = Field(..., min_length=1, max_length=256)
    date: str = Field(..., pattern=DAY)
    time: str = Field(default="", max_length=5, description="HH:MM; empty: all day")
    end_date: str = Field(default="", max_length=10)
    end_time: str = Field(default="", max_length=5)
    all_day: bool = False
    location: str = Field(default="", max_length=256)
    notes: str = Field(default="", max_length=4096)
    repeat: RepeatIn | None = None
    reminders: list[StrictInt | StrictStr] = Field(default_factory=list, max_length=8, description=REMINDERS)
    notify_me: bool = Field(default=False, description="Also notify me from Kiboto (decision 8)")
    invitees: list[str] = Field(default_factory=list, max_length=60, description="People at home, by account id")
    outside: list[StrictStr] = Field(default_factory=list, max_length=60, description=OUTSIDE)
    files: list[FileIn] = Field(default_factory=list, max_length=20, description=FILES)
    boxes: list[StrictStr] = Field(default_factory=list, max_length=20, description=BOXES)


class EventPatch(BaseModel):
    calendar: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, min_length=1, max_length=256)
    date: str | None = Field(default=None, pattern=DAY)
    time: str | None = Field(default=None, max_length=5)
    end_date: str | None = Field(default=None, max_length=10)
    end_time: str | None = Field(default=None, max_length=5)
    all_day: bool | None = None
    location: str | None = Field(default=None, max_length=256)
    notes: str | None = Field(default=None, max_length=4096)
    repeat: RepeatIn | None = None
    reminders: list[StrictInt | StrictStr] | None = Field(default=None, max_length=8, description=REMINDERS)
    notify_me: bool | None = None
    invitees: list[str] | None = Field(default=None, max_length=60)
    outside: list[StrictStr] | None = Field(default=None, max_length=60, description=OUTSIDE)
    files: list[FileIn] | None = Field(default=None, max_length=20, description=FILES)
    boxes: list[StrictStr] | None = Field(default=None, max_length=20, description=BOXES)
    version: str | None = Field(
        default=None,
        max_length=40,
        description="The event's version as the editor opened it (its `version`): a save made after the event "
        "changed elsewhere is refused (409 calendar_changed) instead of undoing that change",
    )


class AnswerIn(BaseModel):
    answer: Literal["yes", "maybe", "no"]


class MoveIn(BaseModel):
    calendar: str = Field(..., min_length=1, max_length=64, description="The calendar the event goes to")
    version: str | None = Field(
        default=None, max_length=40, description="The event's version as the editor opened it (409 when it changed)"
    )


class TaskIn(BaseModel):
    calendar: str = Field(default="", max_length=64)
    title: str = Field(..., min_length=1, max_length=256)
    due: str = Field(default="", max_length=10)
    notes: str = Field(default="", max_length=2048)


class TaskPatch(BaseModel):
    calendar: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, min_length=1, max_length=256)
    due: str | None = Field(default=None, max_length=10)
    notes: str | None = Field(default=None, max_length=2048)
    done: bool | None = None


class NoteIn(BaseModel):
    calendar: str = Field(default="", max_length=64)
    date: str = Field(..., pattern=DAY)
    text: str = Field(..., min_length=1, max_length=2048)


class NotePatch(BaseModel):
    text: str = Field(..., min_length=1, max_length=2048)


class CalendarIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    colour: str = Field(default="slate", max_length=16)


class CalendarPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    colour: str | None = Field(default=None, max_length=16)


class SharedIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    colour: str = Field(default="violet", max_length=16)
    members: list[str] = Field(default_factory=list, max_length=200)


class SharedPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    colour: str | None = Field(default=None, max_length=16)
    members: list[str] | None = Field(default=None, max_length=200)


# --- helpers --------------------------------------------------------------------------------------


def _refusal(e: CalendarError) -> ApiError:
    return ApiError(e.status, str(e), e.code)


async def _do(change) -> Any:
    try:
        return await asyncio.to_thread(cs.transact, change)
    except CalendarError as e:
        raise _refusal(e) from e


def who_or_refuse(principal: AuthenticatedPrincipal) -> Who:
    """The person asking, refused (403) when it is no person or a guest (guests have no calendar)."""
    who = cs.who_of(principal)
    if not who.uid:
        raise ApiError(403, "Calendar is for people signed in to Kiboto.", "calendar_person_only")
    if who.kind == "guest":
        raise ApiError(403, "Guests have no calendar.", "calendar_no_guests")
    return who


_who = who_or_refuse


def _colour(value: str) -> str:
    if value not in cs.COLOURS:
        raise CalendarError(422, f"A colour is one of {list(cs.COLOURS)}.", "calendar_bad_colour")
    return value


def _window(start: str, end: str) -> tuple[dt.date, dt.date]:
    try:
        lo, hi = cs.day_of(start), cs.day_of(end) + dt.timedelta(days=1)
    except ValueError as e:
        raise ApiError(422, "start and end are days (YYYY-MM-DD).", "calendar_bad_day") from e
    if hi <= lo or (hi - lo).days > MAX_WINDOW_DAYS:
        raise ApiError(422, f"Ask for 1 to {MAX_WINDOW_DAYS} days at a time.", "calendar_bad_window")
    return lo, hi


def _cal_out(cal: dict[str, Any], who: Who, store: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    """A calendar as the window lists it: what it is, who is in it (names), what the person may do."""
    out = {k: cal.get(k) for k in ("id", "kind", "name", "colour", "main", "family")}
    out["can_change"] = cs.can_change(cal, who)
    out["events"] = sum(1 for e in store.get("events", []) if e.get("calendar") == cal["id"])
    if cal.get("kind") == "shared":
        ids = [p for p in names if cal.get("family") or p in (cal.get("members") or [])]
        out["members"] = [{"id": p, "name": names[p]} for p in ids]
        out["made_by"] = names.get(str(cal.get("created_by") or ""), "")
    if cal.get("kind") == fed_calendar.KIND:  # a friend's box shares it (Friends' Kiboto F8)
        out.update(fed_calendar.shown(cal))
    elif out["can_change"]:  # the friends' boxes its events may invite (fed-10)
        out["boxes"] = fed_calendar.boxes_for(str(cal["id"]))
    return out


def _event_view(
    ev: dict[str, Any], occ: dict[str, Any] | None, who: Who, names: dict[str, str], sent: dict[str, Any] | None = None
) -> dict[str, Any]:
    out = {
        k: ev.get(k) for k in ("id", "calendar", "title", "date", "time", "end_date", "end_time", "location", "notes")
    }
    if occ:
        out.update({k: occ[k] for k in cs.OWN_FIELDS})
        out["occ"] = occ["occ"]
    out["repeats"] = bool(ev.get("rrule"))
    out["version"] = cs.version_of(ev)
    out["reminders"] = list(ev.get("reminders") or [])
    out["notify_me"] = who.uid in (ev.get("notify") or [])
    out["invitees"] = [
        {"user": i["user"], "name": names.get(i["user"], ""), "answer": i.get("answer", "")}
        for i in ev.get("invitees") or []
    ]
    mine = next((i for i in ev.get("invitees") or [] if i.get("user") == who.uid), None)
    if mine is not None:
        out["invited"] = {"answer": mine.get("answer", ""), "by": names.get(str(ev.get("by") or ""), "")}
    out["by"] = names.get(str(ev.get("by") or ""), "") or str(ev.get("by_friend") or "")
    if ev.get("busy"):  # a friend's box shares only when it is busy
        out["busy"] = True
    if ev.get("boxes"):  # friends' boxes it invites, with their people's answers (fed-10)
        out["boxes"] = fed_calendar.box_view(ev)
    out.update(fed_calendar.asked_view(ev, who))  # a friend's event that invites this box
    out["organizer"] = str(ev.get("by") or "") == who.uid
    mail = sent or {}
    out["outside"] = [
        {
            "email": m,
            "sent_at": float((mail.get(m) or {}).get("at") or 0),
            "failed": (mail.get(m) or {}).get("ok") is False,
        }
        for m in ev.get("outside") or []
    ]
    return out


def _sees(store: dict[str, Any], ev: dict[str, Any], who: Who) -> bool:
    cal = cs.calendar(store, str(ev.get("calendar") or ""))
    if cal and cs.can_read(cal, who):
        return True
    return any(i.get("user") == who.uid for i in ev.get("invitees") or [])


def _event_or_404(store: dict[str, Any], event_id: str, who: Who) -> dict[str, Any]:
    ev = next((e for e in store.get("events", []) if e.get("id") == event_id), None)
    if not ev or not _sees(store, ev, who):
        raise CalendarError(404, "Event not found", "calendar_not_found")
    return ev


def _target(store: dict[str, Any], cal_id: str, who: Who) -> dict[str, Any]:
    """The calendar a new item goes in: the one named, else the person's My calendar."""
    if not cal_id:
        return cs.personal_of(store, who.uid)
    return cs.changeable_or_refuse(store, cal_id, who)


# --- the week, month or list the window draws -----------------------------------------------------


def _overview(store: dict[str, Any], who: Who, lo: dt.date, hi: dt.date) -> dict[str, Any]:
    cs.personal_of(store, who.uid)
    cs.family_of(store)
    names = cs.names()
    cals = cs.readable(store, who)
    ids = {c["id"] for c in cals}
    events = []
    for ev in store.get("events", []):
        answer = next((i.get("answer", "") for i in ev.get("invitees") or [] if i.get("user") == who.uid), None)
        if answer == "no" and ev.get("by") != who.uid:
            continue  # an invitation they said no to leaves their view (owner, 14 Dec)
        if ev.get("calendar") in ids or answer is not None:
            sent = calendar_imip.status(store, str(ev.get("id")))
            events += [_event_view(ev, occ, who, names, sent) for occ in cs.occurrences(ev, lo, hi)]
    events.sort(key=lambda e: (e["date"], e["time"] or "", e["title"]))
    week_ago = time.time() - 14 * 86400
    friends = {c["id"]: str(c.get("box") or "") for c in cals if c.get("kind") == fed_calendar.KIND}
    tasks = [
        {
            **{k: t.get(k) for k in ("id", "calendar", "title", "due", "done", "done_at", "notes")},
            "by": names.get(t.get("by", ""), "") or str(t.get("by_friend") or ""),
        }
        for t in store.get("tasks", [])
        if t.get("calendar") in ids and (not t.get("done") or float(t.get("done_at") or 0) > week_ago)
    ]
    notes = [
        {
            **{k: n.get(k) for k in ("id", "calendar", "date", "text")},
            "by": names.get(n.get("by", ""), "") or str(n.get("by_friend") or ""),
            "mine": n.get("by") == who.uid,
            **({"box": friends[n["calendar"]]} if n.get("calendar") in friends else {}),
        }
        for n in store.get("day_notes", [])
        if n.get("calendar") in ids and lo.isoformat() <= str(n.get("date")) < hi.isoformat()
    ]
    me = {"id": who.uid, "name": names.get(who.uid, ""), "kind": who.kind, "admin": who.admin}
    return {
        "calendars": [_cal_out(c, who, store, names) for c in cals],
        "events": events,
        "tasks": tasks,
        "notes": notes,
        "prefs": cs.prefs_of(store, who.uid),
        "deleted": len(cs.deleted_for(store, who)),
        "me": me,
        "phones": cs.phones_on(store),
    }


@router.get("/overview", response_model=OverviewOut)
async def calendar_overview(
    start: str = Query(..., pattern=DAY),
    end: str = Query(..., pattern=DAY),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """What the window draws for the days start..end (at most 62): the person's calendars (their own,
    the shared ones they are in), every date of their events in those days (repeats worked out),
    events they are invited to, their open tasks, the day notes, their settings and how many items
    wait in Recently deleted. Administrators see no calendar they are not in."""
    who = _who(principal)
    lo, hi = _window(start, end)
    return await _do(lambda s: _overview(s, who, lo, hi))


@router.get("/people", response_model=PeopleOut)
async def calendar_people(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The people at home one may invite or add to a shared calendar: names and adult or kid; and
    whether the person may invite by e-mail (mail)."""
    who = _who(principal)
    return {
        "people": await asyncio.to_thread(cs.people),
        "mail": await asyncio.to_thread(calendar_invites.mail_state, who),
    }


@router.get("/search", response_model=SearchOut)
async def calendar_search(
    q: str = Query(..., min_length=1, max_length=100),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Events and tasks of the person's calendars whose title, place or notes hold the words; a
    repeating event once, at its next date."""
    who = _who(principal)
    store = await asyncio.to_thread(cs.load)
    words = q.casefold().split()
    today = dt.date.today()
    found: list[dict[str, Any]] = []
    for ev in store.get("events", []):
        text = " ".join(str(ev.get(k) or "") for k in ("title", "location", "notes")).casefold()
        if not _sees(store, ev, who) or not all(w in text for w in words):
            continue
        nxt = cs.starts_between(ev, today, today + dt.timedelta(days=400)) if ev.get("rrule") else []
        found.append(
            {
                "kind": "event",
                "id": ev["id"],
                "title": ev["title"],
                "date": nxt[0] if nxt else ev["date"],
                "calendar": ev.get("calendar"),
            }
        )
    ids = {c["id"] for c in cs.readable(store, who)}
    for t in store.get("tasks", []):
        if t.get("calendar") in ids and all(w in str(t.get("title", "")).casefold() for w in words):
            found.append(
                {
                    "kind": "task",
                    "id": t["id"],
                    "title": t["title"],
                    "date": t.get("due", ""),
                    "calendar": t["calendar"],
                }
            )
    return {"results": found[:50]}


# --- events ---------------------------------------------------------------------------------------


async def _friend(fn: Any, *args: Any) -> Any:
    """A change to a friend's calendar: sent to the friend's box (fed_calendar), never made here first."""
    try:
        return await asyncio.to_thread(fn, *args)
    except CalendarError as e:
        raise _refusal(e) from e


def _friend_fields(data: dict[str, Any], given: set[str], ev: dict[str, Any] | None) -> dict[str, Any]:
    """The checked fields of an event of a friend's calendar: its words, times and repeat only."""
    if any(data.get(k) for k in ("invitees", "outside", "files", "boxes") if k in given):
        raise CalendarError(422, "Invitations and files stay in this box's own calendars.", "fedcal_no_people")
    if ev is not None and data.get("calendar") not in (None, ev.get("calendar")):
        raise CalendarError(422, MOVE_ALONE, "fedcal_move")
    when = cs.when_of(ev, str(data.get("occ") or "")) if ev is not None else None
    return _event_fields(data, given, when, str((ev or {}).get("rrule") or ""))


def _friend_out(ev: dict[str, Any] | None, who: Who) -> dict[str, Any]:
    return {"event": _event_view(ev, None, who, cs.names()) if ev else {}}


def _event_fields(body: dict[str, Any], given: set[str], ev: dict[str, Any] | None, rule: str = "") -> dict[str, Any]:
    """The checked fields of a new event, or of a change (only what was sent; `ev` holds the day and
    times of the date that was opened, `rule` the event's repeat as it is kept)."""
    fields: dict[str, Any] = {}
    for key in ("title", "location", "notes"):
        if key in given:
            fields[key] = str(body.get(key) or "").strip()
    if given & {"date", "time", "end_date", "end_time", "all_day"}:
        base = {k: (ev or {}).get(k, "") for k in ("date", "time", "end_date", "end_time")}
        merged = {**base, **{k: body[k] for k in given if k in body}}
        if ev and "date" in given and "end_date" not in given and base["date"]:
            merged["end_date"] = cs.shift(base["end_date"] or base["date"], base["date"], merged["date"])
        if "all_day" in given and body.get("all_day") is False and not merged.get("time"):
            raise CalendarError(422, "Choose the time it starts.", "calendar_bad_time")
        fields.update(cs.checked_when(merged))
    if "reminders" in given:
        fields["reminders"] = cs.checked_reminders(body.get("reminders"))
    if "repeat" in given:
        first = fields.get("date") or (ev or {}).get("date", "")
        fields["rrule"] = cs.kept_rule(body.get("repeat"), rule, first)
    if "title" in fields and not fields["title"]:
        raise CalendarError(422, "Give the event a title.", "calendar_no_title")
    return fields


def _set_people(ev: dict[str, Any], body: dict[str, Any], given: set[str], who: Who) -> None:
    """notify_me, the people at home invited and the people invited by e-mail (an address of an
    account at home invites that person). Who may invite whom is calendar_invites.check."""
    if "notify_me" in given:
        others = [u for u in ev.get("notify") or [] if u != who.uid]
        ev["notify"] = others + ([who.uid] if body.get("notify_me") else [])
    if not given & {"invitees", "outside"}:
        return
    outside, extra = calendar_invites.checked_outside(body.get("outside"), calendar_invites.emails())
    if "invitees" in given or extra:
        values = (
            list(body.get("invitees") or []) if "invitees" in given else [i["user"] for i in ev.get("invitees") or []]
        )
        ev["invitees"] = cs.checked_invitees(
            values + extra, ev.get("invitees") or [], cs.names(), str(ev.get("by") or who.uid)
        )
    if "outside" in given and (outside or ev.get("outside")):
        ev["outside"] = outside


# --- files on an event (calcv-c) -------------------------------------------------------------------


def _look(path: str) -> str:
    """Whether an attached file is still there: ok or gone; asleep when its drive sleeps (not asked:
    looking would wake it). Told from the path's words first, as Files' favourites are."""
    from backend.api.files.browse import asleep_by_words

    if asleep_by_words(path):
        return "asleep"
    return "ok" if os.path.isfile(path) else "gone"


async def _new_files(files: list[FileIn] | None, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    """The files the editor adds (by path), each checked against the person's own rights before the
    store is locked: path -> the file's new entry."""
    paths = list(dict.fromkeys(f.path for f in files or [] if not f.id and f.path))
    if len(paths) > calendar_files.MAX_FILES:
        raise _refusal(CalendarError(422, calendar_files.TOO_MANY, "calendar_too_many_files"))
    made: dict[str, Any] = {}
    for path in paths:
        try:
            made[path] = await asyncio.to_thread(calendar_files.new_entry, path, principal)
        except CalendarError as e:
            raise _refusal(e) from e
    return made


def _opened(store: dict[str, Any], file_id: str, who: Who, principal: AuthenticatedPrincipal) -> tuple[str, str, bool]:
    """(path, name, asleep) of a file on an event the person sees, which their rights let them open
    (from the path's words: no disk is read yet)."""
    from backend.api.files.browse import asleep_by_words

    found = calendar_files.find(store, file_id, lambda ev: _sees(store, ev, who))
    if found is None:
        raise CalendarError(404, "Not found", "calendar_not_found")
    path = str(found.get("path") or "")
    if not calendar_files.readable_by(principal)(path):
        raise CalendarError(403, calendar_files.NO_OPEN, "calendar_file_no_access")
    return path, str(found.get("name") or ""), asleep_by_words(path)


def _still_there(path: str, principal: AuthenticatedPrincipal) -> None:
    try:
        check_user_path_access(path, principal)
    except HTTPException as e:
        raise CalendarError(403, calendar_files.NO_OPEN, "calendar_file_no_access") from e
    if not os.path.isfile(path):
        raise CalendarError(404, "This file was moved or deleted.", "calendar_file_gone")


@router.get("/files/{file_id}", response_model=FileOut, dependencies=[Depends(require_scope(*calendar_files.READ))])
async def calendar_open_file(
    request: Request, file_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Opens a file attached to an event the person sees: their own rights to it are checked now,
    on the server (403 calendar_file_no_access: they saw its name only); 404 calendar_file_gone
    when it was moved or deleted. A file on a sleeping drive asks first (428, folder.wake). Where a
    phone's link to the file leads, after signing in."""
    who = _who(principal)
    store = await asyncio.to_thread(cs.load)
    try:
        path, name, asleep = await asyncio.to_thread(_opened, store, file_id, who, principal)
        if asleep:
            from backend.confirmations import confirm_or_raise

            confirm_or_raise(request, principal, "folder.wake", os.path.dirname(path))
        await asyncio.to_thread(_still_there, path, principal)
    except CalendarError as e:
        raise _refusal(e) from e
    return {"path": path, "name": name}


@router.get("/events/{event_id}", response_model=EventOut)
async def calendar_event(event_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """One event for the editor: its fields, its repeat as the editor shows it, reminders, people,
    and its files: with their folders and whether each is still there for those who may open them,
    the name only for the others."""
    who = _who(principal)
    store = await asyncio.to_thread(cs.load)
    try:
        ev = _event_or_404(store, event_id, who)
    except CalendarError as e:
        raise _refusal(e) from e
    out = _event_view(ev, None, who, cs.names(), calendar_imip.status(store, event_id))
    out["repeat"] = cs.repeat_of(ev.get("rrule") or "")
    cal = cs.calendar(store, str(ev.get("calendar") or ""))
    out["can_change"] = bool(cal and cs.can_change(cal, who))
    out["files"] = await asyncio.to_thread(calendar_files.view, ev.get("files"), principal, _look)
    return {"event": out}


@router.post("/events", response_model=EventOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_add_event(body: EventIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Adds an event to one of the person's calendars (My calendar when none is named). Invited
    people at home are told (their browsers and phones)."""
    who = _who(principal)
    data = body.model_dump()
    if body.calendar and fed_calendar.friend_calendar(await asyncio.to_thread(cs.load), body.calendar):
        given = set(data) - ({"all_day", "repeat"} - body.model_fields_set)
        fields = await _friend(_friend_fields, data, given, None)
        ev = await _friend(fed_calendar.add_event, who, body.calendar, fields, cs.names().get(who.uid, ""))
        return _friend_out(ev, who)
    made = await _new_files(body.files, principal)

    def add(store: dict[str, Any]) -> tuple[dict[str, Any], list[calendar_invites.Work]]:
        cal = _target(store, body.calendar, who)
        cs.room_or_refuse(store, who.uid)
        now = time.time()
        ev = {"id": cs.new_id(), "calendar": cal["id"], "by": who.uid, "created_at": now, "updated_at": now}
        ev.update({"rrule": "", "exdates": [], "overrides": {}, "reminders": [], "notify": [], "invitees": []})
        ev.update(_event_fields(data, set(data) - ({"all_day", "repeat"} - body.model_fields_set), None))
        if data["files"]:
            ev["files"] = calendar_files.merged(data["files"], [], made)
        if data["boxes"]:
            ev["boxes"] = fed_calendar.checked_boxes(cal["id"], data["boxes"])
        _set_people(ev, data, {"notify_me", "invitees", "outside"}, who)
        calendar_invites.check(None, ev, who)
        store.setdefault("events", []).append(ev)
        return ev, [calendar_invites.settle(None, ev, who)]

    ev, works = await _do(add)
    await asyncio.to_thread(calendar_invites.deliver, works, who)
    return {"event": _event_view(ev, None, who, cs.names())}


@router.patch("/events/{event_id}", response_model=EventOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_change_event(
    event_id: str,
    body: EventPatch,
    scope: Literal["one", "later", "all"] = Query("all", description="This one, This and later ones, All of them"),
    occ: str = Query(
        "", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="The date of a repeating event that was opened"
    ),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Changes an event. For a repeating one the change is for this date, this and later ones, or
    all of them (13 Dec). Reminders, people, files, the repeat and the calendar belong to the whole
    event."""
    who = _who(principal)
    given = body.model_fields_set
    data = body.model_dump()
    copy = fed_calendar.friend_event(await asyncio.to_thread(cs.load), event_id)
    if copy is not None:  # an event of a friend's calendar: changed on the friend's box
        fields = await _friend(_friend_fields, {**data, "occ": occ}, set(given), copy)
        if not fields:  # only "also notify me" or the version: nothing to send
            return _friend_out(copy, who)
        person = cs.names().get(who.uid, "")
        ev = await _friend(fed_calendar.change_event, who, event_id, fields, scope, occ, body.version, person)
        return _friend_out(ev, who)
    made = await _new_files(body.files, principal)

    def change(store: dict[str, Any]) -> tuple[dict[str, Any], list[calendar_invites.Work]]:
        ev = _event_or_404(store, event_id, who)
        cal = cs.calendar(store, str(ev.get("calendar") or ""))
        if not cal or not cs.can_change(cal, who):
            if given - {"notify_me", "version"}:
                raise CalendarError(403, "You can look at this event but not change it.", "calendar_look_only")
            _set_people(ev, data, given, who)  # one's own "also notify me" on an event one may only see
            return ev, []
        if body.version is not None and body.version != cs.version_of(ev):
            # opened before a change made elsewhere (a phone, another window): never undo it (A11-REL-3)
            raise CalendarError(409, CHANGED_ELSEWHERE, "calendar_changed")
        before = calendar_invites.snap(ev)
        fields = _event_fields(data, given, cs.when_of(ev, occ), str(ev.get("rrule") or ""))
        files = calendar_files.merged(data["files"], ev.get("files"), made) if data.get("files") is not None else None
        if files is not None and files != list(ev.get("files") or []):
            fields["files"] = files
        if body.calendar is not None and body.calendar != ev.get("calendar"):
            if fed_calendar.moves_across(store, ev, body.calendar):
                raise CalendarError(422, MOVE_ALONE, "fedcal_move")
            fields["calendar"] = cs.changeable_or_refuse(store, body.calendar, who)["id"]
        _set_boxes(ev, fields, body.boxes)
        held = cs.change_event(store, ev, fields, scope, occ)
        _set_people(held, data, given, who)
        calendar_invites.check(before, held, who)
        works = [calendar_invites.settle(before, ev, who)]
        if held is not ev:  # "This and later ones": a new series, invited anew by e-mail
            works.append(calendar_invites.settle(None, held, who, told_since=before))
        return held, works

    ev, works = await _do(change)
    await asyncio.to_thread(calendar_invites.deliver, works, who)
    return {"event": _event_view(ev, None, who, cs.names())}


def _set_boxes(ev: dict[str, Any], fields: dict[str, Any], boxes: list[str] | None) -> None:
    """The friends' boxes an event invites (fed-10): those named, or after it moved to another calendar here,
    those its new calendar is still shared with to change. They belong to the whole event."""
    cal_id = str(fields.get("calendar") or ev.get("calendar") or "")
    if boxes is not None:
        fields["boxes"] = fed_calendar.checked_boxes(cal_id, boxes)
    elif "calendar" in fields and ev.get("boxes"):
        fields["boxes"] = fed_calendar.kept_boxes({**ev, "calendar": cal_id})


@router.post("/events/{event_id}/move", response_model=EventOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_move_event(
    event_id: str, body: MoveIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Moves the whole event to another calendar. Between this box's own calendars it changes calendar;
    into or out of a friend's calendar (Friends' Kiboto) it is made there and then deleted here (kept 30
    days in Recently deleted), only where both boxes allow changes; refused (409) when it changed since the
    editor opened it, and (422 fedcal_move_people) while it invites people or has files."""
    who = _who(principal)
    store = await asyncio.to_thread(cs.load)
    try:
        ev = _event_or_404(store, event_id, who)
    except CalendarError as e:
        raise _refusal(e) from e
    if fed_calendar.moves_across(store, ev, body.calendar):
        person = cs.names().get(who.uid, "")
        moved = await _friend(fed_calendar.move_event, who, event_id, body.calendar, body.version, person)
        return _friend_out(moved, who)

    def move(store: dict[str, Any]) -> tuple[dict[str, Any], list[calendar_invites.Work]]:
        ev = _event_or_404(store, event_id, who)
        cs.changeable_or_refuse(store, str(ev.get("calendar") or ""), who)
        if body.version is not None and body.version != cs.version_of(ev):
            raise CalendarError(409, CHANGED_ELSEWHERE, "calendar_changed")
        before = calendar_invites.snap(ev)
        fields = {"calendar": cs.changeable_or_refuse(store, body.calendar, who)["id"]}
        _set_boxes(ev, fields, None)
        held = cs.change_event(store, ev, fields, "all", "")
        calendar_invites.check(before, held, who)
        return held, [calendar_invites.settle(before, held, who)]

    ev, works = await _do(move)
    await asyncio.to_thread(calendar_invites.deliver, works, who)
    return {"event": _event_view(ev, None, who, cs.names())}


@router.delete("/events/{event_id}", response_model=_Out, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_delete_event(
    event_id: str,
    scope: Literal["one", "later", "all"] = Query("all"),
    occ: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$"),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Deletes this date, this and later ones, or the whole event (kept 30 days in Recently deleted;
    an event of a friend's calendar, on the friend's box)."""
    who = _who(principal)
    if fed_calendar.friend_event(await asyncio.to_thread(cs.load), event_id) is not None:
        person = cs.names().get(who.uid, "")
        return {"deleted": await _friend(fed_calendar.delete_event, who, event_id, scope, occ, person)}

    def remove(store: dict[str, Any]) -> tuple[str, list[calendar_invites.Work]]:
        ev = _event_or_404(store, event_id, who)
        cs.changeable_or_refuse(store, str(ev.get("calendar") or ""), who)
        before = calendar_invites.snap(ev)
        what = cs.delete_event(store, ev, scope, occ, who.uid)
        # a cancel (or a date taken out) reaches the people invited by e-mail; at home it is gone at once
        return what, [calendar_invites.settle(before, None if what == "all" else ev, who)]

    what, works = await _do(remove)
    await asyncio.to_thread(calendar_invites.deliver, works, who)
    return {"deleted": what}


@router.post("/events/{event_id}/answer", response_model=EventOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_answer(
    event_id: str, body: AnswerIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """An invited person's answer: going, maybe or can't come. An event of a friend's calendar that invites
    this box: sent to the friend's box, which keeps it with the person's name and this box's (fed-10)."""
    who = _who(principal)
    if fed_calendar.friend_event(await asyncio.to_thread(cs.load), event_id) is not None:
        person = cs.names().get(who.uid, "")
        return _friend_out(await _friend(fed_calendar.answer, who, event_id, body.answer, person), who)

    def answer(store: dict[str, Any]) -> dict[str, Any]:
        ev = _event_or_404(store, event_id, who)
        mine = next((i for i in ev.get("invitees") or [] if i.get("user") == who.uid), None)
        if mine is None:
            raise CalendarError(403, "You are not invited to this event.", "calendar_not_invited")
        mine["answer"] = body.answer
        return ev

    ev = await _do(answer)
    return {"event": _event_view(ev, None, who, cs.names())}


# --- tasks and day notes --------------------------------------------------------------------------


MOVE_TASK = "Tasks move only between this box's own calendars."


def _item_out(item: dict[str, Any] | None) -> dict[str, Any]:
    """A task or day note of a friend's calendar as it is here after the friend's box made the change."""
    keys = ("id", "calendar", "title", "due", "done", "done_at", "notes", "date", "text")
    return {k: item[k] for k in keys if k in item} if item else {}


def _due(value: str) -> str:
    if value and not cs.DAY_RE.match(value):
        raise CalendarError(422, "A due day is YYYY-MM-DD.", "calendar_bad_day")
    return value


def _owned_item(store: dict[str, Any], kind: str, item_id: str, who: Who) -> dict[str, Any]:
    item = next((i for i in store.get(cs.KIND_LIST[kind], []) if i.get("id") == item_id), None)
    cal = cs.calendar(store, str((item or {}).get("calendar") or ""))
    if not item or not cal or not cs.can_read(cal, who):
        raise CalendarError(404, "Not found", "calendar_not_found")
    cs.changeable_or_refuse(store, cal["id"], who)
    return item


@router.post("/tasks", response_model=TaskOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_add_task(body: TaskIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Adds a task (a due day or none) to one of the person's calendars (a friend's one: made on the
    friend's box, fed-10)."""
    who = _who(principal)
    if body.calendar and fed_calendar.friend_calendar(await asyncio.to_thread(cs.load), body.calendar):
        fields = {"title": body.title.strip(), "due": await _friend(_due, body.due), "notes": body.notes.strip()}
        person = cs.names().get(who.uid, "")
        return {"task": _item_out(await _friend(fed_calendar.add_item, who, "task", body.calendar, fields, person))}

    def add(store: dict[str, Any]) -> dict[str, Any]:
        cal = _target(store, body.calendar, who)
        cs.room_or_refuse(store, who.uid)
        now = time.time()
        task = {"id": cs.new_id(), "calendar": cal["id"], "title": body.title.strip(), "due": _due(body.due)}
        task.update(notes=body.notes.strip(), done=False, done_at=0, by=who.uid, created_at=now, updated_at=now)
        store.setdefault("tasks", []).append(task)
        return task

    return {"task": await _do(add)}


@router.patch("/tasks/{task_id}", response_model=TaskOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_change_task(
    task_id: str, body: TaskPatch, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Changes a task, or ticks it done (or not)."""
    who = _who(principal)
    given = body.model_fields_set
    store = await asyncio.to_thread(cs.load)
    copy = fed_calendar.friend_item(store, "task", task_id)
    if copy is not None or (body.calendar and fed_calendar.friend_calendar(store, body.calendar)):
        if body.calendar not in (None, (copy or {}).get("calendar")):
            raise ApiError(422, MOVE_TASK, "fedcal_move_task")
        fields = {k: v for k, v in body.model_dump().items() if k in given and k != "calendar" and v is not None}
        if "due" in fields:
            fields["due"] = await _friend(_due, fields["due"])
        person = cs.names().get(who.uid, "")
        return {"task": _item_out(await _friend(fed_calendar.change_item, who, "task", task_id, fields, person))}

    def change(store: dict[str, Any]) -> dict[str, Any]:
        task = _owned_item(store, "task", task_id, who)
        if body.title is not None:
            task["title"] = body.title.strip()
        if body.due is not None:
            task["due"] = _due(body.due)
        if body.notes is not None:
            task["notes"] = body.notes.strip()
        if body.calendar is not None:
            task["calendar"] = cs.changeable_or_refuse(store, body.calendar, who)["id"]
        if "done" in given and body.done is not None:
            task["done"], task["done_at"] = body.done, (time.time() if body.done else 0)
        task["updated_at"] = time.time()
        return task

    return {"task": await _do(change)}


@router.delete("/tasks/{task_id}", response_model=_Out, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_delete_task(task_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes a task (kept 30 days in Recently deleted; a friend's one, on the friend's box)."""
    who = _who(principal)
    if fed_calendar.friend_item(await asyncio.to_thread(cs.load), "task", task_id) is not None:
        await _friend(fed_calendar.delete_item, who, "task", task_id, cs.names().get(who.uid, ""))
        return {}

    def remove(store: dict[str, Any]) -> None:
        task = _owned_item(store, "task", task_id, who)
        cs.put_away(store, "task", task, who.uid)
        store["tasks"] = [t for t in store["tasks"] if t is not task]

    await _do(remove)
    return {}


@router.post("/day-notes", response_model=NoteOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_add_note(body: NoteIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Adds a note to a day of one of the person's calendars (a friend's one: made on the friend's box)."""
    who = _who(principal)
    if body.calendar and fed_calendar.friend_calendar(await asyncio.to_thread(cs.load), body.calendar):
        fields = {"date": body.date, "text": body.text.strip()}
        person = cs.names().get(who.uid, "")
        return {"note": _item_out(await _friend(fed_calendar.add_item, who, "note", body.calendar, fields, person))}

    def add(store: dict[str, Any]) -> dict[str, Any]:
        cal = _target(store, body.calendar, who)
        now = time.time()
        note = {"id": cs.new_id(), "calendar": cal["id"], "date": body.date, "text": body.text.strip()}
        note.update(by=who.uid, created_at=now, updated_at=now)
        store.setdefault("day_notes", []).append(note)
        return note

    return {"note": await _do(add)}


@router.patch("/day-notes/{note_id}", response_model=NoteOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_change_note(
    note_id: str, body: NotePatch, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Changes a day note's text."""
    who = _who(principal)
    if fed_calendar.friend_item(await asyncio.to_thread(cs.load), "note", note_id) is not None:
        person = cs.names().get(who.uid, "")
        fields = {"text": body.text.strip()}
        return {"note": _item_out(await _friend(fed_calendar.change_item, who, "note", note_id, fields, person))}

    def change(store: dict[str, Any]) -> dict[str, Any]:
        note = _owned_item(store, "note", note_id, who)
        note.update(text=body.text.strip(), updated_at=time.time())
        return note

    return {"note": await _do(change)}


@router.delete("/day-notes/{note_id}", response_model=_Out, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_delete_note(note_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes a day note (kept 30 days in Recently deleted; a friend's one, on the friend's box)."""
    who = _who(principal)
    if fed_calendar.friend_item(await asyncio.to_thread(cs.load), "note", note_id) is not None:
        await _friend(fed_calendar.delete_item, who, "note", note_id, cs.names().get(who.uid, ""))
        return {}

    def remove(store: dict[str, Any]) -> None:
        note = _owned_item(store, "note", note_id, who)
        cs.put_away(store, "note", note, who.uid)
        store["day_notes"] = [n for n in store["day_notes"] if n is not note]

    await _do(remove)
    return {}


# --- Recently deleted -----------------------------------------------------------------------------


@router.get("/deleted", response_model=DeletedOut)
async def calendar_deleted(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What was deleted from the person's calendars in the last 30 days, newest first."""
    who = _who(principal)
    store = await asyncio.to_thread(cs.load)
    names = cs.names()
    items = [
        {
            "id": d["id"],
            "kind": d["kind"],
            "title": d["item"].get("title") or d["item"].get("text", "")[:80],
            "date": d["item"].get("date") or d["item"].get("due", ""),
            "calendar": d["item"].get("calendar"),
            "at": d["at"],
            "by": names.get(d.get("by", ""), ""),
            "gone_at": d["at"] + cs.KEEP_DELETED_S,
        }
        for d in cs.deleted_for(store, who)
    ]
    return {"items": sorted(items, key=lambda i: -i["at"])}


@router.post("/deleted/{item_id}/restore", response_model=_Out, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_restore(item_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Puts a deleted event, task or note back."""
    who = _who(principal)
    found = await _do(lambda s: cs.restore(s, item_id, who))
    return {"kind": found["kind"]}


# --- each person's own: settings and calendars ----------------------------------------------------


@router.get("/prefs", response_model=PrefsOut)
async def calendar_prefs(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The person's own Calendar settings."""
    who = _who(principal)
    store = await asyncio.to_thread(cs.load)
    return {"prefs": cs.prefs_of(store, who.uid)}


@router.patch("/prefs", response_model=PrefsOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_set_prefs(body: dict[str, Any], principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Changes the person's own settings: week start, day start, holidays, week numbers, the
    reminder new events get, Also notify me from Kiboto, hidden calendars, the view."""
    who = _who(principal)

    def save(store: dict[str, Any]) -> dict[str, Any]:
        changes = cs.checked_prefs(body)
        store.setdefault("prefs", {})[who.uid] = {**(store.get("prefs") or {}).get(who.uid, {}), **changes}
        return cs.prefs_of(store, who.uid)

    return {"prefs": await _do(save)}


@router.post("/calendars", response_model=CalendarOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_add_own(body: CalendarIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes another calendar of the person's own (Work, say): only they see it."""
    who = _who(principal)

    def add(store: dict[str, Any]) -> dict[str, Any]:
        cs.personal_of(store, who.uid)
        cal: dict[str, Any] = {
            "id": cs.new_id(),
            "kind": "personal",
            "owner": who.uid,
            "name": body.name.strip(),
            "colour": _colour(body.colour),
        }
        cal["created_at"] = time.time()
        store["calendars"].append(cal)
        return _cal_out(cal, who, store, {})

    return {"calendar": await _do(add)}


@router.patch("/calendars/{cal_id}", response_model=CalendarOut, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_change_own(
    cal_id: str, body: CalendarPatch, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Renames or recolours one of the person's own calendars."""
    who = _who(principal)

    def change(store: dict[str, Any]) -> dict[str, Any]:
        cal = cs.calendar(store, cal_id)
        if not cal or cal.get("kind") != "personal" or cal.get("owner") != who.uid:
            raise CalendarError(404, "Calendar not found", "calendar_not_found")
        if body.name is not None:
            cal["name"] = body.name.strip()
        if body.colour is not None and body.colour != cal.get("colour"):
            cal["colour"] = _colour(body.colour)
            calendar_looks.forget_colour(store, who.uid, cal_id)  # their phones follow the window's
        return _cal_out(cal, who, store, {})

    return {"calendar": await _do(change)}


@router.delete("/calendars/{cal_id}", response_model=_Out, dependencies=[Depends(require_scope(*WRITE))])
async def calendar_delete_own(cal_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes one of the person's own calendars (not My calendar); its events go to Recently deleted."""
    who = _who(principal)

    def remove(store: dict[str, Any]) -> int:
        cal = cs.calendar(store, cal_id)
        if not cal or cal.get("kind") != "personal" or cal.get("owner") != who.uid:
            raise CalendarError(404, "Calendar not found", "calendar_not_found")
        if cal.get("main"):
            raise CalendarError(409, "My calendar stays; delete its events instead.", "calendar_main_stays")
        return _drop_calendar(store, cal, who.uid)

    return {"moved_to_deleted": await _do(remove)}


def _drop_calendar(store: dict[str, Any], cal: dict[str, Any], by: str) -> int:
    count = 0
    for kind, key in cs.KIND_LIST.items():
        for item in [i for i in store.get(key, []) if i.get("calendar") == cal["id"]]:
            cs.put_away(store, kind, item, by)
            count += 1
        store[key] = [i for i in store.get(key, []) if i.get("calendar") != cal["id"]]
    store["calendars"] = [c for c in store["calendars"] if c is not cal]
    return count


# --- the household: shared calendars (administrators) ---------------------------------------------


def _shared_out(cal: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    """A shared calendar as an administrator manages it: name, colour, people. Never its events."""
    ids = list(names) if cal.get("family") else [m for m in cal.get("members") or [] if m in names]
    return {
        "id": cal["id"],
        "name": cal.get("name", ""),
        "colour": cal.get("colour"),
        "family": bool(cal.get("family")),
        "members": [{"id": m, "name": names[m]} for m in ids],
        "made_by": names.get(str(cal.get("created_by") or ""), ""),
    }


def _members(values: list[str], names: dict[str, str]) -> list[str]:
    out = []
    for m in values:
        if m not in names:
            raise CalendarError(422, "Add people at home by name.", "calendar_bad_member")
        if m not in out:
            out.append(m)
    return out


@router.get("/household", response_model=HouseholdOut, dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_household(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The shared calendars with their people, for administrators (no events), and the people."""
    _who(principal)
    names = await asyncio.to_thread(cs.names)

    def read(store: dict[str, Any]) -> list[dict[str, Any]]:
        cs.family_of(store)
        return [_shared_out(c, names) for c in store["calendars"] if c.get("kind") == "shared"]

    return {"calendars": await _do(read), "people": await asyncio.to_thread(cs.people)}


@router.post("/shared", response_model=CalendarOut, dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_add_shared(body: SharedIn, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Makes a shared calendar with its own people (decision 2); they can all change it, kids look."""
    who = _who(principal)
    names = await asyncio.to_thread(cs.names)

    def add(store: dict[str, Any]) -> dict[str, Any]:
        cal: dict[str, Any] = {
            "id": cs.new_id(),
            "kind": "shared",
            "name": body.name.strip(),
            "colour": _colour(body.colour),
        }
        cal.update(members=_members(body.members, names), created_by=who.uid, created_at=time.time())
        store.setdefault("calendars", []).append(cal)
        return _shared_out(cal, names)

    return {"calendar": await _do(add)}


@router.patch("/shared/{cal_id}", response_model=CalendarOut, dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_change_shared(
    cal_id: str, body: SharedPatch, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Renames, recolours or changes the people of a shared calendar. The Family calendar is
    everyone's: its people are not chosen."""
    _who(principal)
    names = await asyncio.to_thread(cs.names)

    def change(store: dict[str, Any]) -> dict[str, Any]:
        cal = cs.calendar(store, cal_id)
        if not cal or cal.get("kind") != "shared":
            raise CalendarError(404, "Calendar not found", "calendar_not_found")
        if body.name is not None:
            cal["name"] = body.name.strip()
        if body.colour is not None:
            cal["colour"] = _colour(body.colour)
        if body.members is not None:
            if cal.get("family"):
                raise CalendarError(409, "Everyone at home is in the Family calendar.", "calendar_family_everyone")
            cal["members"] = _members(body.members, names)
        return _shared_out(cal, names)

    return {"calendar": await _do(change)}


@router.delete("/shared/{cal_id}", response_model=_Out, dependencies=[Depends(require_scope(*MANAGE))])
async def calendar_delete_shared(cal_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Deletes a shared calendar (not Family); its people find its events in Recently deleted for 30
    days, and one put back lands in their own My calendar."""
    who = _who(principal)

    def remove(store: dict[str, Any]) -> int:
        cal = cs.calendar(store, cal_id)
        if not cal or cal.get("kind") != "shared":
            raise CalendarError(404, "Calendar not found", "calendar_not_found")
        if cal.get("family"):
            raise CalendarError(409, "The Family calendar stays.", "calendar_family_stays")
        return _drop_calendar(store, cal, who.uid)

    return {"moved_to_deleted": await _do(remove)}
