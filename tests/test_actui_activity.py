"""Activity redesign (actui-a), server side: Storage admins read file changes in shared folders only
(activity:files, with a one-time change of the role on older installs); the household chooses keep
times from lists and whether system events show; every change without a label reads as a sentence
from its route start; My activity's "Needs a look", "This week" counts and Activity's For me
settings."""

import json
import os
import time

import pytest

from backend import activity_options, config, db
from backend.services import activity_timeline, change_labels, change_record
from backend.users_db import create_user, create_user_session, get_user_by_username, users_db_session

HOMES = "/mnt/user/homes"
NOW = time.time()


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    db.init_db()
    change_record._reset_for_tests()
    monkeypatch.setattr(change_record, "_ensure_writer", lambda: None)
    monkeypatch.setattr("backend.services.user_spaces.homes_root", lambda: HOMES)
    monkeypatch.setattr(activity_options, "_file", lambda: str(tmp_path / "activity_options.json"))
    with db.db_session() as conn:
        for table in ("change_record", "file_activity", "events"):
            conn.execute(f"DELETE FROM {table}")
    with users_db_session() as conn:
        conn.execute("DELETE FROM security_audit_log")
    yield
    change_record._reset_for_tests()


def _signed_in(name, role="share_user"):
    user = get_user_by_username(name) or create_user(name, name, "GoodPass123!", role_id=role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.30", user_agent="Mozilla/5.0 Firefox/133.0")
    return {"Authorization": f"Bearer {token}"}, user


def _file(ts, action, path, user="jo", ip="192.0.2.21"):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO file_activity (ts, username, ip, action, path, target, via) VALUES (?, ?, ?, ?, ?, '', '')",
            (ts, user, ip, action, path),
        )


def _security(
    ts, event, uid, user, ip="198.51.100.9", status="success", details=None, ua="Mozilla/5.0 (Android) Firefox/133.0"
):
    with users_db_session() as conn:
        conn.execute(
            "INSERT INTO security_audit_log (event_type, actor_id, actor_username, actor_ip, actor_user_agent, status,"
            " details_json, timestamp) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (event, uid, user, ip, ua, status, json.dumps(details or {}), ts),
        )


def _change(ts, route, user="den", uid="u_den", method="POST"):
    label, area, category = change_labels.describe(method, route)
    row = {
        "ts": ts, "user_id": uid, "username": user, "role": "superadmin", "origin": "person", "via": "",
        "ip": "192.0.2.5", "device": "Firefox on Linux", "method": method, "route": route, "path": route,
        "label": label, "area": area, "category": category, "status": 200, "result": "ok", "cid": "", "linked": "",
    }  # fmt: skip
    with db.db_session() as conn:
        conn.execute(
            f"INSERT INTO change_record ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values())
        )


def _event(eid, ts, kind="backup_done", title="Backup finished"):
    with db.db_session() as conn:
        conn.execute(
            "INSERT INTO events (id, ts, last_ts, level, kind, link, title, message, details, count)"
            " VALUES (?, ?, ?, 'info', ?, '', ?, '', '', 1)",
            (eid, int(ts), int(ts), kind, title),
        )


# ---- Storage admins: file changes in shared folders only


