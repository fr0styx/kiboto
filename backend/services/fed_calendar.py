"""Friends' Kiboto F8 (ADR 0028): calendars shared between friends' boxes, read and write.

The sharing box ("here", when it shares) gives one of its calendars to a friend's box:

  - a person's own calendar, only by that person (adults; kids and guests share nothing), or the
    Family calendar or a household shared calendar, by an administrator (who still sees its events
    only if they are in it);
  - as *full details* or *busy only* (start and end, nothing else: no title, place, notes, people,
    files or reminders ever leave this box), at *read* or *read and write* (busy only is always read);
  - only to a friend's box this box allows *Sharing* (its trust, set here; F2).

The friend's box keeps a copy of each calendar given to it in its own calendar file, as a calendar of
kind "friend" that nobody sees until its administrator picks its people (and whether they may change
it: each person gets the lower of both boxes' levels; kids only look, guests never). It shows there
in the Calendar window and on phones like any other calendar. The copy comes over the sealed link
every 15 minutes, and within a minute when the sharing box says something changed ("nudge").

A change made on the friend's box (the window or a phone) is not kept there first: it goes over the
link to the sharing box, which checks it again (the share, its level, the trust, the fields) and makes
it through its own calendar store as "sam on Den's box", refusing a change made from an older copy
of the event; deleted events go to its Recently deleted (30 days). Then the copy is read again. When
the sharing box can't be reached, the change is refused with that sentence.

Shares live in data/federation/calendars.json (this machine's alone, never in a settings backup); the
copies live in the calendar file. Unpairing ends both (fed_pairing.ON_UNPAIR)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import calendar_store as cs
from backend.services import fed_pairing, ical_rrule, peer_link
from backend.services.calendar_store import CalendarError, Who
from backend.services.peer_link import LinkError

SHARES_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "calendars.json")
KIND = cs.FRIEND  # a friend's calendar in this box's calendar file
DETAILS = ("full", "busy")
LEVELS = ("read", "write")
NEED = "sharing"  # the trust a friend's box needs here to read or change what is shared with it
MAX_SHARES = 40  # calendars this box shares, all friends together
MAX_IN = 20  # calendars one friend's box may give this box
MAX_EVENTS = 3000  # events of one calendar sent at a time (repeating and newest first)
MAX_SENT_BYTES = 3 * 1024 * 1024  # under peer_link.MAX_REPLY
MAX_FRIEND_ITEMS = 2000  # events one friend's box may make here
LOOK_SECS = 900  # each friend's box is asked for its calendars this often (and when it nudges)
WHEN = ("date", "time", "end_date", "end_time")
TEXT = {"title": 256, "location": 256, "notes": 4096}
WRITABLE = ("title", "location", "notes", *WHEN, "rrule", "exdates", "overrides")
_ID = re.compile(r"^[a-f0-9]{16}$")
_REMOTE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@~+=-]{0,199}$")  # an event's id there (a phone's name too)
_RULE = re.compile(r"^[A-Za-z0-9=;,:+-]{1,300}$")
_PERSON = re.compile(r"[\x00-\x1f\x7f]")

AWAY = "{box} can't be reached just now. Try again later."
READ_ONLY = "{box} shares this calendar to look at only."
NOT_ALLOWED = "{box} no longer shares this calendar with this box."
EVENTS_ONLY = "Only events go into a calendar from a friend's box."

_pulled: dict[str, float] = {}  # friend's box -> when its calendars were last read
_wanted: set[str] = set()  # friend's boxes that said something changed: read at the next look
_told: dict[str, Any] = {"gen": -1}  # the calendar file's change count at the last look for nudges
_to_tell: set[str] = set()  # friend's boxes to tell at the next look (a share stopped)


# --- the shares this box gives ------------------------------------------------------------------------
def _read_shares() -> list[dict[str, Any]]:
    data = read_json(SHARES_FILE, {})
    shares = data.get("shares") if isinstance(data, dict) else None
    return [s for s in shares if isinstance(s, dict) and s.get("id")] if isinstance(shares, list) else []


def _write_shares(shares: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(SHARES_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(SHARES_FILE, {"shares": shares})


def _friend_links() -> dict[str, dict[str, Any]]:
    """The friends' boxes paired here (F2), by id: name and what this box allows them."""
    return {rec["id"]: rec for rec in peer_link.status()["links"] if rec.get("origin") == "friend"}


def _sharing_allowed(peer: str) -> bool:
    rec = peer_link.link(peer)
    return bool(rec and rec.get("origin") == "friend" and peer_link.allowed(rec, NEED))


