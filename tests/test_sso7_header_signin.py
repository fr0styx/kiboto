"""Header sign-in (sso-7): Kiboto's sign-in in front of an app with no sign-in of its own, telling the
app who came in.

The security review's cases, each with a test: a visitor's own identity headers never reach an app
(whatever their spelling, on pages and WebSockets); the gate's "Continue as" sends people back only
to the app's own addresses, only to the browser that started, only once, and only to a path of that
address; its cookies stay with the app's address; header sign-in can't be on unless the app's own
ports are closed by the firewall, and the sheet says when the firewall stops closing them; the gate's
paths never reach the app, and the app's address never reaches Kiboto's own API. And end to end: a
person signs in through Kiboto's real provider, the app is told who they are, and signing out
everywhere ends it."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import json
import re
import secrets
import threading
import urllib.parse
from types import MappingProxyType

import pytest
from starlette.testclient import TestClient

from backend.services import app_access as aa
from backend.services import app_access_store as store
from backend.services import app_gate as g
from backend.services import app_gate_sso, app_use, firewall, sso_clients, sso_keys, sso_store
from backend.services import sso_provider as op
from tests.app_access_fakes import Gates, gated, row

HOME = "192.0.2.10:8096"
ISS = "https://nas.local:8082/sso"
PROVIDER = "https://nas.local:8082"


class _Upstream(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):  # noqa: N802 (http.server's name)
        raw = [(k, v) for k, v in self.headers.raw_items()]
        _Upstream.seen.append({"path": self.path, "headers": raw})
        out = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        return


@pytest.fixture
def upstream():
    _Upstream.seen = []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _sent(n=-1):
    """The headers the app got, by lower-case name (each value as the raw bytes, read as latin-1)."""
    out: dict[str, list[str]] = {}
    for k, v in _Upstream.seen[n]["headers"]:
        out.setdefault(k.lower(), []).append(v)
    return out


ALICE = {
    "id": "u-alice",
    "username": "alice",
    "scopes": ["files:read"],
    "role": "share_user",
    "groups": ["family"],
    "name": "Alice Example",
    "email": "alice@example.org",
    "role_group": "kiboto-adults",
}


class _Kiboto:
    """Kiboto's side as the gate sees it: a password sign-in, and the "Continue as" page."""

    def __init__(self):
        self.revoked: list = []
        self.started: list = []
        self.finished: list = []
        self.valid = {"tok-alice": dict(ALICE), "sso:chain-1": dict(ALICE)}
        self.answer = {"status": "ok", "token": "tok-alice", "user": dict(ALICE)}
        self.continue_url = f"{ISS}/authorize?client_id=kiboto-wiki-abc123"
        self.finish_answer = {"status": "ok", "token": "sso:chain-1", "user": dict(ALICE)}

    def start(self, app, back, state, challenge):
        self.started.append({"app": app, "back": back, "state": state, "challenge": challenge})
        return self.continue_url

    def finish(self, app, answer, back, verifier):
        self.finished.append({"app": app, "answer": answer, "back": back, "verifier": verifier})
        return self.finish_answer

    def hooks(self):
        return g.Hooks(
            sign_in=lambda form: self.answer,
            session=lambda token: self.valid.get(token),
            revoke=self.revoked.append,
            may_open=lambda user, who: who == "everyone" or user.get("username") == "alice",
            text=lambda key, default, params, lang: default.replace("{app}", str(params.get("app", ""))),
            continue_start=self.start,
            continue_finish=self.finish,
        )


@pytest.fixture
def kiboto():
    return _Kiboto()


def _gate(kiboto, port, tell=True, home=True, by_name=False, host=HOME, scheme="http", funnel=47120):
    gate = g.GateApp(
        app="wiki",
        funnel_port=funnel,
        target=lambda: g.Target(port),
        who=lambda: "admins",
        hooks=kiboto.hooks(),
        sessions=g.Sessions(),
        home=home,
        by_name=by_name,
        tell=lambda: tell,
        flows=g.Flows(),
    )
    return TestClient(gate.starlette(), base_url=f"{scheme}://{host}"), gate


