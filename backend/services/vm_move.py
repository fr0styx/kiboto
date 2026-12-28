"""Where machines live › Change: a new place for new machines' disks, and moving the disks of
machines made before (owner 13 Dec, vmcv-c).

The household's disks_place (vm_household) is the folder new machines' main disks go to, in a
folder named by the machine's id ("" or the machines' folder itself: in the machine's own folder, as
always). A machine's own folder (its settings, firmware variables, security chip, logs) stays where
it is: only its disk files move.

Moving the machines made before is a person's choice, one Jobs entry for the machines chosen, one
after the other. A machine moves only while it is off, and is marked as copying meanwhile, so it
can't start (vm_clone.still_copying). Each disk is copied beside its new place (name.part), the
copy's size and SHA-256 are checked against what was read, the original must not have changed
meanwhile (looked at again right before the switch, under the machines' lock: a snapshot or a
restore of the stopped machine while its copy was read back would otherwise be lost), and only
then is the machine switched to the copy. Each copy is on its disk (file and folder synced) before
the record names it, and a job cut off by a restart is settled at the next start (vm_leftovers).
The old disks stay, listed on the machine as moved_from, until it has run from the new place for a
while (vm_qemu.RAN_LONG_ENOUGH; a start alone proves nothing, A11-REL-6); then the Settings page offers "Remove the old copies" (remove_old), and nothing is deleted before.
Cancel, or a failed check, removes the half-made copy and leaves the machine on its old disks.

Linked copies (a disk that reads another machine's disk under it, or a machine others are linked
copies of) are not moved: the link would break. Disks outside the machine's own folders (a disk
file the person picked from their storage) stay where they are.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import stat
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.services import pool_places, vm_leftovers, vm_store

CHUNK = 4 * 1024 * 1024
FOLDER = "vms"  # a pool's folder for machines, as pool_places.vms_root names it
IMAGES = "isos"
SLACK = 1.05  # free space a move asks for beyond the disks' own size
Progress = Callable[[float, str], None]


class MoveRefused(ValueError):
    """A machine that can't move now; the message says why."""


class Cancelled(RuntimeError):
    """The person cancelled the move."""


def machines_root() -> str:
    return os.path.realpath(pool_places.vms_root(DATA_DIR))


def disks_place() -> str:
    """Where new machines' main disks go: the household's place, else the machines' folder."""
    from backend.services import vm_household

    return vm_household.read()["disks_place"] or machines_root()


def home_in(place: str, vm_id: str) -> str:
    """The folder a machine's disks are kept in at `place`: its own folder in the machines' folder,
    or a folder named by its id elsewhere."""
    vm_id = vm_store.checked_vm_id(vm_id)
    if os.path.realpath(place) == machines_root():
        return os.path.join(machines_root(), vm_id)
    return os.path.join(place, vm_id)


def new_disk_path(vm_id: str) -> str | None:
    """A new machine's main disk at the household's place, or None for its own folder (as always)."""
    place = disks_place()
    if os.path.realpath(place) == machines_root():
        return None
    return os.path.join(home_in(place, vm_id), "disk.qcow2")


_owned = vm_leftovers.owned  # a disk file of the machine's own (also for a restore, vm_backup)
disks = vm_leftovers.own_disks


def _free_bytes(folder: str) -> int:
    probe = folder
    while probe and not os.path.isdir(probe):
        probe = os.path.dirname(probe)
    try:
        st = os.statvfs(probe or "/")
    except OSError:
        return 0
    return int(st.f_bavail * st.f_frsize)


# why a machine can't move now: a code the page words in the reader's language, and the English
REASONS = {
    "running": "Shut it down first: disks are copied only while a machine is off.",
    "copying": "Its disks are being copied now.",
    "moving": "It is being moved or restored now.",
    "old_copies": "Remove the old copies of its last move first.",
    "linked": "It is a linked copy of another machine, and moves only with it.",
    "has_links": "Other machines are linked copies of it, so it can't move.",
    "no_disk": "Its disk was not found.",
    "there": "It is there already.",
    "space": "There is not enough free space there.",
}


