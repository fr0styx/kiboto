"""SPICE through Kiboto (ADR 0031): the machine's SPICE on a unix socket, tickets and sessions,
Remote Viewer's CONNECT on the web port with TLS from the local authority, and the new .vv file."""

import asyncio
import contextlib
import logging
import os
import shutil
import socket
import ssl
import tempfile
import threading
import time

import pytest
from cryptography import x509
from cryptography.x509.oid import NameOID

from backend import web_front
from backend.services import local_tls, spice_gate, vm_spice

WANTED = (["kiboto.local"], ["127.0.0.1"])
SPICE_PASSWORD = "-".join(("Made", "Up", "Spice", "42"))  # built here, never a real one


class Qmp:
    """A machine's monitor that records what it was asked."""

    def __init__(self, spice=None):
        self.asked = []
        self.spice = spice if spice is not None else {"enabled": True, "family": "unix", "host": "/run/x.sock"}

    def __call__(self, command, arguments=None):
        self.asked.append((command, arguments))
        if command == "query-spice":
            return {"return": self.spice}
        return {"return": {}}

    def said(self, command):
        return [a for c, a in self.asked if c == command]


class Fake:
    """A viewer connection: hands out what it was given, keeps what it is sent."""

    def __init__(self, *chunks):
        self.incoming = asyncio.Queue()
        for c in chunks:
            self.incoming.put_nowait(c)
        self.sent = b""
        self.closed = None

    async def read(self):
        return await self.incoming.get()

    async def write(self, data):
        self.sent += data

    async def close(self, reason):
        self.closed = reason
        self.incoming.put_nowait(b"")


@pytest.fixture
def short_dir():
    """A short folder for unix sockets (macOS allows 104 bytes in their path)."""
    d = tempfile.mkdtemp(prefix="sp", dir="/tmp")
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def machine(monkeypatch, short_dir):
    """A running machine's SPICE socket: a fake SPICE server that echoes "ok:" + what it got."""
    path = os.path.join(short_dir, "vm1-spice.sock")
    monkeypatch.setattr(vm_spice, "spice_socket", lambda vm_id: path)
    qmp = Qmp()
    monkeypatch.setattr(spice_gate, "qmp_for", lambda vm_id: qmp)
    audits = []
    from backend.services import console_shares

    monkeypatch.setattr(console_shares, "audit", lambda event, **kw: audits.append((event, kw)))
    return {"path": path, "qmp": qmp, "audits": audits}


async def _spice_server(path, got):
    async def handle(reader, writer):
        while data := await reader.read(65536):
            got.append(data)
            writer.write(b"ok:" + data[:4])
            await writer.drain()
        writer.close()

    return await asyncio.start_unix_server(handle, path)


def _text(path):
    with open(path) as f:
        return f.read()


async def _until(check):
    for _ in range(500):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never happened")


# --- QEMU's side ---------------------------------------------------------------------------------


def test_spice_listens_on_its_own_socket_never_on_a_port(monkeypatch, tmp_path):
    from backend.services import vm_desktop

    monkeypatch.setattr(vm_spice.config, "DATA_DIR", str(tmp_path))
    module = tmp_path / "ui-spice-core.so"
    module.write_text("")
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(module),))
    monkeypatch.setattr(vm_spice.vm_unit, "vm_socket_dir", lambda vm_id: str(tmp_path))
    vm_desktop.set_machine("vm1", spice=True)
    out = vm_spice.args("vm1", {"machine": "q35"})
    spice = out[out.index("-spice") + 1]
    assert spice.startswith(f"unix=on,addr={tmp_path}/vm1-spice.sock,")
    assert "port=" not in spice and "0.0.0.0" not in spice
    assert vm_spice.spice_socket("vm1") == str(tmp_path / "vm1-spice.sock")


def test_how_a_running_machine_serves_spice():
    assert vm_spice.running_spice(Qmp()) == {"mode": "unix", "port": 0}
    assert vm_spice.running_spice(Qmp({"enabled": True, "host": "/run/a.sock"}))["mode"] == "unix"
    assert vm_spice.running_spice(Qmp({"enabled": True, "port": 61003})) == {"mode": "tcp", "port": 61003}
    assert vm_spice.running_spice(Qmp({"enabled": False})) == {"mode": "", "port": 0}
    assert vm_spice.running_spice(Qmp({"enabled": True}))["mode"] == ""
    assert vm_spice.running_spice(lambda c, a=None: {"error": {}})["mode"] == ""


