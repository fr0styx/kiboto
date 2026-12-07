"""Each virtual machine in a dataset (ZFS) or subvolume (btrfs) of its own (ADR 0015).

Replication copies a dataset or a subvolume, while machines lived as plain folders under the
machines' folder (pool_places.vms_root). On a managed host (Kiboto OS) a new machine's folder is
made a dataset or subvolume of its own; on ZFS that needs the machines' folder to be a dataset,
which it is when Kiboto makes it. An existing machine is moved into one only on a person's yes,
while it is off (the share conversion, generic_linux.convert_to_subvolume): its old folder is
kept beside it until the machine's first good scheduled backup, then removed.

Root work goes through the host door (vm.place_make, vm.place_convert, vm.place_drop); each looks
names up under the machines' folder itself and takes only a machine id or a copy brought back.
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from typing import Any

from backend.config import DATA_DIR, logger
from backend.services import pool_places, vm_store

# what replication_engine.bring_back names a copy brought back beside the machine's folder
RESTORED = re.compile(r"[A-Za-z0-9_-]{1,64}\.restored-\d{8}-\d{6}")
# what convert_to_subvolume names the folder it keeps
KEPT = re.compile(r"[A-Za-z0-9_-]{1,64}\.before-(?:subvolume|dataset)-\d{8}-\d{6}")
_LOCK = threading.Lock()


class PlaceRefused(ValueError):
    """The machine's folder can't be moved; the message says why."""


def root() -> str:
    from backend import door

    place = pool_places.vms_root(DATA_DIR)
    return _door_root(place) if door.inside() else os.path.realpath(place)


def _door_root(place: str) -> str:
    """Inside the host door: the machines' folder only where it may be (the data folder's own `vms`,
    or a folder on a pool the kernel has mounted now, never one pools.json names), and only when no
    link is on the way to it. The web process can rename what is in a pool's top folder and in the
    data folder, so a link put in its place would have had root make folders and hand them to
    Kiboto's user wherever it pointed (PlaceRefused then)."""
    from backend import door_places

    norm = os.path.normpath(place)
    default = os.path.normpath(os.path.join(DATA_DIR, "vms"))
    if norm != default and not any(norm == p or norm.startswith(p + "/") for p in door_places.live_pools()):
        raise PlaceRefused("The machines' folder is not on a pool here.")
    try:
        fd = door_places.held(norm, also=(default,))
    except FileNotFoundError:
        return norm  # not made yet: make_here makes it, from its parent held open
    except OSError as e:
        raise PlaceRefused("The machines' folder is not where it was recorded.") from e
    os.close(fd)
    return norm


def path_of(vm_id: Any) -> str:
    return vm_store.vm_file(vm_id, "")


def managed() -> bool:
    """A host whose pools Kiboto runs, with the machines' folder on one of them (never on the
    system disk, where machines kept from before a pool stay plain folders)."""
    from backend.hardware.pal import system_disk

    return system_disk.applies() and not system_disk.on_it(root())


def kind(path: str) -> str:
    """ "dataset", "subvolume", "folder", or "missing"."""
    from backend.hardware.pal.generic_linux import is_subvolume, zfs_dataset_at

    if not os.path.isdir(path):
        return "missing"
    if zfs_dataset_at(path):
        return "dataset"
    return "subvolume" if is_subvolume(path) else "folder"


def busy(vm_id: str) -> bool:
    """The machine's folder is being moved: it must not start meanwhile (an empty disk would be
    made in place of the one being copied)."""
    with _LOCK:
        return vm_id in vm_store.MOVING


def hold(vm_id: str, said: str) -> bool:
    """Holds the machine as a move does (it doesn't start, move or restore meanwhile), `said`
    telling why; False when it is held already."""
    with _LOCK:
        if vm_id in vm_store.MOVING:
            return False
        vm_store.MOVING.add(vm_id)
        vm_store.HELD_SAID[vm_id] = said
        return True


def release(vm_id: str) -> None:
    with _LOCK:
        vm_store.MOVING.discard(vm_id)
        vm_store.HELD_SAID.pop(vm_id, None)


def _via(op: str, here: Any, **args: Any) -> Any:
    from backend import door

    return door.via(op, here, **args)


def _pal() -> Any:
    from backend.hardware.pal_storage import get_storage_platform

    return get_storage_platform()


# ---- a new machine's folder ----


def _through_door() -> bool:
    from backend import door

    return os.geteuid() != 0 and door.available()


