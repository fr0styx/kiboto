"""B6d: Debian's security fixes by themselves, on or off from the Updates card. The choice is kept
in the data folder (it wins over KIBOTO_SECURITY_UPDATES) and put in place at once by the host door;
turning it off is confirmed first."""

import json

import pytest

from backend.services import security_updates as su


@pytest.fixture
def data(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    return tmp_path


def test_the_page_s_choice_wins_over_the_setting(data):
    assert su.on() is True  # the setting's default
    (data / "security_updates_choice.json").write_text(json.dumps({"on": False}))
    assert su.on() is False
    (data / "security_updates_choice.json").write_text("{broken")
    assert su.on() is True
    (data / "security_updates_choice.json").write_text(json.dumps({"on": "no"}))
    assert su.on() is True  # only a true or false counts


def test_a_choice_is_kept_and_put_in_place_through_the_door(data, monkeypatch):
    from backend import door

    calls = []
    monkeypatch.setattr(door, "via", lambda op, here, **kw: calls.append(op) or ["kernel held"])
    assert su.set_choice(False) == ["kernel held"]
    assert calls == ["packages.security"]
    assert json.loads((data / "security_updates_choice.json").read_text()) == {"on": False}
    assert su.on() is False


def test_the_door_has_the_operation(monkeypatch):
    from backend.services import host_door

    assert "packages.security" in host_door.OPERATIONS
    monkeypatch.setattr(su, "apply_here", lambda: ["kernel follows Debian"])
    op = host_door._packages("security")
    assert op() == ["kernel follows Debian"]


@pytest.mark.real_confirmations
def test_the_switch_asks_before_turning_off(client, auth_headers, data, monkeypatch):
    from backend import machine_key
    from backend.services import host_set

    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(host_set, "status", lambda: {"managed": True, "security": {"on": su.on()}})
    set_to = []
    monkeypatch.setattr(su, "set_choice", lambda value: set_to.append(value) or [])
    r = client.put("/api/system/host-set/security", json={"on": False}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "system.security_off" and set_to == []
    assert client.put("/api/system/host-set/security", json={"on": True}, headers=auth_headers).status_code == 200
    assert set_to == [True]  # turning it on needs no question