def test_the_password_stays_while_a_session_lives_and_is_dropped_after():
    qmp = Qmp()
    vm_spice.keep_password(qmp)
    assert qmp.asked == [("expire_password", {"protocol": "spice", "time": "never"})]
    vm_spice.drop_password(qmp)
    (new,) = qmp.said("set_password")
    assert new["connected"] == "keep" and len(new["password"]) >= 24
    assert qmp.said("expire_password")[-1] == {"protocol": "spice", "time": "now"}


def test_the_port_in_a_host_header():
    assert vm_spice.host_port("nas.local:8082") == 8082
    assert vm_spice.host_port("[fd00::5]:8443") == 8443
    assert vm_spice.host_port("nas.local") == 0
    assert vm_spice.host_port("[fd00::5]") == 0
    assert vm_spice.host_port("nas.local:99999") == 0
    assert vm_spice.host_port("nas.local:x") == 0


def test_the_file_reaches_the_machine_through_kiboto():
    pem = "-----BEGIN CERTIFICATE-----\nAAA\nBBB\n-----END CERTIFICATE-----\n"
    vv = vm_spice.vv_through_kiboto("Den\nevil=1", "ab" * 16, SPICE_PASSWORD, "http://nas.local:8082", pem, 61003)
    lines = vv.splitlines()
    assert lines[0] == "[virt-viewer]" and f"host=kb-{'ab' * 16}" in lines
    assert "proxy=http://nas.local:8082" in lines and "tls-port=61003" in lines
    assert "ca=-----BEGIN CERTIFICATE-----\\nAAA\\nBBB\\n-----END CERTIFICATE-----" in lines
    assert "host-subject=CN=Kiboto SPICE" in lines and "secure-channels=all" in lines
    assert "title=Den evil=1 - Kiboto" in lines and not any(line.startswith("evil") for line in lines)
    assert not any(line.startswith("port=") for line in lines)


# --- the SPICE certificate -----------------------------------------------------------------------


def test_the_spice_certificate_comes_from_the_authority_and_follows_it(tmp_path):
    base = str(tmp_path / "local")
    assert local_tls.ensure_spice(base)["error"]  # no authority yet: nothing made
    local_tls.ensure(base, wanted=WANTED)
    made = local_tls.ensure_spice(base)
    leaf = x509.load_pem_x509_certificate(_text(made["cert"]).encode())
    assert leaf.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == "Kiboto SPICE"
    assert oct(os.stat(made["key"]).st_mode & 0o777) == "0o600"
    first = _text(made["cert"])
    assert local_tls.ensure_spice(base) == made and _text(made["cert"]) == first  # kept
    os.remove(os.path.join(base, "ca.key"))  # a new authority: the SPICE certificate follows
    os.remove(os.path.join(base, "ca.crt"))
    local_tls.ensure(base, wanted=WANTED)
    local_tls.ensure_spice(base)
    assert _text(made["cert"]) != first
    later = time.time() + 380 * 86400  # 30 days before its end it is made again
    before = _text(made["cert"])
    local_tls.ensure_spice(base, now=later)
    assert _text(made["cert"]) != before


def test_a_spice_certificate_that_cant_be_written_says_so(tmp_path, monkeypatch):
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=WANTED)

    def refuse(*_a, **_kw):
        raise OSError("read-only")

    monkeypatch.setattr(local_tls, "_write_key", refuse)
    assert "read-only" in local_tls.ensure_spice(base)["error"]


def test_a_spice_certificate_from_another_authority_is_not_kept(tmp_path):
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    for base in (a, b):
        local_tls.ensure(base, wanted=WANTED)
        local_tls.ensure_spice(base)
    other = _text(os.path.join(b, "spice.crt"))
    with open(os.path.join(a, "spice.crt"), "w") as f:
        f.write(other)
    local_tls.ensure_spice(a)
    assert _text(os.path.join(a, "spice.crt")) != other


