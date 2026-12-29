"""notifui-2: a person silences one alert about one thing, for a while or until they turn it back on. It
is then no push, no ntfy and no e-mail of theirs, in quiet hours and on a retry too; everybody else and
the household's channels hear of it as before, it stays in the log, and a worse one comes through."""

import time

import pytest

from backend import event_groups, event_store, state, users_db
from backend.services import (
    drive_alerts,
    known_devices,
    monitor_alerts,
    my_news,
    my_silences,
    notif_held,
    notif_prefs,
    notifications,
    pool_alerts,
    security_alerts,
    silences,
    web_push,
)
from backend.state import Z_STATE, event_text
from backend.users_db import create_user, get_user_by_username, update_user_profile
from tests.test_set13_event_store import log  # noqa: F401  (the event log on a store of its own)

PASSWORD = "GoodPass123!"
DAY = 86400
API = "/api/notifications/notifications/me/silenced"


@pytest.fixture
def home(monkeypatch, tmp_path, log):  # noqa: F811
    """Three administrators (sam, ida, jo) with a phone, sam with ntfy and e-mail as well, and what was
    sent to whom. The household's own ntfy is on."""
    clock = {"t": time.time()}
    monkeypatch.setattr(state.time, "time", lambda: clock["t"])  # time.time of every module
    for name, where in [
        ("HELD_FILE", notif_prefs),
        ("ROUTES_FILE", notifications),
        ("OUTBOX_FILE", notifications),
        ("DIGEST_FILE", notifications),
        ("FEED_FILE", my_news),
    ]:
        monkeypatch.setattr(where, name, str(tmp_path / f"{name}.json"))
    monkeypatch.setattr(notifications, "_alert_history", {})
    monkeypatch.setattr(notifications, "_logged", {})
    cfg = {"enabled": True, "unraid_notify": False, "ntfy_enabled": True, "ntfy_topic": "house", "smtp_host": "m.test"}
    monkeypatch.setattr(notifications, "load_notification_config", lambda: dict(cfg))
    monkeypatch.setattr(notifications, "person_language", lambda _u: "en")
    monkeypatch.setattr(notifications, "alert_language", lambda: "en")
    sent = []
    monkeypatch.setattr(
        notifications, "_dispatch_ntfy", lambda c, *a: sent.append(("ntfy", c["ntfy_topic"], a[0])) or True
    )
    monkeypatch.setattr(
        notifications, "_dispatch_apprise", lambda c, *a: sent.append(("mail", c["email_to"], a[0])) or True
    )
    subs = [{"user": f"ns_{n}", "endpoint": f"https://push.example/{n}"} for n in ("sam", "ida", "jo", "kim")]
    monkeypatch.setattr(web_push, "subscriptions", lambda username=None: subs)
    monkeypatch.setattr(web_push, "device_gets", lambda *a, **kw: True)
    monkeypatch.setattr(
        web_push, "send", lambda sub, msg, **kw: sent.append(("push", sub["user"], msg["title"])) or 201
    )
    made = []

    def person(name, role="superadmin", notif=None, email=""):
        user = get_user_by_username(name)
        if user is None:
            user = create_user(name, name[3:].title(), PASSWORD, role_id=role)
            made.append(user["id"])
        update_user_profile(user["id"], preferences={"notif": notif} if notif else {}, email=email, status="active")

    person("ns_sam", notif={"apps": {"apps": {"phone": True, "email": True}}}, email="sam@example.org")
    notifications.set_route("ns_sam", ntfy_topic="sam-phone")
    person("ns_ida")
    person("ns_jo")
    person("ns_kim", role="kid")
    yield type("Home", (), {"sent": sent, "clock": clock, "cfg": cfg, "person": staticmethod(person)})
    with users_db.users_db_session() as conn:  # an administrator left behind would be the household's first one
        conn.executemany("DELETE FROM users WHERE id = ?", [(uid,) for uid in made])
    for uid in made:
        users_db._evict_user_caches(uid)


def _app_crashed(app="Jellyfin", level="error"):
    text = notifications.alert_text("app_crashed", name=app)
    return notifications.send_notification(f"{app} stopped", "exit 1", level=level, event_type="container", text=text)


def _group(app="Jellyfin"):
    return next(e["group"] for e in reversed(Z_STATE.event_log) if app in e["title"])


def _to(home, name):
    """Who got something: over which way."""
    got = [(way, who) for way, who, _t in home.sent]
    home.sent.clear()
    return sorted(way for way, who in got if who in (f"ns_{name}", f"{name}-phone", f"{name}@example.org", name))


