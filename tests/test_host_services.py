"""Tests for Kiboto OS core systemd services health, safe restart, and journal viewer."""

import pytest

from backend.services import host_door, host_services

SAMPLE_SHOW = """Id=smbd.service
LoadState=loaded
ActiveState=active
SubState=running
UnitFileState=enabled
ActiveEnterTimestamp=Sat 2026-11-28 19:35:14 AST

Id=zfs-zed.service
LoadState=loaded
ActiveState=failed
SubState=failed
UnitFileState=enabled
ActiveEnterTimestamp=

Id=libvirtd.service
LoadState=not-found
ActiveState=inactive
SubState=dead
UnitFileState=
ActiveEnterTimestamp=
"""

SAMPLE_LOGS = """2026-11-28T19:35:14-04:00 kbtest systemd[1]: Starting smbd.service...
2026-11-28T19:35:14-04:00 kbtest systemd[1]: Started smbd.service.
"""


def test_resolve_and_parse_services():
    key, meta = host_services.resolve_service("smbd.service")
    assert key == "smbd" and meta["restartable"] is True
    key2, meta2 = host_services.resolve_service("kiboto-door")
    assert key2 == "kiboto-door" and meta2["restartable"] is False
    with pytest.raises(LookupError):
        host_services.resolve_service("evil.service")

    rows = host_services.parse_systemctl_show(SAMPLE_SHOW)
    assert len(rows) == 2  # libvirtd not-found is omitted
    assert rows[0]["id"] == "smbd" and rows[0]["active_state"] == "active"
    assert rows[1]["id"] == "zfs-zed" and rows[1]["active_state"] == "failed"


def test_list_logs_and_restart_here():
    calls = []

    def do_ok(cmd):
        calls.append(cmd)
        if cmd[:2] == ["systemctl", "show"]:
            return (0, SAMPLE_SHOW, "")
        if cmd[:2] == ["journalctl", "-u"]:
            return (0, SAMPLE_LOGS, "")
        return (0, "", "")

    listed = host_services.list_services_here(do=do_ok)
    assert listed["total_count"] == 2
    assert listed["active_count"] == 1
    assert listed["failed_count"] == 1

    logs = host_services.service_logs_here("smbd", lines=50, do=do_ok)
    assert logs["unit"] == "smbd.service"
    assert logs["line_count"] == 2

    restarted = host_services.restart_service_here("smbd", do=do_ok)
    assert restarted["status"] == "restarted"
    assert ["systemctl", "restart", "smbd.service"] in calls

    with pytest.raises(ValueError, match="cannot be restarted"):
        host_services.restart_service_here("kiboto-door", do=do_ok)
    with pytest.raises(RuntimeError):
        host_services.list_services_here(do=lambda cmd: (1, "", "dbus error"))
    with pytest.raises(RuntimeError):
        host_services.service_logs_here("smbd", do=lambda cmd: (1, "", "journal error"))
    with pytest.raises(RuntimeError):
        host_services.restart_service_here("smbd", do=lambda cmd: (1, "", "restart denied"))


def test_wrappers_and_host_door_registration(monkeypatch):
    assert "host.service_logs" in host_door.OPERATIONS
    assert "host.restart_service" in host_door.OPERATIONS

    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: False)
    assert host_services.list_services()["managed"] is False

    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(
        host_services,
        "list_services_here",
        lambda: {"managed": True, "total_count": 1, "active_count": 1, "failed_count": 0, "services": []},
    )
    assert host_services.list_services()["total_count"] == 1

    monkeypatch.setattr(host_services.door, "via", lambda op, fn, **kw: {"op": op, **kw})
    assert host_services.service_logs("smbd", 40) == {"op": "host.service_logs", "service_id": "smbd", "lines": 40}
    assert host_services.restart_service("smbd") == {"op": "host.restart_service", "service_id": "smbd"}
    with pytest.raises(ValueError):
        host_services.restart_service("kiboto")

    monkeypatch.setattr(host_services, "service_logs_here", lambda sid, n: {"id": sid, "line_count": n, "lines": []})
    assert host_door.OPERATIONS["host.service_logs"].run(service_id="smbd", lines=20)["line_count"] == 20
    monkeypatch.setattr(host_services, "restart_service_here", lambda sid: {"status": "restarted", "service_id": sid})
    assert host_door.OPERATIONS["host.restart_service"].run(service_id="smbd")["status"] == "restarted"


def test_machine_services_api_endpoints(client, auth_headers, monkeypatch):
    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: False)
    r_unm = client.get("/api/system/machine/services", headers=auth_headers)
    assert r_unm.status_code == 200 and r_unm.json()["managed"] is False
    assert client.get("/api/system/machine/services/smbd/logs", headers=auth_headers).status_code == 409
    assert client.post("/api/system/machine/services/smbd/restart", headers=auth_headers).status_code == 409

    monkeypatch.setattr(host_services.runtime, "managed_host", lambda: True)
    sample = {
        "managed": True,
        "total_count": 1,
        "active_count": 1,
        "failed_count": 0,
        "services": [{"id": "smbd", "active_state": "active"}],
    }
    monkeypatch.setattr(host_services, "list_services", lambda: dict(sample))
    assert client.get("/api/system/machine/services", headers=auth_headers).json()["active_count"] == 1

    monkeypatch.setattr(host_services, "list_services", lambda: (_ for _ in ()).throw(RuntimeError("secret")))
    r500 = client.get("/api/system/machine/services", headers=auth_headers)
    assert r500.status_code == 500 and "secret" not in r500.text

    monkeypatch.setattr(
        host_services,
        "service_logs",
        lambda sid, n: {"id": sid, "unit": "smbd.service", "label": "Samba", "line_count": 1, "lines": ["started"]},
    )
    assert client.get("/api/system/machine/services/smbd/logs?lines=30", headers=auth_headers).json()["lines"] == [
        "started"
    ]
    monkeypatch.setattr(host_services, "service_logs", lambda sid, n: (_ for _ in ()).throw(LookupError("unknown")))
    assert client.get("/api/system/machine/services/nope/logs", headers=auth_headers).status_code == 404
    monkeypatch.setattr(host_services, "service_logs", lambda sid, n: (_ for _ in ()).throw(RuntimeError("secret")))
    assert client.get("/api/system/machine/services/smbd/logs", headers=auth_headers).status_code == 500

    monkeypatch.setattr(
        host_services, "restart_service", lambda sid: {"status": "restarted", "service_id": sid, **sample}
    )
    assert (
        client.post("/api/system/machine/services/smbd/restart", headers=auth_headers).json()["status"] == "restarted"
    )
    monkeypatch.setattr(host_services, "restart_service", lambda sid: (_ for _ in ()).throw(LookupError("unknown")))
    assert client.post("/api/system/machine/services/nope/restart", headers=auth_headers).status_code == 404
    monkeypatch.setattr(host_services, "restart_service", lambda sid: (_ for _ in ()).throw(ValueError("blocked")))
    assert client.post("/api/system/machine/services/kiboto/restart", headers=auth_headers).status_code == 400
    monkeypatch.setattr(host_services, "restart_service", lambda sid: (_ for _ in ()).throw(RuntimeError("secret")))
    r502 = client.post("/api/system/machine/services/smbd/restart", headers=auth_headers)
    assert r502.status_code == 502 and "secret" not in r502.text
