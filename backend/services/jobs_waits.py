"""Scheduled runs held back while their drives sleep (sleep_wait), as waiting rows in Jobs (jobscv-a).

A backup, a replication or another scheduled copy whose drives are asleep at its time waits and starts
at the first minute they are awake. Jobs shows each one under Waiting with that reason. For a backup and
a replication an administrator may start it at once with "Start now (wakes it)": the page asks first,
and only then does this module start the run, which reads the sleeping drives and so wakes them.

Nothing here asks a drive anything: the rows come from sleep_wait's list and the jobs' saved names.
Imported by the Jobs API, which adds the source to the list.
"""

from collections.abc import Callable
from threading import Thread
from typing import Any

from backend.config import logger
from backend.services.jobs import SOURCES, Job

# key kind -> (job kind shown in Jobs, title key, English title)
_TITLES: dict[str, tuple[str, str, str]] = {
    "backup": ("backup", "jobs.w.backup", "Back up “{name}”"),
    "replication": ("replication", "jobs.w.replication", "Copy “{name}” to its replica"),
    "offsite": ("backup", "jobs.w.offsite", "Off-site backup “{name}”"),
    "offsite-check": ("backup", "jobs.w.offsite_check", "Check the off-site backup “{name}”"),
    "offsite-drill": ("backup", "jobs.w.offsite_check", "Check the off-site backup “{name}”"),
    "vm_plan": ("vm_backup", "jobs.w.vm_plan", "Back up virtual machines: “{name}”"),
    "vm_snap": ("rollback", "jobs.w.vm_snap", "Snapshot of the virtual machine “{name}”"),
    "tiering": ("mover", "jobs.w.tiering", "Move files of “{name}” between fast and slow drives"),
}
# who may start one now: the scopes the app's own "Run now" asks for
START_SCOPES: dict[str, tuple[str, ...]] = {
    "backup": ("backup:write", "backup:manage", "system:config"),
    "replication": ("storage:admin",),
}


def _name_of(kind: str, raw_id: str) -> str:
    """The run's own name as its app saved it, or its id when it can't be read."""
    try:
        if kind == "backup":
            from backend.services.backup_engine import get_backup_jobs

            return next((str(j.get("name")) for j in get_backup_jobs() if j.get("id") == raw_id), raw_id)
        if kind == "replication":
            from backend.services.replication_engine import get_replication_engine

            job = get_replication_engine().get_job(raw_id) or {}
            return str(job.get("name") or raw_id)
        if kind.startswith("offsite"):
            from backend.services.offsite_backup import list_repos

            return next((str(r.get("name") or raw_id) for r in list_repos() if r.get("id") == raw_id), raw_id)
        if kind == "vm_plan":
            from backend.services.vm_backup_plans import get_plan

            return str((get_plan(raw_id) or {}).get("name") or raw_id)
        if kind == "tiering":
            from backend.services.tiering import folders

            return next((str(f.get("name")) for f in folders() if f.get("id") == raw_id), raw_id)
    except (ImportError, OSError, ValueError, RuntimeError, AttributeError):
        logger.debug("[Jobs] no name for the waiting %s %s", kind, raw_id, exc_info=True)
    return raw_id


def waiting() -> list[Job]:
    """The runs owed to sleeping drives, as queued system jobs (administrators see them)."""
    from backend.services import sleep_wait

    out = []
    for key in sleep_wait.waiting_keys():
        kind, _, raw_id = key.partition(":")
        job_kind, title_id, words = _TITLES.get(kind, ("backup", "", "Scheduled work"))
        name = _name_of(kind, raw_id)
        out.append(
            Job(
                id=f"wait:{key}",
                kind=job_kind,
                title=words.format(name=name),
                title_id=title_id,
                title_params={"name": name},
                status="queued",
                wait="drive_asleep",
                can_start_now=kind in START_SCOPES,
            )
        )
    return out


def scopes_for(key: str) -> tuple[str, ...]:
    """The scopes that may start this waiting run now (none: it can't be started from Jobs)."""
    return START_SCOPES.get(key.partition(":")[0], ())


def _start_backup(raw_id: str) -> bool:
    from backend.services.backup_engine import execute_backup_job, get_backup_jobs, is_job_running

    if not any(j.get("id") == raw_id for j in get_backup_jobs()) or is_job_running(raw_id):
        return False

    def run() -> None:
        try:
            execute_backup_job(raw_id)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as e:
            # the run reports its own result; a crash is only logged
            logger.error("[Jobs] The backup started from Jobs failed: %s", e)

    Thread(target=run, daemon=True, name=f"BackupJob-{raw_id}").start()
    return True


def _start_replication(raw_id: str) -> bool:
    from backend.services.replication_engine import get_replication_engine

    try:
        return get_replication_engine().run_job_async(raw_id).get("status") == "started"
    except ValueError:
        return False


_STARTERS: dict[str, Callable[[str], bool]] = {"backup": _start_backup, "replication": _start_replication}


def start_now(key: str) -> bool:
    """Starts a waiting run at once (its drives wake for it). False when it no longer waits, can't be
    started from here, or is already running."""
    from backend.services import sleep_wait

    kind, _, raw_id = key.partition(":")
    starter = _STARTERS.get(kind)
    if starter is None or not sleep_wait.waiting(key):
        return False
    if not starter(raw_id):
        return False
    sleep_wait.done_waiting(key)
    logger.info("[Jobs] %s started now: its sleeping drives wake for it", key)
    return True


SOURCES["wait"] = (waiting, None)
