"""Scheduled scripts in Jobs: a run shows under Running while it goes, and under Finished with how
it ended; a run that failed (an error, its time limit, a folder limit that could not be set up) is
an error, so Jobs lists it under "Needs you". Coming up lists each script that runs on a schedule
(jobs_schedule.scripts).

Only the main administrator sees any of it (KIND): a script's name and schedule are theirs, as the
scripts page is (backend/api/user_scripts.py). The Jobs routes leave these out for everyone else.
What a run printed stays on the scripts page; Jobs' "Open" leads there."""

from typing import Any

KIND = "script"
APP = "tasks"  # the page that holds them, Settings › System › Scheduled tasks (jobs-app.js)
SCOPE = "*"


def visible(principal: Any) -> bool:
    """Whether this person sees scripts in Jobs: the main administrator only."""
    return bool(principal and principal.has_scope(SCOPE))


def started(script: dict[str, Any]) -> str:
    """Registers a run with the jobs centre; its job id."""
    from backend.services.jobs import job_manager

    name = str(script.get("name") or "")
    job = job_manager.register(
        KIND, f"Script “{name}”", title_id="jobs.t.script", title_params={"name": name, "id": script.get("id")}
    )
    return job.id


def ended(job_id: str | None, run: dict[str, Any], name: str, script_id: str = "") -> None:
    """The run's end, in the words of the alert a failed scheduled run raises (ev.script_failed_*).
    A script's newer run replaces its older failed one in "Needs you": a script that fails every night
    is one card, and a run that goes well again takes the card away."""
    if not job_id:
        return
    from backend.services.jobs import job_manager

    if script_id:
        for old in job_manager.list(everyone=True)["history"]:
            mine = old.get("kind") == KIND and (old.get("title_params") or {}).get("id") == script_id
            if mine and old.get("status") == "error" and old.get("id") != job_id:
                job_manager.dismiss(old["id"], everyone=True)
    if run.get("ok"):
        job_manager.finish(job_id, "done")
        return
    if run.get("stopped"):
        job_manager.finish(job_id, "cancelled")
        return
    why = "timeout" if run.get("timed_out") else "limit" if run.get("limit_failed") else "code"
    code = run.get("exit_code")
    params = {"name": name, "code": "?" if code is None else code}
    english = {
        "timeout": "The script “{name}” ran past its time limit and was stopped.",
        "limit": "The script “{name}” was not started: its folder limit could not be set up.",
        "code": "The script “{name}” ended with an error (exit code {code}).",
    }[why]
    job_manager.finish(
        job_id,
        "error",
        error=english.format(**params),
        error_id=f"ev.script_failed_{why}.msg",
        error_params=params,
    )
