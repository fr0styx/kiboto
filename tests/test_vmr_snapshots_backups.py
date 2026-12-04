"""VMs rebuild: snapshots hold every disk and bring a live snapshot's memory back; a failed schedule is
shown and logged and goes with its machine; backups of a running machine come from a snapshot
while it runs on, as a job; every backup is listed and restores, also as a new machine."""

import asyncio
import json
import os
import shutil

import pytest

from backend.services import vm_backup, vm_qemu, vm_snapshots, vm_store
from tests.vmr_helpers import rec

# ---- snapshots ----


def _text(path, mode="r"):
    with open(path, mode) as f:
        return f.read()


class Img:
    def __init__(self, fail_on=None, has=()):
        self.calls, self.fail_on, self.has = [], fail_on, set(has)

    def __call__(self, cmd):
        self.calls.append(cmd[2:])
        if cmd[2] == "-l":
            return 0, "Snapshot list:\nID TAG VM SIZE DATE\n1 s1 0 B 2026-12-03 10:00:00\n", ""
        if self.fail_on and cmd[-1] == self.fail_on and cmd[2] == "-c":
            return 1, "", "no space"
        return 0, "", ""


def test_offline_snapshots_hold_every_disk(tmp_path):
    files = {n: tmp_path / n for n in ("disk.qcow2", "data.qcow2", "OVMF_VARS.qcow2")}
    for f in files.values():
        f.write_text("")
    img = Img()
    vm_snapshots.snapshot_images(
        "-c", "s1", str(files["disk.qcow2"]), str(files["OVMF_VARS.qcow2"]), img, [str(files["data.qcow2"])]
    )
    made = [c[-1].rsplit("/", 1)[-1] for c in img.calls if c[0] == "-c"]
    assert made == ["data.qcow2", "OVMF_VARS.qcow2", "disk.qcow2"]


def test_a_failed_snapshot_takes_back_the_parts_made(tmp_path):
    disk, data = tmp_path / "disk.qcow2", tmp_path / "data.qcow2"
    disk.write_text("")
    data.write_text("")
    img = Img(fail_on=str(disk))
    with pytest.raises(RuntimeError):
        vm_snapshots.snapshot_images("-c", "s1", str(disk), "", img, [str(data)])
    assert ["-d", "s1", str(data)] in img.calls


def test_going_back_puts_every_disk_back(tmp_path):
    disk, data = tmp_path / "disk.qcow2", tmp_path / "data.qcow2"
    disk.write_text("")
    data.write_text("")
    img = Img()
    vm_snapshots.snapshot_images("-a", "s1", str(disk), "", img, [str(data)])
    assert ["-a", "s1", str(disk)] in img.calls and ["-a", "s1", str(data)] in img.calls


def test_load_live_reports_errors():
    sent = []

    def qmp(vm_id, cmd, args, timeout):
        sent.append(args["command-line"])
        return {"return": "Error: snapshot not found"} if "gone" in args["command-line"] else {"return": ""}

    vm_snapshots.load_live("vm-x", "good", qmp)
    with pytest.raises(RuntimeError):
        vm_snapshots.load_live("vm-x", "gone", qmp)
    assert sent == ["loadvm good", "loadvm gone"]


def _machine(vm_id="vm-snap", **kw):
    vm = rec(vm_id, vm_id, **kw)
    vm_qemu._save_vms([vm])
    disk = vm_store.vm_file(vm_id, "disk.qcow2")
    os.makedirs(os.path.dirname(disk), exist_ok=True)
    open(disk, "w").close()
    return vm


def _meta(vm_id, name, mode):
    path = vm_store.vm_file(vm_id, "snapshots.json")
    with open(path, "w") as f:
        json.dump({name: {"id": name, "name": name, "mode": mode}}, f)


