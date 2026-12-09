"""On ZFS a machines' folder that is a plain folder can't hold a dataset per machine (VM trial A, 8 Dec):
an empty one is made a dataset by itself, one with files is moved on a confirmed yes, never while a
machine runs, and its old folder is kept."""

import os
import shutil
from types import SimpleNamespace

import pytest

from backend.hardware.pal import generic_linux
from backend.services import kept_copies, vm_places, vm_qemu
from backend.services.jobs import job_manager


class FakePal:
    """A ZFS pool where the machines' folder is a plain folder until convert_to_subvolume runs."""

    def __init__(self, top):
        self.top = str(top)
        self.datasets: set[str] = set()
        self.converted: list[str] = []

    def can_convert(self, path):
        return os.path.isdir(path) and path not in self.datasets

    def convert_to_subvolume(self, path, before_swap=None):
        kept = f"{path}.before-dataset-20261208-120000"
        os.rename(path, kept)
        shutil.copytree(kept, path, symlinks=True)
        self.datasets.add(path)
        self.converted.append(path)
        return kept

    def _make_share_dir(self, path):
        os.mkdir(path)
        if os.path.dirname(path) in self.datasets:
            self.datasets.add(path)
            return "dataset"
        return "folder"


@pytest.fixture
def zfs(monkeypatch, tmp_path):
    top = tmp_path / "pool" / "vms"
    top.mkdir(parents=True)
    pal = FakePal(top)
    vms = [{"id": "vm-aaa", "name": "Den"}]
    running: set[str] = set()
    given: list[str] = []
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(vm_places, "root", lambda: str(top))
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(top / vm_id))
    monkeypatch.setattr(vm_places, "_pal", lambda: pal)
    monkeypatch.setattr(vm_places, "_give_to_web_user", lambda path: given.append(path))
    monkeypatch.setattr(
        vm_places,
        "_top_needs_dataset",
        lambda path: os.path.isdir(path) and path == str(top) and path not in pal.datasets,
    )
    monkeypatch.setattr(
        vm_places,
        "kind",
        lambda path: "dataset" if path in pal.datasets else "folder" if os.path.isdir(path) else "missing",
    )
    monkeypatch.setattr(vm_places, "_via", lambda op, here, **kw: here(**kw))
    monkeypatch.setattr("backend.owned.like_folder", lambda path, **_kw: None)
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: vms)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: vm_id in running)
    return SimpleNamespace(top=top, pal=pal, vms=vms, running=running, given=given)


def test_only_a_plain_folder_on_zfs_is_in_the_way(monkeypatch, tmp_path):
    monkeypatch.setattr(generic_linux, "fs_of", lambda path, *_a, **_kw: "zfs")
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path, *_a, **_kw: "")
    assert vm_places._top_needs_dataset(str(tmp_path))
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path, *_a, **_kw: "tank/vms")
    assert not vm_places._top_needs_dataset(str(tmp_path))
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path, *_a, **_kw: "")
    monkeypatch.setattr(generic_linux, "fs_of", lambda path, *_a, **_kw: "btrfs")  # subvolumes nest in folders
    assert not vm_places._top_needs_dataset(str(tmp_path))
    assert not vm_places._top_needs_dataset(str(tmp_path / "missing"))


@pytest.mark.parametrize("inside", [[], ["isos", "vm-gone/tpm"]])
def test_an_empty_machines_folder_becomes_a_dataset_before_the_machine(zfs, inside):
    for rel in inside:
        (zfs.top / rel).mkdir(parents=True)
    assert vm_places.make_here("vm-new") == "dataset"
    assert zfs.pal.converted == [str(zfs.top)] and str(zfs.top) in zfs.given
    assert not os.path.exists(f"{zfs.top}.before-dataset-20261208-120000")  # it held nothing: not kept
    assert all((zfs.top / rel).is_dir() for rel in inside)


def test_a_machines_folder_with_files_is_left_and_says_what_is_in_it(zfs):
    (zfs.top / "vm-aaa").mkdir()
    (zfs.top / "vm-aaa" / "disk.qcow2").write_text("disk")
    (zfs.top / "isos").mkdir()
    assert vm_places.make_here("vm-new") == "folder"  # a plain folder, as before; nothing moved
    assert zfs.pal.converted == []
    top = vm_places.top_state()
    assert top["path"] == str(zfs.top) and top["machines"] == ["Den"] and top["others"] == ["isos", "vm-new"]
    assert top["count"] == 3 and top["can_move"] and not top["empty"]
    place = vm_places.state({"id": "vm-aaa"})
    assert place["top"]["path"] == str(zfs.top) and not place["can_move"]
    assert str(zfs.top) in place["why_not"] and "plain folder" in place["why_not"]
    zfs.running.add("vm-aaa")
    assert vm_places.top_state()["can_move"] is False and "Den" in vm_places.top_state()["why_not"]
    with pytest.raises(vm_places.PlaceRefused, match="Den"):
        vm_places.move_top()
    with pytest.raises(vm_places.PlaceRefused, match="Den"):
        vm_places.top_here()  # the door checks again
    assert zfs.pal.converted == []


