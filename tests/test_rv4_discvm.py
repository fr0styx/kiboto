"""Re-audit 4 Dec (storage): disc-image readers are limited and read an image once (ST-2); copying
out of an image is capped by what the image can hold, the free space and the person's space
(ST-3); a machine can't start while it is restored and a restore that fails puts its own files
back (ST-4); a live backup cut off by a restart leaves no snapshot in the disks (ST-9)."""

import json
import os
import shutil
import threading
from types import SimpleNamespace as NS

import pytest

from backend.services import disc_image, vm_backup, vm_backup_test, vm_places, vm_qemu, vm_store, vm_tools
from backend.services import disc_image_reader as reader
from backend.services import vm_backup_plans as plans
from tests.vmr_helpers import rec


@pytest.fixture(autouse=True)
def limits_recorded_not_set(monkeypatch):
    """reader.main() limits its own process; here that would be the pytest worker. Record instead."""
    resource = pytest.importorskip("resource")
    seen = []
    monkeypatch.setattr(resource, "setrlimit", lambda which, pair: seen.append((which, pair)))
    return seen


# ---------------------------------------------------------------- ST-2: readers limited, one per image


def _listing(size=4):
    return {
        "format": "iso9660",
        "label": "D",
        "hybrid": False,
        "dirs": {"/": [{"name": "a.txt", "is_dir": False, "size": size, "mtime": 1.0, "extents": [[0, size]]}]},
    }


@pytest.fixture
def images(tmp_path):
    disc_image.forget_all()
    paths = []
    for i in range(3):
        p = tmp_path / f"d{i}.iso"
        p.write_bytes(bytes(range(256)) * 64)
        paths.append(str(p))
    yield paths
    disc_image.forget_all()


class SlowReader:
    """A reader that holds on to the image `slow` until `go` is set; counts what it is asked."""

    def __init__(self, slow):
        self.slow, self.calls = slow, []
        self.started, self.go = threading.Event(), threading.Event()

    def __call__(self, path):
        self.calls.append(path)
        if path == self.slow:
            self.started.set()
            assert self.go.wait(10)
        return _listing()


