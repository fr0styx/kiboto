"""a11rel-b: reliability of virtual machines' disks (audit 11, A11-REL-5, 6, 7, 13, 15, 16, 17).

A move or "Free N GB" is never switched to a copy older than the disk (REL-5), a machine that has run
never gets a new empty disk in place of a missing one, and its old copies are offered for removal
only once it has run a while (REL-6); both jobs make their files durable and put the disk back when
their second rename fails (REL-7); a job cut off by a restart is settled at the next start and
leaves nothing unlisted (REL-16); a restore over a moved machine writes its disks where they are
now (REL-13); "Free N GB" says when snapshots hold the space (REL-15); a save left in a disk goes at
the next stop or with a revert (REL-17). Disks are small files in a test folder; qemu-img, QEMU and
the machines are stand-ins."""

import json
import os
import pathlib
import time
import types

import pytest
from fastapi import HTTPException

from backend.services import (
    kept_copies,
    pool_places,
    vm_backup,
    vm_compact,
    vm_leftovers,
    vm_move,
    vm_places,
    vm_qemu,
    vm_save,
    vm_store,
)

MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    root = tmp_path / "pool-a" / "vms"
    root.mkdir(parents=True)
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(root))
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    monkeypatch.setattr(vm_qemu, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: False)
    monkeypatch.setattr(vm_leftovers, "_file", lambda: str(tmp_path / "under_way.json"))
    monkeypatch.setattr(kept_copies, "_file", lambda: str(tmp_path / "kept_copies.json"))
    monkeypatch.setattr(kept_copies, "_in_background", lambda fn, *a: None)
    return tmp_path


