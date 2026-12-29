"""Kiboto OS: this machine's name opens Kiboto without a number (services/short_address.py): the one
rule and its switch, who gets on it (an app always first), and where the number still has to stand."""

import asyncio
import os
import re
import shlex
import shutil
import socket
import struct
import subprocess
from pathlib import Path

import pytest

from backend import runtime, web_front
from backend.machine_screen import here
from backend.services import host_door, native_update, short_address
from tests.test_builtin_https import _get, _scope, port, tls_on  # noqa: F401 - fixtures

ROOT = Path(__file__).resolve().parent.parent
UNIT_TEXT = (ROOT / "packaging" / "kiboto-address.service").read_text()
HOME = "192.0.2.20"


class Machine:
    """systemctl and nft as they answer, with what they were asked."""

    def __init__(self, units, proc):
        self.units, self.proc, self.asked = units, proc, []
        self.active, self.table, self.fails = False, False, ""

    def run(self, cmd, timeout=20):  # noqa: ARG002
        self.asked.append(" ".join(cmd))
        wants = self.units / "kiboto.service.wants" / short_address.UNIT
        if cmd[0] == "nft":
            there = self.table
            if cmd[1] == "delete":
                self.table = False
            return (0, "") if there else (1, "No such file or directory")
        verb = cmd[1]
        if verb == self.fails:
            return 1, "failed"
        if verb == "enable":
            wants.parent.mkdir(exist_ok=True)
            wants.symlink_to(self.units / short_address.UNIT) if not wants.is_symlink() else None
        if verb == "restart":
            self.active = self.table = True
        if verb == "disable":
            wants.unlink(missing_ok=True)
            self.active = self.table = False
        if verb == "is-active":
            return (0, "active") if self.active else (3, "inactive")
        return 0, ""

    def listen(self, *rows):
        """/proc/net/tcp and tcp6 with a listener per ("0.0.0.0" | "::" | address, port)."""
        text = {"tcp": "head\n", "tcp6": "head\n"}
        for ip, number in rows:
            if ip == "::":
                name, raw = "tcp6", "0" * 32
            else:
                name, raw = "tcp", f"{struct.unpack('=I', socket.inet_aton(ip))[0]:08X}"
            text[name] += f"   0: {raw}:{number:04X} 00000000:0000 0A 00000000:00000000 00:0 0 0 1\n"
            text[name] += f"   1: {raw}:{number:04X} 0100007F:9999 01 00000000:00000000 00:0 0 0 1\n"  # a visit
        for name, said in text.items():
            (self.proc / name).write_text(said)
        short_address._seen.clear()


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A machine of Kiboto OS with nothing on 80 or 443."""
    from backend.services import app_access, host_basics

    units, proc = tmp_path / "units", tmp_path / "net"
    units.mkdir()
    proc.mkdir()
    m = Machine(units, proc)
    m.apps = []
    m.listen()
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(short_address, "UNIT_DIR", str(units))
    monkeypatch.setattr(short_address, "PROC_NET", str(proc))
    monkeypatch.setattr(host_basics, "run", m.run)
    monkeypatch.setattr(app_access, "containers", lambda: m.apps)
    return m


def publishes(name, *ports, state="running"):
    return {
        "name": name,
        "state": state,
        "ports": [{"public_port": p, "private_port": p, "type": "tcp", "ip": "0.0.0.0"} for p in ports],
    }


# --- the switch ------------------------------------------------------------------------------------


def test_on_and_off_leave_one_unit_and_nothing_else(machine):
    assert short_address.set_here(True) is True and short_address.is_on() is True
    assert (machine.units / short_address.UNIT).read_text() == UNIT_TEXT
    assert machine.table is True
    assert short_address.set_here(False) is False and short_address.is_on() is False
    assert not (machine.units / short_address.UNIT).exists() and machine.table is False
    assert {c.split()[0] for c in machine.asked} == {"systemctl", "nft"}


@pytest.mark.parametrize("step", ["daemon-reload", "enable", "restart"])
def test_one_that_does_not_start_is_taken_away_again(machine, step):
    machine.fails = step
    with pytest.raises(RuntimeError, match="works as before"):
        short_address.set_here(True)
    assert not (machine.units / short_address.UNIT).exists() and short_address.is_on() is False


def test_kiboto_companion_has_none(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    for refused in (short_address.set_here, short_address.set_on):
        with pytest.raises(short_address.NotHere):
            refused(True)
    assert short_address.look() is None and short_address.is_on() is False and short_address.keep_here() is False


def test_the_door_takes_on_or_off_and_nothing_else(machine, monkeypatch):
    asked = []
    monkeypatch.setattr(short_address, "set_here", lambda on: asked.append(on) or on)
    op = host_door.OPERATIONS["address.short"]
    assert op.run(on=True) is True and asked == [True]
    good = {"op": "address.short", "args": {"on": False}}
    host_door._checked(good)
    for args in ({}, {"on": 1}, {"on": "yes"}, {"on": True, "port": 22}, {"on": True, "unit": "x"}, {"on": None}):
        with pytest.raises(ValueError):
            host_door._checked({"op": "address.short", "args": args})


def test_the_web_process_asks_the_door(machine, door_fake):
    fake = door_fake(lambda op, on: on)
    assert short_address.set_on(True) is True
    assert fake.calls == [("address.short", {"on": True})] and machine.asked == []


def test_an_update_never_switches_it_on(machine):
    # not among the units an update writes, and the door's start leaves a machine without it alone
    assert short_address.UNIT not in str(native_update.UNITS)
    assert host_door.short_address_at_start() is False
    assert machine.asked == [] and list(machine.units.iterdir()) == []
    (machine.units / short_address.UNIT).write_text(UNIT_TEXT)  # there, and switched off by hand
    assert host_door.short_address_at_start() is False
    assert not any("restart" in c or "enable" in c for c in machine.asked)


def test_where_it_is_on_the_doors_start_keeps_it(machine):
    short_address.set_here(True)
    machine.asked.clear()
    assert host_door.short_address_at_start() is False and machine.asked == ["nft list table ip kiboto_address"]
    machine.table = False  # someone's own `nft flush ruleset`
    assert host_door.short_address_at_start() is True and machine.table is True
    (machine.units / short_address.UNIT).write_text("[Unit]\nDescription=an older version's\n")
    assert host_door.short_address_at_start() is True
    assert (machine.units / short_address.UNIT).read_text() == UNIT_TEXT


def test_a_check_that_fails_does_not_stop_the_door(machine, monkeypatch):
    short_address.set_here(True)
    monkeypatch.setattr(short_address, "SOURCE", str(machine.units / "gone"))
    assert host_door.short_address_at_start() is False
    monkeypatch.setattr(short_address, "keep_here", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert host_door.short_address_at_start() is False


def test_the_unit_has_the_network_right_and_no_other():
    said = dict(re.findall(r"^(\w+)=(.*)$", UNIT_TEXT, re.M))
    assert said["CapabilityBoundingSet"] == said["AmbientCapabilities"] == "CAP_NET_ADMIN"
    assert said["Type"] == "oneshot" and said["DynamicUser"] == "yes" and said["NoNewPrivileges"] == "yes"
    rule = [r for r in UNIT_TEXT.splitlines() if "redirect" in r and not r.startswith("#")]
    assert len(rule) == 1 and "socket wildcard" in UNIT_TEXT  # an app that listens there is passed by
    assert "0.0.0.0/0" not in UNIT_TEXT


def test_the_rule_is_there_only_with_a_kiboto_that_sends_visitors_on():
    """An older version would run its page at the short address (ADR 0025): after going back to one, the
    rule stops with the version before and does not start again."""
    said = dict(re.findall(r"^(\w+)=(.*)$", UNIT_TEXT, re.M))
    assert said["PartOf"] == said["WantedBy"] == "kiboto.service"
    place = said["ConditionPathExists"]
    assert place == "/opt/kiboto/current/backend/services/short_address.py"
    assert (ROOT / place.removeprefix("/opt/kiboto/current/")).is_file()


# --- what else uses the ports ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rows", "at_home", "elsewhere"),
    [
        ([], False, False),
        ([("0.0.0.0", 80)], True, True),
        ([("::", 80)], True, True),
        ([(HOME, 80)], True, False),
        ([("127.0.0.1", 80)], False, False),
        ([("0.0.0.0", 8080)], False, False),
    ],
)
def test_who_listens_on_the_port(machine, rows, at_home, elsewhere):
    machine.listen(*rows)
    assert short_address.busy(80, HOME) is at_home
    assert short_address.busy(80, "192.0.2.99") is elsewhere
    assert short_address.busy(443, HOME) is False


def test_an_app_is_named_and_the_address_keeps_its_number(machine):
    short_address.set_here(True)
    assert short_address.look(HOME) == {"on": True, "used_by": [], "works": True, "port": 8082}
    assert short_address.number(HOME) == ""
    machine.apps = [publishes("Pi-hole", 80, 443), publishes("old", 80, state="exited")]
    machine.listen(("0.0.0.0", 80), ("::", 443))  # Docker's own listeners for it
    look = short_address.look(HOME)
    assert look["works"] is False
    assert look["used_by"] == [{"port": 80, "name": "Pi-hole"}, {"port": 443, "name": "Pi-hole"}]
    assert short_address.number(HOME) == ":8082"
    machine.listen()  # the app has gone, and the list of apps still names it for a minute
    assert short_address.number(HOME) == "" and short_address.look(HOME)["used_by"] == []


def test_a_program_without_a_name_counts_too(machine):
    short_address.set_here(True)
    machine.listen(("0.0.0.0", 443))
    assert short_address.look(HOME)["used_by"] == [{"port": 443, "name": ""}]


def test_the_sign_in_gate_counts_while_the_firewall_is_on(machine, monkeypatch):
    from backend.services import firewall

    monkeypatch.setattr(firewall, "sign_in_only_apps", lambda: [{"web": 80, "ports": [9000]}])
    monkeypatch.setattr(firewall, "state", lambda: {"enabled": True})
    assert short_address.busy(80) is True and short_address.busy(443) is False
    short_address._seen.clear()
    monkeypatch.setattr(firewall, "state", lambda: {"enabled": False})
    assert short_address.busy(80) is False


def test_the_number_stays_when_it_is_off_or_did_not_start(machine):
    assert short_address.number() == ":8082"
    short_address.set_here(True)
    machine.active = False
    assert short_address.number() == ":8082"


def test_kiboto_on_port_80_itself_has_nothing_to_switch(machine, monkeypatch):
    monkeypatch.setattr(short_address, "own_port", lambda: 80)
    assert short_address.look() is None and short_address.busy(80) is False


# --- a visit to the short address ------------------------------------------------------------------


class Moved:
    """A connection the machine's rule moved from `asked` to the web port."""

    def __init__(self, asked, ip=HOME, own=8082):
        self.raw, self.own = struct.pack("!2xH4s8x", asked, socket.inet_aton(ip)), own

    def getsockopt(self, level, name, size):
        assert (level, name, size) == (0, 80, 16)
        return self.raw

    def getsockname(self):
        return HOME, self.own


