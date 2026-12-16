"""Per-app HTTPS names (mkt-q): an app's own name, off until turned on, refused when it clashes,
looked up only in Kiboto's own table, always behind the app's sign-in gate, and reachable only as
the app's own reach allows."""

from __future__ import annotations

import asyncio
import base64
import json

import pytest
from cryptography import x509

from backend.services import acme_dns, app_gate, app_names, app_names_store, ddns, firewall, local_tls, nas_name
from backend.services import app_access as aa
from backend.services import app_access_store as store
from tests.app_access_fakes import gated, row
from tests.test_acme_dns import FakeAcme

HOME = tuple(firewall.ipaddress.ip_network(n) for n in ("192.168.0.0/16", "fc00::/7"))


@pytest.fixture
def box(tmp_path, monkeypatch):
    calls: list = []
    rows = [
        row("mktq-photos", 2283),
        row("mktq-wiki", 3000),
        {**row("mktq-db", 5432), "primary_port": None},
        {**row("kiboto-id", 1411), "kiboto_own": True},
    ]
    gated(monkeypatch, tmp_path, rows, calls)
    monkeypatch.setattr(app_names_store, "STATE_FILE", str(tmp_path / "app_names.json"))
    monkeypatch.setattr(app_names, "nas_names", lambda: ["mynas", "oldnas"])
    monkeypatch.setattr(app_names, "acme_host", lambda: "")
    monkeypatch.setattr(app_names, "home_nets", lambda now=None: HOME)
    monkeypatch.setattr(nas_name, "ensure_soon", lambda: calls.append(["names"]))
    app_names.forget()
    yield calls
    app_names.forget()
    app_names._gates.clear()


def test_off_by_default_and_nothing_in_the_table(box):
    v = app_names.view("mktq-photos")
    assert v["on"] is False and v["label"] == "mktq-photos"
    assert v["addresses"][0].startswith(("https://mktq-photos-mynas.local", "http://mktq-photos-mynas.local"))
    assert app_names.table() == {} and app_names_store.local_labels("mynas") == [] and app_names.wanted() is False


def test_turned_on_it_answers_at_its_names_and_the_name_service_hears(box, monkeypatch):
    app_names.change("mktq-photos", True, "Photos", "admin")
    assert app_names.table() == {"photos-mynas.local": "mktq-photos"}
    assert app_names_store.local_labels("mynas") == ["photos-mynas"] and ["names"] in box
    assert any(c[0] == "audit" and c[1] == "app_names.change" for c in box)
    monkeypatch.setattr(app_names, "acme_host", lambda: "home.duckdns.org")
    app_names.forget()
    assert app_names.table()["photos.home.duckdns.org"] == "mktq-photos"
    assert app_names.view("mktq-photos")["addresses"][1].startswith("https://photos.home.duckdns.org")
    app_names.change("mktq-photos", False, "photos", "admin")
    assert app_names.table() == {} and app_names.wanted() is False


@pytest.mark.parametrize(
    ("label", "code"),
    [
        ("", "bad"),
        ("-x", "bad"),
        ("a.b", "bad"),
        ("x" * 33, "bad"),
        ("kiboto", "reserved"),
        ("www", "reserved"),
        ("mynas", "reserved"),
        ("oldnas", "reserved"),
        ("wiki", "taken"),
    ],
)
def test_names_that_clash_are_refused(box, label, code):
    app_names.change("mktq-wiki", False, "wiki", "admin")  # held while off
    with pytest.raises(app_names.AddressError) as e:
        app_names.change("mktq-photos", True, label, "admin")
    assert e.value.code == code
    assert "mktq-photos" not in app_names_store.read()


def test_the_nas_name_built_from_an_app_name_is_refused():
    assert app_names.refusal("a", "x", {}, ["nas"]) is None
    assert getattr(app_names.refusal("a", "x", {}, ["nas", "x-nas"]), "code", "") == "reserved"


def test_kibotos_own_parts_apps_without_a_page_and_missing_apps_are_refused(box):
    for app, code in (("kiboto-id", "kiboto"), ("mktq-db", "no_web"), ("mktq-gone", "missing")):
        with pytest.raises(app_names.AddressError) as e:
            app_names.change(app, True, "fine", "admin")
        assert e.value.code == code


def test_only_an_exact_name_from_the_table_picks_an_app(box):
    app_names.change("mktq-photos", True, "photos", "admin")

    def scope(host):
        return {"type": "http", "headers": [(b"host", host)]}

    assert app_names.table().get(app_names.host_of(scope(b"Photos-MyNas.local.:8082"))) == "mktq-photos"
    for other in (b"evil.photos-mynas.local", b"photos-mynas.local.evil", b"mynas.local", b"photos-mynas.local/x", b""):
        assert app_names.table().get(app_names.host_of(scope(other))) is None, other