def test_storage_admins_read_shared_folder_file_changes_only(client):
    headers, _u = _signed_in("ax_store", role="storage_admin")
    _file(NOW - 10, "delete", "/mnt/user/Shared/School/a.pdf")
    _file(NOW - 20, "delete", f"{HOMES}/jo/private.txt")
    _security(NOW - 30, "auth.login.success", "u_jo", "jo")
    _change(NOW - 40, "/api/storage/pools")
    r = client.get("/api/activity", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["files_only"] is True
    assert [i["source"] for i in body["items"]] == ["file"]
    assert body["items"][0]["fields"]["path"].endswith("School/a.pdf")
    assert body["items"][0]["address"] == "" and body["items"][0]["device"] == ""
    assert client.get("/api/activity/groups?by=address", headers=headers).status_code == 403
    people = client.get("/api/activity/groups?by=person", headers=headers).json()["groups"]
    assert [(g["key"], g["count"]) for g in people] == [("jo", 1)]
    csv_text = client.get("/api/activity/export?format=csv", headers=headers).text
    assert "a.pdf" in csv_text and "private.txt" not in csv_text and "192.0.2.21" not in csv_text
    assert client.get("/api/activity/summary", headers=headers).json()["counts"]["files"] == 1


def test_storage_admins_handle_many_custom_home_roots_and_collapse_children(client, monkeypatch):
    from backend.services import file_activity

    many_homes = tuple((f"/srv/custom-homes/user-{i}", False) for i in range(600))
    monkeypatch.setattr(file_activity, "other_homes", lambda homes=None: many_homes)
    headers, _u = _signed_in("ax_store_many", role="storage_admin")
    _file(NOW - 10, "delete", "/mnt/user/Shared/School/b.pdf")
    _file(NOW - 20, "delete", "/srv/custom-homes/user-42/secret.txt")
    r = client.get("/api/activity", headers=headers)
    assert r.status_code == 200, r.text
    assert [i["fields"]["path"] for i in r.json()["items"]] == ["/mnt/user/Shared/School/b.pdf"]

    # other_homes collapses per-user homes inside a kept parent root without swallowing hyphenated siblings
    monkeypatch.undo()
    file_activity._other_homes.clear()
    rows = [("/srv/old/homes/alice",), ("/srv/old/homes/bob",), ("/srv/old/homes-alt/carol",)]

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, _sql):
            return rows

    monkeypatch.setattr("backend.config.POOL_PATH", "/srv/old")
    monkeypatch.setattr("backend.users_db.users_db_session", lambda readonly=True: _Conn())
    got = file_activity.other_homes("/mnt/user/homes")
    assert got == (("/srv/old/homes", True), ("/srv/old/homes-alt/carol", False))


def test_a_viewer_still_reads_everything(client):
    headers, _u = _signed_in("ax_view", role="auditor")
    _file(NOW - 10, "delete", "/mnt/user/Shared/a.pdf")
    _security(NOW - 30, "auth.login.success", "u_jo", "jo")
    body = client.get("/api/activity", headers=headers).json()
    assert body["files_only"] is False
    assert {i["source"] for i in body["items"]} == {"file", "security"}
    assert body["items"][0]["address"] == "192.0.2.21"


def test_a_family_member_reads_no_household_activity(client):
    headers, _u = _signed_in("ax_fam")
    assert client.get("/api/activity", headers=headers).status_code == 403
    assert client.get("/api/activity/summary", headers=headers).status_code == 403
    assert client.put("/api/activity/options", json={"files": 30}, headers=headers).status_code == 403


def test_readers_say_which_roles_see_file_changes_only(client):
    headers, _u = _signed_in("ax_reader")
    readers = {r["id"]: r for r in client.get("/api/activity/mine", headers=headers).json()["readers"]}
    assert readers["storage_admin"]["files_only"] is True
    assert readers["auditor"]["files_only"] is False and readers["superadmin"]["files_only"] is False


def test_older_installs_trade_the_storage_admins_audit_right_once(monkeypatch, tmp_path):
    from backend.services import security_upgrade

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    old = ["storage:*", "shares:*", "logs:read", "audit:read"]
    with users_db_session() as conn:
        conn.execute("UPDATE roles SET scopes_json = ? WHERE id = 'storage_admin'", (json.dumps(old),))
    try:
        assert security_upgrade.run_activity_files_once() is True
        with users_db_session() as conn:
            scopes = json.loads(conn.execute("SELECT scopes_json FROM roles WHERE id='storage_admin'").fetchone()[0])
        assert "audit:read" not in scopes and "activity:files" in scopes and "storage:*" in scopes
        assert os.path.exists(tmp_path / security_upgrade.MARKER_ACTIVITY_FILES)
        # a household that gives the role audit:read again keeps that choice
        with users_db_session() as conn:
            conn.execute("UPDATE roles SET scopes_json = ? WHERE id = 'storage_admin'", (json.dumps(old),))
        assert security_upgrade.run_activity_files_once() is False
        with users_db_session() as conn:
            assert "audit:read" in conn.execute("SELECT scopes_json FROM roles WHERE id='storage_admin'").fetchone()[0]
    finally:
        from backend.users_db import DEFAULT_ROLES

        mine = next(r for r in DEFAULT_ROLES if r["id"] == "storage_admin")
        with users_db_session() as conn:
            conn.execute("UPDATE roles SET scopes_json = ? WHERE id = 'storage_admin'", (json.dumps(mine["scopes"]),))


