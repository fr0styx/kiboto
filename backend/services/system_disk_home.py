"""Moving Kiboto to another disk (Kiboto OS, btrfs): a whole copy on the new disk, the old one stays as
it is. Root's side.

The chosen disk is erased (system_disk_pick) and gets the same partitions. Everything is copied while
the machine runs, from snapshots (btrfs send), and read again. Then the web process restarts the
machine as Restart does. While it stops, after every ordinary service, a unit of this module copies
what changed since, writes the new disk's own ids into its start files and tells the firmware "once
from the new disk". The new system has ten minutes to come up well: then it becomes the first one.
Otherwise the machine restarts, and the firmware takes the old disk again.

A power cut at any point leaves the old disk whole and first in the firmware's order. Only read-only
snapshots are ever written there, and they go again. The copies to start from stay on the old disk.
A machine that starts the old way (BIOS) knows no "once": it is switched off instead of restarted, and
the page says before that the old disk has to come out."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import uuid as uuids
from collections.abc import Iterator
from dataclasses import asdict
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, PORT, logger
from backend.errors import SaidError
from backend.fsutil import atomic_write_json, read_json, read_small_file
from backend.services import boot_environments, native_update, system_disk_measure
from backend.services import system_disk_pair as pair
from backend.services import system_disk_pick as pick
from backend.services import system_disk_start as start
from backend.services.system_disk_pick import Run, run_tool
from backend.services.system_disk_start import must, save, state, stop

OLD, NEW = "/run/kiboto-move-old", pair.MOVE_TO  # the two disks' top levels while root works on them
KEPT = ".kiboto-move"  # the snapshots that are copied, on both disks, only while it goes on
STEPS = ("clear", "format", "first", "check", "ready")
LAST_UNIT = "kiboto-system-move.service"
LAST_UNIT_FILE = f"/run/systemd/system/{LAST_UNIT}"  # gone with the restart, whatever becomes of it
LAST_SECS = 20 * 60  # systemd forces a restart after 30 minutes
TRY_SECS = 600
LABEL = "Kiboto"
NOTE = start.STATE.lstrip("/")
COPY_FAILED = "Copying to the new disk stopped."

LAST_TEXT = """# Written by Kiboto while it moves to another disk; gone after the restart.
[Unit]
Description=Kiboto: the last changes go to the new disk
DefaultDependencies=no
After=sysinit.target local-fs.target
Before=basic.target shutdown.target
Conflicts=shutdown.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory={here}
Environment=DATA_DIR={data}
ExecStart=/bin/true
ExecStop={python} -m backend.services.system_disk_home last
TimeoutStopSec={secs}
StandardOutput=journal+console
"""


# --- what goes along ------------------------------------------------------------------------------


def subvolumes(text: str) -> list[str]:
    """What moves, from `btrfs subvolume list`: every one but the copies to start from, what is inside
    those, and the snapshots made for moving. A folder comes before what is inside it."""
    system_disk_measure._roots(text)
    out = []
    for line in text.splitlines():
        found = re.search(r"\bpath (.+)$", line)
        path = found.group(1).removeprefix("<FS_TREE>/") if found else ""
        top = path.split("/", 1)[0]
        if (
            path
            and top not in (KEPT, boot_environments.STAGED)
            and not top.startswith("@" + boot_environments.BOOT_ENV_PREFIX)
        ):
            out.append(path)
    return sorted(set(out), key=lambda p: (p.count("/"), p))


def _list(top: str, run: Run) -> list[str]:
    return subvolumes(must(run, ["btrfs", "subvolume", "list", top], "copy", COPY_FAILED, 120))


def _source(run: Run) -> str:
    who = pair.members(run)
    if len(who) != 1 or not who[0].works:
        raise SaidError("Two disks hold Kiboto. Take one away first.", "sysdisk_move_two")
    return f"/dev/{who[0].part}"


def _same_mount(source: str, folder: str, run: Run) -> bool:
    code, out = run(["findmnt", "-n", "-o", "SOURCE,FSTYPE,FSROOT", "--mountpoint", folder], timeout=30)
    parts = out.split()
    return (
        code == 0
        and len(parts) == 3
        and parts[1:] == ["btrfs", "/"]
        and os.path.realpath(parts[0].removesuffix("[/]")) == os.path.realpath(source)
    )


def _mount(what: str, at: str, run: Run) -> None:
    os.makedirs(at, mode=0o700, exist_ok=True)
    if os.path.islink(at):
        raise stop("copy", COPY_FAILED)
    if not os.path.ismount(at):
        must(run, ["mount", "-t", "btrfs", "-o", "subvolid=5,noatime", what, at], "copy", COPY_FAILED, 120)
    if not _same_mount(what, at, run):
        raise stop("copy", COPY_FAILED)


def _unmount(run: Run) -> None:
    for at in (NEW, OLD):
        if os.path.ismount(at):
            expected = pick.by_id(state()["job"]["system"]) if at == NEW else _source(run)
            if not _same_mount(expected, at, run):
                raise stop("copy", COPY_FAILED)
            must(run, ["umount", at], "copy", COPY_FAILED, 120)


def _stage(top: str, job: dict[str, Any], create: bool = False) -> str:
    """Only a private folder made for this job is eligible for cleanup."""
    token = str(uuids.UUID(job["system"]))
    parent = os.path.join(top, KEPT)
    folder = os.path.join(parent, token)
    mark = os.path.join(folder, ".owner")
    if create:
        os.makedirs(parent, mode=0o700, exist_ok=True)
    for current in (parent, folder):
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            if not create:
                return ""
            if current != folder:
                raise stop("copy", COPY_FAILED) from None
            os.mkdir(folder, 0o700)
            with open(mark, "xb") as note:
                note.write(token.encode("ascii"))
                note.flush()
                os.fsync(note.fileno())
            info = os.lstat(current)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise stop("copy", COPY_FAILED)
    if read_small_file(mark, 64) != token.encode("ascii"):
        raise stop("copy", COPY_FAILED)
    return folder


def _drop(top: str, run: Run) -> None:
    job = state()["job"]
    folder = _stage(top, job)
    if not folder:
        return
    allowed = set((job.get("names") or {}).values())
    for number in ("2", "1"):
        at = os.path.join(folder, number)
        if not os.path.lexists(at):
            continue
        if not stat.S_ISDIR(os.lstat(at).st_mode) or not set(os.listdir(at)) <= allowed:
            raise stop("copy", COPY_FAILED)
        for name in sorted(os.listdir(at)):
            path = os.path.join(at, name)
            if not name.isdigit() or not stat.S_ISDIR(os.lstat(path).st_mode):
                raise stop("copy", COPY_FAILED)
            must(run, ["btrfs", "subvolume", "delete", path], "copy", COPY_FAILED, 300)
        os.rmdir(at)
    if set(os.listdir(folder)) != {".owner"}:
        raise stop("copy", COPY_FAILED)
    os.unlink(os.path.join(folder, ".owner"))
    os.rmdir(folder)
    parent = os.path.dirname(folder)
    if not os.listdir(parent):
        os.rmdir(parent)


def measure_here() -> dict[str, int]:
    return system_disk_measure.measure_here()


def _swap_bytes(run: Run) -> int:
    """The new disk gets a swap partition as large as this one's."""
    total = 0
    swaps = pair._swaps(run)
    if len(swaps) > 1:
        raise stop("start", "The system has more than one swap partition.")
    for uuid in swaps:
        name = os.path.basename(os.path.realpath(f"/dev/disk/by-uuid/{uuid}"))
        try:
            with open(f"/sys/class/block/{name}/size", encoding="ascii") as f:
                total += int(f.read()) * 512
        except (OSError, ValueError) as e:
            raise stop("read", COPY_FAILED) from e
        if total <= 0:
            raise stop("read", COPY_FAILED)
    return total