# ---- what one silence covers


def test_a_silenced_alert_reaches_none_of_that_persons_ways_and_everybody_elses(home):
    _app_crashed()
    assert {w for w, *_ in home.sent} == {"push", "ntfy", "mail"} and (
        "push",
        "ns_sam",
        "Jellyfin stopped",
    ) in home.sent
    home.sent.clear()
    my_silences.silence("ns_sam", _group(), "day")
    _app_crashed()
    assert sorted(home.sent) == [
        ("ntfy", "house", "Jellyfin stopped"),  # the household's own channel
        ("push", "ns_ida", "Jellyfin stopped"),
        ("push", "ns_jo", "Jellyfin stopped"),
    ]
    assert len([e for e in Z_STATE.event_log if "Jellyfin" in e["title"]]) >= 1  # still in History
    assert sum(e.get("count", 1) for e in Z_STATE.event_log) == 2


def test_another_app_is_another_alert(home):
    _app_crashed()
    _app_crashed("Immich")
    my_silences.silence("ns_sam", _group(), "ever")
    home.sent.clear()
    _app_crashed("Immich")
    assert _to(home, "sam") == ["mail", "ntfy", "push"]


def test_what_gets_worse_comes_through(home):
    def pool_full(level, pct):
        text = {"kind": "pool.pool_full", "params": {"pool": "tank", "id": "pool:tank:full"}}
        notifications.send_notification(f"tank is {pct} full", "x", level=level, event_type="storage", text=text)

    pool_full("warning", 86)
    group = Z_STATE.event_log[-1]["group"]
    my_silences.silence("ns_ida", group, "ever")
    home.sent.clear()
    pool_full("warning", 88)
    assert _to(home, "ida") == []
    pool_full("critical", 96)
    assert _to(home, "ida") == ["push"]


def test_an_error_that_turns_critical_comes_through_and_a_critical_one_silenced_holds(home):
    entry = {"level": "error", "title": "t", "message": "m", "details": event_text("copy_failed", error="disk")}
    worse = {**entry, "level": "critical"}
    assert event_groups.group_of(entry) == event_groups.group_of(worse)
    group = event_groups.group_of(entry)
    now = time.time()
    at = {"at": now, "until": 0}
    error = {"preferences": {"silenced": {group: {**at, "rank": 2}}}}
    critical = {"preferences": {"silenced": {group: {**at, "rank": 3}}}}
    assert silences.holds(error, silences.mark_of(entry)) and not silences.holds(error, silences.mark_of(worse))
    assert silences.holds(critical, silences.mark_of(entry)) and silences.holds(critical, silences.mark_of(worse))
    assert not silences.holds(critical, None) and not silences.holds(None, silences.mark_of(entry))


# ---- how long


def test_it_ends_by_itself_and_before_its_time_when_turned_back_on(home):
    _app_crashed()
    my_silences.silence("ns_ida", _group(), "day")
    home.clock["t"] += DAY - 60
    home.sent.clear()
    _app_crashed()
    assert _to(home, "ida") == []
    home.clock["t"] += 120
    _app_crashed()
    assert _to(home, "ida") == ["push"]
    my_silences.silence("ns_ida", _group(), "ever")
    home.clock["t"] += 400 * DAY
    _app_crashed()
    assert _to(home, "ida") == []
    assert my_silences.tell_again("ns_ida", _group()) == {}
    _app_crashed()
    assert _to(home, "ida") == ["push"]


@pytest.mark.parametrize(
    ("event_type", "level", "capped"),
    [
        ("smart", "critical", True),
        ("smart", "warning", False),
        ("storage", "critical", True),
        ("storage", "warning", False),
        ("ups", "warning", True),
        ("security", "warning", True),
        ("temp", "critical", False),
        ("container", "error", False),
    ],
)
def test_the_four_serious_ones_are_silent_for_a_week_at_most(home, event_type, level, capped):
    notifications.send_notification("Something", "happened", level=level, event_type=event_type)
    entry = Z_STATE.event_log[-1]
    assert bool(event_groups.grouped(entry).get("week")) is capped
    if not capped:
        assert my_silences.silence("ns_ida", entry["group"], "ever")[entry["group"]]["until"] == 0
        return
    with pytest.raises(my_silences.TooLong):
        my_silences.silence("ns_ida", entry["group"], "ever")
    assert my_silences.silence("ns_ida", entry["group"], "week")


