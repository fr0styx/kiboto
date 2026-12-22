"""Free N GB on a machine's Disk fact: a machine's own disk file made smaller, so the space the file
holds but the machine no longer uses goes back to the pool (owner 15 Dec, vmcv-g).

A disk file only grows: blocks the system inside wrote once stay in the file after it frees them.
qemu-img convert writes a new file that leaves out the blocks that read as zeros (and a qcow2's
unused clusters); for a raw disk the new file is sparse, which only a file system that keeps holes
in files can do, so raw disks are offered nowhere else.

The rules: only while the machine is off (it cannot start meanwhile: the job marks it "cloning", as a
clone or a move does, vm_clone.still_copying); one plain confirm naming the machine and the space
expected (the page); never another machine's file, a disk file the person picked elsewhere, a linked
copy or a disk with snapshots (the new file would keep only the disk as it is now). The copy is
written beside the disk, in a folder only Kiboto's own user may enter (the machines' user,
kiboto-vm, may write the machine's folder: a link it put where the copy goes would have qemu-img
write the disk into one of Kiboto's own files, A11-SEC-5), and compared with it block by block
(qemu-img compare); only then does the disk's path name the new file. The disk as it was stays beside it untouched, as the kept copy, on
every file system, until the machine has started from the new file once; then the page offers
"Remove the kept copy", and nothing is deleted before. Refused when the pool has no room for the
new file. The new file is on its disk (file and folder synced) before the record names it, and a
job cut off by a restart is settled at the next start (vm_leftovers).

Snapshots of the machine's dataset or subvolume (a backup plan keeps them) still hold the blocks
the old file had: the space comes back only when they expire, and until then the pool holds the
new file as well. The confirm says so (snapshots_hold) instead of promising the space now.

The space shown on the page ("Free 6 GB") is estimated when a machine stops, while its drive is
awake anyway (look_after_stop): qemu-img map names the parts of the disk that hold data, and a few
hundred evenly spaced blocks of them are read to count the ones that are all zeros. A page never
reads a disk; the confirm reads it again (the person asked).

The web process does all of it: the machines' folders and disk files are Kiboto's own (ADR 0006).
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import stat
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import vm_leftovers, vm_move, vm_store, vm_tools

GIB = 1024**3
SHOWN_FROM = GIB  # the page offers it from 1 GB
GRAIN = 64 * 1024  # a qcow2 cluster: the new file leaves out a cluster only when all of it is zeros
PIECE = 4096  # a raw disk's new file leaves out every 4 KB of zeros
SAMPLES = 256
SLACK = vm_move.SLACK
NO_HOLES = ("vfat", "msdos", "exfat", "hfs", "hfsplus")  # file systems that keep no holes in a file
FORMATS = ("qcow2", "raw")
Run = Callable[..., str]
Progress = Callable[[float, str], None]

# why a machine's disk can't be made smaller now: a code the page words in the reader's language
REASONS = {
    "running": "Shut it down first: its disk is made smaller only while the machine is off.",
    "copying": "Its disks are being copied now.",
    "moving": "It is being moved or restored now.",
    "kept": "Remove the copy kept from the last time first.",
    "backup": "A backup of it is running.",
    "linked": "It is a linked copy, or other machines are linked copies of it.",
    "no_disk": "Its disk is not a file in the machine's own folder.",
    "format": "Only qcow2 and raw disks can be made smaller.",
    "holes": "Its raw disk is on a file system that keeps no holes in files.",
    "reads_other": "Its disk reads another file.",
    "snapshots": "Its disk holds snapshots, and a smaller copy keeps only the disk as it is now. Delete them first.",
    "encrypted": "Its disk is encrypted.",
    "space": "There is not enough free space beside its disk for the smaller copy.",
}


class Refused(ValueError):
    """The disk can't be made smaller now; code is a key of REASONS."""

    def __init__(self, code: str):
        super().__init__(REASONS[code])
        self.code = code


def main_disk(vm: dict[str, Any]) -> tuple[str, str] | None:
    """(path, format) of the machine's own system disk file, or None: never a disk file the person
    picked elsewhere (vm_move.disks keeps the machine's own only)."""
    path = next((p for role, _, p in vm_move.disks(vm) if role == "main"), None)
    if not path:
        return None
    return path, str(vm.get("disk_format") or ("raw" if path.endswith((".raw", ".img")) else "qcow2"))


