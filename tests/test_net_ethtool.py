"""Unit tests for NIC hardware offloads, ring buffers & driver firmware inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import net_ethtool


def test_parsers_extract_driver_features_and_rings():
    drv = net_ethtool.parse_ethtool_driver(
        "driver: igc\nversion: 6.12.0\nfirmware-version: 2017:888d\nbus-info: 0000:02:00.0\nno-colon\n"
    )
    assert drv == {"driver": "igc", "version": "6.12.0", "firmware": "2017:888d", "bus_info": "0000:02:00.0"}

    feats = net_ethtool.parse_ethtool_features(
        "Features for eth0:\nrx-checksumming: on\ntcp-segmentation-offload: on\ngeneric-receive-offload: off [fixed]\nignored: on\n"
    )
    assert feats["rx-checksumming"] == "on"
    assert feats["tcp-segmentation-offload"] == "on"
    assert feats["generic-receive-offload"] == "off"

    rings = net_ethtool.parse_ethtool_rings(
        "Ring parameters for eth0:\nPre-set maximums:\nRX: 4096\nTX: 4096\nRX Mini: n/a\n"
        "Current hardware settings:\nRX: 512\nTX: 1024\n"
    )
    assert rings == {"rx_max": 4096, "tx_max": 4096, "rx_current": 512, "tx_current": 1024}


def test_collect_with_ethtool_and_sysfs_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    eth0 = tmp_path / "eth0"
    eth0.mkdir()
    (eth0 / "operstate").write_text("up\n", encoding="utf-8")
    (eth0 / "speed").write_text("2500\n", encoding="utf-8")
    (eth0 / "mtu").write_text("1500\n", encoding="utf-8")
    (tmp_path / "lo").mkdir()
    (tmp_path / "veth123").mkdir()

    monkeypatch.setattr(net_ethtool.shutil, "which", lambda _n: "/usr/sbin/ethtool")

    def fake_run(cmd: list[str]) -> tuple[int, str, str]:
        flag = cmd[1]
        if flag == "-i":
            return 0, "driver: igc\nversion: 6.12\nfirmware-version: 2.0\nbus-info: 0000:01:00.0\n", ""
        if flag == "-k":
            return 0, "generic-receive-offload: off\nrx-checksumming: on\n", ""
        return 0, "Pre-set maximums:\nRX: 4096\nTX: 4096\nCurrent hardware settings:\nRX: 512\nTX: 512\n", ""

    res = net_ethtool.collect(str(tmp_path), do=fake_run)
    assert res["available"] is True
    assert res["ethtool_present"] is True
    assert len(res["interfaces"]) == 1
    assert res["interfaces"][0]["driver"] == "igc"
    assert "RX ring" in res["interfaces"][0]["hint"]

    # GRO warning branch when ring ratio is healthy
    def fake_run_gro(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[1] == "-k":
            return 0, "generic-receive-offload: off\n", ""
        if cmd[1] == "-g":
            return 0, "Pre-set maximums:\nRX: 1024\nCurrent hardware settings:\nRX: 1024\n", ""
        raise OSError("boom")

    res_gro = net_ethtool.collect(str(tmp_path), do=fake_run_gro)
    assert "GRO is disabled" in res_gro["interfaces"][0]["hint"]

    # Missing sysfs & bad iface guard
    assert net_ethtool.collect(str(tmp_path / "nope"))["available"] is False
    assert net_ethtool._run_ethtool(fake_run, "/usr/sbin/ethtool", "-i", "bad iface!") == ""
    assert net_ethtool._read_sys(str(tmp_path), "../outside") == ""


def test_api_network_ethtool_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        net_ethtool,
        "collect",
        lambda: {
            "available": True,
            "ethtool_present": True,
            "interfaces": [
                {
                    "name": "eth0",
                    "operstate": "up",
                    "speed_mbps": 10000,
                    "mtu": 9000,
                    "driver": "atlantic",
                    "driver_version": "6.12",
                    "firmware": "3.1.121",
                    "bus_info": "0000:03:00.0",
                    "offloads": {"generic-receive-offload": "on"},
                    "rings": {"rx_max": 8192, "tx_max": 8192, "rx_current": 4096, "tx_current": 4096},
                    "hint": "",
                }
            ],
        },
    )
    r = client.get("/api/network/diagnostics/ethtool", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["interfaces"][0]["driver"] == "atlantic"
    assert body["interfaces"][0]["rings"]["rx_current"] == 4096