def test_live_snapshot_revert_while_running_restores_memory(client, auth_headers, monkeypatch):
    from backend.services import vm_host

    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)
    _machine()
    _meta("vm-snap", "live1", "live")
    assert client.post("/api/vms/vm-snap/action", json={"action": "start"}, headers=auth_headers).status_code == 200
    loaded, made = [], []
    monkeypatch.setattr(vm_snapshots, "load_live", lambda vm_id, name, qmp_fn=None: loaded.append(name))
    monkeypatch.setattr(
        vm_snapshots,
        "live_create_snapshot",
        lambda vm_id, name, **kw: made.append(name) or {"mode": "live", "quiesced": False},
    )
    res = client.post(
        "/api/vms/vm-snap/snapshots/live1/revert", json={"pre_revert_snapshot": True}, headers=auth_headers
    ).json()
    assert loaded == ["live1"] and res["memory_restored"] is True and res["memory_at_next_start"] is False
    assert made and made[0].startswith("before-revert-") and res["pre_revert_snapshot"] == made[0]
    client.post("/api/vms/vm-snap/action", json={"action": "force_off"}, headers=auth_headers)


def test_live_snapshot_revert_while_off_brings_memory_at_the_next_start(client, auth_headers, monkeypatch):
    import backend.api.vms as vms_api

    _machine("vm-off")
    _meta("vm-off", "live2", "live")
    steps = []

    async def fake_img(flag, name, disk, what, **kw):
        steps.append((flag, name, kw.get("extra")))

    monkeypatch.setattr(vms_api, "_qemu_img_snapshot", fake_img)
    res = client.post("/api/vms/vm-off/snapshots/live2/revert", headers=auth_headers).json()
    assert res["memory_at_next_start"] is True and steps[0][:2] == ("-a", "live2")
    stored = next(v for v in vm_qemu._load_vms() if v["id"] == "vm-off")
    assert stored["loadvm_next_start"] == "live2"
    detail = client.get("/api/vms/vm-off", headers=auth_headers).json()
    assert detail["boot"]["loadvm_next_start"] == "live2"


def test_schedule_view_and_failure_is_told(monkeypatch):
    told = []
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: told.append(a))
    vm_snapshots.save_schedule("vm-sch", enabled=True, cadence="hourly", keep=2)

    def boom(*a, **k):
        raise RuntimeError("disk full")

    vm_snapshots.run_due_schedules(
        now=10**10,
        vms_loader=lambda: [{"id": "vm-sch", "name": "lab"}],
        running_checker=lambda i: False,
        snapshot_fn=boom,
    )
    view = vm_snapshots.schedule_view("vm-sch")
    assert view["ok"] is False and view["text_key"] == "srv.vmx_sched_failed" and view["params"]["error"] == "disk full"
    assert told and "lab" in told[0][2]
    vm_snapshots.delete_schedule("vm-sch")


def test_deleting_a_machine_deletes_its_schedule(client, auth_headers):
    _machine("vm-del")
    vm_snapshots.save_schedule("vm-del", enabled=True)
    res = client.delete("/api/vms/vm-del", headers=auth_headers)
    assert res.status_code == 200
    assert "vm-del" not in vm_snapshots.list_schedules()


# ---- backups ----


class Qmp:
    def __init__(self):
        self.sent = []

    def __call__(self, vm_id, cmd, args=None, timeout=30.0):
        self.sent.append((cmd, (args or {}).get("device")))
        return {"return": {}}


def _copy(src, dst, fmt, **kw):
    if kw.get("on_progress"):
        kw["on_progress"](100.0)
    shutil.copyfile(src, dst)
    _copy.calls.append((os.path.basename(src), kw.get("snapshot"), kw.get("share")))


def _vm_with_disks(vm_id="vm-bk"):
    vm_dir = os.path.dirname(vm_store.vm_file(vm_id, "x"))
    os.makedirs(vm_dir, exist_ok=True)
    main, raw = os.path.join(vm_dir, "disk.qcow2"), os.path.join(vm_dir, "data.raw")
    for path, data in ((main, b"MAIN"), (raw, b"RAW")):
        with open(path, "wb") as f:
            f.write(data)
    return {
        "id": vm_id,
        "name": "bk",
        "state": "running",
        "disk_path": main,
        "secondary_disks": [{"name": "data", "path": raw, "format": "raw", "bus": "virtio"}],
        "ram_gb": 1,
        "vcpus": 1,
        "mac": "52:54:00:00:00:01",
        "bridge": "nat",
    }


@pytest.fixture(autouse=True)
def no_disk_listing(monkeypatch):
    """A backup first looks for snapshots a cut-off backup left: not in the test's fake disks."""
    monkeypatch.setattr(vm_backup, "_snapshot_names", lambda path: [])


