"""The fan safety floor (45 -> 52 °C under every mode while a drive spins), Zero RPM still winning
while every drive sleeps, a spinning drive without a reading counting as hot after 3 minutes, and
readings of idle disks kept as long as their read interval."""

import types

import pytest

from backend.hardware import disks as disks_mod
from backend.hardware import pal_storage
from backend.hardware.fans import FAN_MAX_PWM, FAN_MIN_PWM, floor_pwm
from backend.services import fan_control
from backend.state import Z_STATE


def test_floor_curve():
    assert floor_pwm(None) == FAN_MIN_PWM
    assert floor_pwm(40) == FAN_MIN_PWM
    assert floor_pwm(45) == FAN_MIN_PWM
    assert floor_pwm(48.5) == int(FAN_MIN_PWM + 0.5 * (FAN_MAX_PWM - FAN_MIN_PWM))
    assert floor_pwm(52) == FAN_MAX_PWM
    assert floor_pwm(60) == FAN_MAX_PWM


class Rig:
    def __init__(self, monkeypatch):
        self.now = 1_790_000_000.0
        self.zones = {}
        self.events = []
        clock = types.SimpleNamespace(time=lambda: self.now, monotonic=lambda: 50_000.0, sleep=lambda s: None)
        monkeypatch.setattr(fan_control, "apply_zone_pwm", self._zone)
        monkeypatch.setattr(fan_control, "set_fan_pwm", lambda *a, **k: True)
        monkeypatch.setattr(fan_control, "read_unraid_status", lambda *a, **k: {})
        monkeypatch.setattr(fan_control, "add_event", lambda *a, **k: self.events.append(a))
        monkeypatch.setattr(fan_control, "time", clock)
        monkeypatch.setattr(
            pal_storage, "get_storage_platform", lambda *a, **k: types.SimpleNamespace(is_storage_busy=lambda: False)
        )
        Z_STATE.fan_state_tracker.clear()
        Z_STATE.critical_temp_active = False
        Z_STATE.critical_alert_at = 0.0
        Z_STATE.thermal_watchdog_engaged = False
        Z_STATE.drive_unread_since.clear()
        Z_STATE.drive_unread_alerted.clear()

    def _zone(self, zone, target, *a, **k):
        self.zones[zone] = target
        return target

    def run(self, disks, profile="balanced", fan_cfg=None, zero_rpm=False):
        fan_control.run_fan_control(
            cpu_hold_secs=30,
            cpu_temp=45,
            ctrl_cpu_fan=False,
            disk_hold_secs=0,
            disks=disks,
            fan_cfg=fan_cfg or {},
            profile=profile,
            temp_max=50,
            temp_min=37,
            zero_rpm_enabled=zero_rpm,
            zero_rpm_nvme_ceiling=50,
            zero_rpm_stop_delay=0,
            zero_rpm_stop_temp=35,
        )
        return self.zones[1], self.zones[2]


@pytest.fixture
def rig(monkeypatch):
    return Rig(monkeypatch)


def test_floor_lifts_a_flat_own_curve(rig):
    own = {"curve_points": [[30, 0], [60, 32]]}
    assert rig.run([{"dev": "sda", "role": "data", "temp": 50}], profile="auto", fan_cfg=own) == (
        floor_pwm(50),
        floor_pwm(50),
    )


def test_floor_lifts_a_fixed_speed(rig):
    got = rig.run([{"dev": "sda", "role": "data", "temp": 51}], profile="manual", fan_cfg={"manual_pct": 40})
    assert got == (floor_pwm(51), floor_pwm(51))


def test_a_cool_drive_leaves_the_mode_alone(rig):
    got = rig.run([{"dev": "sda", "role": "data", "temp": 40}], profile="manual", fan_cfg={"manual_pct": 40})
    assert got == (int(0.4 * FAN_MAX_PWM), int(0.4 * FAN_MAX_PWM))


def test_zero_rpm_still_stops_the_fans_while_every_drive_sleeps(rig):
    asleep = [{"dev": "sda", "role": "data", "temp": 53, "standby": True}]  # last reading before it slept
    assert rig.run(asleep, zero_rpm=True) == (0, 0)


def test_one_hot_drive_waking_restores_full_cooling(rig):
    drives = [{"dev": dev, "role": "data", "temp": None, "standby": True} for dev in ("sda", "sdb")]
    assert rig.run(drives, zero_rpm=True) == (0, 0)
    drives[1] = {**drives[1], "standby": False, "temp": 52}
    assert rig.run(drives, zero_rpm=True) == (FAN_MAX_PWM, FAN_MAX_PWM)


def test_spinning_drive_without_a_reading_counts_as_hot_after_3_minutes(rig):
    unread = [{"dev": "sda", "role": "data", "temp": None}, {"dev": "sdb", "role": "data", "temp": 38}]
    first = rig.run([dict(d) for d in unread])
    assert first[0] < FAN_MAX_PWM and not rig.events
    rig.now += 179
    assert rig.run([dict(d) for d in unread])[0] < FAN_MAX_PWM
    rig.now += 2
    assert rig.run([dict(d) for d in unread]) == (FAN_MAX_PWM, FAN_MAX_PWM)
    assert len(rig.events) == 1 and "sda" in rig.events[0][2]
    rig.now += 30
    assert rig.run([dict(d) for d in unread]) == (FAN_MAX_PWM, FAN_MAX_PWM)
    assert len(rig.events) == 1  # notified once
    back = [{"dev": "sda", "role": "data", "temp": 39}, {"dev": "sdb", "role": "data", "temp": 38}]
    assert rig.run(back)[0] < FAN_MAX_PWM
    assert not Z_STATE.drive_unread_since and not Z_STATE.drive_unread_alerted


