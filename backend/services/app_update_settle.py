"""App updates cut off by a crash, a power cut or Kiboto's own update (A11-REL-9), settled once
Docker answers again (app_update_journal keeps the notes; protection_jobs looks once a minute while
any is left):

- the old container was only stopped (not renamed yet): it starts again if it was running;
- it was renamed and no container has the app's name (the new one was never made): it gets its
  name back and starts again if it was running. That is the app's only container;
- the new one is there: the old one is recorded as the app's way back (App Center's "Go back", for
  the household's days; Docker cleanup leaves it), with the copy of the app's folders kept first.
  When the cut came between making the new one and starting it (Docker says "created"), it starts
  if the app was running: it used to stay "Not started yet", and the next update then kept that
  never-run container as the app's way back;
- the old one is gone: nothing is left to settle.

Nothing is deleted here. When Docker does not answer, the note stays for the next look.
"""

from __future__ import annotations

import urllib.parse
from typing import Any

from backend.config import logger
from backend.services import app_update_journal as journal

_FAILS = (OSError, RuntimeError, ValueError, KeyError, TypeError)


class NoAnswer(RuntimeError):
    """Docker did not answer: the note stays for the next look."""


def _get(path: str) -> dict[str, Any] | None:
    """A container's inspect answer, None when Docker says there is none (404)."""
    from backend.services.container_mutator import docker_request

    st, got = docker_request("GET", path)
    if st == 404:
        return None
    if st != 200 or not isinstance(got, dict):
        raise NoAnswer(f"Docker answered {st}")
    return got


def _post(path: str) -> int:
    from backend.services.container_mutator import docker_request

    st, _ = docker_request("POST", path)
    return int(st)


def _start_if(cid: str, note: dict[str, Any], info: dict[str, Any]) -> None:
    if note.get("was_running") and not (info.get("State") or {}).get("Running"):
        st = _post(f"/containers/{cid}/start")
        if st not in (204, 304):
            raise NoAnswer(f"start answered {st}")


def _start_made(new: dict[str, Any], note: dict[str, Any]) -> None:
    """The new container was made and the cut came before its start: it starts when the app ran.
    One that will not start is only logged; the way back to the old one is recorded all the same."""
    if not note.get("was_running") or (new.get("State") or {}).get("Status") != "created":
        return
    cid = str(new.get("Id") or "")
    st = _post(f"/containers/{urllib.parse.quote(cid)}/start")
    if st not in (204, 304):
        logger.warning("[Apps] the new version of %s did not start after a restart: Docker answered %s", cid[:12], st)


def _drop_guard_unused(note: dict[str, Any]) -> None:
    """The new version never ran on the app's folders: the copy made before it is not needed."""
    from backend.services.app_data_guard import drop_guard

    guard = note.get("guard")
    if isinstance(guard, dict) and not note.get("new_id"):
        drop_guard(guard)


def settle_one(name: str, note: dict[str, Any]) -> str | dict[str, str]:
    """Settles one cut-off update: "started", "renamed_back", "gone" or "way_back" when it is recorded
    already, else the part to record as the way back. Raises NoAnswer (and what Docker raises) when it
    can't be told now."""
    from backend.services.app_way_back import kept_old_ids

    old_id = str(note.get("backup_id") or "")
    if not old_id:
        return "gone"  # cut off before anything was stopped
    old = _get(f"/containers/{urllib.parse.quote(old_id)}/json")
    if old is None:
        return "gone"
    now_name = str(old.get("Name") or "").lstrip("/")
    if now_name == name:  # stopped, never renamed
        _start_if(old_id, note, old)
        _drop_guard_unused(note)
        return "started"
    target = str(note.get("target_name") or name)
    new = _get(f"/containers/{urllib.parse.quote(target)}/json")
    if new is None or str(new.get("Id") or "") == str(old.get("Id") or old_id):
        st = _post(f"/containers/{urllib.parse.quote(old_id)}/rename?name={urllib.parse.quote(name)}")
        if st != 204:
            raise NoAnswer(f"rename answered {st}")
        _start_if(old_id, note, old)
        _drop_guard_unused(note)
        return "renamed_back"
    if any(k and (old_id.startswith(k) or k.startswith(old_id)) for k in kept_old_ids()):
        return "way_back"  # recorded already
    _start_made(new, note)
    return {"target_name": target, "old_id": old_id, "new_id": str(new.get("Id") or ""), "backup_name": now_name}


def settle() -> dict[str, str]:
    """Every update an earlier run of Kiboto left cut off: {container: what was done}. The parts of
    one app (a whole-app update cut off) are recorded together, as one way back."""
    from backend.services.app_way_back import remember_way_back

    done: dict[str, str] = {}
    ways: dict[str, list[dict[str, str]]] = {}
    guards: dict[str, Any] = {}
    for name, note in journal.left().items():
        try:
            got = settle_one(name, note)
        except _FAILS as e:
            logger.info("[Apps] the update of %s cut off by a restart is settled later: %s", name, e)
            continue
        if isinstance(got, dict):
            app = str(note.get("app") or name)
            ways.setdefault(app, []).append(got)
            if isinstance(note.get("guard"), dict):
                guards[app] = note["guard"]
            continue
        done[name] = got
        journal.end(name)
    for app, parts in ways.items():
        guard = guards.get(app)
        try:  # ends their notes
            remember_way_back(app, parts, str((guard or {}).get("backup_id") or ""), guard=guard)
        except _FAILS as e:
            logger.info("[Apps] the way back of %s is recorded later: %s", app, e)
            continue
        done.update({p["target_name"]: "way_back" for p in parts})
    for name, what in done.items():
        logger.warning("[Apps] an update of %s was cut off by a restart: %s", name, what)
    return done