def refusal_code(vm: dict[str, Any], vms: list[dict[str, Any]], alive: Callable[[str], bool], place: str) -> str | None:
    """Why a machine can't move to `place` now (a key of REASONS), or None."""
    from backend.services import vm_clone, vm_places, vm_qemu

    vm_id = str(vm.get("id") or "")
    if vm.get("state") in vm_qemu.ALIVE_STATES or alive(vm_id):
        return "running"
    if vm_clone.still_copying(vm):
        return "copying"
    if vm_places.busy(vm_id):
        return "moving"
    if vm.get("moved_from"):
        return "old_copies"
    if vm.get("disk_base") or vm.get("linked_clone") or vm.get("place_link"):
        return "linked"
    if any(
        v.get("cloned_from") == vm_id and (v.get("linked_clone") or v.get("place_link") or v.get("disk_base"))
        for v in vms
    ):
        return "has_links"
    own = disks(vm)
    if not own:
        return "no_disk"
    home = home_in(place, vm_id)
    if all(os.path.dirname(os.path.realpath(p)) == os.path.realpath(home) for _, _, p in own):
        return "there"
    if _free_bytes(home) < int(sum(os.path.getsize(p) for _, _, p in own) * SLACK):
        return "space"
    return None


def refusal(vm: dict[str, Any], vms: list[dict[str, Any]], alive: Callable[[str], bool], place: str) -> str | None:
    """Why a machine can't move to `place` now, in English, or None."""
    code = refusal_code(vm, vms, alive, place)
    return REASONS[code] if code else None


def _free_name(folder: str, name: str) -> str:
    path, n = os.path.join(folder, name), 2
    stem, ext = os.path.splitext(name)
    while os.path.lexists(path) or os.path.lexists(path + ".part"):
        path, n = os.path.join(folder, f"{stem}-{n}{ext}"), n + 1
    return path


