"""Calendar cross-app overlay layers (birthdays from Contacts, expiries from Papers),
per-user layer_colours prefs validation, and PATCH /api/calendar/feeds/{feed_id}."""

from __future__ import annotations

import datetime as dt
import os
import secrets
import sqlite3
import time

import pytest

from backend.services import calendar_layers, contacts_app, contacts_store, papers_store
from backend.services import calendar_store as cs
from backend.services.calendar_store import Who
from backend.users_db import create_user


def _person(client, role: str = "share_user", name: str = ""):
    name = name or f"clay{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _who(user, kind: str = "adult", admin: bool = False) -> Who:
    return Who(uid=str(user["id"]), kind=kind, admin=admin)


def _insert_contact(who: Who, book: str, *, fn: str = "", first: str = "", last: str = "", bday: str = ""):
    uid, text = contacts_app.build_vcard_text(
        {
            "fn": fn,
            "first_name": first,
            "last_name": last,
            "birthday": bday,
        }
    )
    return contacts_store.put(who, book, f"{uid}.vcf", text.encode("utf-8"))


def _insert_paper(
    *,
    owner_id: str,
    scope: str,
    title: str,
    expiry_date: str,
    sender: str = "Town Hall",
    category: str = "Identity",
) -> str:
    papers_store._ensure_schema()
    paper_id = f"p-{secrets.token_hex(4)}"
    now = time.time()
    with papers_store._db(write=True) as conn:
        conn.execute(
            """INSERT INTO papers (
                id, owner_id, scope, status, title, original_filename, stored_path,
                display_path, mime_type, size_bytes, page_count, sender, doc_date,
                amount, currency, category, expiry_date, tags, ocr_text, confidence,
                suggested_path, notes, sha256, asn, custom_fields, created_at, updated_at
            ) VALUES (?, ?, ?, 'filed', ?, 'doc.pdf', '/tmp/doc.pdf',
                'Papers/doc.pdf', 'application/pdf', 1024, 1, ?, '2026-01-01',
                NULL, '', ?, ?, '[]', '', 0.9, '', '', '', NULL, '{}', ?, ?)""",
            (paper_id, owner_id, scope, title, sender, category, expiry_date, now, now),
        )
    return paper_id


@pytest.fixture(autouse=True)
def _isolated_dbs(monkeypatch, tmp_path):
    monkeypatch.setattr(contacts_store, "DB_PATH", str(tmp_path / "contacts.db"))
    monkeypatch.setattr(papers_store, "DB_PATH", str(tmp_path / "papers.db"))
    contacts_store._SCHEMA_READY.clear()
    papers_store._SCHEMA_READY.clear()


def test_absent_dbs_and_guests_return_empty_without_creating_files(tmp_path):
    who = Who(uid="u1", kind="adult")
    lo, hi = dt.date(2026, 12, 1), dt.date(2026, 12, 31)
    assert calendar_layers.birthdays_in_range(who, lo, hi) == []
    assert calendar_layers.paper_expiries_in_range(who, lo, hi) == []
    assert not os.path.exists(contacts_store.DB_PATH)
    assert not os.path.exists(papers_store.DB_PATH)

    guest = Who(uid="g1", kind="guest")
    assert calendar_layers.birthdays_in_range(guest, lo, hi) == []
    assert calendar_layers.paper_expiries_in_range(guest, lo, hi) == []
    assert calendar_layers.birthdays_in_range(Who(uid="", kind="adult"), lo, hi) == []
    assert calendar_layers.birthdays_in_range(who, hi, lo) == []
    assert calendar_layers.paper_expiries_in_range(who, hi, lo) == []


def test_corrupt_or_empty_sqlite_handled_gracefully(tmp_path):
    # Create empty sqlite files without tables
    sqlite3.connect(contacts_store.DB_PATH).close()
    sqlite3.connect(papers_store.DB_PATH).close()
    who = Who(uid="u1", kind="adult")
    lo, hi = dt.date(2026, 12, 1), dt.date(2026, 12, 31)
    assert calendar_layers.birthdays_in_range(who, lo, hi) == []
    assert calendar_layers.paper_expiries_in_range(who, lo, hi) == []


