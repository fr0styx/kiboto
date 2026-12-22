"""Kiboto's sign-in for apps against what the OpenID Foundation's conformance suite checks in its Basic
and Config OP plans (sso-5): discovery and keys as OpenID Discovery 1.0 asks; the code flow without a
nonce; the authorization request sent as a form POST; a missing response_type; prompt=consent shows
the page even with the household switch on; a registered redirect address with its own query; userinfo
by header, GET and form; client_secret_post; code reuse; a refresh keeps iss, sub, aud and auth_time.
docs/SSO.md has the recipe for running the suite itself on a test machine."""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
import urllib.parse

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from backend import rate_limit
from backend.services import app_use, sso_clients, sso_keys
from backend.services import sso_provider as op
from backend.users_db import create_user

ISS = "https://nas.local:8082/sso"
ORIGIN = "https://nas.local:8082"
CB = "https://localhost.emobix.co.uk:8443/test/a/kiboto/callback"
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


def _tc():
    from backend.main import app

    return TestClient(app, base_url=ORIGIN)


def _suite_client(uris=(CB,), **kw):
    return sso_clients.add("Conformance", "conformance", list(uris), ISS, **kw)


def _person(tc):
    name = f"oc{secrets.token_hex(3)}"
    user = create_user(name, f"Person {name}", PW, email="", role_id="share_user")
    r = tc.post("/api/auth/login", json={"username": name, "password": PW})
    return user, r.json()["page_key"]


def _q(client, redirect=CB, **over):
    q = {"client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": "openid", "state": "st"}  # fmt: skip
    q.update(over)
    return {k: v for k, v in q.items() if v is not None}


def _page_ids(r):
    ticket = re.search(r"data-ticket='([^']+)'", r.text)
    csrf = re.search(r"data-csrf='([^']+)'", r.text)
    assert ticket and csrf, (r.status_code, r.text[:300])
    return ticket.group(1), csrf.group(1)


def _continue(tc, page, key):
    ticket, csrf = _page_ids(page)
    r = tc.post("/sso/authorize/continue", json={"ticket": ticket, "csrf": csrf}, headers={"Origin": ORIGIN, "X-Kiboto-Page": key})  # fmt: skip
    assert r.status_code == 200, r.text
    return r.json()["redirect"]


def _query(url):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))


def _basic(client_id, secret):
    raw = f"{urllib.parse.quote_plus(client_id)}:{urllib.parse.quote_plus(secret)}"
    return {"Authorization": "Basic " + base64.b64encode(raw.encode()).decode()}


def _pad(s):
    return s + "=" * (-len(s) % 4)


def _claims(tc, token):
    head_b64, body_b64, sig_b64 = token.split(".")
    header = json.loads(base64.urlsafe_b64decode(_pad(head_b64)))
    jwk = next(k for k in tc.get("/sso/jwks").json()["keys"] if k["kid"] == header["kid"])
    n = int.from_bytes(base64.urlsafe_b64decode(_pad(jwk["n"])), "big")
    e = int.from_bytes(base64.urlsafe_b64decode(_pad(jwk["e"])), "big")
    rsa.RSAPublicNumbers(e, n).public_key().verify(
        base64.urlsafe_b64decode(_pad(sig_b64)), f"{head_b64}.{body_b64}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )
    return json.loads(base64.urlsafe_b64decode(_pad(body_b64)))


# --- oidcc-discovery-endpoint-verification, server keys ------------------------------------------


def test_discovery_has_what_openid_discovery_requires():
    tc = _tc()
    _suite_client()
    r = tc.get("/sso/.well-known/openid-configuration")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
    doc = r.json()
    assert doc["issuer"] == ISS
    for name in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri"):
        assert doc[name].startswith(ISS + "/"), name  # https, under the issuer
    assert "code" in doc["response_types_supported"] and "openid" in doc["scopes_supported"]
    assert doc["subject_types_supported"] == ["public"] and "RS256" in doc["id_token_signing_alg_values_supported"]
    assert "client_secret_basic" in doc["token_endpoint_auth_methods_supported"]
    assert "authorization_code" in doc["grant_types_supported"]
    assert {"sub", "iss", "auth_time"} <= set(doc["claims_supported"])
    assert doc["request_parameter_supported"] is False and doc["request_uri_parameter_supported"] is False


def test_server_keys_are_public_rsa_signing_keys():
    tc = _tc()
    _suite_client()
    keys = tc.get("/sso/jwks").json()["keys"]
    assert keys and len({k["kid"] for k in keys}) == len(keys)
    for k in keys:
        assert k["kty"] == "RSA" and k["use"] == "sig" and k["alg"] == "RS256"
        assert not {"d", "p", "q", "dp", "dq", "qi"} & set(k)
        assert len(base64.urlsafe_b64decode(_pad(k["n"]))) * 8 >= 2048


# --- oidcc-server, -ensure-request-without-nonce-succeeds-for-code-flow, -ensure-post-request-succeeds


def _exchange(tc, client, secret, code, redirect=CB, post=False):
    form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect}
    if post:
        return tc.post("/sso/token", data={**form, "client_id": client["client_id"], "client_secret": secret})
    return tc.post("/sso/token", data=form, headers=_basic(client["client_id"], secret))


