import sqlite3
import threading
import time
from typing import Any

from backend.config import SMART_SCHEDULE_FILE, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.hardware.disks import _discover_disks, run_disk_smart_test
from backend.hardware.unraid import read_unraid_status
from backend.state import Z_STATE, add_event, event_text

_SCHEDULER_STOP_EVENT = threading.Event()
# Network-bound jobs run in a thread of their own, one at a time each (NPERF-7): name -> started
_RUNNING: dict[str, float] = {}
_LATE: set[str] = set()
_RUNNING_LOCK = threading.Lock()
JOB_DEADLINE_S = 600
_SCHEDULER_THREAD: threading.Thread | None = None

DEFAULT_SMART_SCHEDULE: dict[str, Any] = {
    "enabled": True,
    "short_test_interval": "monthly",  # "disabled", "daily", "weekly", "monthly"
    "short_test_day": 1,  # monthly: day of month (1-28); weekly: day of week (0=Mon .. 6=Sun)
    "short_test_hour": 2,  # 0-23
    "extended_test_interval": "monthly",  # "disabled", "monthly"
    "extended_test_day": 15,  # 15th of the month
    "extended_test_hour": 3,  # 3 AM
    "skip_if_standby": True,  # INVIOLABLE: never wake sleeping disks
    "last_short_run": 0,
    "last_extended_run": 0,
    "scrub_interval": "disabled",  # "disabled", "monthly"
    "scrub_day": 1,  # 1st of month
    "scrub_hour": 4,  # 4 AM
    "last_scrub_run": 0,
}


def get_smart_schedule() -> dict[str, Any]:
    """Retrieve the current SMART testing schedule with defaults fallback."""
    cfg = read_json(SMART_SCHEDULE_FILE, {})
    if not isinstance(cfg, dict):
        cfg = {}
    merged = dict(DEFAULT_SMART_SCHEDULE)
    merged.update(cfg)
    # an older file (or a hand edit) may say false: automatic tests still never wake a drive
    merged["skip_if_standby"] = True
    return merged


def run_day(interval: str, day: Any) -> int:
    """The day a test runs on, as its interval reads it: 0 (Monday) to 6 (Sunday) for a weekly
    one, 1 to 28 of the month for a monthly one (every month has those). A day saved for the
    other kind is moved into range: a monthly "1st" became Tuesday when the test was switched
    to weekly (1 % 7), and a weekly Monday (0) never ran once switched to monthly."""
    try:
        d = int(day)
    except (TypeError, ValueError):
        d = -1
    if interval == "weekly":
        return d if 0 <= d <= 6 else 0
    return d if 1 <= d <= 28 else (28 if d > 28 else 1)


def short_test_due(cfg: dict[str, Any], t: time.struct_time, now: float) -> bool:
    """Whether the scheduled short test starts now: at its hour, every day, on its weekday
    (tm_wday: 0 = Monday, as the page and the file count) or on its day of the month, and not
    twice within a day."""
    every = str(cfg.get("short_test_interval", "monthly"))
    if every == "disabled" or now - float(cfg.get("last_short_run", 0)) <= 86400:
        return False
    if t.tm_hour != int(cfg.get("short_test_hour", 2)):
        return False
    day = run_day(every, cfg.get("short_test_day", 1))
    return every == "daily" or (every == "weekly" and t.tm_wday == day) or (every == "monthly" and t.tm_mday == day)


def schedule_view(cfg: dict[str, Any]) -> dict[str, Any]:
    """The schedule as saved, plus when each test runs in words the page can use:
    short_test_when / extended_test_when = {every, day, day_kind, hour}; day_kind is "weekday"
    (0 = Monday .. 6 = Sunday), "month_day" (1-28), or null for daily and off."""
    out = dict(cfg)
    for field, every in (("short", cfg.get("short_test_interval")), ("extended", cfg.get("extended_test_interval"))):
        every = str(every or "disabled")
        kind = {"weekly": "weekday", "monthly": "month_day"}.get(every)
        out[f"{field}_test_when"] = {
            "every": every,
            "day": run_day(every, cfg.get(f"{field}_test_day")) if kind else None,
            "day_kind": kind,
            "hour": int(cfg.get(f"{field}_test_hour") or 0),
        }
    return out


PER_DRIVE_NOTES = ("last_short_by_disk", "long_owed")


def _drive_times(value: Any) -> dict[str, float]:
    """A {drive: unix time} note as saved: drive names kept, times as numbers, anything else left out."""
    if not isinstance(value, dict):
        return {}
    out: dict[str, float] = {}
    for dev, when in value.items():
        try:
            out[str(dev)] = float(when)
        except (TypeError, ValueError):
            continue
    return out