# --- tickets and sessions ------------------------------------------------------------------------


def test_a_link_message_names_its_channel():
    assert spice_gate.channel_type(spice_gate.link_header(1)) == 1
    assert spice_gate.channel_type(spice_gate.link_header(2, 77)) == 2
    for bad in (b"GET / HTTP/1.1\r\n\r\n.....", spice_gate.link_header(1)[:10]):
        with pytest.raises(spice_gate.Refused):
            spice_gate.channel_type(bad)


def test_a_ticket_sets_a_minute_password_and_a_new_one_ends_the_older(machine):
    qmp = machine["qmp"]
    ticket, password = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "app", qmp)
    assert ticket.startswith("zsp_") and len(ticket) == 36 and spice_gate.ticket_key(ticket) == ticket[4:]
    assert qmp.said("set_password")[0]["password"] == password
    assert qmp.said("expire_password")[0] == {"protocol": "spice", "time": "+60"}
    second, _ = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "app", qmp)
    with pytest.raises(spice_gate.Refused, match="expired"):
        spice_gate._find(spice_gate.ticket_key(ticket), "192.0.2.5")  # the older one is gone
    assert spice_gate._find(spice_gate.ticket_key(second), "192.0.2.5").vm_id == "vm1"
    assert spice_gate.ticket_key("zct_" + "a" * 32) == "" and spice_gate.ticket_key("zsp_x") == ""


def test_a_ticket_runs_out_after_a_minute_unused(machine, monkeypatch):
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "app", machine["qmp"])
    now = time.time()
    monkeypatch.setattr(spice_gate.time, "time", lambda: now + 61)
    with pytest.raises(spice_gate.Refused, match="expired") as e:
        spice_gate._find(spice_gate.ticket_key(ticket), "192.0.2.5")
    assert e.value.status == "410 Gone"


def test_a_ticket_opens_only_from_its_address(machine):
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "app", machine["qmp"])
    with pytest.raises(spice_gate.Refused, match="refused"):
        spice_gate._find(spice_gate.ticket_key(ticket), "192.0.2.6")


def test_a_session_pipes_its_channels_and_drops_the_password_when_main_closes(machine, caplog):
    caplog.set_level(logging.DEBUG)
    qmp, got = machine["qmp"], []

    async def run():
        server = await _spice_server(machine["path"], got)
        ticket, password = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "browser", qmp)
        key = spice_gate.ticket_key(ticket)
        # a channel before main is refused: the first must be main
        early = Fake(spice_gate.link_header(4))
        with pytest.raises(spice_gate.Refused):
            await spice_gate.attach(key, early, "192.0.2.5")
        main = Fake(spice_gate.link_header(1) + b"rest")
        main_task = asyncio.ensure_future(spice_gate.attach(key, main, "192.0.2.5"))
        await _until(lambda: spice_gate.live("vm1"))
        display = Fake(spice_gate.link_header(2, 5))
        display_task = asyncio.ensure_future(spice_gate.attach(key, display, "192.0.2.5"))
        await _until(lambda: display.sent)
        with pytest.raises(spice_gate.Refused):  # main comes once
            await spice_gate.attach(key, Fake(spice_gate.link_header(1)), "192.0.2.5")
        with pytest.raises(spice_gate.Refused):  # and only from the session's address
            await spice_gate.attach(key, Fake(spice_gate.link_header(3)), "192.0.2.9")
        main.incoming.put_nowait(b"")  # the viewer closes its main channel
        await asyncio.wait_for(asyncio.gather(main_task, display_task), 5)
        server.close()
        return password, main, display

    password, main, display = asyncio.run(run())
    assert main.sent.startswith(b"ok:REDQ") and display.sent.startswith(b"ok:REDQ")
    assert display.closed == "closed"  # the other channels went with main
    assert qmp.said("expire_password")[1] == {"protocol": "spice", "time": "never"}
    assert qmp.said("expire_password")[-1] == {"protocol": "spice", "time": "now"}
    assert qmp.said("set_password")[-1]["password"] != password
    ((event, kw),) = machine["audits"]
    assert event == "vm_desktop.spice_session" and kw["kind"] == "browser" and kw["ip"] == "192.0.2.5"
    assert kw["actor"] == "sam" and kw["vm"] == "vm1" and "secs" in kw
    assert password not in caplog.text and password not in str(kw)
    assert not spice_gate.live("vm1")


