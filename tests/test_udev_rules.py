"""Kiboto OS: a UPS on a USB cable may be used by Kiboto's own user, and nothing else."""

import os
import re

from backend.hardware import ups
from backend.services import udev_rules

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES = os.path.join(ROOT, "packaging", "99-kiboto-ups.rules")


def test_only_ups_makers_get_the_group():
    with open(RULES, encoding="utf-8") as f:
        text = f.read()
    vendors = re.findall(
        r'^SUBSYSTEM=="hidraw", ATTRS\{idVendor\}=="([0-9a-f]{4})", GROUP="kiboto", MODE="0660"', text, re.M
    )
    # a maker that makes keyboards too (Dell): only its UPS's own product
    pairs = re.findall(
        r'^SUBSYSTEM=="hidraw", ATTRS\{idVendor\}=="([0-9a-f]{4})", ATTRS\{idProduct\}=="([0-9a-f]{4})", '
        r'GROUP="kiboto", MODE="0660"',
        text,
        re.M,
    )
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
    assert len(vendors) + len(pairs) == len(lines) >= 10  # every rule is one of these, nothing wider
    assert ("047c", "ffff") in pairs and "047c" not in vendors and "03f0" not in vendors
    assert not any("#" in ln for ln in lines)  # udev takes no comment at the end of a rule
    assert set(vendors) <= set(ups.KNOWN_UPS_VENDORS)  # makers Kiboto knows as UPS makers
    for chip_maker in ("04b4", "0001", "048d", "0400", "04d8"):  # used in keyboards and gadgets too
        assert chip_maker not in vendors


def test_the_door_writes_the_rules_once_and_applies_them(tmp_path):
    ran = []
    assert udev_rules.keep_current(ROOT, str(tmp_path), ran.append) == ["99-kiboto-ups.rules"]
    assert ran == [["udevadm", "control", "--reload"], ["udevadm", "trigger", "--subsystem-match=hidraw"]]
    assert (tmp_path / "99-kiboto-ups.rules").stat().st_mode & 0o777 == 0o644
    ran.clear()
    assert udev_rules.keep_current(ROOT, str(tmp_path), ran.append) == [] and ran == []  # nothing again
    assert udev_rules.keep_current(ROOT, str(tmp_path / "none"), ran.append) == []  # no udev here
    assert udev_rules.keep_current(str(tmp_path / "old-release"), str(tmp_path), ran.append) == []


def test_a_ups_that_may_not_be_opened_is_explained_for_the_edition(monkeypatch):
    from backend import runtime

    monkeypatch.setattr(runtime, "native", lambda: True)
    said = ups.no_permission_text("/dev/hidraw0", "050d", "0980")
    assert "Docker" not in said and "(050d:0980)" in said and "NUT" in said
    monkeypatch.setattr(runtime, "native", lambda: False)
    assert "device_cgroup_rules" in ups.no_permission_text("/dev/hidraw0")
    assert ups.KNOWN_UPS_VENDORS["10af"] == "Liebert / Vertiv"
