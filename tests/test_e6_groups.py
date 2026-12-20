"""E6: groups of people, given a level on a shared folder at once."""

import pytest

from backend.services import people_groups, share_access


def _person(name, role="share_user"):
    from backend.users_db import create_user, get_user_by_username

    if not get_user_by_username(name):
        create_user(name, name.title(), "a-long-password-1", role_id=role)
    return get_user_by_username(name)


KNOWN = {"gr_anna", "gr_ben", "gr_cleo"}


@pytest.fixture
def family(monkeypatch):
    for n in ("gr_anna", "gr_ben", "gr_cleo"):
        _person(n)
    monkeypatch.setattr(
        share_access,
        "known_shares",
        lambda: [
            {"name": "media", "path": "/mnt/user/media", "samba": None},
            {"name": "work", "path": "/mnt/user/work", "samba": None},
        ],
    )
    share_access.invalidate()
    people_groups.save_group("family", ["gr_anna", "GR_Ben"], KNOWN)
    return people_groups


def test_a_group_keeps_its_members_by_name(family):
    assert family.list_groups() == {"family": ["gr_anna", "gr_ben"]}
    assert family.groups_of("GR_ANNA") == ["family"]
    assert family.groups_of("gr_cleo") == []
    assert family.summary() == [{"name": "family", "members": ["gr_anna", "gr_ben"]}]


@pytest.mark.parametrize("name", ["", "Bad Name", "-x", "a" * 33, "über"])
def test_a_group_name_is_small_letters_digits_dash_and_underscore(family, name):
    with pytest.raises(ValueError):
        family.save_group(name, [], KNOWN)


def test_only_people_with_an_account_can_be_added(family):
    with pytest.raises(ValueError, match="No such person: nobody"):
        family.save_group("family", ["gr_anna", "nobody"], KNOWN)


def test_there_is_a_limit_on_groups(family, monkeypatch):
    monkeypatch.setattr(people_groups, "MAX_GROUPS", 1)
    with pytest.raises(ValueError, match="up to 1"):
        family.save_group("office", [], KNOWN)
    family.save_group("family", ["gr_cleo"], KNOWN)  # changing one there already is fine


def test_a_group_gives_its_level_and_a_persons_own_level_wins(family):
    share_access.save_config(
        {
            "default_level": "none",
            "shares": {"media": {"users": {"gr_ben": "read"}, "groups": {"family": "write"}}},
        }
    )
    cfg = share_access.load_config()
    assert share_access.share_level(cfg, "media", "gr_anna", "share_user") == "write"
    assert share_access.share_level(cfg, "media", "gr_ben", "share_user") == "read"
    assert share_access.share_level(cfg, "media", "gr_cleo", "share_user") == "none"
    assert share_access.share_level(cfg, "work", "gr_anna", "share_user") == "none"


def test_the_highest_level_of_someones_groups_counts(family):
    family.save_group("office", ["gr_anna"], KNOWN)
    share_access.save_config(
        {"default_level": "none", "shares": {"work": {"users": {}, "groups": {"family": "read", "office": "write"}}}}
    )
    cfg = share_access.load_config()
    assert share_access.share_level(cfg, "work", "gr_anna", "share_user") == "write"
    assert share_access.share_level(cfg, "work", "gr_ben", "share_user") == "read"
    anna = {"username": "gr_anna", "role_id": "share_user"}
    levels = share_access.levels_for_person(anna, share_access.known_shares(), cfg)
    assert levels["work"] == "write"
    assert ("/mnt/user/work", "write") in share_access.grants_for("gr_anna")


def test_saving_share_access_checks_and_keeps_groups(family):
    with pytest.raises(ValueError):
        share_access.save_config({"shares": {"media": {"users": {}, "groups": {"family": "admin"}}}})
    with pytest.raises(ValueError):
        share_access.save_config({"shares": {"media": {"users": {}, "groups": {"Bad Name": "read"}}}})
    share_access.save_config({"shares": {"media": {"users": {}, "groups": {"family": "read"}}}})
    assert share_access.load_config()["shares"]["media"]["groups"] == {"family": "read"}


def test_removing_a_group_takes_it_out_of_every_share(family):
    share_access.save_config(
        {"shares": {"media": {"users": {"gr_ben": "read"}, "groups": {"family": "write"}}, "work": {"users": {}}}}
    )
    assert share_access.remove_group("family") is True
    assert share_access.remove_group("family") is False
    cfg = share_access.load_config()
    assert "groups" not in cfg["shares"]["media"]
    assert cfg["shares"]["media"]["users"] == {"gr_ben": "read"}
    assert family.list_groups() == {}


def test_someone_who_leaves_leaves_their_groups_even_beside_an_old_member(family, tmp_path):
    from backend.fsutil import atomic_write_json

    # a member whose account is gone already does not stop the next one leaving
    atomic_write_json(family._file(), {"groups": {"family": {"members": ["gone", "gr_anna", "gr_ben"]}}})
    family.without_person("GR_ANNA")
    assert family.list_groups() == {"family": ["gone", "gr_ben"]}
    family.without_person("nobody")
    family.save_group("family", ["gone", "gr_ben", "gr_cleo"], KNOWN)  # kept from before, so allowed