def test_a_newer_viewer_takes_the_machine_over(machine):
    qmp, got = machine["qmp"], []

    async def run():
        server = await _spice_server(machine["path"], got)
        ticket, _ = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "app", qmp)
        main = Fake(spice_gate.link_header(1))
        task = asyncio.ensure_future(spice_gate.attach(spice_gate.ticket_key(ticket), main, "192.0.2.5"))
        await _until(lambda: spice_gate.live("vm1"))
        await asyncio.to_thread(spice_gate.issue, "vm1", "u2", "den", "192.0.2.7", "browser", qmp)
        await asyncio.wait_for(task, 5)
        server.close()
        return main

    main = asyncio.run(run())
    assert main.closed == "taken over"
    # the newer session's password is not dropped by the older one's close
    assert qmp.said("expire_password")[-1] == {"protocol": "spice", "time": "+60"}


def test_a_session_has_at_most_its_sockets(machine, monkeypatch):
    monkeypatch.setattr(spice_gate, "MAX_SOCKETS", 1)
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "app", machine["qmp"])
    s = spice_gate._find(spice_gate.ticket_key(ticket), "192.0.2.5")
    s.main_open = True
    s.stops[object()] = None
    with pytest.raises(spice_gate.Refused, match="too many"):
        spice_gate._find(s.key, "192.0.2.5")
    s.stops.clear()

    async def join():
        spice_gate._join(s, spice_gate.link_header(2))
        return spice_gate._join(s, spice_gate.link_header(3))

    with pytest.raises(spice_gate.Refused, match="too many"):
        asyncio.run(join())


def test_a_stopped_machine_ends_the_session(machine):
    async def run():
        ticket, _ = spice_gate.issue("vm1", "u1", "sam", "192.0.2.5", "app", machine["qmp"])
        main = Fake(spice_gate.link_header(1))
        await spice_gate.attach(spice_gate.ticket_key(ticket), main, "192.0.2.5")  # no socket: not running
        return main

    main = asyncio.run(run())
    assert main.closed == "not running" and not spice_gate.live("vm1")


# --- Remote Viewer: CONNECT on the web port ------------------------------------------------------


@pytest.fixture
def front(tmp_path, monkeypatch, machine):
    """The real web port on loopback with the CONNECT hand-over, in a thread of its own."""
    import uvicorn
    from uvicorn.server import ServerState

    base = str(tmp_path / "local")
    made = local_tls.ensure(base, wanted=WANTED)
    monkeypatch.setattr(local_tls, "LOCAL_DIR", base)
    contexts = web_front.Contexts()
    assert contexts.load(made["cert"], made["key"])

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]})
        await send({"type": "http.response.body", "body": b"ok"})

    cfg = uvicorn.Config(app, lifespan="off", log_level="warning")
    cfg.load()
    state = ServerState()
    loop = asyncio.new_event_loop()
    sock = web_front.bind("127.0.0.1", 0)
    holder, got = {}, []

    def run():
        asyncio.set_event_loop(loop)

        def create_protocol(_loop=None):
            return cfg.http_protocol_class(config=cfg, server_state=state, app_state={}, _loop=_loop)

        async def begin():
            holder["server"] = await _spice_server(machine["path"], got)
            holder["l"] = web_front.listen(sock, create_protocol, spice_gate.connect_handler)

        loop.run_until_complete(begin())
        ready.set()
        loop.run_forever()

    ready = threading.Event()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert ready.wait(10)
    yield {"port": sock.getsockname()[1], "ca": os.path.join(base, "ca.crt"), "got": got, **machine}
    loop.call_soon_threadsafe(holder["l"].close)
    loop.call_soon_threadsafe(loop.stop)
    t.join(2)


def _ended(vm_id):
    """Whether the machine's sessions end (the gate's own Event per connection, seen from this thread)."""
    done = threading.Event()

    def check():
        while spice_gate.live(vm_id):
            if done.wait(0.02):
                return
        done.set()

    threading.Thread(target=check, daemon=True).start()
    return done.wait(5)


