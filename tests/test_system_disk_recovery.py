"""Rehearse a new system disk from the encrypted copy on a surviving synthetic pool."""

import json
import secrets
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend import config, door, first_run, machine_key, passwords, runtime, state, users_db
from backend.hardware.pal import pool_probe, pool_registry
from backend.services import (
    backup_engine,
    boot_environments,
    data_snapshot,
    identity,
    machine_settings,
    moved_in,
    pool_copy,
    restore_permit,
    share_access,
)
from backend.services.samba_engine import SambaShareConfig


def _install(monkeypatch, data):
    data.mkdir()
    for module in (config, backup_engine, pool_copy, pool_registry):
        monkeypatch.setattr(module, "DATA_DIR", str(data))
    # conftest isolates pool records separately. Include them on each simulated system disk.
    monkeypatch.setattr(pool_registry, "_file", lambda: str(data / "storage/pools.json"))
    monkeypatch.setattr(identity, "IDENTITY_FILE", str(data / "identity.json"))
    monkeypatch.setattr(config, "USERS_DB_PATH", str(data / "users.db"))
    monkeypatch.setattr(config, "initial_password_file", lambda: str(data / "initial-admin-password"))


def _no_command(*args, **kwargs):
    pytest.fail("The system disk rehearsal must not issue host commands")


