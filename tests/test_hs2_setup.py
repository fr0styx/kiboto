"""Headscale H2: the router step of setting up Kiboto's own remote access server. The checks this NAS
makes by itself (a STUN client, an HTTPS probe, the router's internet address over UPnP, read only),
their verdicts, the phone test's result and page, and the routes."""

import socket
import ssl
import struct
import threading

import httpx
import pytest

from backend.services import (
    cast_dlna,
    ddns,
    dlna,
    firewall,
    headscale_checks,
    headscale_server,
    headscale_state,
    upnp_wan,
)

NAME = "home.duckdns.org"
ROUTER = "192.168.1.1"
DESC = (
    b'<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
    b"<manufacturer>Acme</manufacturer><modelName>Box 7</modelName><deviceList><device><deviceList><device>"
    b"<serviceList><service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>"
    b"<controlURL>/ctl/IPConn</controlURL></service></serviceList></device></deviceList></device></deviceList>"
    b"</device></root>"
)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "headscale"
    monkeypatch.setattr(headscale_state, "HOME", str(home))
    monkeypatch.setattr(headscale_state, "STATE_FILE", str(home / "state.json"))
    monkeypatch.setattr(firewall, "STATE_FILE", str(tmp_path / "firewall.json"))
    return tmp_path


# ----------------------------------------------------------------------------------------- STUN
def _answer(txid, ip="203.0.113.7", port=40000, xor=True, kind=0x0101):
    if xor:
        p = port ^ (headscale_checks.STUN_COOKIE >> 16)
        a = bytes(
            x ^ y for x, y in zip(socket.inet_aton(ip), struct.pack("!I", headscale_checks.STUN_COOKIE), strict=True)
        )
        attr = struct.pack("!HHBBH", 0x0020, 8, 0, 1, p) + a
    else:
        attr = struct.pack("!HHBBH", 0x0001, 8, 0, 1, port) + socket.inet_aton(ip)
    other = struct.pack("!HH", 0x8022, 3) + b"abc\x00"  # SOFTWARE, padded to 4
    body = other + attr
    return struct.pack("!HHI", kind, len(body), headscale_checks.STUN_COOKIE) + txid + body


def test_a_stun_answer_is_read_only_when_it_is_the_one_asked_for():
    txid = b"0123456789ab"
    req = headscale_checks.stun_request(txid)
    assert len(req) == 20 and req[:2] == b"\x00\x01" and req[8:] == txid
    assert headscale_checks.stun_mapped(_answer(txid), txid) == "203.0.113.7:40000"
    assert headscale_checks.stun_mapped(_answer(txid, xor=False, port=5), txid) == "203.0.113.7:5"
    assert headscale_checks.stun_mapped(_answer(b"x" * 12), txid) == ""  # someone else's
    assert headscale_checks.stun_mapped(_answer(txid, kind=0x0111), txid) == ""  # an error answer
    assert headscale_checks.stun_mapped(_answer(txid)[:30], txid) == ""  # cut short
    assert headscale_checks.stun_mapped(b"\x01\x01", txid) == ""
    cut = bytearray(_answer(txid))
    struct.pack_into("!H", cut, 22, 200)  # an attribute longer than what arrived
    assert headscale_checks.stun_mapped(bytes(cut), txid) == ""


def test_the_stun_probe_asks_a_real_socket_once():
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def serve():
        data, src = srv.recvfrom(1500)
        srv.sendto(b"junk", src)  # ignored
        srv.sendto(_answer(data[8:20], ip="127.0.0.1", port=src[1]), src)

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    got = headscale_checks.stun_probe("127.0.0.1", port, timeout=3)
    t.join(3)
    srv.close()
    assert got["answered"] is True and got["mapped"].startswith("127.0.0.1:")
    quiet = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    quiet.bind(("127.0.0.1", 0))
    assert headscale_checks.stun_probe("127.0.0.1", quiet.getsockname()[1], timeout=0.3) == {
        "answered": False,
        "mapped": "",
    }
    quiet.close()


