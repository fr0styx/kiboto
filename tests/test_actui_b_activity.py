"""Activity boards (actui-b), server side: a change names what it touched when it is made (names only,
never paths or anything in a home folder; older entries keep their plain words), a refused file
change says what was tried, Download mine gives a person their own entries, the household list and
Who list carry the household's names for its people, "Signed in now" leaves out sessions past their
idle time, and a syslog copy set up for Files or Settings still gets Sharing and Kib."""

import json
import time

import pytest

from backend import config, db
from backend.api import activity as activity_api
from backend.api.files import share_links
from backend.services import activity_timeline, activity_watch, change_labels, change_record
from backend.users_db import (
    create_user,
    create_user_session,
    get_user_by_username,
    list_user_sessions,
    users_db_session,
)

HOMES = "/mnt/user/homes"
NOW = time.time()


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    db.init_db()
    change_record._reset_for_tests()
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)  # the test flushes itself
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: HOMES)
    with db.db_session() as conn:
        for table in ("change_record", "file_activity", "events"):
            conn.execute(f"DELETE FROM {table}")
    with users_db_session() as conn:
        conn.execute("DELETE FROM security_audit_log")
    yield
    change_record._reset_for_tests()


def _signed_in(name, role="share_user", display=None):
    user = get_user_by_username(name) or create_user(name, display or name, "GoodPass123!", role_id=role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.30", user_agent="Mozilla/5.0 Firefox/133.0")
    return {"Authorization": f"Bearer {token}"}, user


def _change(ts, route, user="den", uid="u_den", method="POST", status=200, result="ok", details=""):
    label, area, category = change_labels.describe(method, route)
    row = {
        "ts": ts, "user_id": uid, "username": user, "role": "superadmin", "origin": "person", "via": "",
        "ip": "192.0.2.5", "device": "Firefox on Linux", "method": method, "route": route, "path": route,
        "label": label, "area": area, "category": category, "status": status, "result": result, "cid": "",
        "linked": "", "details": details,
    }  # fmt: skip
    with db.db_session() as conn:
        conn.execute(
            f"INSERT INTO change_record ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values())
        )


def _items(f):
    return activity_timeline.page(f, limit=50)["items"]


# ---- names recorded at write time


def test_detail_keeps_names_and_numbers_only_and_only_inside_a_request():
    change_record.detail(name="Photos")  # outside a recorded request: nothing to fill, nothing raised
    held = {}
    token = change_record._REQUEST_DETAILS.set(held)
    try:
        change_record.detail(name="Photos", path="/mnt/user/Photos", app="", ends=1_800_000_000, count=True)
        change_record.detail(name="x" * 500)
    finally:
        change_record._REQUEST_DETAILS.reset(token)
    assert held == {"name": "x" * change_record._DETAIL_MAX, "ends": 1_800_000_000, "count": "True"}
    assert change_record._details_json({}) == ""
    assert json.loads(change_record._details_json({"name": "Jö"})) == {"name": "Jö"}


def test_a_new_person_is_named_in_the_change(client, auth_headers):
    r = client.post(
        "/api/users",
        json={"username": "ab_sam", "password": "GoodPass123!x", "role_id": "share_user"},
        headers=auth_headers,
    )
    assert r.status_code in (200, 201), r.text
    change_record.flush()
    with db.db_read_session() as conn:
        saved = conn.execute("SELECT label, details FROM change_record WHERE route = '/api/users'").fetchall()
    # the list shows the security line of the same request instead; the record still holds the name
    assert [(lbl, json.loads(d)) for lbl, d in saved] == [("user_add", {"name": "ab_sam"})]


def test_an_older_entry_keeps_its_plain_words_and_junk_details_are_dropped():
    _change(NOW - 10, "/api/users")
    _change(NOW - 20, "/api/users", details="{not json")
    _change(NOW - 30, "/api/users", details=json.dumps({"name": "jo", "path": "/mnt/user/homes/jo"}))
    rows = [i for i in _items(activity_timeline.Filters()) if i["source"] == "change"]
    assert [(r["kind"], r["text"]) for r in rows] == [
        ("user_add", "Added a person"),
        ("user_add", "Added a person"),
        ("d_user_add", "Added jo"),
    ]
    assert rows[2]["details"] == {"name": "jo"}  # never the path


def test_a_search_finds_a_recorded_name():
    _change(NOW - 10, "/api/users", details=json.dumps({"name": "ab_alex"}))
    _change(NOW - 20, "/api/users", details=json.dumps({"name": "ab_jo"}))
    assert [r["details"]["name"] for r in _items(activity_timeline.Filters(q="ab_alex"))] == ["ab_alex"]


def test_a_link_names_its_file_and_end_but_nothing_in_a_home_folder(monkeypatch):
    monkeypatch.setattr("backend.services.file_activity.in_private", lambda p: p.startswith(HOMES))
    held = {}
    token = change_record._REQUEST_DETAILS.set(held)
    try:
        share_links._note_link(f"{HOMES}/jo/diary.txt", None)
        assert held == {}
        share_links._note_link("/mnt/user/Shared/Recipes/", 1_800_000_000.5)
    finally:
        change_record._REQUEST_DETAILS.reset(token)
    assert held == {"name": "Recipes", "ends": 1_800_000_000}
    assert change_labels.detailed("link_add", held) == ("d_link_add", "Shared “Recipes” with a link")
    assert change_labels.detailed("link_add", {"other": 1}) == ("", "")
    assert change_labels.detailed("user_add", {}) == ("", "")


def test_a_file_entry_hides_the_changed_files_line_of_its_request():
    change_record.file_seen("rename", "u_jo")  # outside a request: nothing
    seen = []
    token = change_record._REQUEST_EVENTS.set(seen)
    try:
        change_record.file_seen("rename", "u_jo")
    finally:
        change_record._REQUEST_EVENTS.reset(token)
    assert seen == [("file.rename", "u_jo")]


# ---- what a refused change says


def test_a_refused_file_change_says_what_was_tried():
    _change(NOW - 10, "/api/mkdir", status=403, result="refused")
    _change(NOW - 20, "/api/fs/rename", status=403, result="refused")
    _change(NOW - 30, "/api/fs/rename")
    rows = [i for i in _items(activity_timeline.Filters()) if i["source"] == "change"]
    assert [r["text"] for r in rows] == [
        "Tried to make a folder and was stopped",
        "Tried to rename a file and was stopped",
        "Renamed a file",
    ]
    assert change_labels.english("", "system") == "Changed a system setting"
    assert change_labels.category_of("sharing") == "sharing" and "storage" in change_labels.areas_in("settings")


# ---- Download mine, the oldest entry, the household's names


def test_download_mine_holds_only_my_entries_and_a_kid_gets_none(client):
    headers, me = _signed_in("ab_mine")
    _change(NOW - 10, "/api/activity/alerts", user="ab_mine", uid=me["id"], method="PUT")
    _change(NOW - 20, "/api/activity/alerts", user="den", uid="u_den", method="PUT")
    r = client.get("/api/activity/mine/export?format=json", headers=headers)
    assert r.status_code == 200, r.text
    assert "kiboto-my-activity-" in r.headers["content-disposition"]
    rows = r.json() if isinstance(r.json(), list) else r.json().get("items") or r.json().get("rows")
    assert rows and all("den" not in json.dumps(x) for x in rows)
    mine = client.get("/api/activity/mine", headers=headers).json()
    assert mine["oldest"] == pytest.approx(NOW - 10, abs=1)
    kid, _k = _signed_in("ab_kid", role="kid")
    assert client.get("/api/activity/mine/export", headers=kid).status_code == 403


def test_the_oldest_entry_is_none_without_any():
    assert activity_timeline.oldest("u_nobody", "nobody") is None


def test_the_household_list_and_who_list_use_the_households_names(client):
    viewer, _v = _signed_in("ab_view", role="auditor")
    _p, sam = _signed_in("ab_sam2", display="Sam")
    _change(NOW - 10, "/api/activity/alerts", user="ab_sam2", uid=sam["id"], method="PUT")
    _change(NOW - 20, "/api/activity/alerts", user="ab_gone", uid="u_gone", method="PUT")
    body = client.get("/api/activity", headers=viewer).json()
    assert body["names"] == {"ab_sam2": "Sam"}
    groups = client.get("/api/activity/groups?by=person", headers=viewer).json()
    assert groups["names"] == {"ab_sam2": "Sam"}
    assert activity_api._display_names(set()) == {}


def test_my_activity_names_the_people_of_each_reading_role(client, monkeypatch):
    # The endpoint lists at most six names. Other tests can leave earlier-sorting
    # administrators in the session database, so scope the roster to this household.
    from backend import users_db

    list_users = users_db.list_users
    monkeypatch.setattr(users_db, "list_users", lambda: [u for u in list_users() if u["username"] == "ab_den"])
    _signed_in("ab_den", role="superadmin", display="Den")
    headers, _u = _signed_in("ab_reader2")
    readers = {r["id"]: r for r in client.get("/api/activity/mine", headers=headers).json()["readers"]}
    assert readers["superadmin"]["people"] == ["Den"]
    options = client.get("/api/activity/options", headers=_signed_in("ab_view2", role="auditor")[0]).json()
    assert all("people" in r for r in options["readers"])


def test_activity_reader_names_are_sorted_and_limited_to_six_active_members(monkeypatch):
    from backend import users_db

    members = [{"role_id": "superadmin", "display_name": name} for name in "GFEDCBA"]
    members.append({"role_id": "superadmin", "display_name": "0", "status": "disabled"})
    monkeypatch.setattr(users_db, "list_users", lambda: members)
    readers = {r["id"]: r for r in activity_api.readers(with_people=True)}
    assert readers["superadmin"]["people"] == list("ABCDEF")


# ---- signed in now, the syslog copy


def test_a_session_past_its_idle_time_is_not_signed_in_now():
    _h, user = _signed_in("ab_idle")
    create_user_session(user["id"], user["username"], ip="192.0.2.31", user_agent="Mozilla/5.0 (SMART-TV; Tizen)")
    with users_db_session() as conn:
        conn.execute(
            "UPDATE sessions SET last_active_at = ? WHERE user_id = ? AND ip_address = '192.0.2.31'",
            (time.time() - config.SESSION_IDLE_SECS - 60, user["id"]),
        )
    assert [s["ip_address"] for s in list_user_sessions(user["id"])] == ["192.0.2.30"]


def test_a_syslog_copy_for_files_or_settings_also_gets_sharing_and_kib():
    assert activity_watch.syslog_wants(["files"], "sharing")
    assert activity_watch.syslog_wants(["settings"], "kib")
    assert activity_watch.syslog_wants(["kib"], "kib")
    assert not activity_watch.syslog_wants(["signins"], "sharing")
    assert not activity_watch.syslog_wants(["files"], None)