def may_share(cal: dict[str, Any], who: Who) -> bool:
    """A person's own calendar: that person (not kids); the Family calendar and shared ones: an
    administrator. Guests share nothing."""
    if who.kind in ("guest", "kid") or not who.uid:
        return False
    if cal.get("kind") == "personal":
        return cal.get("owner") == who.uid
    return cal.get("kind") == "shared" and who.admin


def shareable(store: dict[str, Any], who: Who) -> list[dict[str, Any]]:
    return [c for c in store.get("calendars", []) if may_share(c, who)]


def _share_out(share: dict[str, Any], cal: dict[str, Any] | None, boxes: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out = {k: share.get(k) for k in ("id", "calendar", "peer", "name", "detail", "level", "at")}
    out["box"] = str((boxes.get(str(share.get("peer"))) or {}).get("name") or "")
    out["allowed"] = _sharing_allowed(str(share.get("peer") or ""))
    out["gone"] = cal is None
    return out


def shares_for(store: dict[str, Any], who: Who) -> list[dict[str, Any]]:
    """The shares of the calendars this person may share (what Calendar's Settings lists)."""
    boxes = _friend_links()
    out = []
    for share in _read_shares():
        cal = cs.calendar(store, str(share.get("calendar") or ""))
        if cal is not None and may_share(cal, who):
            out.append(_share_out(share, cal, boxes))
    return out


def _checked(detail: str, level: str) -> tuple[str, str]:
    if detail not in DETAILS or level not in LEVELS:
        raise CalendarError(422, "Share as full details or busy only, to read or to read and change.", "fedcal_bad")
    return detail, "read" if detail == "busy" else level


def share(who: Who, cal_id: str, peer: str, name: str, detail: str, level: str, actor: str = "") -> dict[str, Any]:
    """Shares one of the person's calendars with a friend's box (or changes how it is shared)."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    if not _ID.match(peer or "") or peer not in _friend_links():
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    if not _sharing_allowed(peer):
        raise LinkError("no_sharing", "Allow Sharing for that box first (Settings, Away from home).")
    detail, level = _checked(detail, level)
    name = " ".join(str(name or "").split())[:64]
    store = cs.load()
    cal = cs.calendar(store, cal_id)
    if cal is None or not may_share(cal, who):
        raise CalendarError(404, "Calendar not found", "calendar_not_found")
    with locked_json(SHARES_FILE):
        shares = _read_shares()
        found = next((s for s in shares if s.get("calendar") == cal_id and s.get("peer") == peer), None)
        if found is None:
            if len(shares) >= MAX_SHARES:
                raise CalendarError(409, f"At most {MAX_SHARES} calendars are shared with friends.", "fedcal_many")
            found = {"id": cs.new_id(), "calendar": cal_id, "peer": peer, "by": who.uid, "at": time.time()}
            shares.append(found)
        found.update(name=name or "Calendar", detail=detail, level=level, told="")
        _write_shares(shares)
    box = _friend_links()[peer].get("name") or ""
    peer_link.audit("federation.calendar_shared", f"{found['name']} with {box}: {detail}, {level}", actor)
    _to_tell.add(peer)
    return _share_out(found, cal, _friend_links())


def change_share(who: Who, sid: str, detail: str | None, level: str | None, actor: str = "") -> dict[str, Any]:
    store = cs.load()
    with locked_json(SHARES_FILE):
        shares = _read_shares()
        found = _mine(store, shares, sid, who)
        detail, level = _checked(detail or found["detail"], level or found["level"])
        found.update(detail=detail, level=level, told="")
        _write_shares(shares)
    peer_link.audit("federation.calendar_shared", f"{found['name']}: {detail}, {level}", actor)
    _to_tell.add(str(found.get("peer") or ""))
    return _share_out(found, cs.calendar(store, found["calendar"]), _friend_links())


def stop_share(who: Who, sid: str, actor: str = "") -> None:
    """Stops sharing: the friend's box drops its copy at its next look (it is told at once)."""
    store = cs.load()
    with locked_json(SHARES_FILE):
        shares = _read_shares()
        found = _mine(store, shares, sid, who)
        _write_shares([s for s in shares if s is not found])
    peer_link.audit("federation.calendar_unshared", str(found.get("name") or ""), actor)
    _to_tell.add(str(found.get("peer") or ""))


def _mine(store: dict[str, Any], shares: list[dict[str, Any]], sid: str, who: Who) -> dict[str, Any]:
    found = next((s for s in shares if s.get("id") == sid), None)
    cal = cs.calendar(store, str((found or {}).get("calendar") or ""))
    if found is None or cal is None or not may_share(cal, who):
        raise CalendarError(404, "Not shared", "calendar_not_found")
    return found


# --- what the friend's box gets ------------------------------------------------------------------------
def event_out(ev: dict[str, Any], busy: bool) -> dict[str, Any]:
    """One event as it leaves this box. Busy only: its times and repeat, nothing else. Never its
    people, files, reminders, who made it or its UID."""
    own = WHEN if busy else cs.OWN_FIELDS
    out: dict[str, Any] = {"id": str(ev.get("id") or ""), "v": cs.version_of(ev)}
    out.update({k: str(ev.get(k) or "") for k in WHEN})
    out["rrule"] = str(ev.get("rrule") or "")
    out["exdates"] = [str(x) for x in ev.get("exdates") or []]
    found = ev.get("overrides")
    overrides: dict[str, Any] = found if isinstance(found, dict) else {}
    out["overrides"] = {str(d): {k: o[k] for k in own if k in o} for d, o in overrides.items() if isinstance(o, dict)}
    if not busy:
        out.update({k: str(ev.get(k) or "") for k in TEXT})
    return out


def snapshot(store: dict[str, Any], share_: dict[str, Any]) -> dict[str, Any]:
    """The shared calendar as the friend's box keeps it, with a digest of it."""
    busy = share_.get("detail") == "busy"
    events, size = [], 0
    mine = [e for e in store.get("events", []) if e.get("calendar") == share_.get("calendar") and e.get("id")]
    mine.sort(key=lambda e: str(e.get("date") or ""), reverse=True)
    mine.sort(key=lambda e: 0 if e.get("rrule") else 1)  # repeating ones first, then the newest
    for ev in mine[:MAX_EVENTS]:
        out = event_out(ev, busy)
        size += len(json.dumps(out))
        if size > MAX_SENT_BYTES:
            break
        events.append(out)
    head = {"name": share_.get("name"), "detail": share_.get("detail"), "level": share_.get("level")}
    digest = hashlib.sha256(json.dumps([head, events], sort_keys=True).encode()).hexdigest()[:24]
    return {**head, "events": events, "digest": digest}


def _given(peer: str) -> list[dict[str, Any]]:
    """This box's shares with that box whose calendar is still here; none while Friends' Kiboto is off
    (the link may still answer for Manage several boxes, ADR 0030)."""
    if not peer_link.friends_enabled():
        return []
    store = cs.load()
    return [s for s in _read_shares() if s.get("peer") == peer and cs.calendar(store, str(s.get("calendar") or ""))]


def _op_list(peer: str, _args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "name", "detail", "level")
    return {"shares": [{k: s.get(k) for k in keys} for s in _given(peer)]}


def _op_pull(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    found = next((s for s in _given(peer) if s.get("id") == args.get("share")), None)
    if found is None:
        return {"gone": True}
    snap = snapshot(cs.load(), found)
    return {"same": True, "digest": snap["digest"]} if args.get("have") == snap["digest"] else snap


def _op_nudge(peer: str, _args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    """That box says something it shares with this one changed: read it at the next look."""
    _wanted.add(peer)
    return {"ok": True}


# --- a change from the friend's box ---------------------------------------------------------------------
def _text(value: Any, size: int) -> str:
    if not isinstance(value, str) or len(value) > size:
        raise CalendarError(422, "That event's words are too long.", "fedcal_bad")
    return value.strip()


def _rule(value: Any) -> str:
    rule = value if isinstance(value, str) else None
    if rule is None or (rule and (not _RULE.match(rule) or ical_rrule.parse_rule(rule).freq not in ical_rrule.FREQS)):
        raise CalendarError(422, "A repeat Kiboto can't work out.", "calendar_bad_repeat")
    return rule


def _days(value: Any) -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) > 500
        or not all(isinstance(d, str) and cs.DAY_RE.match(d) for d in value)
    ):
        raise CalendarError(422, "Dates taken out of a repeat are days.", "calendar_bad_day")
    return list(value)


def _overrides(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or len(value) > 500:
        raise CalendarError(422, "Changed dates of a repeat Kiboto can't read.", "fedcal_bad")
    out: dict[str, Any] = {}
    for day, own in value.items():
        if not cs.DAY_RE.match(str(day)) or not isinstance(own, dict):
            raise CalendarError(422, "Changed dates of a repeat Kiboto can't read.", "fedcal_bad")
        kept = {k: _text(own[k], TEXT.get(k, 10)) for k in cs.OWN_FIELDS if k in own}
        if any(kept.get(k) and not cs.DAY_RE.match(kept[k]) for k in ("date", "end_date")):
            raise CalendarError(422, "Choose the day.", "calendar_bad_day")
        if any(kept.get(k) and not cs.TIME_RE.match(kept[k]) for k in ("time", "end_time")):
            raise CalendarError(422, "Choose the time it starts.", "calendar_bad_time")
        out[str(day)] = kept
    return out


def checked_fields(raw: Any, base: dict[str, Any] | None) -> dict[str, Any]:
    """The fields a friend's box sent, checked here as the Calendar window's own are: only the event's
    words, times and repeat (never its people, files, reminders or calendar). `base` holds the day and
    times of the date that was changed (None for a new event)."""
    if not isinstance(raw, dict) or set(raw) - set(WRITABLE):
        raise CalendarError(422, "A friend's box may change only an event's words, times and repeat.", "fedcal_bad")
    fields: dict[str, Any] = {k: _text(raw[k], size) for k, size in TEXT.items() if k in raw}
    if base is None or set(raw) & set(WHEN):
        when = {k: (base or {}).get(k, "") for k in WHEN}
        fields.update(cs.checked_when({**when, **{k: raw[k] for k in WHEN if k in raw}}))
    if "rrule" in raw:
        fields["rrule"] = _rule(raw["rrule"])
    if "exdates" in raw:
        fields["exdates"] = _days(raw["exdates"])
    if "overrides" in raw:
        fields["overrides"] = _overrides(raw["overrides"])
    if (base is None or "title" in fields) and not fields.get("title"):
        raise CalendarError(422, "Give the event a title.", "calendar_no_title")
    return fields


def _person(peer: str, args: dict[str, Any]) -> str:
    who = _PERSON.sub("", str(args.get("person") or ""))[:64].strip() or "someone"
    box = str((peer_link.link(peer) or {}).get("name") or "a friend's box")
    return f"{who} on {box}"


def _apply_write(store: dict[str, Any], peer: str, share_: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    cal = cs.calendar(store, str(share_.get("calendar") or ""))
    if cal is None:
        return {"refused": "gone"}
    do, by = str(args.get("do") or ""), _person(peer, args)
    if do == "add":
        made = sum(1 for e in store.get("events", []) if e.get("by") == f"fed:{peer}")
        if made >= MAX_FRIEND_ITEMS:
            return {"refused": "full"}
        now = time.time()
        ev = {"id": cs.new_id(), "calendar": cal["id"], "by": f"fed:{peer}", "by_friend": by}
        ev.update({"created_at": now, "updated_at": now, "rrule": "", "exdates": [], "overrides": {}})
        ev.update({"reminders": [], "notify": [], "invitees": []})
        ev.update(checked_fields(args.get("fields"), None))
        store.setdefault("events", []).append(ev)
        return {"ok": True, "id": ev["id"]}
    ev = next(
        (e for e in store.get("events", []) if e.get("id") == args.get("event") and e.get("calendar") == cal["id"]),
        None,
    )
    if ev is None:
        return {"refused": "gone"}
    if str(args.get("version") or "") != cs.version_of(ev):
        return {"refused": "changed"}  # changed here since the friend's box read it: never undone
    scope = str(args.get("scope") or "all")
    occ = str(args.get("occ") or "")
    if scope not in cs.SCOPES or (occ and not cs.DAY_RE.match(occ)):
        return {"refused": "bad"}
    if do == "delete":
        return {"ok": True, "deleted": cs.delete_event(store, ev, scope, occ, f"fed:{peer}"), "id": ev["id"]}
    if do != "change":
        return {"refused": "bad"}
    fields = checked_fields(args.get("fields"), cs.when_of(ev, occ))
    held = cs.change_event(store, ev, fields, scope, occ)
    held["changed_by_friend"] = by
    return {"ok": True, "id": held["id"]}


def _op_write(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    """A friend's box adds, changes or deletes an event in a calendar shared with it read and write."""
    found = next((s for s in _given(peer) if s.get("id") == args.get("share")), None)
    if found is None:
        return {"refused": "gone"}
    if found.get("detail") != "full" or found.get("level") != "write":
        return {"refused": "read_only"}
    try:
        out = cs.transact(lambda store: _apply_write(store, peer, found, args))
    except CalendarError as e:
        return {"refused": "changed" if e.code == "calendar_changed" else "bad", "said": str(e)[:200]}
    if out.get("ok"):  # the friend's box reads it again itself; other boxes are told at the next look
        detail = f"{found.get('name')}: {args.get('do')} an event ({_person(peer, args)})"
        peer_link.audit("federation.calendar_changed", detail, "")
    return out


peer_link.OPS.update(
    {
        "cal.list": (_op_list, NEED),
        "cal.pull": (_op_pull, NEED),
        "cal.write": (_op_write, NEED),
        "cal.nudge": (_op_nudge, "known"),
    }
)


# --- telling friends' boxes that something changed ------------------------------------------------------
def _nudge(peer: str) -> bool:
    if not peer:
        return False
    try:
        peer_link.call(peer, "cal.nudge", {})
        return True
    except LinkError as e:
        logger.info("[Federation] %s was not told a calendar changed: %s", peer, e.key)
        return False


def nudge_due() -> int:
    """Friends' boxes whose shared calendars changed since they were last told: told now (once a
    minute at most; the calendar file is read only when something changed in it)."""
    gen = cs.generation()
    stopped = set(_to_tell)
    _to_tell.difference_update(stopped)
    told = {peer for peer in stopped if _nudge(peer)}
    if gen == _told["gen"] or not os.path.exists(SHARES_FILE):
        return len(told)
    _told["gen"] = gen
    store = cs.load()
    with locked_json(SHARES_FILE):
        shares = _read_shares()
        due = {}
        for s in shares:
            if cs.calendar(store, str(s.get("calendar") or "")) is None:
                continue
            digest = snapshot(store, s)["digest"]
            if digest != s.get("told"):
                due.setdefault(str(s.get("peer")), []).append((s, digest))
    told |= {peer for peer in due if _sharing_allowed(peer) and _nudge(peer)}
    if due:
        with locked_json(SHARES_FILE):
            shares = _read_shares()
            sent = {s["id"]: d for peer in told & set(due) for s, d in due[peer]}
            for s in shares:
                s["told"] = sent.get(s["id"], s.get("told", ""))
            _write_shares(shares)
    return len(told)


# --- the copies this box keeps of friends' calendars -------------------------------------------------------
def theirs(store: dict[str, Any], peer: str | None = None) -> list[dict[str, Any]]:
    return [c for c in store.get("calendars", []) if c.get("kind") == KIND and (peer is None or c.get("peer") == peer)]


def level_of(cal: dict[str, Any]) -> str:
    """The lower of both boxes' levels: the sharing box's (busy only reads) and this box's."""
    both = cal.get("detail") == "full" and cal.get("theirs") == "write" and cal.get("ours") == "write"
    return "write" if both else "read"


def _clean_listed(said: Any) -> list[dict[str, Any]]:
    items = said.get("shares") if isinstance(said, dict) else None
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not _ID.match(str(item.get("id") or "")):
            continue
        detail = item.get("detail") if item.get("detail") in DETAILS else "busy"
        level = item.get("level") if item.get("level") in LEVELS and detail == "full" else "read"
        name = " ".join(str(item.get("name") or "").split())[:64] or "Calendar"
        out.append({"id": item["id"], "name": name, "detail": detail, "level": level})
    return out[:MAX_IN]


def clean_event(raw: Any, busy: bool) -> dict[str, Any] | None:
    """One event as the other box sent it, checked here (it is not trusted): None when it can't be
    kept. Busy only keeps nothing but the times, whatever was sent."""
    if not isinstance(raw, dict) or not _REMOTE.match(str(raw.get("id") or "")):
        return None
    try:
        when = cs.checked_when({k: str(raw.get(k) or "") for k in WHEN})
        rule = _rule(raw.get("rrule") or "")
        exdates = _days(raw.get("exdates") or [])
        overrides = _overrides(raw.get("overrides") or {})
        words = {k: "" if busy else _text(raw.get(k) or "", size) for k, size in TEXT.items()}
    except CalendarError:
        return None
    if busy:
        overrides = {d: {k: v for k, v in o.items() if k in WHEN} for d, o in overrides.items()}
    out = {"remote": str(raw["id"]), "rv": str(raw.get("v") or "")[:40], **when, **words}
    out.update(rrule=rule, exdates=exdates, overrides=overrides)
    if busy:
        out["busy"] = True
    return out


def _local_id(taken: set[Any], cal: dict[str, Any], remote: str) -> str:
    """The id of a friend's event here: from the calendar and its id there, never one already used."""
    made = cs.new_id()
    for n in range(100):
        made = hashlib.sha256(f"{cal['id']}|{remote}|{n}".encode()).hexdigest()[:16]
        if made not in taken:
            break
    taken.add(made)
    return made


def _replace_events(store: dict[str, Any], cal: dict[str, Any], events: list[Any], names: dict[str, Any]) -> int:
    """The copy of one calendar takes the events read: unchanged ones are kept as they are (phones
    see no change), the others replaced, those gone removed (not into Recently deleted: they were
    never this box's)."""
    busy = cal.get("detail") == "busy"
    had = {e.get("remote"): e for e in store.get("events", []) if e.get("calendar") == cal["id"]}
    now, kept, changed = time.time(), [], 0
    taken = {e.get("id") for key in ("events", "tasks") for e in store.get(key) or []}
    for raw in events[:MAX_EVENTS]:
        new = clean_event(raw, busy)
        if new is None:
            continue
        old = had.pop(new["remote"], None)
        if old is not None and all(old.get(k) == v for k, v in new.items()) and bool(old.get("busy")) == busy:
            kept.append(old)
            continue
        named = names.get(new["remote"]) or {}
        ev = {"id": (old or {}).get("id") or named.get("id") or _local_id(taken, cal, new["remote"])}
        ev.update({"calendar": cal["id"], "by": "", "created_at": (old or {}).get("created_at") or now})
        ev.update({"updated_at": now, "reminders": [], "notify": [], "invitees": [], **new})
        uid = (old or {}).get("uid") or named.get("uid")
        if uid:
            ev["uid"] = uid
        kept.append(ev)
        changed += 1
    others = [e for e in store.get("events", []) if e.get("calendar") != cal["id"]]
    store["events"] = others + kept
    return changed + len(had)


def _drop(store: dict[str, Any], cal: dict[str, Any]) -> None:
    store["calendars"] = [c for c in store.get("calendars", []) if c is not cal]
    store["events"] = [e for e in store.get("events", []) if e.get("calendar") != cal["id"]]


def _apply(
    store: dict[str, Any], peer: str, box: str, listed: list[dict[str, Any]], got: dict[str, Any], names: dict[str, Any]
) -> int:
    now, mine = time.time(), {c.get("share"): c for c in theirs(store, peer)}
    changed = 0
    for item in listed:
        cal = mine.pop(item["id"], None)
        if cal is None:  # nobody here sees it until an administrator picks its people
            cal = {"id": cs.new_id(), "kind": KIND, "peer": peer, "share": item["id"], "members": []}
            cal.update({"everyone": False, "ours": "read", "colour": "blue", "created_at": now, "digest": ""})
            store.setdefault("calendars", []).append(cal)
            changed += 1
        cal.update(name=item["name"], box=box, detail=item["detail"], theirs=item["level"], away_since=None)
        cal["level"], cal["synced_at"] = level_of(cal), now
        snap = got.get(item["id"])
        if isinstance(snap, dict) and isinstance(snap.get("events"), list):
            changed += _replace_events(store, cal, snap["events"], names)
            cal["digest"] = str(snap.get("digest") or "")[:40]
    for gone in mine.values():
        _drop(store, gone)
        changed += 1
    return changed


def _away(peer: str) -> None:
    def mark(store: dict[str, Any]) -> None:
        for cal in theirs(store, peer):
            cal["away_since"] = cal.get("away_since") or time.time()

    if any(theirs(cs.load(), peer)):
        cs.transact(mark)


def pull(peer: str, names: dict[str, Any] | None = None) -> int:
    """Reads what that friend's box shares with this one and keeps the copies; how many calendars
    and events changed. A box that no longer allows it (or shares nothing): its copies go. A box
    that does not answer: its copies stay, marked away."""
    _pulled[peer] = time.time()
    _wanted.discard(peer)
    rec = peer_link.link(peer)
    if rec is None or rec.get("origin") != "friend":
        return 0
    store = cs.load()
    have = {c.get("share"): str(c.get("digest") or "") for c in theirs(store, peer)}
    try:
        listed = _clean_listed(peer_link.call(peer, "cal.list", {}))
        got = {}
        for item in listed:
            said = peer_link.call(peer, "cal.pull", {"share": item["id"], "have": have.get(item["id"], "")})
            if isinstance(said, dict) and said.get("gone"):
                listed = [i for i in listed if i is not item]
            elif isinstance(said, dict) and not said.get("same"):
                got[item["id"]] = said
    except LinkError as e:
        if e.key != "refused":
            _away(peer)
            return 0
        listed, got = [], {}  # that box no longer allows this one to see what it shares
    box = str(rec.get("name") or "")
    return int(cs.transact(lambda s: _apply(s, peer, box, listed, got, names or {})))


def pull_due(now: float | None = None) -> int:
    """Reads the calendars of each friend's box that said something changed, or every 15 minutes."""
    if not peer_link.friends_enabled():
        return 0
    now = time.time() if now is None else now
    done = 0
    for peer in _friend_links():
        if peer in _wanted or now - _pulled.get(peer, 0.0) >= LOOK_SECS:
            done += pull(peer)
    return done


def tick(now: float | None = None) -> None:
    """Once a minute while Friends' Kiboto is on (scheduler): tells friends' boxes what changed here,
    then reads the calendars of those that said something changed, or every 15 minutes."""
    if not peer_link.friends_enabled():
        return
    nudge_due()
    pull_due(now)


def forget(peer: str) -> None:
    """A friend's box was unpaired or blocked: what this box shares with it, and its copies here, go."""
    with locked_json(SHARES_FILE):
        shares = _read_shares()
        if any(s.get("peer") == peer for s in shares):
            _write_shares([s for s in shares if s.get("peer") != peer])
    if theirs(cs.load(), peer):
        cs.transact(lambda store: [_drop(store, c) for c in theirs(store, peer)])
    _pulled.pop(peer, None)
    _wanted.discard(peer)


fed_pairing.ON_UNPAIR.append(forget)


# --- who sees the copies here (this box's administrator) --------------------------------------------------
def shown(cal: dict[str, Any]) -> dict[str, Any]:
    """What the Calendar window says of a friend's calendar beside its name."""
    out = {k: cal.get(k) for k in ("box", "detail", "level", "away_since", "synced_at")}
    out["theirs"] = cal.get("theirs")
    return out


def incoming(store: dict[str, Any]) -> list[dict[str, Any]]:
    """Every friend's calendar here with its people (administrators): never its events."""
    names = cs.names()
    out = []
    for cal in theirs(store):
        row = {k: cal.get(k) for k in ("id", "name", "colour", "everyone", "ours")}
        row.update(shown(cal))
        row["members"] = [{"id": p, "name": names[p]} for p in cal.get("members") or [] if p in names]
        out.append(row)
    return out


def set_people(
    cal_id: str, members: list[str] | None, everyone: bool | None, ours: str | None, colour: str | None
) -> dict[str, Any]:
    known = {p["id"] for p in cs.people()}

    def change(store: dict[str, Any]) -> dict[str, Any]:
        cal = next((c for c in theirs(store) if c.get("id") == cal_id), None)
        if cal is None:
            raise CalendarError(404, "Calendar not found", "calendar_not_found")
        if members is not None:
            cal["members"] = [p for p in dict.fromkeys(members) if p in known]
        if everyone is not None:
            cal["everyone"] = bool(everyone)
        if ours is not None:
            if ours not in LEVELS:
                raise CalendarError(422, "To read, or to read and change.", "fedcal_bad")
            cal["ours"] = ours
        if colour is not None:
            if colour not in cs.COLOURS:
                raise CalendarError(422, f"A colour is one of {list(cs.COLOURS)}.", "calendar_bad_colour")
            cal["colour"] = colour
        cal["level"] = level_of(cal)
        return dict(cal)

    return cs.transact(change)


# --- a change made here to a friend's calendar -----------------------------------------------------------
def friend_calendar(store: dict[str, Any], cal_id: str) -> dict[str, Any] | None:
    cal = cs.calendar(store, cal_id) if cal_id else None
    return cal if cal is not None and cal.get("kind") == KIND else None


def friend_event(store: dict[str, Any], event_id: str) -> dict[str, Any] | None:
    """The copy of a friend's event, or None when the event is this box's own (or not there)."""
    ev = next((e for e in store.get("events", []) if e.get("id") == event_id), None)
    return ev if ev is not None and friend_calendar(store, str(ev.get("calendar") or "")) else None


def _writable(store: dict[str, Any], cal_id: str, who: Who) -> dict[str, Any]:
    cal = friend_calendar(store, cal_id)
    if cal is None or not cs.can_read(cal, who):
        raise CalendarError(404, "Calendar not found", "calendar_not_found")
    if not cs.can_change(cal, who):
        raise CalendarError(403, READ_ONLY.format(box=cal.get("box") or "The friend's box"), "calendar_look_only")
    return cal


def _ask(cal: dict[str, Any], args: dict[str, Any], person: str) -> dict[str, Any]:
    box = str(cal.get("box") or "The friend's box")
    try:
        said = peer_link.call(str(cal["peer"]), "cal.write", {"share": cal["share"], "person": person, **args})
    except LinkError as e:
        if e.key == "refused":
            raise CalendarError(403, NOT_ALLOWED.format(box=box), "fedcal_not_allowed") from e
        raise CalendarError(503, AWAY.format(box=box), "fedcal_away") from e
    said = said if isinstance(said, dict) else {}
    why = said.get("refused")
    if why == "changed":
        raise CalendarError(
            409, "This event was changed on the other box since. Close it and open it again.", "calendar_changed"
        )
    if why == "read_only":
        raise CalendarError(403, READ_ONLY.format(box=box), "calendar_look_only")
    if why == "gone":
        raise CalendarError(404, "Event not found", "calendar_not_found")
    if why == "full":
        raise CalendarError(409, f"{box} takes no more events from this box.", "fedcal_full")
    if why or not said.get("ok"):
        raise CalendarError(422, f"{box} did not take this change.", "fedcal_bad")
    return said


def _after(cal: dict[str, Any], said: dict[str, Any], names: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Reads the calendar again after a change; the copy of the event that was changed."""
    try:
        pull(str(cal["peer"]), names)
    except (LinkError, OSError, ValueError) as e:
        logger.info("[Federation] a friend's calendar was not read again after a change: %s", e)
    store = cs.load()
    return next(
        (e for e in store.get("events", []) if e.get("calendar") == cal["id"] and e.get("remote") == said.get("id")),
        None,
    )


def add_event(who: Who, cal_id: str, fields: dict[str, Any], person: str) -> dict[str, Any] | None:
    cal = _writable(cs.load(), cal_id, who)
    said = _ask(cal, {"do": "add", "fields": _sendable(fields)}, person)
    return _after(cal, said)


def change_event(
    who: Who, event_id: str, fields: dict[str, Any], scope: str, occ: str, version: str | None, person: str
) -> dict[str, Any] | None:
    store = cs.load()
    ev = friend_event(store, event_id)
    if ev is None:
        raise CalendarError(404, "Event not found", "calendar_not_found")
    cal = _writable(store, str(ev["calendar"]), who)
    if version is not None and version != cs.version_of(ev):
        raise CalendarError(
            409,
            "This event was changed somewhere else since you opened it. Close it and open it again.",
            "calendar_changed",
        )
    args = {"do": "change", "event": ev["remote"], "version": ev.get("rv"), "scope": scope, "occ": occ}
    said = _ask(cal, {**args, "fields": _sendable(fields)}, person)
    return _after(cal, said)


def delete_event(who: Who, event_id: str, scope: str, occ: str, person: str) -> str:
    store = cs.load()
    ev = friend_event(store, event_id)
    if ev is None:
        raise CalendarError(404, "Event not found", "calendar_not_found")
    cal = _writable(store, str(ev["calendar"]), who)
    args = {"do": "delete", "event": ev["remote"], "version": ev.get("rv"), "scope": scope, "occ": occ}
    said = _ask(cal, args, person)
    _after(cal, said)
    return str(said.get("deleted") or "all")


def _sendable(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in fields.items() if k in WRITABLE}


def _tag_matches(header: str, tag: str | None) -> bool:
    wanted = [t.strip().removeprefix("W/") for t in header.split(",") if t.strip()]
    return tag is not None and ("*" in wanted or tag in wanted)


def phone_change(who: Who, cal_id: str, name: str, method: str, body: bytes, heads: dict[str, str], zone: str) -> int:
    """A phone's PUT or DELETE of an event of a friend's calendar (CalDAV): sent to the friend's box
    with the If-Match / If-None-Match of the copy here checked first. The answer's HTTP status; the
    phone reads the event again afterwards (no ETag is given)."""
    from backend.services import caldav_view, caldav_write, ical_store_in

    store = cs.load()
    cal = friend_calendar(store, cal_id)
    here = next((("event", e) for e in store.get("events", []) if e.get("id") == name), None)
    if cal is None or not caldav_write.NAME_RE.match(name) or (here and here[1].get("calendar") != cal_id):
        return 403  # a phone moves nothing into or out of a friend's calendar
    tag = caldav_view.etag(here[1], "event", zone) if here else None
    if (heads.get("if-none-match") and _tag_matches(heads["if-none-match"], tag)) or (
        heads.get("if-match") and not _tag_matches(heads["if-match"], tag)
    ):
        return 412
    person = cs.names().get(who.uid, "")
    try:
        if method == "DELETE":
            if here is None:
                return 404
            delete_event(who, name, "all", "", person)
            return 204
        parsed = ical_store_in.read_object(body, here[1] if here else None)
        if parsed.kind != "event":
            return 403
        cal = _writable(store, cal_id, who)
        if here is None:
            said = _ask(cal, {"do": "add", "fields": _sendable(parsed.fields)}, person)
            _after(cal, said, {str(said.get("id") or ""): {"id": name, "uid": parsed.uid}})
            return 201
        args = {"do": "change", "event": here[1]["remote"], "version": here[1].get("rv"), "scope": "all", "occ": ""}
        _after(cal, _ask(cal, {**args, "fields": _sendable(parsed.fields)}, person))
        return 204
    except ical_store_in.NotKept:
        return 403
    except CalendarError as e:
        return {409: 412, 404: 404, 503: 503}.get(e.status, 403)


def status(store: dict[str, Any], who: Who) -> dict[str, Any]:
    """What Calendar's Settings shows of friends' boxes: whether it is on, the friends' boxes one may
    share with, the calendars one may share and their shares; for administrators the friends'
    calendars here and their people."""
    on = peer_link.friends_enabled()
    boxes = _friend_links() if on else {}
    friends = [{"id": p, "name": rec.get("name") or "", "sharing": _sharing_allowed(p)} for p, rec in boxes.items()]
    cals = [{k: c.get(k) for k in ("id", "kind", "name", "main", "family")} for c in shareable(store, who)]
    out: dict[str, Any] = {
        "on": on,
        "friends": friends,
        "shareable": cals,
        "shares": shares_for(store, who) if on else [],
    }
    if who.admin:
        out["incoming"] = incoming(store)
    return out