def move_here(disk: str, seen: str, user_id: str, password: str, run: Run = run_tool) -> dict[str, Any]:
    """Root: `disk` (its serial number, as the person saw it) is erased and Kiboto is copied to it. Only
    with an administrator's password. The disk Kiboto is on now is never erased, and stays as it is."""
    from backend.services import admin_verifiers

    admin_verifiers.check_admin_here(user_id, password)
    pair._ready(run)
    _source(run)
    size = measure_here()["bytes"]
    with start.alone():  # adding it up took minutes: everything is asked again
        pair._ready(run)
        return _begin(disk, seen, user_id, size, run)


def _begin(disk: str, seen: str, user_id: str, size: int, run: Run) -> dict[str, Any]:
    before = state().get("job")
    if before:
        raise SaidError("Kiboto is working on its system disks already.", "sysdisk_working")
    pair.not_left()
    source = _source(run)
    offered = pair._offered(pair.members(run), run)
    chosen = pick.find(disk, seen, pair.fresh_targets(offered))
    swap = _swap_bytes(run)
    if chosen.size < size * pair.SPARE + swap + pair._start_size(run) + 64 * pick.MIB:
        raise pick.refuse("small")
    parts = asdict(pick.Layout())
    job = {
        "kind": "move",
        "step": STEPS[0],
        "id": chosen.id,
        "seen": chosen.seen,
        "model": chosen.model,
        "size": chosen.size,
        "began": int(time.time()),
        "bytes": size,
        "from": next((d.id for d in offered if pair._disk_of(os.path.basename(source)) == d.dev), ""),
        "peer": pair._partuuid(os.path.basename(source), run),
        "swap_bytes": swap,
        "bios": not os.path.isdir(start.EFI),
        **{k: parts[k] for k in ("start", "system")},
        "swap": str(uuids.uuid4()) if swap else "",
    }
    save(job=job, left=None)
    logger.warning("[System disk] moving to %s, chosen by administrator %s", chosen.id, user_id)
    try:
        _unit("go", run)
    except SaidError:
        save(job=before)
        raise
    return {"started": True}


