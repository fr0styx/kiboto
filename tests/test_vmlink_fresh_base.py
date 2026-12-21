"""A linked copy shows the machine as it is when the copy is made, on every kind of storage.

qcow2 bases: a machine that already sits on a shared base (it has linked copies, or is one) and has
changed since gets a fresh read-only base made from its disk as it is now, in a job; it and the new
copy write on top of that one. A base other machines still use is never rewritten or removed; one
no machine uses any more goes. An unchanged machine and a template share the base they have.
ZFS clones and btrfs snapshots are taken at copy time; a machine there on a qcow2 base keeps that
base for its copy too. qemu-img is faked: an overlay is "overlay of <base>" plus the lines written
on it since, and a convert writes what the whole chain reads."""

import json
import os
import shutil
import threading
import time

import pytest

from backend.services import vm_clone, vm_places, vm_qemu, vm_store, vm_tools
from tests.vmr_helpers import rec

OVERLAY = "overlay of "


def _text(path):
    with open(path) as f:
        return f.read()


def _reads(path):
    """What a machine sees on the disk: its base's contents, then what was written on top."""
    text = _text(path)
    if not text.startswith(OVERLAY):
        return text
    first, _, rest = text.partition("\n")
    return _reads(first[len(OVERLAY) :]) + ("\n" + rest if rest else "")


def _write_on(path, line):
    with open(path, "a") as f:
        f.write("\n" + line)


@pytest.fixture
def tools(monkeypatch):
    calls = []

    def convert(src, dst, fmt="qcow2", **kw):
        calls.append(("convert", os.path.basename(src), os.path.basename(dst)))
        if kw.get("on_progress"):
            kw["on_progress"](100.0)
        with open(dst, "w") as f:
            f.write(_reads(src))

    def run(argv, timeout=60, **kw):
        calls.append((argv[1], os.path.basename(argv[-1])))
        if argv[1] == "create":
            with open(argv[-1], "w") as f:
                f.write(OVERLAY + argv[argv.index("-b") + 1])
        if argv[1] == "map":
            written = "\n" in _text(argv[-1])
            return json.dumps([{"start": 0, "length": 1024, "depth": 0 if written else 1, "data": True}])
        return ""

    def info(path, runner=None):
        text = _text(path)
        backing = text.partition("\n")[0][len(OVERLAY) :] if text.startswith(OVERLAY) else None
        return {"format": "qcow2", **({"backing-filename": backing} if backing else {})}

    monkeypatch.setattr(vm_tools, "convert", convert)
    monkeypatch.setattr(vm_tools, "run", run)
    monkeypatch.setattr(vm_tools, "image_info", info)
    return calls


def _wait(job_id):
    from backend.services.jobs import job_manager

    for _ in range(500):
        hit = next((j for j in job_manager.list(everyone=True)["history"] if j["id"] == job_id), None)
        if hit:
            return hit
        time.sleep(0.01)
    raise AssertionError("the job did not end")


def _machine(vm_id="vm-fsrc", **kw):
    vm_dir = os.path.dirname(vm_store.vm_file(vm_id, "x"))
    shutil.rmtree(vm_dir, ignore_errors=True)
    os.makedirs(vm_dir, exist_ok=True)
    disk = os.path.join(vm_dir, "disk.qcow2")
    with open(disk, "w") as f:
        f.write("SYSTEM")
    vm = rec(vm_id, kw.pop("name", "web"), disk_path=disk, **kw)
    vm_qemu._save_vms([vm])
    return vm


def _add(new):
    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([*vm_qemu.load_vms(), new])


def _byid():
    return {v["id"]: v for v in vm_qemu.load_vms()}


def _copy(vm_id, name):
    """A linked copy of the machine as it is stored now; the copy's record, once its job is done."""
    res = vm_clone.clone(_byid()[vm_id], vm_qemu.load_vms(), name, True, False, None, _add)
    if res["job_id"]:
        assert _wait(res["job_id"])["status"] == "done"
    return res, _byid()[res["vm_id"]]


def _bases():
    folder = os.path.join(os.path.dirname(os.path.dirname(vm_store.vm_file("vm-fsrc", "x"))), vm_clone.BASES)
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


@pytest.fixture(autouse=True)
def _no_old_bases():
    folder = os.path.join(os.path.dirname(os.path.dirname(vm_store.vm_file("vm-fsrc", "x"))), vm_clone.BASES)
    shutil.rmtree(folder, ignore_errors=True)
    yield
    shutil.rmtree(folder, ignore_errors=True)


# ---- qcow2 bases ----


