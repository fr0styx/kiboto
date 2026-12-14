"""Notification Center part 2 (notifcv-b): pushes per device of the Kiboto app (paused, kept until the
app checks in), a kid's phone an adult adds, Files' own kinds and Backup's failures only, the daily
summary at each person's hour in their own zone, and the one switch for the new-device e-mail."""

import time

import pytest

from backend.services import notif_held, notif_prefs, notifications, push_queue, share_news, web_push
from backend.users_db import create_user, get_user_by_username, update_user_profile, users_db_session

PASSWORD = "GoodPass123!"
NOW = 1_797_246_400.0  # 14 Dec 2026, a Monday, 11:06:40 UTC


@pytest.fixture
def files(monkeypatch, tmp_path):
    monkeypatch.setattr(push_queue, "QUEUE_FILE", str(tmp_path / "queue.json"))
    monkeypatch.setattr(web_push, "SUBS_FILE", str(tmp_path / "subs.json"))
    monkeypatch.setattr(notif_prefs, "HELD_FILE", str(tmp_path / "held.json"))
    monkeypatch.setattr(notif_prefs, "SIGNIN_MAIL_MARKER", str(tmp_path / "moved.json"))
    return tmp_path


@pytest.fixture
def people(files):
    made = []

    def make(name, role, prefs=None):
        user = get_user_by_username(name) or create_user(name, name.title(), PASSWORD, role_id=role)
        update_user_profile(user["id"], preferences=prefs or {})
        made.append(user["id"])
        return get_user_by_username(name)

    yield make
    for uid in made:
        update_user_profile(uid, preferences={})


def _sub(user, n, **more):
    endpoint = f"https://push.example/{user}/{n}"
    return endpoint, {
        "user": user,
        "p256dh": "k",
        "auth": "a",
        "ua": "Mozilla/5.0 (iPhone) Safari/605.1",
        "created": 5.0,
        **more,
    }


def _subs(*entries):
    web_push._save_subs(dict(entries))


def _login(client, name):
    r = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# --- the queue per device ---------------------------------------------------------------------------


def test_a_device_keeps_at_most_thirty_for_a_week(files):
    for i in range(35):
        push_queue.put("d1", {"id": str(i), "title": f"T{i}", "ts": NOW, "extra": "x"}, now=NOW)
    assert push_queue.waiting(NOW) == {"d1": push_queue.QUEUE_MAX}
    push_queue.put("d2", {"id": "old", "ts": NOW - push_queue.KEEP_S - 1}, now=NOW)
    assert push_queue.take("d2", NOW) == []  # older than a week
    got = push_queue.take("d1", NOW)
    assert [m["title"] for m in got][:2] == ["T5", "T6"] and "extra" not in got[0]
    assert push_queue.take("d1", NOW) == [] and push_queue.waiting(NOW) == {}
    push_queue.put("d3", {"id": "a", "ts": NOW}, now=NOW)
    push_queue.drop(["d3"])
    assert push_queue.waiting(NOW) == {}


def test_what_a_push_service_does_not_take_waits_for_the_app(people, monkeypatch):
    people("nb_ann", "share_user")
    ok, gone, down = _sub("nb_ann", 1), _sub("nb_ann", 2), _sub("nb_ann", 3)
    _subs(ok, gone, down)
    status = {ok[0]: 201, gone[0]: 410, down[0]: 503}
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **_kw: status[sub["endpoint"]])
    web_push.notify("Hello", "there", users=["nb_ann"], kind=web_push.TEST)
    waiting = push_queue.waiting()
    assert waiting == {web_push.device_id(down[0]): 1}  # only the one whose push service failed
    assert [s["endpoint"] for s in web_push.subscriptions("nb_ann")] == [ok[0], down[0]]  # the dead one went
    msg = push_queue.take(web_push.device_id(down[0]))[0]
    assert msg["title"] == "Hello" and len(msg["id"]) == 12


def test_a_paused_device_gets_nothing_and_keeps_nothing(people, monkeypatch):
    people("nb_bo", "share_user")
    a, b = _sub("nb_bo", 1), _sub("nb_bo", 2)
    _subs(a, b)
    dev_b = web_push.device_id(b[0])
    push_queue.put(dev_b, {"id": "1", "ts": time.time()})
    assert web_push.set_paused(dev_b, "nb_bo", True) and not web_push.set_paused(dev_b, "someone_else", True)
    assert push_queue.waiting() == {}
    sent = []
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **_kw: sent.append(sub["endpoint"]) or 500)
    web_push.notify("t", "b", users=["nb_bo"])
    assert sent == [a[0]] and list(push_queue.waiting()) == [web_push.device_id(a[0])]
    assert web_push.set_paused(dev_b, "nb_bo", False)
    assert "paused" not in web_push._load_subs()[b[0]]


