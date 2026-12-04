"""ADR 0015: scheduled machine backups to another pool or a second NAS. Copies are kept 7 daily /
4 weekly / 3 monthly on both sides; a running machine's files are frozen only for the snapshot;
plans wait for sleeping drives; a failed run or test is sent; a copy here is test-started hidden
and with no network once a month, a copy on another NAS only checked; machines get a dataset of
their own (new ones by themselves, existing ones on a person's yes)."""

import os
import threading
import time
from types import SimpleNamespace

import pytest

from backend.services import replication_engine as re_
from backend.services import vm_backup_plans as plans
from backend.services import vm_backup_test, vm_places, vm_qemu
from tests.test_b12b_replication import _job, _snaps, fakes  # noqa: F401  (the zfs/btrfs stand-ins)
from tests.vmr_helpers import rec

# ---- keeping 7 daily, 4 weekly, 3 monthly ----


def _stamped(day: str, hour: int = 1) -> str:
    return f"kiboto-repl-abcdef12-{day}-{hour:02d}0000"


def test_calendar_keep_holds_the_newest_of_each_day_week_and_month():
    days = [
        time.strftime("%Y%m%d", time.localtime(time.mktime((2026, 1, 1, 12, 0, 0, 0, 0, -1)) + d * 86400))
        for d in range(120)
    ]
    names = [_stamped(d, h) for d in days for h in (1, 13)]  # two copies a day for 120 days
    kept = re_.calendar_kept(names, {"daily": 7, "weekly": 4, "monthly": 3})
    newest = sorted(names)[-1]
    assert newest in kept
    assert all(n.endswith("-130000") for n in kept)  # the newest of each day, never the earlier one
    daily = sorted(names)[-14:][1::2]
    assert set(daily) <= kept  # the last 7 days
    months = {n.split("-")[3][:6] for n in kept}
    assert len(months) == 3  # nothing older than the third month back
    assert len(kept) <= 7 + 4 + 3


def test_prune_with_a_calendar_keep_never_drops_the_base():
    names = [_stamped(f"202611{d:02d}") for d in range(1, 29)]
    gone = re_._prune(names, {"daily": 2, "weekly": 0, "monthly": 0}, names[0])
    assert names[0] not in gone and names[-1] not in gone and names[-2] not in gone
    assert len(gone) == len(names) - 3


def test_a_keep_must_be_counts():
    with pytest.raises(ValueError):
        re_.validate(_job(keep={"daily": "7"}))
    with pytest.raises(ValueError):
        re_.validate(_job(keep={"daily": 0, "weekly": 0, "monthly": 0}))
    with pytest.raises(ValueError):
        re_.validate(_job(step="all"))
    re_.validate(_job(keep={"daily": 7, "weekly": 4, "monthly": 3}, step="send"))


# ---- a run in two steps: the snapshot alone, then the send ----


def test_zfs_snapshot_step_makes_a_snapshot_and_sends_nothing(fakes):  # noqa: F811
    made = re_.replicate(_job(step="snapshot"), fakes.adapter)
    assert made["bytes"] == 0 and made["snapshot"] in _snaps(fakes.state, "tank/family")
    assert not fakes.calls("ssh") and not any(c[1] in ("send", "receive") for c in fakes.calls("zfs"))
    sent = re_.replicate(_job(step="send", snapshot=made["snapshot"]), fakes.adapter)
    assert sent["snapshot"] == made["snapshot"] and _snaps(fakes.state, "backup/family") == [made["snapshot"]]


def test_send_step_takes_only_a_snapshot_of_its_own_that_is_here(fakes):  # noqa: F811
    for bogus in ("kiboto-repl-abcdef12-20261027-0100", "../x", "kiboto-repl-other123-20261027-010000"):
        with pytest.raises(re_.ReplicationError):
            re_.replicate(_job(step="send", snapshot=bogus), fakes.adapter)


def test_a_snapshot_never_sent_goes_at_the_next_snapshot_step(fakes, monkeypatch):  # noqa: F811
    stamps = iter(["20261027-010000", "20261027-020000", "20261027-030000"])
    monkeypatch.setattr(re_, "_stamp", lambda: next(stamps))
    first = re_.replicate(_job(step="snapshot"), fakes.adapter)["snapshot"]
    re_.replicate(_job(step="send", snapshot=first), fakes.adapter)
    lost = re_.replicate(_job(step="snapshot", last_snapshot=first), fakes.adapter)["snapshot"]  # its send failed
    again = re_.replicate(_job(step="snapshot", last_snapshot=first), fakes.adapter)["snapshot"]
    here = _snaps(fakes.state, "tank/family")
    assert lost not in here and first in here and again in here


