"""Two Kibotos in one home: which of them answers to kiboto.local. Each runs the whole responder on a
network of its own that only this test has (every packet reaches every box, the sender included)."""

import queue
import socket
import struct
import threading
import time

import pytest

from backend.services import mdns_responder as m

LOW, HIGH = "192.0.2.10", "192.0.2.20"


class Gone(Exception):
    pass


class Sock:
    def __init__(self, lan, ip):
        self.lan, self.ip, self.box, self.timeout, self.off = lan, ip, queue.Queue(), None, False

    def settimeout(self, value):
        self.timeout = value

    def sendto(self, data, addr):
        if self.off:
            raise Gone
        self.lan.carry(self, data, addr)

    def recvfrom(self, size):
        end = time.monotonic() + (self.timeout or 3600)
        while time.monotonic() < end:
            if self.off:
                raise Gone
            try:
                return self.box.get(timeout=min(0.02, max(0.001, end - time.monotonic())))
            except queue.Empty:
                continue
        raise TimeoutError


class Lan:
    def __init__(self):
        self.socks, self.cut = {}, set()

    def carry(self, sender, data, addr):
        for s in list(self.socks.values()):
            if (s.ip in self.cut) == (sender.ip in self.cut) and addr[0] in (m.GROUP, s.ip):
                s.box.put((data, (sender.ip, m.PORT)))

    def open(self, ip):
        self.socks[ip] = Sock(self, ip)
        return self.socks[ip]

    def start(self, ip, *names):
        def run():
            try:
                m.main(["--names", ",".join(names), "--ip", ip])
            except Gone:
                pass

        threading.Thread(target=run, daemon=True).start()

    def who(self, name):
        """The addresses given for name.local, asked as any computer asks."""
        me = Sock(self, "192.0.2.99")
        me.settimeout(0.15)
        self.socks[me.ip] = me
        ask = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + m.encode_name(f"{name}.local") + struct.pack("!HH", m.A, m.IN)
        me.sendto(ask, (m.GROUP, m.PORT))
        found = set()
        while True:
            try:
                data, _ = me.recvfrom(9000)
            except TimeoutError:
                del self.socks[me.ip]
                return found
            found |= {socket.inet_ntoa(d) for n, t, d in m.answer_names(data) if n == f"{name}.local" and t == m.A}

    def until(self, name, ips, held=0.4):
        """Waits until exactly these answer for the name, and go on doing so."""
        end, since = time.monotonic() + 20, None
        while time.monotonic() < end:
            if self.who(name) != ips:
                since = None
            elif since is None:
                since = time.monotonic()
            elif time.monotonic() - since > held:
                return True
        return self.who(name)


@pytest.fixture
def lan(monkeypatch):
    home = Lan()
    for part, secs in {
        "PROBE_SECS": 0.08,
        "OLDER_AFTER": 0.4,
        "GIVEN_WAY": 1.0,
        "TIE_SECS": 0.3,
        "CONFLICT_WAIT": 0.3,
    }.items():
        monkeypatch.setattr(m, part, secs, raising=False)
    monkeypatch.setattr(m, "open_socket", home.open)
    monkeypatch.setattr(m, "lan_ips", lambda *a: [])
    monkeypatch.setattr(m, "smb_open", lambda ip: False)
    monkeypatch.setattr(m.signal, "signal", lambda *a: None)
    yield home
    for s in home.socks.values():
        s.off = True


def test_a_named_box_does_not_take_the_first_ones_name(lan, capsys):
    lan.start(LOW, "kiboto")
    assert lan.until("kiboto", {LOW}) is True
    lan.start(HIGH, "attic", "kiboto")
    assert lan.until("attic", {HIGH}) is True  # the answer for kiboto does not make it attic-2
    assert lan.until("kiboto", {LOW}, held=1.0) is True
    assert "answers=attic taken=kiboto asking=" in capsys.readouterr().out


def test_alone_the_older_name_still_answers(lan, capsys):
    lan.start(HIGH, "attic", "kiboto")
    assert lan.until("kiboto", {HIGH}) is True and lan.who("attic") == {HIGH}
    assert "answers=attic,kiboto taken= asking=" in capsys.readouterr().out


def test_a_box_that_comes_up_later_gets_its_own_name_back(lan):
    lan.start(HIGH, "attic", "kiboto")
    assert lan.until("kiboto", {HIGH}) is True
    lan.start(LOW, "kiboto")
    assert lan.until("kiboto", {LOW}, held=1.0) is True
    assert lan.who("attic") == {HIGH} and lan.who("kiboto-2") == set()


@pytest.mark.parametrize("first, second", [(LOW, HIGH), (HIGH, LOW)])
def test_both_start_at_once(lan, first, second):
    lan.start(first, "kiboto")
    lan.start(second, "attic", "kiboto")
    assert lan.until("kiboto", {first}, held=1.0) is True
    assert lan.until("attic", {second}) is True and lan.who("kiboto-2") == set()


def test_two_new_boxes_with_the_same_name_start_at_once(lan):
    lan.start(LOW, "kiboto")
    lan.start(HIGH, "kiboto")
    assert lan.until("kiboto", {HIGH}, held=1.0) is True  # the higher address goes first (RFC 6762 8.2)
    assert lan.until("kiboto-2", {LOW}) is True


