"""Kiboto's own sign-in for apps (OpenID Connect provider, sso-1): off by default; discovery and keys
only on a recorded issuer host; authorize with exact redirects and PKCE; codes made only by the
"Continue as" page's POST with the page key (the cookie from another port gets nothing); token, refresh
rotation, userinfo, revoke, logout; who may sign in; the e-mail rule; nothing secret in the logs; and a
tiny app (relying party) signing someone in end to end, checking the ID token's signature itself."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import secrets
import time
import urllib.parse
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import app_use, sso_clients, sso_keys, sso_store
from backend.services import sso_provider as op
from backend.users_db import create_user, update_user_profile

ISS = "https://nas.local:8082/sso"
ORIGIN = "https://nas.local:8082"
CB = "https://mealie.local:9000/login"
PW = "GoodPass123!"


@pytest.fixture(autouse=True)
def _provider(monkeypatch):
    import backend.api.caldav as caldav

    monkeypatch.setattr(op, "available", lambda: {"local": ISS})
    monkeypatch.setattr(caldav, "from_home_or_tailnet", lambda request: True)
    rate_limit.reset()
    sso_keys.forget()
    op.save(enabled=True, skip_adults=False, issuer="")
    yield
    rate_limit.reset()


@pytest.fixture
def shared(monkeypatch):
    """Every app is shared with everyone (the real ADR 0010 check has a test of its own)."""
    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)


def _tc():
    from backend.main import app

    return TestClient(app, base_url=ORIGIN)


def _app(name="Mealie", app="mealie", uris=(CB,), **kw):
    client, secret = sso_clients.add(name, app, list(uris), ISS, post_logout_uris=[ORIGIN.replace("nas", "mealie") + "/"], **kw)  # fmt: skip
    return client, secret


def _person(tc, role="share_user", email=""):
    name = f"sso{secrets.token_hex(6)}"
    user = create_user(name, f"Person {name}", PW, email=email, role_id=role)
    r = tc.post("/api/auth/login", json={"username": name, "password": PW})
    assert r.status_code == 200, r.text
    return user, r.json()["page_key"]


def _pkce():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _q(client, **over):
    q = {
        "client_id": client["client_id"],
        "redirect_uri": CB,
        "response_type": "code",
        "scope": "openid profile email groups",
        "state": "st-1",
        "nonce": "n-1",
    }
    q.update(over)
    return {k: v for k, v in q.items() if v is not None}


def _authorize(tc, client, **over):
    return tc.get("/sso/authorize", params=_q(client, **over), follow_redirects=False)


def _page_ids(r):
    ticket = re.search(r"data-ticket='([^']+)'", r.text)
    csrf = re.search(r"data-csrf='([^']+)'", r.text)
    assert ticket and csrf, r.text
    return ticket.group(1), csrf.group(1)


def _continue(tc, ticket, csrf, key, origin=ORIGIN, path="/sso/authorize/continue"):
    headers = {"Origin": origin}
    if key is not None:
        headers["X-Kiboto-Page"] = key
    return tc.post(path, json={"ticket": ticket, "csrf": csrf}, headers=headers)


def _query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def _code(tc, client, key, **over):
    r = _authorize(tc, client, **over)
    assert r.status_code == 200, (r.status_code, r.headers.get("location"), r.text[:300])
    ticket, csrf = _page_ids(r)
    r = _continue(tc, ticket, csrf, key)
    assert r.status_code == 200, r.text
    return _query(r.json()["redirect"])


def _basic(client_id, secret):
    return {"Authorization": "Basic " + base64.b64encode(f"{client_id}:{secret}".encode()).decode()}


def _token(tc, form, auth=None):
    return tc.post("/sso/token", data=form, headers=auth or {})


def _exchange(tc, client, secret, code, **extra):
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": CB, **extra}
    return _token(tc, form, _basic(client["client_id"], secret))


def _admin(tc):
    r = tc.post("/api/auth/login", json={"username": "admin", "password": "admin"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


# --- off, hosts, discovery, keys ----------------------------------------------------------------


def test_everything_answers_404_while_off(shared):
    tc = _tc()
    client, _secret = _app()
    op.save(enabled=False)
    for path in ("/sso/.well-known/openid-configuration", "/sso/jwks", "/sso/logout", "/sso/userinfo"):
        assert tc.get(path).status_code == 404
    assert _authorize(tc, client).status_code == 404
    assert tc.post("/sso/token", data={"grant_type": "x"}).status_code == 404
    assert tc.post("/sso/revoke", data={"token": "x"}).status_code == 404
    assert tc.post("/sso/authorize/continue", json={}).status_code == 404


def test_off_by_default_on_a_new_box(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    assert op.settings() == {"enabled": False, "skip_adults": False, "issuer": ""}


def test_discovery_only_for_a_recorded_issuer_host_over_https():
    tc = _tc()
    _app()
    doc = tc.get("/sso/.well-known/openid-configuration").json()
    assert doc["issuer"] == ISS
    assert doc["authorization_endpoint"] == ISS + "/authorize"
    assert doc["response_types_supported"] == ["code"]
    assert doc["code_challenge_methods_supported"] == ["S256"]
    assert doc["authorization_response_iss_parameter_supported"] is True
    assert doc["request_parameter_supported"] is False
    # another Host is never turned into an issuer (R4)
    r = tc.get("/sso/.well-known/openid-configuration", headers={"Host": "evil.example:8082"})
    assert r.status_code == 404
    from backend.main import app

    plain = TestClient(app, base_url="http://nas.local:8082", client=("192.0.2.7", 5000))
    assert plain.get("/sso/.well-known/openid-configuration").status_code == 404


def test_issuer_order_and_the_administrators_choice():
    avail = {"tailnet": "https://n.t.ts.net/sso", "home": "https://h.example:8443/sso", "local": ISS}
    assert op.pick_issuer(avail) == "https://n.t.ts.net/sso"
    assert op.pick_issuer({"home": avail["home"], "local": ISS}) == avail["home"]
    assert op.pick_issuer({"local": ISS}) == ISS
    assert op.pick_issuer(avail, ISS) == ISS
    assert op.pick_issuer(avail, "https://elsewhere.example/sso") == avail["tailnet"]  # not offered: ignored
    assert op.pick_issuer({}) == ""
    assert op.host_of("NAS.local:8082") == "nas.local:8082"
    assert op.host_of("n.t.ts.net:443") == "n.t.ts.net"


def test_available_reads_the_three_kinds(monkeypatch):
    monkeypatch.undo()  # the real available(), with each source faked
    import backend.api.caldav as caldav
    from backend.services import acme_dns, nas_name, remote_access

    monkeypatch.setattr(caldav, "from_home_or_tailnet", lambda request: True)
    monkeypatch.setattr(
        remote_access, "status", lambda: {"https": True, "addresses": {"kiboto": "https://n.t.ts.net/"}}
    )
    monkeypatch.setattr(
        acme_dns, "public_state", lambda: {"enabled": True, "has_cert": True, "ddns_hostname": "h.example"}
    )
    monkeypatch.setattr(nas_name, "answering_names", lambda cfg: ["den"])
    got = op.available()
    assert got["tailnet"] == "https://n.t.ts.net/sso"
    assert got["home"].startswith("https://h.example") and got["home"].endswith("/sso")
    assert got["local"].startswith("https://den.local:")

    def down():
        raise OSError("no tailscale")

    monkeypatch.setattr(remote_access, "status", down)
    monkeypatch.setattr(acme_dns, "public_state", lambda: {"enabled": False})
    assert set(op.available()) == {"local"}


def test_jwks_holds_public_keys_only_and_kid_is_the_thumbprint():
    tc = _tc()
    _app()
    r = tc.get("/sso/jwks")
    assert r.status_code == 200 and "max-age=3600" in r.headers["cache-control"]
    keys = r.json()["keys"]
    assert len(keys) == 1
    k = keys[0]
    assert set(k) == {"kty", "e", "n", "kid", "use", "alg"}
    assert k["kid"] == sso_keys.thumbprint(k)
    from backend import config

    raw = Path(config.DATA_DIR, "sso", "keys.json").read_text()
    assert "PRIVATE KEY" not in raw and "enc2:" in raw  # sealed at rest


def test_planned_rotation_publishes_before_use_and_drops_after(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    day = sso_keys.DAY
    t0 = 1_800_000_000.0
    first = sso_keys.tick(t0)
    assert len(first) == 1
    k1 = first[0]["kid"]
    assert [k["state"] for k in sso_keys.summary(t0 + 82 * day)] == ["signing"]
    # day 83: the next key is published, not used
    at = t0 + 83 * day
    states = sso_keys.summary(at)
    assert [s["state"] for s in states] == ["signing", "next"]
    k2 = states[1]["kid"]
    assert states[1]["use_from"] == pytest.approx(at + 7 * day)
    assert {k["kid"] for k in sso_keys.jwks(at)["keys"]} == {k1, k2}
    tok = sso_keys.sign({"x": 1}, at + day)
    assert json.loads(sso_keys.unb64(tok.split(".")[0]))["kid"] == k1
    # day 90: the next key signs, the old one stays published
    at = t0 + 90 * day
    tok = sso_keys.sign({"x": 1}, at)
    assert json.loads(sso_keys.unb64(tok.split(".")[0]))["kid"] == k2
    assert {k["kid"] for k in sso_keys.jwks(at)["keys"]} == {k1, k2}
    assert sso_keys.verify(tok, at) == {"x": 1}
    # day 97: the old key is gone
    assert {k["kid"] for k in sso_keys.jwks(t0 + 97 * day)["keys"]} == {k2}
    # rotate now: switches at once and drops the others
    k3 = sso_keys.rotate_now(t0 + 98 * day)
    assert [k["kid"] for k in sso_keys.jwks(t0 + 98 * day)["keys"]] == [k3]
    assert sso_keys.verify(tok, t0 + 98 * day) is None  # signed by a key no longer published


def test_keys_are_sealed_again_after_a_secret_key_rotation(tmp_path, monkeypatch):
    from backend import config, secret_box

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    sso_keys.tick()
    before = json.loads((tmp_path / "sso" / "keys.json").read_text())["keys"][0]["private"]
    assert sso_keys.reseal() == 1
    after = json.loads((tmp_path / "sso" / "keys.json").read_text())["keys"][0]["private"]
    assert after != before and secret_box.unseal(after) == secret_box.unseal(before)
    sso_keys.forget()
    assert sso_keys.verify(sso_keys.sign({"a": 1})) == {"a": 1}


def test_verify_refuses_forged_and_odd_tokens():
    sso_keys.tick()
    good = sso_keys.sign({"a": 1})
    head, body, sig = good.split(".")
    other = sso_keys.b64(json.dumps({"a": 2}).encode())
    assert sso_keys.verify(f"{head}.{other}.{sig}") is None
    assert sso_keys.verify("a.b") is None
    assert sso_keys.verify("!!.!!.!!") is None
    none_head = sso_keys.b64(json.dumps({"alg": "none", "kid": "x"}).encode())
    assert sso_keys.verify(f"{none_head}.{body}.") is None


# --- authorize ----------------------------------------------------------------------------------


def test_bad_client_or_redirect_never_redirects(shared):
    tc = _tc()
    client, _ = _app()
    r = tc.get("/sso/authorize", params=_q(client, client_id="kiboto-nope-abcdef"), follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers
    for uri in (
        CB + "/",  # an extra slash
        CB.upper(),  # case
        CB[:-1],  # a prefix
        CB + "?x=1",  # more query
        CB + "#f",  # a fragment
        CB.replace(":9000", ":9001"),  # another port
        "https://evil.example/login",
    ):
        r = _authorize(tc, client, redirect_uri=uri)
        assert r.status_code == 400 and "location" not in r.headers, uri
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


EVIL = "evil.example"
OPEN_REDIRECTS = (
    f"https://{EVIL}/login",  # another host
    f"//{EVIL}/login",  # scheme-relative
    f"/\\{EVIL}/login",  # a backslash browsers read as a slash
    f"\\\\{EVIL}/login",
    f"https:\\\\{EVIL}/login",
    f"https://mealie.local:9000@{EVIL}/login",  # a user part
    f"https://{EVIL}@mealie.local:9000/login",
    f"https://mealie.local:9000%2F@{EVIL}/login",  # encoded
    urllib.parse.quote(CB, safe=""),
    f"https%3A%2F%2F{EVIL}%2Flogin",
    f"{CB}#@{EVIL}",  # a fragment
    f"{CB}\r\nLocation: https://{EVIL}/",  # a header split
    f" {CB}",
    "javascript:alert(1)",
    f"https://{EVIL}/login?{CB}",
)


@pytest.mark.parametrize("uri", OPEN_REDIRECTS)
@pytest.mark.parametrize("over", [{}, {"response_type": "token"}, {"prompt": "none"}, {"scope": "profile"}])
def test_open_redirect_attempts_get_a_page_never_a_redirect(shared, uri, over):
    """Only a redirect address registered for this client, matched exactly, is ever sent to, error
    answers included: anything else gets Kiboto's own page and no Location."""
    tc = _tc()
    client, _ = _app()
    r = _authorize(tc, client, redirect_uri=uri, **over)
    assert r.status_code == 400 and "location" not in r.headers, (uri, over)
    assert EVIL not in r.text and "href" not in r.text


