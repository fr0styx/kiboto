"""The host door's NFS step hands only storage folders to the file server and writes nothing into
the web process's data folder (nfs_engine, owned.to_people)."""

from backend import owned
from backend.services import nfs_engine


def test_the_door_hands_no_system_folder_to_the_file_server(monkeypatch):
    handed = []
    monkeypatch.setattr(owned, "to_people", lambda path, *a, **k: handed.append(path) or True)
    monkeypatch.setattr("backend.services.samba_engine.serves_files", lambda: True)
    monkeypatch.setattr(nfs_engine, "held_path", lambda p: p if p.startswith("/mnt/tank/") else "")
    eng = nfs_engine.NfsEngine.__new__(nfs_engine.NfsEngine)

    def rule(path):
        fields = {"path": path, "permission": "rw", "squash": "all_squash", "anonuid": nfs_engine.FILE_SERVER_UID}
        return type("R", (), fields)()

    eng._exports = {"a": rule("/etc/systemd/system"), "b": rule("/mnt/tank/media")}
    eng._folders_to_file_server(inside_storage_only=True)
    assert handed == ["/mnt/tank/media"]


def test_to_people_refuses_folders_outside_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(owned, "_through_door", lambda: False)
    monkeypatch.setattr(owned, "_me", lambda: 0)
    monkeypatch.setattr(owned, "_in_storage", lambda f: False)
    assert owned.to_people(str(tmp_path)) is False


def test_in_storage_follows_fsutil(monkeypatch):
    monkeypatch.setattr("backend.fsutil.in_storage", lambda p: p if p.startswith("/mnt/tank/") else None)
    assert owned._in_storage("/mnt/tank/a") is True and owned._in_storage("/etc") is False


def test_fsutil_in_storage(tmp_path, monkeypatch):
    from backend import config, fsutil

    (tmp_path / "pool" / "media").mkdir(parents=True)
    (tmp_path / "pool" / "out").symlink_to("/etc")
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "pool"), raising=False)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [], raising=False)
    assert fsutil.in_storage(str(tmp_path / "pool" / "media")) == str((tmp_path / "pool" / "media").resolve())
    assert fsutil.in_storage(str(tmp_path / "pool" / "out")) is None and fsutil.in_storage("/etc") is None
