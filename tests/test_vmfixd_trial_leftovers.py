"""VM trial D leftovers. A backup plan to an encrypted pool says, when it is made and on its card,
that the pool's key must be loaded when it runs; a run that finds it locked fails with that reason
(no machine is sent, the plan never stays "running"). A machine in a plain folder (not a dataset or
subvolume of its own) is flagged when its plan is made: no snapshot of it alone can be taken. And a
machine held by a move or a restore is refused with a plain 409, asked before every other start
check (they read the disk the move is changing), never a 500."""

from types import SimpleNamespace

import pytest

import backend.api.vms as vms_api
import backend.main as main
from backend.hardware import pal_storage
from backend.services import notifications, vm_places, vm_qemu, vm_start_checks, vm_store
from backend.services import replication_engine as re_
from backend.services import vm_backup_plans as plans
from tests.test_vm3_backup_plans import Calls, machines  # noqa: F401  (the machines fixture)


def _pools(monkeypatch, **flags):
    """Pools usb (the target) and tank (the machines'), usb with `flags`; plans run here (Kiboto OS)."""
    usb = SimpleNamespace(id="usb", encrypted=False, locked=False, auto_unlock=False)
    for k, v in flags.items():
        setattr(usb, k, v)
    tank = SimpleNamespace(id="tank", encrypted=False, locked=False, auto_unlock=False)
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(
        pal_storage, "get_storage_platform", lambda *a, **_kw: SimpleNamespace(list_pools=lambda: [usb, tank])
    )
    return usb, tank


def _plan(**kw):
    data = {"name": "Nightly", "vms": ["vm-aaa", "vm-bbb"], "target": {"type": "local", "pool": "usb"}}
    return plans.create({**data, **kw})


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(notifications, "send_notification", lambda title, msg, **kw: out.append((title, msg, kw)))
    return out


# ---- (1) an encrypted target pool ----


def test_a_plan_to_an_encrypted_pool_says_its_key_must_be_loaded(machines, monkeypatch):  # noqa: F811
    usb, _tank = _pools(monkeypatch, encrypted=True)
    p = _plan()
    said = plans.view(p)["notes"]
    assert len(said) == 1 and "usb is encrypted: its key must be loaded when the plan runs" in said[0]
    assert "stays locked until it is unlocked on the Storage page" in said[0]
    usb.auto_unlock = True
    assert "This NAS loads it at start-up" in plans.view(p)["notes"][0]
    usb.locked = True
    assert "locked now: unlock it on the Storage page before the plan runs" in plans.view(p)["notes"][0]
    usb.encrypted = usb.locked = False
    assert plans.view(p)["notes"] == []
    # another NAS: its pools are not known here, so nothing is guessed
    remote = {**p, "target": {"type": "remote_ssh", "pool": "usb", "host": "nas2"}}
    assert plans.notes(remote, {"usb": {"encrypted": True, "locked": True, "auto_unlock": False}}) == []
    # where plans don't run (not Kiboto OS), the pools are not read at all
    monkeypatch.setattr(vm_places, "managed", lambda: False)
    assert plans.pool_flags() == {} and plans.view(p)["notes"] == []


def test_the_pools_that_cannot_be_read_say_nothing(monkeypatch):
    monkeypatch.setattr(vm_places, "managed", lambda: True)

    def broken(*_a, **_kw):
        raise RuntimeError("zfs is gone")

    monkeypatch.setattr(pal_storage, "get_storage_platform", broken)
    assert plans.pool_flags() == {}


def test_a_run_that_finds_the_target_locked_fails_with_that_reason(machines, monkeypatch, sent):  # noqa: F811
    _pools(monkeypatch, encrypted=True, locked=True)
    p = _plan()
    calls = Calls()
    res = plans.run_plan(p["id"], call=calls)
    assert res["status"] == "failed" and calls.seen == []  # no snapshot is made, nothing is sent
    reason = "usb is encrypted and its key is not loaded: unlock it on the Storage page, then back up again."
    assert res["errors"] == {"vm-aaa": reason, "vm-bbb": reason}
    got = plans.get_plan(p["id"])
    assert got["last_status"] == "failed" and got["machines"]["vm-aaa"]["last_error"] == reason
    title, msg, kw = sent[-1]
    assert title == "Machine backup failed: Nightly" and reason in msg and kw["level"] == "warning"