def test_birthdays_acl_leap_day_age_and_year_wrap(client):
    alice, h_alice = _person(client, "share_user", "alice_ly")
    bob, h_bob = _person(client, "share_user", "bob_ly")
    kid, h_kid = _person(client, "kid", "kid_ly")
    admin, h_admin = _person(client, "admin", "adm_ly")

    w_alice = _who(alice)
    w_bob = _who(bob)

    # Personal birthday (YYYY-MM-DD with age) for Alice
    _insert_contact(w_alice, contacts_store.MINE, fn="Alice Private", bday="1990-12-10")
    # Household birthday (yearless --MM-DD, age is None)
    _insert_contact(w_alice, contacts_store.HOUSEHOLD, fn="Grandma", bday="--12-12")
    # Leap-day birthday in Household
    _insert_contact(w_alice, contacts_store.HOUSEHOLD, first="Leap", last="Friend", bday="2000-02-29")
    # Year-wrap birthday on Jan 2
    _insert_contact(w_alice, contacts_store.HOUSEHOLD, fn="New Year Pal", bday="1995-01-02")
    # Contact with no birthday (skipped)
    _insert_contact(w_alice, contacts_store.MINE, fn="No Bday", bday="")
    # Bob's private birthday (must not leak to Alice or Admin)
    _insert_contact(w_bob, contacts_store.MINE, fn="Bob Secret", bday="1988-12-11")

    # Inject a raw malformed vCard and a fallback-name vCard directly to test parser resilience
    with contacts_store._db(write=True) as conn:
        conn.execute(
            "INSERT INTO cards (book, name, uid, text, etag, made_by, size, changed) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"p:{alice['id']}", "bad.vcf", "bad-uid", "NOT A VCARD BDAY:1999-12-09", '"e"', alice["id"], 20, 1.0),
        )
        conn.execute(
            "INSERT INTO cards (book, name, uid, text, etag, made_by, size, changed) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"p:{alice['id']}",
                "n_only.vcf",
                "n-uid",
                "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:n-uid\r\nN:Solo;Sam;;;\r\nBDAY:2030-12-08\r\nEND:VCARD\r\n",
                '"e2"',
                alice["id"],
                80,
                1.0,
            ),
        )

    # Alice sees her own personal + household, never Bob's
    ov_alice = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_alice).json()
    bdays = ov_alice["layers"]["birthdays"]
    assert [(b["name"], b["date"], b["age"]) for b in bdays] == [
        ("Sam Solo", "2026-12-08", None),  # future birth year -> age None
        ("Alice Private", "2026-12-10", 36),
        ("Grandma", "2026-12-12", None),
    ]

    # Bob sees his own + household, never Alice's
    ov_bob = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_bob).json()
    assert [b["name"] for b in ov_bob["layers"]["birthdays"]] == ["Bob Secret", "Grandma"]

    # Admin sees household only, never Alice's or Bob's private contacts
    ov_admin = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_admin).json()
    assert [b["name"] for b in ov_admin["layers"]["birthdays"]] == ["Grandma"]

    # Kid sees household
    ov_kid = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_kid).json()
    assert [b["name"] for b in ov_kid["layers"]["birthdays"]] == ["Grandma"]

    # Leap day: non-leap year 2025 -> Feb 28; leap year 2028 -> Feb 29
    non_leap = calendar_layers.birthdays_in_range(w_alice, dt.date(2025, 2, 27), dt.date(2025, 3, 2))
    assert [(b["name"], b["date"], b["age"]) for b in non_leap] == [("Leap Friend", "2025-02-28", 25)]

    leap = calendar_layers.birthdays_in_range(w_alice, dt.date(2028, 2, 27), dt.date(2028, 3, 2))
    assert [(b["name"], b["date"], b["age"]) for b in leap] == [("Leap Friend", "2028-02-29", 28)]

    # Year boundary wrap: Dec 20 2026 .. Jan 5 2027 includes Jan 2 2027
    wrap = calendar_layers.birthdays_in_range(w_alice, dt.date(2026, 12, 20), dt.date(2027, 1, 5))
    assert [(b["name"], b["date"], b["age"]) for b in wrap] == [("New Year Pal", "2027-01-02", 32)]