def _connect(port, line, extra=b""):
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    raw.sendall(line + b"Host: x\r\nUser-Agent: GLib/2.84\r\n\r\n" + extra)
    head = b""
    with contextlib.suppress(ConnectionResetError):
        while b"\r\n\r\n" not in head:
            chunk = raw.recv(1)
            if not chunk:
                break
            head += chunk
    return raw, head


def test_remote_viewer_gets_tls_with_the_spice_certificate_and_its_machine(front):
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "127.0.0.1", "app", front["qmp"])
    key = spice_gate.ticket_key(ticket)
    raw, head = _connect(front["port"], f"CONNECT kb-{key}:61003 HTTP/1.0\r\n".encode())
    assert head == b"HTTP/1.0 200 Connection established\r\n\r\n"
    ctx = ssl.create_default_context(cafile=front["ca"])
    ctx.check_hostname = False  # Remote Viewer checks host-subject, not a name
    with ctx.wrap_socket(raw) as tls:
        cert = tls.getpeercert()
        assert dict(x[0] for x in cert["subject"])["commonName"] == "Kiboto SPICE"
        tls.sendall(spice_gate.link_header(1))
        assert tls.recv(64).startswith(b"ok:REDQ")
    assert _ended("vm1")


def test_a_wrong_authority_is_refused_by_the_viewer(front, tmp_path):
    other = str(tmp_path / "other")
    local_tls.ensure(other, wanted=WANTED)
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "127.0.0.1", "app", front["qmp"])
    raw, head = _connect(front["port"], f"CONNECT kb-{spice_gate.ticket_key(ticket)} HTTP/1.1\r\n".encode())
    assert head.startswith(b"HTTP/1.0 200")
    ctx = ssl.create_default_context(cafile=os.path.join(other, "ca.crt"))
    ctx.check_hostname = False
    with pytest.raises(ssl.SSLCertVerificationError):
        ctx.wrap_socket(raw)


@pytest.mark.parametrize(
    "line",
    [
        b"CONNECT example.com:443 HTTP/1.1\r\n",
        b"CONNECT kb-" + b"A" * 32 + b" HTTP/1.1\r\n",
        b"CONNECT kb-" + b"a" * 32 + b":61003 HTTP/2\r\n",
        b"CONNECT kb-" + b"a" * 32 + b"@evil:1 HTTP/1.1\r\n",
    ],
)
def test_never_a_general_proxy(front, line):
    raw, head = _connect(front["port"], line)
    assert head.startswith(b"HTTP/1.0 400") and front["got"] == []
    raw.close()


def test_an_unknown_ticket_is_gone(front):
    raw, head = _connect(front["port"], b"CONNECT kb-" + b"a" * 32 + b":1 HTTP/1.0\r\n")
    assert head.startswith(b"HTTP/1.0 410")
    raw.close()


def test_a_browser_views_ticket_opens_no_connect(front):
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "127.0.0.1", "browser", front["qmp"])
    raw, head = _connect(front["port"], f"CONNECT kb-{spice_gate.ticket_key(ticket)}:61003 HTTP/1.0\r\n".encode())
    raw.close()
    assert head.startswith(b"HTTP/1.0 410")


def test_a_head_too_long_or_with_more_after_it_is_refused(front):
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "127.0.0.1", "app", front["qmp"])
    line = f"CONNECT kb-{spice_gate.ticket_key(ticket)} HTTP/1.0\r\n".encode()
    raw, head = _connect(front["port"], line + b"X-Pad: " + b"p" * 5000 + b"\r\n")
    assert head.startswith(b"HTTP/1.0 400")
    raw.close()
    raw, head = _connect(front["port"], line, extra=b"\x16\x03\x01")
    assert head.startswith(b"HTTP/1.0 400")
    raw.close()


def test_connect_only_from_home(front, monkeypatch):
    monkeypatch.setattr(spice_gate, "_from_home", lambda peer: False)
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "127.0.0.1", "app", front["qmp"])
    raw, head = _connect(front["port"], f"CONNECT kb-{spice_gate.ticket_key(ticket)} HTTP/1.0\r\n".encode())
    assert head.startswith(b"HTTP/1.0 403")
    raw.close()