@json_locked(lambda *a, **k: SMART_SCHEDULE_FILE)
def save_smart_schedule(cfg: dict[str, Any]) -> dict[str, Any]:
    """Persist updated SMART test and storage scrub schedule configuration."""
    current = get_smart_schedule()
    was_short = str(current.get("short_test_interval") or "")

    # Validate interval options
    valid_short = {"disabled", "daily", "weekly", "monthly"}
    valid_ext = {"disabled", "monthly"}
    valid_scrub = {"disabled", "monthly"}

    short_int = str(cfg.get("short_test_interval", current["short_test_interval"])).lower()
    ext_int = str(cfg.get("extended_test_interval", current["extended_test_interval"])).lower()
    scrub_int = str(cfg.get("scrub_interval", current.get("scrub_interval", "disabled"))).lower()

    if short_int not in valid_short:
        short_int = "monthly"
    if ext_int not in valid_ext:
        ext_int = "monthly"
    if scrub_int not in valid_scrub:
        scrub_int = "disabled"

    current["enabled"] = bool(cfg.get("enabled", current.get("enabled", True)))
    current["short_test_interval"] = short_int
    # a new interval without a day starts on its first one (Monday, the 1st), not on whatever the
    # old interval's day means to it
    short_day = cfg.get("short_test_day")
    if short_day is None:
        short_day = current["short_test_day"] if short_int == was_short else 0
    current["short_test_day"] = run_day(short_int, short_day)
    current["short_test_hour"] = max(0, min(23, int(cfg.get("short_test_hour", current["short_test_hour"]))))
    current["extended_test_interval"] = ext_int
    current["extended_test_day"] = run_day(ext_int, cfg.get("extended_test_day", current["extended_test_day"]))
    current["extended_test_hour"] = max(0, min(23, int(cfg.get("extended_test_hour", current["extended_test_hour"]))))
    current["skip_if_standby"] = True  # never wake a sleeping drive: not a choice (see get_smart_schedule)
    current["scrub_interval"] = scrub_int
    current["scrub_day"] = max(1, min(31, int(cfg.get("scrub_day", current.get("scrub_day", 1)))))
    current["scrub_hour"] = max(0, min(23, int(cfg.get("scrub_hour", current.get("scrub_hour", 4)))))

    if "last_short_run" in cfg:
        current["last_short_run"] = float(cfg["last_short_run"])
    if "last_extended_run" in cfg:
        current["last_extended_run"] = float(cfg["last_extended_run"])
    if "last_scrub_run" in cfg:
        current["last_scrub_run"] = float(cfg["last_scrub_run"])
    # the per-drive notes (which drive had its monthly short test, which owes a long one): dropped
    # here before, so the monthly short test ran every hour and an owed long test never ran (B13)
    for key in PER_DRIVE_NOTES:
        if key in cfg:
            current[key] = _drive_times(cfg[key])

    atomic_write_json(SMART_SCHEDULE_FILE, current)
    return current


_LAST_AI_RETENTION = {"at": 0.0}


def _run_ai_retention(now: float) -> None:
    """Hourly: delete AI conversations older than their person's time (AI-20, kibcv-a)."""
    if now - _LAST_AI_RETENTION["at"] < 3600:
        return
    _LAST_AI_RETENTION["at"] = now
    try:
        from backend.services import kib_person

        # each person's own time, 90 days unless they chose, never past the household's year (kibcv-a)
        n = kib_person.purge_old_chats()
        if n:
            logger.info(f"[Scheduler] Deleted {n} AI conversation(s) past their person's time.")
    except Exception as e:
        logger.warning(f"[Scheduler] AI conversation retention failed: {e}")


def on_its_own(name: str, fn: Any, *args: Any) -> bool:
    """Runs fn in its own thread unless the last run of this job is still going: a server that is
    slow or offline (Frigate, the cloud, a mail server) can't hold up snapshots and SMART tests,
    and a job that hangs is named in the log once it passes JOB_DEADLINE_S (NPERF-7)."""
    now = time.time()
    with _RUNNING_LOCK:
        started = _RUNNING.get(name)
        if started is not None:
            if now - started > JOB_DEADLINE_S and name not in _LATE:
                _LATE.add(name)
                logger.warning("[Scheduler] %s has been running for %d min", name, int((now - started) // 60))
            return False
        _RUNNING[name] = now

    def run() -> None:
        try:
            fn(*args)
        finally:
            with _RUNNING_LOCK:
                _RUNNING.pop(name, None)
                _LATE.discard(name)

    threading.Thread(target=run, daemon=True, name=f"sched-{name}").start()
    return True


def _run_digest(now: float) -> None:
    try:
        from backend.services.notifications import send_digest_if_due

        send_digest_if_due(now)
    except Exception as e:
        logger.warning("[Scheduler] Notification digest failed: %s", e)
    try:
        from backend.services import notif_held

        notif_held.flush(now)  # what waited for someone's quiet time or daily summary
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, sqlite3.Error) as e:
        logger.warning("[Scheduler] Held alerts failed: %s", e)


def _run_two_way_sync() -> None:
    try:
        from backend.services import two_way_sync

        two_way_sync.run_due()
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Two-way sync failed: %s", e)


def _run_frigate() -> None:
    try:
        from backend.services import frigate_events

        frigate_events.tick()  # camera detections as alerts (COMP-11); nothing to do when off
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Frigate events failed: %s", e)


def _run_calendar_reminders(now: float) -> None:
    """Calendar reminders that are due go to their owners (calendar_reminders.tick: the calendar
    file in DATA_DIR is read only once one is due or after a change, so no drive wakes)."""
    try:
        from backend.services import calendar_reminders

        calendar_reminders.tick(now)
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Calendar reminders failed: %s", e)


CALENDAR_LINKS_EVERY_SECS = 900
_CALENDAR_LINKS = {"at": 0.0}


def _maybe_refresh_calendar_links(now: float) -> None:
    """Calendar's subscribed links, every 15 minutes, in a thread of its own (an outside server that
    is slow holds up nothing else): each link is read again 6 hours after it was last tried, one at
    a time (calendar_feeds.refresh_due; the calendar file is on the system disk)."""
    if now - _CALENDAR_LINKS["at"] < CALENDAR_LINKS_EVERY_SECS:
        return
    _CALENDAR_LINKS["at"] = now
    on_its_own("calendar links", _run_calendar_links, now)


_PAPERS_MAIL = {"at": 0.0}


def _maybe_papers_mail(now: float) -> None:
    """Papers' mailboxes (later-papers), looked at once a minute in a thread of their own: each is
    read when its own minutes have passed (papers_mail.tick); nothing while nobody added one."""
    if now - _PAPERS_MAIL["at"] < 55:
        return
    _PAPERS_MAIL["at"] = now
    on_its_own("papers mail", _run_papers_mail, now)


def _run_papers_mail(now: float) -> None:
    try:
        from backend.services import papers_mail

        papers_mail.tick(now)
    except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error) as e:
        logger.warning("[Scheduler] Papers mail failed: %s", e)


_FRIENDS_CALENDARS = {"at": 0.0}