def _isolate_host(monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(door, "available", lambda: False)
    monkeypatch.setattr(door, "call", _no_command)
    monkeypatch.setattr(first_run, "clear", lambda: None)
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(machine_settings, "record", lambda: None)
    monkeypatch.setattr(state, "add_event", lambda *a, **kw: None)
    monkeypatch.setattr(restore_permit, "ask", lambda *a: True)
    monkeypatch.setattr(restore_permit, "drop", lambda: None)
    monkeypatch.setattr(pool_copy, "FOUND", str(tmp_path / "found"))
    monkeypatch.setattr(pool_copy, "pools", pool_registry.load)
    monkeypatch.setattr(pool_copy, "refresh_key_boxes", lambda: [])
    for module in (pool_copy, moved_in):
        monkeypatch.setattr(module, "_restored_at_start", [False])
    monkeypatch.setattr(users_db, "migrate_legacy_data", lambda path: None)
    monkeypatch.setattr(users_db, "machine_account", lambda name: False)
    monkeypatch.setattr(users_db, "_NAME_HOLDERS", [])
    monkeypatch.setattr(users_db, "_samba_engine", lambda: None)
    monkeypatch.setattr(users_db, "_refresh_samba_access", lambda: None)
    monkeypatch.setattr(users_db, "_people_changed", lambda: None)
    monkeypatch.setattr(share_access.rights_watch, "changed", lambda: None)


def _family(data, photos, password):
    users_db.init_users_db(str(data / "users.db"))
    reader = users_db.create_user("reader", "Photo Reader", password, home_directory=str(photos.parent / "home"))
    users_db.create_user(
        "editor", "Photo Editor", secrets.token_urlsafe(), home_directory=str(photos.parent / "editor")
    )
    with users_db.users_db_session() as db:
        db.execute(
            "INSERT INTO sessions(session_id_hash,user_id,username,created_at,expires_at,last_active_at) VALUES(?,?,?,?,?,?)",
            ("synthetic", reader["id"], "reader", 1, 2, 1),
        )
    share = SambaShareConfig(name="Photos", path=str(photos))
    (data / "samba").mkdir()
    (data / "samba/shares.json").write_text(json.dumps([share.model_dump()]))
    share_access.grant_many("Photos", {"reader": "read", "editor": "write"})
    return reader["id"]


def test_recover_on_a_fresh_system_disk(tmp_path, monkeypatch):
    _isolate_host(monkeypatch, tmp_path)
    source, fresh, pool = tmp_path / "original", tmp_path / "replacement", tmp_path / "tank"
    sample = pool / "photos" / "sample.txt"
    sample.parent.mkdir(parents=True)
    sample.write_bytes(b"surviving family file")
    original = sample.stat()
    _install(monkeypatch, source)
    identity.set_identity(server_name="Family")
    record = pool_registry.record("tank", "ext4", "single", "f00d", [], str(pool))
    password = secrets.token_urlsafe()
    person = _family(source, sample.parent, password)
    key, recovery = secrets.token_hex(32), machine_key.new_recovery_key()
    wrapped = machine_key.wrap(key, recovery)
    monkeypatch.setattr(machine_key, "key_text", lambda: key)
    monkeypatch.setattr(machine_key, "wrapped_text", lambda: json.dumps(wrapped))
    assert pool_copy.copy_if_due(force=True) == {"tank": "copied"}
    assert (pool / pool_copy.FOLDER / pool_copy.ARCHIVE).read_bytes().startswith(backup_engine.ENCRYPTED_MAGIC)

    # The replacement has its own identity and knows no pools. Discovery must find the old copy.
    source.rename(tmp_path / "offline")
    _install(monkeypatch, fresh)
    identity.set_identity(server_name="Replacement")
    assert pool_registry.load() == []
    monkeypatch.setattr(machine_key, "key_text", _no_command)
    monkeypatch.setattr(machine_key, "wrapped_text", _no_command)
    adopt = Mock(return_value="chip")
    monkeypatch.setattr(machine_key, "adopt", adopt)
    monkeypatch.setattr(pool_probe, "candidates", lambda run: [{"name": "tank", "kind": "ext4"}])
    monkeypatch.setattr(pool_probe, "look_into", lambda candidate, run, read: read(str(pool)))
    (found,) = pool_copy.look(run=_no_command)
    assert (found["name"], found["pool"]) == ("Family", "tank")
    assert pool_copy.restore(found["key"], recovery)["restored"] > 0
    adopt.assert_called_once_with(key, wrapped, user_id="", password="")
    assert backup_engine.staged_restore_info(str(fresh))["staged"]
    assert identity.get_identity()["server_name"] == "Replacement" and not (fresh / "users.db").exists()
    (saved,) = data_snapshot.list_snapshots(str(fresh))
    assert saved["label"] == "pre-restore"
    assert json.loads((Path(saved["path"]) / "identity.json").read_text())["server_name"] == "Replacement"

    moved = backup_engine.apply_staged_restore(str(fresh))
    assert {"users.db", "identity.json", "samba/shares.json", "share_access.json", "storage/pools.json"} <= set(moved)
    assert pool_copy.drop_index_after_restore()
    assert pool_registry.load() == [record]
    # Exercise the actual marker lifecycle without mounting a device or touching system services.
    mount = Mock(return_value="")
    monkeypatch.setattr(pool_registry, "bring_back", mount)
    monkeypatch.setattr(pool_registry, "no_debian_scrub", lambda row, run: False)
    monkeypatch.setattr(pool_registry, "lasting_members", lambda row, run: None)
    assert pool_registry.bring_back_all(_no_command) == {"tank": ""}
    mount.assert_called_once_with(record, _no_command, force=True)
    assert identity.get_identity()["server_name"] == "Family"
    reader = users_db.get_user_by_username("reader")
    assert reader["id"] == person and passwords.verify_password(password, reader["password_hash"])
    with users_db.users_db_session(readonly=True) as db:
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
    (share,) = json.loads((fresh / "samba/shares.json").read_text())
    photos = SambaShareConfig.model_validate(share)
    assert Path(photos.path) == sample.parent and not photos.guest_ok
    access = share_access.load_config()
    assert share_access.share_level(access, photos.name, "reader", reader["role_id"]) == "read"
    editor = users_db.get_user_by_username("editor")
    assert share_access.share_level(access, photos.name, "editor", editor["role_id"]) == "write"
    assert share_access.share_level(access, photos.name, "other", reader["role_id"]) == "none"

    # A subsequent start must not replay the archive over changes made after recovery.
    identity.set_identity(server_name="Renamed")
    assert backup_engine.apply_staged_restore(str(fresh)) == []
    assert not pool_copy.drop_index_after_restore()
    mount.reset_mock()
    assert pool_registry.bring_back_all(_no_command) == {"tank": ""}
    mount.assert_called_once_with(record, _no_command, force=False)
    assert identity.get_identity()["server_name"] == "Renamed"
    assert sample.read_bytes() == b"surviving family file"
    assert (sample.stat().st_ino, sample.stat().st_mtime_ns) == (original.st_ino, original.st_mtime_ns)
