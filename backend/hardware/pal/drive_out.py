"""Taking one drive of a pool out of use before it is pulled, and putting it back while it is still
in (the replacement guide's "Find the bay and get it ready to pull"), where Kiboto runs the pools.

- ZFS: `zpool offline` / `zpool online`. The pool keeps running on its other drives.
- mdadm: `--fail` and `--remove`; back with `--re-add` (quick where the array keeps a write-intent
  bitmap), else `--add`, which fills the drive again from the others. Only a drive that carries
  this array's own id (MD_UUID) is put back, and only into a slot that is empty.
- btrfs cannot set one drive aside while the pool runs: refused, the guide then says to shut down
  before the pull.

Refused, with a plain reason, when the pool would have no copy left: a pool on one drive or one
that spreads files without a copy, a mirror or RAID that is already missing a drive or has one
failing, while a rebuild runs, for the system's own drive, a read-only pool, a drive that is not
one of the pool's. Nothing is ever erased: the drive taken out keeps what it holds.

Everything is read again from the pool's own tool (drive_replace.plan) each time, here and in the
host door: the page's word is never trusted. The drive is named by its serial number and, from the
page, by its kernel name too: the pool's member with that serial must sit on that very drive. A
serial two drives share (a dual dock that reports its bridge's) is refused: the wrong drive of a
mirror would go (A11-SEC-3)."""

from __future__ import annotations

import os
import re
import time
from typing import Any

from backend.hardware.pal import drive_replace

Run = drive_replace.Run
SERIAL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,63}$")
KERNEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")  # sdc, nvme0n1, vdb
OUT_STATES = {"OFFLINE"}  # a ZFS drive taken out of use; an mdadm one leaves its slot empty
IN_USE = {"ONLINE", "REBUILDING"}  # put back: in use, or being filled again from the others
# after putting a drive back, its pool is read this many times, this far apart: a drive that is listed but does
# not answer (pulled, its cable loose) is opened fine and faults a moment later (ZFS: "too many errors")
SETTLE_READS = 3
SETTLE_PAUSE_S = 1.0
_sleep = time.sleep  # the tests make the pause instant


