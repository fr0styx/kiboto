"""Typing text into a machine fast without losing a key: each press is one input-send-event, paced
for QEMU's PS/2 keyboard; long text shows how far it got and can be stopped; the modifiers are
let go whatever happens."""

import types
from collections import deque

import pytest

from backend.services import vm_keys, vm_qemu

# Keys sent with an E0 prefix in scan code set 1 (what a guest gets through the i8042's
# translation): two bytes a key event, every other key one.
EXTENDED = {"ctrl_r", "alt_r", "meta_l", "meta_r"}
MODS = set(vm_keys.MODIFIERS)


class FakeQemu:
    """QEMU's keyboard path as a guest sees it, after QEMU's source (11.2):

    ui/input.c
    - send-key (qmp_send_key) sends each key down, then each up in reverse, and asks a delay of
      hold-time after every event (kbd_default_delay_ms, 10 ms, when it is 0 or not given).
    - An event goes straight to the keyboard while the input queue is empty; otherwise it queues
      as two entries (event, sync), and a delay as one. Past queue_limit (1024) entries an event
      or a delay is dropped: a key-up too. A delay runs on the virtual clock; when it ends, what
      follows it up to the next delay goes out (qemu_input_queue_process).
    - input-send-event (qmp_input_send_event) never queues: all its events go to the keyboard at
      once, in order. A machine that is not running refuses it whole.

    hw/input/ps2.c
    - The PS/2 keyboard keeps PS2_QUEUE_SIZE (16) bytes for the guest and drops a byte past them.

    The guest reads all it has every `read_every` seconds: UEFI firmware's PS/2 driver polls every
    20 ms (edk2 Ps2KeyboardDxe, KEYBOARD_TIMER_INTERVAL); a running system reads on each interrupt
    (a small read_every). Between `stalls` it reads nothing, as a guest whose CPU the host keeps
    waiting."""

    QUEUE_LIMIT = 1024
    DEFAULT_DELAY_MS = 10
    PS2_QUEUE_SIZE = 16

    def __init__(self, read_every=0.02, answer_s=0.0005, stalls=(), fail_at=0):
        self.now = 0.0
        self.read_every = read_every
        self.next_read = read_every
        self.answer_s = answer_s  # how long QEMU takes to answer a command
        self.stalls = list(stalls)  # (from, to) in seconds: the guest reads nothing
        self.fail_at = fail_at  # that command's key-downs arrive, then it answers an error
        self.running = True
        self.queue = deque()
        self.queue_count = 0
        self.timer_at = None
        self.ps2 = deque()
        self.ps2_bytes = 0
        self.held = set()
        self.down = set()
        self.typed = []
        self.dropped = 0  # by QEMU's input queue
        self.lost = 0  # by the PS/2 keyboard
        self.calls = 0
        self.on_sleep = None

    # ---- hw/input/ps2.c and the guest ----
    def _keyboard(self, key, down):
        need = 2 if key in EXTENDED else 1
        if self.PS2_QUEUE_SIZE - self.ps2_bytes < need:
            self.lost += 1
            return
        self.ps2.append((key, down, need))
        self.ps2_bytes += need

    def _guest_reads(self):
        if any(a <= self.now < b for a, b in self.stalls):
            return
        while self.ps2:
            key, down, need = self.ps2.popleft()
            self.ps2_bytes -= need
            (self.down.add if down else self.down.discard)(key)
            if key in MODS:
                (self.held.add if down else self.held.discard)(key)
            elif down:
                self.typed.append((*sorted(self.held), key))

    # ---- ui/input.c ----
    def _send_key(self, key, down):  # qemu_input_event_send_key_linux
        if not self.queue:
            self._keyboard(key, down)
        elif self.queue_count < self.QUEUE_LIMIT:
            self.queue.append(("event", key, down))
            self.queue.append(("sync",))
            self.queue_count += 2
        else:
            self.dropped += 1

    def _delay(self, ms):  # qemu_input_event_send_key_delay, qemu_input_queue_delay
        if not self.running or self.queue_count >= self.QUEUE_LIMIT:
            return
        ms = ms or self.DEFAULT_DELAY_MS
        if not self.queue:
            self.timer_at = self.now + ms / 1000
        self.queue.append(("delay", ms))
        self.queue_count += 1

    def _timer(self):  # qemu_input_queue_process
        self.queue.popleft()
        self.queue_count -= 1
        self.timer_at = None
        while self.queue:
            item = self.queue[0]
            if item[0] == "delay":
                self.timer_at = self.now + item[1] / 1000
                return
            if item[0] == "event":
                self._keyboard(item[1], item[2])
            self.queue.popleft()
            self.queue_count -= 1

    def _advance(self, until):
        while True:
            timer = self.timer_at if self.timer_at is not None else float("inf")
            nxt = min(timer, self.next_read)
            if nxt > until:
                break
            self.now = nxt
            if timer <= self.next_read:
                self._timer()
            else:
                self._guest_reads()
                self.next_read += self.read_every
        self.now = until

    # ---- what vm_keys sees ----
    def sleep(self, seconds):
        if self.on_sleep:
            self.on_sleep(self)
        self._advance(self.now + seconds)

    def monotonic(self):
        return self.now

    def drain(self):
        self._advance(self.now + 2.0 + self.queue_count * 0.1)

    def qmp(self, vm_id, cmd, args, timeout=2.5):
        self.calls += 1
        if cmd == "input-send-event":
            if not self.running:
                return {"error": {"class": "GenericError", "desc": "VM not running"}}
            for e in args["events"]:
                if self.calls == self.fail_at and not e["data"]["down"]:
                    break
                self._keyboard(e["data"]["key"]["data"], e["data"]["down"])
        else:
            assert cmd == "send-key"
            keys = [k["data"] for k in args["keys"]]
            for k in keys:
                self._send_key(k, True)
                self._delay(args.get("hold-time", 0))
            for k in reversed(keys):
                self._send_key(k, False)
                self._delay(args.get("hold-time", 0))
        self._advance(self.now + self.answer_s)
        if self.calls == self.fail_at:
            return {"error": {"class": "GenericError", "desc": "the monitor went away"}}
        return {"return": {}}