def _in_thread(fn, *args, **kw):
    out = {}

    def run():
        try:
            out["value"] = fn(*args, **kw)
        except disc_image.ImageError as e:
            out["error"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, out


def test_two_requests_for_one_image_start_one_reader(images, monkeypatch):
    slow = SlowReader(images[0])
    monkeypatch.setattr(disc_image, "_run_reader", slow)
    joined = threading.Event()
    real_join = disc_image._join_reading

    def join(key, who):
        got = real_join(key, who)
        if not got[1]:
            joined.set()  # the second asker found the reading under way
        return got

    monkeypatch.setattr(disc_image, "_join_reading", join)
    first, out1 = _in_thread(disc_image.directory, images[0], who="ann")
    assert slow.started.wait(10)
    second, out2 = _in_thread(disc_image.directory, images[0], who="bob")
    assert joined.wait(10)
    slow.go.set()
    first.join(10)
    second.join(10)
    assert slow.calls == [images[0]] and out1["value"] is out2["value"]
    assert disc_image._reading == {} and disc_image._reading_by == {}
    assert disc_image.is_cached(images[0])


def test_a_person_or_a_full_queue_hears_busy(images, monkeypatch):
    slow = SlowReader(images[0])
    monkeypatch.setattr(disc_image, "_run_reader", slow)
    monkeypatch.setattr(disc_image, "READERS_PER_PERSON", 1)
    first, out = _in_thread(disc_image.directory, images[0], who="Kid")
    assert slow.started.wait(10)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.directory(images[1], who="kid")  # the same person, told apart from case
    assert e.value.status == 429 and e.value.code == "busy"
    with pytest.raises(disc_image.ImageError):
        disc_image.directory(images[0], who="kid")  # waiting for a reading counts too
    assert disc_image.directory(images[1], who="bob")["dirs"]  # someone else is read
    monkeypatch.setattr(disc_image, "READERS_QUEUED_MAX", 1)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.directory(images[2], who="carl")  # the queue is full
    assert e.value.code == "busy"
    slow.go.set()
    first.join(10)
    assert "value" in out and disc_image._reading == {} and disc_image._reading_by == {}
    assert disc_image.directory(images[2], who="kid")["dirs"]  # room again


def test_only_so_many_readers_run_at_once(images, monkeypatch):
    slow = SlowReader(images[0])
    monkeypatch.setattr(disc_image, "_run_reader", slow)
    monkeypatch.setattr(disc_image, "_readers", threading.BoundedSemaphore(1))
    monkeypatch.setattr(disc_image, "WAIT_S", 0.05)
    first, _ = _in_thread(disc_image.directory, images[0], who="ann")
    assert slow.started.wait(10)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.directory(images[1], who="bob")  # its turn doesn't come while the first runs
    assert e.value.code == "busy" and images[1] not in slow.calls
    slow.go.set()
    first.join(10)
    assert disc_image.directory(images[1], who="bob")["dirs"]


def test_a_failed_reading_is_told_and_forgotten(images, monkeypatch):
    def broken(path):
        raise disc_image.ImageError("too_complex", 422, "too many")

    monkeypatch.setattr(disc_image, "_run_reader", broken)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.directory(images[0], who="ann")
    assert e.value.code == "too_complex" and disc_image._reading == {} and disc_image._reading_by == {}

    def crashed(path):
        raise OSError("no python")

    monkeypatch.setattr(disc_image, "_run_reader", crashed)
    key = disc_image._key(images[0])
    with pytest.raises(OSError):
        disc_image.directory(images[0])
    assert key not in disc_image._reading


def test_a_waiter_that_waits_too_long_hears_busy(images, monkeypatch):
    from concurrent.futures import Future

    key = disc_image._key(images[0])
    monkeypatch.setattr(disc_image, "WAIT_S", 0.01)
    monkeypatch.setattr(disc_image, "TIME_LIMIT_S", 0.01)
    monkeypatch.setitem(disc_image._reading, key, Future())  # a reading that never ends
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.directory(images[0], who="bob")
    assert e.value.code == "busy"


def test_the_browse_route_says_busy(client, auth_headers, paths, monkeypatch):
    folder = os.path.join(paths["pool"], "iso-busy")
    os.makedirs(folder, exist_ok=True)
    image = os.path.join(folder, "x.iso")
    with open(image, "wb") as f:
        f.write(b"\0" * 4096)
    disc_image.forget_all()
    monkeypatch.setattr("backend.api.files.browse.folder_asleep", lambda path: False)
    monkeypatch.setattr(disc_image, "READERS_QUEUED_MAX", 0)
    try:
        r = client.get("/api/fs/image/browse", params={"image": image}, headers=auth_headers)
        assert r.status_code == 429 and r.json()["error"] == "busy"
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------- ST-3: copying out capped


class Rec:
    def __init__(self, ident, is_dir=False, size=0, extent=0, kids=None):
        self._ident, self._dir, self._size, self._extent = ident, is_dir, size, extent
        self.children, self.rock_ridge, self.data_continuation, self.date = kids, None, None, None

    def file_identifier(self):
        return self._ident

    def is_dir(self):
        return self._dir

    def is_dot(self):
        return False

    def is_dotdot(self):
        return False

    def get_data_length(self):
        return self._size

    def extent_location(self):
        return self._extent


def _lib(root):
    class Iso:
        logical_block_size = 2048
        pvd = NS(volume_identifier=b"X")

        def open(self, path):
            pass

        def close(self):
            pass

        def has_udf(self):
            return False

        def has_rock_ridge(self):
            return False

        def has_joliet(self):
            return False

        def get_record(self, **kw):
            return root

    return NS(PyCdlib=Iso)


def test_files_pointing_at_the_same_bytes_again_and_again_are_refused(tmp_path, monkeypatch, capsys):
    image = tmp_path / "x.iso"
    image.write_bytes(b"\0" * 16384)
    monkeypatch.setattr(reader, "SHARED_SLACK", 0)
    twice = Rec(b"\0", True, kids=[Rec(f"F{i};1".encode(), size=16384) for i in range(2)])
    assert len(reader.read_image(str(image), _lib(twice))["dirs"]["/"]) == 2  # shared once: an installer does
    thrice = Rec(b"\0", True, kids=[Rec(f"F{i};1".encode(), size=16384) for i in range(3)])
    with pytest.raises(reader.Overclaimed):
        reader.read_image(str(image), _lib(thrice))
    monkeypatch.setattr(reader, "read_image", lambda p: (_ for _ in ()).throw(reader.Overclaimed("x")))
    assert reader.main(["r", str(image)]) == 6
    assert json.loads(capsys.readouterr().out)["error"] == "overclaimed"


def test_the_service_names_an_overclaimed_image(tmp_path, monkeypatch):
    import subprocess

    out = json.dumps({"error": "overclaimed"})
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: NS(returncode=6, stdout=out, stderr=""))
    with pytest.raises(disc_image.ImageError) as e:
        disc_image._run_reader(str(tmp_path / "x.iso"))
    assert e.value.code == "overclaimed" and e.value.status == 422


