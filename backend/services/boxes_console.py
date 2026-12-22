"""Several Kiboto boxes from one place (ADR 0030), batch M2: the console's side, read-only.

This box asks each linked box of the household's own what it can do (`manage.caps`, at most hourly)
and, when that box lets this one watch it, its overview and what needs a look (`manage.overview`,
`manage.alerts`). The answers are kept in `data/boxes/cache.json` (this machine's alone, out of
settings backups; no secrets: the other box sends none), so a box that does not answer is still
shown as it was last seen, greyed, with the time. Nothing here asks the other box to change
anything, and nothing is ever queued for later.

A background look runs every 5 minutes while Manage several boxes is on here (scheduler); the Boxes
window asks again when a box's answer is older than 30 seconds. A watched box that has not answered
for 30 minutes is told to this box's administrators once (and once when it is back); what needs a
look on a watched box goes into this box's bell (the event log), not through this box's own channels:
the other box sends its own messages, so nobody gets them twice.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json
from backend.services import boxes_watch, peer_link

CACHE_FILE = os.path.join(DATA_DIR, "boxes", "cache.json")  # this machine's alone: never in a settings backup
POLL_SECS = 300.0
FRESH_SECS = 30.0
CAPS_SECS = 3600.0
AWAY_SECS = 1800.0
KEEP_SECS = 7 * 86400.0  # what a box showed before it stopped letting this one watch it: kept this long
LIST_MAX = 64
TEXT_MAX = 200
DEPTH_MAX = 5
# a refusal's reason as the other box named it -> the card's state
_THEIR_STATES = {
    "unknown_op": "old",
    "not_allowed": "not_watched",
    "off": "off",
    "not_household": "off",
    "busy": "busy",
}
# why this box could not ask -> the card's state ("away" is the one the away alert counts)
_OUR_STATES = {"unreachable": "away", "off": "off", "old": "old", "clock": "clock", "busy": "busy", "epoch": "away"}
OVERVIEW_KEYS = (
    "manage_v",
    "name",
    "version",
    "edition",
    "uptime",
    "now",
    "storage",
    "pools",
    "drives",
    "apps",
    "machines",
    "kiboto_update",
    "backups",
    "ha_role",
    "addresses",
    "unread",
    "at",
)
CAPS_KEYS = ("manage_v", "ops", "name", "edition", "kiboto_version", "features", "given", "wake")
# what the other box said that a person there can change at any moment (give watch, turn its switch on):
# never kept as fresh, so the box's page shows the change at once instead of up to FRESH_SECS later
_ASK_AGAIN = ("not_watched", "off")
HOLD_SECS = 1800.0  # after an update or a restart asked from here, no away alert for this long (M5)
HELD_OPS = {
    "manage.update.apply": "updating",
    "manage.power.restart": "restarting",
    "manage.power.shutdown": "shut_down",
}

_file_lock = threading.Lock()
_look_locks: dict[str, threading.Lock] = {}
_look_locks_lock = threading.Lock()


# --- the kept answers -----------------------------------------------------------------------------------
def _sub(d: dict[str, Any], key: str) -> dict[str, Any]:
    """d[key] when it is a dict, else an empty one (a reading or an answer in another shape)."""
    v = d.get(key)
    return v if isinstance(v, dict) else {}


def _load() -> dict[str, dict[str, Any]]:
    data = read_json(CACHE_FILE, {})
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _put(peer: str, entry: dict[str, Any] | None) -> None:
    """Keeps one box's entry (None drops it); other boxes' entries, written meanwhile, stay."""
    with _file_lock:
        data = _load()
        if entry is None:
            if data.pop(peer, None) is None:
                return
        else:
            data[peer] = entry
        os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
        atomic_write_json(CACHE_FILE, data)


def _tidy(value: Any, depth: int = 0) -> Any:
    """What another box sent, bounded before it is kept or shown: plain values only, short texts,
    short lists, shallow."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return value[:TEXT_MAX]
    if depth >= DEPTH_MAX:
        return None
    if isinstance(value, list):
        return [_tidy(v, depth + 1) for v in value[:LIST_MAX]]
    if isinstance(value, dict):
        return {str(k)[:40]: _tidy(v, depth + 1) for k, v in list(value.items())[:LIST_MAX]}
    return None


def _only(said: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: _tidy(said[k]) for k in keys if k in said} if isinstance(said, dict) else {}


def _lock_for(peer: str) -> threading.Lock:
    with _look_locks_lock:
        return _look_locks.setdefault(peer, threading.Lock())


def _state_of(e: peer_link.LinkError) -> str:
    if e.key == "refused":
        # an older box says it does not know the request and names no reason
        return _THEIR_STATES.get(e.theirs, "refused") if e.theirs else "old"
    return _OUR_STATES.get(e.key, "refused")


