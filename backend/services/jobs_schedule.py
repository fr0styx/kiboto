"""Jobs' "Coming up" (jobscv-a): the work Kiboto does on a schedule, with when it runs next.

Read from where each app keeps its schedule: backup jobs and off-site backups, snapshot schedules, the
drives' health tests and the storage check (scheduler.get_smart_schedule), and Kib reading new and
changed files. Only saved settings are read: nothing here starts an engine or asks a drive anything.
Times are the server's local clock, as the schedulers count them; a run that is already due (it may
be waiting for its drives) is shown at `now`.
"""

import datetime as dt
import time
from typing import Any

from backend.config import logger

DAY = 86400
_EVERY_S = {"hourly": 3600, "daily": DAY, "weekly": 7 * DAY}


def _item(
    item_id: str, kind: str, title_id: str, title: str, at: float | None, every: str, app: str, **more: Any
) -> dict[str, Any]:
    return {
        "id": item_id,
        "kind": kind,
        "title_id": title_id,
        "title": title,
        "title_params": more.pop("title_params", {}),
        "at": at,
        "every": every,
        "app": app,
        "note_id": more.pop("note_id", ""),
        "note": more.pop("note", ""),
        "note_params": more.pop("note_params", {}),
    }


def next_at(now: float, hour: int, minute: int = 0, weekday: int | None = None, month_day: int | None = None) -> float:
    """The next local time after `now` at hour:minute, on that weekday (0 = Monday) or day of the
    month (1-28) when given, else every day."""
    base = dt.datetime.fromtimestamp(now)
    day = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
    for _ in range(62):  # two months covers every monthly day
        if day.timestamp() > now and (
            (weekday is None or day.weekday() == weekday) and (month_day is None or day.day == month_day)
        ):
            return day.timestamp()
        day = (day + dt.timedelta(days=1)).replace(hour=hour, minute=minute)
    return day.timestamp()


def _after(last: float, every_s: float, now: float) -> float:
    """When a run every `every_s` seconds is next due: now when it already is."""
    return max(float(last or 0) + every_s, now)


def _backups(now: float) -> list[dict[str, Any]]:
    from backend.services.backup_engine import SCHEDULE_INTERVALS, get_backup_jobs

    out = []
    for job in get_backup_jobs():
        every = str(job.get("schedule") or "manual")
        if not job.get("enabled", True) or every not in SCHEDULE_INTERVALS:
            continue
        last = max(float(job.get("last_run_at") or 0), float(job.get("last_started_at") or 0))
        name = str(job.get("name") or "")
        out.append(
            _item(
                f"backup:{job.get('id')}",
                "backup",
                "jobs.w.backup",
                f"Back up “{name}”",
                _after(last, SCHEDULE_INTERVALS[every], now),
                every,
                "backup",
                title_params={"name": name},
                note_id="jobs.cu.keeps",
                note=f"Copies kept: {int(job.get('retention_count') or 0)}",
                note_params={"n": int(job.get("retention_count") or 0)},
            )
        )
    return out


def _offsite(now: float) -> list[dict[str, Any]]:
    from backend.services.offsite_backup import list_repos

    out = []
    for repo in list_repos():
        if repo.get("hour") is None:
            continue
        name = str(repo.get("name") or repo.get("id") or "")
        out.append(
            _item(
                f"offsite:{repo.get('id')}",
                "backup",
                "jobs.w.offsite",
                f"Off-site backup “{name}”",
                next_at(now, int(repo["hour"])),
                "daily",
                "backup",
                title_params={"name": name},
            )
        )
    return out


def _snapshots(now: float) -> list[dict[str, Any]]:
    """One row per rhythm (hourly, daily, weekly): the folders it covers named in the note."""
    from backend.services.snapshot_service import list_schedules

    groups: dict[str, list[dict[str, Any]]] = {}
    for s in list_schedules():
        every = str(s.get("every") or "daily")
        if every in _EVERY_S and s.get("share"):
            groups.setdefault(every, []).append(s)
    out = []
    for every, rows in groups.items():
        names = sorted(str(s["share"]) for s in rows)
        shown = ", ".join(names[:3]) + (f" +{len(names) - 3}" if len(names) > 3 else "")
        out.append(
            _item(
                f"snapshots:{every}",
                "rollback",
                "jobs.cu.snapshots",
                "Snapshots of shared folders",
                min(_after(float(s.get("last_run") or 0), _EVERY_S[every], now) for s in rows),
                every,
                "backup",
                note=shown,
            )
        )
    return out


