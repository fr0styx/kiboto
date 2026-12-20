"""ADR 0015, the paths around the main ones: plans refused or changed, where a machine's dataset
is, runs and tests as jobs, the hidden test machine's pieces, restores, the machine's own dataset
made, moved and removed through the door, and the routes' refusals."""

import json
import os
import threading
import time
import types
from types import SimpleNamespace

import pytest

from backend.services import jobs, vm_backup_test, vm_places, vm_qemu
from backend.services import replication_engine as re_
from backend.services import vm_backup_plans as plans
from tests.test_vm3_backup_plans import Calls, _plan, machines  # noqa: F401  (the plans fixture)
from tests.vmr_helpers import rec


class FakeJobs:
    """job_manager's register / update / finish, remembered."""

    def __init__(self):
        self.finished, self.updates, self.done = {}, [], threading.Event()

    def register(self, kind, title, owner=None, title_id="", title_params=None):
        return SimpleNamespace(id=f"job:{kind}")

    def update(self, job_id, **fields):
        self.updates.append((job_id, fields))

    def finish(self, job_id, status="done", error=None):
        self.finished[job_id] = (status, error)
        self.done.set()


@pytest.fixture
def fake_jobs(monkeypatch):
    fj = FakeJobs()
    monkeypatch.setattr(jobs, "job_manager", fj)
    return fj


def _wait_free(plan_id):
    for _ in range(200):
        if plan_id not in plans._RUNNING:
            return
        time.sleep(0.01)


class Pool(SimpleNamespace):
    pass


class Adapter:
    def __init__(self, pools):
        self.pools = pools  # {id: (mountpoint, fs)}

    def list_pools(self):
        return [Pool(id=k, name=k, fs_type=v[1]) for k, v in self.pools.items()]

    def get_pool_path(self, pid):
        return self.pools[pid][0]


# ---- plans: refused, changed, removed ----


@pytest.mark.parametrize(
    "bad",
    [
        {"name": ""},
        {"hour": 24},
        {"schedule": "hourly"},
        {"keep": {"daily": 0, "weekly": 0, "monthly": 0}},
        {"keep": {"daily": -1}},
        {"test": "weekly"},
        {"target": {"type": "ftp", "pool": "usb"}},
    ],
)
def test_a_plan_with_a_wrong_field_is_refused(machines, bad):
    with pytest.raises(plans.PlanRefused):
        _plan(**bad)


def test_a_remote_target_keeps_a_sane_port(machines, monkeypatch):
    job = {"target_type": "remote_ssh", "target_host": "nas2", "target_port": 22, "target_user": "root"}
    monkeypatch.setattr(
        re_, "get_replication_engine", lambda: types.SimpleNamespace(list_jobs=lambda: [{**job, "target_pool": "tank"}])
    )
    p = _plan(target={"type": "remote_ssh", "pool": "tank", "host": "nas2", "port": 99999})
    assert p["target"] == {"type": "remote_ssh", "pool": "tank", "host": "nas2", "user": "root", "port": 22}


def test_a_changed_target_starts_new_replicas_and_a_plan_can_go(machines):
    p = _plan()
    same = plans.update(p["id"], {"name": "Night", "vms": ["vm-aaa", "vm-bbb"], "target": p["target"]})
    assert same["name"] == "Night" and same["machines"] == p["machines"]
    moved = plans.update(p["id"], {"name": "Night", "vms": ["vm-aaa"], "target": {"type": "local", "pool": "usb2"}})
    assert set(moved["machines"]) == {"vm-aaa"} and moved["machines"]["vm-aaa"] != p["machines"]["vm-aaa"]
    with pytest.raises(KeyError):
        plans.update("000000000000", {"name": "x", "vms": ["vm-aaa"], "target": p["target"]})
    assert plans.delete(p["id"]) and not plans.delete(p["id"]) and plans.get_plan(p["id"]) is None


# ---- where a machine is ----


def test_the_machines_pool_and_a_machines_dataset_are_found(monkeypatch, tmp_path):
    from backend.hardware import pal_storage
    from backend.hardware.pal import generic_linux

    tank = tmp_path / "tank"
    (tank / "vms" / "vm-aaa").mkdir(parents=True)
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: Adapter({"tank": (str(tank), "btrfs")}))
    monkeypatch.setattr(vm_places, "root", lambda: os.path.realpath(tank / "vms"))
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: os.path.realpath(tank / "vms" / vm_id))
    assert plans.source_pool_of_machines() == "tank"
    monkeypatch.setattr(vm_places, "kind", lambda path: "subvolume")
    assert plans.source_of("vm-aaa") == ("tank", "vms/vm-aaa")
    monkeypatch.setattr(vm_places, "kind", lambda path: "dataset")
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path: "tank/vms/vm-aaa")
    assert plans.source_of("vm-aaa") == ("tank", "vms/vm-aaa")
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path: "other/vms/vm-aaa")
    with pytest.raises(plans.PlanRefused):
        plans.source_of("vm-aaa")
    monkeypatch.setattr(vm_places, "kind", lambda path: "folder")
    with pytest.raises(plans.PlanRefused):
        plans.source_of("vm-aaa")
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: (_ for _ in ()).throw(OSError("no")))
    assert plans.source_pool_of_machines() == ""