def test_the_confirmed_move_holds_every_machine_and_keeps_the_old_folder(zfs, monkeypatch):
    (zfs.top / "vm-aaa").mkdir()
    (zfs.top / "vm-aaa" / "disk.qcow2").write_text("disk")
    noted, seen, started, finished = [], [], [], []
    monkeypatch.setattr(
        job_manager, "finish", lambda job_id, status="done", error=None, **_kw: finished.append((job_id, status))
    )
    monkeypatch.setattr(kept_copies, "note", lambda path, origin, label="": noted.append((path, origin)) or "c1")
    real_job = vm_places._top_job

    def job(job_id, held):
        seen.append((vm_places.busy("vm-aaa"), vm_places._TOP_MOVING.is_set()))
        with pytest.raises(vm_places.PlaceRefused):
            vm_places.make_own("vm-new")  # no machine is made while the folder moves
        real_job(job_id, held)

    class Thread:
        def __init__(self, target, args, **_kw):
            self.run = lambda: target(*args)

        def start(self):
            started.append(1)
            self.run()

    monkeypatch.setattr(vm_places, "_top_job", job)
    monkeypatch.setattr(vm_places, "threading", SimpleNamespace(Thread=Thread))
    res = vm_places.move_top(owner="sam")
    assert started and seen == [(True, True)]
    assert finished == [(res["job_id"], "done")]
    kept = f"{zfs.top}.before-dataset-20261208-120000"
    assert noted == [(kept, "subvolume")] and (zfs.top / "vm-aaa" / "disk.qcow2").read_text() == "disk"
    assert os.path.isfile(os.path.join(kept, "vm-aaa", "disk.qcow2"))  # never deleted
    assert not vm_places.busy("vm-aaa") and not vm_places._TOP_MOVING.is_set()
    assert vm_places.top_state() == {}
    with pytest.raises(vm_places.PlaceRefused, match="dataset already"):
        vm_places.move_top()


def test_a_failed_move_is_said_and_lets_the_machines_go(zfs, monkeypatch):
    (zfs.top / "vm-aaa").mkdir()
    (zfs.top / "vm-aaa" / "disk.qcow2").write_text("disk")

    def fail(path, before_swap=None):
        raise RuntimeError("Not enough free space; nothing was changed.")

    monkeypatch.setattr(zfs.pal, "convert_to_subvolume", fail)
    finished = []
    monkeypatch.setattr(
        job_manager, "finish", lambda job_id, status="done", error=None, **_kw: finished.append((job_id, status, error))
    )
    assert vm_places.hold("vm-aaa", vm_places.TOP_SAID)
    vm_places._TOP_MOVING.set()
    vm_places._top_job("job:x", ["vm-aaa"])
    assert finished[0][:2] == ("job:x", "error") and "free space" in finished[0][2]
    assert not vm_places.busy("vm-aaa") and not vm_places._TOP_MOVING.is_set()


def test_a_held_machine_stops_the_move(zfs):
    (zfs.top / "vm-aaa").mkdir()
    (zfs.top / "vm-aaa" / "disk.qcow2").write_text("disk")
    assert vm_places.hold("vm-aaa", "restoring")
    try:
        assert "Den" in vm_places.top_state()["why_not"]
        with pytest.raises(vm_places.PlaceRefused):
            vm_places.move_top()
    finally:
        vm_places.release("vm-aaa")


def test_removing_an_empty_tree_never_removes_a_file(tmp_path):
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "c").mkdir()
    (tmp_path / "a" / "c" / "keep.txt").write_text("x")
    assert vm_places._only_empty_folders(str(tmp_path / "a" / "b"))
    assert not vm_places._only_empty_folders(str(tmp_path / "a"))
    assert not vm_places._only_empty_folders(str(tmp_path / "missing"))
    assert vm_places._remove_empty_tree(str(tmp_path / "a")) is False
    assert (tmp_path / "a" / "c" / "keep.txt").read_text() == "x" and not (tmp_path / "a" / "b").exists()
    os.symlink(str(tmp_path / "a"), str(tmp_path / "link"))
    (tmp_path / "d").mkdir()
    os.symlink(str(tmp_path / "a"), str(tmp_path / "d" / "l"))
    assert not vm_places._only_empty_folders(str(tmp_path / "d"))  # a link is something


def test_the_door_refuses_off_a_pool_or_once_it_is_a_dataset(zfs, monkeypatch):
    zfs.pal.datasets.add(str(zfs.top))
    with pytest.raises(vm_places.PlaceRefused, match="dataset already"):
        vm_places.top_here()
    monkeypatch.setattr(vm_places, "managed", lambda: False)
    with pytest.raises(vm_places.PlaceRefused):
        vm_places.top_here()
    assert vm_places.top_state() == {}


def test_the_move_route_asks_first_and_starts_a_job(client, auth_headers, zfs, monkeypatch):
    monkeypatch.setattr(vm_places, "move_top", lambda owner=None: {"job_id": "job:1"})
    res = client.post("/api/vms/machines-folder/dataset", headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"job_id": "job:1"}

    def refuse(owner=None):
        raise vm_places.PlaceRefused("Shut these machines down first: Den.")

    monkeypatch.setattr(vm_places, "move_top", refuse)
    res = client.post("/api/vms/machines-folder/dataset", headers=auth_headers)
    assert res.status_code == 409 and "Den" in res.text


@pytest.mark.real_confirmations
def test_the_move_route_needs_a_confirmation(client, auth_headers):
    res = client.post("/api/vms/machines-folder/dataset", headers=auth_headers)
    assert res.status_code == 428 and res.json()["action"] == "vm.place_top"
