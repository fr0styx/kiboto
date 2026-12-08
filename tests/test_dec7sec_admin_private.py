"""OS10-SEC-2 / FM-3: an administrator signing in over SFTP, WebDAV or the WebDAV page does not see
other people's private folders. Files opens them after the administrator's password, as before."""

import io
import json
import os
import secrets

import pytest

from backend import config, fsutil, places
from backend.services import login_lockout, rclone_auth_proxy, share_homes
from backend.users_db import create_user

GOOD = "GoodPass123!"


@pytest.fixture
def storage(tmp_path, monkeypatch):
    pool = tmp_path / "pool"
    (pool / "homes" / "den").mkdir(parents=True)
    (pool / "photos").mkdir()
    (pool / "photos" / "beach.txt").write_text("sun")
    (pool / "homes" / "den" / "diary.txt").write_text("mine")
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr(places, "homes_root", lambda: str(pool / "homes"))
    fsutil.reset_protected_dirs()
    yield pool
    fsutil.reset_protected_dirs()


def admin(pool, role="storage_admin"):
    name = f"sam{secrets.token_hex(3)}"
    home = pool / "homes" / name
    home.mkdir()
    (home / "notes.txt").write_text("admin's own")
    create_user(name, name, GOOD, role_id=role, home_directory=str(home))
    return name, home


def sign_in(monkeypatch, capsys, user, door="sftp"):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"user": user, "pass": GOOD})))
    monkeypatch.setattr("sys.argv", ["rclone_auth_proxy"] + ([door] if door else []))
    with pytest.raises(SystemExit) as done:
        rclone_auth_proxy.main()
    out = capsys.readouterr().out
    login_lockout.clear(login_lockout.name_key(user))
    return done.value.code, (json.loads(out) if out else None)


def upstream_map(cfg):
    return dict(p.strip('"').split("=", 1) for p in cfg["upstreams"].split('" "'))


@pytest.mark.parametrize("door", ["sftp", ""])
def test_an_administrator_over_sftp_or_webdav_gets_the_storage_without_other_homes(storage, monkeypatch, capsys, door):
    name, home = admin(storage)
    code, cfg = sign_in(monkeypatch, capsys, name, door)
    assert code == 0 and cfg["type"] == "combine"
    served = upstream_map(cfg)
    assert served == {"photos": str(storage / "photos"), name: os.path.realpath(home)}
    assert not any(p.startswith(str(storage / "homes" / "den")) for p in served.values())


def test_a_storage_without_private_folders_is_served_whole_as_before(storage, monkeypatch, capsys, tmp_path):
    name, _ = admin(storage)
    monkeypatch.setattr(places, "homes_root", lambda: str(tmp_path / "elsewhere" / "homes"))
    code, cfg = sign_in(monkeypatch, capsys, name)
    assert code == 0 and cfg == {"type": "local", "_root": str(storage)}


def test_the_admins_own_folder_never_takes_a_shared_folders_name(storage):
    (storage / "sam").mkdir()
    (storage / "homes" / "sam").mkdir()
    got = rclone_auth_proxy.admin_upstreams(str(storage), "Sam", str(storage / "homes" / "sam"))
    names = [p.strip('"').split("=", 1)[0] for p in got.split('" "')]
    assert names == ["photos", "sam", "sam (home)"]


def test_a_home_directory_pointing_at_someone_elses_folder_is_left_out(storage):
    got = rclone_auth_proxy.admin_upstreams(str(storage), "sam", str(storage / "homes" / "den"))
    assert got == f'"photos={storage / "photos"}"'


def test_nothing_but_private_folders_refuses_the_sign_in(storage, monkeypatch, capsys):
    name, home = admin(storage)
    monkeypatch.setattr(rclone_auth_proxy, "admin_upstreams", lambda *a, **_kw: "")
    code, cfg = sign_in(monkeypatch, capsys, name)
    assert code == 1 and cfg is None


def test_an_unreadable_storage_serves_nothing(storage, monkeypatch):
    def broken(_path):
        raise PermissionError("no")

    monkeypatch.setattr(os, "scandir", broken)
    assert rclone_auth_proxy.admin_upstreams(str(storage), "sam", "") == ""


def test_others_private_names_only_other_peoples_folders(storage):
    assert share_homes.others_private(str(storage / "homes" / "den" / "diary.txt"), "sam")
    assert share_homes.others_private(str(storage / "homes" / "den"), "sam")
    assert not share_homes.others_private(str(storage / "homes" / "den"), "Den")
    assert not share_homes.others_private(str(storage / "homes"), "sam")  # the homes folder: nobody's
    assert not share_homes.others_private(str(storage / "photos"), "sam")


# --- the WebDAV page ------------------------------------------------------------------------------
@pytest.fixture
def portal_admin(client, webdav_on, storage, monkeypatch):
    from backend.api import webdav as webdav_api
    from backend.services.webdav_engine import WebdavEngine

    shown = WebdavEngine.load_config
    monkeypatch.setattr(WebdavEngine, "load_config", lambda self: {**shown(self), "root_path": str(storage)})
    name, home = admin(storage)
    monkeypatch.setattr(webdav_api, "_verify_webdav_cookie", lambda value: (name, "admin") if value == "ok" else None)
    for cookie in ("webdav_session", "kiboto_dav_portal"):
        client.cookies.set(cookie, "ok")
    yield name
    client.cookies.clear()


def test_the_webdav_page_lists_no_other_private_folder_to_an_administrator(client, portal_admin):
    top = client.get("/webdav/homes/", headers={"user-agent": "Mozilla/5.0"})
    assert top.status_code == 200
    assert portal_admin in top.text and "/webdav/homes/den/" not in top.text


def test_the_webdav_page_opens_no_other_private_folder_or_file(client, portal_admin):
    ua = {"user-agent": "Mozilla/5.0"}
    assert client.get("/webdav/homes/den/", headers=ua).status_code == 404
    assert client.get("/webdav/homes/den/diary.txt", headers=ua).status_code == 404
    assert client.get(f"/webdav/homes/{portal_admin}/notes.txt", headers=ua).text == "admin's own"
    assert client.get("/webdav/photos/beach.txt", headers=ua).text == "sun"