def test_a_deleted_machines_job_comes_from_its_last_run(machines, monkeypatch):
    p = _plan()
    plans._set_machine(p["id"], "vm-aaa", source_pool="tank", source_dataset="vms/vm-aaa")
    monkeypatch.setattr(plans, "source_of", lambda vm_id: (_ for _ in ()).throw(plans.PlanRefused("gone")))
    job = plans.job_for(plans.get_plan(p["id"]), "vm-aaa")
    assert (job["source_pool"], job["source_dataset"]) == ("tank", "vms/vm-aaa")
    with pytest.raises(plans.PlanRefused):
        plans.job_for(plans.get_plan(p["id"]), "vm-bbb")  # no run yet: nothing to fall back on
    with pytest.raises(plans.PlanRefused):
        plans.job_for(plans.get_plan(p["id"]), "vm-zzz")


def test_replication_operations_go_through_the_door(monkeypatch):
    from backend import door
    from backend.hardware import pal_storage

    seen = []
    for name in ("replicate", "copies", "bring_back", "open_copy", "close_copy", "check_copy"):
        monkeypatch.setattr(re_, name, lambda *a, _n=name: seen.append(_n) or _n)
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: object())
    monkeypatch.setattr(door, "via", lambda op, here, **kw: here(**kw))
    job = {"id": "j"}
    assert plans.repl("replication.run", job) == "replicate"
    assert plans.repl("replication.copies", job) == "copies"
    assert plans.repl("replication.bring_back", job, snapshot="s") == "bring_back"
    assert plans.repl("replication.open_copy", job, snapshot="s") == "open_copy"
    assert plans.repl("replication.close_copy", job) == "close_copy"
    assert plans.repl("replication.check_copy", job, snapshot="s") == "check_copy"
    assert len(seen) == 6


def test_the_guest_agent_freezes_and_thaws(monkeypatch):
    from backend.services import vm_guest

    answers = {"guest-fsfreeze-freeze": {"return": 2}, "guest-fsfreeze-thaw": {"return": 2}}
    monkeypatch.setattr(vm_guest, "qga_command", lambda vm_id, cmd, timeout: answers.get(cmd))
    monkeypatch.setattr(plans.time, "sleep", lambda s: None)
    assert plans._freeze("vm-aaa") and plans._thaw("vm-aaa")
    answers.clear()
    assert not plans._freeze("vm-aaa") and not plans._thaw("vm-aaa")


# ---- runs ----


def test_a_machine_that_is_gone_fails_the_run(machines, monkeypatch):
    p = _plan(vms=["vm-aaa"])
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [])
    res = plans.run_plan(p["id"], call=Calls())
    assert res["status"] == "failed" and "no longer exists" in res["errors"]["vm-aaa"]
    with pytest.raises(KeyError):
        plans.run_plan("000000000000")


def test_disks_set_aside_by_a_restore_go_after_a_good_backup(machines, monkeypatch):
    kept = machines.root / "vm-aaa" / ".replaced-20261203-010000"
    kept.mkdir()
    machines.vms[0]["replaced_kept"] = str(kept)
    dropped = []
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, f, drop=(): dropped.append(drop))
    plans.run_plan(_plan(vms=["vm-aaa"])["id"], call=Calls())
    assert not kept.exists() and ("replaced_kept",) in dropped


def test_runs_and_tests_are_jobs_and_one_plan_runs_once_at_a_time(machines, monkeypatch, fake_jobs):
    p = _plan(vms=["vm-aaa"])
    monkeypatch.setattr(plans, "run_plan", lambda pid: {"status": "ok", "errors": {}})
    tested = []
    monkeypatch.setattr(plans, "test_plan", lambda pid: tested.append(pid) or {"result": "failed", "said": "no"})
    assert plans.run_async(p["id"], scheduled=True)["job_id"] == "job:vm_plan"
    assert fake_jobs.done.wait(5)
    _wait_free(p["id"])
    assert fake_jobs.finished["job:vm_plan"] == ("done", None) and tested == [p["id"]]
    fake_jobs.done.clear()
    plans.test_async(p["id"])
    assert fake_jobs.done.wait(5)
    _wait_free(p["id"])
    assert fake_jobs.finished["job:vm_plan_test"] == ("error", "no")
    plans._RUNNING.add(p["id"])
    try:
        with pytest.raises(plans.PlanRefused):
            plans.run_async(p["id"])
        assert not plans.due(plans.get_plan(p["id"]), time.time())
    finally:
        plans._RUNNING.discard(p["id"])
    with pytest.raises(KeyError):
        plans.run_async("000000000000")


