"""OS10-APPSVM-5 (b): a linked copy of a machine in a dataset or subvolume of its own is made by the
storage (vm_places.link: a ZFS clone of a snapshot, or a btrfs snapshot). Its disks come along in
place; a disk outside the machine's folder is copied as for a full clone; the original and the ZFS
snapshot are not deleted while a copy uses them; a refusal or failure leaves no folder behind."""

import os
import shutil
import time

import pytest

from backend.services import replication_engine, vm_clone, vm_places, vm_qemu, vm_store, vm_tools
from tests.vmr_helpers import rec


def _text(path):
    with open(path) as f:
        return f.read()


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def _top():
    return os.path.dirname(os.path.dirname(vm_store.vm_file("vm-lsrc", "x")))


@pytest.fixture
def storage(monkeypatch):
    """A source machine in its own dataset; vm_places.link copies its folder the way a clone would."""
    vm_dir = os.path.dirname(vm_store.vm_file("vm-lsrc", "x"))
    shutil.rmtree(vm_dir, ignore_errors=True)
    _write(os.path.join(vm_dir, "disk.img"), "SYSTEM")
    _write(os.path.join(vm_dir, "extra-0.qcow2"), "INSIDE")
    _write(os.path.join(vm_dir, "OVMF_VARS.fd"), "VARS")
    made, made_own, converted = [], [], []

    def link(vm_id, new_id, **_kw):
        made.append((vm_id, new_id))
        shutil.copytree(os.path.dirname(vm_store.vm_file(vm_id, "x")), os.path.dirname(vm_store.vm_file(new_id, "x")))
        return {"kind": "dataset", "snapshot": f"tank/vms/{vm_id}@kiboto-linked-{new_id}"}

    def convert(src, dst, fmt="qcow2", **kw):
        converted.append((os.path.basename(src), os.path.basename(dst)))
        shutil.copyfile(src, dst)

    monkeypatch.setattr(vm_places, "can_link", lambda vm_id, **_kw: True)
    monkeypatch.setattr(vm_places, "link", link)
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id, **_kw: made_own.append(vm_id))
    monkeypatch.setattr(vm_tools, "convert", convert)
    monkeypatch.setattr(vm_tools, "image_info", lambda path, runner=None, **_kw: {"format": "qcow2"})
    disks = [{"name": "in", "path": os.path.join(vm_dir, "extra-0.qcow2"), "format": "qcow2", "bus": "virtio"}]
    vm = rec("vm-lsrc", "lsrc", disk_path=os.path.join(vm_dir, "disk.img"), disk_format="raw", secondary_disks=disks)
    vm_qemu._save_vms([vm])
    return {"vm": vm, "made": made, "made_own": made_own, "converted": converted, "dir": vm_dir}


def _saved(new):
    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([*vm_qemu.load_vms(), new])


def _wait(job_id):
    from backend.services.jobs import job_manager

    for _ in range(500):
        hit = next((j for j in job_manager.list(everyone=True)["history"] if j["id"] == job_id), None)
        if hit:
            return hit
        time.sleep(0.01)
    raise AssertionError("the job did not end")


def test_the_storage_makes_the_copy_and_its_disks_stay_as_they_are(storage):
    src = storage["vm"]
    res = vm_clone.clone(src, vm_qemu.load_vms(), "lcopy1", True, False, None, _saved)
    assert res["job_id"] is None and storage["made"] == [("vm-lsrc", res["vm_id"])] and storage["made_own"] == []
    new = next(v for v in vm_qemu.load_vms() if v["id"] == res["vm_id"])
    new_dir = os.path.dirname(vm_store.vm_file(res["vm_id"], "x"))
    assert new["disk_path"] == os.path.join(new_dir, "disk.img") and new["disk_format"] == "raw"
    assert _text(new["disk_path"]) == "SYSTEM" and _text(new["secondary_disks"][0]["path"]) == "INSIDE"
    assert new["secondary_disks"][0]["path"] == os.path.join(new_dir, "extra-0.qcow2")
    assert new["place_link"] == f"tank/vms/vm-lsrc@kiboto-linked-{res['vm_id']}"
    assert "disk_base" not in new and "linked_clone" not in new and storage["converted"] == []