def test_a_new_install_gives_storage_admins_the_narrow_right():
    from backend.users_db import DEFAULT_ROLES

    mine = next(r for r in DEFAULT_ROLES if r["id"] == "storage_admin")
    assert "activity:files" in mine["scopes"] and "audit:read" not in mine["scopes"]


# ---- the household's keep times and system events


def test_keep_times_are_chosen_from_lists(client, auth_headers, monkeypatch):
    from backend import event_store
    from backend.services import file_activity

    monkeypatch.setattr(config, "AUDIT_RETENTION_DAYS", 365)
    state = client.get("/api/activity/options", headers=auth_headers).json()
    assert state["retention"] == {"signins": 365, "files": 90, "events": 90}
    assert state["choices"] == {"signins": [90, 365, 730, 0], "files": [30, 90, 180]}
    assert client.put("/api/activity/options", json={"files": 45}, headers=auth_headers).status_code == 400
    assert client.put("/api/activity/options", json={"signins": 5}, headers=auth_headers).status_code == 400
    r = client.put("/api/activity/options", json={"signins": 730, "files": 30}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["retention"] == {"signins": 730, "files": 30, "events": 30}
    assert change_record.retention_days() == 730  # the saved choice wins over the environment
    assert file_activity.keep_days() == 30 and event_store.keep_days() == 30
    assert client.get("/api/activity?limit=1", headers=auth_headers).json()["retention"]["files"] == 30
    assert client.get("/api/activity/settings", headers=auth_headers).json()["options"]["retention"]["signins"] == 730


def test_the_chosen_keep_time_prunes_file_activity(monkeypatch):
    from backend.services import file_activity

    activity_options.save({"files": 30})
    _file(NOW - 40 * 86400, "delete", "/mnt/user/Shared/old.txt")
    _file(NOW - 10, "delete", "/mnt/user/Shared/new.txt")
    monkeypatch.setattr(file_activity, "_last_prune", [0.0])
    with db.db_session() as conn:
        file_activity._prune(conn, NOW)
        left = [r[0] for r in conn.execute("SELECT path FROM file_activity")]
    assert left == ["/mnt/user/Shared/new.txt"]


def test_system_events_wait_for_the_system_kind_or_the_switch(client, auth_headers):
    _event(901, NOW - 5)
    _change(NOW - 10, "/api/storage/pools")

    def sources(q=""):  # the admin's own sign-in for the test is left out
        items = client.get(f"/api/activity{q}", headers=auth_headers).json()["items"]
        return [i["source"] for i in items if i["source"] != "security"]

    assert sources() == ["change"]
    assert "event" in sources("?category=system")
    assert client.put("/api/activity/options", json={"show_system": True}, headers=auth_headers).json()["show_system"]
    assert "event" in sources()  # (the switch itself is a change too)


# ---- every change reads as a sentence


def test_a_change_without_a_label_reads_as_its_route_start():
    assert change_labels.subject_of("/api/v1/storage/pools/{pool_id}/scrub") == "s_pool"
    assert change_labels.subject_of("/api/vms/{vm_id}/snapshots") == "s_vm"
    assert change_labels.subject_of("/api/vms/isos/upload") == "s_isos"
    assert change_labels.subject_of("/api/nowhere/x") == ""
    assert change_labels.english("s_pool", "storage") == "Changed a storage pool"
    assert change_labels.english("", "storage") == "Changed storage settings"
    assert change_labels.english("", "other") == "Changed something"
    _change(NOW - 10, "/api/storage/pools/{pool_id}/scrub")
    row = activity_timeline.page(activity_timeline.Filters(homes=HOMES))["items"][0]
    assert row["kind"] == "s_pool" and row["text"] == "Changed a storage pool"
    found = activity_timeline.page(activity_timeline.Filters(q="storage pool", homes=HOMES))["items"]
    assert [i["kind"] for i in found] == ["s_pool"]


def test_every_route_start_names_real_routes_and_has_words_in_every_language():
    from pathlib import Path

    doc = json.loads(Path("docs/openapi-v1.json").read_text())
    paths = [change_labels.route_key(p) for p in doc["paths"]]
    assert [s for s in change_labels.SUBJECTS if not any(p == s or p.startswith(s + "/") for p in paths)] == []
    keys = {k for k, _t in change_labels.SUBJECTS.values()}
    assert not keys & {k for k, _t in change_labels.LABELS.values()}
    for lang in ("en", "de", "es", "fr", "zh"):
        text = Path(f"frontend/src/locales/{lang}.js").read_text(encoding="utf-8")
        assert [k for k in sorted(keys) if f'"actlog.l.{k}":' not in text] == [], lang
    # English pages have no copy of these (build-en-boot.mjs): the row's own English must be en.js's
    en = Path("frontend/src/locales/en.js").read_text(encoding="utf-8")
    assert [
        k
        for k, words in change_labels._TEXT.items()
        if f'"actlog.l.{k}": {json.dumps(words, ensure_ascii=False)},' not in en
    ] == []


# ---- My activity: Needs a look, This week, For me


def test_needs_a_look_finds_new_devices_and_repeated_wrong_passwords(client):
    headers, user = _signed_in("ax_sam")
    uid = user["id"]
    _security(
        NOW - 100, "auth.login.new_device", uid, "ax_sam", details={"device": "Firefox on Android", "outside": True}
    )
    for n in range(3):
        _security(NOW - 200 - n, "auth.login.failure", uid, "ax_sam", ip="192.0.2.40", status="failure")
    _security(NOW - 20 * 86400, "auth.login.new_device", uid, "ax_sam")  # too old to ask about
    body = client.get("/api/activity/mine/attention", headers=headers).json()
    assert [d["device"] for d in body["new_devices"]] == ["Firefox on Android"]
    assert body["new_devices"][0]["outside"] is True and body["new_devices"][0]["key"].startswith("s:")
    wrong = body["wrong_passwords"]
    assert wrong["count"] == 3 and wrong["address"] == "192.0.2.40" and wrong["outside"] is False


PHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Safari/604.1"


def _sessions_of(uid):
    from backend.users_db import list_user_sessions

    return sorted(s["session_id_hash"] for s in list_user_sessions(uid))


def test_sign_out_that_device_ends_the_one_session_that_sign_in_made(client, monkeypatch):
    import hashlib

    from backend.services import known_devices

    monkeypatch.setattr(known_devices, "tell_person", lambda *a, **k: None)
    headers, user = _signed_in("ax_den")
    uid = user["id"]
    known_devices.note_signin(uid, "192.0.2.30", "Mozilla/5.0 Firefox/133.0")  # Firefox is known
    phones = [create_user_session(uid, "ax_den", ip="192.0.2.31", user_agent=PHONE) for _ in range(2)]
    ids = [hashlib.sha256(t.encode("utf-8")).hexdigest() for t in phones]
    # the second phone (the same make as the first) is the sign-in the record is about
    assert known_devices.signed_in(user, "192.0.2.31", PHONE, "password", session=ids[1]) is True
    with users_db_session() as conn:
        said = json.loads(
            conn.execute(
                "SELECT details_json FROM security_audit_log WHERE event_type = 'auth.login.new_device'"
            ).fetchone()[0]
        )
    assert said["session"] == ids[1][: known_devices.SESSION_PART]
    look = client.get("/api/activity/mine/attention", headers=headers).json()["new_devices"]
    assert [d["session"] for d in look] == [ids[1]]

    assert client.delete(f"/api/auth/sessions/{ids[1]}", headers=headers).status_code == 200
    left = _sessions_of(uid)
    assert ids[1] not in left and ids[0] in left and len(left) == 2  # the other phone and this browser stay
    with users_db_session() as conn:
        row = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE event_type = 'auth.session.revoked'"
        ).fetchone()
    assert json.loads(row[0])["device"] == known_devices.describe(PHONE)  # the device signed out, by name
    assert client.get("/api/activity/mine/attention", headers=headers).json()["new_devices"][0]["session"] == ""


