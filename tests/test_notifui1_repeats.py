"""notifui-1: an alert that repeats is one thing to look at. The processor is told about once, when it
was hot for a minute, while fans, switch-off and light bar act as before; every entry says what it is
about (`group`), so the bell makes one card of those about the same thing and never one of two; a card
marked read is read on every device of that person."""

import time

import pytest

from backend import event_groups, event_store, state
from backend.services import drive_alerts, fan_control, notif_prefs, notifications
from backend.services import stats_collector as sc
from backend.state import Z_STATE
from tests.test_set13_event_store import log  # noqa: F401  (the event log on a store of its own)

T0 = 1_800_000_000.0


@pytest.fixture
def told(monkeypatch):
    """What the health check writes into the log and sends, with the critical level at 80 °C."""
    out = {"events": [], "sent": []}
    monkeypatch.setattr(sc, "read_json_cached", lambda path, default, **kw: {"cpu_temp_threshold": 80})
    monkeypatch.setattr(sc, "add_event", lambda *a, **kw: out["events"].append(a))
    monkeypatch.setattr(sc, "_async_notify", lambda **kw: out["sent"].append(kw))
    monkeypatch.setattr(Z_STATE, "known_active_fans", set())
    return out


def _run(temps, start=T0, step=2.0):
    """One health check per reading, `step` seconds apart; the time after the last one."""
    for n, temp in enumerate(temps):
        sc._check_health([], temp, False, [], False, start + n * step)
    return start + len(temps) * step


# ---- the processor


def test_it_is_told_after_sixty_seconds_not_after_fifty_nine(told):
    for s in range(0, 60):
        sc._check_health([], 85, False, [], False, T0 + s)
    assert told["sent"] == [] and told["events"] == []
    sc._check_health([], 83, False, [], False, T0 + 60)
    [alert] = told["sent"]
    assert (alert["level"], alert["dedup_key"], alert.get("record", True)) == ("critical", "cpu_temp_crit", True)
    assert alert["text"]["params"] == {"level": "80", "max": "85"}
    assert told["events"] == []  # the alert is its own entry: no second one beside it


def test_peaks_of_a_few_seconds_are_no_news(told):
    now = T0
    for _ in range(40):  # 8 seconds at 88 °C, 12 at 74: about a quarter of an hour of it, over warning (70) too
        now = _run([88] * 4 + [66] * 6, now)
    assert told["sent"] == [] and told["events"] == []


def test_a_hot_spell_is_one_alert_however_long_and_however_it_wavers(told):
    now = _run([82, 86, 88, 84] * 100)  # 13 minutes
    now = _run([79, 81, 78, 83] * 60, now)  # around the level
    assert [a["level"] for a in told["sent"]] == ["critical"]
    now = _run([70] * 40, now)  # cooled for 80 seconds, and hot again: another spell
    _run([85] * 40, now)
    assert [a["level"] for a in told["sent"]] == ["critical", "critical"]


def test_a_short_dip_does_not_end_a_spell(told):
    now = _run([85] * 40)
    now = _run([60] * 5, now)  # 10 seconds
    _run([85] * 60, now)
    assert len(told["sent"]) == 1


def test_warm_is_told_as_warm_and_hotter_later_is_told_again(told):
    now = _run([75] * 40)
    assert [(a["level"], a["text"]["params"]) for a in told["sent"]] == [("warning", {"level": "70", "max": "75"})]
    now = _run([84.5] * 40, now)
    assert [a["dedup_key"] for a in told["sent"]] == ["cpu_temp_warn", "cpu_temp_crit"]
    assert told["sent"][1]["text"]["params"] == {"level": "80", "max": "84.5"}
    _run([72] * 80, now)  # cooling through warm is no news
    assert len(told["sent"]) == 2


def test_on_the_way_to_critical_warm_is_not_told_too(told):
    _run([75] * 20 + [85] * 60)  # 40 seconds warm, then critical for good
    assert [a["dedup_key"] for a in told["sent"]] == ["cpu_temp_crit"]


