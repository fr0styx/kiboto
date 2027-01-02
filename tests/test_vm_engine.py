"""Persistent QMP engine against a fake QEMU monitor on a real UNIX socket."""

import json
import os
import socket
import tempfile
import threading
import time

import pytest

from backend.services.vm_engine import QmpEngine


class FakeQemu:
    """Speaks enough QMP: greeting, qmp_capabilities, a few commands, events on demand.

    Like QEMU, it serves one client at a time.
    """

    def __init__(self, path, slow_cmds=(), pre_cap_event=False):
        self.path = path
        self.slow_cmds = set(slow_cmds)
        self.pre_cap_event = pre_cap_event
        self.connections = 0
        self.commands = []
        self.conn = None
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.srv.bind(path)
        self.srv.listen(1)
        self.alive = True
        threading.Thread(target=self._serve, daemon=True).start()

    def _send(self, obj):
        self.conn.sendall(json.dumps(obj).encode() + b"\n")

    def emit(self, event, data=None):
        # the client may be between connections on a busy CI box: wait for it, briefly
        deadline = time.time() + 5
        while self.conn is None and time.time() < deadline:
            time.sleep(0.01)
        self._send({"event": event, "data": data or {}, "timestamp": {"seconds": 0, "microseconds": 0}})

    def _serve(self):
        while self.alive:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            self.conn = conn
            self.connections += 1
            f = conn.makefile("rb")
            self._send({"QMP": {"version": {"qemu": {"major": 9}}, "capabilities": []}})
            try:
                for raw in f:
                    req = json.loads(raw)
                    cmd = req.get("execute")
                    self.commands.append((cmd, req.get("arguments")))
                    if cmd == "qmp_capabilities" and self.pre_cap_event:
                        self.emit("RESUME")
                    if cmd in self.slow_cmds:
                        threading.Timer(0.3, self._send, args=({"return": {"cmd": cmd}, "id": req["id"]},)).start()
                        continue
                    if cmd == "query-status":
                        self._send({"return": {"status": "running", "running": True}, "id": req["id"]})
                    elif cmd == "bogus":
                        self._send({"error": {"class": "CommandNotFound", "desc": "bogus"}, "id": req["id"]})
                    elif cmd == "hang":
                        pass
                    else:
                        self._send({"return": {}, "id": req["id"]})
            except (OSError, ValueError):
                pass
            finally:
                conn.close()

    def drop_client(self):
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        self.alive = False
        self.drop_client()
        self.srv.close()


@pytest.fixture
def env():
    d = tempfile.mkdtemp(prefix="qmp")
    events = []
    engine = QmpEngine(
        lambda vm_id: os.path.join(d, f"{vm_id}.sock"), on_event=lambda v, e, data: events.append((v, e, data))
    )
    servers = []

    def start(vm_id="vm1", **kw):
        srv = FakeQemu(os.path.join(d, f"{vm_id}.sock"), **kw)
        servers.append(srv)
        return srv

    yield engine, start, events
    for s in servers:
        s.close()
    for vm in list(engine._clients):
        engine.close(vm)


def _wait(cond, secs=10.0):  # returns as soon as cond holds; generous for a loaded CI box
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.mark.parametrize("vm_id", ["", "..", "a/b", "a b", "x" * 65, "vm1\n"])
def test_invalid_id_never_reaches_socket_resolver(vm_id):
    resolved = []

    def resolve(name):
        resolved.append(name)
        return "unused.sock"

    engine = QmpEngine(resolve)
    for deadline in (None, time.monotonic() + 5):
        assert "Invalid virtual machine id" in engine.execute(vm_id, "query-status", deadline=deadline)["error"]
    engine.watch(vm_id)
    assert not resolved
    assert engine._thread is None


def test_missing_socket_returns_legacy_error(env):
    engine, _, _ = env
    for deadline in (None, time.monotonic() + 5):
        assert engine.execute("nope", "query-status", deadline=deadline) == {"error": "QMP monitor socket not found."}
        assert "nope" not in engine._clients


def test_command_resolves_the_socket_once(env, monkeypatch):
    engine, start, _ = env
    name = "VM_1-" + "a" * 59
    start(name)
    resolved = []
    resolve = engine._sock_path_fn

    def record(vm_id):
        resolved.append(vm_id)
        return resolve(vm_id)

    monkeypatch.setattr(engine, "_sock_path_fn", record)
    assert engine.execute(name, "query-status")["return"]["running"]
    assert resolved == [name]


def test_commands_reuse_one_connection(env):
    engine, start, _ = env
    qemu = start()
    for _ in range(5):
        assert engine.execute("vm1", "query-status")["return"]["status"] == "running"
    assert qemu.connections == 1
    assert [c for c, _ in qemu.commands].count("qmp_capabilities") == 1


def test_arguments_and_errors_pass_through(env):
    engine, start, _ = env
    qemu = start()
    assert engine.execute("vm1", "human-monitor-command", {"command-line": "savevm s1"}, timeout=5) == {"return": {}}
    assert qemu.commands[-1] == ("human-monitor-command", {"command-line": "savevm s1"})
    assert engine.execute("vm1", "bogus")["error"]["class"] == "CommandNotFound"


def test_concurrent_commands_get_their_own_replies(env):
    engine, start, _ = env
    start(slow_cmds={"slow"})
    results = {}

    def call(name):
        results[name] = engine.execute("vm1", name, timeout=3)

    threads = [threading.Thread(target=call, args=(n,)) for n in ("slow", "query-status")]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert results["slow"] == {"return": {"cmd": "slow"}}
    assert results["query-status"]["return"]["status"] == "running"