def test_a_job_that_breaks_is_finished_with_its_error(machines, monkeypatch, fake_jobs):
    p = _plan(vms=["vm-aaa"])
    monkeypatch.setattr(plans, "run_plan", lambda pid: (_ for _ in ()).throw(OSError("pool gone")))
    plans.run_async(p["id"])
    assert fake_jobs.done.wait(5)
    _wait_free(p["id"])
    assert fake_jobs.finished["job:vm_plan"] == ("error", "pool gone")


def test_the_scheduler_starts_due_plans_and_skips_busy_ones(machines, monkeypatch):
    a, b = _plan(name="A"), _plan(name="B")
    monkeypatch.setattr(plans, "due", lambda plan, now: True)
    started = []

    def run_async(pid, scheduled=False):
        if pid == b["id"]:
            raise plans.PlanRefused("busy")
        started.append((pid, scheduled))

    monkeypatch.setattr(plans, "run_async", run_async)
    assert plans.run_due() == [a["id"]] and started == [(a["id"], True)]


def test_a_plan_that_has_not_run_lately_is_overdue_and_a_paused_one_is_not(machines):
    p = _plan()
    later = time.time() + 3 * 86400
    assert [o["why"] for o in plans.overdue(later)] == ["it hasn't run lately"]
    plans._set(p["id"], enabled=False)
    assert plans.overdue(later) == []
    assert not plans.due(plans.get_plan(p["id"]), later)


def test_weekly_plans_run_on_sundays():
    sunday_3 = time.mktime((2026, 12, 6, 3, 0, 0, 0, 0, -1))
    weekly = {"schedule": "weekly", "hour": 3}
    assert plans._on_time(weekly, plans.SCHEDULES["weekly"], sunday_3)
    assert not plans._on_time(weekly, plans.SCHEDULES["weekly"], sunday_3 - 86400)


# ---- tests, copies, restores, the page ----


def test_a_plan_without_copies_has_nothing_to_test(machines):
    p = _plan()
    with pytest.raises(plans.PlanRefused):
        plans.test_plan(p["id"])
    with pytest.raises(KeyError):
        plans.test_plan("000000000000")


def test_copies_are_listed_with_their_time_and_restored_as_a_job(machines, monkeypatch, fake_jobs):
    p = _plan(vms=["vm-aaa"])
    plans._set_machine(p["id"], "vm-aaa", last_snapshot="kiboto-repl-x-20261203-010000")  # it has run
    monkeypatch.setattr(plans, "repl", lambda op, job, **kw: ["kiboto-repl-x-20261203-010000"])
    got = plans.copies(p["id"], "vm-aaa")
    assert got[0]["snapshot"].endswith("20261203-010000") and got[0]["at"]
    with pytest.raises(KeyError):
        plans.copies("000000000000", "vm-aaa")
    seen = []
    monkeypatch.setattr(
        vm_backup_test, "restore_copy", lambda *a: seen.append(a[2:6]) or {"vm_id": "vm-new", "vm_name": "web-2"}
    )
    plans.restore_async(p["id"], "vm-aaa", "s1", True, "web-2")
    assert fake_jobs.done.wait(5)
    _wait_free(p["id"])
    assert seen == [("vm-aaa", "s1", True, "web-2")] and fake_jobs.finished["job:vm_plan_restore"] == ("done", None)


def test_the_page_sees_a_deleted_machine_targets_and_whether_plans_can_run(machines, monkeypatch):
    from backend.hardware import pal_storage

    p = _plan(vms=["vm-aaa", "vm-bbb"])
    row = plans.view(plans.get_plan(p["id"]), {"vm-aaa": machines.vms[0]})
    assert [m["exists"] for m in row["machines"]] == [True, False] and "machines" not in row["machines"][0]
    monkeypatch.setattr(
        pal_storage,
        "get_storage_platform",
        lambda: Adapter({"tank": ("/t", "zfs"), "usb": ("/u", "zfs"), "media": ("/m", "btrfs"), "old": ("/o", "ext4")}),
    )

    class Engine:
        def list_jobs(self):
            j = {"target_type": "remote_ssh", "target_host": "nas2", "target_port": 22, "target_user": "root"}
            return [{**j, "target_pool": "tank"}, {**j, "target_pool": "tank"}, {"target_type": "local"}]

    monkeypatch.setattr(re_, "get_replication_engine", lambda: Engine())
    got = plans.targets()
    assert [x["id"] for x in got["pools"]] == ["usb"] and len(got["remotes"]) == 1
    monkeypatch.setattr(vm_places, "managed", lambda: False)
    assert plans.availability()[0] is False
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(re_, "availability", lambda: (True, ""))
    assert plans.availability() == (True, "")