def test_a_disk_outside_the_machines_folder_is_copied_in_a_job(storage, tmp_path):
    src = storage["vm"]
    outside = tmp_path / "share" / "data.qcow2"
    _write(str(outside), "OUTSIDE")
    src["secondary_disks"] = [*src["secondary_disks"], {"name": "out", "path": str(outside), "format": "qcow2"}]
    res = vm_clone.clone(src, [src], "lcopy2", True, False, None, _saved)
    assert _wait(res["job_id"])["status"] == "done"
    new = next(v for v in vm_qemu.load_vms() if v["id"] == res["vm_id"])
    assert storage["converted"] == [("data.qcow2", "extra-1.qcow2")]
    assert _text(new["secondary_disks"][1]["path"]) == "OUTSIDE"
    assert os.path.dirname(new["secondary_disks"][1]["path"]) == os.path.dirname(new["disk_path"])


def test_a_name_that_came_with_the_copy_is_not_overwritten(storage, tmp_path):
    src = storage["vm"]
    outside = tmp_path / "share2" / "x.qcow2"
    _write(str(outside), "OUTSIDE")
    # index 0 is outside now, and the copy already holds extra-0.qcow2 (the inside disk, index 1)
    src["secondary_disks"] = [{"name": "out", "path": str(outside), "format": "qcow2"}, *src["secondary_disks"]]
    res = vm_clone.clone(src, [src], "lcopy7", True, False, None, _saved)
    assert _wait(res["job_id"])["status"] == "done"
    new = next(v for v in vm_qemu.load_vms() if v["id"] == res["vm_id"])
    assert os.path.basename(new["secondary_disks"][0]["path"]) == "extra-0-copy.qcow2"
    assert _text(new["secondary_disks"][1]["path"]) == "INSIDE"


def test_a_system_disk_outside_the_folder_is_refused_before_anything_is_made(storage, tmp_path):
    src = {**storage["vm"], "disk_path": str(tmp_path / "elsewhere.img")}
    _write(src["disk_path"], "X")
    before = set(os.listdir(_top()))
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.clone(src, [src], "lcopy3", True, False, None, _saved)
    assert e.value.text_key == "srv.vmx_linked_place" and storage["made"] == []
    assert set(os.listdir(_top())) == before


def test_a_failed_storage_copy_is_said_and_saves_nothing(storage, monkeypatch):
    def refuse(vm_id, new_id, **_kw):
        raise RuntimeError("cannot create snapshot: out of space")

    monkeypatch.setattr(vm_places, "link", refuse)
    before = set(os.listdir(_top()))
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone.clone(storage["vm"], [storage["vm"]], "lcopy4", True, False, None, _saved)
    assert e.value.text_key == "srv.vmx_vm_clone_failed" and "out of space" in e.value.params["error"]
    assert [v["id"] for v in vm_qemu.load_vms()] == ["vm-lsrc"] and set(os.listdir(_top())) == before


def test_a_copy_of_a_copy_does_not_take_its_snapshot_over(storage, monkeypatch):
    monkeypatch.setattr(vm_places, "can_link", lambda vm_id, **_kw: False)
    folder = lambda vm_id, **_kw: os.makedirs(os.path.dirname(vm_store.vm_file(vm_id, "x")), exist_ok=True)  # noqa: E731
    monkeypatch.setattr(vm_places, "make_own", folder)
    src = {**storage["vm"], "place_link": "tank/vms/vm-old@kiboto-linked-vm-lsrc", "disk_format": "qcow2"}
    res = vm_clone.clone(src, [src], "lcopy5", False, False, None, _saved)
    assert _wait(res["job_id"])["status"] == "done"
    new = next(v for v in vm_qemu.load_vms() if v["id"] == res["vm_id"])
    assert "place_link" not in new