def _disk(path, size=3 * MIB, fill=b"kiboto"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(fill * (MIB // len(fill)))
        f.truncate(size)
    return str(path)


def _write(tmp_path, vms):
    (tmp_path / "vms.json").write_text(json.dumps(vms))


def _read(tmp_path):
    return {v["id"]: v for v in json.loads((tmp_path / "vms.json").read_text())}


def _later_run(monkeypatch):
    """Kiboto started again: the notes of the run before are of another run."""
    monkeypatch.setattr(vm_leftovers, "_RUN", "next-run")


# ---- A11-REL-5: never switched to a copy older than the disk ----


def test_a_disk_written_while_its_copy_is_read_back_is_not_used(tmp_path, monkeypatch):
    src = _disk(tmp_path / "a" / "disk.qcow2")
    dst = str(tmp_path / "b" / "disk.qcow2")
    os.makedirs(os.path.dirname(dst))
    real = vm_move._sha

    def reverted_meanwhile(path, cancelled, step):  # a snapshot revert writes the stopped machine's disk
        with open(src, "r+b") as f:
            f.write(b"changed")
        later = os.stat(src).st_mtime_ns + 10**9  # its change time moves on
        os.utime(src, ns=(later, later))
        return real(path, cancelled, step)

    monkeypatch.setattr(vm_move, "_sha", reverted_meanwhile)
    with pytest.raises(RuntimeError, match="changed while it was copied"):
        vm_move.copy_checked(src, dst, lambda: False, lambda n: None)
    assert not os.path.exists(dst) and not os.path.exists(dst + ".part")


def _machine(tmp_path, **extra):
    main = _disk(tmp_path / "pool-a" / "vms" / "vm-a" / "disk.qcow2")
    vms = [{"id": "vm-a", "name": "Office PC", "state": "stopped", "disk_path": main, **extra}]
    _write(tmp_path, vms)
    return vms


def test_a_disk_written_after_its_copy_is_not_switched_to(own_files, monkeypatch):
    vms = _machine(own_files)
    target = str(own_files / "pool-b" / "vms")
    real = vm_move.copy_checked

    def then_restored(src, dst, cancelled, step):  # the copy is checked; then a restore writes the disk
        real(src, dst, cancelled, step)
        with open(src, "ab") as f:
            f.write(b"newer")

    monkeypatch.setattr(vm_move, "copy_checked", then_restored)
    with pytest.raises(RuntimeError, match="changed while it was copied"):
        vm_move._move_one("vm-a", target, lambda p, w: None, lambda: False, "job-1")
    vm = _read(own_files)["vm-a"]
    assert vm["disk_path"] == vms[0]["disk_path"] and "moved_from" not in vm and "cloning" not in vm
    assert not os.path.exists(os.path.join(target, "vm-a", "disk.qcow2"))  # the old copy is gone, not used
    assert vm_leftovers._notes() == {}


def test_nothing_writes_a_disk_being_copied(own_files, monkeypatch, client, auth_headers):
    from backend.api import vms as vms_api

    vm = _machine(own_files, cloning="job-1")[0]
    monkeypatch.setattr(vm_store, "still_copying", lambda v: v.get("cloning") == "job-1")
    assert vm_qemu._running_or_held("vm-a", vm) == (False, vm_qemu.COPYING_SAID)
    with pytest.raises(HTTPException) as e:
        vms_api._must_be_off(vm, "vm-a", " to go back to a snapshot.")
    assert e.value.status_code == 409 and e.value.detail == vm_qemu.COPYING_SAID
    res = client.post("/api/vms/vm-a/disk/resize", json={"new_size_gb": 64}, headers=auth_headers)
    assert res.status_code == 409 and res.json()["detail"] == vm_qemu.COPYING_SAID
    vms_api._must_be_off({**vm, "cloning": None}, "vm-a")  # done: allowed again
    monkeypatch.setattr(vm_places, "busy", lambda vm_id: True)  # moved into its own dataset, restored
    with pytest.raises(HTTPException):
        vms_api._must_be_off({**vm, "cloning": None}, "vm-a")


# ---- A11-REL-6: a missing disk is never replaced by an empty one ----


def test_a_machine_that_has_run_never_gets_an_empty_disk(own_files, monkeypatch):
    made = []
    monkeypatch.setattr(vm_store, "make_primary_disk", lambda *a, **_kw: made.append(a))
    vm_dir = str(own_files / "pool-a" / "vms" / "vm-a")
    os.makedirs(vm_dir)
    gone = os.path.join(vm_dir, "disk.qcow2")  # its dataset is not mounted, or a switch was cut off
    for vm in (
        {"id": "vm-a", "disk_path": gone, "ever_started": True},
        {"id": "vm-a", "disk_path": gone, "moved_from": {"paths": ["/x"], "started": False}},
    ):
        path, why = vm_qemu._prepare_qemu_primary_disk("vm-a", vm_dir, vm, os.path.join(vm_dir, "err.log"))
        assert path == gone and "Its disk is missing at" in why and vm["last_error"] == why
    pathlib.Path(vm_dir, "qemu.log").write_text("ran before the mark existed")
    _, why = vm_qemu._prepare_qemu_primary_disk("vm-a", vm_dir, {"id": "vm-a"}, os.path.join(vm_dir, "err.log"))
    assert why and made == []
    os.remove(os.path.join(vm_dir, "qemu.log"))  # a new machine: its first start makes its disk
    assert vm_qemu._prepare_qemu_primary_disk("vm-a", vm_dir, {"id": "vm-a"}, os.path.join(vm_dir, "e.log"))[1] is None
    assert len(made) == 1


def test_a_resize_never_makes_an_empty_disk_for_a_machine_that_has_run(own_files, client, auth_headers):
    os.makedirs(own_files / "pool-a" / "vms" / "vm-a")
    gone = str(own_files / "pool-a" / "vms" / "vm-a" / "disk.qcow2")
    _write(
        own_files, [{"id": "vm-a", "name": "Office PC", "state": "stopped", "disk_path": gone, "ever_started": True}]
    )
    res = client.post("/api/vms/vm-a/disk/resize", json={"new_size_gb": 64}, headers=auth_headers)
    assert res.status_code == 409 and "Its disk is missing at" in res.json()["detail"]
    assert not os.path.exists(gone)


def _running_since(monkeypatch, own_files, started_at):
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id == "vm-a")
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm-a", {"pid": 1, "proc": None, "started_at": started_at})
    vm_qemu._load_vms()
    return _read(own_files)["vm-a"]


def test_old_copies_go_only_once_the_machine_has_run_a_while(own_files, monkeypatch):
    _machine(
        own_files,
        state="running",
        moved_from={"paths": ["/old.qcow2"], "started": False},
        compact_kept={"paths": ["/kept.qcow2"], "started": False},
    )
    now = 1_800_000_000.0
    monkeypatch.setattr(
        vm_qemu, "time", types.SimpleNamespace(time=lambda: now, monotonic=time.monotonic, strftime=time.strftime)
    )  # the machines' clock, frozen
    vm = _running_since(monkeypatch, own_files, now - 5)  # 5 s: a blank disk boots that long too
    assert vm["moved_from"]["started"] is False and vm["compact_kept"]["started"] is False
    assert not vm.get("ever_started")
    vm = _running_since(monkeypatch, own_files, now - vm_qemu.RAN_LONG_ENOUGH - 1)
    assert vm["moved_from"]["started"] is True and vm["compact_kept"]["started"] is True and vm["ever_started"]
    assert vm_qemu._ran_from_its_disks(vm) is False  # once


# ---- A11-REL-7: durable switches, and the disk back when the second rename fails ----


def test_the_compact_puts_the_disk_back_when_its_second_rename_fails(tmp_path, monkeypatch):
    path = _disk(tmp_path / "vm-a" / "disk.qcow2", fill=b"before")
    kept = str(tmp_path / "vm-a" / "disk-kept.qcow2")

    def staged():
        stage = vm_compact.Stage(path)
        pathlib.Path(stage.part).write_bytes(b"after!")

        def full(_path):
            raise OSError(28, "No space left on device")

        stage.move_to = full  # type: ignore[method-assign]
        return stage

    def no_links(*a, **k):  # a FUSE file system: no hard links
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(vm_compact.os, "link", no_links)
    stage = staged()
    with pytest.raises(OSError):
        vm_compact._switch(path, stage, kept)
    assert pathlib.Path(path).read_bytes().startswith(b"before") and not os.path.exists(kept)
    stage.remove()
    monkeypatch.setattr(vm_compact.os, "link", os.link)
    stage = staged()
    with pytest.raises(OSError):
        vm_compact._switch(path, stage, kept)  # with a link: the second name goes, the disk stays
    assert pathlib.Path(path).read_bytes().startswith(b"before") and not os.path.exists(kept)
    stage.remove()


def test_the_new_file_and_its_name_are_on_the_disk_before_the_record_names_them(own_files, monkeypatch):
    from tests.test_vmcv_g_free_space import Img

    _machine(own_files)
    synced = []
    monkeypatch.setattr(vm_compact, "_fs_of", lambda path: "ext4")
    monkeypatch.setattr(vm_move, "_free_bytes", lambda folder: 100 * MIB)
    monkeypatch.setattr(vm_compact.Stage, "sync", lambda self: synced.append(("file", self.name)))
    monkeypatch.setattr(vm_leftovers, "fsync_dir", lambda p: synced.append(("dir", p)))
    real_save = vm_qemu.save_fields
    monkeypatch.setattr(
        vm_qemu,
        "save_fields",
        lambda vm_id, fields, drop=(): synced.append(("record", sorted(fields))) or real_save(vm_id, fields, drop),
    )
    vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
    disk = _read(own_files)["vm-a"]["disk_path"]
    at = synced.index(("record", ["compact_kept"]))
    assert ("file", "disk.qcow2.part") in synced[:at] and ("dir", os.path.dirname(disk)) in synced[:at]
    assert vm_leftovers._notes() == {}


def test_a_move_syncs_each_copy_and_its_folder(own_files, monkeypatch):
    synced = []
    monkeypatch.setattr(vm_leftovers, "fsync_dir", synced.append)
    src = _disk(own_files / "a" / "disk.qcow2")
    dst = str(own_files / "b" / "disk.qcow2")
    os.makedirs(os.path.dirname(dst))
    vm_move.copy_checked(src, dst, lambda: False, lambda n: None)
    assert synced == [os.path.dirname(dst)]


def test_fsync_helpers_sync_and_never_fail_on_a_folder(tmp_path):
    disk = _disk(tmp_path / "vm-a" / "disk.qcow2", size=MIB)
    stage = vm_compact.Stage(disk)
    pathlib.Path(stage.part).write_bytes(b"x")
    stage.sync()
    stage.close()
    assert os.path.isfile(stage.part)
    vm_leftovers.fsync_dir(str(tmp_path))
    vm_leftovers.fsync_dir(str(tmp_path / "missing"))  # only logged


# ---- A11-REL-16: a job cut off by a restart is settled at the next start ----


def test_a_cut_off_move_leaves_its_whole_copies_listed_and_no_half_copy(own_files, monkeypatch):
    vms = _machine(own_files)
    home = own_files / "pool-b" / "vms" / "vm-a"
    whole = _disk(home / "disk.qcow2")  # copied and checked, the record not switched yet
    half = _disk(home / "extra-0.qcow2.part", size=MIB)
    vm_leftovers.begin("vm-a", "move", made=[])
    vm_leftovers.add("vm-a", made=[whole])
    vm_leftovers.add("vm-a", made=[str(home / "extra-0.qcow2")])
    assert vm_leftovers.sweep_interrupted() == []  # this run's own job: still going
    _later_run(monkeypatch)
    assert vm_leftovers.sweep_interrupted() == ["vm-a"]
    assert not os.path.exists(half) and not os.path.exists(whole)
    (kept,) = [p for p in os.listdir(home.parent) if ".left-over-" in p]
    assert os.listdir(home.parent / kept) == ["disk.qcow2"]
    row = kept_copies._rows()[0]
    assert row["origin"] == "vm_disks" and row["label"] == "Office PC" and row["path"].endswith(kept)
    assert kept_copies._deletable(row["path"]) in ("", "outside_storage")  # a name a person may delete
    assert _read(own_files)["vm-a"]["disk_path"] == vms[0]["disk_path"] and vm_leftovers._notes() == {}


def test_a_cut_off_move_whose_switch_was_saved_keeps_everything(own_files, monkeypatch):
    home = own_files / "pool-b" / "vms" / "vm-a"
    moved = _disk(home / "disk.qcow2")
    _machine(own_files)
    _write(own_files, [{"id": "vm-a", "name": "Office PC", "disk_path": moved, "moved_from": {"paths": []}}])
    vm_leftovers.begin("vm-a", "move", made=[moved])
    _later_run(monkeypatch)
    vm_leftovers.sweep_interrupted()
    assert os.path.exists(moved) and kept_copies._rows() == []


def test_a_cut_off_compact_after_its_switch_notes_the_kept_copy(own_files, monkeypatch):
    vms = _machine(own_files, cloning="job-gone")
    path = vms[0]["disk_path"]
    kept = _disk(os.path.join(os.path.dirname(path), "disk-kept.qcow2"), size=4 * MIB)
    vm_leftovers.begin("vm-a", "compact", path=path, part=path + ".smaller.part", kept=kept)
    _later_run(monkeypatch)
    vm_leftovers.sweep_interrupted()
    vm = _read(own_files)["vm-a"]
    assert vm["compact_kept"]["paths"] == [kept] and vm["compact_kept"]["started"] is False
    assert "cloning" not in vm


def test_a_compact_cut_between_its_renames_gets_its_disk_back(own_files, monkeypatch):
    from tests.test_vmcv_g_free_space import Img

    vms = _machine(own_files)
    path = vms[0]["disk_path"]
    monkeypatch.setattr(vm_compact, "_fs_of", lambda p: "ext4")
    monkeypatch.setattr(vm_move, "_free_bytes", lambda folder: 100 * MIB)

    def cut(path, stage, kept):  # the first rename done, then the second failed and so did the way back
        os.replace(path, kept)
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(vm_compact, "_switch", cut)
    with pytest.raises(OSError):
        vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
    folder = os.path.dirname(path)
    stages = [e for e in os.listdir(folder) if e.startswith(vm_compact.STAGE)]
    assert not os.path.exists(path) and len(stages) == 1  # the smaller copy is never deleted meanwhile
    assert os.listdir(os.path.join(folder, stages[0])) == ["disk.qcow2.part"]
    assert vm_leftovers._notes()["vm-a"]["kept"] and vm_leftovers._notes()["vm-a"]["stage"]
    _later_run(monkeypatch)
    vm_leftovers.sweep_interrupted()
    assert os.path.isfile(path) and vm_leftovers._notes() == {}
    assert not [e for e in os.listdir(folder) if e.startswith(vm_compact.STAGE)]


def test_a_staging_folder_a_cut_off_compact_left_is_tidied(own_files, monkeypatch):
    vms = _machine(own_files)
    path = vms[0]["disk_path"]
    folder = os.path.dirname(path)
    stage = os.path.join(folder, vm_compact.STAGE + "0a1b2c3d4e5f")
    os.mkdir(stage, 0o700)
    _disk(os.path.join(stage, "disk.qcow2.part"), size=MIB)
    elsewhere = _disk(own_files / "elsewhere" / "photo.jpg", size=MIB)
    other = os.path.join(folder, vm_compact.STAGE + "ffffffffffff")
    os.mkdir(other, 0o700)
    os.symlink(elsewhere, os.path.join(other, "x.part"))  # a link goes as a link, never what it names
    pathlib.Path(other, "notes.txt").write_text("not ours to remove")
    vm_leftovers.begin("vm-a", "compact", path=path, stage=stage)
    _later_run(monkeypatch)
    assert vm_leftovers.sweep_interrupted() == ["vm-a"]
    assert not os.path.exists(stage) and os.path.isfile(elsewhere) and os.path.isfile(path)
    assert os.listdir(other) == ["notes.txt"]  # only the .part goes; a folder with more in it stays


def test_a_staging_folder_stays_while_the_disk_s_path_names_nothing(own_files, monkeypatch):
    folder = own_files / "pool-a" / "vms" / "vm-a"
    stage = folder / (vm_compact.STAGE + "0a1b2c3d4e5f")
    stage.mkdir(parents=True)
    _disk(stage / "disk.qcow2.part", size=MIB)
    _write(own_files, [{"id": "vm-a", "name": "Office PC", "disk_path": str(folder / "disk.qcow2")}])
    vm_leftovers.begin("vm-a", "compact", path=str(folder / "disk.qcow2"), stage=str(stage))
    _later_run(monkeypatch)
    vm_leftovers.sweep_interrupted()
    assert (stage / "disk.qcow2.part").is_file()  # maybe the only copy left: never deleted


def test_a_compact_cut_after_its_link_leaves_one_disk(own_files, monkeypatch):
    vms = _machine(own_files)
    path = vms[0]["disk_path"]
    kept = os.path.join(os.path.dirname(path), "disk-kept.qcow2")
    os.link(path, kept)
    vm_leftovers.begin("vm-a", "compact", path=path, part=path + ".smaller.part", kept=kept)
    _later_run(monkeypatch)
    vm_leftovers.sweep_interrupted()
    assert os.path.isfile(path) and not os.path.exists(kept) and "compact_kept" not in _read(own_files)["vm-a"]


def test_a_cut_off_compact_of_a_machine_deleted_since_is_listed(own_files, monkeypatch):
    folder = own_files / "pool-b" / "vms" / "vm-z"
    path = _disk(folder / "disk.qcow2", size=MIB)
    kept = _disk(folder / "disk-kept.qcow2")
    _write(own_files, [])
    vm_leftovers.begin("vm-z", "compact", path=path, part="", kept=kept)
    _later_run(monkeypatch)
    vm_leftovers.sweep_interrupted()
    assert not os.path.exists(kept) and kept_copies._rows()[0]["origin"] == "vm_disks"


def test_a_note_that_cannot_be_settled_now_stays(own_files, monkeypatch):
    _machine(own_files)
    vm_leftovers.begin("vm-a", "move", made=[str(own_files / "x" / "disk.qcow2")])
    _later_run(monkeypatch)

    def broken(vm, note):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(vm_leftovers, "_settle_move", broken)
    assert vm_leftovers.sweep_interrupted() == [] and "vm-a" in vm_leftovers._notes()


def test_kept_copies_list_files_that_cannot_be_moved_nowhere(tmp_path, monkeypatch):
    from backend.services import folder_swap

    disk = _disk(tmp_path / "p" / "vm-a" / "disk.qcow2")

    def no_room(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(folder_swap, "kept_folder", no_room)
    assert vm_leftovers.keep_files([disk, str(tmp_path / "missing")], "Office PC", vm_leftovers.LEFT_INFIX) == []
    assert os.path.exists(disk) and kept_copies._rows() == []


# ---- A11-REL-13: a restore over a moved machine writes where its disks are now ----


@pytest.fixture
def restore_env(own_files, monkeypatch):
    from backend.services import app_backup

    root = own_files / "pool-a" / "vms"
    backup = own_files / "backups" / "vmb_1"
    (backup / "vm_data").mkdir(parents=True)
    (backup / "vm_data" / "disk.qcow2").write_bytes(b"from the backup")
    (backup / "vm_data" / "OVMF_VARS.qcow2").write_bytes(b"vars")
    record = {"id": "vmb_1", "type": "vm", "vm_id": "vm-a", "filepath": str(backup)}
    manifest = {
        "vm_config": {"id": "vm-a", "name": "Office PC", "secondary_disks": [], "moved_from": {"paths": ["/stale"]}},
        "disks": [{"role": "main", "index": 0, "format": "qcow2", "file": "disk.qcow2"}],
    }
    monkeypatch.setattr(app_backup, "get_app_backups_registry", lambda: [record])
    monkeypatch.setattr(vm_backup, "_manifest", lambda r: json.loads(json.dumps(manifest)))
    monkeypatch.setattr(vm_backup, "_check", lambda cfg: None)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_places, "hold", lambda vm_id, said: True)
    monkeypatch.setattr(vm_places, "release", lambda vm_id: None)
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(root / vm_id / name))
    return {"root": root, "manifest": manifest}


def test_a_restore_over_a_moved_machine_writes_its_disks_where_they_are_now(own_files, restore_env):
    root = restore_env["root"]
    old_copy = _disk(root / "vm-a" / "disk.qcow2", fill=b"oldcpy")  # the move's old copy, at the old place
    home = own_files / "pool-b" / "vms" / "vm-a"
    now = _disk(home / "disk.qcow2", fill=b"moved!")
    extra = _disk(home / "extra-0.qcow2", size=MIB)  # added after the backup: the backup has none
    kept = _disk(home / "disk-kept.qcow2", size=MIB)
    vm = {
        "id": "vm-a",
        "name": "Office PC",
        "disk_path": now,
        "secondary_disks": [{"path": extra}],
        "moved_from": {"paths": [old_copy], "started": True},
        "compact_kept": {"paths": [kept], "started": False},
        "ever_started": True,
    }
    _write(own_files, [vm])
    vm_backup.restore("vmb_1")
    got = _read(own_files)["vm-a"]
    assert got["disk_path"] == now and pathlib.Path(now).read_bytes() == b"from the backup"
    assert pathlib.Path(old_copy).read_bytes().startswith(b"oldcpy")  # the old place is not written
    assert got["moved_from"] == vm["moved_from"] and got["compact_kept"] == vm["compact_kept"]
    assert got["ever_started"] is True and os.path.exists(kept)
    assert (root / "vm-a" / "OVMF_VARS.qcow2").read_bytes() == b"vars"  # the rest goes to its own folder
    # the extra disk the restored machine no longer names: kept, listed, never deleted
    (left,) = [p for p in os.listdir(home.parent) if ".before-restore-" in p]
    assert os.listdir(home.parent / left) == ["extra-0.qcow2"] and not os.path.exists(extra)
    assert kept_copies._rows()[0]["origin"] == "vm_disks"


def test_a_restore_over_a_machine_whose_disks_place_is_away_is_refused(own_files, restore_env):
    gone = str(own_files / "usb-pool" / "vms" / "vm-a" / "disk.qcow2")
    _write(own_files, [{"id": "vm-a", "name": "Office PC", "disk_path": gone}])
    with pytest.raises(vm_backup.RestoreRefused, match="not there now"):
        vm_backup.restore("vmb_1")
    assert not os.path.exists(restore_env["root"] / "vm-a" / "disk.qcow2")


def test_a_restore_in_its_own_folder_and_as_new_is_as_before(own_files, restore_env, monkeypatch):
    root = restore_env["root"]
    _disk(root / "vm-a" / "disk.qcow2")
    _write(own_files, [{"id": "vm-a", "name": "Office PC", "disk_path": str(root / "vm-a" / "disk.qcow2")}])
    vm_backup.restore("vmb_1")
    got = _read(own_files)["vm-a"]
    assert got["disk_path"] == str(root / "vm-a" / "disk.qcow2") and "moved_from" not in got  # not the backup's
    assert kept_copies._rows() == []
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: "")
    res = vm_backup.restore("vmb_1", as_new=True, name="Office PC 2")
    assert _read(own_files)[res["vm_id"]]["disk_path"].startswith(str(root / res["vm_id"]))


