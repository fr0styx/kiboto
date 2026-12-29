"""An administrator over SFTP and WebDAV keeps the pool that holds the homes folder.

On Kiboto OS the homes folder is <pool>/homes. The administrator's view left out every top folder
that held the homes, so the whole pool and its shared folders vanished, and the homes folder an
earlier install left on the system disk (<storage>/homes) was served instead. rclone's servers now
hide the homes inside a pool from everyone they serve and tell their auth proxy so; the proxy then
keeps the pool. Other people's homes stay hidden, the administrator's own is served under their
name, and a homes folder left on the system disk is served to nobody (the WebDAV page included)."""

import io
import json
import os
import secrets
import sys
from unittest.mock import MagicMock

import pytest

from backend import config, fsutil, places, runtime
from backend.hardware.pal import system_disk
from backend.services import login_lockout, rclone_auth_proxy, sftp_front, share_homes
from backend.users_db import create_user

GOOD = "GoodPass123!"


@pytest.fixture
def os_storage(tmp_path, monkeypatch):
    """Kiboto OS: the storage folder on the system disk, a pool p1 in it holding the homes, and an
    old homes folder left on the system disk."""
    storage = tmp_path / "storage"
    p1 = storage / "p1"
    (p1 / "homes" / "den").mkdir(parents=True)
    (p1 / "homes" / "den" / "diary.txt").write_text("den's")
    (p1 / "photos").mkdir()
    (p1 / "photos" / "beach.txt").write_text("sun")
    (storage / "homes" / "old").mkdir(parents=True)
    (storage / "homes" / "old" / "letter.txt").write_text("old")
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "POOL_PATH", str(storage))
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(storage)])
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(system_disk, "_pool_rows", lambda: [{"mountpoint": str(p1)}])
    monkeypatch.setattr(places, "homes_root", lambda: str(p1 / "homes"))
    monkeypatch.delenv(share_homes.HIDDEN_ENV, raising=False)
    fsutil.reset_protected_dirs()
    yield storage, p1
    fsutil.reset_protected_dirs()


def _admin(p1):
    name = f"sam{secrets.token_hex(3)}"
    home = p1 / "homes" / name
    home.mkdir()
    (home / "notes.txt").write_text("admin's own")
    create_user(name, name, GOOD, role_id="storage_admin", home_directory=str(home))
    return name, home


def _served(text):
    return dict(p.strip('"').split("=", 1) for p in text.split('" "')) if text else {}


def _server_hides(monkeypatch, storage):
    flags, env = share_homes.hidden_homes(str(storage))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return flags, env


def test_the_servers_hide_the_homes_inside_the_pool(os_storage):
    storage, p1 = os_storage
    flags, env = share_homes.hidden_homes(str(storage))
    assert flags == ["--exclude", "/p1/homes/**", "--exclude", "/p1/homes"]
    assert env == {share_homes.HIDDEN_ENV: os.path.realpath(p1 / "homes")}


def test_a_homes_folder_at_the_top_or_outside_is_not_a_filter(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    (storage / "homes").mkdir(parents=True)
    monkeypatch.setattr(places, "homes_root", lambda: str(storage / "homes"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "other"))  # no Unraid homes either
    assert share_homes.hidden_homes(str(storage)) == ([], {})
    monkeypatch.setattr(places, "homes_root", lambda: str(tmp_path / "elsewhere" / "homes"))
    assert share_homes.hidden_homes(str(storage)) == ([], {})
    assert share_homes.hidden_homes("") == ([], {})


def test_the_administrator_keeps_the_pool_and_their_own_home(os_storage, monkeypatch):
    storage, p1 = os_storage
    name, home = _admin(p1)
    _server_hides(monkeypatch, storage)
    served = _served(rclone_auth_proxy.admin_upstreams(str(storage), name, str(home)))
    assert served == {"p1": str(p1), name: os.path.realpath(home)}


def test_without_the_servers_filter_the_pool_stays_out(os_storage):
    storage, p1 = os_storage
    name, home = _admin(p1)
    served = _served(rclone_auth_proxy.admin_upstreams(str(storage), name, str(home)))
    assert served == {name: os.path.realpath(home)}


def test_homes_moved_after_the_server_started_keep_the_pool_out(os_storage, monkeypatch, tmp_path):
    storage, p1 = os_storage
    name, home = _admin(p1)
    monkeypatch.setenv(share_homes.HIDDEN_ENV, str(tmp_path / "before" / "homes"))
    assert "p1" not in _served(rclone_auth_proxy.admin_upstreams(str(storage), name, str(home)))


def test_the_homes_folder_itself_or_a_folder_in_it_is_never_served_whole(os_storage, monkeypatch):
    storage, p1 = os_storage
    _server_hides(monkeypatch, storage)
    assert not share_homes.hidden_below(str(p1 / "homes"))
    assert not share_homes.hidden_below(str(p1 / "homes" / "den"))
    assert not share_homes.hidden_below(str(p1 / "photos"))  # holds no homes: covers() says it is plain
    assert not share_homes.hidden_below("")
    assert share_homes.hidden_below(str(p1))


def test_the_homes_left_on_the_system_disk_are_served_to_nobody(os_storage, monkeypatch):
    storage, p1 = os_storage
    assert share_homes.left_on_system_disk(str(storage / "homes"), str(storage))
    assert share_homes.left_on_system_disk(str(storage / "homes" / "old" / "letter.txt"), str(storage))
    assert not share_homes.left_on_system_disk(str(p1 / "homes"), str(storage))
    assert not share_homes.left_on_system_disk(str(p1 / "photos"), str(storage))
    assert not share_homes.left_on_system_disk(str(storage / "homes"), "")
    monkeypatch.setattr(places, "homes_root", lambda: str(storage / "homes"))  # before the first pool
    assert not share_homes.left_on_system_disk(str(storage / "homes"), str(storage))
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert not share_homes.left_on_system_disk(str(storage / "homes"), str(storage))


@pytest.mark.parametrize("door", ["sftp", ""])
def test_signed_in_over_sftp_or_webdav_the_pool_is_there(os_storage, monkeypatch, capsys, door):
    storage, p1 = os_storage
    name, home = _admin(p1)
    _server_hides(monkeypatch, storage)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"user": name, "pass": GOOD})))
    monkeypatch.setattr(sys, "argv", ["rclone_auth_proxy"] + ([door] if door else []))
    with pytest.raises(SystemExit) as done:
        rclone_auth_proxy.main()
    login_lockout.clear(login_lockout.name_key(name))
    cfg = json.loads(capsys.readouterr().out)
    assert done.value.code == 0 and _served(cfg["upstreams"]) == {"p1": str(p1), name: os.path.realpath(home)}