def stop_here(disk: str, user_id: str, password: str, run: Run = run_tool) -> dict[str, Any]:
    """Root: moving is stopped before the restart, or the note about a move that ended is put away. The
    old disk is as it was. The new one is emptied only when it never was a whole system."""
    from backend.services import admin_verifiers

    admin_verifiers.check_admin_here(user_id, password)
    _may()
    with start.alone():
        target = state().get("job") or state().get("left") or {}
        if not disk or target.get("id") != disk:
            raise pick.refuse("changed")
        return _stop(run)


def _stop(run: Run) -> dict[str, Any]:
    job = state().get("job") or {}
    if not job and state().get("left"):  # the old disk, started again: the person has read that
        _stays_first(str(state()["left"].get("id") or ""), run)
        save(left=None)
        return {"stopped": True}
    if job.get("kind") != "move":
        raise SaidError("Kiboto is not moving to another disk.", "sysdisk_move_none")
    if (job["step"] == "over" and not job.get("failed")) or _stopping(run):
        raise SaidError("The machine restarts already.", "sysdisk_move_late")
    if pair._running(run):
        must(run, ["systemctl", "stop", pair.UNIT], "copy", COPY_FAILED, 300)
    after = state().get("job") or {}
    if (
        pair._running(run)
        or _stopping(run)
        or after.get("system") != job.get("system")
        or (after.get("step") == "over" and not after.get("failed"))
    ):
        raise SaidError("The machine restarts already.", "sysdisk_move_late")
    # ExecStop must see a failed job even when systemd keeps the old unit definition.
    after = save(job={**after, "failed": after.get("failed") or "cut"})["job"]
    _forget_last(run)
    for unit in (LAST_UNIT, pair.UNIT):
        code, phase = run(["systemctl", "show", "--value", "-p", "ActiveState", unit], timeout=30)
        if code or phase.strip() not in ("inactive", "failed"):
            raise stop("unit", COPY_FAILED)
    if state().get("job") != after or _stopping(run):
        raise SaidError("The machine restarts already.", "sysdisk_move_late")
    cleared = _tidy(after, run, clear_target=True)
    save(job=None)
    pair._tell_screen()
    return {"stopped": True, "cleared": cleared}


def _stays_first(newer: str, run: Run) -> None:
    """The firmware starts this disk from now on, not the newer one (`newer`) that a move put first. A
    machine that starts the old way (BIOS) can't be told: the page says to take that disk out."""
    if not os.path.isdir(start.EFI):
        return
    here = start.mounted_start(start.start_parts(run))
    if here is not None:
        _first(here.partuuid, run)
        have, order = start._entries(run)
        if order and here.partuuid.lower() in have.get(order[0], "").lower():
            return
    if any(d.id == newer for d in pair._offered(pair.members(run), run)):
        raise stop("not_first", "The machine did not accept that it starts from this disk. Take the newer disk out.")


def _may() -> None:
    if not os.path.isdir(start.EFI):
        raise SaidError("A system disk move needs UEFI.", "sysdisk_cannot_bios")
    if not runtime.managed_host():
        raise ValueError("Only a machine Kiboto runs itself has its system disk changed.")
    if os.geteuid() != 0:
        raise PermissionError("the system disks are the root service's work")


def _stopping(run: Run) -> bool:
    return run(["systemctl", "is-system-running"], timeout=30)[1].strip() == "stopping"


