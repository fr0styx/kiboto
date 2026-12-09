"""How busy a running machine is: CPU, memory and time up, read from its QEMU process.

/proc/<pid>/stat and /proc/<pid>/status are read, which costs nothing like a monitor command and
works for a machine in its own unit too (A15). CPU is the share of the machine's own vCPUs (100 =
all of them busy) over the time since the last reading; a reading is kept for STATS_TTL seconds,
so a list refreshed by several pages at once reads each process once.

The last HISTORY_POINTS readings (one per HISTORY_EVERY seconds at most) are kept in memory per
machine, so a machine's page draws its graphs at once instead of starting empty (only while Kiboto
runs; nothing is written).
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from backend.services import vm_store

PROC_ROOT = "/proc"
STATS_TTL = 3.0
_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
_LOCK = threading.Lock()
_LAST: dict[str, dict[str, Any]] = {}  # vm_id -> {"at", "ticks", "stats"}
HISTORY_POINTS = 60
HISTORY_EVERY = 10.0
_HISTORY: dict[str, dict[str, Any]] = {}  # vm_id -> {"at", "cpu": [...], "ram": [...]}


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
    cpu = 0.0
    if ticks is not None and last and last.get("pid") == pid and last.get("ticks") is not None:
        wall = max(0.001, now - last["at"])
        vcpus = max(1, int(vm.get("vcpus") or 1))
        cpu = max(0.0, min(100.0, (ticks - last["ticks"]) / _CLK_TCK / wall / vcpus * 100.0))
    ram_total = float(vm.get("ram_gb") or 0) * 1024**3
    ram = min(100.0, rss_bytes(pid) / ram_total * 100.0) if ram_total > 0 else 0.0
    out = {"cpu_pct": round(cpu, 1), "ram_pct": round(ram, 1), "uptime_s": _uptime(vm_id)}
    measured = ticks is not None and bool(last) and last.get("pid") == pid and last.get("ticks") is not None
    with _LOCK:
        _LAST[vm_id] = {"at": now, "ticks": ticks, "pid": pid, "stats": out}
        if measured:  # the first reading of a process has no CPU figure yet
            _remember(vm_id, out, now)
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
    with _LOCK:
        _LAST.pop(vm_id, None)
        _HISTORY.pop(vm_id, None)  # a machine that stopped starts its graphs afresh
