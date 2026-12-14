"""vmcv-c-2: "When the NAS shuts down › Save them as they are" (vm_save), and "Where machines live ›
Change" moving the disks of machines made before (vm_move). QEMU, the monitor and the machines are
stand-ins: nothing here starts, pauses or saves a real machine, and the disks are small files in a
test folder. Both are off until an administrator turns them on."""

import json
import os
import pathlib
import threading
import time

import pytest

from backend.api import vm_move as move_api
from backend.api import vms as vms_api
from backend.services import pool_places, vm_household, vm_move, vm_qemu, vm_save, vm_store
from backend.services.jobs import job_manager

MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_household, "PATH", str(tmp_path / "vm_household.json"))
    root = tmp_path / "pool-a" / "vms"
    root.mkdir(parents=True)
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(root))
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    monkeypatch.setattr(vm_qemu, "add_event", lambda *a, **k: None)
    return tmp_path


def _disk(path, size=3 * MIB, fill=b"kiboto"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(fill * (MIB // len(fill)))  # data, then a stretch of zeros: a hole in the copy
        f.truncate(size)
    return str(path)


def _write(tmp_path, vms):
    (tmp_path / "vms.json").write_text(json.dumps(vms))


def _read(tmp_path):
    return {v["id"]: v for v in json.loads((tmp_path / "vms.json").read_text())}


# ---- the household settings ----


def test_both_are_off_and_where_they_always_were_by_default():
    s = vm_household.read()
    assert s["shutdown_mode"] == "shutdown" and s["disks_place"] == "" and s["images_place"] == ""
    assert vm_household.saves_at_shutdown() is False
    assert vm_move.new_disk_path("vm-a") is None  # in the machine's own folder, as always
    vm_household.update({"shutdown_mode": "save", "disks_place": "/mnt/fast/vms", "images_place": ""})
    assert vm_household.saves_at_shutdown() is True
    for bad in (
        {"shutdown_mode": "hibernate"},
        {"disks_place": "relative/vms"},
        {"disks_place": "/mnt/fast/../vms"},
        {"disks_place": 5},
        {"images_place": "/mnt/a\x00b"},
    ):
        with pytest.raises(vm_household.Refused):
            vm_household.update(bad)


# ---- Save them as they are ----


class Monitor:
    """The machine's monitor: records each command and answers as told."""

    def __init__(self, answers=None):
        self.calls, self.answers, self.alive = [], answers or {}, {"vm-a", "vm-g"}

    def qmp(self, vm_id, cmd, args=None, timeout=2.5):
        line = (args or {}).get("command-line", "")
        self.calls.append((vm_id, cmd, line.split(" ")[0] if line else ""))
        if cmd == "quit":
            self.alive.discard(vm_id)
        return self.answers.get(line.split(" ")[0] if line else cmd, {"return": ""})


def test_a_machine_is_paused_saved_in_its_disk_and_ended():
    mon, ended = Monitor(), []
    vm_save.save({"id": "vm-a", "state": "running", "ram_gb": 4}, mon.qmp, mon.alive.__contains__, ended.append)
    assert [c[1:] for c in mon.calls] == [("stop", ""), ("human-monitor-command", "savevm"), ("quit", "")]
    assert ended == ["vm-a"]
    fields = vm_save.saved_fields()
    assert fields["loadvm_next_start"] == vm_save.SAVED and fields["start_again"] is True


def test_a_paused_machine_is_saved_without_another_pause():
    mon = Monitor()
    vm_save.save({"id": "vm-a", "state": "paused"}, mon.qmp, lambda i: False, lambda i: None)
    assert [c[1] for c in mon.calls] == ["human-monitor-command", "quit"]


@pytest.mark.parametrize(
    ("vm", "code"),
    [
        ({"pci_passthrough": [{"slot": "0000:01:00.0"}]}, "pci"),
        ({"disk_format": "raw"}, "disk"),
        ({"secondary_disks": [{"path": "/x.img", "format": "raw"}]}, "extra_disk"),
    ],
)
def test_what_cannot_be_saved_is_said_before_anything_is_tried(vm, code):
    mon = Monitor()
    with pytest.raises(vm_save.NotSaved) as got:
        vm_save.save({"id": "vm-a", "state": "running", **vm}, mon.qmp, lambda i: True, lambda i: None)
    assert got.value.code == code and mon.calls == []
    assert vm_save.failed_fields(got.value)["save_failed"]["code"] == code


def test_a_save_qemu_refuses_leaves_the_machine_running():
    mon = Monitor({"savevm": {"return": "Error: Device 'drive0' is writable but does not support snapshots"}})
    with pytest.raises(vm_save.NotSaved, match="does not support snapshots") as got:
        vm_save.save({"id": "vm-a", "state": "running"}, mon.qmp, lambda i: True, lambda i: None)
    assert got.value.code == "qemu"
    assert [c[1] for c in mon.calls][-1] == "cont"  # it goes on, and is shut down as usual
    mon = Monitor({"stop": {"error": {"desc": "no monitor"}}})
    with pytest.raises(vm_save.NotSaved, match="could not be paused"):
        vm_save.save({"id": "vm-a", "state": "running"}, mon.qmp, lambda i: True, lambda i: None)
    assert vm_save._said(None) == "QEMU gave no answer."


def test_a_process_that_does_not_end_is_ended(monkeypatch):
    mon, ended = Monitor(), []
    monkeypatch.setattr(vm_save, "QUIT_WAIT", 0.0)
    vm_save.save({"id": "vm-a", "state": "running"}, mon.qmp, lambda i: True, ended.append, sleep=lambda s: None)
    assert ended == ["vm-a"]


@pytest.fixture
def running(tmp_path, monkeypatch):
    """Two running machines; the monitor and the power button are stand-ins."""
    mon = Monitor()
    asked = []
    _write(
        tmp_path,
        [
            {"id": "vm-a", "name": "Office PC", "state": "running", "ram_gb": 4},
            {"id": "vm-g", "name": "Den", "state": "running", "pci_passthrough": [{"slot": "0000:01:00.0"}]},
        ],
    )
    monkeypatch.setattr(vm_qemu, "_qmp_command", mon.qmp)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id in mon.alive)
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda vm_id, force=False: mon.alive.discard(vm_id))
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)

    def button(vm_id):
        asked.append(vm_id)
        mon.alive.discard(vm_id)  # it shuts down at once
        return True

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", button)
    events = []
    monkeypatch.setattr(vm_qemu, "add_event", lambda *a, **k: events.append(a[1]))
    return {"mon": mon, "asked": asked, "events": events}