def test_where_the_visitor_was_going():
    assert web_front.asked_for(Moved(80)) == (80, HOME) and web_front.asked_for(Moved(443)) == (443, HOME)
    assert web_front.asked_for(Moved(8082)) == (0, "") and web_front.asked_for(Moved(80, own=80)) == (0, "")
    a, b = socket.socketpair()  # never moved, or not Linux
    with a, b:
        assert web_front.asked_for(a) == (0, "")


def _short(**kw):
    s = _scope(**kw)
    s["headers"] = [(k, b"kiboto.local" if k == b"host" else v) for k, v in s["headers"]]
    return {**s, "server": (HOME, 8082), "state": {web_front.SHORT: HOME}}


def _answer(scope):
    """What the web port answers, and whether Kiboto itself was asked."""
    sent, reached = [], []

    async def app(scope, receive, send):
        reached.append(scope)

    async def send(msg):
        sent.append(msg)

    asyncio.run(web_front.RedirectToHttps(app)(scope, None, send))
    return sent, bool(reached)


@pytest.mark.parametrize(
    "kw",
    [
        {},
        {"path": "/api/auth/login", "method": "POST"},
        {"path": "/api/auth/me", "headers": [(b"authorization", b"Bearer abc")]},
        {"path": "/sw.js", "accept": None},
        {"path": "/api/health"},
        {"client": ("127.0.0.1", 1)},
        {"headers": [(b"x-forwarded-for", b"192.0.2.7"), (b"x-forwarded-proto", b"https")]},
        {"scheme": "https"},
    ],
)
def test_nothing_of_kiboto_is_served_at_the_short_address(tls_on, kw):  # noqa: F811
    """An app may take the short address later: the browser must have kept nothing for it."""
    sent, reached = _answer(_short(**kw))
    assert reached is False and sent[0]["status"] == 307
    head = dict(sent[0]["headers"])
    assert head[b"cache-control"] == b"no-store" and b"set-cookie" not in head
    assert re.fullmatch(rb"https?://kiboto\.local:8082/.*a=1", head[b"location"])


