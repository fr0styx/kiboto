"""How busy a running machine is: CPU, memory and time up, read from its QEMU process.

/proc/<pid>/stat and /proc/<pid>/status are read, which costs nothing like a monitor command and
works for a machine in its own unit too (A15). CPU is the share of the machine's own vCPUs (100 =
all of them busy) over the time since the last reading; a reading is kept for STATS_TTL seconds,
so a list refreshed by several pages at once reads each process once.

The last HISTORY_POINTS readings (one per HISTORY_EVERY seconds at most) are kept in memory per
machine, so a machine's page draws its graphs at once instead of starting empty (only while Kiboto
runs; nothing is written).

Disk and network (the machine page's Disk and Network graphs): the bytes the process read and wrote
(/proc/<pid>/io) and, for a machine on the home network, what passed its tap device
(/sys/class/net/<tap>/statistics; the private network has no device of its own, so it is not
measured). Longer ranges for the page's 1 h / 24 h / 7 days switch are kept as averages per step
(RANGES) and written to Kiboto's data folder on the system disk (USAGE_FILE) at most every
SAVE_EVERY seconds, never to a pool. The stats collector samples running machines every
SAMPLE_EVERY seconds (sample_running), so the ranges fill in while no page is open.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json
from backend.services import vm_store

PROC_ROOT = "/proc"
SYS_NET = "/sys/class/net"
STATS_TTL = 3.0
_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
_LOCK = threading.Lock()
_LAST: dict[str, dict[str, Any]] = {}  # vm_id -> {"at", "ticks", "stats"}
HISTORY_POINTS = 60
HISTORY_EVERY = 10.0
_HISTORY: dict[str, dict[str, Any]] = {}  # vm_id -> {"at", "cpu": [...], "ram": [...]}
# range -> (seconds per point, points kept): an hour by the minute, a day by 20 minutes, a week by 2 hours
RANGES: dict[str, tuple[int, int]] = {"1h": (60, 60), "24h": (1200, 72), "7d": (7200, 84)}
USAGE_FILE = os.path.join(DATA_DIR, "vm_usage.json")
SAVE_EVERY = 600.0
SAMPLE_EVERY = 10.0
FIELDS = ("cpu", "ram", "disk", "rx", "tx")
# vm_id -> range -> [[bucket start, cpu, ram, disk, rx, tx, samples], ...] (None: not measured)
_USAGE: dict[str, dict[str, list[list[Any]]]] = {}
_USAGE_STATE: dict[str, float] = {"loaded": 0.0, "saved_at": 0.0, "sampled_at": float("-inf")}


def machine_pid(vm_id: str) -> int:
    entry = vm_store._RUNNING_QEMU_PROCS.get(vm_id) or {}
    pid = entry.get("pid")
    if pid:
        return int(pid)
    try:
        with open(vm_store.vm_file(vm_id, "qemu.pid"), encoding="ascii") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def _ticks(pid: int) -> int | None:
    try:
        with open(os.path.join(PROC_ROOT, str(pid), "stat"), encoding="ascii", errors="replace") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        return int(fields[11]) + int(fields[12])  # utime + stime
    except (OSError, IndexError, ValueError):
        return None


def rss_bytes(pid: int) -> int:
    try:
        with open(os.path.join(PROC_ROOT, str(pid), "status"), encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, IndexError, ValueError):
        return 0
    return 0


def io_bytes(pid: int) -> int | None:
    """Bytes the machine's process read from and wrote to storage (its disks), or None."""
    try:
        with open(os.path.join(PROC_ROOT, str(pid), "io"), encoding="ascii", errors="replace") as f:
            got = dict(line.split(":", 1) for line in f if ":" in line)
        return int(got["read_bytes"]) + int(got["write_bytes"])
    except (OSError, KeyError, ValueError):
        return None


