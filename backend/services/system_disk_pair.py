"""Two system disks that hold the same (Kiboto OS, btrfs raid1): adding the second, filling in for one
that failed, their state, and keeping both able to start the machine. Root's side.

The web process may ask for four things (host door): the state (look_here, wakes no drive), a second
disk (add_here, with an administrator's password checked here), going on with the disk that works
after the other failed (leave_here, erases nothing), and the monthly check (check_here).

The long part runs in a unit of its own (go), so a restart of Kiboto doesn't stop it. Before each step
it is written down in root's note (system_disk_start.STATE). A power cut before the new disk is part
of the system leaves the machine on its first disk, and the page says it was not finished; after that
the work goes on by itself at the next start (resume). Until it is finished no disk may be pulled out:
the page, the machine's own screen and the window before all say so."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, replace
from typing import Any

from backend import runtime
from backend.config import DATA_DIR, logger
from backend.errors import SaidError
from backend.services import boot_environments, native_update, system_disk_clean
from backend.services import system_disk_pick as pick
from backend.services import system_disk_start as start
from backend.services.system_disk_pick import Run, run_tool
from backend.services.system_disk_start import must, save, state, stop

UNIT = start.DISK_UNIT
SPARE = 1.25  # what is used must fit on a smaller disk with a quarter to spare
ROOM = 3 * 2**30  # btrfs needs this much of the first disk not yet given out to write its new copy
CHECK_EVERY = 30 * 86400
ALL_TWICE = ["-dconvert=raid1,soft", "-mconvert=raid1,soft", "-sconvert=raid1,soft"]
ALL_ONCE = ["-dconvert=single,soft", "-mconvert=dup,soft", "-sconvert=dup,soft"]
# add: read, helper, erase, copy | the new disk is part of the system from here on: join, drop, fill, start, check
ADD_STEPS = ("read", "helper", "erase", "copy", "join", "drop", "fill", "start", "check")
LEAVE_STEPS = ("once", "drop", "alone")
REMOVE_STEPS = ("over", "apart", "empty", "alone")  # taking away one of two that work
STEPS = {"add": ADD_STEPS, "leave": LEAVE_STEPS, "remove": REMOVE_STEPS}
ALONE_UNTIL = ("read", "helper", "erase")  # a cut here: nothing goes on by itself
LONG = 7 * 86400.0
MOVE_TO = "/run/kiboto-move-new"


@dataclass
class Member:
    """One disk of the system's file system, as btrfs knows it."""

    number: int
    part: str  # the partition's kernel name, "" when the disk is gone
    disk: str
    size: int
    given: int  # of it, given out to data and metadata
    errors: int = 0
    absent: bool = False  # btrfs itself runs without it (since the start): nothing new is put there
    unsure: bool = False  # the kernel does not say whether it uses it

    @property
    def works(self) -> bool:
        return bool(self.part) and not self.errors and not self.absent and not self.unsure


def _disk_of(part: str) -> str:
    """The whole disk a partition is on ("" when it is on none: an encrypted volume, an array)."""
    if not part or not os.path.exists(f"/sys/class/block/{part}/partition"):
        return ""
    return os.path.basename(os.path.dirname(os.path.realpath(f"/sys/class/block/{part}")))


_DEVID = re.compile(r"devid\s+(\d+)\s+size\s+(\d+)\s+used\s+(\d+)\s+path[ \t]*(.*)$", re.M)
_STAT = re.compile(r"^\[(.+?)\]\.(\w+)\s+(\d+)", re.M)
LOST = ("write_io_errs", "read_io_errs", "flush_io_errs")  # the disk did not do what it was asked
DEVINFO = "/sys/fs/btrfs"
MANY = 50  # wrong blocks btrfs repaired from the other disk: a few are no failed disk


def _in_use(fs: str, number: int) -> bool | None:
    """Whether btrfs writes to this disk of the running system; None when the kernel doesn't say. Its path
    says nothing: a disk that was left out at the start gets it back as soon as udev looks at it, and is
    still not used."""
    try:
        with open(os.path.join(DEVINFO, fs, "devinfo", str(number), "writeable"), encoding="ascii") as f:
            return f.read().strip() == "1"
    except (OSError, ValueError):
        return None


def members(run: Run = run_tool) -> list[Member]:
    """The disks of the running system's file system, missing ones too. No drive is woken."""
    said = must(run, ["btrfs", "filesystem", "show", "--raw", "/"], "read", "The system disk could not be read.", 60)
    out = []
    rows = _DEVID.findall(said)
    count = re.findall(r"\bTotal devices (\d+)\s", said)
    if not rows or count != [str(len(rows))] or len({row[0] for row in rows}) != len(rows):
        raise stop("read", "The system disk could not be read.")
    fs = _root_id(run) if len(rows) > 1 else ""
    for number, size, given, path in rows:
        real = os.path.basename(os.path.realpath(path.strip())) if path.strip().startswith("/dev/") else ""
        gone = not real or "missing" in path.lower() or not os.path.exists(f"/sys/class/block/{real}")
        used = _in_use(fs, int(number)) if fs else True
        absent = not path.strip().startswith("/dev/") or "missing" in path.lower() or used is False
        part = "" if gone or used is False else real
        unsure = used is None and bool(part)
        out.append(Member(int(number), part, _disk_of(part), int(size), int(given), absent=absent, unsure=unsure))
    code, said = run(["btrfs", "device", "stats", "/"], timeout=60)
    seen: dict[int, set[str]] = {m.number: set() for m in out}
    for name, what, value in _STAT.findall(said if code == 0 else ""):
        for m in out:
            if name == f"devid:{m.number}" or (m.part and os.path.basename(os.path.realpath(name)) == m.part):
                seen[m.number].add(what)
                m.errors += int(value)
    for m in out:
        if m.part and not {*LOST, "corruption_errs", "generation_errs"} <= seen[m.number]:
            m.unsure = True  # no trustworthy counters is not evidence the disk is healthy
    return out