def _password(client, scheme="http", host=HOME):
    r = client.post(
        g.SIGN_IN,
        data={"username": "alice", "password": "Dummy-Other-77", "next": "/"},
        headers={"origin": f"{scheme}://{host}"},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    return r


def _continue(client, kiboto, nxt="/wiki/page?x=1"):
    """A page visit without a session, through "Continue as": returns the gate's answer to the way back."""
    first = client.get(nxt, headers={"accept": "text/html"}, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"].startswith(g.SIGN_IN)
    to = client.get(first.headers["location"], follow_redirects=False)
    assert to.status_code == 303 and to.headers["location"] == kiboto.continue_url, to.text
    state = kiboto.started[-1]["state"]
    q = {"code": "code-1", "state": state, "iss": ISS}
    return client.get(f"{g.BACK}?{urllib.parse.urlencode(q)}", follow_redirects=False), to


# --- identity headers ----------------------------------------------------------------------------

SPOOFED = MappingProxyType(
    {
        "Remote-User": "admin",
        "Remote-Groups": "kiboto-admins",
        "X-Forwarded-User": "admin",
        "X-WEBAUTH-USER": "admin",
        "X-Auth-Request-Email": "boss@example.org",
        "X-Remote-User": "admin",
        "X-Authentik-Username": "admin",
        "Cf-Access-Authenticated-User-Email": "boss@example.org",
    }
)


def test_the_app_is_told_who_signed_in_and_a_visitors_own_names_never_reach_it(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port)
    _password(client)
    # underscores too: many app servers read Remote_User as Remote-User (REMOTE_USER)
    raw = [(k, v) for k, v in SPOOFED.items()] + [("Remote_User", "admin"), ("x_forwarded_for", "203.0.113.5")]
    assert client.get("/wiki/", headers=raw).status_code == 200
    sent = _sent()
    assert sent["remote-user"] == ["alice"] and sent["remote-name"] == ["Alice Example"]
    assert sent["remote-email"] == ["alice@example.org"] and sent["remote-groups"] == ["kiboto-adults"]
    assert sent["x-forwarded-for"] == ["testclient"]  # the gate's own, never the visitor's
    for name in [k.lower() for k in SPOOFED if not k.lower().startswith("remote-")] + [
        "remote_user",
        "x_forwarded_for",
    ]:
        assert name not in sent, name


def test_without_header_sign_in_the_app_is_told_nobody_and_spoofed_names_are_still_dropped(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port, tell=False)
    _password(client)
    client.get("/", headers=dict(SPOOFED))
    sent = _sent()
    assert not [k for k in sent if k.startswith(("remote-", "x-webauth", "x-auth-request", "x-remote"))]


def test_an_unconfirmed_email_is_never_told_and_names_reach_the_app_as_utf8_without_line_breaks(kiboto, upstream):
    kiboto.answer["user"] = {**ALICE, "email": "", "name": "Zoë 李\r\nX-Evil: 1", "role_group": "kiboto-admins"}
    client, _ = _gate(kiboto, upstream.server_port)
    _password(client)
    client.get("/")
    sent = _sent()
    assert "remote-email" not in sent and "x-evil" not in sent
    assert sent["remote-name"][0].encode("latin-1").decode("utf-8") == "Zoë 李X-Evil: 1"
    assert sent["remote-groups"] == ["kiboto-admins"]


def test_identity_headers_are_built_from_the_person_only():
    assert g.identity_headers({"username": ""}) == []
    assert g.identity_headers({"username": "kid1", "role_group": "kiboto-kids"}) == [
        ("Remote-User", "kid1"),
        ("Remote-Groups", "kiboto-kids"),
    ]
    assert len(g.identity_headers({"username": "x" * 999})[0][1]) == g.MAX_HEADER
    for name in ("remote-user", "Remote_Email", "X-Forwarded-Host", "x-webauth-user", "X-User-Id"):
        assert g.claims_identity(name), name
    for name in ("accept", "authorization", "content-type", "user-agent", "x-requested-with"):
        assert not g.claims_identity(name), name


@pytest.fixture
def ws_upstream():
    """An app that answers WebSockets and says which identity headers it was sent."""
    from websockets.asyncio.server import serve

    ready = threading.Event()
    box: dict = {}

    async def hello(conn):
        req = conn.request.headers
        await conn.send(json.dumps({k.lower(): v for k, v in req.raw_items() if "remote" in k.lower() or "webauth" in k.lower()}))  # fmt: skip

    async def main():
        async with serve(hello, "127.0.0.1", 0) as server:
            box["port"] = server.sockets[0].getsockname()[1]
            box["stop"] = asyncio.get_running_loop().create_future()
            box["loop"] = asyncio.get_running_loop()
            ready.set()
            await box["stop"]

    t = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
    t.start()
    ready.wait(5)
    yield box["port"]
    box["loop"].call_soon_threadsafe(box["stop"].set_result, None)
    t.join(5)


def test_a_websocket_upgrade_carries_the_gates_names_and_never_the_visitors(kiboto, ws_upstream):
    from starlette.websockets import WebSocketDisconnect

    client, _ = _gate(kiboto, ws_upstream)
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(f"ws://{HOME}/socket", headers=dict(SPOOFED)) as ws,
    ):
        ws.receive_text()  # no session: closed before it opens, spoofed names or not
    _password(client)
    headers = {**SPOOFED, "origin": f"http://{HOME}", "remote_user": "admin"}
    with client.websocket_connect(f"ws://{HOME}/socket", headers=headers) as ws:
        seen = json.loads(ws.receive_text())
    assert seen == {
        "remote-user": "alice",
        "remote-name": "Alice Example",
        "remote-email": "alice@example.org",
        "remote-groups": "kiboto-adults",
    }


# --- "Continue as" and the way back ----------------------------------------------------------------


def test_continue_as_sends_people_to_kiboto_and_back_to_the_page_they_opened(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port)
    back, to = _continue(client, kiboto)
    flow = to.headers["set-cookie"]
    assert flow.startswith("kiboto_gate_flow_47120=") and "Path=/.kiboto" in flow and "HttpOnly" in flow
    assert "Domain" not in flow and "samesite=lax" in flow.lower()
    start = kiboto.started[0]
    assert start["app"] == "wiki" and start["back"] == f"http://{HOME}{g.BACK}"
    assert back.status_code == 303 and back.headers["location"] == "/wiki/page?x=1"
    done = kiboto.finished[0]
    assert done["answer"] == {"code": "code-1", "iss": ISS} and done["back"] == start["back"]
    made = base64.urlsafe_b64encode(hashlib.sha256(done["verifier"].encode()).digest()).rstrip(b"=").decode()
    assert made == start["challenge"]  # PKCE: only this gate can use the code
    cookies = back.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith("kiboto_gate_47120="))
    assert "HttpOnly" in session and "Domain" not in session and "Secure" not in session  # plain http at home
    assert any(c.startswith("kiboto_gate_flow_47120=") and "Max-Age=0" in c for c in cookies)
    assert client.get("/wiki/").status_code == 200 and _sent()["remote-user"] == ["alice"]