class OutError(ValueError):
    """Why a drive is not taken out or put back; `key` names the sentence for the screen."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key
        self.reason = message


REASONS = {
    "btrfs": "A btrfs pool cannot set one drive aside while it runs. Shut the NAS down before you pull it.",
    "no_copy": "This pool keeps no second copy of its files, so this drive cannot be taken out of use.",
    "degraded": "Another drive of this pool is already missing or failing: taking this one out too would lose files.",
    "busy": "The pool is rebuilding a drive now. Wait until it has finished.",
    "system": "This is the system's own drive: it stays in use.",
    "read_only": "This pool is read-only now. Allow changes to it first.",
    "no_member": "This drive is not one of this pool's drives.",
    "no_status": "The pool's state could not be read.",
    "not_there": "That drive does not answer. Check that it is in its bay and plugged in, then try again.",
    "not_out": "That drive is not out of use.",
    "ambiguous": "Another drive here reports the same serial number (two drives in one dock often do), so "
    "Kiboto cannot tell them apart. Shut the NAS down before you pull it.",
    "failed": "The pool's tool refused.",
}


def _refuse(key: str, said: str = "") -> OutError:
    return OutError(key, said or REASONS[key])


def why_not(p: dict[str, Any], serial: str, system: bool = False) -> str:
    """The refusal's key for taking the drive with this serial out of a pool whose replace plan is
    `p` (drive_replace.plan), or "" when it may go. "out" when it is out of use already."""
    fs = p.get("fs")
    if fs == "btrfs":
        return "btrfs"
    if fs not in ("zfs", "md") or p.get("why") in ("one_drive", "no_copy"):
        return "no_copy"
    if p.get("why") == "no_status":
        return "no_status"
    members = p.get("members") or []
    named = [m for m in members if serial and m.get("serial") == serial]
    if not named:
        return "no_member"
    if len(named) > 1:
        return "ambiguous"
    member = named[0]
    if member.get("state") in OUT_STATES:
        return "out"
    if system:
        return "system"
    if not p.get("can") or len(members) < 2:
        return "no_copy"
    if (p.get("progress") or {}).get("running"):
        return "busy"
    if any(m.get("state") != "ONLINE" for m in members):
        return "degraded"
    return ""


def _serial(serial: str) -> str:
    if not isinstance(serial, str) or not SERIAL.match(serial):
        raise _refuse("no_member")
    return serial


def _tool(cmd: list[str], run: Run) -> None:
    code, out, err = run(cmd)
    if code != 0:
        lines = (err or out or "").strip().splitlines()
        raise _refuse("failed", lines[-1][:300] if lines else "")


def _on_the_drive(serial: str, dev: str, path: str, run: Run) -> None:
    """Refuses a serial that more than one drive carries now, and, with `dev` (the drive the page
    chose, by its kernel name), a pool member that does not sit on that drive."""
    drives = drive_replace.drives_named(serial, run)
    if len(drives) > 1:
        raise _refuse("ambiguous")
    if dev and not any(d["name"] == dev and os.path.realpath(path) in d["paths"] for d in drives):
        raise _refuse("no_member")


def _kernel_name(dev: str) -> str:
    if dev and not KERNEL_NAME.match(dev):
        raise _refuse("no_member")
    return dev


def take_out(pool: Any, serial: str, run: Run, system_devices: set[str] | None = None, dev: str = "") -> dict[str, Any]:
    """Takes the drive with this serial out of use; the pool runs on from its other drives.
    `system_devices`: the real paths the system runs from (pool_live.system_devices); `dev`: the
    drive's kernel name, which the member must sit on ("" from an older caller: the serial alone)."""
    serial, dev = _serial(serial), _kernel_name(dev)
    if getattr(pool, "read_only", False):
        raise _refuse("read_only")
    p = drive_replace.plan(pool, run, tidy=False)
    member = next((m for m in p.get("members") or [] if m.get("serial") == serial), None)
    path = str((member or {}).get("id") or "")
    system = path.startswith("/") and os.path.realpath(path) in (system_devices or set())
    why = why_not(p, serial, system)
    if why == "out":
        return {"done": True, "out": True, "already": True, "pool": pool.id}
    if why or member is None:
        raise _refuse(why or "no_member")
    _on_the_drive(serial, dev, path, run)
    if p["fs"] == "zfs":
        _tool(["zpool", "offline", drive_replace.zfs_name(pool), member["id"]], run)
    else:
        md = drive_replace.md_device(pool)
        _tool(["mdadm", "--manage", md, "--fail", member["id"]], run)
        _tool(["mdadm", "--manage", md, "--remove", member["id"]], run)
    return {"done": True, "out": True, "pool": pool.id, "member": member["id"]}


def _answers(path: str, run: Run) -> bool:
    """Whether the drive at `path` reads: its first 4 KiB, past the page cache. A drive that was pulled or
    whose cable came loose can still be listed (its /dev and by-id names) without answering."""
    code, _, _ = run(["dd", f"if={path}", "of=/dev/null", "bs=4096", "count=1", "iflag=direct"])
    return code == 0


def _settled(pool: Any, serial: str, run: Run) -> bool:
    """After a drive was put back: whether the pool keeps it in use on every read for a few seconds."""
    for i in range(SETTLE_READS):
        if i:
            _sleep(SETTLE_PAUSE_S)
        p = drive_replace.plan(pool, run, tidy=False)
        member = next((m for m in p.get("members") or [] if m.get("serial") == serial), None)
        state = (member or {}).get("state")
        # just after `mdadm --add` the drive is a spare for a moment before md starts filling it
        filling = state == "SPARE" and (p.get("progress") or {}).get("running")
        if member is None or not (state in IN_USE or filling):
            return False
    return True