def test_by_default_machines_are_shut_down_as_before(running, tmp_path):
    vm_qemu.shut_down_all(wait_secs=1)
    assert running["asked"] == ["vm-a", "vm-g"]
    assert not any(c[1] == "human-monitor-command" for c in running["mon"].calls)


def test_with_save_chosen_a_machine_is_saved_and_one_that_cannot_is_shut_down(running, tmp_path):
    vm_household.update({"shutdown_mode": "save"})
    done = vm_qemu.shut_down_all(wait_secs=1)
    vms = _read(tmp_path)
    assert vms["vm-a"]["state"] == "stopped" and vms["vm-a"]["loadvm_next_start"] == vm_save.SAVED
    assert vms["vm-a"]["start_again"] is True and "save_failed" not in vms["vm-a"]
    assert running["asked"] == ["vm-g"]  # only the one that could not be saved is shut down
    assert vms["vm-g"]["save_failed"]["code"] == "pci" and vms["vm-g"]["state"] == "stopped"
    assert "loadvm_next_start" not in vms["vm-g"]
    assert done["shut_down"] == ["Den"]
    assert running["events"] == ["VM Saved", "VM Not Saved"]


def test_a_ups_shutdown_never_saves(running, tmp_path):
    vm_household.update({"shutdown_mode": "save"})
    vm_qemu.shut_down_all(wait_secs=1, come_back=False)
    assert running["asked"] == ["vm-a", "vm-g"]


