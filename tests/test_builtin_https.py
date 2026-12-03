"""Built-in HTTPS: the machine's own certificate authority and certificate, and the web port that
answers HTTPS and plain HTTP side by side (with plain requests from other machines sent to https)."""

import asyncio
import datetime as dt
import ipaddress
import os
import socket
import ssl
import stat
import threading
import time

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from backend import web_front
from backend.services import local_tls

WANTED = (["kiboto.local", "localhost", "nas.local"], ["127.0.0.1", "192.168.1.20"])


def _cert(path):
    with open(path, "rb") as f:
        return x509.load_pem_x509_certificate(f.read())


# --- the authority and the certificate -----------------------------------------------------------


def test_the_authority_and_certificate_are_made_once_with_tight_files(tmp_path):
    base = str(tmp_path / "local")
    out = local_tls.ensure(base, wanted=WANTED)
    assert out["changed"] is True and out["cert"].endswith("server.crt")
    assert stat.S_IMODE(os.stat(base).st_mode) == 0o700
    for key in ("ca.key", "server.key"):
        assert stat.S_IMODE(os.stat(os.path.join(base, key)).st_mode) == 0o600
    ca = _cert(os.path.join(base, "ca.crt"))
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca is True
    server = _cert(out["cert"])
    assert server.issuer == ca.subject
    assert (server.not_valid_after_utc - server.not_valid_before_utc).days <= 397  # browsers' limit
    san = server.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert set(san.get_values_for_type(x509.DNSName)) == set(WANTED[0])
    assert {str(a) for a in san.get_values_for_type(x509.IPAddress)} == set(WANTED[1])
    assert local_tls.ensure(base, wanted=WANTED)["changed"] is False  # nothing to do the second time


def test_the_authority_vouches_for_home_network_names_only(tmp_path):
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=WANTED)
    ca = _cert(os.path.join(base, "ca.crt"))
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical is True
    dns = {g.value for g in nc.value.permitted_subtrees if isinstance(g, x509.DNSName)}
    assert {"local", "lan", "internal", "home.arpa", "localhost"} <= dns
    nets = {g.value for g in nc.value.permitted_subtrees if isinstance(g, x509.IPAddress)}
    assert ipaddress.ip_network("192.168.0.0/16") in nets and ipaddress.ip_network("8.0.0.0/8") not in nets


def test_public_names_and_addresses_are_left_out():
    assert local_tls.allowed_name("kiboto.local", "nas") and local_tls.allowed_name("nas", "nas")
    assert not local_tls.allowed_name("example.com", "nas") and not local_tls.allowed_name("bank.com.local.evil", "nas")
    assert local_tls.allowed_ip("192.168.1.2") and local_tls.allowed_ip("fe80::1%eth0")
    assert not local_tls.allowed_ip("8.8.8.8") and not local_tls.allowed_ip("2001:4860::1")


def test_a_new_address_or_a_near_end_makes_it_again_with_the_same_authority(tmp_path):
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=WANTED)
    ca_before = _cert(os.path.join(base, "ca.crt")).fingerprint(hashes.SHA256())
    first = _cert(os.path.join(base, "server.crt")).serial_number
    out = local_tls.ensure(base, wanted=(WANTED[0], [*WANTED[1], "10.0.0.9"]))
    assert out["changed"] is True and _cert(out["cert"]).serial_number != first
    later = time.time() + 370 * 86400  # 20 days left: made again
    assert local_tls.ensure(base, now=later, wanted=(WANTED[0], [*WANTED[1], "10.0.0.9"]))["changed"] is True
    assert _cert(os.path.join(base, "ca.crt")).fingerprint(hashes.SHA256()) == ca_before  # still trusted


