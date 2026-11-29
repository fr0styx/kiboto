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

    fb = net_diagnostics.ping_host(
        "1.1.1.1",
        count=2,
        do=lambda cmd: (127, "", "not found"),
        tcp_probe=lambda tgt, c: {
            "target": tgt,
            "method": "tcp",
            "tcp_port": 443,
            "reachable": True,
            "transmitted": c,
            "received": c,
            "loss_percent": 0.0,
            "min_ms": 1.0,
            "avg_ms": 1.0,
            "max_ms": 1.0,
        },
    )
    assert fb["method"] == "tcp" and fb["reachable"] is True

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


def test_ping_host_falls_back_to_tcp_when_ping_missing_or_unpermitted():
    called: list[tuple[str, int]] = []

    def fake_tcp(target: str, count: int) -> dict[str, object]:
        called.append((target, count))
        return {
            "target": target,
            "method": "tcp",
            "tcp_port": 443,
            "reachable": True,
            "transmitted": count,
            "received": count,
            "loss_percent": 0.0,
            "min_ms": 1.2,
            "avg_ms": 1.5,
            "max_ms": 1.9,
        }

    res_missing = net_diagnostics.ping_host(
        "1.1.1.1", count=3, do=lambda _c: (127, "", "not found"), tcp_probe=fake_tcp
    )
    assert res_missing["method"] == "tcp"
    assert res_missing["reachable"] is True
    assert res_missing["tcp_port"] == 443

    res_perm = net_diagnostics.ping_host(
        "1.1.1.1", count=2, do=lambda _c: (2, "", "ping: socket: Operation not permitted"), tcp_probe=fake_tcp
    )
    assert res_perm["method"] == "tcp"
    assert res_perm["received"] == 2
    assert called == [("1.1.1.1", 3), ("1.1.1.1", 2)]


def test_dns_lookup_reverse_ptr_and_forward_cname():
    ptr = net_diagnostics.dns_lookup(
        "1.1.1.1",
        reverse_resolver=lambda ip: ("one.one.one.one", [], [ip]),
    )
    assert ptr["record_type"] == "PTR"
    assert ptr["resolved"] is True
    assert ptr["ptr_hostname"] == "one.one.one.one"
    assert ptr["ipv4_addresses"] == ["1.1.1.1"]

    ptr_fail = net_diagnostics.dns_lookup(
        "192.0.2.1",
        reverse_resolver=lambda _ip: (_ for _ in ()).throw(OSError("Unknown host")),
    )
    assert ptr_fail["record_type"] == "PTR"
    assert ptr_fail["resolved"] is False
    assert "Unknown host" in ptr_fail["error"]

    fwd = net_diagnostics.dns_lookup(
        "www.example.com",
        resolver=lambda _h, _p, proto=0, flags=0: [
            (2, 1, 6, "example.com", ("93.184.216.34", 0)),
            (10, 1, 6, "", ("2606:2800:220:1:248:1893:25c8:1946", 0, 0, 0)),
        ],
    )
    assert fwd["record_type"] == "A/AAAA"
    assert fwd["resolved"] is True
    assert fwd["canonical_name"] == "example.com"
    assert fwd["ipv4_addresses"] == ["93.184.216.34"]
    assert fwd["ipv6_addresses"] == ["2606:2800:220:1:248:1893:25c8:1946"]


def test_tcp_connect_probe_direct_success_refused_and_unreachable(monkeypatch: pytest.MonkeyPatch):
    class _DummySock:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    calls = []

    def ok_conn(addr, timeout=1.5):
        calls.append(addr)
        if len(calls) == 1:
            return _DummySock()
        raise ConnectionRefusedError("rst")

    monkeypatch.setattr(socket, "create_connection", ok_conn)
    res = net_diagnostics._tcp_connect_probe("1.1.1.1", count=2)
    assert res["method"] == "tcp"
    assert res["tcp_port"] == 443
    assert res["reachable"] is True
    assert res["received"] == 2
    assert res["loss_percent"] == 0.0

    # First port times out, second port succeeds via RST
    seq = [OSError("timeout"), ConnectionRefusedError("rst"), OSError("timeout")]

    def mixed_conn(addr, timeout=1.5):
        val = seq.pop(0)
        raise val

    monkeypatch.setattr(socket, "create_connection", mixed_conn)
    res2 = net_diagnostics._tcp_connect_probe("192.0.2.10", count=2)
    assert res2["tcp_port"] == 80
    assert res2["reachable"] is True
    assert res2["received"] == 1
    assert res2["loss_percent"] == 50.0

    # All ports unreachable
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError("unreachable")))
    res3 = net_diagnostics._tcp_connect_probe("192.0.2.99", count=2)
    assert res3["reachable"] is False
    assert res3["received"] == 0
    assert res3["loss_percent"] == 100.0
