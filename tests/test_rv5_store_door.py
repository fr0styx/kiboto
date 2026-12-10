"""R5-SECSTORE-5: the host door (root) mounts a person's own cloud account with the account id the
web process sends; it never opens the accounts database and never moves or deletes settings files."""

import os
import uuid

import pytest

from backend import config, door
from backend.services import host_door, rclone_engine, remote_meta


@pytest.fixture
def in_door(tmp_path, monkeypatch):
    monkeypatch.setenv(door.IN_DOOR, "1")
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(tmp_path / "rclone" / "rclone.conf"))
    monkeypatch.setattr(config, "RCLONE_CACHE_DIR", str(tmp_path / "rclone" / "cache"))
    monkeypatch.setattr(config, "REMOTES_PATH", str(tmp_path / "remotes"))
    monkeypatch.setattr(rclone_engine, "_PERSON_ENGINES", {})
    monkeypatch.setattr(remote_meta, "_MOVED", set())

    def never(*a, **k):
        raise AssertionError("the door opened the accounts database")

    monkeypatch.setattr("backend.users_db.get_user_by_username", never)
    monkeypatch.setattr("backend.users_db.list_users", never)
    people = tmp_path / "rclone" / "people"
    people.mkdir(parents=True)
    (people / "bob.conf").write_text("[old]\ntype = drive\n")  # an earlier version's file, by name
    seen = []
    monkeypatch.setattr(
        rclone_engine.RcloneEngine, "mount_remote", lambda self, *a: seen.append(self.config_file) or {"ok": 1}
    )
    monkeypatch.setattr(rclone_engine.RcloneEngine, "unmount_remote", lambda self, n: seen.append(n) or {"ok": 2})
    return {"people": people, "seen": seen}


def _mount(**kw):
    args = {"owner": "alice", "name": "gdrive", "remote_path": "", "vfs_cache": "writes", "read_only": False}
    return host_door.OPERATIONS["cloud.mount_person"].run(**{**args, **kw})


def test_the_door_uses_the_id_it_is_sent_and_never_the_accounts_database(in_door):
    uid = str(uuid.uuid4())
    assert _mount(user_id=uid) == {"ok": 1}
    assert in_door["seen"] == [os.path.join(str(in_door["people"]), f"{uid}.conf")]
    assert host_door.OPERATIONS["cloud.unmount_person"].run(owner="alice", user_id=uid, name="gdrive") == {"ok": 2}
    assert (in_door["people"] / "bob.conf").exists()  # the door moves and deletes nothing


@pytest.mark.parametrize("user_id", ["", "../x", "a/b", ".."])
def test_the_door_refuses_a_missing_or_odd_account_id(in_door, user_id):
    with pytest.raises(ValueError):
        _mount(user_id=user_id)
    assert in_door["seen"] == []


def test_the_door_checks_the_arguments_it_is_sent():
    with pytest.raises(ValueError):  # the web process of the version before sent no id
        host_door._checked({"op": "cloud.unmount_person", "args": {"owner": "alice", "name": "gdrive"}})
    host_door._checked({"op": "cloud.unmount_person", "args": {"owner": "alice", "user_id": "x1", "name": "g"}})
