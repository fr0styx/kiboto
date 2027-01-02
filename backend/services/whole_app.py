"""Whole-app actions (Apps decision 2): an app of several containers (a Compose project) is
updated and removed as one, so the Apps window can show one row per app."""

from __future__ import annotations

import logging
import os
import threading
from contextlib import ExitStack
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.services.update_progress import Slice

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
    folders = [] if keep_backup else _compose_folders(stack, details["containers"])  # read before they go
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
    folders_removed = _remove_folders(stack, folders) if not failed else []
    return {
        "success": not failed,
        "app": stack,
        "removed": removed,
        "failed": failed,
        "folders_removed": folders_removed,  # without a copy its Compose folder goes too
        "backup": {"id": backup["id"], "filename": backup["filename"]} if backup else None,
        "volumes_removed": False,  # anonymous volumes stay, as a single and a bulk removal keep them
    }


def _compose_folders(stack: str, parts: list[dict[str, Any]]) -> list[str]:
    """The app's Compose folders, as its parts' labels name them, else its folder in the places apps
    were put (Kiboto's own, or a pool picked for apps); only those exactly inside an apps' folder are
    removed (app_folders_root)."""
    from backend.docker_client import docker_request
    from backend.services.app_backup import working_dirs
    from backend.services.apps_new_place import folder_of

    inspects = []
    for c in parts:
        try:
            status, info = docker_request("GET", f"/containers/{str(c.get('id') or c.get('name'))}/json")
        except (RuntimeError, OSError, ValueError):  # Docker did not answer: the stack's own folder only
            continue
        if status == 200 and isinstance(info, dict):
            inspects.append(info)
    return working_dirs(inspects) or [folder_of(stack)]  # in whichever place apps were put it is


def _remove_folders(stack: str, folders: list[str]) -> list[str]:
    """Removes each folder that is an app's own; one that is not, or is gone, stays as it is."""
    from backend.services.app_folder_remove import remove

    gone = []
    for folder in folders:
        if not os.path.lexists(folder):
            continue
        try:
            gone.append(remove(folder)["removed"])
        except (OSError, ValueError, RuntimeError) as e:  # not an app's own, or Docker could not say
            logger.warning("[Apps] The folder %s of %s stays: %s", folder, stack, e)
    return gone


def parts_with_updates(stack: str) -> list[str]:
    """The parts of an app whose image has a newer version, in start order (from the last check)."""
    from backend.services.docker_stacks import app_details
    from backend.services.docker_updates import check_all_container_updates
    from backend.services.way_back_names import is_kept_copy

    details = app_details(stack)
    known = (check_all_container_updates(force=False) or {}).get("containers") or {}
    out = []
    for c in details["containers"]:
        if is_kept_copy(str(c.get("name") or "")):  # the copy an update kept to go back: never updated
            continue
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


def _tell_not_updated(
    job_id: str, stack: str, name: str, reason: str, done: list[dict[str, Any]], data: dict[str, Any] | None = None
) -> tuple[str, str, dict[str, Any]]:
    """A part failed: the parts already updated go back (and, when the new version had run, the
    app's folders as they were before), the activity log says so in the reader's language (the
    English stays for the log file). Returns (English, message key, values) for the job."""
    from backend.services import safe_update
    from backend.services.jobs import job_manager
    from backend.state import add_event, event_text

    error = f"{name} could not be updated: {reason}."
    key, params = "app_update_failed", {"app": stack, "name": name, "reason": reason}
    data = data or {}
    if done or data.get("touched"):
        job_manager.update(
            job_id,
            detail="Going back to the old versions",
            detail_id="jobs.d.app_going_back",
            detail_params={"update_app": stack},
        )
    stuck: list[str] = []
    if done:
        stuck = put_back(done)
        if stuck:
            error += f" Could not put back: {', '.join(stuck)}."
            key, params = "app_update_stuck", {**params, "stuck": ", ".join(stuck)}
        else:
            error += " The parts already updated went back to their old versions."
            key = "app_update_back"
    guard = data.get("guard") or {}
    # The data copy covers the whole stack, even if only one part ran.
    back = not stuck and not data.get("retain")
    if back and (done or data.get("touched")):
        names = [str(r.get("target_name") or "") for r in done if r.get("target_name")] or [name]
        back = safe_update.restore_data(guard, names)
        if back:
            error += " Its folders were put back as they were before the update."
        safe_update.tell_rolled_back(stack, reason, str(data.get("log") or ""))
    kept = safe_update.settle(stack, guard, back)
    if kept:
        error += f" Its folders could not all be put back; the copy made before the update is kept: {kept}."
    add_event("warning", "App not updated", f"{stack}: {error}", event_text(key, **params))
    return error, key, params