def _drive_checks(now: float) -> list[dict[str, Any]]:
    """The drives' short and long health tests and the storage check, as Drive health and Storage set them."""
    from backend.services.scheduler import get_smart_schedule, run_day

    cfg = get_smart_schedule()
    out = []
    if cfg.get("enabled", True):
        short = str(cfg.get("short_test_interval") or "monthly")
        if short in ("daily", "weekly", "monthly"):
            day = run_day(short, cfg.get("short_test_day", 1))
            out.append(
                _item(
                    "smart:short",
                    "smart_test",
                    "jobs.cu.smart_short",
                    "Short health test of every drive",
                    next_at(
                        now,
                        int(cfg.get("short_test_hour", 2)),
                        weekday=day if short == "weekly" else None,
                        month_day=day if short == "monthly" else None,
                    ),
                    short,
                    "drive-health",
                    note_id="jobs.cu.awake_only",
                    note="Only drives that are awake",
                )
            )
        if str(cfg.get("extended_test_interval") or "monthly") == "monthly":
            out.append(
                _item(
                    "smart:long",
                    "smart_test",
                    "jobs.cu.smart_long",
                    "Long health test of every drive",
                    next_at(
                        now,
                        int(cfg.get("extended_test_hour", 3)),
                        month_day=run_day("monthly", cfg.get("extended_test_day", 15)),
                    ),
                    "monthly",
                    "drive-health",
                    note_id="jobs.cu.awake_only",
                    note="Only drives that are awake",
                )
            )
    if str(cfg.get("scrub_interval") or "disabled") == "monthly":
        out.append(
            _item(
                "scrub:default",
                "storage_check",
                "jobs.cu.scrub",
                "Check the drives for hidden errors",
                next_at(now, int(cfg.get("scrub_hour", 4)), month_day=run_day("monthly", cfg.get("scrub_day", 1))),
                "monthly",
                "storage",
                note_id="jobs.cu.hours_long",
                note="Takes some hours",
            )
        )
    return out


def _kib(now: float) -> list[dict[str, Any]]:
    """Kib reading new and changed files: while the NAS is idle, or in its learning hours."""
    from backend.fsutil import read_json
    from backend.services.rag_engine import RAG_CONFIG_PATH

    cfg = read_json(RAG_CONFIG_PATH, {})
    if not isinstance(cfg, dict) or not cfg.get("enabled") or not cfg.get("watched_paths"):
        return []
    title = ("jobs.cu.kib", "Kib reads new and changed files")
    if cfg.get("schedule_enabled"):
        start = str(cfg.get("schedule_start") or "01:00")
        end = str(cfg.get("schedule_end") or "06:00")
        try:
            hh, mm = (int(x) for x in start.split(":")[:2])
            at: float | None = next_at(now, hh, mm)
        except ValueError:
            at = None
        return [
            _item(
                "kib:read",
                "ai_index",
                *title,
                at,
                "window",
                "kib",
                note_id="jobs.cu.between",
                note=f"Between {start} and {end}, while nobody uses the NAS",
                note_params={"start": start, "end": end},
            )
        ]
    return [
        _item(
            "kib:read",
            "ai_index",
            *title,
            None,
            "idle",
            "kib",
            note_id="jobs.cu.idle",
            note="When nobody uses the NAS",
        )
    ]


_SOURCES = (_backups, _offsite, _snapshots, _drive_checks, _kib)


def coming_up(now: float | None = None) -> list[dict[str, Any]]:
    """Every scheduled job with its next time, soonest first; those that wait for an idle NAS last.
    A source that can't be read is left out (and logged), the others still show."""
    now = time.time() if now is None else now
    items: list[dict[str, Any]] = []
    for source in _SOURCES:
        try:
            items.extend(source(now))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, ImportError):
            # an app's settings unreadable: that app's schedule is left out
            logger.debug("[Jobs] the schedule of %s could not be read", source.__name__, exc_info=True)
    return sorted(items, key=lambda i: (i["at"] is None, i["at"] or 0, i["title"]))
