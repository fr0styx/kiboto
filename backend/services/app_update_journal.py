"""An app's container being replaced by an update, noted before its old container is stopped
(A11-REL-9). An update stops the old container, renames it "<name>.backup.<time>", makes the new one
and watches it for up to ten minutes; only then is the way back recorded (app_way_back). Kiboto cut
off in between (a crash, a power cut, its own update) left the old container recorded nowhere: Docker
cleanup could delete it, the app's only container when the cut came before the new one was made.

The note (DATA_DIR/app_updates_under_way.json) is written before the stop and grows as the update
goes on (the old container's id and new name, the new container's id, the copy of the app's folders
kept first). It ends when the update ends either way: the old container deleted after a good update,
the way back recorded, or the old container back in place. A note an earlier run of Kiboto left is
settled by app_update_settle. This module only keeps the notes: it imports neither side.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import READ_JSON_MAX, atomic_write_json, locked_json, read_small_file

# this run of Kiboto: a note of an earlier run is an update cut off (one of this run may still be going)
RUN = secrets.token_hex(6)
WAY_BACK_FILE = os.path.join(config.DATA_DIR, "app_way_back.json")
_owner = ContextVar("app_update_owner", default="")
_active: dict[str, str] = {}  # reservations before the first note, under the journal lock


class RecoveryPending(RuntimeError):
    """Docker could not confirm rollback. Keep the recovery note and data copy."""


def _file() -> str:
    return os.path.join(config.DATA_DIR, "app_updates_under_way.json")


def _notes() -> dict[str, Any]:
    path = _file()
    try:
        os.lstat(path)
        data = json.loads(read_small_file(path, READ_JSON_MAX) or b"")
        if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
            raise ValueError
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("Could not check the app updates in progress.") from exc


def pending() -> dict[str, dict[str, Any]]:
    """Both interrupted updates and this run's in-flight containers need protection."""
    with locked_json(_file()):
        return _notes()


def _is_hex_id(value: str) -> bool:
    return len(value) in (12, 64) and all(ch in "0123456789abcdef" for ch in value)


def _same_hex_id(a: str, b: str) -> bool:
    return _is_hex_id(a) and _is_hex_id(b) and min(len(a), len(b)) == 12 and a[:12] == b[:12]


def _matches_container(names: set[str], cid: str) -> bool:
    return bool(cid) and any(
        name == cid or (min(len(name), len(cid)) == 12 and name[:12] == cid[:12]) for name in names
    )


def _matches_active(names: set[str], key: str) -> bool:
    return bool(key) and (key in names or any(_same_hex_id(name, key) for name in names))


def new_update_id(app: str, parts: list[str]) -> str:
    """One identity for the entire update, even when there is no data to copy."""
    names = {k for k in (app, *parts) if k}
    with locked_json(_file()):
        if any(_matches_active(names, key) for key in _active) or any(
            names.intersection((name, n.get("app"), n.get("target_name"), n.get("backup_name")))
            or any(_matches_container(names, str(n.get(key) or "")) for key in ("backup_id", "new_id"))
            for name, n in _notes().items()
        ):
            raise RuntimeError(f"An update of {app} is running or needs recovery.")
        return secrets.token_hex(16)


@contextmanager
def transaction(app: str, parts: list[str]) -> Iterator[str]:
    """Claim the app and all parts before copying data. Never hold the file lock across Docker calls."""
    names = {k for k in (app, *parts) if k}
    with locked_json(_file()):
        uid = new_update_id(app, parts)
        _active.update(dict.fromkeys(names, uid))
    token = _owner.set(uid)
    try:
        yield uid
    finally:
        _owner.reset(token)
        with locked_json(_file()):
            for name in names:
                del _active[name]


def saved_records(path: str) -> dict[str, Any]:
    """A missing file is empty. A damaged or unreadable one cannot authorize deletion."""
    try:
        os.lstat(path)
        records = json.loads(read_small_file(path, READ_JSON_MAX) or b"")
        if not isinstance(records, dict):
            raise ValueError
        for record in records.values():
            parts = record["parts"]
            if not isinstance(parts, list) or not parts:
                raise ValueError
            for part in parts:
                cid = part["old_id"]
                if not isinstance(cid, str) or not cid.strip():
                    raise ValueError
        return records
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise RuntimeError("Could not verify the saved ways back.") from exc


def saved_ids(path: str) -> set[str]:
    """A missing file is empty. A damaged or unreadable one cannot authorize deletion."""
    return {part["old_id"] for record in saved_records(path).values() for part in record["parts"]}