def test_subscribing_again_keeps_the_devices_own_settings(people, monkeypatch):
    monkeypatch.setattr(web_push, "valid_endpoint", lambda _e: True)
    endpoint = "https://push.example/x/1"
    web_push.subscribe("nb_kid0", {"endpoint": endpoint, "keys": {"p256dh": "AAAA", "auth": "BBBB"}})
    dev = web_push.device_id(endpoint)
    assert web_push.link_kid(dev, "nb_kid0", "nb_mum", True)
    web_push.subscribe("nb_kid0", {"endpoint": endpoint, "keys": {"p256dh": "CCCC", "auth": "DDDD"}})
    sub = web_push._load_subs()[endpoint]
    assert sub["p256dh"] == "CCCC" and sub["linked_by"] == "nb_mum"


def test_a_kids_phone_gets_only_calendar_and_shared_folders_once_an_adult_added_it(people, monkeypatch):
    people("nb_kid", "kid")
    people("nb_dad", "share_user")
    kid, dad = _sub("nb_kid", 1), _sub("nb_dad", 1)
    _subs(kid, dad)
    sent = []
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **_kw: sent.append(sub["user"]) or 201)
    for kind in ("calendar", "files_shared", "files", web_push.TEST, ""):
        web_push.notify("t", "b", users=["nb_kid", "nb_dad"], kind=kind)
    assert "nb_kid" not in sent  # not added yet: the bell only
    assert web_push.link_kid(web_push.device_id(kid[0]), "nb_kid", "nb_dad", True)
    for kind in ("calendar", "files_shared", "files", "backup", "signins", web_push.TEST):
        sent.clear()
        web_push.notify("t", "b", users=["nb_kid"], kind=kind)
        assert (sent == ["nb_kid"]) is (kind in ("calendar", "files_shared", web_push.TEST)), kind
    assert web_push.link_kid(web_push.device_id(kid[0]), "nb_kid", "nb_dad", False)
    sent.clear()
    web_push.notify("t", "b", users=["nb_kid"], kind="calendar")
    assert sent == []


def test_forgetting_a_person_drops_what_waits_for_their_devices(people):
    a = _sub("nb_gone", 1)
    _subs(a)
    push_queue.put(web_push.device_id(a[0]), {"id": "1", "ts": time.time()})
    assert web_push.forget_person("nb_gone") == 1 and push_queue.waiting() == {}


# --- the routes ----------------------------------------------------------------------------------------


def test_my_devices_pause_and_check_in(client, people):
    people("nb_cy", "share_user")
    people("nb_other", "share_user")
    mine, theirs = _sub("nb_cy", 1), _sub("nb_other", 1)
    _subs(mine, theirs)
    dev, other = web_push.device_id(mine[0]), web_push.device_id(theirs[0])
    push_queue.put(
        dev, {"id": "m1", "title": "Backup failed", "body": "x", "level": "error", "url": "/", "ts": time.time()}
    )
    h = _login(client, "nb_cy")
    listed = client.get("/api/push/devices", headers=h).json()
    assert listed == [
        {
            "id": dev,
            "ua": mine[1]["ua"],
            "created": 5.0,
            "endpoint_host": "push.example",
            "paused": False,
            "waiting": 1,
            "linked_by": "",
        }
    ]
    assert client.post("/api/push/check-in", json={"device": other}, headers=h).status_code == 404
    got = client.post("/api/push/check-in", json={"device": dev}, headers=h)
    assert got.status_code == 200, got.text
    assert [m["title"] for m in got.json()["messages"]] == ["Backup failed"]
    assert client.post("/api/push/check-in", json={"device": dev}, headers=h).json() == {"messages": []}
    assert client.post("/api/push/check-in", json={"device": "nope"}, headers=h).status_code == 422
    r = client.put(f"/api/push/devices/{dev}", json={"paused": True}, headers=h)
    assert r.json() == {"id": dev, "paused": True}
    assert client.get("/api/push/devices", headers=h).json()[0]["paused"] is True
    assert client.put(f"/api/push/devices/{other}", json={"paused": True}, headers=h).status_code == 404