def test_check_copy_compares_guids_and_pool_health(monkeypatch):
    said = {"tank/family@s1": "123", "backup/family@s1": "123"}

    def run(cmd, timeout=600):
        if cmd[:2] == ["zfs", "get"]:
            return said[cmd[-1]] + "\n"
        if cmd[:2] == ["zpool", "list"]:
            return "ONLINE\n"
        raise AssertionError(cmd)

    monkeypatch.setattr(re_, "_run", run)
    engine = re_._Zfs(_job(), re_._Side(_job()))
    assert engine.check_copy("s1") == {"ok": True, "same": True, "health": "ONLINE"}
    said["backup/family@s1"] = "999"
    assert engine.check_copy("s1")["ok"] is False


def test_btrfs_check_copy_reads_the_received_uuid(monkeypatch, tmp_path):
    def run(cmd, timeout=600):
        if cmd[:3] == ["btrfs", "subvolume", "show"]:
            if "/backup/" in cmd[-1]:
                return "\tUUID: \t\tbbb\n\tReceived UUID: \t\taaa\n"
            return "\tUUID: \t\taaa\n\tParent UUID: \t\t-\n"
        if cmd[:3] == ["btrfs", "device", "stats"]:
            return ""
        raise AssertionError(cmd)

    monkeypatch.setattr(re_, "_run", run)
    adapter = SimpleNamespace(get_pool_path=lambda p: str(tmp_path / p))
    (tmp_path / "data" / "family").mkdir(parents=True)
    job = _job(source_pool="data", target_pool="backup")
    assert re_._Btrfs(job, re_._Side(job), adapter).check_copy("s1")["ok"] is True


# ---- plans ----


@pytest.fixture
def machines(monkeypatch, tmp_path):
    root = tmp_path / "vms"
    vms = [rec("vm-aaa", "web"), rec("vm-bbb", "db")]
    for v in vms:
        (root / v["id"]).mkdir(parents=True)
        v["disk_path"] = str(root / v["id"] / "disk.qcow2")
        (root / v["id"] / "disk.qcow2").write_text("disk")
    monkeypatch.setattr(vm_places, "root", lambda: str(root))
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(root / vm_id))
    monkeypatch.setattr(vm_places, "kind", lambda path: "subvolume" if os.path.isdir(path) else "missing")
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: vms)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(plans, "source_pool_of_machines", lambda: "tank")
    monkeypatch.setattr(plans, "source_of", lambda vm_id: ("tank", f"vms/{vm_id}"))
    return SimpleNamespace(root=root, vms=vms)


def _plan(**kw):
    data = {"name": "Nightly", "vms": ["vm-aaa", "vm-bbb"], "target": {"type": "local", "pool": "usb"}}
    return plans.create({**data, **kw})


def test_a_new_plan_keeps_7_4_3_and_tests_monthly(machines):
    p = _plan()
    assert p["keep"] == {"daily": 7, "weekly": 4, "monthly": 3} and p["test"] == "monthly"
    assert set(p["machines"]) == {"vm-aaa", "vm-bbb"} and p["machines"]["vm-aaa"]["job_id"]
    job = plans.job_for(p, "vm-aaa")
    assert job["target_dataset"].startswith("kiboto-vm-aaa-") and job["keep"] == p["keep"]


def test_a_plan_refuses_its_own_pool_and_unknown_machines(machines):
    with pytest.raises(plans.PlanRefused):
        _plan(target={"type": "local", "pool": "tank"})
    with pytest.raises(plans.PlanRefused):
        _plan(vms=["vm-nope"])
    with pytest.raises(plans.PlanRefused):
        _plan(target={"type": "remote_ssh", "pool": "tank", "host": "bad host"})


def test_a_machine_with_a_disk_outside_its_folder_is_not_copied(machines, tmp_path):
    vm = {**machines.vms[0], "secondary_disks": [{"path": str(tmp_path / "elsewhere.qcow2")}]}
    assert "elsewhere.qcow2" in plans.machine_problems(vm)[0]
    assert plans.machine_problems({**machines.vms[0], "disk_base": "/x/base.qcow2"})


