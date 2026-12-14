"""Activity leftovers (actcv-c): "many files at once" (one person deleting MANY_AT_ONCE files or more
within one clock hour) counted for This week from what file activity already holds, the admins' alert
for it and the Monday summary (both off by default), and Ask for my password first (off by default):
with it on, the household list shows in a person's session only after their own password."""

import contextlib
import sqlite3
import time

import pytest

from backend import activity_options, db
from backend.api import activity as activity_api
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.services import activity_timeline, activity_unlock, activity_watch, change_labels, change_record
from backend.users_db import create_user, create_user_session, get_user_by_username, users_db_session

NOW = time.time()
HOUR = int(NOW // 3600) * 3600 - 3600  # the clock hour before this one: whole, and inside the keep time


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    db.init_db()
    change_record._reset_for_tests()
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: "/mnt/user/homes")
    monkeypatch.setattr(activity_options, "_file", lambda: str(tmp_path / "activity_options.json"))
    monkeypatch.setattr(activity_watch, "STATE_FILE", str(tmp_path / "activity.json"))
    monkeypatch.setattr(activity_watch, "WEEKLY_FILE", str(tmp_path / "activity_weekly.json"))
    monkeypatch.setattr(activity_watch, "_spawn", lambda stop_event: None)
    monkeypatch.setattr(activity_watch, "_state", activity_watch._initial_state())
    with db.db_session() as conn:
        conn.execute("DELETE FROM file_activity")
    with users_db_session() as conn:
        conn.execute("DELETE FROM security_audit_log")
    # the counts read the change record too: changes earlier tests' requests left there (a Calendar
    # change counts under Files) would show up in this week's numbers
    with contextlib.suppress(sqlite3.OperationalError), db.history_session() as conn:
        conn.execute("DELETE FROM change_record")