def test_an_adult_adds_a_kids_phone_and_a_kid_cannot(client, people):
    people("nb_den", "kid")
    people("nb_sam", "share_user")
    people("nb_guest", "guest")
    phone = _sub("nb_den", 1)
    _subs(phone)
    dev = web_push.device_id(phone[0])
    adult, kid, guest = _login(client, "nb_sam"), _login(client, "nb_den"), _login(client, "nb_guest")
    assert client.get("/api/push/kids", headers=kid).status_code == 403
    assert client.get("/api/push/kids", headers=guest).status_code == 403
    kids = client.get("/api/push/kids", headers=adult).json()
    den = next(k for k in kids if k["username"] == "nb_den")
    assert den["display_name"] == "Nb_Den" and den["devices"][0]["id"] == dev and den["devices"][0]["linked_by"] == ""
    url = f"/api/push/kids/nb_den/devices/{dev}"
    assert client.put(url, json={"linked": True}, headers=kid).status_code == 403
    assert client.put("/api/push/kids/nb_sam/devices/" + dev, json={"linked": True}, headers=adult).status_code == 404
    r = client.put(url, json={"linked": True}, headers=adult)
    assert r.status_code == 200 and r.json() == {"username": "nb_den", "id": dev, "linked_by": "nb_sam"}
    assert web_push._load_subs()[phone[0]]["linked_by"] == "nb_sam"
    with users_db_session() as conn:
        row = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE event_type = 'push.kid_phone.added' ORDER BY id DESC"
        ).fetchone()
    assert row and "nb_den" in row[0]
    assert client.put(url, json={"linked": False}, headers=adult).json()["linked_by"] == ""
    assert "linked_by" not in web_push._load_subs()[phone[0]]
    assert client.put(url.replace(dev, "0" * 16), json={"linked": True}, headers=adult).status_code == 404


# --- the choices ---------------------------------------------------------------------------------------


def test_files_kinds_have_their_own_ticks_under_the_files_row():
    prefs = {"apps": {"files": {"phone": True, "email": True}}, "kinds": {"files_upload": {"phone": False}}}
    assert notif_prefs.app_of("files_shared") == "files" and notif_prefs.app_of("files_upload") == "files"
    assert notif_prefs.channel_on(prefs, "files", "phone", "files_shared")  # follows the Files row
    assert not notif_prefs.channel_on(prefs, "files", "phone", "files_upload")
    assert notif_prefs.channel_on(prefs, "files", "email", "files_upload")  # its own row says nothing of e-mail
    assert notif_prefs.decide(prefs, "files", "phone", "files_upload", "info", NOW) == "drop"


def test_backup_failures_only_drops_the_good_news_from_phone_and_mail():
    failed = {"backup": "failed", "apps": {"backup": {"email": True}}}
    assert notif_prefs.decide(failed, "backup", "phone", "backup", "info", NOW) == "drop"
    assert notif_prefs.decide(failed, "backup", "email", "backup", "normal", NOW) == "drop"
    assert notif_prefs.decide(failed, "backup", "phone", "backup", "error", NOW) == "send"
    assert notif_prefs.decide(failed, "backup", "bell", "backup", "info", NOW) == "send"
    assert notif_prefs.decide({"backup": "all"}, "backup", "phone", "backup", "info", NOW) == "send"


def test_the_summary_goes_at_the_persons_hour_in_their_zone():
    # 11:06 UTC is 06:06 in New York: an 07:00 summary there is 54 minutes away
    ny = {"summary": "daily", "summary_hour": 7, "tz": "America/New_York"}
    due = notif_prefs.release_at(ny, NOW)
    assert due - NOW == pytest.approx(54 * 60, abs=60)
    utc = {"summary": "daily", "summary_hour": 12, "tz": "UTC"}
    assert notif_prefs.release_at(utc, NOW) - NOW == pytest.approx(54 * 60, abs=60)
    assert notif_prefs.summary_hour({}) == 8 and notif_prefs.summary_hour({"summary_hour": 99}) == 8
    assert notif_prefs.summary_hour({"summary_hour": True}) == 8 and notif_prefs.summary_hour({"summary_hour": 0}) == 0
    assert notif_prefs.local_clock({"tz": "Nowhere/Else"}, NOW)[0] == notif_prefs.local_clock({}, NOW)[0]


def test_quiet_hours_follow_the_persons_zone():
    quiet = {"quiet": {"on": True, "start": "22:00", "end": "07:00"}}
    assert notif_prefs.quiet_now({**quiet, "tz": "America/New_York"}, NOW)  # 06:06 there
    assert not notif_prefs.quiet_now({**quiet, "tz": "Europe/Berlin"}, NOW)  # 12:06 there
    ends = notif_prefs.quiet_ends({**quiet, "tz": "America/New_York"}, NOW)
    assert ends - NOW == pytest.approx(54 * 60, abs=60)