def _maybe_friends_calendars(now: float) -> None:
    """Calendars shared with friends' boxes (ADR 0028 F8), once a minute in a thread of its own while
    Friends' Kiboto is on: friends' boxes are told what changed here, and what they share is read
    when they said it changed, or every 15 minutes (fed_calendar.tick)."""
    if now - _FRIENDS_CALENDARS["at"] < 55:
        return
    _FRIENDS_CALENDARS["at"] = now
    from backend.services import peer_link

    if peer_link.friends_enabled():
        on_its_own("friends' calendars", _run_friends_calendars, now)


def _run_friends_calendars(now: float) -> None:
    try:
        from backend.services import fed_calendar

        fed_calendar.tick(now)
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Friends' calendars failed: %s", e)


_FRIENDS_FOLDERS = {"at": 0.0}


def _maybe_friends_folders(now: float) -> None:
    """Folders shared with friends' boxes (ADR 0028 F6), once a minute in a thread of its own while
    Friends' Kiboto is on: friends' boxes are told what changed here, and what they share is read when
    they said it changed, or every 15 minutes (fed_folders_in.tick)."""
    if now - _FRIENDS_FOLDERS["at"] < 55:
        return
    _FRIENDS_FOLDERS["at"] = now
    from backend.services import peer_link

    if peer_link.friends_enabled():
        on_its_own("friends' folders", _run_friends_folders, now)


def _run_friends_folders(now: float) -> None:
    try:
        from backend.services import fed_folders_in

        fed_folders_in.tick(now)
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Friends' folders failed: %s", e)
    try:
        from backend.services import fed_folders_sync

        fed_folders_sync.tick(now)  # friends' folders kept in step here (F7), each due run as a job
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Keeping friends' folders in step failed: %s", e)


_FRIENDS_ALBUMS = {"at": 0.0}


def _maybe_friends_albums(now: float) -> None:
    """Albums shared with friends' boxes (ADR 0028 F9), once a minute in a thread of its own while
    Friends' Kiboto is on: friends' boxes are told what changed here, and what they share is read when
    they said it changed, or every 15 minutes (fed_albums_in.tick)."""
    if now - _FRIENDS_ALBUMS["at"] < 55:
        return
    _FRIENDS_ALBUMS["at"] = now
    from backend.services import peer_link

    if peer_link.friends_enabled():
        on_its_own("friends' albums", _run_friends_albums, now)


_PHOTO_RULES = {"at": 0.0}


def _maybe_photo_rules(now: float) -> None:
    """People's photo rules (Photo settings › Bursts and rules) on their new photos, every 5 minutes in a
    thread of its own, only while someone has a rule (photo_rules.tick: from Kib's index alone)."""
    from backend.services import photo_rule_store, photo_rules

    if now - _PHOTO_RULES["at"] < photo_rules.RUN_EVERY_S:
        return
    _PHOTO_RULES["at"] = now
    if photo_rule_store.people_with_rules():
        on_its_own("photo rules", photo_rules.tick)


def _run_friends_albums(now: float) -> None:
    try:
        from backend.services import fed_albums_in

        fed_albums_in.tick(now)
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Friends' albums failed: %s", e)


def _run_calendar_links(now: float) -> None:
    try:
        from backend.services import calendar_feeds

        calendar_feeds.refresh_due(now)
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Calendar links failed: %s", e)


def _run_alert_retries(now: float) -> None:
    """Alerts that could not be sent are tried again (REL-22)."""
    try:
        from backend.services.notifications import retry_outbox

        retry_outbox(now)
    except Exception as e:
        logger.warning("[Scheduler] Alert retries failed: %s", e)


def _run_replication(now: float) -> None:
    """Replication jobs on their schedule (REL-5)."""
    try:
        from backend.services.replication_engine import get_replication_engine

        get_replication_engine().run_due(now)
    except Exception as e:
        logger.warning("[Scheduler] Replication schedules failed: %s", e)


def _run_vm_plans(now: float) -> None:
    """Scheduled machine backups (ADR 0015)."""
    try:
        from backend.services import vm_backup_plans

        vm_backup_plans.run_due(now)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Scheduler] Machine backup plans failed: %s", e)


def _run_pool_checks(now: float) -> None:
    """Degraded pools, disks, scrub errors and full pools (REL-11), and the weekly report."""
    try:
        from backend.services import pool_alerts

        pool_alerts.check_and_alert(now)
        pool_alerts.send_weekly_if_due(now)
    except Exception as e:
        logger.warning("[Scheduler] Pool health check failed: %s", e)
    try:
        from backend.services import protection_jobs

        protection_jobs.run_scrubs_due(now)  # monthly scrubs where Kiboto owns the pools (REL-12)
    except Exception as e:
        logger.warning("[Scheduler] Monthly scrub failed: %s", e)
    try:
        from backend.services import snapraid_pools

        snapraid_pools.tick(now)  # media pools: the nightly sync, the weekly scrub, held syncs told (mkt-v)
    except (OSError, ValueError, RuntimeError, LookupError) as e:
        logger.warning("[Scheduler] Media pools failed: %s", e)


def _run_drive_notes(now: float) -> None:
    """A drive's warranty about to end (once), a drive gone missing or a new one, and the monthly
    drive report when turned on."""
    try:
        from backend.services import drive_alerts, drive_digest

        drive_alerts.check_warranties(now)
        drive_digest.send_monthly_if_due(now)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error) as e:
        logger.warning("[Scheduler] Drive notes failed: %s", e)
    try:
        from backend.services import drive_alerts

        drive_alerts.check_drive_list(now)  # a drive gone missing, or a new one (never wakes one)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Drive list check failed: %s", e)
    try:
        from backend.services import spare_copy

        spare_copy.tick(now)  # copies to a spare: their end, the weekly offer, a copy by itself when set
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as e:
        logger.warning("[Scheduler] Copy to the spare failed: %s", e)


