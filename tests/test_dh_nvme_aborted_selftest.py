"""Drive Health B11: an NVMe self-test that was stopped before it finished (a restart, a reset, the
drive's own abort) counted as failed. smartctl reports the drive's Self-test Result code, and Kiboto
took any code but 0 as a failure: an aborted test raised the critical "Hardware Failure" alert and
turned a healthy drive's verdict into "Replace now". Codes 1-4, 8 and 9 are aborted kinds; 5-7 are
real failures (NVMe base specification, Self-test Result). The recordings are smartctl -x -j output."""

import json
import os
import subprocess
import time

import pytest

from backend import drive_health
from backend.hardware import disks
from backend.state import Z_STATE

HERE = os.path.dirname(os.path.abspath(__file__))


def load(name):
    with open(os.path.join(HERE, "fixtures", "smartctl", name), encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def watch(monkeypatch):
    """A short test Kiboto started on nvme0n1 that has just ended; smartctl answers with `out["doc"]`."""
    out = {"doc": None}
    events, logged, notes = [], [], []

    def run(args, timeout, **_kw):
        if "-j" in args:
            return subprocess.CompletedProcess(["smartctl", *args], 0, json.dumps(out["doc"]), "")
        return subprocess.CompletedProcess(["smartctl", *args], 0, "", "")

    monkeypatch.setattr("backend.hardware.smart_read.run", run)
    monkeypatch.setattr(disks, "_resolve_dev_path", lambda d: "/dev/" + d)
    monkeypatch.setattr(disks, "_get_smart_device_type", lambda d, nvme=False, **_kw: "nvme")
    monkeypatch.setattr(disks, "add_event", lambda **kw: events.append(kw))
    monkeypatch.setattr(disks, "log_smart_test_result", lambda **kw: logged.append(kw))
    monkeypatch.setattr(disks, "send_notification", lambda **kw: notes.append(kw))
    with Z_STATE.lock:
        saved = dict(Z_STATE.active_smart_tests)
        Z_STATE.active_smart_tests.clear()
        Z_STATE.active_smart_tests["nvme0n1"] = {
            "start_time": time.time() - 120,
            "test_type": "short",
            "model": "Example NVMe 1TB",
            "serial": "NVSELF0001",
            "is_nvme": True,
        }
    yield out, events, logged, notes
    with Z_STATE.lock:
        Z_STATE.active_smart_tests.clear()
        Z_STATE.active_smart_tests.update(saved)


def test_an_aborted_nvme_test_raises_no_alert(watch):
    out, events, logged, notes = watch
    out["doc"] = load("nvme_selftest_aborted_x.json")
    disks.check_active_smart_tests()
    assert logged[0]["status"] == "ABORTED" and logged[0]["passed"] is False
    assert events[0]["level"] == "warning"
    assert notes == []  # no "S.M.A.R.T. Hardware Failure"
    assert "nvme0n1" not in Z_STATE.active_smart_tests


def test_a_failed_nvme_test_still_alerts(watch):
    out, events, logged, notes = watch
    out["doc"] = load("nvme_selftest_failed_x.json")
    disks.check_active_smart_tests()
    assert logged[0]["status"] == "FAILED"
    assert notes and notes[0]["level"] == "critical" and "Hardware Failure" in notes[0]["title"]


def test_an_aborted_nvme_test_changes_no_verdict():
    result = drive_health.assess(
        drive_health.read_smartctl(load("nvme_selftest_aborted_x.json")), [], [], careful=False
    )
    assert result["verdict"] != "now"
    assert not [f for f in result["findings"] if f["code"] == "self_test_failed"]
    tests = drive_health.read_smartctl(load("nvme_selftest_aborted_x.json"))["self_tests"]
    assert tests[0]["aborted"] is True and tests[0]["passed"] is None
    assert tests[1]["passed"] is True


def test_a_failed_nvme_test_is_still_replace_now():
    result = drive_health.assess(drive_health.read_smartctl(load("nvme_selftest_failed_x.json")), [], [], careful=False)
    assert result["verdict"] == "now"
    assert "Its last self-test failed" in json.dumps(result["findings"])


@pytest.mark.parametrize("code", [1, 2, 3, 4, 8, 9])
def test_every_aborted_kind_is_aborted(code):
    assert drive_health.nvme_test_passed(code) is None
    entries = disks._parse_self_test_log({"nvme_self_test_log": {"table": [{"self_test_result": {"value": code}}]}})
    assert entries[0]["aborted"] is True and entries[0]["passed"] is False


@pytest.mark.parametrize("code", [5, 6, 7])
def test_every_failure_kind_is_failed(code):
    assert drive_health.nvme_test_passed(code) is False
    entries = disks._parse_self_test_log({"nvme_self_test_log": {"table": [{"self_test_result": {"value": code}}]}})
    assert entries[0]["aborted"] is False and entries[0]["passed"] is False


def test_the_newest_finished_test_counts_past_an_aborted_one():
    """A test stopped after a failed one hides nothing: the failed one still counts."""
    doc = load("nvme_selftest_failed_x.json")
    table = doc["nvme_self_test_log"]["table"]
    table.insert(
        0, {"self_test_code": {"value": 1}, "self_test_result": {"value": 8, "string": "Aborted: unknown reason"}}
    )
    assert drive_health.assess(drive_health.read_smartctl(doc), [], [], careful=False)["verdict"] == "now"


def test_kibotos_aborted_run_is_no_recent_test():
    readings = drive_health.read_smartctl(load("nvme_selftest_aborted_x.json"))
    now = time.time()
    aborted = [{"status": "ABORTED", "passed": False, "ts": now - 60}]
    keys = json.dumps(drive_health.assess(readings, [], aborted, now=now, careful=False)["findings"])
    assert "no_recent_test" in keys
    passed = [{"status": "PASSED", "passed": True, "ts": now - 60}]
    keys = json.dumps(drive_health.assess(readings, [], passed, now=now, careful=False)["findings"])
    assert "no_recent_test" not in keys


def test_text_results_say_aborted_too():
    entries = disks._parse_self_test_log({"nvme_self_test_log": {"table": [{"result": "Aborted: Controller Reset"}]}})
    assert entries[0]["aborted"] is True and entries[0]["passed"] is False