def _before_apply_failed(job_id: str, stack: str, reason: str, guard: dict[str, Any]) -> dict[str, Any]:
    error, key, params = _tell_not_updated(job_id, stack, stack, reason.rstrip("."), [], {"guard": guard})
    return {"outcome": "failed", "error": error, "error_id": f"jobs.e.{key}", "error_params": params}


def run_app_update(
    job_id: str, stack: str, parts: list[str], database_ok: bool = False, bar: Slice | None = None
) -> dict[str, Any]:
    """Updates the parts of an app one after the other, its folders kept first (safe_update) and
    its running parts watched after; a part that fails or does not hold up takes the whole app
    back. `bar` is its slice of the job's bar ("Update all" gives each app one; else the whole bar).
    Returns {"outcome": "updated"|"rolled_back"|"failed", "error", "error_id", "error_params"}."""
    from backend.services import app_update_journal, app_way_back, safe_update
    from backend.services.docker_updates import STEP, pull_app_images
    from backend.services.update_progress import AppSteps, Bar
    from backend.state import add_event, event_text

    steps = AppSteps(bar or Bar(job_id).part(0))
    steps.copying()
    with ExitStack() as scope:
        try:
            inspects = _inspects(parts)
            identities = [*parts, *(str(info["Id"]) for info in inspects)]
            update_id = scope.enter_context(app_update_journal.transaction(stack, identities))
            app_way_back.check_successor(stack)
            guard = safe_update.guard_data(stack, inspects, stack=stack, progress=steps.meter)
        except _FAILS as e:
            # There is no journal for this update until the first part is applied.
            return _before_apply_failed(job_id, stack, f"a copy of it could not be made first ({e})", {})
        done: list[dict[str, Any]] = []
        steps.begin(parts)
        try:
            prepared = pull_app_images(parts, inspects, database_ok, steps.download)
        except _FAILS as e:
            return _before_apply_failed(job_id, stack, str(e), guard)
        confirmed = {"database_ok": True} if database_ok else {}  # a database's major jump, confirmed
        said = STEP.set(steps.step)  # each part's own steps on the job's bar
        try:
            failed = _update_parts(job_id, stack, parts, steps, guard, done, confirmed, prepared, update_id, inspects)
        finally:
            STEP.reset(said)
        if failed:
            return failed
        running = {
            name: str(res.get("new_id") or res.get("target_name"))
            for name, res in zip(parts, done, strict=True)
            if res.get("was_running")
        }
        if running:
            for name in running:
                steps.verifying(name)
            steps.checking()
            failed_part = safe_update.wait_for_parts(running, steps.checks)
            if failed_part:
                name, why = failed_part
                steps.restoring()
                log = safe_update.log_tail(running[name])
                return _failed(job_id, stack, name, why, done, {"guard": guard, "log": log}, "rolled_back")
        try:
            app_way_back.remember_way_back(
                stack, done, str(guard.get("backup_id") or ""), guard=guard, update_id=update_id
            )
        except _FAILS:
            app_update_journal.mark_recovery(*parts, keep_data=True)
            raise
        add_event(
            "success",
            "App updated",
            f"{stack}: {', '.join(parts)}.",
            event_text("app_updated", app=stack, parts=", ".join(parts)),
        )
        return {"outcome": "updated", "parts": parts, "data_kept": guard.get("kind")}