class Progress:
    def __init__(self):
        self.bytes = 0

    def checkpoint(self):
        pass

    def current(self, path):
        pass

    def add_bytes(self, n):
        self.bytes += n

    def file_done(self):
        pass


@pytest.fixture
def one_image(tmp_path, monkeypatch):
    image = tmp_path / "x.iso"
    image.write_bytes(bytes(range(256)) * 64)  # 16 KiB
    dest = tmp_path / "out"
    dest.mkdir()
    disc_image.forget_all()
    listing = {"dirs": {"/": [{"name": "a.bin", "is_dir": False, "size": 8192, "mtime": 1.0, "extents": [[0, 8192]]}]}}
    monkeypatch.setattr(disc_image, "_run_reader", lambda p: listing)
    yield NS(image=str(image), dest=str(dest), listing=listing)
    disc_image.forget_all()


class SyncTasks:
    """transfer_manager.submit_work that runs the work at once, keeping what it raised."""

    def __init__(self):
        self.errors = []

    def submit_work(self, action, sources, destination, owner, totals, work, name=""):
        try:
            work(NS(id="t1"), Progress())
        except disc_image.ImageError as e:
            self.errors.append(e)
        return NS(id="t1", to_dict=dict)


def test_a_copy_larger_than_the_image_can_hold_is_refused(one_image, monkeypatch):
    from backend.services import fs_transfer

    monkeypatch.setattr(fs_transfer, "transfer_manager", SyncTasks())
    rows = one_image.listing["dirs"]["/"]
    rows += [{**rows[0], "name": f"copy{i}.bin"} for i in range(4)]  # 5 x 8 KiB of a 16 KiB image
    monkeypatch.setattr(disc_image.reader_rules, "SHARED_SLACK", 0)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.start_copy_out(one_image.image, ["/"], one_image.dest, "keep_both", "ann")
    assert e.value.code == "overclaimed" and os.listdir(one_image.dest) == []


def test_a_copy_needs_the_free_space_first(one_image, monkeypatch):
    monkeypatch.setattr(disc_image.shutil, "disk_usage", lambda p: NS(free=disc_image.ROOM_KEPT + 100))
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.start_copy_out(one_image.image, ["/a.bin"], one_image.dest, "keep_both", "ann")
    assert e.value.code == "no_room" and e.value.status == 507


def test_a_copy_into_a_persons_space_is_held_against_it(one_image, monkeypatch):
    from backend.services import fs_transfer, user_spaces

    tasks = SyncTasks()
    monkeypatch.setattr(fs_transfer, "transfer_manager", tasks)
    asked, released = [], []

    def over(owner, target, incoming, key=""):
        raise user_spaces.QuotaExceeded(900, 1000, incoming)

    monkeypatch.setattr(user_spaces, "check_upload", over)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.start_copy_out(one_image.image, ["/a.bin"], one_image.dest, "keep_both", "kid")
    assert e.value.code == "over_quota" and e.value.status == 507
    # the space says 5000 bytes are left: the copy holds 8192 and stops on the way, leaving nothing
    monkeypatch.setattr(
        user_spaces, "check_upload", lambda owner, target, incoming, key="": asked.append((incoming, key)) or 5000
    )
    monkeypatch.setattr(user_spaces, "release_upload", lambda owner, key: released.append((owner, key)))
    disc_image.start_copy_out(one_image.image, ["/a.bin"], one_image.dest, "keep_both", "kid")
    assert asked[0][0] == 8192 and released == [("kid", asked[0][1])]
    assert tasks.errors[0].code == "over_quota" and os.listdir(one_image.dest) == []
    # with room the copy lands, and the hold goes too
    monkeypatch.setattr(user_spaces, "check_upload", lambda owner, target, incoming, key="": None)
    disc_image.start_copy_out(one_image.image, ["/a.bin"], one_image.dest, "keep_both", "kid")
    assert os.path.getsize(os.path.join(one_image.dest, "a.bin")) == 8192 and len(released) == 2