def kept_twice(run: Run = run_tool) -> tuple[int, int]:
    """How much of what the system holds is on both disks, and how much there is (bytes)."""
    said = must(run, ["btrfs", "filesystem", "df", "--raw", "/"], "read", "The system disk could not be read.", 60)
    twice = everything = 0
    for name, profile, used in re.findall(r"^(\w+(?:\+\w+)?), (\w+): total=\d+, used=(\d+)", said, re.M):
        if name == "GlobalReserve":
            continue
        everything += int(used)
        twice += int(used) if profile.upper() == "RAID1" else 0
    return twice, everything


def _all_twice(run: Run) -> bool:
    said = must(run, ["btrfs", "filesystem", "df", "--raw", "/"], "read", "The system disk could not be read.", 60)
    rows = re.findall(r"^(\w+(?:\+\w+)?), (\w+): total=(\d+)", said, re.M)
    real = [p.upper() for name, p, total in rows if name != "GlobalReserve" and int(total)]
    blocks = {kind for name, _profile, total in rows if int(total) for kind in name.split("+")}
    return {"Data", "Metadata", "System"} <= blocks and all(p == "RAID1" for p in real)


def cannot(layout: dict[str, Any]) -> str:
    """Why this machine's system disk can't get a second one, or be moved; "" when it can."""
    source = str(layout.get("root_source") or "")
    if not os.path.isdir(start.EFI):
        return "bios"
    if layout.get("encrypted_root"):
        return "encrypted"
    if layout.get("root_fs") != "btrfs" or not layout.get("menu_entries"):
        return "installed"
    if layout.get("started_from_copy"):
        return ""  # said as what it waits for: a restart is enough
    if layout.get("root_subvol") != "@rootfs" or not _disk_of(os.path.basename(os.path.realpath(source))):
        return "installed"
    return ""


def _waits(layout: dict[str, Any], prefix: str, data_dir: str, run: Run, locked: bool = False) -> str:
    from backend.services import system_reset

    if system_reset.state().get("phase") not in (None, "", "done") or os.path.lexists(system_reset.HERE.hold):
        return "reset"
    return system_disk_clean.waits_for(layout, prefix, run, locked=locked)


def _root_id(run: Run) -> str:
    return must(run, ["findmnt", "-no", "UUID", "/"], "read", "The system disk could not be read.", 30).strip()


def _start_size(run: Run) -> int:
    """How large the new disk's start partition is; 0 on a machine that starts the old way (BIOS)."""
    if not os.path.isdir(start.EFI):
        return 0
    here = start.mounted_start(start.start_parts(run))
    if here is None:
        raise stop("start", "The start partition is not there.")
    return here.size


def _least(run: Run) -> int:
    """The smallest disk that will do."""
    used = kept_twice(run)[1]
    return max(pick.MIN_SIZE, int(used * SPARE) + _start_size(run) + 64 * pick.MIB)


def _offered(who: list[Member], run: Run) -> list[pick.Disk]:
    return pick.disks({m.part for m in who if m.part}, _root_id(run), _least(run), run)


# --- the state ------------------------------------------------------------------------------------


def _shown(who: list[Member], every: list[pick.Disk], busy: bool) -> list[dict[str, Any]]:
    known = {d.dev: d for d in every}
    noted = state().get("disks") or {}
    out = []
    for m in who:
        d = known.get(m.disk)
        was = noted.get(str(m.number)) or {}
        how = (
            "missing"
            if not m.part
            else "errors"
            if m.errors
            else "unsure"
            if m.unsure
            else "filling"
            if busy
            else "healthy"
        )
        about = d.shown() if d else {"id": was.get("id", ""), "model": was.get("model", ""), "size": was.get("size", 0)}
        about = {k: about.get(k) for k in ("id", "dev", "size", "model", "kind")}
        out.append({**about, "number": m.number, "state": how, "errors": m.errors, "out": m.absent})
    return out


def _joined(job: dict[str, Any], who: list[Member], run: Run) -> dict[str, bool]:
    """`joined`: the new disk is part of the system. `both`: a part of the system is only on one of the
    disks, so neither may be pulled out, whatever it is like."""
    new = _new_part(job)
    joined = bool(new) and new in [m.part for m in who]
    return {"joined": joined, "both": joined and len([m for m in who if m.part]) > 1 and not _all_twice(run)}


def _moved(job: dict[str, Any]) -> dict[str, int]:
    """How much is on the new disk by now."""
    done = 0
    if os.path.ismount(MOVE_TO):
        room = os.statvfs(MOVE_TO)
        done = (room.f_blocks - room.f_bfree) * room.f_frsize
    total = int(job.get("bytes") or 0)
    return {"done": min(done, total) if job.get("step") in ("clear", "format", "first") else total, "total": total}


