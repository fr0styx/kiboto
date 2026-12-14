"""Each person's own colour and order of their calendars on phones (ADR 0026, a phone's PROPPATCH).

A phone's calendar app recolours or moves a calendar with PROPPATCH of Apple's `calendar-color`
and `calendar-order` (iOS, macOS and DAVx5 read both). Both are the person's own: they are kept in
the store under "looks", by person and then calendar, never on the calendar itself, so one person's
choice on Family or another shared calendar changes nobody else's view of it.

    look(store, uid, cal_id)              the person's colour and order of one calendar ({}: none)
    colour(store, uid, cal)               the colour a phone gets: their own, else the calendar's
    order(store, uid, cal_id, default)    the order a phone gets: their own, else Kiboto's
    checked_colour(text) / checked_order(text)   a phone's value as Kiboto keeps it, or None
    keep(store, who, cal_id, changes)     saves a PROPPATCH's changes (a None value takes one away)
    forget_colour(store, uid, cal_id)     the person recoloured their own calendar in Kiboto

Kiboto's Calendar window has a colour per calendar from its seven, not a colour per person: on the
person's own calendars that is theirs alone, so a phone's colour there also picks the nearest of
the seven for the window (and recolouring it in the window again gives the phone the window's). On
a shared calendar the window keeps the colour its administrator chose. The window has no order of
its own: an order is for phones only.
"""

from __future__ import annotations

import re
from typing import Any

from backend.services import caldav_view
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who

KEY = "looks"
COLOUR_RE = re.compile(r"^#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?$")
ORDER_RE = re.compile(r"^-?\d{1,9}$")


def _mine(store: dict[str, Any], uid: str) -> dict[str, Any]:
    looks = store.get(KEY)
    mine = looks.get(uid) if isinstance(looks, dict) else None
    return mine if isinstance(mine, dict) else {}


def look(store: dict[str, Any], uid: str, cal_id: str) -> dict[str, Any]:
    found = _mine(store, uid).get(cal_id)
    return found if isinstance(found, dict) else {}


def colour(store: dict[str, Any], uid: str, cal: dict[str, Any]) -> str:
    own = look(store, uid, str(cal.get("id") or "")).get("colour")
    return str(own) if isinstance(own, str) and COLOUR_RE.match(own) else caldav_view.colour(cal)


def order(store: dict[str, Any], uid: str, cal_id: str, default: int) -> int:
    own = look(store, uid, cal_id).get("order")
    return own if isinstance(own, int) and not isinstance(own, bool) else default


def checked_colour(text: str) -> str | None:
    """#RRGGBB or #RRGGBBAA (what phones send) as #RRGGBBAA in capitals; None for anything else."""
    found = COLOUR_RE.match(text.strip())
    if not found:
        return None
    return "#" + (found.group(1) + (found.group(2) or "FF")).upper()


def checked_order(text: str) -> int | None:
    value = text.strip()
    return int(value) if ORDER_RE.match(value) else None


def nearest(hex_colour: str) -> str:
    """The one of Kiboto's seven calendar colours closest to a phone's colour."""

    def rgb(value: str) -> tuple[int, int, int]:
        return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)

    want = rgb(hex_colour)
    return min(
        cs.COLOURS,
        key=lambda name: sum((a - b) ** 2 for a, b in zip(rgb(caldav_view.COLOURS[name]), want, strict=True)),
    )


def keep(store: dict[str, Any], who: Who, cal_id: str, changes: list[tuple[str, Any]]) -> bool:
    """Saves ("colour" | "order", value or None) for the person, if they may still change the
    calendar (checked again here, inside the store's lock); False when they may not."""
    cal = cs.calendar(store, cal_id)
    if not cal or not cs.can_change(cal, who):
        return False
    looks = store.setdefault(KEY, {})
    mine = looks.setdefault(who.uid, {})
    for gone in [c for c in mine if not cs.calendar(store, c)]:  # calendars deleted since
        del mine[gone]
    entry = dict(mine.get(cal_id) or {})
    for field, value in changes:
        if value is None:
            entry.pop(field, None)
        else:
            entry[field] = value
    new_colour = next((v for f, v in changes if f == "colour" and v), None)
    if new_colour and cal.get("kind") == "personal" and cal.get("owner") == who.uid:
        cal["colour"] = nearest(new_colour)  # the window's colour of their own calendar follows
    if entry:
        mine[cal_id] = entry
    else:
        mine.pop(cal_id, None)
    if not mine:
        looks.pop(who.uid, None)
    return True


def forget_colour(store: dict[str, Any], uid: str, cal_id: str) -> None:
    """The person chose another colour for their own calendar in Kiboto: their phones follow it."""
    mine = _mine(store, uid)
    entry = mine.get(cal_id)
    if isinstance(entry, dict) and entry.pop("colour", None) is not None and not entry:
        mine.pop(cal_id, None)
