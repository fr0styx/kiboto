"""Whole-app actions (Apps decision 2): an app of several containers (a Compose project) is
updated and removed as one, so the Apps window can show one row per app."""

from __future__ import annotations

import logging
import threading
from typing import Any

logger = logging.getLogger(__name__)

from backend.services.app_way_back import put_back

_FAILS = (ValueError, OSError, RuntimeError, KeyError, TypeError)


def remove_app(stack: str, keep_backup: bool = True) -> dict[str, Any]:
    """Removes every part of an app, the last-started first. With keep_backup (the default) one
    archive of the whole app is made first; if that fails nothing is removed."""
    from backend.services.app_backup import create_stack_backup
    from backend.services.docker_cleanup import destroy_container
    from backend.services.docker_stacks import app_details

    details = app_details(stack)
    backup = create_stack_backup(stack, reason="uninstall") if keep_backup else None
    removed: list[str] = []
    failed: list[dict[str, str]] = []
    for c in reversed(details["containers"]):
        name = str(c.get("name") or c.get("id"))
        try:
            destroy_container(str(c.get("id")), force=True, archive_data=False)
            removed.append(name)
        except _FAILS as e:
            failed.append({"name": name, "error": f"{e}"})
    logger.info("[Apps] Removed the app %s: %d parts, %d failed", stack, len(removed), len(failed))
    return {
        "success": not failed,
        "app": stack,
        "removed": removed,
        "failed": failed,
        "backup": {"id": backup["id"], "filename": backup["filename"]} if backup else None,
    }


def parts_with_updates(stack: str) -> list[str]:
    """The parts of an app whose image has a newer version, in start order (from the last check)."""
    from backend.services.docker_stacks import app_details
    from backend.services.docker_updates import check_all_container_updates

    details = app_details(stack)
    known = (check_all_container_updates(force=False) or {}).get("containers") or {}
    out = []
    for c in details["containers"]:
        entry = known.get(c.get("name")) or known.get(c.get("id")) or {}
        if entry.get("has_update"):
            out.append(str(c.get("name")))
    return out


def database_upgrades(parts: list[str]) -> list[dict[str, str]]:
    """The parts whose update moves a database to another major version, from the last update
    check (update_holds): {name, from, to}."""
    from backend.services.docker_updates import get_cached_update_status

    known = get_cached_update_status().get("containers") or {}
    return [
        {"name": name, **known[name]["database_upgrade"]}
        for name in parts
        if (known.get(name) or {}).get("database_upgrade")
    ]


def _tell_not_updated(job_id: str, stack: str, name: str, reason: str, done: list[dict[str, Any]]) -> None:
    """A part failed: the parts already updated go back, the job and the activity log say so,
    in the reader's language (the English stays for the log file)."""
    from backend.services.jobs import job_manager
    from backend.state import add_event, event_text

    error = f"{name} could not be updated: {reason}."
    key, params = "app_update_failed", {"app": stack, "name": name, "reason": reason}
    if done:
        job_manager.update(
            job_id, detail="Going back to the old versions", detail_id="jobs.d.app_going_back", detail_params={}
        )
        stuck = put_back(done)
        if stuck:
            error += f" Could not put back: {', '.join(stuck)}."
            key, params = "app_update_stuck", {**params, "stuck": ", ".join(stuck)}
        else:
            error += " The parts already updated went back to their old versions."
            key = "app_update_back"
    add_event("warning", "App not updated", f"{stack}: {error}", event_text(key, **params))
    job_manager.finish(job_id, "error", error, error_id=f"jobs.e.{key}", error_params=params)


def start_app_update(stack: str, owner: str | None = None, database_ok: bool = False) -> dict[str, Any]:
    """Updates every part of an app that has a newer image, one after the other in start order,
    as a job. Each part must keep running on its new version; a part that fails stops the rest and
    the parts already updated go back to their old versions, so the app never runs half updated.
    A copy of the app's folders is made first (E3: no copy, no update), and after the update the
    old containers stay for app_way_back.WAY_BACK_DAYS so the app can go back to the version before.
    A part whose database would move to another major version makes it wait for the person
    ("database_upgrade_waiting") unless database_ok: they confirmed, the copy made first is the backup."""
    from backend.services.docker_updates import claim_update, release_update, update_single_container
    from backend.services.jobs import job_manager
    from backend.state import add_event, event_text

    parts = parts_with_updates(stack)
    if not parts:
        return {"status": "up_to_date", "parts": []}
    waiting = [] if database_ok else database_upgrades(parts)
    if waiting:
        return {"status": "database_upgrade_waiting", "parts": parts, "databases": waiting}
    if not claim_update(f"app:{stack}"):
        return {"status": "already_updating", "parts": parts}
    job = job_manager.register(
        "app_update",
        f"Update {stack}",
        owner=owner,
        title_id="jobs.t.app_update",
        title_params={"name": stack},
    )

    def run() -> None:
        try:
            _run()
        finally:
            release_update(f"app:{stack}")

    def _run() -> None:
        from backend.services import app_way_back
        from backend.services.app_backup import create_stack_backup
        from backend.services.container_mutator import admin_needed_errors

        job_manager.update(job.id, detail="Keeping a copy first", detail_id="jobs.d.app_copy_first", detail_params={})
        try:
            backup = create_stack_backup(stack, reason="before-update")
        except _FAILS as e:
            _tell_not_updated(job.id, stack, stack, f"a copy of it could not be made first ({e})".rstrip("."), [])
            return
        done: list[dict[str, Any]] = []
        confirmed = {"database_ok": True} if database_ok else {}  # a database's major jump, confirmed
        for i, name in enumerate(parts):
            job_manager.update(
                job.id,
                detail=f"Updating {name}",
                detail_id="jobs.d.app_updating",
                detail_params={"name": name},
                percent=float(100 * i / len(parts)),
            )
            try:
                done.append(update_single_container(name, keep_backup=True, **confirmed) or {})
            except admin_needed_errors():
                # the thread used to die here: the job stayed "running" and the parts already
                # updated stayed on their new versions
                _tell_not_updated(
                    job.id, stack, name, "it has full control of the machine, so an administrator must update it", done
                )
                return
            except _FAILS as e:
                _tell_not_updated(job.id, stack, name, str(e).rstrip("."), done)
                return
        app_way_back.remember_way_back(stack, done, str((backup or {}).get("id") or ""))
        add_event(
            "success",
            "App updated",
            f"{stack}: {', '.join(parts)}.",
            event_text("app_updated", app=stack, parts=", ".join(parts)),
        )
        job_manager.finish(job.id, "done")

    threading.Thread(target=run, daemon=True, name=f"app-update-{stack}").start()
    return {"status": "started", "job": job.id, "parts": parts}