def _job_shown(job: dict[str, Any], run: Run) -> dict[str, Any]:
    out = {k: job.get(k) for k in ("kind", "step", "id", "model", "size", "began", "failed")}
    out["running"] = _running(run)
    if job["kind"] == "move":
        return {**out, **_moved(job), **{k: job.get(k) for k in ("bios", "left_at", "back_at")}}
    if job["kind"] == "add":
        out.update(_joined(job, members(run), run))
    if job.get("step") in ("fill", "once", "apart"):
        twice, everything = kept_twice(run)
        out["done"], out["total"] = twice if job["step"] == "fill" else everything - twice, everything
    return out


def look_here(run: Run = run_tool, prefix: str = "", data_dir: str = "") -> dict[str, Any]:
    """Root: the system disk or disks, how they are, the work that runs or was not finished, and every
    other disk with whether it could be used. Changes nothing and wakes no drive."""
    if os.geteuid() != 0:
        raise PermissionError("the system disks are looked at by the root service")
    layout = boot_environments.detect_root_layout()
    why = cannot(layout)
    if why:
        return {"cannot": why, "state": "one", "disks": [], "others": [], "job": None, "waits": "", "checked": 0}
    note = state()
    moved = dict(note.get("moved") or {})
    job = note.get("job") or None
    if moved.get("trying"):  # the first start from the new disk: it is being checked
        job = {"kind": "move", "step": "arrive", **(moved.get("disk") or {})}
    who = members(run)
    every = _offered(who, run)
    shown = _shown(who, every, bool(job))
    old = next((d for d in every if d.id and d.id == moved.get("from") and _holds(d, moved.get("from_fs"))), None)
    bad = any(d["state"] in ("missing", "errors") for d in shown)
    twins = [d for d in every if not d.why and d.on_it.get("what") == "twin"]
    unsure = any(d["state"] == "unsure" for d in shown)
    how = "one" if len(who) < 2 else "failed" if bad else "unsure" if unsure else "filling" if job else "two"
    return {
        "cannot": "",
        "state": how,
        "disks": shown,
        "others": [_with_kiboto(d, note) for d in fresh_targets(every) if d.why != "system"],
        "away": twins[0].id if twins and (how == "failed" or note.get("alone")) else "",
        "away_ran": bool(twins) and _ran_alone(twins[0], who, every, _root_id(run)),
        "room": min((m.size for m in who if m.size), default=0),
        "job": _job_shown(job, run) if job else None,
        "waits": _waits(layout, prefix or native_update.PREFIX, data_dir or DATA_DIR, run),
        "checked": note.get("checked") or 0,
        "since": note.get("since") or 0,  # a copy of the system from before needs both disks to start
        "used": kept_twice(run)[1],
        "bios": not os.path.isdir(start.EFI),  # it can't be told to start another disk just once
        # Kiboto came here from another disk, which is still there as it was; or this is that old disk
        "moved": {"at": moved.get("at"), "from": old.id if old else "", "unwell": bool(moved.get("unwell"))}
        if old or moved.get("unwell")
        else None,
        "left": note.get("left"),
    }


def _ran_alone(twin: pick.Disk, who: list[Member], every: list[pick.Disk], uuid: str) -> bool:
    """Whether this disk, back from being away, ran the machine by itself meanwhile: it has another label
    than both had when they parted. What was written then is only on it."""
    since = start.alone_since()
    mine = [d for d in every if d.dev in {m.disk for m in who if m.disk}]
    had = since[1] if len(since) == 2 else _label(mine[0], uuid) if mine else ""
    return _label(twin, uuid) != had


def _label(disk: pick.Disk, uuid: str) -> str:
    return next((str(n.get("label") or "") for n in disk.parts if str(n.get("uuid") or "") == uuid), "")


def _with_kiboto(disk: pick.Disk, note: dict[str, Any]) -> dict[str, Any]:
    """A disk for the page; one that holds a whole Kiboto of this machine says so, and when it ran last."""
    moved, whole = note.get("moved") or {}, note.get("whole") or {}
    if moved.get("from") == disk.id and _holds(disk, moved.get("from_fs")):
        return {**disk.shown(), "kiboto": moved.get("ran") or moved.get("at")}
    ids = {str(n.get("partuuid") or "").lower() for n in disk.parts}
    if whole.get("id") == disk.id and whole.get("part") in ids:
        return {**disk.shown(), "kiboto": whole.get("ran")}
    return disk.shown()


def _holds(disk: pick.Disk, uuid: Any) -> bool:
    return bool(uuid) and any(str(n.get("uuid") or "") == uuid for n in disk.parts)


# --- what the door may start ----------------------------------------------------------------------


def fresh_targets(every: list[pick.Disk]) -> list[pick.Disk]:
    """A leftover system or detached mirror may be the only working fallback. Keep it off limits."""
    note = state()
    return [
        replace(d, why="in_use")
        if not d.why and (d.on_it.get("what") in ("twin", "system", "windows") or "kiboto" in _with_kiboto(d, note))
        else d
        for d in every
    ]


