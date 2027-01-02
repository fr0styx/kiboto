"""Kiboto OS: Help and repair on the sixth console. What it finds, says and does; its narrow rights; and that
it still says something when the version in use is broken."""

import ast
import contextlib
import json
import os
import pty
import re
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from backend.hardware.net import automatic
from backend.machine_screen import draw, help_pages, here
from backend.services import admin_verifiers, package_work, screen_unit
from backend.services import help_checks as checks
from backend.services import help_guard as guard
from backend.services import help_program as main
from tests.test_screen_unit import PACKAGING, ROOT, unit

NOW = 1798480920.0
SIZES = [(640, 480), (800, 600), (1024, 768), (1280, 800), (1920, 1080)]


def facts(**more):
    base = {"free": 38 * 10**9, "card": "enp1s0", "address": "192.0.2.20", "router": "192.0.2.1"}
    return checks.Facts(**{**base, "network": "192.0.2.0/24", "name": "kiboto.local", "version": "2.2.0", **more})


# --- the firewall, read as the kernel applies it -------------------------------------------------
def match(kind, what, right, op="=="):
    return {"match": {"op": op, "left": {kind: what}, "right": right}}


SRC, PORT = {"protocol": "ip", "field": "saddr"}, {"protocol": "tcp", "field": "dport"}


def net_(text):
    addr, _, size = text.partition("/")
    return {"prefix": {"addr": addr, "len": int(size)}}


HOME = [net_("10.0.0.0/8"), net_("172.16.0.0/12"), net_("192.168.0.0/16")]


def rules(*more, policy="drop"):
    """What nft says of Kiboto's own table, as firewall.ruleset writes it."""
    first = [
        [match("ct", {"key": "state"}, ["established", "related"], "in"), {"accept": None}],
        [match("ct", {"key": "state"}, "invalid", "in"), {"drop": None}],
        [match("meta", {"key": "iif"}, "lo"), {"accept": None}],
        [match("payload", {"protocol": "ip", "field": "protocol"}, "icmp"), {"accept": None}],
        [match("meta", {"key": "l4proto"}, "ipv6-icmp"), {"accept": None}],
        [match("meta", {"key": "iifname"}, {"set": ["docker0", "br-*"]}), {"drop": None}],
        [match("payload", SRC, {"set": HOME}), {"accept": None}],
        [
            match("meta", {"key": "iifname"}, {"set": ["tailscale*"]}),
            match("payload", SRC, net_("100.64.0.0/10")),
            {"accept": None},
        ],
        [match("payload", {"protocol": "ip6", "field": "saddr"}, {"set": [net_("fc00::/7")]}), {"accept": None}],
    ]
    out = [{"metainfo": {}}, {"table": {"name": "kiboto"}}]
    out += [{"chain": {"name": "input", "policy": policy}}, {"chain": {"name": "forward", "policy": "accept"}}]
    out += [{"rule": {"chain": "forward", "expr": [{"accept": None}]}}]
    return json.dumps({"nftables": out + [{"rule": {"chain": "input", "expr": e}} for e in [*first, *more]]})


OUTSIDE = [match("payload", PORT, {"set": [8082, 8443]}), {"accept": None}]
PENDING = [match("payload", SRC, {"set": [net_("203.0.113.0/24")]}), match("payload", PORT, 8082), {"accept": None}]


@pytest.mark.parametrize(
    ("said", "network", "is_"),
    [
        (rules(), "192.168.1.0/24", "open"),
        (rules(), "203.0.113.0/24", "closed"),
        (rules(PENDING), "203.0.113.0/24", "open"),  # the page only, until the owner says which network is home
        (rules(OUTSIDE), "203.0.113.0/24", "open"),
        (rules([match("payload", PORT, 22), {"accept": None}]), "203.0.113.0/24", "closed"),
        (rules([match("payload", PORT, {"range": [8000, 8100]}), {"accept": None}]), "203.0.113.0/24", "open"),
        (rules([match("payload", SRC, net_("203.0.113.0/24"), "!="), {"accept": None}]), "203.0.113.0/24", "closed"),
        (rules([match("fib", {"flags": ["daddr"]}, "local"), {"accept": None}]), "203.0.113.0/24", "unknown"),
        (rules(policy="accept"), "203.0.113.0/24", "open"),
        ("not json", "192.168.1.0/24", "unknown"),
        ('{"nftables": []}', "192.168.1.0/24", "unknown"),
    ],
)
def test_whether_the_firewall_lets_the_home_in(said, network, is_):
    assert checks.lets_in(said, "enp1s0", network, 8082) == is_


def test_an_apps_network_is_not_the_home():
    assert checks.lets_in(rules(), "docker0", "172.17.0.0/16", 8082) == "closed"


def test_list_is_the_only_thing_asked_of_the_firewall():
    assert checks.NFT_LIST == ("nft", "-j", "list", "table", "inet", "kiboto")
    for name in ("help_checks", "help_guard", "help_program"):
        with open(f"{ROOT}/backend/services/{name}.py", encoding="utf-8") as f:
            words = [n.value for n in ast.walk(ast.parse(f.read())) if isinstance(n, ast.Constant)]
        assert words.count("nft") == (1 if name == "help_checks" else 0)
        assert not [w for w in words if isinstance(w, str) and re.match(r"(add|insert|delete|flush|replace) ", w)]


@pytest.mark.single_thread
def test_the_firewall_is_read_by_a_process_of_its_own():
    """The right to change the network leaves the process that reads the keys, and the other one has no keyboard."""
    kept = []
    asks = type("G", (), {"answer": lambda self, _a: (0, f"{os.getppid()} {os.path.realpath('/dev/fd/0')}")})()
    wall = guard.Line(asks, kept.append)
    try:
        assert kept == [checks.CAP_DAC_READ_SEARCH]  # the child kept its own to itself
        parent = wall.read()[1].split()[0]
        assert parent == str(os.getpid()) and wall.read()[0] == 0  # asked twice, answered twice
    finally:
        wall.line.close()
        assert os.waitstatus_to_exitcode(os.waitpid(wall.pid, 0)[1]) == 0
    f = facts()
    checks.look_at_wall(f, wall)  # gone: not known, and no fault made of it
    assert f.wall == "unknown"


def test_no_table_is_a_firewall_that_is_off():
    f = facts()
    checks.look_at_wall(f, type("W", (), {"read": lambda self: (1, "Error: No such file or directory")})())
    assert f.wall == "off" and help_pages.in_order(f)


# --- Kiboto and its services ---------------------------------------------------------------------
def started(secs):
    """What systemd says of a service whose last start was so long ago (its clock counts from the machine's start)."""
    at = str(int((time.monotonic() - secs) * 1e6))
    return {"InactiveExitTimestampMonotonic": at, "ActiveEnterTimestampMonotonic": at}


class Systemd:
    def __init__(self, monkeypatch, tmp_path):
        self.web = {"ActiveState": "active", "NRestarts": "0", **started(9000)}
        self.door, self.opens, self.packages, self.did = (
            {"ActiveState": "active", "SubState": "running", "NRestarts": "0", **started(9000)},
            True,
            "inactive",
            [],
        )
        self.prefix = tmp_path
        monkeypatch.setattr(checks, "PREFIX", str(tmp_path))
        monkeypatch.setattr(package_work, "DPKG_FRONTEND", str(tmp_path / "lock-frontend"))
        monkeypatch.setattr(checks, "answers", lambda port: self.opens)

    def run(self, cmd, timeout=0):
        self.did.append(" ".join(cmd))
        if cmd[1] == "is-active":
            return 0, "\n".join([self.packages, *["inactive"] * (len(cmd) - 3)])
        parts = [{"Id": checks.WEB, **self.web}, {"Id": checks.DOOR, **self.door}]
        return 0, "\n\n".join("\n".join(f"{k}={v}" for k, v in p.items()) for p in parts) + "\n"

    def look(self):
        f = facts()
        checks.look_at_kiboto(f, self.run)
        return f


@pytest.fixture(autouse=True)
def _no_process_left_behind(monkeypatch):
    """The menu leaves a process that hangs behind and clears it away at its next question. Here there is
    none, and another test looks for processes nobody waited for."""
    made, fork = [], os.fork

    def noted():
        pid = fork()
        if pid:
            made.append(pid)
        return pid

    monkeypatch.setattr(os, "fork", noted)
    yield
    for pid in made:
        with contextlib.suppress(ChildProcessError):  # waited for already
            if os.waitpid(pid, os.WNOHANG)[0] == 0:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)


@pytest.fixture
def systemd(monkeypatch, tmp_path):
    return Systemd(monkeypatch, tmp_path)


def test_what_kibotos_silence_means(systemd):
    assert (systemd.look().kiboto, systemd.look().door, systemd.look().busy) == ("answers", True, "")
    systemd.opens = False
    assert systemd.look().kiboto == "silent"
    systemd.web.update(started(20))
    assert systemd.look().kiboto == "starting"
    systemd.web["NRestarts"] = "14"
    assert (systemd.look().kiboto, systemd.look().stops) == ("stops", 14)
    systemd.web = {"ActiveState": "failed", "NRestarts": "0", "InactiveEnterTimestamp": "@1798480020"}
    assert (systemd.look().kiboto, systemd.look().stopped_at) == ("stopped", 1798480020.0)
    (systemd.prefix / package_work.SWITCHING).touch()
    assert systemd.look().kiboto == "unfinished"
    systemd.door = {"ActiveState": "failed"}
    systemd.opens = True
    systemd.web = {"ActiveState": "active", "NRestarts": "0", **started(9000)}
    f = systemd.look()
    assert (f.kiboto, f.door) == ("answers", False) and not help_pages.in_order(f)