def _fs_of(path: str) -> str:
    from backend.hardware.pal.generic_linux import fs_of

    return fs_of(path)


def quick_refusal(vm: dict[str, Any], vms: list[dict[str, Any]], alive: Callable[[str], bool]) -> str | None:
    """Why the disk can't be made smaller now, from the machine's record alone (no disk is read), or None."""
    from backend.services import vm_backup, vm_clone, vm_places, vm_qemu

    vm_id = str(vm.get("id") or "")
    if vm.get("state") in vm_qemu.ALIVE_STATES or alive(vm_id):
        return "running"
    if vm_clone.still_copying(vm):
        return "copying"
    if vm_places.busy(vm_id):
        return "moving"
    if vm.get("compact_kept"):
        return "kept"
    if vm_id in vm_backup._RUNNING:
        return "backup"
    if vm.get("disk_base") or vm.get("linked_clone") or vm.get("place_link"):
        return "linked"
    if any(v.get("cloned_from") == vm_id and (v.get("linked_clone") or v.get("place_link")) for v in vms):
        return "linked"
    disk = main_disk(vm)
    if disk is None:
        return "no_disk"
    if disk[1] not in FORMATS:
        return "format"
    if disk[1] == "raw" and _fs_of(os.path.dirname(disk[0])) in NO_HOLES:
        return "holes"
    return None


def disk_refusal(info: dict[str, Any]) -> str | None:
    """Why, from qemu-img's description of the disk: snapshots, or encrypted."""
    if info.get("snapshots"):
        return "snapshots"
    if info.get("encrypted"):
        return "encrypted"
    return None


def _info(path: str, run: Run) -> dict[str, Any]:
    try:
        return vm_tools.standalone_info(path, runner=run)
    except vm_tools.NotStandalone:
        raise Refused("reads_other") from None


def allocated(path: str) -> int:
    """What the file takes on its pool now."""
    return int(os.stat(path).st_blocks) * 512


def _data_parts(path: str, fmt: str, run: Run) -> list[tuple[int, int | None]]:
    """[(length, offset in the file or None)] of the parts of the disk that hold data."""
    text = run([vm_tools.qemu_img(), "map", "-U", "-f", fmt, "--output=json", path], timeout=300)
    try:
        rows = json.loads(text or "[]")
    except ValueError as e:
        raise vm_tools.ToolError("qemu-img gave no map of the disk") from e
    out: list[tuple[int, int | None]] = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not r.get("data") or r.get("zero"):
            continue
        off = r.get("offset")
        plain = isinstance(off, int) and not r.get("compressed")
        out.append((int(r.get("length") or 0), off if plain else None))
    return out