def test_the_save_is_removed_once_the_machine_runs_from_it(monkeypatch, tmp_path):
    from backend.services import vm_pending

    mon, dropped = Monitor(), threading.Event()
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a: mon.qmp(*a) and dropped.set())
    orig, started = vm_save.after_start, []
    monkeypatch.setattr(
        vm_save, "after_start", lambda vm_id, snap, qmp, delay=20.0: started.append(snap) or orig(vm_id, snap, qmp, 0)
    )
    monkeypatch.setattr(vm_pending, "started_with", lambda vm: {})
    _write(tmp_path, [{"id": "vm-a", "state": "running", "loadvm_next_start": vm_save.SAVED}])
    vm = {"id": "vm-a", "state": "running", "loadvm_next_start": vm_save.SAVED}
    vm_qemu._keep_started_with("vm-a", vm)
    assert dropped.wait(5)
    assert mon.calls == [("vm-a", "human-monitor-command", "delvm")]
    assert _read(tmp_path)["vm-a"]["loadvm_next_start"] is None and "loadvm_next_start" not in vm
    vm_save.after_start("vm-a", "my-own-snapshot", mon.qmp, delay=0)  # a person's own snapshot stays
    assert len(mon.calls) == 1


def test_a_save_that_cannot_be_removed_is_only_logged():
    tried = threading.Event()

    def refuse(*a):
        tried.set()
        raise RuntimeError("not running")

    vm_save.after_start("vm-a", vm_save.SAVED, refuse, delay=0)
    assert tried.wait(5)
    said = threading.Event()
    vm_save.after_start("vm-a", vm_save.SAVED, lambda *a: said.set() or {"return": "Error: no such snapshot"}, delay=0)
    assert said.wait(5)