def test_the_way_back_takes_only_the_browser_that_started_once_at_the_same_address(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port)
    client.get(g.SIGN_IN, follow_redirects=False)
    state = kiboto.started[-1]["state"]
    q = urllib.parse.urlencode({"code": "c", "state": state, "iss": ISS})
    other = TestClient(client.app, base_url=f"http://{HOME}")  # another browser: no flow cookie
    assert other.get(f"{g.BACK}?{q}", follow_redirects=False).status_code == 400
    # ...and its try doesn't spend the right browser's sign-in, which works once only
    assert client.get(f"{g.BACK}?{q}", follow_redirects=False).status_code == 303
    client.cookies.set("kiboto_gate_flow_47120", kiboto.started[-1]["state"])  # replayed with its cookie
    assert client.get(f"{g.BACK}?{q}", follow_redirects=False).status_code == 400
    assert len(kiboto.finished) == 1
    kiboto.finished.clear()
    client.cookies.clear()
    # another address of the same gate: never
    client.get(g.SIGN_IN, follow_redirects=False)
    state = kiboto.started[-1]["state"]
    q = urllib.parse.urlencode({"code": "c", "state": state, "iss": ISS})
    elsewhere = client.get(f"{g.BACK}?{q}", headers={"host": "192.0.2.99:8096"}, follow_redirects=False)
    assert elsewhere.status_code == 400 and kiboto.finished == []
    assert _Upstream.seen == []


def test_a_refusal_shows_the_not_allowed_page_with_another_account_and_nothing_opens(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port)
    client.get("/notes", headers={"accept": "text/html"}, follow_redirects=False)
    client.get(f"{g.SIGN_IN}?next=%2Fnotes", follow_redirects=False)
    state = kiboto.started[-1]["state"]
    r = client.get(f"{g.BACK}?error=access_denied&state={state}", follow_redirects=False)
    assert r.status_code == 403 and "wiki is not open to you" in r.text
    assert f"{g.SIGN_IN}?form=1&amp;next=%2Fnotes" in r.text and kiboto.finished == []
    # refused at the code (the person was taken off the list meanwhile)
    kiboto.finish_answer = {"status": "refused", "reason": "not_allowed"}
    client.get(g.SIGN_IN, follow_redirects=False)
    r = client.get(f"{g.BACK}?code=c&iss={ISS}&state={kiboto.started[-1]['state']}", follow_redirects=False)
    assert r.status_code == 403
    # the gate's own list says no: the sign-in it was given ends at once
    kiboto.finish_answer = {"status": "ok", "token": "sso:chain-2", "user": {**ALICE, "username": "bob"}}
    client.get(g.SIGN_IN, follow_redirects=False)
    r = client.get(f"{g.BACK}?code=c&iss={ISS}&state={kiboto.started[-1]['state']}", follow_redirects=False)
    assert r.status_code == 403 and kiboto.revoked == ["sso:chain-2"]
    assert client.get("/notes").status_code == 401 and _Upstream.seen == []
    # "Sign in with another account" is the password form, never the Continue page again
    form = client.get(f"{g.SIGN_IN}?form=1&next=%2Fnotes", follow_redirects=False)
    assert form.status_code == 200 and "name='password'" in form.text


@pytest.mark.parametrize(
    "host",
    ["evil.example/x", "nas.local:8096@evil.example", "nas local", ""],
)
def test_a_host_that_is_no_plain_address_never_starts_continue_as(kiboto, upstream, host):
    client, gate = _gate(kiboto, upstream.server_port)

    class _Req:
        headers = {"host": host}
        url = type("U", (), {"scheme": "http"})()
        client = None

    assert gate.own_address(_Req()) == ""


