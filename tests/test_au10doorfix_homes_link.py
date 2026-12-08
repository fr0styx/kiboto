"""Kiboto OS with a link in place of the homes folder (found in a trial): deleting a person gave a 500
yet deleted the account and left the folder, and a limit change gave a 500. The root service refuses
such a link, so both are now refused before anything changes, with the link named."""

import os

import pytest

from backend import config, door, places
from backend.services import user_spaces
from backend.users_db import create_user, get_user_by_id, get_user_by_username


@pytest.fixture
def linked_homes(monkeypatch, tmp_path):
    pool, elsewhere = tmp_path / "pool", tmp_path / "elsewhere"
    pool.mkdir()
    elsewhere.mkdir()
    os.symlink(elsewhere, pool / "homes")
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    monkeypatch.setattr(places, "recorded", lambda kind: "")
    monkeypatch.setattr(user_spaces, "_through_door", lambda: True)
    asked = []

    def call(op, **kw):  # the root service, as it answers a link in place of the homes folder
        asked.append(op)
        raise door.DoorError(f"[Errno 40] Too many levels of symbolic links: '{pool / 'homes'}'", "other")

    monkeypatch.setattr(door, "call", call)
    return pool, asked


def _person(name):
    return get_user_by_username(name) or create_user(name, name.title(), "Some-Pass-12345", role_id="kid")


def test_deleting_a_person_is_refused_before_anything_is_deleted(client, auth_headers, linked_homes):
    pool, asked = linked_homes
    user = _person("hl_den")
    r = client.delete(f"/api/users/{user['id']}", params={"files": "delete"}, headers=auth_headers)
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "place_not_a_folder" and str(pool / "homes") in body["detail"]
    assert body["text"]["msg_key"] == "srv.place_not_a_folder"  # gitleaks:allow (a text key)
    assert get_user_by_username("hl_den") is not None and asked == []


def test_a_limit_change_is_refused_and_the_account_keeps_its_limit(client, auth_headers, linked_homes):
    _pool, asked = linked_homes
    user = _person("hl_sam")
    r = client.put(f"/api/users/{user['id']}", json={"storage_quota_bytes": 5 << 30}, headers=auth_headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "place_not_a_folder"
    assert not get_user_by_id(user["id"]).get("storage_quota_bytes") and asked == []


def test_a_persons_own_folder_that_is_a_link_is_refused_too(linked_homes, tmp_path):
    pool, _asked = linked_homes
    os.remove(pool / "homes")
    (pool / "homes").mkdir()
    os.symlink(tmp_path / "elsewhere", pool / "homes" / "hl_eve")
    assert user_spaces.homes_link_refusal("hl_eve") == str(pool / "homes" / "hl_eve")
    assert user_spaces.homes_link_refusal("hl_fay") == ""
    assert user_spaces.homes_link_refusal("hl_eve", str(tmp_path / "chosen")) == ""  # not the root service's


def test_off_kiboto_os_nothing_is_refused(linked_homes, monkeypatch):
    monkeypatch.setattr(user_spaces, "_through_door", lambda: False)
    assert user_spaces.homes_link_refusal("hl_den") == ""


def test_a_root_service_failure_after_the_account_went_is_said_not_a_500(client, auth_headers, linked_homes):
    pool, asked = linked_homes
    os.remove(pool / "homes")
    (pool / "homes").mkdir()
    user = _person("hl_ida")
    r = client.delete(f"/api/users/{user['id']}", params={"files": "keep"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["files"]["files"] == "error" and asked == ["files.retire_home"]


def test_a_root_service_failure_on_a_limit_is_logged_not_a_500(client, auth_headers, linked_homes, monkeypatch):
    pool, _asked = linked_homes
    os.remove(pool / "homes")
    (pool / "homes").mkdir()
    user = _person("hl_ken")

    def refused(username, quota_bytes, **_kw):
        raise door.DoorError("the root service could not set it", "other")

    monkeypatch.setattr(user_spaces, "set_quota", refused)
    r = client.put(f"/api/users/{user['id']}", json={"storage_quota_bytes": 5 << 30}, headers=auth_headers)
    assert r.status_code == 200, r.text


def test_making_a_person_is_refused_before_the_account_is_made(client, auth_headers, linked_homes):
    """A trial made the account with no folder (200, and a traceback in the log): refused up front now."""
    pool, asked = linked_homes
    r = client.post(
        "/api/users",
        json={"username": "hl_lea", "password": "Some-Pass-12345", "role_id": "kid"},
        headers=auth_headers,
    )
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "place_not_a_folder" and str(pool / "homes") in body["detail"]
    assert get_user_by_username("hl_lea") is None and asked == []