def _run_usb_disks() -> None:
    """A newly plugged-in USB disk is offered for a backup or a photo import (FEAT-07), and
    two-way cloud syncs run when due (FEAT-06)."""
    try:
        from backend.services import usb_copy

        usb_copy.tick()
    except (OSError, ValueError, KeyError, LookupError, RuntimeError) as e:
        logger.warning("[Scheduler] USB disk check failed: %s", e)
    try:
        from backend.services import two_way_sync

        if any(p.get("state") == "active" for p in two_way_sync.list_pairs()):
            on_its_own("two-way sync", _run_two_way_sync)
    except (OSError, ValueError, RuntimeError):
        on_its_own("two-way sync", _run_two_way_sync)
    try:
        from backend.services import frigate_events

        if frigate_events.settings().get("enabled"):
            on_its_own("Frigate", _run_frigate)
    except (OSError, ValueError, RuntimeError):
        on_its_own("Frigate", _run_frigate)


def _run_upload_sweep(now: float) -> None:
    """What unfinished uploads left in shares goes, at most once an hour (NARC-9)."""
    try:
        from backend.services import upload_staging

        upload_staging.sweep(now)
    except (OSError, ValueError) as e:
        logger.warning("[Scheduler] Upload clean-up failed: %s", e)


def _run_media_sweep(now: float) -> None:
    """Turned photos' undo copies past their ten minutes (photo_rotate.sweep keeps its own pace), and
    HLS segment folders no live session owns (left by a restart mid-film). The first look after a
    start does both, and once after the upgrade forgets names inside encrypted folders that older
    versions kept (encrypted_traces)."""
    try:
        from backend.services import encrypted_traces, hls, photo_rotate

        photo_rotate.sweep(now)
        hls.clear_leftovers()
        encrypted_traces.forget_once()
    except OSError as e:
        logger.warning("[Scheduler] Media clean-up failed: %s", e)


def _run_intros(now: float) -> None:
    """Skip intro: one season's episodes compared at night while their drives are awake
    (video_intros; on unless an administrator turned it off, and only where fpcalc may run)."""
    try:
        from backend.services import video_intros

        if video_intros.due():
            on_its_own("intros", video_intros.tick, now)
    except (OSError, ValueError) as e:
        logger.warning("[Scheduler] Finding intros failed: %s", e)


def _run_tv_sync(now: float) -> None:
    """Watched and where each person stopped, kept the same in Kiboto and Jellyfin every few minutes
    while Kiboto is connected to it (jellyfin_watch; a sleeping drive's videos wait)."""
    try:
        from backend.services import jellyfin_watch

        if jellyfin_watch.due(now):
            on_its_own("TV watch state", jellyfin_watch.sync_all, now)
    except (OSError, ValueError) as e:
        logger.warning("[Scheduler] TV watch state failed: %s", e)


def _run_music_accounts(now: float) -> None:
    """The Navidrome accounts of the people who use Music on your phone, in line every hour while
    Kiboto is connected to it (navidrome_phone); and the library of Kiboto's own music server,
    scanned every hour while it is on (music_phones), with its kept conversions trimmed to their cap."""
    try:
        from backend.services import navidrome_phone

        if navidrome_phone.due(now):
            on_its_own("Music accounts", navidrome_phone.tick, now)
        from backend.services import music_phones

        if music_phones.due(now):
            on_its_own("Music library", music_phones.tick, now)
            from backend.services import music_stream

            on_its_own("Music conversions", music_stream.trim_conversions)
    except (OSError, ValueError) as e:
        logger.warning("[Scheduler] Music accounts failed: %s", e)


def _run_family_signin() -> None:
    """Check Pocket ID rights once a minute, off the scheduler thread and never in parallel."""
    from backend.services import family_signin

    if family_signin.config().get("enabled"):
        on_its_own("Pocket ID access", family_signin.reconcile)


def _run_desktop_sync_rights(now: float) -> None:
    """Each person's Syncthing computers keep only folders the person may still change, every hour
    while Kiboto is connected to Syncthing (desktop_sync; a change to people's rights goes sooner)."""
    try:
        from backend.services import desktop_sync

        if desktop_sync.due(now):
            on_its_own("Desktop sync rights", desktop_sync.tick, now)
    except (OSError, ValueError) as e:
        logger.warning("[Scheduler] Desktop sync rights failed: %s", e)


_LAST_ROUTE_CHECK = {"at": 0.0}
ROUTE_CHECK_S = 600


def _check_tailscale_routes() -> None:
    try:
        from backend.hardware.net import tailscale

        tailscale.guard_routes_now()
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Scheduler] Tailscale route check failed: %s", e)


def _run_weakness_feed(now: float) -> None:
    """Once a day, and only when turned on: the public list of weaknesses under attack."""
    from backend.services import weakness_feed

    if weakness_feed.due(now):
        weakness_feed.refresh(now)


def _run_user_scripts(now: float) -> None:
    """An administrator's own scripts that are due this minute (off unless turned on)."""
    try:
        from backend.services import user_scripts

        user_scripts.run_due(now)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Scheduler] Scheduled scripts failed: %s", e)


def _run_ha(now: float) -> None:
    """The second NAS of a pair fetches the first one's people and settings once a night (none by default)."""
    try:
        from backend.services import ha_state, ha_takeover

        ha_state.run_due(now)
        ha_state.say_if_stale(now)  # a copy that has not been fetched for days is said, once a day
        ha_takeover.watch(now)  # a first NAS asks its second one now and then whether it took over
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Scheduler] High availability failed: %s", e)


def _run_tiering(now: float) -> None:
    """Old files of the folders that have tiering on move to the slow pool at night (none by default)."""
    try:
        from backend.services import tiering

        tiering.run_due(now)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Scheduler] Data tiering failed: %s", e)


def _run_smb_hours() -> None:
    """Network accounts follow their sign-in hours and "must change password" (OS9-FILESMEDIA-7)."""
    try:
        from backend.services import smb_hours

        smb_hours.apply()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Scheduler] Network accounts for sign-in hours failed: %s", e)