def _export(out: str, key: str) -> str:
    m = re.search(rf"^{key}=(\S+)$", out or "", re.M)
    return m.group(1) if m else ""


def _md_paths(serial: str, run: Run) -> list[str]:
    """The drive's own paths (the drive and its partitions) by its serial, as lsblk says now."""
    return sorted(path for path, d in drive_replace.drive_info(run).items() if d.get("serial") == serial)


def _md_back(pool: Any, p: dict[str, Any], serial: str, run: Run, dev: str = "") -> dict[str, Any]:
    md = drive_replace.md_device(pool)
    members = p.get("members") or []
    mine = next((m for m in members if m.get("serial") == serial), None)
    if mine is not None:  # still one of the array's drives
        return {"done": True, "out": False, "already": True, "pool": pool.id}
    if not any(m.get("state") == "MISSING" for m in members):
        raise _refuse("not_out")
    code, out, _ = run(["mdadm", "--detail", "--export", md])
    uuid = _export(out, "MD_UUID") if code == 0 else ""
    if not uuid:
        raise _refuse("no_status")
    drives = drive_replace.drives_named(serial, run)
    if len(drives) > 1:
        raise _refuse("ambiguous")
    on_dev = set().union(*(d["paths"] for d in drives if d["name"] == dev)) if dev else None
    path = ""
    for candidate in _md_paths(serial, run):
        if on_dev is not None and os.path.realpath(candidate) not in on_dev:
            continue
        code, said, _ = run(["mdadm", "--examine", "--export", candidate])
        if code == 0 and _export(said, "MD_UUID") == uuid:
            path = candidate
            break
    if not path:
        raise _refuse("not_there")
    if not _answers(path, run):
        raise _refuse("not_there")
    run(["mdadm", "--manage", md, "--remove", path])  # failed but left in the array: out first (else a no-op)
    code, _, _ = run(["mdadm", "--manage", md, "--re-add", path])
    if code != 0:  # no write-intent bitmap: filled again from the others
        _tool(["mdadm", "--manage", md, "--add", path], run)
    if not _settled(pool, serial, run):  # it does not stay in: out of use again, as it was
        run(["mdadm", "--manage", md, "--fail", path])
        run(["mdadm", "--manage", md, "--remove", path])
        raise _refuse("not_there")
    return {"done": True, "out": False, "pool": pool.id, "member": path}


def put_back(pool: Any, serial: str, run: Run, dev: str = "") -> dict[str, Any]:
    """Puts the drive with this serial back in use, while it is still in the machine; `dev` as for
    take_out."""
    serial, dev = _serial(serial), _kernel_name(dev)
    p = drive_replace.plan(pool, run, tidy=False)
    if p.get("why") == "no_status":
        raise _refuse("no_status")
    if p.get("fs") == "md":
        return _md_back(pool, p, serial, run, dev)
    if p.get("fs") != "zfs":
        raise _refuse("not_out")
    named = [m for m in p.get("members") or [] if m.get("serial") == serial]
    if len(named) > 1:
        raise _refuse("ambiguous")
    member = named[0] if named else None
    if member is None:
        raise _refuse("not_there")
    if member.get("state") == "ONLINE":
        return {"done": True, "out": False, "already": True, "pool": pool.id}
    if member.get("state") not in OUT_STATES:
        raise _refuse("not_out")
    _on_the_drive(serial, dev, str(member["id"]), run)
    name = drive_replace.zfs_name(pool)
    if not _answers(member["id"], run):
        raise _refuse("not_there")
    _tool(["zpool", "online", name, member["id"]], run)
    # `zpool online` says yes to a drive that is listed but does not answer, and ZFS faults it a moment later
    if not _settled(pool, serial, run):
        run(["zpool", "offline", name, member["id"]])  # out of use again, as it was
        raise _refuse("not_there")
    return {"done": True, "out": False, "pool": pool.id, "member": member["id"]}