def _forget_last(run: Run) -> None:
    """The unit that would copy the last changes goes without doing so."""
    if start._gone(LAST_UNIT_FILE):
        must(run, ["systemctl", "daemon-reload"], "unit", COPY_FAILED, 60)
        must(run, ["systemctl", "stop", LAST_UNIT], "unit", COPY_FAILED, 60)


def _tidy(job: dict[str, Any], run: Run, *, clear_target: bool = False) -> bool:
    """Snapshots go, and the new disk is emptied when it is still the one written down (its serial number,
    and on it the partition Kiboto made) and holds half a copy. Never the disk Kiboto runs from, and never
    a system: once a move got to its last step only a person empties either disk, with the password."""
    try:
        pair._peer(job, pair.members(run), run)
        _mount(_source(run), OLD, run)
        _drop(OLD, run)
    except (OSError, ValueError) as e:
        logger.warning("[System disk] the snapshots made for moving are still there: %s", e)
    _unmount(run)
    if not clear_target or job["step"] == "over" or _found_on(job, run)["is"] != "part":
        return False

    def look() -> list[pick.Disk]:
        members = pair.members(run)
        pair._peer(job, members, run)
        return pair._offered(members, run)

    # Only the explicit, password-confirmed stop can clear an incomplete
    # destination. A failed copy or a reboot by itself must never do so.
    disks = [d for d in look() if d.id == job["id"]]
    expected = sorted(part for part in (job["start"], job["system"], job.get("swap")) if part)
    if len(disks) != 1 or disks[0].size != job["size"] or pair._partitions(disks[0]) != expected:
        raise pick.refuse("changed")
    destination = disks[0]
    with pick.taken(destination.id, destination.seen, look, run) as held:
        pair._peer(job, pair.members(run), run)
        start.forget_entries(job["start"], run)
        pick.empty(held, run)
    start.forget_grub(destination.id)
    return True


# --- the unit: everything that is done while the machine runs --------------------------------------


def _python() -> tuple[str, str]:
    here = "/opt/kiboto/current" if os.path.isdir("/opt/kiboto/current") else os.getcwd()
    return here, sys.executable


def _unit(what: str, run: Run) -> None:
    here, python = _python()
    cmd = ["systemd-run", "--unit", pair.UNIT, "--collect", "--quiet", f"--working-directory={here}"]
    cmd += [f"--setenv=DATA_DIR={DATA_DIR}", f"--setenv=PORT={PORT}", python]
    must(run, [*cmd, "-m", "backend.services.system_disk_home", what], "unit", "The work could not be started.", 30)


def _send(source: str, parent: str, into: str, run: Run) -> None:
    """One snapshot to the new disk; with `parent` only what changed since that one."""
    since = f"-p {shlex.quote(parent)} " if parent else ""
    line = f"btrfs send -q {since}{shlex.quote(source)} | btrfs receive -q {shlex.quote(into)}"
    must(run, ["bash", "-o", "pipefail", "-c", line], "copy", COPY_FAILED, pair.LONG)


def _round(number: int, run: Run) -> list[str]:
    """Snapshots of everything that moves, copied over; the second round only what changed. A
    subvolume's place in the list is its name, the same in both rounds."""
    paths = _list(OLD, run)
    names: dict[str, str] = dict(state()["job"].get("names") or {})
    for path in paths:
        names.setdefault(path, str(len(names)))
    save(job={**state()["job"], "names": names})
    job = state()["job"]
    old_folder, new_folder = (_stage(top, job, create=number == 1) for top in (OLD, NEW))
    if not old_folder or not new_folder:
        raise stop("copy", COPY_FAILED)
    here, there = os.path.join(old_folder, str(number)), os.path.join(new_folder, str(number))
    for folder in (here, there):
        os.mkdir(folder, mode=0o700)
    for path in paths:  # all at one moment, as near as can be
        cmd = ["btrfs", "subvolume", "snapshot", "-r", os.path.join(OLD, path), os.path.join(here, names[path])]
        must(run, cmd, "copy", COPY_FAILED, 300)
    must(run, ["btrfs", "filesystem", "sync", OLD], "copy", COPY_FAILED, 600)
    for path in paths:
        before = os.path.join(old_folder, str(number - 1), names[path])
        known = os.path.isdir(before) and os.path.isdir(os.path.join(new_folder, str(number - 1), names[path]))
        _send(os.path.join(here, names[path]), before if known else "", there, run)
    return paths


