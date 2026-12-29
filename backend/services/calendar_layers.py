"""Read-only cross-app overlay layers for Calendar (birthdays from Contacts, expiries from Papers).

Architecture invariants:
- Pure system-disk SQLite reads ONLY (`contacts.db` and `papers.db` in `DATA_DIR`), opened
  read-only and skipped cleanly if the DB file does not exist yet — never wakes sleeping HDDs or
  stats pool/share paths.
- Strictly enforces each source app's role & scope ACLs: guests get nothing; personal contacts and
  personal papers are visible only to their owner (admins cannot read another person's private rows);
  household contacts and household papers are visible to all signed-in household members.
"""

from __future__ import annotations

import calendar
import datetime as dt
import os
import sqlite3
from typing import Any

from backend.ignored_errors import ignored
from backend.services import calendar_store as cs
from backend.services import contacts_app, contacts_store, papers_store, vcard
from backend.services.calendar_store import Who
from backend.sqlite_conn import connect


def _display_name(card: vcard.Card, fallback: str) -> str:
    fn = card.name.strip()
    if fn:
        return fn
    n_props = card.props_named("N")
    if n_props:
        parts = contacts_app._split_structured(n_props[0].value)
        last = parts[0].strip() if len(parts) > 0 else ""
        first = parts[1].strip() if len(parts) > 1 else ""
        joined = f"{first} {last}".strip()
        if joined:
            return joined
    return fallback


def _parse_bday_parts(bday: str) -> tuple[int | None, int, int] | None:
    if not bday:
        return None
    try:
        if bday.startswith("--") and len(bday) == 7:
            return None, int(bday[2:4]), int(bday[5:7])
        if len(bday) == 10 and bday[4] == "-" and bday[7] == "-":
            return int(bday[0:4]), int(bday[5:7]), int(bday[8:10])
    except ValueError:
        return None
    return None


def _project_month_day(year: int, month: int, day: int) -> dt.date | None:
    if month == 2 and day == 29 and not calendar.isleap(year):
        day = 28
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def birthdays_in_range(who: Who, lo: dt.date, hi: dt.date) -> list[dict[str, Any]]:
    """Projects birthdays from visible personal and household contacts onto `[lo, hi)`."""
    if not who.uid or who.kind == "guest" or hi <= lo:
        return []
    db_path = contacts_store.DB_PATH
    if not os.path.isfile(db_path):
        return []
    p_key = contacts_store.key_of(who, contacts_store.MINE)
    h_key = contacts_store.key_of(who, contacts_store.HOUSEHOLD)
    if not p_key or not h_key:
        return []
    conn: sqlite3.Connection | None = None
    try:
        db = connect("contacts", db_path, readonly=True)
        conn = db
        rows = db.execute(
            "SELECT book, name, uid, text FROM cards WHERE book IN (?, ?) ORDER BY book, name",
            (p_key, h_key),
        ).fetchall()
    except (sqlite3.Error, OSError):
        ignored("calendar_layers.birthdays.read")
        return []
    finally:
        if conn is not None:
            conn.close()

    out: list[dict[str, Any]] = []
    years = range(lo.year, hi.year + 1)
    for row in rows:
        raw_text = str(row["text"] or "")
        if "BDAY" not in raw_text.upper():
            continue
        try:
            card = vcard.parse(raw_text)
        except vcard.VCardError:
            ignored("calendar_layers.birthdays.parse")
            continue
        bday_props = card.props_named("BDAY")
        if not bday_props:
            continue
        norm = contacts_app._normalize_bday(bday_props[0].value)
        parts = _parse_bday_parts(norm)
        if not parts:
            continue
        birth_year, month, day = parts
        card_name = str(row["name"] or "")
        display = _display_name(card, card_name)
        book = contacts_store.MINE if str(row["book"]) == p_key else contacts_store.HOUSEHOLD
        contact_id = str(row["uid"] or card_name)
        for year in years:
            occ = _project_month_day(year, month, day)
            if occ is None or not (lo <= occ < hi):
                continue
            age = (year - birth_year) if (birth_year is not None and year >= birth_year) else None
            occ_iso = occ.isoformat()
            out.append(
                {
                    "id": f"bday:{book}:{card_name}:{occ_iso}",
                    "contact_id": contact_id,
                    "book": book,
                    "card_name": card_name,
                    "name": display,
                    "date": occ_iso,
                    "age": age,
                }
            )
    out.sort(key=lambda item: (item["date"], item["name"].casefold(), item["id"]))
    return out


def paper_expiries_in_range(who: Who, lo: dt.date, hi: dt.date) -> list[dict[str, Any]]:
    """Returns visible personal and household papers whose `expiry_date` falls in `[lo, hi)`."""
    if not who.uid or who.kind == "guest" or hi <= lo:
        return []
    db_path = papers_store.DB_PATH
    if not os.path.isfile(db_path):
        return []
    conn: sqlite3.Connection | None = None
    try:
        db = connect("papers", db_path, readonly=True)
        conn = db
        rows = db.execute(
            """SELECT p.id, p.title, p.sender, p.category, p.expiry_date
               FROM papers p
               WHERE ((p.scope = 'personal' AND p.owner_id = ?) OR p.scope = 'household')
                 AND p.expiry_date >= ? AND p.expiry_date < ?
               ORDER BY p.expiry_date ASC, p.title ASC, p.id ASC""",
            (who.uid, lo.isoformat(), hi.isoformat()),
        ).fetchall()
    except (sqlite3.Error, OSError):
        ignored("calendar_layers.papers.read")
        return []
    finally:
        if conn is not None:
            conn.close()

    out: list[dict[str, Any]] = []
    for row in rows:
        exp = str(row["expiry_date"] or "")
        if not cs.DAY_RE.match(exp):
            continue
        paper_id = str(row["id"])
        out.append(
            {
                "id": f"paper:{paper_id}",
                "paper_id": paper_id,
                "title": str(row["title"] or ""),
                "sender": str(row["sender"] or ""),
                "category": str(row["category"] or ""),
                "date": exp,
            }
        )
    return out
