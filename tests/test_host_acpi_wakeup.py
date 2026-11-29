"""Unit tests for ACPI wakeup sources & sleep states auditor."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_acpi_wakeup


def test_parsers_and_collect_acpi_wakeup(tmp_path: Path):
    proc = tmp_path / "proc"
    sys = tmp_path / "sys"
    (proc / "acpi").mkdir(parents=True)
    (sys / "power").mkdir(parents=True)
    (proc / "acpi" / "wakeup").write_text(
        "Device\tS-state\t  Status   Sysfs node\n"
        "XHC \t  S4\t*enabled   pci:0000:00:14.0\n"
        "GLAN\t  S4\t*disabled  pci:0000:00:1f.6\n"
        "SHORT\n",
        encoding="utf-8",
    )
    (sys / "power" / "state").write_text("freeze mem disk\n", encoding="utf-8")
    (sys / "power" / "mem_sleep").write_text("s2idle [deep]\n", encoding="utf-8")

    res = host_acpi_wakeup.collect(proc_root=str(proc), sys_root=str(sys))
    assert res["available"] is True
    assert res["sleep_states"] == ["freeze", "mem", "disk"]
    assert res["mem_sleep_active"] == "deep"
    assert res["mem_sleep_modes"] == ["s2idle", "deep"]
    assert res["enabled_count"] == 1
    assert res["total_count"] == 2
    assert res["devices"][0]["device"] == "XHC"
    assert res["devices"][0]["enabled"] is True

    assert host_acpi_wakeup.collect(proc_root=str(tmp_path / "p"), sys_root=str(tmp_path / "s"))["available"] is False
    assert host_acpi_wakeup._read_text(str(proc), "../escape") == ""


def test_api_machine_acpi_wakeup_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_acpi_wakeup,
        "collect",
        lambda: {
            "available": True,
            "sleep_states": ["freeze", "mem"],
            "mem_sleep_active": "deep",
            "mem_sleep_modes": ["s2idle", "deep"],
            "enabled_count": 1,
            "total_count": 1,
            "devices": [{"device": "GLAN", "sleep_state": "S4", "enabled": True, "sysfs_node": "pci:0000:00:1f.6"}],
        },
    )
    r = client.get("/api/system/machine/acpi-wakeup", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["mem_sleep_active"] == "deep"
    assert body["devices"][0]["device"] == "GLAN"