def _run_route_check(now: float) -> None:
    """Every 10 minutes: a route another device offers over the NAS's own network is not accepted
    (it would cut the NAS off). It used to run inside every status read (SET-16 stage 2)."""
    if now - _LAST_ROUTE_CHECK["at"] < ROUTE_CHECK_S:
        return
    _LAST_ROUTE_CHECK["at"] = now
    on_its_own("Tailscale routes", _check_tailscale_routes)


def until_next_look(now: float | None = None) -> float:
    """Seconds until the scheduler looks again: once a minute, half a second after the minute
    begins. Waiting a fixed 60 seconds after each look drifts by the time a look takes, and now
    and then a whole minute is never looked at."""
    now = time.time() if now is None else now
    return 60.5 - now % 60.0


OPPORTUNISTIC_SMART_INTERVAL_SECS = 30 * 86400
_OPP_SMART_CHECK = {"at": 0.0}


def _opportunistic_short_smart(cfg: dict[str, Any], now: float) -> list[str]:
    """Run a standby-safe short SMART test on already-awake drives that haven't been tested in 30 days.
    Sleeping drives are never woken (skip_if_standby=True). Checked at most once per hour."""
    if now - _OPP_SMART_CHECK["at"] < 3600:
        return []
    _OPP_SMART_CHECK["at"] = now
    if read_unraid_status().get("parity_check_running"):
        return []
    per_disk = dict(cfg.get("last_short_by_disk") or {})
    started: list[str] = []
    for d in _discover_disks():
        dev = str(d.get("dev") or "")
        if not dev:
            continue
        if now - float(per_disk.get(dev) or 0.0) < OPPORTUNISTIC_SMART_INTERVAL_SECS:
            continue
        res = run_disk_smart_test(dev, "short", skip_if_standby=True)
        if not isinstance(res, dict) or res.get("skipped"):
            continue  # asleep: never woken for it, tried again in an hour
        # run_disk_smart_test answers {"success": ...}; reading a "status" it never sets meant no
        # test was ever noted, so every awake drive got a short test every hour and a spinning
        # one could not sleep. A drive that refuses the test waits its 30 days too.
        per_disk[dev] = now
        if res.get("success") is True:
            started.append(dev)
    if per_disk != dict(cfg.get("last_short_by_disk") or {}):
        cfg["last_short_by_disk"] = per_disk
        save_smart_schedule(cfg)
    return started


LONG_OWED_FOR_SECS = 30 * 86400  # the next monthly test takes over after that
_LONG_CATCH_UP = {"at": 0.0}


def _owed_long_tests(cfg: dict[str, Any], results: dict[str, Any], now: float) -> None:
    """The drives the scheduled long test skipped because they slept (B13): owed until they are awake."""
    owed = {
        dev: when for dev, when in dict(cfg.get("long_owed") or {}).items() if now - float(when) < LONG_OWED_FOR_SECS
    }
    for dev, res in results.items():
        if isinstance(res, dict) and res.get("skipped"):
            owed.setdefault(dev, now)
        else:
            owed.pop(dev, None)
    cfg["long_owed"] = owed


def _catch_up_long_smart(cfg: dict[str, Any], now: float) -> list[str]:
    """A long SMART test that was skipped because the drive slept runs the first time the drive is
    awake (B13): never woken for it (skip_if_standby), not during a parity check, checked at most once
    an hour. A drive that does not wake within 30 days waits for the next monthly test."""
    owed = {
        dev: when for dev, when in dict(cfg.get("long_owed") or {}).items() if now - float(when) < LONG_OWED_FOR_SECS
    }
    if not owed and not cfg.get("long_owed"):
        return []
    if now - _LONG_CATCH_UP["at"] < 3600:
        return []
    _LONG_CATCH_UP["at"] = now
    if read_unraid_status().get("parity_check_running"):
        return []
    started = []
    for dev in list(owed):
        res = run_disk_smart_test(dev, "long", skip_if_standby=True)
        if isinstance(res, dict) and res.get("skipped"):
            continue  # still asleep: tried again in an hour
        owed.pop(dev)
        if isinstance(res, dict) and res.get("success"):
            started.append(dev)
    cfg["long_owed"] = owed
    save_smart_schedule(cfg)
    if started:
        add_event(
            "info",
            "Scheduled Task",
            f"Owed SMART extended tests started on {len(started)} disk(s) now awake.",
            event_text("sched_long_caught_up", n=len(started)),
        )
    return started


def _maybe_run_long_smart(cfg: dict[str, Any], t: time.struct_time, now: float, skip_standby: bool) -> None:
    """The monthly long SMART test, and the ones owed to drives that slept through it (B13)."""
    ext_interval = cfg.get("extended_test_interval", "monthly")
    ext_day = run_day("monthly", cfg.get("extended_test_day", 15))
    ext_hour = int(cfg.get("extended_test_hour", 3))
    last_ext = float(cfg.get("last_extended_run", 0))

    should_run_ext = False
    if ext_interval != "disabled" and (now - last_ext > 86400):
        if ext_interval == "monthly" and t.tm_mday == ext_day and t.tm_hour == ext_hour:
            should_run_ext = True

    if should_run_ext:
        unraid = read_unraid_status()
        if not unraid.get("parity_check_running"):
            logger.info("[Scheduler] Starting scheduled SMART extended tests")
            cfg["last_extended_run"] = now
            save_smart_schedule(cfg)

            disks = _discover_disks()
            results = {d["dev"]: run_disk_smart_test(d["dev"], "long", skip_if_standby=skip_standby) for d in disks}
            _owed_long_tests(cfg, results, now)
            save_smart_schedule(cfg)
            add_event(
                "info",
                "Scheduled Task",
                f"Scheduled SMART extended tests started for {len(disks)} disks (sleeping disks preserved: {skip_standby}).",
                event_text("sched_long_asleep" if skip_standby else "sched_long", n=len(disks)),
            )

    elif ext_interval != "disabled":
        _catch_up_long_smart(cfg, now)


CONSOLE_EVERY_SECS = 900
_CONSOLE = {"at": 0.0}