def _ready(run: Run) -> dict[str, Any]:
    """The checks before anything starts; the layout."""
    if not runtime.managed_host():
        raise ValueError("Only a machine Kiboto runs itself has its system disk changed.")
    if os.geteuid() != 0:
        raise PermissionError("the system disks are the root service's work")
    layout = boot_environments.detect_root_layout()
    why = cannot(layout)
    if why:
        raise SaidError("This system disk can't have a second one.", f"sysdisk_cannot_{why}")
    moved = state().get("moved") or {}
    if moved.get("trying") or moved.get("unwell") or _running(run):
        raise SaidError("Kiboto is working on its system disks already.", "sysdisk_working")
    waits = _waits(layout, native_update.PREFIX, DATA_DIR, run)
    if waits:
        raise SaidError("Something else is changing the system now. Try again later.", f"sysdisk_wait_{waits}")
    return layout


def add_here(disk: str, seen: str, user_id: str, password: str, run: Run = run_tool) -> dict[str, Any]:
    """Root: `disk` (its serial number, as the person saw it: `seen`) is erased and becomes the second
    system disk, or takes the place of one that failed. Only with an administrator's password, checked
    against root's own copy. Answers once everything that can refuse has been asked; the unit asks it
    all again right before it erases."""
    from backend.services import admin_verifiers

    admin_verifiers.check_admin_here(user_id, password)
    with start.alone():
        return _add(disk, seen, user_id, run)


def not_left() -> None:
    """Kiboto moved away from this disk: the newer one is on another disk, which is not to be erased from
    here before a person has said that this one is to go on."""
    if state().get("left"):
        raise SaidError("This is the old system disk: Kiboto moved to another one.", "sysdisk_left")


def _add(disk: str, seen: str, user_id: str, run: Run) -> dict[str, Any]:
    _ready(run)
    not_left()
    who = members(run)
    before = state().get("job")
    if before and before.get("kind") == "add" and before.get("failed") and before.get("id") == disk:
        if _new_part(before) in [m.part for m in who if m.part]:
            return _go_on(before, run)
    if any(m.unsure for m in who):
        raise SaidError("Kiboto can't tell how one of the system disks is. Restart the machine.", "sysdisk_unsure")
    if not any(m.works for m in who):
        raise SaidError("One of the two disks has failed. Replace it first.", "sysdisk_not_both")
    if len([m for m in who if m.works]) > 1:
        raise SaidError("Two disks hold Kiboto already.", "sysdisk_two_already")
    if before and not before.get("failed"):
        raise SaidError("Kiboto is working on its system disks already.", "sysdisk_working")
    chosen = pick.find(disk, seen, fresh_targets(_offered(who, run)))
    parts = asdict(pick.Layout())
    healthy = next(m for m in who if m.works)
    job = {
        "kind": "add",
        "peer": _partuuid(healthy.part, run),
        "step": "read",
        "id": chosen.id,
        "seen": chosen.seen,
        "model": chosen.model,
        "size": chosen.size,
        "began": int(time.time()),
        **{k: parts[k] for k in ("start", "system")},
    }
    save(job=job)
    logger.warning("[System disk] %s chosen as a system disk by administrator %s", chosen.id, user_id)
    try:
        _unit("go", run)
    except SaidError:
        save(job=before)
        raise
    return {"started": True}


def _go_on(before: dict[str, Any], run: Run, step: str = "join") -> dict[str, Any]:
    """The disk is part of the system already, but the work on it ended: it goes on at `step`."""
    save(job={**before, "step": step, "failed": None, "began": int(time.time())})
    try:
        _unit("go", run)
    except SaidError:
        save(job=before)
        raise
    return {"started": True}


def leave_here(run: Run = run_tool) -> dict[str, Any]:
    """Root: go on with the disk that works. Only while the other one failed or is gone, or for work
    that was not finished: it takes away no working copy, and erases nothing."""
    with start.alone():
        return _leave(run)


def _survivor(who: list[Member], run: Run) -> str:
    healthy = [m for m in who if m.works and m.disk]
    if len(healthy) != 1 or any(not m.works and not m.absent for m in who):
        raise SaidError("One of the two disks has failed. Replace it first.", "sysdisk_not_both")
    return _partuuid(healthy[0].part, run)


def _leave(run: Run) -> dict[str, Any]:
    _ready(run)
    job = state().get("job") or {}
    if job.get("kind") == "move" or (job and not job.get("failed")):
        raise SaidError("Kiboto is working on its system disks already.", "sysdisk_working")
    who = members(run)
    if len(who) < 2:
        if not job:
            raise SaidError("Only one disk holds Kiboto.", "sysdisk_one_only")
        save(job={"kind": "leave", "step": "alone", "peer": _survivor(who, run), "began": int(time.time())})
    elif len(who) != 2 or not _all_twice(run):
        raise SaidError("Leave both disks in: a part of Kiboto is only on one of them.", "sysdisk_leave_in")
    elif all(m.works for m in who):
        raise SaidError("Both disks work.", "sysdisk_both_work")
    elif any(not m.absent for m in who if not m.works):
        # btrfs would still put new data on it, and with one copy of each that data would be lost
        raise SaidError(
            "Switch the machine off and take the failed disk out first. Then go on with one.", "sysdisk_take_out_first"
        )
    else:
        missing = [m.number for m in who if m.absent and not m.part]
        if len(missing) != 1:
            raise stop("gone", "The disk is not there any more.")
        save(
            job={
                "kind": "leave",
                "step": "once",
                "peer": _survivor(who, run),
                "missing": missing[0],
                "began": int(time.time()),
            }
        )
    _unit("go", run)
    return {"started": True}


