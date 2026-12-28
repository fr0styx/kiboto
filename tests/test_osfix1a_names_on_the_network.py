"""Two Kibotos in one home: which of them answers to kiboto.local. Each runs the whole responder on a
network of its own that only this test has (every packet reaches every box, the sender included), and on
a clock of its own: one box runs at a time, and time moves on only when all of them wait. So minutes pass
at once, and a busy machine changes nothing."""

import random
import socket
import struct
import threading
import time
from types import SimpleNamespace

import pytest

from backend.services import mdns_responder as m

LOW, HIGH = "192.0.2.10", "192.0.2.20"
ASKER = "192.0.2.99"
STUCK = 60  # real seconds a box may compute without waiting for anything


class Gone(Exception):
    pass


class Sock:
    """A box's socket and, for the clock, the box itself."""

    def __init__(self, lan, ip):
        self.lan, self.ip, self.timeout, self.off = lan, ip, None, False
        self.inbox = []  # (when it arrives, data, sender)
        self.wake = lan.now
        self.listening = False
        self.turn, self.waits = threading.Semaphore(0), threading.Semaphore(0)

    def settimeout(self, value):
        self.timeout = value

    def sendto(self, data, addr):
        self.lan.carry(self, data, addr)

    def recvfrom(self, size):
        end = self.lan.now + (3600 if self.timeout is None else self.timeout)
        while not (self.inbox and self.inbox[0][0] <= self.lan.now):
            if self.lan.now >= end:
                raise TimeoutError
            self.pause(end, listening=True)
        return self.inbox.pop(0)[1:]

    def pause(self, until, listening=False):
        self.wake, self.listening = until, listening
        self.waits.release()
        assert self.turn.acquire(timeout=STUCK * 10)
        if self.off:
            raise Gone

    def due(self):
        return min(self.wake, self.inbox[0][0]) if self.listening and self.inbox else self.wake


class Lan:
    def __init__(self):
        self.now = 1000.0
        self.socks, self.cut, self.threads, self.mine = {}, set(), [], threading.local()

    def carry(self, sender, data, addr):
        for s in list(self.socks.values()):
            if (s.ip in self.cut) == (sender.ip in self.cut) and addr[0] in (m.GROUP, s.ip):
                s.inbox.append((self.now + 0.001, data, (sender.ip, m.PORT)))

    def open(self, ip):
        return self.mine.box

    def sleep(self, secs):
        self.mine.box.pause(self.now + secs)

    def start(self, ip, *names):
        box = self.socks[ip] = Sock(self, ip)

        def run():
            self.mine.box = box
            try:
                box.pause(self.now)
                m.main(["--names", ",".join(names), "--ip", ip])
            except Gone:
                pass
            finally:
                box.wake = float("inf")
                box.waits.release()

        t = threading.Thread(target=run, daemon=True)
        self.threads.append((t, box))
        t.start()
        assert box.waits.acquire(timeout=STUCK)

    def stop(self, ip):
        """Its plug is pulled: no goodbye."""
        self.socks.pop(ip).off = True

    def run(self, secs):
        end = self.now + secs
        while True:
            boxes = [b for b in self.socks.values() if b.ip != ASKER]
            box = min(boxes, key=lambda b: b.due(), default=None)
            if box is None or box.due() > end:
                self.now = end
                return
            self.now = max(self.now, box.due())
            box.turn.release()
            assert box.waits.acquire(timeout=STUCK), "a box neither waits nor ends"

    def who(self, name):
        """The addresses given for name.local, asked as any computer asks."""
        me = self.socks[ASKER] = Sock(self, ASKER)
        ask = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + m.encode_name(f"{name}.local") + struct.pack("!HH", m.A, m.IN)
        me.sendto(ask, (m.GROUP, m.PORT))
        self.run(0.2)
        del self.socks[ASKER]
        return {
            socket.inet_ntoa(d)
            for _, data, _ in me.inbox
            for n, t, d in m.answer_names(data)
            if n == f"{name}.local" and t == m.A
        }

    def until(self, name, ips, held=1.0, within=30):
        """Waits until exactly these answer for the name, and go on doing so."""
        end, since = self.now + within, None
        while self.now < end:
            if self.who(name) != ips:
                since = None
            elif since is None:
                since = self.now
            elif self.now - since > held:
                return True
        return self.who(name)

    def end(self):
        for t, box in self.threads:
            box.off = True
            box.turn.release()
            t.join(STUCK)


class Stranger:
    """Another device that says it has the name, whenever somebody asks."""

    def __init__(self, lan, name, ip="192.0.2.66"):
        self.lan, self.ip, self.name = lan, ip, f"{name}.local"
        self.here = True
        lan.socks[ip] = self
        self.answer()

    def answer(self):
        said = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0)
        self.lan.carry(self, said + m.record(self.name, m.A, 120, socket.inet_aton(self.ip)), (m.GROUP, m.PORT))

    @property
    def inbox(self):
        return self

    def append(self, packet):
        q = m.parse_query(packet[1])
        if q and any(n == self.name for n, _t, _c in q[1]):
            self.answer()

    def due(self):
        return float("inf")

    def leave(self):
        del self.lan.socks[self.ip]

    def back(self):
        self.lan.socks[self.ip] = self
        self.answer()


