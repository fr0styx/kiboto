"""Unit tests for PCIe link speed/width negotiation & bottleneck auditor."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from backend.services import host_pcie_links


def test_parsers_and_collect_detect_downgraded_links(tmp_path: Path):
    assert host_pcie_links.parse_gts("16.0 GT/s PCIe") == 16.0
    assert host_pcie_links.parse_gts("Unknown") == 0.0
    assert host_pcie_links.parse_width("x4") == 4
    assert host_pcie_links.parse_width("bad") == 0

    # Downgraded lane width NVMe
    d1 = tmp_path / "0000:01:00.0"
    d1.mkdir()
    (d1 / "current_link_speed").write_text("16.0 GT/s PCIe\n", encoding="utf-8")
    (d1 / "max_link_speed").write_text("16.0 GT/s PCIe\n", encoding="utf-8")
    (d1 / "current_link_width").write_text("2\n", encoding="utf-8")
    (d1 / "max_link_width").write_text("4\n", encoding="utf-8")
    (d1 / "vendor").write_text("0x144d\n", encoding="utf-8")
    (d1 / "device").write_text("0xa80a\n", encoding="utf-8")
    (d1 / "power_state").write_text("D0\n", encoding="utf-8")
    drv_target = tmp_path / "nvme_drv" / "nvme"
    drv_target.mkdir(parents=True)
    os.symlink(drv_target, d1 / "driver")

    # Downgraded speed NIC
    d2 = tmp_path / "0000:02:00.0"
    d2.mkdir()
    (d2 / "current_link_speed").write_text("5.0 GT/s PCIe\n", encoding="utf-8")
    (d2 / "max_link_speed").write_text("8.0 GT/s PCIe\n", encoding="utf-8")
    (d2 / "current_link_width").write_text("4\n", encoding="utf-8")
    (d2 / "max_link_width").write_text("4\n", encoding="utf-8")

    # Non-PCIe device (no speed files) and non-matching name
    (tmp_path / "0000:00:00.0").mkdir()
    (tmp_path / "not-a-pci").mkdir()

    res = host_pcie_links.collect(str(tmp_path))
    assert res["available"] is True
    assert res["device_count"] == 2
    assert res["downgraded_count"] == 2
    assert res["devices"][0]["driver"] == "nvme"
    assert "x2 width" in res["devices"][0]["hint"]
    assert "5.0 GT/s" in res["devices"][1]["hint"]

    assert host_pcie_links.collect(str(tmp_path / "missing"))["available"] is False
    assert host_pcie_links._read_text(str(tmp_path), "../escape") == ""


def test_api_machine_pcie_links_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_pcie_links,
        "collect",
        lambda: {
            "available": True,
            "device_count": 1,
            "downgraded_count": 0,
            "devices": [
                {
                    "address": "0000:01:00.0",
                    "driver": "nvme",
                    "vendor": "0x144d",
                    "device_id": "0xa80a",
                    "current_speed": "16.0 GT/s PCIe",
                    "max_speed": "16.0 GT/s PCIe",
                    "current_width": 4,
                    "max_width": 4,
                    "power_state": "D0",
                    "downgraded": False,
                    "hint": "",
                }
            ],
        },
    )
    r = client.get("/api/system/machine/pcie-links", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["device_count"] == 1
    assert body["devices"][0]["driver"] == "nvme"
