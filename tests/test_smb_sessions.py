"""Tests for active SMB sessions and open file locks monitor."""

import json
from types import SimpleNamespace

import pytest

from backend.api import samba as samba_api
from backend.services import host_door, smb_sessions

SAMPLE_JSON = json.dumps(
    {
        "version": "4.22.11-Debian",
        "sessions": {
            "1001": {
                "session_id": "1001",
                "server_id": {"pid": "21853"},
                "username": "alice",
                "remote_machine": "192.168.1.42",
                "session_dialect": "SMB3_11",
                "creation_time": "2026-11-28T21:50:26+00:00",
                "encryption": {"cipher": "AES-128-GCM", "degree": "full"},
                "signing": {"cipher": "AES-128-GMAC", "degree": "full"},
            },
            "1002": {
                "session_id": "1002",
                "server_id": {"pid": "21899"},
                "username": "nobody",
                "remote_machine": "192.168.1.99",
                "session_dialect": "SMB3_02",
                "creation_time": "2026-11-28T21:40:00+00:00",
                "encryption": {"cipher": "-", "degree": "none"},
                "signing": {"cipher": "-", "degree": "none"},
            },
        },
        "tcons": {
            "t1": {"service": "photos", "session_id": "1001", "server_id": {"pid": "21853"}},
            "t2": {"service": "IPC$", "session_id": "1001", "server_id": {"pid": "21853"}},
            "t3": {"service": "media", "session_id": "1002", "server_id": {"pid": "21899"}},
        },
        "open_files": {
            "f1": {
                "service_path": "/mnt/storage/tank/photos",
                "filename": "trip/img01.jpg",
                "opens": {
                    "o1": {
                        "server_id": {"pid": "21853"},
                        "access_mask": {"text": "RDONLY"},
                        "opened_at": "2026-11-28T21:51:00+00:00",
                    }
                },
            }
        },
    }
)


def test_parse_smbstatus_json_normalizes_sessions_tcons_and_open_files():
    res = smb_sessions.parse_smbstatus_json(SAMPLE_JSON)
    assert res["version"] == "4.22.11-Debian"
    assert res["session_count"] == 2
    assert res["open_file_count"] == 1
    alice, guest = res["sessions"]
    assert alice["username"] == "alice"
    assert alice["pid"] == 21853
    assert alice["encrypted"] is True
    assert alice["encryption_cipher"] == "AES-128-GCM"
    assert alice["signed"] is True
    assert alice["shares"] == ["photos"]
    assert alice["open_files"] == ["trip/img01.jpg"]
    assert guest["encrypted"] is False
    assert guest["shares"] == ["media"]

    assert smb_sessions.parse_smbstatus_json("")["session_count"] == 0
    with pytest.raises(RuntimeError):
        smb_sessions.parse_smbstatus_json("{bad json")
    with pytest.raises(RuntimeError):
        smb_sessions.parse_smbstatus_json("[]")


def test_list_and_disconnect_sessions_here():
    calls = []

    def do_ok(cmd):
        calls.append(cmd)
        if cmd == ["smbstatus", "--json"]:
            return (0, SAMPLE_JSON, "")
        return (0, "", "")

    listed = smb_sessions.list_sessions_here(do=do_ok)
    assert listed["supported"] is True
    assert listed["session_count"] == 2

    disc = smb_sessions.disconnect_session_here(21853, do=do_ok)
    assert disc["status"] == "disconnected"
    assert disc["pid"] == 21853
    assert ["smbcontrol", "21853", "shutdown"] in calls

    with pytest.raises(LookupError):
        smb_sessions.disconnect_session_here(99999, do=do_ok)
    with pytest.raises(ValueError):
        smb_sessions.disconnect_session_here(0, do=do_ok)
    with pytest.raises(ValueError):
        smb_sessions.disconnect_session_here(True, do=do_ok)  # type: ignore[arg-type]

    not_inst = smb_sessions.list_sessions_here(do=lambda cmd: (127, "", "not found"))
    assert not_inst["supported"] is False
    with pytest.raises(RuntimeError, match="not available"):
        smb_sessions.disconnect_session_here(21853, do=lambda cmd: (127, "", "not found"))

    with pytest.raises(RuntimeError):
        smb_sessions.list_sessions_here(do=lambda cmd: (1, "", "permission denied"))

    def do_ctrl_fail(cmd):
        if cmd == ["smbstatus", "--json"]:
            return (0, SAMPLE_JSON, "")
        return (1, "", "smbcontrol error")

    with pytest.raises(RuntimeError, match="smbcontrol error"):
        smb_sessions.disconnect_session_here(21853, do=do_ctrl_fail)


