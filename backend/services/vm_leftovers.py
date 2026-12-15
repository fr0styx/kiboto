"""Disk jobs of virtual machines cut off by a restart or a power cut (A11-REL-7, A11-REL-16), and
disk files no machine names any more (A11-REL-13).

A move of a machine's disks (vm_move) and "Free N GB" (vm_compact) note what they are about to
make before they make it (DATA_DIR/vm_disk_jobs_under_way.json), and drop the note once the
machine's record names the result. When Kiboto starts again with a note left (sweep_interrupted,
before any machine starts with the NAS):
- a half-made copy (name.part, also in "Free N GB"'s own ".kiboto-smaller-<hex>" folder beside the
  disk, which goes with it) goes: it was never checked, and the disk it copied is untouched;
- a whole copy a move made that the machine's record does not name stays, moved into a kept copy
  (Storage, Kept copies): Kiboto never deletes a whole disk by itself;
- "Free N GB" cut off after its switch: the disk as it was is noted as the kept copy, as the job
  would have; cut off between its two renames, the disk as it was goes back to its name.

Both jobs make a file durable (fsync of the file and of its folder) before the record, which is
on another file system, names it: a power cut never leaves the record naming a file the pool lost.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import pool_places

# this run of Kiboto: a note an earlier run left is a job cut off (one of this run is still going)
_RUN = secrets.token_hex(6)
ORIGIN = "vm_disks"  # kept_copies' origin for a machine's disk files no record names
RESTORE_INFIX = ".before-restore-"  # a restore put the machine's disks in their place (kept_copies.NAME)
LEFT_INFIX = ".left-over-"  # a disk job cut off before the machine's record named what it made
COMPACT_STAGE = ".kiboto-smaller-"  # "Free N GB" makes its smaller copy in such a folder (vm_compact.Stage)


def owned(vm_id: str, path: str) -> bool:
    """A disk file of the machine's own: in its own folder, or in a folder named by its id (a place
    it was moved to), never a file the person picked elsewhere."""
    folder = os.path.dirname(os.path.realpath(path))
    root = os.path.realpath(pool_places.vms_root(config.DATA_DIR))
    return folder == os.path.join(root, vm_id) or os.path.basename(folder) == vm_id


def own_disks(vm: dict[str, Any]) -> list[tuple[str, int, str]]:
    """The machine's own disk files: ("main", 0, path) and ("extra", index, path)."""
    vm_id = str(vm.get("id") or "")
    root = os.path.realpath(pool_places.vms_root(config.DATA_DIR))
    main = str(vm.get("disk_path") or os.path.join(root, vm_id, "disk.qcow2"))
    out = [("main", 0, main)] if os.path.isfile(main) and owned(vm_id, main) else []
    for i, d in enumerate(vm.get("secondary_disks") or []):
        path = str(d.get("path") or "") if isinstance(d, dict) else ""
        if path and os.path.isfile(path) and owned(vm_id, path):
            out.append(("extra", i, path))
    return out


def _file() -> str:
    return os.path.join(config.DATA_DIR, "vm_disk_jobs_under_way.json")


def fsync_dir(folder: str) -> None:
    """A rename or a new name in `folder` is on its disk. A file system that can't (some FUSE
    ones) only logs it: the rename itself was done."""
    try:
        fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError as e:
        logger.debug("[VMs] %s was not opened to make its names durable: %s", folder, e)
        return
    try:
        os.fsync(fd)
    except OSError as e:
        logger.debug("[VMs] the names in %s were not made durable: %s", folder, e)
    finally:
        os.close(fd)


def _notes() -> dict[str, Any]:
    data = read_json(_file(), {}) if os.path.exists(_file()) else {}
    return data if isinstance(data, dict) else {}


def begin(vm_id: str, kind: str, **fields: Any) -> None:
    """A move ("move") or "Free N GB" ("compact") of the machine's disks begins."""
    with locked_json(_file()):
        notes = _notes()
        notes[vm_id] = {"kind": kind, "run": _RUN, "at": time.time(), **fields}
        atomic_write_json(_file(), notes)


def add(vm_id: str, **fields: Any) -> None:
    """More of what the job makes: a list field is added to, any other is set."""
    with locked_json(_file()):
        notes = _notes()
        note = notes.get(vm_id)
        if not isinstance(note, dict):
            return
        for k, v in fields.items():
            note[k] = [*(note.get(k) or []), *v] if isinstance(v, list) else v
        atomic_write_json(_file(), notes)


def end(vm_id: str) -> None:
    """The job is over: the record names what it made, or what it made is gone."""
    with locked_json(_file()):
        notes = _notes()
        if notes.pop(vm_id, None) is not None:
            atomic_write_json(_file(), notes)


def named(vm: dict[str, Any] | None) -> set[str]:
    """Every disk file the machine's record names, and its kept copies' notes."""
    if not vm:
        return set()
    paths = [vm.get("disk_path"), vm.get("disk_base")]
    paths += [d.get("path") for d in vm.get("secondary_disks") or [] if isinstance(d, dict)]
    for key in ("moved_from", "compact_kept"):
        note = vm.get(key)
        paths += list(note.get("paths") or []) if isinstance(note, dict) else []
    return {os.path.realpath(str(p)) for p in paths if p}


