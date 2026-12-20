"""Files › Shared by me (filescv-d, the board FilesShared): the shared folders opened to people at home
by name or by group, for the people who decide that, and the link settings the page's side panel
changes (when a link stops working, its password), by its maker only, while it works, within the
household's link rules. Nothing is read from the disks to list the folders: settings only."""

import secrets
import time

import pytest

NOW = 1_797_000_000.0  # a Wednesday in December 2026: the links' clock is frozen here


class _Clock:
    """The time module, with time() frozen at NOW (rule 28: two reads may differ on a busy machine)."""

    def __getattr__(self, name):
        return getattr(time, name)

    @staticmethod
    def time():
        return NOW


from backend.api import fs as fs_api
from backend.api.files import share_links, shared_by_me
from backend.services import files_settings, people_groups, share_access


def _login(client, role_id="share_user"):
    from backend.users_db import create_user

    name = f"sb{secrets.token_hex(3)}"
    create_user(name, name.upper(), "GoodPass123!", role_id=role_id)
    res = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert res.status_code == 200, res.text
    return name, {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def pool(tmp_path, monkeypatch):
    root = tmp_path / "pool"
    for d in ("Media", "Photos", "homes"):
        (root / d).mkdir(parents=True)
    (root / "Media" / "song.txt").write_text("la")
    for mod in (fs_api, fs_api.common, share_links):  # each module of the file API reads it (ARC-5)
        monkeypatch.setattr(mod, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr("backend.config.POOL_PATH", str(root))
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "shared_links.json"))
    monkeypatch.setattr(share_links, "time", _Clock())
    monkeypatch.setattr(shared_by_me, "time", _Clock())
    monkeypatch.setattr(
        share_access,
        "known_shares",
        lambda: [
            {"name": "Photos", "path": str(root / "Photos"), "samba": None},
            {"name": "Media", "path": str(root / "Media"), "samba": None},
            {
                "name": "Music",
                "path": str(root / "Music"),
                "samba": {"valid": set(), "read": {"sbden"}, "write": set(), "read_only": False},
            },
        ],
    )
    monkeypatch.setattr(people_groups, "list_groups", lambda: {"band": ["a", "b", "c"]})
    share_access.invalidate()
    return root