LOOPS = [
    {"ActiveState": "activating", "SubState": "auto-restart", "NRestarts": "480"},
    {"ActiveState": "activating", "SubState": "start-pre", "NRestarts": "480"},
    {"ActiveState": "active", "SubState": "running", "NRestarts": "481"},
    {"ActiveState": "deactivating", "SubState": "stop-post", "NRestarts": "481"},
]


@pytest.mark.parametrize("state", LOOPS, ids=lambda s: s["SubState"])
def test_a_root_service_that_never_stays_is_a_fault(systemd, state):
    """Between two crashes systemd calls it activating or active; the page opens all the while."""
    systemd.door = {**state, **started(2)}  # counted from now: the file may have been read minutes ago
    f = systemd.look()
    assert not f.door and not help_pages.in_order(f)
    page = help_pages.found(f, NOW)
    assert page["blocks"][0]["name"] == "Kiboto’s system service does not stay running" and page["enter"] == "restart"
    systemd.door = {**LOOPS[0], "NRestarts": "1"}  # the first time already: it is not running
    assert not systemd.look().door
    systemd.door = {"ActiveState": "active", "NRestarts": "3", **started(90 * 86400)}  # crashes of long ago
    assert systemd.look().door and help_pages.in_order(systemd.look())


def test_old_crashes_of_kiboto_are_not_a_crash_loop(systemd):
    systemd.opens = False
    systemd.web.update(NRestarts="3")
    assert systemd.look().kiboto == "silent"
    systemd.web.update(started(30))
    assert systemd.look().kiboto == "stops"
    systemd.web = {"ActiveState": "inactive", "NRestarts": "7"}  # stopped by someone after that
    assert systemd.look().kiboto == "stopped"


@pytest.mark.parametrize("said", [(127, "Command timed out"), (1, "Failed to connect to bus"), (0, ""), (0, "Id=x")])
def test_no_answer_of_systemd_is_not_a_stopped_service(systemd, said):
    for opens, kiboto in ((True, "answers"), (False, "unknown")):
        systemd.opens = opens
        f = facts()
        checks.look_at_kiboto(f, lambda cmd, timeout=0: said)
        assert (f.kiboto, f.known, f.door) == (kiboto, False, True) and not help_pages.in_order(f)
        page = help_pages.found(f, NOW)
        assert page["enter"] == "look" and page["foot"]["button"] == ["Enter", "Look again"]
        assert ["R", "Restart the machine"] in page["foot"]["left"]


@pytest.mark.parametrize(
    ("web", "door", "kiboto"),
    [
        ({"ActiveState": "inactive", "Job": "214"}, {"ActiveState": "activating", "SubState": "start-pre"}, "starting"),
        ({"ActiveState": "inactive", "Job": "214"}, None, "starting"),  # it waits for the pools
        ({"ActiveState": "inactive"}, {"ActiveState": "inactive", "Job": "7"}, "starting"),
        ({"ActiveState": "activating", "SubState": "auto-restart", "NRestarts": "1"}, None, "starting"),
        ({"ActiveState": "deactivating", "Job": "300"}, None, "stopping"),
        ({"ActiveState": "inactive"}, None, "stopped"),
    ],
)
def test_a_machine_that_is_starting_is_not_broken(systemd, web, door, kiboto):
    systemd.opens, systemd.web, systemd.door = False, web, door or systemd.door
    f = systemd.look()
    assert f.kiboto == kiboto and f.door
    page = help_pages.found(f, NOW)
    assert page["enter"] == ("restart" if kiboto == "stopped" else "look")


def test_a_root_service_on_its_way_is_not_started_again(systemd):
    systemd.door = {"ActiveState": "deactivating", "Job": "12"}
    f = systemd.look()
    assert (f.kiboto, f.door, f.door_starting) == ("answers", True, True)
    assert help_pages.found(f, NOW)["enter"] == "look"


@pytest.mark.parametrize("web", [{"ActiveState": "inactive"}, {"ActiveState": "failed"}, LOOPS[0]])
def test_something_else_on_kibotos_port_is_not_kiboto(systemd, web):
    systemd.web = web
    assert systemd.look().kiboto in ("stopped", "stops") and not help_pages.in_order(systemd.look())


@pytest.mark.parametrize(
    ("web", "kiboto"),
    [
        (LOOPS[2], "stops"),  # it cannot open the port and ends: active for a few seconds, again and again
        ({"ActiveState": "active", "NRestarts": "0"}, "starting"),
        ({"ActiveState": "deactivating", "NRestarts": "0"}, "stopping"),
    ],
    ids=["restarted often", "first start", "closing"],
)
@pytest.mark.parametrize("other", [b"<html>", b'{"status":"ok"}', b'{"status":"ok","version":"1.0"}'])
def test_another_program_does_not_hide_a_kiboto_that_does_not_run(monkeypatch, systemd, port, web, kiboto, other):
    monkeypatch.setattr(checks, "answers", lambda n: checks.page_opens(n))
    systemd.web = {**web, **started(5)}
    f = facts(port=port(b"HTTP/1.1 200 OK\r\n\r\n" + other))
    checks.look_at_kiboto(f, systemd.run)
    assert f.kiboto == kiboto and not help_pages.in_order(f)


def test_a_kiboto_that_is_closing_says_so(systemd):
    """Its own page may still answer for a moment."""
    systemd.web = {"ActiveState": "deactivating", "NRestarts": "0", **started(9000)}
    assert systemd.look().kiboto == "stopping"
    assert help_pages.found(systemd.look(), NOW)["blocks"][0]["name"] == "Kiboto is closing"


def test_no_word_on_debians_updates_is_not_a_no(systemd):
    assert checks.busy(systemd.run) == ""
    for said in ((127, "Command timed out after 4 seconds"), (1, "Failed to connect to bus: No such file"), (0, "")):
        assert checks.busy(lambda cmd, timeout=0, said=said: said) is None
    assert checks.busy(lambda cmd, timeout=0: (3, "inactive\n" * 3 + "active\n")) == "packages"


def test_the_exit_code_of_is_active_does_not_hide_its_answer():
    """Debian's security fixes run in a unit that is "activating" to its end: is-active then says 3."""
    ask = lambda cmd, timeout=0: checks.run(["sh", "-c", "echo activating; exit 3"])  # noqa: E731
    assert package_work.debian_at_work(ask).startswith("Debian's updates")


def test_software_being_changed_is_seen(systemd):
    systemd.packages = "active"
    assert systemd.look().busy == "packages"
    systemd.packages = "inactive"
    (systemd.prefix / package_work.UPDATE_LOCK).write_text(f"handed {time.time()}")
    assert systemd.look().busy == "update"
    # a helper that was killed a moment ago leaves its own note: nothing works on it any more
    (systemd.prefix / package_work.UPDATE_LOCK).write_text("helper 1970\n")
    assert systemd.look().busy == ""


def test_dpkgs_lock_is_seen_where_the_system_is_read_only(monkeypatch):
    """A unit with ProtectSystem=strict gets EROFS, not "permission denied": it read as nobody holding the lock."""
    asked = []
    monkeypatch.setattr(package_work, "_listed", lambda path: asked.append(path) or True)

    def refuse(error):
        def open_(*_a, **_k):
            raise error

        monkeypatch.setattr(package_work.os, "open", open_)

    refuse(OSError(30, "Read-only file system"))
    assert package_work._held("/var/lib/dpkg/lock-frontend") and asked == ["/var/lib/dpkg/lock-frontend"]
    refuse(PermissionError(13, "no"))
    assert package_work._held("/x")
    refuse(FileNotFoundError(2, "no dpkg"))
    assert not package_work._held("/x") and len(asked) == 2


@pytest.mark.parametrize(
    ("kiboto", "door", "did"),
    [
        ("stopped", True, ["restart kiboto.service"]),
        ("stops", False, ["start kiboto-door.service", "restart kiboto.service"]),
        ("silent", True, ["restart kiboto.service"]),
        # "start": where it came back by itself meanwhile, it keeps the encrypted and cloud folders open
        ("answers", False, ["start kiboto-door.service"]),
        ("unfinished", True, ["restart kiboto-door.service"]),  # it finishes the switch and starts Kiboto itself
    ],
)
def test_what_is_started_again(kiboto, door, did):
    said = []
    main.start_again(facts(kiboto=kiboto, door=door), lambda cmd: said.append(cmd) or (0, ""))
    assert [" ".join(c[2:]) for c in said if c[1] == "--no-block"] == did
    named = {w for c in said for w in c if w.endswith(".service")}
    assert named <= {"kiboto.service", "kiboto-door.service"}


# --- the page itself, and what hangs -------------------------------------------------------------
@pytest.fixture
def port():
    """Something on the page's port that says the given parts, a moment apart."""
    threads = []
    stop = threading.Event()

    def serve(*parts, every=0.02):
        line = socket.create_server(("127.0.0.1", 0))
        number = line.getsockname()[1]
        line.settimeout(0.1)

        def talk():
            # Closing a socket in another thread may leave accept() blocked on Linux.
            with line:
                while not stop.is_set():
                    try:
                        conn, _ = line.accept()
                    except TimeoutError:
                        continue
                    with conn, contextlib.suppress(OSError):
                        conn.settimeout(3)
                        conn.recv(1000)
                        for part in parts:
                            conn.sendall(part)
                            if stop.wait(every):
                                return

        thread = threading.Thread(target=talk)
        threads.append(thread)
        thread.start()
        return number

    yield serve
    stop.set()
    for thread in threads:
        thread.join(4)
        assert not thread.is_alive()


OWN = b'{"status":"%s","version":"2.1.0","build":"0123456789ab","checks":{'  # as every version begins it


