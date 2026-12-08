"""OS10-SEC-6: the WebDAV page's sign-in cookie is named so the gate in front of other ports'
programs strips it, and it is bound to the address and browser it was made for."""

import secrets

from fastapi.testclient import TestClient

from backend.api import webdav as webdav_api
from backend.services import app_gate
from backend.users_db import create_user

GOOD = "GoodPass123!"
UA = {"user-agent": "Mozilla/5.0 (Den laptop)"}


def person():
    name = f"den{secrets.token_hex(3)}"
    create_user(name, name, GOOD, role_id="share_user")
    return name


def signed_in(client):
    name = person()
    r = client.post("/webdav/auth/login", data={"username": name, "password": GOOD}, headers=UA, follow_redirects=False)
    assert r.status_code == 303
    return name, r.cookies.get(webdav_api.PORTAL_COOKIE)


def test_the_cookie_is_one_the_gate_never_hands_to_other_programs(client, webdav_on):
    name, cookie = signed_in(client)
    assert cookie and webdav_api.PORTAL_COOKIE.startswith("kiboto_")
    header = f"{webdav_api.PORTAL_COOKIE}={cookie}; app_session=keep"
    assert app_gate.strip_cookies(header, ("kiboto_",)) == "app_session=keep"


def test_the_cookie_opens_the_page_only_from_its_browser_and_address(webdav_on, monkeypatch, tmp_path):
    from app import app
    from backend.services import user_spaces

    monkeypatch.setattr(user_spaces, "ensure_home", lambda name, quota=0, **_kw: {"home": str(tmp_path)})

    here = TestClient(app, client=("192.0.2.10", 50000))
    name, cookie = signed_in(here)
    here.cookies.set(webdav_api.PORTAL_COOKIE, cookie)
    page = here.get("/webdav/", headers=UA)
    assert page.status_code == 200 and name in page.text and 'name="password"' not in page.text
    # another browser on the same address: the sign-in page
    other_browser = here.get("/webdav/", headers={"user-agent": "Mozilla/5.0 (another)"})
    assert 'name="password"' in other_browser.text and name not in other_browser.text
    # the same cookie and browser from another address: the sign-in page
    there = TestClient(app, client=("192.0.2.99", 50000))
    there.cookies.set(webdav_api.PORTAL_COOKIE, cookie)
    moved = there.get("/webdav/", headers=UA)
    assert 'name="password"' in moved.text and name not in moved.text


def test_the_old_cookie_name_no_longer_opens_the_page(client, webdav_on):
    name, cookie = signed_in(client)
    client.cookies.clear()
    client.cookies.set(webdav_api.OLD_PORTAL_COOKIE, cookie)
    r = client.get("/webdav/", headers=UA)
    assert 'name="password"' in r.text and name not in r.text


def test_a_cookie_bound_elsewhere_or_unbound_is_refused():
    name = person()
    bind = webdav_api._bind("192.0.2.10", "Mozilla/5.0")
    cookie = webdav_api._sign_webdav_cookie(name, "user", bind=bind)
    assert webdav_api._verify_webdav_cookie(cookie, bind) == (name, "user")
    assert webdav_api._verify_webdav_cookie(cookie, webdav_api._bind("192.0.2.11", "Mozilla/5.0")) is None
    assert webdav_api._verify_webdav_cookie(cookie, "") is None
    # changing the bind inside the cookie breaks its signature
    user, role, iat, _bound, sig = cookie.split(":")
    forged = ":".join([user, role, iat, webdav_api._bind("192.0.2.11", "x"), sig])
    assert webdav_api._verify_webdav_cookie(forged, webdav_api._bind("192.0.2.11", "x")) is None


def test_signing_out_removes_both_names(client, webdav_on):
    r = client.get("/webdav/auth/logout", follow_redirects=False)
    removed = " ".join(r.headers.get_list("set-cookie"))
    assert f"{webdav_api.PORTAL_COOKIE}=" in removed and f"{webdav_api.OLD_PORTAL_COOKIE}=" in removed