# ---- the hidden test machine ----


def _copy_with_record(tmp_path, **cfg):
    copy = tmp_path / "copy"
    copy.mkdir(exist_ok=True)
    (copy / "disk.qcow2").write_text("d")
    vm = rec("vm-aaa", "web", disk_path="/p/vms/vm-aaa/disk.qcow2", **cfg)
    (copy / vm_backup_test.MACHINE_FILE).write_text(json.dumps({"vm": vm, "vm_dir": "/p/vms/vm-aaa"}))
    return copy


def test_a_copy_must_describe_its_machine_and_hold_its_disks(tmp_path):
    with pytest.raises(ValueError):
        vm_backup_test._record(str(tmp_path))
    (tmp_path / vm_backup_test.MACHINE_FILE).write_text(json.dumps({"vm": "x"}))
    with pytest.raises(ValueError):
        vm_backup_test._record(str(tmp_path))
    with pytest.raises(ValueError):
        vm_backup_test.disks_in_copy({"disk_path": "/p/vms/vm-aaa/disk.qcow2"}, "/p/vms/vm-aaa", str(tmp_path))
    assert vm_backup_test.test_id_of("x" * 80) == ("kbtest-" + "x" * 80)[:64]


def test_uefi_firmware_and_tpm_state_are_the_copys_own(monkeypatch, tmp_path):
    from backend.services import vm_host, vm_view

    copy, scratch = _copy_with_record(tmp_path), tmp_path / "scratch"
    scratch.mkdir()
    (copy / "OVMF_VARS.fd").write_text("vars")
    (copy / "tpm").mkdir()
    monkeypatch.setattr(vm_view, "secure_boot_on", lambda cfg: False)
    monkeypatch.setattr(vm_host, "ovmf_for", lambda sb: ("/usr/share/OVMF_CODE.fd", ""))
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda argv, timeout=0: "")
    monkeypatch.setattr(vm_qemu, "_prepare_vtpm", lambda tid, d: ["-tpmdev", "x"])
    cfg = rec("vm-aaa", "web", disk_path="/p/vms/vm-aaa/disk.qcow2", firmware="uefi", tpm_enabled=True)
    argv = " ".join(vm_backup_test.argv_for(cfg, "/p/vms/vm-aaa", str(copy), str(scratch), "kbtest-vm-aaa", True))
    assert f"file={scratch}/OVMF_VARS.fd" in argv and "-tpmdev" in argv and "-enable-kvm" in argv
    assert (scratch / "OVMF_VARS.fd").read_text() == "vars" and (scratch / "tpm").is_dir()
    monkeypatch.setattr(vm_host, "ovmf_for", lambda sb: ("", ""))
    assert vm_backup_test._firmware(cfg, str(copy), str(scratch)) == []
    (copy / "OVMF_VARS.fd").unlink()
    monkeypatch.setattr(vm_host, "ovmf_for", lambda sb: ("/c.fd", ""))
    assert vm_backup_test._firmware(cfg, str(copy), str(scratch)) == [
        "-drive",
        "if=pflash,format=raw,readonly=on,file=/c.fd",
    ]


def test_the_screen_the_agent_and_the_state_of_the_hidden_machine(monkeypatch, tmp_path):
    from backend.services import vm_guest

    def qmp(tid, cmd, args, timeout):
        if cmd == "screendump":
            with open(args["filename"], "wb") as f:
                f.write(b"PNG")
            return {"return": {}}
        return {"return": {"status": "running"}}

    monkeypatch.setattr(vm_qemu, "_qmp_command", qmp)
    assert vm_backup_test._shot("kbtest-x", str(tmp_path)) == b"PNG" and not (tmp_path / "screen.png").exists()
    assert vm_backup_test._status("kbtest-x") == "running"
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a: {"error": "gone"})
    assert vm_backup_test._shot("kbtest-x", str(tmp_path)) == b"" and vm_backup_test._status("kbtest-x") == ""
    monkeypatch.setattr(vm_guest, "qga_command", lambda tid, cmd, t: {"return": {}})
    assert vm_backup_test._agent_answers("kbtest-x")