def test_a_page_goes_straight_to_https_with_the_number(tls_on):  # noqa: F811
    assert web_front.with_number(_short()) == "https://kiboto.local:8082/?a=1"
    assert web_front.with_number(_short(scheme="https", method="POST")) == "https://kiboto.local:8082/?a=1"
    assert web_front.with_number(_short(accept=None)) == "http://kiboto.local:8082/?a=1"  # a script stays plain
    web_front.set_redirect(False)
    assert web_front.with_number(_short()) == "http://kiboto.local:8082/?a=1"
    s = {**_short(), "path": "/a b", "raw_path": b"/a%20b"}
    s["headers"] = [(b"host", b"[fd00::1]:80")]
    assert web_front.with_number(s) == "http://[fd00::1]:8082/a%20b?a=1"


@pytest.mark.parametrize(
    ("said", "name"),
    [
        (b"Kiboto.local", "Kiboto.local"),
        (b"kiboto.local:443", "kiboto.local"),
        (b"192.0.2.20", "192.0.2.20"),
        (b"[fd00::1]:80", "[fd00::1]"),
        (b"", HOME),
        (b"evil.example/x", HOME),
        (b"kiboto.local@evil.example", HOME),
        (b"evil.example:8082@x", HOME),
        (b"a..b", HOME),
        (b"-x", HOME),
        (b"kiboto.local\\@evil.example", HOME),
        (b"[evil.example]", HOME),
        (b"fd00::1", HOME),
        (b"kiboto.local#", HOME),
    ],
)
def test_a_name_that_is_none_is_never_repeated(said, name):
    s = _short()
    s["headers"] = [(b"host", said)] if said else []
    assert web_front.with_number(s) == f"http://{name}:8082/?a=1"


