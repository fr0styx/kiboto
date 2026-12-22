"""Desktop widgets that apps offer (mkt-o).

Off until an administrator allows the app; only people who may open the app get its widgets; the
frame's files come through Kiboto under a signed token, only from the widget's own folder, with no
header of the person's sent to the app and a sandbox policy on every answer. The fixture app is a
small web server on loopback serving tests/fixtures/app_widget."""

from __future__ import annotations

import functools
import http.server
import os
import threading
import uuid

import pytest

from backend.services import app_access as aa
from backend.services import app_access_store as store
from backend.services import app_widgets
from backend.users_db import create_user
from tests.app_access_fakes import gated, row

FIXTURE = os.path.join(os.path.dirname(__file__), "fixtures", "app_widget")
WIDGET = {"id": "queue", "title": "Queue", "path": "/kiboto-widget/index.html", "sizes": ["small", "medium"]}
CATALOG = [{"id": "mkto-queue", "name": "Queue app", "image": "example/mkto-queue:1", "widgets": [WIDGET]}]
ADMIN = {"id": "u-admin", "username": "admin", "scopes": ["*"], "groups": []}
KID = {"id": "u-mkto-kid", "username": "mkto-kid", "scopes": ["files:read"], "groups": []}


class _Quiet(http.server.SimpleHTTPRequestHandler):
    seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802 (http.server's name)
        _Quiet.seen.append(dict(self.headers))
        if self.path.startswith("/kiboto-widget/moved"):
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("Set-Cookie", "app_session=1")
        self.send_header("X-Frame-Options", "DENY")
        super().end_headers()


@pytest.fixture
def app_server():
    handler = functools.partial(_Quiet, directory=FIXTURE)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _Quiet.seen = []
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def box(tmp_path, monkeypatch, app_server):
    rows = [
        row("queue", app_server, image="example/mkto-queue:1"),
        row("plain", 8001, image="example/plain:1"),
        {**row("kiboto-own", 1411, image="example/mkto-queue:1"), "kiboto_own": True},
    ]
    gated(monkeypatch, tmp_path, rows, [])
    monkeypatch.setattr(app_widgets, "ALLOWED_FILE", str(tmp_path / "app_widgets.json"))
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: CATALOG)
    monkeypatch.setattr("backend.services.people_groups.list_groups", lambda: {})
    # Kiboto on the machine, the fixture app on the host's network: reached at its own port on loopback
    monkeypatch.setattr(
        app_widgets, "_docker", lambda: [{"Names": ["/queue"], "NetworkSettings": {"Networks": {"host": {}}}}]
    )
    monkeypatch.setattr(app_widgets, "_me", lambda: None)
    app_widgets._BASES.clear()
    return rows


def test_nothing_shows_until_an_administrator_allows_the_app(box):
    assert app_widgets.available(ADMIN, box) == []
    assert app_widgets.offered(box) == [{"app": "queue", "widgets": ["Queue"], "allowed": False}]
    app_widgets.set_allowed("queue", True)
    (w,) = app_widgets.available(ADMIN, box)
    assert (w["app"], w["id"], w["title"], w["sizes"]) == ("queue", "queue", "Queue", ["small", "medium"])
    assert w["url"].startswith("/api/app-widgets/f/") and w["url"].endswith("/index.html")
    app_widgets.set_allowed("queue", False)
    assert app_widgets.available(ADMIN, box) == [] and app_widgets.allowed() == set()


def test_only_people_who_may_open_the_app_get_its_widgets(box):
    app_widgets.set_allowed("queue", True)
    assert app_widgets.available(KID, box) == []
    store.share("queue", {"mode": "everyone"}, {}, False, None, "admin")
    assert [w["app"] for w in app_widgets.available(KID, box)] == ["queue"]


def test_a_stopped_app_offers_no_widget(box):
    app_widgets.set_allowed("queue", True)
    box[0]["state"] = "exited"
    assert app_widgets.available(ADMIN, box) == []