def _verify_disks(job: dict[str, Any], run: Run) -> None:
    who = pair.members(run)
    pair._peer(job, who, run)
    disks = [d for d in pair._offered(who, run) if d.id == job["id"]]
    expected = sorted(p for p in (job["system"], job["start"], job.get("swap")) if p)
    if (
        len(disks) != 1
        or disks[0].dev == who[0].disk
        or disks[0].size != job["size"]
        or pair._partitions(disks[0]) != expected
        or any(pair._disk_of(os.path.basename(os.path.realpath(pick.by_id(p)))) != disks[0].dev for p in expected)
    ):
        raise pick.refuse("changed")


def _format(job: dict[str, Any], run: Run) -> None:
    _verify_disks(job, run)
    said = "The new disk could not be prepared."
    must(run, ["mkfs.btrfs", "-q", "-f", "-L", "kiboto", pick.by_id(job["system"])], "start", said, 600)
    if job.get("swap"):
        must(run, ["mkswap", pick.by_id(job["swap"])], "start", said, 120)
    if not job["bios"]:
        start.copy_start_part(job["start"], run)
    run(["udevadm", "trigger", "--settle", "--subsystem-match=block"], timeout=60)


def _step(step: str, job: dict[str, Any], run: Run) -> None:
    if step == "clear":
        _unmount(run)  # what an earlier move may have left there is not this disk
        if os.path.ismount(NEW) or os.path.ismount(OLD):
            raise stop("copy", COPY_FAILED)
        look = lambda: pair.fresh_targets(pair._offered(pair.members(run), run))  # noqa: E731
        layout = pick.Layout(job["start"], job["system"], job.get("swap") or "")
        with pick.taken(job["id"], job["seen"], look, run) as held:
            pair._peer(job, pair.members(run), run)
            pick.erase(held, layout, pair._start_size(run), job["swap_bytes"], run=run)
        start.forget_grub(job["id"])
    elif step == "format":
        _format(job, run)
    elif step == "first":
        _verify_disks(job, run)
        _mount(_source(run), OLD, run)
        _mount(pick.by_id(job["system"]), NEW, run)
        _round(1, run)
    elif step == "check":  # every block of the new disk read and compared with its check sum
        must(run, ["btrfs", "scrub", "start", "-B", NEW], "check", "The new disk could not be read again.", pair.LONG)
    elif step == "ready":
        here, python = _python()
        text = LAST_TEXT.format(here=here, data=DATA_DIR, python=python, secs=LAST_SECS)
        start._put(LAST_UNIT_FILE, text)
        must(run, ["systemctl", "daemon-reload"], "unit", COPY_FAILED, 60)
        must(run, ["systemctl", "start", LAST_UNIT], "unit", "The work could not be started.", 60)


def go(run: Run = run_tool) -> bool:
    """The unit. Afterwards the restart is all that is left: the web process asks for it."""
    job = state().get("job")
    if not job or job.get("kind") != "move" or job.get("failed"):
        return False
    try:
        with native_update._update_lock(native_update.PREFIX):
            for step in STEPS:
                save(job={**state()["job"], "step": step})
                logger.info("[System disk] moving: %s", step)
                pair._tell_screen()
                _step(step, state()["job"], run)
    except native_update.UpdateFailed:
        _failed("kiboto", run)
        return False
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        if pair._going_down(run):
            return False  # the restart ended it: put away at the next start
        _failed(_why(e), run)
        return False
    return True


def _why(e: Exception) -> str:
    key = str((getattr(e, "text", None) or {}).get("msg_key") or "")
    if not key:
        logger.warning("[System disk] moving: %s", e)
    return key.removeprefix("srv.sysdisk_") or "failed"


def _failed(why: str, run: Run) -> None:
    logger.warning("[System disk] not moved: %s", why)
    job = save(job={**state()["job"], "failed": why})["job"]
    _forget_last(run)
    _tidy(job, run)
    pair._tell_screen()


# --- the last changes, while the machine stops ------------------------------------------------------


def _ids(job: dict[str, Any], run: Run) -> dict[str, str]:
    """Old file system id to new one: the system, the start partition, and swap."""

    def uuid(dev: str) -> str:
        said = must(run, ["blkid", "-c", "/dev/null", "-s", "UUID", "-o", "value", dev], "start", COPY_FAILED, 60)
        if not said.strip():
            raise stop("start", COPY_FAILED)
        return said.strip()

    out = {uuid(_source(run)): uuid(pick.by_id(job["system"]))}
    if not job["bios"]:
        here = start.mounted_start(start.start_parts(run))
        if here is None:
            raise stop("start", "The start partition is not there.")
        out[here.uuid] = uuid(pick.by_id(job["start"]))
    swaps = pair._swaps(run)
    if len(swaps) != int(bool(job.get("swap"))):
        raise stop("start", COPY_FAILED)
    for old in swaps:
        out[old] = uuid(pick.by_id(job["swap"]))
    if not all(out) or not all(out.values()) or set(out) & set(out.values()) or len(set(out.values())) != len(out):
        raise stop("start", COPY_FAILED)
    return out