@pytest.fixture(params=[1, 2, 3])
def lan(request, monkeypatch):
    home = Lan()
    monkeypatch.setattr(m, "random", random.Random(request.param))
    monkeypatch.setattr(m, "time", SimpleNamespace(time=lambda: home.now, monotonic=lambda: home.now, sleep=home.sleep))
    monkeypatch.setattr(m.Keeper.__init__, "__defaults__", (None, lambda: home.now))
    monkeypatch.setattr(m.serve, "__defaults__", (lambda: home.now, None))
    monkeypatch.setattr(m, "open_socket", home.open)
    monkeypatch.setattr(m, "lan_ips", lambda *a: [])
    monkeypatch.setattr(m, "smb_open", lambda ip: False)
    monkeypatch.setattr(m.signal, "signal", lambda *a: None)
    yield home
    home.end()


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


def test_an_answer_from_before_the_question_says_nothing_about_now(lan):
    """Somebody is just opening kiboto.local, again and again, while the box that is named so starts."""
    lan.start(HIGH, "attic", "kiboto")
    assert lan.until("kiboto", {HIGH}) is True
    lan.start(LOW, "kiboto")
    assert lan.until("kiboto", {LOW}, within=10) is True and lan.who("kiboto-2") == set()


def test_two_networks_become_one(lan):
    lan.cut = {HIGH, "192.0.2.99"}
    lan.start(LOW, "kiboto")
    lan.start(HIGH, "attic", "kiboto")
    assert lan.until("kiboto", {HIGH}) is True
    lan.cut = set()
    assert lan.until("kiboto", {LOW}, held=1.0) is True and lan.who("attic") == {HIGH}


def test_a_name_lost_to_another_device_comes_back_once_that_one_is_gone(lan):
    lan.start(HIGH, "kiboto", "old")
    assert lan.until("kiboto", {HIGH}) is True
    other = Stranger(lan, "kiboto")
    assert lan.until("kiboto-2", {HIGH}) is True and lan.who("kiboto") == {other.ip}
    lan.run(60)
    other.leave()
    assert lan.until("kiboto", {HIGH}, within=m.LOOK_AGAIN + 10) is True
    lan.run(3600)
    # somebody may have kept the address it had meanwhile
    assert lan.who("kiboto") == lan.who("kiboto-2") == lan.who("old") == {HIGH}


def test_a_name_taken_at_the_start_comes_too(lan):
    lan.start(LOW, "kiboto")
    lan.run(20)
    lan.start(HIGH, "kiboto")
    assert lan.until("kiboto-2", {HIGH}) is True
    lan.stop(LOW)
    assert lan.until("kiboto", {HIGH}, within=m.LOOK_AGAIN + 10) is True


def test_two_that_both_want_the_name_do_not_take_it_from_each_other(lan):
    lan.start(LOW, "kiboto")
    lan.run(20)
    lan.start(HIGH, "kiboto")
    assert lan.until("kiboto-2", {HIGH}) is True
    for _ in range(40):  # nearly seven hours: each look finds it in use
        lan.run(m.LOOK_AGAIN)
        assert lan.who("kiboto") == {LOW} and lan.who("kiboto-2") == {HIGH}
    lan.stop(LOW)
    assert lan.until("kiboto", {HIGH}, within=m.LOOK_AGAIN + 10) is True
    lan.start(LOW, "kiboto")  # back again: it asks before it uses the name, and leaves it to the one that has it
    assert lan.until("kiboto-2", {LOW}) is True
    for _ in range(12):
        lan.run(m.LOOK_AGAIN)
        assert lan.who("kiboto") == {HIGH} and lan.who("kiboto-2") == {LOW}


def test_a_device_that_comes_and_goes_is_given_way_to_less_and_less_often(lan, capsys):
    lan.start(HIGH, "kiboto")
    lan.run(20)
    other = Stranger(lan, "kiboto")
    for _ in range(48):  # a day: there for a moment every half hour
        lan.run(5)
        other.leave()
        lan.run(1795)
        other.back()
    assert 2 <= capsys.readouterr().out.count("is free again") <= 12


def test_the_box_that_is_named_so_gets_it_from_one_that_only_was(lan):
    """Both on 2.1.6, the renamed one kept kiboto.local and the other had to be kiboto-2. After the update."""
    lan.start(LOW, "attic", "kiboto")
    lan.run(20)
    lan.start(HIGH, "kiboto", "kiboto-2")
    assert lan.until("kiboto", {HIGH}) is True
    assert lan.until("kiboto-2", {HIGH}) is True and lan.who("attic") == {LOW}


def test_an_older_name_that_has_to_be_used_is_not_there_twice(lan, capsys):
    lan.start(HIGH, "kiboto", "kiboto-2", "old")
    lan.run(20)
    other = Stranger(lan, "kiboto")
    assert lan.until("kiboto-2", {HIGH}) is True
    lan.run(30)
    assert "answers=kiboto-2,old taken= asking=\n" in capsys.readouterr().out
    second = Stranger(lan, "kiboto-2", ip="192.0.2.67")
    assert lan.until("kiboto-3", {HIGH}) is True
    assert "answers=kiboto-3,old taken=kiboto-2 asking=\n" in capsys.readouterr().out
    other.leave()
    second.leave()
    lan.run(2 * m.LOOK_AGAIN)
    assert capsys.readouterr().out.rstrip().endswith("asking=")
    assert lan.who("kiboto") == lan.who("kiboto-2") == lan.who("kiboto-3") == lan.who("old") == {HIGH}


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
