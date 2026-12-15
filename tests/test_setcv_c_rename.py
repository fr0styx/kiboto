"""Rename… on System › About and name (setcv-c): it goes through the NAS-name path and its checks, so
those are what the page relies on: only an administrator may rename, a bad name is refused before
anything changes, and the same name again changes nothing (no older name is added)."""

from __future__ import annotations

import json

import pytest

from backend.services import nas_name
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def names(monkeypatch, tmp_path):
    state = tmp_path / "nas_name.json"
    monkeypatch.setattr(nas_name, "STATE_FILE", str(state))
    monkeypatch.delenv("KIBOTO_NAS_NAME", raising=False)
    made = []  # what the machine was asked to do: nothing real here

    def ensure(**_kw):
        made.append(nas_name.config()["name"])
        return nas_name.status(nas_name.config(), running=False)

    monkeypatch.setattr(nas_name, "ensure", ensure)
    return state, made


def _login(client, username, role_id, password="GoodPass123!"):
    if not get_user_by_username(username):  # the users database outlives a test
        create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_someone_who_is_not_an_administrator_cannot_rename(client, names):
    state, made = names
    sam = _login(client, "samrename", "share_user")
    r = client.put("/api/network/nas-name", json={"name": "sams-nas"}, headers=sam)
    assert r.status_code == 403
    assert not state.exists() and made == []  # nothing was saved or asked of the machine
    assert client.put("/api/network/nas-name", json={"name": "sams-nas"}).status_code in (401, 403)


@pytest.mark.parametrize("bad", ["-home", "home-", "a b", "home_nas", "x" * 64, "", "héim"])
def test_an_invalid_name_is_refused_and_nothing_changes(client, auth_headers, names, bad):
    state, made = names
    r = client.put("/api/network/nas-name", json={"name": bad}, headers=auth_headers)
    assert r.status_code in (400, 422)
    assert not state.exists() and made == []
    assert client.get("/api/network/nas-name", headers=auth_headers).json()["name"] == nas_name.DEFAULT_NAME


def test_the_same_name_again_keeps_no_older_name(client, auth_headers, names):
    state, _ = names
    r = client.put("/api/network/nas-name", json={"name": "home-nas"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["address"] == "home-nas.local"
    assert json.loads(state.read_text())["previous"] == [nas_name.DEFAULT_NAME]
    again = client.put("/api/network/nas-name", json={"name": "Home-NAS.local"}, headers=auth_headers)
    assert again.status_code == 200 and again.json()["name"] == "home-nas"
    assert json.loads(state.read_text())["previous"] == [nas_name.DEFAULT_NAME]  # not "home-nas" too