def test_a_failed_copy_job_drops_its_emptied_dataset(monkeypatch):
    dropped = []
    monkeypatch.setattr(vm_places, "drop_after_delete", lambda vm_id, **_kw: dropped.append(vm_id))
    vm_clone._forget_new("vm-gone1")
    assert dropped == ["vm-gone1"]


# ---- the door's side: vm_places.link_here and drop_here ----


@pytest.fixture
def door(monkeypatch, tmp_path):
    from backend.hardware.pal import generic_linux

    root = type(tmp_path)(os.path.realpath(tmp_path)) / "vms"
    (root / "vm-a").mkdir(parents=True)
    calls = []
    kinds = {str(root / "vm-a"): "dataset"}

    def run_tool(cmd, timeout=600, **_kw):
        calls.append(cmd)
        if cmd[:2] == ["zfs", "clone"] or cmd[:3] == ["btrfs", "subvolume", "snapshot"]:
            dst = root / "vm-b"
            dst.mkdir()
            for name in ("disk.qcow2", "qemu.pid", "qemu.log", "kiboto-machine.json", "mon.sock"):
                (dst / name).write_text(name)
            (dst / "tpm").mkdir()
            (dst / "tpm" / "swtpm.sock").write_text("s")
            (dst / "tpm" / "tpm2-00.permall").write_text("state")
        return ""

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    monkeypatch.setattr(vm_places, "root", lambda: str(root))
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(root / vm_id))
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(vm_places, "kind", lambda path: kinds.get(str(path), "missing"))
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "vm-a"}])
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id, **_kw: False)
    datasets = {str(root): "tank/vms", str(root / "vm-a"): "tank/vms/vm-a", str(root / "vm-b"): "tank/vms/vm-b"}
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path, *a, **_kw: datasets.get(str(path), ""))
    return {"root": root, "calls": calls, "kinds": kinds}


def test_zfs_snapshots_and_clones_and_tidies_the_copy(door):
    res = vm_places.link_here("vm-a", "vm-b")
    assert door["calls"] == [
        ["zfs", "snapshot", "--", "tank/vms/vm-a@kiboto-linked-vm-b"],
        ["zfs", "clone", "--", "tank/vms/vm-a@kiboto-linked-vm-b", "tank/vms/vm-b"],
    ]
    assert res["snapshot"] == "tank/vms/vm-a@kiboto-linked-vm-b"
    left = sorted(os.listdir(door["root"] / "vm-b"))
    assert left == ["disk.qcow2", "tpm"] and os.listdir(door["root"] / "vm-b" / "tpm") == ["tpm2-00.permall"]


def test_btrfs_takes_a_writable_snapshot_with_no_snapshot_to_keep(door):
    door["kinds"][str(door["root"] / "vm-a")] = "subvolume"
    res = vm_places.link_here("vm-a", "vm-b")
    src, dst = str(door["root"] / "vm-a"), str(door["root"] / "vm-b")
    assert door["calls"] == [["btrfs", "subvolume", "snapshot", "--", src, dst]] and res["snapshot"] == ""


def test_a_clone_that_fails_takes_its_snapshot_away(door, monkeypatch):
    def run_tool(cmd, timeout=600, **_kw):
        door["calls"].append(cmd)
        if cmd[1] == "clone":
            raise replication_engine.ReplicationError("out of space")
        return ""

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    with pytest.raises(replication_engine.ReplicationError):
        vm_places.link_here("vm-a", "vm-b")
    assert door["calls"][-1] == ["zfs", "destroy", "--", "tank/vms/vm-a@kiboto-linked-vm-b"]
    assert not (door["root"] / "vm-b").exists()