def test_readings_far_apart_prove_nothing_between_them(told):
    sc._check_health([], 85, False, [], False, T0)
    sc._check_health([], 85, False, [], False, T0 + 3600)
    sc._check_health([], 85, False, [], False, T0 - 3600)  # the clock was set back
    assert told["sent"] == []


def test_the_words_say_what_was_read_and_are_the_translations_own(told):
    from backend import i18n

    now = _run([85] * 40)
    _run([60] * 40 + [75] * 40, now)
    for alert in told["sent"]:
        text = alert["text"]
        assert alert["title"] == i18n.text(text["title_key"], "", text["params"], "en")
        assert alert["message"] == i18n.text(text["msg_key"], "", text["params"], "en")
    for lang in ("en", "de", "es", "fr", "zh"):  # nothing measures that it slowed itself down
        words = i18n.text("alert.cpu_hot.crit.msg", "", {"temp": 90}, lang)
        assert "90" in words and "slow" not in words and "bremst" not in words


def test_entry_and_alert_are_one_and_a_second_within_the_half_hour_is_neither(told, log, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sc, "add_event", state.add_event)
    monkeypatch.setattr(sc, "_async_notify", lambda **kw: notifications.send_notification(**kw))
    monkeypatch.setattr(notifications, "load_notification_config", dict)
    notifications._logged.clear()
    now = _run([85] * 40)
    now = _run([60] * 40, now)
    _run([85] * 40, now)
    [entry] = state.events_snapshot()
    assert (entry["level"], entry["kind"], entry["link"]) == ("critical", "cpu_hot.crit", "hardware")
    notifications._logged.clear()


# ---- what protects the machine does not wait for any of it


def test_the_light_bar_and_kib_see_it_on_the_first_reading(told):
    assert sc._check_health([], 80, False, [], False, T0) == {"is_crit": True, "is_warn": True}
    assert sc._check_health([], 79, False, [], False, T0 + 2) == {"is_crit": False, "is_warn": True}
    assert sc._check_health([], 69, False, [], False, T0 + 4) == {"is_crit": False, "is_warn": False}


def test_the_fans_go_to_full_speed_within_seconds_while_nothing_is_told_yet(told, monkeypatch):
    clock = {"t": T0}
    monkeypatch.setattr(fan_control.time, "time", lambda: clock["t"])
    monkeypatch.setattr(Z_STATE, "cpu_hot_since", 0.0)
    crit = fan_control.cpu_critical_c()
    assert fan_control._cpu_critical(crit + fan_control.CPU_AT_ONCE_C, False)  # far over it: at once
    monkeypatch.setattr(Z_STATE, "cpu_hot_since", 0.0)
    full = []
    for s in range(0, 12, 2):
        clock["t"] = T0 + s
        sc._check_health([], crit, False, [], False, clock["t"])
        full.append(fan_control._cpu_critical(crit, False))
    assert full == [s >= 6 for s in range(0, 12, 2)] and told["sent"] == []


def test_a_stalled_fan_is_told_at_once_and_a_second_one_too(told, monkeypatch):
    monkeypatch.setattr(Z_STATE, "known_active_fans", {0, 1})
    monkeypatch.setattr(Z_STATE, "fan_state_tracker", {f"pwm{n}": {"current": 120} for n in (1, 2)})
    assert sc._check_health([], 45, False, [0, 900], False, T0)["is_crit"]
    assert len(told["events"]) == 1 and told["sent"][0]["record"] is False  # one entry, not the alert's as well
    sc._check_health([], 45, False, [0, 0], False, T0 + 2)
    assert [a["dedup_key"] for a in told["sent"]] == ["fan_stall_pwm1", "fan_stall_pwm1_pwm2"]


# ---- what an entry is about


def _about(name, params, level="warning", title="", message=""):
    details = {**notifications.alert_text(name), "params": params}
    return event_groups.group_of({"level": level, "title": title, "message": message, "details": details})


def _words(title, message):
    return event_groups.group_of({"level": "warning", "title": title, "message": message})