class Calls:
    def __init__(self, hang=None):
        self.seen, self.hang = [], hang

    def __call__(self, job):
        self.seen.append(dict(job))
        if job["step"] == "snapshot":
            if self.hang:
                self.hang.wait(5)
            return {"snapshot": re_._tag(job) + "20261203-010000", "bytes": 0}
        return {"snapshot": job["snapshot"], "bytes": 42}


def test_a_running_machine_is_frozen_only_for_the_snapshot(machines, monkeypatch):
    p = _plan()
    order = []
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(plans, "_freeze", lambda vm_id: order.append("freeze") or True)
    monkeypatch.setattr(plans, "_thaw", lambda vm_id: order.append("thaw") or True)
    calls = Calls()

    def call(job):
        order.append(job["step"])
        return calls(job)

    res = plans.back_up_machine(p, machines.vms[0], call)
    assert order == ["freeze", "snapshot", "thaw", "send"]
    assert res["how"] == "frozen" and res["bytes"] == 42
    assert calls.seen[1]["snapshot"] == res["snapshot"]
    assert os.path.isfile(machines.root / "vm-aaa" / plans.MACHINE_FILE)  # the definition travels with it


def test_a_snapshot_that_hangs_is_thawed_after_the_limit(machines, monkeypatch):
    p = _plan()
    release = threading.Event()
    thawed = []
    monkeypatch.setattr(plans, "FREEZE_MAX_S", 0.2)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(plans, "_freeze", lambda vm_id: True)
    monkeypatch.setattr(plans, "_thaw", lambda vm_id: thawed.append(time.monotonic()) or True)
    started = time.monotonic()
    threading.Timer(1.0, release.set).start()
    res = plans.back_up_machine(p, machines.vms[0], Calls(hang=release))
    assert thawed and thawed[0] - started < 0.9  # thawed before the snapshot step came back
    assert res["how"] == "crash"  # and the copy says it was not held still after all


def test_without_an_agent_the_copy_is_crash_consistent_and_says_so(machines, monkeypatch):
    p = _plan()
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(plans, "_freeze", lambda vm_id: False)
    thaws = []
    monkeypatch.setattr(plans, "_thaw", lambda vm_id: thaws.append(vm_id))
    assert plans.back_up_machine(p, machines.vms[0], Calls())["how"] == "crash" and not thaws


def test_a_failed_run_is_sent_once_a_day_per_plan_and_a_good_one_logged(machines, monkeypatch):
    p = _plan()
    sent = []
    from backend.services import notifications

    monkeypatch.setattr(notifications, "send_notification", lambda title, msg, **kw: sent.append((title, kw)))

    def call(job):
        if job["source_dataset"].endswith("vm-bbb"):
            raise re_.ReplicationError("receive failed: out of space")
        return Calls()(job)

    res = plans.run_plan(p["id"], call=call)
    assert res["status"] == "partly" and "out of space" in res["errors"]["vm-bbb"]
    title, kw = sent[-1]
    assert kw["dedup_key"] == f"vm-plan-{p['id']}" and kw["level"] == "warning"
    assert kw["text"]["title_key"] == "alert.vm_plan_failed.title"
    got = plans.get_plan(p["id"])
    assert got["last_status"] == "partly" and not got.get("last_ok")
    assert got["machines"]["vm-aaa"]["last_snapshot"] and got["machines"]["vm-bbb"]["last_error"]
    assert plans.run_plan(p["id"], call=Calls())["status"] == "ok"
    assert sent[-1][1].get("deliver") is False and plans.get_plan(p["id"])["last_ok"]


def test_the_folder_kept_from_a_move_goes_after_the_first_good_backup(machines, monkeypatch):
    kept = machines.root / "vm-aaa.before-subvolume-20261203-010000"
    kept.mkdir()
    machines.vms[0]["place_kept"] = str(kept)
    dropped = []
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, f, drop=(): dropped.append((vm_id, drop)))
    p = _plan(vms=["vm-aaa"])
    plans.run_plan(p["id"], call=Calls())
    assert not kept.exists() and ("vm-aaa", ("place_kept",)) in dropped