def _deletes(who, n, start=HOUR, action="delete", items=None, folder="/mnt/user/Shared/School"):
    rows = [
        (start + 60 + i, who, "192.0.2.23", action, f"{folder}/f{i}.pdf", "", "", "", "smb", "Windows", items)
        for i in range(n)
    ]
    with db.db_session() as conn:
        conn.executemany(
            "INSERT INTO file_activity (ts, username, ip, action, path, target, detail, via, protocol, device, items)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )


def _signed_in(name, role):
    user = get_user_by_username(name) or create_user(name, name.title(), "GoodPass123!", role_id=role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.30", user_agent="Mozilla/5.0 Firefox/133.0")
    return {"Authorization": f"Bearer {token}"}, user


# ---- many files at once


def test_this_week_counts_each_person_and_hour_with_many_deletes():
    _deletes("alex", 25)  # many, one hour
    _deletes("sam", activity_timeline.MANY_AT_ONCE - 1)  # one short
    _deletes("den", 1, action="delete_permanent", items=30)  # one folder that held 30 files
    _deletes("ana", 30, action="rename")  # renames are not deletes
    _deletes("jo", 12, start=HOUR - 3600)
    _deletes("jo", 12)  # 24 deletes, but split over two hours
    counts = activity_timeline.summary(activity_timeline.Filters(since=NOW - 7 * 86400))
    assert counts["many_at_once"] == 2
    assert counts["files"] == 25 + 19 + 1 + 30 + 24
    only_alex = activity_timeline.summary(activity_timeline.Filters(since=NOW - 7 * 86400, person="alex"))
    assert only_alex["many_at_once"] == 1


def test_file_rows_say_how_many_things_a_deleted_folder_held():
    _deletes("den", 1, action="delete_permanent", items=30)
    _deletes("den", 1)
    items = activity_timeline.page(activity_timeline.Filters(sources=("file",)), limit=5)["items"]
    assert sorted(str(i["fields"]["items"]) for i in items) == ["30", "None"]


def test_the_hour_count_stops_at_the_last_row_read():
    _deletes("alex", 25)
    with db.db_read_session() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM file_activity ORDER BY id")]
    assert activity_timeline.deleted_in_hour("Alex", HOUR + 100) == 25
    assert activity_timeline.deleted_in_hour("alex", HOUR + 100, ids[9]) == 10
    assert activity_timeline.deleted_in_hour("alex", HOUR - 100) == 0


def test_the_alert_goes_once_when_a_person_crosses_the_mark():
    marks = {"file": 0}
    told = []
    for n in (15, 10, 5):  # 15: not yet; 25: crossed; 30: told already
        _deletes("alex", n)
        rows, new = activity_timeline.newer(marks, 500, "/mnt/user/homes")
        marks.update(new)
        told.append(activity_watch.many_deleted(rows))
    assert [len(t) for t in told] == [0, 1, 0]
    assert told[1][0]["person"] == "alex" and told[1][0]["text"] == "25 files deleted within an hour"


def test_many_deletes_alert_is_off_by_default_and_sent_only_when_chosen(client, auth_headers, monkeypatch):
    sent = []
    monkeypatch.setattr(activity_watch, "_alert", lambda kind, row: sent.append((kind, row["person"])))
    st = client.get("/api/activity/settings", headers=auth_headers).json()
    assert st["alerts"]["many_deletes"] is False and st["alerts"]["weekly_summary"] is False
    assert {"many_deletes", "weekly_summary"} <= set(st["alert_kinds"])
    _deletes("alex", 25)
    rows, _ = activity_timeline.newer({"file": 0}, 500, "/mnt/user/homes")
    assert activity_watch.handle(rows, activity_watch.settings()) == 0
    r = client.put("/api/activity/alerts", json={"alerts": {"many_deletes": True}}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["alerts"]["many_deletes"] is True
    assert activity_watch.handle(rows, activity_watch.settings()) == 1
    assert sent == [("many_deletes", "alex")]


# ---- the Monday summary


def _local(y, mo, d, h, mi=0):
    return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))


def test_the_summary_is_due_on_monday_morning_once_a_week():
    monday = _local(2026, 12, 14, 8, 30)
    assert activity_watch.weekly_week(_local(2026, 12, 14, 7, 59), "") == ""
    assert activity_watch.weekly_week(monday, "") == "2026-W51"
    assert activity_watch.weekly_week(monday, "2026-W51") == ""
    assert activity_watch.weekly_week(_local(2026, 12, 15, 9), "") == ""


def test_the_summary_goes_out_once_with_the_weeks_figures(monkeypatch):
    sent = []
    monkeypatch.setattr(
        "backend.services.notifications.send_notification", lambda title, message, **kw: sent.append((message, kw))
    )
    monday = _local(2026, 12, 14, 9)
    monkeypatch.setattr(activity_timeline, "summary", lambda f: {"signins": 46, "many_at_once": 1, "files": 312})
    off = activity_watch.settings()
    assert activity_watch.weekly_if_due(off, monday) is False and not sent
    on = {**off, "alerts": {**off["alerts"], "weekly_summary": True}}
    assert activity_watch.weekly_if_due(on, monday) is True
    assert activity_watch.weekly_if_due(on, monday + 600) is False  # once a week
    assert len(sent) == 1
    message, kw = sent[0]
    assert message.startswith("Last 7 days: 46 sign-ins, 0 new devices")
    assert kw["text"]["title_key"] == "alert.activity.weekly_summary"
    assert kw["text"]["params"]["many"] == 1 and kw["text"]["params"]["files"] == 312


# ---- Ask for my password first


def test_ask_password_is_off_by_default_and_only_admins_change_it(client, auth_headers):
    viewer, _ = _signed_in("vic", "auditor")
    assert client.get("/api/activity/options", headers=viewer).json()["ask_password"] is False
    assert client.put("/api/activity/options", json={"ask_password": True}, headers=viewer).status_code == 403
    r = client.put("/api/activity/options", json={"ask_password": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["ask_password"] is True
    assert activity_options.ask_password() is True


def test_the_household_list_waits_for_the_readers_own_password(client):
    activity_options.save({"ask_password": True})
    viewer, user = _signed_in("vic", "auditor")
    for url in ("/api/activity", "/api/activity/groups", "/api/activity/summary", "/api/activity/export"):
        r = client.get(url, headers=viewer)
        assert r.status_code == 403 and r.json()["error"] == activity_unlock.ERROR, url
    assert client.get("/api/activity/mine", headers=viewer).status_code == 200  # their own: never asked

    wrong = client.post("/api/activity/unlock", json={"current_password": "nope"}, headers=viewer)
    assert wrong.status_code == 403 and wrong.json()["error"] == "invalid_credentials"
    assert client.get("/api/activity", headers=viewer).status_code == 403
    ok = client.post("/api/activity/unlock", json={"current_password": "GoodPass123!"}, headers=viewer)
    assert ok.status_code == 200 and ok.json()["minutes"] == 15
    assert client.get("/api/activity", headers=viewer).status_code == 200
    assert client.get("/api/activity/summary", headers=viewer).status_code == 200

    other, _ = _signed_in("vic", "auditor")  # another sign-in of the same person asks again
    assert client.get("/api/activity", headers=other).status_code == 403
    with users_db_session(readonly=True) as conn:
        kinds = [
            r[0]
            for r in conn.execute(
                "SELECT event_type FROM security_audit_log WHERE actor_id = ? ORDER BY id", (user["id"],)
            )
        ]
    assert "activity.unlock_refused" in kinds and "activity.unlocked" in kinds
    assert change_labels.skipped("POST", "/api/activity/unlock")


def test_a_password_shows_the_list_for_a_while_then_it_asks_again():
    p = AuthenticatedPrincipal(user_id="u1", username="vic", created_at=1000.0)
    until = activity_unlock.grant(p, now=5000.0)
    assert until == 5000.0 + activity_unlock.GRACE_SECONDS
    assert activity_unlock.has(p, now=until - 1) and not activity_unlock.has(p, now=until + 1)
    assert not activity_unlock.has(AuthenticatedPrincipal(user_id="u1", created_at=2000.0), now=5001.0)


def test_tokens_and_a_proxy_sign_in_stay_shut():
    activity_options.save({"ask_password": True})
    with pytest.raises(ApiError):  # an API key can't give a password (secfix1)
        activity_api._unlocked(AuthenticatedPrincipal(user_id="t", is_api_token=True))
    activity_api._unlocked(AuthenticatedPrincipal(user_id="k"))  # Kiboto's own work
    with pytest.raises(ApiError):
        activity_api._unlocked(AuthenticatedPrincipal(user_id="p", is_proxy_sso=True))
    with pytest.raises(ValueError):
        activity_unlock.grant(AuthenticatedPrincipal(user_id="p", is_proxy_sso=True))
    activity_options.save({"ask_password": False})
    activity_api._unlocked(AuthenticatedPrincipal(user_id="p", is_proxy_sso=True))
    activity_api._unlocked(AuthenticatedPrincipal(user_id="t", is_api_token=True))


def test_an_api_token_cannot_unlock(client, auth_headers, monkeypatch):
    monkeypatch.setattr("backend.auth.is_person_session", lambda user: False)
    monkeypatch.setattr(activity_api, "is_person_session", lambda user: False)
    r = client.post("/api/activity/unlock", json={"current_password": "x"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "session_required"