# ---------------------------------------------------------------------------------------- HTTPS
class _Raw:
    closed = False

    def close(self):
        self.closed = True


class _Tls:
    def __init__(self, answer):
        self.answer, self.sent = answer, b""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def settimeout(self, t):
        pass

    def sendall(self, data):
        self.sent += data

    def recv(self, n):
        return self.answer


class _Ctx:
    def __init__(self, answer=b"HTTP/1.1 200 OK\r\n\r\n", error=None):
        self.answer, self.error, self.names, self.tls = answer, error, [], None

    def wrap_socket(self, raw, server_hostname):
        self.names.append(server_hostname)
        if self.error:
            raise self.error
        self.tls = _Tls(self.answer)
        return self.tls


def test_the_https_probe_says_why_it_failed():
    raw = _Raw()
    ctx = _Ctx()
    got = headscale_checks.tls_probe("127.0.0.1", NAME, connect=lambda a, timeout: raw, context=ctx)
    assert got == {"reached": True, "trusted": True, "status": 200, "why": ""}
    assert ctx.names == [NAME] and ctx.tls.sent.startswith(b"GET /health HTTP/1.1\r\nHost: home.duckdns.org")
    assert raw.closed
    bad = ssl.SSLCertVerificationError("self-signed")
    assert (
        headscale_checks.tls_probe("h", NAME, connect=lambda a, timeout: _Raw(), context=_Ctx(error=bad))["why"]
        == "untrusted"
    )
    assert (
        headscale_checks.tls_probe("h", NAME, connect=lambda a, timeout: _Raw(), context=_Ctx(error=OSError()))["why"]
        == "no_answer"
    )
    other = _Ctx(answer=b"HTTP/1.1 404 Not Found\r\n\r\n")
    assert headscale_checks.tls_probe("h", NAME, connect=lambda a, timeout: _Raw(), context=other) == {
        "reached": True,
        "trusted": True,
        "status": 404,
        "why": "status",
    }

    def refused(addr, timeout):
        raise ConnectionRefusedError()

    assert headscale_checks.tls_probe("h", NAME, connect=refused)["why"] == "no_answer"


def test_the_https_probe_never_allows_tls_older_than_1_2(monkeypatch):
    made = []
    real = ssl.create_default_context

    def spy(*a, **k):
        ctx = real(*a, **k)
        ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED  # a system whose OpenSSL still allows TLS 1.0
        made.append(ctx)
        return ctx

    def refused(addr, timeout):
        raise ConnectionRefusedError()

    monkeypatch.setattr(headscale_checks.ssl, "create_default_context", spy)
    assert headscale_checks.tls_probe("h", NAME, connect=refused)["why"] == "no_answer"
    assert len(made) == 1 and made[0].minimum_version == ssl.TLSVersion.TLSv1_2
    assert made[0].verify_mode == ssl.CERT_REQUIRED and made[0].check_hostname


# ------------------------------------------------------------------------------- the router (UPnP)
def _ssdp(location, st="urn:schemas-upnp-org:device:InternetGatewayDevice:1", first="HTTP/1.1 200 OK"):
    return f"{first}\r\nST: {st}\r\nLOCATION: {location}\r\nUSN: uuid:x\r\n\r\n".encode()


def test_only_a_router_at_home_naming_itself_is_asked():
    loc = f"http://{ROUTER}:5000/desc.xml"
    assert upnp_wan.answer(_ssdp(loc), ROUTER) == loc
    assert upnp_wan.answer(_ssdp(loc), "203.0.113.1") == ""  # not a home address
    assert upnp_wan.answer(_ssdp("http://192.168.1.9:5000/d.xml"), ROUTER) == ""  # points elsewhere
    assert upnp_wan.answer(_ssdp(loc, st="urn:schemas-upnp-org:device:MediaRenderer:1"), ROUTER) == ""
    assert upnp_wan.answer(_ssdp(loc, first="NOTIFY * HTTP/1.1"), ROUTER) == ""
    assert upnp_wan.answer(_ssdp(f"https://{ROUTER}/d.xml"), ROUTER) == ""
    assert upnp_wan.answer(b"\xff\xfe\x00bad", ROUTER) == ""
    assert b"ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1" in upnp_wan.question()


