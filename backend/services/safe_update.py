"""Safe updates of apps: the data first, the health after, and back when it does not hold up.

Every update an app gets (one container, a whole app, "Update all", the daily automatic ones):

1. its own folders are kept first: a snapshot of the share they are on when that share is on btrfs
   or ZFS (taken through the storage platform, kept as long as the way back), else the app backup
   Kiboto already makes (Backup -> App backups);
2. the new image is pulled and the container recreated (docker_updates, which keeps the old one);
3. an app that was running must then hold up: healthy by its own health check, or running without
   a restart for HEALTH_SETTLE_SECS when it has none;
4. when it does not, the old container comes back (its image digest with it), the folders are put
   back as they were, and the household is told, with the last lines of the new version's log.

After a good update the way back stays for app_way_back.WAY_BACK_DAYS, as before.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

HEALTH_SETTLE_SECS = 60.0  # no health check: running this long without a restart is "holds up"
HEALTH_TIMEOUT_SECS = 600.0  # a health check still "starting" after this long fails
POLL_SECS = 3.0
LOG_TAIL_LINES = 30
LOG_TAIL_CHARS = 1500
_FAILS = (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError)
# one update at a time, whichever way it was started (a button, Update all, the daily look)
RUN_LOCK = threading.Lock()


def _docker(method: str, path: str) -> tuple[int, Any]:
    from backend.services.container_mutator import docker_request

    return docker_request(method, path)


def inspect(cid: str) -> dict[str, Any]:
    """A container's inspect answer ({} when there is none)."""
    from backend.services.compose_synthesizer import fetch_container_raw_inspect

    info = fetch_container_raw_inspect(cid)
    return info if isinstance(info, dict) else {}


# --- holding up -----------------------------------------------------------------------------------


def _restarts(info: dict[str, Any]) -> int:
    count = info.get("RestartCount")
    return count if isinstance(count, int) else 0


def _verdict(info: dict[str, Any], base_restarts: int) -> str | None:
    """Why the container does not hold up now ("" when it is fine so far, None when healthy)."""
    state = info.get("State") or {}
    restarts = _restarts(info)
    if state.get("OOMKilled"):
        return "it ran out of memory"
    if state.get("Restarting") or restarts > base_restarts:
        return f"it keeps restarting (exit code {state.get('ExitCode')})"
    if not state.get("Running"):
        return f"it stopped (exit code {state.get('ExitCode')})"
    health = str((state.get("Health") or {}).get("Status") or "")
    if health == "unhealthy":
        return "its own health check fails"
    return None if health == "healthy" else ""


def wait_healthy(
    cid: str,
    sleep: Callable[[float], Any] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    progress: Callable[[int, int], None] | None = None,
    *,
    new_container: bool = False,
) -> tuple[bool, str]:
    """(True, "") once the container holds up; (False, why) as soon as it does not."""
    start = clock()
    base: int | None = 0 if new_container else None
    while True:
        try:
            info = inspect(cid)
        except _FAILS:
            return False, "its status could not be checked"
        if not info:
            return False, "it is gone"
        if base is None:
            base = _restarts(info)
        why = _verdict(info, base)
        if why is None:
            return True, ""
        if why:
            return False, why
        has_check = bool((info.get("State") or {}).get("Health"))
        waited = clock() - start
        if not has_check and waited >= HEALTH_SETTLE_SECS:
            return True, ""
        if has_check and waited >= HEALTH_TIMEOUT_SECS:
            return False, "its own health check did not pass in time"
        if progress and not has_check:
            progress(int(waited), int(HEALTH_SETTLE_SECS))
        sleep(POLL_SECS)


