"""Each person's own notification choices (Notification Center › Settings › For me, notifcv-a): per app
in the bell, on the phone and by e-mail; quiet hours that a failing drive, a power cut and a strange
sign-in still get through; one summary a day; what waits is sent once its time has come."""

import time

import pytest

from backend.services import notif_held, notif_prefs, notifications, web_push
from backend.users_db import create_user, get_user_by_username, update_user_profile

PASSWORD = "GoodPass123!"


def at(y, mo, d, h, mi):
    """A moment on the NAS's own clock (whatever the time zone the test runs in)."""
    return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))


# 13 Dec 2026 is a Sunday; 18 Dec a Friday
SUN_23 = at(2026, 12, 13, 23, 0)
MON_06 = at(2026, 12, 14, 6, 30)
FRI_23 = at(2026, 12, 18, 23, 0)
SAT_06 = at(2026, 12, 19, 6, 0)
NOON = at(2026, 12, 14, 12, 0)
QUIET = {"quiet": {"on": True, "start": "22:00", "end": "07:00", "days": "every"}}


@pytest.fixture
def people(monkeypatch, tmp_path):
    """Accounts made by a test lose their saved choices afterwards: another file's alert routes must
    not meet them."""
    monkeypatch.setattr(notif_prefs, "HELD_FILE", str(tmp_path / "held.json"))
    made = []

    def make(name, role, notif=None, email=""):
        user = get_user_by_username(name) or create_user(name, name.title(), PASSWORD, role_id=role)
        update_user_profile(user["id"], preferences={"notif": notif} if notif is not None else {}, email=email)
        made.append(user["id"])
        return get_user_by_username(name)

    yield make
    for uid in made:
        update_user_profile(uid, preferences={})


def test_each_kind_has_its_row():
    assert notif_prefs.app_of("smart") == "drives" and notif_prefs.app_of("storage") == "drives"
    assert notif_prefs.app_of("ups") == "power" and notif_prefs.app_of("container") == "apps"
    assert notif_prefs.app_of("security") == "signins" and notif_prefs.app_of("calendar") == "calendar"
    assert notif_prefs.app_of("something new") == "other" and notif_prefs.app_of("") == ""


def test_a_row_nobody_changed_is_in_the_bell_and_on_the_phone_and_kib_only_in_the_bell():
    assert notif_prefs.channel_on({}, "backup", "bell") and notif_prefs.channel_on({}, "backup", "phone")
    assert not notif_prefs.channel_on({}, "backup", "email")
    prefs = {"apps": {"kib": {"bell": True, "phone": True, "email": True}, "backup": {"phone": False}}}
    assert not notif_prefs.channel_on(prefs, "kib", "phone") and not notif_prefs.channel_on(prefs, "kib", "email")
    assert not notif_prefs.channel_on(prefs, "backup", "phone") and notif_prefs.channel_on(prefs, "backup", "bell")


def test_quiet_hours_are_off_unless_turned_on_and_span_midnight():
    assert not notif_prefs.quiet_now({}, SUN_23) and not notif_prefs.quiet_now(None, SUN_23)
    assert notif_prefs.quiet_now(QUIET, SUN_23) and notif_prefs.quiet_now(QUIET, MON_06)
    assert not notif_prefs.quiet_now(QUIET, NOON)
    same = {"quiet": {"on": True, "start": "07:00", "end": "07:00"}}
    assert not notif_prefs.quiet_now(same, NOON)  # no window at all
    day = {"quiet": {"on": True, "start": "09:00", "end": "17:00"}}
    assert notif_prefs.quiet_now(day, NOON) and not notif_prefs.quiet_now(day, SUN_23)


def test_school_nights_are_sunday_to_thursday_evenings():
    school = {"quiet": {**QUIET["quiet"], "days": "school"}}
    assert notif_prefs.quiet_now(school, SUN_23) and notif_prefs.quiet_now(school, MON_06)
    assert not notif_prefs.quiet_now(school, FRI_23) and not notif_prefs.quiet_now(school, SAT_06)