def test_saved_choices_take_the_accounts_own_zone_and_skip_seeded_ones():
    user = {"preferences": {"timezone": "Asia/Tokyo", "notif": {"summary": "daily", "tz": "UTC"}}}
    assert notif_prefs.saved(user)["tz"] == "Asia/Tokyo"
    user["preferences"]["timezone"] = "auto"
    assert notif_prefs.saved(user)["tz"] == "UTC"
    assert notif_prefs.saved({"preferences": {"notif": {"apps": {}, "seeded": True}}}) is None


def test_the_new_choices_are_saved_and_checked(client, people):
    people("nb_ida", "share_user")
    h = _login(client, "nb_ida")
    body = {
        "notif": {
            "summary": "daily",
            "summary_hour": 19,
            "tz": "Europe/Paris",
            "backup": "failed",
            "kinds": {"files_shared": {"bell": True, "phone": False, "email": True}},
        }
    }
    r = client.put("/api/auth/me/preferences", json=body, headers=h)
    assert r.status_code == 200, r.text
    notif = r.json()["preferences"]["notif"]
    assert notif["summary_hour"] == 19 and notif["tz"] == "Europe/Paris" and notif["backup"] == "failed"
    assert notif["kinds"]["files_shared"]["email"] is True
    odd = client.put("/api/auth/me/preferences", json={"notif": {"tz": "Mars/Base"}}, headers=h)
    assert odd.json()["preferences"]["notif"]["tz"] == ""
    for bad in ({"summary_hour": 24}, {"kinds": {"backup": {}}}, {"backup": "sometimes"}):
        assert client.put("/api/auth/me/preferences", json={"notif": bad}, headers=h).status_code == 422


# --- one switch for the new-device e-mail --------------------------------------------------------------


def test_activitys_mail_switch_moves_once_into_the_signins_tick(people):
    people("nb_m1", "share_user", {"activity": {"times": "exact", "mail_new_device": True}})
    people("nb_m2", "superadmin", {"activity": {"mail_new_device": False}})
    people(
        "nb_m3", "share_user", {"activity": {"mail_new_device": True}, "notif": {"apps": {"signins": {"email": False}}}}
    )
    people("nb_m4", "share_user", {"activity": {"mail_new_device": True}, "notif": {"summary": "daily"}})
    assert notif_prefs.migrate_signin_mail() >= 4
    p1 = get_user_by_username("nb_m1")["preferences"]
    assert p1["activity"] == {"times": "exact"} and p1["notif"] == {
        "apps": {"signins": {"email": True}},
        "seeded": True,
    }
    assert notif_prefs.signin_mail("nb_m1") is True
    assert notif_prefs.saved(get_user_by_username("nb_m1")) is None  # nothing else of theirs changes
    assert "notif" not in get_user_by_username("nb_m2")["preferences"] and not notif_prefs.signin_mail("nb_m2")
    assert notif_prefs.signin_mail("nb_m3") is False  # what they set in the Center stays
    p4 = get_user_by_username("nb_m4")["preferences"]["notif"]
    assert p4 == {"summary": "daily", "apps": {"signins": {"email": True}}}
    before = {n: get_user_by_username(n)["preferences"] for n in ("nb_m1", "nb_m2", "nb_m3", "nb_m4")}
    notif_prefs.migrate_signin_mail()  # safe to run again
    assert {n: get_user_by_username(n)["preferences"] for n in before} == before


def test_the_move_runs_once_per_install(people, monkeypatch):
    people("nb_m5", "share_user", {"activity": {"mail_new_device": True}})
    assert notif_prefs.migrate_signin_mail_once() >= 1
    people("nb_m5", "share_user", {"activity": {"mail_new_device": True}})
    assert notif_prefs.migrate_signin_mail_once() == 0  # the marker says it ran
    assert notif_prefs.signin_mail("nobody-here") is False


# --- news about me: a folder shared with me, files through my upload link -----------------------------


def test_who_is_newly_given_a_folder():
    before = {"shares": {"Media": {"users": {"sam": "read", "den": "none"}}}}
    after = {
        "shares": {"Media": {"users": {"sam": "write", "den": "read", "ana": "write"}}, "New": {"users": {"x": "none"}}}
    }
    assert share_news.newly_given(before, after) == {"den": ["Media"], "ana": ["Media"]}
    assert share_news.newly_given({}, {"shares": {"Kids": {"users": {"den": "read"}}}}) == {"den": ["Kids"]}


