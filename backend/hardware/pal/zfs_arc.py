"""ZFS ARC & L2ARC telemetry and memory limit tuning (`zfs_arc_max`).

Reads live OpenZFS cache statistics from `<HOST_PROC>/spl/kstat/zfs/arcstats` so both
Companion installs (read-only) and Kiboto OS can show ARC/L2ARC size and hit rate.
On managed hosts (Kiboto OS, plain Linux), updates `/sys/module/zfs/parameters/zfs_arc_max`
immediately and persists the setting in `/etc/modprobe.d/kiboto-zfs-arc.conf` via the host door.
"""

import contextlib
import os
import re
from typing import Any

from backend import door
from backend.config import HOST_PROC

ARCSTATS_PATH = os.path.join(HOST_PROC, "spl/kstat/zfs/arcstats")
MEMINFO_PATH = os.path.join(HOST_PROC, "meminfo")
PARAM_PATH = "/sys/module/zfs/parameters/zfs_arc_max"
MODPROBE_CONF = "/etc/modprobe.d/kiboto-zfs-arc.conf"

MIB = 1024 * 1024
MIN_ARC_BYTES = 512 * MIB  # safe floor: 512 MiB
MAX_RAM_FRACTION = 0.75  # safe ceiling: 75% of total host RAM

_CONF_RE = re.compile(r"^\s*options\s+zfs\s+zfs_arc_max=(\d+)\s*$", re.MULTILINE)


def _read_total_ram_bytes(meminfo_path: str = MEMINFO_PATH) -> int:
    try:
        with open(meminfo_path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) * 1024
    except OSError:
        return 0
    return 0


def _parse_arcstats(arcstats_path: str = ARCSTATS_PATH) -> dict[str, int] | None:
    try:
        with open(arcstats_path, encoding="utf-8") as f:
            raw = f.read()
    except OSError:
        return None
    stats: dict[str, int] = {}
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2].isdigit():
            stats[parts[0]] = int(parts[2])
    return stats if stats else None


def _read_configured_max(param_path: str = PARAM_PATH, conf_path: str = MODPROBE_CONF) -> int:
    with contextlib.suppress(OSError):
        with open(param_path, encoding="utf-8") as f:
            val = f.read().strip()
        if val.isdigit():
            return int(val)
    with contextlib.suppress(OSError):
        with open(conf_path, encoding="utf-8") as f:
            m = _CONF_RE.search(f.read())
        if m:
            return int(m.group(1))
    return 0


def _hit_rate(hits: int, misses: int) -> float:
    total = hits + misses
    if total <= 0:
        return 0.0
    return round(hits * 100.0 / total, 1)


def read_arc_stats(
    arcstats_path: str = ARCSTATS_PATH,
    param_path: str = PARAM_PATH,
    conf_path: str = MODPROBE_CONF,
    meminfo_path: str = MEMINFO_PATH,
) -> dict[str, Any]:
    """Reads live ZFS ARC and L2ARC statistics and safe tuning bounds."""
    total_ram = _read_total_ram_bytes(meminfo_path)
    max_limit = max(MIN_ARC_BYTES, (int(total_ram * MAX_RAM_FRACTION) // MIB) * MIB) if total_ram else 0
    stats = _parse_arcstats(arcstats_path)
    if stats is None:
        return {
            "available": False,
            "size_bytes": 0,
            "target_bytes": 0,
            "max_bytes": 0,
            "min_bytes": 0,
            "configured_max_bytes": 0,
            "hit_rate_pct": 0.0,
            "hits": 0,
            "misses": 0,
            "l2_present": False,
            "l2_size_bytes": 0,
            "l2_hit_rate_pct": 0.0,
            "total_ram_bytes": total_ram,
            "min_limit_bytes": MIN_ARC_BYTES,
            "max_limit_bytes": max_limit,
        }

    hits = stats.get("hits", 0)
    misses = stats.get("misses", 0)
    l2_size = stats.get("l2_size", 0)
    l2_hits = stats.get("l2_hits", 0)
    l2_misses = stats.get("l2_misses", 0)
    configured = _read_configured_max(param_path, conf_path)

    return {
        "available": True,
        "size_bytes": stats.get("size", 0),
        "target_bytes": stats.get("c", 0),
        "max_bytes": stats.get("c_max", 0),
        "min_bytes": stats.get("c_min", 0),
        "configured_max_bytes": configured,
        "hit_rate_pct": _hit_rate(hits, misses),
        "hits": hits,
        "misses": misses,
        "l2_present": l2_size > 0 or (l2_hits + l2_misses) > 0,
        "l2_size_bytes": l2_size,
        "l2_hit_rate_pct": _hit_rate(l2_hits, l2_misses),
        "total_ram_bytes": total_ram,
        "min_limit_bytes": MIN_ARC_BYTES,
        "max_limit_bytes": max_limit,
    }


def set_arc_max_here(
    max_bytes: int,
    arcstats_path: str = ARCSTATS_PATH,
    param_path: str = PARAM_PATH,
    conf_path: str = MODPROBE_CONF,
    meminfo_path: str = MEMINFO_PATH,
) -> dict[str, Any]:
    """Applies a live ZFS ARC cap (`0` = OpenZFS automatic default) and persists it for boot."""
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 0:
        raise ValueError("ARC memory limit must be 0 (automatic) or a positive byte size.")

    cur = read_arc_stats(arcstats_path, param_path, conf_path, meminfo_path)
    if not cur["available"]:
        raise ValueError("OpenZFS is not loaded on this host.")

    if max_bytes != 0:
        max_limit = int(cur["max_limit_bytes"])
        if max_bytes < MIN_ARC_BYTES:
            raise ValueError("ARC memory limit must be at least 512 MiB (or 0 for automatic).")
        if max_limit > 0 and max_bytes > max_limit:
            raise ValueError("ARC memory limit cannot exceed 75% of total system memory.")

    try:
        with open(param_path, "w", encoding="utf-8") as f:
            f.write(f"{max_bytes}\n")
    except OSError as e:
        raise RuntimeError(f"Could not update ZFS ARC limit: {e}") from e

    try:
        if max_bytes == 0:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(conf_path)
        else:
            os.makedirs(os.path.dirname(conf_path), exist_ok=True)
            tmp = f"{conf_path}.tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(f"# Managed by Kiboto\noptions zfs zfs_arc_max={max_bytes}\n")
            os.chmod(tmp, 0o644)
            os.replace(tmp, conf_path)
    except OSError as e:
        raise RuntimeError(f"Applied live ZFS ARC limit, but could not persist boot config: {e}") from e

    return read_arc_stats(arcstats_path, param_path, conf_path, meminfo_path)


def set_arc_max(max_bytes: int) -> dict[str, Any]:
    """Sets ZFS ARC max memory through the host door when running without root."""
    return door.via("storage.set_zfs_arc_max", set_arc_max_here, max_bytes=int(max_bytes))
