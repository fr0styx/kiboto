"""notifui-1b: a hot processor is told about when it really was told (the half hour between two alerts
only puts it off), short dips do not start its minute again, a device that is behind takes no read mark
back, and the bell's news carry the person's own sign-ins that need a look."""

import time

import pytest

from backend import state
from backend.services import collector_pace, my_news, notifications
from backend.services import stats_collector as sc
from backend.services.activity_timeline import NEW_DEVICE
from tests.test_actui_activity import _security, _signed_in
from tests.test_notifui1_repeats import NEWS, T0, A, B, _put, me, told  # noqa: F401
from tests.test_set13_event_store import log  # noqa: F401  (the event log on a store of its own)

WAIT = 1800  # seconds between two alerts of the same kind (the setting's default)


class Clock:
    t = T0

    def time(self):
        return self.t


@pytest.fixture
def box(told, log, monkeypatch):  # noqa: F811
    """The real notifier with its half hour, on one clock with the readings (critical 80, warning 70)."""
    clock = Clock()
    monkeypatch.setattr(sc, "add_event", state.add_event)
    monkeypatch.setattr(sc, "_async_notify", lambda **kw: notifications.send_notification(**kw))
    monkeypatch.setattr(notifications, "load_notification_config", dict)
    monkeypatch.setattr(notifications.time, "time", clock.time)
    monkeypatch.setattr(notifications, "_logged", {})
    monkeypatch.setattr(notifications, "_alert_history", {})
    monkeypatch.setitem(sc._alerted, "cpu", "")
    sc._forget_cpu_hold()

    def run(temps, step=2.0):
        for temp in temps:
            sc._check_health([], temp, False, [], False, clock.t)
            clock.t += step

    yield clock, run
    sc._forget_cpu_hold()


def _entries():
    return [(e["kind"], e["ts"] - T0) for e in reversed(state.events_snapshot())]


def test_still_hot_when_the_half_hour_is_over_it_is_told_then_and_once(box):
    _clock, run = box
    run([85] * 60 + [60] * 60)  # two minutes hot, two cool
    run([95] * (8 * 1800))  # and hot all night
    (first, at), (second, later) = _entries()
    assert (first, second) == ("cpu_hot.crit", "cpu_hot.crit")
    assert at == 60 and at + WAIT <= later <= at + WAIT + 4


def test_a_second_spell_that_is_over_before_the_half_hour_is_not_told_later(box):
    _clock, run = box
    run([85] * 60 + [60] * 60 + [95] * 120)
    run([60] * 3600)
    assert len(_entries()) == 1


def test_an_alert_the_notifier_holds_back_counts_as_not_told(monkeypatch):
    monkeypatch.setattr(notifications, "_logged", {})
    monkeypatch.setattr(notifications, "_alert_history", {})
    held = notifications.held_back
    assert not held("k", "warning", WAIT, T0)
    notifications._logged["k"] = {"at": T0, "urgent": False}
    assert held("k", "warning", WAIT, T0 + WAIT - 1) and not held("k", "warning", WAIT, T0 + WAIT)
    assert not held("k", "critical", WAIT, T0 + 1)  # worse than the one before
    notifications._alert_history["k"] = {"last_sent": T0 + 20}  # it went out later than it was written
    assert held("k", "warning", WAIT, T0 + WAIT + 19) and not held("k", "warning", WAIT, T0 + WAIT + 20)


# what is told of an hour of a pattern, with readings 2 s apart and 10 s apart (nobody watching)
@pytest.mark.parametrize(
    "pattern, step, kind, within",
    [
        ([95] * 25 + [74], 2, "crit", 70),  # 50 s hot, one reading less
        ([95, 95, 95, 74], 2, "crit", 120),  # it slows itself down
        ([90] * 5 + [74], 10, "crit", 80),
        ([90, 90, 60], 10, "crit", 160),
        ([95] * 15 + [60] * 5, 2, "crit", 120),  # a dip of ten seconds
        ([95] * 15 + [60] * 6, 2, "", 0),  # and of twelve
        ([88] * 4 + [66] * 6, 2, "", 0),  # peaks of eight seconds
        ([95] + [60] * 4, 2, "", 0),  # now and then
        ([95] * 5 + [60] * 5, 2, "", 0),  # half of the time
        ([95, 60], 10, "", 0),
        ([95, 95, 60, 60], 10, "", 0),
        ([95, 60, 60], 10, "", 0),
    ],
)
def test_where_the_line_is_between_hot_and_now_and_then(box, pattern, step, kind, within):
    _clock, run = box
    run(pattern * int(3600 / step / len(pattern)), step)
    # a long spell is one entry
    assert [k for k, _at in _entries()] == ([f"cpu_hot.{kind}"] if kind else [])
    assert all(60 <= at <= within for _k, at in _entries())


