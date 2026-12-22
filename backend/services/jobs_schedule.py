"""Jobs' "Coming up" (jobscv-a): the work Kiboto does on a schedule, with when it runs next.

Read from where each app keeps its schedule: backup jobs and off-site backups, snapshot schedules, the
drives' health tests and the storage check (scheduler.get_smart_schedule), each pool's monthly check
(protection_jobs), the daily look for app updates, the nightly check and copy of Kiboto's own folder,
copies to replicas, virtual machines' backup plans, Kib reading new and changed files, reading
Calendar's subscribed links again, and (for the main administrator) their own scripts. Only saved
settings are read: nothing here starts an engine or asks a drive anything.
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
    if str(cfg.get("scrub_interval") or "disabled") == "monthly" and not _owns_pools():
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


def _owns_pools() -> bool:
    """Kiboto runs each pool's monthly check itself (protection_jobs); the old single check does not run."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import protection_jobs

    return protection_jobs._platform(get_storage_platform()) in protection_jobs.OWNED


def _pool_scrubs(now: float) -> list[dict[str, Any]]:
    """Each pool's monthly check where Kiboto owns the pools (jobscv-b): 30 days after its last
    start or end (or on the household's day), in the scrub hour. Its saved settings and the last result ZFS or btrfs keep
    (no drive is read); a pool whose check is off is left out."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import protection_jobs as pj

    adapter = get_storage_platform()
    if pj._platform(adapter) not in pj.OWNED or not getattr(adapter.get_capabilities(), "can_trigger_scrub", False):
        return []
    settings = pj.scrub_settings()
    when = pj.scrub_when()  # the household's day and hour (setcv-b)
    out = []
    for pool in adapter.list_pools():
        if pool.fs_type not in ("zfs", "btrfs") or not pj.scrub_enabled(pool, settings):
            continue
        last = adapter.scrub_result(pool) or {}
        since = max(float(last.get("finished_at") or 0), float((settings.get(pool.id) or {}).get("last_started") or 0))
        out.append(
            _item(
                f"scrub:{pool.id}",
                "storage_check",
                "jobs.cu.scrub_pool",
                f"Check {pool.name} for hidden errors",
                pj.next_scrub(now, since, when),
                "monthly",
                "storage",
                title_params={"pool": pool.name},
                note_id="jobs.cu.hours_long",
                note="Takes some hours",
            )
        )
    return out


def _app_updates(now: float) -> list[dict[str, Any]]:
    """The daily look for new app versions: apps set to update by themselves are updated then (E2)."""
    from backend.services import scheduler
    from backend.services.app_center_settings import check_hour

    hour = check_hour()
    last = float(scheduler._APP_UPDATES.get("at") or 0)
    at = next_at(now, hour) if hour is not None else _after(last, scheduler.APP_UPDATES_EVERY_SECS, now)
    return [
        _item(
            "apps:updates",
            "app_update",
            "jobs.cu.apps",
            "Look for new versions of the apps",
            at,
            "daily",
            "containers",
            note_id="jobs.cu.apps_note",
            note="Apps set to update by themselves are updated",
        )
    ]


def _data_folder(now: float) -> list[dict[str, Any]]:
    """The nightly check and copy of Kiboto's own folder (data_health: seven copies kept), a day after
    the newest copy. The copies' folder is on the system disk."""
    import os

    from backend import config
    from backend.services import data_health

    root = os.path.join(config.DATA_DIR, data_health.DAILY_SUBDIR)
    newest = 0.0
    if os.path.isdir(root):
        for name in os.listdir(root):
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, name)))
            except OSError:
                continue
    return [
        _item(
            "data:daily",
            "storage_check",
            "jobs.cu.data",
            "Check Kiboto’s own folder and copy it",
            _after(newest, data_health.DAILY_EVERY_SECS, now),
            "daily",
            "",
            note_id="jobs.cu.data_note",
            note="The last 7 copies are kept",
        )
    ]