def _sha(path: str, cancelled: Callable[[], bool], step: Callable[[int], None]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            if cancelled():
                raise Cancelled("Cancelled.")
            h.update(chunk)
            step(len(chunk))
    return h.hexdigest()


def _same_file(path: str, made: os.stat_result) -> bool:
    """`path` is still the very file that was made (not a link or another file put in its place)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and (st.st_dev, st.st_ino) == (made.st_dev, made.st_ino)


def mark(path: str) -> tuple[int, int, int]:
    """What tells a disk file changed: its size, its last change and which file it is."""
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns, st.st_ino


def copy_checked(src: str, dst: str, cancelled: Callable[[], bool], step: Callable[[int], None]) -> None:
    """Copies src to dst (blocks of zeros left as holes, as the disk had them), then reads the copy
    back: its size and SHA-256 must be what was read from src, and src must not have changed
    meanwhile, read-back included (A11-REL-5). Raises (the half-made copy removed) when not; dst
    exists only when it is right, and is on its disk then (file and folder synced, A11-REL-7)."""
    part = dst + ".part"
    before = os.stat(src)
    h = hashlib.sha256()
    ok = False
    # a new file only, never through a name the machines' own user (kiboto-vm) put there first: a link
    # would have Kiboto write the disk into a file of its own (A11-SEC-5)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(part, flags, 0o600)
    try:
        with open(src, "rb") as f, os.fdopen(fd, "wb") as g:
            while chunk := f.read(CHUNK):
                if cancelled():
                    raise Cancelled("Cancelled.")
                h.update(chunk)
                if chunk.count(0) == len(chunk):
                    g.seek(len(chunk), os.SEEK_CUR)
                else:
                    g.write(chunk)
                step(len(chunk))
            g.truncate(before.st_size)
            g.flush()
            os.fsync(g.fileno())
            with contextlib.suppress(OSError):
                os.fchmod(g.fileno(), before.st_mode & 0o777)  # on the file made, never by its name
            made = os.fstat(g.fileno())
        was = (before.st_size, before.st_mtime_ns, before.st_ino)
        if mark(src) != was:
            raise RuntimeError(f"{os.path.basename(src)} changed while it was copied.")
        if os.path.getsize(part) != before.st_size:
            raise RuntimeError(f"The copy of {os.path.basename(src)} has another size.")
        if _sha(part, cancelled, step) != h.hexdigest() or not _same_file(part, made):
            raise RuntimeError(f"The copy of {os.path.basename(src)} does not match it.")
        if mark(src) != was:  # and while the copy was read back (A11-REL-5)
            raise RuntimeError(f"{os.path.basename(src)} changed while it was copied.")
        os.replace(part, dst)
        vm_leftovers.fsync_dir(os.path.dirname(dst))
        ok = True
    finally:
        if not ok:  # cancelled, refused or failed: no half-made copy is left
            with contextlib.suppress(OSError):
                os.remove(part)


def _switch_fields(vm: dict[str, Any], moved: dict[str, str], old_place: str) -> dict[str, Any]:
    """The machine's fields with its disks at their new paths, and the old ones kept as moved_from."""
    fields: dict[str, Any] = {}
    main = str(vm.get("disk_path") or os.path.join(machines_root(), str(vm["id"]), "disk.qcow2"))
    if main in moved:
        fields["disk_path"] = moved[main]
    extras = [dict(d) if isinstance(d, dict) else d for d in vm.get("secondary_disks") or []]
    for d in extras:
        if isinstance(d, dict) and str(d.get("path") or "") in moved:
            d["path"] = moved[str(d["path"])]
    if any(isinstance(d, dict) and d.get("path") in moved.values() for d in extras):
        fields["secondary_disks"] = extras
    fields["moved_from"] = {
        "paths": sorted(moved),
        "place": old_place,
        "at": int(time.time()),
        "bytes": sum(os.path.getsize(p) for p in moved.values() if os.path.isfile(p)),
        "started": False,
    }
    return fields


def _move_one(vm_id: str, place: str, progress: Progress, cancelled: Callable[[], bool], job_id: str) -> str:
    """Moves one machine's disks; returns its name. The machine is held as "Move into its own
    dataset" holds it (vm_places.hold) while its disks are copied, so neither runs beside the
    other on the same folder (A11-SEC-11)."""
    from backend.services import vm_places, vm_qemu

    with vm_qemu.VMS_LOCK:
        vms = vm_qemu._load_vms()
        vm = next((v for v in vms if v.get("id") == vm_id), None)
        if vm is None:
            raise MoveRefused("The machine is gone.")
        why = refusal(vm, vms, vm_qemu._is_qemu_process_alive, place)
        if not why and not vm_places.hold(vm_id, HELD_SAID):
            why = REASONS["moving"]
        if why:
            raise MoveRefused(f"{vm.get('name') or vm_id}: {why}")
        vm_qemu.save_fields(vm_id, {"cloning": job_id})  # no start while its disks are copied
    try:
        return _move_held(vm, place, progress, cancelled)
    finally:
        vm_places.release(vm_id)


HELD_SAID = "Its disks are being moved; start it when that is done."


def _move_held(vm: dict[str, Any], place: str, progress: Progress, cancelled: Callable[[], bool]) -> str:
    from backend.services import vm_qemu

    vm_id = str(vm["id"])
    name, own = str(vm.get("name") or vm_id), disks(vm)
    marks = {src: mark(src) for _, _, src in own}  # each one must be so at the switch
    home = home_in(place, vm_id)
    total = float(sum(os.path.getsize(p) for _, _, p in own) * 2) or 1.0
    done = {"n": 0}

    def step(n: int) -> None:
        done["n"] += n
        progress(done["n"] / total * 100.0, name)

    made: dict[str, str] = {}
    ok = False
    vm_leftovers.begin(vm_id, "move", made=[])
    try:
        os.makedirs(home, exist_ok=True)
        vm_store.let_qemu_in(home)
        for _, _, src in own:
            if os.path.dirname(os.path.realpath(src)) == os.path.realpath(home):
                continue
            dst = _free_name(home, os.path.basename(src))
            vm_leftovers.add(vm_id, made=[dst])  # before it is made: a restart settles it (A11-REL-16)
            copy_checked(src, dst, cancelled, step)
            made[src] = dst
            vm_store.let_qemu_in(dst)
        with vm_qemu.VMS_LOCK:
            now = next((v for v in vm_qemu._load_vms() if v.get("id") == vm_id), None)
            if now is None or vm_qemu._is_qemu_process_alive(vm_id):
                raise MoveRefused(f"{name} was deleted or started while its disks were copied.")
            changed = [src for src in made if _marked_as(src) != marks[src]]
            if changed:  # a snapshot, a restore or a resize wrote it meanwhile: its copy is old
                raise RuntimeError(f"{os.path.basename(changed[0])} changed while it was copied.")
            old_place = os.path.dirname(os.path.dirname(os.path.realpath(own[0][2])))
            vm_qemu.save_fields(vm_id, _switch_fields(now, made, old_place), ("cloning",))
        ok = True
    finally:
        if not ok:  # the machine stays on its old disks; the copies go, and the folder made for them
            for dst in made.values():
                with contextlib.suppress(OSError):
                    os.remove(dst)
            if os.path.realpath(home) != os.path.join(machines_root(), vm_id):
                with contextlib.suppress(OSError):
                    os.rmdir(home)  # only when nothing else is in it
            vm_qemu.save_fields(vm_id, {}, ("cloning",))
        vm_leftovers.end(vm_id)
    return name


def _marked_as(path: str) -> tuple[int, int, int] | None:
    try:
        return mark(path)
    except OSError:
        return None


def start(ids: list[str], place: str, owner: str | None) -> str:
    """Moves the chosen machines' disks to `place`, one after the other, as one Jobs entry; its id.
    The machines that moved before a cancel or a failure stay moved (each one was checked)."""
    from backend.services.jobs import job_manager

    stop = threading.Event()
    job = job_manager.register(
        "vm_move", "Move the machines' disks", owner=owner, cancel=stop.set, title_id="jobs.t.vm_move"
    )

    def run() -> None:
        moved: list[str] = []
        try:
            part = 100.0 / len(ids)
            for i, vm_id in enumerate(ids):

                def progress(pct: float, name: str, i: int = i) -> None:
                    job_manager.update(job.id, percent=round(i * part + pct * part / 100.0, 1), detail=name)

                moved.append(_move_one(vm_id, place, progress, stop.is_set, job.id))
            job_manager.finish(job.id, "done")
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VMs] moving the machines' disks stopped: %s", e)
            job_manager.finish(
                job.id,
                "cancelled" if stop.is_set() else "error",
                error=str(e),
                error_id="srv.vmx_vm_move_failed",
                error_params={"error": str(e)},
            )
        if moved:  # the Jobs entry says it to the page; the log keeps where they went
            logger.info(
                "[VMs] disks copied to %s: %s; the old copies stay until each has started there",
                place,
                ", ".join(moved),
            )

    threading.Thread(target=run, daemon=True, name="vm-move").start()
    return job.id