def test_a_short_or_wildcard_session_id_signs_out_nothing(client):
    headers, user = _signed_in("ax_jo2")
    create_user_session(user["id"], "ax_jo2", ip="192.0.2.32", user_agent=PHONE)
    before = _sessions_of(user["id"])
    for bad in ("a", "%25", "abc", "zzzzzzzzzzzzzzzz"):
        assert client.delete(f"/api/auth/sessions/{bad}", headers=headers).status_code == 400, bad
    assert _sessions_of(user["id"]) == before


def test_two_wrong_passwords_are_not_a_problem_and_others_see_nothing_of_mine(client):
    headers, user = _signed_in("ax_alex")
    for n in range(2):
        _security(NOW - 10 - n, "auth.login.failure", user["id"], "ax_alex", status="failure")
    other, _o = _signed_in("ax_jo")
    assert client.get("/api/activity/mine/attention", headers=headers).json()["wrong_passwords"] is None
    assert client.get("/api/activity/mine/attention", headers=other).json() == {
        "new_devices": [],
        "wrong_passwords": None,
    }


def test_a_kids_list_has_no_addresses_or_devices(client):
    headers, user = _signed_in("ax_kid", role="kid")
    _security(NOW - 10, "auth.login.new_device", user["id"], "ax_kid", details={"device": "Safari on iPad"})
    _security(NOW - 20, "auth.login.success", user["id"], "ax_kid")
    items = client.get("/api/activity/mine", headers=headers).json()["items"]
    assert items and all(i["address"] == "" and i["device"] == "" for i in items)
    assert client.get("/api/activity/mine/attention", headers=headers).json()["new_devices"][0]["address"] == ""
    counts = client.get("/api/activity/mine/summary", headers=headers).json()["counts"]
    assert counts["signins"] == 2 and counts["new_devices"] == 1