def test_a_run_that_finds_the_machines_pool_locked_says_so(machines, monkeypatch, sent):  # noqa: F811
    _usb, tank = _pools(monkeypatch)
    tank.encrypted = tank.locked = True
    p = _plan(vms=["vm-aaa"])
    res = plans.run_plan(p["id"], call=Calls())
    assert res["errors"]["vm-aaa"].startswith("tank is encrypted and its key is not loaded")


def test_a_key_not_loaded_from_the_storage_tools_is_said_in_plain_words(machines, monkeypatch, sent):  # noqa: F811
    _pools(monkeypatch, encrypted=True)  # unlocked when the run began

    def call(job):
        if job["step"] == "send":
            raise re_.ReplicationError(
                "receive failed: cannot receive new filesystem stream: encryption key not loaded"
            )
        return Calls()(job)

    p = _plan(vms=["vm-aaa"])
    res = plans.run_plan(p["id"], call=call)
    assert res["errors"]["vm-aaa"] == (
        "usb is encrypted and its key is not loaded: unlock it on the Storage page, then back up again."
    )
    remote = {"target": {"type": "remote_ssh", "pool": "tank", "host": "nas2"}}
    assert plans.plain_error("cannot mount: encryption key not loaded", remote).startswith(
        "Pool tank on nas2 is encrypted and its key is not loaded: unlock it there"
    )
    assert plans.plain_error("receive failed: out of space", remote) == "receive failed: out of space"


def test_an_answer_missing_its_snapshot_fails_the_run_and_never_leaves_it_running(machines, monkeypatch, sent):  # noqa: F811
    p = _plan(vms=["vm-aaa"])
    res = plans.run_plan(p["id"], call=lambda job: {"bytes": 0})  # a door's answer without "snapshot"
    assert res["status"] == "failed" and "snapshot" in res["errors"]["vm-aaa"]
    assert plans.get_plan(p["id"])["last_status"] == "failed"


# ---- (2) a machine in a plain folder ----


def test_a_machine_in_a_plain_folder_is_flagged_when_its_plan_is_made(machines, monkeypatch, client, auth_headers):  # noqa: F811
    _pools(monkeypatch, encrypted=True)
    monkeypatch.setattr(vm_places, "kind", lambda path: "folder" if path.endswith("vm-bbb") else "subvolume")
    monkeypatch.setattr(plans, "availability", lambda: (True, ""))
    body = {"name": "Nightly", "vms": ["vm-aaa", "vm-bbb"], "target": {"type": "local", "pool": "usb"}}
    r = client.post("/api/vms/backup-plans", json=body, headers=auth_headers)
    assert r.status_code == 200, r.text
    plan = r.json()["plan"]
    rows = {m["id"]: m["problems"] for m in plan["machines"]}
    assert rows["vm-aaa"] == [] and rows["vm-bbb"] == [plans.PLAIN_FOLDER]
    assert "can't take a snapshot of it alone" in plans.PLAIN_FOLDER
    assert "usb is encrypted" in plan["notes"][0]
    listed = client.get("/api/vms/backup-plans", headers=auth_headers).json()["plans"]
    assert next(x for x in listed if x["id"] == plan["id"])["notes"] == plan["notes"]
    # a run refuses that machine with the same words and copies the other
    res = plans.run_plan(plan["id"], call=Calls())
    assert res["status"] == "partly" and res["errors"] == {"vm-bbb": plans.PLAIN_FOLDER}


def test_off_kiboto_os_a_plain_folder_is_not_flagged(machines, monkeypatch):  # noqa: F811
    monkeypatch.setattr(vm_places, "managed", lambda: False)
    monkeypatch.setattr(vm_places, "kind", lambda path: "folder")
    assert plans.machine_problems(machines.vms[0]) == []