@pytest.mark.parametrize("raw", [b"@evil.example/", b"http://evil.example/x", b":1@evil.example"])
def test_a_path_that_is_none_leads_to_the_start(raw):
    assert web_front.with_number({**_short(), "raw_path": raw}) == "http://kiboto.local:8082/?a=1"


def test_live_connections_are_refused_and_the_programs_own_start_is_not():
    sent, reached = _answer({**_short(), "type": "websocket"})
    assert reached is False and sent == [{"type": "websocket.close", "code": 1008}]
    assert _answer({"type": "lifespan"}) == ([], True)


def test_a_header_never_makes_a_visit_short(tls_on):  # noqa: F811
    s = _short(scheme="https")
    del s["state"]  # to the web port, whatever name the visitor writes
    assert _answer(s)[1] is True


def test_the_whole_app_answers_nothing_there(port, monkeypatch, caplog):  # noqa: F811
    """The rule itself (ADR 0025): the page key a browser keeps belongs to the address it was opened at,
    and an app may have this one tomorrow. No page, file or answer of Kiboto may ever be given here."""
    from fastapi.testclient import TestClient

    from backend.main import app

    places = [
        "/",
        "/index.html",
        "/sw.js",
        "/manifest.webmanifest",
        "/dav/",
        "/.well-known/caldav",
        "/s/abc?key=SECRET",
    ]
    asks = [(m, p) for p in places for m in ("GET", "HEAD", "POST", "OPTIONS", "PROPFIND")]
    asks += [
        (m.upper(), re.sub(r"\{[^}]*\}", "x", p))
        for p, of in app.openapi()["paths"].items()
        for m in of
        if m in ("get", "put", "post", "patch", "delete")
    ]
    assert len(asks) > 1000
    here_, kept = TestClient(app, base_url="https://kiboto.local", follow_redirects=False), []

    async def at_the_short_address(scope, receive, send):
        state = {**(scope.get("state") or {}), web_front.SHORT: HOME}
        await app({**scope, "state": state, "server": (HOME, 8082)}, receive, send)

    here_._transport.app = at_the_short_address
    with caplog.at_level("DEBUG"):
        for method, place in asks:
            r = here_.request(method, place, headers={"Cookie": "session=x", "Origin": "https://kiboto.local"})
            assert (r.status_code, r.content) == (307, b""), (method, place)
            assert r.headers["location"] == f"https://kiboto.local:8082{place}"
            kept.append(set(r.headers))
    assert set().union(*kept) == {"location", "content-length", "cache-control"}  # no HSTS, no cookie
    assert "SECRET" not in "".join(m.getMessage() for m in caplog.records if m.name != "httpx")


