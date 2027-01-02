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
from collections.abc import Callable
from functools import partial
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


def _confirmed_id(recorded: Any, inspected: Any) -> str:
    """Docker and the journal can use full IDs or Docker's 12-character abbreviations."""
    if isinstance(recorded, str) and isinstance(inspected, str) and recorded and inspected:
        short, long = sorted((recorded, inspected), key=len)
        if short == long or (len(short) == 12 and long.startswith(short)):
            return long
    raise NoAnswer("The container does not match the recorded update")


def _rename_back(old_id: str, name: str) -> None:
    st = _post(f"/containers/{urllib.parse.quote(old_id)}/rename?name={urllib.parse.quote(name)}")
    if st != 204:
        raise NoAnswer(f"rename answered {st}")


def _plan_part(name: str, note: dict[str, Any], actions: list[Callable[[], None]]) -> str | dict[str, str]:
    """Inspect each part before any sibling can be renamed or started."""
    from backend.services.app_way_back import kept_old_ids

    old_id = str(note.get("backup_id") or "")
    if not old_id:
        return "gone"  # cut off before anything was stopped
    old = _get(f"/containers/{urllib.parse.quote(old_id)}/json")
    if old is None:
        return "gone"
    old_id = _confirmed_id(old_id, old.get("Id"))
    now_name = str(old.get("Name") or "").lstrip("/")
    target = str(note.get("target_name") or name)
    new = None if now_name == name else _get(f"/containers/{urllib.parse.quote(target)}/json")
    if new is None:
        # The name alone cannot tell us the replacement is gone: it may have been
        # renamed while still using the same folders. Only a 404 by ID clears it.
        replacement = note.get("new_id")
        if replacement and _get(f"/containers/{urllib.parse.quote(str(replacement))}/json") is not None:
            raise NoAnswer("The recorded replacement still exists under another name")
        if now_name != name:
            actions.append(partial(_rename_back, old_id, name))
        actions.append(partial(_start_if, old_id, note, old))
        return "started" if now_name == name else "renamed_back"
    # The name could have been reused since the interruption. Never start a stranger or
    # put its ID in a record that Go Back will later use to delete a replacement.
    new_id = _confirmed_id(note.get("new_id"), new.get("Id"))
    if new_id == old_id:
        raise NoAnswer("The replacement and the original have the same ID")
    if any(k and (old_id.startswith(k) or k.startswith(old_id)) for k in kept_old_ids()):
        return "way_back"  # recorded already
    actions.append(partial(_start_made, {**new, "Id": new_id}, note))
    return {"target_name": target, "old_id": old_id, "new_id": new_id, "backup_name": now_name}


def _update_identity(notes: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
    """Only one rollback record can be published per app. Leave competing updates intact."""
    from backend.services.app_way_back import copy_ids

    first = next(iter(notes.values()))
    uid, guard = first.get("update_id", ""), first.get("guard")
    if not isinstance(uid, str) or (uid and not uid.strip()):
        raise NoAnswer("Invalid update identity")
    resources = copy_ids(guard)
    if any(n.get("update_id", "") != uid or copy_ids(n.get("guard")) != resources for n in notes.values()):
        raise NoAnswer("The interrupted updates do not share an identity and a copy")
    if not uid and len(notes) > 1 and not resources:
        raise NoAnswer("The notes do not identify a shared copy")
    return uid, guard


def _settle_app(app: str, notes: dict[str, dict[str, Any]]) -> dict[str, str]:
    """Decide once for all siblings. A failed inspection leaves every note for the retry."""
    from backend.services.app_data_guard import drop_guard
    from backend.services.app_way_back import forget_restored, recovery, remember_way_back

    update_id, guard = _update_identity(notes)
    recovered_at = min(float(note.get("at") or 0) for note in notes.values())
    with recovery(app, guard, update_id, recovered_at, notes) as saved:
        targets = {str(n.get("target_name") or name): n for name, n in notes.items()}
        if len(targets) != len(notes):
            raise NoAnswer("Several parts claim the same container")
        for part in (saved or {}).get("parts") or []:
            sibling = targets.get(part["target_name"])
            if sibling is not None:
                _confirmed_id(sibling.get("backup_id"), part.get("old_id"))
                _confirmed_id(sibling.get("new_id"), part.get("new_id"))
        actions: list[Callable[[], None]] = []
        results = {name: _plan_part(name, note, actions) for name, note in notes.items()}
        parts = [part for part in results.values() if isinstance(part, dict)]
        restored = {
            str(notes[name].get("target_name") or name)
            for name, result in results.items()
            if result in ("started", "renamed_back")
        }
        # A crash can follow a partial data restore. Repeating it on restart
        # could overwrite newer writes. Keep the copy and identify it to the
        # household using the same recovery instructions as a failed restore.
        manual = bool(guard and any(n.get("restoring") and n.get("with_data") for n in notes.values()))
        retain = manual and any(result != "way_back" for result in results.values())
        if retain:
            from backend.services import app_data_guard

            if not app_data_guard.settle(app, guard, False):
                raise NoAnswer("Could not identify the saved app data")
        for action in actions:
            action()
        if saved and (restored or retain):
            forget_restored(app, saved, restored, keep_data=retain)
        if parts:
            remember_way_back(
                app,
                parts,
                str((guard or {}).get("backup_id") or ""),
                guard=guard,
                update_id=update_id,
                recovered_at=recovered_at,
            )
        elif (
            guard
            and saved is None
            and all(result in ("started", "renamed_back") for result in results.values())
            and not any(n.get("new_id") or n.get("keep_data") or n.get("restoring") for n in notes.values())
        ):
            # No replacement used these folders, and no previously recorded sibling needs the copy.
            drop_guard(guard)
        journal.end(*notes, recovered=notes)
    return {name: "way_back" if isinstance(result, dict) else result for name, result in results.items()}


def settle() -> dict[str, str]:
    """Every update an earlier run of Kiboto left cut off: {container: what was done}."""
    from backend.services.app_way_back import copy_ids

    apps: dict[str, dict[str, dict[str, Any]]] = {}
    owners: dict[tuple[str, str, str], str] = {}
    conflicts: set[str] = set()
    for name, note in journal.left().items():
        app = str(note.get("app") or name)
        apps.setdefault(app, {})[name] = note
        # No app may release a copy another pending app still needs.
        try:
            for resource in copy_ids(note.get("guard")):
                owner = owners.setdefault(resource, app)
                if owner != app:
                    conflicts.update((app, owner))
        except _FAILS:
            conflicts.add(app)
    done: dict[str, str] = {}
    for app, notes in apps.items():
        try:
            if app in conflicts:
                raise NoAnswer("The data copy cannot be attributed to one app")
            done.update(_settle_app(app, notes))
        except _FAILS as e:
            logger.info("[Apps] the update of %s cut off by a restart is settled later: %s", app, e)
    for name, what in done.items():
        logger.warning("[Apps] an update of %s was cut off by a restart: %s", name, what)
    return done
