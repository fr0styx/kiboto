"""Phone passwords and the household switch "Let phones sync calendars" (ADR 0026, step 1): made by
the person, shown once, listed with their last use, removable; they open nothing but /dav/ and the
account password never opens /dav/; guests get none."""

import secrets

import pytest

from backend.services import calendar_devices as cd
from backend.users_db import create_scoped_api_token, create_user, get_user_by_username
from backend.users_db import update_user_profile as update_user


def _person(client, role="share_user"):
    name = f"ph{secrets.token_hex(3)}"
    user = create_user(name, name, "GoodPass123!", role_id=role)
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    assert r.status_code == 200, r.text
    return user, {"Authorization": f"Bearer {r.json()['token']}"}


def _switch(client, admin, on=True):
    r = client.patch("/api/calendar/phones/household", json={"on": on}, headers=admin)
    assert r.status_code == 200 and r.json()["on"] is on, r.text


def test_phones_are_off_until_an_administrator_turns_them_on(client, auth_headers):
    _switch(client, auth_headers, False)
    user, h = _person(client)
    got = client.get("/api/calendar/phones", headers=h).json()
    assert got["on"] is False and got["user"] == user["username"] and got["path"] == "/dav/"
    r = client.post("/api/calendar/phones", json={"name": "Sam's iPhone"}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "calendar_phones_off"
    assert client.patch("/api/calendar/phones/household", json={"on": True}, headers=h).status_code == 403
    _switch(client, auth_headers)
    assert client.get("/api/calendar/phones", headers=h).json()["on"] is True


def test_a_phone_password_is_shown_once_listed_and_removed(client, auth_headers):
    _switch(client, auth_headers)
    user, h = _person(client)
    r = client.post("/api/calendar/phones", json={"name": "  Sam's   iPhone "}, headers=h)
    assert r.status_code == 200, r.text
    password, item = r.json()["password"], r.json()["item"]
    assert len(password) == 19 and password.count("-") == 3
    assert all(ch in cd.LETTERS for ch in password.replace("-", ""))
    assert item["name"] == "Sam's iPhone"
    listed = client.get("/api/calendar/phones", headers=h).json()["passwords"]
    assert [p["name"] for p in listed] == ["Sam's iPhone"]
    assert password not in str(listed) and listed[0]["last_used_at"] is None
    # among the person's ways in ("This wasn't me")
    ways = client.get("/api/auth/me/ways-in", headers=h).json()["tokens"]
    assert [w["name"] for w in ways] == ["Sam's iPhone"]
    assert cd.check(user["username"].upper(), password.upper().replace("-", " "))["user_id"] == user["id"]
    assert client.delete(f"/api/calendar/phones/{item['token_id']}", headers=h).status_code == 200
    assert client.get("/api/calendar/phones", headers=h).json()["passwords"] == []
    assert cd.check(user["username"], password) is None  # a removed one opens nothing
    assert client.delete(f"/api/calendar/phones/{item['token_id']}", headers=h).status_code == 404


def test_nobody_removes_another_persons_phone_password_or_another_kind_of_token(client, auth_headers):
    _switch(client, auth_headers)
    sam, sam_h = _person(client)
    _, alex_h = _person(client)
    item = client.post("/api/calendar/phones", json={"name": "Phone"}, headers=sam_h).json()["item"]
    assert client.delete(f"/api/calendar/phones/{item['token_id']}", headers=alex_h).status_code == 404
    _raw, meta = create_scoped_api_token(sam["id"], "Scripts", scopes=["system:view"])
    assert client.delete(f"/api/calendar/phones/{meta['token_id']}", headers=sam_h).status_code == 404
    assert [p["name"] for p in client.get("/api/calendar/phones", headers=sam_h).json()["passwords"]] == ["Phone"]


def test_the_account_password_and_api_tokens_never_open_dav_and_a_phone_password_nothing_else(client, auth_headers):
    _switch(client, auth_headers)
    user, h = _person(client)
    password = client.post("/api/calendar/phones", json={"name": "Phone"}, headers=h).json()["password"]
    raw, _meta = create_scoped_api_token(user["id"], "Scripts", scopes=["shares:read"])
    assert cd.check(user["username"], "GoodPass123!") is None
    assert cd.check(user["username"], raw) is None
    assert cd.check("someone-else", password) is None
    assert cd.check("", password) is None
    # the phone password signs in to no API route, as a token or as a session
    for value in (password, password.replace("-", "")):
        r = client.get("/api/calendar/phones", headers={"Authorization": f"Bearer {value}"})
        assert r.status_code == 401


def test_a_disabled_account_a_guest_and_an_ended_password_sign_in_to_nothing(client, auth_headers):
    _switch(client, auth_headers)
    user, h = _person(client)
    password = client.post("/api/calendar/phones", json={"name": "Phone"}, headers=h).json()["password"]
    assert cd.check(user["username"], password, now=4_000_000_000.0) is None
    update_user(user["id"], role_id="guest")
    assert cd.check(user["username"], password) is None
    update_user(user["id"], role_id="share_user", status="disabled")
    assert get_user_by_username(user["username"])["status"] == "disabled"
    assert cd.check(user["username"], password) is None
    update_user(user["id"], status="active")
    assert cd.check(user["username"], password)["role_id"] == "share_user"


def test_kids_make_phone_passwords_guests_do_not(client, auth_headers):
    _switch(client, auth_headers)
    kid, kid_h = _person(client, "kid")
    r = client.post("/api/calendar/phones", json={"name": "Ana's phone"}, headers=kid_h)
    assert r.status_code == 200, r.text
    assert cd.check(kid["username"], r.json()["password"])["role_id"] == "kid"
    _, guest_h = _person(client, "guest")
    assert client.get("/api/calendar/phones", headers=guest_h).status_code == 403
    assert client.post("/api/calendar/phones", json={"name": "x"}, headers=guest_h).status_code == 403


def test_at_most_twenty_each_and_a_name_is_needed(client, auth_headers, monkeypatch):
    _switch(client, auth_headers)
    monkeypatch.setattr(cd, "MAX_PER_PERSON", 2)
    _, h = _person(client)
    for n in range(2):
        assert client.post("/api/calendar/phones", json={"name": f"P{n}"}, headers=h).status_code == 200
    r = client.post("/api/calendar/phones", json={"name": "P3"}, headers=h)
    assert r.status_code == 409 and r.json()["error"] == "calendar_phones_full"
    assert client.post("/api/calendar/phones", json={"name": ""}, headers=h).status_code == 422
    assert client.post("/api/calendar/phones", json={"name": "   "}, headers=h).status_code == 422
    with pytest.raises(ValueError):
        cd.make("nobody", "   ")


def test_only_a_persons_own_sign_in_makes_one(client, auth_headers):
    _switch(client, auth_headers)
    user, _h = _person(client)
    raw, _meta = create_scoped_api_token(user["id"], "Scripts", scopes=["shares:user_write"])
    r = client.post("/api/calendar/phones", json={"name": "Phone"}, headers={"Authorization": f"Bearer {raw}"})
    assert r.status_code == 403


def test_a_password_that_is_not_one_is_not_looked_up(monkeypatch):
    def boom(*_a, **_kw):
        raise AssertionError("looked up")

    monkeypatch.setattr(cd, "users_db_session", boom)
    for value in ("", "short", "abcd-efgh-ijkl-mnop", "zat_" + "x" * 40, "abcd-efgh-ijkm-npqr-stuv"):
        assert cd.check("sam", value) is None