def test_paper_expiries_acl_and_window_filtering(client):
    alice, h_alice = _person(client, "share_user", "alice_pp")
    bob, h_bob = _person(client, "share_user", "bob_pp")
    admin, h_admin = _person(client, "admin", "adm_pp")

    p_alice = _insert_paper(
        owner_id=alice["id"], scope="personal", title="Alice Passport", expiry_date="2026-12-10", sender="Gov"
    )
    p_house = _insert_paper(
        owner_id=alice["id"], scope="household", title="Car Insurance", expiry_date="2026-12-12", sender="Insurer"
    )
    _insert_paper(owner_id=bob["id"], scope="personal", title="Bob License", expiry_date="2026-12-11")
    # Out of window
    _insert_paper(owner_id=alice["id"], scope="household", title="Next Month", expiry_date="2027-01-15")
    # Empty expiry date
    _insert_paper(owner_id=alice["id"], scope="household", title="No Expiry", expiry_date="")

    ov_alice = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_alice).json()
    papers = ov_alice["layers"]["papers"]
    assert [(p["paper_id"], p["title"], p["sender"], p["date"]) for p in papers] == [
        (p_alice, "Alice Passport", "Gov", "2026-12-10"),
        (p_house, "Car Insurance", "Insurer", "2026-12-12"),
    ]

    # Admin and Bob cannot see Alice's personal paper
    ov_admin = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_admin).json()
    assert [p["title"] for p in ov_admin["layers"]["papers"]] == ["Car Insurance"]

    ov_bob = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_bob).json()
    assert [p["title"] for p in ov_bob["layers"]["papers"]] == ["Bob License", "Car Insurance"]


def test_overview_triggers_zero_pool_or_share_disk_stats(client, monkeypatch):
    alice, h_alice = _person(client, "share_user", "alice_quiet")
    _insert_contact(_who(alice), contacts_store.MINE, fn="Quiet Friend", bday="1992-12-09")
    _insert_paper(owner_id=alice["id"], scope="personal", title="Quiet Doc", expiry_date="2026-12-10")

    orig_stat = os.stat
    touched_pool: list[str] = []

    def guarded_stat(path, *args, **kwargs):
        s = os.fspath(path)
        if isinstance(s, bytes):
            s = s.decode("utf-8", errors="replace")
        if s.startswith(("/mnt/user/shares", "/mnt/pool", "/shares")):
            touched_pool.append(s)
        return orig_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", guarded_stat)
    r = client.get("/api/calendar/overview?start=2026-12-07&end=2026-12-13", headers=h_alice)
    assert r.status_code == 200
    assert len(r.json()["layers"]["birthdays"]) == 1
    assert len(r.json()["layers"]["papers"]) == 1
    assert touched_pool == []