def test_the_password_form_stays_where_continue_as_cant_be_used(kiboto, upstream):
    # Kiboto's provider can't take this sign-in (off, or not one of the app's addresses)
    kiboto.continue_url = ""
    client, gate = _gate(kiboto, upstream.server_port)
    r = client.get(g.SIGN_IN, follow_redirects=False)
    assert r.status_code == 200 and "name='password'" in r.text and "kiboto_gate_flow" not in r.headers.get("set-cookie", "")  # fmt: skip
    assert len(gate.flows._all) == 0  # the unused sign-in is not kept
    # a public link (Funnel) never sends people to the page at home, and header sign-in off neither
    for kw in ({"home": False, "scheme": "https"}, {"tell": False}):
        kiboto.continue_url = f"{ISS}/authorize"
        c2, _ = _gate(kiboto, upstream.server_port, **kw)
        assert c2.get(g.SIGN_IN, follow_redirects=False).status_code == 200


def test_signing_out_at_the_gate_ends_only_this_apps_sign_in(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port)
    _continue(client, kiboto)
    r = client.post(g.SIGN_OUT, headers={"origin": f"http://{HOME}"}, follow_redirects=False)
    assert r.status_code == 200 and "Sign in again" in r.text and kiboto.revoked == ["sso:chain-1"]
    assert client.get("/wiki/").status_code == 401


def test_the_recheck_ends_a_continue_sign_in_the_provider_no_longer_holds(kiboto, upstream, monkeypatch):
    client, gate = _gate(kiboto, upstream.server_port)
    _continue(client, kiboto)
    kiboto.valid.pop("sso:chain-1")  # signed out everywhere: the provider's chain is gone
    monkeypatch.setattr(g, "CHECK_EVERY", -1.0)
    assert client.get("/wiki/").status_code == 401 and kiboto.revoked == ["sso:chain-1"]


@pytest.mark.parametrize("value", ["/\t/evil.example", "/\n/evil.example", "/x\x7f", "//evil.example", "/.kiboto/back"])
def test_after_continue_as_only_a_plain_path_of_this_address_is_opened(value):
    assert g.safe_next(value) == "/"


def test_a_flow_lives_ten_minutes_and_the_oldest_go_first(monkeypatch):
    flows = g.Flows()
    state = flows.new("wiki", "v", "/", "http://x/.kiboto/back", now=1000.0)
    assert flows.take(state, "wiki", now=1000.0 + g.FLOW_SECS + 1) is None
    state = flows.new("wiki", "v", "/", "b", now=1000.0)
    assert flows.take(state, "other-app", now=1000.0) is None  # another app's gate can't take it
    monkeypatch.setattr(g, "MAX_FLOWS", 3)
    first = flows.new("wiki", "v", "/", "b")
    for _ in range(3):
        flows.new("wiki", "v", "/", "b")
    assert flows.take(first, "wiki") is None and len(flows._all) == 3


def test_the_gates_paths_never_reach_the_app_and_its_address_never_reaches_kibotos_api(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port, by_name=True, host="wiki-nas.local:8082", scheme="https")
    _password(client, "https", "wiki-nas.local:8082")
    for path in ("/.kiboto/back", "/%2Ekiboto/back", "/.kiboto/anything"):
        r = client.get(path, follow_redirects=False)
        assert r.status_code in (400, 404), path
    assert _Upstream.seen == []
    # an app's own /api is the app's, never Kiboto's: the gate holds no Kiboto session to lend it
    for path in ("/api/auth/app-own", "/.kiboto/%2e%2e/api/auth/app-own"):
        client.get(path)
    assert [s["path"] for s in _Upstream.seen] == ["/api/auth/app-own"]
    assert "authorization" not in _sent() and "kiboto_session" not in "".join(_sent().get("cookie", []))


def test_the_session_cookie_stays_with_the_apps_own_name(kiboto, upstream):
    client, _ = _gate(kiboto, upstream.server_port, by_name=True, host="wiki-nas.local:8082", scheme="https")
    back, _to = _continue(client, kiboto)
    session = next(c for c in back.headers.get_list("set-cookie") if c.startswith("kiboto_gate_47120="))
    assert "Domain" not in session and "Secure" in session and "HttpOnly" in session
    assert kiboto.started[0]["back"] == f"https://wiki-nas.local:8082{g.BACK}"


# --- the choice: only behind "Only through Kiboto's sign-in" ------------------------------------------------


@pytest.fixture
def box(tmp_path, monkeypatch):
    calls: list = []
    rows = [row("wiki", 8096), row("notes", 8000)]
    gated(monkeypatch, tmp_path, rows, calls)
    home = Gates(calls)
    home.ports = lambda: sorted(home.on)  # type: ignore[attr-defined]
    monkeypatch.setattr(g, "HOME_GATES", home)
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: True)
    monkeypatch.setattr(aa, "_firewall_view", lambda: {"enforcing": True, "apps_open": False})
    monkeypatch.setattr(firewall, "keep_current", lambda: True)
    forgot: list = []
    monkeypatch.setitem(aa.SIGN_IN_KIBOTO, "forget", forgot.append)
    monkeypatch.setitem(aa.SIGN_IN_KIBOTO, "ready", lambda: True)
    return {"rows": rows, "calls": calls, "home": home, "forgot": forgot}