def test_plans_run_at_their_hour_and_wait_for_sleeping_drives(machines, monkeypatch):
    from backend.services import sleep_wait

    p = _plan(hour=3)
    at3 = time.mktime((2026, 12, 3, 3, 0, 0, 0, 0, -1))
    asleep = []
    monkeypatch.setattr(sleep_wait, "path_asleep", lambda path: bool(asleep))
    monkeypatch.setattr(sleep_wait, "pool_path", lambda pool: f"/pools/{pool}")
    assert not plans.due(p, at3 - 3600)
    asleep.append(1)
    assert not plans.due(p, at3) and sleep_wait.waiting(f"vm_plan:{p['id']}")
    asleep.clear()
    assert plans.due(p, at3 + 600)  # the drives woke: it goes at the next look
    sleep_wait.done_waiting(f"vm_plan:{p['id']}")


def test_overdue_plans_reach_the_backup_watch_and_the_protection_list(machines):
    from backend.services import backup_watch, protection_jobs

    p = _plan()
    plans._set(p["id"], last_status="failed", last_error="boom")
    late = [b for b in backup_watch.overdue_backups() if b["kind"] == "vm_plan"]
    assert late and late[0]["id"] == p["id"]
    rows = protection_jobs._vm_plans({("vm_plan", p["id"]): late[0]})
    assert rows[0]["kind"] == "backup" and rows[0]["status"] == "failed"


# ---- test starts ----


def test_a_copy_here_is_test_started_and_one_elsewhere_only_checked(machines, monkeypatch):
    p = _plan(vms=["vm-aaa"])
    plans.run_plan(p["id"], call=Calls())
    started, checked = [], []
    monkeypatch.setattr(
        vm_backup_test, "start_copy", lambda *a: started.append(a) or {"result": "passed", "said": "ok"}
    )
    monkeypatch.setattr(
        vm_backup_test, "check_copy", lambda *a: checked.append(a) or {"result": "passed", "said": "ok"}
    )
    rec1 = plans.test_plan(p["id"])
    assert started and not checked and rec1["how"] == "start" and rec1["vm_id"] == "vm-aaa"
    plans._set(p["id"], target={"type": "remote_ssh", "pool": "tank", "host": "nas2", "user": "root", "port": 22})
    job = {"target_type": "remote_ssh", "target_host": "nas2", "target_port": 22, "target_user": "root"}
    monkeypatch.setattr(
        re_, "get_replication_engine", lambda: SimpleNamespace(list_jobs=lambda: [{**job, "target_pool": "tank"}])
    )
    rec2 = plans.test_plan(p["id"])
    assert checked and rec2["how"] == "integrity"
    assert not plans.test_due(plans.get_plan(p["id"]), time.time())


def test_a_failed_test_is_sent(machines, monkeypatch):
    p = _plan(vms=["vm-aaa"])
    plans.run_plan(p["id"], call=Calls())
    sent = []
    from backend.services import notifications

    monkeypatch.setattr(notifications, "send_notification", lambda title, msg, **kw: sent.append(kw))
    monkeypatch.setattr(vm_backup_test, "start_copy", lambda *a: {"result": "failed", "said": "no boot"})
    plans.test_plan(p["id"])
    assert sent[-1]["text"]["title_key"] == "alert.vm_plan_test_failed.title"


def test_the_hidden_machine_has_no_network_and_writes_only_overlays(tmp_path, monkeypatch):
    copy, scratch, old = tmp_path / "copy", tmp_path / "scratch", "/pool/vms/vm-aaa"
    copy.mkdir()
    scratch.mkdir()
    (copy / "disk.qcow2").write_text("d")
    (copy / "data.raw").write_text("d")
    made = []
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda argv, timeout=0: made.append(argv) or "")
    cfg = rec(
        "vm-aaa", "web", disk_path=f"{old}/disk.qcow2", secondary_disks=[{"path": f"{old}/data.raw", "format": "raw"}],
        usb_passthrough=[{"vendor_id": "1234", "product_id": "5678"}], pci_passthrough=[{"slot": "0000:01:00.0"}],
        host_shares=[{"host_path": "/mnt/x"}], bridge="br0",
    )  # fmt: skip
    argv = vm_backup_test.argv_for(cfg, old, str(copy), str(scratch), "kbtest-vm-aaa", kvm=False)
    joined = " ".join(argv)
    assert "-nic none" in joined and "-netdev" not in joined
    assert "usb-host" not in joined and "vfio" not in joined and "9p" not in joined
    assert str(copy) not in joined  # the copy itself is never given to QEMU to write
    backings = [a[a.index("-b") + 1] for a in made]
    assert backings == [str(copy / "disk.qcow2"), str(copy / "data.raw")]
    assert [a[a.index("-F") + 1] for a in made] == ["qcow2", "raw"]