def test_wrappers_and_host_door_ops(monkeypatch):
    assert "samba.sessions" in host_door.OPERATIONS
    assert "samba.disconnect_session" in host_door.OPERATIONS

    monkeypatch.setattr(smb_sessions.runtime, "managed_host", lambda: False)
    monkeypatch.setattr(smb_sessions.shutil, "which", lambda n: None)
    assert smb_sessions.list_sessions()["supported"] is False

    monkeypatch.setattr(smb_sessions.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(smb_sessions.door, "via", lambda op, fn, **kw: {"op": op, **kw})
    assert smb_sessions.list_sessions() == {"op": "samba.sessions"}
    assert smb_sessions.disconnect_session(21853) == {"op": "samba.disconnect_session", "pid": 21853}

    monkeypatch.setattr(smb_sessions, "list_sessions_here", lambda: {"supported": True, "session_count": 0})
    assert host_door.OPERATIONS["samba.sessions"].run() == {"supported": True, "session_count": 0}
    monkeypatch.setattr(smb_sessions, "disconnect_session_here", lambda pid: {"status": "disconnected", "pid": pid})
    assert host_door.OPERATIONS["samba.disconnect_session"].run(pid=21853) == {"status": "disconnected", "pid": 21853}


def test_samba_sessions_api_endpoints(client, auth_headers, monkeypatch):
    obs_pal = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=True, can_manage_shares=False),
        get_platform_type=lambda: SimpleNamespace(value="unraid"),
    )
    monkeypatch.setattr(samba_api, "get_storage_platform", lambda: obs_pal)
    r_obs = client.get("/api/samba/sessions", headers=auth_headers)
    assert r_obs.status_code == 200
    assert r_obs.json()["supported"] is False
    assert r_obs.json()["editable"] is False
    assert client.post("/api/samba/sessions/21853/disconnect", headers=auth_headers).status_code == 403

    managed_pal = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False, can_manage_shares=True),
        get_platform_type=lambda: SimpleNamespace(value="generic"),
    )
    monkeypatch.setattr(samba_api, "get_storage_platform", lambda: managed_pal)
    sample_resp = {
        "supported": True,
        "version": "4.22",
        "session_count": 1,
        "open_file_count": 0,
        "sessions": [],
        "open_files": [],
    }
    monkeypatch.setattr(smb_sessions, "list_sessions", lambda: dict(sample_resp))
    r_ok = client.get("/api/samba/sessions", headers=auth_headers)
    assert r_ok.status_code == 200
    assert r_ok.json()["editable"] is True

    monkeypatch.setattr(smb_sessions, "list_sessions", lambda: (_ for _ in ()).throw(RuntimeError("secret err")))
    r_500 = client.get("/api/samba/sessions", headers=auth_headers)
    assert r_500.status_code == 500
    assert "secret err" not in r_500.text

    monkeypatch.setattr(
        smb_sessions, "disconnect_session", lambda pid: {"status": "disconnected", "pid": pid, **sample_resp}
    )
    r_disc = client.post("/api/samba/sessions/21853/disconnect", headers=auth_headers)
    assert r_disc.status_code == 200
    assert r_disc.json()["status"] == "disconnected"

    monkeypatch.setattr(smb_sessions, "disconnect_session", lambda pid: (_ for _ in ()).throw(LookupError("not found")))
    assert client.post("/api/samba/sessions/99999/disconnect", headers=auth_headers).status_code == 404

    monkeypatch.setattr(smb_sessions, "disconnect_session", lambda pid: (_ for _ in ()).throw(ValueError("bad pid")))
    assert client.post("/api/samba/sessions/0/disconnect", headers=auth_headers).status_code == 400

    monkeypatch.setattr(smb_sessions, "disconnect_session", lambda pid: (_ for _ in ()).throw(RuntimeError("fail")))
    assert client.post("/api/samba/sessions/21853/disconnect", headers=auth_headers).status_code == 409