def _replication(now: float) -> list[dict[str, Any]]:
    """Copies to a replica on their schedule: hourly, daily at their hour, weekly on Sundays."""
    from backend.fsutil import read_json
    from backend.services.replication_engine import INTERVALS, REPLICATION_JOBS_FILE

    jobs = read_json(REPLICATION_JOBS_FILE, [])
    out = []
    for job in jobs if isinstance(jobs, list) else []:
        if not isinstance(job, dict) or job.get("enabled") is False:
            continue
        every = str(job.get("schedule") or "")
        if every not in INTERVALS:
            continue
        due = _after(float(job.get("last_run") or 0), INTERVALS[every] * 0.9, now)
        at = (
            due
            if every == "hourly"
            else next_at(due - 1, int(job.get("hour", 1)), weekday=6 if every == "weekly" else None)
        )
        name = str(job.get("name") or job.get("id") or "")
        out.append(
            _item(
                f"replication:{job.get('id')}",
                "replication",
                "jobs.w.replication",
                f"Copy “{name}” to its replica",
                at,
                every,
                "backup",
                title_params={"name": name},
            )
        )
    return out


def _vm_plans(now: float) -> list[dict[str, Any]]:
    """Virtual machines' backup plans: daily at their hour, weekly on Sundays (ADR 0015)."""
    from backend.services.vm_backup_plans import SCHEDULES, list_plans

    out = []
    for plan in list_plans():
        every = str(plan.get("schedule") or "")
        if every not in SCHEDULES or not plan.get("enabled", True):
            continue
        due = _after(float(plan.get("last_run") or 0), SCHEDULES[every] * 0.9, now)
        name = str(plan.get("name") or plan.get("id") or "")
        out.append(
            _item(
                f"vm_plan:{plan.get('id')}",
                "vm_backup",
                "jobs.w.vm_plan",
                f"Back up virtual machines: “{name}”",
                next_at(due - 1, int(plan.get("hour", 1)), weekday=6 if every == "weekly" else None),
                every,
                "vm",
                title_params={"name": name},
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
                note=f"Between {start} and {end}, while nobody uses this Kiboto",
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
            note="When nobody uses this Kiboto",
        )
    ]


def _calendar_links(now: float) -> list[dict[str, Any]]:
    """Calendar's subscribed links, each read again 6 hours after it was last tried (calendar_feeds).
    The household sees how many, not whose or which: a link's name is its owner's own."""
    from backend.services import calendar_feeds

    count, at = calendar_feeds.next_refresh(now)
    if not count:
        return []
    return [
        _item(
            "calendar:links",
            "calendar_sync",
            "jobs.cu.cal_links",
            "Refresh the calendar links",
            at,
            "6h",
            "calendar",
            note_id="jobs.cu.cal_links_n",
            note=f"Links: {count}",
            note_params={"n": count},
        )
    ]


def scripts(now: float) -> list[dict[str, Any]]:
    """The main administrator's own scripts (Settings › System › Scheduled tasks): each that runs on
    a schedule and is not paused, at its next run. Only for them (coming_up's `with_scripts`)."""
    from backend.services import script_jobs, user_scripts

    out = []
    for script in user_scripts.scripts():
        at = user_scripts.next_run(script, now)
        if at is None:
            continue
        name = str(script.get("name") or "")
        out.append(
            _item(
                f"script:{script['id']}",
                script_jobs.KIND,
                "jobs.t.script",
                f"Script “{name}”",
                at,
                str((script.get("schedule") or {}).get("kind") or ""),
                script_jobs.APP,
                title_params={"name": name, "id": script["id"]},
            )
        )
    return out


_SOURCES = (
    _backups,
    _offsite,
    _snapshots,
    _drive_checks,
    _pool_scrubs,
    _app_updates,
    _data_folder,
    _replication,
    _vm_plans,
    _kib,
    _calendar_links,
)


def coming_up(now: float | None = None, with_scripts: bool = False) -> list[dict[str, Any]]:
    """Every scheduled job with its next time, soonest first; those that wait for an idle NAS last.
    `with_scripts`: the main administrator's own scripts too (script_jobs.visible). A source that
    can't be read is left out (and logged), the others still show."""
    now = time.time() if now is None else now
    items: list[dict[str, Any]] = []
    for source in (*_SOURCES, scripts) if with_scripts else _SOURCES:
        try:
            items.extend(source(now))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, ImportError):
            # an app's settings unreadable: that app's schedule is left out
            logger.debug("[Jobs] the schedule of %s could not be read", source.__name__, exc_info=True)
    return sorted(items, key=lambda i: (i["at"] is None, i["at"] or 0, i["title"]))