def test_prefs_hidden_and_layer_colours_validation(client):
    _, h = _person(client)

    # Valid hidden layer IDs and layer_colours
    ok = client.patch(
        "/api/calendar/prefs",
        json={
            "hidden": ["holidays", "layer:birthdays", "layer:papers", "layer:tasks", "feed:f-123"],
            "layer_colours": {
                "holidays": "amber",
                "layer:birthdays": "violet",
                "layer:papers": "teal",
                "layer:tasks": "green",
                "feed:f-123": "coral",
            },
        },
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    prefs = ok.json()["prefs"]
    assert prefs["layer_colours"]["layer:birthdays"] == "violet"
    assert prefs["layer_colours"]["feed:f-123"] == "coral"
    assert "layer:papers" in prefs["hidden"]

    # Invalid hidden values
    assert client.patch("/api/calendar/prefs", json={"hidden": [""]}, headers=h).status_code == 422
    assert client.patch("/api/calendar/prefs", json={"hidden": ["x" * 81]}, headers=h).status_code == 422
    assert (
        client.patch("/api/calendar/prefs", json={"hidden": [f"c{i}" for i in range(201)]}, headers=h).status_code
        == 422
    )

    # Invalid layer_colours values
    assert (
        client.patch("/api/calendar/prefs", json={"layer_colours": {"holidays": "pink"}}, headers=h).status_code == 422
    )
    assert (
        client.patch("/api/calendar/prefs", json={"layer_colours": {"unknown": "teal"}}, headers=h).status_code == 422
    )
    assert client.patch("/api/calendar/prefs", json={"layer_colours": {"feed:": "teal"}}, headers=h).status_code == 422
    assert (
        client.patch("/api/calendar/prefs", json={"layer_colours": {"feed:bad space": "teal"}}, headers=h).status_code
        == 422
    )
    assert client.patch("/api/calendar/prefs", json={"layer_colours": ["holidays"]}, headers=h).status_code == 422


def test_patch_calendar_feed_rename_recolour_and_acls(client):
    alice, h_alice = _person(client, "share_user", "alice_fd")
    _, h_bob = _person(client, "share_user", "bob_fd")
    _, h_guest = _person(client, "guest", "guest_fd")

    feed_id = "feed-test-1"

    def seed(store):
        store.setdefault("feeds", []).append(
            {
                "id": feed_id,
                "name": "School",
                "url": "https://example.com/school.ics",
                "color": "green",
                "enabled": True,
                "provider": "generic",
                "owner": alice["id"],
            }
        )
        store.setdefault("feed_events", []).append(
            {
                "id": "fe-1",
                "feed_id": feed_id,
                "feed_name": "School",
                "feed_color": "green",
                "title": "Sports day",
                "date": "2026-12-10",
                "source": "synced",
            }
        )

    cs.transact(seed)

    # Rename + recolour with named colour
    r = client.patch(
        f"/api/calendar/feeds/{feed_id}",
        json={"name": "Term Dates", "color": "violet", "enabled": False},
        headers=h_alice,
    )
    assert r.status_code == 200, r.text
    feed = r.json()["feed"]
    assert feed["name"] == "Term Dates"
    assert feed["color"] == "violet"
    assert feed["enabled"] is False
    assert "owner" not in feed

    # Verify cached feed_events were updated in place
    store = cs.load()
    ev = next(e for e in store["feed_events"] if e["id"] == "fe-1")
    assert ev["feed_name"] == "Term Dates"
    assert ev["feed_color"] == "violet"

    # Hex colour also accepted
    r_hex = client.patch(f"/api/calendar/feeds/{feed_id}", json={"color": "#112233"}, headers=h_alice)
    assert r_hex.status_code == 200
    assert r_hex.json()["feed"]["color"] == "#112233"

    # Validation errors
    assert client.patch(f"/api/calendar/feeds/{feed_id}", json={"name": "   "}, headers=h_alice).status_code == 422
    assert client.patch(f"/api/calendar/feeds/{feed_id}", json={"color": "neon"}, headers=h_alice).status_code == 422

    # Isolation: Bob cannot patch Alice's feed; unknown feed -> 404
    assert client.patch(f"/api/calendar/feeds/{feed_id}", json={"name": "Stolen"}, headers=h_bob).status_code == 404
    assert client.patch("/api/calendar/feeds/no-such-feed", json={"name": "X"}, headers=h_alice).status_code == 404

    # Guest refused with 403
    assert client.patch(f"/api/calendar/feeds/{feed_id}", json={"name": "Guest"}, headers=h_guest).status_code == 403