def test_a_copy_stops_when_the_pool_fills_on_the_way(one_image, monkeypatch):
    frees = iter([10**12, 10])
    monkeypatch.setattr(disc_image.shutil, "disk_usage", lambda p: NS(free=next(frees)))
    monkeypatch.setattr(disc_image, "ROOM_CHECK_EVERY", 1)
    plan = disc_image.plan_extract(one_image.image, ["/a.bin"])
    budget = disc_image.Budget(one_image.dest, disc_image.planned_bytes(plan), None)
    budget.check_room(8192)
    with pytest.raises(disc_image.ImageError) as e:
        disc_image.copy_out(one_image.image, plan, one_image.dest, "keep_both", Progress(), budget)
    assert e.value.code == "no_room" and os.listdir(one_image.dest) == []


def test_a_copy_never_writes_more_than_it_planned(tmp_path):
    budget = disc_image.Budget(str(tmp_path), 10, None)
    budget.spend(10)
    with pytest.raises(disc_image.ImageError) as e:
        budget.spend(1)
    assert e.value.code == "overclaimed"


def test_the_extract_route_refuses_a_copy_with_no_room(client, auth_headers, paths, monkeypatch):
    folder = os.path.join(paths["pool"], "iso-room")
    os.makedirs(os.path.join(folder, "out"), exist_ok=True)
    image = os.path.join(folder, "x.iso")
    with open(image, "wb") as f:
        f.write(b"\0" * 16384)
    disc_image.forget_all()
    monkeypatch.setattr(disc_image, "_run_reader", lambda p: _listing(4096))
    monkeypatch.setattr(disc_image.shutil, "disk_usage", lambda p: NS(free=0))
    try:
        body = {"image": image, "inner_paths": ["/a.txt"], "destination_dir": os.path.join(folder, "out")}
        r = client.post("/api/fs/image/extract", json=body, headers=auth_headers)
        assert r.status_code == 507 and r.json()["error"] == "no_room"
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        disc_image.forget_all()


# ---------------------------------------------------------------- ST-4: restores hold the machine


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """vm-a, off, with its own two disks, and a folder backup of it holding new ones."""
    from backend.services import app_backup

    vm_dir = tmp_path / "vms" / "vm-a"
    vm_dir.mkdir(parents=True)
    (vm_dir / "disk.qcow2").write_bytes(b"OLD-MAIN")
    (vm_dir / "extra-0.raw").write_bytes(b"OLD-RAW")
    cfg = rec(
        "vm-a",
        "alpha",
        disk_path=str(vm_dir / "disk.qcow2"),
        secondary_disks=[{"path": str(vm_dir / "extra-0.raw"), "format": "raw"}],
    )
    bk = tmp_path / "bk"
    (bk / "vm_data").mkdir(parents=True)
    (bk / "vm_data" / "disk.qcow2").write_bytes(b"NEW-MAIN")
    (bk / "vm_data" / "extra-0.raw").write_bytes(b"NEW-RAW")
    disks = [{"role": "main", "index": 0, "file": "disk.qcow2"}, {"role": "extra", "index": 0, "file": "extra-0.raw"}]
    (bk / "manifest.json").write_text(json.dumps({"vm_config": cfg, "disks": disks}))
    record = {"id": "bk1", "type": "vm", "filepath": str(bk), "vm_id": "vm-a", "format": "folder"}
    saved = []
    monkeypatch.setattr(app_backup, "get_app_backups_registry", lambda: [record])
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / "vms" / vm_id / name))
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [cfg])
    monkeypatch.setattr(vm_qemu, "save_vms", lambda v: saved.append(v))
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_backup, "_check", lambda cfg: None)
    yield NS(dir=vm_dir, saved=saved)
    vm_places.release("vm-a")