def tap_bytes(vm_id: str) -> tuple[int, int] | None:
    """(down, up): bytes sent to and from the machine through its tap device on the home network
    (the host's tx is the machine's download), or None without one (the private network)."""
    tap = "kbt" + hashlib.sha256(vm_id.encode()).hexdigest()[:8]  # vm_qemu.tap_name, without the import
    base = os.path.join(SYS_NET, tap, "statistics")
    try:
        with open(os.path.join(base, "tx_bytes"), encoding="ascii") as f:
            down = int(f.read().strip())
        with open(os.path.join(base, "rx_bytes"), encoding="ascii") as f:
            up = int(f.read().strip())
    except (OSError, ValueError):
        return None
    return down, up


def _rate(now_v: int | None, then_v: int | None, wall: float) -> float | None:
    if now_v is None or then_v is None or now_v < then_v:
        return None
    return round((now_v - then_v) / wall, 1)


def _uptime(vm_id: str) -> int:
    started = (vm_store._RUNNING_QEMU_PROCS.get(vm_id) or {}).get("started_at")
    return max(0, int(time.time() - float(started))) if started else 0


def stats(vm: dict[str, Any]) -> dict[str, Any] | None:
    """{"cpu_pct", "ram_pct", "uptime_s"} for a running machine, None when its process is not known."""
    vm_id = str(vm.get("id") or "")
    pid = machine_pid(vm_id) if vm_id else 0
    if not pid:
        return None
    now = time.monotonic()
    with _LOCK:
        last = _LAST.get(vm_id)
        if last and last.get("pid") == pid and now - last["at"] < STATS_TTL:
            return dict(last["stats"])
    ticks = _ticks(pid)
    io, net = io_bytes(pid), tap_bytes(vm_id)
    cpu = 0.0
    prev: dict[str, Any] = last if last and last.get("pid") == pid else {}  # the same process's last reading
    wall = max(0.001, now - prev["at"]) if prev else 1.0
    measured = ticks is not None and prev.get("ticks") is not None
    if measured:
        vcpus = max(1, int(vm.get("vcpus") or 1))
        cpu = max(0.0, min(100.0, (ticks - prev["ticks"]) / _CLK_TCK / wall / vcpus * 100.0))
    ram_total = float(vm.get("ram_gb") or 0) * 1024**3
    ram = min(100.0, rss_bytes(pid) / ram_total * 100.0) if ram_total > 0 else 0.0
    out: dict[str, Any] = {"cpu_pct": round(cpu, 1), "ram_pct": round(ram, 1), "uptime_s": _uptime(vm_id)}
    before = prev.get("net")
    out["disk_bps"] = _rate(io, prev.get("io"), wall) if prev else None
    out["net_down_bps"] = _rate(net[0], before[0], wall) if net and before else None
    out["net_up_bps"] = _rate(net[1], before[1], wall) if net and before else None
    with _LOCK:
        _LAST[vm_id] = {"at": now, "ticks": ticks, "pid": pid, "stats": out, "io": io, "net": net}
        if measured:  # the first reading of a process has no CPU figure yet
            _remember(vm_id, out, now)
            _note_usage(vm_id, out, time.time())
    return dict(out)


def _remember(vm_id: str, out: dict[str, Any], now: float) -> None:
    kept = _HISTORY.setdefault(vm_id, {"at": float("-inf"), "cpu": [], "ram": []})
    if now - kept["at"] < HISTORY_EVERY:
        return
    kept["at"] = now
    for key, value in (("cpu", out["cpu_pct"]), ("ram", out["ram_pct"])):
        kept[key] = [*kept[key], value][-HISTORY_POINTS:]


def history(vm_id: str) -> dict[str, list[float]]:
    """{"cpu": [...], "ram": [...]}: the readings kept for a machine, oldest first (percent)."""
    with _LOCK:
        kept = _HISTORY.get(vm_id) or {}
        return {"cpu": list(kept.get("cpu") or []), "ram": list(kept.get("ram") or [])}


def forget(vm_id: str) -> None:
    """A machine that stopped starts its live graphs afresh; its ranges keep what they had, with a
    gap while it is off."""
    with _LOCK:
        _LAST.pop(vm_id, None)
        _HISTORY.pop(vm_id, None)