def test_a_clone_made_but_not_mounted_goes_with_its_snapshot(door, monkeypatch):
    snap = "tank/vms/vm-a@kiboto-linked-vm-b"

    def run_tool(cmd, timeout=600, **_kw):
        door["calls"].append(cmd)
        if cmd[1] == "clone":
            raise replication_engine.ReplicationError("filesystem successfully created, but not mounted")
        return snap + "\n" if cmd[:2] == ["zfs", "get"] else ""

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    with pytest.raises(replication_engine.ReplicationError):
        vm_places.link_here("vm-a", "vm-b")
    assert [c for c in door["calls"] if c[:2] == ["zfs", "destroy"]] == [
        ["zfs", "destroy", "--", "tank/vms/vm-b"],
        ["zfs", "destroy", "--", snap],
    ]


def test_a_failed_clone_never_destroys_a_dataset_it_did_not_make(door, monkeypatch):
    def run_tool(cmd, timeout=600, **_kw):
        door["calls"].append(cmd)
        if cmd[1] == "clone":
            raise replication_engine.ReplicationError("dataset already exists")
        return "-\n" if cmd[:2] == ["zfs", "get"] else ""

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    with pytest.raises(replication_engine.ReplicationError):
        vm_places.link_here("vm-a", "vm-b")
    assert [c for c in door["calls"] if c[:2] == ["zfs", "destroy"]] == [
        ["zfs", "destroy", "--", "tank/vms/vm-a@kiboto-linked-vm-b"]
    ]


@pytest.mark.parametrize(
    "case",
    ["running", "unknown", "same", "unmanaged", "there", "folder", "foreign"],
)
def test_the_door_checks_again(door, monkeypatch, case):
    from backend.hardware.pal import generic_linux

    new_id = "vm-a" if case == "same" else "vm-b"
    src = "vm-x" if case == "unknown" else "vm-a"
    if case == "running":
        monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id, **_kw: True)
    if case == "unmanaged":
        monkeypatch.setattr(vm_places, "managed", lambda: False)
    if case == "there":
        (door["root"] / "vm-b").mkdir()
    if case == "folder":
        door["kinds"][str(door["root"] / "vm-a")] = "folder"
    if case == "foreign":
        monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path, *a, **_kw: "other/x")
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.link_here(src, new_id)
    assert door["calls"] == []


def test_dropping_a_linked_copy_drops_its_snapshot(door, monkeypatch):
    door["kinds"][str(door["root"] / "vm-b")] = "dataset"
    (door["root"] / "vm-b").mkdir()

    def run_tool(cmd, timeout=600, **_kw):
        door["calls"].append(cmd)
        return "tank/vms/vm-a@kiboto-linked-vm-b\n" if cmd[:2] == ["zfs", "get"] else ""

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    assert vm_places.drop_here("vm-b") is True
    assert door["calls"][1:] == [
        ["zfs", "destroy", "-r", "--", "tank/vms/vm-b"],
        ["zfs", "destroy", "--", "tank/vms/vm-a@kiboto-linked-vm-b"],
    ]


@pytest.mark.parametrize("origin", ["-", "tank/vms/vm-a@kiboto-repl-1234", "other/vm-a@kiboto-linked-vm-b"])
def test_dropping_any_other_dataset_leaves_snapshots_alone(door, monkeypatch, origin):
    door["kinds"][str(door["root"] / "vm-b")] = "dataset"
    (door["root"] / "vm-b").mkdir()

    def run_tool(cmd, timeout=600, **_kw):
        door["calls"].append(cmd)
        return origin if cmd[:2] == ["zfs", "get"] else ""

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    vm_places.drop_here("vm-b")
    assert [c for c in door["calls"] if c[:2] == ["zfs", "destroy"]] == [
        ["zfs", "destroy", "-r", "--", "tank/vms/vm-b"]
    ]


def test_a_snapshot_that_will_not_go_is_only_logged(door, monkeypatch):
    door["kinds"][str(door["root"] / "vm-b")] = "dataset"
    (door["root"] / "vm-b").mkdir()

    def run_tool(cmd, timeout=600, **_kw):
        if cmd[:2] == ["zfs", "get"]:
            return "tank/vms/vm-a@kiboto-linked-vm-b"
        if cmd[:3] == ["zfs", "destroy", "--"]:
            raise replication_engine.ReplicationError("busy")
        return ""

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    assert vm_places.drop_here("vm-b") is True


