"""OS9-UI-13: a file moved into someone's home folder under a new name never shows that name in
Activity: the detail goes when either side is masked, in new entries, old ones, and the security log."""

import time

import pytest

from backend import db
from backend.services import activity_timeline as tl
from backend.services import file_activity
from backend.users_db import log_security_event, users_db_session

HOMES = "/pool/homes"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    db.init_db()
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: HOMES)
    monkeypatch.setattr(file_activity, "_homes", lambda: HOMES)
    monkeypatch.setattr(file_activity, "other_homes", lambda homes=None: ())
    monkeypatch.setattr(file_activity, "_last_prune", [time.time()])
    with db.db_session() as conn:
        conn.execute("DELETE FROM file_activity")


def _row(path, target, detail):
    return {"ts": time.time(), "username": "sam", "action": "move", "path": path, "target": target, "detail": detail}


def test_a_new_name_inside_a_home_is_not_written():
    rows = [
        _row("/pool/Photos/Holiday.jpg", f"{HOMES}/anna/lawyer.pdf", "new name: lawyer.pdf"),
        _row(f"{HOMES}/anna/notes.txt", "/pool/Docs/notes-2.txt", "new name: notes-2.txt"),
        _row("/pool/Docs/a.txt", "/pool/Docs/Old/b.txt", "new name: b.txt"),
    ]
    assert file_activity.add_rows(rows) == 3
    got = {r["target"] or r["path"]: r["detail"] for r in file_activity.search(limit=10)}
    assert got[f"{HOMES}/anna/…"] == ""
    assert got["/pool/Docs/notes-2.txt"] == ""
    assert got["/pool/Docs/Old/b.txt"] == "new name: b.txt"  # shared folders only: kept


def test_an_old_entry_shows_no_detail_for_a_home():
    old = {"id": 7, "ts": 1.0, "action": "move", "path": "/pool/Photos/Holiday.jpg"}
    row = tl._file_row({**old, "target": f"{HOMES}/anna/…", "detail": "new name: lawyer.pdf"}, HOMES)
    assert row["fields"]["detail"] == ""
    row = tl._file_row({**old, "target": "/pool/Docs", "detail": "new name: x.jpg"}, HOMES)
    assert row["fields"]["detail"] == "new name: x.jpg"


def test_the_older_security_log_routes_mask_homes(client):
    with users_db_session() as conn:
        conn.execute("DELETE FROM security_audit_log")
    log_security_event("fs.share_made", "success", actor_username="sam", details={"path": f"{HOMES}/anna/a b.pdf"})
    h = {"Authorization": f"Bearer {client.post('/api/auth/login', json={'password': 'admin'}).json()['token']}"}
    logs = client.get("/api/auth/audit?limit=20", headers=h).json()["audit_logs"]
    made = next(r for r in logs if r["event_type"] == "fs.share_made")
    assert made["details"] == {"path": f"{HOMES}/anna/…"}
    csv_text = client.get("/api/auth/audit/export", headers=h).text
    assert "a b.pdf" not in csv_text