def remove_old(vm: dict[str, Any], vms: list[dict[str, Any]]) -> list[str]:
    """Deletes the old copies of a machine's disks once it has started from the new place, and only
    files no machine uses now. The paths removed."""
    mf = vm.get("moved_from")
    if not isinstance(mf, dict):
        raise MoveRefused("This machine has no old copies.")
    if not mf.get("started"):
        raise MoveRefused("Start the machine from its new place once first: its old copies stay until then.")
    return remove_owned(str(vm["id"]), [str(p) for p in mf.get("paths") or []], vms)


def drop_after_delete(vm: dict[str, Any], vms: list[dict[str, Any]]) -> list[str]:
    """A deleted machine's disks outside its own folder (at a place it was moved to or made at, in
    a folder named by its id) and old copies kept there: deleted with it, as its own folder is.
    They were left behind, taking the pool's space with nothing pointing at them. `vms`: the
    machines that stay; a file one of them names is never deleted. The paths removed."""
    vm_id, own = str(vm.get("id") or ""), os.path.join(machines_root(), str(vm.get("id") or ""))
    mf, ck = vm.get("moved_from"), vm.get("compact_kept")
    kept = list(mf.get("paths") or []) if isinstance(mf, dict) else []
    kept += list(ck.get("paths") or []) if isinstance(ck, dict) else []  # the disk as it was before Free N GB
    paths = [p for _, _, p in disks(vm)] + [str(p) for p in kept]
    if vm.get("disk_path"):  # a first start cut short while it made the disk
        paths.append(str(vm["disk_path"]) + vm_store.PART)
    return remove_owned(vm_id, [p for p in paths if os.path.dirname(os.path.realpath(p)) != own], vms)


def remove_owned(vm_id: str, paths: list[str], vms: list[dict[str, Any]]) -> list[str]:
    """Deletes the machine's own disk files among `paths`: never one a machine in `vms` names, one
    in a folder not of this machine, or one outside the machines' places; a folder named by its id
    goes too once empty."""
    named = []
    for v in vms:
        named += [v.get("disk_path"), v.get("disk_base")]
        named += [d.get("path") for d in v.get("secondary_disks") or [] if isinstance(d, dict)]
    used = {os.path.realpath(str(p)) for p in named if p}
    removed: list[str] = []
    for path in paths:
        real = os.path.realpath(str(path))
        if real in used or not os.path.isfile(real) or not _owned(vm_id, real):
            continue
        if not vm_store._confined(real, vm_store._vm_disk_roots(), "file"):
            continue
        os.remove(real)
        removed.append(real)
        folder = os.path.dirname(real)
        if os.path.basename(folder) == vm_id and folder != os.path.join(machines_root(), vm_id):
            with contextlib.suppress(OSError):
                os.rmdir(folder)  # only when nothing else is in it
    return removed
