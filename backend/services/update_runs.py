"""Updates as jobs: "Update all", one container's update from its button, and the daily automatic
ones. Each app gets the safe update (safe_update: its folders kept first, its health watched after,
back when it does not hold up), one app after the other, and the job keeps a line per app.

GET /api/docker/updates/jobs/{job_id} reads those lines while the job runs and after it ended.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from typing import Any

logger = logging.getLogger(__name__)

KEEP_REPORTS = 20
_REPORTS: OrderedDict[str, dict[str, Any]] = OrderedDict()
_LOCK = threading.Lock()
_FAILS = (ValueError, OSError, RuntimeError, KeyError, TypeError)
ALL_KEY = "update-all"


def report(job_id: str) -> dict[str, Any] | None:
    """{job_id, kind, finished, apps: [{app, status, reason, text_key, params, log_tail}]}."""
    with _LOCK:
        found = _REPORTS.get(job_id)
        return {**found, "apps": [dict(a) for a in found["apps"]]} if found else None


def _open(job_id: str, kind: str, apps: list[str]) -> None:
    with _LOCK:
        _REPORTS[job_id] = {
            "job_id": job_id,
            "kind": kind,
            "finished": False,
            "apps": [
                {"app": a, "status": "waiting", "text_key": "apc.upd.waiting", "params": {"app": a}} for a in apps
            ],
        }
        while len(_REPORTS) > KEEP_REPORTS:
            _REPORTS.popitem(last=False)


def _note(job_id: str, line: dict[str, Any]) -> None:
    with _LOCK:
        rows = (_REPORTS.get(job_id) or {}).get("apps") or []
        for row in rows:
            if row["app"] == line["app"]:
                row.clear()
                row.update(line)


def _close(job_id: str) -> list[dict[str, Any]]:
    with _LOCK:
        found = _REPORTS.get(job_id) or {"apps": []}
        found["finished"] = True
        return [dict(a) for a in found["apps"]]


def _line(app: str, status: str, reason: str = "", log: str = "", key: str = "") -> dict[str, Any]:
    return {
        "app": app,
        "status": status,  # updated, rolled_back, failed, skipped
        "reason": reason,
        "text_key": f"apc.upd.{key or status}",
        "params": {"app": app, "reason": reason},
        "log_tail": log,
    }


def _failed_line(app: str, err: BaseException) -> dict[str, Any]:
    """A failed update in words: a port another app holds is said as that, not as Docker's message."""
    from backend.hardware.docker_start_error import explain

    why = explain(str(err)) or {}
    if why.get("kind") == "port_in_use":
        line = _line(app, "failed", f"port {why['port']} is used by another app", key="failed_port")
        line["params"]["port"] = why["port"]
        line["log_tail"] = str(err)[:300]
        return line
    return _line(app, "failed", str(err).rstrip("."))


# --- which apps -----------------------------------------------------------------------------------

PROJECT = "com.docker.compose.project"