def _maybe_refresh_console(now: float) -> None:
    if now - _CONSOLE["at"] < CONSOLE_EVERY_SECS:
        return
    _CONSOLE["at"] = now
    try:
        from backend.services import console_screen

        console_screen.refresh()
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Scheduler] the console's banner was not refreshed", exc_info=True)


def _watch_apps() -> None:
    """Apps that crashed, keep restarting or fail their health check, and Docker not answering."""
    try:
        from backend.services import app_watch

        app_watch.look()
    except (OSError, ValueError, RuntimeError, KeyError):
        logger.debug("[Scheduler] app watch failed", exc_info=True)


DATA_SPACE_EVERY_SECS = 600
_DATA_SPACE = {"at": 0.0}


def _maybe_watch_data_space(now: float) -> None:
    """The disk with Kiboto's data, every ten minutes (data_health.watch_data_dir_space)."""
    if now - _DATA_SPACE["at"] < DATA_SPACE_EVERY_SECS:
        return
    _DATA_SPACE["at"] = now
    try:
        from backend.services import data_health

        data_health.watch_data_dir_space()
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] data disk space check failed", exc_info=True)


SYSTEM_DISK = {"at": 0.0}


def _maybe_clean_system_disk(now: float) -> None:
    """Kiboto OS: every ten minutes, whether its system disk is so full that the clean-up runs by
    itself (system_disk_care.tick), in a thread of its own (a deleted copy frees its room slowly)."""
    if now - SYSTEM_DISK["at"] < DATA_SPACE_EVERY_SECS or not _managed_host():
        return
    SYSTEM_DISK["at"] = now
    on_its_own("system disk", _clean_system_disk)


def _clean_system_disk() -> None:
    from backend.door import DoorError
    from backend.services import system_disk_care, system_disks

    try:
        system_disks.tick()
    except (OSError, ValueError, RuntimeError, DoorError):  # tried again in ten minutes
        logger.warning("[System disk] the two disks were not looked at", exc_info=True)
    try:
        system_disk_care.tick()
    except (OSError, ValueError, RuntimeError, DoorError):  # tried again in ten minutes
        logger.warning("[System disk] the clean-up by itself did not run", exc_info=True)


def _maybe_run_weakness_feed(now: float) -> None:
    try:
        from backend.services import weakness_feed

        if weakness_feed.due(now):
            on_its_own("weakness feed", _run_weakness_feed, now)
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] weakness feed due check failed", exc_info=True)


def _maybe_scan_apps(now: float) -> None:
    """The app image scan's minute (app_scan.tick): new images under apps, the daily database update."""
    try:
        from backend.services import app_scan

        app_scan.tick(now)
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] app image scan look failed", exc_info=True)


def _run_watchers(now: float) -> None:
    """The looks that only tell: the weakness feed, the data disk's room, apps that need a look;
    and the Recycle Bins' daily pass."""
    _maybe_run_weakness_feed(now)
    _maybe_scan_apps(now)
    _maybe_watch_data_space(now)
    _maybe_clean_system_disk(now)
    _watch_apps()
    _maybe_sweep_bins(now)
    _maybe_warn_quotas(now)
    _maybe_watch_security(now)
    _maybe_check_app_updates(now)
    _maybe_clean_app_images(now)
    _maybe_watch_door(now)
    _maybe_cover_new_drives(now)
    _maybe_remind_kept_copies(now)
    _maybe_rekey_friends(now)
    _maybe_look_at_boxes(now)
    _maybe_sync_headscale(now)


BOXES_LOOK = {"at": 0.0}


def _maybe_look_at_boxes(now: float) -> None:
    """Every 5 minutes while Manage several boxes is on (ADR 0030 M2): the household's other boxes are
    asked how they are (read-only), in a thread of its own (a box that does not answer takes 10 s)."""
    from backend.services import boxes_console, peer_link

    if now - BOXES_LOOK["at"] < boxes_console.POLL_SECS or not peer_link.boxes_enabled():
        return
    BOXES_LOOK["at"] = now
    on_its_own("other boxes", boxes_console.poll_all, now)


_HEADSCALE = {"at": 0.0}


def _maybe_sync_headscale(now: float) -> None:
    """At start, then every 15 minutes: the own remote access server's people and access rules match
    Kiboto's (apps come and go too; ADR 0029 H4). Nothing while it is off. A copy of the server that a
    settings restore brought back is put in place first (H5), on or off."""
    from backend.services import headscale_copy, headscale_devices, headscale_state

    if headscale_copy.restore_waiting():
        on_its_own("remote access server copy", _headscale_copy_back)
        return
    if now - _HEADSCALE["at"] < headscale_devices.SYNC_EVERY_SECS or not headscale_state.is_on():
        return
    _HEADSCALE["at"] = now
    on_its_own("remote access server people", headscale_devices.sync_quietly)


def _headscale_copy_back() -> None:
    from backend.services import headscale_copy, headscale_server

    headscale_copy.after_restore(headscale_server.VERSION)


REKEY_LOOK_SECS = 3600
_REKEY = {"at": 0.0}


def _maybe_rekey_friends(now: float) -> None:
    """Once an hour: boxes not yet told of this box's new key are told, and links to other boxes
    whose day key is a day old get a new one (Friends' Kiboto, ADR 0028; nothing while it is off)."""
    if now - _REKEY["at"] < REKEY_LOOK_SECS:
        return
    _REKEY["at"] = now
    from backend.services import peer_link

    if peer_link.enabled():
        on_its_own("friends' day keys", _friends_hourly, now)


def _friends_hourly(now: float) -> None:
    """The day keys, then friends' tunnels and Headscale tags nothing holds any more (F3), then friends'
    backups (F4)."""
    from backend.services import federation, peer_link

    peer_link.hourly(now)
    federation.tidy()
    federation.backups_hourly(now)


KEPT_COPIES_EVERY_SECS = 86400
_KEPT_COPIES = {"at": 0.0}


