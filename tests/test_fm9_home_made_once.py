"""OS9-FILESMEDIA-16: a missing private folder is made as every home is (ensure_home: its own
dataset or subvolume, owner and quota) when Files opens homes, never as a plain folder."""

import os

from backend.api.files import browse
from backend.auth import AuthenticatedPrincipal
from backend.services import user_spaces


def test_opening_homes_makes_the_folder_through_ensure_home(tmp_path, monkeypatch):
    homes = tmp_path / "homes"
    homes.mkdir()
    made = []

    def ensure_home(username, quota_bytes=0):
        made.append((username, quota_bytes))
        (homes / username).mkdir()
        return {"home": str(homes / username), "subvolume": True, "fs_quota": False}

    monkeypatch.setattr(user_spaces, "ensure_home", ensure_home)
    monkeypatch.setattr(
        "backend.users_db.get_user_by_username", lambda name: {"username": name, "storage_quota_bytes": 5000}
    )
    ann = AuthenticatedPrincipal({"username": "ann", "role_id": "share_user", "scopes": ["shares:read"]})
    use_scandir, entries = browse._scan_local_dir_entries(str(homes), True, False, ann)
    assert made == [("ann", 5000)] and [e.name for e in entries] == ["ann"]


def test_a_refused_home_is_logged_not_raised(tmp_path, monkeypatch):
    def refused(username, quota_bytes=0):
        raise RuntimeError("the door refused it")

    monkeypatch.setattr(user_spaces, "ensure_home", refused)
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda name: None)
    ann = AuthenticatedPrincipal({"username": "ann", "role_id": "share_user", "scopes": ["shares:read"]})
    assert browse._scan_local_dir_entries(str(tmp_path), True, False, ann)[1] == []