def _load_usage() -> None:
    """The ranges written last time, once per process (under _LOCK)."""
    if _USAGE_STATE["loaded"]:
        return
    _USAGE_STATE["loaded"] = 1.0
    raw = read_json(USAGE_FILE, {})
    if not isinstance(raw, dict):
        return
    for vm_id, ranges in raw.items():
        if not isinstance(ranges, dict):
            continue
        kept = {
            r: [p for p in pts if isinstance(p, list) and len(p) == 7]
            for r, pts in ranges.items()
            if r in RANGES and isinstance(pts, list)
        }
        _USAGE.setdefault(str(vm_id), {}).update(kept)


def _avg(old: Any, n: int, new: Any) -> Any:
    if new is None:
        return old
    if old is None:
        return new
    return round((old * n + new) / (n + 1), 1)


def _note_usage(vm_id: str, out: dict[str, Any], wall_now: float) -> None:
    """Adds one reading to each range: into the step it falls in, as a running average (under _LOCK)."""
    _load_usage()
    values = (out["cpu_pct"], out["ram_pct"], out.get("disk_bps"), out.get("net_down_bps"), out.get("net_up_bps"))
    ranges = _USAGE.setdefault(vm_id, {})
    for name, (step, keep) in RANGES.items():
        pts = ranges.setdefault(name, [])
        start = int(wall_now // step * step)
        if pts and pts[-1][0] == start:
            p, n = pts[-1], int(pts[-1][6])
            pts[-1] = [start, *(_avg(p[i + 1], n, v) for i, v in enumerate(values)), n + 1]
        else:
            pts.append([start, *values, 1])
            del pts[:-keep]


def usage(vm_id: str, name: str, now: float | None = None) -> dict[str, Any]:
    """One range of a machine's readings for the page: {"range", "step_s", "t", "cpu", "ram", "disk",
    "down", "up"}, oldest first; only the points inside the range (a machine off has gaps)."""
    step, keep = RANGES[name]
    since = (time.time() if now is None else now) - step * keep
    with _LOCK:
        _load_usage()
        pts = [list(p) for p in (_USAGE.get(vm_id) or {}).get(name, []) if p[0] >= since]
    cols = list(zip(*pts, strict=True)) if pts else [()] * 7  # every point has 7 fields (_load_usage)
    return {
        "range": name,
        "step_s": step,
        "t": list(cols[0]),
        "cpu": list(cols[1]),
        "ram": list(cols[2]),
        "disk": list(cols[3]),
        "down": list(cols[4]),
        "up": list(cols[5]),
    }


def drop_usage(vm_id: str) -> None:
    """A deleted machine's ranges go with it."""
    with _LOCK:
        _load_usage()
        _USAGE.pop(vm_id, None)


def save_usage(force: bool = False, now: float | None = None) -> bool:
    """Writes the ranges to the data folder at most every SAVE_EVERY seconds. True when written."""
    at = time.time() if now is None else now
    with _LOCK:
        if not force and at - _USAGE_STATE["saved_at"] < SAVE_EVERY:
            return False
        _USAGE_STATE["saved_at"] = at
        if not _USAGE_STATE["loaded"]:
            return False  # nothing read or noted yet: never write an empty file over the kept one
        snapshot = {k: {r: [list(p) for p in pts] for r, pts in v.items()} for k, v in _USAGE.items()}
    try:
        atomic_write_json(USAGE_FILE, snapshot)
    except OSError as e:
        logger.info("[VMs] The machines' usage was not written: %s", e)
        return False
    return True


def sample_running(read_vms=None, now: float | None = None) -> int:
    """Reads every running machine (at most every SAMPLE_EVERY seconds), so the ranges fill in while no
    page is open, and writes them now and then. Only /proc and /sys are read: no pool, no drive.
    Returns how many machines were read."""
    at = time.monotonic() if now is None else now
    running = list(vm_store._RUNNING_QEMU_PROCS)
    if not running or at - _USAGE_STATE["sampled_at"] < SAMPLE_EVERY:
        return 0
    _USAGE_STATE["sampled_at"] = at
    vms = (read_vms or (lambda: read_json(vm_store.VMS_CONFIG_FILE, default=[]) or []))()
    done = 0
    for vm in vms if isinstance(vms, list) else []:
        if isinstance(vm, dict) and str(vm.get("id") or "") in running and stats(vm) is not None:
            done += 1
    save_usage()
    return done