def test_whether_the_page_opens(port):
    for status in (b"ok", b"starting", b"degraded"):
        assert checks.page_opens(port(b"HTTP/1.1 200 OK\r\nserver: x\r\n\r\n" + OWN % status))
    assert checks.page_opens(port(b"HTTP/1.1 5", b"03 No\r\na: b\r\n\r", b"\n" + OWN[:20] % b"ok", OWN[20:]))
    assert checks.page_opens(port(b"HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\n\r\n3e8\r\n" + OWN % b"ok"))
    assert not checks.page_opens(port(b"HTTP/1.1 404 No\r\n\r\n" + OWN % b"ok"))
    assert not checks.page_opens(port(b"HTTP/1.1 100 Continue\r\n\r\n"))


@pytest.mark.parametrize(
    "said", [b"", b"another app", b'{"status":"ok"}', b'{"status":"ok","version":"3"}', b"x" * 99999]
)
def test_another_programs_answer_is_not_kibotos(port, said):
    begun = time.monotonic()
    assert not checks.page_opens(port(b"HTTP/1.1 200 OK\r\n\r\n" + said), 2)
    assert time.monotonic() - begun < 5


def test_kibotos_own_answer_is_known(port):
    """What the page really sends, so that a change there is noticed here."""
    from backend.api import system

    said = system.health()
    assert checks.page_opens(port(b"HTTP/1.1 %d X\r\n\r\n" % said.status_code + said.body))


def test_one_limit_for_the_whole_question(port):
    """A letter now and then is no answer, however long it goes on."""
    begun = time.monotonic()
    assert not checks.page_opens(port(*[b"H"] * 100, every=0.05), 0.3)
    assert time.monotonic() - begun < 2


def test_its_silence_counts_the_second_time(monkeypatch):
    said = [False, True, False, False]
    monkeypatch.setattr(checks, "page_opens", lambda _port: said.pop(0))
    assert checks.answers(8082, lambda _s: None) and not checks.answers(8082, lambda _s: None) and not said


@pytest.mark.single_thread
def test_what_hangs_is_left_behind():
    begun = time.monotonic()
    assert checks.within(0.2, lambda: time.sleep(30), "no answer") == "no answer"
    assert checks.Aside(lambda: time.sleep(30), 30).answer(lambda: True) is None  # Esc
    assert time.monotonic() - begun < 5
    assert checks.within(5, lambda: "x" * 300_000) == "x" * 300_000
    assert checks.within(5, lambda: 1 / 0, "gone") == "gone"
    f = facts()
    found = checks.aside(f, lambda f: setattr(f, "disk", "full"), 5).answer()
    assert found == {"disk": "full"} and f.disk == "ok"


def test_not_more_and_more_of_them(monkeypatch):
    monkeypatch.setattr(checks, "_gone", lambda _pid: False)  # they wait for the disk and cannot be ended
    monkeypatch.setattr(checks.Aside, "left", [1] * 6)
    monkeypatch.setattr(checks.os, "fork", lambda: pytest.fail("another one"))
    assert checks.within(5, lambda: 1) is None


@pytest.mark.single_thread
def test_what_a_person_asked_for_is_done_all_the_same(monkeypatch):
    """However many questions a disk that hangs has left behind."""
    monkeypatch.setattr(checks.Aside, "left", [1] * 9)
    monkeypatch.setattr(checks, "_gone", lambda pid: pid != 1)
    monkeypatch.setattr(main, "restart_machine", lambda: True)
    assert main.reboot_aside() is True
    read, write = os.pipe()
    monkeypatch.setattr(main, "start_again", lambda f: os.write(write, f.kiboto.encode()))
    main.start_aside(facts(kiboto="silent"))
    os.close(write)
    with open(read, "rb") as f:
        assert f.read() == b"silent"


class Closed:
    def read(self):
        return 1, "No such file"


@pytest.mark.single_thread
def test_a_disk_that_hangs_does_not_hang_the_page(monkeypatch):
    monkeypatch.setattr(checks, "look_at_names", lambda f: setattr(f, "version", "2.2.0"))
    monkeypatch.setattr(checks, "answers", lambda _port: True)
    monkeypatch.setattr(checks, "ask_systemd", lambda: None)
    monkeypatch.setattr(checks, "look_at_disk", lambda _f: time.sleep(30))
    monkeypatch.setattr(checks, "look_at_network", lambda f: setattr(f, "net", "no_router"))
    monkeypatch.setattr(checks, "look_at_files", lambda _f: time.sleep(30))
    monkeypatch.setattr(checks, "DISK_SECS", 0.2)
    monkeypatch.setattr(checks, "FILES_SECS", 0.2)
    f, begun = checks.Facts(), time.monotonic()
    assert main.look(f, Closed(), lambda show=True: True) and time.monotonic() - begun < 5
    assert (f.version, f.kiboto, f.disk, f.net, f.wall) == ("2.2.0", "answers", "silent", "no_router", "off")
    page = help_pages.found(f, NOW)
    assert "The system disk does not answer" in json.dumps(page, ensure_ascii=False)
    assert page["foot"]["button"] == ["R", "Restart the machine"]


@pytest.mark.single_thread
def test_esc_within_a_check(monkeypatch):
    for name in ("look_at_names", "look_at_disk", "look_at_network"):
        monkeypatch.setattr(checks, name, lambda _f: None)
    monkeypatch.setattr(checks, "answers", lambda _port: time.sleep(30))
    monkeypatch.setattr(checks, "ask_systemd", lambda: time.sleep(30))
    typed, begun = [b"", b"", b"", main.ESC], time.monotonic()
    menu = main.Help(
        look=lambda f, step: main.look(f, Closed(), step),
        show=lambda _st: None,
        go=lambda _n: None,
        pressed=lambda: typed.pop(0) if typed else b"",
    )
    menu.key(b"1")
    assert menu.where == "menu" and time.monotonic() - begun < 5


def test_the_page_says_how_long_it_may_take():
    asked = max(checks.KIBOTO_SECS, checks.DISK_SECS, checks.NET_SECS)  # at the same time
    longest = checks.NAMES_SECS + asked + checks.WALL_SECS + 1
    assert longest <= 18 and "up to 20 seconds" in help_pages.looking([])["under"]
    assert 2 * checks.PAGE_SECS + 0.5 < checks.KIBOTO_SECS and 2 * checks.ASK_SECS < checks.KIBOTO_SECS


# --- the disk, the network, the way back ---------------------------------------------------------
def test_the_system_disk(monkeypatch, tmp_path):
    room = type("S", (), {"f_bavail": 100, "f_frsize": 10**6})()
    monkeypatch.setattr(checks, "DATA", str(tmp_path))
    monkeypatch.setattr(checks.os, "statvfs", lambda _p: room)
    monkeypatch.setattr(here, "PROC", str(tmp_path))
    (tmp_path / "self").mkdir()
    f = facts()
    for options, is_ in (("rw,relatime", "full"), ("ro,relatime", "readonly")):
        # the unit sees every disk read-only; the last word is the file system's own
        (tmp_path / "self/mountinfo").write_text(f"22 1 0:20 / / ro,relatime shared:1 - ext4 /dev/sda2 {options}\n")
        checks.look_at_disk(f)
        assert f.disk == is_
    room.f_bavail = 10**4
    (tmp_path / "self/mountinfo").write_text("22 1 0:20 / / ro - ext4 /dev/sda2 rw\n")
    (tmp_path / "boot-environments.json").write_text('{"copies": [{"name": "@kiboto-pre-1"}]}')
    checks.look_at_disk(f)
    assert (f.disk, f.free, f.copies) == ("ok", 10**10, True)
    monkeypatch.setattr(checks, "DATA", str(tmp_path / "gone"))
    checks.look_at_disk(f)
    assert f.disk == "unreadable"


def test_the_network(monkeypatch):
    plugged, answers = [True], [True]
    monkeypatch.setattr(here, "plugged", lambda: plugged[0])
    monkeypatch.setattr(checks, "router_answers", lambda _a: answers[0])
    monkeypatch.setattr(checks.automatic, "by_hand", lambda: True)
    there = here.Net("enp1s0", "192.0.2.20", "192.0.2.0/24", "192.0.2.1")

    def look(net):
        monkeypatch.setattr(here, "net", lambda: net)
        f = facts()
        checks.look_at_network(f)
        monkeypatch.setattr(checks, "look_at_way_back", lambda _f: None)
        checks.look_at_files(f)
        return f.net, f.network_set

    assert look(there) == ("ok", False)
    assert look(there._replace(router="")) == ("no_router", False)
    answers[0] = False
    assert look(there) == ("silent", True)
    plugged[0] = False
    assert look(there) == ("no_cable", False) and look(here.Net()) == ("no_cable", False)
    plugged[0] = None  # no socket for a cable
    assert look(here.Net()) == ("no_address", True)


def test_a_router_that_answers_no_ping(monkeypatch, tmp_path):
    monkeypatch.setattr(checks, "ping", lambda _a: False)
    monkeypatch.setattr(here, "PROC", str(tmp_path))
    (tmp_path / "net").mkdir()
    head = "IP address HW type Flags HW address Mask Device\n"
    there, gone = "192.0.2.1 0x1 0x2 02:00:00:00:00:01 * enp1s0\n", "192.0.2.1 0x1 0x0 00:00:00:00:00:00 * enp1s0\n"
    (tmp_path / "net/arp").write_text(head + there)
    slept = []
    assert checks.router_answers("192.0.2.1", slept.append) and len(slept) == 9
    # it has just gone: the kernel notices after some seconds
    assert not checks.router_answers("192.0.2.1", lambda _s: (tmp_path / "net/arp").write_text(head + gone))