def test_the_search_collects_routers_from_its_socket():
    loc = f"http://{ROUTER}:5000/desc.xml"

    class Sock:
        def __init__(self):
            self.sent, self.left = [], [(_ssdp(loc), (ROUTER, 1900)), (_ssdp(loc), (ROUTER, 1900)), (b"x", (ROUTER, 1))]

        def sendto(self, data, dest):
            self.sent.append(dest)

        def recvfrom(self, n):
            return self.left.pop(0)

        def fileno(self):
            return -1

    sock = Sock()
    import select as sel

    orig = sel.select
    try:
        sel.select = lambda r, w, x, t: (r if sock.left else [], [], [])
        found = upnp_wan.search(listen=0.3, sock=sock)
    finally:
        sel.select = orig
    assert found == [(ROUTER, loc)] and sock.sent == [("239.255.255.250", 1900)]


def test_the_description_gives_the_wan_service_on_the_router_only():
    got = upnp_wan.describe(DESC, f"http://{ROUTER}:5000/desc.xml", ROUTER)
    assert got == {
        "name": "Acme Box 7",
        "control": f"http://{ROUTER}:5000/ctl/IPConn",
        "service": "urn:schemas-upnp-org:service:WANIPConnection:1",
    }
    elsewhere = DESC.replace(b"<controlURL>/ctl/IPConn", b"<controlURL>http://192.0.2.9/ctl")
    assert upnp_wan.describe(elsewhere, f"http://{ROUTER}/d.xml", ROUTER)["control"] == ""
    with pytest.raises(upnp_wan.UpnpError):
        upnp_wan.describe(b'<!DOCTYPE x [<!ENTITY a "b">]><root/>', "http://x/", ROUTER)
    with pytest.raises(upnp_wan.UpnpError):
        upnp_wan.describe(b"<root", "http://x/", ROUTER)
    with pytest.raises(upnp_wan.UpnpError):
        upnp_wan.describe(b"<a/>" + b" " * upnp_wan.MAX_BYTES, "http://x/", ROUTER)


def test_the_router_says_its_internet_address_and_nothing_is_changed():
    asked = []

    def soap(control, service, action, args):
        asked.append(action)
        return {"NewExternalIPAddress": "198.51.100.20"}

    loc = f"http://{ROUTER}:5000/desc.xml"
    got = upnp_wan.router_wan(lambda: [(ROUTER, loc)], lambda url: DESC, soap)
    assert got == {"found": True, "address": ROUTER, "name": "Acme Box 7", "wan_ip": "198.51.100.20"}
    assert asked == ["GetExternalIPAddress"]  # never AddPortMapping

    def fault(*a):
        raise cast_dlna.DlnaError("UPnP error 501")

    assert upnp_wan.router_wan(lambda: [(ROUTER, loc)], lambda url: DESC, fault)["wan_ip"] == ""

    def unreadable(url):
        raise httpx.ConnectError("no")

    assert upnp_wan.router_wan(lambda: [(ROUTER, loc)], unreadable, soap)["found"] is False
    assert upnp_wan.router_wan(lambda: [], lambda url: DESC, soap) == {
        "found": False,
        "address": "",
        "name": "",
        "wan_ip": "",
    }


