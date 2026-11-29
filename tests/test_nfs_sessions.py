"""Tests for active NFS clients and applied kernel exports monitor."""

from types import SimpleNamespace

import pytest

from backend.api import storage as storage_api
from backend.services import host_door, nfs_sessions

SAMPLE_EXPORTFS = """/mnt/storage/docs/films
\t\t127.0.0.1(sync,wdelay,hide,no_subtree_check,anongid=100,sec=sys,ro,secure,root_squash,all_squash)
/mnt/storage/tank/media\t10.0.2.0/24(async,wdelay,rw,no_root_squash)
"""

SAMPLE_CLIENT_INFO = """clientid: 0x6748e1a200000001
address: "192.168.1.55:912"
status: confirmed
seconds from last renew: 12
name: "Linux NFSv4.2 workstation"
minor version: 2
Implementation domain: "kernel.org"
Implementation name: "Linux 6.12 x86_64"
"""

SAMPLE_STATES = """- 0x1: { type: open, access: rw, filename: "video.mkv" }
- 0x2: { type: lock, filename: "video.mkv" }
"""


def test_parse_exportfs_client_info_and_rmtab():
    exports = nfs_sessions.parse_exportfs(SAMPLE_EXPORTFS)
    assert len(exports) == 2
    assert exports[0]["path"] == "/mnt/storage/docs/films"
    assert exports[0]["access"] == "ro" and exports[0]["sync"] is True and exports[0]["squash"] == "all_squash"
    assert exports[1]["path"] == "/mnt/storage/tank/media"
    assert exports[1]["access"] == "rw" and exports[1]["sync"] is False and exports[1]["squash"] == "no_root_squash"

    client = nfs_sessions.parse_nfsd_client_info(SAMPLE_CLIENT_INFO, "1", open_states=2)
    assert client["ip"] == "192.168.1.55"
    assert client["protocol"] == "NFSv4.2"
    assert client["open_states"] == 2
    assert "Linux 6.12" in client["name"]
    assert nfs_sessions._extract_ip("[fd00::1]:2049") == "fd00::1"

    v3 = nfs_sessions.parse_rmtab(
        "192.168.1.80:/mnt/storage/tank/media:0x00000001\n192.168.1.80:/mnt/storage/tank/media:0x00000002\n#comment\n"
    )
    assert len(v3) == 1 and v3[0]["client"] == "192.168.1.80"


def test_list_sessions_here_reads_exports_clients_and_rmtab(tmp_path):
    cdir = tmp_path / "clients"
    (cdir / "1").mkdir(parents=True)
    (cdir / "1" / "info").write_text(SAMPLE_CLIENT_INFO, encoding="utf-8")
    (cdir / "1" / "states").write_text(SAMPLE_STATES, encoding="utf-8")
    (cdir / "notnum").mkdir()
    rmtab = tmp_path / "rmtab"
    rmtab.write_text("192.168.1.77:/mnt/storage/docs/films:0x1\n", encoding="utf-8")

    res = nfs_sessions.list_sessions_here(
        do=lambda cmd: (0, SAMPLE_EXPORTFS, ""),
        clients_dir=str(cdir),
        rmtab_path=str(rmtab),
    )
    assert res["supported"] is True
    assert res["export_count"] == 2
    assert res["client_count"] == 2
    assert res["clients"][0]["open_states"] == 2
    assert res["v3_mounts"][0]["client"] == "192.168.1.77"

    assert nfs_sessions.list_sessions_here(do=lambda cmd: (127, "", "not installed"))["supported"] is False
    with pytest.raises(RuntimeError):
        nfs_sessions.list_sessions_here(do=lambda cmd: (1, "", "exportfs error"))


def test_wrappers_and_host_door_registration(monkeypatch):
    assert "nfs.sessions" in host_door.OPERATIONS
    monkeypatch.setattr(nfs_sessions.runtime, "managed_host", lambda: False)
    monkeypatch.setattr(nfs_sessions.shutil, "which", lambda n: None)
    assert nfs_sessions.list_sessions()["supported"] is False

    monkeypatch.setattr(nfs_sessions.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(nfs_sessions.door, "via", lambda op, fn: {"op": op})
    assert nfs_sessions.list_sessions() == {"op": "nfs.sessions"}

    monkeypatch.setattr(nfs_sessions, "list_sessions_here", lambda: {"supported": True, "export_count": 1})
    assert host_door.OPERATIONS["nfs.sessions"].run()["export_count"] == 1


def test_nfs_sessions_api_endpoint(client, auth_headers, monkeypatch):
    obs = SimpleNamespace(get_capabilities=lambda: SimpleNamespace(is_observer_mode=True))
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: obs)
    assert client.get("/api/storage/nfs/sessions", headers=auth_headers).json()["supported"] is False

    managed = SimpleNamespace(get_capabilities=lambda: SimpleNamespace(is_observer_mode=False))
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: managed)
    monkeypatch.setattr(
        nfs_sessions,
        "list_sessions",
        lambda: {
            "supported": True,
            "export_count": 2,
            "exports": [],
            "client_count": 1,
            "clients": [],
            "v3_mounts": [],
        },
    )
    r = client.get("/api/storage/nfs/sessions", headers=auth_headers)
    assert r.status_code == 200 and r.json()["export_count"] == 2

    monkeypatch.setattr(nfs_sessions, "list_sessions", lambda: (_ for _ in ()).throw(RuntimeError("secret")))
    r500 = client.get("/api/storage/nfs/sessions", headers=auth_headers)
    assert r500.status_code == 500 and "secret" not in r500.text