def test_what_going_back_does_with_people_and_passwords(monkeypatch, tmp_path):
    """`kiboto revert` is run by the version before: an older one puts that day's passwords back."""
    prefix, data = tmp_path / "opt", tmp_path / "data"
    monkeypatch.setattr(checks, "PREFIX", str(prefix))
    monkeypatch.setattr(checks, "DATA", str(data))
    for name, text in (("2.1.6-old", ""), ("2.2.0-new", "signin_carry")):
        rel = prefix / "releases" / name
        (rel / "venv/bin").mkdir(parents=True)
        (rel / "venv/bin/python").touch(0o755)
        (rel / "backend/services").mkdir(parents=True)
        (rel / "backend/services/data_snapshot.py").write_text(text)
        (rel / "backend/services/native_update.py").write_text('"back-latest"')
    (prefix / "current").symlink_to(prefix / "releases/2.2.0-new")
    monkeypatch.setattr(checks, "COMMAND", str(tmp_path / "kiboto"))
    (tmp_path / "kiboto").write_text(f"{prefix}/previous")
    f = facts()
    checks.look_at_way_back(f)
    assert f.back == "" and help_pages.way_back(f) == []  # nothing to go back to
    shot = data / "backups/pre-update/1"
    shot.mkdir(parents=True)
    (shot / "manifest.json").write_text(json.dumps({"kind": "update", "from_release": "2.1.6-old"}))
    (prefix / "previous").write_text(f"{prefix}/releases/2.1.6-old\n")
    checks.look_at_way_back(f)
    assert f.back == "all" and "passwords stay" in help_pages.way_back(f)[0]["lines"][0]  # the menu does it itself
    assert "puts back that day’s people, passwords and virtual machines." in str(
        help_pages.version_not_begun(f)
    )  # the typed line does not
    assert "5 in the menu" in help_pages.way_back(f)[0]["lines"][0] and help_pages.menu(0, f)["blocks"][4]["key"] == "5"
    (prefix / "releases/2.1.6-old/backend/services/data_snapshot.py").write_text("signin_carry")
    checks.look_at_way_back(f)
    assert f.back == "keeps" and "puts back that day’s virtual machines." in str(help_pages.version_not_begun(f))
    (prefix / "releases/2.1.6-old/backend/services/data_snapshot.py").write_text("signin_carry records_carry")
    checks.look_at_way_back(f)
    assert f.back == "keeps" and "that day" not in str(help_pages.version_not_begun(f))
    # one that does not know the command leaves it to the version in use, which keeps them too
    (prefix / "releases/2.1.6-old/backend/services/native_update.py").write_text("")
    (prefix / "releases/2.1.6-old/backend/services/data_snapshot.py").write_text("")
    checks.look_at_way_back(f)
    assert f.back == "keeps" and "passwords stay" in help_pages.way_back(f)[0]["lines"][0]


def test_only_what_the_address_needs_is_read_of_the_settings(monkeypatch, tmp_path):
    env = tmp_path / "kiboto.env"
    env.write_text('SECRET_KEY=no\nPORT="8090"\nKIBOTO_BUILTIN_HTTPS=false\nOTHER=no\n')
    assert checks.settings(str(env)) == {"PORT": "8090", "KIBOTO_BUILTIN_HTTPS": "false"}
    monkeypatch.setattr(checks, "ENV_FILE", str(env))
    monkeypatch.setattr(checks, "DATA", str(tmp_path))
    note = tmp_path / "nas_name.json"
    for said, name in (
        ({"name": "attic"}, "attic.local"),
        ({"name": "x\033[2J"}, ""),
        ({"name": "a", "numbered": "a-2"}, ""),
    ):
        note.write_text(json.dumps(said))
        f = facts()
        checks.look_at_names(f)
        assert (f.port, f.scheme, f.name) == (8090, "http", name)
    note.unlink()
    note.write_text("[" * 200_000)  # nested without end
    assert checks.noted(str(note)) == {}
    note.unlink()
    os.mkfifo(note)  # the web process's folder: nothing there may hold this program up
    assert checks.noted(str(note)) == {}


def test_the_address_is_shown_as_the_first_screen_shows_it(monkeypatch):
    for short, name, number, then in (
        (True, "kiboto.local", "192.0.2.20", "The browser then shows :8082."),
        (False, "kiboto.local:8082", "192.0.2.20:8082", ""),
    ):
        monkeypatch.setattr(here, "short_address", lambda is_=short: is_)
        f = facts()
        checks.look_at_names(f)
        f.name = "kiboto.local"
        said = help_pages.address(f)
        assert (said["name"], said["or"], said["then"]) == (name, number, then)
        assert said["scan"] == help_pages.qr.encode(f"{f.scheme}://{number}")
        assert f"Open {name} and sign in" in str(help_pages.made(f, NOW, "alex", "x", "", True))
        words = help_pages.as_text(help_pages.fine(f, NOW), NOW)
        assert then in words and short == ("browser" in words)


