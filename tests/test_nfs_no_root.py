"""Decision 17: an NFS client never acts as root, or as a system account, on the storage. The rules
file is the web process's, so the root service (the door) serves every export safe whatever it
says; the page and the API refuse no_root_squash and user or group numbers below 1000 (other than
the file server's own, nobody:users); exports saved before are switched to safe values and told."""

import json

import pytest

from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter
from backend.services import nfs_engine
from backend.services.nfs_engine import FILE_SERVER_GID, FILE_SERVER_UID, NfsEngine, NfsExportRule

UNSAFE = {
    "name": "k8s",
    "path": "/mnt/storage/k8s",
    "clients": "10.0.0.0/8",
    "permission": "rw",
    "squash": "no_root_squash",
    "anonuid": 0,
    "anongid": 0,
}


@pytest.fixture
def saved(tmp_path, monkeypatch):
    """A rules file from before, with an export that gives NFS clients root."""
    path = tmp_path / "exports.json"
    path.write_text(
        json.dumps([UNSAFE, {**UNSAFE, "name": "fine", "squash": "all_squash", "anonuid": 65534, "anongid": 100}])
    )
    monkeypatch.setattr(nfs_engine, "NFS_EXPORTS_FILE", str(path))
    told = []
    monkeypatch.setattr(nfs_engine, "_tell_made_safe", lambda changed: told.append(changed))
    return path, told


@pytest.mark.parametrize(
    "squash, uid, gid, refused",
    [
        ("no_root_squash", 65534, 100, True),
        ("root_squash", 0, 100, True),
        ("all_squash", 65534, 0, True),
        ("all_squash", 999, 999, True),
        ("all_squash", 33, 33, True),  # www-data: a system account
        ("all_squash", 65534, 100, False),  # the file server's own, nobody:users
        ("root_squash", 1000, 1000, False),  # no_all_squash is fine
    ],
)
def test_what_is_refused(squash, uid, gid, refused):
    assert bool(nfs_engine.unsafe(squash, uid, gid)) is refused


def test_the_door_serves_a_saved_export_safe_and_leaves_the_file_alone(saved, monkeypatch, tmp_path):
    path, told = saved
    before = path.read_text()
    monkeypatch.setattr(nfs_engine.door, "inside", lambda: True)
    content = NfsEngine(exports_d_path=str(tmp_path / "kiboto.exports")).generate_exports_file_content()
    assert "no_root_squash" not in content and "anonuid=0" not in content and "anongid=0" not in content
    assert f"root_squash,anonuid={FILE_SERVER_UID},anongid={FILE_SERVER_GID}" in content
    assert path.read_text() == before and told == []  # root writes nothing into the web process's folder


def test_options_are_never_unsafe_whatever_the_rule_says():
    rule = NfsExportRule(**UNSAFE)
    opts = NfsEngine().generate_export_options(rule)
    assert "no_root_squash" not in opts.split(",") and "anonuid=0" not in opts and "anongid=0" not in opts


def test_the_web_process_switches_saved_exports_and_tells_once(saved, monkeypatch):
    path, told = saved
    monkeypatch.setattr(nfs_engine.door, "inside", lambda: False)
    engine = NfsEngine()
    rule = engine.get_export("k8s")
    assert (rule.squash, rule.anonuid, rule.anongid) == ("root_squash", FILE_SERVER_UID, FILE_SERVER_GID)
    on_disk = {r["name"]: r for r in json.loads(path.read_text())}
    assert on_disk["k8s"]["squash"] == "root_squash" and on_disk["k8s"]["anonuid"] == FILE_SERVER_UID
    assert on_disk["fine"]["squash"] == "all_squash"
    assert told == [{"k8s": ["no_root_squash", "anonuid=0", "anongid=0"]}]
    NfsEngine()  # loaded again: nothing left to switch, nothing told again
    assert len(told) == 1


def test_the_engine_refuses_an_unsafe_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(nfs_engine, "NFS_EXPORTS_FILE", str(tmp_path / "exports.json"))
    engine = NfsEngine(exports_d_path=str(tmp_path / "kiboto.exports"))
    with pytest.raises(ValueError) as e:
        engine.add_or_update_export(NfsExportRule(**UNSAFE))
    assert e.value.text["msg_key"] == "srv.nfs_unsafe" and engine.list_exports() == []


@pytest.mark.parametrize("change", [{"nfs_squash": "no_root_squash"}, {"nfs_anonuid": 0}, {"nfs_anongid": 0}])
def test_the_api_refuses_it_in_plain_words(client, auth_headers, monkeypatch, tmp_path, change):
    (tmp_path / "storage").mkdir()
    monkeypatch.setattr("backend.hardware.pal.base.POOL_PATH", str(tmp_path / "storage"))
    monkeypatch.setattr("backend.config.POOL_PATH", str(tmp_path / "storage"))
    adapter = GenericLinuxStorageAdapter(pool_path=str(tmp_path / "storage"))
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: adapter)
    monkeypatch.setattr("backend.hardware.pal.generic_linux._nfs_can_serve", lambda: True)
    body = {
        "name": "nfsroot",
        "path": str(tmp_path / "storage" / "nfsroot"),
        "export_smb": False,
        "export_nfs": True,
        "nfs_clients": "10.0.0.0/8",
        **change,
    }
    r = client.post("/api/storage/shares", json=body, headers=auth_headers)
    assert r.status_code == 400, r.text
    assert r.json()["text"]["msg_key"] == "srv.nfs_unsafe"
    assert not (tmp_path / "storage" / "nfsroot").exists()  # refused before anything was made