def test_the_web_port_sends_a_short_visit_on_and_serves_the_others(port, monkeypatch):  # noqa: F811
    p, ca = port
    monkeypatch.setattr(web_front, "asked_for", lambda conn: (80, HOME))
    assert _get(p).startswith(b"HTTP/1.1 200")  # Kiboto Companion never looks
    web_front.set_short_address(lambda number, address: False)
    assert f"location: http://kiboto.local:{p}/".encode() in _get(p)
    assert f"location: https://kiboto.local:{p}/".encode() in _get(p, tls_ca=ca)
    monkeypatch.setattr(web_front, "asked_for", lambda conn: (0, ""))
    assert _get(p).startswith(b"HTTP/1.1 200")  # nothing stays behind for the next visitor


def test_https_is_closed_while_an_app_has_only_the_plain_address(port, monkeypatch):  # noqa: F811
    """A browser that tries https first must reach the app, not a Kiboto that answers in its place."""
    p, ca = port
    monkeypatch.setattr(web_front, "asked_for", lambda conn: (443, HOME))
    web_front.set_short_address(lambda number, address: (number, address) == (80, HOME))
    with pytest.raises(OSError):
        _get(p, tls_ca=ca)
    monkeypatch.setattr(web_front, "asked_for", lambda conn: (0, ""))  # the address with the number
    assert _get(p, tls_ca=ca).startswith(b"HTTP/1.1 200")
    web_front.set_short_address(lambda number, address: False)
    monkeypatch.setattr(web_front, "asked_for", lambda conn: (443, HOME))
    assert _get(p, tls_ca=ca).startswith(b"HTTP/1.1 307")


@pytest.mark.parametrize(("came_to", "viewer"), [(80, False), (443, False), (0, True)])
def test_a_machines_screen_is_not_reached_there(monkeypatch, came_to, viewer):
    """Remote Viewer's CONNECT (ADR 0031) is for the web port only: at the short address it is a visit
    like any other."""
    reached = []

    async def spice(conn):
        reached.append("viewer")

    async def ask():
        async def pages(make, conn, **kw):  # noqa: ARG001
            reached.append("page")

        monkeypatch.setattr(asyncio.get_running_loop(), "connect_accepted_socket", pages, raising=False)
        here_, there = socket.socketpair()
        with here_, there:
            there.sendall(b"CONNECT kb-1:61003 HTTP/1.0\r\n\r\n")
            await web_front.DualListener(here_, lambda: None, web_front.Contexts(), spice)._hand_over(here_)

    web_front.set_short_address(lambda number, address: False)
    monkeypatch.setattr(web_front, "asked_for", lambda conn: (came_to, HOME if came_to else ""))
    asyncio.run(ask())
    assert reached == ["viewer" if viewer else "page"]


# --- Settings --------------------------------------------------------------------------------------


@pytest.fixture
def named(machine, monkeypatch):
    from backend.hardware.net import topology
    from backend.services import console_screen, nas_name

    st = {"enabled": True, "running": True, "address": "kiboto.local", "url": "https://kiboto.local:8082"}
    monkeypatch.setattr(nas_name, "status", lambda: dict(st))
    monkeypatch.setattr(topology, "read_ip", lambda: HOME)
    monkeypatch.setattr(console_screen, "refresh", lambda: machine.asked.append("banner"))
    return st