def _drop_part(path: str) -> None:
    """A half-made copy: only a plain file named *.part (a link goes as a link, never its target)."""
    if path.endswith(".part") and os.path.lexists(path):
        with contextlib.suppress(OSError):
            os.unlink(path)


def keep_files(paths: list[str], label: str, infix: str) -> list[str]:
    """Disk files no machine names, moved into a kept copy beside their folder (one per folder,
    on the same file system) and listed in Storage, Kept copies, where a person may delete them.
    Nothing is deleted; a file that can't be moved stays where it is. The kept folders."""
    from backend.services import folder_swap, kept_copies

    by_folder: dict[str, list[str]] = {}
    for p in paths:
        if os.path.isfile(p) and not os.path.islink(p):
            by_folder.setdefault(os.path.dirname(p), []).append(p)
    kept_at: list[str] = []
    for folder, files in sorted(by_folder.items()):
        try:
            kept = folder_swap.kept_folder(folder, infix)
            for p in files:
                os.rename(p, os.path.join(kept, os.path.basename(p)))
            fsync_dir(folder)
        except OSError as e:
            logger.warning("[VMs] %s stay in %s, not listed as a kept copy: %s", ", ".join(files), folder, e)
            continue
        kept_copies.note(kept, ORIGIN, label)
        kept_at.append(kept)
    return kept_at


def _settle_move(vm: dict[str, Any] | None, note: dict[str, Any]) -> None:
    names = named(vm)
    left = []
    for dst in note.get("made") or []:
        _drop_part(str(dst) + ".part")
        if os.path.isfile(dst) and os.path.realpath(dst) not in names:
            left.append(str(dst))
    if left:
        keep_files(left, str((vm or {}).get("name") or note.get("vm_id") or ""), LEFT_INFIX)


def _drop_stages(path: str) -> None:
    """ "Free N GB"'s staging folders beside the disk at `path` (vm_compact.Stage): the half-made copy
    in each goes as a .part file does (a link as a link), then the folder when nothing else is in it.
    Only Kiboto's own folders, never through a link; only while the disk's path names a disk."""
    folder = os.path.dirname(path)
    if not path or not os.path.lexists(path) or not os.path.isdir(folder):
        return
    for entry in os.scandir(folder):
        if not entry.name.startswith(COMPACT_STAGE) or not entry.is_dir(follow_symlinks=False):
            continue
        with contextlib.suppress(OSError):
            if entry.stat(follow_symlinks=False).st_uid != os.geteuid():
                continue
            for inner in os.scandir(entry.path):
                if not inner.is_dir(follow_symlinks=False):
                    _drop_part(inner.path)
            os.rmdir(entry.path)


def _settle_compact(vm_id: str, vm: dict[str, Any] | None, note: dict[str, Any]) -> None:
    path = str(note.get("path") or "")
    _drop_part(str(note.get("part") or ""))  # a copy by the name before the staging folder
    _settle_kept(vm_id, vm, note)
    _drop_stages(path)  # after the disk as it was is back in its place


def _settle_kept(vm_id: str, vm: dict[str, Any] | None, note: dict[str, Any]) -> None:
    from backend.services import vm_qemu

    path, kept = str(note.get("path") or ""), str(note.get("kept") or "")
    if not kept or not os.path.isfile(kept) or os.path.realpath(kept) in named(vm):
        return
    if not os.path.lexists(path):  # cut off between its two renames: the disk as it was goes back
        os.replace(kept, path)
        fsync_dir(os.path.dirname(path))
        return
    if os.path.samefile(path, kept):  # cut off after its link, before the switch: one disk, two names
        os.unlink(kept)
        return
    if vm is None:
        keep_files([kept], vm_id, LEFT_INFIX)
        return
    old = int(os.stat(kept).st_blocks) * 512
    now = int(os.stat(path).st_blocks) * 512
    note_kept = {"paths": [kept], "bytes": old, "freed": max(0, old - now), "at": int(time.time()), "started": False}
    vm_qemu.save_fields(vm_id, {"compact_kept": note_kept}, ("cloning", "reclaim"))


def sweep_interrupted() -> list[str]:
    """After Kiboto started again: what a move or "Free N GB" cut off by the restart left is
    settled (above). The machines settled."""
    from backend.services import vm_qemu

    with locked_json(_file()):
        notes = {k: v for k, v in _notes().items() if isinstance(v, dict) and v.get("run") != _RUN}
    if not notes:
        return []
    vms = {str(v.get("id")): v for v in vm_qemu.load_vms()}
    done = []
    for vm_id, note in notes.items():
        try:
            if note.get("kind") == "compact":
                _settle_compact(vm_id, vms.get(vm_id), note)
            else:
                _settle_move(vms.get(vm_id), {**note, "vm_id": vm_id})
        except OSError as e:
            logger.warning("[VMs] what a cut-off disk job of %s left was not settled: %s", vm_id, e)
            continue
        end(vm_id)
        done.append(vm_id)
    if done:
        logger.info("[VMs] disk jobs cut off by the restart settled: %s", ", ".join(done))
    return done