def test_the_save_note_is_dismissed(client, auth_headers, tmp_path):
    _write(
        tmp_path,
        [{"id": "vm-b", "name": "Den", "state": "stopped", "save_failed": {"at": 1, "why": "x", "code": "pci"}}],
    )
    r = client.post("/api/vms/vm-b/save-note/dismiss", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert "save_failed" not in _read(tmp_path)["vm-b"] and "save_failed" not in r.json()["vm"]
    assert client.post("/api/vms/vm-x/save-note/dismiss", headers=auth_headers).status_code == 404


# ---- moving the disks of machines made before ----


def test_copies_are_checked_and_whole(tmp_path):
    src = _disk(tmp_path / "a" / "disk.qcow2", size=6 * MIB)
    dst = str(tmp_path / "b" / "disk.qcow2")
    os.makedirs(os.path.dirname(dst))
    seen = []
    vm_move.copy_checked(src, dst, lambda: False, seen.append)
    assert pathlib.Path(dst).read_bytes() == pathlib.Path(src).read_bytes()
    assert sum(seen) == 2 * 6 * MIB  # read once to copy, once to check
    assert not os.path.exists(dst + ".part") and os.path.getsize(dst) == 6 * MIB  # the zeros at the end too


def test_a_disk_that_changes_while_copied_is_not_used(tmp_path):
    src = _disk(tmp_path / "a" / "disk.qcow2")
    dst = str(tmp_path / "a" / "copy.qcow2")

    def grows(n, grown=[]):  # noqa: B006 (once: the machine wrote while its disk was copied)
        if not grown:
            grown.append(n)
            with open(src, "ab") as f:
                f.write(b"x")

    with pytest.raises(RuntimeError, match="changed while it was copied"):
        vm_move.copy_checked(src, dst, lambda: False, grows)
    assert not os.path.exists(dst) and not os.path.exists(dst + ".part")


def test_a_copy_that_reads_back_wrong_is_not_used(tmp_path, monkeypatch):
    src = _disk(tmp_path / "a" / "disk.qcow2")
    dst = str(tmp_path / "a" / "copy.qcow2")
    monkeypatch.setattr(vm_move, "_sha", lambda path, cancelled, step: "0" * 64)
    with pytest.raises(RuntimeError, match="does not match"):
        vm_move.copy_checked(src, dst, lambda: False, lambda n: None)
    assert not os.path.exists(dst)


def test_cancel_removes_the_half_made_copy(tmp_path):
    src = _disk(tmp_path / "a" / "disk.qcow2")
    dst = str(tmp_path / "a" / "copy.qcow2")
    with pytest.raises(vm_move.Cancelled):
        vm_move.copy_checked(src, dst, lambda: True, lambda n: None)
    assert not os.path.exists(dst + ".part")


def _machines(own_files, **extra):
    root = own_files / "pool-a" / "vms"
    main = _disk(root / "vm-a" / "disk.qcow2")
    other = _disk(own_files / "elsewhere" / "mine.img", size=MIB)  # a file the person picked: stays
    extra_disk = _disk(root / "vm-a" / "extra-0.qcow2", size=2 * MIB)
    vms = [
        {
            "id": "vm-a",
            "name": "Office PC",
            "state": "stopped",
            "disk_path": main,
            "secondary_disks": [{"path": extra_disk}, {"path": other}],
            **extra,
        },
        {"id": "vm-b", "name": "Den", "state": "running"},
    ]
    _write(own_files, vms)
    return vms


def test_a_machines_own_disks_and_why_it_may_not_move(own_files, monkeypatch):
    vms = _machines(own_files)
    target = str(own_files / "pool-b" / "vms")
    assert [d[:2] for d in vm_move.disks(vms[0])] == [("main", 0), ("extra", 0)]
    off = lambda vm_id: False  # noqa: E731
    assert vm_move.refusal_code(vms[0], vms, off, target) is None
    assert vm_move.refusal(vms[1], vms, off, target) == vm_move.REASONS["running"]
    assert vm_move.refusal_code(vms[0], vms, lambda i: True, target) == "running"
    assert vm_move.refusal_code({**vms[0], "moved_from": {"paths": []}}, vms, off, target) == "old_copies"
    assert vm_move.refusal_code({**vms[0], "disk_base": "/b.qcow2"}, vms, off, target) == "linked"
    linked = [*vms, {"id": "vm-c", "cloned_from": "vm-a", "linked_clone": True}]
    assert vm_move.refusal_code(vms[0], linked, off, target) == "has_links"
    assert vm_move.refusal_code({"id": "vm-z", "state": "stopped"}, vms, off, target) == "no_disk"
    assert vm_move.refusal_code(vms[0], vms, off, str(own_files / "pool-a" / "vms")) == "there"
    monkeypatch.setattr(vm_move, "_free_bytes", lambda folder: 1)
    assert vm_move.refusal_code(vms[0], vms, off, target) == "space"
    from backend.services import vm_clone

    monkeypatch.setattr(vm_clone, "still_copying", lambda vm: True)
    assert vm_move.refusal_code(vms[0], vms, off, target) == "copying"


def _wait(job_id):
    for _ in range(400):
        done = [j for j in job_manager.list(everyone=True)["history"] if j["id"] == job_id]
        if done:
            return done[0]
        time.sleep(0.02)
    raise AssertionError("the job did not end")


def test_a_move_copies_checks_switches_and_keeps_the_old_disks(own_files, monkeypatch):
    vms = _machines(own_files)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id == "vm-b")
    target = str(own_files / "pool-b" / "vms")
    old_main, old_extra = vms[0]["disk_path"], vms[0]["secondary_disks"][0]["path"]
    job = _wait(vm_move.start(["vm-a"], target, "admin"))
    assert job["status"] == "done", job
    vm = _read(own_files)["vm-a"]
    assert vm["disk_path"] == os.path.join(target, "vm-a", "disk.qcow2")
    assert vm["secondary_disks"][0]["path"] == os.path.join(target, "vm-a", "extra-0.qcow2")
    assert vm["secondary_disks"][1]["path"] == vms[0]["secondary_disks"][1]["path"]  # the person's own file stays
    assert pathlib.Path(vm["disk_path"]).read_bytes() == pathlib.Path(old_main).read_bytes()
    assert os.path.exists(old_main) and os.path.exists(old_extra)  # never deleted before a start from there
    assert vm["moved_from"]["paths"] == sorted([old_main, old_extra]) and vm["moved_from"]["started"] is False
    assert "cloning" not in vm
    # not yet: it has not started from the new place
    with pytest.raises(vm_move.MoveRefused, match="Start the machine"):
        vm_move.remove_old(vm, list(_read(own_files).values()))
    # a start from the new place marks it (vm_qemu._keep_started_with)
    saved = []
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, drop=(): saved.append(fields))
    vm_qemu._keep_started_with("vm-a", vm)
    assert saved[0]["moved_from"]["started"] is True
    removed = vm_move.remove_old(vm, list(_read(own_files).values()))
    assert sorted(removed) == sorted(os.path.realpath(p) for p in (old_main, old_extra))
    assert not os.path.exists(old_main) and os.path.isdir(os.path.dirname(old_main))  # its own folder stays