def test_no_full_speed_claim_for_fans_kiboto_does_not_drive(rig):
    """FAN-TEST: a test container reads the host's drives but sets no fan (the fan device is the
    host's, read-only): the drive still counts as hot, but nothing says "disk fans at full speed"."""
    unread = [{"dev": "sda", "role": "data", "temp": None}]

    def run(driven):
        rig.zones.clear()
        fan_control.run_fan_control(
            cpu_hold_secs=30,
            cpu_temp=45,
            ctrl_cpu_fan=False,
            disk_hold_secs=0,
            disks=[dict(d) for d in unread],
            fan_cfg={},
            profile="balanced",
            temp_max=50,
            temp_min=37,
            zero_rpm_enabled=False,
            zero_rpm_nvme_ceiling=50,
            zero_rpm_stop_delay=0,
            zero_rpm_stop_temp=35,
            fans_driven=driven,
        )
        return rig.zones[1]

    run(False)
    rig.now += fan_control.UNREAD_HOT_SECS + 1
    assert run(False) == FAN_MAX_PWM and not rig.events and not Z_STATE.drive_unread_alerted
    # once Kiboto drives them it says so, once
    assert run(True) == FAN_MAX_PWM and len(rig.events) == 1


def test_a_test_server_sets_no_fan(rig, monkeypatch):
    sets = []
    monkeypatch.setattr(fan_control, "set_fan_pwm", lambda *a, **k: sets.append(a) or True)
    args = dict(cpu_hold_secs=30, cpu_temp=45, ctrl_cpu_fan=True, disk_hold_secs=0, fan_cfg={}, temp_max=50)
    args.update(temp_min=37, zero_rpm_enabled=False, zero_rpm_nvme_ceiling=50, zero_rpm_stop_delay=0)
    args.update(zero_rpm_stop_temp=35)
    hot = [{"dev": "sda", "role": "data", "temp": 70}]  # the critical override too
    for profile in ("balanced", "manual"):
        out = fan_control.run_fan_control(disks=[dict(d) for d in hot], profile=profile, write=False, **args)
        assert out["active_pwm1"] == FAN_MAX_PWM  # worked out as ever, for the page
    assert sets == []
    fan_control.run_fan_control(disks=[dict(d) for d in hot], profile="balanced", **args)
    assert len(sets) == 1


def test_the_collector_sets_fans_only_outside_test_mode(monkeypatch):
    from backend import settings
    from backend.services import stats_collector

    monkeypatch.setattr(settings, "test_mode", lambda: True)
    assert stats_collector.fans_ours() is False
    monkeypatch.setattr(settings, "test_mode", lambda: False)
    assert stats_collector.fans_ours() is True


def test_sleeping_drive_without_a_reading_is_not_hot(rig):
    asleep = [{"dev": "sda", "role": "data", "temp": None, "standby": True}, {"dev": "sdb", "role": "data", "temp": 38}]
    rig.run([dict(d) for d in asleep])
    rig.now += 600
    assert rig.run([dict(d) for d in asleep])[0] < FAN_MAX_PWM
    assert not rig.events


def test_a_usb_drive_does_not_drive_the_disk_fans(rig):
    """A USB backup drive is outside the case: no reading (many USB bridges give none) must not hold the
    disk fans at full speed, and a warm one does not speed them up."""
    drives = [{"dev": "sdc", "role": "data", "temp": None, "usb": True}, {"dev": "sda", "role": "data", "temp": 38}]
    rig.run([dict(d) for d in drives])
    rig.now += 600
    assert rig.run([dict(d) for d in drives])[0] < FAN_MAX_PWM and not rig.events
    calm = rig.run([{"dev": "sda", "role": "data", "temp": 38}])
    warm_usb = [{"dev": "sdc", "role": "data", "temp": 45, "usb": True}, {"dev": "sda", "role": "data", "temp": 38}]
    assert rig.run(warm_usb) == calm


def test_the_reading_says_which_drives_are_on_usb(monkeypatch, one_disk):
    monkeypatch.setattr(
        disks_mod,
        "_discover_disks",
        lambda: [{"dev": "sda", "role": "data"}, {"dev": "sdc", "role": "data", "transport": "usb"}],
    )
    _reading_age(10)
    assert [d["usb"] for d in disks_mod.read_disk_temps_and_io()] == [False, True]


@pytest.fixture
def one_disk(monkeypatch):
    monkeypatch.setattr(disks_mod, "_discover_disks", lambda: [{"dev": "sda", "role": "data"}])
    saved = (dict(Z_STATE.cached_smart_data), dict(Z_STATE.cached_smart_time))
    yield
    Z_STATE.cached_smart_data.clear()
    Z_STATE.cached_smart_data.update(saved[0])
    Z_STATE.cached_smart_time.clear()
    Z_STATE.cached_smart_time.update(saved[1])


def _reading_age(seconds):
    import time

    Z_STATE.cached_smart_data["sda"] = (41, "ok")
    Z_STATE.cached_smart_time["sda"] = time.time() - seconds


def test_idle_disk_keeps_its_reading_between_slow_reads(monkeypatch, one_disk):
    monkeypatch.setattr(disks_mod, "_hdd_interval", lambda dev, now: 1800.0)
    _reading_age(1200)
    assert disks_mod.read_disk_temps_and_io()[0]["temp"] == 41


def test_busy_disk_reading_goes_stale_when_reads_stop(monkeypatch, one_disk):
    monkeypatch.setattr(disks_mod, "_hdd_interval", lambda dev, now: 45.0)
    _reading_age(300)
    d = disks_mod.read_disk_temps_and_io()[0]
    assert d["temp"] is None and d["health"] == "unknown"