def test_a_disk_that_cant_be_written_leaves_https_off(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    out = local_tls.ensure(str(blocker / "local"), wanted=WANTED)
    assert out.get("error") and out["cert"] == ""


def test_the_status_shows_names_and_the_authority_without_keys(tmp_path):
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=WANTED)
    st = local_tls.status(base)
    assert st["ready"] is True and "kiboto.local" in st["names"] and st["redirect"] is True
    assert st["ca_name"].startswith("Kiboto ") and len(st["ca_fingerprint"]) == 95
    assert "PRIVATE" not in repr(st)
    assert local_tls.set_redirect(False, base)["redirect"] is False


# --- the web port: TLS and plain side by side ----------------------------------------------------


async def _app(scope, receive, send):
    assert scope["type"] == "http"
    if scope["path"] == "/stream":
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/event-stream")]})
        for i in range(3):
            await send({"type": "http.response.body", "body": f"data: {i}\n\n".encode(), "more_body": True})
            await asyncio.sleep(0.01)
        await send({"type": "http.response.body", "body": b""})
        return
    body = scope["scheme"].encode()
    await send(
        {"type": "http.response.start", "status": 200, "headers": [(b"content-length", str(len(body)).encode())]}
    )
    await send({"type": "http.response.body", "body": body})


@pytest.fixture
def port(tmp_path):
    """The real listener on a loopback port, with uvicorn's own protocol, in a thread of its own."""
    import uvicorn
    from uvicorn.server import ServerState

    base = str(tmp_path / "local")
    made = local_tls.ensure(base, wanted=WANTED)
    contexts = web_front.Contexts()
    assert contexts.load(made["cert"], made["key"])
    cfg = uvicorn.Config(web_front.RedirectToHttps(_app), lifespan="off", log_level="warning", proxy_headers=False)
    cfg.load()
    state = ServerState()
    loop = asyncio.new_event_loop()
    sock = web_front.bind("127.0.0.1", 0)
    holder = {}

    def run():
        asyncio.set_event_loop(loop)

        def create_protocol(_loop=None):
            return cfg.http_protocol_class(config=cfg, server_state=state, app_state={}, _loop=_loop)

        listener = web_front.DualListener(sock, create_protocol, contexts)
        holder["l"] = listener
        loop.call_soon(listener.start)
        loop.run_forever()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    time.sleep(0.2)
    yield sock.getsockname()[1], os.path.join(base, "ca.crt")
    loop.call_soon_threadsafe(holder["l"].close)
    loop.call_soon_threadsafe(loop.stop)
    t.join(2)


def _get(port, path="/", tls_ca=None, host="kiboto.local"):
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    conn = raw
    if tls_ca:
        ctx = ssl.create_default_context(cafile=tls_ca)
        conn = ctx.wrap_socket(raw, server_hostname=host)
    conn.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
    data = b""
    while chunk := conn.recv(65536):
        data += chunk
    conn.close()
    return data


def test_a_tls_connection_trusting_the_authority_gets_https(port):
    p, ca = port
    data = _get(p, tls_ca=ca)
    assert data.startswith(b"HTTP/1.1 200") and data.endswith(b"https")


def test_a_plain_connection_on_the_same_port_gets_http(port):
    p, _ca = port
    data = _get(p)
    assert data.startswith(b"HTTP/1.1 200") and data.endswith(b"http")  # loopback: never sent on


def test_an_ip_address_is_covered_too(port):
    p, ca = port
    ctx = ssl.create_default_context(cafile=ca)
    with ctx.wrap_socket(socket.create_connection(("127.0.0.1", p), timeout=5), server_hostname="127.0.0.1") as s:
        assert s.version() in ("TLSv1.2", "TLSv1.3")


def test_a_stream_passes_through_tls(port):
    p, ca = port
    data = _get(p, "/stream", tls_ca=ca)
    assert b"data: 0" in data and b"data: 2" in data


def test_a_name_the_certificate_does_not_cover_is_refused(port):
    p, ca = port
    with pytest.raises(ssl.SSLCertVerificationError):
        _get(p, tls_ca=ca, host="example.com")


