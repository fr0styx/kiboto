"""Each virtual machine in a dataset (ZFS) or subvolume (btrfs) of its own (ADR 0015).

Replication copies a dataset or a subvolume, while machines lived as plain folders under the
machines' folder (pool_places.vms_root). On a managed host (Kiboto OS) a new machine's folder is
made a dataset or subvolume of its own; on ZFS that needs the machines' folder to be a dataset,
which it is when Kiboto makes it. An existing machine is moved into one only on a person's yes,
while it is off (the share conversion, generic_linux.convert_to_subvolume): its old folder is
kept beside it until the machine's first good scheduled backup, then removed.

Root work goes through the host door (vm.place_make, vm.place_convert, vm.place_drop, vm.place_link,
vm.place_top); each looks names up under the machines' folder itself and takes only a machine id or a
copy brought back.

On ZFS a machines' folder that is a plain folder (made by hand, or by a version before ADR 0015) can't
hold a dataset per machine. When it holds nothing but empty folders, making a machine's own dataset
makes it a dataset first. When it holds files, the machine's Backups tab names what is in it and offers
the move as a confirmed action (vm.place_top), while every machine is off: a dataset beside it gets a
copy and takes its name (the share conversion), and the old folder is kept, listed in Kept copies.

A linked copy of a machine in a dataset or subvolume of its own is made by the storage itself
(vm.place_link): on ZFS a snapshot of the machine's dataset (<dataset>@kiboto-linked-<copy's id>)
and a clone of it as the copy's dataset, so the copy holds only what changes after; on btrfs a
writable snapshot of the machine's subvolume, which shares its blocks but depends on nothing. A ZFS
clone needs its snapshot, and the snapshot its dataset: while a copy uses it, neither the original
machine nor that snapshot is deleted (linked_copies, copies_using_snapshot), and the snapshot goes
with the copy's dataset (drop_here).
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import threading
from typing import Any

from backend.config import DATA_DIR, logger
from backend.services import pool_places, vm_store

# what replication_engine.bring_back names a copy brought back beside the machine's folder
RESTORED = re.compile(r"[A-Za-z0-9_-]{1,64}\.restored-\d{8}-\d{6}")
# what convert_to_subvolume names the folder it keeps
KEPT = re.compile(r"[A-Za-z0-9_-]{1,64}\.before-(?:subvolume|dataset)-\d{8}-\d{6}")
# the snapshot a linked copy on ZFS is a clone of: <the original's dataset>@kiboto-linked-<the copy's id>
LINK_TAG = "kiboto-linked-"
# what a machine's run leaves in its folder, never carried into a linked copy (nor sockets)
_RUN_FILES = frozenset({"qemu.pid", "qemu.log", "swtpm.log", "qemu_last_error.log", "kiboto-machine.json"})
_LOCK = threading.Lock()
TOP_SAID = "The machines' folder is being moved into a dataset of its own; start the machine when that is done."
_TOP_MOVING = threading.Event()  # set while the machines' folder is moved (no machine is made meanwhile)
_LISTED = 50  # names of what is in the machines' folder, at most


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
    if _TOP_MOVING.is_set():
        raise PlaceRefused(
            "The machines' folder is being moved into a dataset of its own; try again when that is done."
        )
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

    vm_id = vm_store.checked_vm_id(vm_id)
    # the machines' folder first (inside the door root() refuses a link on the way to it), then the
    # machine's own: a name that is there already counts only as a real folder, never through a link
    if not managed():
        raise PlaceRefused("The machines' folder is not on a pool here.")
    top = root()
    path = os.path.join(top, vm_id)
    if os.path.islink(path):
        raise PlaceRefused("The machine's folder is a link, not a folder.")
    if os.path.exists(path):
        return kind(path)
    if os.path.exists(top) and _top_needs_dataset(top):
        _empty_top_to_dataset(top)
    make = getattr(_pal(), "_make_share_dir", None)
    if make is None:
        return "missing"
    if not os.path.exists(top):
        make(top)
        _give_to_web_user(top)
    made = str(make(path))
    owned.like_folder(path)
    return made


def _give_to_web_user(path: str | int) -> None:
    """A folder, by its path or held open, becomes the web user's."""
    import pwd

    from backend.services import web_user

    try:
        pw = pwd.getpwnam(web_user.USER)
    except KeyError:
        return  # the web process runs as root here
    if isinstance(path, int):
        os.fchown(path, pw.pw_uid, pw.pw_gid)
        return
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
        "top": top_state() if now == "folder" else {},
    }