def test_the_description_is_read_with_a_cap(monkeypatch):
    class Stream:
        def __init__(self, status, chunks):
            self.status_code, self.chunks = status, chunks

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_bytes(self):
            yield from self.chunks

    class Client:
        answer = Stream(200, [b"<a/>"])

        def __init__(self, **kw):
            assert kw["follow_redirects"] is False and kw["trust_env"] is False

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, headers):
            return Client.answer

    monkeypatch.setattr(upnp_wan.httpx, "Client", Client)
    assert upnp_wan._get("http://192.168.1.1/d.xml") == b"<a/>"
    Client.answer = Stream(404, [])
    with pytest.raises(upnp_wan.UpnpError, match="404"):
        upnp_wan._get("http://192.168.1.1/d.xml")
    Client.answer = Stream(200, [b"x" * 40000, b"x" * 40000])
    with pytest.raises(upnp_wan.UpnpError, match="too much"):
        upnp_wan._get("http://192.168.1.1/d.xml")


# ------------------------------------------------------------------------------------- verdicts
def test_each_check_has_a_plain_verdict():
    ok = lambda host, name: {"why": ""}  # noqa: E731
    up = lambda host: {"answered": True}  # noqa: E731
    down = lambda host: {"answered": False}  # noqa: E731
    rows = headscale_checks.server_rows(True, NAME, "127.0.0.1", probe=ok, stun=up)
    assert [(r["id"], r["verdict"]) for r in rows] == [("server", "ok"), ("stun", "ok")]
    bad = lambda host, name: {"why": "untrusted"}  # noqa: E731
    rows = headscale_checks.server_rows(True, NAME, "127.0.0.1", staging=True, probe=bad, stun=down)
    assert (rows[0]["verdict"], rows[0]["why"], rows[1]["verdict"]) == ("warn", "staging", "fail")
    assert headscale_checks.server_rows(True, NAME, "1.2.3.4", probe=bad, stun=up)[0]["why"] == "untrusted"
    gone = lambda host, name: {"why": "no_answer"}  # noqa: E731
    assert headscale_checks.server_rows(True, NAME, "", probe=gone, stun=up)[1]["verdict"] == "fail"
    assert headscale_checks.server_rows(False, NAME, "x")[0] == {"id": "server", "verdict": "fail", "why": "off"}

    assert headscale_checks.firewall_row({}, False)["why"] == "not_managed"
    assert headscale_checks.firewall_row({"enabled": False}, True)["why"] == "off"
    assert headscale_checks.firewall_row({"enabled": True, "outside": {"headscale": True}}, True)["verdict"] == "ok"
    assert headscale_checks.firewall_row({"enabled": True, "outside": {}}, True)["verdict"] == "fail"

    held = [{"port": 443, "protocol": "tcp", "name": "npm"}]
    assert headscale_checks.ports_row(False, held) == {"id": "ports", "verdict": "fail", "why": "held", "held": held}
    assert headscale_checks.ports_row(True, held)["verdict"] == "ok"
    assert headscale_checks.ports_row(False, [])["verdict"] == "ok"


@pytest.mark.parametrize(
    "public, wan, why, verdict",
    [
        ("", {"found": True, "wan_ip": "198.51.100.2"}, "unknown", "skip"),
        ("100.70.1.2", {"found": True, "wan_ip": "100.70.1.2"}, "cgnat", "fail"),
        ("198.51.100.2", {"found": False}, "no_upnp", "warn"),
        ("198.51.100.2", {"found": True, "wan_ip": ""}, "no_wan", "warn"),
        ("198.51.100.2", {"found": True, "wan_ip": "100.64.0.9"}, "double_nat", "fail"),
        ("198.51.100.2", {"found": True, "wan_ip": "192.168.0.2"}, "double_nat", "fail"),
        ("198.51.100.2", {"found": True, "wan_ip": "198.51.100.3"}, "double_nat", "fail"),
        ("198.51.100.2", {"found": True, "wan_ip": "198.51.100.2", "name": "Acme"}, "", "ok"),
    ],
)
def test_a_shared_address_or_a_second_router_is_found(public, wan, why, verdict):
    row = headscale_checks.address_row(public, wan, "2001:db8::5")
    assert (row["why"], row["verdict"]) == (why, verdict) and row["ipv6"] == "2001:db8::5"