def test_without_its_certificate_it_says_unavailable(front, monkeypatch):
    monkeypatch.setattr(spice_gate, "tls_context", lambda: None)
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "127.0.0.1", "app", front["qmp"])
    raw, head = _connect(front["port"], f"CONNECT kb-{spice_gate.ticket_key(ticket)} HTTP/1.0\r\n".encode())
    assert head.startswith(b"HTTP/1.0 503")
    raw.close()


def test_failed_connects_refuse_the_address_for_a_while(front, monkeypatch, caplog):
    from backend import rate_limit

    rate_limit.reset()
    monkeypatch.setattr(spice_gate, "FAILS", 2)
    for _ in range(3):
        raw, head = _connect(front["port"], b"CONNECT example.com:443 HTTP/1.1\r\n")
        raw.close()
        assert head.startswith(b"HTTP/1.0 400")
    raw, head = _connect(front["port"], b"CONNECT example.com:443 HTTP/1.1\r\n")
    assert head == b""  # closed without a word
    raw.close()
    assert "refused for 10 minutes" in caplog.text
    rate_limit.reset()


def test_other_words_starting_with_c_are_still_http(front):
    raw = socket.create_connection(("127.0.0.1", front["port"]), timeout=5)
    raw.sendall(b"COPY / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
    data = b""
    while chunk := raw.recv(65536):
        data += chunk
    raw.close()
    assert b"HTTP/1.1" in data and front["got"] == []


def test_without_a_hook_connect_goes_to_http_as_before():
    listener = web_front.DualListener(socket.socket(), lambda _loop=None: None, web_front.Contexts())
    assert listener.on_connect is None


# --- the file Remote Viewer opens ----------------------------------------------------------------


@pytest.fixture
def vm(monkeypatch, tmp_path):
    from backend.api import vm_desktop as api
    from backend.services import vm_qemu

    box = {"id": "vm1", "name": "Den", "state": "running", "network_mode": "bridge"}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [box])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_get_qemu_vnc_port", lambda vms, vm_id: 5903)
    qmp = Qmp()
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda vm_id, c, a=None: qmp(c, a))
    monkeypatch.setattr(api.console_shares, "from_home", lambda ip, headers, peer="": True)
    monkeypatch.setattr(web_front, "serving_tls", lambda: True)
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=WANTED)
    monkeypatch.setattr(local_tls, "LOCAL_DIR", base)
    from backend import rate_limit

    rate_limit.reset()
    return {"qmp": qmp, "ca": _text(os.path.join(base, "ca.crt"))}


def _vv(text):
    return dict(line.split("=", 1) for line in text.splitlines()[1:])


def test_the_file_points_remote_viewer_at_this_web_port(client, auth_headers, vm):
    r = client.post("/api/vms/vm1/spice/file", headers={**auth_headers, "Host": "nas.local:8082"})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    vv = _vv(r.text)
    assert vv["proxy"] == "http://nas.local:8082" and vv["host"].startswith("kb-") and vv["tls-port"] == "61003"
    assert vv["ca"].replace("\\n", "\n") == vm["ca"].strip()
    assert vv["host-subject"] == "CN=Kiboto SPICE" and vv["title"] == "Den - Kiboto"
    session = spice_gate._find(vv["host"][3:], "testclient")
    assert session.kind == "app" and session.vm_id == "vm1"
    assert vm["qmp"].said("set_password")[0]["password"] == vv["password"]


def test_without_a_port_in_the_address_the_port_it_came_in_on(client, auth_headers, vm):
    r = client.post("/api/vms/vm1/spice/file", headers={**auth_headers, "Host": "nas.local"})
    assert _vv(r.text)["proxy"] == "http://nas.local:80"


def test_an_ipv6_address_becomes_the_home_ipv4(client, auth_headers, vm, monkeypatch):
    from backend.hardware.net import topology

    monkeypatch.setattr(topology, "read_ip", lambda: "192.0.2.20")
    r = client.post("/api/vms/vm1/spice/file", headers={**auth_headers, "Host": "[fd00::5]:8082"})
    assert _vv(r.text)["proxy"] == "http://192.0.2.20:8082"
    monkeypatch.setattr(topology, "read_ip", lambda: "")
    r = client.post("/api/vms/vm1/spice/file", headers={**auth_headers, "Host": "[fd00::5]:8082"})
    assert r.status_code == 400 and r.json()["text"]["msg_key"] == "srv.vmdesk_host"


