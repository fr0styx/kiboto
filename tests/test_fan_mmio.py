"""Unit tests for Tier 1 direct userspace MMIO fan controller.

Each test has its own controller over its own fake memory and its own fan state, and every stand-in
here answers only the test's own thread: a fan thread another test left running in this process (a
background acoustic sweep once wrote PWM 83 here) keeps the real functions, finds no fake controller
and cannot touch this test's memory or state."""

import threading

import pytest

import backend.hardware.fans as fans_mod
from backend.config import FAN_FAILSAFE_PWM, FAN_MAX_PWM, FAN_MIN_PWM
from backend.hardware import hw_client
from backend.hardware.fans import (
    ZettlabMmioFanController,
    failsafe_release_fans,
    read_fans,
    set_fan_pwm,
)
from backend.state import KibotoState


class FakeMmap:
    """Mock memory-mapped buffer simulating physical memory at 0xFE0B0000."""

    def __init__(self, size=4096):
        self._buf = bytearray(size)

    def __getitem__(self, idx):
        return self._buf[idx]

    def __setitem__(self, idx, val):
        self._buf[idx] = val

    def close(self):
        pass


class ThreadState:
    """fans.py's Z_STATE seen per thread: the test's own thread reads and writes a KibotoState of its
    own; every other thread keeps the real one."""

    def __init__(self, mine, real, me):
        object.__setattr__(self, "_pick", lambda: mine if threading.get_ident() == me else real)

    def __getattr__(self, name):
        return getattr(self._pick(), name)

    def __setattr__(self, name, value):
        setattr(self._pick(), name, value)


def _here_only(monkeypatch, module, name, mine, others=None):
    """module.name replaced for this test's own thread only; any other thread calls `others` (by
    default the original)."""
    me = threading.get_ident()
    others = getattr(module, name) if others is None else others

    def pick(*a, **k):
        return (mine if threading.get_ident() == me else others)(*a, **k)

    monkeypatch.setattr(module, name, pick)


@pytest.fixture
def fan_state(monkeypatch):
    """The fan state this test's thread sees (a fresh one), and the watchdog's "released" notes."""
    state = KibotoState()
    monkeypatch.setattr(fans_mod, "Z_STATE", ThreadState(state, fans_mod.Z_STATE, threading.get_ident()))
    state.released_told = []
    _here_only(monkeypatch, fans_mod, "_tell_watchdog_released", lambda: state.released_told.append(True))
    return state


@pytest.fixture
def mock_mmio_controller(monkeypatch, fan_state):
    ctrl = ZettlabMmioFanController()
    fake_mm = FakeMmap(4096)
    ctrl._mm = fake_mm
    ctrl._failed_previously = False

    # A Zettlab appliance with MMIO, no hwmon and no hardware helper: for this test's thread only
    _here_only(monkeypatch, fans_mod, "is_zettlab_appliance", lambda: True)
    _here_only(monkeypatch, fans_mod, "is_zettlab_mmio_supported", lambda: True)
    _here_only(monkeypatch, fans_mod, "get_mmio_fan_controller", lambda: ctrl)
    _here_only(monkeypatch, fans_mod, "_find_hwmon", lambda: None)
    _here_only(monkeypatch, fans_mod, "host_runs_fans", lambda hw=None: False)
    _here_only(monkeypatch, hw_client, "available", lambda force=False: False)

    return ctrl, fake_mm


def test_mmio_read_fans_decodes_rpm(mock_mmio_controller):
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset

    # Set Fan 1 RPM = 1250 (0x04E2)
    fake_mm[offset + 0] = 0x04
    fake_mm[offset + 1] = 0xE2

    # Set Fan 2 RPM = 830 (0x033E)
    fake_mm[offset + 3] = 0x03
    fake_mm[offset + 4] = 0x3E

    # Set Fan 3 RPM = 2400 (0x0960)
    fake_mm[offset + 6] = 0x09
    fake_mm[offset + 7] = 0x60

    rpms = ctrl.read_fans()
    assert rpms == [1250, 830, 2400]


def test_mmio_write_pwm_clamps_bounds(mock_mmio_controller):
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset

    # Write Channel 1 normal
    assert ctrl.write_pwm(1, 100)
    assert fake_mm[offset + 2] == 100

    # Write Channel 2 above max hardware PWM (183 / 0xB7)
    assert ctrl.write_pwm(2, 255)
    assert fake_mm[offset + 5] == FAN_MAX_PWM

    # Write Channel 3 below 0
    assert ctrl.write_pwm(3, -50)
    assert fake_mm[offset + 8] == 0