@pytest.mark.parametrize(
    "bad",
    [
        {**WIDGET, "path": "/a/../b.html"},
        {**WIDGET, "path": "http://elsewhere/x"},
        {**WIDGET, "path": "//elsewhere/x"},
        {**WIDGET, "id": "Bad Id"},
        {**WIDGET, "title": "  "},
        {**WIDGET, "sizes": ["huge"]},
        {**WIDGET, "sizes": "small"},
        "not a widget",
    ],
)
def test_a_catalog_entry_names_widgets_it_may_name(bad):
    assert app_widgets.declared({"widgets": [bad]}) == []


def test_the_declaration_is_tidied():
    entry = {"widgets": [{**WIDGET, "title": " Queue   now ", "sizes": ["medium", "huge", "medium"]}] * 6}
    (w,) = app_widgets.declared(entry)  # the same id once
    assert w == {"id": "queue", "title": "Queue now", "path": "/kiboto-widget/index.html", "sizes": ["medium"]}
    assert app_widgets.declared({"widgets": [{k: v for k, v in WIDGET.items() if k != "sizes"}]})[0]["sizes"] == [
        "small"
    ]
    assert app_widgets.declared(None) == [] and app_widgets.declared({"widgets": "x"}) == []


def test_a_widget_may_name_its_title_in_kibotos_languages():
    # widgets-1: the desktop shows these in the person's language, the widget's own title otherwise
    titles = {"de": "  Warteschlange ", "zh-CN": "队列", "ZH": "second", "nl": "Wachtrij", "fr": "", "es": 7, "x": "y"}
    (w,) = app_widgets.declared({"widgets": [{**WIDGET, "titles": titles}]})
    assert w["titles"] == {"de": "Warteschlange", "zh": "队列"}
    (w,) = app_widgets.declared({"widgets": [{**WIDGET, "titles": {"de": "x" * 60}}]})
    assert w["titles"] == {"de": "x" * 40}
    for none in ({"nl": "Wachtrij"}, "Warteschlange", ["de"], None):
        assert "titles" not in app_widgets.declared({"widgets": [{**WIDGET, "titles": none}]})[0]


def test_the_titles_reach_the_person(box, monkeypatch):
    catalog = [{**CATALOG[0], "widgets": [{**WIDGET, "titles": {"de": "Warteschlange"}}]}]
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: catalog)
    app_widgets.set_allowed("queue", True)
    (w,) = app_widgets.available(ADMIN, box)
    assert (w["title"], w["titles"]) == ("Queue", {"de": "Warteschlange"})
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", lambda: CATALOG)
    assert "titles" not in app_widgets.available(ADMIN, box)[0]


def test_a_token_opens_only_what_it_names_until_it_runs_out():
    tok = app_widgets.mint("queue", "queue", "/kiboto-widget/", "u-admin", now=1000)
    assert app_widgets.opened(tok, now=1000) == {
        "app": "queue",
        "id": "queue",
        "base": "/kiboto-widget/",
        "user_id": "u-admin",
    }
    assert app_widgets.opened(tok, now=1000 + app_widgets.TOKEN_SECS + 1) is None
    body, _, mac = tok.partition(".")
    assert app_widgets.opened(body + "." + ("0" * len(mac)), now=1000) is None
    assert app_widgets.opened("x" * 2000 + "." + mac, now=1000) is None
    other = app_widgets.mint("other", "queue", "/kiboto-widget/", "u-admin", now=1000).partition(".")[0]
    assert app_widgets.opened(other + "." + mac, now=1000) is None  # a body swapped under the mac
    assert app_widgets.opened("", now=1000) is None


@pytest.mark.parametrize("sub", ["index.html", "data.json", "img/a.png", ""])
def test_files_under_the_widget_folder(sub):
    assert app_widgets.sub_ok(sub)


@pytest.mark.parametrize("sub", ["../secret.txt", "a/../../x", "/etc/passwd", "a//b", "a\\b", "x?y", "./a"])
def test_no_way_out_of_the_widget_folder(sub):
    assert not app_widgets.sub_ok(sub)