def apps_of(entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The update check's entries grouped by app: the Compose project, or the container on its own."""
    from backend.services.container_mutator import docker_request

    st, listed = docker_request("GET", "/containers/json?all=1")
    project = {}
    if st == 200 and isinstance(listed, list):
        for c in listed:
            for n in c.get("Names") or []:
                project[str(n).lstrip("/")] = ((c.get("Labels") or {}).get(PROJECT)) or ""
    apps: dict[str, dict[str, Any]] = {}
    for e in entries:
        name = str(e.get("name") or "")
        if not name:
            continue
        stack = project.get(name, "")
        app = apps.setdefault(stack or name, {"stack": stack, "parts": []})
        app["parts"].append(e)
    return apps


def candidates(only: list[str] | None = None) -> list[tuple[str, dict[str, Any]]]:
    """The apps with a new version, from the last check (one is made when there was none yet), as
    (app, {"stack", "parts"}); Kiboto itself is never among them."""
    from backend import legacy_names, product
    from backend.services.docker_updates import check_all_container_updates, get_cached_update_status
    from backend.services.way_back_names import is_kept_copy

    status = get_cached_update_status()
    if not status.get("checked_at"):
        status = check_all_container_updates(force=True) or {}
    entries = {
        str(e.get("name")): e
        for e in (status.get("containers") or {}).values()
        if e.get("has_update")
        and e.get("name")
        and not legacy_names.is_app_container(str(e.get("name")))
        and not product.is_part(str(e.get("name")))
        and not is_kept_copy(str(e.get("name")))
    }
    apps = sorted(apps_of(list(entries.values())).items())
    return [(a, info) for a, info in apps if only is None or a in only]


def _held(parts: list[dict[str, Any]]) -> str:
    from backend.services.update_holds import held

    holds = {held(p) for p in parts}
    return "password" if "password" in holds else "database" if "database" in holds else ""


# --- one app --------------------------------------------------------------------------------------


def _run_stack(job_id: str, stack: str, bar: Any = None) -> dict[str, Any]:
    from backend.services import docker_stacks
    from backend.services.docker_updates import claim_update, release_update
    from backend.services.whole_app import parts_with_updates, run_app_update

    if not claim_update(f"app:{stack}"):
        return _line(stack, "skipped", "it is being updated already", key="skipped_busy")
    try:
        docker_stacks.claim_apply(stack)  # an apply of its Compose file runs: the update waits
    except docker_stacks.ApplyRunning:
        release_update(f"app:{stack}")
        return _line(stack, "skipped", "it is being updated already", key="skipped_busy")
    try:
        out = run_app_update(job_id, stack, parts_with_updates(stack), bar=bar)
    finally:
        docker_stacks.release_apply(stack)
        release_update(f"app:{stack}")
    if out["outcome"] == "updated":
        return _line(stack, "updated")
    return _line(stack, out["outcome"], str(out.get("error") or ""))


def _project_of(name: str) -> str:
    """The Compose project a container is a part of ("" for one on its own or one not there)."""
    from backend.services.container_mutator import docker_request

    try:
        status, info = docker_request("GET", f"/containers/{name}/json")
    except RuntimeError:  # Docker does not answer: the update itself says so
        return ""
    labels = ((info.get("Config") or {}).get("Labels") or {}) if status == 200 and isinstance(info, dict) else {}
    return str(labels.get(PROJECT) or "") if isinstance(labels, dict) else ""


def run_container(name: str, database_ok: bool = False, reauth: Any = None, bar: Any = None) -> dict[str, Any]:
    """One container's safe update, said as a line of the report (never raises for a failed update).
    A part of a Compose app claims that app first, as a whole-app update does: an apply of its
    Compose file and this update never run together. `bar` is its slice of the job's bar."""
    from backend.services import docker_stacks

    project = _project_of(name)
    if project:
        try:
            docker_stacks.claim_apply(project)
        except docker_stacks.ApplyRunning:
            return _line(name, "skipped", "it is being updated already", key="skipped_busy")
    try:
        return _update_one(name, database_ok, reauth, bar)
    finally:
        if project:
            docker_stacks.release_apply(project)


def _update_one(name: str, database_ok: bool, reauth: Any, bar: Any = None) -> dict[str, Any]:
    from backend.services import safe_update
    from backend.services.container_mutator import admin_needed_errors
    from backend.services.docker_updates import DatabaseUpgradeWaiting, UpdateRunning

    try:
        safe_update.update_container_safely(name, database_ok, reauth, bar=bar)
        return _line(name, "updated")
    except safe_update.RolledBack as e:
        return _line(name, "rolled_back", str(e.outcome.get("reason") or ""), str(e.outcome.get("log_tail") or ""))
    except DatabaseUpgradeWaiting as e:
        return _line(name, "skipped", f"{e.old} -> {e.new}", key="skipped_database")
    except admin_needed_errors():
        return _line(name, "skipped", "an administrator's password is needed", key="skipped_password")
    except UpdateRunning:
        return _line(name, "skipped", "it is being updated already", key="skipped_busy")
    except _FAILS as e:
        logger.warning("[Apps] %s was not updated: %s", name, e)
        return _failed_line(name, e)


def _run_app(job_id: str, app: str, info: dict[str, Any], bar: Any = None) -> dict[str, Any]:
    hold = _held(info.get("parts") or [])
    if hold == "password":
        return _line(app, "skipped", "an administrator's password is needed", key="skipped_password")
    if hold == "database":
        return _line(app, "skipped", "its database would move to a new major version", key="skipped_database")
    if info.get("stack"):
        return _run_stack(job_id, str(info["stack"]), bar)
    return run_container(app, bar=bar)


# --- the jobs -------------------------------------------------------------------------------------


def _finish(job_id: str, lines: list[dict[str, Any]]) -> None:
    from backend.services.jobs import job_manager

    bad = [ln["app"] for ln in lines if ln["status"] in ("failed", "rolled_back")]
    done = sum(1 for ln in lines if ln["status"] == "updated")
    if not bad:
        job_manager.finish(job_id, "done")
        return
    params = {"done": done, "failed": ", ".join(bad)}
    # some apps updated and some not: partly done, with the ones left as its list (jobscv-b), and
    # Retry skipped updates only those
    partly = {
        "skipped": [{"path": ln["app"], "error": str(ln.get("reason") or "")} for ln in lines if ln["app"] in bad],
        "skipped_n": len(bad),
        "retry": "apps",
    }
    job_manager.finish(
        job_id,
        "partial" if done else "error",
        f"Updated {done}. Not updated: {', '.join(bad)}.",
        error_id="jobs.e.apps_update_some",
        error_params=params,
        **(partly if done else {}),
    )


def _register(kind: str, apps: list[str], owner: str | None) -> Any:
    """An update's job in Jobs, titled "Updating dozzle" or "Updating 2 apps"."""
    from backend.services.jobs import job_manager

    if len(apps) == 1:
        title, key, params = f"Updating {apps[0]}", "jobs.d.app_updating", {"name": apps[0]}
    else:
        title, key, params = f"Updating {len(apps)} apps", "jobs.t.apps_updating", {"count": len(apps)}
    return job_manager.register(kind, title, owner=owner, title_id=key, title_params=params)


def start_update_all(owner: str | None = None, only: list[str] | None = None, kind: str = "manual") -> dict[str, Any]:
    """Every app with a new version (or those in `only`), one after the other, as one job."""
    from backend.services.docker_updates import claim_update, release_update
    from backend.services.jobs import job_manager
    from backend.services.safe_update import RUN_LOCK
    from backend.services.update_progress import Bar, copy_weights

    apps = candidates(only)
    if not apps:
        return {"status": "up_to_date", "job_id": None, "apps": []}
    if not claim_update(ALL_KEY):
        return {"status": "already_updating", "job_id": None, "apps": []}
    names = [a for a, _ in apps]
    job = _register("apps_update_all", names, owner)
    _open(job.id, kind, names)
    # each app's slice of the bar weighs as its copy will, so a big app does not hold the bar at one place
    bar = Bar(job.id, copy_weights([[str(p.get("name") or "") for p in info.get("parts") or []] for _, info in apps]))

    def run() -> None:
        try:
            with RUN_LOCK:
                for i, (app, info) in enumerate(apps):
                    bar.current_app = app
                    part = bar.part(i)
                    part.say(0.0, f"Updating {app}", "jobs.d.app_updating", {"name": app})
                    _note(job.id, _run_app(job.id, app, info, part))
            _finish(job.id, _close(job.id))
        finally:
            release_update(ALL_KEY)

    threading.Thread(target=run, daemon=True, name="apps-update-all").start()
    return {"status": "started", "job_id": job.id, "job": job.id, "apps": names}


def start_container_job(
    name: str, owner: str | None = None, database_ok: bool = False, reauth: Any = None
) -> dict[str, Any]:
    """One container's safe update as a job (its button with as_job, and the daily automatic one)."""
    from backend.services.jobs import job_manager
    from backend.services.safe_update import RUN_LOCK
    from backend.services.update_progress import Bar

    job = _register("app_update", [name], owner)
    _open(job.id, "single", [name])

    def run() -> None:
        with RUN_LOCK:
            part = Bar(job.id).part(0)
            part.say(0.0, f"Updating {name}", "jobs.d.app_updating", {"name": name})
            _note(job.id, run_container(name, database_ok, reauth, bar=part))
        _finish(job.id, _close(job.id))

    threading.Thread(target=run, daemon=True, name=f"app-update-{name}").start()
    return {"status": "started", "job_id": job.id, "job": job.id, "apps": [name]}


def update_now(name: str, owner: str | None = None, database_ok: bool = False, reauth: Any = None) -> dict[str, Any]:
    """One container's safe update from its Update button while the page waits for the answer. It
    is a job in Jobs the whole time ("Updating dozzle", its steps on the bar) and ends there as done
    or failed; before, only "Update all" was. What stops to ask the person (a database's major
    version, an admin's password) changed nothing: it is raised with no line left in Finished."""
    from backend.services import safe_update
    from backend.services.container_mutator import admin_needed_errors
    from backend.services.docker_updates import DatabaseUpgradeWaiting, KeptCopy, UpdateRunning, kept_copy_said
    from backend.services.elevation_password import PasswordRefused
    from backend.services.jobs import job_manager
    from backend.services.update_progress import Bar
    from backend.services.way_back_names import is_kept_copy

    app = str(safe_update.inspect(name).get("Name") or "").lstrip("/") or name  # the page sends its id
    if is_kept_copy(app):
        raise KeptCopy(kept_copy_said(app))
    job = _register("app_update", [app], owner)
    _open(job.id, "single", [app])
    line: dict[str, Any] = _line(app, "failed", "it stopped")
    asked = False
    try:
        res = safe_update.update_container_safely(name, database_ok, reauth, bar=Bar(job.id).part(0))
        line = _line(app, "updated")
        return res
    except safe_update.RolledBack as e:
        line = _line(app, "rolled_back", str(e.outcome.get("reason") or ""), str(e.outcome.get("log_tail") or ""))
        raise
    except (DatabaseUpgradeWaiting, KeptCopy, UpdateRunning, PasswordRefused, *admin_needed_errors()):
        asked = True
        raise
    except _FAILS as e:
        line = _failed_line(app, e)
        raise
    finally:
        if asked:
            job_manager.forget(job.id)
            with _LOCK:
                _REPORTS.pop(job.id, None)
        else:
            _note(job.id, line)
            _finish(job.id, _close(job.id))