def test_urgent_things_always_get_through():
    for kind, level in [("ups", "warning"), ("security", "warning"), ("signins", "warning"), ("smart", "critical")]:
        assert notif_prefs.always_through(kind, level)
        assert notif_prefs.decide(QUIET, notif_prefs.app_of(kind), "phone", kind, level, SUN_23) == "send"
    assert not notif_prefs.always_through("smart", "warning")
    assert notif_prefs.decide(QUIET, "drives", "phone", "smart", "warning", SUN_23) == "hold"
    assert notif_prefs.decide(QUIET, "backup", "email", "backup", "error", SUN_23) == "drop"  # not ticked


def test_a_daily_summary_holds_all_but_urgent_ones_until_eight():
    daily = {"summary": "daily"}
    assert notif_prefs.decide(daily, "backup", "phone", "backup", "warning", NOON) == "hold"
    assert notif_prefs.decide(daily, "backup", "phone", "backup", "error", NOON) == "send"
    assert notif_prefs.release_at(daily, NOON) == at(2026, 12, 15, 8, 0)
    assert notif_prefs.release_at(QUIET, SUN_23) == at(2026, 12, 14, 7, 0)
    assert notif_prefs.release_at(QUIET, NOON) == NOON  # not quiet: at once


def test_held_messages_wait_and_go_once_due_and_not_quiet(people, monkeypatch):
    people("nc_ana", "superadmin", notif=QUIET)
    notif_prefs.hold("nc_ana", {"title": "A", "body": "a", "via": "push", "until": MON_06})
    assert notif_prefs.waiting("nc_ana") == 1
    assert notif_prefs.take_due(SUN_23) == {}  # not due yet
    assert notif_prefs.take_due(MON_06) == {}  # due, but it is still her quiet time
    due = notif_prefs.take_due(at(2026, 12, 14, 7, 5))
    assert [i["title"] for i in due["nc_ana"]] == ["A"] and notif_prefs.waiting("nc_ana") == 0


def test_a_person_keeps_at_most_fifty(people):
    for i in range(55):
        notif_prefs.hold("nc_many", {"title": str(i), "until": 0})
    assert notif_prefs.waiting("nc_many") == notif_prefs.HELD_MAX


def test_pushes_follow_each_persons_phone_tick_and_quiet_time(people, monkeypatch):
    people("nc_adm", "superadmin")  # chose nothing: an admin gets the household's pushes, as before
    people("nc_sam", "share_user")  # chose nothing and is not an admin: not the household's
    people("nc_alex", "share_user", notif={"apps": {"backup": {"phone": True}}})  # ticked it
    people("nc_den", "superadmin", notif={"apps": {"backup": {"phone": False}}})  # unticked it
    people("nc_jo", "superadmin", notif=QUIET)
    monkeypatch.setattr(notif_prefs.time, "time", lambda: SUN_23)
    names = ["nc_adm", "nc_sam", "nc_alex", "nc_den", "nc_jo"]
    msg = {"title": "Backup failed", "body": "x", "level": "error", "url": "/"}
    got = notif_prefs.push_audience(names, "backup", "warning", msg, explicit=False)
    assert got == ["nc_adm", "nc_alex"]
    assert notif_prefs.waiting("nc_jo") == 1  # in the morning
    # a reminder to one person goes to them, unless they unticked it
    people("nc_kim", "kid", notif={"apps": {"calendar": {"phone": False}}})
    assert notif_prefs.push_audience(["nc_sam"], "calendar", "normal", msg, explicit=True) == ["nc_sam"]
    assert notif_prefs.push_audience(["nc_kim"], "calendar", "normal", msg, explicit=True) == []