def test_a_restore_while_its_disks_are_copied_is_refused(own_files, restore_env, monkeypatch):
    _machine(own_files, cloning="job-1")
    monkeypatch.setattr(vm_store, "still_copying", lambda v: True)
    with pytest.raises(vm_backup.RestoreBusy, match="being copied"):
        vm_backup.restore("vmb_1")


def test_room_is_checked_where_each_file_goes(own_files, restore_env, monkeypatch):
    import collections

    home = own_files / "pool-b" / "vms" / "vm-a"
    _write(own_files, [{"id": "vm-a", "name": "Office PC", "disk_path": _disk(home / "disk.qcow2")}])
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(vm_backup.shutil, "disk_usage", lambda p: usage(10, 10, 1))
    monkeypatch.setattr(vm_backup, "pool_name", lambda p: "fast" if "pool-b" in str(p) else "tank")
    with pytest.raises(vm_backup.NotEnoughRoom):
        vm_backup.restore("vmb_1")
    assert vm_backup._member_sizes({"filepath": str(own_files / "backups" / "vmb_1")}) == {
        "disk.qcow2": 15,
        "OVMF_VARS.qcow2": 4,
    }


def test_member_sizes_of_an_older_archive(tmp_path):
    import io
    import tarfile

    path = tmp_path / "b.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        info = tarfile.TarInfo("vm_data/disk.qcow2")
        info.size = 3
        tar.addfile(info, io.BytesIO(b"abc"))
    assert vm_backup._member_sizes({"filepath": str(path)}) == {"disk.qcow2": 3}