def test_header_sign_in_is_off_and_needs_the_apps_ports_closed(box):
    v = aa.view("wiki")
    assert v["headers"] is False and v["choices"]["headers"] == {"ok": True, "why": ""} and v["continue_as"] is True
    with pytest.raises(aa.AccessError) as e:
        aa.change("wiki", "home", headers=True)
    assert e.value.code == "headers_need_gate" and not store.record("wiki")["headers"]
    assert box["home"].on == {}  # nothing was started on the way to the refusal
    v = aa.change("wiki", "home", sign_in_only=True, headers=True)
    assert v["headers"] is True and v["sign_in_only"] is True
    shared = [c for c in box["calls"] if c[:2] == ["audit", "app_access.share"]]
    assert "header sign-in on" in shared[-1][2]
    # the gate reads it on every request
    gate = aa.gate_for("wiki", 47120, home=True)
    assert gate.tell() is True and aa.gate_for("notes", 47121, home=True).tell() is False


def test_closing_the_gate_turns_header_sign_in_off_and_ends_its_sign_ins(box):
    aa.change("wiki", "home", sign_in_only=True, headers=True)
    v = aa.change("wiki", "home", sign_in_only=False)
    assert v["headers"] is False and box["forgot"] == ["wiki"]
    assert "header sign-in off" in [c for c in box["calls"] if c[:2] == ["audit", "app_access.share"]][-1][2]
    # a record that says headers without the gate (edited by hand) never counts
    store.share("notes", {"mode": "admins"}, {}, False, None, "x", headers=True)
    assert store.record("notes")["headers"] is False


def test_the_sheet_says_when_the_firewall_no_longer_closes_the_app(box, monkeypatch):
    aa.change("wiki", "home", sign_in_only=True, headers=True)
    monkeypatch.setattr(aa, "_firewall_view", lambda: {"enforcing": False, "apps_open": False})
    codes = {p["code"]: p for p in aa.view("wiki")["problems"]}
    assert codes["headers_not_enforced"]["level"] == "error" and "sign_in_only_not_enforced" in codes


def test_where_kiboto_cant_close_the_app_header_sign_in_is_not_offered(box, monkeypatch):
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: False)
    assert aa.view("wiki")["choices"]["headers"] == {"ok": False, "why": "no_firewall"}
    monkeypatch.setattr(aa, "firewall_enforcing", lambda: True)
    monkeypatch.setattr(aa, "on_host_network", lambda: False)
    assert aa.view("wiki")["choices"]["headers"]["why"] == "not_host_network"


def test_an_app_that_is_gone_takes_its_sign_ins_with_it(box):
    aa.change("wiki", "home", sign_in_only=True, headers=True)
    del box["rows"][0]
    aa.reconcile(now=1.0)
    aa.reconcile(now=1.0 + aa.MISSING_DROP_SECS + 5)
    assert box["forgot"] == ["wiki"]


def test_continue_sign_ins_are_checked_and_ended_at_the_provider_never_the_kiboto_session(monkeypatch):
    seen: list = []
    monkeypatch.setitem(aa.SIGN_IN_KIBOTO, "check", lambda ref: seen.append(("check", ref)) or {"username": "a"})
    monkeypatch.setitem(aa.SIGN_IN_KIBOTO, "end", lambda ref: seen.append(("end", ref)))
    monkeypatch.setattr("backend.auth.revoke_session", lambda t: seen.append(("kiboto", t)))
    assert aa._session_user("sso:abc") == {"username": "a"}
    aa._revoke("sso:abc")
    assert seen == [("check", "sso:abc"), ("end", "sso:abc")]
    monkeypatch.setattr(aa, "SIGN_IN_KIBOTO", {})
    assert aa._session_user("sso:abc") is None  # before header sign-in is there: nobody


# --- what the app is told about a person ------------------------------------------------------------


def test_only_a_confirmed_address_and_only_administrators_as_admins():
    from backend.users_db import create_user

    user = create_user(f"hs{secrets.token_hex(4)}", "Sam Example", "GoodPass123!", email="Sam@Example.org", role_id="share_user")  # fmt: skip
    uid = str(user["id"])
    told = aa.shown(uid, "share_user")
    assert told == {"name": "Sam Example", "email": "", "role_group": "kiboto-adults"}  # typed by the person: not told
    sso_store.note_email(uid, "sam@example.org", "confirmed")
    assert aa.shown(uid, "share_user")["email"] == "sam@example.org"
    assert aa.role_group("superadmin") == "kiboto-admins" and aa.role_group("kid") == "kiboto-kids"
    assert aa.role_group("guest") == "kiboto-guests" and aa.role_group("admin_of_something") == "kiboto-adults"
    from backend import helper_access

    assert aa.role_group(helper_access.ROLE) == ""
    assert aa.shown("", "kid") == {"name": "", "email": "", "role_group": "kiboto-kids"}


# --- with Kiboto's real provider, end to end ----------------------------------------------------------