def test_reach_follows_the_apps_own_reach(box):
    app_names.change("mktq-photos", True, "photos", "admin")
    assert app_names.may_reach("mktq-photos", "192.168.1.20") is True
    assert app_names.may_reach("mktq-photos", "::ffff:192.168.1.20") is True
    assert app_names.may_reach("mktq-photos", "203.0.113.9") is False
    assert app_names.may_reach("mktq-photos", "not an address") is False
    assert app_names.may_reach("mktq-photos", "100.101.102.103") is False  # home only: not the tailnet
    assert app_names.may_reach("mktq-photos", "fd7a:115c:a1e0::5") is False
    store.share("mktq-photos", {"mode": "admins"}, {}, False, None, "admin")
    aa.change("mktq-photos", "private", None, "admin")
    assert app_names.may_reach("mktq-photos", "100.101.102.103") is True


def _run(app, host, client):
    sent: list = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg):
        sent.append(msg)

    scope = {"type": "http", "method": "GET", "path": "/", "headers": [(b"host", host)], "client": (client, 5000)}
    asyncio.run(app(scope, receive, send))
    return sent


def test_the_layer_sends_a_name_to_its_gate_and_everything_else_to_kiboto(box, monkeypatch):
    app_names.change("mktq-photos", True, "photos", "admin")
    seen: list = []

    async def kiboto(scope, receive, send):
        seen.append(("kiboto", scope["headers"][0][1]))

    async def the_gate(scope, receive, send):
        seen.append(("gate", scope["headers"][0][1]))

    monkeypatch.setattr(app_names, "gate", lambda app: the_gate if app == "mktq-photos" else None)
    layer = app_names.ByName(kiboto)
    _run(layer, b"mynas.local", "203.0.113.9")
    _run(layer, b"photos-mynas.local", "192.168.1.20")
    refused = _run(layer, b"photos-mynas.local", "203.0.113.9")
    assert seen == [("kiboto", b"mynas.local"), ("gate", b"photos-mynas.local")]
    assert refused[0]["status"] == 403


def test_the_gate_by_name_keeps_cookies_to_its_own_name_and_its_scheme():
    gate = aa.gate_for("mktq-photos", app_names.GATE_PORT, home=True, by_name=True)
    assert gate.by_name and gate.home and gate.who().get("outside") is False
    assert app_gate.host_only("a=1; Domain=.mynas.local; Path=/; HttpOnly") == "a=1; Path=/; HttpOnly"

    class R:
        def __init__(self, scheme):
            self.url = type("U", (), {"scheme": scheme})()

    assert gate.scheme(R("https")) == "https" and gate.scheme(R("wss")) == "https" and gate.scheme(R("http")) == "http"
    made = app_names.gate("mktq-photos")
    assert app_names.gate("mktq-photos") is made
    app_names._gates.clear()


def test_the_name_service_and_the_certificate_carry_the_names_only_when_on(box, monkeypatch):
    monkeypatch.setattr(nas_name, "timemachine_shares", lambda: [])
    monkeypatch.setattr(nas_name, "serves_windows", lambda: False)
    cfg = {"name": "mynas", "previous": []}
    assert nas_name.responder_args(cfg, 8082)[1] == "mynas"  # nothing changes until a name is on
    assert "photos-mynas.local" not in local_tls.wanted_names()[0]
    app_names.change("mktq-photos", True, "photos", "admin")
    assert nas_name.responder_args(cfg, 8082)[1] == "mynas,photos-mynas"
    monkeypatch.setattr(nas_name, "config", lambda: {"name": "mynas", "previous": []})
    assert "photos-mynas.local" in local_tls.wanted_names()[0]