@contextmanager
def reserve_recreation(name: str, target: str, cid: str) -> Iterator[None]:
    """Check and claim the original on the same side of any recovery publication."""
    with ExitStack() as scope:
        with locked_json(WAY_BACK_FILE):
            if _matches_container(saved_ids(WAY_BACK_FILE), cid):
                raise RuntimeError("This container is being kept for recovery.")
            scope.enter_context(recreation(name, target, cid))
        yield


@contextmanager
def recreation(name: str, target: str, original_id: str) -> Iterator[None]:
    """An app update publishes its own rollback record. A standalone edit ends at success."""
    owner = _owner.get()
    if owner:
        with locked_json(_file()):
            if any(_active.get(key) != owner for key in (name, target, original_id)):
                raise RuntimeError("This container is outside the current update.")
        yield
    else:
        with transaction(name, [target, original_id]):
            yield
            end(name)


def note(name: str, **fields: Any) -> None:
    """What the update of the container `name` did so far (merged into its note)."""
    try:
        with locked_json(_file()):
            notes = _notes()
            old = notes.get(name)
            owner = _owner.get()
            if owner:
                fields.setdefault("update_id", owner)
            if _active.get(name, owner) != owner or (owner and fields["update_id"] != owner):
                raise RuntimeError(f"Another update owns {name}.")
            if old is not None and (
                old.get("run") != RUN
                or old.get("update_id", "") != owner
                or old.get("restoring")
                or old.get("needs_recovery")
            ):
                raise RuntimeError(f"The previous update of {name} still needs recovery.")
            notes[name] = {**(old if isinstance(old, dict) else {}), **fields, "run": RUN, "at": time.time()}
            atomic_write_json(_file(), notes)
    except OSError as exc:
        # The caller must stop here, before the next change to a container.
        raise RuntimeError(f"Could not record the update of {name}.") from exc


def begin_restore(
    app: str, record: dict[str, Any], guard: dict[str, Any] | None, with_data: bool
) -> dict[str, dict[str, Any]]:
    """Publish every restore intent together before any replacement can be removed."""
    with locked_json(_file()):
        notes = _notes()
        owner = _owner.get()
        restoring: dict[str, dict[str, Any]] = {}
        for part in record["parts"]:
            name = part["target_name"]
            if not owner or _active.get(name) != owner or name in notes or name in restoring:
                raise RuntimeError("Could not reserve the saved way back.")
            restoring[name] = {
                "app": app,
                "run": RUN,
                "at": time.time(),
                "target_name": name,
                "backup_id": part["old_id"],
                "new_id": part["new_id"],
                "backup_name": part.get("backup_name", ""),
                "update_id": record["update_id"],
                "guard": guard,
                "was_running": True,
                "restoring": True,
                "with_data": with_data,
            }
        atomic_write_json(_file(), {**notes, **restoring})
        return restoring


def mark_recovery(*names: str, keep_data: bool = False) -> None:
    """Flag existing in-flight notes from this run for same-process retry once their owner exits."""
    try:
        with locked_json(_file()):
            notes = _notes()
            owner = _owner.get()
            changed = False
            for name in names:
                current = notes.get(name)
                if (
                    not isinstance(current, dict)
                    or current.get("run") != RUN
                    or current.get("restoring")
                    or current.get("update_id", "") != owner
                ):
                    continue
                updated = {**current, "needs_recovery": True}
                if keep_data:
                    updated["keep_data"] = True
                if updated != current:
                    notes[name] = updated
                    changed = True
            if changed:
                atomic_write_json(_file(), notes)
    except (OSError, RuntimeError):
        logger.warning("[Apps] recovery for %s could not be noted", ", ".join(names), exc_info=True)


def end(*names: str, recovered: dict[str, dict[str, Any]] | None = None) -> None:
    """The updates of these containers are over, settled either way."""
    try:
        with locked_json(_file()):
            notes = _notes()
            # A failed new attempt cannot erase an older note. Recovery acknowledges only
            # the exact notes it inspected, never a newer update written since that read.
            changed = False
            for name in names:
                current = notes.get(name)
                if not isinstance(current, dict):
                    continue
                matches = (
                    current == recovered.get(name)
                    if recovered is not None
                    else (
                        not current.get("restoring")
                        and not current.get("needs_recovery")
                        and current.get("run") == RUN
                        and current.get("update_id", "") == _owner.get()
                    )
                )
                if matches:
                    del notes[name]
                    changed = True
            if changed:
                atomic_write_json(_file(), notes)
    except (OSError, RuntimeError):
        logger.warning("[Apps] the end of the update of %s could not be noted", ", ".join(names), exc_info=True)


def left() -> dict[str, dict[str, Any]]:
    """Replay interrupted runs and unfinished recovery once their owner exits."""
    with locked_json(_file()):
        return {
            name: note
            for name, note in _notes().items()
            if note.get("run") != RUN or ((note.get("restoring") or note.get("needs_recovery")) and name not in _active)
        }