@pytest.fixture
def provider(box, monkeypatch):
    import backend.api.caldav as caldav

    monkeypatch.setattr(op, "available", lambda: {"local": ISS})
    monkeypatch.setattr(caldav, "from_home_or_tailnet", lambda request: True)
    monkeypatch.setattr(
        app_gate_sso.sso_apps,
        "bases",
        lambda name, port, scheme, host: [f"http://192.0.2.10:{port}", f"http://nas.local:{port}"],
    )
    monkeypatch.setitem(aa.SIGN_IN_KIBOTO, "forget", app_gate_sso.forget)
    sso_keys.forget()
    op.save(enabled=True, skip_adults=False, issuer="")
    aa.change("wiki", "home", sign_in_only=True, headers=True)
    return box


def _browser(name, role="share_user"):
    from backend.main import app
    from backend.users_db import create_user

    pw = "GoodPass123!"
    user = create_user(name, f"Person {name}", pw, role_id=role)
    tc = TestClient(app, base_url=PROVIDER)
    r = tc.post("/api/auth/login", json={"username": name, "password": pw})
    assert r.status_code == 200, r.text
    return user, tc, r.json()["page_key"]


def _through_provider(tc, key, url):
    """The browser at the "Continue as" page: Continue, then the address it is sent back to."""
    r = tc.get(url, follow_redirects=False)
    assert r.status_code == 200, (r.status_code, r.headers.get("location"), r.text[:200])
    ticket = re.search(r"data-ticket='([^']+)'", r.text).group(1)  # type: ignore[union-attr]
    csrf = re.search(r"data-csrf='([^']+)'", r.text).group(1)  # type: ignore[union-attr]
    r = tc.post(
        "/sso/authorize/continue",
        json={"ticket": ticket, "csrf": csrf},
        headers={"Origin": PROVIDER, "X-Kiboto-Page": key},
    )
    assert r.status_code == 200, r.text
    return r.json()["redirect"]


def test_end_to_end_a_shared_person_continues_and_the_app_is_told_who(provider, upstream, monkeypatch):
    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    user, tc, key = _browser(f"hs{secrets.token_hex(4)}")
    monkeypatch.setattr(aa, "target", lambda name: g.Target(upstream.server_port))
    gate = aa.gate_for("wiki", 47120, home=True)
    gate.who = lambda: {"mode": "everyone"}
    app = TestClient(gate.starlette(), base_url=f"http://{HOME}")
    to = app.get(g.SIGN_IN + "?next=%2Fpage", follow_redirects=False)
    assert to.status_code == 303 and to.headers["location"].startswith(ISS + "/authorize?")
    asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(to.headers["location"]).query))
    assert asked["redirect_uri"] == f"http://{HOME}{g.BACK}" and asked["code_challenge_method"] == "S256"
    client = app_gate_sso.client_of("wiki")
    assert client and client["source"] == "gate" and client["refresh"] and client["pkce"]
    assert client["redirect_uris"] == ["http://192.0.2.10:8096/.kiboto/back", "http://nas.local:8096/.kiboto/back"]
    # its secret is kept by nobody: the provider's own token address never takes this client's codes
    assert sso_clients.secret_ok(client, "") is False
    back = _through_provider(tc, key, to.headers["location"])
    assert back.startswith(f"http://{HOME}{g.BACK}?")
    landed = app.get(back.replace(f"http://{HOME}", ""), follow_redirects=False)
    assert landed.status_code == 303 and landed.headers["location"] == "/page"
    assert app.get("/page").status_code == 200
    sent = _sent()
    assert sent["remote-user"] == [user["username"]] and sent["remote-groups"] == ["kiboto-adults"]
    assert "remote-email" not in sent  # nobody confirmed an address
    # the person's apps list it, and "sign out everywhere" ends it at the next recheck
    assert [a["client_id"] for a in sso_store.apps_of(str(user["id"]))] == [client["client_id"]]
    op.forget_person(str(user["id"]))
    monkeypatch.setattr(g, "CHECK_EVERY", -1.0)
    assert app.get("/page").status_code == 401


def test_end_to_end_the_provider_refuses_someone_the_app_is_not_shared_with(provider, upstream, monkeypatch):
    _user, tc, key = _browser(f"hs{secrets.token_hex(4)}")
    gate = aa.gate_for("wiki", 47120, home=True)
    app = TestClient(gate.starlette(), base_url=f"http://{HOME}")
    to = app.get(g.SIGN_IN, follow_redirects=False)
    page = tc.get(to.headers["location"], follow_redirects=False)
    assert page.status_code == 403  # the provider's own page says why (not shared)
    back = re.search(r"href='([^']+)'", page.text).group(1).replace("&amp;", "&")  # type: ignore[union-attr]
    assert back.startswith(f"http://{HOME}{g.BACK}?error=access_denied")
    r = app.get(back.replace(f"http://{HOME}", ""), follow_redirects=False)
    assert r.status_code == 403 and "is not open to you" in r.text