def test_a_restore_that_fails_half_way_leaves_the_machine_as_it_was(machine, monkeypatch):
    real_write = vm_backup._write
    calls = []

    def write(opener, dest):
        calls.append(dest)
        if len(calls) == 2:
            raise OSError(28, "No space left on device")
        return real_write(opener, dest)

    monkeypatch.setattr(vm_backup, "_write", write)
    with pytest.raises(OSError):
        vm_backup.restore("bk1")
    assert (machine.dir / "disk.qcow2").read_bytes() == b"OLD-MAIN"
    assert (machine.dir / "extra-0.raw").read_bytes() == b"OLD-RAW"
    assert not [n for n in os.listdir(machine.dir) if n.endswith(".restoring")] and machine.saved == []
    assert "vm-a" not in vm_store.MOVING


def test_a_machine_cannot_start_while_it_is_restored(machine, monkeypatch):
    real_write = vm_backup._write
    seen = []

    def write(opener, dest):
        seen.append(vm_qemu._running_or_held("vm-a"))
        return real_write(opener, dest)

    monkeypatch.setattr(vm_backup, "_write", write)
    vm_backup.restore("bk1")
    assert seen and all(s == (False, vm_backup.RESTORING_SAID) for s in seen)
    assert (machine.dir / "disk.qcow2").read_bytes() == b"NEW-MAIN" and machine.saved
    assert vm_qemu._running_or_held("vm-a") is None and "vm-a" not in vm_store.HELD_SAID


def test_a_restore_waits_for_a_backup_and_a_backup_for_a_restore(machine, monkeypatch):
    monkeypatch.setattr(vm_backup, "_RUNNING", {"vm-a"})
    with pytest.raises(vm_backup.RestoreBusy):
        vm_backup.restore("bk1")
    assert (machine.dir / "disk.qcow2").read_bytes() == b"OLD-MAIN"
    monkeypatch.setattr(vm_backup, "_RUNNING", set())
    assert vm_places.hold("vm-a", "being restored")
    with pytest.raises(vm_backup.RestoreBusy):
        vm_backup.restore("bk1")
    with pytest.raises(vm_backup.BackupBusy) as e:
        vm_backup.start({"id": "vm-a", "name": "alpha"})
    assert "restored" in e.value.said and "vm-a" not in vm_backup._RUNNING
    assert not vm_places.hold("vm-a", "again")
    monkeypatch.setattr(plans, "machine_problems", lambda vm: [])
    with pytest.raises(plans.PlanRefused):
        plans.back_up_machine({"id": "p"}, {"id": "vm-a"})
    vm_places.release("vm-a")


def test_the_routes_say_why_a_restore_or_backup_waits(client, auth_headers, monkeypatch):
    monkeypatch.setattr(vm_backup, "restore", lambda *a: (_ for _ in ()).throw(vm_backup.RestoreBusy("busy now")))
    r = client.post("/api/vms/backups/bk1/restore", headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "busy now"
    vm_qemu._save_vms([rec("vm-bz", "bz")])
    monkeypatch.setattr(vm_backup, "start", lambda *a: (_ for _ in ()).throw(vm_backup.BackupBusy("vm-bz", "held")))
    r = client.post("/api/vms/vm-bz/backup", headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"] == "held"
    vm_qemu._save_vms([])


@pytest.fixture
def plan_restore(tmp_path, monkeypatch):
    """A plan copy of vm-aaa and the machine's own folder holding its disks."""
    home = tmp_path / "vms"
    (home / "vm-aaa").mkdir(parents=True)
    (home / "vm-aaa" / "disk.qcow2").write_text("own")
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "disk.qcow2").write_text("from the copy")
    vm = rec("vm-aaa", "web", disk_path="/p/vms/vm-aaa/disk.qcow2")
    (copy / vm_backup_test.MACHINE_FILE).write_text(json.dumps({"vm": vm, "vm_dir": "/p/vms/vm-aaa"}))
    saved, fields = [], []
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(home / vm_id))
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [vm])
    monkeypatch.setattr(vm_qemu, "save_vms", lambda v: saved.append(v))
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, f, drop=(): fields.append((vm_id, dict(f), drop)))
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_backup, "_check", lambda cfg: None)
    yield NS(home=home / "vm-aaa", copy=str(copy), saved=saved, fields=fields)
    vm_places.release("vm-aaa")


