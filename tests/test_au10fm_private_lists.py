"""Smaller ways around the private-folder password (FM-19): an administrator's transfer list and
stream, a Recycle Bin restore and the list of casts don't show or move another person's private
files while that folder is shut."""

import os
import shutil

import pytest

from backend import config
from backend.auth import AuthenticatedPrincipal, get_current_session
from backend.services import private_pass
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def dee_home():
    if not get_user_by_username("pl_dee"):
        create_user("pl_dee", "Dee", "Dee-Pass-123!", role_id="share_user")
    home = os.path.join(config.POOL_PATH, "homes", "pl_dee")
    os.makedirs(home, exist_ok=True)
    return home


def _admin(headers):
    return AuthenticatedPrincipal(get_current_session(headers["Authorization"].split(" ", 1)[1]))


def test_transfers_in_a_shut_folder_are_left_out(client, auth_headers, dee_home):
    from backend.api.files import tasks

    admin = _admin(auth_headers)
    theirs = {"owner": "pl_dee", "sources": [os.path.join(dee_home, "a.mov")], "destination": "/mnt/x"}
    mine = {"owner": "admin", "sources": ["/mnt/x/b.mov"], "destination": "/mnt/y"}
    elsewhere = {"owner": "pl_dee", "sources": ["/mnt/x/c.mov"], "destination": "/mnt/y", "current_file": ""}
    assert tasks._shut(theirs, admin) and not tasks._shut(mine, admin) and not tasks._shut(elsewhere, admin)
    assert tasks._for_principal({"event": "update", "task": theirs}, None, admin) is None
    assert tasks._for_principal({"event": "update", "task": elsewhere}, None, admin) is not None
    private_pass.grant(admin, "pl_dee")
    assert not tasks._shut(theirs, admin)
    assert client.get("/api/fs/transfers", headers=auth_headers).status_code == 200


def test_restoring_another_persons_deleted_file_asks_first(client, auth_headers, dee_home, monkeypatch):
    from backend.services import recycle_bin

    home = os.path.realpath(dee_home)
    b = os.path.join(home, ".RecycleBin")
    os.makedirs(os.path.join(b, "files"), exist_ok=True)
    with open(os.path.join(b, "files", "1793000000_diary.txt"), "w", encoding="utf-8") as fh:
        fh.write("mine")
    monkeypatch.setattr(recycle_bin, "locate", lambda item_id, **_kw: (b, "1793000000_diary.txt"))
    monkeypatch.setattr(recycle_bin, "original_path", lambda b_, name, **_kw: os.path.join(home, "diary.txt"))
    family = os.path.realpath(os.path.join(config.POOL_PATH, "pl_family"))
    os.makedirs(family, exist_ok=True)
    body = {"item_id": "pl_dee::1793000000_diary.txt", "target_path": family}
    r = client.post("/api/fs/trash/restore", json=body, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == private_pass.ERROR, r.text
    assert not os.path.exists(os.path.join(family, "diary.txt"))
    private_pass.grant(_admin(auth_headers), "pl_dee")
    r = client.post("/api/fs/trash/restore", json=body, headers=auth_headers)
    assert r.status_code == 200 and os.path.exists(os.path.join(family, "diary.txt")), r.text
    shutil.rmtree(family, ignore_errors=True)
    shutil.rmtree(b, ignore_errors=True)


def test_another_persons_cast_from_their_folder_is_not_named(client, auth_headers, dee_home, monkeypatch):
    from backend.services import cast_session

    film = os.path.join(dee_home, "Film.mkv")
    monkeypatch.setattr(
        cast_session,
        "mine",
        lambda user, admin, **_kw: [
            {"id": "c1", "name": "Film.mkv", "path": film},
            {"id": "c2", "name": "x", "path": "/mnt/x"},
        ],
    )
    got = client.get("/api/cast/sessions", headers=auth_headers).json()["sessions"]
    assert got[0]["name"] == "" and got[0]["path"] == "" and got[1]["name"] == "x"