def test_a_silence_written_past_the_week_does_not_hold_past_it(home):
    """Whatever stands in the account: a restored backup, an older version's choice."""
    now = time.time()
    user = {"username": "x", "preferences": {"silenced": {"g": {"at": now - 8 * DAY, "until": 0, "rank": 3}}}}
    assert silences.holds(user, {"group": "g", "rank": 3, "week": False}, now)
    assert not silences.holds(user, {"group": "g", "rank": 3, "week": True}, now)
    user["preferences"]["silenced"]["g"].update(week=True, at="soon")
    assert silences.of(user, now) == {}


def test_the_entries_written_without_an_alert_kind_know_it_too():
    for kind, level, week in [
        ("ups_shutdown", "critical", True),
        ("guard_alarm", "error", True),
        ("smart_failed", "error", True),
        ("pool.pool_degraded", "critical", True),
        ("drive_temp", "critical", False),
        ("copy_failed", "error", False),
    ]:
        assert event_groups.week_at_most({"level": level, "kind": kind, "details": {}}) is week, kind


# ---- the words that say which


def test_an_entry_says_what_a_silence_of_it_covers():
    app = {
        "level": "error",
        "title": "t",
        "message": "m",
        "details": notifications.alert_text("app_crashed", name="Den"),
    }
    assert event_groups.about(app) == {"about": "Den"}
    assert event_groups.about({"level": "error", "title": "t", "message": "m"}) == {"exact": True}
    cpu = {"level": "critical", "title": "t", "message": "m", "details": {"kind": "cpu_hot", "params": {"max": "85"}}}
    assert event_groups.about(cpu) == {}
    long = {"level": "error", "details": {"kind": "x", "params": {"name": "n" * 80}}}
    assert len(event_groups.about(long)["about"]) == 60
    assert "about" not in event_groups.grouped({**app, "level": "info"})  # news makes no card


# ---- messages that wait


def test_what_waits_for_the_morning_is_dropped_when_it_was_silenced_meanwhile(home):
    until = home.clock["t"] + 3600
    home.person("ns_ida", notif={"quiet": {"on": False, "until": until}})
    _app_crashed()
    assert notif_prefs.waiting("ns_ida") == 1
    my_silences.silence("ns_ida", _group(), "day")
    home.sent.clear()
    assert notif_held.flush(until + 60).get("ns_ida", 0) == 0
    assert _to(home, "ida") == []


def test_a_retry_leaves_out_who_silenced_it_meanwhile(home, monkeypatch):
    home.cfg["enabled"] = False  # phones only
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **kw: 503)
    monkeypatch.setattr(web_push.push_queue, "put", lambda *a: None)
    assert _app_crashed()["reason"] == "queued for retry"
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **kw: home.sent.append(("push", sub["user"], "")) or 201)
    home.sent.clear()
    my_silences.silence("ns_ida", _group(), "day")
    assert notifications.retry_outbox(home.clock["t"] + 120)["sent"] == ["Jellyfin stopped"]
    assert {who for _w, who, _t in home.sent} == {"ns_sam", "ns_jo"}


def test_silenced_by_everybody_is_no_alert_that_could_not_be_sent(home):
    home.cfg["enabled"] = False
    _app_crashed()
    for name in ("ns_sam", "ns_ida", "ns_jo"):
        my_silences.silence(name, _group(), "day")
    res = _app_crashed()
    assert res["dispatched"] is False and res["channels"] == {} and notifications._outbox() == []


# ---- a person's own news and sign-ins


def test_files_that_came_in_are_written_as_read_and_not_pushed(home):
    text = notifications.alert_text("files_home", size="2,048", folder="Scans")
    for _ in range(2):
        home.clock["t"] += 60
        notifications.tell_about_me("ns_kim", "files_upload", "Files received", "2 files", text=text)
        if not my_news.mine("ns_kim")[0]["read"]:
            group = my_news.mine("ns_kim")[0]["group"]
            assert my_silences.silence("ns_kim", group, "ever")[group]["rank"] == 0
            home.sent.clear()
    assert [i["read"] for i in my_news.mine("ns_kim")] == [True, False]
    assert _to(home, "kim") == []
    assert my_silences.listed("ns_kim")[0]["since"] == 1


