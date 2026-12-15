"""A11-SEC-11: "Free N GB" and a move hold the machine as "Move into its own dataset" does
(vm_places.hold), so neither starts on a machine whose folder the other is changing; "Move into its
own dataset" also waits while a clone, import, move or "Free N GB" copies the machine's disks."""

import types

import pytest

from backend.services import vm_compact, vm_move, vm_places, vm_qemu
from tests.test_vmcv_g_free_space import Img, _machine, own_files  # noqa: F401  (the fixture)


class _NoThread:
    def __init__(self, *a, **kw):
        pass

    def start(self):
        pass


@pytest.fixture
def placeable(monkeypatch):
    """vm_places.convert would go ahead from its own checks: a plain folder on a pool that can hold one."""
    monkeypatch.setattr(vm_places, "kind", lambda path: "folder")
    monkeypatch.setattr(vm_places, "_why_not", lambda path: "")
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_places, "threading", types.SimpleNamespace(Thread=_NoThread))
    yield
    vm_places.release("vm-a")


def test_free_space_holds_the_machine_so_it_is_not_moved_meanwhile(own_files, placeable):  # noqa: F811
    vms = _machine(own_files)
    seen = []

    def meanwhile():
        seen.append(vm_places.busy("vm-a"))
        with pytest.raises(vm_places.PlaceRefused, match="being copied|made smaller"):
            vm_places.convert(vms[0])
        seen.append("refused")

    vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img(during_convert=meanwhile))
    assert seen == [True, "refused"]
    assert not vm_places.busy("vm-a")  # let go when the job is done


def test_free_space_waits_while_the_machine_is_moved(own_files):  # noqa: F811
    vms = _machine(own_files)
    assert vm_places.hold("vm-a", vm_qemu.vm_store.MOVING_SAID)
    try:
        assert vm_compact.quick_refusal(vms[0], vms, lambda i: False) == "moving"
        with pytest.raises(vm_compact.Refused) as e:
            vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
        assert e.value.code == "moving"
        assert vm_places.busy("vm-a")  # the other job's hold stays
    finally:
        vm_places.release("vm-a")
    assert "cloning" not in vm_qemu._load_vms()[0]


def test_a_move_holds_the_machine_and_waits_for_another_hold(own_files, monkeypatch, placeable):  # noqa: F811
    vms = _machine(own_files)
    target = str(own_files / "pool-b" / "vms")
    assert vm_places.hold("vm-a", "held")
    try:
        assert vm_move.refusal_code(vms[0], vms, lambda i: False, target) == "moving"
        with pytest.raises(vm_move.MoveRefused, match="being moved or restored"):
            vm_move._move_one("vm-a", target, lambda p, w: None, lambda: False, "job-1")
    finally:
        vm_places.release("vm-a")
    seen = []
    real_copy = vm_move.copy_checked

    def copy(src, dst, cancelled, step):
        seen.append(vm_places.busy("vm-a"))
        with pytest.raises(vm_places.PlaceRefused):
            vm_places.convert(_machine_now())
        return real_copy(src, dst, cancelled, step)

    def _machine_now():
        return next(v for v in vm_qemu._load_vms() if v["id"] == "vm-a")

    monkeypatch.setattr(vm_move, "copy_checked", copy)
    vm_move._move_one("vm-a", target, lambda p, w: None, lambda: False, "job-1")
    assert seen and all(seen)
    assert not vm_places.busy("vm-a")


def test_own_dataset_waits_while_the_disks_are_copied(own_files, placeable):  # noqa: F811
    from backend.services.jobs import job_manager

    vms = _machine(own_files)
    job = job_manager.register("vm_clone", "Copy Office PC")  # a clone, import, move or Free N GB
    try:
        with pytest.raises(vm_places.PlaceRefused, match="being copied"):
            vm_places.convert({**vms[0], "cloning": job.id})
        assert not vm_places.busy("vm-a")
    finally:
        job_manager.finish(job.id, "done")
    moved = vm_places.convert({**vms[0], "cloning": job.id})  # a mark left by a job that ended does not count
    assert vm_places.busy("vm-a")
    job_manager.finish(moved["job_id"], "done")