def test_the_two_titles_an_old_box_wrote_for_one_hot_processor_are_one():
    first = _about("cpu_hot.crit", {"temp": 88}, "error", "CPU Thermal Critical", "CPU temperature reached 88°C.")
    twin = _about("cpu_hot.crit", {"temp": 91}, "error", "Kiboto Alert: CPU Thermal Critical", "It is 91°C!")
    held = _about("cpu_hot.crit", {"level": "80", "max": "88"}, "error", "The processor got hot")
    assert first == twin == held
    assert first != _about("cpu_hot.warn", {"temp": 75})


@pytest.mark.parametrize(
    "name, one, other",
    [
        ("app_crashed", {"name": "Jellyfin"}, {"name": "Immich"}),
        ("drive_temp.crit", {"dev": "sda", "temp": 60}, {"dev": "sdb", "temp": 60}),
        ("smart_failed", {"dev": "sda", "serial": "A1"}, {"dev": "sda", "serial": "B2"}),
        ("backup_failed", {"name": "Photos", "error": "full"}, {"name": "Music", "error": "full"}),
        ("replication_failed", {"error": "tank/a: no space"}, {"error": "tank/b: no space"}),
        ("monlevel.pool_full.crit", {"name": "tank", "value": "91 %"}, {"name": "flash", "value": "91 %"}),
        ("fan_stall", {"fans": "pwm1"}, {"fans": "pwm2"}),
        ("cal_invite", {"name": "Sam", "title": "Football"}, {"name": "Sam", "title": "Dinner"}),
        ("something_new", {"whatever": "one"}, {"whatever": "two"}),  # a name not known: it counts
    ],
)
def test_two_subjects_are_never_one_card(name, one, other):
    assert _about(name, one) == _about(name, dict(one))
    assert _about(name, one) != _about(name, other)


@pytest.mark.parametrize(
    "name, one, again",
    [
        ("drive_temp.crit", {"dev": "sda", "temp": 60}, {"dev": "sda", "temp": 63}),
        ("backup_failed", {"name": "Photos", "error": "full"}, {"name": "Photos", "error": "no answer"}),
        ("drive_verdict", {"dev": "sda", "label": "Replace soon"}, {"dev": "sda", "label": "Replace now"}),
        ("monlevel.cpu_load.warn", {"value": "91 %", "minutes": 5}, {"value": "95 %", "minutes": 6}),
        ("boxes_refused", {"box": "Den", "what": 3}, {"box": "Den", "what": 4}),
    ],
)
def test_the_same_thing_again_is_the_same_card(name, one, again):
    assert _about(name, one) == _about(name, again)


def test_an_error_is_not_hidden_in_a_milder_card():
    assert _about("backup_failed", {"name": "Photos"}, "error") != _about("backup_failed", {"name": "Photos"})


def test_without_a_kind_only_the_same_words_are_one():
    hot = _words("Drive sda is too hot (61°C)", "Drive sda reached 61°C.")
    assert hot == _words("Drive sda is too hot (58°C)", "Drive sda reached 58°C.")  # written before
    assert hot != _words("Drive sdb is too hot (61°C)", "Drive sdb reached 61°C.")
    assert _words("Failed", "a") != _words("Failed", "b")


def test_every_entry_the_page_gets_carries_it_old_ones_too(log):  # noqa: F811
    state.add_event("warning", "App stopped", "x", notifications.alert_text("app_crashed", name="Jellyfin"))
    [live] = state.events_snapshot()
    [stored] = event_store.newest()
    assert live["group"] == stored["group"] == event_groups.group_of(live)
    old = {"ts": 5, "level": "warning", "title": "App stopped", "details": live["details"]}
    [carried] = event_store.carry_over([old], 50)
    assert carried["group"] == live["group"]
    renamed = event_store.scrub({**live, "details": {"params": {"name": "sam"}}}, "sam", "erased-1")
    assert renamed["group"] == event_groups.group_of(renamed)