def test_the_routes_list_save_and_remove_groups(family, client, auth_headers, monkeypatch):
    refreshed = []
    monkeypatch.setattr("backend.services.samba_engine.refresh_access", lambda **_kw: refreshed.append(1))
    res = client.get("/api/groups", headers=auth_headers)
    assert res.status_code == 200
    assert res.json()["groups"] == [{"name": "family", "members": ["gr_anna", "gr_ben"]}]

    res = client.put("/api/groups/office", json={"members": ["gr_cleo"]}, headers=auth_headers)
    assert res.status_code == 200
    assert {"name": "office", "members": ["gr_cleo"]} in res.json()["groups"]

    res = client.put("/api/groups/office", json={"members": ["nobody"]}, headers=auth_headers)
    assert res.status_code == 400

    res = client.delete("/api/groups/office", headers=auth_headers)
    assert res.status_code == 200
    assert [g["name"] for g in res.json()["groups"]] == ["family"]
    assert client.delete("/api/groups/office", headers=auth_headers).status_code == 404
    assert refreshed


def test_the_groups_are_for_people_who_manage_people(family, client):
    assert client.get("/api/groups").status_code in (401, 403)
    assert client.put("/api/groups/x", json={"members": []}).status_code in (401, 403)


def test_removing_an_account_takes_the_person_out_of_their_groups(family, client, auth_headers):
    anna = _person("gr_anna")
    res = client.delete(f"/api/users/{anna['id']}", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert family.list_groups() == {"family": ["gr_ben"]}


def test_a_removed_share_takes_its_levels_with_it(family):
    """B18: levels are kept by name, so a new share of the same name took over the old one's."""
    share_access.save_config({"shares": {"media": {"users": {"gr_ben": "write"}, "groups": {"family": "read"}}}})
    assert share_access.forget_share("media") is True
    assert "media" not in share_access.load_config()["shares"]
    assert share_access.forget_share("media") is False


def test_the_route_forgets_the_levels_after_the_share_goes(client, auth_headers, monkeypatch, family):
    from types import SimpleNamespace

    from backend.api import storage as storage_api

    share_access.save_config({"shares": {"media": {"users": {"gr_ben": "write"}}}})
    gone = []
    fake = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False),
        get_platform_type=lambda: SimpleNamespace(value="generic"),
        delete_share=lambda name: gone.append(name) or {"status": "deleted", "name": name},
    )
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: fake)
    refreshed = []
    monkeypatch.setattr("backend.services.samba_engine.refresh_access", lambda **_kw: refreshed.append(1))
    res = client.delete("/api/storage/shares/media", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert gone == ["media"] and "media" not in share_access.load_config()["shares"] and refreshed


def test_who_explains_precedence_and_preview_without_changing_access(family):
    cfg = share_access.save_config(
        {
            "default_level": "none",
            "role_defaults": {"kid": "read"},
            "shares": {"media": {"users": {"gr_ben": "none"}, "groups": {"family": "write"}, "default": "read"}},
        }
    )
    users = [
        {"username": "gr_anna", "role_id": "share_user"},
        {"username": "gr_ben", "role_id": "share_user"},
        {"username": "gr_cleo", "role_id": "kid"},
        {"username": "admin", "role_id": "superadmin"},
    ]
    rows = {row["name"]: row["people"] for row in share_access.who_can_open(users)["shares"]}
    assert [p["source"] for p in rows["media"]] == ["group", "person", "folder", "admin"]
    assert rows["media"][1]["inherited"] == "write"
    assert rows["media"][1]["level"] == "none"
    assert [p["source"] for p in rows["work"]] == ["default", "default", "role", "admin"]
    assert share_access.levels_for_person(users[1], share_access.known_shares(), cfg)["media"] == "none"


def test_who_limits_personal_and_inherited_rules_to_the_role(family, monkeypatch):
    from backend.services import samba_engine

    monkeypatch.setattr(samba_engine, "role_caps", lambda: {"viewer": "read", "helper": "write", "custom": "write"})
    monkeypatch.setattr(samba_engine, "files_admin_roles", lambda: {"custom"})
    share_access.save_config({"default_level": "write", "shares": {"media": {"users": {"gr_anna": "write"}}}})
    users = [
        {"username": "gr_anna", "role_id": "viewer"},
        {"username": "gr_ben", "role_id": "helper", "status": "active"},
        {"username": "gr_cleo", "role_id": "unknown"},
        {"username": "manager", "role_id": "custom"},
    ]
    rows = {row["name"]: row["people"] for row in share_access.who_can_open(users)["shares"]}
    viewer, blocked, manager = rows["media"]
    assert viewer["level"] == viewer["inherited"] == viewer["cap"] == "read"
    assert viewer["source"] == "person"
    assert blocked["level"] == blocked["inherited"] == blocked["cap"] == "none"
    assert manager["admin"] and manager["level"] == "write"
    assert share_access.load_config()["shares"]["media"]["users"]["gr_anna"] == "write"


def test_stale_folder_dialog_cannot_restore_revoked_access(family, client, auth_headers, monkeypatch):
    monkeypatch.setattr("backend.services.samba_engine.refresh_access", lambda: None)
    share_access.save_config({"shares": {"media": {"users": {"gr_ben": "write"}}, "work": {"default": "read"}}})
    url = "/api/storage/share-access"
    revision = client.get(url, headers=auth_headers).json()["revision"]
    assert client.get(url + "/who", headers=auth_headers).json()["revision"] == revision
    headers = {**auth_headers, "If-Match": revision}
    revoked = {"shares": {"media": {"users": {"gr_ben": "none"}}}}
    assert client.put(url, headers=headers, json=revoked).status_code == 200
    stale = {"shares": {"media": {"users": {"gr_ben": "write", "gr_anna": "read"}}}}
    assert client.put(url, headers=headers, json=stale).status_code == 412
    current = share_access.load_config()["shares"]
    assert current["media"]["users"] == {"gr_ben": "none"}
    assert current["work"]["default"] == "read"