def test_web_push_with_a_kind_asks_the_choices(people, monkeypatch):
    people("nc_adm2", "superadmin")
    people("nc_ann", "share_user")
    subs = [
        {"user": "nc_adm2", "endpoint": "https://push.example/a"},
        {"user": "nc_ann", "endpoint": "https://push.example/b"},
    ]
    monkeypatch.setattr(web_push, "subscriptions", lambda username=None: subs)
    sent = []
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **_kw: sent.append(sub["user"]) or 201)
    assert web_push.notify("t", "b", level="warning", kind="backup") == {"https://push.example/a": 201}
    assert sent == ["nc_adm2"]
    sent.clear()
    web_push.notify("t", "b", users=["nc_ann"], kind="files")  # about her own space
    assert sent == ["nc_ann"]


def test_household_alerts_on_own_ways_follow_the_ticks_and_wait_in_quiet_time(people, monkeypatch, tmp_path):
    monkeypatch.setattr(notifications, "ROUTES_FILE", str(tmp_path / "routes.json"))
    sent = []
    monkeypatch.setattr(
        notifications, "_dispatch_ntfy", lambda cfg, *a: sent.append(("ntfy", cfg["ntfy_topic"])) or True
    )
    monkeypatch.setattr(
        notifications, "_dispatch_apprise", lambda cfg, *a: sent.append(("mail", cfg["email_to"])) or True
    )
    people("nc_mia", "superadmin", notif={"apps": {"backup": {"phone": True, "email": True}}}, email="mia@example.org")
    notifications.set_route("nc_mia", ntfy_topic="mia-phone")
    monkeypatch.setattr(notif_prefs.time, "time", lambda: NOON)
    assert notifications._route_to_people({"smtp_host": "mail.example"}, "Backup", "failed", "error", "backup") == [
        "nc_mia"
    ]
    assert sent == [("ntfy", "mia-phone"), ("mail", "mia@example.org")]  # her account's address
    sent.clear()
    people("nc_mia", "superadmin", notif={**QUIET, "apps": {"backup": {"email": True}}}, email="mia@example.org")
    monkeypatch.setattr(notif_prefs.time, "time", lambda: SUN_23)
    notifications._route_to_people({"smtp_host": "mail.example"}, "Backup", "failed", "warning", "backup")
    assert sent == [] and notif_prefs.waiting("nc_mia") == 2  # phone and e-mail wait for 07:00
    # nothing ticked: nothing sent, and nobody counted
    people("nc_mia", "superadmin", notif={"apps": {"backup": {"phone": False, "email": False}}})
    assert notifications._route_to_people({}, "Backup", "failed", "warning", "backup") == []


def test_what_waited_goes_out_as_one_summary(people, monkeypatch):
    people("nc_leo", "superadmin")
    for i in range(12):
        notif_prefs.hold("nc_leo", {"title": f"T{i}", "body": "b", "level": "warning", "via": "push", "until": 0})
    notif_prefs.hold("nc_leo", {"title": "Mail", "body": "m", "level": "info", "via": "email", "to": "leo@example.org"})
    pushed, mailed = [], []
    monkeypatch.setattr(web_push, "notify", lambda title, body, **kw: pushed.append((title, body, kw)) or {})
    monkeypatch.setattr(
        notifications, "_dispatch_apprise", lambda cfg, title, body, level: mailed.append(title) or True
    )
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {"smtp_host": "mail.example"})
    monkeypatch.setattr(notifications, "person_language", lambda _u: "en")
    assert notif_held.flush(NOON) == {"nc_leo": 2}
    title, body, kw = pushed[0]
    assert title == "Alerts that waited for you: 12" and kw["users"] == ["nc_leo"] and kw["level"] == "warning"
    assert body.splitlines()[0] == "- T0" and body.splitlines()[-1] == "And 2 more in the bell."
    assert mailed == ["Mail"]  # one message goes as it was
    assert notif_held.flush(NOON) == {}