def test_another_apps_address_and_a_repeated_parameter_get_a_page(shared):
    tc = _tc()
    client, _ = _app()
    other_cb = "https://other.local:9000/cb"
    _app("Other", "other", uris=(other_cb,))
    for over in ({}, {"response_type": "token"}):
        r = _authorize(tc, client, redirect_uri=other_cb, **over)
        assert r.status_code == 400 and "location" not in r.headers
    # a repeated redirect_uri: the one checked is the one an error goes to, never the other
    base = [(k, v) for k, v in _q(client, response_type="token").items() if k != "redirect_uri"]
    r = tc.get("/sso/authorize", params=[*base, ("redirect_uri", CB), ("redirect_uri", f"https://{EVIL}/")], follow_redirects=False)  # fmt: skip
    assert r.status_code == 400 and "location" not in r.headers
    r = tc.get("/sso/authorize", params=[*base, ("redirect_uri", f"https://{EVIL}/"), ("redirect_uri", CB)], follow_redirects=False)  # fmt: skip
    assert r.status_code == 303 and r.headers["location"].startswith(CB + "?")
    assert _query(r.headers["location"])["error"] == "unsupported_response_type"


def test_the_error_answer_carries_only_what_check_request_matched(shared):
    client, _ = _app()
    with pytest.raises(op.Refused) as got:
        op.check_request({**_q(client, response_type="token"), "state": "st-9"}, "nas.local:8082")
    assert got.value.to_app and got.value.back == (client, {"redirect_uri": CB, "state": "st-9"})
    with pytest.raises(op.Refused) as got:
        op.check_request(_q(client, redirect_uri=f"https://{EVIL}/"), "nas.local:8082")
    assert not got.value.to_app and got.value.back is None


