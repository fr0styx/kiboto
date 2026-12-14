"""More kinds of Photos memories, beside On this day and trips (the Photos and PhotosPhone boards):

- a month with many photos at one place ("Garden in June", "2024 · 38 photos");
- a person's birthday ("Sam turns 9"), only for a person the household named and gave a birthday
  in People: never guessed from faces or dates;
- a themed set ("Winter walks", "Snow days", "Beach days", "Sunsets"), only from the labels Kib's
  index already gives photos (scene_tags_json): no photo is looked at again for it.

Everything is read from the index alone, as the person (photo_library.mine: only photos they may
open, in the folders their library shows), so no drive wakes and another person's private photo
never counts or shows. A memory's photos are read again from its key in the same way."""

from __future__ import annotations

import datetime
from collections.abc import Collection
from typing import Any

from backend.services import photo_faces, photo_index, photo_library

MIN_PLACE = 20  # photos at one place in one month before it is a memory
MAX_PLACES = 2
MIN_BIRTHDAY = 3  # photos of a person on their birthday
MAX_BIRTHDAYS = 3
MIN_THEME = 8  # photos of a theme in one year
RECENT_DAYS = 30  # a memory is of the past: its newest photo is at least this old

# theme -> (the index's label, the months it keeps: None for all; winter is read per hemisphere)
THEMES: dict[str, tuple[str, str]] = {
    "winter_walks": ("outdoor", "winter"),
    "snow_days": ("snow", ""),
    "beach_days": ("beach", ""),
    "sunsets": ("sunset", ""),
}
_WINTER_NORTH = (12, 1, 2)
_WINTER_SOUTH = (6, 7, 8)
_EXTRA = ", p.location_label, p.scene_tags_json, p.gps_lat, (p.thumb_webp IS NOT NULL) AS has_thumb"

Row = tuple[int, float, Any]  # file_id, time (camera clock read as UTC), the index row


def _rows(principal: Any) -> list[Row]:
    """The person's dated photos, newest first."""
    rows = photo_library.mine(principal, "p.taken_at IS NOT NULL", extra=_EXTRA)
    out = [(int(r["file_id"]), photo_library._time(r), r) for r in rows]
    out.sort(key=lambda x: (-x[1], x[2]["canonical_path"]))
    return out


def _date(ts: float) -> datetime.date:
    return datetime.datetime.fromtimestamp(ts, tz=datetime.UTC).date()


def _past(group: list[Row], today: datetime.date) -> bool:
    return bool(group) and _date(group[0][1]) <= today - datetime.timedelta(days=RECENT_DAYS)


def _card(kind: str, key: str, group: list[Row], year: int, **more: Any) -> dict[str, Any]:
    cover = next((fid for fid, _ts, r in group if r["has_thumb"]), None)
    return {"kind": kind, "key": key, "year": year, "count": len(group), "cover": cover, **more}


def _place(r: Any) -> str:
    return photo_library.place_parts(r["location_label"] or "")[0]


def _place_groups(rows: list[Row]) -> dict[tuple[str, str], list[Row]]:
    groups: dict[tuple[str, str], list[Row]] = {}
    for row in rows:
        name = _place(row[2])
        if name:
            groups.setdefault((_date(row[1]).isoformat()[:7], name), []).append(row)
    return groups


def places(rows: list[Row], today: datetime.date) -> list[dict[str, Any]]:
    """The months with the most photos at one place (at least MIN_PLACE), newest first."""
    kept = [(k, g) for k, g in _place_groups(rows).items() if len(g) >= MIN_PLACE and _past(g, today)]
    kept.sort(key=lambda kg: (-len(kg[1]), kg[0]))
    out = [
        _card("place", f"place:{month}:{name}", g, int(month[:4]), place=name, month=month)
        for (month, name), g in kept[:MAX_PLACES]
    ]
    return sorted(out, key=lambda c: c["month"], reverse=True)


def _tags(r: Any) -> list[str]:
    return photo_library.tags_of(r["scene_tags_json"])


def _theme_year(theme: str, row: Row) -> int | None:
    """The year a photo counts in for a theme, None when it is not of the theme."""
    tag, season = THEMES[theme]
    if tag not in _tags(row[2]):
        return None
    day = _date(row[1])
    if season != "winter":
        return day.year
    south = row[2]["gps_lat"] is not None and row[2]["gps_lat"] < 0
    if day.month not in (_WINTER_SOUTH if south else _WINTER_NORTH):
        return None
    return day.year + 1 if day.month == 12 else day.year  # December belongs to the winter of the new year


def _theme_groups(theme: str, rows: list[Row]) -> dict[int, list[Row]]:
    groups: dict[int, list[Row]] = {}
    for row in rows:
        year = _theme_year(theme, row)
        if year is not None:
            groups.setdefault(year, []).append(row)
    return groups