def test_people_given_a_folder_are_told_by_name_never_the_one_who_shared(people, monkeypatch):
    people("nb_alex", "superadmin")
    told = []
    monkeypatch.setattr(
        notifications, "tell_about_me", lambda who, kind, title, msg, *a, **kw: told.append((who, kind, msg, kw))
    )
    assert share_news.tell({"nb_den": ["House projects"], "nb_alex": ["House projects"]}, "nb_alex") == ["nb_den"]
    who, kind, msg, kw = told[0]
    assert (who, kind) == ("nb_den", "files_shared") and msg == "Nb_Alex shared “House projects” with you."
    assert kw["text"]["msg_key"] == "alert.folder_shared.msg" and kw["url"] == "/#/files"


def test_changing_a_folders_people_tells_the_new_ones(client, auth_headers, monkeypatch):
    from backend.services import samba_engine

    monkeypatch.setattr(samba_engine, "refresh_access", lambda *a, **k: None)
    told = []
    monkeypatch.setattr(share_news, "tell", lambda given, by: told.append((given, by)) or list(given))
    body = {"default_level": "none", "shares": {"Media": {"default": "none", "users": {"nb_den": "read"}}}}
    r = client.put("/api/storage/share-access", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert told and told[0][0] == {"nb_den": ["Media"]}
    told.clear()
    assert client.put("/api/storage/share-access", json=body, headers=auth_headers).status_code == 200
    assert told == []  # nothing new


def test_news_about_me_follows_my_ticks_or_mails_as_before(people, monkeypatch, tmp_path):
    monkeypatch.setattr(notifications, "ROUTES_FILE", str(tmp_path / "routes.json"))
    pushed, mailed, old = [], [], []
    monkeypatch.setattr(web_push, "notify", lambda t, b, **kw: pushed.append(kw) or {"e": 201})
    monkeypatch.setattr(notifications, "_dispatch_apprise", lambda cfg, *a: mailed.append(cfg["email_to"]) or True)
    monkeypatch.setattr(notifications, "notify_person", lambda *a, **kw: old.append(a[0]) or True)
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {"smtp_host": "mail.example"})
    people("nb_jo", "share_user")
    assert notifications.tell_about_me("nb_jo", "files_shared", "T", "M") is True
    assert pushed[-1]["kind"] == "files_shared" and pushed[-1]["users"] == ["nb_jo"] and old == []
    notifications.tell_about_me("nb_jo", "files_upload", "T", "M", mail_without_choices=True)
    assert old == ["nb_jo"]  # no choices saved: the e-mail it always got
    people("nb_jo", "share_user", {"notif": {"kinds": {"files_upload": {"email": True}}}})
    update_user_profile(get_user_by_username("nb_jo")["id"], email="jo@example.org")
    assert notifications.tell_about_me("nb_jo", "files_upload", "T", "M") is True
    assert mailed == ["jo@example.org"]
    assert notifications.tell_about_me("", "files_upload", "T", "M") is False


def test_an_upload_links_maker_hears_once_per_batch(monkeypatch, tmp_path):
    from backend import state
    from backend.api.files import upload_links

    told = []
    monkeypatch.setattr(notifications, "tell_about_me", lambda who, kind, *a, **kw: told.append((who, kind, kw)))
    monkeypatch.setattr(state, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(upload_links, "in_a_home", lambda _p: False)
    item = {"created_by": "sam", "label": "Scans", "path": str(tmp_path), "last_received_at": time.time() - 3600}
    upload_links.note(item, "a.pdf", 10, "192.0.2.4")
    assert told[0][:2] == ("sam", "files_upload") and told[0][2]["mail_without_choices"] is False
    upload_links.note({**item, "last_received_at": time.time() - 30}, "b.pdf", 10, "192.0.2.4")
    assert len(told) == 1  # the same batch


def test_what_waited_goes_out_with_its_kind(people, monkeypatch):
    people("nb_leo", "kid")
    notif_prefs.hold(
        "nb_leo", {"title": "Swim", "body": "b", "level": "normal", "via": "push", "kind": "calendar", "until": 0}
    )
    pushed = []
    monkeypatch.setattr(web_push, "notify", lambda t, b, **kw: pushed.append(kw) or {})
    monkeypatch.setattr(notifications, "person_language", lambda _u: "en")
    notif_held.flush(NOW)
    assert pushed[0]["kind"] == "calendar" and pushed[0]["held"] is True