def _zero_share(path: str, fmt: str, parts: list[tuple[int, int | None]]) -> float:
    """The share of the data that the new file leaves out: of SAMPLES evenly spaced blocks, the
    clusters (qcow2) or 4 KB pieces (raw) that are all zeros."""
    total = sum(n for n, _ in parts)
    count = min(SAMPLES, total // GRAIN)
    if count <= 0:
        return 0.0
    zeros = seen = 0
    zero_grain, zero_piece = bytes(GRAIN), bytes(PIECE)
    with open(path, "rb") as f:
        i, start = 0, 0
        for k in range(count):
            pos = (k * total) // count
            while i < len(parts) and start + parts[i][0] <= pos:
                start += parts[i][0]
                i += 1
            if i >= len(parts):
                break
            length, off = parts[i]
            seen += 1
            if off is None:  # compressed: it stays as it is
                continue
            f.seek(off + min((pos - start) // GRAIN * GRAIN, max(0, length - GRAIN)))
            block = f.read(GRAIN)
            if fmt == "qcow2":
                zeros += block == zero_grain
            else:
                pieces = [block[j : j + PIECE] for j in range(0, len(block), PIECE)]
                zeros += sum(p == zero_piece[: len(p)] for p in pieces) / max(1, len(pieces))
    return zeros / seen if seen else 0.0


def estimate(path: str, fmt: str, run: Run | None = None) -> dict[str, int]:
    """{"allocated": what the file takes now, "after": about what the new one takes, "reclaim": the
    difference}. Reads the disk: only while its drive is awake, or on a person's click."""
    run = run or vm_tools.run
    parts = _data_parts(path, fmt, run)
    data = sum(n for n, _ in parts)
    after = int(data * (1.0 - _zero_share(path, fmt, parts)))
    if fmt == "qcow2":
        after += after // 4096 + 4 * GRAIN  # its tables: about 16 bytes per cluster, and the header
    now = allocated(path)
    return {"allocated": now, "after": after, "reclaim": max(0, now - after)}


def _mount_of(path: str) -> str:
    path = os.path.realpath(path)
    while not os.path.ismount(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    return path


def snapshots_hold(vm_id: str, path: str) -> bool:
    """Snapshots may still hold the blocks the disk file has now, so making it smaller gives the
    space back only once they expire (A11-REL-15): the machine is in a backup plan (its source
    snapshots are kept: 7 daily, 4 weekly, 3 monthly), or its ZFS dataset lists a snapshot."""
    from backend.services import vm_backup_plans

    if any(vm_id in (p.get("vms") or []) for p in vm_backup_plans.list_plans()):
        return True
    try:
        with os.scandir(os.path.join(_mount_of(os.path.dirname(path)), ".zfs", "snapshot")) as it:
            return next(it, None) is not None
    except OSError:
        return False  # not ZFS, or no snapshot folder to read


def check(vm: dict[str, Any], vms: list[dict[str, Any]], alive: Callable[[str], bool], run: Run | None = None) -> dict:
    """What the confirm says: {"why": a REASONS key or None, "reclaim", "allocated", "needs", "free",
    "held": snapshots hold the space (it comes back only when they expire)}. Reads the disk (the
    person asked); refusals from the record come first and read nothing."""
    out: dict[str, Any] = {"why": quick_refusal(vm, vms, alive), "reclaim": 0, "allocated": 0, "needs": 0, "free": 0}
    out["held"] = False
    if out["why"]:
        return out
    path, fmt = main_disk(vm) or ("", "")
    run = run or vm_tools.run
    try:
        out["why"] = disk_refusal(_info(path, run))
    except Refused as e:
        out["why"] = e.code
    if out["why"]:
        return out
    est = estimate(path, fmt, run)
    out.update(reclaim=est["reclaim"], allocated=est["allocated"])
    out["needs"] = int(est["allocated"] * SLACK)  # the new file is never bigger than the old one
    out["free"] = vm_move._free_bytes(os.path.dirname(path))
    # with snapshots the old blocks stay taken: the pool keeps the new file too, so its whole size
    # is what the pool loses until they expire (in "needs" already: the new file is written beside)
    out["held"] = snapshots_hold(str(vm.get("id") or ""), path)
    if out["free"] < out["needs"]:
        out["why"] = "space"
    return out


def kept_name(path: str) -> str:
    """A free name beside the disk for the disk as it was: disk-kept.qcow2, disk-kept-2.qcow2, ..."""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    out, n = os.path.join(folder, f"{stem}-kept{ext}"), 2
    while os.path.lexists(out):
        out, n = os.path.join(folder, f"{stem}-kept-{n}{ext}"), n + 1
    return out


def _switch(path: str, stage: Stage, kept: str) -> None:
    """The disk's path names the new file; the old one stays as `kept`. A hard link first, so the
    disk's path names a whole disk at every moment; a file system without links renames twice, and
    when the second rename fails the disk as it was goes back to its name (A11-REL-7). The new file
    comes out of the very folder it was made in (A11-SEC-5). Both names are on the pool's disk when
    this returns."""
    if not stage.intact():
        raise RuntimeError(f"The folder the smaller copy of {os.path.basename(path)} was made in was changed.")
    stage.sync()  # its bytes on the pool's disk before any name points at it
    try:
        os.link(path, kept)
        linked = True
    except OSError:
        os.replace(path, kept)
        linked = False
    try:
        stage.move_to(path)
    except OSError:
        if linked:  # the disk's path still names the disk as it was: the second name goes
            os.unlink(kept)
        else:
            os.replace(kept, path)
        raise
    finally:
        vm_leftovers.fsync_dir(os.path.dirname(path))


STAGE = vm_leftovers.COMPACT_STAGE  # ".kiboto-smaller-": a restart settles one left (vm_leftovers)


class Stage:
    """A new folder beside the disk that only Kiboto's own user may enter (mode 0700: an access list
    handed down keeps no entry, its mask follows the mode), for the smaller copy while it is made.
    Held open, so the copy is moved out of this very folder, not one put in its place by name."""

    def __init__(self, disk: str):
        folder, name = os.path.split(disk)
        self.path = os.path.join(folder, STAGE + secrets.token_hex(6))
        os.mkdir(self.path, 0o700)
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        self.fd = os.open(self.path, flags)
        os.fchmod(self.fd, 0o700)
        self.name = name + ".part"
        self.part = os.path.join(self.path, self.name)

    def intact(self) -> bool:
        """The folder's name still names the folder made, and the copy in it is a plain file."""
        try:
            st, held = os.lstat(self.path), os.fstat(self.fd)
            made = os.stat(self.name, dir_fd=self.fd, follow_symlinks=False)
        except OSError:
            return False
        return (st.st_dev, st.st_ino) == (held.st_dev, held.st_ino) and stat.S_ISREG(made.st_mode)

    def move_to(self, path: str) -> None:
        if os.replace in os.supports_dir_fd:
            os.replace(self.name, path, src_dir_fd=self.fd)
        else:  # no renameat here: by its name, the folder checked just before
            os.replace(self.part, path)

    def sync(self) -> None:
        """The copy's bytes are on its disk (qemu-img's own writes are not flushed, A11-REL-7)."""
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(self.name, flags, dir_fd=self.fd)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def close(self) -> None:
        """Let go of the folder, leaving it and the copy as they are."""
        with contextlib.suppress(OSError):
            os.close(self.fd)

    def chmod(self, mode: int) -> None:
        with contextlib.suppress(OSError):
            os.chmod(self.name, mode, dir_fd=self.fd)

    def remove(self) -> None:
        """The folder and what is in it (the copy when it did not go into place)."""
        with contextlib.suppress(OSError):
            os.unlink(self.name, dir_fd=self.fd)
        with contextlib.suppress(OSError):
            os.close(self.fd)
        with contextlib.suppress(OSError):
            os.rmdir(self.path)


def _tidy(disk: str) -> None:
    """What an earlier try cut off with Kiboto left beside the disk: a copy by the old name, its folders."""
    with contextlib.suppress(FileNotFoundError):
        os.remove(disk + ".smaller.part")  # a link goes as a link
    folder = os.path.dirname(disk)
    for entry in os.scandir(folder):
        if (
            entry.name.startswith(STAGE)
            and entry.is_dir(follow_symlinks=False)
            and shutil.rmtree.avoids_symlink_attacks
        ):
            with contextlib.suppress(OSError):
                if entry.stat(follow_symlinks=False).st_uid == os.geteuid():
                    shutil.rmtree(entry.path)


def _compact(vm_id: str, job_id: str, progress: Progress, cancelled: Callable[[], bool], run: Run) -> dict[str, Any]:
    """Makes the machine's disk smaller; the kept-copy note written on the machine. The machine is
    held as a move holds it (vm_places.hold) for the whole job, so "Move into its own dataset", a
    move or a restore of it waits until the job is done (A11-SEC-11)."""
    from backend.services import vm_places, vm_qemu

    with vm_qemu.VMS_LOCK:
        vms = vm_qemu._load_vms()
        vm = next((v for v in vms if v.get("id") == vm_id), None)
        if vm is None:
            raise ValueError("The machine is gone.")
        code = quick_refusal(vm, vms, vm_qemu._is_qemu_process_alive)
        if code:
            raise Refused(code)
        if not vm_places.hold(vm_id, HELD_SAID):
            raise Refused("moving")
        vm_qemu.save_fields(vm_id, {"cloning": job_id})  # no start while its disk is copied
    try:
        return _compact_held(vm, job_id, progress, cancelled, run)
    finally:
        vm_places.release(vm_id)


HELD_SAID = "Its disk is being made smaller; start it when that is done."


def _compact_held(
    vm: dict[str, Any], job_id: str, progress: Progress, cancelled: Callable[[], bool], run: Run
) -> dict[str, Any]:
    from backend.services import vm_qemu

    vm_id = str(vm["id"])
    name = str(vm.get("name") or vm_id)
    path, fmt = main_disk(vm) or ("", "")
    stage: Stage | None = None
    ok = False
    vm_leftovers.begin(vm_id, "compact", path=path)  # before anything is made (A11-REL-16)
    try:
        info = _info(path, run)
        code = disk_refusal(info)
        if code:
            raise Refused(code)
        before = os.stat(path)
        old = int(before.st_blocks) * 512
        if vm_move._free_bytes(os.path.dirname(path)) < int(old * SLACK):
            raise Refused("space")
        _tidy(path)
        stage = Stage(path)
        vm_leftovers.add(vm_id, stage=stage.path)
        spec = (info.get("format-specific") or {}).get("data") or {}
        size = spec.get("cluster-size") or info.get("cluster-size")
        opts = f"cluster_size={int(size)}" if fmt == "qcow2" and size else None
        vm_tools.convert(
            path,
            stage.part,
            fmt,
            src_fmt=fmt,
            options=opts,
            on_progress=lambda p: progress(p * 0.6, name),
            cancelled=cancelled,
            runner=run,
        )
        try:  # every block of the new file is checked against the disk
            run(
                [vm_tools.qemu_img(), "compare", "-p", "-f", fmt, "-F", fmt, path, stage.part],
                timeout=6 * 3600,
                on_progress=lambda p: progress(60.0 + p * 0.4, name),
                cancelled=cancelled,
            )
        except vm_tools.ToolError as e:
            if cancelled():
                raise
            raise RuntimeError(f"The smaller copy of {name}'s disk does not match it ({e}).") from e
        stage.chmod(before.st_mode & 0o777)
        with vm_qemu.VMS_LOCK:
            now = os.stat(path)
            if vm_qemu._is_qemu_process_alive(vm_id) or not any(v.get("id") == vm_id for v in vm_qemu._load_vms()):
                raise RuntimeError(f"{name} was deleted or started while its disk was copied.")
            if (now.st_size, now.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
                raise RuntimeError(f"{name}'s disk changed while it was copied.")
            kept = kept_name(path)
            vm_leftovers.add(vm_id, kept=kept)
            _switch(path, stage, kept)
            vm_store.let_qemu_in(path)
            note = {
                "paths": [kept],
                "bytes": old,
                "freed": max(0, old - allocated(path)),
                "at": int(time.time()),
                "started": False,
            }
            vm_qemu.save_fields(vm_id, {"compact_kept": note}, ("cloning", "reclaim"))
        ok = True
        return note
    finally:
        if stage is not None:  # the half-made copy goes when it did not go into place, and its folder,
            if os.path.lexists(path):  # never while the disk's path names nothing (a cut switch)
                stage.remove()
            else:
                stage.close()
        if not ok:  # the machine stays on its disk as it was
            vm_qemu.save_fields(vm_id, {}, ("cloning",))
        if os.path.lexists(path):
            vm_leftovers.end(vm_id)
        else:  # the note stays: the next start puts the disk as it was back (vm_leftovers)
            logger.error("[VMs] %s's disk is not at %s; it is put back at the next start", name, path)


def start(vm_id: str, name: str, owner: str | None, run: Run | None = None) -> str:
    """Makes the machine's disk smaller as a Jobs entry (progress, Cancel; no pause); its id."""
    from backend.services.jobs import job_manager

    stop = threading.Event()
    job = job_manager.register(
        "vm_compact",
        f"Free space on {name}",
        owner=owner,
        cancel=stop.set,
        title_id="jobs.t.vm_compact",
        title_params={"name": name},
    )

    def work() -> None:
        try:
            note = _compact(
                vm_id,
                job.id,
                lambda pct, what: job_manager.update(job.id, percent=round(pct, 1), detail=what),
                stop.is_set,
                run or vm_tools.run,
            )
            logger.info("[VMs] %s's disk is smaller by %d bytes; the disk as it was is kept", name, note["freed"])
            job_manager.finish(job.id, "done")
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VMs] %s's disk was not made smaller: %s", name, e)
            job_manager.finish(
                job.id,
                "cancelled" if stop.is_set() else "error",
                error=str(e),
                error_id="srv.vmx_vm_compact_failed",
                error_params={"error": str(e)},
            )

    threading.Thread(target=work, daemon=True, name="vm-compact").start()
    return job.id


def remove_kept(vm: dict[str, Any], vms: list[dict[str, Any]]) -> list[str]:
    """Deletes the disk as it was before it was made smaller, once the machine has started from the
    smaller one; only the machine's own files that no machine names. The paths removed."""
    note = vm.get("compact_kept")
    if not isinstance(note, dict):
        raise ValueError("This machine has no kept copy.")
    if not note.get("started"):
        raise ValueError("Start the machine from its smaller disk once first: the kept copy stays until then.")
    return vm_move.remove_owned(str(vm["id"]), [str(p) for p in note.get("paths") or []], vms)


BACK_REASONS = {
    "running": "Shut it down first: its disk is changed only while the machine is off.",
    "copying": REASONS["copying"],
    "moving": REASONS["moving"],
    "backup": REASONS["backup"],
    "none": "This machine has no kept copy.",
    "gone": "The kept copy is not beside its disk any more.",
    "linked": "Other machines are linked copies of its smaller disk: going back would break them.",
    "snapshots": "Its smaller disk holds snapshots taken since; going back would lose them. Delete them first.",
}
BACK_SAID = "Its disk is being put back as it was; start it when that is done."


class BackRefused(ValueError):
    """The machine can't go back to its kept copy now; code is a key of BACK_REASONS."""

    def __init__(self, code: str):
        super().__init__(BACK_REASONS[code])
        self.code = code


def back_refusal(
    vm: dict[str, Any], alive: Callable[[str], bool], vms: list[dict[str, Any]] | None = None
) -> str | None:
    """Why the machine can't go back to the disk as it was now, from the records (nothing is read)."""
    from backend.services import vm_backup, vm_clone, vm_places, vm_qemu

    vm_id = str(vm.get("id") or "")
    if vm.get("state") in vm_qemu.ALIVE_STATES or alive(vm_id):
        return "running"
    if vm_clone.still_copying(vm):
        return "copying"
    if vm_places.busy(vm_id):
        return "moving"
    if vm_id in vm_backup._RUNNING:
        return "backup"
    note = vm.get("compact_kept")
    if not isinstance(note, dict) or not note.get("paths"):
        return "none"
    if any(v.get("cloned_from") == vm_id and (v.get("linked_clone") or v.get("place_link")) for v in vms or []):
        return "linked"  # made since from the smaller disk
    return None


_DIR_FLAGS = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
BACK_STAGE = ".kiboto-goback-"  # cut off by a restart in the instant it holds the kept copy: left as it is


def _kept_file(vm_id: str, disk: str, kept: str) -> tuple[int, os.stat_result, int]:
    """The kept copy checked: a plain file beside the disk, in the machine's own folder, never
    through a link. (the folder held open, what is at the kept copy's name, that file held open:
    while it is open its inode number can't be given to a file put in its place)."""
    folder, name = os.path.split(kept)
    if not name or folder != os.path.dirname(disk) or not vm_leftovers.owned(vm_id, kept):
        raise BackRefused("gone")
    try:
        folder_fd = os.open(folder, _DIR_FLAGS)
    except OSError:
        raise BackRefused("gone") from None
    try:
        st = os.stat(name, dir_fd=folder_fd, follow_symlinks=False)
    except OSError:
        st = None
    if st is None or not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():  # the file Kiboto kept
        os.close(folder_fd)
        raise BackRefused("gone")
    try:
        file_fd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=folder_fd)
    except OSError:
        os.close(folder_fd)
        raise BackRefused("gone") from None
    held = os.fstat(file_fd)
    if (held.st_dev, held.st_ino) != (st.st_dev, st.st_ino):  # swapped between the look and the open
        os.close(file_fd)
        os.close(folder_fd)
        raise BackRefused("gone")
    return folder_fd, held, file_fd


def go_back(vm_id: str, run: Run | None = None) -> dict[str, Any]:
    """The disk as it was before it was made smaller becomes the machine's disk again (feat-vm-keptcopy):
    only while the machine is off; the smaller disk, and what the machine wrote to it since, is
    deleted. The kept copy is first moved into a new folder only Kiboto's user may enter (Stage) and
    checked to be the very file that was kept there (the machines' user, kiboto-vm, may write the
    machine's folder and could have put a link or another file in its place); only then does it take
    the disk's name, in one rename, so the disk's path names a whole disk at every moment. Kiboto's
    own files: the web process does it (ADR 0006), no root. {"bytes": what the disk takes now}."""
    from backend.services import vm_places, vm_qemu

    with vm_qemu.VMS_LOCK:
        vms = vm_qemu._load_vms()
        vm = next((v for v in vms if v.get("id") == vm_id), None)
        if vm is None:
            raise ValueError("The machine is gone.")
        code = back_refusal(vm, vm_qemu._is_qemu_process_alive, vms)
        if code:
            raise BackRefused(code)
        disk = main_disk(vm)
        if disk is None:
            raise BackRefused("gone")
        path = disk[0]
        try:
            snapshots = disk_refusal(_info(path, run or vm_tools.run)) == "snapshots"
        except Refused:
            snapshots = False  # reads another disk: the kept copy never did, going back ends that
        if snapshots:
            raise BackRefused("snapshots")
        kept = str((vm.get("compact_kept") or {}).get("paths", [""])[0])
        if not vm_places.hold(vm_id, BACK_SAID):
            raise BackRefused("moving")
        try:
            size = _put_kept_back(vm_id, path, kept)
            vm_qemu.save_fields(vm_id, {}, ("compact_kept", "reclaim"))
        finally:
            vm_places.release(vm_id)
    logger.warning("[VMs] %s went back to the disk as it was before it was made smaller", vm.get("name") or vm_id)
    return {"bytes": size}


def _put_kept_back(vm_id: str, path: str, kept: str) -> int:
    """The kept copy moved into a new folder only Kiboto's user may enter, checked there to be the
    file that was looked at, then renamed over the disk's name (both through the machine's folder
    held open). Anything that goes wrong before that rename puts it back under its own name."""
    folder_fd, st, file_fd = _kept_file(vm_id, path, kept)
    name = os.path.basename(kept)
    stage = BACK_STAGE + secrets.token_hex(6)
    placed = False
    try:
        os.mkdir(stage, 0o700, dir_fd=folder_fd)
        stage_fd = os.open(stage, _DIR_FLAGS, dir_fd=folder_fd)
        try:
            os.fchmod(stage_fd, 0o700)  # an access list handed down keeps no entry: its mask follows
            os.rename(name, name, src_dir_fd=folder_fd, dst_dir_fd=stage_fd)
            try:
                moved = os.stat(name, dir_fd=stage_fd, follow_symlinks=False)
                if (moved.st_dev, moved.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISREG(moved.st_mode):
                    raise BackRefused("gone")  # something else took its name meanwhile: left as it is
                os.fsync(file_fd)
                os.replace(name, os.path.basename(path), src_dir_fd=stage_fd, dst_dir_fd=folder_fd)
                placed = True
            finally:
                if not placed:  # back under its own name, as it was
                    os.rename(name, name, src_dir_fd=stage_fd, dst_dir_fd=folder_fd)
        finally:
            os.close(stage_fd)
            try:
                os.rmdir(stage, dir_fd=folder_fd)
            except OSError as e:  # only when empty: never a disk left in it
                logger.error("[VMs] the folder %s beside %s could not be removed: %s", stage, path, e)
        os.fsync(folder_fd)
    finally:
        os.close(file_fd)
        os.close(folder_fd)
    vm_store.let_qemu_in(path)
    return allocated(path)


def look_after_stop(vm_id: str, run: Run | None = None) -> None:
    """Right after a machine stopped (its drive is awake): how much its disk would get smaller,
    kept on the machine as "reclaim" for the page's "Free N GB", or taken away when it can't be or
    would give back less than SHOWN_FROM. Nothing is said when the disk can't be read."""
    from backend.services import vm_qemu

    vms = vm_qemu._load_vms()
    vm = next((v for v in vms if v.get("id") == vm_id), None)
    if vm is None:
        return
    run = run or vm_tools.run
    try:
        why = quick_refusal(vm, vms, lambda _i: False)
        path, fmt = main_disk(vm) or ("", "")
        why = why or disk_refusal(_info(path, run))
        n = 0 if why else estimate(path, fmt, run)["reclaim"]
    except Refused:
        n = 0
    except (OSError, ValueError, vm_tools.ToolError) as e:
        logger.debug("[VM-%s] how much its disk would get smaller was not read: %s", vm_id, e)
        return
    if n >= SHOWN_FROM:  # "held": snapshots keep the space until they expire, the page says so
        held = snapshots_hold(vm_id, path)
        vm_qemu.save_fields(vm_id, {"reclaim": {"bytes": n, "at": int(time.time()), "held": held}})
    elif vm.get("reclaim"):
        vm_qemu.save_fields(vm_id, {}, ("reclaim",))
