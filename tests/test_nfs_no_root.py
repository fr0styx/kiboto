"""Decision 17: an NFS client never acts as root, or as a system account, on the storage. The rules
file is the web process's, so the root service (the door) serves every export safe whatever it
says; the page and the API refuse no_root_squash and user or group numbers below 1000 (other than
the file server's own, nobody:users); exports saved before are switched to safe values and told."""

import json
import subprocess
from pathlib import Path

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


@pytest.fixture(autouse=True)
def no_real_exports(tmp_path, monkeypatch):
    """The machine's own /etc/exports and exportfs are never touched: the file goes to tmp_path and
    exportfs is recorded."""
    monkeypatch.setattr(nfs_engine, "EXPORTS_D_FILE", str(tmp_path / "exports.d" / "kiboto.exports"))
    monkeypatch.setattr(nfs_engine, "SYSTEM_EXPORTS_FILE", str(tmp_path / "exports"))
    monkeypatch.setattr(nfs_engine, "NFS_DIR", str(tmp_path / "nfs"))
    monkeypatch.setattr(nfs_engine.door, "available", lambda *a, **k: False)
    ran = []

    def run(cmd, **kw):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(nfs_engine.subprocess, "run", run)
    return ran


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


def _exportfs(calls):
    """Only the NFS commands: the test image has smbcontrol, so a Samba reload from elsewhere may show up too."""
    return [c for c in calls if c and c[0] == "exportfs"]


def test_exports_made_safe_are_served_to_the_kernel_too(saved, monkeypatch, no_real_exports):
    """The saved rule switched and the kernel went on serving the old line: the exports file is
    written again and exportfs run, so what the notice says is what the machine does."""
    monkeypatch.setattr(nfs_engine.door, "inside", lambda: False)
    served = nfs_engine.EXPORTS_D_FILE
    NfsEngine()
    text = Path(served).read_text()
    assert "no_root_squash" not in text and "anonuid=0" not in text
    assert f"root_squash,anonuid={FILE_SERVER_UID},anongid={FILE_SERVER_GID}" in text
    assert ["exportfs", "-ra"] in no_real_exports
    no_real_exports.clear()
    NfsEngine()  # nothing left to switch: nothing applied again (exportfs looks at every folder)
    assert _exportfs(no_real_exports) == []


def test_nothing_is_applied_when_no_saved_rule_was_unsafe(tmp_path, monkeypatch, no_real_exports):
    path = tmp_path / "exports.json"
    path.write_text(json.dumps([{**UNSAFE, "squash": "all_squash", "anonuid": 65534, "anongid": 100}]))
    monkeypatch.setattr(nfs_engine, "NFS_EXPORTS_FILE", str(path))
    monkeypatch.setattr(nfs_engine.door, "inside", lambda: False)
    NfsEngine()
    assert _exportfs(no_real_exports) == [] and not (tmp_path / "exports.d").exists()


def test_kiboto_makes_saved_exports_safe_at_its_start(saved, monkeypatch, no_real_exports):
    """Not only when something first reads the shares: the engine is made at start."""
    from backend import main

    monkeypatch.setattr(nfs_engine.door, "inside", lambda: False)
    monkeypatch.setattr(nfs_engine, "_NFS_ENGINE_INSTANCE", None)
    main._nfs_exports_safe_at_start()
    assert nfs_engine._NFS_ENGINE_INSTANCE is not None
    assert ["exportfs", "-ra"] in no_real_exports
    _path, told = saved
    assert len(told) == 1


def test_a_failed_check_at_start_does_not_stop_kiboto(monkeypatch, caplog):
    from backend import main

    def broken():
        raise OSError("no data folder")

    monkeypatch.setattr(nfs_engine, "get_nfs_engine", broken)
    main._nfs_exports_safe_at_start()
    assert "NFS" in caplog.text


@pytest.mark.parametrize(
    "line, unsafe",
    [
        ('"/mnt/storage/k8s" 10.0.0.0/8(rw,sync,no_root_squash,anonuid=0,anongid=0,no_subtree_check)', True),
        ('"/mnt/storage/k8s" *(rw,sync,root_squash,anonuid=0,anongid=100)', True),
        ('"/a" 10.0.0.1(rw,sync,all_squash,anonuid=65534,anongid=100) 10.0.0.2(ro,no_root_squash)', True),
        ('"/mnt/storage/k8s" *(rw,sync,root_squash,anonuid=65534,anongid=100,no_subtree_check)', False),
        ('"/mnt/storage/k8s" *(rw,sync,all_squash,anonuid=1000,anongid=1000)', False),
        ("# no_root_squash in a comment", False),
    ],
)
def test_the_door_sees_an_unsafe_line_still_served(tmp_path, line, unsafe):
    f = tmp_path / "kiboto.exports"
    f.write_text("# Kiboto\n" + line + "\n")
    assert nfs_engine.served_unsafe(str(f)) is unsafe


def test_the_door_serves_the_saved_rules_again_at_its_start_when_the_file_is_unsafe(
    saved, monkeypatch, no_real_exports
):
    """A machine whose web process saved the safe rules while the door was down (or before this
    version) still had the old line in /etc/exports.d: the door writes it again at its start."""
    monkeypatch.setattr(nfs_engine.door, "inside", lambda: True)
    monkeypatch.setattr(nfs_engine, "exportable", lambda path: True)
    served = nfs_engine.EXPORTS_D_FILE
    Path(served).parent.mkdir()
    Path(served).write_text('"/mnt/storage/k8s" 10.0.0.0/8(rw,sync,no_root_squash,anonuid=0,anongid=0)\n')
    assert nfs_engine.serve_safe_at_start() is True
    assert "no_root_squash" not in Path(served).read_text()
    assert ["exportfs", "-ra"] in no_real_exports
    no_real_exports.clear()
    assert nfs_engine.serve_safe_at_start() is False  # safe now: exportfs is not run at every start
    assert no_real_exports == []


def test_the_doors_start_settles_the_nfs_exports(monkeypatch):
    from backend.hardware.net import managed
    from backend.services import firewall, host_door, native_update

    monkeypatch.setattr(native_update, "after_cut_off", lambda: False)
    monkeypatch.setattr(managed, "settle", lambda: False)
    monkeypatch.setattr(firewall, "settle_trial", lambda: False)
    monkeypatch.setattr(nfs_engine, "serve_safe_at_start", lambda: True)
    assert host_door.settle_at_start() == ["NFS exports"]