def test_the_card_reads_and_switches_it(client, auth_headers, named, machine, door_fake):
    door_fake(lambda op, on: short_address.set_here(on))
    said = client.get("/api/network/nas-name", headers=auth_headers).json()
    assert said["short"]["on"] is False and said["short"]["address"] == "kiboto.local"
    assert said["url"].endswith(":8082")
    said = client.put("/api/network/short-address", headers=auth_headers, json={"on": True}).json()
    assert (said["short"]["on"], said["short"]["works"], machine.asked[-1]) != (False, False, "")
    assert said["short"]["works"] is True and "banner" in machine.asked
    named["running"] = False  # the name service is off: people type the address
    assert client.get("/api/network/nas-name", headers=auth_headers).json()["short"]["address"] == HOME
    said = client.put("/api/network/short-address", headers=auth_headers, json={"on": False}).json()
    assert said["short"]["on"] is False


def test_who_may_not_switch_it(client, auth_headers, named, machine, monkeypatch):
    assert client.put("/api/network/short-address", json={"on": True}).status_code in (401, 403)
    assert client.put("/api/network/short-address", headers=auth_headers, json={}).status_code == 422
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert client.put("/api/network/short-address", headers=auth_headers, json={"on": True}).status_code == 409
    assert client.get("/api/network/nas-name", headers=auth_headers).json()["short"] is None
    monkeypatch.setattr(short_address, "set_on", lambda on: (_ for _ in ()).throw(RuntimeError("did not start")))
    assert client.put("/api/network/short-address", headers=auth_headers, json={"on": True}).status_code == 502
    assert machine.asked == []


# --- the machine's own screen ----------------------------------------------------------------------


def test_the_screen_knows_it_before_kiboto_answers(tmp_path, monkeypatch):
    on = tmp_path / "wanted"
    (tmp_path / "net").mkdir()
    monkeypatch.setattr(here, "SHORT_ON", str(on))
    monkeypatch.setattr(here, "PROC", str(tmp_path))
    assert here.short_address() is False
    on.symlink_to(tmp_path / "unit")
    assert here.short_address() is True
    row = "   0: 00000000:0050 00000000:0000 0A 0 0\n"
    (tmp_path / "net" / "tcp").write_text("head\n" + row.replace("0A", "01"))
    assert here.short_address() is True  # a visit, not a listener
    (tmp_path / "net" / "tcp6").write_text("head\n" + row.replace("00000000:0050", "0" * 32 + ":01BB"))
    assert here.short_address() is False


def test_the_console_says_the_address_that_opens(machine, tmp_path, monkeypatch):
    from backend import first_run
    from backend.services import console_screen

    def banner():
        text = console_screen.render(run=lambda *a, **kw: (0, "", ""), pools=[], data_dir=str(tmp_path))
        return console_screen._ESCAPES.sub("", text)

    monkeypatch.setattr(here, "SHORT_ON", short_address._wanted())
    monkeypatch.setattr(first_run, "ISSUE", str(tmp_path / "issue"))
    monkeypatch.setattr(first_run, "MOTD", str(tmp_path / "motd"))
    short_address.set_here(True)
    first_run.write_notice("ABCD-EFGH-JKMN")
    assert "://\\n.local   then shows :8082\n" in banner()
    assert "://\\4 in a browser" in (tmp_path / "issue").read_text()
    assert "address bar then shows :8082" in (tmp_path / "issue").read_text()
    short_address.set_here(False)
    first_run.write_notice("ABCD-EFGH-JKMN")
    assert "://\\n.local:8082\n" in banner() and "://\\4:8082 in a browser" in (tmp_path / "issue").read_text()
    assert "then shows :8082" not in banner() + (tmp_path / "issue").read_text()


# --- the installer ---------------------------------------------------------------------------------


def _installer(*functions):
    """The named functions of install.sh, as they are."""
    text = (ROOT / "packaging" / "install.sh").read_text()
    out = []
    for name in functions:
        found = re.search(rf"^{name}\(\) \{{.*?(?:\}}$|^\}}$)", text, re.M | re.S)
        one = re.search(rf"^{name}\(\) \{{[^\n]*\}}$", text, re.M)
        out.append((one or re.search(rf"^{name}\(\) \{{\n.*?^\}}$", text, re.M | re.S) or found).group(0))
    return "\n".join(out)