def _with_ids(path: str, ids: dict[str, str], more: Any = None) -> None:
    if not all(ids) or os.path.realpath(path) != path:
        raise stop("start", COPY_FAILED)
    text = start._read(path)
    if not text:
        return
    new = re.sub("|".join(map(re.escape, ids)), lambda m: ids[m.group(0)], text)
    new = more(new) if more else new
    if new != text:
        boot_environments._write(path, new, os.stat(path).st_mode & 0o777)


def with_a_way_back(menu: str) -> str:
    """The start menu for the first start: a system that can't start restarts by itself after 30 s."""
    return re.sub(r"^(\s*linux\S*\s+\S*vmlinuz\S*.*)$", r"\1 panic=30", menu, flags=re.M)


def _place(paths: list[str], run: Run) -> None:
    """The copied snapshots become the new disk's own subvolumes, each where it was."""
    job = state()["job"]
    names = job["names"]
    staging = _stage(NEW, job)
    if not staging:
        raise stop("copy", COPY_FAILED)
    for path in paths:
        to = os.path.join(NEW, path)
        os.makedirs(os.path.dirname(to), exist_ok=True)
        if os.path.isdir(to) and not os.path.islink(to):
            os.rmdir(to)  # an empty folder is all a snapshot has of what was inside it
        cmd = ["btrfs", "subvolume", "snapshot", os.path.join(staging, "2", names[path]), to]
        must(run, cmd, "copy", COPY_FAILED, 300)


def _own_ids(job: dict[str, Any], run: Run) -> None:
    ids = _ids(job, run)
    old = next(iter(ids))  # the old system's file system
    root = os.path.join(NEW, "@rootfs")
    for essential in ("etc/fstab", "boot/grub/grub.cfg"):
        file = os.path.join(root, essential)
        if os.path.realpath(file) != file or old not in start._read(file):
            raise stop("start", COPY_FAILED)
    for path in ("etc/fstab", "etc/initramfs-tools/conf.d/resume"):
        _with_ids(os.path.join(root, path), ids)
    _with_ids(os.path.join(root, "boot/grub/grub.cfg"), ids, with_a_way_back)
    note = {
        "moved": {
            "trying": True,
            "at": int(time.time()),
            "disk": {k: job.get(k) for k in ("id", "model", "size", "start")},
            "from": job.get("from", ""),
            "from_fs": old,
            "ran": int(time.time()),
        }
    }
    path = os.path.join(root, NOTE)
    os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
    atomic_write_json(path, note)
    os.chmod(path, 0o600)
    if job["bios"]:
        said = "The start program could not be put on the disk."
        disk = pair._disk_of(os.path.basename(os.path.realpath(pick.by_id(job["system"]))))
        if not disk:
            raise stop("gone", "The new disk is not there any more.")
        boot = os.path.join(root, "boot")
        must(run, ["grub-install", "--target=i386-pc", f"--boot-directory={boot}", f"/dev/{disk}"], "start", said, 300)
        return
    part = next((p for p in start.start_parts(run) if p.partuuid == job["start"]), None)
    if part is None:
        raise stop("gone", "The new disk is not there any more.")
    with start._other(part, run) as esp:
        start.make_same(boot_environments.ESP, esp)
        for at, _folders, files in os.walk(esp):
            for name in files:
                if name == "grub.cfg":
                    _with_ids(os.path.join(at, name), ids)


def _once_from(job: dict[str, Any], run: Run) -> None:
    """The firmware starts the new disk once; its order, with the old disk first, stays as it is."""
    part = next((p for p in start.start_parts(run) if p.partuuid == job["start"]), None)
    if part is None:
        raise stop("gone", "The new disk is not there any more.")
    file = start.loader(boot_environments.ESP)
    if not file:
        raise stop("start", "The start program is not there.")
    start.forget_entries(part.partuuid, run)
    before = start._entries(run)[0]
    cmd = ["efibootmgr", "--quiet", "--create-only", "--disk", f"/dev/{part.disk}", "--part", str(part.number)]
    must(run, [*cmd, "--label", LABEL, "--loader", file], "firmware", "The firmware took no start entry.", 60)
    new = sorted(set(start._entries(run)[0]) - set(before))
    if len(new) != 1 or part.partuuid not in start._entries(run)[0].get(new[0], "").lower():
        raise stop("firmware", "The firmware took no start entry.")
    must(run, ["efibootmgr", "--quiet", "--bootnext", new[0]], "firmware", "The firmware took no start entry.", 60)