# ---- A11-REL-15: snapshots hold the space ----


def test_free_space_says_when_snapshots_hold_it(own_files, monkeypatch, client, auth_headers):
    from backend.services import vm_backup_plans
    from tests.test_vmcv_g_free_space import Img

    _machine(own_files)
    monkeypatch.setattr(vm_compact, "_fs_of", lambda p: "ext4")
    monkeypatch.setattr(vm_move, "_free_bytes", lambda folder: 100 * MIB)
    monkeypatch.setattr(vm_backup_plans, "list_plans", lambda: [])
    vms = list(_read(own_files).values())
    assert vm_compact.check(vms[0], vms, lambda i: False, Img())["held"] is False
    monkeypatch.setattr(vm_backup_plans, "list_plans", lambda: [{"id": "p1", "vms": ["vm-a"]}])
    assert vm_compact.check(vms[0], vms, lambda i: False, Img())["held"] is True
    monkeypatch.setattr(
        vm_compact,
        "check",
        lambda *a, **k: {"why": None, "reclaim": 9, "allocated": 9, "needs": 9, "free": 99, "held": True},
    )
    res = client.get("/api/vms/vm-a/free-space", headers=auth_headers)
    assert res.status_code == 200 and res.json()["held_by_snapshots"] is True


def test_a_zfs_dataset_with_a_snapshot_holds_the_space(tmp_path, monkeypatch):
    from backend.services import vm_backup_plans

    monkeypatch.setattr(vm_backup_plans, "list_plans", lambda: [])
    mount = tmp_path / "tank-vms"
    (mount / "vm-a").mkdir(parents=True)
    monkeypatch.setattr(vm_compact.os.path, "ismount", lambda p: os.path.realpath(p) == os.path.realpath(mount))
    disk = str(mount / "vm-a" / "disk.qcow2")
    assert vm_compact.snapshots_hold("vm-a", disk) is False
    (mount / ".zfs" / "snapshot" / "auto-1").mkdir(parents=True)
    assert vm_compact.snapshots_hold("vm-a", disk) is True