# --- telling the administrators -------------------------------------------------------------------------
def _notify(kind: str, name: str, level: str, title: str, message: str, deliver: bool, key: str, **params: Any) -> None:
    from backend.services import notifications

    try:
        notifications.send_notification(
            title,
            message,
            level=level,
            event_type="health",
            dedup_key=key,
            text={"title_key": f"ev.{kind}.title", "msg_key": f"ev.{kind}.msg", "params": {"box": name, **params}},
            deliver=deliver,
            url="/#/boxes",
        )
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error):
        logger.warning("[Boxes] could not tell about %s", name, exc_info=True)


def _tell_alerts(peer: str, name: str, entry: dict[str, Any]) -> None:
    """What needs a look on that box and was not told yet: one entry in this box's bell (the event
    log), never sent through this box's channels. An item that goes and comes back is told again."""
    items = [i for i in (entry.get("alerts") or {}).get("items") or [] if isinstance(i, dict)]
    looks = {
        str(i.get("id") or ""): str(i.get("level") or "") for i in items if i.get("level") in ("warning", "critical")
    }
    told = set(entry.get("told") or [])
    new = sorted(i for i in looks if i and i not in told)
    entry["told"] = sorted(looks)
    if not new:
        return
    level = "critical" if any(looks[i] == "critical" for i in new) else "warning"
    key = "boxes:" + peer + ":" + hashlib.sha256("|".join(new).encode()).hexdigest()[:16]
    _notify(
        "boxes_alert",
        name,
        level,
        f"{name} needs a look",
        f"Open Boxes to see what needs a look on {name}.",
        False,
        key,
        count=len(new),
    )


def held_for(entry: dict[str, Any], now: float) -> str:
    """Why that box is expected to be away (an update, restart or shut down asked from here), or "". A
    shut down holds until it answers again; an update or restart for HOLD_SECS."""
    hold = entry.get("held")
    if not isinstance(hold, dict) or hold.get("why") not in HELD_OPS.values():
        return ""
    until = hold.get("until")
    return str(hold["why"]) if until is None or now < float(until) else ""


def hold_away(peer: str, op: str, now: float | None = None) -> None:
    """An update, restart or shut down was asked of that box from here: it is expected to go away, so no
    away alert while it does (ADR 0030, decision 6)."""
    why = HELD_OPS.get(op)
    if not why:
        return
    now = time.time() if now is None else now
    with _lock_for(peer):
        entry = dict(_load().get(peer) or {})
        entry["held"] = {"why": why, "at": now, "until": None if why == "shut_down" else now + HOLD_SECS}
        _put(peer, entry)


def kept_caps(peer: str) -> dict[str, Any]:
    """What that box said it can do when it last answered (kept here; nothing is asked)."""
    return _sub(_load().get(peer) or {}, "caps")


