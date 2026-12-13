"""Files' sidebar lists each household folder by name under Storage (filescv-a, the board FilesHome):
/fs/roots gives each person the shared folders they may open, with their level, a sleep mark and the
last free-space reading. Nothing is read from the disks to tell: the settings and the known shares only."""

import os

import pytest

from backend import config
from backend.api.files import browse
from backend.services import share_access


def _login(client, username, role_id):
    from backend.users_db import create_user

    create_user(username, username, "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def pool(tmp_path, monkeypatch):
    root = tmp_path / "pool"
    for d in ("Media", "Photos", "Backups", "homes"):
        (root / d).mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    monkeypatch.setattr(browse, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(browse, "asleep_by_words", lambda path: path.endswith("/Backups"))
    monkeypatch.setattr(
        share_access,
        "known_shares",
        lambda: [
            {"name": "Photos", "path": str(root / "Photos"), "samba": None},
            {"name": "Media", "path": str(root / "Media"), "samba": None},
            {"name": "Backups", "path": str(root / "Backups"), "samba": None},
            {"name": "homes", "path": str(root / "homes"), "samba": None},
            {"name": "elsewhere", "path": "/srv/elsewhere", "samba": None},
        ],
    )
    share_access.invalidate()
    return root


def _roots(client, headers):
    res = client.get("/api/fs/roots", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def test_an_administrator_sees_every_household_folder_by_name(client, auth_headers, pool):
    data = _roots(client, auth_headers)
    got = [(h["name"], h["level"], h["asleep"]) for h in data["household"]]
    # everyone's own folders and a share outside Files' folders are not listed
    assert got == [("Backups", "write", True), ("Media", "write", False), ("Photos", "write", False)]
    assert data["household"][0]["path"] == os.path.join(str(pool), "Backups")
    assert "space" in data["household"][0]


def test_a_person_sees_only_the_folders_they_may_open_with_their_level(client, pool):
    headers = _login(client, "hh_sam", "user")
    share_access.save_config(
        {"shares": {"Media": {"users": {"hh_sam": "write"}}, "Photos": {"users": {"hh_sam": "read"}}}}
    )
    data = _roots(client, headers)
    assert [(h["name"], h["level"]) for h in data["household"]] == [("Media", "write"), ("Photos", "read")]


def test_a_person_with_no_folder_opened_gets_an_empty_list(client, pool):
    headers = _login(client, "hh_den", "kid")
    share_access.save_config({"shares": {}})
    assert _roots(client, headers)["household"] == []


def test_an_unreadable_setting_leaves_the_list_empty(client, auth_headers, pool, monkeypatch):
    def broken():
        raise OSError("no shares")

    monkeypatch.setattr(share_access, "known_shares", broken)
    assert _roots(client, auth_headers)["household"] == []