@pytest.mark.parametrize("ticket", [f"//{EVIL}", f"https://{EVIL}/", f"/\\{EVIL}", "%2F%2Fevil.example", "x" * 500])
def test_a_made_up_ticket_never_redirects(shared, ticket):
    tc = _tc()
    _app()
    r = tc.get("/sso/authorize/resume", params={"ticket": ticket}, follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers and EVIL not in r.text


def test_signing_in_first_stays_on_this_box(shared):
    tc = _tc()
    client, _ = _app()
    r = _authorize(tc, client, state=f"//{EVIL}", nonce=f"https://{EVIL}/")
    loc = r.headers["location"]
    assert r.status_code == 303 and re.fullmatch(r"/\?sso_return=[A-Za-z0-9_-]{20,128}", loc), loc


@pytest.mark.parametrize("back", [f"https://{EVIL}/", f"//{EVIL}/", "https://mealie.local:8082/x", f"https://mealie.local:8082/@{EVIL}"])  # fmt: skip
def test_logout_never_links_to_an_address_not_registered(shared, back):
    tc = _tc()
    client, _ = _app()
    r = tc.get("/sso/logout", params={"client_id": client["client_id"], "post_logout_redirect_uri": back})
    assert r.status_code == 400 and "href=" not in r.text and EVIL not in r.text


def test_oversized_parameters_get_a_page():
    tc = _tc()
    client, _ = _app()
    r = _authorize(tc, client, state="s" * 5000)
    assert r.status_code == 400 and "location" not in r.headers


def test_a_client_is_answered_only_at_its_own_issuer(shared):
    tc = _tc()
    _app()
    other, _ = sso_clients.add("Other", "other", [CB], "https://n.t.ts.net/sso")
    r = _authorize(tc, other)
    assert r.status_code == 404


@pytest.mark.parametrize(
    "over, error",
    [
        ({"scope": "profile email"}, "invalid_scope"),
        ({"response_type": "token"}, "unsupported_response_type"),
        ({"request": "eyJ"}, "request_not_supported"),
        ({"request_uri": "https://x"}, "request_uri_not_supported"),
        ({"state": ""}, "invalid_request"),
        ({"response_type": ""}, "invalid_request"),  # missing: RFC 6749 4.1.2.1
        ({"code_challenge": "a" * 43, "code_challenge_method": "plain"}, "invalid_request"),
        ({"code_challenge": "short", "code_challenge_method": "S256"}, "invalid_request"),
        ({"prompt": "none login"}, "invalid_request"),
        ({"prompt": "bogus"}, "invalid_request"),
        ({"max_age": "-1"}, "invalid_request"),
        ({"response_mode": "fragment"}, "invalid_request"),
    ],
)
def test_wrong_requests_go_back_to_the_app_with_an_error(over, error):
    tc = _tc()
    client, _ = _app()
    r = _authorize(tc, client, **over)
    assert r.status_code == 303
    q = _query(r.headers["location"])
    assert r.headers["location"].startswith(CB + "?")
    assert q["error"] == error and q["iss"] == ISS
    if over.get("state") != "":
        assert q["state"] == "st-1"


def test_public_clients_must_use_pkce(shared):
    tc = _tc()
    client, secret = _app(public=True)
    assert secret == ""
    r = _authorize(tc, client)
    assert _query(r.headers["location"])["error"] == "invalid_request"


def test_without_a_session_the_person_signs_in_first_and_comes_back(shared):
    tc = _tc()
    client, _ = _app()
    r = _authorize(tc, client)
    assert r.status_code == 303
    loc = r.headers["location"]
    assert loc.startswith("/?sso_return=") and "signin=1" not in loc
    ticket = _query(loc)["sso_return"]
    # back from the sign-in screen still without a session: the screen waits for a real sign-in
    r = tc.get("/sso/authorize/resume", params={"ticket": ticket}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("&signin=1")
    _user, key = _person(tc)
    r = tc.get("/sso/authorize/resume", params={"ticket": ticket}, follow_redirects=False)
    assert r.status_code == 200 and "data-csrf" in r.text
    t2, csrf = _page_ids(r)
    assert t2 == ticket
    r = _continue(tc, ticket, csrf, key)
    assert _query(r.json()["redirect"])["code"]
    assert tc.get("/sso/authorize/resume", params={"ticket": "nope"}).status_code == 400


def test_prompt_none_without_a_session_tells_the_app(shared):
    tc = _tc()
    client, _ = _app()
    r = _authorize(tc, client, prompt="none")
    assert _query(r.headers["location"])["error"] == "login_required"


# --- the Continue page: the only place a code is made ------------------------------------------


def test_continue_needs_the_page_key_csrf_and_origin(shared):
    tc = _tc()
    client, _ = _app()
    _user, key = _person(tc)
    r = _authorize(tc, client)
    assert r.status_code == 200
    assert "script-src 'sha256-" in r.headers["content-security-policy"]
    assert "Continue as" in r.text
    ticket, csrf = _page_ids(r)
    assert _continue(tc, ticket, csrf, None).status_code == 403  # the cookie alone (R3)
    assert _continue(tc, ticket, csrf, "0" * 64).status_code == 403  # another key
    assert _continue(tc, ticket, csrf, key, origin="https://nas.local:9000").status_code == 403  # another port
    assert _continue(tc, ticket, "wrong", key).status_code == 400
    r = _continue(tc, ticket, csrf, key)
    assert r.status_code == 200
    q = _query(r.json()["redirect"])
    assert q["state"] == "st-1" and q["iss"] == ISS and len(q["code"]) > 40
    assert _continue(tc, ticket, csrf, key).status_code == 400  # the ticket is used once


def test_a_program_with_the_cookie_cannot_mint_a_code_for_another_app(shared):
    """R3: an app at another port of Kiboto's address gets Kiboto's cookie with each visit. Its server
    asks /sso/authorize for Nextcloud's client, reads the page and posts it back with the cookie and
    a forged Origin: without the page key no code comes, so it has nothing to inject."""
    tc = _tc()
    nextcloud, _ = _app("Nextcloud", "nextcloud")
    _user, _key = _person(tc)
    cookie = tc.cookies.get("kiboto_session")
    from backend.main import app

    thief = TestClient(app, base_url=ORIGIN)
    thief.cookies.set("kiboto_session", cookie)
    r = _authorize(thief, nextcloud)
    ticket, csrf = _page_ids(r)
    r = _continue(thief, ticket, csrf, None)
    assert r.status_code == 403 and "code=" not in r.text
    r = thief.get("/sso/authorize/continue")
    assert r.status_code in (404, 405) and "code=" not in r.text


def test_a_code_made_for_one_app_is_refused_by_another(shared):
    """Code injection across clients: a code made for app A never works at app B's token request."""
    tc = _tc()
    a, a_secret = _app("Alpha", "alpha")
    b, b_secret = _app("Beta", "beta")
    _user, key = _person(tc)
    code = _code(tc, a, key)["code"]
    r = _exchange(tc, b, b_secret, code)
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"
    # the code is used up by that attempt, so the real app can't use it either (it is single use)
    assert _exchange(tc, a, a_secret, code).status_code == 400


def test_switch_ends_the_session_and_comes_back_to_the_sign_in(shared):
    tc = _tc()
    client, _ = _app()
    _user, key = _person(tc)
    ticket, csrf = _page_ids(_authorize(tc, client))
    r = _continue(tc, ticket, csrf, key, path="/sso/authorize/switch")
    assert r.status_code == 200
    body = r.json()
    assert body["redirect"] == f"/?sso_return={ticket}&signin=1" and body["forget"] is True
    assert tc.get("/api/auth/me").status_code == 401
    r = tc.post("/sso/authorize/switch", json={"ticket": "nope", "csrf": ""}, headers={"Origin": ORIGIN})
    assert r.status_code == 401


def test_switch_with_an_unknown_ticket(shared):
    tc = _tc()
    _app()
    _user, key = _person(tc)
    r = _continue(tc, "nope", "x", key, path="/sso/authorize/switch")
    assert r.status_code == 400


# --- who may sign in ----------------------------------------------------------------------------


def test_only_people_the_app_is_shared_with(monkeypatch):
    from backend.services import app_access_store

    tc = _tc()
    client, _ = _app()
    user, key = _person(tc)
    r = _authorize(tc, client)
    assert r.status_code == 403 and "share" in r.text  # new apps are for administrators only
    back = re.search(r"href='([^']+)'", r.text).group(1)
    assert _query(back.replace("&amp;", "&"))["error"] == "access_denied"
    app_access_store.share("mealie", {"mode": "some", "people": [user["id"]]}, {}, False, None)
    assert _authorize(tc, client).status_code == 200


@pytest.mark.parametrize("why", ["hours", "disabled", "password", "two_step", "helper"])
def test_refusals_by_account(shared, monkeypatch, why):
    from backend import mfa_policy, signin_hours

    tc = _tc()
    client, _ = _app()
    user, _key = _person(tc)
    ticket, csrf = _page_ids(_authorize(tc, client))
    if why == "hours":
        monkeypatch.setattr(signin_hours, "account_allowed", lambda u: False)
    elif why == "disabled":
        monkeypatch.setattr(op, "_user", lambda uid: {**user, "status": "disabled"})
    elif why == "password":
        from backend import config

        monkeypatch.setattr(config, "ENFORCE_PASSWORD_CHANGE", True)
        monkeypatch.setattr(op, "_user", lambda uid: {**user, "must_change_password": 1, "status": "active"})
    elif why == "two_step":
        monkeypatch.setattr(mfa_policy, "account_needs_setup", lambda u: True)
    else:
        monkeypatch.setattr(op, "_user", lambda uid: {**user, "role_id": "helper", "status": "active"})
    assert op.refusal(op._user(user["id"]), client) == why
    r = _authorize(tc, client)
    assert r.status_code == 403
    assert _query(_authorize(tc, client, prompt="none").headers["location"])["error"] == "access_denied"


def test_a_refusal_after_the_page_still_gives_no_code(shared, monkeypatch):
    from backend import signin_hours

    tc = _tc()
    client, _ = _app()
    _user, key = _person(tc)
    ticket, csrf = _page_ids(_authorize(tc, client))
    monkeypatch.setattr(signin_hours, "account_allowed", lambda u: False)
    r = _continue(tc, ticket, csrf, key)
    assert r.status_code == 200 and _query(r.json()["redirect"])["error"] == "access_denied"


def test_a_locked_desktop_signs_nobody_in(shared, monkeypatch):
    import backend.api.sso_provider as api

    tc = _tc()
    client, _ = _app()
    _person(tc)
    real = api.get_current_session
    monkeypatch.setattr(api, "get_current_session", lambda t: {**real(t), "locked": True})
    assert _authorize(tc, client).status_code == 403
    assert _query(_authorize(tc, client, prompt="none").headers["location"])["error"] == "login_required"


def test_prompt_none_and_the_household_switch(shared):
    tc = _tc()
    client, _ = _app()
    _user, key = _person(tc)
    r = _authorize(tc, client, prompt="none")
    assert _query(r.headers["location"])["error"] == "interaction_required"
    op.save(skip_adults=True)
    r = _authorize(tc, client, prompt="none")
    assert r.status_code == 200 and "data-auto='/sso/authorize/continue'" in r.text  # still the page's POST
    ticket, csrf = _page_ids(r)
    assert _continue(tc, ticket, csrf, None).status_code == 403
    assert _continue(tc, ticket, csrf, key).status_code == 200


def test_kids_always_see_the_page(shared):
    tc = _tc()
    client, _ = _app()
    _person(tc, role="kid")
    op.save(skip_adults=True)
    r = _authorize(tc, client)
    assert r.status_code == 200 and "data-auto='" not in r.text
    assert _query(_authorize(tc, client, prompt="none").headers["location"])["error"] == "interaction_required"


def test_prompt_login_and_max_age_ask_for_a_fresh_sign_in(shared, monkeypatch):
    import backend.api.sso_provider as api

    tc = _tc()
    client, _ = _app()
    _user, key = _person(tc)
    r = _authorize(tc, client, prompt="login")
    assert r.status_code == 200 and "data-post='/sso/authorize/switch'" in r.text and "Continue as" not in r.text
    ticket, csrf = _page_ids(r)
    assert _continue(tc, ticket, csrf, key).status_code == 403  # no code from this page
    real = api.get_current_session  # a session signed in a minute ago
    monkeypatch.setattr(api, "get_current_session", lambda t: {**real(t), "created_at": real(t)["created_at"] - 60})
    r = _authorize(tc, client, max_age="0")
    assert "Continue as" not in r.text
    assert "Continue as" not in _authorize(tc, client, max_age="30").text
    assert "Continue as" in _authorize(tc, client, max_age="3600").text
    r = _authorize(tc, client, prompt="none", max_age="0")
    assert _query(r.headers["location"])["error"] == "login_required"


# --- token --------------------------------------------------------------------------------------


def test_code_exchange_basic_and_post_auth(shared):
    tc = _tc()
    client, secret = _app()
    _user, key = _person(tc)
    r = _exchange(tc, client, secret, _code(tc, client, key)["code"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "Bearer" and body["expires_in"] == 900 and "refresh_token" not in body
    assert r.headers["cache-control"] == "no-store"
    form = {
        "grant_type": "authorization_code",
        "code": _code(tc, client, key)["code"],
        "redirect_uri": CB,
        "client_id": client["client_id"],
        "client_secret": secret,
    }
    assert _token(tc, form).status_code == 200


@pytest.mark.parametrize("how", ["wrong", "missing", "unknown", "both", "bad_basic", "no_colon", "other_id"])
def test_client_authentication_failures(shared, how):
    tc = _tc()
    client, secret = _app()
    form = {"grant_type": "authorization_code", "code": "x", "redirect_uri": CB}
    if how == "wrong":
        r = _token(tc, form, _basic(client["client_id"], "nope"))
    elif how == "missing":
        r = _token(tc, {**form, "client_id": client["client_id"]})
    elif how == "unknown":
        r = _token(tc, form, _basic("kiboto-x-abcdef", secret))
    elif how == "both":
        r = _token(tc, {**form, "client_secret": secret}, _basic(client["client_id"], secret))
    elif how == "bad_basic":
        r = _token(tc, form, {"Authorization": "Basic !!!"})
    elif how == "no_colon":
        r = _token(tc, form, {"Authorization": "Basic " + base64.b64encode(b"nocolon").decode()})
    else:
        r = _token(tc, {**form, "client_id": "kiboto-other-abcdef"}, _basic(client["client_id"], secret))
    assert r.status_code in (400, 401)
    assert r.json()["error"] in ("invalid_client", "invalid_request")


def test_form_rules_at_the_token_address(shared):
    tc = _tc()
    client, secret = _app()
    auth = _basic(client["client_id"], secret)
    r = tc.post("/sso/token", content=b'{"grant_type":"x"}', headers={**auth, "Content-Type": "application/json"})
    assert r.json()["error"] == "invalid_request"
    r = tc.post(
        "/sso/token",
        content=b"grant_type=a&grant_type=b",
        headers={**auth, "Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.json()["error"] == "invalid_request"
    r = _token(tc, {"grant_type": "password"}, auth)
    assert r.json()["error"] == "unsupported_grant_type"
    r = tc.post("/sso/token", content=b"a=" + b"x" * 20000, headers={**auth, "Content-Type": "application/x-www-form-urlencoded"})  # fmt: skip
    assert r.status_code == 400


def test_pkce_is_checked_whenever_a_challenge_was_sent(shared):
    tc = _tc()
    client, secret = _app()
    _user, key = _person(tc)
    verifier, challenge = _pkce()
    for bad in ("", "x" * 50, secrets.token_urlsafe(48)):
        code = _code(tc, client, key, code_challenge=challenge, code_challenge_method="S256")["code"]
        r = _exchange(tc, client, secret, code, **({"code_verifier": bad} if bad else {}))
        assert r.json()["error"] == "invalid_grant", bad
    code = _code(tc, client, key, code_challenge=challenge, code_challenge_method="S256")["code"]
    assert _exchange(tc, client, secret, code, code_verifier=verifier).status_code == 200
    # a verifier without a challenge is refused too
    code = _code(tc, client, key)["code"]
    assert _exchange(tc, client, secret, code, code_verifier=verifier).status_code == 400


def test_public_client_flow_with_pkce(shared):
    tc = _tc()
    client, _ = _app(public=True)
    _user, key = _person(tc)
    verifier, challenge = _pkce()
    code = _code(tc, client, key, code_challenge=challenge, code_challenge_method="S256")["code"]
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": CB, "client_id": client["client_id"]}
    assert _token(tc, {**form, "client_secret": "guess"}).status_code == 401  # a public client has no secret
    assert _token(tc, {**form, "code_verifier": verifier}).status_code == 200


def test_code_reuse_is_refused_and_revokes_what_it_gave(shared):
    tc = _tc()
    client, secret = _app(refresh=True)
    _user, key = _person(tc)
    code = _code(tc, client, key)["code"]
    first = _exchange(tc, client, secret, code).json()
    assert tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {first['access_token']}"}).status_code == 200
    again = _exchange(tc, client, secret, code)
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    assert tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {first['access_token']}"}).status_code == 401
    r = _token(tc, {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]}, _basic(client["client_id"], secret))  # fmt: skip
    assert r.status_code == 400


def test_expired_code_and_redirect_mismatch(shared):
    tc = _tc()
    client, secret = _app(uris=(CB, CB + "2"))
    _user, key = _person(tc)
    code = _code(tc, client, key)["code"]
    assert _exchange(tc, client, secret, code, redirect_uri=CB + "2").json()["error"] == "invalid_grant"
    code = _code(tc, client, key)["code"]
    state, _row = sso_store.take_code(code, time.time() + 61)
    assert state == "expired"
    assert _exchange(tc, client, secret, "not-a-code").json()["error"] == "invalid_grant"


def test_refresh_rotates_and_reuse_ends_the_chain(shared):
    tc = _tc()
    client, secret = _app()
    _user, key = _person(tc)
    code = _code(tc, client, key, scope="openid offline_access")["code"]
    first = _exchange(tc, client, secret, code).json()
    auth = _basic(client["client_id"], secret)
    second = _token(tc, {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]}, auth).json()
    assert second["refresh_token"] != first["refresh_token"] and second["access_token"]
    # narrowing the scope is fine; widening is not
    r = _token(tc, {"grant_type": "refresh_token", "refresh_token": second["refresh_token"], "scope": "openid profile"}, auth)  # fmt: skip
    assert r.json()["error"] == "invalid_scope"
    # the old token again: refused, and the whole chain ends (the newest token too)
    assert _token(tc, {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]}, auth).status_code == 400
    r = _token(tc, {"grant_type": "refresh_token", "refresh_token": second["refresh_token"]}, auth)
    assert r.status_code == 400
    assert tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {second['access_token']}"}).status_code == 401


def test_refresh_of_another_app_and_of_a_turned_off_person(shared):
    tc = _tc()
    a, a_secret = _app("Alpha", "alpha", refresh=True)
    b, b_secret = _app("Beta", "beta", refresh=True)
    user, key = _person(tc)
    first = _exchange(tc, a, a_secret, _code(tc, a, key)["code"]).json()
    r = _token(tc, {"grant_type": "refresh_token", "refresh_token": first["refresh_token"]}, _basic(b["client_id"], b_secret))  # fmt: skip
    assert r.status_code == 400
    second = _exchange(tc, a, a_secret, _code(tc, a, key)["code"]).json()
    update_user_profile(user["id"], status="disabled")
    r = _token(tc, {"grant_type": "refresh_token", "refresh_token": second["refresh_token"]}, _basic(a["client_id"], a_secret))  # fmt: skip
    assert r.status_code == 400


def test_sign_out_everywhere_and_turning_off_end_app_tokens(shared):
    from backend.users_db import revoke_all_sessions_for_user

    tc = _tc()
    client, secret = _app(refresh=True)
    user, key = _person(tc)
    got = _exchange(tc, client, secret, _code(tc, client, key)["code"]).json()
    revoke_all_sessions_for_user(user["id"])
    assert sso_store.find_refresh(got["refresh_token"]) is None
    assert sso_store.get_access(got["access_token"]) is None
    op.person_turned_off(user["id"], "active")  # nothing for an active person
    op.person_turned_off(user["id"], "disabled")


def test_turning_a_person_off_through_the_users_api(shared):
    tc = _tc()
    client, secret = _app(refresh=True)
    user, key = _person(tc)
    got = _exchange(tc, client, secret, _code(tc, client, key)["code"]).json()
    admin = _admin(_tc())
    r = _tc().put(f"/api/users/{user['id']}", json={"status": "disabled"}, headers=admin)
    assert r.status_code == 200, r.text
    assert sso_store.find_refresh(got["refresh_token"]) is None


def test_the_token_address_is_rate_limited(shared, monkeypatch):
    import backend.api.sso_provider as api

    monkeypatch.setattr(api, "TOKEN_PER_IP", 3)
    tc = _tc()
    client, secret = _app()
    auth = _basic(client["client_id"], secret)
    codes = [_token(tc, {"grant_type": "authorization_code", "code": "x", "redirect_uri": CB}, auth).status_code for _ in range(5)]  # fmt: skip
    assert codes[-1] == 429


# --- claims, userinfo, e-mail ------------------------------------------------------------------


@pytest.mark.parametrize(
    "role, cls",
    [
        ("superadmin", "admin"),
        ("share_user", "adult"),
        ("storage_admin", "adult"),
        ("auditor", "adult"),
        ("kid", "kid"),
        ("guest", "guest"),
    ],  # fmt: skip
)
def test_role_classes_and_only_admins_are_app_admins(shared, role, cls):
    tc = _tc()
    client, secret = _app()
    _user, key = _person(tc, role=role)
    got = _exchange(tc, client, secret, _code(tc, client, key)["code"]).json()
    info = tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {got['access_token']}"}).json()
    assert info["kiboto_role"] == cls
    assert info["groups"] == [op.GROUPS[cls]]
    assert ("kiboto-admins" in info["groups"]) == (role == "superadmin")
    assert op.role_class("helper") == "" and op.role_class("custom_role") == "adult"


def test_userinfo_by_scope_get_and_post(shared):
    tc = _tc()
    client, secret = _app()
    user, key = _person(tc)
    got = _exchange(tc, client, secret, _code(tc, client, key, scope="openid")["code"]).json()
    r = tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {got['access_token']}"})
    assert r.json() == {"sub": user["id"]}
    r = tc.post("/sso/userinfo", data={"access_token": got["access_token"]})
    assert r.json() == {"sub": user["id"]}
    assert tc.get("/sso/userinfo").status_code == 401
    assert tc.post("/sso/userinfo", content=b"x", headers={"Content-Type": "text/plain"}).status_code == 401
    assert (
        "invalid_token" in tc.get("/sso/userinfo", headers={"Authorization": "Bearer nope"}).headers["www-authenticate"]
    )


def test_email_rule(shared):
    tc = _tc()
    client, secret = _app()
    user, key = _person(tc, email="sam@example.com")

    def told():
        got = _exchange(tc, client, secret, _code(tc, client, key)["code"]).json()
        return tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {got['access_token']}"}).json()

    assert "email" not in told()  # typed by the person (or before this version): not told
    op.admin_entered_email(user["id"], "sam@example.com")
    info = told()
    assert info["email"] == "sam@example.com" and info["email_verified"] is True
    update_user_profile(user["id"], email="admin-of-gitea@example.com")  # the person changes it themselves
    assert "email" not in told()
    sso_store.put_email_code(user["id"], "admin-of-gitea@example.com", "123456", 600)
    assert sso_store.try_email_code(user["id"], "admin-of-gitea@example.com", "000000", 5) == "wrong"
    assert sso_store.try_email_code(user["id"], "admin-of-gitea@example.com", "123456", 5) == "ok"
    assert told()["email_verified"] is True
    op.admin_entered_email(user["id"], "")  # nothing typed: nothing noted


def test_placeholder_email_for_an_app_that_needs_one(shared):
    tc = _tc()
    client, secret = _app(placeholder_email=True)
    user, key = _person(tc, email="self@example.com")
    got = _exchange(tc, client, secret, _code(tc, client, key)["code"]).json()
    info = tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {got['access_token']}"}).json()
    assert info["email"].startswith(user["id"] + "@users.") and info["email"].endswith(".home.arpa")
    assert info["email_verified"] is False


def test_admin_entered_email_through_the_users_api(shared):
    tc = _tc()
    admin = _admin(tc)
    user, _key = _person(_tc())
    r = tc.put(f"/api/users/{user['id']}", json={"email": "Den@Example.com"}, headers=admin)
    assert r.status_code == 200, r.text
    assert sso_store.email_record(user["id"])["how"] == "admin"
    r = tc.post(
        "/api/users",
        json={
            "username": "ssonew1",
            "password": PW,
            "display_name": "New",
            "email": "new1@example.com",
            "role_id": "share_user",
        },  # fmt: skip
        headers=admin,
    )
    assert r.status_code == 200, r.text
    assert sso_store.email_record(r.json()["user"]["id"])["email"] == "new1@example.com"


def test_continue_page_names_what_the_app_is_told(shared):
    tc = _tc()
    client, _ = _app()
    user, _key = _person(tc, email="told@example.com")
    op.admin_entered_email(user["id"], "told@example.com")
    r = _authorize(tc, client)
    assert "told@example.com" in r.text and "an adult" in r.text
    r = tc.get("/sso/authorize", params=_q(client), headers={"Accept-Language": "de-DE,de;q=0.9"})
    assert "Als " in r.text and "fortfahren" in r.text and "lang='de'" in r.text


# --- revoke and logout --------------------------------------------------------------------------


def test_revoke_refresh_and_access_tokens(shared):
    tc = _tc()
    a, a_secret = _app("Alpha", "alpha", refresh=True)
    b, b_secret = _app("Beta", "beta")
    _user, key = _person(tc)
    got = _exchange(tc, a, a_secret, _code(tc, a, key)["code"]).json()
    # another app can't revoke it
    r = tc.post("/sso/revoke", data={"token": got["refresh_token"]}, headers=_basic(b["client_id"], b_secret))
    assert r.status_code == 200 and sso_store.find_refresh(got["refresh_token"]) is not None
    r = tc.post("/sso/revoke", data={"token": got["access_token"]}, headers=_basic(b["client_id"], b_secret))
    assert sso_store.get_access(got["access_token"]) is not None
    r = tc.post("/sso/revoke", data={"token": got["access_token"]}, headers=_basic(a["client_id"], a_secret))
    assert r.status_code == 200 and sso_store.get_access(got["access_token"]) is None
    r = tc.post("/sso/revoke", data={"token": got["refresh_token"]}, headers=_basic(a["client_id"], a_secret))
    assert sso_store.find_refresh(got["refresh_token"]) is None
    assert (
        tc.post("/sso/revoke", data={"token": "unknown"}, headers=_basic(a["client_id"], a_secret)).status_code == 200
    )
    assert tc.post("/sso/revoke", data={}, headers=_basic(a["client_id"], a_secret)).status_code == 400
    assert tc.post("/sso/revoke", data={"token": "x"}, headers=_basic(a["client_id"], "bad")).status_code == 401


def test_logout_needs_an_exact_registered_address_and_a_hint_of_ours(shared):
    tc = _tc()
    client, secret = _app()
    _user, key = _person(tc)
    got = _exchange(tc, client, secret, _code(tc, client, key)["code"]).json()
    back = client["post_logout_uris"][0]
    r = tc.get(
        "/sso/logout", params={"id_token_hint": got["id_token"], "post_logout_redirect_uri": back, "state": "s9"}
    )
    assert r.status_code == 200 and "Signed out of Mealie" in r.text
    assert f"href='{back}?state=s9'" in r.text
    assert "data-post='/sso/logout/kiboto'" in r.text
    r = tc.get("/sso/logout", params={"client_id": client["client_id"], "post_logout_redirect_uri": back + "x"})
    assert r.status_code == 400 and "href=" not in r.text
    r = tc.get("/sso/logout", params={"post_logout_redirect_uri": back})  # no client named
    assert r.status_code == 400
    r = tc.get("/sso/logout", params={"id_token_hint": "a.b.c"})
    assert r.status_code == 400
    r = tc.get("/sso/logout", params={"client_id": "kiboto-nope-abcdef"})
    assert r.status_code == 400
    other, _ = _app("Other", "other")
    r = tc.get("/sso/logout", params={"id_token_hint": got["id_token"], "client_id": other["client_id"]})
    assert r.status_code == 400
    assert tc.get("/sso/logout").status_code == 200  # nothing named: a plain page


def test_sign_out_of_kiboto_from_the_logout_page_needs_the_page_key(shared):
    tc = _tc()
    _app()
    _user, key = _person(tc)
    r = tc.post("/sso/logout/kiboto", json={}, headers={"Origin": ORIGIN})
    assert r.status_code == 403
    r = tc.post("/sso/logout/kiboto", json={}, headers={"Origin": ORIGIN, "X-Kiboto-Page": key})
    assert r.json() == {"done": True, "forget": True}
    assert tc.get("/api/auth/me").status_code == 401


# --- nothing secret in the logs -----------------------------------------------------------------


def test_codes_tokens_and_secrets_are_never_logged(shared, caplog):
    from backend.users_db import query_security_audit_logs

    caplog.set_level(logging.DEBUG)
    tc = _tc()
    client, secret = _app(refresh=True)
    _user, key = _person(tc)
    code = _code(tc, client, key)["code"]
    got = _exchange(tc, client, secret, code).json()
    nxt = _token(tc, {"grant_type": "refresh_token", "refresh_token": got["refresh_token"]}, _basic(client["client_id"], secret)).json()  # fmt: skip
    _token(tc, {"grant_type": "refresh_token", "refresh_token": got["refresh_token"]}, _basic(client["client_id"], secret))  # fmt: skip
    _exchange(tc, client, secret, code)  # a replay is logged, without the code
    ticket, csrf = _page_ids(_authorize(tc, client))
    _continue(tc, ticket, csrf, None)
    secrets_seen = [secret, code, got["access_token"], got["refresh_token"], got["id_token"], nxt["access_token"], ticket, csrf, key]  # fmt: skip
    logged = caplog.text + json.dumps(query_security_audit_logs(limit=200, offset=0))
    for s in secrets_seen:
        assert s not in logged
    assert "sso.code.replayed" in logged and "sso.refresh.reused" in logged and "sso.signin.first" in logged


# --- settings (administrators) ------------------------------------------------------------------


def test_settings_api(shared):
    tc = _tc()
    admin = _admin(tc)
    op.save(enabled=False)
    r = tc.get("/api/sso-provider", headers=admin)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False and body["issuer_now"] == ISS and body["keys"] == []
    assert tc.post("/api/sso-provider/keys/rotate", headers=admin).status_code == 409
    r = tc.put("/api/sso-provider", json={"enabled": True, "skip_adults": True}, headers=admin)
    assert r.json()["enabled"] is True and r.json()["skip_adults"] is True and len(r.json()["keys"]) == 1
    assert tc.put("/api/sso-provider", json={"issuer": "https://evil.example/sso"}, headers=admin).status_code == 400
    assert tc.put("/api/sso-provider", json={"issuer": ISS}, headers=admin).json()["issuer"] == ISS
    old = r.json()["keys"][0]["kid"]
    r = tc.post("/api/sso-provider/keys/rotate", headers=admin)
    assert r.status_code == 200 and [k["kid"] for k in r.json()["keys"]] != [old]
    _user, _key = _person(tc)
    from backend.main import app

    adult = TestClient(app, base_url=ORIGIN)
    name = f"ssoad{secrets.token_hex(2)}"
    create_user(name, name, PW)
    tok = adult.post("/api/auth/login", json={"username": name, "password": PW}).json()["token"]
    assert adult.get("/api/sso-provider", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
    assert adult.put("/api/sso-provider", json={"enabled": False}, headers={"Authorization": f"Bearer {tok}"}).status_code == 403  # fmt: skip


# --- a tiny app, end to end ---------------------------------------------------------------------


def _verify_id_token(tc, token: str) -> dict:
    """What a relying party does: fetch the JWKS, pick the key by kid, check RS256 itself."""
    head_b64, body_b64, sig_b64 = token.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    header = json.loads(base64.urlsafe_b64decode(pad(head_b64)))
    assert header["alg"] == "RS256"
    jwk = next(k for k in tc.get("/sso/jwks").json()["keys"] if k["kid"] == header["kid"])
    n = int.from_bytes(base64.urlsafe_b64decode(pad(jwk["n"])), "big")
    e = int.from_bytes(base64.urlsafe_b64decode(pad(jwk["e"])), "big")
    rsa.RSAPublicNumbers(e, n).public_key().verify(
        base64.urlsafe_b64decode(pad(sig_b64)), f"{head_b64}.{body_b64}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    return json.loads(base64.urlsafe_b64decode(pad(body_b64)))


def test_a_tiny_app_signs_someone_in_end_to_end(shared):
    tc = _tc()
    client, secret = _app(refresh=True)
    user, key = _person(tc, role="superadmin")
    # the app reads discovery, then sends the browser to authorize with PKCE, state and nonce
    doc = tc.get("/sso/.well-known/openid-configuration").json()
    verifier, challenge = _pkce()
    state, nonce = secrets.token_urlsafe(12), secrets.token_urlsafe(12)
    r = tc.get(
        urllib.parse.urlsplit(doc["authorization_endpoint"]).path,
        params=_q(client, state=state, nonce=nonce, code_challenge=challenge, code_challenge_method="S256"),
        follow_redirects=False,
    )
    ticket, csrf = _page_ids(r)
    back = _query(_continue(tc, ticket, csrf, key).json()["redirect"])
    assert back["state"] == state and back["iss"] == doc["issuer"]
    # the app's server swaps the code
    r = tc.post(
        urllib.parse.urlsplit(doc["token_endpoint"]).path,
        data={"grant_type": "authorization_code", "code": back["code"], "redirect_uri": CB, "code_verifier": verifier},
        headers=_basic(client["client_id"], secret),
    )
    tokens = r.json()
    claims = _verify_id_token(tc, tokens["id_token"])
    now = time.time()
    assert claims["iss"] == ISS and claims["aud"] == client["client_id"] and claims["azp"] == client["client_id"]
    assert claims["nonce"] == nonce and claims["sub"] == user["id"]
    assert claims["iat"] <= now + 1 < claims["exp"] <= now + 301
    assert claims["groups"] == ["kiboto-admins"] and claims["preferred_username"] == user["username"]
    assert claims["acr"] in ("kiboto:1fa", "kiboto:2fa") and "pwd" in claims["amr"]
    info = tc.get(urllib.parse.urlsplit(doc["userinfo_endpoint"]).path, headers={"Authorization": f"Bearer {tokens['access_token']}"}).json()  # fmt: skip
    assert info["sub"] == claims["sub"]
    # later: a refresh gives a new ID token (no nonce) for the same person
    new = _token(tc, {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}, _basic(client["client_id"], secret)).json()  # fmt: skip
    again = _verify_id_token(tc, new["id_token"])
    assert again["sub"] == user["id"] and "nonce" not in again
    # the person signs out in the app, which sends them to the end-session address
    r = tc.get(
        urllib.parse.urlsplit(doc["end_session_endpoint"]).path,
        params={"id_token_hint": new["id_token"], "post_logout_redirect_uri": client["post_logout_uris"][0]},
    )
    assert r.status_code == 200
    assert sso_store.apps_of(user["id"])[0]["client_id"] == client["client_id"]


def test_the_store_caps_codes_per_person(shared, monkeypatch):
    monkeypatch.setattr(sso_store, "MAX_CODES_PER_PERSON", 2)
    tc = _tc()
    client, _ = _app()
    _user, key = _person(tc)
    _code(tc, client, key)
    _code(tc, client, key)
    ticket, csrf = _page_ids(_authorize(tc, client))
    assert _continue(tc, ticket, csrf, key).status_code == 429


def test_refresh_chains_per_app_are_capped(shared, monkeypatch):
    monkeypatch.setattr(sso_store, "MAX_CHAINS_PER_APP", 2)
    user = create_user(f"ssocap{secrets.token_hex(2)}", "Cap", PW)
    tokens = [sso_store.put_refresh("kiboto-a-abcdef", user["id"], "openid", 1.0, "pwd", now=1000.0 + i)[0] for i in range(3)]  # fmt: skip
    assert sso_store.find_refresh(tokens[0]) is None
    assert sso_store.find_refresh(tokens[2]) is not None


@pytest.mark.parametrize(
    "uri, ok",
    [
        ("https://mealie.example/login", True),
        ("http://8.8.8.8:9000/cb", False),  # a public address
        ("http://10.0.0.5:9000/cb", True),
        ("http://den.local:9000/cb", True),
        ("http://100.100.1.2/cb", True),
        ("http://localhost:3000/cb", True),
        ("http://[::1]:3000/cb", True),
        ("http://mealie.example/cb", False),
        ("https://x.example/*", False),
        ("https://x.example/a b", False),
        ("https://x.example/cb#frag", False),
        ("https://user:pw@x.example/cb", False),
        ("app.immich:///oauth-callback", False),
        ("javascript:alert(1)", False),
        ("", False),
        ("https://x.example/" + "a" * 3000, False),
        ("https://[bad/cb", False),
    ],
)
def test_addresses_an_administrator_may_add(uri, ok):
    if ok:
        assert sso_clients.check_uri(uri) == uri
    else:
        with pytest.raises(sso_clients.ClientError):
            sso_clients.check_uri(uri)


def test_address_lists_and_client_ids():
    assert sso_clients.check_uris(["https://a.example/cb", "https://a.example/cb"], True) == ["https://a.example/cb"]
    with pytest.raises(sso_clients.ClientError):
        sso_clients.check_uris([], True)
    assert sso_clients.check_uris("not a list", False) == []
    with pytest.raises(sso_clients.ClientError):
        sso_clients.check_uris([f"https://a.example/{i}" for i in range(sso_clients.MAX_URIS + 1)], False)
    assert sso_clients.get("../../etc") is None and sso_clients.get("") is None
    client, secret = _app()
    assert sso_clients.secret_ok(client, secret) and not sso_clients.secret_ok(client, "")
    assert "secret_sha256" in client and secret not in json.dumps(client)


def test_unconfirmed_cross_box_session_is_refused_in_authorize_and_continue(shared):
    from backend import box_session, users_db

    tc = _tc()
    client, _ = _app()
    user, key = _person(tc)
    # Mark this session as opened from another box and not yet locally confirmed
    sess_cookie = tc.cookies.get("kiboto_session") or ""
    assert sess_cookie
    token_hash = hashlib.sha256(sess_cookie.encode("utf-8")).hexdigest()
    with users_db.users_db_session(None) as conn:
        conn.execute("UPDATE sessions SET from_box = 'box-a' WHERE session_id_hash = ?", (token_hash,))
    with users_db._SESSION_CACHE_LOCK:
        users_db._SESSION_CACHE.clear()

    # 1. /sso/authorize must NOT render Continue-as; redirects to local sign-in with signin=1
    r = tc.get("/sso/authorize", params=_q(client), follow_redirects=False)
    assert r.status_code == 303
    loc = r.headers["location"]
    assert "sso_return=" in loc and "signin=1" in loc

    # 2. prompt=none must return login_required
    r_none = tc.get("/sso/authorize", params=_q(client, prompt="none"), follow_redirects=False)
    assert r_none.status_code == 303 and "error=login_required" in r_none.headers["location"]

    # 3. Direct POST /sso/authorize/continue must return 403 box_session_confirm
    ticket, _ = sso_store.put_request(client["client_id"], _q(client))
    csrf = sso_store.new_csrf(ticket, str(user["id"]))
    r_cont = tc.post(
        "/sso/authorize/continue",
        json={"ticket": ticket, "csrf": csrf},
        headers={"Origin": ORIGIN, "X-Kiboto-Page": key},
    )
    assert r_cont.status_code == 403 and r_cont.json()["error"] == box_session.CONFIRM