def _fake(monkeypatch, **kw):
    fake = FakeQemu(**kw)
    monkeypatch.setattr(vm_keys, "time", types.SimpleNamespace(sleep=fake.sleep, monotonic=fake.monotonic))
    return fake


def _want(text, layout="en-us"):
    return [tuple(sorted(p[:-1])) + (p[-1],) for p in vm_keys.presses(text, layout)]


def _prose(n=2000):
    words = "The quick brown fox, 42 jumps over the lazy dog; ssh sam@den -p 2222 'echo $HOME' | tee ~/x.log && cd /srv"
    return (words + "\n") * (n // (len(words) + 1)) + "x" * (n % (len(words) + 1))


STALL = 0.1  # seconds a guest reads nothing
BASE64 = ("QmFzZTY0K2tleT1Bd0VBQVFBQUFRRUF4Wk9TR2dPcF==/" * 50)[:2000]


# ---- the fake holds QEMU's limits: what went before is lost in it ----


def test_send_key_without_pacing_overflows_qemus_input_queue(monkeypatch):
    fake = _fake(monkeypatch)
    for p in vm_keys.presses(_prose(600), "en-us"):
        fake.qmp("vm-1", "send-key", {"keys": [{"type": "qcode", "data": k} for k in p]})
    fake.drain()
    assert fake.dropped > 100 and fake.queue_count == 0


def test_send_key_at_twenty_ms_falls_behind_on_shifted_text(monkeypatch):
    """A press waited out for 40 ms while QEMU spends 20 ms on each of its events: a shifted press
    takes 80 ms there, so the queue grows until it drops events, a Shift key-up among them."""
    fake = _fake(monkeypatch)
    for n, p in enumerate(vm_keys.presses(BASE64, "en-us")):
        if n and n % 50 == 0:
            fake.sleep(0.2)
        fake.qmp("vm-1", "send-key", {"keys": [{"type": "qcode", "data": k} for k in p], "hold-time": 20})
        fake.sleep(0.04)
    fake.drain()
    assert fake.dropped > 0


def test_a_too_fast_pace_loses_keys_at_the_ps2_keyboard(monkeypatch):
    monkeypatch.setattr(vm_keys, "EVENT_MS", 1)
    fake = _fake(monkeypatch)  # firmware reading every 20 ms
    vm_keys.type_text("vm-1", _prose(400), "en-us", "linux", fake.qmp)
    fake.drain()
    assert fake.lost > 0 and fake.typed != _want(_prose(400))


def test_half_the_pace_loses_keys_when_the_guest_stalls(monkeypatch):
    monkeypatch.setattr(vm_keys, "EVENT_MS", vm_keys.EVENT_MS / 2)
    fake = _fake(monkeypatch, read_every=0.001, stalls=[(1.0, 1.0 + STALL)])
    vm_keys.type_text("vm-1", _prose(300), "en-us", "linux", fake.qmp)
    fake.drain()
    assert fake.lost > 0


# ---- the pace Kiboto uses ----


@pytest.mark.parametrize("text", [_prose(), BASE64], ids=["prose", "base64"])
@pytest.mark.parametrize("read_every", [0.001, 0.02], ids=["system", "firmware"])
def test_two_thousand_characters_arrive_whole_and_much_faster(monkeypatch, text, read_every):
    fake = _fake(monkeypatch, read_every=read_every)
    sent = vm_keys.type_text("vm-1", text, "en-us", "linux", fake.qmp)
    took = fake.now
    fake.drain()
    assert len(text) == vm_keys.MAX_CHARS and sent == len(vm_keys.presses(text, "en-us"))
    assert fake.lost == fake.dropped == 0 and fake.typed == _want(text)
    assert fake.held == set() and fake.down == set()
    assert took < (66 if text is BASE64 else 46)  # 40 ms a press and 0.2 s every 50 before: 88 s


@pytest.mark.parametrize("read_every", [0.001, 0.02], ids=["system", "firmware"])
def test_a_guest_that_stops_reading_for_a_tenth_of_a_second_loses_nothing(monkeypatch, read_every):
    stalls = [(t, t + STALL) for t in (0.5, 1.7, 3.3, 5.1)]
    fake = _fake(monkeypatch, read_every=read_every, stalls=stalls)
    for text in (_prose(300), BASE64[:400]):
        vm_keys.type_text("vm-1", text, "en-us", "linux", fake.qmp)
    fake.drain()
    assert fake.lost == 0 and fake.typed == _want(_prose(300)) + _want(BASE64[:400])


def test_altgr_presses_on_a_german_keyboard_arrive_whole(monkeypatch):
    fake = _fake(monkeypatch, read_every=0.02, stalls=[(0.3, 0.3 + STALL)])
    text = "@€{[]}\\|~ " * 40
    vm_keys.type_text("vm-1", text, "de", "linux", fake.qmp)
    fake.drain()
    assert fake.lost == 0 and fake.typed == _want(text, "de") and fake.held == set()


def test_each_press_is_one_command_downs_then_ups_and_paced(monkeypatch):
    fake = _fake(monkeypatch, answer_s=0)
    sent = []
    real = fake.qmp
    monkeypatch.setattr(fake, "qmp", lambda *a: sent.append((fake.now, a[1], a[2])) or real(*a))
    vm_keys.type_text("vm-1", "aB", "en-us", "linux", fake.qmp)
    (t1, c1, a1), (t2, c2, a2), (_, c3, a3) = sent
    assert c1 == c2 == c3 == "input-send-event"
    order = [(e["data"]["key"]["data"], e["data"]["down"]) for e in a2["events"]]
    assert order == [("shift", True), ("b", True), ("b", False), ("shift", False)]
    assert t2 - t1 == pytest.approx(2 * vm_keys.EVENT_MS / 1000)
    assert {e["data"]["key"]["data"] for e in a3["events"]} == MODS  # then every modifier let go
    assert fake.now == pytest.approx((2 + 4) * vm_keys.EVENT_MS / 1000)


def test_a_slow_answer_from_qemu_makes_the_typing_wait_longer(monkeypatch):
    fake = _fake(monkeypatch, answer_s=vm_keys.SLOW_ANSWER_S * 2)
    vm_keys.type_text("vm-1", "ab", "en-us", "linux", fake.qmp)
    each = fake.answer_s + 2 * vm_keys.EVENT_MS / 1000 + vm_keys.BUSY_PAUSE_S
    assert fake.now == pytest.approx(2 * each + fake.answer_s)


# ---- modifiers let go, stops ----


def test_modifiers_are_let_go_when_qemu_answers_an_error_mid_press(monkeypatch):
    fake = _fake(monkeypatch, fail_at=3)  # "@" in "ab@d": its downs arrive, then the error
    with pytest.raises(RuntimeError, match="monitor went away"):
        vm_keys.type_text("vm-1", "ab@d", "en-us", "linux", fake.qmp)
    fake.drain()
    assert fake.typed[-1] == ("shift", "2") and fake.held == set()
    assert vm_keys.progress("vm-1")["typing"] is False


def test_modifiers_are_let_go_when_the_monitor_raises(monkeypatch):
    _fake(monkeypatch)
    released = []

    def qmp(vm_id, cmd, args, timeout=2.5):
        if all(not e["data"]["down"] for e in args["events"]):
            released.append({e["data"]["key"]["data"] for e in args["events"]})
            raise OSError("the release failed too")
        raise OSError("socket closed")

    with pytest.raises(OSError, match="socket closed"):  # the typing's own error, not the release's
        vm_keys.type_text("vm-1", "A", "en-us", "linux", qmp)
    assert released == [MODS]


def test_a_paused_machine_stops_the_typing_with_nothing_held(monkeypatch):
    fake = _fake(monkeypatch)
    fake.on_sleep = lambda f: setattr(f, "running", f.now < 0.5)
    with pytest.raises(RuntimeError, match="VM not running"):
        vm_keys.type_text("vm-1", _prose(200), "en-us", "linux", fake.qmp)
    fake.running = True
    fake.drain()
    assert fake.lost == 0 and fake.held == set() and fake.down == set()


def test_typing_can_be_stopped_and_shows_how_far_it_got(monkeypatch):
    fake = _fake(monkeypatch)
    seen = []

    def watch(f):
        seen.append(vm_keys.progress("vm-1"))
        if f.now > 1.0:
            assert vm_keys.stop("vm-1")

    fake.on_sleep = watch
    sent = vm_keys.type_text("vm-1", "A" * 500, "en-us", "linux", fake.qmp)
    fake.drain()
    assert 20 < sent < 500 and len(fake.typed) == sent and fake.held == set()
    assert seen[0] == {"typing": True, "sent": 1, "total": 500}
    assert vm_keys.progress("vm-1") == {"typing": False, "sent": 0, "total": 0}
    assert vm_keys.stop("vm-1") is False


def test_a_second_typing_into_the_same_machine_is_refused_while_one_runs(monkeypatch):
    fake = _fake(monkeypatch)
    other = []

    def second(f):
        f.on_sleep = None
        with pytest.raises(vm_keys.AlreadyTyping):
            vm_keys.type_text("vm-1", "x", "en-us", "linux", f.qmp)
        other.append(vm_keys.type_text("vm-2", "y", "en-us", "linux", f.qmp))

    fake.on_sleep = second
    assert vm_keys.type_text("vm-1", "ab", "en-us", "linux", fake.qmp) == 2 and other == [1]


# ---- the API ----


@pytest.fixture
def running(monkeypatch):
    from tests.vmr_helpers import rec

    vm_qemu._save_vms([rec("vm-type", "t", state="running")])
    monkeypatch.setattr(vm_qemu, "is_qemu_process_alive", lambda vm_id: True)


def test_the_api_says_how_far_typing_got_and_stops_it(client, auth_headers, monkeypatch, running):
    fake = _fake(monkeypatch)
    monkeypatch.setattr(vm_qemu.qmp_engine, "execute", fake.qmp)
    seen = []

    def watch(f):
        if f.now > 0.3 and not seen:
            seen.append(client.get("/api/vms/vm-type/type", headers=auth_headers).json())
            seen.append(client.post("/api/vms/vm-type/type/stop", headers=auth_headers).json())

    fake.on_sleep = watch
    res = client.post("/api/vms/vm-type/type", json={"text": "a" * 100, "layout": "en-us"}, headers=auth_headers)
    body = res.json()
    assert res.status_code == 200 and body["stopped"] is True and body["total"] == 100
    assert 0 < body["keys_sent"] < 100 and seen[0]["typing"] is True and seen[0]["total"] == 100
    assert seen[1] == {"status": "ok", "stopped": True}
    idle = client.get("/api/vms/vm-type/type", headers=auth_headers).json()
    assert idle == {"typing": False, "sent": 0, "total": 0}


def test_the_api_refuses_a_second_typing_into_the_same_machine(client, auth_headers, monkeypatch, running):
    fake = _fake(monkeypatch)
    monkeypatch.setattr(vm_qemu.qmp_engine, "execute", fake.qmp)
    answers = []
    fake.on_sleep = lambda f: (
        answers or answers.append(client.post("/api/vms/vm-type/type", json={"text": "b"}, headers=auth_headers))
    )
    done = client.post("/api/vms/vm-type/type", json={"text": "aa"}, headers=auth_headers).json()
    assert done == {"status": "ok", "keys_sent": 2, "total": 2, "stopped": False}
    assert answers[0].status_code == 409
