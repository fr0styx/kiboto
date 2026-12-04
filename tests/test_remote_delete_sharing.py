"""A deleted cloud remote takes its sharing with it: a new remote given the same name later is
nobody's until an admin shares it. Records left by remotes deleted before are dropped at start."""

import asyncio
import types

import pytest

import backend.config as config
from backend.api import remotes as remotes_api
from backend.services import remote_meta, share_access


@pytest.fixture()
def place(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "rclone").mkdir(parents=True)
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(data / "rclone" / "rclone.conf"))
    monkeypatch.setattr(remote_meta, "_CACHE", {})
    return types.SimpleNamespace(conf=data / "rclone" / "rclone.conf")


def shared(name, **more):
    remote_meta.change(
        lambda d: d["remotes"].update({name: {"access": {"users": {"adult": "write"}, "default": "none"}, **more}})
    )


def test_deleting_a_remote_forgets_who_it_was_shared_with(place, monkeypatch):
    shared("dav3")
    shared("other")
    remote_meta.change(lambda d: (d["mounted"].append("dav3"), d["kept"].append("dav3")))
    deleted, told, invalidated = [], [], []
    engine = types.SimpleNamespace(delete_remote=lambda name: deleted.append(name) or {"status": "ok", "deleted": name})
    monkeypatch.setattr(remotes_api, "get_rclone_engine", lambda: engine)
    monkeypatch.setattr(remotes_api, "_broadcast_remotes_change", lambda name, what: told.append((name, what)))
    monkeypatch.setattr(share_access, "invalidate", lambda: invalidated.append(1))
    assert asyncio.run(remotes_api.delete_cloud_remote("dav3"))["deleted"] == "dav3"
    data = remote_meta.load()
    assert "dav3" not in data["remotes"] and "dav3" not in data["mounted"] and "dav3" not in data["kept"]
    assert data["remotes"]["other"]["access"]["users"] == {"adult": "write"}  # the others stay shared
    assert remote_meta.record("dav3") == {}  # a new remote of that name: admins only
    assert deleted == ["dav3"] and told == [("dav3", "delete")] and invalidated == [1]


def test_a_delete_that_fails_keeps_the_sharing(place, monkeypatch):
    shared("dav3")

    def refused(name):
        raise ValueError("rclone's settings file could not be read")

    monkeypatch.setattr(remotes_api, "get_rclone_engine", lambda: types.SimpleNamespace(delete_remote=refused))
    with pytest.raises(Exception, match="could not be read"):
        asyncio.run(remotes_api.delete_cloud_remote("dav3"))
    assert "dav3" in remote_meta.load()["remotes"]


def test_records_of_remotes_deleted_before_go_at_start(place):
    place.conf.write_text("[kept]\ntype = webdav\n\n[crypted]\ntype = crypt\n")
    shared("kept")
    shared("crypted")
    shared("gone")
    remote_meta.change(lambda d: (d["mounted"].append("gone"), d["kept"].append("gone")))
    assert remote_meta.forget_deleted_remotes() == ["gone"]
    data = remote_meta.load()
    assert sorted(data["remotes"]) == ["crypted", "kept"] and "gone" not in data["mounted"] + data["kept"]
    assert remote_meta.forget_deleted_remotes() == []  # nothing left: nothing written


def test_nothing_is_dropped_without_a_settings_file_that_can_be_read(place):
    shared("family")
    assert remote_meta.forget_deleted_remotes() == []  # no rclone.conf at all: never a guess
    place.conf.write_bytes(b"\xff\xfe not text")
    assert remote_meta.forget_deleted_remotes() == []
    place.conf.write_text("[family\n")  # broken
    assert remote_meta.forget_deleted_remotes() == []
    assert "family" in remote_meta.load()["remotes"]


def test_kiboto_drops_them_at_its_start(place, monkeypatch, caplog):
    from backend import main

    calls = []
    monkeypatch.setattr(remote_meta, "forget_deleted_remotes", lambda: calls.append(1) or ["gone"])
    main._sharing_of_deleted_remotes_at_start()
    assert calls == [1] and "gone" in caplog.text

    def broken():
        raise OSError("no data folder")

    monkeypatch.setattr(remote_meta, "forget_deleted_remotes", broken)
    main._sharing_of_deleted_remotes_at_start()  # never stops the start