def test_a_running_machine_is_copied_from_a_snapshot(tmp_path, monkeypatch):
    _copy.calls = []
    vm = _vm_with_disks()
    qmp, frozen = Qmp(), []

    def qga(vm_id, cmd, timeout=10.0):
        frozen.append(cmd)
        return {"return": 2} if cmd.endswith("freeze") else {"return": 2}

    record = vm_backup.make_backup(vm, "vbk_t1", str(tmp_path / "out"), "test", True, qmp=qmp, qga=qga, convert=_copy)
    assert frozen == ["guest-fsfreeze-freeze", "guest-fsfreeze-thaw"]
    assert qmp.sent[0] == ("blockdev-snapshot-internal-sync", "drive0")
    assert ("stop", None) in qmp.sent and ("cont", None) in qmp.sent  # only for the raw disk
    assert qmp.sent[-1] == ("blockdev-snapshot-delete-internal-sync", "drive0")
    assert _copy.calls[0][0] == "disk.qcow2" and _copy.calls[0][1].startswith("kb-backup-") and _copy.calls[0][2]
    assert record["consistency"] == "snapshot_frozen" and record["format"] == "folder"
    manifest = json.loads(_text(tmp_path / "out" / "manifest.json"))
    assert [d["file"] for d in manifest["disks"]] == ["disk.qcow2", "extra-0.raw"]


def test_a_stopped_machine_needs_no_monitor(tmp_path):
    _copy.calls = []
    vm = {**_vm_with_disks("vm-bk2"), "state": "stopped"}
    qmp = Qmp()
    record = vm_backup.make_backup(
        vm, "vbk_t2", str(tmp_path / "o2"), "test", False, qmp=qmp, qga=lambda *a, **k: {}, convert=_copy
    )
    assert qmp.sent == [] and record["consistency"] == "stopped"


def test_backup_job_restore_as_new_and_list_of_deleted_machines(client, auth_headers, monkeypatch):
    from backend.services import vm_tools

    monkeypatch.setattr(vm_tools, "convert", _copy)
    _copy.calls = []
    vm = {**_vm_with_disks("vm-job"), "state": "stopped"}
    vm_qemu._save_vms([vm])
    started = client.post("/api/vms/vm-job/backup", headers=auth_headers).json()
    assert started["status"] == "started"
    for _ in range(200):
        job = client.get(f"/api/vms/jobs/{started['job_id']}", headers=auth_headers).json()
        if job["status"] != "running":
            break
        asyncio.run(asyncio.sleep(0.02))
    assert job["status"] == "done", job
    vm_qemu._save_vms([])  # the machine is deleted
    listed = client.get("/api/vms/backups", headers=auth_headers).json()["backups"]
    mine = next(b for b in listed if b["id"] == started["backup_id"])
    assert mine["vm_exists"] is False and mine["restorable"] is True and mine["format"] == "folder"
    res = vm_backup.restore(started["backup_id"], as_new=True, name="bk-copy")
    new = next(v for v in vm_qemu._load_vms() if v["id"] == res["vm_id"])
    assert new["name"] == "bk-copy" and new["id"] != "vm-job" and new["mac"] != vm["mac"]
    assert new["disk_path"].endswith(os.path.join(res["vm_id"], "disk.qcow2"))
    assert _text(new["disk_path"], "rb") == b"MAIN"
    assert new["secondary_disks"][0]["path"].endswith("extra-0.raw")
    back = vm_backup.restore(started["backup_id"])  # the deleted machine itself comes back
    assert back["vm_id"] == "vm-job" and any(v["id"] == "vm-job" for v in vm_qemu._load_vms())
    with pytest.raises(vm_backup.RestoreRefused):
        vm_backup.restore(started["backup_id"], as_new=True, name="bk-copy")  # the name is taken now
    assert vm_backup.delete(started["backup_id"]) is True
    assert not os.path.exists(mine["filepath"])


def test_one_backup_at_a_time(monkeypatch):
    monkeypatch.setattr(vm_backup, "_RUNNING", {"vm-busy"})
    with pytest.raises(vm_backup.BackupBusy):
        vm_backup.start({"id": "vm-busy", "name": "b"})