def test_a_new_device_is_silent_for_that_account_only(home, monkeypatch):
    monkeypatch.setattr(security_alerts.threading, "Thread", _AtOnce)
    monkeypatch.setattr(known_devices, "wants_mail", lambda _u: True)
    mails = []
    monkeypatch.setattr(known_devices, "mail_person", lambda *a: mails.append(a))
    with pytest.raises(my_silences.TooLong):
        my_silences.silence("ns_sam", silences.NEW_DEVICE, "ever")
    my_silences.silence("ns_sam", silences.NEW_DEVICE, "week")
    known_devices.tell_person("ns_sam", "Firefox on Linux", "192.0.2.7")
    assert home.sent == [] and mails == []
    security_alerts.maybe_alert("auth.login.new_device", "success", "ns_sam", "192.0.2.7")
    assert "push" not in _to(home, "sam")
    security_alerts.maybe_alert("auth.login.new_device", "success", "ns_ida", "192.0.2.8")
    assert "push" in _to(home, "sam")  # someone else's sign-in is not what he silenced
    known_devices.tell_person("ns_ida", "Firefox on Linux", "192.0.2.8")
    assert _to(home, "ida") == ["push"] and len(mails) == 1
    assert my_silences.listed("ns_sam")[0]["since"] is None


class _AtOnce:
    def __init__(self, target, **_kw):
        self.start = target


# ---- alerts that are the same thing


def test_a_pool_problem_and_its_daily_reminder_are_one_alert(home, monkeypatch):
    item = {
        "id": "pool:tank:degraded",
        "level": "critical",
        "kind": "pool_degraded",
        "subject": "tank",
        "detail": "DEGRADED",
    }
    monkeypatch.setattr(pool_alerts, "current", lambda max_age=0, now=None: [item])
    monkeypatch.setattr(pool_alerts, "_state", {}, raising=False)
    now = home.clock["t"]
    pool_alerts.check_and_alert(now, send=notifications.send_notification)
    my_silences.silence("ns_ida", Z_STATE.event_log[-1]["group"], "week")
    home.sent.clear()
    home.clock["t"] = now + DAY + 5
    done = pool_alerts.check_and_alert(now + DAY + 5, send=notifications.send_notification)
    assert done["reminded"] == ["pool:tank:degraded"]
    assert len({e["group"] for e in Z_STATE.event_log}) == 1
    assert _to(home, "ida") == []


def test_when_a_run_failed_is_not_what_failed():
    def entry(when):
        params = {"when": when, "error": "no network"}
        return {"level": "error", "title": "t", "details": {"kind": "security_updates_failed", "params": params}}

    assert event_groups.group_of(entry("Monday")) == event_groups.group_of(entry("Tuesday"))


# ---- the page's side


def _login(client, name):
    r = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_silencing_listing_and_turning_back_on(client, home):
    home.person("ns_api")
    h = _login(client, "ns_api")
    _app_crashed()
    group = _group()
    r = client.put(f"{API}/{group}", json={"span": "day"}, headers=h)
    assert r.status_code == 200, r.text
    made = r.json()["silenced"][group]
    assert made["about"] == "Jellyfin" and made["rank"] == 2 and not made["week"]
    assert made["until"] - made["at"] == DAY
    home.clock["t"] += 60
    _app_crashed()
    _app_crashed()
    [row] = client.get(API, headers=h).json()["items"]
    assert row["group"] == group and row["since"] == 2 and row["text"]["params"]["name"] == "Jellyfin"
    assert group in client.get("/api/notifications/notifications/me/news", headers=h).json()["silenced"]
    # saving other choices leaves it alone, and it makes nobody a person with choices of their own
    client.put("/api/auth/me/preferences", json={"notif": {"summary": "each"}}, headers=h)
    assert group in silences.of(get_user_by_username("ns_api"))
    assert client.delete(f"{API}/{group}", headers=h).json() == {"silenced": {}}
    assert client.get(API, headers=h).json() == {"items": []}


def test_what_the_page_may_not_ask(client, home, monkeypatch):
    home.person("ns_api")
    h = _login(client, "ns_api")
    assert client.put(f"{API}/{'0' * 16}", json={"span": "day"}, headers=h).status_code == 404
    assert client.put(f"{API}/everything", json={"span": "day"}, headers=h).status_code == 422
    assert client.put(f"{API}/signin.device", json={"span": "year"}, headers=h).status_code == 422
    r = client.put(f"{API}/signin.wrong", json={"span": "ever"}, headers=h)
    assert r.status_code == 400 and "week" in r.json()["detail"]
    monkeypatch.setattr(my_silences, "MOST", 1)
    assert client.put(f"{API}/signin.wrong", json={"span": "week"}, headers=h).status_code == 200
    assert client.put(f"{API}/signin.device", json={"span": "week"}, headers=h).status_code == 409


