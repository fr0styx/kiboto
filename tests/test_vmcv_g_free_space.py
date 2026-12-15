"""vmcv-g: "Free N GB" on a machine's Disk fact (vm_compact). qemu-img is a stand-in that works on
small files in a test folder (map, info, convert, compare); nothing here reads or writes a real
machine's disk, and no machine runs."""

import json
import os
import threading
import types
from pathlib import Path

import pytest

from backend.api import vm_compact as compact_api
from backend.services import pool_places, vm_backup, vm_clone, vm_compact, vm_move, vm_qemu, vm_store, vm_tools
from backend.services.jobs import job_manager

KIB = 1024
MIB = 1024 * KIB
G = vm_compact.GRAIN


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    root = tmp_path / "pool-a" / "vms"
    root.mkdir(parents=True)
    monkeypatch.setattr(pool_places, "vms_root", lambda d: str(root))
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: False)
    monkeypatch.setattr(vm_compact, "_fs_of", lambda path: "ext4")
    monkeypatch.setattr(vm_backup, "_RUNNING", set())
    monkeypatch.setattr(vm_move, "_free_bytes", lambda folder: 100 * MIB)
    return tmp_path


def _disk(path, data=MIB, zeros=2 * MIB):
    """A disk file: `data` bytes of data, then `zeros` bytes of written zeros (taken on the pool)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"kiboto!\x01" * (data // 8))
        f.write(bytes(zeros))
    return str(path)


def _write(tmp_path, vms):
    (tmp_path / "vms.json").write_text(json.dumps(vms))


def _read(tmp_path):
    return {v["id"]: v for v in json.loads((tmp_path / "vms.json").read_text())}


def _machine(tmp_path, **extra):
    disk = _disk(tmp_path / "pool-a" / "vms" / "vm-a" / "disk.qcow2")
    vms = [{"id": "vm-a", "name": "Office PC", "state": "stopped", "disk_path": disk, **extra}]
    vms.append(
        {
            "id": "vm-b",
            "name": "Den",
            "state": "stopped",
            "disk_path": _disk(tmp_path / "pool-a" / "vms" / "vm-b" / "disk.qcow2"),
        }
    )
    _write(tmp_path, vms)
    return vms


class Img:
    """qemu-img: every call recorded; map names the whole file as data at its own offset; convert
    leaves out the zero clusters; compare says what it is told."""

    def __init__(self, info=None, same=True, during_convert=None):
        self.calls, self.info, self.same, self.during_convert = [], info or {}, same, during_convert

    def __call__(self, argv, timeout=600.0, on_progress=None, cancelled=None):
        verb = argv[1]
        self.calls.append(argv[1:])
        if verb == "info":
            return json.dumps({"format": "qcow2", "virtual-size": 3 * MIB, **self.info})
        if verb == "map":
            size = os.path.getsize(argv[-1])
            return json.dumps(
                [{"start": 0, "length": size, "depth": 0, "present": True, "zero": False, "data": True, "offset": 0}]
            )
        if verb == "convert":
            if self.during_convert:
                self.during_convert()
            if cancelled and cancelled():
                raise vm_tools.ToolError("cancelled")
            src, dst = argv[-2], argv[-1]
            with open(src, "rb") as f, open(dst, "wb") as g:
                while block := f.read(G):
                    g.write(block.rstrip(b"\0") and block)  # the zero clusters are left out
            if on_progress:
                on_progress(100.0)
            return ""
        if verb == "compare":
            if on_progress:
                on_progress(50.0)
            if not self.same:
                raise vm_tools.ToolError("qemu-img exited 1")
            return "Images are identical.\n"
        raise AssertionError(argv)


# ---- how much comes back ----


def test_the_estimate_counts_the_zero_blocks_of_the_data(own_files):
    path = _disk(own_files / "d.qcow2", data=MIB, zeros=3 * MIB)
    est = vm_compact.estimate(path, "qcow2", Img())
    assert est["allocated"] == vm_compact.allocated(path) >= 4 * MIB - G
    assert MIB <= est["after"] < MIB + 6 * G  # the data and the new file's tables
    assert est["reclaim"] == est["allocated"] - est["after"]


def test_a_raw_disk_counts_its_zero_pieces(own_files):
    path = own_files / "d.raw"
    with open(path, "wb") as f:  # each 64 KB block: 16 KB of data, then 48 KB of zeros
        for _ in range(64):
            f.write(b"\x07" * (16 * KIB) + bytes(48 * KIB))
    est = vm_compact.estimate(str(path), "raw", Img())
    assert est["after"] == 1 * MIB  # three quarters of each block leave out


def test_compressed_parts_and_tiny_disks_count_as_data(own_files, monkeypatch):
    path = _disk(own_files / "d.qcow2", data=0, zeros=2 * MIB)
    parts = [(MIB, None), (MIB, MIB)]
    assert vm_compact._zero_share(path, "qcow2", parts) == 0.5  # the compressed half stays
    assert vm_compact._zero_share(path, "qcow2", [(G // 2, 0)]) == 0.0
    monkeypatch.setattr(vm_compact, "SAMPLES", 4)
    assert vm_compact._zero_share(path, "qcow2", [(MIB, 0)]) == 1.0


def test_the_map_must_be_readable(own_files):
    path = _disk(own_files / "d.qcow2")
    with pytest.raises(vm_tools.ToolError):
        vm_compact.estimate(path, "qcow2", lambda argv, **kw: "not json")
    weird = lambda argv, **kw: json.dumps([{"data": True, "zero": True, "length": MIB}, "x", {"data": False}])  # noqa: E731
    assert vm_compact._data_parts(path, "qcow2", weird) == []


# ---- when it is refused ----


def test_why_a_disk_cannot_be_made_smaller(own_files, monkeypatch):
    vms = _machine(own_files)
    vm = vms[0]
    no = lambda i: False  # noqa: E731
    assert vm_compact.quick_refusal(vm, vms, no) is None
    assert vm_compact.quick_refusal({**vm, "state": "paused"}, vms, no) == "running"
    assert vm_compact.quick_refusal(vm, vms, lambda i: i == "vm-a") == "running"
    assert vm_compact.quick_refusal({**vm, "compact_kept": {"paths": []}}, vms, no) == "kept"
    assert vm_compact.quick_refusal({**vm, "disk_base": "/b.qcow2"}, vms, no) == "linked"
    linked = [*vms, {"id": "vm-c", "cloned_from": "vm-a", "linked_clone": True}]
    assert vm_compact.quick_refusal(vm, linked, no) == "linked"
    picked = _disk(own_files / "elsewhere" / "mine.qcow2")  # a file the person picked: never touched
    assert vm_compact.quick_refusal({**vm, "disk_path": picked}, vms, no) == "no_disk"
    assert vm_compact.quick_refusal({**vm, "disk_format": "vmdk"}, vms, no) == "format"
    raw = {**vm, "disk_format": "raw"}
    assert vm_compact.quick_refusal(raw, vms, no) is None
    monkeypatch.setattr(vm_compact, "_fs_of", lambda path: "exfat")
    assert vm_compact.quick_refusal(raw, vms, no) == "holes"
    assert vm_compact.quick_refusal(vm, vms, no) is None  # a qcow2 needs no holes
    monkeypatch.setattr(vm_backup, "_RUNNING", {"vm-a"})
    assert vm_compact.quick_refusal(vm, vms, no) == "backup"
    assert vm_compact.disk_refusal({"snapshots": [{"name": "a"}]}) == "snapshots"
    assert vm_compact.disk_refusal({"encrypted": True}) == "encrypted"
    assert vm_compact.main_disk({"id": "vm-z"}) is None
    assert vm_compact.main_disk({**vm, "disk_path": vm["disk_path"][:-6] + ".img"}) is None


def test_a_machine_whose_disks_are_copied_is_refused(own_files):
    vms = _machine(own_files)
    job = job_manager.register("vm_clone", "x")
    try:
        assert vm_compact.quick_refusal({**vms[0], "cloning": job.id}, vms, lambda i: False) == "copying"
    finally:
        job_manager.finish(job.id, "done")


def test_the_check_reads_the_disk_and_the_room(own_files, monkeypatch):
    vms = _machine(own_files)
    got = vm_compact.check(vms[0], vms, lambda i: False, Img())
    assert got["why"] is None and got["reclaim"] > MIB
    assert got["needs"] == int(got["allocated"] * vm_compact.SLACK) and got["free"] == 100 * MIB
    assert vm_compact.check({**vms[0], "state": "running"}, vms, lambda i: False, Img())["why"] == "running"
    assert vm_compact.check(vms[0], vms, lambda i: False, Img({"snapshots": [{"id": "1"}]}))["why"] == "snapshots"
    assert vm_compact.check(vms[0], vms, lambda i: False, Img({"backing-filename": "/b"}))["why"] == "reads_other"
    monkeypatch.setattr(vm_move, "_free_bytes", lambda folder: MIB)
    assert vm_compact.check(vms[0], vms, lambda i: False, Img())["why"] == "space"


# ---- the job ----


def _steps():
    seen = []
    return seen, lambda pct, what: seen.append((round(pct), what))


def test_the_disk_is_made_smaller_and_the_old_one_kept(own_files):
    vms = _machine(own_files)
    disk = vms[0]["disk_path"]
    before = Path(disk).read_bytes()
    seen, progress = _steps()
    img = Img({"format-specific": {"type": "qcow2", "data": {"cluster-size": 65536}}})
    note = vm_compact._compact("vm-a", "job-1", progress, lambda: False, img)
    kept = os.path.join(os.path.dirname(disk), "disk-kept.qcow2")
    assert note["paths"] == [kept] and Path(kept).read_bytes() == before  # the disk as it was, untouched
    assert Path(disk).read_bytes() == before[:MIB]  # the new one: the data, without the zeros
    assert note["started"] is False and note["bytes"] >= 3 * MIB - G and note["freed"] > MIB
    convert = next(c for c in img.calls if c[0] == "convert")
    part = convert[-1]  # in a folder of its own beside the disk, which only Kiboto enters (A11-SEC-5)
    assert convert[convert.index("-o") + 1] == "cluster_size=65536"
    assert os.path.dirname(os.path.dirname(part)) == os.path.dirname(disk) and part.endswith("/disk.qcow2.part")
    assert os.path.basename(os.path.dirname(part)).startswith(vm_compact.STAGE)
    assert ["compare", "-p", "-f", "qcow2", "-F", "qcow2", disk, part] in img.calls
    assert seen[-1] == (80, "Office PC") and (60, "Office PC") in seen
    vm = _read(own_files)["vm-a"]
    assert vm["compact_kept"] == note and "cloning" not in vm and "reclaim" not in vm
    assert sorted(os.listdir(os.path.dirname(disk))) == ["disk-kept.qcow2", "disk.qcow2"]  # nothing else left
    assert _read(own_files)["vm-b"].get("compact_kept") is None  # never another machine


def test_it_cannot_start_while_its_disk_is_copied(own_files):
    from backend.services import vm_start_checks

    _machine(own_files)
    job = job_manager.register("vm_compact", "x")
    said = []

    def look():
        vm = _read(own_files)["vm-a"]
        said.append(vm_start_checks.start_problem(vm, [vm], lambda i: False)["slug"])

    try:
        vm_compact._compact("vm-a", job.id, lambda p, w: None, lambda: False, Img(during_convert=look))
    finally:
        job_manager.finish(job.id, "done")
    assert said == ["vm_still_copying"]


@pytest.mark.parametrize("what", ["mismatch", "changed", "started", "deleted", "refused", "space", "snapshots"])
def test_a_failed_check_leaves_the_machine_on_its_disk(own_files, monkeypatch, what):
    vms = _machine(own_files, reclaim={"bytes": 5, "at": 1})
    disk = vms[0]["disk_path"]
    before = Path(disk).read_bytes()
    img = Img(same=what != "mismatch")
    if what == "changed":
        img.during_convert = lambda: os.utime(disk, ns=(1, 1))
    elif what == "started":
        img.during_convert = lambda: monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda i, *a, **k: True)
    elif what == "deleted":
        img.during_convert = lambda: _write(own_files, [_read(own_files)["vm-b"]])
    elif what == "refused":
        _write(own_files, [{**vms[0], "compact_kept": {"paths": []}}, vms[1]])
    elif what == "space":
        monkeypatch.setattr(vm_move, "_free_bytes", lambda folder: MIB)
    elif what == "snapshots":
        img.info = {"snapshots": [{"id": "1"}]}
    with pytest.raises((RuntimeError, ValueError)):
        vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, img)
    assert Path(disk).read_bytes() == before
    assert sorted(os.listdir(os.path.dirname(disk))) == ["disk.qcow2"]  # no half-made copy left
    vm = _read(own_files).get("vm-a")
    assert vm is None or ("cloning" not in vm and (what == "refused") == bool(vm.get("compact_kept")))


def test_a_left_over_part_is_replaced_and_a_file_system_without_links_renames(own_files, monkeypatch):
    vms = _machine(own_files)
    disk = vms[0]["disk_path"]
    Path(disk + ".smaller.part").write_bytes(b"old try")
    monkeypatch.setattr(os, "link", lambda a, b: (_ for _ in ()).throw(OSError(1, "no links")))
    Path(os.path.dirname(disk), "disk-kept.qcow2").write_bytes(b"someone's")
    note = vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
    assert note["paths"] == [os.path.join(os.path.dirname(disk), "disk-kept-2.qcow2")]
    assert os.path.getsize(note["paths"][0]) == 3 * MIB and os.path.getsize(disk) == MIB


def test_the_job_says_how_it_went(own_files, monkeypatch):
    _machine(own_files)
    threads = []

    def thread(*a, **kw):
        threads.append(threading.Thread(*a, **kw))
        return threads[-1]

    # tests/conftest.py keeps the job's thread from starting; this test runs it for real and waits for it
    monkeypatch.setattr(vm_compact, "threading", types.SimpleNamespace(Thread=thread, Event=threading.Event))

    def wait(job_id):
        threads[-1].join(30)
        assert not threads[-1].is_alive(), "the job did not end"
        return job_manager.finished(job_id)

    job_id = vm_compact.start("vm-a", "Office PC", "admin", Img())
    assert wait(job_id)["status"] == "done"
    gate = threading.Event()
    _write(own_files, [{**_read(own_files)["vm-a"], "compact_kept": None}, _read(own_files)["vm-b"]])
    img = Img(during_convert=lambda: gate.wait(20))
    job_id = vm_compact.start("vm-a", "Office PC", "admin", img)
    assert job_manager.cancel(job_id, everyone=True)
    gate.set()
    done = wait(job_id)
    assert done["status"] == "cancelled" and done["error_id"] == "srv.vmx_vm_compact_failed"
    job_id = vm_compact.start("vm-b", "Den", None, Img(same=False))
    assert wait(job_id)["status"] == "error"


# ---- after: the kept copy ----


def test_the_kept_copy_goes_only_after_a_start(own_files):
    vms = _machine(own_files)
    note = vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
    vm = _read(own_files)["vm-a"]
    with pytest.raises(ValueError, match="Start the machine"):
        vm_compact.remove_kept(vm, list(_read(own_files).values()))
    with pytest.raises(ValueError, match="no kept copy"):
        vm_compact.remove_kept(vms[1], vms)
    vm_qemu._keep_started_with("vm-a", vm)  # it started from the smaller disk: not yet enough (A11-REL-6)
    assert _read(own_files)["vm-a"]["compact_kept"]["started"] is False
    assert vm_qemu._ran_from_its_disks(vm)  # it ran a while from it
    assert vm["compact_kept"]["started"] is True
    assert vm_compact.remove_kept(vm, list(_read(own_files).values())) == [os.path.realpath(note["paths"][0])]
    assert not os.path.exists(note["paths"][0]) and os.path.exists(vm["disk_path"])


def test_a_deleted_machine_takes_its_kept_copy_along(own_files):
    place = own_files / "pool-a" / "vms" / "moved" / "vm-a"
    disk = _disk(place / "disk.qcow2")
    kept = _disk(place / "disk-kept.qcow2")
    vm = {"id": "vm-a", "disk_path": disk, "compact_kept": {"paths": [kept]}, "moved_from": {"paths": []}}
    assert sorted(vm_move.drop_after_delete(vm, [])) == sorted(os.path.realpath(p) for p in (disk, kept))
    assert vm["moved_from"]["paths"] == []
    assert {"compact_kept", "reclaim"} <= set(vm_clone._NOT_COPIED)


# ---- the estimate after a stop ----


def test_the_space_is_read_after_a_stop(own_files, monkeypatch):
    _machine(own_files)
    monkeypatch.setattr(vm_compact, "SHOWN_FROM", MIB)
    vm_compact.look_after_stop("vm-a", Img())
    got = _read(own_files)["vm-a"]["reclaim"]
    assert got["bytes"] > MIB and got["at"] > 0
    monkeypatch.setattr(vm_compact, "SHOWN_FROM", 1024 * MIB)  # less than it: not offered
    vm_compact.look_after_stop("vm-a", Img())
    assert "reclaim" not in _read(own_files)["vm-a"]
    monkeypatch.setattr(vm_compact, "SHOWN_FROM", MIB)
    vm_compact.look_after_stop("vm-a", Img())
    vm_compact.look_after_stop("vm-a", Img({"snapshots": [{"id": "1"}]}))  # it can't be done: not offered
    assert "reclaim" not in _read(own_files)["vm-a"]
    vm_compact.look_after_stop("vm-a", Img({"backing-filename": "/b"}))
    vm_compact.look_after_stop("vm-a", lambda argv, **kw: (_ for _ in ()).throw(vm_tools.ToolError("gone")))
    vm_compact.look_after_stop("vm-x", Img())
    assert "reclaim" not in _read(own_files)["vm-a"]


def test_a_stop_runs_the_looks(own_files, monkeypatch):
    seen = []

    def bad(vm_id):
        raise OSError("no")

    monkeypatch.setattr(vm_qemu, "AFTER_STOP", [seen.append, bad])
    vm_qemu._forget_process("vm-a")
    assert seen == ["vm-a"]
    assert compact_api.MANAGE  # the routes' module adds vm_compact.look_after_stop when it is loaded


# ---- the routes ----


def test_the_routes(client, auth_headers, own_files, monkeypatch):
    _machine(own_files, state="running")
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id == "vm-a")
    r = client.get("/api/vms/vm-a/free-space", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["why"] == "running" and r.json()["refusal"] == vm_compact.REASONS["running"]
    assert client.post("/api/vms/vm-a/free-space", headers=auth_headers).json()["error"] == "vm_free_refused"
    assert client.get("/api/vms/vm-x/free-space", headers=auth_headers).status_code == 404
    _machine(own_files)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: False)
    monkeypatch.setattr(vm_tools, "run", Img())
    body = client.get("/api/vms/vm-a/free-space", headers=auth_headers).json()
    assert body["why"] is None and body["reclaim_bytes"] > MIB and body["name"] == "Office PC"
    started = []
    monkeypatch.setattr(vm_compact, "start", lambda vm_id, name, owner: started.append((vm_id, name, owner)) or "j:1")
    r = client.post("/api/vms/vm-a/free-space", headers=auth_headers)
    assert r.json() == {"job_id": "j:1"} and started == [("vm-a", "Office PC", "admin")]
    r = client.post("/api/vms/vm-a/free-space/kept/remove", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "vm_kept_copy_stays"
    kept = _disk(own_files / "pool-a" / "vms" / "vm-a" / "disk-kept.qcow2")
    vms = list(_read(own_files).values())
    vms[0]["compact_kept"] = {"paths": [kept], "started": True}
    _write(own_files, vms)
    r = client.post("/api/vms/vm-a/free-space/kept/remove", headers=auth_headers)
    assert r.json() == {"removed": 1} and "compact_kept" not in _read(own_files)["vm-a"]