def test_events_reach_callback_including_before_capabilities(env):
    engine, start, events = env
    qemu = start(pre_cap_event=True)
    engine.execute("vm1", "query-status")
    qemu.emit("GUEST_PANICKED", {"action": "pause"})
    assert _wait(lambda: any(e == "GUEST_PANICKED" for _, e, _ in events))
    assert ("vm1", "RESUME", {}) in events
    assert ("vm1", "GUEST_PANICKED", {"action": "pause"}) in events


def test_timeout_returns_error_and_connection_survives(env):
    engine, start, _ = env
    qemu = start()
    res = engine.execute("vm1", "hang", timeout=0.2)
    assert "timed out" in res["error"]
    assert engine.execute("vm1", "query-status")["return"]["running"] is True
    assert qemu.connections == 1


def test_reconnects_after_qemu_drops_connection(env):
    engine, start, _ = env
    qemu = start()
    engine.execute("vm1", "query-status")
    qemu.drop_client()
    assert _wait(lambda: not engine.is_connected("vm1"))
    assert engine.execute("vm1", "query-status")["return"]["running"] is True
    assert qemu.connections == 2


def test_watch_connects_once_socket_appears(env):
    engine, start, events = env
    engine.watch("vm2", attempts=200, interval=0.05)  # stops once connected; 10 s for a loaded CI box
    assert _wait(lambda: "vm2" in engine._clients)
    # A command that misses during startup must not evict the waiting watcher.
    assert "not found" in engine.execute("vm2", "query-status")["error"]
    qemu = start("vm2")
    assert _wait(lambda: engine.is_connected("vm2"))
    qemu.emit("SHUTDOWN", {"guest": True, "reason": "guest-shutdown"})
    assert _wait(lambda: any(e == "SHUTDOWN" for _, e, _ in events))


def test_close_releases_the_monitor_for_others(env):
    engine, start, _ = env
    qemu = start()
    engine.execute("vm1", "query-status")
    engine.close("vm1")
    assert not engine.is_connected("vm1")
    # QEMU serves one client at a time; after close a fresh client gets in.
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(2)
    s.connect(qemu.path)
    assert b"QMP" in s.recv(4096)
    s.close()


def test_the_reset_button_answers_through_the_one_connection(env):
    """Force restart presses system_reset over the engine's connection: it answers, so the machine
    is reset in its own process and never turned off and started again (vmfixf)."""
    engine, start, events = env
    qemu = start()
    assert engine.execute("vm1", "query-status")["return"]["running"] is True
    assert "return" in engine.execute("vm1", "system_reset")
    qemu.emit("RESET", {"guest": False, "reason": "host-qmp-system-reset"})
    assert _wait(lambda: any(e == "RESET" for _, e, _ in events))
    assert qemu.connections == 1 and [c for c, _ in qemu.commands][-1] == "system_reset"


def test_emergency_deadline_bounds_monitor_wait_and_preserves_connection(env):
    engine, start, _ = env
    qemu = start()
    assert engine.execute("vm1", "query-status")["return"]["running"]
    before = time.monotonic()
    assert "error" in engine.execute("vm1", "hang", timeout=5, deadline=before + 0.1)
    assert time.monotonic() - before < 1.5
    assert "error" in engine.execute("vm1", "system_powerdown", deadline=before)
    assert engine.execute("vm1", "query-status")["return"]["running"]
    assert not any(cmd == "system_powerdown" for cmd, _ in qemu.commands)


def test_blocked_qmp_setup_does_not_delay_shutdown_or_send_late_commands(env):
    engine, start, _ = env
    qemu = start()
    before = time.monotonic()
    with engine._lock:
        assert "error" in engine.execute("vm1", "cont", deadline=before + 0.1)
    assert time.monotonic() - before < 1.5
    assert engine.execute("vm1", "query-status")["return"]["running"]
    assert not any(cmd == "cont" for cmd, _ in qemu.commands)


def test_monitor_that_connects_after_the_deadline_does_not_send_powerdown(env, monkeypatch):
    import asyncio

    engine, start, _ = env
    qemu = start()
    assert engine.execute("vm1", "query-status")["return"]["running"]

    async def delay(timeout):
        await asyncio.sleep(0.01)

    client = engine._clients["vm1"]
    monkeypatch.setattr(client, "connect", delay)
    response = asyncio.run(client.execute("system_powerdown", deadline=time.monotonic() + 0.001))
    assert "error" in response
    assert engine.execute("vm1", "query-status")["return"]["running"]
    assert not any(cmd == "system_powerdown" for cmd, _ in qemu.commands)


def test_timed_out_submission_cannot_send_powerdown_after_resolution(env, monkeypatch):
    engine, start, _ = env
    qemu = start()
    assert engine.execute("vm1", "query-status")["return"]["running"]
    resolve = engine._sock_path_fn
    entered = threading.Event()
    release = threading.Event()

    def delayed(vm_id):
        entered.set()
        release.wait(10)
        return resolve(vm_id)

    # Cancellation cannot run while the resolver blocks the monitor loop. Even
    # with a longer UPS budget the shorter command timeout must stop the write.
    monkeypatch.setattr(engine, "_sock_path_fn", delayed)
    try:
        before = time.monotonic()
        result = engine.execute("vm1", "system_powerdown", timeout=0.1, deadline=before + 45)
        assert time.monotonic() - before < 5
        assert entered.is_set() and "error" in result
    finally:
        release.set()
    assert engine.execute("vm1", "query-status")["return"]["running"]
    assert not any(cmd == "system_powerdown" for cmd, _ in qemu.commands)