def test_this_week_counts_the_household(client, auth_headers):
    _security(NOW - 10, "auth.login.failure", "u_jo", "jo", status="failure")
    _security(NOW - 20, "auth.login.success", "u_jo", "jo")
    _change(NOW - 30, "/api/storage/pools")
    _file(NOW - 40, "delete", "/mnt/user/Shared/a.pdf")
    _change(NOW - 9 * 86400, "/api/storage/pools")  # older than a week
    with users_db_session() as conn:  # the admin's own sign-in for the test
        conn.execute("DELETE FROM security_audit_log WHERE actor_username = 'admin'")
    counts = client.get("/api/activity/summary", headers=auth_headers).json()["counts"]
    assert counts["signins"] == 2 and counts["failed_signins"] == 1
    assert counts["storage"] == 1 and counts["files"] == 1


def test_activity_for_me_settings_follow_the_account(client):
    headers, _u = _signed_in("ax_pref")
    prefs = {"open": "household", "times": "exact", "ok": ["s:4", "w:9"]}
    # the e-mail about a new device is the Notification Center's Sign-ins tick now: an old page's switch is ignored
    r = client.put("/api/auth/me/preferences", json={"activity": {**prefs, "mail_new_device": True}}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["preferences"]["activity"] == prefs
    assert (
        client.put("/api/auth/me/preferences", json={"activity": {"open": "all"}}, headers=headers).status_code == 422
    )


def test_a_new_device_mails_only_people_who_asked(monkeypatch):
    from backend.services import known_devices

    _h, user = _signed_in("ax_mail")
    sent = []
    monkeypatch.setattr(
        "backend.services.notifications.notify_person", lambda name, *a, **kw: sent.append((name, kw)) or True
    )
    assert known_devices.wants_mail("ax_mail") is False
    from backend.users_db import update_user_profile

    update_user_profile(user["id"], preferences={"activity": {"mail_new_device": True}})
    assert known_devices.wants_mail("ax_mail") is False  # Activity's old switch counts no more
    update_user_profile(user["id"], preferences={"notif": {"apps": {"signins": {"email": True}}}})
    assert known_devices.wants_mail("ax_mail") is True
    assert known_devices.mail_person("ax_mail", {"device": "Firefox on Android", "ip": "198.51.100.9"}) is True
    assert sent[0][0] == "ax_mail" and sent[0][1]["text"]["title_key"] == "alert.new_device.title"
    sent.clear()

    class _Now:  # the push and the mail run at once, not in a thread
        def __init__(self, target, **_kw):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(known_devices.threading, "Thread", _Now)
    monkeypatch.setattr("backend.services.web_push.notify", lambda *a, **kw: None)
    known_devices.tell_person("ax_mail", "Firefox on Android", "198.51.100.9")
    assert [s[0] for s in sent] == ["ax_mail"]