def _half_copy(dest_files):
    """A cp that writes part of the copy, then fails (no space)."""

    def run(argv, timeout=0):
        dest = argv[-1].rstrip(os.sep)
        for name, text in dest_files.items():
            with open(os.path.join(dest, name), "w") as f:
                f.write(text)
        raise vm_tools.ToolError("cp: error writing 'disk.qcow2': No space left on device")

    return run


def test_a_plan_restore_that_fails_puts_the_machines_own_files_back(plan_restore, monkeypatch):
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", _half_copy({"disk.qcow2": "half", "extra.raw": "x"}))
    with pytest.raises(vm_tools.ToolError):
        vm_backup_test._restore_from(plan_restore.copy, "vm-aaa", False, None)
    assert sorted(os.listdir(plan_restore.home)) == ["disk.qcow2"]
    assert (plan_restore.home / "disk.qcow2").read_text() == "own" and plan_restore.saved == []
    kept = plan_restore.fields[0][1]["restore_kept"]
    assert os.path.basename(kept).startswith(".replaced-")
    assert plan_restore.fields[-1] == ("vm-aaa", {}, ("restore_kept",))
    assert "vm-aaa" not in vm_store.MOVING


def test_a_plan_restore_as_new_that_fails_leaves_nothing(plan_restore, monkeypatch, tmp_path):
    monkeypatch.setattr(vm_backup, "_new_identity", lambda cfg, name, taken: {**cfg, "id": "vm-new", "name": name})
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: (tmp_path / "vms" / vm_id).mkdir())
    monkeypatch.setattr(vm_backup_test.vm_tools, "run", _half_copy({"disk.qcow2": "half"}))
    with pytest.raises(vm_tools.ToolError):
        vm_backup_test._restore_from(plan_restore.copy, "vm-aaa", True, "web-2")
    assert not (tmp_path / "vms" / "vm-new").exists() and plan_restore.saved == []


def test_a_plan_restore_holds_the_machine_and_keeps_its_files_when_it_works(plan_restore, monkeypatch):
    seen = []

    def run(argv, timeout=0):
        seen.append(vm_qemu._running_or_held("vm-aaa"))
        with open(os.path.join(argv[-1], "disk.qcow2"), "w") as f:
            f.write("restored")
        return ""

    monkeypatch.setattr(vm_backup_test.vm_tools, "run", run)
    got = vm_backup_test._restore_from(plan_restore.copy, "vm-aaa", False, None)
    assert seen == [(False, vm_backup.RESTORING_SAID)]
    assert (plan_restore.home / "disk.qcow2").read_text() == "restored"
    saved = plan_restore.saved[-1][-1]
    assert saved["replaced_kept"] == got["kept"] and "restore_kept" not in saved
    with open(os.path.join(got["kept"], "disk.qcow2")) as f:
        assert f.read() == "own"


def test_setting_aside_that_fails_moves_back_what_it_moved(tmp_path, monkeypatch):
    home = tmp_path / "vm"
    home.mkdir()
    for name in ("a", "b"):
        (home / name).write_text(name)
    real_rename = os.rename
    moved = []

    def rename(src, dst):
        if moved and ".replaced-" in str(dst):
            raise OSError("busy")
        moved.append(src)
        return real_rename(src, dst)

    monkeypatch.setattr(vm_backup_test.os, "rename", rename)
    with pytest.raises(OSError):
        vm_backup_test._set_aside(str(home))
    monkeypatch.setattr(vm_backup_test.os, "rename", real_rename)
    assert sorted(os.listdir(home)) == ["a", "b"]