def test_through_someones_own_proxy_the_file_is_refused_with_words(client, auth_headers, vm):
    r = client.post("/api/vms/vm1/spice/file", headers={**auth_headers, "X-Forwarded-Host": "nas.example"})
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.vmdesk_via_proxy"
    assert spice_gate._SESSIONS == {}


def test_without_built_in_https_the_file_says_so(client, auth_headers, vm, monkeypatch):
    monkeypatch.setattr(web_front, "serving_tls", lambda: False)
    r = client.post("/api/vms/vm1/spice/file", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.vmdesk_notls"


def test_a_machine_that_refuses_the_password(client, auth_headers, vm, monkeypatch):
    from backend.services import vm_qemu

    monkeypatch.setattr(
        vm_qemu,
        "_qmp_command",
        lambda vm_id, c, a=None: (
            {"return": {"enabled": True, "family": "unix"}} if c == "query-spice" else {"error": {}}
        ),
    )
    r = client.post("/api/vms/vm1/spice/file", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.vmdesk_qmp"


def test_files_are_limited_per_person(client, auth_headers, vm):
    codes = [client.post("/api/vms/vm1/spice/file", headers=auth_headers).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10 and codes[10] == 429


# --- the browser view (B2) -----------------------------------------------------------------------


def test_spice_machines_use_lz_and_get_an_absolute_pointer(monkeypatch, tmp_path):
    from backend.services import vm_desktop

    monkeypatch.setattr(vm_spice.config, "DATA_DIR", str(tmp_path))
    module = tmp_path / "ui-spice-core.so"
    module.write_text("")
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(module),))
    monkeypatch.setattr(vm_spice.vm_unit, "vm_socket_dir", lambda vm_id: str(tmp_path))
    vm_desktop.set_machine("vm1", spice=True)
    out = vm_spice.args("vm1", {"machine": "q35"})
    spice = out[out.index("-spice") + 1]
    assert "image-compression=auto_lz" in spice and "zlib-glz-wan-compression=never" in spice
    assert "playback-compression=on" in spice
    assert vm_spice.wants_tablet("vm1")  # the tablet itself goes after the USB controller (vm_qemu)
    vm_desktop.set_machine("vm1", spice=False)
    assert not vm_spice.wants_tablet("vm1")


def test_a_browser_ticket_comes_with_its_password(client, auth_headers, vm):
    r = client.post("/api/vms/vm1/spice/ticket", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ticket"].startswith("zsp_") and body["ws_path"] == f"/api/vms/vm1/spice/ws?ticket={body['ticket']}"
    assert body["password"] == vm["qmp"].said("set_password")[0]["password"] and body["expires_in"] == 60
    assert body["password"] not in body["ws_path"]
    assert spice_gate._find(spice_gate.ticket_key(body["ticket"]), "testclient").kind == "browser"


def test_a_browser_ticket_needs_a_machine_on_its_socket(client, auth_headers, vm, monkeypatch):
    from backend.services import vm_qemu

    vm["qmp"].spice = {"enabled": True, "port": 61003}
    r = client.post("/api/vms/vm1/spice/ticket", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.vmdesk_spice_restart"
    vm["qmp"].spice = {"enabled": False}
    r = client.post("/api/vms/vm1/spice/ticket", headers=auth_headers)
    assert r.json()["text"]["msg_key"] == "srv.vmdesk_nospice"
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: False)
    r = client.post("/api/vms/vm1/spice/ticket", headers=auth_headers)
    assert r.json()["text"]["msg_key"] == "srv.vmdesk_stopped"


def test_a_browser_ticket_the_machine_refuses(client, auth_headers, vm, monkeypatch):
    from backend.services import vm_qemu

    monkeypatch.setattr(
        vm_qemu,
        "_qmp_command",
        lambda vm_id, c, a=None: (
            {"return": {"enabled": True, "family": "unix"}} if c == "query-spice" else {"error": {}}
        ),
    )
    r = client.post("/api/vms/vm1/spice/ticket", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.vmdesk_qmp"


def test_a_ticket_is_no_sign_in():
    from backend.auth import get_current_session

    assert get_current_session("zsp_" + "a" * 32) is None


def _origin():
    return {"origin": "http://testserver"}


def test_the_browser_channel_needs_its_ticket_and_machine(client, vm):
    from starlette.websockets import WebSocketDisconnect

    for url in ("/api/vms/vm1/spice/ws", "/api/vms/vm1/spice/ws?ticket=zsp_" + "a" * 32):
        with pytest.raises(WebSocketDisconnect) as e, client.websocket_connect(url, headers=_origin()):
            pass
        assert e.value.code == 1008
    ticket, _ = spice_gate.issue("vm2", "u1", "sam", "testclient", "browser", vm["qmp"])
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"/api/vms/vm1/spice/ws?ticket={ticket}"):
        pass  # another machine's ticket


def test_the_browser_channel_checks_where_the_page_came_from(client, vm):
    from starlette.websockets import WebSocketDisconnect

    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "testclient", "browser", vm["qmp"])
    url = f"/api/vms/vm1/spice/ws?ticket={ticket}"
    with (
        pytest.raises(WebSocketDisconnect) as e,
        client.websocket_connect(url, headers={"origin": "https://evil.example"}),
    ):
        pass
    assert e.value.reason == "Forbidden origin"


def test_the_browser_channel_pipes_to_the_machine(client, vm, monkeypatch, short_dir):
    got = []
    path = os.path.join(short_dir, "vm1-spice.sock")
    monkeypatch.setattr(vm_spice, "spice_socket", lambda vm_id: path)
    ready = threading.Event()
    loop = asyncio.new_event_loop()

    def serve():
        asyncio.set_event_loop(loop)
        server = loop.run_until_complete(_spice_server(path, got))
        ready.set()
        loop.run_forever()
        server.close()

    threading.Thread(target=serve, daemon=True).start()
    ready.wait(5)
    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "testclient", "browser", vm["qmp"])
    url = f"/api/vms/vm1/spice/ws?ticket={ticket}"
    with client.websocket_connect(url, headers=_origin(), subprotocols=["binary"]) as ws:
        assert ws.accepted_subprotocol == "binary"
        ws.send_bytes(spice_gate.link_header(1))
        assert ws.receive_bytes().startswith(b"ok:REDQ")
    loop.call_soon_threadsafe(loop.stop)
    assert got and got[0].startswith(b"REDQ")