def test_tailscale_and_loopback_verdicts_and_the_last_word():
    assert headscale_checks.netcheck_row(None)["verdict"] == "skip"
    assert headscale_checks.netcheck_row({"udp": False, "hard_nat": False})["why"] == "no_udp"
    assert headscale_checks.netcheck_row({"udp": True, "hard_nat": True})["why"] == "hard_nat"
    assert headscale_checks.netcheck_row({"udp": True, "hard_nat": False})["verdict"] == "ok"
    ok = lambda host, name: {"why": ""}  # noqa: E731
    no = lambda host, name: {"why": "no_answer"}  # noqa: E731
    rows = headscale_checks.hairpin_rows("198.51.100.2", NAME, probe=ok, stun=lambda h: {"answered": True})
    assert [r["verdict"] for r in rows] == ["ok", "ok"]
    rows = headscale_checks.hairpin_rows("198.51.100.2", NAME, probe=no, stun=lambda h: {"answered": False})
    assert [(r["verdict"], r["why"]) for r in rows] == [("warn", "no_loopback")] * 2
    assert [r["verdict"] for r in headscale_checks.hairpin_rows("100.64.1.1", NAME)] == ["skip", "skip"]
    assert headscale_checks.overall([{"id": "address", "verdict": "fail", "why": "cgnat"}]) == "cgnat"
    assert headscale_checks.overall([{"id": "server", "verdict": "fail", "why": "off"}]) == "fix"
    assert headscale_checks.overall([{"id": "hairpin", "verdict": "warn", "why": "no_loopback"}]) == "ready"


def test_tailscale_report_where_it_runs(monkeypatch):
    from backend.hardware.net import tailscale

    monkeypatch.setattr(tailscale, "installed", lambda: False)
    assert headscale_checks.netcheck() is None
    monkeypatch.setattr(tailscale, "installed", lambda: True)
    asked = []

    def cli(args, timeout):
        asked.append(args)
        return 0, 'Report:\n{"UDP": true, "MappingVariesByDestIP": true, "GlobalV4": "198.51.100.2:41641"}'

    monkeypatch.setattr(tailscale, "run_cli", cli)
    assert headscale_checks.netcheck() == {"udp": True, "hard_nat": True}
    assert asked == [["netcheck", "--format=json"]]
    for answer in ((1, "{}"), (0, "no json"), (0, "{bad"), (0, "[1]")):
        monkeypatch.setattr(tailscale, "run_cli", lambda args, timeout, a=answer: a)
        assert headscale_checks.netcheck() is None


def test_where_things_are(tmp_path, monkeypatch):
    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway\tFlags\nlo\t0000FEA9\t00000000\t0001\neth0\t00000000\t010011AC\t0003\n"
    )
    assert headscale_checks.gateway(str(route)) == "172.17.0.1"
    assert headscale_checks.gateway(str(tmp_path / "none")) == ""
    route.write_text("Iface\tDestination\n")
    assert headscale_checks.gateway(str(route)) == ""
    monkeypatch.setattr(dlna, "on_host_network", lambda: True)
    assert headscale_checks.on_box() == "127.0.0.1"
    from backend.services import mdns_responder

    monkeypatch.setattr(mdns_responder, "lan_ips", lambda: ["192.168.1.5", "fe80::1", "100.100.1.1", "10.0.0.2"])
    assert headscale_checks.lan_ips() == ["192.168.1.5", "10.0.0.2"]
    monkeypatch.setattr(dlna, "on_host_network", lambda: False)
    monkeypatch.setattr(headscale_checks, "gateway", lambda: "172.17.0.1")
    assert headscale_checks.on_box() == "172.17.0.1" and headscale_checks.lan_ips() == []
    rows = [
        {"port": 443, "protocol": "tcp", "service": "HTTPS", "container": "npm"},
        {"port": 443, "protocol": "tcp", "service": "HTTPS", "container": "npm"},
        {"port": 3478, "protocol": "udp", "service": "Unknown", "container": ""},
        {"port": 3478, "protocol": "tcp", "service": "x"},
        {"port": 8082, "protocol": "tcp", "service": "Kiboto"},
    ]
    assert headscale_checks.holders(rows) == [
        {"port": 443, "protocol": "tcp", "name": "npm"},
        {"port": 3478, "protocol": "udp", "name": "Unknown"},
    ]
    from backend.hardware.net import listening_ports

    monkeypatch.setattr(listening_ports, "get_active_listening_ports", lambda: rows[-1:])
    assert headscale_checks.holders() == []