def last(run: Run = run_tool) -> bool:
    """Everything has stopped: what changed since the first copy goes over, and the next start is from
    the new disk. When any of it fails, nothing is told to the firmware: the old disk starts."""
    job = state().get("job") or {}
    if job.get("kind") != "move" or job.get("step") != "ready" or job.get("failed"):
        return False
    print("Kiboto: copying the last changes to the new disk. Don't switch the machine off.", flush=True)
    try:
        _verify_disks(job, run)
        _mount(_source(run), OLD, run)
        _mount(pick.by_id(job["system"]), NEW, run)
        _place(_round(2, run), run)
        _own_ids(state()["job"], run)
        _drop(NEW, run)
        _drop(OLD, run)
        must(run, ["btrfs", "filesystem", "sync", NEW], "copy", COPY_FAILED, 600)
        save(job={**state()["job"], "step": "over", "left_at": int(time.time())})
        os.sync()
        if not job["bios"]:
            _once_from(job, run)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        save(job={**state()["job"], "failed": _why(e)})
        print("Kiboto: this did not work. The machine starts from the old disk, as before.", flush=True)
        return False
    finally:
        _unmount(run)
        os.sync()
    print("Kiboto: done. The machine starts from the new disk now.", flush=True)
    return True


# --- after the restart ------------------------------------------------------------------------------


def at_start(run: Run = run_tool) -> None:
    """The root service starts. On the new disk: ten minutes to come up well. On the old one: the new
    one did not start, or the machine was started from the old disk later on."""
    if not os.path.isdir(start.EFI):
        return
    with start.alone(wait=60):
        _at_start(run)


def _at_start(run: Run) -> None:
    note = state()
    if (note.get("moved") or {}).get("trying"):
        if not pair._running(run):
            _unit("arrive", run)
        return
    job = note.get("job") or {}
    if job.get("kind") != "move":
        _when_the_old_one_ran(run)
        pair.at_start(run)
        return
    # the file is gone after a restart of the machine: while it is there, only this service restarted
    if pair._running(run) or os.path.exists(LAST_UNIT_FILE):
        return
    if job["step"] == "over":  # a whole system is on the new disk: nothing here ever empties it
        found = _found_on(job, run)
        if found["ran"]:
            save(whole={"id": job["id"], "part": job["system"], "ran": found["ran"]})
        if found["is"] == "system":  # asked at every start: it may have come up later
            save(
                job=None,
                left={
                    "id": job.get("id"),
                    "model": job.get("model"),
                    "size": job.get("size"),
                    "at": job.get("left_at"),
                },
            )
            logger.warning("[System disk] this is the old disk: Kiboto moved to %s", job.get("id"))
        elif not job.get("failed"):
            save(job={**job, "failed": "back", "back_at": int(time.time())})
        return
    if not job.get("tidied"):  # it ended half way, or its last changes were not copied
        save(job={**job, "failed": job.get("failed") or "cut"})
        _unit("tidy", run)


BY_UUID = "/dev/disk/by-uuid"
# written while a system runs, and when it stops: how it is told when a disk ran last
RUNS = (NOTE, "var/lib/systemd/random-seed", "var/lib/systemd/timesync/clock", "var/log/wtmp", "var/log/journal")


def _found_on(job: dict[str, Any], run: Run) -> dict[str, Any]:
    """The new disk, looked into without changing it. "is": "system" (it came up well once), "whole" (it
    has everything and may have started), "part" (half a copy), or "" when that can't be told: it is not
    there, or can't be opened or read. "ran": when it ran last, 0 when it never did or isn't known."""
    return _looked_at(pick.by_id(job["system"]), run, expected=job)