def remove_here(disk: str, user_id: str, password: str, run: Run = run_tool) -> dict[str, Any]:
    """Root: one of two system disks that work (its serial number) is emptied and leaves the system.
    Only with an administrator's password, only while the other one works, and only a disk btrfs itself
    names as one of the system's two. Also goes on with this when it ended before its end, and takes
    back a new disk whose filling ended with an error."""
    from backend.services import admin_verifiers

    admin_verifiers.check_admin_here(user_id, password)
    with start.alone():
        return _remove(disk, user_id, run)


def _remove(disk: str, user_id: str, run: Run) -> dict[str, Any]:
    _ready(run)
    before = state().get("job")
    if before and before.get("failed") and before.get("kind") == "remove" and before.get("id") == disk:
        return _go_on(before, run, before["step"])
    undo = bool(before and before.get("failed") and before.get("kind") == "add" and before.get("id") == disk)
    if before and not undo:
        raise SaidError("Kiboto is working on its system disks already.", "sysdisk_working")
    who = members(run)
    every = {d.dev: d for d in _offered(who, run)}
    goes = [m for m in who if m.disk and every.get(m.disk) and every[m.disk].id == disk]
    if len(who) != 2 or len(goes) != 1 or not disk:
        raise SaidError("This disk is not one of two system disks.", "sysdisk_not_of_two")
    stays = next(m for m in who if m is not goes[0])
    if not stays.works or not (goes[0].works or undo):  # a new disk that fails is why it goes again
        raise SaidError("One of the two disks has failed. Replace it first.", "sysdisk_not_both")
    _room_alone(stays, run)
    chosen = every[goes[0].disk]
    ids = {p.disk: p.partuuid for p in start.start_parts(run)}
    ours = {ids.get(chosen.dev, ""), _partuuid(goes[0].part, run)} - {""}
    more = _more_on_it(chosen, ours)
    if more:
        raise SaidError(
            f"There is more on this disk than Kiboto: {', '.join(more)}. Move that somewhere else first.",
            "sysdisk_more_on_it",
            names=", ".join(more),
        )
    job = {
        "kind": "remove",
        "step": "over",
        "id": chosen.id,
        "model": chosen.model,
        "size": chosen.size,
        "began": int(time.time()),
        "start": ids.get(chosen.dev, ""),
        "system": _partuuid(goes[0].part, run),
        "peer": _partuuid(stays.part, run),
        "partitions": _partitions(chosen),
    }
    save(job=job)
    logger.warning("[System disk] %s is taken away from the system by administrator %s", chosen.id, user_id)
    try:
        _unit("go", run)
    except SaidError:
        save(job=before)
        raise
    return {"started": True}


def _more_on_it(disk: pick.Disk, ours: set[str]) -> list[str]:
    """The partitions on a system disk that are not Kiboto's: neither its start partition nor the system
    (`ours`, by id), nor swap, BIOS's place for GRUB, or the frame an old partition table puts around others."""
    frame = {pick.BIOS_TYPE.lower(), "0x5", "0xf", "0x85"}
    out = []
    for n in disk.parts[1:]:
        mine = str(n.get("partuuid") or "").lower() in ours or n.get("fstype") == "swap"
        if n.get("type") == "part" and not mine and str(n.get("parttype") or "").lower() not in frame:
            out.append(str(n.get("label") or n.get("name") or ""))
    return out


def _partuuid(part: str, run: Run) -> str:
    said = must(run, ["lsblk", "-dno", "PARTUUID", f"/dev/{part}"], "read", "The system disk could not be read.", 30)
    if not said.strip():
        raise stop("read", "The system disk could not be read.")
    return said.strip().lower()


def check_here(run: Run = run_tool) -> dict[str, Any]:
    """Root: with two healthy disks, both start partitions are made the same again, and once a month
    every block is read and compared with its check sum. {"started"}: whether the reading began."""
    if not runtime.managed_host() or os.geteuid() != 0 or not os.path.isdir(start.EFI) or not state().get("helper"):
        return {"started": False}
    with start.alone(wait=60):
        return _check(run)


def _check(run: Run) -> dict[str, Any]:
    if resume(run):
        return {"started": True}
    note = state()
    if not _running(run) and any(m.absent for m in members(run)):  # the work itself ends that time alone
        start.mark_alone(run)
    if not note.get("job"):  # work that runs or ended looks after the start partitions itself
        keep(run)
    due = time.time() - float(note.get("checked") or 0) >= CHECK_EVERY
    if note.get("job") or note.get("alone") or not due or _running(run) or len(members(run)) < 2:
        return {"started": False}
    _unit("check", run)
    return {"started": True}


# --- the unit -------------------------------------------------------------------------------------


def _running(run: Run) -> bool:
    return start.disk_busy(run)


def _unit(what: str, run: Run) -> None:
    here = "/opt/kiboto/current" if os.path.isdir("/opt/kiboto/current") else os.getcwd()
    cmd = ["systemd-run", "--unit", UNIT, "--collect", "--quiet", f"--working-directory={here}"]
    cmd += [f"--setenv=DATA_DIR={DATA_DIR}", sys.executable, "-m", "backend.services.system_disk_pair", what]
    must(run, cmd, "unit", "The work could not be started.", 30)


def resume(run: Run = run_tool) -> bool:
    """At the root service's start: work a restart or a power cut ended goes on. Before the new disk was
    part of the system nothing goes on by itself (it may have been half erased): the page says so."""
    note = state()
    job = note.get("job")
    if not job or job["kind"] == "move" or _running(run):
        return False
    if job.get("failed"):
        return False
    if job["kind"] == "add" and job["step"] in ALONE_UNTIL:
        _unit("cut", run)
        return False
    _unit("go", run)
    return True