@pytest.mark.parametrize(("status", "word"), [("guest-panicked", "crashed"), ("shutdown", "did not keep running")])
def test_a_copy_that_crashes_or_stops_fails_its_test(monkeypatch, tmp_path, status, word):
    monkeypatch.setattr(vm_backup_test, "_agent_answers", lambda tid: False)
    monkeypatch.setattr(vm_backup_test, "_shot", lambda tid, s: b"x")
    monkeypatch.setattr(vm_backup_test, "_status", lambda tid: status)
    res, _ = vm_backup_test.watch("kbtest-x", str(tmp_path), lambda: True, wait_s=0)
    assert res["result"] == "failed" and word in res["said"]


def test_the_hidden_machine_is_stopped_and_its_memory_checked(monkeypatch):
    from backend.services import vm_host

    asked, cleaned = [], []
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda tid, cmd, a, t: asked.append(cmd) or {})
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda tid, force=False: cleaned.append(force))

    class Proc:
        killed = False

        def poll(self):
            return 0 if self.killed else None

        def kill(self):
            self.killed = True

        def wait(self, timeout=0):
            return 0

    monkeypatch.setattr(vm_backup_test.time, "monotonic", iter([0, 100, 100]).__next__)
    proc = Proc()
    vm_backup_test._stop("kbtest-x", proc, 0)
    assert asked == ["quit"] and proc.killed and cleaned == [True]
    assert not vm_backup_test._running(None, 0)
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [])
    monkeypatch.setattr(vm_host, "budget_now", lambda vms: {"safe_headroom_gb": 4})
    assert vm_backup_test._room_for({"ram_gb": 2}) == ""
    assert "8 GB" in vm_backup_test._room_for({"ram_gb": 8})


def test_a_test_start_runs_watches_keeps_the_screen_and_cleans_up(monkeypatch, tmp_path):
    from backend.services import vm_host, vm_store

    copy = _copy_with_record(tmp_path)
    scratch = tmp_path / "kbtest-vm-aaa"
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / vm_id))
    monkeypatch.setattr(vm_backup_test, "_room_for", lambda cfg: "")
    monkeypatch.setattr(vm_backup_test, "argv_for", lambda *a: ["qemu"])
    monkeypatch.setattr(vm_host, "_can_use_kvm", lambda: False)
    monkeypatch.setattr(vm_qemu, "_spawn", lambda tid, argv: (None, 4242))
    monkeypatch.setattr(vm_backup_test, "watch", lambda tid, s, alive: ({"result": "passed", "said": "ok"}, b"PNG"))
    stopped = []
    monkeypatch.setattr(vm_backup_test, "_stop", lambda tid, proc, pid: stopped.append(pid))
    ops = []

    def repl(op, job, **kw):
        ops.append(op)
        if op == "replication.close_copy":
            raise RuntimeError("busy")
        return str(copy)

    shot = tmp_path / "shot.png"
    res = vm_backup_test.start_copy({}, "s1", {"id": "vm-aaa"}, str(shot), repl)
    assert res["result"] == "passed" and shot.read_bytes() == b"PNG" and stopped == [4242]
    assert not scratch.exists() and ops[-1] == "replication.close_copy"
    bad = vm_backup_test.start_copy(
        {}, "s1", {"id": "vm-aaa"}, str(shot), lambda *a, **k: (_ for _ in ()).throw(OSError("no"))
    )
    assert bad["result"] == "failed" and "could not be opened" in bad["said"]
    monkeypatch.setattr(vm_backup_test, "argv_for", lambda *a: (_ for _ in ()).throw(ValueError("no disk")))
    res = vm_backup_test.start_copy({}, "s1", {"id": "vm-aaa"}, str(shot), lambda *a, **k: str(copy))
    assert res["result"] == "failed" and "no disk" in res["said"]
    assert (
        vm_backup_test.check_copy({}, "s", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))["result"] == "failed"
    )


# ---- restores ----


@pytest.fixture
def restore_env(monkeypatch, tmp_path):
    from backend.services import vm_backup

    home = tmp_path / "vms"
    home.mkdir()
    saved = []
    vms = [rec("vm-aaa", "web")]
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(home / vm_id))
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: (home / vm_id).mkdir())
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: vms)
    monkeypatch.setattr(vm_qemu, "save_vms", lambda v: saved.append(v))
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_backup, "_check", lambda cfg: None)
    monkeypatch.setattr(vm_backup, "_new_identity", lambda cfg, name, taken: {**cfg, "id": "vm-new", "name": name})
    copied = []
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda argv, timeout=0: copied.append(argv) or "")
    return SimpleNamespace(home=home, saved=saved, copied=copied)