def _why_not(path: str) -> str:
    if not managed():
        return "Only Kiboto OS keeps each machine in a dataset of its own."
    top = os.path.dirname(path.rstrip("/"))
    if _top_needs_dataset(top):
        return f"The machines' folder {top} is a plain folder; on ZFS it must be a dataset itself first."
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
    if _copying(vm):  # a clone, import, move or "Free N GB" fills or copies its disks (A11-SEC-11)
        raise PlaceRefused("Its disks are being copied now; move it when that is done.")
    why = _why_not(path_of(vm_id)) if kind(path_of(vm_id)) == "folder" else "It has a dataset of its own already."
    if why:
        raise PlaceRefused(why)
    with _LOCK:
        if vm_id in vm_store.MOVING:
            raise PlaceRefused(vm_store.HELD_SAID.get(vm_id) or "The machine is being moved already.")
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


def _copying(vm: dict[str, Any]) -> bool:
    """A job that runs now fills or copies the machine's disks (vm_clone.still_copying, read here
    without importing vm_clone, which imports this module)."""
    from backend.services.jobs import job_manager

    job_id = vm.get("cloning")
    return bool(job_id) and any(j.get("id") == job_id for j in job_manager.list(everyone=True)["active"])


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


# ---- the machines' folder itself, a plain folder on ZFS ----


def _top_needs_dataset(top: str) -> bool:
    """A machines' folder on ZFS that is a plain folder: it can't hold a dataset per machine."""
    from backend.hardware.pal.generic_linux import fs_of, zfs_dataset_at

    return os.path.isdir(top) and not os.path.islink(top) and fs_of(top) == "zfs" and not zfs_dataset_at(top)


def _only_empty_folders(path: str, most: int = 1000) -> bool:
    """`path` holds nothing but folders that hold nothing but folders (a link or a file is something)."""
    left, seen = [path], 0
    while left:
        try:
            with os.scandir(left.pop()) as entries:
                for ent in entries:
                    seen += 1
                    if seen > most or not ent.is_dir(follow_symlinks=False):
                        return False
                    left.append(ent.path)
        except OSError:
            return False
    return True


def _remove_empty_tree(path: str) -> bool:
    """`path` and its empty folders removed deepest first, by rmdir alone: a file that turned up meanwhile
    keeps its folder and the ones above it. True when it is gone."""
    for here, _dirs, _files in os.walk(path, topdown=False):
        with contextlib.suppress(OSError):
            os.rmdir(here)
    return not os.path.lexists(path)


def _convert_top(top: str) -> str:
    """The machines' folder made a dataset with the same name and files (the share conversion: a copy in a
    dataset beside it takes its name). Returns the old folder, kept; "" when it held only empty folders
    and is removed."""
    kept = str(_pal().convert_to_subvolume(top))
    _give_to_web_user(top)
    if _only_empty_folders(kept) and _remove_empty_tree(kept):
        return ""
    return kept


def _empty_top_to_dataset(top: str) -> None:
    """Before a machine's own dataset is made: a plain machines' folder that holds nothing but empty
    folders becomes a dataset. One that holds files stays as it is (the machine gets a plain folder, and
    its Backups tab offers the move)."""
    pal = _pal()
    if not _only_empty_folders(top) or not (hasattr(pal, "can_convert") and pal.can_convert(top)):
        return
    try:
        _convert_top(top)
        logger.info("[VMs] the empty machines' folder %s is a dataset now", top)
    except (OSError, RuntimeError) as e:
        logger.warning("[VMs] the machines' folder %s stays a plain folder: %s", top, e)