def _update_parts(
    job_id: str,
    stack: str,
    parts: list[str],
    steps: Any,
    guard: dict[str, Any],
    done: list[dict[str, Any]],
    confirmed: dict[str, bool],
    prepared: dict[str, tuple[str, str, str]],
    update_id: str,
    inspects: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Each part's new version, one after the other (into `done`); what _failed says when one fails."""
    from backend.services import app_update_journal, safe_update
    from backend.services.container_mutator import admin_needed_errors
    from backend.services.docker_updates import update_single_container

    for i, name in enumerate(parts):
        steps.updating(i, len(parts), name)
        before = safe_update.started_mark(name)
        try:
            app_update_journal.note(name, guard=guard, app=stack, update_id=update_id, keep_data=bool(done))
            options: dict[str, Any] = dict(confirmed)
            if name in prepared:
                options["prepared"] = prepared[name]
            done.append(update_single_container(name, keep_backup=True, **options) or {})
            steps.applied(name, bool(done[-1].get("was_running")))
        except _FAILS + admin_needed_errors() as e:
            admin = isinstance(e, admin_needed_errors())
            why = (
                "it has full control of the machine, so an administrator must update it"
                if admin
                else str(e).rstrip(".")
            )
            pending = isinstance(e, app_update_journal.RecoveryPending)
            changed = safe_update.started_mark(name)[0] != inspects[i]["Id"]
            data = {
                "guard": guard,
                "pending": pending,
                "retain": pending or (bool(done) and changed),
                "touched": not (admin or pending or changed) and safe_update.touched(name, before),
            }
            return _failed(job_id, stack, name, why, done, data)
    return None


def _failed(
    job_id: str,
    stack: str,
    name: str,
    reason: str,
    done: list[dict[str, Any]],
    data: dict[str, Any],
    outcome: str = "",
) -> dict[str, Any]:
    from backend.services import app_update_journal

    # put_back acknowledges each applied part only after its original is back.
    if data.get("pending"):
        app_update_journal.mark_recovery(name, keep_data=bool(data.get("retain")))
    elif all(part.get("target_name") != name for part in done):
        app_update_journal.end(name)
    error, key, params = _tell_not_updated(job_id, stack, name, reason, done, data)
    went_back = outcome or ("rolled_back" if done or data.get("touched") else "failed")
    return {"outcome": went_back, "error": error, "error_id": f"jobs.e.{key}", "error_params": params}


def _inspects(parts: list[str]) -> list[dict[str, Any]]:
    from backend.services.safe_update import inspect

    # A partial list could omit a folder from the backup and used to fall
    # back to pulling and restarting one component at a time.
    found = []
    for name in parts:
        info = inspect(name)
        if not info.get("Id") or str(info.get("Name") or "").lstrip("/") != name:
            raise RuntimeError(f"Could not inspect {name}. Check for updates again.")
        found.append(info)
    return found


def start_app_update(stack: str, owner: str | None = None, database_ok: bool = False) -> dict[str, Any]:
    """Updates every part of an app that has a newer image, one after the other in start order,
    as a job (run_app_update). Each part must keep running on its new version; a part that fails
    stops the rest and the parts already updated go back to their old versions, so the app never
    runs half updated. Its folders are kept first (E3: no copy, no update), and after the update the
    old containers stay for app_way_back.WAY_BACK_DAYS so the app can go back to the version before.
    A part whose database would move to another major version makes it wait for the person
    ("database_upgrade_waiting") unless database_ok: they confirmed, the copy made first is the backup.
    An apply of the app's Compose file and its update never run together (docker_stacks.ApplyRunning)."""
    from backend.services import docker_stacks
    from backend.services.docker_updates import claim_update, release_update
    from backend.services.jobs import job_manager

    parts = parts_with_updates(stack)
    if not parts:
        return {"status": "up_to_date", "parts": []}
    waiting = [] if database_ok else database_upgrades(parts)
    if waiting:
        return {"status": "database_upgrade_waiting", "parts": parts, "databases": waiting}
    if not claim_update(f"app:{stack}"):
        return {"status": "already_updating", "parts": parts}
    try:
        docker_stacks.claim_apply(stack)
    except docker_stacks.ApplyRunning:
        release_update(f"app:{stack}")
        raise
    job_id, started = "", False
    try:
        job_id = job_manager.register(
            "app_update",
            f"Updating {stack}",
            owner=owner,
            title_id="jobs.d.app_updating",
            title_params={"name": stack},
        ).id
        runner = _runner(job_id, stack, parts, database_ok)
        threading.Thread(target=runner, daemon=True, name=f"app-update-{stack}").start()
        started = True
    finally:
        if not started:  # the job never ran: its claims go, or the app could never be updated or applied again
            docker_stacks.release_apply(stack)
            release_update(f"app:{stack}")
            if job_id:
                job_manager.finish(job_id, "error", "The update could not start.")
    return {"status": "started", "job": job_id, "parts": parts}


def _runner(job_id: str, stack: str, parts: list[str], database_ok: bool) -> Any:
    """The update job's thread body: one update at a time; its claims go when it ends."""
    from backend.services import docker_stacks
    from backend.services.docker_updates import release_update
    from backend.services.jobs import job_manager
    from backend.services.safe_update import RUN_LOCK

    def run() -> None:
        try:
            with RUN_LOCK:  # one update at a time
                out = run_app_update(job_id, stack, parts, database_ok)
            if out["outcome"] == "updated":
                job_manager.finish(job_id, "done")
            else:
                job_manager.finish(
                    job_id, "error", out["error"], error_id=out["error_id"], error_params=out["error_params"]
                )
        finally:
            docker_stacks.release_apply(stack)
            release_update(f"app:{stack}")

    return run