def test_a_copy_restores_as_a_new_machine_and_over_one_that_is_off(monkeypatch, tmp_path, restore_env):
    copy = _copy_with_record(tmp_path, secondary_disks=[{"path": "/p/vms/vm-aaa/data.raw"}], place_kept="/x")
    ops = []

    def repl(op, job, **kw):
        ops.append(op)
        return str(copy)

    got = vm_backup_test.restore_copy({"name": "N"}, {"target_type": "local"}, "vm-aaa", "s1", True, "web-2", repl)
    assert got["vm_id"] == "vm-new" and ops == ["replication.open_copy", "replication.close_copy"]
    new = restore_env.saved[-1][-1]
    assert new["disk_path"] == str(restore_env.home / "vm-new" / "disk.qcow2") and "place_kept" not in new
    assert new["secondary_disks"][0]["path"] == str(restore_env.home / "vm-new" / "data.raw")
    (restore_env.home / "vm-aaa").mkdir()
    (restore_env.home / "vm-aaa" / "disk.qcow2").write_text("old")
    over = vm_backup_test.restore_copy({}, {"target_type": "local"}, "vm-aaa", "s1", False, None, repl)
    assert over["kept"] and os.path.isfile(os.path.join(over["kept"], "disk.qcow2"))
    assert restore_env.saved[-1][-1]["replaced_kept"] == over["kept"]
    assert restore_env.copied[-1][-1] == str(restore_env.home / "vm-aaa") + os.sep


def test_a_running_machine_is_not_restored_over_and_a_copy_elsewhere_is_brought_back(
    monkeypatch, tmp_path, restore_env
):
    from backend.services.app_backup import VmIsRunning

    copy = _copy_with_record(tmp_path)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    dropped = []
    monkeypatch.setattr(vm_places, "drop_restored", lambda path: dropped.append(path))
    with pytest.raises(VmIsRunning):
        vm_backup_test.restore_copy(
            {}, {"target_type": "remote_ssh"}, "vm-aaa", "s1", False, None, lambda op, job, **kw: {"path": str(copy)}
        )
    assert dropped == [str(copy)]  # the copy brought back goes whatever happened
    monkeypatch.setattr(vm_places, "drop_restored", lambda path: (_ for _ in ()).throw(OSError("busy")))
    got = vm_backup_test.restore_copy(
        {}, {"target_type": "remote_ssh"}, "vm-aaa", "s1", True, "web-3", lambda op, job, **kw: str(copy)
    )
    assert got["vm_name"] == "web-3"


def test_the_copy_leaves_no_pid_file_or_screen_behind(monkeypatch, tmp_path):
    src, dest = tmp_path / "src", tmp_path / "dest"
    src.mkdir()
    dest.mkdir()
    (dest / "qemu.pid").write_text("1")
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda argv, timeout=0: "")
    vm_backup_test._copy_tree(str(src), str(dest))
    assert not (dest / "qemu.pid").exists()


# ---- the machine's own dataset ----


def test_the_machines_folder_is_where_kiboto_keeps_machines(monkeypatch, tmp_path):
    from backend.hardware.pal import generic_linux
    from backend.services import pool_places, vm_store

    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(tmp_path))
    assert vm_places.root() == os.path.realpath(tmp_path)
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / vm_id))
    assert vm_places.path_of("vm-aaa") == str(tmp_path / "vm-aaa")
    assert vm_places.kind(str(tmp_path / "missing")) == "missing"
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda p: "tank/vms")
    assert vm_places.kind(str(tmp_path)) == "dataset"
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda p: "")
    monkeypatch.setattr(generic_linux, "is_subvolume", lambda p: False)
    assert vm_places.kind(str(tmp_path)) == "folder"


def test_making_a_machines_dataset_through_the_door(monkeypatch, tmp_path):
    from backend import door, owned

    made, given = [], []

    class Pal:
        def _make_share_dir(self, path):
            os.makedirs(path)
            made.append(path)
            return "subvolume"

    top = tmp_path / "vms"
    monkeypatch.setattr(vm_places, "root", lambda: str(top))
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(top / vm_id))
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(vm_places, "_pal", lambda: Pal())
    monkeypatch.setattr(vm_places, "_give_to_web_user", lambda p: given.append(p))
    monkeypatch.setattr(owned, "like_folder", lambda p: None)
    assert vm_places.make_here("vm-aaa") == "subvolume" and made == [str(top), str(top / "vm-aaa")]
    assert given == [str(top)]
    monkeypatch.setattr(vm_places, "kind", lambda p: "subvolume")
    assert vm_places.make_here("vm-aaa") == "subvolume"  # there already
    monkeypatch.setattr(vm_places, "_pal", lambda: object())
    assert vm_places.make_here("vm-bbb") == "missing"
    monkeypatch.setattr(door, "via", lambda op, here, **kw: (_ for _ in ()).throw(RuntimeError("door down")))
    monkeypatch.setattr(vm_places, "kind", lambda p: "folder" if os.path.isdir(p) else "missing")
    assert vm_places.make_own("vm-ccc") == "folder"  # a plain folder rather than no machine