def test_origin_unreadable_means_none(monkeypatch):
    def run_tool(cmd, timeout=600, **_kw):
        raise replication_engine.ReplicationError("no such dataset")

    monkeypatch.setattr(replication_engine, "run_tool", run_tool)
    assert vm_places._origin("tank/vms/vm-b") == ""


# ---- what holds the original and its snapshot ----


VMS = [
    {"id": "vm-a", "name": "base"},
    {"id": "vm-b", "name": "copy-one", "cloned_from": "vm-a", "place_link": "tank/vms/vm-a@kiboto-linked-vm-b"},
    {"id": "vm-c", "name": "full-copy", "cloned_from": "vm-a"},
    {"id": "vm-d", "name": "btrfs-copy", "cloned_from": "vm-a"},
]


def test_the_copies_that_hold_a_machine_are_named():
    assert vm_places.linked_copies("vm-a", VMS) == ["copy-one"]
    assert vm_places.linked_copies("vm-b", VMS) == []


def test_the_copies_that_hold_a_snapshot_are_named():
    assert vm_places.copies_using_snapshot("tank/vms/vm-a@kiboto-linked-vm-b", VMS) == ["copy-one"]
    assert vm_places.copies_using_snapshot("tank/vms/vm-a@kiboto-repl-1", VMS) == []
    assert vm_places.copies_using_snapshot("tank/vms/vm-a@kiboto-linked-vm-zz", VMS) == []


def test_copies_using_snapshot_reads_the_machines_itself(monkeypatch):
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: VMS)
    assert vm_places.copies_using_snapshot("tank/vms/vm-a@kiboto-linked-vm-b") == ["copy-one"]


def test_deleting_the_original_is_held_while_a_copy_needs_it(monkeypatch):
    from backend.api import vms as vms_api

    held = vms_api.delete_hold(VMS[0], VMS)
    assert "copy-one" in held and "Delete those copies first" in held
    assert vms_api.delete_hold(VMS[1], VMS) == ""


def test_the_pools_snapshot_list_will_not_delete_a_copys_snapshot(monkeypatch):
    from fastapi import HTTPException

    from backend.api import storage as storage_api
    from backend.hardware.pal import zfs_snapshots

    monkeypatch.setattr(storage_api, "_require_manageable_pool_adapter", lambda: None)
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: VMS)
    monkeypatch.setattr(zfs_snapshots, "destroy_snapshot", lambda *a, **_kw: pytest.fail("deleted"))
    req = storage_api.ZfsSnapshotDeleteRequest(snapshot="tank/vms/vm-a@kiboto-linked-vm-b")
    with pytest.raises(HTTPException) as e:
        storage_api.delete_zfs_pool_snapshot("tank", req, None, None)
    assert e.value.status_code == 409 and "copy-one" in str(e.value.detail)


def test_can_link_needs_a_managed_pool_and_an_own_dataset(monkeypatch):
    monkeypatch.setattr(vm_places, "managed", lambda: False)
    assert vm_places.can_link("vm-a") is False
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(vm_places, "kind", lambda path: "subvolume")
    assert vm_places.can_link("vm-a") is True


def test_link_goes_through_the_door(monkeypatch):
    asked = []
    monkeypatch.setattr(vm_places, "_via", lambda op, here, **kw: asked.append((op, kw)) or {"snapshot": ""})
    assert vm_places.link("vm-a", "vm-b") == {"snapshot": ""}
    assert asked == [("vm.place_link", {"vm_id": "vm-a", "new_id": "vm-b"})]


def test_the_door_knows_the_operation():
    from backend.services import host_door

    op = host_door.OPERATIONS["vm.place_link"]
    assert set(op.args) == {"vm_id", "new_id"}
