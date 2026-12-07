"""OS10-SEC-14: console share links and Watch together sessions hold only while their maker may
still make them."""

import uuid

import pytest

import backend.main  # noqa: F401  (the app wires the bridge list at import: before the stub below)
from backend import users_db
from backend.services import console_shares as cs
from backend.services import watch_together as wt


@pytest.fixture(autouse=True)
def _no_bridges_here(monkeypatch):
    from backend.services import ssrf_guard

    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])
    monkeypatch.setattr(cs, "_tell_maker", lambda row, ip, agent: None)


def _person(role="superadmin"):
    name = "s14" + uuid.uuid4().hex[:8]
    return users_db.create_user(name, name, "GoodPass123!", role_id=role)


def test_a_link_stops_when_its_maker_is_turned_off(monkeypatch):
    maker = _person()
    made = cs.create("vm1", "Box", "control", 60, "", {"id": maker["id"], "username": maker["username"]})
    _share, cookie = cs.open_link(made["token"], "", "", "192.168.1.20", "Firefox")
    assert cs.by_cookie(cookie)["id"] == made["share"]["id"]
    assert cs.still_in_force(made["share"]["id"])
    users_db.update_user_profile(maker["id"], status="disabled")
    with pytest.raises(cs.ShareRefused) as refused:
        cs.by_cookie(cookie)
    assert refused.value.why == "maker"
    assert cs.still_in_force(made["share"]["id"]) is False  # an open screen closes at its next check


def test_a_link_stops_when_its_maker_loses_the_right():
    maker = _person()
    made = cs.create("vm1", "Box", "view", 60, "", {"id": maker["id"], "username": maker["username"]})
    users_db.update_user_profile(maker["id"], role_id="share_user")
    with pytest.raises(cs.ShareRefused) as refused:
        cs.open_link(made["token"], "", "", "192.168.1.20", "Firefox")
    assert refused.value.why == "maker"


def test_a_deleted_or_unknown_maker_shares_nothing(monkeypatch):
    import sqlite3

    assert cs.maker_may_share("") is False
    assert cs.maker_may_share("nobody-" + uuid.uuid4().hex) is False

    def broken(_uid):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(users_db, "get_user_by_id", broken)
    assert cs.maker_may_share("x") is False


def test_a_watch_session_ends_when_its_host_becomes_a_kid():
    host = _person("share_user")
    assert wt._host_active(host["id"]) is True
    users_db.update_user_profile(host["id"], role_id="kid")
    assert wt._host_active(host["id"]) is False