def wait_for_parts(
    targets: dict[str, str],
    report: Callable[[dict[str, dict[str, Any]]], None],
    sleep: Callable[[float], Any] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[str, str] | None:
    """Observe all replacements together after the ordered restarts. Never accept a
    pre-existing restart on a new ID. Recheck settled parts every five polls and
    always in the final round, even if another part took much longer to start."""
    start = clock()
    settled: dict[str, float] = {}
    while True:
        elapsed = clock() - start
        states: dict[str, dict[str, Any]] = {}
        due = {
            name: cid
            for name, cid in targets.items()
            if name not in settled or elapsed - settled[name] >= 5 * POLL_SECS
        }
        # Only finish after every part has passed in this same round.
        for group in (list(due), [name for name in targets if name not in due]):
            for name in group:
                try:
                    info = inspect(targets[name])
                except _FAILS:
                    return name, "its status could not be checked"
                if not info:
                    return name, "it is gone"
                why = _verdict(info, 0)
                if why:
                    return name, why
                has_check = bool((info.get("State") or {}).get("Health"))
                if why is None or (not has_check and elapsed >= HEALTH_SETTLE_SECS):
                    settled[name] = elapsed
                    continue
                settled.pop(name, None)
                if has_check and elapsed >= HEALTH_TIMEOUT_SECS:
                    return name, "its own health check did not pass in time"
                states[name] = {"state": "checking"}
                if not has_check:
                    states[name].update(elapsed=int(elapsed), duration=int(HEALTH_SETTLE_SECS))
            if states:
                break
        if not states:
            return None
        report({**{name: {"state": "checked"} for name in settled}, **states})
        sleep(POLL_SECS)


def log_tail(cid: str) -> str:
    """The last lines of a container's log, for the message that it was put back."""
    from backend.services.compose_synthesizer import get_container_logs_chunk

    try:
        lines = (get_container_logs_chunk(cid, LOG_TAIL_LINES) or {}).get("lines") or []
    except _FAILS:
        return ""
    text = "\n".join(str(line.get("msg") or "") for line in lines if isinstance(line, dict))
    return text[-LOG_TAIL_CHARS:]


def started_mark(name: str) -> tuple[str, str]:
    """Which container answers to `name` and when it started: a change means it was recreated."""
    info = inspect(name)
    return (str(info.get("Id") or ""), str((info.get("State") or {}).get("StartedAt") or ""))


def touched(name: str, before: tuple[str, str]) -> bool:
    """Whether a failed update got as far as running something on the app's folders."""
    now = started_mark(name)
    # Only a restart of the inspected original confirms an automatic rollback.
    # A different container may have taken the name before we changed anything.
    return bool(before[0]) and now[0] == before[0] and now[1] != before[1]


# the app's folders: kept first, put back on a roll-back (app_data_guard)
from backend.services.app_data_guard import drop_guard, guard_data, restore_data, settle, snapshot_folders  # noqa: E402

__all__ = ["drop_guard", "guard_data", "restore_data", "settle", "snapshot_folders"]


def tell_rolled_back(app: str, reason: str, log: str) -> None:
    """The household is told that an update was taken back, with the new version's last log lines."""
    from backend.services.notifications import alert_text, send_notification

    message = f"{app} was put back on the version it ran before: after the update {reason}."
    if log:
        message += f"\n\nThe last lines of its log:\n{log}"
    try:
        send_notification(
            title=f"{app} was put back",
            message=message,
            level="warning",
            event_type="container",
            dedup_key=f"app-update-back:{app}",
            text=alert_text(
                "app_update_rolled_back_log" if log else "app_update_rolled_back", app=app, reason=reason, log=log
            ),
        )
    except _FAILS as e:
        logger.warning("[Apps] Could not tell that %s was put back: %s", app, e)


# --- one container on its own ---------------------------------------------------------------------


def _check_not_headscale(name: str, info: dict[str, Any]) -> None:
    from backend import product

    orig_name = str(info.get("Name") or "")
    cfg = info.get("Config")
    labels = cfg.get("Labels") if isinstance(cfg, dict) else None
    if product.is_headscale(name) or product.is_headscale(orig_name, labels):
        raise ValueError("Manage the Headscale server in remote access settings.")


class RolledBack(RuntimeError):
    """The update did not hold up and was taken back; `outcome` says how."""

    def __init__(self, outcome: dict[str, Any]):
        self.outcome = outcome
        super().__init__(f"{outcome.get('app')} was put back: {outcome.get('reason')}")


def update_container_safely(
    name: str, database_ok: bool = False, reauth: Any = None, bar: Any = None
) -> dict[str, Any]:
    """One container's update with its folders kept first and its health watched after; raises
    RolledBack when it was taken back, and what update_single_container raises before. `bar`
    (update_progress.Slice) is its part of a job's bar: the copy and each step are said on it."""
    from backend.services import app_update_journal
    from backend.services.app_way_back import check_successor, remember_way_back
    from backend.services.container_mutator import admin_needed_errors
    from backend.services.docker_updates import STEP, check_database_jump, update_single_container
    from backend.services.update_progress import AppSteps

    steps = AppSteps(bar)
    info = inspect(name)
    _check_not_headscale(name, info)
    if not info.get("Id") or not info.get("Name"):
        raise ValueError(f"Could not inspect container '{name}'. Check for updates again.")
    check_database_jump(info, database_ok)
    key = str(info["Name"]).lstrip("/")  # what recreate_container notes it as
    with app_update_journal.transaction(key, [str(info["Id"])]) as update_id:
        check_successor(key)
        steps.copying()
        guard = guard_data(key, [info], progress=steps.meter)
        steps.updating(0, 1, key)  # the button can send the old id, while progress rows use names
        before = (str(info.get("Id") or ""), str((info.get("State") or {}).get("StartedAt") or ""))
        confirmed = (True,) if database_ok else ()
        said = STEP.set(steps.step)  # getting the new version, then restarting it, on the job's bar
        try:
            app_update_journal.note(key, guard=guard, app=key, update_id=update_id)
            got = update_single_container(name, True, reauth, *confirmed) or {}
        except app_update_journal.RecoveryPending:
            app_update_journal.mark_recovery(key, keep_data=True)
            settle(key, guard, False)
            raise
        except _FAILS + admin_needed_errors():
            # Process interruptions bypass automatic rollback. Leave those notes for replay.
            app_update_journal.end(key)
            failed_after(key, before, guard, steps.restoring)
            raise
        finally:
            STEP.reset(said)
        res: dict[str, Any] = got or {}
        if res.get("was_running"):
            steps.checking()
            ok, why = wait_healthy(str(res.get("new_id") or name), progress=steps.checking, new_container=True)
            if not ok:
                steps.restoring()
                raise RolledBack(_take_back(key, [res], guard, why, str(res.get("new_id") or "")))
        try:
            remember_way_back(key, [res], str(guard.get("backup_id") or ""), guard=guard, update_id=update_id)
        except _FAILS:
            app_update_journal.mark_recovery(key, keep_data=True)
            raise
        app_update_journal.end(key)
        return {**res, "outcome": "updated", "data_kept": guard.get("kind"), "skipped": guard.get("skipped") or []}


def failed_after(
    name: str, before: tuple[str, str], guard: dict[str, Any], restoring: Callable[[], None] | None = None
) -> bool:
    """An update raised: when it had already run the new version (Docker's own roll-back started
    the old one again), the folders go back too and the household is told. True when they did."""
    if not touched(name, before):
        drop_guard(guard)
        return False
    if restoring:
        restoring()
    back = restore_data(guard, [name])
    settle(name, guard, back)  # the copy made before goes once the folders are back, else it stays
    tell_rolled_back(name, "it did not start", "")
    logger.warning("[Apps] %s: the update failed after it started; folders put back: %s", name, back)
    return back


def _take_back(app: str, done: list[dict[str, Any]], guard: dict[str, Any], why: str, sick: str) -> dict[str, Any]:
    """The update did not hold up: old containers back, folders back, the household told."""
    from backend.services.app_way_back import put_back

    log = log_tail(sick) if sick else ""
    stuck = put_back(done)
    names = [str(r.get("target_name") or "") for r in done if r.get("target_name")]
    data_back = not stuck and restore_data(guard, names)
    kept = settle(app, guard, data_back)
    tell_rolled_back(app, why, log)
    return {
        "app": app,
        "outcome": "rolled_back",
        "reason": why,
        "log_tail": log,
        "stuck": stuck,
        "data_back": data_back,
        "data_kept_in": kept,
    }