def _running_in(top: str, held_too: bool = True) -> list[str]:
    """The machines that run now, or are held (moved, restored) when `held_too`, recorded or with a
    folder in `top`. The move itself holds every machine, so the door asks only which run."""
    from backend.services import vm_qemu

    names = {str(v.get("id")): str(v.get("name") or v.get("id")) for v in vm_qemu.load_vms()}
    try:
        here = {n for n in os.listdir(top) if _is_vm_id(n)}
    except OSError:
        here = set()
    ids = sorted(set(names) | here)
    return [names.get(i, i) for i in ids if (held_too and busy(i)) or vm_qemu.is_machine_running(i)]


def top_state() -> dict[str, Any]:
    """The machines' folder when it keeps machines from a dataset of their own (a plain folder on ZFS):
    its path, the machines and other things in it, and whether it can be moved into a dataset now (and
    why not). {} when it is not in the way."""
    from backend.services import vm_qemu

    if not managed():
        return {}
    top = root()
    if not _top_needs_dataset(top):
        return {}
    names = {str(v.get("id")): str(v.get("name") or v.get("id")) for v in vm_qemu.load_vms()}
    try:
        entries = sorted(os.listdir(top))
    except OSError:
        entries = []
    machines = [names[n] for n in entries if n in names]
    others = [n for n in entries if n not in names]
    pal = _pal()
    why = ""
    if not (hasattr(pal, "can_convert") and pal.can_convert(top)):
        why = f"{top} can't be made a dataset here: the folder above it is not a ZFS dataset."
    elif running := _running_in(top):
        why = "Shut these machines down first: " + ", ".join(running[:_LISTED]) + "."
    elif _TOP_MOVING.is_set():
        why = "The machines' folder is being moved already."
    return {
        "path": top,
        "empty": _only_empty_folders(top),
        "machines": machines[:_LISTED],
        "others": others[:_LISTED],
        "count": len(entries),
        "can_move": not why,
        "why_not": why,
    }


def move_top(owner: str | None = None) -> dict[str, Any]:
    """Moves the machines' folder into a dataset of its own, as a job, while every machine is off and
    held (none starts, moves or is restored meanwhile). {"job_id"}."""
    from backend.services import vm_qemu
    from backend.services.jobs import job_manager

    now = top_state()
    if not now:
        raise PlaceRefused("The machines' folder is a dataset already, or not on a ZFS pool.")
    if not now["can_move"]:
        raise PlaceRefused(str(now["why_not"]))
    ids = sorted({str(v.get("id")) for v in vm_qemu.load_vms()})
    held = [i for i in ids if hold(i, TOP_SAID)]
    if len(held) != len(ids):
        for i in held:
            release(i)
        raise PlaceRefused("A machine is being moved or restored; try again when that is done.")
    _TOP_MOVING.set()
    job = job_manager.register(
        "vm_place", "Move the machines' folder into a dataset", owner=owner, title_id="jobs.t.vm_place_top"
    )
    threading.Thread(target=_top_job, args=(job.id, held), daemon=True, name="vm-place-top").start()
    return {"job_id": job.id}


def _top_job(job_id: str, held: list[str]) -> None:
    from backend.services import kept_copies
    from backend.services.jobs import job_manager

    try:
        res = _via("vm.place_top", top_here)
        kept = str(res.get("kept") or "")
        if kept:
            kept_copies.note(kept, "subvolume", "Virtual machines")
        job_manager.finish(job_id)
    except (OSError, RuntimeError, ValueError) as e:  # a DoorError is a RuntimeError
        logger.warning("[VMs] the machines' folder was not moved into a dataset: %s", e)
        job_manager.finish(job_id, "error", str(e))
    finally:
        _TOP_MOVING.clear()
        for i in held:
            release(i)


def top_here() -> dict[str, Any]:
    """The host door's operation: the machines' folder, a plain folder on ZFS, made a dataset with the
    same name and files while no machine runs (checked again here). The old folder is kept, unless it
    held only empty folders. {"kept", "kind"}."""
    if not managed():
        raise PlaceRefused("The machines' folder is not on a pool here.")
    top = root()
    if not _top_needs_dataset(top):
        raise PlaceRefused("The machines' folder is a dataset already, or not on a ZFS pool.")
    pal = _pal()
    if not (hasattr(pal, "convert_to_subvolume") and pal.can_convert(top)):
        raise PlaceRefused("The machines' folder can't be made a dataset here.")
    running = _running_in(top, held_too=False)
    if running:
        raise PlaceRefused("Shut these machines down first: " + ", ".join(running[:_LISTED]) + ".")
    kept = _convert_top(top)
    logger.warning("[VMs] the machines' folder %s is a dataset now; its old folder is kept as %s", top, kept or "-")
    return {"kept": kept, "kind": kind(top)}