def test_the_look_after_a_stop_notes_held_space(own_files, monkeypatch):
    from tests.test_vmcv_g_free_space import Img

    _machine(own_files)
    monkeypatch.setattr(vm_compact, "_fs_of", lambda p: "ext4")
    monkeypatch.setattr(vm_compact, "estimate", lambda path, fmt, run=None: {"reclaim": 2 * 1024**3})
    monkeypatch.setattr(vm_compact, "snapshots_hold", lambda vm_id, path: True)
    vm_compact.look_after_stop("vm-a", Img())
    assert _read(own_files)["vm-a"]["reclaim"]["held"] is True


# ---- A11-REL-17: a save left in a disk ----


def test_a_save_the_running_machine_could_not_drop_goes_at_its_next_stop(own_files, monkeypatch):
    import threading

    told = threading.Event()
    vm_save.after_start("vm-a", vm_save.SAVED, lambda *a: {"return": "Error: no machine"}, delay=0, on_left=told.set)
    assert told.wait(5)
    dropped = []
    monkeypatch.setattr(vm_save, "drop_saved", lambda snap, files, **_kw: dropped.append(snap) or [])
    _machine(own_files, save_left=True)
    vm_qemu._drop_left_save("vm-a")
    assert dropped == [vm_save.SAVED] and "save_left" not in _read(own_files)["vm-a"]
    _machine(own_files, save_left=True, loadvm_next_start=vm_save.SAVED)  # a new save for its next start
    vm_qemu._drop_left_save("vm-a")
    assert dropped == [vm_save.SAVED] and _read(own_files)["vm-a"]["save_left"] is True
    monkeypatch.setattr(vm_save, "drop_saved", lambda snap, files, **_kw: files)  # still in a file
    _machine(own_files, save_left=True)
    vm_qemu._drop_left_save("vm-a")
    assert _read(own_files)["vm-a"]["save_left"] is True  # tried again at the next stop


