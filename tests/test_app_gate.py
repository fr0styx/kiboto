"""Per-app access, "Public link": Kiboto's sign-in stands in front of the app (app_gate.py).

Nothing reaches the app without a gate session; the session comes only from Kiboto's own sign-in;
Kiboto's cookies and the gate's never reach the app; the gate's own pages never reach it either."""

import http.server
import json
import socket
import threading

import pytest
from starlette.testclient import TestClient

from backend.services import app_gate as g

HOST = "nas.example-tailnet.ts.net:10000"


class _Upstream(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def _answer(self):
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        _Upstream.seen.append({"path": self.path, "method": self.command, "headers": dict(self.headers), "body": body})
        out = json.dumps({"path": self.path}).encode()
        self.send_response(200 if not self.path.startswith("/go") else 302)
        if self.path.startswith("/go"):
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/landed")
        self.send_header("Content-Type", "application/json")
        self.send_header("Set-Cookie", "kiboto_session=stolen; Path=/")
        self.send_header("Set-Cookie", "appcookie=1; Path=/")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = do_PUT = _answer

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


class _Kiboto:
    """Kiboto's side, as the gate sees it through Hooks."""

    def __init__(self):
        self.revoked = []
        self.valid = {"tok-alice": {"username": "alice", "scopes": ["system:config"]}}
        self.answer = {"status": "ok", "token": "tok-alice", "user": self.valid["tok-alice"]}
        self.forms = []

    def hooks(self):
        return g.Hooks(
            sign_in=lambda form: self.forms.append(form) or self.answer,
            session=lambda token: self.valid.get(token),
            revoke=self.revoked.append,
            may_open=lambda user, who: who == "everyone" or "system:config" in (user.get("scopes") or []),
            text=lambda key, default, params, lang: default.replace("{app}", str(params.get("app", ""))),
        )


@pytest.fixture
def kiboto():
    return _Kiboto()


def _client(kiboto, port, who="admins", target=True, app="jellyfin", funnel=10000):
    gate = g.GateApp(
        app=app,
        funnel_port=funnel,
        target=lambda: g.Target(port) if target else None,
        who=lambda: who,
        hooks=kiboto.hooks(),
        sessions=g.Sessions(),
    )
    return TestClient(gate.starlette(), base_url=f"https://{HOST}"), gate


def _sign_in(client, nxt="/"):
    return client.post(
        g.SIGN_IN,
        data={"username": "alice", "password": "Dummy-Other-77", "next": nxt},
        headers={"origin": f"https://{HOST}"},
        follow_redirects=False,
    )


def test_nothing_reaches_the_app_without_a_sign_in(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    page = client.get("/web/index.html", headers={"accept": "text/html"}, follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"].startswith(f"{g.SIGN_IN}?next=%2Fweb%2Findex.html")
    assert client.get("/api/items").status_code == 401
    assert client.post("/api/items", content=b"x").status_code == 401
    assert client.put("/api/items", content=b"x").status_code == 401
    assert _Upstream.seen == []


def test_a_sign_in_opens_the_app_and_kibotos_cookies_never_reach_it(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    res = _sign_in(client, "/web/")
    assert res.status_code == 303 and res.headers["location"] == "/web/"
    cookie = res.headers["set-cookie"]
    assert cookie.startswith("kiboto_gate_10000=") and "HttpOnly" in cookie and "Secure" in cookie
    assert kiboto.forms[0]["username"] == "alice"
    client.cookies.set("kiboto_session", "the-real-kiboto-session")  # remote access on :443 of the same name
    client.cookies.set("appcookie", "1")
    got = client.get("/web/?x=1", headers={"x-forwarded-for": "203.0.113.9"})
    assert got.status_code == 200 and got.json() == {"path": "/web/?x=1"}
    sent = {k.lower(): v for k, v in _Upstream.seen[-1]["headers"].items()}
    assert "kiboto_" not in sent.get("cookie", "") and "appcookie=1" in sent["cookie"]
    assert sent["host"] == HOST and sent["x-forwarded-proto"] == "https"
    # the app may not set Kiboto's cookies; its own pass
    set_cookies = got.headers.get_list("set-cookie")
    assert set_cookies == ["appcookie=1; Path=/"]


def test_the_gates_own_pages_never_reach_the_app(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    _sign_in(client)
    for path in (g.PREFIX, f"{g.PREFIX}/anything", f"{g.PREFIX}/sign-in"):
        client.get(path)
    assert _Upstream.seen == []


def test_a_wrong_password_or_too_many_tries_open_nothing(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    kiboto.answer = {"status": "refused", "reason": "wrong"}
    res = _sign_in(client)
    assert res.status_code == 401 and "Wrong user name or password." in res.text and "set-cookie" not in res.headers
    kiboto.answer = {"status": "refused", "reason": "busy"}
    assert _sign_in(client).status_code == 429
    assert client.get("/").status_code == 401 and _Upstream.seen == []


def test_an_empty_user_name_is_never_sent_to_kibotos_sign_in(kiboto, upstream):
    """Kiboto's sign-in takes an empty name as the built-in admin's."""
    client, _ = _client(kiboto, upstream.server_port)
    res = client.post(g.SIGN_IN, data={"username": " ", "password": "x"}, follow_redirects=False)
    assert res.status_code == 400 and kiboto.forms == []


def test_the_two_step_code_is_asked_for_and_then_opens_the_app(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    kiboto.answer = {"status": "code", "mfa_token": "mfa-1", "passkey_only": False}
    page = _sign_in(client)
    assert page.status_code == 200 and "name='mfa_token' value='mfa-1'" in page.text and "name='code'" in page.text
    kiboto.answer = {"status": "ok", "token": "tok-alice", "user": kiboto.valid["tok-alice"]}
    res = client.post(g.SIGN_IN, data={"mfa_token": "mfa-1", "code": "123456"}, follow_redirects=False)
    assert res.status_code == 303 and kiboto.forms[-1]["code"] == "123456"
    assert client.get("/").status_code == 200


def test_who_may_open_it_is_checked_and_a_refused_session_is_ended(kiboto, upstream):
    kiboto.valid["tok-bob"] = {"username": "bob", "scopes": ["files:read"]}
    kiboto.answer = {"status": "ok", "token": "tok-bob", "user": kiboto.valid["tok-bob"]}
    client, _ = _client(kiboto, upstream.server_port, who="admins")
    res = _sign_in(client)
    assert res.status_code == 403 and "may not open jellyfin" in res.text
    assert kiboto.revoked == ["tok-bob"] and _Upstream.seen == []
    everyone, _ = _client(kiboto, upstream.server_port, who="everyone")
    assert _sign_in(everyone).status_code == 303 and everyone.get("/").status_code == 200


def test_ending_the_kiboto_session_closes_the_app(kiboto, upstream, monkeypatch):
    client, _ = _client(kiboto, upstream.server_port)
    _sign_in(client)
    assert client.get("/").status_code == 200
    monkeypatch.setattr(g, "CHECK_EVERY", -1)
    kiboto.valid.pop("tok-alice")  # signed out in Settings, or the account was turned off
    assert client.get("/").status_code == 401
    assert kiboto.revoked == ["tok-alice"]


def test_a_session_for_one_app_does_not_open_another(kiboto, upstream):
    sessions = g.Sessions()
    token = sessions.new("jellyfin", "tok-alice", kiboto.valid["tok-alice"])
    assert sessions.get(token, "jellyfin", "admins", kiboto.hooks())
    assert sessions.get(token, "immich", "admins", kiboto.hooks()) is None


def test_a_form_from_another_site_is_refused(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    res = client.post(g.SIGN_IN, data={"username": "a", "password": "b"}, headers={"origin": "https://evil.example"})
    assert res.status_code == 403 and kiboto.forms == []


@pytest.mark.parametrize(
    "value,expected",
    [
        ("/web/", "/web/"),
        ("//evil.example/x", "/"),
        ("https://evil.example/", "/"),
        ("/\\evil.example", "/"),
        (f"{g.PREFIX}/sign-out", "/"),
        ("", "/"),
    ],
)
def test_after_signing_in_only_a_path_of_this_address_is_opened(value, expected):
    assert g.safe_next(value) == expected


def test_a_redirect_to_the_apps_own_address_stays_on_the_public_one(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    _sign_in(client)
    res = client.get("/go", follow_redirects=False)
    assert res.status_code == 302 and res.headers["location"] == "/landed"


def test_an_app_that_is_not_running_says_so_after_the_sign_in(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port, target=False)
    assert client.get("/").status_code == 401  # before the sign-in it says nothing about the app
    _sign_in(client)
    res = client.get("/")
    assert res.status_code == 502 and "jellyfin is not running right now." in res.text


def test_the_visitors_address_is_read_from_funnels_header_only_on_loopback():
    assert g.client_ip({"x-forwarded-for": "198.51.100.4"}, "127.0.0.1") == "198.51.100.4"
    assert g.client_ip({"x-forwarded-for": "198.51.100.4"}, "192.168.1.20") == "192.168.1.20"


def test_the_cookie_header_loses_kibotos_and_the_gates_cookies():
    header = "a=1; kiboto_session=s; kiboto_gate_443=x; kiboto_portal=p; old_one=z; b=2"
    assert g.strip_cookies(header, ("kiboto_", "old_one")) == "a=1; b=2"


def test_a_gate_listens_on_loopback_only_and_stopping_it_signs_everyone_out(kiboto, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free = s.getsockname()[1]
    monkeypatch.setitem(g.GATE_PORTS, 10000, free)
    gates = g.Gates()
    sessions = g.Sessions()
    gate = g.GateApp("jellyfin", 10000, lambda: None, lambda: "admins", kiboto.hooks(), sessions)
    sessions.new("jellyfin", "tok-alice", kiboto.valid["tok-alice"])
    gates.ensure(gate)
    try:
        assert gates.running(10000) == "jellyfin"
        server = gates._by_port[10000]._server
        assert all(sock.getsockname()[0] == "127.0.0.1" for srv in server.servers for sock in srv.sockets)
    finally:
        gates.stop(10000)
    assert gates.running(10000) == "" and kiboto.revoked == ["tok-alice"]


@pytest.fixture
def ws_upstream():
    """An app that answers WebSockets: it echoes, and says what Host and cookies it was sent."""
    import asyncio

    from websockets.asyncio.server import serve

    ready = threading.Event()
    box = {}

    async def echo(conn):
        req = conn.request.headers
        await conn.send(json.dumps({"host": req.get("Host"), "cookie": req.get("Cookie", "")}))
        async for msg in conn:
            await conn.send(msg)

    async def main():
        async with serve(echo, "127.0.0.1", 0) as server:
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


def test_websockets_need_the_sign_in_and_carry_the_visitors_host(kiboto, ws_upstream):
    from starlette.websockets import WebSocketDisconnect

    client, _ = _client(kiboto, ws_upstream)
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"wss://{HOST}/socket") as ws:
        ws.receive_text()  # closed before it opens: no session
    _sign_in(client)
    client.cookies.set("kiboto_session", "the-real-kiboto-session")
    with client.websocket_connect(f"wss://{HOST}/socket", headers={"origin": f"https://{HOST}"}) as ws:
        hello = json.loads(ws.receive_text())
        assert hello["host"] == HOST and "kiboto_" not in hello["cookie"]
        ws.send_text("ping")
        assert ws.receive_text() == "ping"
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect(f"wss://{HOST}/socket", headers={"origin": "https://evil.example"}) as ws,
    ):
        ws.receive_text()


def test_an_encoded_path_reaches_the_app_as_it_was_sent(kiboto, upstream):
    client, _ = _client(kiboto, upstream.server_port)
    _sign_in(client)
    assert client.get("/files/a%2Fb.txt").json() == {"path": "/files/a%2Fb.txt"}
    res = client.get("/%2Ekiboto/sign-in")  # the gate's own page, however it is spelled
    assert res.status_code == 200 and _Upstream.seen[-1]["path"] == "/files/a%2Fb.txt"


def _picked_hooks(kiboto, groups):
    """Kiboto's real who-check, with the groups read again at every recheck (as app_access does)."""
    from backend.services import app_access

    def session(token):
        user = kiboto.valid.get(token)
        return {**user, "groups": list(groups.get(user["username"], []))} if user else None

    hooks = kiboto.hooks()
    hooks.session = session
    hooks.may_open = app_access.may_open
    return hooks


def test_someone_outside_the_picked_people_and_groups_is_refused_and_signed_out(kiboto, upstream):
    kiboto.valid["tok-dan"] = {"id": "u-dan", "username": "dan", "scopes": [], "groups": ["office"]}
    kiboto.answer = {"status": "ok", "token": "tok-dan", "user": kiboto.valid["tok-dan"]}
    who = {"mode": "some", "people": ["u-ben"], "groups": ["family"]}
    gate = g.GateApp(
        "jellyfin", 10000, lambda: g.Target(upstream.server_port), lambda: who, _picked_hooks(kiboto, {}), g.Sessions()
    )
    client = TestClient(gate.starlette(), base_url=f"https://{HOST}")
    res = _sign_in(client)
    assert res.status_code == 403 and kiboto.revoked == ["tok-dan"] and _Upstream.seen == []


def test_taking_someone_out_of_the_group_closes_the_app_at_the_next_recheck(kiboto, upstream, monkeypatch):
    kiboto.valid["tok-cara"] = {"id": "u-cara", "username": "cara", "scopes": [], "groups": ["family"]}
    kiboto.answer = {"status": "ok", "token": "tok-cara", "user": kiboto.valid["tok-cara"]}
    groups = {"cara": ["family"]}
    who = {"mode": "some", "people": [], "groups": ["family"]}
    hooks = _picked_hooks(kiboto, groups)
    gate = g.GateApp("jellyfin", 10000, lambda: g.Target(upstream.server_port), lambda: who, hooks, g.Sessions())
    client = TestClient(gate.starlette(), base_url=f"https://{HOST}")
    assert _sign_in(client).status_code == 303
    assert client.get("/").status_code == 200
    groups["cara"] = []  # taken out of "family" on People
    assert client.get("/").status_code == 200  # within the 30 seconds the session still trusts
    monkeypatch.setattr(g, "CHECK_EVERY", -1)  # the recheck is due
    assert client.get("/").status_code == 401
    assert kiboto.revoked == ["tok-cara"]
    assert client.get("/").status_code == 401  # and the session is gone, not just refused once


def test_the_gate_pages_say_their_language(kiboto, upstream):
    """A11-UX-23: <html lang> names the visitor's language, so a screen reader reads the page in it."""
    client, _ = _client(kiboto, upstream.server_port)
    page = client.get(g.SIGN_IN, headers={"accept-language": "de-DE,de;q=0.9"})
    assert page.text.startswith("<!doctype html><html lang='de'>")
    assert client.get(g.SIGN_IN).text.startswith("<!doctype html><html lang='en'>")
    assert g._page("x", "", lang="xx' onload='y").body.startswith(b"<!doctype html><html lang='en'>")


def test_https_gate_rejects_http_origin_and_home_http_gate_rejects_https_origin(kiboto, upstream, ws_upstream):
    from starlette.websockets import WebSocketDisconnect

    # HTTPS gate (home=False): rejects http:// Origin on sign-in, sign-out, and WebSocket
    client, _ = _client(kiboto, upstream.server_port)
    assert (
        client.post(
            g.SIGN_IN, data={"username": "alice", "password": "pw"}, headers={"origin": f"http://{HOST}"}
        ).status_code
        == 403
    )
    assert _sign_in(client).status_code == 303
    assert client.post(g.SIGN_OUT, headers={"origin": f"http://{HOST}"}).status_code == 403
    ws_client, _ = _client(kiboto, ws_upstream)
    assert _sign_in(ws_client).status_code == 303
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        ws_client.websocket_connect(f"wss://{HOST}/socket", headers={"origin": f"http://{HOST}"}) as ws,
    ):
        ws.receive_text()
    assert exc.value.code == 4401

    # Home HTTP gate (home=True): accepts http:// Origin and rejects https:// Origin
    home_gate = g.GateApp(
        "jellyfin",
        47120,
        lambda: g.Target(upstream.server_port),
        lambda: "admins",
        kiboto.hooks(),
        g.Sessions(),
        home=True,
    )
    home_client = TestClient(home_gate.starlette(), base_url=f"http://{HOST}")
    assert (
        home_client.post(
            g.SIGN_IN, data={"username": "alice", "password": "pw"}, headers={"origin": f"https://{HOST}"}
        ).status_code
        == 403
    )
    assert (
        home_client.post(
            g.SIGN_IN,
            data={"username": "alice", "password": "pw"},
            headers={"origin": f"http://{HOST}"},
            follow_redirects=False,
        ).status_code
        == 303
    )


def test_open_websocket_closes_when_kiboto_session_is_revoked(kiboto, ws_upstream, monkeypatch):
    from starlette.websockets import WebSocketDisconnect

    monkeypatch.setattr(g, "CHECK_EVERY", 0.05)
    client, _ = _client(kiboto, ws_upstream)
    assert _sign_in(client).status_code == 303
    with client.websocket_connect(f"wss://{HOST}/socket", headers={"origin": f"https://{HOST}"}) as ws:
        assert json.loads(ws.receive_text())["host"] == HOST
        kiboto.valid.pop("tok-alice")
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
        assert exc.value.code == 4401