# ---- a linked copy, made by the storage ----


def can_link(vm_id: str) -> bool:
    """The machine is in a dataset or subvolume of its own on a pool Kiboto runs: its linked copy
    is a storage clone or snapshot (link), not a qcow2 disk on a shared base."""
    return managed() and kind(path_of(vm_id)) in ("dataset", "subvolume")


def link(vm_id: str, new_id: str) -> dict[str, Any]:
    """The linked copy's folder, made from the machine's own (off): {"kind", "snapshot"} (the ZFS
    snapshot the copy is a clone of, "" on btrfs). Nothing is left behind when it fails."""
    return _via("vm.place_link", link_here, vm_id=vm_id, new_id=new_id)


def link_here(vm_id: str, new_id: str) -> dict[str, Any]:
    """The host door's operation: the machine (off, checked again here) cloned by the storage into
    the new machine's folder, which must not exist yet. {"kind", "snapshot"}."""
    from backend.services import replication_engine, vm_qemu

    vm_id, new_id = vm_store.checked_vm_id(vm_id), vm_store.checked_vm_id(new_id)
    if vm_id == new_id or not any(v.get("id") == vm_id for v in vm_qemu.load_vms()):
        raise PlaceRefused("There is no such machine.")
    if vm_qemu.is_machine_running(vm_id):
        raise PlaceRefused("Shut the machine down first.")
    if not managed():
        raise PlaceRefused("The machines' folder is not on a pool here.")
    src, dst = path_of(vm_id), path_of(new_id)
    if os.path.lexists(dst):
        raise PlaceRefused("The copy's folder is there already.")
    now = kind(src)
    if now == "dataset":
        snap = _zfs_link(vm_id, new_id, src)
    elif now == "subvolume":
        replication_engine.run_tool(["btrfs", "subvolume", "snapshot", "--", src, dst])
        snap = ""
    else:
        raise PlaceRefused("Only a machine in a dataset or subvolume of its own is copied by the storage.")
    _tidy_copy(dst)
    logger.info("[VMs] %s is a linked copy of %s (%s)", new_id, vm_id, snap or now)
    return {"kind": kind(dst), "snapshot": snap}


def _zfs_link(vm_id: str, new_id: str, src: str) -> str:
    """A snapshot of the machine's dataset and a clone of it beside it, as the copy's dataset; the
    snapshot goes again when the clone could not be made."""
    from backend.hardware.pal.generic_linux import zfs_dataset_at
    from backend.services import replication_engine

    top, own = zfs_dataset_at(root()), zfs_dataset_at(src)
    if not top or own != f"{top}/{vm_id}":
        raise PlaceRefused("The machine's dataset is not one of the machines' dataset's own.")
    snap = f"{own}@{LINK_TAG}{new_id}"
    clone = f"{top}/{new_id}"
    replication_engine.run_tool(["zfs", "snapshot", "--", snap])
    try:
        replication_engine.run_tool(["zfs", "clone", "--", snap, clone])
    except (OSError, RuntimeError):
        _drop_half_clone(clone, snap)
        try:
            replication_engine.run_tool(["zfs", "destroy", "--", snap])
        except (OSError, RuntimeError) as e:
            logger.warning("[VMs] snapshot %s of a linked copy that was not made stays: %s", snap, e)
        raise
    return snap


def _drop_half_clone(clone: str, snap: str) -> None:
    """`zfs clone` can make the dataset and still fail (it could not be mounted, say); that clone holds
    the snapshot, so it goes first, but only when it is the clone of this very snapshot."""
    from backend.services import replication_engine

    try:
        origin = replication_engine.run_tool(["zfs", "get", "-H", "-o", "value", "origin", "--", clone]).strip()
    except (OSError, RuntimeError):
        return  # no such dataset: the clone was never made
    if origin != snap:
        return
    try:
        replication_engine.run_tool(["zfs", "destroy", "--", clone])
    except (OSError, RuntimeError) as e:
        logger.warning("[VMs] half-made linked copy %s stays: %s", clone, e)


