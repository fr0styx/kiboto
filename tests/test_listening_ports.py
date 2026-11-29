"""Tests for open listening TCP/UDP ports auditor."""

import pytest

from backend.services import host_door, listening_ports

SAMPLE_SS = """tcp LISTEN 0 4096 0.0.0.0:445 0.0.0.0:* users:(("smbd",pid=1234,fd=20))
tcp LISTEN 0 4096 127.0.0.1:8082 0.0.0.0:* users:(("python",pid=999,fd=9))
tcp LISTEN 0 4096 [::]:22 [::]:* users:(("sshd",pid=555,fd=3))
udp UNCONN 0 0 192.168.1.10%eth0:5353 0.0.0.0:* users:(("kiboto-name",pid=777,fd=4))
"""


def test_parse_ss_and_exposure():
    rows = listening_ports.parse_ss_output(SAMPLE_SS)
    assert len(rows) == 4
    by_port = {r["port"]: r for r in rows}
    assert by_port[22]["exposure"] == "all_interfaces" and by_port[22]["process"] == "sshd"
    assert by_port[445]["exposure"] == "all_interfaces" and by_port[445]["pid"] == 1234
    assert by_port[8082]["exposure"] == "loopback" and by_port[8082]["process"] == "python"
    assert by_port[5353]["exposure"] == "specific_ip" and by_port[5353]["address"] == "192.168.1.10"


def test_list_ports_here_door_and_api(client, auth_headers, monkeypatch):
    res = listening_ports.list_ports_here(do=lambda cmd: (0, SAMPLE_SS, ""))
    assert res["supported"] is True and res["total_count"] == 4 and res["exposed_count"] == 2

    assert listening_ports.list_ports_here(do=lambda cmd: (127, "", "missing"))["supported"] is False
    with pytest.raises(RuntimeError):
        listening_ports.list_ports_here(do=lambda cmd: (1, "", "err"))

    assert "network.listening_ports" in host_door.OPERATIONS
    monkeypatch.setattr(listening_ports.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(listening_ports.door, "via", lambda op, fn: {"op": op})
    assert listening_ports.list_ports() == {"op": "network.listening_ports"}

    monkeypatch.setattr(listening_ports, "list_ports_here", lambda: dict(res))
    assert host_door.OPERATIONS["network.listening_ports"].run()["total_count"] == 4

    monkeypatch.setattr(listening_ports, "list_ports", lambda: dict(res))
    r = client.get("/api/network/diagnostics/listening-ports", headers=auth_headers)
    assert r.status_code == 200 and r.json()["exposed_count"] == 2

    monkeypatch.setattr(listening_ports, "list_ports", lambda: (_ for _ in ()).throw(RuntimeError("secret")))
    r500 = client.get("/api/network/diagnostics/listening-ports", headers=auth_headers)
    assert r500.status_code == 500 and "secret" not in r500.text