def test_end_to_end_a_code_is_good_once_and_only_with_this_gates_verifier(provider, upstream, monkeypatch):
    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    _user, tc, key = _browser(f"hs{secrets.token_hex(4)}")
    back = f"http://{HOME}{g.BACK}"
    verifier, challenge = g.pkce_pair()
    url = app_gate_sso.start("wiki", back, "st-1", challenge)
    code = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(_through_provider(tc, key, url)).query))
    wrong = app_gate_sso.finish("wiki", {"code": code["code"], "iss": ISS}, back, g.pkce_pair()[0])
    assert wrong == {"status": "refused", "reason": "failed"}
    url = app_gate_sso.start("wiki", back, "st-2", challenge)
    code = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(_through_provider(tc, key, url)).query))
    assert app_gate_sso.finish("wiki", {"code": code["code"], "iss": "https://evil.example/sso"}, back, verifier)["status"] == "refused"  # fmt: skip
    ok = app_gate_sso.finish("wiki", {"code": code["code"], "iss": ISS}, back, verifier)
    assert ok["status"] == "ok" and ok["token"].startswith("sso:")
    assert app_gate_sso.check(ok["token"])["username"] == _user["username"]
    assert app_gate_sso.check(ok["token"])["role_group"] == "kiboto-adults"
    # the same code again: refused, and the sign-in it gave ends too (a stolen code is worth nothing)
    assert app_gate_sso.finish("wiki", {"code": code["code"], "iss": ISS}, back, verifier)["status"] == "refused"
    assert app_gate_sso.check(ok["token"]) is None
    # signing out at the gate ends its chain at the provider
    url = app_gate_sso.start("wiki", back, "st-3", challenge)
    code = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(_through_provider(tc, key, url)).query))
    ok = app_gate_sso.finish("wiki", {"code": code["code"], "iss": ISS}, back, verifier)
    app_gate_sso.end(ok["token"])
    assert app_gate_sso.check(ok["token"]) is None and app_gate_sso.check("not-ours") is None


def _gate_sign_in(tc, key):
    """A header sign-in through "Continue as" in this browser; its gate token."""
    back = f"http://{HOME}{g.BACK}"
    verifier, challenge = g.pkce_pair()
    url = app_gate_sso.start("wiki", back, secrets.token_hex(4), challenge)
    code = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(_through_provider(tc, key, url)).query))
    ok = app_gate_sso.finish("wiki", {"code": code["code"], "iss": ISS}, back, verifier)
    assert ok["status"] == "ok"
    return ok["token"]


def test_signing_out_of_kiboto_ends_the_header_sign_ins_made_with_that_session(provider, upstream, monkeypatch):
    from backend.main import app as kiboto_app

    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    name = f"hs{secrets.token_hex(4)}"
    user, laptop, laptop_key = _browser(name)
    phone = TestClient(kiboto_app, base_url=PROVIDER)
    phone_key = phone.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"}).json()["page_key"]
    on_laptop, on_phone = _gate_sign_in(laptop, laptop_key), _gate_sign_in(phone, phone_key)
    again_on_laptop = _gate_sign_in(laptop, laptop_key)
    # the gate in front of the app, with this sign-in, opens the page
    monkeypatch.setattr(aa, "target", lambda n: g.Target(upstream.server_port))
    gate = aa.gate_for("wiki", 47120, home=True)
    gate.who = lambda: {"mode": "everyone"}
    browser = TestClient(gate.starlette(), base_url=f"http://{HOME}")
    to = browser.get(g.SIGN_IN + "?next=%2Fpage", follow_redirects=False)
    landed = browser.get(_through_provider(laptop, laptop_key, to.headers["location"]).replace(f"http://{HOME}", ""))
    assert landed.status_code == 200 and browser.get("/page").status_code == 200
    r = laptop.post("/api/auth/logout", headers={"Origin": PROVIDER, "X-Kiboto-Page": laptop_key})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(g, "CHECK_EVERY", -1.0)
    assert browser.get("/page").status_code == 401  # the gate lets them go at its next check
    assert app_gate_sso.check(on_laptop) is None and app_gate_sso.check(again_on_laptop) is None
    assert app_gate_sso.check(on_phone)["username"] == user["username"]  # the phone's own sign-in stays


def test_a_device_signed_out_from_the_devices_list_ends_its_header_sign_ins(provider, monkeypatch):
    from backend import users_db

    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    user, tc, key = _browser(f"hs{secrets.token_hex(4)}")
    token = _gate_sign_in(tc, key)
    (sess,) = users_db.list_user_sessions(str(user["id"]))
    assert users_db.revoke_session_by_hash(sess["session_id_hash"][:16], str(user["id"])) is True
    assert app_gate_sso.check(token) is None
    _user2, tc2, key2 = _browser(f"hs{secrets.token_hex(4)}")
    token2 = _gate_sign_in(tc2, key2)
    assert users_db.revoke_session_by_prefix(users_db.list_user_sessions(str(_user2["id"]))[0]["session_id_hash"][:12])
    assert app_gate_sso.check(token2) is None
    assert users_db.revoke_session_by_prefix("zz") is False  # not a session id: nothing ends