def test_old_copies_still_in_use_are_never_deleted(own_files):
    vms = _machines(own_files)
    a = {**vms[0], "moved_from": {"paths": [vms[0]["disk_path"], "/etc/passwd"], "started": True}}
    assert vm_move.remove_old(a, vms) == []  # its own disk now, and a file that is not its own
    with pytest.raises(vm_move.MoveRefused):
        vm_move.remove_old({"id": "vm-a"}, vms)


def test_a_cancelled_move_leaves_the_machine_on_its_old_disks(own_files, monkeypatch):
    vms = _machines(own_files)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: False)
    target = str(own_files / "pool-b" / "vms")
    real = vm_move.copy_checked

    def stops(src, dst, cancelled, step):
        job_manager.cancel(
            next(j["id"] for j in job_manager.list(everyone=True)["active"] if j["kind"] == "vm_move"), everyone=True
        )
        return real(src, dst, cancelled, step)

    monkeypatch.setattr(vm_move, "copy_checked", stops)
    job = _wait(vm_move.start(["vm-a"], target, "admin"))
    assert job["status"] == "cancelled"
    vm = _read(own_files)["vm-a"]
    assert vm["disk_path"] == vms[0]["disk_path"] and "moved_from" not in vm and "cloning" not in vm
    assert not os.listdir(os.path.join(target, "vm-a"))  # no copy left behind


def test_a_machine_started_meanwhile_is_not_switched(own_files, monkeypatch):
    _machines(own_files)
    target = str(own_files / "pool-b" / "vms")
    copied = []
    real = vm_move.copy_checked
    monkeypatch.setattr(vm_move, "copy_checked", lambda *a: copied.append(a[0]) or real(*a))
    # off when checked, running by the time its copy is done (someone started it from a shell)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id == "vm-a" and bool(copied))
    job = _wait(vm_move.start(["vm-a"], target, "admin"))
    assert job["status"] == "error" and "started" in job["error"]
    assert "moved_from" not in _read(own_files)["vm-a"]


def test_new_machines_get_their_disk_at_the_chosen_place(own_files):
    place = str(own_files / "pool-b" / "vms")
    vm_household.update({"disks_place": place})
    record = vms_api._new_vm_record(vms_api.VmCreateRequest(name="Ana PC"))
    assert record["disk_path"] == os.path.join(place, record["id"], "disk.qcow2")
    vm_household.update({"disks_place": str(own_files / "pool-a" / "vms")})  # the machines' folder: as always
    assert "disk_path" not in vms_api._new_vm_record(vms_api.VmCreateRequest(name="Sam PC"))


def test_new_disc_images_go_to_the_chosen_place(own_files):
    from backend.services import vm_host

    place = str(own_files / "pool-b" / "vms" / "isos")
    vm_household.update({"images_place": place})
    assert vm_host.iso_folder() == place and vm_host.iso_dirs()[0] == place
    assert vm_host._get_target_iso_dir() == place and os.path.isdir(place)


# ---- the routes ----


@pytest.fixture
def offered(own_files, monkeypatch):
    place = {
        "pool": "fast",
        "machines": str(own_files / "pool-b" / "vms"),
        "images": str(own_files / "pool-b" / "vms" / "isos"),
        "asleep": False,
        "space": None,
    }
    monkeypatch.setattr(move_api, "place_choices", lambda: [place])
    return place