def test_read_fans_falls_back_to_mmio(mock_mmio_controller, fan_state):
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset

    # Set Fan 1 RPM = 1100
    fake_mm[offset + 0] = 0x04
    fake_mm[offset + 1] = 0x4C

    rpms = read_fans()
    assert rpms[0] == 1100
    assert fan_state.fan_driver_mode == "mmio"


def test_set_fan_pwm_mmio_fallback_profile(mock_mmio_controller, fan_state):
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset

    # Apply balanced profile (PWM 120) with CPU fan left to firmware auto
    assert set_fan_pwm("balanced", ctrl_cpu_fan=False)
    assert fake_mm[offset + 2] == 120  # Fan 1
    assert fake_mm[offset + 5] == 120  # Fan 2
    assert fake_mm[offset + 8] == 0  # Fan 3 handed back to firmware auto (0)
    assert fan_state.fan_driver_mode == "mmio"


def test_set_fan_pwm_mmio_cpu_fan_controlled(mock_mmio_controller):
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset

    # CPU fan controlled manually at custom PWM 95
    assert set_fan_pwm("auto", custom_pwms={"pwm1": 70, "pwm2": 70, "pwm3": 95}, ctrl_cpu_fan=True)
    assert fake_mm[offset + 2] == 70
    assert fake_mm[offset + 5] == 70
    assert fake_mm[offset + 8] == 95


def test_set_fan_pwm_mmio_zero_rpm_and_cpu_inviolability(mock_mmio_controller):
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset

    # Disk fans allowed zero RPM (e.g. spun down drives)
    assert set_fan_pwm(
        "auto",
        custom_pwms={"pwm1": 0, "pwm2": 0, "pwm3": 0},
        ctrl_cpu_fan=True,
        zero_rpm_allowed=True,
    )
    assert fake_mm[offset + 2] == 0
    assert fake_mm[offset + 5] == 0
    # CPU fan must NEVER be 0 when ctrl_cpu_fan=True -> clamped to FAN_MIN_PWM (58)
    assert fake_mm[offset + 8] == FAN_MIN_PWM


def test_failsafe_release_fans_mmio(mock_mmio_controller, fan_state):
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset

    assert failsafe_release_fans("shutdown_test")
    assert fake_mm[offset + 2] == FAN_FAILSAFE_PWM
    assert fake_mm[offset + 5] == FAN_FAILSAFE_PWM
    assert fake_mm[offset + 8] == 0  # CPU fan handed to firmware auto
    assert fan_state.fans_released is True
    assert fan_state.released_told == [True]  # the host's fan watchdog was told


def test_another_thread_cannot_reach_this_tests_fans(mock_mmio_controller, fan_state, monkeypatch):
    """What made test_failsafe_release_fans_mmio read 83 once: a sweep thread another test left running
    wrote its next step into this test's fake memory. Any other thread now gets the functions as they
    are outside this test (here: a machine without fan hardware, and a fan state of its own, so the
    stray thread below touches nothing real either) and leaves this test's memory and state alone."""
    ctrl, fake_mm = mock_mmio_controller
    offset = ctrl._page_offset
    rest = KibotoState()  # the rest of the process's fan state, as the stray thread sees it
    me = threading.get_ident()
    monkeypatch.setattr(fans_mod, "Z_STATE", ThreadState(fan_state, rest, me))
    _here_only(monkeypatch, fans_mod, "get_mmio_fan_controller", lambda: ctrl, others=lambda: None)
    _here_only(monkeypatch, fans_mod, "_find_hwmon", lambda: None, others=lambda: None)
    assert failsafe_release_fans("shutdown_test")
    said = []

    def stray():
        said.append(set_fan_pwm("manual", custom_pwms={"pwm1": 83, "pwm2": 83}))
        said.append(failsafe_release_fans("stray", lock=True))

    t = threading.Thread(target=stray)
    t.start()
    t.join(timeout=10)
    assert said == [False, False]  # no fan controller where it runs
    assert (fake_mm[offset + 2], fake_mm[offset + 5], fake_mm[offset + 8]) == (FAN_FAILSAFE_PWM, FAN_FAILSAFE_PWM, 0)
    assert fan_state.fans_released is True and fan_state.fans_locked is False
    assert rest.fans_locked is True and rest.fan_driver_mode == "none"  # what it did went to its own state
