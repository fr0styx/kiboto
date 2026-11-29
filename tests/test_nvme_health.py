"""Unit tests for NVMe controller health, wear endurance & PCIe link telemetry."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.hardware import nvme_health

SAMPLE_SMART = json.dumps(
    {
        "nvme_smart_health_information_log": {
            "critical_warning": 0,
            "temperature": 42,
            "available_spare": 100,
            "available_spare_threshold": 10,
            "percentage_used": 14,
            "data_units_read": 1000,
            "data_units_written": 2000,
            "power_cycles": 45,
            "power_on_hours": 1200,
            "unsafe_shutdowns": 2,
            "media_errors": 0,
            "num_err_log_entries": 0,
        }
    }
)

SAMPLE_WORN = json.dumps(
    {
        "nvme_smart_health_information_log": {
            "critical_warning": 0,
            "temperature": 74,
            "available_spare": 15,
            "available_spare_threshold": 10,
            "percentage_used": 95,
            "media_errors": 2,
        }
    }
)


def test_parse_nvme_smart_json():
    parsed = nvme_health.parse_nvme_smart_json(SAMPLE_SMART)
    assert parsed["temperature_c"] == 42
    assert parsed["percentage_used"] == 14
    assert parsed["bytes_read"] == 512_000_000
    assert parsed["bytes_written"] == 1_024_000_000
    assert nvme_health.parse_nvme_smart_json("") == {}
    assert nvme_health.parse_nvme_smart_json("not json") == {}


def test_collect_reads_sysfs_and_flags_wear(tmp_path: Path):
    c0 = tmp_path / "nvme0"
    (c0 / "device").mkdir(parents=True)
    (c0 / "model").write_text("NVMe SSD 1TB\n", encoding="utf-8")
    (c0 / "serial").write_text("SN001\n", encoding="utf-8")
    (c0 / "firmware_rev").write_text("1B2Q\n", encoding="utf-8")
    (c0 / "state").write_text("live\n", encoding="utf-8")
    (c0 / "transport").write_text("pcie\n", encoding="utf-8")
    (c0 / "device" / "current_link_speed").write_text("16.0 GT/s PCIe\n", encoding="utf-8")
    (c0 / "device" / "current_link_width").write_text("4\n", encoding="utf-8")

    c1 = tmp_path / "nvme1"
    c1.mkdir()
    (c1 / "model").write_text("NVMe Cache 500GB\n", encoding="utf-8")
    (c1 / "state").write_text("live\n", encoding="utf-8")

    def fake_run(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[-1] == "/dev/nvme0":
            return 0, SAMPLE_SMART, ""
        return 0, SAMPLE_WORN, ""

    res = nvme_health.collect(sys_nvme_root=str(tmp_path), do=fake_run)
    assert res["available"] is True
    assert res["controller_count"] == 2
    assert res["attention_count"] == 1
    assert res["controllers"][0]["status"] == "ok"
    assert res["controllers"][0]["link_width"] == "x4"
    assert res["controllers"][1]["status"] == "critical"
    assert res["controllers"][1]["media_errors"] == 2


def test_collect_missing_sysfs(tmp_path: Path):
    res = nvme_health.collect(sys_nvme_root=str(tmp_path / "missing"))
    assert res["available"] is False
    assert res["controllers"] == []


def test_api_nvme_health_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        nvme_health,
        "collect",
        lambda: {
            "available": True,
            "controller_count": 1,
            "attention_count": 0,
            "controllers": [
                {"controller": "nvme0", "model": "NVMe SSD", "percentage_used": 5, "status": "ok", "hint": ""}
            ],
        },
    )
    r = client.get("/api/storage/disks/nvme-health", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["controller_count"] == 1
    assert body["controllers"][0]["controller"] == "nvme0"


def test_nvme_classify_and_edge_cases(tmp_path: Path):
    assert nvme_health.parse_nvme_smart_json("[]") == {}
    assert nvme_health.parse_nvme_smart_json(json.dumps({"nvme_smart_health_information_log": "bad"})) == {}
    assert (
        nvme_health.parse_nvme_smart_json(
            json.dumps({"nvme_smart_health_information_log": {"temperature": "bad", "media_errors": True}})
        )["temperature_c"]
        is None
    )
    assert nvme_health._read_sysfs_text(str(tmp_path), "../../etc/passwd") == ""

    assert nvme_health._classify_nvme({"critical_warning": 1})[0] == "critical"
    assert nvme_health._classify_nvme({"available_spare_pct": 10, "available_spare_threshold_pct": 10})[0] == "critical"
    assert nvme_health._classify_nvme({"percentage_used": 92})[0] == "attention"
    assert nvme_health._classify_nvme({"temperature_c": 72})[0] == "attention"
    assert nvme_health._classify_nvme({"state": "resetting"})[0] == "attention"