def test_a_second_linked_copy_of_a_changed_machine_has_its_changes(tools):
    src = _machine()
    _, first = _copy(src["id"], "web-1")
    old_base = first["disk_base"]
    _write_on(src["disk_path"], "+ new app installed")
    res, second = _copy(src["id"], "web-2")
    assert res["job_id"]  # the fresh base is read from the whole disk: a job, as a full copy is
    assert _reads(second["disk_path"]) == "SYSTEM\n+ new app installed"
    assert _reads(first["disk_path"]) == "SYSTEM" and _text(old_base) == "SYSTEM"  # never rewritten
    now = _byid()[src["id"]]
    assert now["disk_base"] == second["disk_base"] != old_base and "cloning" not in now
    assert _reads(now["disk_path"]) == "SYSTEM\n+ new app installed"  # the original's own changes are kept
    assert _text(now["disk_path"]) == OVERLAY + second["disk_base"]  # on the fresh base, nothing on top yet
    assert not os.stat(second["disk_base"]).st_mode & 0o222 and _text(second["disk_base"]).startswith("SYSTEM")
    assert len(_bases()) == 2 and not [n for n in _bases() if not n.endswith(".qcow2")]
    assert not [n for n in os.listdir(os.path.dirname(src["disk_path"])) if n.startswith("disk.qcow2.")]


def test_an_unchanged_machine_shares_the_base_it_has(tools):
    src = _machine()
    _, first = _copy(src["id"], "web-1")
    res, second = _copy(src["id"], "web-2")
    assert res["job_id"] is None and second["disk_base"] == first["disk_base"] == _byid()[src["id"]]["disk_base"]
    assert not [c for c in tools if c[0] == "convert"] and len(_bases()) == 1


def test_a_copy_of_a_changed_linked_copy_has_its_changes(tools):
    src = _machine()
    _, first = _copy(src["id"], "web-1")
    _write_on(first["disk_path"], "+ the copy's own work")
    _, again = _copy(first["id"], "web-1-copy")
    assert _reads(again["disk_path"]) == "SYSTEM\n+ the copy's own work"
    assert _reads(_byid()[first["id"]]["disk_path"]) == "SYSTEM\n+ the copy's own work"
    assert _reads(src["disk_path"]) == "SYSTEM" and _byid()[src["id"]]["disk_base"] == first["disk_base"]
    assert len(_bases()) == 2  # the original still reads the first base


def test_a_base_no_machine_uses_any_more_goes(tools):
    src = _machine()
    _, first = _copy(src["id"], "web-1")
    old_base = first["disk_base"]
    with vm_qemu.VMS_LOCK:  # the first copy was deleted
        vm_qemu.save_vms([v for v in vm_qemu.load_vms() if v["id"] != first["id"]])
    _write_on(src["disk_path"], "+ later")
    _, second = _copy(src["id"], "web-2")
    assert not os.path.exists(old_base) and _bases() == [os.path.basename(second["disk_base"])]
    assert _reads(second["disk_path"]) == _reads(_byid()[src["id"]]["disk_path"]) == "SYSTEM\n+ later"


def test_the_original_is_held_while_its_fresh_base_is_made(tools, monkeypatch):
    from backend.api import vms as vms_api

    src = _machine()
    _copy(src["id"], "web-1")
    _write_on(src["disk_path"], "+ more")
    go, inside = threading.Event(), threading.Event()
    real = vm_tools.convert

    def slow(*a, **kw):
        inside.set()
        go.wait(5)
        real(*a, **kw)

    monkeypatch.setattr(vm_tools, "convert", slow)
    res = vm_clone.clone(_byid()[src["id"]], vm_qemu.load_vms(), "web-2", True, False, None, _add)
    assert inside.wait(5)
    held = _byid()[src["id"]]
    assert vm_clone.still_copying(held) and vms_api.delete_hold(held, vm_qemu.load_vms())
    with pytest.raises(vm_clone.CopyRefused) as e:  # no second copy reads it meanwhile
        vm_clone.clone(held, vm_qemu.load_vms(), "web-3", True, False, None, _add)
    assert e.value.text_key == "srv.vmx_still_copying"
    go.set()
    assert _wait(res["job_id"])["status"] == "done"
    assert not vm_clone.still_copying(_byid()[src["id"]]) and "cloning" not in _byid()[src["id"]]


def test_a_failed_fresh_base_leaves_the_original_as_it_was(tools, monkeypatch):
    src = _machine()
    _, first = _copy(src["id"], "web-1")
    _write_on(src["disk_path"], "+ mine")
    before = _text(src["disk_path"])

    def broken(*a, **k):
        raise vm_tools.ToolError("No space left on device")

    monkeypatch.setattr(vm_tools, "convert", broken)
    res = vm_clone.clone(_byid()[src["id"]], vm_qemu.load_vms(), "web-2", True, False, None, _add)
    assert _wait(res["job_id"])["status"] == "error"
    now = _byid()[src["id"]]
    assert _text(src["disk_path"]) == before and now["disk_base"] == first["disk_base"] and "cloning" not in now
    assert res["vm_id"] not in _byid() and _bases() == [os.path.basename(first["disk_base"])]


