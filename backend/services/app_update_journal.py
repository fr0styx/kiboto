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


def note(name: str, **fields: Any) -> None:
    """What the update of the container `name` did so far (merged into its note)."""
    try:
        with locked_json(_file()):
            notes = _notes()
            old = notes.get(name)
            notes[name] = {**(old if isinstance(old, dict) else {}), **fields, "run": RUN, "at": time.time()}
            atomic_write_json(_file(), notes)
    except OSError:
        logger.warning("[Apps] the update of %s could not be noted", name, exc_info=True)


def end(*names: str) -> None:
    """The updates of these containers are over, settled either way."""
    try:
        with locked_json(_file()):
            notes = _notes()
            gone = [notes.pop(n, None) for n in names]  # every one, not only up to the first
            if any(g is not None for g in gone):
                atomic_write_json(_file(), notes)
    except OSError:
        logger.warning("[Apps] the end of the update of %s could not be noted", ", ".join(names), exc_info=True)


def left() -> dict[str, dict[str, Any]]:
    """The notes an earlier run of Kiboto left: updates cut off."""
    if not os.path.exists(_file()):
        return {}
    return {k: v for k, v in _notes().items() if isinstance(v, dict) and v.get("run") != RUN}