def _looked_at(path: str, run: Run, *, expected: dict[str, Any] | None = None) -> dict[str, Any]:
    nothing = {"is": "", "ran": 0}
    if not os.path.exists(path) or os.path.ismount(NEW):
        return nothing
    os.makedirs(NEW, mode=0o700, exist_ok=True)
    how = "ro,rescue=nologreplay,subvolid=5"  # nothing at all is written, not even what a cut left open
    if run(["mount", "-t", "btrfs", "-o", how, path, NEW], timeout=60)[0] != 0:
        return nothing
    try:
        if not _same_mount(path, NEW, run):
            return nothing
        root = os.path.join(NEW, "@rootfs")
        try:
            found = os.lstat(root)
        except FileNotFoundError:
            if expected and _stage(NEW, expected):
                return {"is": "part", "ran": 0}
            return nothing
        if not stat.S_ISDIR(found.st_mode):
            return nothing
        note = os.path.join(root, NOTE)
        if os.path.realpath(note) != note:
            return nothing
        moved = json.loads(read_small_file(note) or b"{}").get("moved")
        if not isinstance(moved, dict) or not moved:
            return nothing
        times = [os.stat(os.path.join(root, p)).st_mtime for p in RUNS if os.path.exists(os.path.join(root, p))]
        return {
            "is": "whole" if moved.get("trying") or moved.get("unwell") else "system",
            "ran": int(max(times, default=0)),
        }
    except (OSError, ValueError, AttributeError) as e:
        logger.warning("[System disk] the new disk can't be read: %s", e)
        return nothing
    finally:
        run(["umount", NEW], timeout=60)


def _when_the_old_one_ran(run: Run) -> None:
    """On the new disk: the old one may have been started again since, and then holds something newer."""
    moved = state().get("moved") or {}
    if moved.get("from_fs"):
        ran = _looked_at(os.path.join(BY_UUID, moved["from_fs"]), run)["ran"]
        if ran > int(moved.get("ran") or 0):
            save(moved={**moved, "ran": ran})


def arrive(run: Run = run_tool, healthy: Any = None) -> bool:
    """The new disk's first start: the same check as after an update. Well: this disk is the first one
    from now on. Not: the machine restarts, and the firmware takes the old disk."""
    moved = dict(state().get("moved") or {})
    if not moved.get("trying"):
        return False
    ok, why = (healthy or native_update.healthy)(int(PORT), timeout=TRY_SECS)
    # back only once, and only where the firmware takes the old disk by itself: never restart for ever
    if not ok and (moved.get("sent_back") or not os.path.isdir(start.EFI)):
        logger.warning("[System disk] Kiboto is not well on the new disk (%s), and stays on it", why)
        save(moved={**moved, "trying": False, "unwell": True})
        return False
    if not ok:
        save(moved={**moved, "sent_back": True})
        os.sync()
        logger.warning("[System disk] Kiboto is not well on the new disk (%s): back to the old one", why)
        run(["systemctl", "--no-block", "reboot"], timeout=60)
        return False
    if os.path.isdir(start.EFI):
        try:
            _first(str((moved.get("disk") or {}).get("start") or ""), run)
        except (OSError, ValueError) as e:
            logger.error("[System disk] the firmware did not retain the new disk first: %s", e)
            save(moved={**moved, "trying": False, "unwell": True})
            return False
    save(moved={**moved, "trying": False, "sent_back": None})
    boot_environments.save_list(DATA_DIR, [], once={})
    # the start files know the new swap, and the menu lists no copies of the old disk
    for name, work in (
        ("start files", lambda: run(["update-initramfs", "-u", "-k", "all"], timeout=900)),
        ("start menu", boot_environments.write_menu),
    ):
        try:
            work()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            logger.warning("[System disk] the %s of the new disk: %s", name, e)
    return True


def _first(partuuid: str, run: Run) -> None:
    have, order = start._entries(run)
    mine = [n for n, line in have.items() if partuuid and partuuid.lower() in line.lower()]
    if len(mine) != 1 or not order:
        raise stop("firmware", "The firmware took no start entry.")
    rest = [n for n in order if n not in mine]
    expected = [*mine, *rest]
    must(
        run,
        ["efibootmgr", "--quiet", "--bootorder", ",".join(expected)],
        "firmware",
        "The firmware took no start entry.",
        60,
    )
    entries, current = start._entries(run)
    if current != expected or partuuid.lower() not in entries.get(mine[0], "").lower():
        raise stop("firmware", "The firmware did not keep the new disk first.")


def main(what: str) -> int:
    if not os.path.isdir(start.EFI):
        return 1
    if what == "go":
        return 0 if go() else 1
    if what == "last":
        return 0 if last() else 1
    if what == "arrive":
        return 0 if arrive() else 1
    if what == "tidy":
        job = state().get("job") or {}
        if job.get("kind") == "move" and job.get("failed"):
            _tidy(job, run_tool)
            save(job={**job, "tidied": True})
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