def test_a_disk_outside_the_copy_is_refused(tmp_path):
    with pytest.raises(ValueError):
        vm_backup_test.disks_in_copy({"disk_path": "/etc/passwd"}, "/pool/vms/vm-aaa", str(tmp_path))


@pytest.mark.parametrize(
    ("agent", "screens", "alive", "result"),
    [
        (True, [b"a"], True, "passed"),
        (False, [b"firmware", b"login"], True, "passed"),
        (False, [b"same", b"same"], True, "failed"),
        (False, [b"x"], False, "failed"),
    ],
)
def test_watch_passes_on_the_agent_or_a_changed_screen(monkeypatch, tmp_path, agent, screens, alive, result):
    shots = iter(screens + screens[-1:] * 5)
    monkeypatch.setattr(vm_backup_test, "TICK_S", 0.01)
    monkeypatch.setattr(vm_backup_test, "FIRST_SHOT_S", 0.0)
    monkeypatch.setattr(vm_backup_test, "_agent_answers", lambda tid: agent)
    monkeypatch.setattr(vm_backup_test, "_shot", lambda tid, scratch: next(shots))
    monkeypatch.setattr(vm_backup_test, "_status", lambda tid: "running")
    res, _ = vm_backup_test.watch("kbtest-x", str(tmp_path), lambda: alive, wait_s=0.05)
    assert res["result"] == result


def test_a_test_start_without_memory_is_skipped_and_the_copy_closed(monkeypatch, tmp_path):
    copy = tmp_path / "copy"
    copy.mkdir()
    import json

    (copy / plans.MACHINE_FILE).write_text(
        json.dumps({"vm": rec("vm-aaa", "web", ram_gb=64), "vm_dir": "/p/vms/vm-aaa"})
    )
    ops = []

    def repl(op, job, **kw):
        ops.append(op)
        return str(copy) if op == "replication.open_copy" else True

    monkeypatch.setattr(vm_backup_test, "_room_for", lambda cfg: "Skipped: not enough memory.")
    res = vm_backup_test.start_copy({}, "s1", {"id": "vm-aaa"}, str(tmp_path / "shot.png"), repl)
    assert res["result"] == "skipped" and ops == ["replication.open_copy", "replication.close_copy"]


def test_an_integrity_check_says_what_is_wrong():
    assert vm_backup_test.check_copy({}, "s1", lambda *a, **k: {"same": True, "ok": True})["result"] == "passed"
    assert "not the one" in vm_backup_test.check_copy({}, "s1", lambda *a, **k: {"same": False, "ok": False})["said"]
    bad = vm_backup_test.check_copy({}, "s1", lambda *a, **k: {"same": True, "ok": False, "health": "DEGRADED"})
    assert bad["result"] == "failed" and "DEGRADED" in bad["said"]


# ---- a machine's own dataset ----


def test_a_new_machine_gets_its_own_dataset_on_kiboto_os(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(tmp_path / vm_id))
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(vm_places, "_via", lambda op, here, **kw: asked.append((op, kw)) or "subvolume")
    vm_places.make_own("vm-new")
    assert asked == [("vm.place_make", {"vm_id": "vm-new"})] and (tmp_path / "vm-new").is_dir()
    monkeypatch.setattr(vm_places, "managed", lambda: False)
    asked.clear()
    vm_places.make_own("vm-other")
    assert not asked and (tmp_path / "vm-other").is_dir()


def test_machines_on_the_system_disk_never_get_a_dataset(monkeypatch, tmp_path):
    from backend.hardware.pal import system_disk

    monkeypatch.setattr(system_disk, "applies", lambda: True)
    monkeypatch.setattr(vm_places, "root", lambda: str(tmp_path / "vms"))
    monkeypatch.setattr(system_disk, "on_it", lambda path: True)  # no pool yet: the system disk
    assert not vm_places.managed()
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(tmp_path / "vms" / vm_id))
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.make_here("vm-sys")  # the door refuses too, whoever asks
    monkeypatch.setattr(system_disk, "on_it", lambda path: False)
    assert vm_places.managed()


