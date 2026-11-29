"""Tests for network interface error counters, ping probe, and DNS lookup diagnostics."""

import socket

import pytest

from backend.services import net_diagnostics

SAMPLE_PING_OK = """PING 1.1.1.1 (1.1.1.1) 56(84) bytes of data.
64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=8.12 ms
64 bytes from 1.1.1.1: icmp_seq=2 ttl=57 time=9.34 ms
64 bytes from 1.1.1.1: icmp_seq=3 ttl=57 time=8.88 ms

--- 1.1.1.1 ping statistics ---
3 packets transmitted, 3 received, 0% packet loss, time 2003ms
rtt min/avg/max/mdev = 8.120/8.780/9.340/0.503 ms
"""


def test_validate_target():
    assert net_diagnostics.validate_target("1.1.1.1") == "1.1.1.1"
    assert net_diagnostics.validate_target("2606:4700:4700::1111") == "2606:4700:4700::1111"
    assert net_diagnostics.validate_target("example.com") == "example.com"
    for bad in ("", "-c 1", "foo;id", "bad host", "http://example.com"):
        with pytest.raises(ValueError):
            net_diagnostics.validate_target(bad)


def test_interface_counters_follows_sysfs_symlinks(tmp_path):
    sys_dir = tmp_path / "sys"
    real_nic = sys_dir / "devices" / "pci0" / "net" / "eth0"
    (real_nic / "statistics").mkdir(parents=True)
    (real_nic / "operstate").write_text("up\n")
    (real_nic / "speed").write_text("2500\n")
    (real_nic / "duplex").write_text("full\n")
    (real_nic / "mtu").write_text("1500\n")
    (real_nic / "statistics" / "rx_bytes").write_text("1048576\n")
    (real_nic / "statistics" / "tx_bytes").write_text("2097152\n")
    (real_nic / "statistics" / "rx_errors").write_text("2\n")
    (real_nic / "statistics" / "tx_errors").write_text("0\n")
    (real_nic / "statistics" / "rx_dropped").write_text("1\n")
    (real_nic / "statistics" / "tx_dropped").write_text("0\n")

    class_net = sys_dir / "class" / "net"
    class_net.mkdir(parents=True)
    (class_net / "eth0").symlink_to("../../devices/pci0/net/eth0")
    (class_net / "lo").mkdir()
    (class_net / "veth1234").mkdir()

    rows = net_diagnostics.interface_counters(sys_roots=(str(sys_dir),))
    assert len(rows) == 1
    nic = rows[0]
    assert nic["name"] == "eth0"
    assert nic["speed_mbps"] == 2500
    assert nic["rx_errors"] == 2 and nic["rx_dropped"] == 1
    assert nic["has_errors"] is True
    assert net_diagnostics.interface_counters(sys_roots=(str(tmp_path / "none"),)) == []


def test_ping_and_dns_helpers():
    res = net_diagnostics.ping_host("1.1.1.1", count=3, do=lambda cmd: (0, SAMPLE_PING_OK, ""))
    assert res["reachable"] is True
    assert res["transmitted"] == 3 and res["received"] == 3
    assert res["avg_ms"] == 8.78

    fail = net_diagnostics.ping_host(
        "192.0.2.1", count=2, do=lambda cmd: (1, "2 packets transmitted, 0 received, 100% packet loss", "")
    )
    assert fail["reachable"] is False and fail["loss_percent"] == 100.0

    with pytest.raises(RuntimeError):
        net_diagnostics.ping_host("1.1.1.1", do=lambda cmd: (127, "", "not found"))

    ok_dns = net_diagnostics.dns_lookup(
        "example.com",
        resolver=lambda host, port, proto=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))],
    )
    assert ok_dns["resolved"] is True and ok_dns["addresses"] == ["93.184.216.34"]

    bad_dns = net_diagnostics.dns_lookup(
        "nonexistent.invalid", resolver=lambda *a, **k: (_ for _ in ()).throw(socket.gaierror("NXDOMAIN"))
    )
    assert bad_dns["resolved"] is False and "NXDOMAIN" in bad_dns["error"]


def test_network_diagnostics_api(client, auth_headers, monkeypatch):
    monkeypatch.setattr(
        net_diagnostics, "interface_counters", lambda: [{"name": "eth0", "operstate": "up", "has_errors": False}]
    )
    r_if = client.get("/api/network/diagnostics/interfaces", headers=auth_headers)
    assert r_if.status_code == 200 and r_if.json()["count"] == 1

    monkeypatch.setattr(
        net_diagnostics,
        "ping_host",
        lambda t, c: {
            "target": t,
            "reachable": True,
            "transmitted": c,
            "received": c,
            "loss_percent": 0.0,
            "min_ms": 1.0,
            "avg_ms": 1.5,
            "max_ms": 2.0,
        },
    )
    r_p = client.post("/api/network/diagnostics/ping", json={"target": "1.1.1.1", "count": 3}, headers=auth_headers)
    assert r_p.status_code == 200 and r_p.json()["reachable"] is True

    monkeypatch.setattr(net_diagnostics, "ping_host", lambda t, c: (_ for _ in ()).throw(ValueError("bad target")))
    assert client.post("/api/network/diagnostics/ping", json={"target": "bad"}, headers=auth_headers).status_code == 400

    monkeypatch.setattr(net_diagnostics, "ping_host", lambda t, c: (_ for _ in ()).throw(RuntimeError("no ping")))
    assert (
        client.post("/api/network/diagnostics/ping", json={"target": "1.1.1.1"}, headers=auth_headers).status_code
        == 503
    )

    monkeypatch.setattr(
        net_diagnostics,
        "dns_lookup",
        lambda t: {"target": t, "resolved": True, "addresses": ["1.1.1.1"], "elapsed_ms": 4.2, "error": ""},
    )
    r_d = client.post("/api/network/diagnostics/dns", json={"target": "one.one.one.one"}, headers=auth_headers)
    assert r_d.status_code == 200 and r_d.json()["addresses"] == ["1.1.1.1"]

    monkeypatch.setattr(net_diagnostics, "dns_lookup", lambda t: (_ for _ in ()).throw(ValueError("bad")))
    assert client.post("/api/network/diagnostics/dns", json={"target": "bad"}, headers=auth_headers).status_code == 400