def link_in_place() -> str:
    """Kiboto OS: the machines' folder when a link stands in its place, else "". The root service
    refuses such a link (never follows it), so a new machine is refused before it is recorded."""
    place = os.path.normpath(pool_places.vms_root(DATA_DIR))
    return place if _through_door() and os.path.islink(place) else ""


def make_own(vm_id: str) -> str:
    """A new machine's folder, a dataset or subvolume of its own where Kiboto runs the pools; a
    plain folder elsewhere or when that fails (never fails the machine's creation). Its kind."""
    path = path_of(vm_id)
    if not os.path.exists(path) and managed():
        try:
            _via("vm.place_make", make_here, vm_id=vm_id)
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VMs] %s gets a plain folder: %s", vm_id, e)
    os.makedirs(path, exist_ok=True)
    return kind(path)


def make_here(vm_id: str) -> str:
    """The host door's operation: the machine's folder made a dataset or subvolume (the machines'
    folder first, when it is not there yet, so ZFS can hold one per machine), owned like the
    folder above it."""
    from backend import owned

    path = path_of(vm_store.checked_vm_id(vm_id))
    if os.path.exists(path):
        return kind(path)
    if not managed():
        raise PlaceRefused("The machines' folder is not on a pool here.")
    make = getattr(_pal(), "_make_share_dir", None)
    if make is None:
        return "missing"
    top = root()
    if not os.path.exists(top):
        make(top)
        _give_to_web_user(top)
    made = str(make(path))
    owned.like_folder(path)
    return made


def _give_to_web_user(path: str) -> None:
    import pwd

    from backend.services import web_user

    try:
        pw = pwd.getpwnam(web_user.USER)
    except KeyError:
        return  # the web process runs as root here
    os.chown(path, pw.pw_uid, pw.pw_gid, follow_symlinks=False)  # a link put in its place keeps its target


# ---- an existing machine moved in, on a person's yes ----


def state(vm: dict[str, Any]) -> dict[str, Any]:
    """Where a machine's files are, for its window: kind, whether it can be moved into a dataset or
    subvolume of its own here (and why not), and the old folder kept after a move."""
    path = path_of(vm["id"])
    now = kind(path)
    why = ""
    if now == "folder":
        why = _why_not(path)
    return {
        "kind": now,
        "own": now in ("dataset", "subvolume"),
        "can_move": now == "folder" and not why,
        "why_not": why,
        "kept": str(vm.get("place_kept") or ""),
        "moving": busy(str(vm["id"])),
    }


def _why_not(path: str) -> str:
    if not managed():
        return "Only Kiboto OS keeps each machine in a dataset of its own."
    pal = _pal()
    if not (hasattr(pal, "can_convert") and pal.can_convert(path)):
        return (
            "This pool can't hold a dataset or subvolume per machine here (on ZFS the machines' "
            "folder must be a dataset itself)."
        )
    return ""


def convert(vm: dict[str, Any], owner: str | None = None) -> dict[str, Any]:
    """Moves a machine that is off into a dataset or subvolume of its own, as a job; {"job_id"}.
    The old folder is kept until the machine's first good scheduled backup."""
    from backend.services import vm_qemu
    from backend.services.jobs import job_manager

    vm_id = str(vm["id"])
    if vm_qemu.is_machine_running(vm_id):
        raise PlaceRefused("Shut the machine down first: its disks are copied while it is off.")
    why = _why_not(path_of(vm_id)) if kind(path_of(vm_id)) == "folder" else "It has a dataset of its own already."
    if why:
        raise PlaceRefused(why)
    with _LOCK:
        if vm_id in vm_store.MOVING:
            raise PlaceRefused("The machine is being moved already.")
        vm_store.MOVING.add(vm_id)
    name = str(vm.get("name") or vm_id)
    job = job_manager.register(
        "vm_place",
        f"Move {name} into its own dataset",
        owner=owner,
        title_id="jobs.t.vm_place",
        title_params={"name": name},
    )
    threading.Thread(target=_convert_job, args=(job.id, vm_id), daemon=True, name=f"vm-place-{vm_id}").start()
    return {"job_id": job.id}


def _convert_job(job_id: str, vm_id: str) -> None:
    from backend.services import vm_qemu
    from backend.services.jobs import job_manager

    try:
        res = _via("vm.place_convert", convert_here, vm_id=vm_id)
        vm_qemu.save_fields(vm_id, {"place_kept": str(res.get("kept") or "")})
        job_manager.finish(job_id)
    except (OSError, RuntimeError, ValueError) as e:  # a DoorError is a RuntimeError
        logger.warning("[VMs] %s was not moved into its own dataset: %s", vm_id, e)
        job_manager.finish(job_id, "error", str(e))
    finally:
        with _LOCK:
            vm_store.MOVING.discard(vm_id)