def test_where_a_machine_is_and_why_it_cannot_move(monkeypatch, tmp_path):
    class Pal:
        ok = True

        def can_convert(self, path):
            return self.ok

    pal = Pal()
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(tmp_path / vm_id))
    monkeypatch.setattr(vm_places, "kind", lambda p: "folder")
    monkeypatch.setattr(vm_places, "_pal", lambda: pal)
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    got = vm_places.state({"id": "vm-aaa", "place_kept": "/k"})
    assert got["can_move"] and not got["own"] and got["kept"] == "/k" and not got["moving"]
    pal.ok = False
    assert "can't hold" in vm_places.state({"id": "vm-aaa"})["why_not"]
    monkeypatch.setattr(vm_places, "managed", lambda: False)
    assert "Only Kiboto OS" in vm_places.state({"id": "vm-aaa"})["why_not"]
    monkeypatch.setattr(vm_places, "kind", lambda p: "dataset")
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.convert({"id": "vm-aaa"})  # it has one already


def test_a_move_that_fails_is_finished_with_its_error(monkeypatch, fake_jobs):
    monkeypatch.setattr(vm_places, "_via", lambda op, here, **kw: (_ for _ in ()).throw(RuntimeError("no room")))
    from backend.services import vm_store

    vm_store.MOVING.add("vm-aaa")
    vm_places._convert_job("job:x", "vm-aaa")
    assert fake_jobs.finished["job:x"] == ("error", "no room") and "vm-aaa" not in vm_store.MOVING


def test_the_doors_move_checks_the_machine_again(monkeypatch, tmp_path):
    class Pal:
        def can_convert(self, path):
            return True

        def convert_to_subvolume(self, path):
            return path + ".before-subvolume-20261203-010000"

    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(tmp_path / vm_id))
    monkeypatch.setattr(vm_places, "kind", lambda p: "subvolume")
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "vm-aaa"}])
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_places, "_pal", lambda: Pal())
    assert vm_places.convert_here("vm-aaa")["kept"].endswith("before-subvolume-20261203-010000")
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.convert_here("vm-bbb")
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.convert_here("vm-aaa")
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_places, "_pal", lambda: object())
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.convert_here("vm-aaa")


def test_a_deleted_machines_dataset_and_a_copy_brought_back_are_removed(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(vm_places, "root", lambda: str(tmp_path))
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(tmp_path / vm_id))
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(vm_places, "kind", lambda p: "dataset")
    monkeypatch.setattr(vm_places, "_via", lambda op, here, **kw: asked.append(kw["name"]))
    vm_places.drop_after_delete("vm-aaa")
    vm_places.drop_restored(str(tmp_path / "vm-aaa.restored-20261203-010000"))
    assert asked == ["vm-aaa", "vm-aaa.restored-20261203-010000"]
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.drop_restored("/etc/vm-aaa.restored-20261203-010000")
    monkeypatch.setattr(vm_places, "_via", lambda op, here, **kw: (_ for _ in ()).throw(RuntimeError("busy")))
    vm_places.drop_after_delete("vm-aaa")  # logged, the delete goes on


def test_the_door_destroys_an_empty_zfs_dataset_by_its_name(monkeypatch, tmp_path):
    from backend.hardware.pal import generic_linux

    ran = []
    (tmp_path / "vm-empty").mkdir()
    monkeypatch.setattr(vm_places, "root", lambda: str(tmp_path))
    monkeypatch.setattr(vm_places, "kind", lambda p: "dataset")
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda p: "tank/vms/vm-empty")
    monkeypatch.setattr(re_, "run_tool", lambda cmd, timeout=600, **_kw: ran.append(cmd) or "")
    assert vm_places.drop_here("vm-empty")
    assert [c for c in ran if c[1] == "destroy"] == [["zfs", "destroy", "-r", "--", "tank/vms/vm-empty"]]
    monkeypatch.setattr(vm_places, "kind", lambda p: "folder")
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.drop_here("vm-empty")


# ---- the routes' other answers ----