def test_a_start_from_a_save_notes_a_save_left(own_files, monkeypatch):
    from backend.services import vm_pending

    monkeypatch.setattr(vm_pending, "started_with", lambda vm: {})
    seen = {}

    def after_start(vm_id, snap, qmp, delay=20.0, on_left=None, **_kw):
        seen["on_left"] = on_left

    monkeypatch.setattr(vm_save, "after_start", after_start)
    _machine(own_files, loadvm_next_start=vm_save.SAVED)
    vm_qemu._keep_started_with("vm-a", {"id": "vm-a", "loadvm_next_start": vm_save.SAVED})
    seen["on_left"]()
    assert _read(own_files)["vm-a"]["save_left"] is True


def test_a_revert_while_off_drops_the_save_it_replaces(client, auth_headers, monkeypatch):
    import backend.api.vms as vms_api
    from tests.vmr_helpers import rec

    vm_qemu._save_vms([rec("vm-off", "vm-off", loadvm_next_start=vm_save.SAVED)])
    disk = vm_store.vm_file("vm-off", "disk.qcow2")
    os.makedirs(os.path.dirname(disk), exist_ok=True)
    open(disk, "w").close()
    with open(vm_store.vm_file("vm-off", "snapshots.json"), "w") as f:
        json.dump({"s1": {"id": "s1", "name": "s1", "mode": "disk"}}, f)

    async def fake_img(*a, **kw):
        return None

    dropped = []
    monkeypatch.setattr(vms_api, "_qemu_img_snapshot", fake_img)
    monkeypatch.setattr(vm_qemu, "_drop_save", lambda vm, snap: dropped.append(snap))
    res = client.post("/api/vms/vm-off/snapshots/s1/revert", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert dropped == [vm_save.SAVED]
