"""Drive Health's home page reads two more things from GET /api/drives/health: each drive's kind
(hard drive, SSD, NVMe) for its name ("8 TB hard drive"), and the usual warning and too-hot levels
per kind for the temperature bars. Neither wakes a drive."""

import pytest

from backend import drive_health
from backend.api import drives

DISKS = [
    {"dev": "sda", "model": "Example HDD", "serial": "A1", "role": "data", "transport": "sata"},
    {"dev": "sdb", "model": "Example SSD", "serial": "B2", "role": "cache", "transport": "sata"},
    {"dev": "sdc", "model": "Example HDD", "serial": "C3", "role": "data", "transport": "sata"},
    {"dev": "nvme0n1", "model": "Example NVMe", "serial": "N4", "role": "cache", "transport": "nvme"},
    {"dev": "sdd", "model": "Stick", "serial": "D5", "role": "data", "transport": "usb"},
]


@pytest.fixture
def fake_drives(monkeypatch):
    woke = []

    def detail(dev, wake, **_kw):
        woke.append(wake)
        if dev == "sdc":  # asleep: judged on its history, its spin speed not read
            return {"dev": dev, "is_standby": True, "temp": 30, "drive_health": {"verdict": "ok", "identity": {}}}
        rpm = {"sda": 7200, "sdb": 0}.get(dev)
        ident = {"rotation_rpm": rpm} if rpm is not None else {}
        return {"dev": dev, "is_standby": False, "temp": 35, "drive_health": {"verdict": "ok", "identity": ident}}

    from backend.hardware import disks

    monkeypatch.setattr(drives, "_discover_disks", lambda: DISKS)
    monkeypatch.setattr(disks, "fetch_disk_smart_detail", detail)
    disks._DETAIL_CACHE.clear()
    yield woke
    disks._DETAIL_CACHE.clear()


def test_each_drive_says_its_kind_without_waking_any(client, auth_headers, fake_drives):
    r = client.get("/api/drives/health?refresh=1", headers=auth_headers)
    assert r.status_code == 200, r.text
    kinds = {d["dev"]: d["kind"] for d in r.json()["drives"]}
    assert kinds == {"sda": "hdd", "sdb": "ssd", "sdc": "hdd", "nvme0n1": "nvme", "sdd": ""}
    assert fake_drives and not any(fake_drives)


def test_the_usual_limits_follow_the_warning_level_set_for_hard_drives(client, auth_headers, fake_drives, monkeypatch):
    monkeypatch.setattr(drive_health, "_HDD_WARN", {"c": 47})
    data = client.get("/api/drives/health?refresh=1", headers=auth_headers).json()
    hdd, nvme = data["limits"]["hdd"], data["limits"]["nvme"]
    assert hdd[0] == 47 and hdd[1] >= hdd[0]
    assert list(drive_health.usual_limits(True)) == nvme


def test_kind_rules():
    assert drives._kind("nvme1n1", {}, {}, False) == "nvme"
    assert drives._kind("sda", {"transport": "nvme"}, {}, False) == "nvme"
    assert drives._kind("sda", {}, {"identity": {"protocol": "nvme"}}, False) == "nvme"
    assert drives._kind("sda", {}, {"identity": {"rotation_rpm": 5400}}, False) == "hdd"
    assert drives._kind("sda", {}, {"identity": {"rotation_rpm": 0}}, False) == "ssd"
    assert drives._kind("sda", {}, {}, True) == "hdd"
    assert drives._kind("sda", {}, {}, False) == ""


def test_the_settings_say_how_often_awake_drives_are_read(client, auth_headers, fake_drives, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "SMART_POLL_INTERVAL_HDD", 45)
    monkeypatch.setattr(config, "SMART_POLL_INTERVAL_NVME", 60)
    monkeypatch.setattr(config, "SMART_IDLE_POLL", 1800)
    monkeypatch.setattr(config, "SMART_IDLE_ADAPTIVE", True)
    data = client.get("/api/drives/health?refresh=1", headers=auth_headers).json()
    assert data["intervals"] == {"hdd": 45.0, "nvme": 60.0, "idle": 1800.0}
    monkeypatch.setattr(config, "SMART_IDLE_ADAPTIVE", False)
    assert drives._intervals()["idle"] == 0.0
    assert not any(fake_drives)