def test_a_hot_drive_is_told_by_its_keys_so_it_has_a_kind(monkeypatch):
    from backend import i18n

    sent = []
    monkeypatch.setattr(drive_alerts, "_hot", {})
    drive_alerts.check_temperatures([{"dev": "sda", "temp": 70}], 45, lambda **kw: sent.append(kw))
    [alert] = sent
    text = alert["text"]
    assert text["title_key"] == "alert.drive_temp.crit.title" and text["params"] == {"dev": "sda", "temp": 70}
    assert alert["title"] == i18n.text(text["title_key"], "", text["params"], "en")
    assert alert["message"] == i18n.text(text["msg_key"], "", text["params"], "en")
    assert event_store.link_of(event_store.kind_of(text)) == "drives"


# ---- read on every device

A, B, C = "a" * 16, "b" * 16, "c" * 16
PREFS = "/api/auth/me/preferences"
NEWS = "/api/notifications/notifications/me/news"


def _put(client, headers, **changes):
    r = client.put(PREFS, json=changes, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["preferences"]


@pytest.fixture
def me(client, auth_headers):
    from backend.users_db import edit_user_preferences

    uid = client.get("/api/auth/me", headers=auth_headers).json()["id"]

    def clean():
        with edit_user_preferences(uid) as prefs:
            for key in ("events_read", "events_seen"):
                (prefs or {}).pop(key, None)

    clean()
    yield auth_headers
    clean()


def test_marks_of_two_devices_are_merged_and_the_later_one_stays(client, me):
    _put(client, me, events_read={A: 1000.0, B: 1000.0})
    got = _put(client, me, events_read={A: 900.0, B: 1100.0, C: 5.0})
    assert got["events_read"] == {A: 1000.0, B: 1100.0, C: 5.0}
    news = client.get(NEWS, headers=me).json()  # what another device asks once a minute
    assert news["events_read"] == got["events_read"] and news["events_seen"] == 0


def test_mark_all_read_takes_the_older_marks_with_it(client, me):
    _put(client, me, events_read={A: 1000.0, B: 3000.0})
    assert _put(client, me, events_seen=2000.0)["events_read"] == {B: 3000.0}
    assert client.get(NEWS, headers=me).json()["events_seen"] == 2000.0


def test_a_mark_cannot_reach_into_the_future_nor_pile_up(client, me, monkeypatch):
    import time

    from backend.api import auth

    assert _put(client, me, events_read={A: 3.9e10})["events_read"][A] <= time.time()
    monkeypatch.setattr(auth, "EVENTS_READ_MAX", 2)
    assert set(_put(client, me, events_read={B: 20.0, C: 10.0})["events_read"]) == {A, B}
    assert client.put(PREFS, json={"events_read": {"not a group": 1}}, headers=me).status_code == 422


def test_my_own_news_say_what_they_are_about():
    from backend.services import my_news

    words = {"title": "Files received", "message": "A file (10 bytes) arrived in Scans."}
    text = notifications.alert_text("files_home", size="10", folder="Scans")
    more = notifications.alert_text("files_home", size="99", folder="Scans")
    other = notifications.alert_text("files_home", size="10", folder="Photos")
    group = lambda t, i="me-1", kind="files_upload": my_news._group(kind, i, words, t)  # noqa: E731
    assert group(text) == group(more) != group(other)
    assert group(text, "me-1", "calendar_invite") != group(text, "me-2", "calendar_invite")  # answered one by one
    assert my_news.read_marks("nobody-here") == {"events_seen": 0.0, "events_read": {}}
    assert notif_prefs.user_of("nobody-here") is None


def test_a_text_of_very_many_digits_is_grouped_without_delay():
    started = time.process_time()
    event_groups.group_of({"level": "info", "title": "0" * 200_000, "message": "7" * 200_000})
    assert time.process_time() - started < 2  # the square of its length would be minutes
    hot, hotter = ({"level": "warning", "title": "Drive sdb", "message": f"It is at {t} °C"} for t in ("47", "51.5"))
    assert event_groups.group_of(hot) == event_groups.group_of(hotter)