def test_a_connection_that_never_speaks_is_closed(port, monkeypatch):
    p, _ca = port
    s = socket.create_connection(("127.0.0.1", p), timeout=5)
    s.close()  # closed before a byte: nothing breaks for the next one
    assert _get(p).startswith(b"HTTP/1.1 200")


@pytest.fixture
def small_port(monkeypatch, request):
    """The listener with room for four silent connections, the last two of them briefly."""
    monkeypatch.setattr(web_front, "MAX_WAITING", 4)
    monkeypatch.setattr(web_front, "BUSY_WAITING", 2)
    monkeypatch.setattr(web_front, "PEEK_BUSY_SECS", 0.3)
    return request.getfixturevalue("port")


def test_connections_that_never_speak_cant_hold_the_port(small_port):
    p, _ca = small_port
    silent = [socket.create_connection(("127.0.0.1", p), timeout=5) for _ in range(6)]
    try:
        # the third and fourth were given only a moment once two were already waiting
        silent[2].settimeout(3)
        t0 = time.monotonic()
        assert silent[2].recv(1) == b""
        assert time.monotonic() - t0 < 2.5
        # the first two still wait their full time, and a browser that speaks is still served
        assert _get(p).startswith(b"HTTP/1.1 200")
        silent[0].settimeout(0.2)
        with pytest.raises(socket.timeout):
            silent[0].recv(1)
    finally:
        for s in silent:
            s.close()


# --- the redirect ---------------------------------------------------------------------------------


BROWSER = (b"accept", b"text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8")


def _scope(client=("192.168.1.50", 5000), path="/", headers=None, scheme="http", method="GET", accept=BROWSER):
    hs = [*([accept] if accept else []), (b"host", b"kiboto.local:8082"), *(headers or [])]
    return {
        "type": "http",
        "scheme": scheme,
        "method": method,
        "path": path,
        "query_string": b"a=1",
        "client": client,
        "headers": hs,
    }


@pytest.fixture
def tls_on(monkeypatch):
    monkeypatch.setattr(web_front, "serving_tls", lambda: True)
    web_front.set_redirect(True)
    yield
    web_front.set_redirect(True)


def test_a_plain_request_from_another_machine_goes_to_https(tls_on):
    assert web_front.redirect_target(_scope()) == "https://kiboto.local:8082/?a=1"


def test_a_navigation_without_html_in_accept_still_goes_to_https(tls_on):
    nav = _scope(accept=None, headers=[(b"sec-fetch-mode", b"navigate")])
    assert web_front.redirect_target(nav) == "https://kiboto.local:8082/?a=1"


@pytest.mark.parametrize(
    "scope",
    [
        _scope(accept=(b"accept", b"*/*")),  # curl, the image checks, a script
        _scope(accept=None),
        _scope(accept=(b"accept", b"application/json"), path="/api/users"),  # an app or integration
        _scope(method="POST", path="/api/auth/login"),  # signing in from a script keeps working
        _scope(method="PUT"),
    ],
)
def test_only_a_browser_opening_a_page_is_sent_on(tls_on, scope):
    assert web_front.redirect_target(scope) == ""


@pytest.mark.parametrize(
    "scope",
    [
        _scope(client=("127.0.0.1", 1)),  # the front panel, the machine's own calls
        _scope(client=("::1", 1)),
        _scope(path="/api/health"),
        _scope(path="/.well-known/acme-challenge/x"),
        _scope(headers=[(b"authorization", b"Bearer abc")]),  # a script with a token
        _scope(headers=[(b"x-forwarded-for", b"1.2.3.4")]),  # through a proxy
        _scope(scheme="https"),
        _scope(headers=[(b"host", b"evil.com/x")]),
    ],
)
def test_what_stays_plain(tls_on, scope):
    if scope["headers"][-1][0] == b"host":
        scope["headers"] = [BROWSER, scope["headers"][-1]]  # a browser, with only the bad host
    assert web_front.redirect_target(scope) == ""