def test_the_router_read_survives_no_multicast(monkeypatch):
    def no(*a, **k):
        raise OSError("no multicast")

    monkeypatch.setattr(upnp_wan, "router_wan", no)
    assert headscale_checks.router()["found"] is False
    monkeypatch.setattr(upnp_wan, "router_wan", lambda: {"found": True, "address": ROUTER, "name": "", "wan_ip": ""})
    assert headscale_checks.router()["found"] is True


def _stub_machine(monkeypatch, running=True, enabled=True):
    headscale_state.update(enabled=enabled, hostname=NAME)
    monkeypatch.setattr(headscale_server, "container", lambda: {"exists": True, "running": running, "image": ""})
    monkeypatch.setattr(headscale_checks, "on_box", lambda: "127.0.0.1")
    monkeypatch.setattr(headscale_checks, "lan_ips", lambda: ["192.168.1.5"])
    monkeypatch.setattr(headscale_checks, "tls_probe", lambda host, name: {"why": ""})
    monkeypatch.setattr(headscale_checks, "stun_probe", lambda host: {"answered": True, "mapped": "x"})
    monkeypatch.setattr(headscale_checks, "holders", lambda: [{"port": 443, "protocol": "tcp", "name": "HTTPS"}])
    monkeypatch.setattr(headscale_checks, "router", lambda: {"found": True, "name": "Acme", "wan_ip": "198.51.100.2"})
    monkeypatch.setattr(headscale_checks, "netcheck", lambda: None)
    monkeypatch.setattr(headscale_checks, "_native", lambda: True)
    monkeypatch.setattr(ddns, "public_state", lambda: {"last_ip": "198.51.100.2"})
    monkeypatch.setattr(ddns, "own_ipv6", lambda: "2001:db8::5")
    monkeypatch.setattr(firewall, "capability", lambda: (True, ""))


def test_every_check_runs_in_order(env, monkeypatch):
    _stub_machine(monkeypatch)
    monkeypatch.setattr(firewall, "state", lambda: {"enabled": True, "outside": {"headscale": True}})
    got = headscale_checks.run(now=100.0)
    assert [r["id"] for r in got["rows"]] == [
        "server",
        "stun",
        "firewall",
        "ports",
        "address",
        "netcheck",
        "hairpin",
        "hairpin_stun",
    ]
    assert got["verdict"] == "ready" and got["hostname"] == NAME and got["lan_ips"] == ["192.168.1.5"]
    assert got["ports"] == {"tcp": 443, "udp": 3478} and got["at"] == 100.0
    by = {r["id"]: r for r in got["rows"]}
    assert by["ports"]["verdict"] == "ok" and by["address"]["ipv6"] == "2001:db8::5"
    _stub_machine(monkeypatch, running=False)
    got = headscale_checks.run(now=1.0)
    by = {r["id"]: r for r in got["rows"]}
    assert by["server"]["why"] == "off" and by["ports"]["why"] == "held" and by["hairpin"]["why"] == "off"
    assert got["verdict"] == "fix"
    monkeypatch.setattr(headscale_checks, "_native", lambda: False)
    assert {r["id"]: r for r in headscale_checks.run()["rows"]}["address"]["ipv6"] == ""


