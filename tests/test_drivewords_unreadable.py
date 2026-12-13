"""drivewords-1: a drive smartctl couldn't open has one verdict on every page, "couldn't read".

The Overview said "Drive sda shows early warning signs" (its stored "warn") while Storage said "All
drives are fine" and the bays "Healthy" (a Drive Health verdict judged from smartctl's empty answer,
which the detail read had also stored as "ok"). No real drive is read here: smartctl is stubbed.
"""

import json
import subprocess
import time

import pytest

from backend.api import chassis as chassis_api
from backend.hardware import disks
from backend.services import status_summary
from backend.state import Z_STATE

OPEN_FAILED = json.dumps(
    {"smartctl": {"exit_status": 2, "messages": [{"string": "Smartctl open device: /dev/sdz failed: No such device"}]}}
)
PASSED = json.dumps({"smart_status": {"passed": True}, "temperature": {"current": 31}, "model_name": "Test drive"})


@pytest.fixture
def unread(monkeypatch):
    """Which drives didn't answer, for this test only."""
    gone: set[str] = set()
    monkeypatch.setattr(disks, "_UNREACHABLE", gone)
    return gone


def _verdict(v, kind="replace"):
    return {"verdict": v, "kind": kind, "summary": "", "ts": time.time()}


def test_the_overview_calls_an_unread_drive_unread_not_warning_or_fine(monkeypatch, unread):
    unread.update({"sda", "sdb", "sdd"})
    monkeypatch.setattr(
        Z_STATE.smart, "cached_data", {"sda": (None, "warn"), "sdb": (None, "warn"), "sdc": (30, "warn")}
    )
    monkeypatch.setattr(
        Z_STATE.smart,
        "verdicts",
        {"sda": _verdict("ok", ""), "sdb": _verdict("now"), "sdd": _verdict("watch")},
    )
    items = {i["subject"]: i for i in status_summary._drives()}
    assert items["sda"]["kind"] == "drive_unreadable"  # its "ok" verdict was judged on nothing
    assert items["sda"]["level"] == "warning" and items["sda"]["open"] == "drives"
    assert items["sdd"]["kind"] == "drive_unreadable"  # "keep an eye on it" isn't a reading either
    assert items["sdb"]["kind"] == "drive_failing"  # a failing verdict from an earlier read still speaks first
    assert items["sdc"]["kind"] == "drive_warning"  # a drive that was read and warns stays a warning
    assert len(items) == 4 and [i["subject"] for i in status_summary._drives()].count("sdb") == 1


def test_a_drive_that_answers_again_leaves_the_list(monkeypatch, unread):
    monkeypatch.setattr(Z_STATE.smart, "cached_data", {"sda": (30, "ok")})
    monkeypatch.setattr(Z_STATE.smart, "verdicts", {})
    assert status_summary._drives() == []
    assert disks.unreadable_drives() == set() and disks.unreadable_drives() is not disks._UNREACHABLE


def test_the_bays_say_cant_read_and_keep_only_a_failing_verdict(monkeypatch, unread):
    unread.update({"sda", "sdb", "nvme0n1"})
    monkeypatch.setattr(
        Z_STATE.smart, "verdicts", {"sda": _verdict("ok", ""), "sdb": _verdict("now"), "sdc": _verdict("ok", "")}
    )
    status = {
        "bays": [{"disk": {"dev": "sda"}}, {"disk": {"dev": "sdb"}}, {"disk": {"dev": "sdc"}}, {"disk": None}],
        "nvme_slots": [{"disk": {"name": "nvme0n1"}}],
    }
    out = chassis_api.with_verdicts(status)
    sda, sdb, sdc = (b["disk"] for b in out["bays"][:3])
    assert sda == {"dev": "sda", "readable": False}  # no "Healthy" from an empty answer
    assert sdb["readable"] is False and sdb["verdict"] == "now"
    assert sdc == {"dev": "sdc", "verdict": "ok", "verdict_label_key": "ok"}  # a drive that answered: as before
    assert out["nvme_slots"][0]["disk"] == {"name": "nvme0n1", "readable": False}


@pytest.fixture
def detail(monkeypatch, unread):
    """fetch_disk_smart_detail with smartctl, sysfs and the event log stubbed; returns (answer, readings, events)."""
    answer = {"rc": 2, "out": OPEN_FAILED}
    readings: dict[str, tuple] = {}
    events: list = []
    monkeypatch.setattr(disks, "_resolve_dev_path", lambda name, **_kw: f"/dev/{name}")
    monkeypatch.setattr(disks, "_get_smart_device_type", lambda name, is_nvme=False, **_kw: "sat")
    monkeypatch.setattr(
        disks.smart_read, "run", lambda args, **_kw: subprocess.CompletedProcess(args, answer["rc"], answer["out"], "")
    )
    monkeypatch.setattr(disks, "log_smart_metrics", lambda *a, **_kw: None)
    monkeypatch.setattr(disks, "_sysfs_removable_fallback", lambda *a, **_kw: None)
    monkeypatch.setattr(disks, "virtual_disk", lambda *a, **_kw: False)
    monkeypatch.setattr(disks, "add_event", lambda *a, **_kw: events.append(a))
    monkeypatch.setattr(disks.Z_STATE.smart, "set_reading", lambda dev, t, h, **_kw: readings.__setitem__(dev, (t, h)))
    from backend.hardware import power_state

    monkeypatch.setattr(power_state, "never_sleeps", lambda *a, **_kw: True)  # no standby probe first
    return answer, readings, events


def test_the_detail_read_of_a_drive_it_couldnt_open_stores_no_ok(detail, unread):
    answer, readings, events = detail
    disks.fetch_disk_smart_detail("sdz")
    assert readings["sdz"][1] == "warn"  # it was "ok": smartctl's empty answer parsed as healthy
    assert "sdz" in disks.unreadable_drives() and len(events) == 1
    answer.update(rc=0, out=PASSED)
    disks.fetch_disk_smart_detail("sdz")
    assert readings["sdz"] == (31, "ok") and "sdz" not in disks.unreadable_drives()


def test_a_virtual_or_flash_disk_without_smart_is_not_called_unreadable(detail, monkeypatch, unread):
    answer, readings, events = detail
    monkeypatch.setattr(disks, "virtual_disk", lambda *a, **_kw: True)
    disks.fetch_disk_smart_detail("sdy")
    assert readings["sdy"][1] != "warn" and not unread and not events
    monkeypatch.setattr(disks, "virtual_disk", lambda *a, **_kw: False)
    monkeypatch.setattr(
        disks, "_sysfs_removable_fallback", lambda *a, **_kw: ("Card", "1", "N/A (Flash Media)", "PASSED", "")
    )
    disks.fetch_disk_smart_detail("sdx")
    assert readings["sdx"][1] != "warn" and not unread and not events
