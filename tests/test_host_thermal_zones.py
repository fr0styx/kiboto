"""Unit tests for Linux thermal zones & cooling devices inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_thermal_zones


def test_collect_reads_thermal_zones_trip_points_and_throttling(tmp_path: Path):
    z0 = tmp_path / "thermal_zone0"
    z0.mkdir()
    (z0 / "type").write_text("x86_pkg_temp\n", encoding="utf-8")
    (z0 / "temp").write_text("54500\n", encoding="utf-8")
    (z0 / "trip_point_0_temp").write_text("105000\n", encoding="utf-8")
    (z0 / "trip_point_0_type").write_text("critical\n", encoding="utf-8")
    (z0 / "trip_point_bad_temp").write_text("90000\n", encoding="utf-8")

    z1 = tmp_path / "thermal_zone1"
    z1.mkdir()
    (z1 / "type").write_text("acpitz\n", encoding="utf-8")
    (z1 / "temp").write_text("notanumber\n", encoding="utf-8")

    c0 = tmp_path / "cooling_device0"
    c0.mkdir()
    (c0 / "type").write_text("Processor\n", encoding="utf-8")
    (c0 / "cur_state").write_text("2\n", encoding="utf-8")
    (c0 / "max_state").write_text("10\n", encoding="utf-8")

    res = host_thermal_zones.collect(str(tmp_path))
    assert res["available"] is True
    assert res["throttling_count"] == 1
    assert res["zones"][0]["type"] == "x86_pkg_temp"
    assert res["zones"][0]["temp_c"] == 54.5
    assert res["zones"][0]["critical_c"] == 105.0
    assert res["cooling_devices"][0]["throttled"] is True

    assert host_thermal_zones._millideg_to_c("") is None
    assert host_thermal_zones._millideg_to_c("999999") is None
    assert host_thermal_zones.collect(str(tmp_path / "missing"))["available"] is False
    assert host_thermal_zones._read_text(str(tmp_path), "../escape") == ""


def test_api_machine_thermal_zones_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_thermal_zones,
        "collect",
        lambda: {
            "available": True,
            "throttling_count": 0,
            "zones": [
                {
                    "zone": "thermal_zone0",
                    "type": "x86_pkg_temp",
                    "temp_c": 46.0,
                    "critical_c": 100.0,
                    "trip_points": [{"type": "critical", "temp_c": 100.0}],
                }
            ],
            "cooling_devices": [
                {"device": "cooling_device0", "type": "Processor", "cur_state": 0, "max_state": 10, "throttled": False}
            ],
        },
    )
    r = client.get("/api/system/machine/thermal-zones", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["zones"][0]["temp_c"] == 46.0
    assert body["cooling_devices"][0]["max_state"] == 10
