"""B13: a long SMART test skipped because the drive slept runs the first time the drive is awake;
it never wakes a drive for it."""

import pytest

from backend.services import scheduler as sch

DAY = 86400.0


@pytest.fixture
def quiet(monkeypatch):
    saved, events = [], []
    monkeypatch.setattr(sch, "save_smart_schedule", lambda cfg: saved.append(dict(cfg)))
    monkeypatch.setattr(sch, "read_unraid_status", lambda: {"parity_check_running": False})
    monkeypatch.setattr(sch, "add_event", lambda *a: events.append(a))
    monkeypatch.setitem(sch._LONG_CATCH_UP, "at", 0.0)
    return saved, events


def test_drives_that_slept_through_the_schedule_are_owed_the_test():
    cfg = {"long_owed": {"sdz": 0.0}}  # a month old: dropped
    results = {"sda": {"skipped": True}, "sdb": {"success": True}}
    sch._owed_long_tests(cfg, results, 40 * DAY)
    assert cfg["long_owed"] == {"sda": 40 * DAY}


def test_an_owed_test_runs_once_the_drive_is_awake_never_waking_it(quiet, monkeypatch):
    _saved, events = quiet
    asleep = {"sda"}
    calls = []

    def run(dev, kind, skip_if_standby=False):
        calls.append((dev, kind, skip_if_standby))
        return {"skipped": True} if dev in asleep else {"success": True}

    monkeypatch.setattr(sch, "run_disk_smart_test", run)
    cfg = {"long_owed": {"sda": 10 * DAY}}
    assert sch._catch_up_long_smart(cfg, 10 * DAY + 60) == []
    assert cfg["long_owed"] == {"sda": 10 * DAY} and calls == [("sda", "long", True)]
    assert sch._catch_up_long_smart(cfg, 10 * DAY + 120) == []  # at most once an hour
    asleep.clear()
    assert sch._catch_up_long_smart(cfg, 10 * DAY + 3700) == ["sda"]
    assert cfg["long_owed"] == {} and all(c[2] is True for c in calls)
    assert events and events[-1][3]["msg_key"] == "ev.sched_long_caught_up.msg"


def test_nothing_runs_during_a_parity_check_or_when_nothing_is_owed(quiet, monkeypatch):
    monkeypatch.setattr(sch, "run_disk_smart_test", lambda *a, **k: pytest.fail("ran"))
    assert sch._catch_up_long_smart({}, 5 * DAY) == []
    monkeypatch.setattr(sch, "read_unraid_status", lambda: {"parity_check_running": True})
    assert sch._catch_up_long_smart({"long_owed": {"sda": 5 * DAY}}, 5 * DAY + 10) == []


def test_the_monthly_run_records_which_sleeping_drives_are_owed_the_test(quiet, monkeypatch):
    import time

    monkeypatch.setattr(sch, "_discover_disks", lambda: [{"dev": "sda"}, {"dev": "sdb"}])
    monkeypatch.setattr(
        sch,
        "run_disk_smart_test",
        lambda dev, kind, skip_if_standby=False: {"skipped": True} if dev == "sda" else {"success": True},
    )
    cfg = {"extended_test_interval": "monthly", "extended_test_day": 15, "extended_test_hour": 3}
    due = time.struct_time((2026, 12, 15, 3, 0, 0, 1, 349, 0))
    sch._maybe_run_long_smart(cfg, due, 100 * DAY, True)
    assert cfg["last_extended_run"] == 100 * DAY and cfg["long_owed"] == {"sda": 100 * DAY}
    _saved, events = quiet
    assert events and events[-1][3]["msg_key"] == "ev.sched_long_asleep.msg"


def test_on_other_hours_the_owed_tests_are_tried(quiet, monkeypatch):
    import time

    tried = []
    monkeypatch.setattr(sch, "_catch_up_long_smart", lambda cfg, now: tried.append(now) or [])
    cfg = {
        "extended_test_interval": "monthly",
        "extended_test_day": 15,
        "extended_test_hour": 3,
        "long_owed": {"sda": 1.0},
    }
    sch._maybe_run_long_smart(cfg, time.struct_time((2026, 12, 16, 14, 0, 0, 2, 350, 0)), 101 * DAY, True)
    assert tried == [101 * DAY]
    cfg["extended_test_interval"] = "disabled"
    sch._maybe_run_long_smart(cfg, time.struct_time((2026, 12, 16, 14, 0, 0, 2, 350, 0)), 102 * DAY, True)
    assert tried == [101 * DAY]  # switched off: nothing owed is run either