def test_the_redirect_can_be_switched_off(tls_on):
    web_front.set_redirect(False)
    assert web_front.redirect_target(_scope()) == ""


def test_no_redirect_while_tls_is_not_served():
    assert web_front.serving_tls() is False
    assert web_front.redirect_target(_scope()) == ""


def test_the_redirect_answer_is_temporary_and_not_cached(tls_on):
    sent = []

    async def app(scope, receive, send):  # never reached
        raise AssertionError

    async def send(msg):
        sent.append(msg)

    asyncio.run(web_front.RedirectToHttps(app)(_scope(), None, send))
    assert sent[0]["status"] == 307 and (b"cache-control", b"no-store") in sent[0]["headers"]


# --- Let's Encrypt's certificate for its own name -------------------------------------------------


def _self_signed(tmp_path, name):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    c, k = tmp_path / "acme.pem", tmp_path / "acme.key"
    c.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return str(c), str(k)


def test_the_lets_encrypt_name_gets_its_certificate_by_sni(tmp_path):
    made = local_tls.ensure(str(tmp_path / "local"), wanted=WANTED)
    acme_cert, acme_key = _self_signed(tmp_path, "nas.example.org")
    contexts = web_front.Contexts()
    assert contexts.load(made["cert"], made["key"], (acme_cert, acme_key, "nas.example.org"))
    assert contexts.acme_host == "nas.example.org"

    def served(name):
        server_ctx = contexts.get()
        client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client_ctx.check_hostname, client_ctx.verify_mode = False, ssl.CERT_NONE
        a, b = socket.socketpair()
        srv = server_ctx.wrap_socket(a, server_side=True, do_handshake_on_connect=False)
        cli = client_ctx.wrap_socket(b, server_hostname=name, do_handshake_on_connect=False)
        t = threading.Thread(target=srv.do_handshake)
        t.start()
        cli.do_handshake()
        t.join()
        der = cli.getpeercert(binary_form=True)
        cli.close(), srv.close()
        return x509.load_der_x509_certificate(der).subject.rfc4514_string()

    assert served("nas.example.org") == "CN=nas.example.org"
    assert served("kiboto.local") == "CN=kiboto.local"


def test_no_hsts_for_the_machines_own_names(monkeypatch):
    monkeypatch.setattr(web_front.CONTEXTS, "acme_host", "nas.example.org")
    for host in ("kiboto.local", "kiboto.local:8082", "192.168.1.20:8082", "[fe80::1]:8082", "nas", "nas.lan"):
        assert web_front.local_name(host) is True, host
    for host in ("nas.example.org", "nas.example.org:8443", "files.mydomain.net"):
        assert web_front.local_name(host) is False, host


# --- the routes -----------------------------------------------------------------------------------


@pytest.fixture
def made(tmp_path, monkeypatch):
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=WANTED)
    monkeypatch.setattr(local_tls, "LOCAL_DIR", base)
    return base


def test_the_authority_download_needs_sign_in(client, auth_headers, made):
    cookies = dict(client.cookies)
    client.cookies.clear()  # signing in for the token left a session cookie
    assert client.get("/api/network/https/ca").status_code == 401
    client.cookies.update(cookies)
    r = client.get("/api/network/https/ca", headers=auth_headers)
    assert r.status_code == 200 and r.content.startswith(b"-----BEGIN CERTIFICATE-----")
    assert "kiboto-local-ca.crt" in r.headers["content-disposition"]
    der = client.get("/api/network/https/ca?format=der", headers=auth_headers)
    assert der.status_code == 200 and x509.load_der_x509_certificate(der.content).subject.rfc4514_string()