def test_a_summary_in_german():
    items = [{"title": "A"}, {"title": "B"}]
    assert notif_held.summary(items, "de")[0] == "Meldungen, die auf Sie gewartet haben: 2"


def test_choices_are_saved_with_the_account_and_checked(client, people):
    people("nc_ida", "share_user")
    r = client.post("/api/auth/login", json={"username": "nc_ida", "password": PASSWORD})
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    body = {"notif": {"apps": {"files": {"bell": True, "phone": False, "email": True}}, "quiet": {"on": True}}}
    saved = client.put("/api/auth/me/preferences", json=body, headers=h)
    assert saved.status_code == 200, saved.text
    notif = saved.json()["preferences"]["notif"]
    assert notif["quiet"] == {"on": True, "start": "22:00", "end": "07:00", "days": "every", "until": 0}
    assert notif["summary"] == "each" and notif["apps"]["files"]["email"] is True
    bad = client.put("/api/auth/me/preferences", json={"notif": {"apps": {"nonsense": {}}}}, headers=h)
    assert bad.status_code in (400, 422)
    late = client.put("/api/auth/me/preferences", json={"notif": {"quiet": {"start": "25:00"}}}, headers=h)
    assert late.status_code in (400, 422)


def test_write_them_in_my_language_or_another(people, monkeypatch):
    people("nc_eva", "share_user", notif={"lang": "fr"})
    assert notifications.person_language("nc_eva") == "fr"
    people("nc_eva", "share_user", notif={"lang": ""})
    monkeypatch.setattr(notifications, "alert_language", lambda: "es")
    assert notifications.person_language("nc_eva") in ("en", "de", "es", "fr", "zh")
    assert notif_prefs.language_of("nobody-at-all") == ""


def test_send_me_a_test_reaches_only_my_own_ways(client, people, monkeypatch, tmp_path):
    monkeypatch.setattr(notifications, "ROUTES_FILE", str(tmp_path / "routes.json"))
    people("nc_ola", "share_user", email="ola@example.org")
    notifications.set_route("nc_ola", ntfy_topic="ola-phone")
    calls = []
    monkeypatch.setattr(web_push, "notify", lambda title, body, **kw: calls.append(("push", kw["users"])) or {"e": 201})
    monkeypatch.setattr(
        notifications, "_dispatch_ntfy", lambda cfg, *a: calls.append(("ntfy", cfg["ntfy_topic"])) or True
    )
    monkeypatch.setattr(
        notifications, "_dispatch_apprise", lambda cfg, *a: calls.append(("mail", cfg["email_to"])) or False
    )
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {"smtp_host": "mail.example"})
    r = client.post("/api/auth/login", json={"username": "nc_ola", "password": PASSWORD})
    res = client.post(
        "/api/notifications/notifications/me/test", headers={"Authorization": f"Bearer {r.json()['token']}"}
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"sent": {"phone": True, "ntfy": True, "email": False}}
    assert calls == [("push", ["nc_ola"]), ("ntfy", "ola-phone"), ("mail", "ola@example.org")]


def test_a_failed_backup_names_its_job_for_try_again():
    from backend.services import backup_engine

    notice = backup_engine._backup_notice({"name": "Photos"}, "job-7", "pool", error="disk full")
    assert notice["text"]["params"]["job_id"] == "job-7"


def test_quiet_now_holds_until_its_moment_with_or_without_quiet_hours():
    now_only = {"quiet": {"on": False, "until": MON_06}}
    assert notif_prefs.quiet_now(now_only, SUN_23) and not notif_prefs.quiet_now(now_only, MON_06 + 60)
    assert notif_prefs.release_at(now_only, SUN_23) == MON_06
    both = {"quiet": {**QUIET["quiet"], "until": SUN_23 + 600}}
    assert notif_prefs.release_at(both, SUN_23) == at(2026, 12, 14, 7, 0)  # the night goes on after it
    assert notif_prefs.quiet_until({"quiet": {"until": "soon"}}) == 0.0