def test_the_routes_refuse_and_answer(client, auth_headers, machines, monkeypatch, tmp_path):
    monkeypatch.setattr(plans, "availability", lambda: (True, ""))
    monkeypatch.setattr(plans, "SHOTS_DIR", str(tmp_path / "shots"))
    p = _plan(vms=["vm-aaa"])
    pid, h = p["id"], auth_headers
    missing = "0" * 12
    body = {"name": "N", "vms": ["vm-aaa"], "target": {"type": "local", "pool": "tank"}}
    assert client.post("/api/vms/backup-plans", json=body, headers=h).status_code == 400  # its own pool
    assert client.put(f"/api/vms/backup-plans/{missing}", json=body, headers=h).status_code == 404
    assert client.put(f"/api/vms/backup-plans/{pid}", json=body, headers=h).status_code == 400
    ok = client.put(f"/api/vms/backup-plans/{pid}", json={**body, "target": {"pool": "usb"}}, headers=h)
    assert ok.status_code == 200, ok.text
    assert client.delete(f"/api/vms/backup-plans/{missing}", headers=h).status_code == 404
    assert client.post(f"/api/vms/backup-plans/{missing}/run", headers=h).status_code == 404
    monkeypatch.setattr(plans, "run_async", lambda *a, **k: (_ for _ in ()).throw(plans.PlanRefused("busy")))
    assert client.post(f"/api/vms/backup-plans/{pid}/run", headers=h).status_code == 409
    monkeypatch.setattr(plans, "test_async", lambda *a, **k: (_ for _ in ()).throw(plans.PlanRefused("no copy")))
    assert client.post(f"/api/vms/backup-plans/{pid}/test", headers=h).status_code == 409
    monkeypatch.setattr(plans, "test_async", lambda *a, **k: {"job_id": "j2"})
    assert client.post(f"/api/vms/backup-plans/{pid}/test", headers=h).json()["job_id"] == "j2"
    assert client.get(f"/api/vms/backup-plans/{pid}/test-shot", headers=h).status_code == 404
    os.makedirs(plans.SHOTS_DIR)
    with open(plans.shot_path(pid), "wb") as f:
        f.write(b"\x89PNG")
    shot = client.get(f"/api/vms/backup-plans/{pid}/test-shot", headers=h)
    assert shot.status_code == 200 and shot.headers["content-type"] == "image/png"
    monkeypatch.setattr(plans, "copies", lambda plan_id, vm_id: [{"snapshot": "s1", "at": 1}])
    assert client.get(f"/api/vms/backup-plans/{pid}/copies?vm_id=vm-aaa", headers=h).json()["copies"][0]["at"] == 1
    monkeypatch.setattr(plans, "copies", lambda *a: (_ for _ in ()).throw(plans.PlanRefused("not in the plan")))
    assert client.get(f"/api/vms/backup-plans/{pid}/copies?vm_id=vm-bbb", headers=h).status_code == 400
    monkeypatch.setattr(plans, "copies", lambda *a: (_ for _ in ()).throw(RuntimeError("ssh: no route")))
    assert client.get(f"/api/vms/backup-plans/{pid}/copies?vm_id=vm-aaa", headers=h).status_code == 502
    restore = {"vm_id": "vm-aaa", "snapshot": "s1", "as_new": True, "name": "web-2"}
    monkeypatch.setattr(plans, "restore_async", lambda *a, **k: {"job_id": "j3"})
    assert client.post(f"/api/vms/backup-plans/{pid}/restore", json=restore, headers=h).json()["job_id"] == "j3"
    monkeypatch.setattr(plans, "restore_async", lambda *a, **k: (_ for _ in ()).throw(plans.PlanRefused("busy")))
    assert client.post(f"/api/vms/backup-plans/{pid}/restore", json=restore, headers=h).status_code == 409


def test_the_place_routes(client, auth_headers, machines, monkeypatch):
    h = auth_headers
    monkeypatch.setattr(
        vm_places,
        "state",
        lambda vm: {"kind": "folder", "own": False, "can_move": True, "why_not": "", "kept": "", "moving": False},
    )
    got = client.get("/api/vms/vm-aaa/place", headers=h).json()
    assert got["can_move"] and got["problems"] == []
    assert client.get("/api/vms/vm-zzz/place", headers=h).status_code == 404
    assert client.post("/api/vms/vm-zzz/place/move", headers=h).status_code == 404
    monkeypatch.setattr(vm_places, "convert", lambda vm, owner=None: {"job_id": "j4"})
    assert client.post("/api/vms/vm-aaa/place/move", headers=h).json()["job_id"] == "j4"
    monkeypatch.setattr(
        vm_places, "convert", lambda vm, owner=None: (_ for _ in ()).throw(vm_places.PlaceRefused("on"))
    )
    assert client.post("/api/vms/vm-aaa/place/move", headers=h).status_code == 409
