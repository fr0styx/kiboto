"""Unit tests for systemd boot time & startup unit profiler."""

from __future__ import annotations

import pytest

from backend.services import host_boot

SAMPLE_TIME = (
    "Startup finished in 3.200s (firmware) + 1.500s (loader) + 2.100s (kernel) + 8.450s (userspace) = 15.250s\n"
    "graphical.target reached after 8.400s in userspace.\n"
)

SAMPLE_BLAME = """1min 2.500s zfs-import-cache.service
3.120s docker.service
450ms systemd-udev-settle.service
"""


def test_parse_duration_and_boot_time():
    assert host_boot.parse_duration_ms("1min 2.500s") == 62500
    assert host_boot.parse_duration_ms("450ms") == 450
    assert host_boot.parse_duration_ms("500us") == 0
    assert host_boot.parse_duration_ms("") == 0

    t = host_boot.parse_boot_time(SAMPLE_TIME)
    assert t["firmware_ms"] == 3200
    assert t["loader_ms"] == 1500
    assert t["kernel_ms"] == 2100
    assert t["userspace_ms"] == 8450
    assert t["total_ms"] == 15250

    units = host_boot.parse_boot_blame(SAMPLE_BLAME, limit=10)
    assert len(units) == 3
    assert units[0]["unit"] == "zfs-import-cache.service"
    assert units[0]["duration_ms"] == 62500


def test_get_boot_profile_here_and_wrappers(monkeypatch: pytest.MonkeyPatch):
    def fake_run(cmd: list[str]) -> tuple[int, str, str]:
        if "time" in cmd:
            return 0, SAMPLE_TIME, ""
        return 0, SAMPLE_BLAME, ""

    res = host_boot.get_boot_profile_here(limit=20, do=fake_run)
    assert res["available"] is True
    assert res["total_ms"] == 15250
    assert len(res["units"]) == 3

    fail = host_boot.get_boot_profile_here(do=lambda _c: (1, "", "no systemd"))
    assert fail["available"] is False

    monkeypatch.setattr(host_boot.shutil, "which", lambda _n: None)
    assert host_boot.get_boot_profile_here()["available"] is False

    called = {}
    monkeypatch.setattr(
        host_boot.door,
        "via",
        lambda op, _fn, **kw: called.setdefault("res", (op, kw)),
    )
    assert host_boot.get_boot_profile(limit=15) == ("machine.boot_profile", {"limit": 15})


def test_api_machine_boot_profile_ok_and_500(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_boot,
        "get_boot_profile",
        lambda limit=30: {
            "available": True,
            "summary": "Startup finished in 10.0s",
            "total_ms": 10000,
            "firmware_ms": 2000,
            "loader_ms": 1000,
            "kernel_ms": 2000,
            "initrd_ms": 0,
            "userspace_ms": 5000,
            "units": [{"unit": "docker.service", "duration_text": "3.1s", "duration_ms": 3100}],
        },
    )
    r = client.get("/api/system/machine/boot-profile?limit=15", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total_ms"] == 10000
    assert body["units"][0]["unit"] == "docker.service"

    monkeypatch.setattr(
        host_boot, "get_boot_profile", lambda limit=30: (_ for _ in ()).throw(RuntimeError("dbus fail"))
    )
    r500 = client.get("/api/system/machine/boot-profile", headers=auth_headers)
    assert r500.status_code == 500
    assert "dbus fail" not in r500.text