def test_the_settings_card_sees_it_and_the_redirect_switch(client, auth_headers, made):
    st = client.get("/api/network/https", headers=auth_headers).json()["builtin"]
    assert st["ready"] is True and st["redirect"] is True and "kiboto.local" in st["names"]
    r = client.put("/api/network/https/builtin", json={"redirect": False}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["redirect"] is False
    assert local_tls.prefs(made)["redirect"] is False
    client.put("/api/network/https/builtin", json={"redirect": True}, headers=auth_headers)


def test_hsts_is_not_sent_for_the_local_name(client):
    from fastapi.testclient import TestClient

    import app as app_module

    local = TestClient(app_module.app, base_url="https://kiboto.local")
    assert "strict-transport-security" not in local.get("/api/health").headers
    public = TestClient(app_module.app, base_url="https://nas.example.org")
    assert "strict-transport-security" in public.get("/api/health").headers


# --- start and renewal ----------------------------------------------------------------------------


def test_the_front_loads_the_certificate_and_the_redirect_choice(made, monkeypatch):
    from backend.api import https

    contexts = web_front.Contexts()
    monkeypatch.setattr(web_front, "CONTEXTS", contexts)
    local_tls.set_redirect(False, made)
    monkeypatch.setattr(local_tls, "wanted_names", lambda: WANTED)
    assert https.load_front() is True and contexts.get() is not None
    assert web_front._redirect[0] is False
    web_front.set_redirect(True)


def test_without_built_in_https_the_port_stays_plain(made, monkeypatch):
    from backend import tls_names
    from backend.api import https

    monkeypatch.setattr(tls_names, "enabled", lambda: False)
    monkeypatch.setattr(local_tls, "enabled", lambda: False)
    assert https.load_front() is False
    assert local_tls.status(made)["enabled"] is False


def test_a_changed_address_is_served_within_minutes(made, monkeypatch):
    from backend.api import https

    loaded = []
    monkeypatch.setattr(https, "load_front", lambda: loaded.append(1) or True)
    monkeypatch.setattr(web_front, "serving_tls", lambda: False)
    assert asyncio.run(https.check_local()) is False  # nothing served: nothing checked
    monkeypatch.setattr(web_front, "serving_tls", lambda: True)
    monkeypatch.setattr(local_tls, "wanted_names", lambda: (WANTED[0], [*WANTED[1], "192.168.1.77"]))
    assert asyncio.run(https.check_local()) is True and loaded == [1]
    assert asyncio.run(https.check_local()) is False  # covered now
    assert https.LOCAL_CHECK_SECS <= 300


def _serve(monkeypatch, tmp_path, tls: bool):
    """Kiboto's own server class started on a free loopback port with a tiny app."""
    import uvicorn

    from backend import main
    from backend.api import https

    made = local_tls.ensure(str(tmp_path / "srv"), wanted=WANTED)
    contexts = web_front.Contexts()
    contexts.load(made["cert"], made["key"])
    monkeypatch.setattr(web_front, "CONTEXTS", contexts)
    monkeypatch.setattr(https, "load_front", lambda: tls)
    cfg = uvicorn.Config(_app, host="127.0.0.1", port=0, lifespan="off", log_level="warning")
    server = main.ZettServer(cfg)
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    return server, t, port, os.path.join(str(tmp_path / "srv"), "ca.crt")


def test_kibotos_server_answers_both_on_one_port(monkeypatch, tmp_path):
    server, t, port, ca = _serve(monkeypatch, tmp_path, tls=True)
    try:
        assert isinstance(server.servers[0], web_front.DualListener)
        assert _get(port, tls_ca=ca).endswith(b"https") and _get(port).endswith(b"http")
    finally:
        server.should_exit = True
        t.join(5)
    assert web_front.serving_tls() is False  # closed with the server


def test_without_a_certificate_uvicorn_starts_as_before(monkeypatch, tmp_path):
    server, t, port, _ca = _serve(monkeypatch, tmp_path, tls=False)
    try:
        assert not isinstance(server.servers[0], web_front.DualListener)
        assert _get(port).endswith(b"http")
    finally:
        server.should_exit = True
        t.join(5)