def test_only_offered_places_are_taken(client, auth_headers, offered, own_files):
    r = client.put("/api/vms/household", json={"disks_place": "/mnt/other/vms"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "vm_place_not_offered"
    r = client.put("/api/vms/household", json={"disks_place": offered["machines"]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["places"]["machines"] == offered["machines"] and body["choices"]["places"] == [offered]
    r = client.put(
        "/api/vms/household", json={"images_place": offered["images"], "shutdown_mode": "save"}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json()["settings"]["shutdown_mode"] == "save"
    assert client.put("/api/vms/household", json={"shutdown_mode": "sleep"}, headers=auth_headers).status_code == 422


def test_the_move_list_and_start(client, auth_headers, offered, own_files, monkeypatch):
    _machines(own_files)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id == "vm-b")
    assert client.get("/api/vms/household/moves?to=/mnt/x", headers=auth_headers).status_code == 400
    r = client.get(f"/api/vms/household/moves?to={offered['machines']}", headers=auth_headers)
    assert r.status_code == 200, r.text
    got = {m["id"]: m for m in r.json()["machines"]}
    assert got["vm-a"]["why"] is None and got["vm-a"]["bytes"] == 5 * MIB
    assert got["vm-b"]["why"] == "running"
    r = client.post("/api/vms/household/moves", json={"to": offered["machines"], "ids": ["vm-b"]}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "vm_move_refused"
    assert (
        client.post(
            "/api/vms/household/moves", json={"to": offered["machines"], "ids": ["vm-x"]}, headers=auth_headers
        ).status_code
        == 404
    )
    started = []
    monkeypatch.setattr(vm_move, "start", lambda ids, place, owner: started.append((ids, place, owner)) or "job:1")
    r = client.post(
        "/api/vms/household/moves", json={"to": offered["machines"], "ids": ["vm-a", "vm-a"]}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json() == {"job_id": "job:1"}
    assert started == [(["vm-a"], offered["machines"], "admin")]


def test_remove_the_old_copies_route(client, auth_headers, own_files, monkeypatch):
    vms = _machines(own_files)
    old = _disk(own_files / "pool-a" / "vms" / "vm-a" / "old.qcow2", size=MIB)
    vms[0]["moved_from"] = {"paths": [old], "started": False, "bytes": MIB}
    _write(own_files, vms)
    r = client.post("/api/vms/vm-a/old-copies/remove", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "vm_old_copies_kept"
    view = client.get("/api/vms/household", headers=auth_headers).json()
    assert view["places"]["old_copies"] == [{"id": "vm-a", "name": "Office PC", "bytes": MIB, "ready": False}]
    vms[0]["moved_from"]["started"] = True
    _write(own_files, vms)
    r = client.post("/api/vms/vm-a/old-copies/remove", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"removed": 1}
    assert not os.path.exists(old) and "moved_from" not in _read(own_files)["vm-a"]
    assert client.post("/api/vms/vm-x/old-copies/remove", headers=auth_headers).status_code == 404


def test_the_pools_offered_on_kiboto_os(monkeypatch, tmp_path):
    from backend import runtime
    from backend.api.files import browse
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert move_api.place_choices() == []
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(
        pool_registry,
        "load",
        lambda: [
            {"name": "fast", "mountpoint": "/mnt/fast"},
            {"name": "gone", "mountpoint": "/mnt/gone", "ejected": True},
            {},
        ],
    )
    monkeypatch.setattr(browse, "asleep_by_words", lambda path: True)
    got = move_api.place_choices()
    assert got == [
        {"pool": "fast", "machines": "/mnt/fast/vms", "images": "/mnt/fast/vms/isos", "asleep": True, "space": None}
    ]  # asleep: never read, so no figure
    assert move_api.offered("machines", "/mnt/fast/vms") and move_api.offered("images", "")
    assert not move_api.offered("machines", "/mnt/fast/vms/isos")
