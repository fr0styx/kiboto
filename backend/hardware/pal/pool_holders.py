"""The programs holding a pool that is ejected, and how a confirmed force eject stops them
(FORCE-EJECT: the owner chose (a), 7 Dec 2026).

`zpool export -f` and `umount -f` cannot unmount a file system a program has files open on, so
"force" used to fail the way the plain eject did. Now force means: the administrator saw the list
of programs (name and number) and agreed; then

- Kiboto's own services (its kiboto-* units, Samba's session for a client) are stopped cleanly:
  systemctl stop, or smbcontrol <pid> shutdown for one client's smbd; the services are started
  again after the eject, except a virtual machine's (its disks were on the pool);
- an app's container is stopped (docker stop, which waits 10 s itself);
- any other program is sent TERM, and KILL once 10 s have gone by while it still holds the pool;
- never the system itself (pid 1), a kernel thread, or Kiboto's own web or door process: one of
  those holding the pool refuses the force, with words.

Only programs on the list the administrator agreed to are stopped, each checked to be the same
process still (its start time), so a program that started using the pool after the question is
named first, never stopped unasked. Read from /proc (pool_erase.PROC), as pool_erase does.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import time
from collections.abc import Callable
from typing import Any

from backend.hardware.pal import pool_erase

Run = Callable[[list[str]], tuple[int, str, str]]

WAIT_SECS = 10.0  # TERM, then KILL after this
AFTER_KILL_SECS = 5.0
POLL_SECS = 0.25
SELF_UNITS = ("kiboto.service", "kiboto-door.service")  # Kiboto's own web and door processes
KIBOTO_UNIT = re.compile(r"kiboto-[A-Za-z0-9@._-]+\.service")
VM_UNIT = re.compile(r"kiboto-vm-")
SAMBA_UNIT = "smbd.service"
DOCKER = re.compile(r"(?:docker-|/docker/)([0-9a-f]{64})")
_sleep: Callable[[float], None] = time.sleep  # tests run without waiting
_clock: Callable[[], float] = time.monotonic
_kill: Callable[[int, int], None] = os.kill


def _read(pid: int, name: str, proc: str) -> str:
    try:
        with open(os.path.join(proc, str(pid), name), encoding="utf-8", errors="replace") as f:
            return f.read(8192)
    except OSError:  # it ended, or it is not ours to read
        return ""


def _stat(pid: int, proc: str) -> tuple[int, str]:
    """(parent's pid, start time) from /proc/<pid>/stat; (0, "") when it can't be read."""
    raw = _read(pid, "stat", proc)
    fields = raw[raw.rfind(")") + 2 :].split() if ")" in raw else []
    if len(fields) < 20:
        return 0, ""
    return int(fields[1]) if fields[1].isdigit() else 0, fields[19]


def _unit(pid: int, proc: str) -> str:
    """The systemd service the program runs in, or "docker:<id>" for an app's container, from
    /proc/<pid>/cgroup; "" when it is neither."""
    groups = _read(pid, "cgroup", proc)
    found = DOCKER.search(groups)
    if found:
        return f"docker:{found.group(1)}"
    units = re.findall(r"/([^/\s]+\.service)", groups)
    return units[-1] if units else ""


def _name(pid: int, proc: str) -> str:
    name = "".join(c for c in _read(pid, "comm", proc)[:64].strip() if c.isprintable())
    return name or f"PID {pid}"


def classify(pid: int, proc: str = "") -> dict[str, Any]:
    """One program holding the pool: {"pid", "name", "kind", ...}. kind is "protected" (with
    "why": system, kernel or kiboto), "service" (with "unit"; "how": unit or smb), "app" (with
    "container") or "other"."""
    proc = proc or pool_erase.PROC
    ppid, start = _stat(pid, proc)
    unit = _unit(pid, proc)
    who: dict[str, Any] = {"pid": pid, "name": _name(pid, proc), "start": start}
    if pid == 1:
        return {**who, "kind": "protected", "why": "system"}
    if pid == 2 or ppid == 2:
        return {**who, "kind": "protected", "why": "kernel"}
    if unit in SELF_UNITS:
        return {**who, "kind": "protected", "why": "kiboto"}
    if unit.startswith("docker:"):
        return {**who, "kind": "app", "container": unit.split(":", 1)[1]}
    if unit == SAMBA_UNIT and who["name"] == "smbd":
        return {**who, "kind": "service", "unit": unit, "how": "smb"}
    if KIBOTO_UNIT.fullmatch(unit):
        return {**who, "kind": "service", "unit": unit, "how": "unit"}
    return {**who, "kind": "other"}


def on(mp: str, proc: str = "") -> list[dict[str, Any]]:
    """Every program holding files on the pool mounted at `mp`, classified."""
    return [classify(pid, proc) for pid in pool_erase.programs_on(mp, proc)]


def shown(holders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the page is told of each: its name, number, kind and why it can't be stopped."""
    keys = ("pid", "name", "kind", "why")
    return [{k: h[k] for k in keys if k in h} for h in holders]


def _same(h: dict[str, Any], proc: str) -> bool:
    """The number still belongs to the program that was listed (not a new one given that number)."""
    return bool(h.get("start")) and _stat(int(h["pid"]), proc)[1] == h["start"]


def _signal(h: dict[str, Any], sig: int, proc: str) -> None:
    if _same(h, proc):
        with contextlib.suppress(ProcessLookupError, PermissionError):  # it ended just now, or it is not ours
            _kill(int(h["pid"]), sig)


def _wait(mp: str, holders: list[dict[str, Any]], secs: float, proc: str) -> list[dict[str, Any]]:
    """Those of the listed programs (as listed: their start time) still holding the pool, once
    they all let go or `secs` have gone by."""
    end = _clock() + secs
    while True:
        now = {h["pid"] for h in on(mp, proc)}
        left = [h for h in holders if h["pid"] in now]
        if not left or _clock() >= end:
            return left
        _sleep(POLL_SECS)


def stop(
    holders: list[dict[str, Any]], confirmed: set[int], mp: str, run: Run, proc: str = ""
) -> tuple[list[dict[str, Any]], list[str]]:
    """Stops the programs holding the pool, after the administrator agreed to this list. Returns
    (what still holds the pool, the services to start again after the eject). Nothing is stopped
    when one of them may never be stopped or was not on the list agreed to: then all of them are
    returned, for the page to say."""
    proc = proc or pool_erase.PROC
    if any(h["kind"] == "protected" or h["pid"] not in confirmed for h in holders):
        return holders, []
    units = sorted({h["unit"] for h in holders if h.get("how") == "unit"})
    stopped = [u for u in units if run(["systemctl", "stop", u])[0] == 0]
    rough = [h for h in holders if h.get("how") == "unit" and h["unit"] not in stopped]
    for h in holders:
        if h.get("how") == "smb" and _same(h, proc) and run(["smbcontrol", str(h["pid"]), "shutdown"])[0] != 0:
            rough.append(h)
    for cid in sorted({h["container"] for h in holders if h["kind"] == "app"}):
        if run(["docker", "stop", "-t", "10", cid])[0] != 0:
            rough += [h for h in holders if h.get("container") == cid]
    rough += [h for h in holders if h["kind"] == "other"]
    for h in rough:
        _signal(h, signal.SIGTERM, proc)
    left = _wait(mp, holders, WAIT_SECS, proc)
    for h in left:
        _signal(h, signal.SIGKILL, proc)
    if left:
        left = _wait(mp, holders, AFTER_KILL_SECS, proc)
    return left, [u for u in stopped if not VM_UNIT.match(u)]


def start_again(units: list[str], run: Run) -> None:
    """The services stopped for the eject are started again (they serve the other pools too)."""
    for unit in units:
        run(["systemctl", "start", unit])