def _maybe_remind_kept_copies(now: float) -> None:
    """Once a day: administrators hear about kept copies a week old, then monthly (kept_copies.remind;
    it reads only Kiboto's own list, no drive is woken, and nothing is deleted)."""
    if now - _KEPT_COPIES["at"] < KEPT_COPIES_EVERY_SECS:
        return
    _KEPT_COPIES["at"] = now
    try:
        from backend.services import kept_copies

        kept_copies.remind(now)
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] kept copies reminder failed", exc_info=True)


BIN_SWEEP_EVERY_SECS = 86400
_BIN_SWEEP = {"at": 0.0, "running": False}


def _maybe_sweep_bins(now: float) -> None:
    """Once a day, in a thread of its own (removing a large folder takes a while): the Recycle
    Bins of awake disks lose what they should no longer keep (recycle_bin.sweep)."""
    if _BIN_SWEEP["running"] or now - _BIN_SWEEP["at"] < BIN_SWEEP_EVERY_SECS:
        return
    _BIN_SWEEP["at"], _BIN_SWEEP["running"] = now, True

    def run() -> None:
        try:
            from backend.hardware.pal_storage import get_storage_platform
            from backend.services import recycle_bin

            folders = [str(s.mountpoint) for s in get_storage_platform().list_shares() if s.mountpoint]
            recycle_bin.sweep(folders)
        except (OSError, ValueError, RuntimeError):
            logger.debug("[Scheduler] Recycle Bin sweep failed", exc_info=True)
        finally:
            _BIN_SWEEP["running"] = False

    threading.Thread(target=run, daemon=True, name="recycle-bin-sweep").start()


APP_UPDATES_EVERY_SECS = 86400
_APP_UPDATES = {"at": 0.0, "running": False}


NEW_DRIVES_EVERY_SECS = 600
_NEW_DRIVES = {"at": 0.0}


def _maybe_cover_new_drives(now: float) -> None:
    """Every ten minutes: a drive added since the sleep timers were set gets one (B15)."""
    if now - _NEW_DRIVES["at"] < NEW_DRIVES_EVERY_SECS:
        return
    _NEW_DRIVES["at"] = now
    try:
        from backend.services import drive_sleep

        drive_sleep.cover_new()
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] new drives' sleep timers failed", exc_info=True)


def _managed_host() -> bool:
    from backend import runtime

    return runtime.managed_host()


def _maybe_watch_door(now: float) -> None:
    """Kiboto OS: the root service is watched; a long silence is an alert (D3)."""
    try:
        from backend.services import door_watch

        door_watch.check(now)
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] root service check failed", exc_info=True)


def _maybe_check_app_updates(now: float) -> None:
    """Once a day, in a thread of its own (it asks each image's registry): new versions of the apps
    are told about or installed, each app as chosen, and ways back past their days go (E2, E3).
    The household may choose the hour (App Center → Settings); else every 24 hours from the start."""
    from backend.services.app_center_settings import daily_look_due

    if _APP_UPDATES["running"] or not daily_look_due(now, _APP_UPDATES["at"], APP_UPDATES_EVERY_SECS):
        return
    _APP_UPDATES["at"], _APP_UPDATES["running"] = now, True

    def run() -> None:
        try:
            from backend.services import app_updates, app_way_back

            app_way_back.expire()
            app_updates.daily()
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            logger.debug("[Scheduler] app update check failed", exc_info=True)
        finally:
            _APP_UPDATES["running"] = False

    threading.Thread(target=run, daemon=True, name="app-updates").start()


_APP_IMAGES = {"at": 0.0}


def _apps_disk_asleep() -> bool:
    """Whether the apps' drive is known to be asleep (apps_disk.asleep, asked without waking it)."""
    from backend.services import apps_disk

    return apps_disk.asleep()


def _maybe_clean_app_images(now: float) -> None:
    """At 04:00 every day or on Sundays, as chosen in App Center → Settings (off until then): the
    images no app uses are deleted, as "Free up space…" does, but only while the apps' drive is
    already awake; a sleeping one is left for the next day."""
    from backend.services.app_center_prefs import cleanup_due

    if not cleanup_due(now, _APP_IMAGES["at"]):
        return
    _APP_IMAGES["at"] = now
    try:
        if _apps_disk_asleep():
            logger.info("[Scheduler] the apps' drive sleeps: unused images are left for the next time")
            return
        from backend.services.docker_cleanup import start_prune_job

        start_prune_job(prune_images=True, all_images=True, prune_networks=False, prune_build_cache=False)
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] cleanup of unused images failed", exc_info=True)


SECURITY_WATCH_EVERY_SECS = 3600
_SECURITY_WATCH = {"at": 0.0}


def _maybe_watch_security(now: float) -> None:
    """Every hour on a machine set up for Kiboto: Debian's daily install of security fixes that
    failed, and fixes that wait for a restart, each told once (security_updates.watch)."""
    if now - _SECURITY_WATCH["at"] < SECURITY_WATCH_EVERY_SECS:
        return
    _SECURITY_WATCH["at"] = now
    try:
        from backend import runtime

        if not runtime.managed_host():
            return
        from backend.services import security_updates

        security_updates.watch()
    except (OSError, ValueError, RuntimeError):
        logger.debug("[Scheduler] security updates watch failed", exc_info=True)


QUOTA_CHECK_EVERY_SECS = 86400
_QUOTA_CHECK = {"at": 0.0, "running": False}


def _maybe_warn_quotas(now: float) -> None:
    """Once a day, in a thread of its own (it adds up the size of each home): people near their
    quota hear it, and so do the administrators (user_spaces.warn_near_full)."""
    if _QUOTA_CHECK["running"] or now - _QUOTA_CHECK["at"] < QUOTA_CHECK_EVERY_SECS:
        return
    _QUOTA_CHECK["at"], _QUOTA_CHECK["running"] = now, True

    def run() -> None:
        try:
            from backend.services import user_spaces

            user_spaces.warn_near_full()
        except (OSError, ValueError, RuntimeError):
            logger.debug("[Scheduler] quota check failed", exc_info=True)
        finally:
            _QUOTA_CHECK["running"] = False

    threading.Thread(target=run, daemon=True, name="quota-check").start()


