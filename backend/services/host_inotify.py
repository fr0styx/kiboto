"""Read-only Linux inotify file watcher & kernel AIO limits auditor (`/proc/sys/fs/inotify`).

Reads `/proc/sys/fs/inotify/{max_user_watches,max_user_instances,max_queued_events}`,
`/proc/sys/fs/aio-nr`, and `/proc/sys/fs/aio-max-nr`, and scans `/proc/<pid>/fd` + `fdinfo`
to count active inotify instances and watches per process without subprocesses or disk wake.
Helps NAS administrators diagnose `ENOSPC` watcher exhaustion from Plex, Immich, or Syncthing.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within


def _read_text(root: str, rel: str, limit: int = 8192) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(limit).strip()
    return ""


def _read_int(root: str, rel: str) -> int:
    s = _read_text(root, rel, limit=128)
    return int(s) if s.isdigit() else 0


def _scan_inotify_consumers(proc_root: str, limit: int = 15) -> tuple[int, int, list[dict[str, Any]]]:
    real_root = os.path.realpath(proc_root)
    try:
        entries = os.listdir(real_root)
    except OSError:
        return 0, 0, []

    total_instances = 0
    total_watches = 0
    consumers: list[dict[str, Any]] = []

    for entry in entries:
        if not entry.isdigit():
            continue
        fd_dir = os.path.join(real_root, entry, "fd")
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        inst_count = 0
        watch_count = 0
        for fd_name in fds:
            link_path = os.path.join(fd_dir, fd_name)
            try:
                target = os.readlink(link_path)
            except OSError:
                continue
            if "inotify" not in target:
                continue
            inst_count += 1
            fdinfo_raw = _read_text(real_root, f"{entry}/fdinfo/{fd_name}", limit=65536)
            watch_count += sum(1 for ln in fdinfo_raw.splitlines() if ln.startswith("inotify wd:"))

        if inst_count > 0:
            total_instances += inst_count
            total_watches += watch_count
            comm = _read_text(real_root, f"{entry}/comm", limit=128) or f"pid-{entry}"
            consumers.append(
                {
                    "pid": int(entry),
                    "name": comm[:64],
                    "instances": inst_count,
                    "watches": watch_count,
                }
            )

    consumers.sort(key=lambda c: (-int(c["watches"]), -int(c["instances"]), int(c["pid"])))
    return total_instances, total_watches, consumers[: max(1, min(50, int(limit)))]


def collect(proc_root: str = "/proc", limit: int = 15) -> dict[str, Any]:
    """Reads kernel inotify/AIO limits and top per-process inotify watcher consumers."""
    max_watches = _read_int(proc_root, "sys/fs/inotify/max_user_watches")
    max_instances = _read_int(proc_root, "sys/fs/inotify/max_user_instances")
    max_queued = _read_int(proc_root, "sys/fs/inotify/max_queued_events")
    if max_watches == 0 and max_instances == 0:
        return {
            "available": False,
            "max_user_watches": 0,
            "max_user_instances": 0,
            "max_queued_events": 0,
            "aio_nr": 0,
            "aio_max_nr": 0,
            "active_instances": 0,
            "active_watches": 0,
            "watch_usage_pct": 0.0,
            "status": "ok",
            "hint": "",
            "consumers": [],
        }

    aio_nr = _read_int(proc_root, "sys/fs/aio-nr")
    aio_max_nr = _read_int(proc_root, "sys/fs/aio-max-nr")
    active_instances, active_watches, consumers = _scan_inotify_consumers(proc_root, limit=limit)
    watch_pct = round((active_watches / float(max_watches)) * 100.0, 2) if max_watches > 0 else 0.0

    status = "ok"
    hint = ""
    if watch_pct >= 80.0:
        status = "attention"
        hint = f"Active inotify watches are at {watch_pct}% of fs.inotify.max_user_watches ({max_watches})."
    elif max_watches < 65536:
        status = "attention"
        hint = f"fs.inotify.max_user_watches ({max_watches}) is low for media/sync apps; 524288 is recommended."

    return {
        "available": True,
        "max_user_watches": max_watches,
        "max_user_instances": max_instances,
        "max_queued_events": max_queued,
        "aio_nr": aio_nr,
        "aio_max_nr": aio_max_nr,
        "active_instances": active_instances,
        "active_watches": active_watches,
        "watch_usage_pct": watch_pct,
        "status": status,
        "hint": hint,
        "consumers": consumers,
    }