def test_warm_is_told_though_it_touches_the_critical_level_now_and_then(box):
    _clock, run = box
    run([76, 76, 76, 81] * 300)
    assert [k for k, _at in _entries()] == ["cpu_hot.warn"]


@pytest.mark.parametrize("temp", [72, 95])
def test_nobody_watching_a_hot_processor_is_told_within_two_minutes(box, temp):
    clock, _run = box
    pace = collector_pace.Pace(clock=clock.time)
    while not _entries() and clock.t < T0 + 300:
        look = collector_pace.Look(cpu=temp)
        if pace.why_full(look):
            sc._check_health([], temp, False, [], False, clock.t)
            pace.full_done(look, temp, [])
        clock.t += 2
    [(_kind, at)] = _entries()
    assert 60 <= at <= 80


@pytest.mark.parametrize("step", [31, 45])
def test_slow_rounds_still_tell(box, step):
    _clock, run = box
    run([95] * 10, step)
    assert [k for k, _at in _entries()] == ["cpu_hot.crit"]


def test_two_peaks_with_slow_rounds_between_are_not_one(box):
    _clock, run = box
    run([95, 95, 60] * 60, 45)
    run([95, 60] * 60, 59)
    assert _entries() == []


# ---- the read marks


def test_a_device_that_is_behind_takes_nothing_back(client, me):  # noqa: F811
    _put(client, me, events_read={A: 180.0, B: 900.0})
    _put(client, me, events_seen=200.0)
    got = _put(client, me, events_seen=150.0)
    assert (got["events_seen"], got["events_read"]) == (200.0, {B: 900.0})
    assert client.get(NEWS, headers=me).json()["events_seen"] == 200.0


def test_mark_all_read_cannot_reach_into_the_future(client, me):  # noqa: F811
    assert _put(client, me, events_seen=3.9e10)["events_seen"] <= time.time()


# ---- the sign-ins the bell counts


def _signins(client, headers):
    return client.get(NEWS, headers=headers).json()["signins"]


def test_the_news_carry_my_signins_until_they_are_marked_as_mine(client):
    headers, user = _signed_in("nb_sam")
    other, _o = _signed_in("nb_jo")
    now = time.time()
    _security(now - 100, NEW_DEVICE, user["id"], "nb_sam", details={"device": "Firefox on Android"})
    _security(now - 90, NEW_DEVICE, user["id"], "nb_sam", details={"device": "Safari on iPad"})
    for n in range(3):
        _security(now - 200 - n, "auth.login.failure", user["id"], "nb_sam", ip="192.0.2.40", status="failure")
    seen = _signins(client, headers)
    assert seen == client.get("/api/activity/mine/attention", headers=headers).json()
    first, second = (d["key"] for d in seen["new_devices"])
    assert _signins(client, other) == {"new_devices": [], "wrong_passwords": None}

    _put(client, headers, activity={"ok": [first]})
    assert [d["key"] for d in _signins(client, headers)["new_devices"]] == [second]
    # another device that did not know of the first mark: both stay put away
    got = _put(client, headers, activity={"ok": [second, seen["wrong_passwords"]["key"]]})
    assert set(got["activity"]["ok"]) == {first, second, seen["wrong_passwords"]["key"]}
    assert _signins(client, headers) == {"new_devices": [], "wrong_passwords": None}


def test_a_kid_gets_no_address_with_it(client):
    headers, user = _signed_in("nb_kid", role="kid")
    _security(time.time() - 10, NEW_DEVICE, user["id"], "nb_kid", details={"device": "Safari on iPad"})
    [one] = _signins(client, headers)["new_devices"]
    assert one["address"] == ""
    assert my_news.read_marks("nb_kid")["events_seen"] == 0
