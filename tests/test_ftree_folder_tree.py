"""ftree-1: the folder tree in Files' sidebar. Its switch is kept with the person's account and starts
off; each level it opens is the folder's own listing, folders only, with the same checks; and a level
it opens by itself (no_wake) never wakes a sleeping drive."""

import os
import uuid

import pytest

from backend.api.auth import FilesView
from backend.api.files import browse


def test_the_folder_tree_starts_off_and_is_kept_with_the_account(client, auth_headers):
    assert FilesView().folder_tree is False  # a new feature is off until the person turns it on
    res = client.put("/api/auth/me/preferences", json={"files": {"folder_tree": True}}, headers=auth_headers)
    assert res.status_code == 200, res.text
    files = res.json()["preferences"]["files"]
    assert files["folder_tree"] is True and files["view"] == "list"  # the rest as it starts
    off = client.put("/api/auth/me/preferences", json={"files": {"view": "icon"}}, headers=auth_headers)
    assert off.json()["preferences"]["files"]["folder_tree"] is False  # an older page leaves it out: off
    bad = client.put("/api/auth/me/preferences", json={"files": {"folder_tree": "maybe"}}, headers=auth_headers)
    assert bad.status_code == 422


@pytest.fixture
def tree(pool_tree):
    import shutil

    top = os.path.join(pool_tree, "ftree-" + uuid.uuid4().hex[:8])
    for d in ("Holidays/2026", "School", ".hidden"):
        os.makedirs(os.path.join(top, d))
    with open(os.path.join(top, "notes.txt"), "w") as f:
        f.write("not a folder")
    yield top
    shutil.rmtree(top, ignore_errors=True)


def test_a_level_is_the_folders_of_the_listing(client, auth_headers, tree, monkeypatch):
    # awake, whatever disk the test machine's temporary folder is on
    monkeypatch.setattr(browse, "asleep_by_words", lambda _p: False)
    monkeypatch.setattr(browse, "folder_asleep", lambda _p: False)
    q = {"path": tree, "dirs_only": "1", "hidden": "0", "sort": "name", "limit": "500", "no_wake": "true"}
    res = client.get("/api/browse", params=q, headers=auth_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    names = [e["name"] for e in data["dirs"] if e["name"] != ".."]
    assert names == ["Holidays", "School"]  # folders only, by name, hidden ones left out
    assert all(e["is_dir"] for e in data["dirs"])
    assert data["total"] == len(data["dirs"])  # nothing past this page: no "more" row


def test_a_level_opened_by_itself_never_wakes_a_drive(client, auth_headers, tree, monkeypatch):
    monkeypatch.setattr(browse, "asleep_by_words", lambda p: p == tree)

    def _no(*_a, **_k):
        raise AssertionError("the folder was read")

    monkeypatch.setattr(browse, "cached_listing", _no)
    q = {"path": tree, "dirs_only": "1", "hidden": "0", "sort": "name", "limit": "500", "no_wake": "true"}
    res = client.get("/api/browse", params=q, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "drive_asleep"


def test_a_level_follows_the_same_rights_as_the_folder(client, auth_headers, tree, monkeypatch):
    from fastapi import HTTPException

    def _refuse(path, principal, **_kw):
        raise HTTPException(status_code=403, detail="No access to this folder.")

    monkeypatch.setattr(browse, "check_user_path_access", _refuse)
    res = client.get("/api/browse", params={"path": tree, "dirs_only": "1", "no_wake": "true"}, headers=auth_headers)
    assert res.status_code == 403