@pytest.fixture
def new_machine(tmp_path):
    """Runs functions of install.sh with folders of the test's own and commands that only write down
    what they were asked."""
    etc, data, units, stubs = (tmp_path / n for n in ("etc", "data", "units", "stubs"))
    units.mkdir()
    stubs.mkdir()
    log = tmp_path / "asked"
    for name in ("systemctl", "nft", "getent", "chgrp"):
        extra = ' [ "$1" = is-active ] && exit "${INACTIVE:-0}"' if name == "systemctl" else ""
        (stubs / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {shlex.quote(str(log))}\n{extra}\nexit 0\n')
        (stubs / name).chmod(0o755)

    def go(script, functions=("already_managed", "mark_started", "mark_started_if_new", "mark_first_install"), **env):
        log.write_text("")
        body = _installer(*functions)
        body = f'set -eu\nETC={etc}\nDATA={data}\nPREFIX={tmp_path}/opt\nsay() {{ echo "$*"; }}\n{body}\n{script}\n'
        body = body.replace("/etc/systemd/system/", f"{units}/")  # never the machine's own
        done = subprocess.run(
            ["sh", "-c", body],
            env={"PATH": f"{stubs}:{os.environ['PATH']}", **env},
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout, log.read_text()

    go.etc, go.data, go.units = etc, data, units
    return go


def test_only_a_first_install_is_marked(new_machine):
    mark = new_machine.etc / "first-install"
    new_machine("mark_first_install; mark_started_if_new")
    assert mark.exists()
    new_machine.data.mkdir()
    (new_machine.data / "users.db").write_text("x")
    new_machine("mark_first_install; mark_started_if_new")
    assert mark.exists()  # stopped halfway and run again: still the first
    mark.unlink()
    new_machine("mark_first_install")
    assert not mark.exists()  # Kiboto's data from before is here
    shutil.rmtree(new_machine.data)
    (new_machine.etc / "managed").write_text("x")
    new_machine("mark_first_install")
    assert not mark.exists()  # an update, or --force over a Kiboto that runs


def test_the_installer_switches_it_on_for_a_first_install_only(new_machine):
    text = _installer("service")
    part = text[text.index('  if [ -e "$ETC/first-install" ]') : text.index("  # Kiboto stopped while")]
    src = ROOT.as_posix()
    new_machine.etc.mkdir()
    _, asked = new_machine(f"src={src}\n{part}")
    assert asked == "" and list(new_machine.units.iterdir()) == []
    (new_machine.etc / "first-install").write_text("")
    _, asked = new_machine(f"src={src}\n{part}")
    assert "enable -q --now kiboto-address.service" in asked
    assert (new_machine.units / short_address.UNIT).read_text() == UNIT_TEXT
    assert text.index("kiboto-address.service") < text.index("systemctl start kiboto.service")


def test_people_are_told_the_address_that_opens(new_machine):
    new_machine.etc.mkdir()
    ask = 'echo "at$(address_number)"'
    assert new_machine(ask, ("address_number",))[0] == "at:8082\n"
    (new_machine.etc / "first-install").write_text("")
    assert new_machine(ask, ("address_number",))[0] == "at\n"
    assert new_machine(ask, ("address_number",), INACTIVE="3")[0] == "at:8082\n"


def test_both_ways_to_install_mark_and_clear_it():
    text = (ROOT / "packaging" / "install.sh").read_text()
    runs = text[text.index('case "${1:-}" in\n  --from)') :]
    assert runs.count("must_be_fresh; mark_first_install; mark_started_if_new") == 2
    assert runs.count('rm -f "$ETC/first-install"\n    rm -f "$ETC/install-started" ;;') == 2


def test_uninstall_takes_it_away():
    text = _installer("uninstall")
    for said in (
        "systemctl disable -q --now kiboto-address.service",
        "rm -f /etc/systemd/system/kiboto-address.service",
        "nft delete table ip kiboto_address",
        '"$ETC/first-install"',
    ):
        assert said in text


def test_what_is_changed_is_written_down():
    source = (ROOT / "backend" / "services" / "change_labels.py").read_text()
    assert '"/api/network/short-address": ("s_short_address", ' in source