def convert_here(vm_id: str) -> dict[str, Any]:
    """The host door's operation: the machine (off, checked again here) moved into a dataset or
    subvolume with the same name and files; the old folder is kept. {"kept", "kind"}."""
    from backend.services import vm_qemu

    vm_id = vm_store.checked_vm_id(vm_id)
    if not any(v.get("id") == vm_id for v in vm_qemu.load_vms()):
        raise PlaceRefused("There is no such machine.")
    if vm_qemu.is_machine_running(vm_id):
        raise PlaceRefused("Shut the machine down first.")
    path = path_of(vm_id)
    pal = _pal()
    if not (hasattr(pal, "convert_to_subvolume") and pal.can_convert(path)):
        raise PlaceRefused("This machine's folder can't be made a dataset or subvolume here.")
    kept = pal.convert_to_subvolume(path)
    logger.warning("[VMs] %s is in its own %s now; its old folder is kept as %s", vm_id, kind(path), kept)
    return {"kept": kept, "kind": kind(path)}


def forget_kept(vm: dict[str, Any]) -> bool:
    """After the machine's first good scheduled backup: the folder kept from its move goes. Only a
    folder of that name directly in the machines' folder, and only this machine's own (a copy that
    took the note over must never remove the original's: OS10-APPSVM-7). True when one was removed."""
    from backend.services import vm_qemu

    kept = str(vm.get("place_kept") or "")
    if not kept:
        return False
    real = os.path.realpath(kept)
    name = os.path.basename(real)
    own = name.startswith(f"{vm.get('id')}.before-")
    if os.path.dirname(real) == root() and own and KEPT.fullmatch(name) and os.path.isdir(real):
        shutil.rmtree(real, ignore_errors=True)
    vm_qemu.save_fields(str(vm["id"]), {}, drop=("place_kept",))
    return True


# ---- removing one ----


def drop_after_delete(vm_id: str) -> None:
    """A deleted machine's emptied dataset or subvolume goes too (its local snapshots with it)."""
    path = path_of(vm_id)
    if managed() and kind(path) in ("dataset", "subvolume"):
        try:
            _via("vm.place_drop", drop_here, name=vm_id)
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VMs] the emptied folder of %s stays: %s", vm_id, e)


def drop_restored(path: str) -> None:
    """A copy brought back from another NAS for a restore, removed once its files are copied."""
    name = os.path.basename(os.path.realpath(path))
    if os.path.dirname(os.path.realpath(path)) != root() or not RESTORED.fullmatch(name):
        raise PlaceRefused("That is not a copy brought back for a machine.")
    _via("vm.place_drop", drop_here, name=name)


def _is_vm_id(name: Any) -> bool:
    try:
        vm_store.checked_vm_id(name)
        return True
    except ValueError:
        return False


def drop_here(name: str) -> bool:
    """The host door's operation: a dataset or subvolume directly in the machines' folder removed:
    a machine's, only once it is empty, or a copy brought back (…restored-YYYYmmdd-HHMMSS)."""
    from backend.services import replication_engine

    machine = _is_vm_id(name)
    if not machine and not RESTORED.fullmatch(name or ""):
        raise PlaceRefused("Only a machine's own dataset or a copy brought back is removed.")
    top = root()
    path = os.path.join(top, name)
    if os.path.dirname(os.path.realpath(path)) != top:
        raise PlaceRefused("That is not in the machines' folder.")
    now = kind(path)
    if now not in ("dataset", "subvolume"):
        raise PlaceRefused("That is not a dataset or subvolume of its own.")
    if machine and os.listdir(path):
        raise PlaceRefused("The machine's folder still holds files, so it is not removed.")
    if now == "dataset":
        from backend.hardware.pal.generic_linux import zfs_dataset_at

        replication_engine.run_tool(["zfs", "destroy", "-r", "--", zfs_dataset_at(path)])
        return True
    from backend import door

    if not door.inside():
        replication_engine.run_tool(["btrfs", "subvolume", "delete", "--", path])
        return True
    from backend import door_places, held_subvolume

    dfd = door_places.held(top, also=(os.path.join(DATA_DIR, "vms"),))
    try:  # by its id, from the machines' folder held open: never through a link put in its place
        if not held_subvolume.delete_at(dfd, name, top):
            raise PlaceRefused("That is not a dataset or subvolume of its own.")
    finally:
        os.close(dfd)
    return True