def test_the_code_flow_without_a_nonce_succeeds():
    tc = _tc()
    client, secret = _suite_client()
    user, key = _person(tc)
    page = tc.get("/sso/authorize", params=_q(client), follow_redirects=False)
    back = _query(_continue(tc, page, key))
    assert back["state"] == "st" and back["iss"] == ISS
    tokens = _exchange(tc, client, secret, back["code"]).json()
    claims = _claims(tc, tokens["id_token"])
    assert "nonce" not in claims and claims["sub"] == user["id"] and claims["aud"] == client["client_id"]


def test_the_request_as_a_form_post_succeeds():
    tc = _tc()
    client, secret = _suite_client()
    _user, key = _person(tc)
    page = tc.post("/sso/authorize", data=_q(client, nonce="n-post"), follow_redirects=False)
    assert page.status_code == 200 and "data-ticket=" in page.text
    back = _query(_continue(tc, page, key))
    claims = _claims(tc, _exchange(tc, client, secret, back["code"]).json()["id_token"])
    assert claims["nonce"] == "n-post"


def test_a_form_post_is_refused_like_the_get():
    tc = _tc()
    client, _ = _suite_client()
    r = tc.post("/sso/authorize", content=json.dumps(_q(client)), headers={"Content-Type": "application/json"})
    assert r.status_code == 400  # not a form: an error page, never a redirect
    r = tc.post("/sso/authorize", data=_q(client, response_type="token"), follow_redirects=False)
    assert r.status_code == 303 and _query(r.headers["location"])["error"] == "unsupported_response_type"
    r = tc.post("/sso/authorize", data=_q(client, redirect_uri="https://evil.example/cb"), follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers
    op.save(enabled=False)
    assert tc.post("/sso/authorize", data=_q(client)).status_code == 404


# --- oidcc-response-type-missing, oidcc-prompt-*, oidcc-redirect-uri-query-* -----------------------


def test_a_missing_response_type_is_an_invalid_request():
    tc = _tc()
    client, _ = _suite_client()
    r = tc.get("/sso/authorize", params=_q(client, response_type=None), follow_redirects=False)
    assert r.status_code == 303
    back = _query(r.headers["location"])
    assert back["error"] == "invalid_request" and back["state"] == "st"


@pytest.mark.parametrize("prompt", ["consent", "select_account"])
def test_prompt_consent_shows_the_page_even_with_the_household_switch(prompt):
    tc = _tc()
    client, _ = _suite_client()
    _person(tc)
    op.save(skip_adults=True)
    assert "data-auto='" in tc.get("/sso/authorize", params=_q(client)).text  # the switch, as before
    r = tc.get("/sso/authorize", params=_q(client, prompt=prompt))
    assert r.status_code == 200 and "data-auto='" not in r.text and "data-ticket=" in r.text


def test_a_registered_address_keeps_its_own_query():
    tc = _tc()
    with_query = CB + "?foo=bar"
    client, secret = _suite_client(uris=(with_query,))
    _user, key = _person(tc)
    page = tc.get("/sso/authorize", params=_q(client, redirect=with_query), follow_redirects=False)
    target = _continue(tc, page, key)
    assert target.startswith(with_query + "&") and _query(target)["foo"] == "bar"
    assert _exchange(tc, client, secret, _query(target)["code"], redirect=with_query).status_code == 200
    r = tc.get("/sso/authorize", params=_q(client, redirect=with_query + "&extra=1"), follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers  # an added query is another address


# --- userinfo, client_secret_post, code reuse, refresh -------------------------------------------


def test_userinfo_by_header_get_and_form_and_client_secret_post():
    tc = _tc()
    client, secret = _suite_client()
    user, key = _person(tc)
    page = tc.get("/sso/authorize", params=_q(client, scope="openid profile"), follow_redirects=False)
    tokens = _exchange(tc, client, secret, _query(_continue(tc, page, key))["code"], post=True).json()
    sub = _claims(tc, tokens["id_token"])["sub"]
    bearer = {"Authorization": f"Bearer {tokens['access_token']}"}
    for r in (
        tc.get("/sso/userinfo", headers=bearer),
        tc.post("/sso/userinfo", headers=bearer),
        tc.post("/sso/userinfo", data={"access_token": tokens["access_token"]}),
    ):
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
        assert r.json()["sub"] == sub == user["id"] and r.json()["preferred_username"] == user["username"]


def test_a_reused_code_fails_and_ends_what_it_gave():
    tc = _tc()
    client, secret = _suite_client()
    _user, key = _person(tc)
    page = tc.get("/sso/authorize", params=_q(client), follow_redirects=False)
    code = _query(_continue(tc, page, key))["code"]
    first = _exchange(tc, client, secret, code).json()
    again = _exchange(tc, client, secret, code)
    assert again.status_code == 400 and again.json()["error"] == "invalid_grant"
    r = tc.get("/sso/userinfo", headers={"Authorization": f"Bearer {first['access_token']}"})
    assert r.status_code == 401


def test_a_refresh_keeps_iss_sub_aud_and_auth_time():
    tc = _tc()
    client, secret = _suite_client()
    _user, key = _person(tc)
    page = tc.get("/sso/authorize", params=_q(client, scope="openid offline_access", prompt="consent"), follow_redirects=False)  # fmt: skip
    tokens = _exchange(tc, client, secret, _query(_continue(tc, page, key))["code"]).json()
    first = _claims(tc, tokens["id_token"])
    form = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}
    new = tc.post("/sso/token", data=form, headers=_basic(client["client_id"], secret)).json()
    second = _claims(tc, new["id_token"])
    for name in ("iss", "sub", "aud", "auth_time"):
        assert second[name] == first[name], name
    assert "nonce" not in second and new["refresh_token"] != tokens["refresh_token"]
    other, other_secret = _suite_client()
    r = tc.post("/sso/token", data={**form, "refresh_token": new["refresh_token"]}, headers=_basic(other["client_id"], other_secret))  # fmt: skip
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"  # bound to its own client


# --- oidcc-prompt-login, oidcc-max-age-1: found by running the suite (sso-6) ----------------------


def _sign_in_again(tc, page, key, name):
    """The page's "Sign in again": the switch ends this session, Kiboto's sign-in screen signs in anew,
    then the browser comes back to the same sign-in by its ticket (frontend/src/sso-return.js)."""
    ticket, csrf = _page_ids(page)
    headers = {"Origin": ORIGIN, "X-Kiboto-Page": key}
    r = tc.post("/sso/authorize/switch", json={"ticket": ticket, "csrf": csrf}, headers=headers)
    assert r.status_code == 200 and "sso_return=" in r.json()["redirect"]
    key = tc.post("/api/auth/login", json={"username": name, "password": PW}).json()["page_key"]
    return tc.get("/sso/authorize/resume", params={"ticket": ticket}, follow_redirects=False), key


@pytest.mark.parametrize("over", [{"prompt": "login"}, {"max_age": "0"}])
def test_a_sign_in_made_on_the_way_is_the_fresh_one(over):
    tc = _tc()
    client, secret = _suite_client()
    user, key = _person(tc)
    page = tc.get("/sso/authorize", params=_q(client, **over), follow_redirects=False)
    assert "data-post='/sso/authorize/switch'" in page.text and "Continue as" not in page.text
    page, key = _sign_in_again(tc, page, key, user["username"])
    assert page.status_code == 200 and "Continue as" in page.text  # it asked again after every sign-in
    back = _query(_continue(tc, page, key))
    claims = _claims(tc, _exchange(tc, client, secret, back["code"]).json()["id_token"])
    assert claims["sub"] == user["id"] and claims["auth_time"] >= int(time.time()) - 5


def test_a_session_older_than_the_request_still_signs_in_again():
    tc = _tc()
    client, _ = _suite_client()
    _user, key = _person(tc)
    page = tc.get("/sso/authorize", params=_q(client, prompt="login"), follow_redirects=False)
    ticket, _csrf = _page_ids(page)
    again = tc.get("/sso/authorize/resume", params={"ticket": ticket}, follow_redirects=False)
    assert again.status_code == 200 and "Continue as" not in again.text  # no sign-in since the app asked
    ticket, csrf = _page_ids(again)
    r = tc.post("/sso/authorize/continue", json={"ticket": ticket, "csrf": csrf}, headers={"Origin": ORIGIN, "X-Kiboto-Page": key})  # fmt: skip
    assert r.status_code == 403 and r.json()["error"] == "sign_in_again"
