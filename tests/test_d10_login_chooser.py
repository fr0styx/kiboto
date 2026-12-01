"""D10: the list of people on the sign-in page can be turned on from Security, off by default."""

import pytest

from backend import config
from backend.services import login_chooser


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "LOGIN_USER_CHOOSER", False)
    return tmp_path


def test_off_by_default_and_the_switch_wins_over_the_setting(data, monkeypatch):
    assert login_chooser.on() is False
    monkeypatch.setattr(config, "LOGIN_USER_CHOOSER", True)
    assert login_chooser.on() is True  # the environment setting, until the switch is used
    assert login_chooser.set_choice(False) is False
    assert login_chooser.on() is False
    assert login_chooser.set_choice(True) is True
    monkeypatch.setattr(config, "LOGIN_USER_CHOOSER", False)
    assert login_chooser.on() is True


def test_a_broken_choice_file_falls_back_to_the_setting(data):
    (data / "login_chooser_choice.json").write_text("{not json")
    assert login_chooser.on() is False
    (data / "login_chooser_choice.json").write_text('{"on": "yes"}')
    assert login_chooser.on() is False


def test_the_sign_in_list_follows_the_switch(data, monkeypatch):
    from backend.api import auth

    monkeypatch.setattr(auth, "list_users", lambda: [{"username": "ana", "status": "active", "role": "admin"}])
    assert auth.list_public_users() == []
    login_chooser.set_choice(True)
    said = auth.list_public_users()
    assert said == [{"username": "ana", "display_name": "ana", "avatar_url": ""}]  # no role, no 2FA state


def test_the_routes_read_and_change_it(data, client, auth_headers):
    h = auth_headers
    assert client.get("/api/security/login-chooser", headers=h).json() == {"on": False}
    assert client.put("/api/security/login-chooser", json={"on": True}, headers=h).json() == {"on": True}
    assert login_chooser.on() is True
    assert client.put("/api/security/login-chooser", json={"on": "maybe"}, headers=h).status_code == 422
