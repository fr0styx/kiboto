"""Sign-in to apps with Kiboto, sso-2: apps added by hand (the secret once, New secret, Disconnect),
My account's list of apps and "Sign out of this app", and confirming one's e-mail address with a code
so apps may be told it. Secrets and codes never reach a log or an answer twice."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import urllib.parse
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import app_use, notifications, sso_clients, sso_keys, sso_store
from backend.services import sso_provider as op
from backend.users_db import create_user, query_security_audit_logs, update_user_profile

ISS = "https://nas.local:8082/sso"
ORIGIN = "https://nas.local:8082"
CB = "https://mealie.local:9000/login"
PW = "GoodPass123!"


@pytest.fixture(autouse=True)
def _provider(monkeypatch):
    import backend.api.caldav as caldav

    monkeypatch.setattr(op, "available", lambda: {"local": ISS})
    monkeypatch.setattr(caldav, "from_home_or_tailnet", lambda request: True)
    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    rate_limit.reset()
    sso_keys.forget()
    op.save(enabled=True, skip_adults=False, issuer="")
    yield
    rate_limit.reset()


@pytest.fixture
def mail(monkeypatch):
    """Mail set up; what would be sent is kept here instead."""
    sent: list[tuple[dict, str, str]] = []
    monkeypatch.setattr(
        notifications,
        "load_notification_config",
        lambda: {"smtp_host": "mail.example", "email_from": "nas@example.com"},
    )
    monkeypatch.setattr(notifications, "send_mail", lambda cfg, title, body: sent.append((cfg, title, body)) or True)
    return sent


def _tc():
    from backend.main import app

    return TestClient(app, base_url=ORIGIN)


def _admin(tc):
    r = tc.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _person(tc, role="share_user", email=""):
    name = f"sso{secrets.token_hex(3)}"
    user = create_user(name, f"Person {name}", PW, email=email, role_id=role)
    r = tc.post("/api/auth/login", json={"username": name, "password": PW})
    return user, r.json()["page_key"], {"Authorization": f"Bearer {r.json()['token']}"}


def _add(tc, admin, **over):
    body = {"name": "Mealie", "app": "mealie", "redirect_uris": [CB], "refresh": True, **over}
    return tc.post("/api/sso-provider/clients", json=body, headers=admin)


def _basic(client_id, secret):
    return {"Authorization": "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()}


def _sign_in(tc, client_id, key):
    q = {
        "client_id": client_id,
        "redirect_uri": CB,
        "response_type": "code",
        "scope": "openid email",
        "state": "s",
        "nonce": "n",
    }
    r = tc.get("/sso/authorize", params=q, follow_redirects=False)
    assert r.status_code == 200, r.text[:300]
    ticket = re.search(r"data-ticket='([^']+)'", r.text).group(1)
    csrf = re.search(r"data-csrf='([^']+)'", r.text).group(1)
    r = tc.post(
        "/sso/authorize/continue",
        json={"ticket": ticket, "csrf": csrf},
        headers={"Origin": ORIGIN, "X-Kiboto-Page": key},
    )
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(r.json()["redirect"]).query))["code"]


def _tokens(tc, client_id, secret, code):
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": CB}
    return tc.post("/sso/token", data=form, headers=_basic(client_id, secret))


# --- apps added by hand -------------------------------------------------------------------------


def test_add_by_hand_shows_the_secret_once_and_keeps_its_hash(caplog):
    caplog.set_level(logging.DEBUG)
    tc = _tc()
    admin = _admin(tc)
    r = _add(tc, admin)
    assert r.status_code == 200, r.text
    body = r.json()
    client, secret = body["client"], body["secret"]
    assert client["client_id"].startswith("kiboto-mealie-") and len(secret) >= 43
    assert client["issuer"] == ISS and client["discovery"] == ISS + "/.well-known/openid-configuration"
    assert "secret_sha256" not in client
    listed = tc.get("/api/sso-provider/clients", headers=admin).json()["clients"]
    assert [c["client_id"] for c in listed] == [client["client_id"]]
    assert secret not in json.dumps(listed) and "secret_sha256" not in json.dumps(listed)
    from backend import config

    on_disk = Path(config.DATA_DIR, "sso", "clients.json").read_text()
    assert secret not in on_disk and hashlib.sha256(secret.encode()).hexdigest() in on_disk
    logged = caplog.text + json.dumps(query_security_audit_logs(limit=50, offset=0))
    assert secret not in logged and "sso.client.added" in logged


@pytest.mark.parametrize(
    "over",
    [
        {"redirect_uris": []},
        {"redirect_uris": ["app.immich:///oauth-callback"]},
        {"redirect_uris": ["https://x.example/*"]},
        {"redirect_uris": ["http://mealie.example/cb"]},
        {"name": "  "},
        {"app": "../x"},
        {"post_logout_uris": ["https://x.example/#a"]},
    ],
)
def test_add_by_hand_refuses_bad_entries(over):
    tc = _tc()
    r = _add(tc, _admin(tc), **over)
    assert r.status_code in (400, 422)
    assert sso_clients.all_clients() == []


def test_add_needs_the_provider_on_and_an_address(monkeypatch):
    tc = _tc()
    admin = _admin(tc)
    op.save(enabled=False)
    assert _add(tc, admin).json()["error"] == "sso_off"
    op.save(enabled=True)
    monkeypatch.setattr(op, "available", lambda: {})
    assert _add(tc, admin).json()["error"] == "no_issuer"


def test_only_administrators_manage_apps():
    tc = _tc()
    client = _add(tc, _admin(tc)).json()["client"]
    _user, _key, adult = _person(_tc())
    assert tc.get("/api/sso-provider/clients", headers=adult).status_code == 403
    assert _add(tc, adult).status_code == 403
    assert tc.post(f"/api/sso-provider/clients/{client['client_id']}/secret", headers=adult).status_code == 403
    assert tc.delete(f"/api/sso-provider/clients/{client['client_id']}", headers=adult).status_code == 403


def test_new_secret_stops_the_old_one_at_once():
    tc = _tc()
    admin = _admin(tc)
    made = _add(tc, admin).json()
    cid, old = made["client"]["client_id"], made["secret"]
    _user, key, _h = _person(tc)
    r = tc.post(f"/api/sso-provider/clients/{cid}/secret", headers=admin)
    assert r.status_code == 200
    new = r.json()["secret"]
    assert new and new != old
    assert _tokens(tc, cid, old, _sign_in(tc, cid, key)).status_code == 401
    assert _tokens(tc, cid, new, _sign_in(tc, cid, key)).status_code == 200
    logged = json.dumps(query_security_audit_logs(limit=50, offset=0))
    assert "sso.client.rekeyed" in logged and new not in logged
    assert tc.post("/api/sso-provider/clients/kiboto-nope-abcdef/secret", headers=admin).status_code == 404
    pub = _add(tc, admin, name="Phone", app="phone", public=True).json()
    assert pub["secret"] == ""
    assert tc.post(f"/api/sso-provider/clients/{pub['client']['client_id']}/secret", headers=admin).status_code == 400


def test_disconnect_ends_every_sign_in_it_was_given():
    tc = _tc()
    admin = _admin(tc)
    made = _add(tc, admin).json()
    cid, secret = made["client"]["client_id"], made["secret"]
    user, key, _h = _person(tc)
    got = _tokens(tc, cid, secret, _sign_in(tc, cid, key)).json()
    assert tc.delete(f"/api/sso-provider/clients/{cid}", headers=admin).json() == {"ok": True}
    assert sso_store.find_refresh(got["refresh_token"]) is None
    assert sso_store.get_access(got["access_token"]) is None
    assert sso_store.apps_of(user["id"]) == []
    q = {"client_id": cid, "redirect_uri": CB, "response_type": "code", "scope": "openid", "state": "s", "nonce": "n"}
    assert tc.get("/sso/authorize", params=q, follow_redirects=False).status_code in (400, 404)  # no issuer left: 404
    assert tc.delete(f"/api/sso-provider/clients/{cid}", headers=admin).status_code == 404
    assert "sso.client.removed" in json.dumps(query_security_audit_logs(limit=50, offset=0))


# --- My account: apps ---------------------------------------------------------------------------


def test_my_apps_and_sign_out_of_one():
    tc = _tc()
    admin = _admin(tc)
    a = _add(tc, admin).json()
    b = _add(tc, admin, name="Gitea", app="gitea").json()
    user, key, me = _person(tc)
    got_a = _tokens(tc, a["client"]["client_id"], a["secret"], _sign_in(tc, a["client"]["client_id"], key)).json()
    got_b = _tokens(tc, b["client"]["client_id"], b["secret"], _sign_in(tc, b["client"]["client_id"], key)).json()
    mine = tc.get("/api/sso-provider/me", headers=me).json()
    assert mine["enabled"] is True
    assert {x["name"] for x in mine["apps"]} == {"Mealie", "Gitea"}
    assert all(x["kept"] for x in mine["apps"])
    # someone else sees only their own
    _other, _k, them = _person(_tc())
    assert tc.get("/api/sso-provider/me", headers=them).json()["apps"] == []
    r = tc.delete(f"/api/sso-provider/me/apps/{a['client']['client_id']}", headers=me)
    assert r.json() == {"ok": True}
    assert sso_store.find_refresh(got_a["refresh_token"]) is None
    assert sso_store.find_refresh(got_b["refresh_token"]) is not None
    kept = {x["name"]: x["kept"] for x in tc.get("/api/sso-provider/me", headers=me).json()["apps"]}
    assert kept == {"Mealie": False, "Gitea": True}
    assert tc.delete("/api/sso-provider/me/apps/kiboto-nope-abcdef", headers=me).status_code == 404
    assert "sso.app.signed_out" in json.dumps(query_security_audit_logs(limit=50, offset=0))
    assert _tc().get("/api/sso-provider/me").status_code == 401


def test_my_apps_while_off():
    tc = _tc()
    _user, _key, me = _person(tc)
    op.save(enabled=False)
    assert tc.get("/api/sso-provider/me", headers=me).json() == {"enabled": False, "apps": [], "email": {}}
    assert tc.post("/api/sso-provider/me/email/send", headers=me).json()["error"] == "sso_off"


# --- My account: confirming the e-mail address --------------------------------------------------


def _code_from(sent) -> str:
    return re.search(r"\b(\d{6})\b", sent[-1][2]).group(1)


def test_confirming_an_address_with_a_code(mail, caplog):
    caplog.set_level(logging.DEBUG)
    tc = _tc()
    admin = _admin(tc)
    made = _add(tc, admin).json()
    cid, secret = made["client"]["client_id"], made["secret"]
    user, key, me = _person(tc, email="Sam@Example.com")
    state = tc.get("/api/sso-provider/me", headers=me).json()["email"]
    assert state == {"address": "sam@example.com", "told": False, "how": "", "pending": False, "can_send": True}
    r = tc.post("/api/sso-provider/me/email/send", headers=me)
    assert r.json() == {"ok": True, "sent": True}
    cfg, title, body = mail[-1]
    assert cfg["email_to"] == "sam@example.com" and cfg["apprise_enabled"] is False
    assert "confirmation code" in title
    code = _code_from(mail)
    assert tc.get("/api/sso-provider/me", headers=me).json()["email"]["pending"] is True
    wrong = "000000" if code != "000000" else "111111"
    r = tc.post("/api/sso-provider/me/email/confirm", json={"code": wrong}, headers=me)
    assert r.status_code == 400 and r.json()["error"] == "code_wrong"
    r = tc.post("/api/sso-provider/me/email/confirm", json={"code": code}, headers=me)
    assert r.status_code == 200 and r.json()["email"]["told"] is True and r.json()["email"]["how"] == "confirmed"
    got = _tokens(tc, cid, secret, _sign_in(tc, cid, key)).json()
    info = tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {got['access_token']}"}).json()
    assert info["email"] == "sam@example.com" and info["email_verified"] is True
    assert tc.post("/api/sso-provider/me/email/send", headers=me).json()["already"] is True
    # the code is single use, and never logged
    assert tc.post("/api/sso-provider/me/email/confirm", json={"code": code}, headers=me).status_code == 400
    logged = caplog.text + json.dumps(query_security_audit_logs(limit=100, offset=0))
    assert code not in re.sub(r"\d{7,}", "", logged)
    # changing the address afterwards: apps are not told the new one
    update_user_profile(user["id"], email="other@example.com")
    assert tc.get("/api/sso-provider/me", headers=me).json()["email"]["told"] is False


def test_a_code_for_an_old_address_does_not_confirm_a_new_one(mail):
    tc = _tc()
    user, _key, me = _person(tc, email="sam@example.com")
    tc.post("/api/sso-provider/me/email/send", headers=me)
    code = _code_from(mail)
    update_user_profile(user["id"], email="admin-of-app@example.com")
    r = tc.post("/api/sso-provider/me/email/confirm", json={"code": code}, headers=me)
    assert r.status_code == 400 and r.json()["error"] == "code_expired"


def test_codes_are_rate_limited_and_tries_counted(mail):
    tc = _tc()
    _user, _key, me = _person(tc, email="sam@example.com")
    sends = [tc.post("/api/sso-provider/me/email/send", headers=me).status_code for _ in range(4)]
    assert sends == [200, 200, 200, 429]
    code = _code_from(mail)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        tc.post("/api/sso-provider/me/email/confirm", json={"code": wrong}, headers=me)
    r = tc.post("/api/sso-provider/me/email/confirm", json={"code": code}, headers=me)
    assert r.status_code == 429 and r.json()["error"] == "code_tries"


def test_no_address_no_mail_and_a_failed_send(monkeypatch, mail):
    tc = _tc()
    _user, _key, me = _person(tc)
    assert tc.get("/api/sso-provider/me", headers=me).json()["email"]["address"] == ""
    assert tc.post("/api/sso-provider/me/email/send", headers=me).json()["error"] == "no_email"
    assert tc.post("/api/sso-provider/me/email/confirm", json={"code": "123456"}, headers=me).status_code == 400
    _u2, _k2, me2 = _person(tc, email="sam@example.com")
    monkeypatch.setattr(notifications, "send_mail", lambda *a: False)
    assert tc.post("/api/sso-provider/me/email/send", headers=me2).json()["error"] == "mail_failed"

    def broken(*a):
        raise OSError("no route")

    monkeypatch.setattr(notifications, "send_mail", broken)
    assert tc.post("/api/sso-provider/me/email/send", headers=me2).status_code == 502
    monkeypatch.setattr(notifications, "load_notification_config", lambda: {})
    assert tc.get("/api/sso-provider/me", headers=me2).json()["email"]["can_send"] is False
    assert tc.post("/api/sso-provider/me/email/send", headers=me2).json()["error"] == "no_mail"


def test_the_mail_is_in_the_persons_language(mail, monkeypatch):
    monkeypatch.setattr(notifications, "person_language", lambda username: "de")
    tc = _tc()
    _user, _key, me = _person(tc, email="sam@example.com")
    tc.post("/api/sso-provider/me/email/send", headers=me)
    assert "Bestätigungscode" in mail[-1][1] and "Mein Konto" in mail[-1][2]
    monkeypatch.setattr(notifications, "person_language", lambda username: "xx")
    rate_limit.reset()
    tc.post("/api/sso-provider/me/email/send", headers=me)
    assert "confirmation code" in mail[-1][1]


def test_send_mail_uses_the_alert_mail_path(monkeypatch):
    seen = []
    monkeypatch.setattr(notifications, "_dispatch_apprise", lambda cfg, title, msg, level: seen.append(level) or True)
    assert notifications.send_mail({"email_to": "sam@example.com"}, "t", "m") is True
    assert seen == ["info"]