def test_sftps_rclone_gets_the_filter_and_its_proxy_the_word(os_storage, monkeypatch, tmp_path):
    from backend import rclone_bin

    storage, _ = os_storage
    monkeypatch.setattr(rclone_bin, "path", lambda: "rclone")
    flags, _ = share_homes.hidden_homes(str(storage))
    cmd = sftp_front.rclone_command(12222, str(tmp_path / "cache"), flags)
    assert cmd[-4:] == flags


def test_webdavs_rclone_gets_the_filter_and_its_proxy_the_word(os_storage, monkeypatch, tmp_path):
    from backend.services import webdav_engine, webdav_front

    storage, p1 = os_storage
    monkeypatch.setattr(config, "WEBDAV_CONFIG_FILE", str(tmp_path / "webdav.json"))
    monkeypatch.setattr(webdav_front.Front, "start", lambda *_a, **_kw: None)
    monkeypatch.setattr(webdav_engine.shutil, "which", lambda *_a, **_kw: "/usr/bin/rclone")
    monkeypatch.setattr(webdav_engine, "ensure_fuse_device", lambda: True)
    seen = {}

    def popen(cmd, env=None, **_kw):
        seen.update(cmd=cmd, env=env)
        proc = MagicMock()
        proc.poll.return_value = None
        proc.pid = 4242
        return proc

    monkeypatch.setattr(webdav_engine.subprocess, "Popen", popen)
    monkeypatch.setattr(webdav_engine.time, "sleep", lambda _s: None)
    engine = webdav_engine.WebdavEngine()
    engine.save_config({"enabled": True})
    try:
        engine.start()
    finally:
        engine._proc = None
    assert "/p1/homes/**" in seen["cmd"]
    assert seen["env"][share_homes.HIDDEN_ENV] == os.path.realpath(p1 / "homes")
    assert seen["cmd"][seen["cmd"].index("--vfs-write-back") + 1] == "0s"


# --- the WebDAV page ------------------------------------------------------------------------------
@pytest.fixture
def portal_admin(client, webdav_on, os_storage, monkeypatch):
    from backend.api import webdav as webdav_api
    from backend.services.webdav_engine import WebdavEngine

    storage, p1 = os_storage
    shown = WebdavEngine.load_config
    monkeypatch.setattr(WebdavEngine, "load_config", lambda self: {**shown(self), "root_path": str(storage)})
    name, _ = _admin(p1)
    monkeypatch.setattr(
        webdav_api, "_verify_webdav_cookie", lambda value, *_a, **_kw: (name, "admin") if value == "ok" else None
    )
    client.cookies.set(webdav_api.PORTAL_COOKIE, "ok")
    yield name
    client.cookies.clear()


def test_the_webdav_page_shows_the_pool_but_not_the_homes_left_on_the_system_disk(client, portal_admin):
    ua = {"user-agent": "Mozilla/5.0"}
    top = client.get("/webdav/", headers=ua)
    assert top.status_code == 200 and "/webdav/p1/" in top.text and "/webdav/homes/" not in top.text
    assert client.get("/webdav/homes/", headers=ua).status_code == 404
    assert client.get("/webdav/homes/old/letter.txt", headers=ua).status_code == 404
    assert client.get("/webdav/p1/photos/beach.txt", headers=ua).text == "sun"
    assert client.get("/webdav/p1/homes/den/", headers=ua).status_code == 404
    assert client.get(f"/webdav/p1/homes/{portal_admin}/notes.txt", headers=ua).text == "admin's own"