def themes(rows: list[Row], today: datetime.date) -> list[dict[str, Any]]:
    """One card per theme: its year with the most photos (at least MIN_THEME)."""
    out = []
    for theme in THEMES:
        kept = [(y, g) for y, g in _theme_groups(theme, rows).items() if len(g) >= MIN_THEME and _past(g, today)]
        if kept:
            year, group = max(kept, key=lambda yg: (len(yg[1]), yg[0]))
            out.append(_card("theme", f"theme:{theme}:{year}", group, year, theme=theme))
    return out


def _birthday_groups(
    person: dict[str, Any], ids: set[int], rows: list[Row], today: datetime.date
) -> dict[int, list[Row]]:
    md = person["birthday"][-5:]
    groups: dict[int, list[Row]] = {}
    for row in rows:
        day = _date(row[1])
        if row[0] in ids and day.isoformat()[5:] == md and day < today:
            groups.setdefault(day.year, []).append(row)
    return groups


def _age(birthday: str, year: int) -> int | None:
    return year - int(birthday[:4]) if len(birthday) == 10 and year >= int(birthday[:4]) else None


def _known(principal: Any, hidden_by_me: Collection[int]) -> list[dict[str, Any]]:
    """The named people with a birthday whom this person sees (photo_faces.people: in photos they
    may open), without those hidden for the household or by this person."""
    if not photo_faces.settings()["enabled"]:
        return []
    out = []
    for p in photo_faces.people(principal):
        if p.get("name") and p.get("birthday") and p["person_id"] not in hidden_by_me:
            out.append(p)
    return out


def birthdays(
    principal: Any, rows: list[Row], today: datetime.date, hidden_by_me: Collection[int] = ()
) -> list[dict[str, Any]]:
    """For each named person with a birthday: their latest birthday with at least MIN_BIRTHDAY photos."""
    out = []
    for p in _known(principal, hidden_by_me):
        ids = photo_faces.files_of(p["person_id"], principal)
        groups = _birthday_groups(p, ids, rows, today)
        years = [y for y, g in groups.items() if len(g) >= MIN_BIRTHDAY]
        if years:
            year = max(years)
            pid = p["person_id"]
            age = _age(p["birthday"], year)
            out.append(_card("birthday", f"birthday:{pid}:{year}", groups[year], year, name=p["name"], age=age))
    out.sort(key=lambda c: (-c["year"], c["name"].lower()))
    return out[:MAX_BIRTHDAYS]


def _with_edges(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    edges = photo_index.edges([c["cover"] for c in cards if c["cover"] is not None])
    for c in cards:
        c["edge"] = edges.get(c["cover"], 0) if c["cover"] is not None else 0
    return cards


def memories(principal: Any, today: datetime.date, hidden_by_me: Collection[int] = ()) -> list[dict[str, Any]]:
    """The person's place, birthday and theme memories, in the boards' order."""
    rows = _rows(principal)
    found = places(rows, today) + birthdays(principal, rows, today, hidden_by_me) + themes(rows, today)
    return _with_edges(found)


def _members(principal: Any, key: str, today: datetime.date, hidden_by_me: Collection[int]) -> list[Row]:
    """The photos of the memory `key`, read again as the person; ValueError for a key that is no memory."""
    kind, _, rest = key.partition(":")
    head, _, tail = rest.partition(":")
    rows = _rows(principal)
    if kind == "place" and len(head) == 7 and tail:
        return _place_groups(rows).get((head, tail), [])
    if kind == "theme" and head in THEMES and tail.isdigit():
        return _theme_groups(head, rows).get(int(tail), [])
    if kind == "birthday" and head.isdigit() and tail.isdigit():
        person = next((p for p in _known(principal, hidden_by_me) if p["person_id"] == int(head)), None)
        if person is None:
            return []
        ids = photo_faces.files_of(person["person_id"], principal)
        return _birthday_groups(person, ids, rows, today).get(int(tail), [])
    raise ValueError("a memory is place:YYYY-MM:<place>, birthday:<person>:<year> or theme:<theme>:<year>")


def photos(
    principal: Any,
    key: str,
    today: datetime.date,
    offset: int = 0,
    limit: int = 200,
    hidden_by_me: Collection[int] = (),
) -> dict[str, Any]:
    """A page of a memory's photos by day, newest first (only photos the person may open)."""
    group = _members(principal, key, today, hidden_by_me)
    lights: list[photo_library.Light] = [(fid, str(r["canonical_path"]), ts) for fid, ts, r in group]
    return {"key": key, **photo_library.page(lights, principal, offset, limit)}
