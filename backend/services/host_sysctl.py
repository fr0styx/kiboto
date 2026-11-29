"""Read-only Linux kernel sysctl tuning inspector (`/proc/sys`).

Reads curated memory, networking, filesystem/inotify, and kernel tuning parameters directly
from `/proc/sys` using `resolve_within` containment (no subprocesses, never wakes disks).
Highlights common NAS bottlenecks such as low `fs.inotify.max_user_watches` or socket buffers.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within

_PROC_SYS_ROOT = "/proc/sys"

# Fixed allowlist of (dot_key, category, label, advisory_rule)
CURATED_PARAMS: tuple[tuple[str, str, str], ...] = (
    ("vm.swappiness", "memory", "Swap tendency (0-200)"),
    ("vm.dirty_ratio", "memory", "Max dirty RAM % before sync writeback"),
    ("vm.dirty_background_ratio", "memory", "Background writeback dirty RAM %"),
    ("vm.vfs_cache_pressure", "memory", "Inode/dentry cache reclaim pressure"),
    ("vm.overcommit_memory", "memory", "Memory overcommit policy"),
    ("net.core.rmem_max", "network", "Max socket receive buffer (bytes)"),
    ("net.core.wmem_max", "network", "Max socket send buffer (bytes)"),
    ("net.core.somaxconn", "network", "Max TCP listen backlog"),
    ("net.core.default_qdisc", "network", "Default packet scheduler (qdisc)"),
    ("net.ipv4.tcp_congestion_control", "network", "Active TCP congestion control"),
    ("net.ipv4.ip_forward", "network", "IPv4 packet forwarding"),
    ("net.ipv6.conf.all.disable_ipv6", "network", "IPv6 disabled globally"),
    ("fs.inotify.max_user_watches", "filesystem", "Max inotify file watches per user"),
    ("fs.inotify.max_user_instances", "filesystem", "Max inotify instances per user"),
    ("fs.file-max", "filesystem", "System-wide max open file descriptors"),
    ("fs.aio-max-nr", "filesystem", "Max concurrent async I/O requests"),
    ("kernel.pid_max", "kernel", "Maximum process ID limit"),
    ("kernel.perf_event_paranoid", "kernel", "Perf event restriction level"),
)


def _read_param(root: str, param: str) -> str | None:
    rel = param.replace(".", os.sep)
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return None
    if not os.path.isfile(full):
        return None
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read().strip()
    return None


def _advisory(param: str, value: str) -> tuple[str, str]:
    """Returns (status, hint) where status is 'ok' or 'attention'."""
    try:
        num = int(value)
    except ValueError:
        return "ok", ""
    if param == "fs.inotify.max_user_watches" and num < 65536:
        return "attention", "Low watch limit can cause Docker media/sync apps to hit inotify errors."
    if param == "fs.inotify.max_user_instances" and num < 256:
        return "attention", "Low instance limit can restrict concurrent file-watching containers."
    if param in ("net.core.rmem_max", "net.core.wmem_max") and num < 2_097_152:
        return "attention", "Buffer below 2 MiB may cap multi-gigabit SMB/NFS throughput."
    if param == "vm.swappiness" and num > 60:
        return "attention", "High swappiness can push active NAS caches to swap early."
    return "ok", ""


def collect(proc_sys_root: str = _PROC_SYS_ROOT) -> dict[str, Any]:
    """Reads curated Linux kernel sysctl parameters and computes NAS tuning advisories."""
    params: list[dict[str, str]] = []
    attention_count = 0

    for param, category, label in CURATED_PARAMS:
        val = _read_param(proc_sys_root, param)
        if val is None:
            continue
        status, hint = _advisory(param, val)
        if status == "attention":
            attention_count += 1
        params.append(
            {
                "key": param,
                "category": category,
                "label": label,
                "value": val,
                "status": status,
                "hint": hint,
            }
        )

    return {
        "total_count": len(params),
        "attention_count": attention_count,
        "parameters": params,
    }