def test_the_folders_opened_to_people_by_name_or_group_with_their_names(client, auth_headers, pool):
    sam, _ = _login(client)
    den, _ = _login(client)
    boss, _ = _login(client, "storage_admin")
    share_access.save_config(
        {
            "default_level": "read",  # everyone's default is not an opening
            "shares": {
                "Photos": {"users": {sam: "write", den: "read", boss: "write", "gone": "write"}},
                "Media": {"users": {den: "none"}, "groups": {"band": "write", "old": "none"}},
            },
        }
    )
    res = client.get("/api/fs/shared-by-me", headers=auth_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["can_change"] is True
    got = {f["name"]: f["people"] for f in data["folders"]}
    assert list(got) == ["Media", "Photos"]  # Music has nobody by name
    assert got["Media"] == [{"kind": "group", "id": "band", "name": "band", "level": "write", "members": 3}]
    # administrators always can, a deleted person is gone: neither is listed
    assert [(p["id"], p["name"], p["level"]) for p in got["Photos"]] == sorted(
        [(sam, sam.upper(), "write"), (den, den.upper(), "read")]
    )


def test_a_name_on_the_shares_own_list_counts_as_opened(client, auth_headers, pool, monkeypatch):
    # Only this household has a matching account for Music's named reader.
    den = {"username": "sbden", "display_name": "Den", "role_id": "share_user", "status": "active"}
    monkeypatch.setattr("backend.users_db.list_users", lambda: [den])
    share_access.save_config({"shares": {}})
    data = client.get("/api/fs/shared-by-me", headers=auth_headers).json()
    assert data["folders"] == [
        {
            "name": "Music",
            "path": str(pool / "Music"),
            "people": [{"kind": "person", "id": "sbden", "name": "Den", "level": "read"}],
        }
    ]


def test_shared_by_me_reports_the_read_only_role_limit(pool):
    share_access.save_config({"shares": {"Media": {"users": {"alex": "write", "guest": "write", "blocked": "read"}}}})
    users = [
        {"username": name, "role_id": role}
        for name, role in (("alex", "auditor"), ("guest", "guest"), ("blocked", "unknown"))
    ]
    result = share_access.opened_to_people(users)
    assert [(p["id"], p["level"]) for p in result[0]["people"]] == [("alex", "read"), ("guest", "read")]


def test_someone_who_does_not_open_folders_gets_an_empty_list(client, pool):
    sam, headers = _login(client)
    share_access.save_config({"shares": {"Photos": {"users": {sam: "write"}}}})
    res = client.get("/api/fs/shared-by-me", headers=headers)
    assert res.status_code == 200
    assert res.json() == {"folders": [], "can_change": False}


def _make(client, headers, path, **body):
    res = client.post("/api/fs/share-links", json={"path": str(path), **body}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["token"]


def _admin_user(client):
    return _login(client, "storage_admin")


def test_the_maker_changes_when_a_link_ends_and_its_password(client, pool):
    _, headers = _admin_user(client)
    token = _make(client, headers, pool / "Media" / "song.txt", expires_hours=24)
    res = client.patch(f"/api/fs/share-links/{token}", json={"expires_hours": 720}, headers=headers)
    assert res.status_code == 200, res.text
    assert res.json()["expires_at"] == NOW + 720 * 3600 and res.json()["has_password"] is False
    assert client.get(f"/api/fs/shared/{token}").status_code == 200

    res = client.patch(f"/api/fs/share-links/{token}", json={"password": " Tulip-77 "}, headers=headers)
    assert res.status_code == 200 and res.json()["has_password"] is True
    assert client.get(f"/api/fs/shared/{token}").status_code == 401
    ok = client.get(f"/api/fs/shared/{token}", headers={"X-Share-Password": "Tulip-77"})
    assert ok.status_code == 200 and ok.text == "la"
    saved = share_links._load_share_links()[token]
    assert saved["has_password"] is True and "Tulip" not in str(saved["password_hash"])

    # no end needs the password it has now; taking the password off then is refused
    res = client.patch(f"/api/fs/share-links/{token}", json={"expires_hours": None}, headers=headers)
    assert res.status_code == 200 and res.json()["expires_at"] is None
    res = client.patch(f"/api/fs/share-links/{token}", json={"password_off": True}, headers=headers)
    assert res.status_code == 400
    res = client.patch(
        f"/api/fs/share-links/{token}", json={"password_off": True, "expires_hours": 24}, headers=headers
    )
    assert res.status_code == 200 and res.json()["has_password"] is False
    assert client.get(f"/api/fs/shared/{token}").status_code == 200


def test_only_the_maker_changes_a_link_and_only_while_it_works(client, auth_headers, pool):
    _, headers = _admin_user(client)
    _, other = _admin_user(client)
    token = _make(client, headers, pool / "Media" / "song.txt", max_downloads=1)
    # another administrator, and the household's own administrator, may stop it but not change it
    assert client.patch(f"/api/fs/share-links/{token}", json={"expires_hours": 24}, headers=other).status_code == 403
    assert (
        client.patch(f"/api/fs/share-links/{token}", json={"expires_hours": 24}, headers=auth_headers).status_code
        == 403
    )
    assert client.patch("/api/fs/share-links/nope", json={"expires_hours": 24}, headers=headers).status_code == 404
    assert client.get(f"/api/fs/shared/{token}").status_code == 200  # its one download
    res = client.patch(f"/api/fs/share-links/{token}", json={"expires_hours": 720}, headers=headers)
    assert res.status_code == 409  # an ended link is not brought back
    links = share_links._load_share_links()
    links[token].update(download_count=0, expires_at=NOW - 60)
    share_links._save_share_links(links)
    assert client.patch(f"/api/fs/share-links/{token}", json={"expires_hours": 24}, headers=headers).status_code == 409


def test_the_household_link_rules_hold_for_a_change(client, pool):
    _, headers = _admin_user(client)
    token = _make(client, headers, pool / "Media" / "song.txt", password="Tulip-77")
    files_settings.save({"links": {"allow_no_end": False, "always_password": True}})
    res = client.patch(f"/api/fs/share-links/{token}", json={"expires_hours": 0}, headers=headers)
    assert res.status_code == 403 and "always end" in res.text
    res = client.patch(f"/api/fs/share-links/{token}", json={"password_off": True}, headers=headers)
    assert res.status_code == 400 and "password on every link" in res.text
    assert share_links._load_share_links()[token]["has_password"] is True


def test_the_new_end_is_the_households_rule(monkeypatch):
    req = shared_by_me.ChangeShareLinkRequest(expires_hours=-1)
    assert shared_by_me._new_end(req, {"expires_at": 5.0}, {"allow_no_end": False}, 100.0) == 5.0
    req = shared_by_me.ChangeShareLinkRequest(expires_hours=2)
    assert shared_by_me._new_end(req, {}, {"allow_no_end": False}, 100.0) == 100.0 + 7200
    req = shared_by_me.ChangeShareLinkRequest(expires_hours=None)
    assert shared_by_me._new_end(req, {}, {"allow_no_end": True}, 100.0) is None