def at_start(run: Run = run_tool) -> None:
    """The root service starts: unfinished work goes on, and both disks start the same system."""
    with start.alone(wait=60):
        if not resume(run):
            keep(run)


def _balance(how: list[str], run: Run) -> None:
    """Everything btrfs holds is written anew in the wanted way. A cut goes on by itself at the next
    start (btrfs keeps it), so one that runs already is waited for first."""
    while True:
        said = run(["btrfs", "balance", "status", "/"], timeout=60)[1]
        if "running" not in said:
            break
        time.sleep(5)
    if "paused" in said:
        run(["btrfs", "balance", "cancel", "/"], timeout=600)
    must(run, ["btrfs", "balance", "start", "-f", *how, "/"], "copy", "Copying to the other disk stopped.", LONG)


def _make_room(run: Run) -> None:
    """Room on the first disk for btrfs to write its new copies: half empty pieces are put together."""
    if min((m.size - m.given for m in members(run) if m.part), default=0) >= ROOM:
        return
    run(["btrfs", "balance", "start", "-dusage=60", "/"], timeout=LONG)
    if min((m.size - m.given for m in members(run) if m.part), default=0) < ROOM:
        raise stop("room", "There is not enough room on the system disk. Clean it up first.")


def _drop_failed(run: Run, keep_part: str = "") -> None:
    """A disk that is gone leaves the file system. One that gives errors does so only while another one
    works that was there before: the new one (`keep_part`) holds nothing yet, and a disk that counts an
    old error may be the only one with the system on it."""
    who = members(run)
    old = [m for m in who if m.part and m.part != keep_part]
    for m in sorted(who, key=lambda m: bool(m.part)):  # those that are gone first
        if m.part and (not m.errors or m.part == keep_part or not any(o.works for o in old if o is not m)):
            continue
        if not old:
            continue
        must(run, ["btrfs", "device", "remove", str(m.number), "/"], "copy", "Copying to the other disk stopped.", LONG)


def _new_part(job: dict[str, Any]) -> str:
    path = pick.by_id(job["system"])
    return os.path.basename(os.path.realpath(path)) if os.path.exists(path) else ""


def _swaps(run: Run) -> set[str]:
    """The swap partitions on the disks the system is on, by file system id."""
    found = set()
    for m in members(run):
        if m.disk:
            code, said = run(["lsblk", "-rno", "FSTYPE,UUID", f"/dev/{m.disk}"], timeout=30)
            if code != 0:
                raise stop("read", "The system disk could not be read.")
            for line in said.splitlines():
                row = line.split()
                if row and row[0] == "swap":
                    if len(row) != 2 or not re.fullmatch(r"[a-zA-Z0-9-]+", row[1]) or row[1] in found:
                        raise stop("read", "The system disk could not be read.")
                    found.add(row[1])
    return found


def _readable(run: Run) -> None:
    """The one disk with the system on it once had an error: everything on it is read before another disk
    is erased for it. btrfs stops copying at a block that can't be read, and Kiboto would then be on both
    disks in part. Nothing is written."""
    here = [m for m in members(run) if m.part]
    if len(here) != 1 or not here[0].errors:
        return
    code, said = run(["btrfs", "scrub", "start", "-B", "-r", f"/dev/{here[0].part}"], timeout=LONG)
    if code == 3 or (code == 0 and _lost_blocks(run, f"/dev/{here[0].part}")):  # 3: some can't be read
        raise stop("unreadable", "Something on the system disk can't be read any more.")
    if code != 0:
        logger.warning("[System disk] reading it all: %s", said.strip()[-300:])
        raise stop("read", "The system disk could not be read.")


def _verify_add_target(job: dict[str, Any], run: Run) -> None:
    who = members(run)
    part = _new_part(job)
    expected = sorted([job["start"], job["system"]])
    stays = [m for m in who if m.works and m.part != part]
    _peer(job, stays, run)
    matches = [d for d in _offered(who, run) if d.id == job["id"]]
    if (
        not part
        or len(matches) != 1
        or matches[0].size != job["size"]
        or matches[0].dev == stays[0].disk
        or _partitions(matches[0]) != expected
        or any(_disk_of(os.path.basename(os.path.realpath(pick.by_id(p)))) != matches[0].dev for p in expected)
    ):
        raise pick.refuse("changed")


def _add_step(step: str, job: dict[str, Any], run: Run) -> None:
    if step == "read":
        _readable(run)
    elif step == "helper":
        start.put_in_place(_swaps(run), native_update.PREFIX, DATA_DIR, run)
    elif step == "erase":
        esp = _start_size(run)
        with pick.taken(job["id"], job["seen"], lambda: fresh_targets(_offered(members(run), run)), run) as held:
            _peer(job, [m for m in members(run) if m.works], run)
            pick.erase(held, pick.Layout(job["start"], job["system"]), esp, run=run)
        start.forget_grub(job["id"])
    elif step == "copy":
        _verify_add_target(job, run)
        if os.path.isdir(start.EFI):
            start.copy_start_part(job["start"], run)
    elif step == "join":
        _verify_add_target(job, run)
        part = _new_part(job)
        if not part:
            raise stop("gone", "The new disk is not there any more.")
        if part not in [m.part for m in members(run)]:
            _make_room(run)
            cmd = ["btrfs", "device", "add", "-f", pick.by_id(job["system"]), "/"]
            must(run, cmd, "copy", "The new disk could not be added.", 600)
        start._gone(start.ALONE)  # from here on the label is the one both have, whatever happens next
    elif step == "drop":
        _drop_failed(run, keep_part=_new_part(job))
    elif step == "fill":
        _balance(ALL_TWICE, run)
        if not _all_twice(run):
            raise stop("copy", "Copying to the other disk stopped.")
    elif step == "start":
        keep(run, strict=True)
    elif step == "check":
        _read_all(run)