def test_an_existing_machine_moves_only_when_off_and_asked(monkeypatch, tmp_path):
    (tmp_path / "vm-old").mkdir()
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(tmp_path / vm_id))
    monkeypatch.setattr(vm_places, "kind", lambda path: "folder")
    monkeypatch.setattr(vm_places, "_why_not", lambda path: "")
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.convert({"id": "vm-old", "name": "old"})
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    gate = threading.Event()
    monkeypatch.setattr(vm_places, "_via", lambda op, here, **kw: gate.wait(5) and {"kept": "/k"})
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a, **k: None)
    vm_places.convert({"id": "vm-old", "name": "old"})
    try:
        assert vm_places.busy("vm-old")
        ok, said = vm_qemu._start_qemu({"id": "vm-old", "name": "old"}, 5901)
        assert not ok and "moved" in said  # no empty disk made where the copy goes
    finally:
        gate.set()
    for _ in range(100):
        if not vm_places.busy("vm-old"):
            break
        time.sleep(0.02)
    assert not vm_places.busy("vm-old")


def test_the_door_removes_only_an_empty_machine_dataset_or_a_copy_brought_back(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(vm_places, "root", lambda: str(tmp_path))
    monkeypatch.setattr(vm_places, "kind", lambda path: "subvolume")
    monkeypatch.setattr(re_, "run_tool", lambda cmd, timeout=600: ran.append(cmd) or "")
    (tmp_path / "vm-full").mkdir()
    (tmp_path / "vm-full" / "disk.qcow2").write_text("x")
    (tmp_path / "vm-empty").mkdir()
    (tmp_path / "vm-a.restored-20261203-010000").mkdir()
    for bad in ("vm-full", "../etc", "vm-a.before-subvolume-20261203-010000", "vm-a.restored-x"):
        with pytest.raises(ValueError):
            vm_places.drop_here(bad)
    assert vm_places.drop_here("vm-empty") and vm_places.drop_here("vm-a.restored-20261203-010000")
    assert [c[-1] for c in ran] == [str(tmp_path / "vm-empty"), str(tmp_path / "vm-a.restored-20261203-010000")]


# ---- the page's routes ----


def test_plan_routes(client, auth_headers, machines, monkeypatch):
    monkeypatch.setattr(plans, "availability", lambda: (True, ""))
    monkeypatch.setattr(plans, "targets", lambda: {"pools": [{"id": "usb"}], "remotes": [], "machines_pool": "tank"})
    body = {"name": "Nightly", "vms": ["vm-aaa"], "target": {"type": "local", "pool": "usb"}}
    made = client.post("/api/vms/backup-plans", json=body, headers=auth_headers)
    assert made.status_code == 200, made.text
    pid = made.json()["plan"]["id"]
    listed = client.get("/api/vms/backup-plans", headers=auth_headers).json()
    assert listed["available"] and listed["plans"][0]["machines"][0]["name"] == "web"
    assert "job_id" not in listed["plans"][0]["machines"][0]  # replication's own ids stay inside
    started = []
    monkeypatch.setattr(plans, "run_async", lambda plan_id, owner=None: started.append(plan_id) or {"job_id": "j1"})
    assert client.post(f"/api/vms/backup-plans/{pid}/run", headers=auth_headers).json()["job_id"] == "j1"
    bad = client.put(f"/api/vms/backup-plans/{pid}", json={**body, "schedule": "hourly"}, headers=auth_headers)
    assert bad.status_code == 422
    assert client.delete(f"/api/vms/backup-plans/{pid}", headers=auth_headers).json()["status"] == "deleted"
    assert client.get("/api/vms/backup-plans/abc/copies?vm_id=vm-aaa", headers=auth_headers).status_code == 422


def test_plans_say_why_not_off_kiboto_os(client, auth_headers):
    listed = client.get("/api/vms/backup-plans", headers=auth_headers).json()
    assert listed["available"] is False and "Kiboto OS" in listed["why_not"]
    body = {"name": "N", "vms": ["vm-x"], "target": {"type": "local", "pool": "usb"}}
    assert client.post("/api/vms/backup-plans", json=body, headers=auth_headers).status_code == 409


@pytest.mark.real_confirmations
def test_restoring_from_a_plan_asks_first(client, auth_headers, machines, monkeypatch):
    monkeypatch.setattr(plans, "availability", lambda: (True, ""))
    p = _plan(vms=["vm-aaa"])
    res = client.post(
        f"/api/vms/backup-plans/{p['id']}/restore", json={"vm_id": "vm-aaa", "snapshot": "s1"}, headers=auth_headers
    )
    assert res.status_code == 428