def test_the_policy_keeps_the_frame_to_its_own_token():
    pol = app_widgets.frame_policy("https://nas.example:8443", "tok")
    assert pol.startswith("sandbox allow-scripts;") and "allow-same-origin" not in pol
    assert "connect-src https://nas.example:8443/api/app-widgets/f/tok/" in pol and "form-action 'none'" in pol
    assert "connect-src 'self'" in app_widgets.frame_policy("http://bad host;x", "tok")
    assert app_widgets.answer_type("text/html; charset=UTF-8") == "text/html; charset=utf-8"
    assert app_widgets.answer_type("text/html\r\nX-Evil: 1") == "application/octet-stream"


# --- through the API ------------------------------------------------------------------------------


@pytest.fixture
def signed_in(client, box):
    r = client.post("/api/auth/login", json={"password": "admin"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _frame(client, headers, sub="index.html"):
    url = client.get("/api/app-widgets", headers=headers).json()["widgets"][0]["url"]
    return client.get(url.rsplit("/", 1)[0] + "/" + sub, headers={"Cookie": "kiboto_session=abc"})


def test_the_frame_comes_from_the_app_sandboxed_and_without_the_session(client, signed_in):
    body = client.get("/api/app-widgets", headers=signed_in).json()
    assert body["widgets"] == [] and body["offered"][0]["allowed"] is False
    r = client.put("/api/app-widgets/allowed/queue", json={"allowed": True}, headers=signed_in)
    assert r.status_code == 200 and r.json() == {"app": "queue", "allowed": True}
    page = _frame(client, signed_in)
    assert page.status_code == 200 and "in the queue" in page.text
    assert page.headers["content-security-policy"].startswith("sandbox allow-scripts;")
    assert "set-cookie" not in page.headers and page.headers["cache-control"] == "no-store"
    assert page.headers["x-frame-options"] == "SAMEORIGIN"  # Kiboto's own, not the app's DENY
    data = _frame(client, signed_in, "data.json")
    assert data.json() == {"queued": 3} and data.headers["access-control-allow-origin"] == "*"
    sent = {k.lower() for h in _Quiet.seen for k in h}
    assert not sent & {"cookie", "authorization"}
    assert _frame(client, signed_in, "../secret.txt").status_code == 404
    assert _frame(client, signed_in, "moved").status_code == 502
    assert _frame(client, signed_in, "nothing.html").status_code == 404


def test_the_frame_closes_when_the_app_is_taken_away_or_stops(client, signed_in):
    client.put("/api/app-widgets/allowed/queue", json={"allowed": True}, headers=signed_in)
    url = client.get("/api/app-widgets", headers=signed_in).json()["widgets"][0]["url"]
    box_row = aa._containers()[0]
    box_row["state"] = "exited"
    aa._TARGETS.clear()
    assert client.get(url).status_code == 503
    client.put("/api/app-widgets/allowed/queue", json={"allowed": False}, headers=signed_in)
    assert client.get(url).status_code == 403
    assert client.get(url.replace("/f/", "/f/x")).status_code == 404


def test_only_an_administrator_allows_and_only_an_app_that_offers_widgets(client, signed_in):
    assert client.put("/api/app-widgets/allowed/plain", json={"allowed": True}, headers=signed_in).status_code == 404
    assert client.put("/api/app-widgets/allowed/bad name", json={"allowed": True}, headers=signed_in).status_code in (
        400,
        404,
    )
    name = f"mkto-{uuid.uuid4().hex[:8]}"
    create_user(name, name, "GoodPass123!", role_id="kid")
    r = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"})
    kid = {"Authorization": f"Bearer {r.json()['token']}"}
    assert client.put("/api/app-widgets/allowed/queue", json={"allowed": True}, headers=kid).status_code == 403
    assert client.get("/api/app-widgets", headers=kid).json() == {
        "widgets": [],
        "offered": [],
        "sizes": app_widgets.SIZES,
    }


# --- where Kiboto reaches the app -----------------------------------------------------------------

BRIDGE_APP = {
    "Names": ["/queue"],
    "Ports": [{"PrivatePort": 80, "PublicPort": 18080, "Type": "tcp"}],
    "NetworkSettings": {"Networks": {"kiboto_default": {"IPAddress": "192.0.2.9", "Gateway": "192.0.2.1"}}},
}
BRIDGE_ROW = {
    **row("queue", 18080, image="example/mkto-queue:1"),
    "ports": [{"public_port": 18080, "private_port": 80, "type": "tcp", "ip": "0.0.0.0"}],
}
GRANT = {"app": "queue", "id": "queue", "base": "/kiboto-widget/", "user_id": "u-admin"}


@pytest.fixture
def bridged(tmp_path, monkeypatch):
    gated(monkeypatch, tmp_path, [BRIDGE_ROW], [])
    app_widgets._BASES.clear()
    yield monkeypatch
    app_widgets._BASES.clear()


def test_kiboto_in_a_container_reaches_the_app_on_the_network_it_shares(bridged):
    """Companion: Kiboto on a bridge network beside the app reaches its address there, at the web
    port inside the container, as Jellyfin and the other apps are reached (api_base)."""
    me = {"NetworkSettings": {"Networks": {"kiboto_default": {"IPAddress": "192.0.2.5", "Gateway": "192.0.2.1"}}}}
    bridged.setattr(app_widgets, "_docker", lambda: [BRIDGE_APP])
    bridged.setattr(app_widgets, "_me", lambda: me)
    assert app_widgets.upstream(GRANT, "index.html", "") == "http://192.0.2.9:80/kiboto-widget/index.html"


def test_on_another_network_kiboto_goes_through_the_published_port(bridged):
    me = {"NetworkSettings": {"Networks": {"bridge": {"IPAddress": "192.0.2.70", "Gateway": "192.0.2.65"}}}}
    bridged.setattr(app_widgets, "_docker", lambda: [BRIDGE_APP])
    bridged.setattr(app_widgets, "_me", lambda: me)
    assert app_widgets.upstream(GRANT, "data.json", "") == "http://192.0.2.65:18080/kiboto-widget/data.json"


def test_no_address_no_frame(bridged):
    me = {"NetworkSettings": {"Networks": {"other": {"IPAddress": "192.0.2.70"}}}}  # no gateway, nothing shared
    bridged.setattr(app_widgets, "_docker", lambda: [{**BRIDGE_APP, "Ports": []}])
    bridged.setattr(app_widgets, "_me", lambda: me)
    assert app_widgets.upstream(GRANT, "index.html", "") is None
    bridged.setattr(app_widgets, "_docker", lambda: [])  # Docker doesn't list it
    assert app_widgets.upstream(GRANT, "index.html", "") is None


@pytest.mark.parametrize(
    ("sub", "query"),
    [
        ("@192.0.2.66:9/x", ""),
        (":9/x", ""),
        ("x?y#@192.0.2.66", ""),
        ("//192.0.2.66:9/x", ""),
        ("%2F%2F192.0.2.66/x", ""),
        ("\\\\192.0.2.66/x", ""),
        ("index.html", "a=1&b=@192.0.2.66:9#x"),
    ],
)
def test_a_widget_path_cannot_change_host_or_port(bridged, sub, query):
    from urllib.parse import urlsplit

    me = {"NetworkSettings": {"Networks": {"kiboto_default": {"IPAddress": "192.0.2.5"}}}}
    bridged.setattr(app_widgets, "_docker", lambda: [BRIDGE_APP])
    bridged.setattr(app_widgets, "_me", lambda: me)
    url = app_widgets.upstream(GRANT, sub, query)
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.fragment) == ("http", "192.0.2.9:80", "")
    assert parts.path.startswith("/kiboto-widget/")
    for odd in ("/x", "/../x", "/@x"):  # an odd folder in the grant itself still can't leave the app
        assert urlsplit(app_widgets.upstream({**GRANT, "base": odd + "/"}, sub, query)).netloc == "192.0.2.9:80"
