"""Tests for NTP clock sync status and custom NTP server configuration."""

import time

import pytest

from backend.services import host_door, host_ntp

SAMPLE_SHOW = "CanNTP=yes\nNTP=yes\nNTPSynchronized=yes\n"
SAMPLE_STATUS = """
       Server: 173.230.154.254 (2.debian.pool.ntp.org)
Poll interval: 34min 8s (min: 32s; max 34min 8s)
         Leap: normal
      Version: 4
      Stratum: 2
       Offset: -4.959ms
       Jitter: 5.917ms
"""


def test_validate_ntp_servers_accepts_hosts_and_ips_and_rejects_bad():
    assert host_ntp.validate_ntp_servers(
        [" time.cloudflare.com ", "192.168.1.1", "2001:4860:4860::8888", "time.cloudflare.com", ""]
    ) == [
        "time.cloudflare.com",
        "192.168.1.1",
        "2001:4860:4860::8888",
    ]
    assert host_ntp.validate_ntp_servers([]) == []
    for bad in (["-bad"], ["bad host"], ["bad\nline"], ["a..b"], ["http://ntp.org"]):
        with pytest.raises(ValueError):
            host_ntp.validate_ntp_servers(bad)
    with pytest.raises(ValueError, match="At most"):
        host_ntp.validate_ntp_servers([f"ntp{i}.example.com" for i in range(7)])
    with pytest.raises(ValueError, match="list"):
        host_ntp.validate_ntp_servers("pool.ntp.org")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="hostname"):
        host_ntp.validate_ntp_servers([123])  # type: ignore[list-item]


def test_parse_timesync_status_extracts_server_stratum_offset_jitter():
    parsed = host_ntp.parse_timesync_status(SAMPLE_STATUS)
    assert parsed["server"] == "2.debian.pool.ntp.org"
    assert parsed["server_ip"] == "173.230.154.254"
    assert parsed["stratum"] == 2
    assert parsed["offset"] == "-4.959ms"
    assert parsed["jitter"] == "5.917ms"
    assert "34min 8s" in parsed["poll_interval"]

    bare = host_ntp.parse_timesync_status("Server: 192.168.1.1\nStratum: n/a\n")
    assert bare["server"] == "192.168.1.1"
    assert bare["stratum"] is None


def test_status_and_set_servers_here_writes_and_clears_dropin(tmp_path):
    calls = []

    def do_ok(cmd):
        calls.append(cmd)
        if cmd[:2] == ["timedatectl", "show"]:
            return (0, SAMPLE_SHOW, "")
        if cmd[:2] == ["timedatectl", "timesync-status"]:
            return (0, SAMPLE_STATUS, "")
        return (0, "", "")

    conf_dir = str(tmp_path / "timesyncd.conf.d")
    initial = host_ntp.status_here(do=do_ok, conf_dir=conf_dir)
    assert initial["in_step"] is True
    assert initial["servers"] == []
    assert initial["server"] == "2.debian.pool.ntp.org"

    updated = host_ntp.set_servers_here(["192.168.1.1", "time.cloudflare.com"], do=do_ok, conf_dir=conf_dir)
    assert updated["servers"] == ["192.168.1.1", "time.cloudflare.com"]
    assert ["systemctl", "restart", "systemd-timesyncd"] in calls
    dropin = tmp_path / "timesyncd.conf.d" / "kiboto.conf"
    assert dropin.is_file()
    assert "NTP=192.168.1.1 time.cloudflare.com" in dropin.read_text(encoding="utf-8")

    cleared = host_ntp.set_servers_here([], do=do_ok, conf_dir=conf_dir)
    assert cleared["servers"] == []
    assert not dropin.exists()

    with pytest.raises(RuntimeError, match="restart failed"):
        host_ntp.set_servers_here(["pool.ntp.org"], do=lambda cmd: (1, "", "restart failed"), conf_dir=conf_dir)


def test_wrappers_and_host_door_registration(monkeypatch):
    assert "host.set_ntp_servers" in host_door.OPERATIONS
    monkeypatch.setattr(host_ntp.runtime, "managed_host", lambda: False)
    assert host_ntp.status() == {"managed": False}

    monkeypatch.setattr(host_ntp.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(host_ntp, "status_here", lambda: {"managed": True, "in_step": True})
    assert host_ntp.status()["in_step"] is True

    monkeypatch.setattr(host_ntp.door, "via", lambda op, fn, **kw: {"op": op, **kw})
    assert host_ntp.set_servers(["192.168.1.1"]) == {"op": "host.set_ntp_servers", "servers": ["192.168.1.1"]}

    monkeypatch.setattr(host_ntp, "set_servers_here", lambda servers: {"managed": True, "servers": servers})
    assert host_door.OPERATIONS["host.set_ntp_servers"].run(servers=["pool.ntp.org"]) == {
        "managed": True,
        "servers": ["pool.ntp.org"],
    }


def test_machine_ntp_api_endpoints(client, auth_headers, monkeypatch):
    monkeypatch.setattr(host_ntp.runtime, "managed_host", lambda: False)
    r_unm = client.get("/api/system/machine/ntp", headers=auth_headers)
    assert r_unm.status_code == 200
    answer = r_unm.json()
    # the machine's own time is in the answer: a proxy in front of Kiboto may replace the Date header
    assert abs(answer.pop("now_ms") - time.time() * 1000) < 5000
    assert answer == {"managed": False}
    assert (
        client.put("/api/system/machine/ntp", json={"servers": ["192.168.1.1"]}, headers=auth_headers).status_code
        == 409
    )

    monkeypatch.setattr(host_ntp.runtime, "managed_host", lambda: True)
    sample = {
        "managed": True,
        "can": True,
        "automatic": True,
        "in_step": True,
        "server": "time.cloudflare.com",
        "server_ip": "162.159.200.1",
        "stratum": 3,
        "offset": "-1.2ms",
        "jitter": "0.5ms",
        "poll_interval": "16min",
        "servers": ["time.cloudflare.com"],
    }
    monkeypatch.setattr(host_ntp, "status", lambda: dict(sample))
    r_get = client.get("/api/system/machine/ntp", headers=auth_headers)
    assert r_get.status_code == 200
    assert r_get.json()["server"] == "time.cloudflare.com"
    assert abs(r_get.json()["now_ms"] - time.time() * 1000) < 5000

    monkeypatch.setattr(host_ntp, "set_servers", lambda servers: dict(sample))
    r_put = client.put("/api/system/machine/ntp", json={"servers": ["time.cloudflare.com"]}, headers=auth_headers)
    assert r_put.status_code == 200
    assert r_put.json()["servers"] == ["time.cloudflare.com"]

    monkeypatch.setattr(
        host_ntp, "set_servers", lambda servers: (_ for _ in ()).throw(ValueError("Invalid NTP server"))
    )
    assert client.put("/api/system/machine/ntp", json={"servers": ["bad"]}, headers=auth_headers).status_code == 400

    monkeypatch.setattr(host_ntp, "set_servers", lambda servers: (_ for _ in ()).throw(RuntimeError("secret dbus err")))
    r_502 = client.put("/api/system/machine/ntp", json={"servers": ["pool.ntp.org"]}, headers=auth_headers)
    assert r_502.status_code == 502
    assert "secret dbus err" not in r_502.text