def _tidy_copy(folder: str) -> None:
    """What the original's runs left (its process id, logs, sockets, the definition a backup wrote)
    is not the copy's."""
    for here in (folder, os.path.join(folder, "tpm")):
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for ent in entries:
            if ent.is_dir(follow_symlinks=False):
                continue
            if ent.name in _RUN_FILES or ent.name.endswith(".sock") or _is_socket(ent.path):
                with contextlib.suppress(OSError):
                    os.unlink(ent.path)


def _is_socket(path: str) -> bool:
    try:
        return stat.S_ISSOCK(os.lstat(path).st_mode)
    except OSError:
        return False


def linked_copies(vm_id: str, vms: list[dict[str, Any]]) -> list[str]:
    """The names of the linked copies that are ZFS clones of this machine's dataset: while one is
    there, the machine (and its snapshot) can't be deleted."""
    return [
        str(v.get("name") or v.get("id"))
        for v in vms
        if v.get("cloned_from") == vm_id and f"/{vm_id}@{LINK_TAG}" in str(v.get("place_link") or "")
    ]


def copies_using_snapshot(snapshot: str, vms: list[dict[str, Any]] | None = None) -> list[str]:
    """The names of the linked copies made from this ZFS snapshot ([] for any other snapshot)."""
    snapshot = str(snapshot or "")
    if "@" + LINK_TAG not in snapshot:
        return []
    if vms is None:
        from backend.services import vm_qemu

        vms = vm_qemu.load_vms()
    new_id = snapshot.rsplit("@" + LINK_TAG, 1)[1]
    return [str(v.get("name") or v.get("id")) for v in vms if v.get("place_link") == snapshot or v.get("id") == new_id]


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
    from backend.fsutil import child_path

    top = os.path.realpath(root())
    try:
        path = child_path(top, name)
    except ValueError:
        raise PlaceRefused("That is not in the machines' folder.") from None
    if os.path.dirname(os.path.realpath(path)) != top:
        raise PlaceRefused("That is not in the machines' folder.")
    now = kind(path)
    if now not in ("dataset", "subvolume"):
        raise PlaceRefused("That is not a dataset or subvolume of its own.")
    if machine and os.listdir(path):
        raise PlaceRefused("The machine's folder still holds files, so it is not removed.")
    if now == "dataset":
        from backend.hardware.pal.generic_linux import zfs_dataset_at

        dataset = zfs_dataset_at(path)
        origin = _origin(dataset) if machine else ""
        replication_engine.run_tool(["zfs", "destroy", "-r", "--", dataset])
        if origin:  # a linked copy's snapshot goes with it
            try:
                replication_engine.run_tool(["zfs", "destroy", "--", origin])
            except (OSError, RuntimeError) as e:
                logger.warning("[VMs] snapshot %s of linked copy %s stays: %s", origin, name, e)
        return True
    from backend import door

    if not door.inside():
        replication_engine.run_tool(["btrfs", "subvolume", "delete", "--", path])
        return True
    from backend import door_places, held_subvolume

    dfd = door_places.held(top, also=(os.path.join(DATA_DIR, "vms"),))
    try:  # by its id, from the machines' folder held open: never through a link put in its place
        if not held_subvolume.delete_at(dfd, os.path.basename(path), top):
            raise PlaceRefused("That is not a dataset or subvolume of its own.")
    finally:
        os.close(dfd)
    return True


def _origin(dataset: str) -> str:
    """The snapshot a machine's dataset is a linked copy of (vm.place_link: <the original's dataset
    beside it>@kiboto-linked-<its own id>), or "" for any other dataset."""
    from backend.services import replication_engine

    try:
        origin = replication_engine.run_tool(["zfs", "get", "-H", "-o", "value", "origin", "--", dataset]).strip()
    except (OSError, RuntimeError):
        return ""
    parent, _, own = dataset.rpartition("/")
    src, _, snap = origin.partition("@")
    beside = src.rpartition("/")[0] == parent and _is_vm_id(src.rpartition("/")[2])
    return origin if parent and beside and snap == f"{LINK_TAG}{own}" else ""