class WildAcme(FakeAcme):
    """The fake ACME server with a second authorization, for *.name."""

    def __init__(self):
        super().__init__()
        self.wild_done = False

    def __call__(self, method, url, headers, body):
        h = {"replay-nonce": "n1"}
        if method != "POST" or not url.endswith(("/order", "/authz/2", "/ch/2", "/fin")):
            return super().__call__(method, url, headers, body)
        prot, payload = self._verify(body)
        self.posts.append((url, payload, "kid" in prot))
        if url.endswith("/order"):
            want = [{"type": "dns", "value": "home.duckdns.org"}, {"type": "dns", "value": "*.home.duckdns.org"}]
            assert payload["identifiers"] == want
            authz = ["https://acme.test/authz/1", "https://acme.test/authz/2"]
            order = {"authorizations": authz, "finalize": "https://acme.test/fin"}
            return 201, json.dumps(order), {**h, "location": "https://acme.test/order/1"}
        if url.endswith("/authz/2"):
            ch = [{"type": "dns-01", "token": "tok2", "url": "https://acme.test/ch/2"}]
            return 200, json.dumps({"status": "valid" if self.wild_done else "pending", "challenges": ch}), h
        if url.endswith("/ch/2"):
            self.wild_done = True
            return 200, "{}", h
        csr = x509.load_der_x509_csr(base64.urlsafe_b64decode(payload["csr"] + "=="))
        names = csr.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        assert names.get_values_for_type(x509.DNSName) == ["home.duckdns.org", "*.home.duckdns.org"]
        return 200, json.dumps({"status": "processing"}), h


def test_lets_encrypt_covers_the_apps_names_once_one_is_on(tmp_path, monkeypatch):
    monkeypatch.setattr(acme_dns, "TLS_DIR", str(tmp_path / "tls"))
    monkeypatch.setattr(acme_dns, "STATE_FILE", str(tmp_path / "tls" / "state.json"))
    monkeypatch.setattr(ddns, "STATE_FILE", str(tmp_path / "ddns.json"))
    monkeypatch.setattr(acme_dns, "LE", WildAcme.D)
    ddns.save(True, "duckdns", "home", "duck-token")
    acme_dns.save(True, False)
    named = {"on": False}
    monkeypatch.setattr(app_names_store, "wanted", lambda: named["on"])
    st = acme_dns.state()
    st.update({"hostname": "home.duckdns.org", "not_after": 1e9 + 80 * 86400, "last_try": 1e9})
    acme_dns._save(st)
    assert acme_dns.renew_due(1e9 + 7200) is False  # no app named: nothing changes
    named["on"] = True
    assert acme_dns.renew_due(1e9 + 600) is False and acme_dns.renew_due(1e9 + 7200) is True
    calls: list = []

    def http(method, url, headers, body):
        calls.append("clear" if "clear=true" in url else "set")
        return 200, "OK"

    st = acme_dns.issue(now=1e9 + 7200, http3=WildAcme(), http=http, sleep=lambda s: None)
    assert st["last_error"] == "" and st["wildcard"] is True
    assert calls == ["set", "clear", "set", "clear"]  # one TXT value at a time
    assert acme_dns.renew_due(1e9 + 3 * 86400) is False


def test_the_web_port_serves_lets_encrypt_for_one_label_under_its_name_only():
    from backend import web_front

    picked: list = []

    class Ctx:
        def __init__(self, *a):
            self.sni_callback = None

        def load_cert_chain(self, *a):
            pass

        def set_alpn_protocols(self, *a):
            pass

    real = web_front._server_context
    try:
        made: list = []
        web_front._server_context = lambda c, k: made.append(Ctx()) or made[-1]  # type: ignore[assignment]
        contexts = web_front.Contexts()
        assert contexts.load("c", "k", ("ac", "ak", "home.duckdns.org"), wild=True)
        pick = made[0].sni_callback
        for name in ("home.duckdns.org", "photos.home.duckdns.org", "a.b.home.duckdns.org", "evilhome.duckdns.org"):
            obj = type("S", (), {"context": None})()
            pick(obj, name, None)
            picked.append(obj.context is made[1])
    finally:
        web_front._server_context = real  # type: ignore[assignment]
    assert picked == [True, True, False, False]


def test_the_routes_are_for_administrators_and_say_why_a_name_is_refused(client, auth_headers, box):
    from backend.users_db import create_user

    path = "/api/docker/apps/mktq-photos/address"
    assert client.get(path, headers=auth_headers).json()["on"] is False
    res = client.put(path, json={"on": True, "label": "kiboto"}, headers=auth_headers)
    assert res.status_code == 400 and res.json()["error"] == "app_name_reserved"
    res = client.put(path, json={"on": True, "label": "photos"}, headers=auth_headers)
    assert res.status_code == 200 and res.json()["on"] is True
    res = client.put("/api/docker/apps/mktq-wiki/address", json={"on": True, "label": "photos"}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "app_name_taken"
    create_user("mktq_adult", "mktq_adult", "GoodPass123!", role_id="app_operator")
    tok = client.post("/api/auth/login", json={"username": "mktq_adult", "password": "GoodPass123!"}).json()["token"]
    other = {"Authorization": f"Bearer {tok}"}
    assert client.get(path, headers=other).status_code == 403
    assert client.put(path, json={"on": False, "label": "photos"}, headers=other).status_code == 403