def test_a_restore_cut_off_by_a_restart_is_put_back_at_the_next_start(tmp_path, monkeypatch):
    home = tmp_path / "vm-c"
    kept = home / ".replaced-20261204-010203"
    kept.mkdir(parents=True)
    (kept / "disk.qcow2").write_text("own")
    (home / "disk.qcow2").write_text("half")
    (home / "half-dir").mkdir()
    vms = [
        rec("vm-c", "c", restore_kept=str(kept)),
        rec("vm-d", "d", restore_kept="/elsewhere/.replaced-1"),
        rec("vm-e", "e"),
    ]
    fields = []
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: vms)
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(tmp_path / vm_id))
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, f, drop=(): fields.append((vm_id, drop)))
    assert vm_backup_test.put_back_interrupted() == ["vm-c"]  # vm-d's kept folder isn't its own: left alone
    assert os.listdir(home) == ["disk.qcow2"] and (home / "disk.qcow2").read_text() == "own"
    assert fields == [("vm-c", ("restore_kept",))]
    with pytest.raises(OSError):
        vm_backup_test._put_back(str(home), str(home / ".replaced-gone"))


def test_a_machine_whose_restore_was_cut_off_does_not_start():
    ok, said = vm_qemu._start_qemu(rec("vm-cut", "cut", restore_kept="/x/.replaced-1"), 5901)
    assert ok is False and said == vm_store.RESTORE_CUT_SAID


# ---------------------------------------------------------------- ST-9: leftovers of a cut-off live backup


class Qmp:
    def __init__(self, fail=()):
        self.sent, self.fail = [], set(fail)

    def __call__(self, vm_id, cmd, args=None, timeout=30.0):
        self.sent.append((cmd, (args or {}).get("device"), (args or {}).get("name")))
        if cmd in self.fail:
            return {"error": {"desc": "no"}}
        return {"return": {}}


@pytest.fixture
def live_vm(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR)
    vm_dir = tmp_path / "vms" / "vm-live"
    vm_dir.mkdir(parents=True)
    (vm_dir / "disk.qcow2").write_bytes(b"MAIN")
    vm = rec("vm-live", "live", state="running", disk_path=str(vm_dir / "disk.qcow2"))
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / "vms" / vm_id / name))
    return NS(vm=vm, dir=vm_dir, tmp=tmp_path)


def _notes():
    return vm_backup.read_json(vm_backup._under_way_file(), {})


def test_a_backup_removes_the_snapshot_a_cut_off_backup_left(live_vm, monkeypatch):
    monkeypatch.setattr(vm_backup, "_snapshot_names", lambda p: ["mine", "kb-backup-0123abcd"])
    qmp = Qmp()
    seen_notes = []

    def convert(src, dst, fmt, **kw):
        seen_notes.append(_notes().get("vm-live"))
        shutil.copyfile(src, dst)

    dest = live_vm.tmp / "out"
    vm_backup.make_backup(
        live_vm.vm, "vbk_1", str(dest), "test", True, qmp=qmp, qga=lambda *a, **k: {}, convert=convert
    )
    delete = "blockdev-snapshot-delete-internal-sync"
    assert qmp.sent[0] == (delete, "drive0", "kb-backup-0123abcd")  # the old one first, "mine" untouched
    assert qmp.sent[1][0] == "blockdev-snapshot-internal-sync"
    assert seen_notes[0]["dest"] == str(dest) and seen_notes[0]["snapshot"] == qmp.sent[1][2]
    assert "vm-live" not in _notes()  # done: nothing left to sweep


def test_a_snapshot_that_stays_keeps_its_note(live_vm, monkeypatch):
    monkeypatch.setattr(vm_backup, "_snapshot_names", lambda p: [])
    qmp = Qmp(fail={"blockdev-snapshot-delete-internal-sync"})
    vm_backup.make_backup(
        live_vm.vm,
        "vbk_2",
        str(live_vm.tmp / "out2"),
        "test",
        True,
        qmp=qmp,
        qga=lambda *a, **k: {},
        convert=lambda src, dst, fmt, **kw: shutil.copyfile(src, dst),
    )
    assert _notes()["vm-live"]["snapshot"].startswith("kb-backup-")