def test_the_original_keeps_its_disk_when_it_was_started_meanwhile(tools, monkeypatch):
    src = _machine()
    _, first = _copy(src["id"], "web-1")
    _write_on(src["disk_path"], "+ mine")
    before = _text(src["disk_path"])
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: vm_id == src["id"])
    _, second = _copy(src["id"], "web-2")
    assert _reads(second["disk_path"]) == "SYSTEM\n+ mine"  # the copy is right all the same
    assert _text(src["disk_path"]) == before and _byid()[src["id"]]["disk_base"] == first["disk_base"]
    assert len(_bases()) == 2


def test_when_qemu_img_cant_tell_a_fresh_base_is_made(tools, monkeypatch):
    src = _machine()
    _copy(src["id"], "web-1")
    _write_on(src["disk_path"], "+ unseen")
    real = vm_tools.run

    def no_map(argv, timeout=60, **kw):
        if argv[1] == "map":
            raise vm_tools.ToolError("Could not open the image")
        return real(argv, timeout, **kw)

    monkeypatch.setattr(vm_tools, "run", no_map)
    _, second = _copy(src["id"], "web-2")
    assert _reads(second["disk_path"]) == "SYSTEM\n+ unseen"


def test_a_template_keeps_its_one_base(tools):
    from backend.services import vm_templates

    tpl = _machine("vm-ftpl", template=True, template_at=1)
    for name in ("kid-1", "kid-2", "kid-3"):
        res = vm_templates.new_from(_byid()[tpl["id"]], vm_qemu.load_vms(), name, True, None, _add)
        assert res["job_id"] is None
    bases = {v["disk_base"] for v in _byid().values()}
    assert len(bases) == 1 and len(_bases()) == 1 and not [c for c in tools if c[0] in ("map", "convert")]


# ---- ZFS clones and btrfs snapshots ----


def _qcow2_on(base):
    """A qcow2 header naming `base` as its backing file (what vm_tools.header_refs reads)."""
    name = base.encode()
    head = b"QFI\xfb" + (3).to_bytes(4, "big") + (104).to_bytes(8, "big") + len(name).to_bytes(4, "big")
    return head + b"\0" * (104 - len(head)) + name


@pytest.fixture(params=["dataset", "subvolume"])
def storage(request, monkeypatch, tools):
    """The machine in a dataset (ZFS) or subvolume (btrfs) of its own; vm_places.link copies its
    folder as it is at that moment, as the storage's snapshot does."""
    made, state = [], {"on": True}

    def link(vm_id, new_id, **_kw):
        made.append(new_id)
        shutil.copytree(os.path.dirname(vm_store.vm_file(vm_id, "x")), os.path.dirname(vm_store.vm_file(new_id, "x")))
        snap = f"tank/vms/{vm_id}@kiboto-linked-{new_id}" if request.param == "dataset" else ""
        return {"kind": request.param, "snapshot": snap}

    monkeypatch.setattr(vm_places, "can_link", lambda vm_id, **_kw: state["on"])
    monkeypatch.setattr(vm_places, "link", link)
    return {"kind": request.param, "made": made, "state": state}


def test_a_storage_copy_has_the_changes_made_since_the_last_one(storage):
    src = _machine("vm-fsrc", disk_format="raw")
    _, first = _copy(src["id"], "web-1")
    _write_on(src["disk_path"], "+ since")
    _, second = _copy(src["id"], "web-2")
    assert _text(first["disk_path"]) == "SYSTEM" and _text(second["disk_path"]) == "SYSTEM\n+ since"
    assert len(storage["made"]) == 2 and _bases() == []
    assert bool(second.get("place_link")) == (storage["kind"] == "dataset")


def test_a_storage_copy_of_a_machine_on_a_qcow2_base_keeps_that_base(storage):
    src = _machine()
    storage["state"]["on"] = False
    _, first = _copy(src["id"], "web-1")  # made while the machine was in a plain folder
    storage["state"]["on"] = True
    base = os.path.realpath(first["disk_base"])
    with open(src["disk_path"], "wb") as f:
        f.write(_qcow2_on(base))  # its own disk on the base, as qemu-img writes it
    _, copy = _copy(src["id"], "web-2")  # now in a dataset or subvolume of its own
    assert copy["disk_base"] == base and vm_store.main_disk_base(copy, copy["disk_path"]) == (base, None)
    assert vm_clone.prune_bases(vm_qemu.load_vms()) == [] and os.path.exists(base)
    with vm_qemu.VMS_LOCK:  # the original and the first copy deleted: the base stays for this copy
        vm_qemu.save_vms([v for v in vm_qemu.load_vms() if v["id"] == copy["id"]])
    assert vm_clone.prune_bases(vm_qemu.load_vms()) == [] and os.path.exists(base)
