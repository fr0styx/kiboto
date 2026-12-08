"""Automatic self-tests never wake a drive: a sleep check that cannot answer counts as "skip", and
the schedule's skip_if_standby cannot be turned off (server-side)."""

import json

import pytest
from fastapi import HTTPException

import backend.hardware.disks as disks
from backend.hardware import power_state
from backend.hardware.smart_engine import SmartEngine
from backend.state import Z_STATE


@pytest.fixture
def started(monkeypatch):
    """Records every self-test that would have reached the drive; no smartctl runs."""
    calls = []

    def fake_self_test(dev, action, **_kw):
        calls.append((dev, action))
        return 0, "Self-test has begun", ""

    monkeypatch.setattr(disks, "self_test", fake_self_test)
    monkeypatch.setattr(disks, "add_event", lambda *a, **_kw: None)
    monkeypatch.setattr(Z_STATE, "cached_smart_data", {})
    monkeypatch.setattr(Z_STATE, "cached_disk_list", [])
    monkeypatch.setattr(disks, "_resolve_dev_path", lambda name, **_kw: f"/dev/{name}")
    return calls


def _state(monkeypatch, value):
    monkeypatch.setattr(SmartEngine, "sleep_state", classmethod(lambda cls, path, protocol=None, **_kw: value))


def test_unknown_sleep_state_skips_an_automatic_test_and_says_why(monkeypatch, started):
    _state(monkeypatch, power_state.UNKNOWN)
    res = disks.run_disk_smart_test("sdq", "long", skip_if_standby=True)
    assert res["skipped"] is True and res["success"] is False
    assert res["reason"] == "unknown"
    assert "could not tell" in res["output"].lower()
    assert started == []


def test_a_failing_sleep_check_skips_too(monkeypatch, started):
    def boom(cls, path, protocol=None, **_kw):
        raise RuntimeError("smartctl vanished")

    monkeypatch.setattr(SmartEngine, "sleep_state", classmethod(boom))
    res = disks.run_disk_smart_test("sdq", "short", skip_if_standby=True)
    assert res["skipped"] is True and res["reason"] == "unknown"
    assert started == []


def test_standby_skips_with_its_own_reason(monkeypatch, started):
    _state(monkeypatch, power_state.STANDBY)
    res = disks.run_disk_smart_test("sdq", "short", skip_if_standby=True)
    assert res["reason"] == "standby" and "standby mode" in res["output"]
    assert started == []


def test_cached_standby_skips_without_asking(monkeypatch, started):
    Z_STATE.cached_smart_data["sdq"] = (None, "standby")
    _state(monkeypatch, power_state.ACTIVE)
    res = disks.run_disk_smart_test("sdq", "short", skip_if_standby=True)
    assert res["reason"] == "standby"
    assert started == []


def test_an_awake_drive_is_tested(monkeypatch, started):
    _state(monkeypatch, power_state.ACTIVE)
    res = disks.run_disk_smart_test("sdq", "short", skip_if_standby=True)
    assert res.get("skipped") is not True
    assert started == [("sdq", "short")]


def test_a_test_the_person_starts_does_not_ask(monkeypatch, started):
    _state(monkeypatch, power_state.UNKNOWN)
    disks.run_disk_smart_test("sdq", "short")
    assert started == [("sdq", "short")]


def test_sleep_state_is_the_probe_answer(monkeypatch):
    monkeypatch.setattr(power_state, "probe", lambda dev, dtype=None, max_age=10.0, path=None, **_kw: "unknown")
    assert SmartEngine.sleep_state("/dev/sdq") == power_state.UNKNOWN
    assert SmartEngine.is_device_sleeping("/dev/sdq") is False


def test_schedule_cannot_turn_the_sleep_rule_off(tmp_path, monkeypatch):
    from backend.services import scheduler

    path = tmp_path / "smart_sched.json"
    path.write_text(json.dumps({"skip_if_standby": False}))
    monkeypatch.setattr(scheduler, "SMART_SCHEDULE_FILE", str(path))
    assert scheduler.get_smart_schedule()["skip_if_standby"] is True
    saved = scheduler.save_smart_schedule({"skip_if_standby": False})
    assert saved["skip_if_standby"] is True
    assert json.loads(path.read_text())["skip_if_standby"] is True


def test_the_api_refuses_false_with_a_slug(tmp_path, monkeypatch):
    from backend.api import storage
    from backend.services import scheduler

    monkeypatch.setattr(scheduler, "SMART_SCHEDULE_FILE", str(tmp_path / "smart_sched.json"))
    with pytest.raises(HTTPException) as err:
        storage.update_smart_test_schedule(storage.SmartScheduleUpdateRequest(skip_if_standby=False))
    assert err.value.status_code == 400
    assert err.value.detail["code"] == "skip_if_standby_required"
    out = storage.update_smart_test_schedule(storage.SmartScheduleUpdateRequest(skip_if_standby=True))
    assert out["skip_if_standby"] is True
