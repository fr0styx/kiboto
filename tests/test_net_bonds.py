"""Unit tests for NIC bonding, Linux bridge & 802.1Q VLAN health inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import net_bonds


def test_collect_reads_bonds_bridges_and_vlans(tmp_path: Path):
    proc = tmp_path / "proc"
    sys_net = tmp_path / "sys_net"
    (proc / "net" / "bonding").mkdir(parents=True)
    (proc / "net" / "vlan").mkdir(parents=True)

    (proc / "net" / "bonding" / "bond0").write_text(
        "Bonding Mode: fault-tolerance (active-backup)\n"
        "Currently Active Slave: eth1\n"
        "MII Status: up\n"
        "Slave Interface: eth0\n"
        "MII Status: down\n"
        "Speed: Unknown\n"
        "Link Failure Count: 3\n"
        "Slave Interface: eth1\n"
        "MII Status: up\n"
        "Speed: 10000 Mbps\n"
        "Link Failure Count: 0\n",
        encoding="utf-8",
    )
    (proc / "net" / "vlan" / "config").write_text(
        "VLAN Dev name    | VLAN ID\nName-Type: VLAN_NAME_TYPE_RAW_PLUS_VID_NO_PAD\n"
        "eth1.20        | 20  | eth1\n"
        "bad | notnum | eth0\n",
        encoding="utf-8",
    )

    br0 = sys_net / "br0"
    (br0 / "bridge").mkdir(parents=True)
    (br0 / "bridge" / "stp_state").write_text("1\n", encoding="utf-8")
    (br0 / "brif").mkdir()
    (br0 / "brif" / "bond0").write_text("", encoding="utf-8")
    (sys_net / "eth0").mkdir()

    res = net_bonds.collect(proc_root=str(proc), sys_net=str(sys_net))
    assert res["available"] is True
    assert res["degraded_bonds"] == 1
    assert res["bonds"][0]["name"] == "bond0"
    assert res["bonds"][0]["active_slave"] == "eth1"
    assert res["bonds"][0]["slaves"][0]["link_failures"] == 3
    assert res["bridges"][0] == {"name": "br0", "stp_enabled": True, "ports": ["bond0"]}
    assert res["vlans"] == [{"interface": "eth1.20", "vid": 20, "parent": "eth1"}]

    assert net_bonds.collect(proc_root=str(tmp_path / "p"), sys_net=str(tmp_path / "s"))["available"] is False
    assert net_bonds._read_text(str(proc), "../escape") == ""


def test_api_network_bonds_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        net_bonds,
        "collect",
        lambda: {
            "available": True,
            "degraded_bonds": 0,
            "bonds": [
                {
                    "name": "bond0",
                    "mode": "IEEE 802.3ad",
                    "mii_status": "up",
                    "active_slave": "",
                    "degraded": False,
                    "slaves": [{"name": "eth0", "mii_status": "up", "speed": "2500 Mbps", "link_failures": 0}],
                }
            ],
            "bridges": [{"name": "br0", "stp_enabled": False, "ports": ["bond0"]}],
            "vlans": [{"interface": "eth0.10", "vid": 10, "parent": "eth0"}],
        },
    )
    r = client.get("/api/network/diagnostics/bonds", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["bonds"][0]["name"] == "bond0"
    assert body["vlans"][0]["vid"] == 10
