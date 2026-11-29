"""Read-only Linux system cron & periodic jobs auditor (`/etc/crontab`, `/etc/cron.*`).

Inspects `/etc/crontab`, `/etc/cron.d/*`, and `/etc/cron.{hourly,daily,weekly,monthly}` using
`resolve_within` containment (no subprocesses, never wakes disks). Complements systemd timers
so administrators can see every scheduled legacy cron task on both Companion and Kiboto OS.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

from backend.fsutil import resolve_within

_ETC_ROOT = "/etc"
_PERIODIC_DIRS = (
    ("cron.hourly", "hourly", "@hourly"),
    ("cron.daily", "daily", "@daily"),
    ("cron.weekly", "weekly", "@weekly"),
    ("cron.monthly", "monthly", "@monthly"),
)
_SKIP_NAMES = frozenset({".placeholder", ".keep", "README", "0anacron"})


def _safe_read_file(root: str, rel: str) -> str:
    real_root = os.path.realpath(root)
    full = resolve_within(os.path.join(real_root, rel), real_root)
    if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
        return ""
    if not os.path.isfile(full):
        return ""
    with contextlib.suppress(OSError):
        with open(full, encoding="utf-8", errors="replace") as fh:
            return fh.read(65536)
    return ""


def parse_crontab_text(raw: str, source: str) -> list[dict[str, str]]:
    """Parses system crontab lines (`min hr dom mon dow user cmd` or `@spec user cmd`)."""
    jobs: list[dict[str, str]] = []
    for raw_line in (raw or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line.split()[0]:
            continue
        if line.startswith("@"):
            parts = line.split(None, 2)
            if len(parts) < 3:
                continue
            schedule, user, command = parts[0], parts[1], parts[2].strip()
        else:
            parts = line.split(None, 6)
            if len(parts) < 7:
                continue
            schedule = " ".join(parts[:5])
            user = parts[5]
            command = parts[6].strip()
        jobs.append(
            {
                "schedule": schedule,
                "user": user,
                "command": command[:180],
                "source": source,
                "kind": "crontab",
            }
        )
    return jobs


def collect(etc_root: str = _ETC_ROOT) -> dict[str, Any]:
    """Collects system crontab entries and `/etc/cron.{hourly,daily,weekly,monthly}` scripts."""
    real_root = os.path.realpath(etc_root)
    if not os.path.isdir(real_root):
        return {"available": False, "total_count": 0, "crontab_count": 0, "periodic_count": 0, "jobs": []}

    jobs: list[dict[str, str]] = []

    main_tab = _safe_read_file(real_root, "crontab")
    if main_tab:
        jobs.extend(parse_crontab_text(main_tab, "/etc/crontab"))

    cron_d = os.path.join(real_root, "cron.d")
    if os.path.isdir(cron_d):
        with contextlib.suppress(OSError):
            for name in sorted(os.listdir(cron_d)):
                if name.startswith(".") or name in _SKIP_NAMES or name.endswith("~"):
                    continue
                content = _safe_read_file(real_root, os.path.join("cron.d", name))
                if content:
                    jobs.extend(parse_crontab_text(content, f"/etc/cron.d/{name}"))

    periodic_count = 0
    for dirname, kind, schedule in _PERIODIC_DIRS:
        pdir = os.path.join(real_root, dirname)
        if not os.path.isdir(pdir):
            continue
        with contextlib.suppress(OSError):
            for name in sorted(os.listdir(pdir)):
                if name.startswith(".") or name in _SKIP_NAMES or name.endswith("~"):
                    continue
                full = resolve_within(os.path.join(pdir, name), real_root)
                if not full or not full.startswith(real_root.rstrip(os.sep) + os.sep):
                    continue
                if not os.path.isfile(full):
                    continue
                periodic_count += 1
                jobs.append(
                    {
                        "schedule": schedule,
                        "user": "root",
                        "command": f"/etc/{dirname}/{name}",
                        "source": f"/etc/{dirname}",
                        "kind": kind,
                    }
                )

    crontab_count = len(jobs) - periodic_count
    return {
        "available": True,
        "total_count": len(jobs),
        "crontab_count": crontab_count,
        "periodic_count": periodic_count,
        "jobs": jobs,
    }