# ---- (3) and (4): a start while the machine's folder is being moved ----


@pytest.fixture
def held(monkeypatch, tmp_path):
    """Machine den, off, held by the move of the machines' folder into a dataset."""
    machine = {
        "id": "vm-den",
        "name": "den",
        "state": "stopped",
        "ram_gb": 1,
        "disk_path": str(tmp_path / "disk.qcow2"),
    }
    monkeypatch.setattr(vm_store, "MOVING", {"vm-den"})
    monkeypatch.setattr(vm_store, "HELD_SAID", {"vm-den": vm_places.TOP_SAID})
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [machine])
    read = []  # the other start checks: none may run while the disk is moved
    monkeypatch.setattr(vm_start_checks, "_disk_format_problem", lambda vm: read.append("disk"))
    monkeypatch.setattr(vm_start_checks.vm_devices, "conflict", lambda *a, **_kw: read.append("devices"))
    started = []
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *a, **_kw: started.append(a) or (True, None))
    return SimpleNamespace(vm=machine, read=read, started=started)


def test_the_move_is_asked_before_the_other_start_checks(held, monkeypatch):
    problem = vm_start_checks.start_problem(held.vm, [held.vm], lambda _i: False)
    assert problem == {"slug": "vm_start_refused", "text": vm_places.TOP_SAID, "text_key": "", "params": {}}
    assert held.read == []
    monkeypatch.setattr(vm_store, "HELD_SAID", {})  # a machine moved into its own dataset alone
    assert vm_start_checks.start_problem(held.vm, [], lambda _i: False)["text"] == vm_store.MOVING_SAID
    monkeypatch.setattr(vm_store, "MOVING", set())
    cut = vm_start_checks.start_problem({**held.vm, "restore_kept": "/x"}, [], lambda _i: False)
    assert cut["slug"] == "vm_start_refused" and cut["text"] == vm_store.RESTORE_CUT_SAID


def test_starting_a_machine_whose_folder_is_moved_answers_409(held, client, auth_headers):
    r = client.post("/api/vms/vm-den/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "vm_start_refused" and r.json()["detail"] == vm_places.TOP_SAID
    assert held.read == [] and held.started == []


def test_a_move_that_began_after_the_checks_is_still_a_409(held, client, auth_headers, monkeypatch):
    monkeypatch.setattr(vm_store, "MOVING", set())  # free when the checks ran; the engine finds it held a moment later
    monkeypatch.setattr(vm_start_checks, "_disk_format_problem", lambda vm: None)
    monkeypatch.setattr(vm_start_checks.vm_devices, "conflict", lambda *a, **_kw: None)
    monkeypatch.setattr(vm_start_checks.vm_host, "start_refusal", lambda *a, **_kw: "")
    monkeypatch.setattr(vm_start_checks.vm_host, "real_available_bytes", lambda *a, **_kw: None)
    monkeypatch.setattr(vm_start_checks.vm_host, "disk_free_bytes", lambda *a, **_kw: -1)
    saved = []
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, *a, **_kw: saved.append(fields))
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *a, **_kw: (False, vm_store.MOVING_SAID))
    r = client.post("/api/vms/vm-den/action", json={"action": "start"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "vm_start_refused", r.text
    assert saved == []  # nothing is recorded as the machine's error
    assert vm_start_checks.is_held_text(vm_places.TOP_SAID) and not vm_start_checks.is_held_text("boom")
    assert not vm_start_checks.is_held_text(None)


def test_the_automatic_start_says_why_and_does_not_start_it(held, monkeypatch):
    events = []
    monkeypatch.setattr(main, "add_event", lambda *a, **_kw: events.append(a))
    monkeypatch.setattr(vms_api, "_start_qemu", lambda *a, **_kw: held.started.append(a) or (True, None))
    assert main.start_vm_now(held.vm, [held.vm]) == vm_places.TOP_SAID
    assert held.started == [] and held.read == [] and vm_places.TOP_SAID in events[-1][2]
