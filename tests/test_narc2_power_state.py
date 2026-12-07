"""NARC-2: one "is this disk asleep" probe for the whole app, with one rule and one cache."""

import dataclasses
import subprocess

import pytest

from backend import config as _config
from backend.hardware import disks, power_state, smart_engine
from backend.services import rag_standby

STANDBY_OUT = "Device is in STANDBY mode, exit(2)"
OPEN_FAILED = "Smartctl open device: /dev/sdz failed: No such device"


@pytest.fixture
def runs(monkeypatch):
    power_state.forget()
    calls = []
    answer = {"rc": 2, "out": STANDBY_OUT}

    def run(cmd, **kw):
        calls.append(cmd)
        if answer.get("raise"):
            raise answer["raise"]
        return subprocess.CompletedProcess(cmd, answer["rc"], answer["out"], "")

    monkeypatch.setattr(subprocess, "run", run)
    yield calls, answer
    power_state.forget()


def test_one_probe_and_one_cache(runs):
    calls, answer = runs
    assert power_state.probe("/dev/sdx") == power_state.STANDBY
    assert power_state.probe("sdx") == power_state.STANDBY  # from the cache: no second smartctl
    assert len(calls) == 1 and calls[0][:4] == ["smartctl", "-n", "standby", "-i"]
    answer.update(rc=0, out="Power mode is: ACTIVE or IDLE")
    assert power_state.probe("sdx", max_age=0) == power_state.ACTIVE
    assert power_state.probe("sdx", "sat", max_age=0, path="/host/dev/sdx") == power_state.ACTIVE
    assert calls[-1] == ["smartctl", "-n", "standby", "-i", "-d", "sat", "/host/dev/sdx"]


def test_a_drive_that_cant_be_opened_is_not_asleep(runs):
    calls, answer = runs
    answer.update(rc=2, out=OPEN_FAILED)
    assert power_state.probe("sdz") == power_state.UNREACHABLE
    assert power_state.asleep(power_state.UNREACHABLE) is False
    assert rag_standby.is_backing_disk_in_standby("sdz", check_smartctl=True) is False  # the old rule said asleep


def test_unknown_answers_and_the_callers_policy(runs):
    calls, answer = runs
    answer["raise"] = subprocess.TimeoutExpired("smartctl", 6)
    assert power_state.probe("sdw") == power_state.UNKNOWN
    answer["raise"] = FileNotFoundError("no smartctl")
    assert power_state.probe("sdw") == power_state.UNKNOWN
    assert power_state.asleep(power_state.UNKNOWN) is True  # DEFER: leave it alone
    assert power_state.asleep(power_state.UNKNOWN, power_state.CHECK) is False
    assert power_state.probe("nvme0n1") == power_state.ACTIVE and power_state.probe("") == power_state.UNKNOWN
    assert len(calls) == 2  # an unknown answer isn't cached; NVMe and an empty name start nothing


def test_an_unplaced_path_follows_the_callers_policy(monkeypatch):
    monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(_config.SETTINGS, standby_unknown="defer"))
    unknown = rag_standby.UNKNOWN_BACKING_DEV
    assert rag_standby.is_backing_disk_in_standby(unknown) is True
    assert rag_standby.is_backing_disk_in_standby(unknown, unknown=power_state.CHECK) is False
    monkeypatch.setattr(_config, "SETTINGS", dataclasses.replace(_config.SETTINGS, standby_unknown="allow"))
    assert rag_standby.is_backing_disk_in_standby(unknown) is False


def test_every_caller_uses_it(runs):
    calls, answer = runs
    assert disks.is_drive_asleep("sdv") is True
    assert smart_engine.SmartTelemetryEngine.is_device_sleeping("/dev/sdu") is True
    assert rag_standby.is_backing_disk_in_standby("sdt", check_smartctl=True) is True
    assert all(c[:4] == ["smartctl", "-n", "standby", "-i"] for c in calls)
    assert not any("hdparm" in c[0] for c in calls)
    assert disks.Z_STATE.cached_smart_data["sdt"][1] == "standby"  # the rest of the app sees it


# --- a disk with no spin state (a virtual machine's) counts as awake ------------------------------


@pytest.fixture
def vm_sys(tmp_path, monkeypatch):
    """A fake /sys with a QEMU disk behind SCSI (sdq) and a real-looking one (sdr)."""
    for name, model in (("sdq", "QEMU HARDDISK"), ("sdr", "WDC WD40EFRX")):
        (tmp_path / "block" / name / "device").mkdir(parents=True)
        (tmp_path / "block" / name / "device" / "model").write_text(model + "\n", encoding="utf-8")
    monkeypatch.setattr(_config, "HOST_SYS", str(tmp_path))
    monkeypatch.setattr(rag_standby, "_get_unraid_disks_and_shares", lambda: ({}, {}))
    return tmp_path


def test_a_virtual_disk_is_never_asked_and_never_asleep(runs, vm_sys):
    calls, answer = runs  # smartctl says "STANDBY" for every disk it is asked about
    for name in ("vda", "/dev/vdb", "xvda", "sdq", "nvme0n1"):
        assert power_state.never_sleeps(name) and power_state.probe(name) == power_state.ACTIVE
    assert not [c for c in calls if c[0] == "smartctl"]
    assert not power_state.never_sleeps("sdr") and not power_state.never_sleeps("")
    assert power_state.probe("sdr") == power_state.STANDBY  # a real disk is still asked


def test_a_stale_standby_reading_of_a_virtual_disk_holds_no_folder_up(runs, monkeypatch, vm_sys):
    """A VM trial: listing a folder on a virtio disk answered 428 folder.wake ("disk asleep")."""
    for name in ("vdb", "sdq", "sdr"):
        monkeypatch.setitem(rag_standby.Z_STATE.cached_smart_data, name, (None, "standby"))
    assert rag_standby.is_backing_disk_in_standby("vdb") is False
    assert rag_standby.is_backing_disk_in_standby("sdq") is False
    assert rag_standby.is_backing_disk_in_standby("vdb,vdc", check_smartctl=True) is False
    assert rag_standby.is_backing_disk_in_standby("sdr") is True  # a real disk's reading still counts
    from backend.api.files import browse

    folder = vm_sys / "share"
    folder.mkdir()
    monkeypatch.setattr(browse, "_contained", lambda path, must_exist=False: str(folder))
    monkeypatch.setattr(rag_standby, "resolve_path_backing_dev", lambda path: "vdb")
    assert browse.folder_asleep(str(folder)) is False
    monkeypatch.setattr(rag_standby, "resolve_path_backing_dev", lambda path: "sdr")
    assert browse.folder_asleep(str(folder)) is True


def test_drive_health_reads_a_virtual_disk_without_asking_its_sleep(runs, monkeypatch, vm_sys):
    calls, answer = runs
    monkeypatch.setattr(disks, "_resolve_dev_path", lambda name, **_kw: f"/dev/{name}")
    monkeypatch.setattr(disks, "_get_smart_device_type", lambda name, is_nvme=False, **_kw: "sat")
    monkeypatch.setattr(disks.smart_read, "run", lambda args, **_kw: subprocess.run(["smartctl", *args]))
    monkeypatch.setattr(disks, "log_smart_metrics", lambda *a, **_kw: None)
    detail = disks.fetch_disk_smart_detail("vdb")
    assert detail.get("is_standby") is not True and detail.get("health") != "STANDBY"
    smartctl = [c for c in calls if c[0] == "smartctl"]
    assert smartctl and not any("standby" in c for c in smartctl)
    assert disks.Z_STATE.cached_smart_data.get("vdb", (None, None))[1] != "standby"
