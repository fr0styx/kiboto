"""A folder that holds the private folders (the homes folder, the pool above it) carries every
person's private folder along: zipping, copying or archiving it asks for each one first, a link
never hands it out, and it can't be renamed or deleted in Files (FM-1)."""

import os
import shutil

import pytest

from backend import config
from backend.auth import AuthenticatedPrincipal, get_current_session
from backend.services import private_pass
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def homes():
    if not get_user_by_username("pi_bea"):
        create_user("pi_bea", "Bea", "Bea-Pass-123!", role_id="share_user")
    home = os.path.join(config.POOL_PATH, "homes", "pi_bea")
    os.makedirs(home, exist_ok=True)
    with open(os.path.join(home, "notes.txt"), "w", encoding="utf-8") as f:
        f.write("mine")
    family = os.path.join(config.POOL_PATH, "pi_family")
    os.makedirs(family, exist_ok=True)
    yield os.path.dirname(home)
    shutil.rmtree(family, ignore_errors=True)


def _admin(headers):
    return AuthenticatedPrincipal(get_current_session(headers["Authorization"].split(" ", 1)[1]))


def _asks(r):
    assert r.status_code == 403, r.text
    assert r.json()["error"] == private_pass.ERROR


def test_zip_copy_and_archive_of_the_homes_folder_ask_for_each_private_folder(client, auth_headers, homes):
    family = os.path.join(config.POOL_PATH, "pi_family")
    for where in (homes, config.POOL_PATH):
        _asks(client.get("/api/fs/download-zip", params={"paths": where}, headers=auth_headers))
        _asks(
            client.post("/api/fs/transfer", json={"sources": [where], "destination_dir": family}, headers=auth_headers)
        )
        _asks(
            client.post(
                "/api/fs/transfer/async", json={"sources": [where], "destination_dir": family}, headers=auth_headers
            )
        )
        _asks(
            client.post(
                "/api/fs/archive/create",
                json={"sources": [where], "destination_dir": family, "archive_name": "all"},
                headers=auth_headers,
            )
        )
    admin = _admin(auth_headers)
    assert private_pass.shut_inside(homes, admin)
    for owner in private_pass.people():
        private_pass.grant(admin, owner)
    assert private_pass.shut_inside(homes, admin) == ""
    r = client.get("/api/fs/download-zip", params={"paths": homes}, headers=auth_headers)
    assert r.status_code == 200, r.text


def test_inside_one_folder_and_kibotos_own_work_are_unchanged(client, auth_headers, homes):
    admin = _admin(auth_headers)
    assert private_pass.shut_inside(os.path.join(config.POOL_PATH, "pi_family"), admin) == ""
    assert private_pass.shut_inside(os.path.join(homes, "admin"), admin) == ""
    own_work = AuthenticatedPrincipal(user_id="a", username="admin", scopes=["*"])
    assert private_pass.shut_inside(homes, own_work) == ""
    assert private_pass.holds_homes(homes) and private_pass.holds_homes(config.POOL_PATH)
    assert not private_pass.holds_homes(os.path.join(homes, "pi_bea"))
    assert not private_pass.holds_homes("pi_family")


def test_no_link_hands_out_the_homes_folder(client, auth_headers, homes):
    from backend.api.files.share_links import _share_creator_can_read

    for where in (homes, config.POOL_PATH):
        r = client.post("/api/fs/share-links", json={"path": where, "expires_hours": 1}, headers=auth_headers)
        assert r.status_code == 403, r.text
        assert "private folders" in r.json()["detail"]
        # a link saved before this rule stops serving it
        assert not _share_creator_can_read(None, where)
        assert not _share_creator_can_read("admin", where)
    assert _share_creator_can_read(None, os.path.join(config.POOL_PATH, "pi_family"))


def test_the_homes_folder_is_never_renamed_or_deleted_in_files(client, auth_headers, homes):
    from fastapi import HTTPException

    from backend.services.path_access import refuse_system_folder

    r = client.post("/api/fs/rename", json={"path": homes, "new_name": "gone"}, headers=auth_headers)
    assert r.status_code == 403, r.text
    r = client.post("/api/fs/delete", json={"path": homes}, headers=auth_headers)
    assert r.status_code == 403, r.text
    assert os.path.isdir(os.path.join(homes, "pi_bea"))
    with pytest.raises(HTTPException):
        refuse_system_folder(homes)
    refuse_system_folder(os.path.join(config.POOL_PATH, "pi_family"))  # an ordinary folder: no refusal