def _away(peer: str, name: str, entry: dict[str, Any], now: float) -> None:
    """A watched box that has not answered for AWAY_SECS: told once (to the channels too: only this
    box knows it). Not while it is away because of an update, restart or shut down asked from here."""
    if held_for(entry, now):  # the 30 minutes start when the hold ends
        entry["away_since"] = now
        return
    since = float(entry.get("away_since") or now)
    entry["away_since"] = since
    if entry.get("away_told") or now - since < AWAY_SECS:
        return
    entry["away_told"] = True
    minutes = int((now - since) // 60)
    _notify(
        "boxes_away",
        name,
        "warning",
        f"{name} does not answer",
        f"Kiboto has not reached {name} for {minutes} minutes. It may be off, asleep or without a network.",
        True,
        f"boxes:away:{peer}",
        minutes=minutes,
    )


def _unhold(entry: dict[str, Any], now: float) -> None:
    """A hold ends when the box answers again after it went away, or still answers 10 minutes after
    it was asked (it never went: the next real absence is told as usual)."""
    hold = entry.get("held")
    if not isinstance(hold, dict):
        return
    at = float(hold.get("at") or 0)
    if float(entry.get("away_since") or 0) >= at or now - at > 600:
        entry.pop("held", None)


def _back(peer: str, name: str, entry: dict[str, Any], now: float | None = None) -> None:
    _unhold(entry, time.time() if now is None else now)
    told = entry.get("away_told")
    entry.update(away_since=None, away_told=False)
    if told:
        _notify(
            "boxes_back", name, "info", f"{name} answers again", f"{name} answers again.", True, f"boxes:back:{peer}"
        )


# --- looking ----------------------------------------------------------------------------------------------
def _ask(peer: str, entry: dict[str, Any], now: float, fresh_caps: bool = False) -> str:
    """Asks that box what it can do (hourly, and again until it answers as watched) and, when it lets
    this one watch it, its overview and alerts. The card's state; LinkError when it could not ask."""
    caps = _sub(entry, "caps")
    if fresh_caps or not caps or entry.get("state") != "ok" or now - float(entry.get("caps_at") or 0) >= CAPS_SECS:
        caps = _only(peer_link.call(peer, "manage.caps"), CAPS_KEYS)
        entry.update(caps=caps, caps_at=now)
    given = _sub(caps, "given")
    if not given.get("watch"):
        return "not_watched"
    overview = _only(peer_link.call(peer, "manage.overview"), OVERVIEW_KEYS)
    alerts = _only(peer_link.call(peer, "manage.alerts"), ("ok", "items", "unchecked", "at"))
    entry.update(overview=overview, alerts=alerts, at=now)
    return "ok"


def look(peer: str, now: float | None = None, force: bool = False, fresh_caps: bool = False) -> dict[str, Any] | None:
    """That box's entry, asked again when it is older than FRESH_SECS (or `force`, or when that box said
    it does not let this one watch it or has Manage several boxes off: _ASK_AGAIN); `fresh_caps` asks
    what it can do again too (after an update). None for a box that is not a linked box of the
    household's own, or while Manage several boxes is off here."""
    rec = peer_link.link(peer)
    if rec is None or not peer_link.household(rec) or not peer_link.boxes_enabled():
        return None
    with _lock_for(peer):
        now = time.time() if now is None else now
        entry = dict(_load().get(peer) or {})
        checked = entry.get("checked_at")
        fresh = isinstance(checked, (int, float)) and now - checked < FRESH_SECS
        if not force and fresh and entry.get("state") not in _ASK_AGAIN:
            return entry
        name = str(rec.get("name") or "Kiboto")[:80]
        try:
            state = _ask(peer, entry, now, fresh_caps)
            entry.update(state=state, reason="")
            _back(peer, name, entry, now)
            if state == "ok":
                _tell_alerts(peer, name, entry)
        except peer_link.LinkError as e:
            state = _state_of(e)
            entry.update(state=state, reason=e.theirs or e.key)
            if state == "away" and entry.get("overview"):
                _away(peer, name, entry, now)
        if state in ("not_watched", "off") and float(entry.get("at") or 0) < now - KEEP_SECS:
            for k in ("overview", "alerts", "told"):
                entry.pop(k, None)
        if state == "not_watched":
            entry.pop("told", None)
        entry["checked_at"] = now
        _put(peer, entry)
        return entry


def poll_all(now: float | None = None) -> int:
    """The background look (scheduler, every POLL_SECS): every linked box of the household's own;
    entries of boxes no longer linked are dropped. How many were asked."""
    if not peer_link.boxes_enabled():
        return 0
    now = time.time() if now is None else now
    linked = peer_link.household_links()
    for gone in set(_load()) - set(linked):
        _put(gone, None)
    for peer in linked:
        try:
            look(peer, now, force=True)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            logger.warning("[Boxes] the look at %s failed", peer, exc_info=True)
    return len(linked)


# --- what the Boxes window shows --------------------------------------------------------------------------
def _card(peer: str, rec: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    pub = str(rec.get("box_pub") or "")
    held = peer_link.box_grants(rec)
    caps = _sub(entry, "caps")
    there = _sub(caps, "given")
    return {
        "id": peer,
        "name": str(rec.get("name") or "Kiboto")[:80],
        "fingerprint": peer_link.fingerprint(pub) if pub else "",
        "origin": str(rec.get("origin") or ""),
        "state": str(entry.get("state") or "new"),
        "reason": str(entry.get("reason") or ""),
        "checked_at": entry.get("checked_at"),
        "at": entry.get("at"),
        "away_since": entry.get("away_since"),
        "here": {"watch": held["watch"], "manage": held["manage"], "paused": held["paused"]},
        "there": {k: bool(there.get(k)) for k in ("watch", "manage", "paused")},
        "version": str(caps.get("kiboto_version") or ""),
        "edition": str(caps.get("edition") or ""),
        "features": _sub(caps, "features"),
        "ops": [o for o in caps.get("ops") or [] if isinstance(o, str)],  # what that box can do (M3)
        "held": held_for(entry, time.time()),  # away because of an update, restart or shut down asked here (M5)
        "wakeable": _wakeable(caps),  # it said how to wake it (M5); the address itself stays here
        "overview": entry.get("overview"),
        "alerts": entry.get("alerts"),
    }


def _wakeable(caps: dict[str, Any]) -> bool:
    from backend.services import boxes_wake

    return boxes_wake.what_wakes(caps) is not None


def this_box() -> dict[str, Any]:
    """This box's own card, read here as another box would be shown it."""
    try:
        my_id = peer_link.my_id()
    except peer_link.LinkError:
        my_id = ""
    return {"id": my_id, "overview": boxes_watch.overview(), "alerts": boxes_watch.alerts(), "state": "ok"}


def listing() -> dict[str, Any]:
    """This box first, then each linked box of the household's own as last seen (no box is asked)."""
    if not peer_link.boxes_enabled():
        return {"enabled": False, "this": None, "boxes": []}
    kept = _load()
    cards = [_card(p, rec, kept.get(p) or {}) for p, rec in peer_link.household_links().items()]
    cards.sort(key=lambda c: (c["name"].lower(), c["id"]))
    return {"enabled": True, "this": this_box(), "boxes": cards, "away_after": AWAY_SECS}


def detail(peer: str) -> dict[str, Any] | None:
    """One box, asked again when its answer is older than FRESH_SECS. None when it is not listed."""
    entry = look(peer)
    rec = peer_link.link(peer)
    if entry is None or rec is None:
        return None
    return _card(peer, rec, entry)