def test_a_kid_and_a_guest_are_not_told_that_a_household_alert_exists(client, home):
    _app_crashed()
    for name, role in (("ns_kim", "kid"), ("ns_guest", "guest")):
        home.person(name, role=role)
        r = client.put(f"{API}/{_group()}", json={"span": "day"}, headers=_login(client, name))
        assert r.status_code == 404
        assert silences.of(get_user_by_username(name)) == {}


def test_an_account_that_cannot_be_read_has_silenced_nothing(monkeypatch):
    import sqlite3

    def broken(_name):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr("backend.users_db.get_user_by_username", broken)
    assert silences.quiet_for("ns_sam", {"group": "g", "rank": 0}) is False
    with pytest.raises(LookupError):
        my_silences.silence("ns_sam", "g", "day")
    assert my_silences.tell_again("ns_sam", "g") == {} and my_silences.listed("ns_sam") == []


def test_reports_since_come_from_the_store_when_the_list_in_memory_is_short(home):
    _app_crashed()
    my_silences.silence("ns_ida", _group(), "ever")
    home.clock["t"] += 7200
    _app_crashed()
    state.flush_events()
    Z_STATE.event_log.clear()
    assert event_store.reported_since("app_crashed", 0)
    assert my_silences.listed("ns_ida")[0]["since"] == 1


def test_a_new_drive_at_the_same_name_is_not_the_old_ones_card(home, monkeypatch):
    """Every alert about a drive carries its serial number where Kiboto knows it."""
    from backend.hardware import disks

    sent = []

    def note(**kw):
        sent.append({"level": kw["level"], "details": kw["text"]})

    monkeypatch.setattr(
        disks, "add_event", lambda level, _t, _m, details: sent.append(dict(level=level, details=details))
    )
    monkeypatch.setattr(drive_alerts, "_hot", {})
    monkeypatch.setattr(drive_alerts, "_pool_telling", lambda *a: "")
    listed = [{"dev": "sda", "serial": "A1"}]
    drive_alerts.check_drive_list(now=1.0, send=note, drives=listed)

    def every_alert(serial, now):
        sent.clear()
        drive_alerts.check_temperatures([{"dev": "sdc", "temp": 70}], 45, note, serials={"sdc": serial})
        worn = {"findings": [{"code": "nvme_wear", "evidence": {"percentage_used": 95}}]}
        drive_alerts.on_wear("sdc", worn, key=f"serial:{serial}", now=now, send=note)
        there = [*listed, {"dev": "sdc", "serial": serial}]
        drive_alerts.check_drive_list(now=now, send=note, drives=there)
        for later in (1, 200):
            drive_alerts.check_drive_list(now=now + later, send=note, drives=listed)
        monkeypatch.setattr(Z_STATE, "cached_disk_list", there)
        monkeypatch.setattr(disks, "_UNREACHABLE", set())
        disks._note_unreachable("sdc", "")
        monitor_alerts._tell(note, "drive_temp:sdc", "drive_temp", "warn", "sdc", 52, 50, 1, serial)
        drive_alerts._hot.clear()
        assert [e["details"]["params"]["serial"] for e in sent] == [serial] * 6
        assert {event_groups.about(e)["about"] for e in sent} == {"sdc"}
        return [event_groups.group_of(e) for e in sent]

    old, new = every_alert("OLD1", 100.0), every_alert("NEW2", 1000.0)
    assert len({*old, *new}) == 12
    # without a serial number (it hid it while it slept) the name is all there is
    drive_alerts.check_temperatures([{"dev": "sdd", "temp": 70}], 45, note, serials={})
    assert sent[-1]["details"]["params"] == {"dev": "sdd", "temp": 70}
    assert drive_alerts._lasting("dev:sdd") == {} and drive_alerts._lasting(None) == {}


def test_two_devices_at_once_lose_nothing(client, home):
    """A page that has not heard of the other device's silence does not write over it."""
    home.person("ns_api")
    phone, laptop = _login(client, "ns_api"), _login(client, "ns_api")
    _app_crashed("Jellyfin")
    _app_crashed("Paperless")
    client.put(f"{API}/{_group('Jellyfin')}", json={"span": "hour"}, headers=phone)
    r = client.put(f"{API}/{_group('Paperless')}", json={"span": "day"}, headers=laptop)
    assert set(r.json()["silenced"]) == {_group("Jellyfin"), _group("Paperless")}
    # an older page writes its choices whole, its snoozes with them: the silences are not in there
    client.put("/api/auth/me/preferences", json={"notif": {"snooze": {"1:2": 9}}}, headers=laptop)
    assert len(client.get(API, headers=phone).json()["items"]) == 2
