"""Tests for OpenZFS pool command history and kernel event log."""

import pytest

from backend.hardware.pal import zfs_history

SAMPLE_HISTORY = """History for 'tank':
2026-11-28.10:00:00 zpool create -f tank /dev/vdb
2026-11-28.21:43:14 zfs set quota=1073741824 tank/doorshare
2026-11-28.21:43:15 zfs set quota=none tank/doorshare
"""

SAMPLE_EVENTS = """TIME                           CLASS
Nov 28 2026 21:29:00.589612118 sysevent.fs.zfs.history_event
Nov 28 2026 21:43:14.572664500 ereport.fs.zfs.checksum
Nov 28 2026 21:44:00.000000000 sysevent.fs.zfs.scrub_finish
"""


def test_parse_history_and_events():
    cmds = zfs_history.parse_history(SAMPLE_HISTORY, limit=2)
    assert len(cmds) == 2
    assert cmds[0]["command"] == "zfs set quota=none tank/doorshare"
    assert cmds[1]["timestamp"] == "2026-11-28.21:43:14"

    events, warns = zfs_history.parse_events(SAMPLE_EVENTS, limit=10)
    assert len(events) == 3
    assert warns == 1
    assert events[0]["event_class"] == "sysevent.fs.zfs.scrub_finish"
    assert events[1]["severity"] == "warning"
    assert events[1]["event_class"] == "ereport.fs.zfs.checksum"

    # Non-standard timestamp fallback
    ev2, w2 = zfs_history.parse_events("123456 ereport.fs.zfs.io\nbadline\n", limit=5)
    assert len(ev2) == 1 and w2 == 1


def test_get_history_here_and_errors():
    def do_ok(cmd):
        if cmd[:2] == ["zpool", "history"]:
            return (0, SAMPLE_HISTORY, "")
        return (0, SAMPLE_EVENTS, "")

    res = zfs_history.get_history_here("tank", limit=50, do=do_ok)
    assert res["pool_id"] == "tank"
    assert res["command_count"] == 3
    assert res["event_count"] == 3
    assert res["error_event_count"] == 1

    with pytest.raises(LookupError):
        zfs_history.get_history_here("tank", do=lambda cmd: (1, "", "cannot open 'tank': no such pool"))
    with pytest.raises(RuntimeError):
        zfs_history.get_history_here("tank", do=lambda cmd: (1, "", "permission denied"))


def test_zfs_history_api_endpoint(client, auth_headers, monkeypatch):
    sample = {
        "pool_id": "tank",
        "command_count": 1,
        "commands": [{"timestamp": "2026-11-28.21:43:15", "command": "zpool scrub tank"}],
        "event_count": 1,
        "error_event_count": 0,
        "events": [
            {"timestamp": "Nov 28 2026 21:44:00", "event_class": "sysevent.fs.zfs.scrub_finish", "severity": "info"}
        ],
    }
    monkeypatch.setattr(zfs_history, "get_history", lambda p, limit=80: dict(sample))
    r = client.get("/api/storage/pools/tank/zfs-history?limit=25", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["command_count"] == 1

    monkeypatch.setattr(zfs_history, "get_history", lambda p, limit=80: (_ for _ in ()).throw(LookupError("missing")))
    assert client.get("/api/storage/pools/tank/zfs-history", headers=auth_headers).status_code == 404

    monkeypatch.setattr(zfs_history, "get_history", lambda p, limit=80: (_ for _ in ()).throw(ValueError("bad")))
    assert client.get("/api/storage/pools/tank/zfs-history", headers=auth_headers).status_code == 400

    monkeypatch.setattr(zfs_history, "get_history", lambda p, limit=80: (_ for _ in ()).throw(RuntimeError("secret")))
    r500 = client.get("/api/storage/pools/tank/zfs-history", headers=auth_headers)
    assert r500.status_code == 500
    assert "secret" not in r500.text