# ------------------------------------------------------------------------------------ phone test
def test_the_phone_result_is_kept_for_a_day(env):
    assert headscale_checks.phone_result() is None
    got = headscale_checks.record_phone(True, False, now=1000.0)
    assert got == {"https": True, "stun": False, "at": 1000.0}
    assert headscale_checks.phone_result(now=1000.0 + 3600) == got
    assert headscale_checks.phone_result(now=1000.0 + 25 * 3600) is None
    headscale_state.update(port_test="junk")
    assert headscale_checks.phone_result() is None


def test_the_page_may_reach_the_server_name_only():
    base = "default-src 'self'; connect-src 'self' ws: wss:; object-src 'none'"
    assert headscale_checks.page_policy(base, NAME) == (
        "default-src 'self'; connect-src 'self' https://home.duckdns.org ws: wss:; object-src 'none'"
    )
    assert headscale_checks.page_policy(base, "") == base
    assert headscale_checks.page_policy(base, "x; script-src *") == base


def test_a_check_this_nas_cannot_ask_is_not_counted_against_it():
    assert headscale_checks.overall([{"id": "netcheck", "verdict": "skip", "why": "no_tailscale"}]) == "ready"


# -------------------------------------------------------------------------------------- the routes
def test_routes_check_allow_and_test(env, client, auth_headers, monkeypatch):
    monkeypatch.setattr(headscale_checks, "run", lambda: {"rows": [], "verdict": "ready"})
    assert client.get("/api/network/headscale/checks", headers=auth_headers).json()["verdict"] == "ready"

    r = client.post("/api/network/headscale/outside", json={"allow": True}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "headscale_off"
    headscale_state.update(enabled=True, hostname=NAME)
    saved = []

    def save(enabled, outside, asked_from=""):
        saved.append((enabled, outside))
        return {"enabled": enabled, "outside": outside}

    monkeypatch.setattr(firewall, "save", save)
    r = client.post("/api/network/headscale/outside", json={"allow": True}, headers=auth_headers)
    assert r.json() == {"outside": True, "firewall_on": False} and saved == [(False, {"headscale": True})]
    r = client.post("/api/network/headscale/outside", json={"allow": False}, headers=auth_headers)
    assert r.json()["outside"] is False

    def refuses(enabled, outside, asked_from=""):
        raise ValueError("Kiboto can't manage this NAS's firewall from here.")

    monkeypatch.setattr(firewall, "save", refuses)
    r = client.post("/api/network/headscale/outside", json={"allow": True}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "invalid_settings"

    def not_loaded(enabled, outside, asked_from=""):
        raise RuntimeError("nft failed")

    monkeypatch.setattr(firewall, "save", not_loaded)
    r = client.post("/api/network/headscale/outside", json={"allow": True}, headers=auth_headers)
    assert r.status_code == 502

    got = client.get("/api/network/headscale/port-test", headers=auth_headers).json()
    assert got == {"on": True, "hostname": NAME, "ports": {"tcp": 443, "udp": 3478}, "result": None}
    r = client.post("/api/network/headscale/port-test", json={"https": True, "stun": True}, headers=auth_headers)
    assert r.json()["result"]["https"] is True
    assert client.get("/api/network/headscale/port-test", headers=auth_headers).json()["result"]["stun"] is True


def test_the_routes_need_a_sign_in(client):
    assert client.get("/api/network/headscale/checks").status_code == 401
    assert client.post("/api/network/headscale/port-test", json={"https": True, "stun": True}).status_code == 401


def test_the_phone_page_carries_its_own_policy(env, client, tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "STATIC_DIR", str(tmp_path / "static"))
    assert client.get("/port-test/").status_code == 404
    page = tmp_path / "static" / "port-test"
    page.mkdir(parents=True)
    (page / "index.html").write_text("<!doctype html><title>Kiboto</title>")
    headscale_state.update(hostname=NAME)
    r = client.get("/port-test/")
    assert r.status_code == 200 and "<title>Kiboto</title>" in r.text
    assert "connect-src 'self' https://home.duckdns.org " in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-cache"