def test_a_fault_in_kibotos_settings_does_not_stop_it():
    """secret.key cannot be read, which stops Kiboto, its root service and `kiboto revert`: this program needs
    none of the settings."""
    said = subprocess.run(
        [sys.executable, "-c", "import sys, backend.services.help_program; print('backend.config' in sys.modules)"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert said.stdout.strip() == "False"


# --- the pages -----------------------------------------------------------------------------------
FAULTS = {
    "fine": {},
    "firewall not known": {"wall": "unknown"},
    "no router set": {"net": "no_router", "router": ""},
    "stopped": {"kiboto": "stopped", "stopped_at": NOW},
    "never ran": {"kiboto": "stopped"},
    "stops": {"kiboto": "stops", "stops": 14},
    "silent": {"kiboto": "silent"},
    "starting": {"kiboto": "starting"},
    "door": {"door": False},
    "both": {"kiboto": "stopped", "door": False},
    "unfinished": {"kiboto": "unfinished"},
    "update": {"kiboto": "stopped", "busy": "update"},
    "packages": {"kiboto": "stopped", "busy": "packages"},
    "full": {"kiboto": "stopped", "stopped_at": NOW, "disk": "full", "free": 10**8},
    "full with copies": {"disk": "full", "free": 10**8, "copies": True},
    "readonly": {"disk": "readonly"},
    "disk gives no answer": {"disk": "silent", "known": False, "kiboto": "unknown"},
    "not known": {"known": False, "kiboto": "unknown"},
    "not known, page opens": {"known": False},
    "closing": {"kiboto": "stopping"},
    "door starts": {"door_starting": True},
    "door loops": {"door": False, "door_stops": 480},
    "network not known": {"net": "unknown", "address": "", "network": "", "wall": "unknown"},
    "unreadable": {"disk": "unreadable", "kiboto": "stops", "stops": 5},
    "no cable": {"net": "no_cable", "address": "", "network": "", "wall": "unknown"},
    "no address": {"net": "no_address", "address": "", "network": "", "wall": "unknown"},
    "router": {"net": "silent"},
    "fixed": {"net": "silent", "network_set": True},
    "fixed, no address": {"net": "no_address", "address": "", "network": "", "wall": "unknown", "network_set": True},
    "firewall": {"wall": "closed", "network": "203.0.113.0/24"},
    "firewall, can be let in": {"wall": "closed", "network": "203.0.113.0/24", "may_let_in": True},
    "firewall, let in": {"network": "203.0.113.0/24", "let_in": True},
    "everything": {"kiboto": "stops", "stops": 99, "door": False, "disk": "full", "net": "silent", "wall": "closed"},
}
FAULTS["everything"]["copies"] = True


LONG_LINE = "sh /opt/kiboto/current/packaging/kiboto-cli.sh revert"


def every_page():
    f, waited = facts(back="keeps"), facts(back="keeps", door=False, kiboto="silent")
    out = {name: help_pages.found(facts(**what), NOW) for name, what in FAULTS.items()}
    out["without a number"] = help_pages.fine(facts(short=True), NOW)
    for name, what in FAULTS.items():
        out[f"{name}, failed"] = help_pages.failed(facts(back="all", **what), NOW, 240)
    for name, started, finishing in (("door", (True, False), False), ("two", (True, True), False)):
        out[f"started {name}, failed"] = help_pages.failed(waited, NOW, 240, started, finishing)
        out[f"started {name}, stopped"] = help_pages.failed(waited, NOW, 20, started, finishing)
    out["finishing, failed"] = help_pages.failed(facts(kiboto="unfinished"), NOW, 600, (True, False), True)
    out |= {"menu": help_pages.menu(), "looking": help_pages.looking([]), "worked": help_pages.worked(f, NOW)}
    out |= {"looked": help_pages.looking(help_pages.rows(f)[:3]), "waiting": help_pages.restarting(f, 40)}
    out |= {"ask": help_pages.ask_restart(), "there": help_pages.restart_there(), "going": help_pages.going()}
    out |= {"door waits": help_pages.restarting(facts(door=False), 5)}
    out |= {"closes": help_pages.restarting(facts(kiboto="stopping"), 140, "silent")}
    out |= {
        "stays": help_pages.going(False),
        "hangs": help_pages.going(False, late=True),
        "not now": help_pages.not_now(facts(busy="packages")),
    }
    return out | network_pages(f) | wall_pages() | room_pages()


def room_pages():
    f, gone = facts(disk="full", free=10**8), {"id": "packages", "count": 9, "bytes": 11 * 10**8}
    logs = {"id": "logs", "count": 2, "bytes": 3 * 10**8}
    said = {"items": [gone, logs], "bytes": 14 * 10**8}
    out = {"room, at work": help_pages.making_room(12), "room, made": help_pages.room_made(facts(), NOW, said)}
    out |= {"room, elsewhere": help_pages.room_made(facts(), NOW, {"waits": "kiboto"})}
    out |= {"room, still full": help_pages.still_full(f, NOW, said), "room, none": help_pages.still_full(f, NOW, {})}
    held = help_pages.still_full(facts(disk="full", free=10**8, copies=True), NOW, {**said, "bytes": 0})
    out |= {f"room, {w}": help_pages.no_room_made(f, NOW, w) for w in ("", "copy", "promote", "offline")}
    return out | {"room, held": held, "room, not now": help_pages.not_now(facts(busy="update"), "room")}


def wall_pages():
    f = facts(address="203.0.113.255", network="203.0.113.0/24", let_in=True)
    out = {"wall, let in": help_pages.page_let_in(f, NOW), "wall, closed": help_pages.page_closed(f, NOW)}
    out |= {f"wall, {w}": help_pages.not_now(facts(busy="update"), w) for w in ("let_in", "close")}
    out |= {"wall, not closed": help_pages.wall_not_changed(f, NOW)}
    return out | {"wall, not changed": help_pages.wall_not_changed(facts(wall="closed"), NOW)}


GONE = {"address": "198.51.100.8", "addresses": 1, "bonds": 2, "vlans": 2, "bridges": 1, "routes": 3, "dns": 1}


def network_pages(f):
    out = {f"net {why}": help_pages.no_network(why, "192.0.2.20") for why in ("automatic", "other", "no_cable")}
    out |= {f"net {why}": help_pages.no_network(why) for why in ("trial", "unknown")}
    out |= {
        "net ask": help_pages.ask_network({**GONE, "sizes": 1, "v6": 1}),
        "net works": help_pages.network_at_work(9),
    }
    out |= {"net leased": help_pages.network_at_work(9, "192.0.2.20"), "net done": help_pages.network_done(f, NOW)}
    out |= {f"net undone {b}": help_pages.network_undone(f, NOW, b) for b in (True, False)}
    out |= {"field": help_pages.password("Put it back", 0, "Latin American", wrong=1)}
    out |= {"field, long": help_pages.password("Put it back", 900, "German")}
    out |= {"field, shown": help_pages.password("Put it back", 40, "", "W" * 40)}
    out |= {"field, checked": help_pages.password("Put it back", 9, "German", busy=True)}
    return out | {"field, waits": help_pages.wait_for_password(899)} | forgot_pages(f)


def forgot_pages(f):
    long, eight = "maximiliane.von-der-hohenweide", [f"administrator-{n}" for n in "abcdefgh"]
    out = {"forgot": help_pages.begin_forgot(), "forgot, late": help_pages.too_late()}
    out |= {"forgot, waits": help_pages.wait_for_password(20, code=True)}
    out |= {"forgot, busy": help_pages.not_now(facts(busy="packages"), "forgot")}
    out |= {f"code {wrong}": help_pages.code("123456", wrong) for wrong in (None, 1, 4)}
    out |= {"code, long": help_pages.code("W" * 40), "code, checked": help_pages.code("1", busy=True)}
    out |= {"who": help_pages.who(["alex", long]), "who, many": help_pages.who(eight, 7, more=True)}
    out |= {f"sure {s}": help_pages.ask_forgot(long, s) for s in (True, False)}
    out |= {"lost": help_pages.lost(long), "making": help_pages.making(long)}
    given = "Kb-WMWMWMWMWMWMWMWM-7a"
    for second in ("", "kept", "gone"):
        out |= {f"made {second} {w}": help_pages.made(f, NOW, long, given, second, w) for w in (True, False)}
    return out | {f"not made, {why}": help_pages.not_made(why) for why in help_pages._NOT_MADE} | version_pages()


def version_pages():
    out = {"version, none": help_pages.no_version(), "version, cut": help_pages.version_cut_off()}
    out |= {
        "version, not begun": help_pages.version_not_begun(facts(back="all")),
        "version, not begun, an old command": help_pages.version_not_begun(facts(back="all", typed=LONG_LINE)),
        "version, not begun, no command": help_pages.version_not_begun(facts(back="all", typed="")),
        "version, not begun, folders": help_pages.version_not_begun(
            facts(back="all", typed=LONG_LINE, machines=True, unlisted=True)
        ),
        "version, no answer": help_pages.version_no_answer(facts(version="2.2.0", before_version="2.1.6")),
        "version, no answer, no command": help_pages.version_no_answer(
            facts(version="2.2.0", before_version="2.1.6", typed="")
        ),
        "version, no answer, no menu there": help_pages.version_no_answer(
            facts(
                version="2.10.16",
                before_version="2.10.14 (7a8b9c0)",
                back="all",
                typed=LONG_LINE,
                machines=True,
                unlisted=True,
                before_helps=False,
            )
        ),
        "version, none known": help_pages.another_version(facts(before_version="2.1.6"), NOW, "", False),
        "version, no answer, an old command": help_pages.version_no_answer(
            facts(version="2.10.16", before_version="2.10.14", back="all", typed=LONG_LINE)
        ),
        "version, no answer, two builds": help_pages.version_no_answer(
            facts(version="2.2.0", before_version="2.2.0 (0a1b2c3)")
        ),
        "version, chip waits": help_pages.version_locked(True),
        "version, another chip": help_pages.version_locked(False),
    }
    for disk in ("full", "readonly", "unreadable", "silent"):
        out |= {f"version, disk {disk}": help_pages.version_no_disk(facts(disk=disk))}
    out |= {f"version, {b}": help_pages.not_now(facts(busy=b), "version") for b in ("update", "packages")}
    long = {"before_version": "2.10.16 (0a1b2c3)", "before_day": "28 September 2026", "version": "2.10.16"}
    for name, more in (("", {"before_version": "2.1.6", "before_day": "14 December"}), (", long", long)):
        for back, helps in (("keeps", True), ("all", False)):
            f = facts(**{"back": back, "before_helps": helps, **more})
            out |= {f"menu 5{name}": help_pages.menu(4, f), f"version, ask {back}{name}": help_pages.ask_version(f)}
            worst = facts(**{**vars(f), "old": True, "sealed": True})
            out |= {f"version, ask {back}{name}, old and encrypted": help_pages.ask_version(worst)}
            out |= {f"version, done {back}{name}": help_pages.gone_back(f, NOW, back == "all")}
        for there, secs, late in ((False, 0, False), (True, 40, False), (True, 899, True), (False, 0, True)):
            out |= {f"version, works {there} {late}{name}": help_pages.going_back(f, there, secs, late)}
        out |= {
            f"version, not{name}": help_pages.not_gone_back(f, NOW),
            f"version, half{name}": help_pages.half_back(f, NOW),
            f"version, another{name}": help_pages.another_version(f, NOW, "2.10.14 (7a8b9c0)", True),
            f"version, another without this menu{name}": help_pages.another_version(
                f, NOW, "2.10.14 (7a8b9c0)", False, LONG_LINE
            ),
        }
    return out


PAGES = every_page()


@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
def test_every_page_fits_every_screen(size, monkeypatch):
    """Nothing runs over the keys, and no word is cut short."""
    cut, low, drawn = [], [], []
    fit, card = draw.Page.fit, draw._BLOCKS["card"]

    def noted_fit(page, text, *args, **more):
        got = fit(page, text, *args, **more)
        cut.extend([text] if got != text else [])
        return got

    def noted_card(*args):
        low.append(card(*args) - 14)
        return low[-1] + 14

    row = draw._BLOCKS["row"]

    def noted_row(p, x, y, w, b):
        drawn.append(b["words"])
        cut.extend([b["words"]] if b["words"] and len(p.wrap(b["words"], w - 98, 16)) > 2 else [])
        return row(p, x, y, w, b)

    monkeypatch.setattr(draw.Page, "fit", noted_fit)
    monkeypatch.setitem(draw._BLOCKS, "row", noted_row)
    monkeypatch.setitem(draw._BLOCKS, "card", noted_card)
    for name, st in PAGES.items():
        low.clear()
        cut.clear()
        drawn.clear()
        im = draw.help_page({**st, "bays": [["8 TB", "drive"], ["Kiboto", "sys"]]}, *size)
        room = draw.Page(*size).h - (98 if "button" in st["foot"] else 78)
        assert im.size == size and not cut, (name, cut)
        assert not low or low[-1] <= room, (name, low[-1], room)
        if name.startswith("version, ask"):  # what is lost is never dropped where the page is short
            assert [w for w in drawn if w] == [b["words"] for b in st["blocks"] if b.get("kind") == "warn"], name


@pytest.mark.parametrize("name", list(PAGES))
def test_every_page_as_text(name):
    lines = help_pages.as_text(PAGES[name], NOW).splitlines()
    assert max(map(len, lines)) <= 80 and len(lines) <= 25
    assert "".join(lines).isascii()
    assert PAGES[name]["head"].replace("’", "'") in "\n".join(lines)


def test_the_first_thing_that_stands_in_the_way_is_dealt_with():
    does = {name: (st.get("enter"), st["foot"].get("button")) for name, st in PAGES.items() if name in FAULTS}
    assert does["stopped"] == does["both"] == ("restart", ["Enter", "Restart Kiboto"])
    assert does["door"] == ("restart", ["Enter", "Start it"])
    assert does["unfinished"] == ("restart", ["Enter", "Finish it"])
    assert does["update"] == does["packages"] == ("look", ["Enter", "Look again"])  # nothing is restarted
    assert does["full"] == ("room", ["Enter", "Make room"])
    assert does["readonly"] == ("", ["R", "Restart the machine"])
    assert does["fine"] == does["no router set"] == ("", None)


def test_nothing_is_said_that_was_not_found():
    said = json.dumps(PAGES, ensure_ascii=False)
    assert "gives out 192" not in said  # nobody here knows which addresses the router gives out
    assert PAGES["door"]["head"] == help_pages.WRONG != PAGES["router"]["head"]  # the page opens
    assert PAGES["fine"]["title"] == "All four checks are fine."
    assert PAGES["firewall not known"]["title"] == "Three checks are fine."
    assert PAGES["no cable"]["sub"] == ""  # the firewall was not checked: not "the others are fine"
    assert PAGES["router"]["sub"] == PAGES["full"]["sub"] == "The other checks are fine."
    assert not [b for b in PAGES["firewall"]["blocks"] if b.get("typed")]  # words only
    for later in ("version", "firewall", "support"):  # what this does not do yet is not offered
        assert later not in json.dumps([PAGES["menu"], PAGES["ask"]])


# --- the keys ------------------------------------------------------------------------------------
class Rig:
    def __init__(self):
        self.now, self.facts, self.busy, self.opens = 1000.0, facts(), "", False
        self.shown, self.went, self.did, self.typed = [], [], [], b""
        self.menu = main.Help(
            look=self.look,
            show=self.shown.append,
            go=self.went.append,
            pressed=lambda: self.typed,
            again=self.again,
            busy=lambda: self.busy,
            opens=lambda _port: self.opens,
            names=lambda _f: None,
            before=lambda _f: None,
            room=lambda _f: None,
            start=lambda f: self.did.append(f"start {f.kiboto}"),
            reboot=lambda: self.did.append("reboot") or True,
            first_screen=lambda: True,
            clock=lambda: self.now,
            now=lambda: NOW,
        )

    def again(self, f):
        vars(f).update(vars(self.facts), busy=self.busy)
        f.kiboto = "answers" if self.opens else self.facts.kiboto

    def look(self, f, step):
        for _ in range(4):
            if not step():
                return False
        vars(f).update(vars(self.facts))
        return True

    def press(self, *typed, after=1.0):
        for key in typed:
            self.now += after
            self.menu.key(key)
        return self.shown[-1]["head"]

    def pass_(self, seconds):
        self.now += seconds
        self.menu.tick()
        return self.shown[-1]["head"]


@pytest.fixture
def rig():
    return Rig()


def test_nothing_is_restarted_without_being_asked(rig):
    rig.facts = facts(kiboto="stopped")
    assert rig.press(b"1") == help_pages.WHY and rig.did == []
    assert rig.press(b"r", b"x", b"3", main.UP) == help_pages.WHY and rig.did == []
    assert rig.press(main.ESC) == "Help and repair" and rig.went == []
    rig.press(main.ESC)
    assert rig.menu.ended and rig.went == [main.FIRST] and rig.did == []


def test_kiboto_is_started_again_and_answers(rig):
    rig.facts = facts(kiboto="stopped")
    assert rig.press(b"1", b"\n") == "Restarting Kiboto" and rig.did == ["start stopped"]
    assert rig.press(b"\n", b"r", main.ESC) == "Restarting Kiboto" and len(rig.did) == 1  # it is at it
    assert rig.pass_(5) == "Restarting Kiboto"
    rig.facts, rig.opens = facts(), True
    assert rig.pass_(5) == "Kiboto answers again"
    assert not rig.menu.ended and rig.menu.idle == main.RESULT_SECS


def test_another_program_does_not_end_the_wait(rig, monkeypatch, systemd, port):
    """Five seconds after Restart Kiboto it is "active", and the other program answers on its port."""
    rig.facts = facts(kiboto="stopped")
    rig.press(b"1", b"\n")
    number = port(b"HTTP/1.1 200 OK\r\n\r\nanother app")
    monkeypatch.setattr(checks, "answers", lambda _n: checks.page_opens(number))
    systemd.web = {"ActiveState": "active", "NRestarts": "0", **started(5)}
    rig.menu.again = lambda f: checks.look_at_kiboto(f, systemd.run)
    assert rig.pass_(6) == "Restarting Kiboto"
    systemd.web = {**LOOPS[2], **started(2)}  # and after a few of its starts
    rig.facts = systemd.look()
    assert rig.pass_(6) == "Kiboto still does not answer"


def test_without_a_word_on_updates_the_page_says_what_can_be_done(rig):
    rig.facts, rig.busy = facts(kiboto="stopped"), None
    assert rig.press(b"1") == help_pages.WHY and rig.press(b"\n") == help_pages.WHY and rig.did == []
    page = rig.shown[-1]
    assert page["blocks"][-1]["head"] == "What you can do" and page["blocks"][0]["name"] == "Kiboto is not running"
    assert page["foot"]["button"] == ["Enter", "Look again"] and page["enter"] == "look"
    assert rig.press(b"r") == "Restart the machine?"
    rig.facts, rig.busy = facts(), None  # with everything well, or only the network at fault, nothing changes
    assert help_pages.in_order(facts(busy_known=False))
    assert "cable" in help_pages.found(facts(busy_known=False, net="no_cable"), NOW)["blocks"][-1]["lines"][0]


def test_only_the_system_service_is_started_again(rig):
    rig.facts, rig.opens = facts(door=False), True
    assert rig.press(b"1", b"\n") == "Starting the system service" and rig.did == ["start answers"]
    rig.facts = facts()
    assert rig.pass_(5) == "Kiboto answers on this machine"  # it did all the time: not "again"


def test_it_answers_again_but_something_else_is_wrong(rig):
    rig.facts = facts(kiboto="stopped")
    rig.press(b"1", b"\n")
    rig.facts, rig.opens = facts(net="no_cable"), True
    assert rig.pass_(5) == help_pages.WHY  # not "open it on your phone"


@pytest.mark.parametrize(("secs", "stops"), [(240, 0), (15, 3)])
def test_it_did_not_work(rig, secs, stops):
    rig.facts = facts(kiboto="stopped")
    rig.press(b"1", b"\n")
    rig.facts = facts(kiboto="stops" if stops else "silent", stops=stops)
    assert rig.pass_(secs) == "Kiboto still does not answer"
    assert rig.press(b"\n") == "Kiboto still does not answer" and len(rig.did) == 1  # not again and again
    assert rig.press(b"r") == "Restart the machine?" and "reboot" not in rig.did


def test_a_root_service_that_stops_again_did_not_work(rig):
    rig.facts, rig.opens = facts(door=False, door_stops=480), True
    rig.press(b"1", b"\n")
    rig.facts = facts(door_settled=False)  # it runs, for two seconds now
    assert rig.pass_(5) == "Starting the system service"
    rig.facts = facts(door=False, door_stops=1)
    assert rig.pass_(5) == "Starting the system service"
    rig.facts = facts(door=False, door_stops=3)
    assert rig.pass_(5) == "The system service does not stay running"
    assert rig.shown[-1]["sub"] == "The system service was started again, and it stopped again."


@pytest.mark.parametrize(
    ("was", "sub", "under"),
    [
        ({"door": False}, "The system service was started again, and four", "Only the system service was started ag"),
        ({"kiboto": "unfinished"}, "The system service was started again, and ten", "it finishes or undoes the update"),
        ({"kiboto": "stopped", "door": False}, "Kiboto and its system service were started again, and", "these two"),
        ({"kiboto": "stopped"}, "Kiboto was restarted, and four minutes", "Only Kiboto was restarted. Nothing else"),
    ],
)
def test_it_says_what_was_really_started(rig, was, sub, under):
    rig.facts, rig.opens = facts(**was), "kiboto" not in was
    rig.press(b"1", b"\n")
    rig.facts = facts(**{"kiboto": "silent", "door": rig.facts.door, **was})
    rig.pass_(600 if was.get("kiboto") == "unfinished" else 240)
    page = rig.shown[-1]
    assert page["title"] == "It did not work." and sub in page["sub"] and under in page["under"]


@pytest.mark.parametrize(("one", "two"), [("1", "4"), ("&", "'")])
def test_the_menu_takes_the_keys_of_a_french_keyboard(rig, one, two):
    rig.menu.typed(two.encode())
    assert rig.shown[-1]["head"] == "Restart the machine?"
    rig.press(main.ESC)
    rig.menu.typed(one.encode())
    assert rig.shown[-1]["head"] == "Kiboto answers on this machine"


def test_the_way_back_from_the_command_line():
    """T leaves this page on its own console, the sixth; Alt+F1 leads to the first screen."""
    said = json.dumps(PAGES)
    assert "Alt+F1" not in said
    for name in ("room, still full", "room, none", "room, offline"):
        assert ["T", "Command line; Alt+F6 comes back here"] in PAGES[name]["foot"]["left"]


def test_a_kiboto_that_needs_time_to_close_gets_it(rig):
    """150 seconds to close and 120 to start: it works, and "it did not work" may not be said before."""
    rig.facts = facts(kiboto="silent")
    rig.press(b"1", b"\n")
    assert "up to seven minutes" in rig.shown[-1]["under"]
    heads = []
    for secs in range(5, 270, 5):
        rig.facts = facts(kiboto="stopping" if secs < 150 else "starting")
        heads.append(rig.pass_(5))
    assert set(heads) == {"Restarting Kiboto"}
    rig.facts, rig.opens = facts(), True
    assert rig.pass_(5) == "Kiboto answers again"


def test_the_wait_ends_whatever_systemd_says(rig):
    rig.facts = facts(kiboto="stopped")
    rig.press(b"1", b"\n")
    rig.facts = facts(kiboto="starting")
    assert rig.pass_(main.LAST_SECS - 10) == "Restarting Kiboto"
    assert rig.pass_(10) == "Kiboto still does not answer"


def test_an_update_that_did_not_finish_gets_its_time(rig):
    rig.facts = facts(kiboto="unfinished")
    assert rig.press(b"1", b"\n") == "Finishing the update"
    rig.facts, rig.busy, rig.opens = facts(), "update", True
    assert rig.pass_(300) == "Finishing the update"  # the page is there, but it is still being judged
    rig.busy = ""
    assert rig.pass_(5) == "Kiboto answers again"


@pytest.mark.parametrize("busy", ["update", "packages"])
def test_nothing_restarts_while_software_is_changed(rig, busy):
    rig.facts = facts(kiboto="stopped")
    rig.press(b"1")
    rig.busy = busy  # it began after the checks
    assert rig.press(b"\n") == "Not now"
    assert rig.press(main.ESC, b"4") == "Not now"
    rig.busy = ""
    assert rig.press(main.ESC, b"4") == "Restart the machine?"
    rig.busy = busy
    assert rig.press(b"r") == "Not now" and rig.did == []


def test_the_machine_restarts_with_r_alone(rig):
    assert rig.press(main.UP, b"\n") == "Restart the machine?"
    assert rig.press(b"\n", b" ", b"y") == "Restart the machine?" and rig.did == []
    assert rig.press(b"r") == "Restarting the machine" and rig.did == ["reboot"]
    assert rig.press(b"r") == "Restarting the machine" and rig.did == ["reboot"]


def test_a_held_key_does_not_confirm(rig):
    rig.facts = facts(disk="readonly")
    assert rig.press(b"1", b"r") == "Restart the machine?"
    for _ in range(50):
        rig.press(b"r", after=0.03)
    assert rig.did == [] and rig.press(b"r") == "Restarting the machine"


def test_enter_pressed_twice_does_not_restart_kiboto_unread(rig):
    rig.facts = facts(kiboto="silent")
    rig.now += 1
    rig.menu.typed(b"\r\r")  # both in one read
    assert rig.shown[-1]["head"] == help_pages.WHY and rig.did == []
    for _ in range(40):  # and held down
        rig.press(b"\r", after=0.03)
    assert rig.did == []
    assert rig.press(b"\r") == "Restarting Kiboto"


def test_a_key_pressed_while_a_page_is_drawn_is_no_answer_to_it(rig):
    rig.facts, rig.typed = facts(kiboto="silent"), b"\r"  # typed while it looked and drew
    assert rig.press(b"1") == help_pages.WHY
    rig.typed = b""
    assert rig.press(b"\r", after=0.1) == help_pages.WHY and rig.did == []  # the same press, held
    assert rig.press(b"\r") == "Restarting Kiboto"


def test_the_rest_of_what_was_read_at_once_is_not_for_the_new_page(rig):
    rig.menu.typed(b"4r")
    assert rig.shown[-1]["head"] == "Restart the machine?" and rig.did == []
    rig.now += 1
    rig.menu.typed(b"r")
    assert rig.did == ["reboot"]


def test_what_waits_after_a_slow_drawing_is_dropped(rig):
    """On a slow screen a page takes so long that a key typed meanwhile no longer looks like one held down."""
    waiting = []

    def draw(page):
        rig.shown.append(page)
        rig.now += 2
        waiting.append(b"r")

    def pressed():
        typed = b"".join(waiting)
        waiting.clear()
        return typed

    rig.menu.draw, rig.menu.pressed = draw, pressed
    rig.menu.typed(b"4")
    rig.now += 2
    rig.menu.typed(pressed())  # what the program reads next
    assert rig.shown[-1]["head"] == "Restart the machine?" and rig.did == []


def test_an_old_page_is_not_acted_on_unseen(rig):
    rig.facts = facts(door=False)
    rig.press(b"1")
    rig.facts = facts()  # the root service came back while the page stood there
    assert rig.press(b"\r", after=500) == "Kiboto answers on this machine" and rig.did == []
    rig.press(main.ESC)
    rig.facts = facts(kiboto="stopped")
    rig.press(b"1")
    assert rig.press(b"\r", after=500) == "Restarting Kiboto" and rig.did == ["start stopped"]  # still so


def test_restarting_is_said_before_it_is_asked_for(rig):
    seen = []
    rig.menu.reboot = lambda: seen.append(rig.shown[-1]["head"]) or False
    assert rig.press(b"4", b"r") != "Restarting the machine" and seen == ["Restarting the machine"]
    assert rig.press(main.ESC) == "Help and repair"


def test_kiboto_is_left_alone_when_nobody_says_whether_software_is_changed(rig):
    rig.facts, rig.busy = facts(kiboto="stopped"), None
    assert rig.press(b"1", b"\r") == help_pages.WHY and rig.did == []  # it looked again
    assert rig.press(main.ESC, b"4", b"r") == "Restarting the machine" and rig.did == ["reboot"]


def test_a_held_key_does_not_hold_up_the_wait(rig):
    rig.facts = facts(kiboto="stopped")
    rig.press(b"1", b"\n")
    rig.facts, rig.opens = facts(), True
    for _ in range(200):
        rig.press(b"x", after=0.03)
        rig.menu.tick()
    assert rig.shown[-1]["head"] == "Kiboto answers again"


def test_a_restart_that_hangs_gives_the_keys_back(rig):
    rig.press(b"4", b"r")
    assert rig.pass_(main.GOING_SECS - 5) == "Restarting the machine"
    assert rig.pass_(10) == "The restart did not begin" and "power button" in json.dumps(rig.shown[-1])
    assert rig.press(main.ESC) == "Help and repair" and rig.did == ["reboot"]


def test_what_a_restart_of_kiboto_cuts_short_is_said():
    for name in ("stopped", "stops", "silent", "both"):
        assert "A copy, backup or restore running now is cut short." in PAGES[name]["blocks"][-1]["lines"][0], name


def test_while_kiboto_answers_the_first_screen_restarts(rig):
    rig.opens = True
    assert rig.press(b"4") == "Restart the machine" and rig.press(b"r") == "Restart the machine" and rig.did == []
    rig.press(main.ESC)
    assert rig.went == [main.FIRST]
    rig = Rig()
    rig.opens, rig.menu.first_screen = True, lambda: False  # no such screen: it cannot send anyone there
    assert rig.press(b"4") == "Restart the machine?"


def test_it_closes_by_itself(rig):
    assert rig.menu.wait() == main.IDLE_SECS == 180
    rig.pass_(179)
    assert not rig.menu.ended
    rig.press(b"1")
    assert rig.menu.wait() == main.RESULT_SECS == 600
    rig.pass_(599)
    assert not rig.menu.ended
    rig.pass_(2)
    assert rig.menu.ended


def test_back_while_it_looks_and_the_command_line(rig):
    rig.typed = main.ESC
    assert rig.press(b"1") == "Help and repair"
    rig.press(b"t")
    assert rig.went == [main.LOGIN] and not rig.menu.ended


@pytest.mark.parametrize(
    ("typed", "keys"),
    [
        (b"\033", [b"\033"]),
        (b"\033[A\033[A", [b"\033[A"] * 2),
        (b"\033\033", [b"\033"] * 2),
        (b"\033[[Ax", [b"\033[[A", b"x"]),
        (b"R1", [b"r", b"1"]),
    ],
)
def test_keys_as_they_arrive(typed, keys):
    assert main.keys(typed) == keys


@pytest.mark.single_thread
def test_a_picture_that_hangs_becomes_text(monkeypatch, capfdbinary):
    monkeypatch.setattr(main.screen_program, "in_front", lambda: main.CONSOLE)
    monkeypatch.setattr(here, "screen_there", lambda: True)
    monkeypatch.setattr(main.os.path, "exists", lambda _p: True)
    monkeypatch.setattr(main.screen_program, "picture", lambda _st, _console: time.sleep(60))
    monkeypatch.setattr(main, "DRAW_SECS", 0.2)
    begun = time.monotonic()
    main.Paper([]).show(help_pages.menu())
    said = capfdbinary.readouterr()
    assert time.monotonic() - begun < 20 and b"The page does not open\r\n" in said.out
    assert said.err == b"the picture was not drawn: no answer in time\n"


@pytest.mark.single_thread
def test_a_picture_is_drawn_aside(monkeypatch, capfd):
    monkeypatch.setattr(main.screen_program, "picture", lambda _st, console: None if console == main.CONSOLE else 1 / 0)
    assert main.painted({}, main.CONSOLE) and capfd.readouterr() == ("", "")
    assert not main.painted({}, "tty2")
    assert capfd.readouterr() == ("", "the picture was not drawn: ZeroDivisionError: division by zero\n")


def test_the_pictures_are_read_while_the_disk_answers(monkeypatch):
    """All a page may need, of the folders draw.py takes it from."""
    read, real = [], open
    monkeypatch.setattr(
        main, "open", lambda path, *a: read.append(os.path.basename(path)) or real(path, *a), raising=False
    )
    main.ready_pictures()
    assert {"i-check.png", "i-warn.png", "m-unsure-a.png", "AtkinsonHyperlegibleNext.ttf"} <= set(read)


def test_text_where_no_picture_can_be_drawn(monkeypatch, capfdbinary):
    monkeypatch.setattr(main.screen_program, "in_front", lambda: main.CONSOLE)
    monkeypatch.setattr(here, "screen_there", lambda: True)
    monkeypatch.setattr(main.os.path, "exists", lambda _p: True)
    tried = []
    paper = main.Paper([], lambda st, console: tried.append(console) is not None)
    paper.show(help_pages.menu())
    paper.show(help_pages.menu())
    assert tried == [main.CONSOLE]  # not tried again and again
    assert capfdbinary.readouterr().out.count(b"The page does not open\r\n") == 2
    monkeypatch.setattr(main.screen_program, "in_front", lambda: "tty2")
    paper.show(help_pages.menu())
    assert b"The page does not open" in capfdbinary.readouterr().out  # it takes the place of the one before it
    monkeypatch.setattr(main, "painted", lambda *_a: tried.append("a picture"))
    main.Paper([]).show(help_pages.menu())
    assert len(tried) == 1 and capfdbinary.readouterr().out == b""  # a picture would be over another console


# --- the unit and the start script ---------------------------------------------------------------
def test_only_a_key_at_the_machine_opens_it():
    u = unit(screen_unit.HELP)
    with open(os.path.join(PACKAGING, screen_unit.HELP), encoding="utf-8") as f:
        assert "[Install]" not in f.read()
    assert u["TTYPath"] == [f"/dev/{main.CONSOLE}"] == ["/dev/tty6"] and u["StandardInput"] == ["tty"]
    assert u["SocketBindDeny"] == ["any"] and u["RestrictAddressFamilies"] == ["AF_UNIX AF_INET AF_NETLINK"]
    with open(f"{ROOT}/backend/services/host_door.py", encoding="utf-8") as f:
        assert "help_" not in f.read()  # no operation of the root service leads there
    for name in ("help_checks", "help_guard", "help_program"):
        with open(f"{ROOT}/backend/services/{name}.py", encoding="utf-8") as f:
            text = f.read()
        assert ".listen(" not in text and ".bind(" not in text and "import door" not in text


def test_its_rights():
    u = unit(screen_unit.HELP)
    assert u["CapabilityBoundingSet"] == ["CAP_DAC_READ_SEARCH CAP_NET_ADMIN"] and u["AmbientCapabilities"] == [""]
    assert u["NoNewPrivileges"] == ["yes"] and u["ProtectSystem"] == ["strict"]
    writes = "-/etc/systemd/network -/var/lib/kiboto-door -/var/lib/kiboto/door-audit.log"
    assert u["ReadWritePaths"] == [writes] and u["RuntimeDirectory"] == ["kiboto-help"]
    assert {f"-{os.path.dirname(automatic.KEPT)}", f"-{automatic.DIR}", f"-{guard.AUDIT}"} == set(writes.split())
    assert u["DevicePolicy"] == ["closed"] and u["DeviceAllow"] == ["/dev/fb0 rw", "/dev/tty6 rw"]
    assert u["TemporaryFileSystem"] == ["/etc/kiboto:ro"]
    assert u["BindReadOnlyPaths"] == [f"-/etc/kiboto/kiboto.env -{guard.VERIFIERS} -/etc/kiboto/managed"]
    assert guard.VERIFIERS == admin_verifiers.PATH and u["Environment"] == [
        "PYTHONDONTWRITEBYTECODE=1",
        f"DATA_DIR={os.path.dirname(guard.AUDIT)}",
    ]
    closed = " ".join(u["InaccessiblePaths"]).split()
    assert {
        "-/etc/gshadow",
        "-/var/lib/kiboto/secret.key",
        "-/var/lib/kiboto/secret.key.previous",
        "-/run/kiboto-door",
        "-/mnt",
    } <= set(closed)
    assert u["StartLimitIntervalSec"] == ["0"] and u["ExecStart"] == [f"/bin/sh {screen_unit.HELP_DIR}/help.sh"]


@pytest.fixture
def script(tmp_path):
    """packaging/kiboto-help.sh on a machine in a folder, with a real terminal in front."""
    tools, opt = tmp_path / "bin", tmp_path / "opt/kiboto"
    tools.mkdir()
    (opt / "releases").mkdir(parents=True)
    with open(os.path.join(PACKAGING, "kiboto-help.sh"), encoding="utf-8") as f:
        text = (
            f.read()
            .replace("P=/opt/kiboto\n", f"P={opt}\nC={tmp_path}/kiboto\n", 1)
            .replace("\nC=/usr/local/sbin/kiboto", "")
            .replace("/sys/class/tty/tty0/active", f"{tmp_path}/front")
        )
    (tmp_path / "help.sh").write_text(text)
    (tmp_path / "front").write_text("tty6\n")
    (tmp_path / "kiboto").write_text("prev=$(cat /opt/kiboto/previous)")
    for name in ("systemd-run", "busctl"):
        (tools / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {tmp_path}/did\n')
        (tools / name).chmod(0o755)

    def release(name, code, has=True):
        rel = opt / "releases" / name
        (rel / "venv/bin").mkdir(parents=True)
        (rel / "backend/services").mkdir(parents=True)
        if has:
            (rel / screen_unit.HELP_PROGRAM).touch()
        (rel / "venv/bin/python").write_text(f"#!/bin/sh\necho started {name} in $PWD\nexit {code}\n")
        (rel / "venv/bin/python").chmod(0o755)
        return rel

    def run(*words, **env):
        mine, theirs = pty.openpty()
        os.write(mine, b"\n")
        done = subprocess.run(
            ["sh", str(tmp_path / "help.sh"), *words],
            stdin=theirs,
            env={"PATH": f"{tools}:{os.environ['PATH']}", **env},
            capture_output=True,
            text=True,
            timeout=20,
        )
        os.close(mine)
        os.close(theirs)
        did = tmp_path / "did"
        return done.returncode, done.stdout + (did.read_text() if did.exists() else "")

    run.release, run.opt, run.command = release, opt, tmp_path / "kiboto"
    return run


def test_the_version_in_use_then_the_one_before_then_words(script):
    now, before = script.release("2.2.0-b", 0), script.release("2.1.9-a", 0)
    (script.opt / "current").symlink_to(now)
    (script.opt / "previous").write_text(f"{before}\n")
    code, said = script()
    assert code == 0 and "started 2.2.0-b" in said and "2.1.9-a" not in said
    (now / "venv/bin/python").write_text("#!/bin/sh\nexit 1\n")
    code, said = script()
    assert code == 0 and "started 2.1.9-a" in said and "cannot start" not in said
    (before / "venv/bin/python").unlink()
    code, said = script()
    assert code == 0 and "Ctrl+Alt+Del" in said and "kiboto revert" in said and "sign in as root" in said
    words = "With some versions people, passwords, virtual machines and the list of encrypted folders do too."
    assert words in " ".join(said.split())
    (script.opt / "previous").unlink()
    assert "kiboto revert" not in script()[1]
    assert said.isascii() and max(map(len, said.splitlines())) <= 80


def test_the_last_words_give_a_line_that_works_there(script):
    """The installed command is as old as the machine's first version: missing, or not one that goes back."""
    now = script.release("2.2.0-b", 1)
    (script.opt / "current").symlink_to(now)
    (script.opt / "previous").write_text(f"{script.opt}/releases/2.1.9-a\n")
    long = f"sh {script.opt}/current/packaging/kiboto-cli.sh revert"
    assert "         kiboto revert\n" in script()[1]
    (now / "packaging").mkdir()
    (now / "packaging/kiboto-cli.sh").write_text("revert records_carry")
    assert f"         {long}\n" in script()[1]
    (now / "packaging/kiboto-cli.sh").write_text("revert")
    for old in ("back-latest", None):
        script.command.write_text(old) if old else script.command.unlink()
        said = script()[1]
        assert f"         {long}\n" in said and "\n         kiboto revert" not in said
    (now / "packaging/kiboto-cli.sh").write_text("reset-admin")
    said = script()[1]
    assert "revert" not in said and "Go back" not in said and "Ctrl+Alt+Del" in said


def test_a_version_without_it_gives_the_login_prompt_back(script):
    (script.opt / "current").symlink_to(script.release("2.1.6-old", 0, has=False))
    (script.opt / "previous").write_text(f"{script.release('2.2.0-b', 0)}\n")
    assert script() == (3, "")
    code, said = script("after", EXIT_STATUS="3")
    assert code == 0 and "rm -f /etc/systemd/system/autovt@tty6.service /usr/lib/kiboto/help.sh" in said
    assert "systemctl start getty@tty6.service" in said and "busctl" not in said


def test_never_an_empty_console(script, tmp_path):
    assert script("after", EXIT_STATUS="KILL")[1].endswith("SwitchTo u 1\n")
    (tmp_path / "did").unlink()
    (tmp_path / "front").write_text("tty2\n")
    assert script("after") == (0, "")  # someone is at the login prompt meanwhile: let be


def test_going_back_to_a_version_without_it_takes_it_away(monkeypatch, tmp_path):
    from backend.services import native_update

    units, lib, old = tmp_path / "units", tmp_path / "lib", tmp_path / "old"
    for folder in (units, lib, old):
        folder.mkdir()
    monkeypatch.setattr(screen_unit, "UNIT_DIR", str(units))
    monkeypatch.setattr(screen_unit, "HELP_DIR", str(lib))
    monkeypatch.setattr(native_update, "UNIT_DIR", str(units))
    did = []

    def run(cmd, timeout=0):
        did.append(" ".join(cmd))
        return 0, ""

    native_update._door_follows(str(old), run)
    assert not [x for x in did if "autovt" in x]  # it was not there
    (units / screen_unit.HELP).touch()
    (lib / "help.sh").touch()
    native_update._door_follows(ROOT, run)
    assert (units / screen_unit.HELP).exists()
    (units / screen_unit.HELP).unlink()
    (units / screen_unit.HELP).symlink_to(os.devnull)  # turned off by the machine's administrator
    native_update._door_follows(str(old), run)
    assert (units / screen_unit.HELP).is_symlink()
    (units / screen_unit.HELP).unlink()
    (units / screen_unit.HELP).touch()
    (lib / "help.sh").touch()
    native_update._door_follows(str(old), run)
    assert not (units / screen_unit.HELP).exists() and os.listdir(lib) == []
    assert did[-2:] == ["systemctl stop autovt@tty6.service", "systemctl daemon-reload"]


def test_the_uninstall_takes_it_away():
    with open(os.path.join(PACKAGING, "install.sh"), encoding="utf-8") as f:
        body = f.read().split("\nuninstall() {", 1)[1].split("\n}\n", 1)[0]
    assert "rm -f /etc/systemd/system/autovt@tty6.service /usr/lib/kiboto/help.sh" in body
