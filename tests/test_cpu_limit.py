"""The processor counts as critical 15 °C under the limit it reports, else at 80 °C: once it stays there
for six seconds, or at once 10 °C above that."""

import pytest

from backend.hardware import cpu
from backend.hardware.cpu import read_cpu_limit as real_read_cpu_limit  # before the test setup swaps it
from backend.services import fan_control
from backend.state import Z_STATE


@pytest.fixture
def chip(tmp_path, monkeypatch):
    """A coretemp chip in a stand-in /sys, read afresh."""
    hw = tmp_path / "class" / "hwmon" / "hwmon3"
    hw.mkdir(parents=True)
    (hw / "name").write_text("coretemp\n")
    (hw / "temp1_input").write_text("76000\n")
    monkeypatch.setattr(cpu, "HOST_SYS", str(tmp_path))
    monkeypatch.setattr(Z_STATE, "cached_cpu_temp_path", None)
    monkeypatch.setattr(cpu, "_limit", {"at": 0.0, "value": None})
    return hw


def test_the_limit_comes_from_the_sensor_chip(chip):
    (chip / "temp1_crit").write_text("110000\n")
    assert real_read_cpu_limit() == 110


def test_max_when_there_is_no_crit_and_nothing_implausible(chip, monkeypatch):
    (chip / "temp1_max").write_text("100000\n")
    assert real_read_cpu_limit() == 100
    monkeypatch.setattr(cpu, "_limit", {"at": 0.0, "value": None})
    (chip / "temp1_max").write_text("255000\n")  # a nonsense value counts as none
    assert real_read_cpu_limit() is None


def test_read_once_an_hour(chip, monkeypatch):
    (chip / "temp1_crit").write_text("110000\n")
    assert real_read_cpu_limit() == 110
    (chip / "temp1_crit").write_text("100000\n")
    assert real_read_cpu_limit() == 110


@pytest.mark.parametrize(("limit", "critical"), [(110, 95), (105, 90), (100, 85), (90, 75), (None, 80)])
def test_critical_is_fifteen_under_the_limit_or_eighty(monkeypatch, limit, critical):
    monkeypatch.setattr(cpu, "read_cpu_limit", lambda: limit)
    assert fan_control.cpu_critical_c() == critical


@pytest.fixture
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(fan_control.time, "time", lambda: now[0])
    monkeypatch.setattr(Z_STATE, "cpu_hot_since", 0.0)
    return now


def test_a_short_burst_is_no_emergency(monkeypatch, clock):
    """A chip made for 110 °C: bursts to 80-104 °C, each back to 60 °C within seconds."""
    monkeypatch.setattr(cpu, "read_cpu_limit", lambda: 110.0)
    for burst in (80, 88, 94, 96, 104):
        for temp in (62, burst, burst, 61):  # one reading every two seconds
            assert not fan_control._cpu_critical(temp, False), burst
            clock[0] += 2


@pytest.mark.parametrize(("limit", "critical"), [(110.0, 95), (90.0, 75), (None, 80)])
def test_heat_that_stays_or_nears_the_limit_is_one(monkeypatch, clock, limit, critical):
    monkeypatch.setattr(cpu, "read_cpu_limit", lambda: limit)
    assert not fan_control._cpu_critical(critical, False)
    clock[0] += fan_control.CPU_SUSTAIN_SECS
    assert fan_control._cpu_critical(critical, False)
    assert fan_control._cpu_critical(critical - 5, True)  # it ends only more than 5 °C under it
    assert not fan_control._cpu_critical(critical - 6, True)
    assert not fan_control._cpu_critical(critical + 9, False)
    assert not fan_control._cpu_critical(critical - 1, False)
    assert fan_control._cpu_critical(critical + 10, False)  # at the first reading
