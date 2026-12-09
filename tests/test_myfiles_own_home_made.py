"""An administrator set up with the machine opens My files: their folder is made then (9 Dec re-check)."""

import os
from types import SimpleNamespace

from backend.api.files import browse
from backend.services import user_spaces


def _setup(monkeypatch, tmp_path, made):
    home = os.path.join(str(tmp_path), "homes", "admin")
    monkeypatch.setattr(browse, "_home_place", lambda p: {"name": "admin", "path": home} if p else None)
    monkeypatch.setattr(user_spaces, "home_of", lambda u: os.path.join(str(tmp_path), "homes", u))

    def ensure_home(username, quota_bytes=0):
        made.append((username, quota_bytes))
        os.makedirs(os.path.join(str(tmp_path), "homes", username))
        return {"home": home}

    monkeypatch.setattr(user_spaces, "ensure_home", ensure_home)
    monkeypatch.setattr("backend.users_db.get_user_by_username", lambda u: {"storage_quota_bytes": 0})
    return home


def test_an_admins_missing_own_folder_is_made_when_opened(monkeypatch, tmp_path):
    made: list = []
    home = _setup(monkeypatch, tmp_path, made)
    admin = SimpleNamespace(username="admin", role_id="superadmin")
    browse.own_home_made(home, admin)
    assert made == [("admin", 0)]
    assert os.path.isdir(home)
    browse.own_home_made(home, admin)  # there now: nothing made again
    assert made == [("admin", 0)]


def test_only_the_persons_own_folder_is_ever_made(monkeypatch, tmp_path):
    made: list = []
    _setup(monkeypatch, tmp_path, made)
    admin = SimpleNamespace(username="admin", role_id="superadmin")
    browse.own_home_made(os.path.join(str(tmp_path), "homes", "sam"), admin)
    browse.own_home_made(os.path.join(str(tmp_path), "homes"), admin)
    browse.own_home_made(os.path.join(str(tmp_path), "homes", "admin"), None)
    assert made == []


def test_a_folder_that_cannot_be_made_yet_is_left_quietly(monkeypatch, tmp_path):
    made: list = []
    home = _setup(monkeypatch, tmp_path, made)

    def waits(username, quota_bytes=0):
        raise user_spaces.HomeWaits("no pool yet")

    monkeypatch.setattr(user_spaces, "ensure_home", waits)
    browse.own_home_made(home, SimpleNamespace(username="admin", role_id="superadmin"))
    assert not os.path.exists(home)