def test_the_browser_channel_says_why_it_was_refused(client, vm):
    from starlette.websockets import WebSocketDisconnect

    ticket, _ = spice_gate.issue("vm1", "u1", "sam", "testclient", "browser", vm["qmp"])
    with (
        pytest.raises(WebSocketDisconnect) as e,
        client.websocket_connect(f"/api/vms/vm1/spice/ws?ticket={ticket}", headers=_origin()) as ws,
    ):
        ws.send_bytes(spice_gate.link_header(2))  # not main first
        ws.receive_bytes()
    assert e.value.reason == "refused"


# --- the library, kept as published --------------------------------------------------------------


VENDOR = os.path.join(os.path.dirname(__file__), "..", "frontend", "vendor", "spice-html5-0.3.0")
MANIFEST = os.path.join(os.path.dirname(__file__), "..", "frontend", "vendor", "spice-html5-0.3.0.sha256")


def test_every_file_of_spice_html5_is_the_published_one():
    import hashlib

    with open(MANIFEST) as f:
        want = dict(reversed(line.split(None, 1)) for line in f.read().splitlines() if line.strip())
    want = {k.strip(): v for k, v in want.items()}
    have = {}
    for top, _dirs, files in os.walk(VENDOR):
        for name in files:
            full = os.path.join(top, name)
            with open(full, "rb") as f:
                have[os.path.relpath(full, VENDOR)] = hashlib.sha256(f.read()).hexdigest()
    assert have == want
    assert {"COPYING", "COPYING.LESSER", "README", "src/main.js"} <= set(have)
