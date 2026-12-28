"""Fan control only on boards Kiboto knows; on another PC its fans are only read until an
administrator turns control on and maps them, and the board's own modes come back when control ends
(STORAGE-4)."""

import os

import pytest

from backend.api import fans as fans_api
from backend.hardware import fan_board, fans
from backend.state import Z_STATE


def _put(hw, name, value):
    with open(os.path.join(hw, name), "w") as f:
        f.write(f"{value}\n")


def _get(hw, name):
    with open(os.path.join(hw, name)) as f:
        return f.read().strip()


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A motherboard's fan chip: three fans in the board's own automatic mode (5)."""
    hw = tmp_path / "hwmon3"
    hw.mkdir()
    _put(hw, "name", "nct6775")
    for n, pwm in ((1, 80), (2, 120), (3, 200)):
        _put(hw, f"pwm{n}", pwm)
        _put(hw, f"pwm{n}_enable", 5)
        _put(hw, f"fan{n}_input", 900 + n)
    monkeypatch.setattr(fan_board, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(fan_board, "FAN_STATE_FILE", str(tmp_path / "fan_settings.json"))
    monkeypatch.setattr(fans, "_find_hwmon", lambda: str(hw))
    monkeypatch.setattr(fans_api.cpu, "_find_hwmon", lambda: str(hw))
    monkeypatch.setattr(fans, "is_zettlab_appliance", lambda: False)
    monkeypatch.setattr(fans, "_write_sysfs", fans._write_sysfs_here)
    monkeypatch.delenv(fans.FAN_HOST_ENV, raising=False)
    monkeypatch.setattr(Z_STATE, "fans_locked", False)
    monkeypatch.setattr(Z_STATE, "fan_driver_mode", "none")
    return str(hw)


def test_another_pc_is_only_read_by_default(pc):
    assert fans.read_fans()[:3] == [901, 902, 903]
    assert Z_STATE.fan_driver_mode == "bios"
    assert fans.set_fan_pwm("full") is False and Z_STATE.fan_driver_mode == "bios"
    assert [_get(pc, f"pwm{n}") for n in (1, 2, 3)] == ["80", "120", "200"]
    assert [_get(pc, f"pwm{n}_enable") for n in (1, 2, 3)] == ["5", "5", "5"]
    assert not os.path.exists(fan_board.modes_file())


def test_only_mapped_fans_are_driven_and_get_the_board_back_when_control_ends(pc):
    fan_board.save(True, {"pwm2": "drives", "pwm3": "board"})
    assert fans.set_fan_pwm("auto", custom_pwms={"pwm1": 90, "pwm2": 140}) is True
    assert Z_STATE.fan_driver_mode == "hwmon"
    assert (_get(pc, "pwm2"), _get(pc, "pwm2_enable")) == ("140", "1")  # the faster drive zone
    assert (_get(pc, "pwm1"), _get(pc, "pwm1_enable")) == ("80", "5")  # never written
    assert (_get(pc, "pwm3"), _get(pc, "pwm3_enable")) == ("200", "5")
    fans.set_fan_pwm("auto", custom_pwms={"pwm1": 90, "pwm2": 160})
    fan_board.save(False, {"pwm2": "drives"})
    assert fans.set_fan_pwm("auto") is False and Z_STATE.fan_driver_mode == "bios"
    assert _get(pc, "pwm2_enable") == "5"  # the board's own mode, as it was before the first takeover
    assert fan_board.hand_back(pc, set(), fans._write_sysfs) == []


def test_a_fan_moved_back_to_the_board_is_handed_back_at_once(pc):
    fan_board.save(True, {"pwm1": "drives", "pwm2": "drives"})
    fans.set_fan_pwm("full")
    assert _get(pc, "pwm1_enable") == _get(pc, "pwm2_enable") == "1"
    fan_board.save(True, {"pwm1": "drives", "pwm2": "board"})
    fans.set_fan_pwm("full")
    assert (_get(pc, "pwm1_enable"), _get(pc, "pwm2_enable")) == ("1", "5")


def test_a_fixed_speed_set_by_the_board_comes_back_too(pc):
    _put(pc, "pwm1_enable", 1)
    fan_board.save(True, {"pwm1": "drives"})
    fans.set_fan_pwm("full")
    assert _get(pc, "pwm1") == str(fans.FAN_MAX_PWM)
    assert fans.failsafe_release_fans("shutdown") is True
    assert (_get(pc, "pwm1"), _get(pc, "pwm1_enable")) == ("80", "1")
    assert _get(pc, "pwm2_enable") == "5" and Z_STATE.fans_released


def test_the_saved_mode_is_the_boards_not_kibotos(pc):
    fan_board.save(True, {"pwm1": "drives"})
    fans.set_fan_pwm("full")
    fan_board.remember(pc, "pwm1")  # again while Kiboto drives it: kept as it was
    assert fan_board.hand_back(pc, set(), fans._write_sysfs) == ["pwm1"]
    assert _get(pc, "pwm1_enable") == "5"


def test_a_known_board_is_driven_as_before(pc, monkeypatch):
    monkeypatch.setattr(fans, "is_zettlab_appliance", lambda: True)
    assert fans.set_fan_pwm("full") is True and Z_STATE.fan_driver_mode == "hwmon"
    assert _get(pc, "pwm1") == _get(pc, "pwm2") == str(fans.FAN_MAX_PWM)
    assert _get(pc, "pwm3_enable") == "2"  # the CPU fan to firmware, as before
    assert not os.path.exists(fan_board.modes_file())


@pytest.mark.parametrize("product", ["X570D4U-2L2T", "ROMED6U-2L2T", "ROMED8U-2T"])
def test_a_server_board_that_only_sounds_like_a_known_machine_is_only_read(pc, monkeypatch, product):
    """The board's name holds a Zettlab's (D4U, D6U, D8U): its fans were driven without being asked."""
    from backend.hardware import storage
    from backend.hardware.chassis import ChassisEngine

    dmi = {"sys_vendor": "Some Maker", "product_name": product, "board_name": product}
    monkeypatch.setattr(storage, "_read_dmi_text", lambda f: dmi.get(f, ""))
    monkeypatch.setattr(storage, "_read_dt_text", lambda f="model": "")
    monkeypatch.setattr(ChassisEngine, "_read_dmi_field", staticmethod(lambda f: dmi.get(f, "")))
    monkeypatch.setattr("backend.hardware.unraid.read_unraid_status", lambda: None)
    monkeypatch.setattr(fans, "is_zettlab_appliance", fans._detect_zettlab_appliance)
    assert fans.set_fan_pwm("full") is False and Z_STATE.fan_driver_mode == "bios"
    assert [(_get(pc, f"pwm{n}"), _get(pc, f"pwm{n}_enable")) for n in (1, 2)] == [("80", "5"), ("120", "5")]
    fan_board.save(True, {"pwm2": "drives"})  # an administrator turned control on for one fan
    assert fans.set_fan_pwm("full") is True
    assert _get(pc, "pwm1") == "80" and _get(pc, "pwm2") == str(fans.FAN_MAX_PWM)


def test_a_zettlab_driver_is_known_by_its_name(pc):
    assert not fans.known_board(pc)
    _put(pc, "name", "zettlab_d8_fans")
    assert fans.known_board(pc) and fan_board.driven(True) is None


def test_the_choice_is_checked_and_shown(pc):
    with pytest.raises(ValueError):
        fan_board.save(True, {"fan1": "drives"})
    with pytest.raises(ValueError):
        fan_board.save(True, {"pwm1": "cpu"})
    assert fans_api.get_fan_board() == {
        "known": False,
        "on": False,
        "channels": [{"key": f"pwm{n}", "role": "board"} for n in (1, 2, 3)],
    }
    shown = fans_api.put_fan_board(fans_api.FanBoardIn(on=True, channel_map={"pwm2": "drives"}))
    assert shown["on"] is True and shown["channels"][1] == {"key": "pwm2", "role": "drives"}
    with pytest.raises(fans_api.HTTPException) as e:
        fans_api.put_fan_board(fans_api.FanBoardIn(on=True, channel_map={"pwm0": "drives"}))
    assert e.value.status_code == 400


def test_a_broken_modes_file_or_missing_device_hands_nothing_back(pc):
    assert fan_board.hand_back(None, set(), fans._write_sysfs) == []
    assert fan_board.channels(None) == []
    with open(fan_board.modes_file(), "w") as f:
        f.write("[]")
    assert fan_board.hand_back(pc, set(), fans._write_sysfs) == []
    with open(fan_board.modes_file(), "w") as f:
        f.write('{"nct6775:pwm1": {"enable": "5", "pwm": "80"}}')
    assert fan_board.hand_back(pc, set(), lambda path, value: False) == []  # a write that fails is logged