def _leave_step(step: str, run: Run) -> None:
    job = state().get("job") or {}
    who = members(run)
    if not job.get("peer") or job["peer"] != _survivor(who, run):
        raise stop("gone", "The disk is not there any more.")
    missing = [m.number for m in who if m.absent and not m.part]
    if len(who) > 1 and (len(who) != 2 or missing != [job.get("missing")]):
        raise stop("gone", "The disk is not there any more.")
    if step == "once":
        if len(who) != 2:
            raise stop("gone", "The disk is not there any more.")
        _balance(ALL_ONCE, run)
    elif step == "drop":
        if missing:
            # Forget only the absent device number. This path never opens a disk to clear it.
            save(alone=True)
            must(
                run,
                ["btrfs", "device", "remove", str(missing[0]), "/"],
                "copy",
                "The disk could not be taken away.",
                LONG,
            )
        if len(members(run)) != 1:
            raise stop("copy", "The disk could not be taken away.")
    elif step == "alone":
        if len(who) != 1:
            raise stop("gone", "The disk is not there any more.")
        start.take_out(keep_helper=bool(state().get("alone")), run=run)


def _partitions(disk: pick.Disk) -> list[str]:
    """Match the partition table again even if btrfs device remove cleared its own signature."""
    ids = [str(n.get("partuuid") or "").lower() for n in disk.parts[1:]]
    if not ids or any(not name for name in ids) or len(ids) != len(set(ids)):
        raise stop("gone", "The disk is not there any more.")
    return sorted(ids)


def _peer(job: dict[str, Any], stays: list[Member], run: Run) -> None:
    """Repeat the health and identity checks on resume and just before erasing the disk."""
    if (
        len(stays) != 1
        or not stays[0].works
        or not stays[0].disk
        or not job.get("peer")
        or job["peer"] == job.get("system")
        or _partuuid(stays[0].part, run) != job["peer"]
    ):
        raise stop("not_both", "One of the two disks has failed. Replace it first.")


def _remove_step(step: str, job: dict[str, Any], run: Run) -> None:
    who = members(run)
    goes = next((m for m in who if m.part and m.part == _new_part(job)), None)
    stays = [m for m in who if m is not goes]
    _peer(job, stays, run)
    if step == "over":  # the start partition in use is the one that stays
        if goes is not None:
            start.same([m.disk for m in stays], run)
    elif step == "apart":
        if goes is not None:
            _take_back(goes, who, run)
        if len(members(run)) != 1:
            raise stop("copy", "The disk could not be taken away.")
    elif step == "empty":
        _empty(job, run)
    elif step == "alone":
        start.take_out(run=run)


def _empty(job: dict[str, Any], run: Run) -> None:
    """The disk that left the system is emptied, so the machine never starts from it by accident. It is
    the one written down: its serial number, and on it the partition that was part of the system."""
    who = members(run)
    _peer(job, who, run)
    here = [d for d in _offered(who, run) if d.id == job["id"]]
    ids = {str(n.get("partuuid") or "").lower() for d in here for n in d.parts}
    if (
        len(here) != 1
        or here[0].dev == who[0].disk
        or here[0].size != job["size"]
        or (len(here[0].parts) > 1 and (job["system"] not in ids or _partitions(here[0]) != job.get("partitions")))
    ):
        raise stop("gone", "The disk is not there any more.")
    start.forget_entries(job["start"], run)
    start.forget_grub(job["id"])
    if len(here[0].parts) > 1:  # not emptied yet
        with pick.taken(job["id"], here[0].seen, lambda: _offered(members(run), run), run) as held:
            _peer(job, members(run), run)
            pick.empty(held, run)


def _lost_blocks(run: Run, where: str) -> int:
    said = must(run, ["btrfs", "scrub", "status", "--raw", where], "check", "The disks could not be compared.", 60)
    if not re.search(r"(?m)^Status:\s*finished\s*$", said):
        raise stop("check", "The disks could not be compared.")
    bad = re.search(r"uncorrectable_errors[=:]\s*(\d+)|Uncorrectable:\s*(\d+)", said)
    if bad:
        return int(bad.group(1) or bad.group(2))
    if "no errors found" not in said:
        raise stop("check", "The disks could not be compared.")
    return 0


def _read_all(run: Run) -> None:
    """Every block of both disks read and compared with its check sum (btrfs repairs from the other)."""
    must(run, ["btrfs", "scrub", "start", "-B", "/"], "check", "The disks could not be compared.", LONG)
    if _lost_blocks(run, "/"):
        raise stop("check", "The disks could not be compared.")
    save(checked=int(time.time()))