def test_a_sign_out_that_cant_end_its_header_sign_ins_is_logged_and_still_signs_out(monkeypatch, caplog):
    from backend import users_db

    def broken(hashes):
        raise RuntimeError("database is locked")

    seen: list = []
    monkeypatch.setattr(users_db, "_SESSION_ENDED_HOOKS", [])
    users_db.on_session_ended(broken)
    users_db.on_session_ended(seen.append)
    users_db.on_session_ended(seen.append)  # once only
    users_db.session_ended(["h1"])
    users_db.session_ended([])  # nothing ended: nobody is told
    assert seen == [["h1"]] and "were not ended" in caplog.text
    op._note_code("c" * 64, "s" * 64, now=0.0)
    op._note_code("d" * 64, "s" * 64)  # the old code has run out: it is let go
    assert list(op._CODE_SESSION) == ["d" * 64]
    op._note_chain("unknown", "chain-x")  # a code no session gave (an app's own): nothing kept
    assert op._SESSION_CHAINS == {}
    monkeypatch.setattr(op, "MAX_LINKS", 1)
    op._note_code("e" * 64, "t" * 64)
    op._note_chain("e" * 64, "chain-1")
    op._note_code("f" * 64, "u" * 64)
    op._note_chain("f" * 64, "chain-2")
    assert list(op._SESSION_CHAINS) == ["u" * 64] and list(op._CODE_SESSION) == []


def test_continue_as_is_never_offered_for_an_address_that_is_not_the_apps(provider):
    _v, challenge = g.pkce_pair()
    assert app_gate_sso.start("wiki", "http://evil.example:8096/.kiboto/back", "s", challenge) == ""
    assert (
        app_gate_sso.start("notes", "http://192.0.2.10:8000/.kiboto/back", "s", challenge) == ""
    )  # header sign-in off
    op.save(enabled=False)
    assert app_gate_sso.start("wiki", f"http://{HOME}{g.BACK}", "s", challenge) == ""
    assert app_gate_sso.client_of("wiki") is None


def test_turning_header_sign_in_off_removes_its_client_and_ends_its_sign_ins(provider, monkeypatch):
    monkeypatch.setattr(app_use, "may", lambda *a, **k: True)
    user, tc, key = _browser(f"hs{secrets.token_hex(4)}")
    back = f"http://{HOME}{g.BACK}"
    verifier, challenge = g.pkce_pair()
    code = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(_through_provider(tc, key, app_gate_sso.start("wiki", back, "s", challenge))).query))  # fmt: skip
    ok = app_gate_sso.finish("wiki", {"code": code["code"], "iss": ISS}, back, verifier)
    aa.change("wiki", "home", headers=False)
    assert app_gate_sso.client_of("wiki") is None and app_gate_sso.check(ok["token"]) is None


def test_a_person_taken_off_the_list_is_let_go_at_the_recheck(provider, monkeypatch):
    allowed = {"yes": True}
    monkeypatch.setattr(app_use, "may", lambda *a, **k: allowed["yes"])
    _user, tc, key = _browser(f"hs{secrets.token_hex(4)}")
    back = f"http://{HOME}{g.BACK}"
    verifier, challenge = g.pkce_pair()
    code = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(_through_provider(tc, key, app_gate_sso.start("wiki", back, "s", challenge))).query))  # fmt: skip
    ok = app_gate_sso.finish("wiki", {"code": code["code"], "iss": ISS}, back, verifier)
    allowed["yes"] = False
    assert app_gate_sso.check(ok["token"]) is None
    allowed["yes"] = True
    assert app_gate_sso.check(ok["token"]) is None  # its chain ended: a new sign-in is needed


def test_settings_does_not_list_or_change_the_gates_client(provider, monkeypatch):
    from backend.main import app

    app_gate_sso.start("wiki", f"http://{HOME}{g.BACK}", "s", g.pkce_pair()[1])
    client = app_gate_sso.client_of("wiki")
    assert client is not None
    tc = TestClient(app)
    token = tc.post("/api/auth/login", json={"username": "admin", "password": "admin"}).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    listed = tc.get("/api/sso-provider/clients", headers=h).json()["clients"]
    assert client["client_id"] not in [c["client_id"] for c in listed]
    for r in (
        tc.post(f"/api/sso-provider/clients/{client['client_id']}/secret", headers=h),
        tc.delete(f"/api/sso-provider/clients/{client['client_id']}", headers=h),
    ):
        assert r.status_code == 409 and r.json()["error"] == "gate_client"
    assert app_gate_sso.client_of("wiki") is not None


def test_the_route_takes_header_sign_in(provider, monkeypatch):
    from backend.main import app

    tc = TestClient(app)
    token = tc.post("/api/auth/login", json={"username": "admin", "password": "admin"}).json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    r = tc.put("/api/docker/apps/wiki/access", json={"mode": "home", "headers": False}, headers=h)
    assert r.status_code == 200 and r.json()["headers"] is False
    r = tc.put("/api/docker/apps/notes/access", json={"mode": "home", "headers": True}, headers=h)
    assert r.status_code == 400 and r.json()["error"] == "app_access_headers_need_gate"
    assert tc.get("/api/docker/apps/wiki/access", headers=h).json()["choices"]["headers"]["ok"] is True
