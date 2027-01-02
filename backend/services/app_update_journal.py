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

import os
import secrets
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

# this run of Kiboto: a note of an earlier run is an update cut off (one of this run may still be going)
RUN = secrets.token_hex(6)


def _file() -> str:
    return os.path.join(config.DATA_DIR, "app_updates_under_way.json")


def _notes() -> dict[str, Any]:
    data = read_json(_file(), {}) if os.path.exists(_file()) else {}
    return data if isinstance(data, dict) else {}


def new_update_id(app: str, parts: list[str]) -> str:
    """One identity for the entire update, even when there is no data to copy."""
    for name, pending in left().items():
        if name in parts or (pending.get("app") or name) == app:
            raise RuntimeError(f"The previous update of {app} still needs recovery.")
    return secrets.token_hex(16)


def note(name: str, **fields: Any) -> None:
    """What the update of the container `name` did so far (merged into its note)."""
    try:
        with locked_json(_file()):
            notes = _notes()
            old = notes.get(name)
            if isinstance(old, dict) and old.get("run") != RUN:
                raise RuntimeError(f"The previous update of {name} still needs recovery.")
            notes[name] = {**(old if isinstance(old, dict) else {}), **fields, "run": RUN, "at": time.time()}
            atomic_write_json(_file(), notes)
    except OSError as exc:
        # The caller must stop here, before the next change to a container.
        raise RuntimeError(f"Could not record the update of {name}.") from exc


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
                matches = current == recovered.get(name) if recovered is not None else current.get("run") == RUN
                if matches:
                    del notes[name]
                    changed = True
            if changed:
                atomic_write_json(_file(), notes)
    except OSError:
        logger.warning("[Apps] the end of the update of %s could not be noted", ", ".join(names), exc_info=True)


def left() -> dict[str, dict[str, Any]]:
    """The notes an earlier run of Kiboto left: updates cut off."""
    if not os.path.exists(_file()):
        return {}
    return {k: v for k, v in _notes().items() if isinstance(v, dict) and v.get("run") != RUN}