def _remember(run: Run) -> None:
    """Which disk is which, so one that is gone later still has a name."""
    every = {d.dev: d for d in _offered(members(run), run)}
    noted = {}
    for m in members(run):
        d = every.get(m.disk)
        if d:
            noted[str(m.number)] = {"id": d.id, "model": d.model, "size": d.size}
    save(disks=noted)


def _give_up(job: dict[str, Any], why: str, run: Run) -> None:
    """The work ended without its end. Before the new disk was part of the system: what was prepared goes
    again (unless a pair needs it). After: the new disk leaves the system when it can."""
    logger.warning("[System disk] not finished at %s: %s", job.get("step"), why)
    save(job={**job, "failed": why})
    if job["kind"] == "remove":
        _whole_again(job, run)
    if job["kind"] != "add":
        return
    try:
        part = _new_part(job)
        who = members(run)
        new = next((m for m in who if part and m.part == part), None)
        if new is not None:
            _take_back(new, who, run)
        if len(members(run)) < 2:
            start.take_out(keep_helper=bool(state().get("alone")), run=run)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        logger.warning("[System disk] what was begun stays as it is: %s", e)


def _whole_again(job: dict[str, Any], run: Run) -> None:
    """A disk that was to go and is still in was made smaller for that: it gets its whole room back."""
    part = _new_part(job)
    for m in members(run):
        if part and m.part == part:
            run(["btrfs", "filesystem", "resize", f"{m.number}:max", "/"], timeout=600)


def _room_alone(other: Member, run: Run) -> None:
    """The disk that stays has room for everything on its own, and for the piece btrfs moves at a time."""
    if other.size < kept_twice(run)[1] * 1.1 + ROOM or other.size - other.given < ROOM / 2:
        raise stop("room", "There is not enough room on the system disk. Clean it up first.")


def _take_back(new: Member, who: list[Member], run: Run) -> None:
    """This disk leaves the system. It may be one that fails, so nothing new may be put on it while
    everything goes back to one copy: it is made as small as what is on it, and btrfs always takes the
    disk with more room. When that can't be promised, all stays as it is."""
    said = "The disk could not be taken out of the system."
    others = [m for m in who if m.part and m.number != new.number]
    if len(who) < 3:
        if len(others) != 1 or not others[0].works:
            raise stop("copy", said)
        _room_alone(others[0], run)
        must(run, ["btrfs", "filesystem", "resize", f"{new.number}:{new.given}", "/"], "copy", said, LONG)
        _balance(ALL_ONCE, run)
    must(run, ["btrfs", "device", "remove", str(new.number), "/"], "copy", said, LONG)


def _going_down(run: Run) -> bool:
    """The machine is shutting down: a step that ended now was ended by that, and goes on later."""
    time.sleep(2)
    return run(["systemctl", "is-system-running"], timeout=30)[1].strip() == "stopping"


def go(run: Run = run_tool) -> bool:
    """The unit: the steps from the one written down on. True when all is done."""
    job = state().get("job")
    if not job or job.get("failed"):
        return False
    steps = STEPS[job["kind"]]
    try:
        with native_update._update_lock(native_update.PREFIX):
            for step in steps[steps.index(job["step"]) :]:
                job = save(job={**job, "step": step})["job"]
                logger.info("[System disk] %s: %s", job["kind"], step)
                _tell_screen()
                if job["kind"] == "add":
                    _add_step(step, job, run)
                elif job["kind"] == "remove":
                    _remove_step(step, job, run)
                else:
                    _leave_step(step, run)
            if job["kind"] == "add":
                _remember(run)
                save(job=None, alone=None, since=state().get("since") or int(time.time()))
            else:
                save(job=None, disks=None, since=None)
    except native_update.UpdateFailed:
        _give_up(job, "kiboto", run)
        return False
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        if _going_down(run):
            return False
        key = str((getattr(e, "text", None) or {}).get("msg_key") or "")
        _give_up(job, key.removeprefix("srv.sysdisk_") or "failed", run)
        return False
    finally:
        _tell_screen()
    return True


def _tell_screen() -> None:
    from backend.services import console_screen

    try:
        console_screen.refresh_here()
    except (OSError, ValueError, RuntimeError) as e:
        logger.info("[System disk] the machine's own screen was not told: %s", e)


def keep(run: Run = run_tool, strict: bool = False) -> dict[str, Any]:
    """Both disks start the same system: at every start, after new packages, after Kiboto's own changes to
    the start files. Nothing on a machine with one disk. `strict`: a failure is the caller's to handle."""
    if not os.path.isdir(start.EFI) or not state().get("helper"):
        return {}
    try:
        done = start.same([m.disk for m in members(run) if m.disk and m.works], run)
        if done["switched"]:  # "start once" is kept on the start partition: the menu names it by its id
            boot_environments.write_menu()
        return done
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        if strict:
            raise
        logger.warning("[System disk] the two disks' start files: %s", e)
        return {}


def main(what: str) -> int:
    if not os.path.isdir(start.EFI):
        return 1
    if what == "go":
        return 0 if go() else 1
    if what == "cut":
        job = state().get("job")
        if job:
            _give_up(job, "cut", run_tool)
        return 0
    if what == "check":
        try:
            _read_all(run_tool)
        except (OSError, ValueError) as e:
            logger.warning("[System disk] %s", e)
            save(checked=int(time.time()))  # the page has the errors; not again before next month
            return 1
        return 0
    if what == "same":  # apt's hook, after a package changed the kernel or the boot program
        with start.alone(wait=60):
            keep()
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
