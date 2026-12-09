"""Files' places (filesui-a): /fs/roots tells each person their own folder ("My files"), the shared
folders opened to them by name, the free space of every local place without waking a sleeping drive,
and leaves out the places their role may not open."""

import os

import pytest

from backend import config
from backend.api.files import browse
from backend.services import place_space, share_access


def _login(client, username, role_id):
    from backend.users_db import create_user

    create_user(username, username, "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def pool(tmp_path, monkeypatch):
    root = tmp_path / "pool"
    for d in ("media", "photos", "appdata", "homes"):
        (root / d).mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    monkeypatch.setattr(browse, "ALLOWED_BROWSE_ROOTS", [str(root), "/boot"])
    monkeypatch.setattr(browse, "asleep_by_words", lambda path: False)
    monkeypatch.setattr(
        share_access,
        "known_shares",
        lambda: [
            {"name": "media", "path": str(root / "media"), "samba": None},
            {
                "name": "photos",
                "path": str(root / "photos"),
                "samba": {"valid": {"fsa_jo"}, "read": {"fsa_jo"}, "write": set(), "read_only": False},
            },
        ],
    )
    share_access.invalidate()
    return root


def _roots(client, headers):
    res = client.get("/api/fs/roots", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def test_an_administrator_has_my_files_too_and_every_place(client, auth_headers, pool, monkeypatch):
    from backend.users_db import get_user_by_username

    home = get_user_by_username("admin").get("home_directory") or os.path.join(str(pool), "homes", "admin")
    monkeypatch.setattr(browse, "ALLOWED_BROWSE_ROOTS", [str(pool), os.path.dirname(home), "/boot"])
    data = _roots(client, auth_headers)
    assert data["home"]["name"] == "admin"
    assert data["home"]["path"] == os.path.normpath(home)
    assert data["shared"] == []  # an administrator opens every shared folder: none is "shared with" them
    assert "/boot" in data["roots"]
    assert any(s["icon"] == "box" for s in data["special"])  # App data


def test_a_person_gets_their_folder_the_folders_shared_with_them_and_no_admin_places(client, pool):
    headers = _login(client, "fsa_jo", "user")
    share_access.save_config({"shares": {"media": {"users": {"fsa_jo": "write"}}}})
    data = _roots(client, headers)
    assert data["home"]["path"] == os.path.join(str(pool), "homes", "fsa_jo")
    assert data["shared"] == [
        {"name": "media", "path": str(pool / "media"), "level": "write"},
        {"name": "photos", "path": str(pool / "photos"), "level": "read"},  # Samba's list names them
    ]
    assert "/boot" not in data["roots"]
    assert not any(s.get("icon") == "box" for s in data["special"])
    assert all(s.get("accessible") for s in data["system"])


def test_a_default_for_everyone_is_not_shared_with_me(client, pool):
    headers = _login(client, "fsa_den", "user")
    share_access.save_config({"default_level": "read", "shares": {"media": {"default": "write"}}})
    assert _roots(client, headers)["shared"] == []


def test_a_group_grant_is_shared_with_me(pool, monkeypatch):
    from backend.services import people_groups

    monkeypatch.setattr(people_groups, "list_groups", lambda: {"family": ["fsa_sam"]})
    monkeypatch.setattr(people_groups, "groups_of", lambda name, groups=None: ["family"] if name == "fsa_sam" else [])
    share_access.save_config({"shares": {"media": {"groups": {"family": "read"}}}})
    assert share_access.shared_with("FSA_Sam") == [{"name": "media", "path": str(pool / "media"), "level": "read"}]
    assert share_access.shared_with("") == []


def test_an_unreadable_account_store_gives_the_default_home(client, pool, monkeypatch):
    headers = _login(client, "fsa_alex", "user")
    import backend.users_db as users_db

    def unreadable(name):
        raise OSError("the account store is busy")

    monkeypatch.setattr(users_db, "get_user_by_username", unreadable)
    assert _roots(client, headers)["home"]["path"] == os.path.join(str(pool), "homes", "fsa_alex")


def test_a_home_outside_the_browsable_folders_is_not_offered(client, auth_headers, pool, monkeypatch):
    monkeypatch.setattr(browse, "ALLOWED_BROWSE_ROOTS", [str(pool / "media")])
    assert _roots(client, auth_headers)["home"] is None


def test_free_space_is_read_while_awake_and_remembered_while_asleep(client, auth_headers, pool, monkeypatch):
    data = _roots(client, auth_headers)
    space = data["array"]["space"]
    assert data["array"]["asleep"] is False and space["asleep"] is False
    assert space["total"] > 0 and 0 <= space["free"] <= space["total"]

    def no_read(path):
        raise AssertionError(f"a sleeping place was read: {path}")

    monkeypatch.setattr(browse, "asleep_by_words", lambda path: True)
    monkeypatch.setattr(place_space.os, "statvfs", no_read)
    asleep = _roots(client, auth_headers)["array"]
    assert asleep["asleep"] is True
    assert asleep["space"] == {**space, "asleep": True}  # the last reading, never a new one


def test_a_place_never_read_while_awake_has_no_space():
    assert place_space.reading("/nowhere/at/all", asleep=True) is None
    assert place_space.reading("/nowhere/at/all", asleep=False) is None  # could not be read
    assert place_space.reading("", asleep=False) is None


def test_files_last_folder_and_tabs_follow_the_person():
    from backend.services import desktop_prefs

    assert {"kiboto_fm_last_path", "kiboto_fm_tabs"} <= set(desktop_prefs.DESKTOP_KEYS)