def test_a_stopped_machines_leftover_goes_with_qemu_img(live_vm, monkeypatch):
    ran = []
    monkeypatch.setattr(vm_backup, "_snapshot_names", lambda p: ["kb-backup-89abcdef", "kb-backup-nothex!"])
    monkeypatch.setattr(vm_tools, "run", lambda argv, timeout=0: ran.append(argv) or "")
    disks = vm_backup.disks_of(live_vm.vm)
    assert vm_backup.clear_leftovers("vm-live", disks, False, Qmp()) is True
    assert ran == [[vm_tools.qemu_img(), "snapshot", "-d", "kb-backup-89abcdef", str(live_vm.dir / "disk.qcow2")]]

    def refuse(argv, timeout=0):
        raise vm_tools.ToolError("locked")

    monkeypatch.setattr(vm_tools, "run", refuse)
    assert vm_backup.clear_leftovers("vm-live", disks, False, Qmp()) is False
    monkeypatch.setattr(vm_backup, "_snapshot_names", lambda p: (_ for _ in ()).throw(OSError("asleep")))
    assert vm_backup.clear_leftovers("vm-live", disks, False, Qmp()) is False


def test_the_snapshot_list_comes_from_qemu_img_info(monkeypatch):
    info = {"snapshots": [{"name": "kb-backup-01234567"}, {"name": "x"}, "junk"]}
    monkeypatch.setattr(vm_tools, "image_info", lambda path: info)
    assert vm_backup._snapshot_names("/d.qcow2") == ["kb-backup-01234567", "x"]


def test_after_a_restart_the_cut_off_backups_are_swept(live_vm, monkeypatch):
    half = live_vm.tmp / "half"
    (half / "vm_data").mkdir(parents=True)
    whole = live_vm.tmp / "whole"
    whole.mkdir()
    (whole / "manifest.json").write_text("{}")
    vm_backup._note("vm-live", {"snapshot": "kb-backup-0123abcd", "dest": str(half)})
    vm_backup._note("vm-gone", {"snapshot": "kb-backup-11111111", "dest": str(whole)})
    vm_backup._note("vm-now", {"snapshot": "kb-backup-22222222", "dest": ""})
    monkeypatch.setattr(vm_backup, "_RUNNING", {"vm-now"})  # a backup running now is left alone
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [live_vm.vm])
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(vm_backup, "_snapshot_names", lambda p: ["kb-backup-0123abcd"])
    qmp = Qmp()
    assert sorted(vm_backup.sweep_interrupted(qmp)) == ["vm-gone", "vm-live"]
    assert qmp.sent == [("blockdev-snapshot-delete-internal-sync", "drive0", "kb-backup-0123abcd")]
    assert not half.exists() and whole.exists()  # a finished backup folder stays
    assert set(_notes()) == {"vm-now"}
    monkeypatch.setattr(vm_backup, "_RUNNING", set())
    vm_backup._note("vm-live", {"snapshot": "kb-backup-0123abcd", "dest": ""})
    assert vm_backup.sweep_interrupted(Qmp(fail={"blockdev-snapshot-delete-internal-sync"})) == ["vm-now"]
    assert set(_notes()) == {"vm-live"}  # its snapshot stayed: looked at again at the next start


def test_kiboto_puts_back_and_sweeps_before_it_starts_machines(monkeypatch):
    import time

    from backend import main
    from backend.api import vms as vms_api

    order = []
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(vm_backup_test, "put_back_interrupted", lambda: order.append("put back"))
    monkeypatch.setattr(vm_qemu, "adopt_running", lambda: order.append("adopt"))
    monkeypatch.setattr(vm_backup, "sweep_interrupted", lambda: order.append("sweep"))
    monkeypatch.setattr(vms_api, "_load_vms", lambda: [])
    monkeypatch.setattr(vm_qemu, "autostart_plan", lambda vms, skip=None: order.append("start") or [])
    main.autostart_vms()
    assert order == ["put back", "adopt", "sweep", "start"]