def test_two_networks_become_one(lan):
    lan.cut = {HIGH, "192.0.2.99"}
    lan.start(LOW, "kiboto")
    lan.start(HIGH, "attic", "kiboto")
    assert lan.until("kiboto", {HIGH}) is True
    lan.cut = set()
    assert lan.until("kiboto", {LOW}, held=1.0) is True and lan.who("attic") == {HIGH}


def _keeper(names):
    sent, said = [], []

    class Quiet:
        settimeout = staticmethod(lambda v: None)
        sendto = staticmethod(lambda data, addr: sent.append(data))

        @staticmethod
        def recvfrom(size):
            raise TimeoutError

    r = m.Responder(names, HIGH, 80, "Attic")
    now = [100.0]
    r.keeper = m.Keeper(Quiet(), r, lambda *a: said.append([list(x) for x in a]), clock=lambda: now[0])
    return r, r.keeper, now, sent, said


def test_a_probe_from_a_kiboto_of_the_version_before_is_understood(monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    r, keeper, now, sent, said = _keeper(["attic", "kiboto"])
    keeper.claim_name()
    now[0] += 2
    keeper.work()
    assert r.names == ["attic", "kiboto"]
    probe = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + m.encode_name("kiboto.local")
    keeper.heard(probe + struct.pack("!HH", m.ANY, m.IN), LOW)  # only a question
    keeper.heard(probe + struct.pack("!HH", m.ANY, m.IN | 0x8000), HIGH)  # our own, heard back
    assert r.names == ["attic", "kiboto"]
    keeper.heard(probe + struct.pack("!HH", m.ANY, m.IN | 0x8000), LOW)
    assert r.names == ["attic"] and said[-1] == [["attic"], [], ["kiboto"]]
    now[0] += 5
    keeper.work()  # it did not take the name after all
    assert r.names == ["attic", "kiboto"]


def test_a_name_that_was_taken_is_asked_for_again_much_later(monkeypatch):
    monkeypatch.setattr(m.time, "sleep", lambda s: None)
    r, keeper, now, sent, said = _keeper(["attic", "kiboto"])
    free = {"kiboto": False}
    monkeypatch.setattr(m, "probe", lambda sock, r, name="", older=False: free.get(name, True))
    keeper.claim_name()
    now[0] += 2
    keeper.work()
    assert r.names == ["attic"] and said[-1] == [["attic"], ["kiboto"], []]
    assert m._records(sent[-1], response=True) == []  # taken back: TTL 0 ...
    assert b"\x00\x01\x80\x01" not in sent[-1]  # ... without telling anyone to forget the other device's
    free["kiboto"] = True
    now[0] += 60
    keeper.work()
    assert r.names == ["attic"] and keeper.wait(60) == 60
    now[0] += m.LOOK_AGAIN
    keeper.work()
    assert r.names == ["attic", "kiboto"] and said[-1] == [["attic", "kiboto"], [], []]


def test_this_machines_other_ports_are_not_another_device():
    r = m.Responder(["attic", "kiboto"], HIGH, 80, "Attic")
    r.own.add(socket.inet_aton(LOW))
    from_other_port = m.Responder(["attic", "kiboto"], LOW, 80, "Attic").announcement()
    assert r.taken_by_other(from_other_port) is False


def test_what_it_answers_to_is_told_to_the_service(tmp_path, monkeypatch):
    import tempfile

    with tempfile.TemporaryDirectory(dir="/tmp") as short:  # a socket's path may only be about 100 long
        path = f"{short}/notify"
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.bind(path)
            s.settimeout(5)
            monkeypatch.setenv("NOTIFY_SOCKET", path)
            m.tell_kiboto(["attic"], ["kiboto"], [])
            assert s.recv(200) == b"STATUS=answers=attic taken=kiboto asking="
    monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "nobody"))
    m.tell_kiboto(["attic"], [], [])  # nobody listens: it goes on


def test_it_answers_while_the_windows_listing_still_starts(monkeypatch):
    """That start looks the machine up in DNS: with the router still starting it hangs, and a machine
    that says nothing meanwhile loses its name to the next one."""
    free, serving = threading.Event(), threading.Event()
    listed = []

    class Slow:
        @staticmethod
        def start(*_args):
            free.wait(5)
            listed.append(serving.is_set())

    class Quiet:
        def __init__(self, *_a):
            pass

        def claim_name(self):
            pass

        def announce(self):
            pass

    monkeypatch.setattr(m, "windows_answerer", lambda: Slow)
    monkeypatch.setattr(m, "Keeper", Quiet)
    monkeypatch.setattr(m, "open_socket", lambda ip: None)
    monkeypatch.setattr(m, "own_addresses", lambda: set())
    monkeypatch.setattr(m, "smb_open", lambda ip: True)
    monkeypatch.setattr(m.signal, "signal", lambda *_a: None)

    def serve(*_args, **_kw):
        serving.set()
        free.set()
        end = time.monotonic() + 5
        while not listed and time.monotonic() < end:
            time.sleep(0.01)
        return 0

    monkeypatch.setattr(m, "serve", serve)
    assert m.main(["--names", "attic", "--ip", "192.0.2.7", "--windows"]) == 0
    assert listed == [True]
