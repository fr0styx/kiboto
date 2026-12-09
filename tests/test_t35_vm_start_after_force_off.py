"""Start right after Force off: the machine's unit from the last run still runs its stop command for
a moment, and systemd refused a new unit of the same name ("already loaded or has a fragment file"),
which came back as a 500 vm_start_failed logged as an ERROR. The root side now waits (bounded, never
a fixed sleep) for the old unit to go; if it stays, the start is a 409 in plain words."""

import logging
import subprocess

from backend import door
from backend.api import vms as vms_api
from backend.services import vm_qemu, vm_store, vm_unit
from tests.test_vm_qemu_launch import host, vm  # noqa: F401  (host is a fixture)

QEMU = ["/usr/bin/qemu-system-x86_64", "-name", "vm1"]
FIND = {"find": lambda name: f"/usr/bin/{name}"}


class Run:
    """systemctl as the root service sees it: the unit's ActiveState goes through `states`."""

    def __init__(self, states):
        self.calls, self.states = [], list(states)

    def __call__(self, cmd, timeout=30, **_kw):
        self.calls.append(cmd)
        if cmd[:4] == ["systemctl", "show", "-p", "ActiveState"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=self.states.pop(0) if self.states else "", stderr="")
        if cmd[:2] == ["systemctl", "show"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="4242\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


class Clock:
    def __init__(self):
        self.now, self.paused = 0.0, []

    def __call__(self):
        return self.now

    def pause(self, secs):
        self.paused.append(secs)
        self.now += secs


def test_a_unit_still_going_down_is_waited_for_then_the_machine_starts():
    run, clock = Run(["deactivating\n", "deactivating\n", "failed\n"]), Clock()
    pid = vm_unit.start_here("vm1", QEMU, "/v/q.log", run=run, user="kiboto", clock=clock, pause=clock.pause, **FIND)
    assert pid == 4242
    asked = [c for c in run.calls if c[:4] == ["systemctl", "show", "-p", "ActiveState"]]
    assert len(asked) == 3 and clock.paused == [vm_unit.UNIT_GONE_POLL] * 2
    # the old unit's end is cleared only once it is gone, then the new one starts
    order = [c[0] if c[0] == "systemd-run" else " ".join(c[:2]) for c in run.calls]
    assert order.index("systemctl reset-failed") < order.index("systemd-run")


def test_a_unit_that_never_goes_is_a_plain_refusal_and_nothing_is_started():
    run, clock = Run(["deactivating"] * 1000), Clock()
    try:
        vm_unit.start_here("vm1", QEMU, "/v/q.log", run=run, user="kiboto", clock=clock, pause=clock.pause, **FIND)
    except vm_unit.StillStopping as e:
        assert str(e) == vm_unit.STILL_STOPPING
    else:
        raise AssertionError("expected StillStopping")
    assert isinstance(vm_unit.StillStopping(""), ValueError)  # the door passes it on as a refusal
    assert clock.now <= vm_unit.UNIT_GONE_SECS + vm_unit.UNIT_GONE_POLL
    assert not any(c[0] == "systemd-run" for c in run.calls)


def test_an_inactive_failed_or_unknown_unit_starts_at_once():
    for state in ("inactive", "failed", "", "4242"):
        run, clock = Run([state]), Clock()
        vm_unit.start_here("vm1", QEMU, "/v/q.log", run=run, user="kiboto", clock=clock, pause=clock.pause, **FIND)
        assert clock.paused == [] and any(c[0] == "systemd-run" for c in run.calls)
    failing = lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no systemd")  # noqa: E731
    assert vm_unit.wait_unit_gone("kiboto-vm-vm1", failing) is True


def test_the_web_side_says_still_stopping_as_a_warning_and_keeps_no_error(host, monkeypatch, caplog):  # noqa: F811
    monkeypatch.setattr(vm_unit, "in_units", lambda: True)

    def refused(vm_id, cmd, tpm=False):
        raise door.DoorError(vm_unit.STILL_STOPPING, kind="value")

    monkeypatch.setattr(vm_unit, "launch", refused)
    target = vm(host["tmp"])
    with caplog.at_level(logging.WARNING):
        ok, said = vm_qemu._start_qemu(target, 5901)
    assert (ok, said) == (False, vm_unit.STILL_STOPPING)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("still stopping" in r.getMessage() for r in caplog.records)
    assert not target.get("last_error") and target["id"] not in vm_store._LAST_QEMU_ERRORS


def test_the_start_route_answers_409_in_plain_words(client, auth_headers, monkeypatch):
    machine = {"id": "vm-ko", "name": "den", "state": "stopped", "ram_gb": 1}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [machine])
    monkeypatch.setattr(vms_api, "_start_checks", lambda *_a, **_kw: None)
    saved = []
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a, **_kw: saved.append(a))
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *_a, **_kw: (False, vm_unit.STILL_STOPPING))
    r = client.post("/api/vms/vm-ko/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["error"] == "vm_still_stopping" and body["detail"] == vm_unit.STILL_STOPPING
    assert body["text_key"] == "srv.vmx_still_stopping"
    assert saved == []  # not recorded as the machine's error
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *_a, **_kw: (False, "qemu: no such disk"))
    r = client.post("/api/vms/vm-ko/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 500 and r.json()["error"] == "vm_start_failed"


def test_a_restart_that_falls_back_to_stop_and_start_says_it_too(client, auth_headers, monkeypatch):
    machine = {"id": "vm-ko", "name": "den", "state": "running", "ram_gb": 1}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [machine])
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *_a, **_kw: {"error": "no monitor"})
    # a running machine (only one may be restarted, vmfixf) whose reset button did not answer
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda *_a, **_kw: True)
    monkeypatch.setattr(vms_api, "_start_checks", lambda *_a, **_kw: None)

    async def stopped(*_a, **_kw):
        return True

    monkeypatch.setattr(vm_qemu, "async_stop_qemu", stopped)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a, **_kw: None)
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *_a, **_kw: (False, vm_unit.STILL_STOPPING))
    r = client.post("/api/vms/vm-ko/action", json={"action": "restart"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "vm_still_stopping"