def _run_scheduled_tasks():
    logger.info("[Scheduler] System background scheduler started.")
    from backend.services.supervisor import beat

    first = True
    while not _SCHEDULER_STOP_EVENT.is_set():
        beat("TaskScheduler")
        if _SCHEDULER_STOP_EVENT.wait(until_next_look()):
            break

        now = time.time()
        t = time.localtime(now)
        _run_ai_retention(now)
        try:
            from backend.services.snapshot_service import drop_gone_schedules, run_due

            if first:  # once a start, after the first wait: the pools are mounted by then
                first = False
                drop_gone_schedules()
            run_due(now)
        except Exception as e:
            logger.warning(f"[Scheduler] Snapshot schedules failed: {e}")
        try:
            from backend.services.backup_migration import retire_replaced_jobs
            from backend.services.offsite_backup import run_due as run_offsite

            run_offsite(now)
            retire_replaced_jobs()  # a moved copy job goes off after the first good backup (NREL-19)
        except Exception as e:
            logger.warning(f"[Scheduler] Offsite backups failed: {e}")
        on_its_own("alert digest", _run_digest, now)
        _run_pool_checks(now)
        _run_drive_notes(now)
        on_its_own("alert retries", _run_alert_retries, now)
        on_its_own("calendar reminders", _run_calendar_reminders, now)
        _maybe_refresh_calendar_links(now)
        _maybe_papers_mail(now)
        _maybe_friends_calendars(now)
        _maybe_friends_folders(now)
        _maybe_friends_albums(now)
        _maybe_photo_rules(now)
        _run_replication(now)
        _run_vm_plans(now)
        _run_usb_disks()
        _run_upload_sweep(now)
        _run_media_sweep(now)
        _run_intros(now)
        _run_tv_sync(now)
        _run_music_accounts(now)
        _run_desktop_sync_rights(now)
        _run_family_signin()
        _run_route_check(now)
        _run_user_scripts(now)
        _run_smb_hours()
        _run_tiering(now)
        _run_ha(now)
        _run_watchers(now)
        _maybe_refresh_console(now)
        _maybe_run_vm_snapshots(now)  # before the SMART switch below: it is not theirs to stop (B17)
        cfg = get_smart_schedule()

        if not cfg.get("enabled", True):
            continue

        skip_standby = bool(cfg.get("skip_if_standby", True))

        # 1. Short SMART Test evaluation
        short_interval = cfg.get("short_test_interval", "monthly")
        if short_test_due(cfg, t, now):
            unraid = read_unraid_status()
            if not unraid.get("parity_check_running"):
                logger.info("[Scheduler] Starting scheduled SMART short tests")
                cfg["last_short_run"] = now
                save_smart_schedule(cfg)
                Z_STATE.last_monthly_smart = now

                disks = _discover_disks()
                for d in disks:
                    run_disk_smart_test(d["dev"], "short", skip_if_standby=skip_standby)
                add_event(
                    "info",
                    "Scheduled Task",
                    f"Scheduled SMART short tests started for {len(disks)} disks (sleeping disks preserved: {skip_standby}).",
                    event_text("sched_short_asleep" if skip_standby else "sched_short", n=len(disks)),
                )
        elif short_interval != "disabled" and skip_standby:
            _opportunistic_short_smart(cfg, now)

        # 2. Extended SMART Test evaluation
        _maybe_run_long_smart(cfg, t, now, skip_standby)

        # 3. Storage Scrub evaluation
        scrub_interval = cfg.get("scrub_interval", "disabled")
        scrub_day, scrub_hour = int(cfg.get("scrub_day", 1)), int(cfg.get("scrub_hour", 4))
        last_scrub = float(cfg.get("last_scrub_run", 0))

        should_run_scrub = False
        if scrub_interval != "disabled" and (now - last_scrub > 86400):
            if scrub_interval == "monthly" and t.tm_mday == scrub_day and t.tm_hour == scrub_hour:
                should_run_scrub = True

        if should_run_scrub:
            from backend.hardware.pal_storage import get_storage_platform

            adapter = get_storage_platform()
            caps = adapter.get_capabilities()
            if not caps.can_trigger_scrub:
                logger.info(
                    f"[Scheduler] Skipping scheduled scrub: platform {adapter.get_platform_type().value} does not permit direct scrub."
                )
            elif _managed_host():
                logger.debug("[Scheduler] Skipping legacy default-pool scrub on Kiboto OS (handled per-pool)")
            elif not adapter.is_storage_busy():
                logger.info("[Scheduler] Starting scheduled storage scrub")
                cfg["last_scrub_run"] = now
                save_smart_schedule(cfg)
                try:
                    res = adapter.trigger_scrub(pool_id="default", action="start")
                except LookupError as e:  # no such pool: said in the log, the scheduler goes on
                    logger.warning("[Scheduler] The scheduled scrub was not started: %s", e)
                    continue
                add_event(
                    "info",
                    "Scheduled Task",
                    f"Scheduled storage scrub initiated on {adapter.get_platform_type().value}: {res.get('message', 'Started')}",
                    event_text("sched_scrub", result=res.get("message", "Started")),
                )


def _maybe_run_vm_snapshots(now: float) -> None:
    try:
        from backend.services import vm_snapshots as _vm_snaps

        if _vm_snaps.has_due_schedules(now):
            _vm_snaps.run_due_schedules(now=now)
    except (OSError, RuntimeError, ValueError):
        logger.debug("[Scheduler] VM snapshot schedule tick skipped", exc_info=True)


def scheduler_daemon():
    """The task scheduler loop for the supervisor: restarted if it crashes (ARC-10)."""
    _SCHEDULER_STOP_EVENT.clear()
    _run_scheduled_tasks()


def stop_scheduler():
    _SCHEDULER_STOP_EVENT.set()
