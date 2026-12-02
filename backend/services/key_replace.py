"""Replacing the machine's data key everywhere (E1), finished at Kiboto's next start.

"Replace the key everywhere" (Settings, Security) makes a new data key and a new recovery key in
the root service, which also moves every encrypted pool's key box to the new key at once. The key
before stays sealed beside the new one. Kiboto then starts again; at that start the AI databases
are encrypted again under the new key (db_crypto.prepare), the pools get a fresh settings copy
under it, and once nothing needs the key before it is removed. A copy made before (a settings
copy on a pool that was asleep, a downloaded backup) still opens with the recovery key of before.

A start that could not move a database keeps the key before, and the next start tries again."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from typing import Any

from backend.config import logger

WAIT_SECONDS = 6 * 3600  # the index is encrypted again in the background; a large one takes a while


def finish(paths: Iterable[str], wait: Callable[[str, float], Any] | None = None) -> dict[str, Any]:
    """After a start with a replacement waiting: once each AI database carries the new key, the
    pools' settings copies are written again and the key before goes. Says what happened."""
    from backend import db_crypto, machine_key

    try:
        if not machine_key.status().get("replacing"):
            return {"done": False, "reason": "nothing to finish"}
    except machine_key.MachineKeyError as e:
        return {"done": False, "reason": str(e)}
    wait = wait or db_crypto.wait_ready
    for path in paths:
        try:
            wait(path, WAIT_SECONDS)
        except (*db_crypto.errors(), db_crypto.DataKeyError, OSError) as e:  # kept; tried at the next start
            logger.error("[Key] %s did not move to the new data key: %s", path, e)
            return {"done": False, "reason": f"{path}: {e}"}
        if db_crypto.on_previous_key(path):
            return {"done": False, "reason": f"{path} still carries the key before"}
    from backend.services import pool_copy

    copies = pool_copy.copy_if_due(force=True)  # the copies on the pools take the new key now
    machine_key.drop_previous()
    logger.info("[Key] The data key is replaced everywhere: AI data and settings copies (%s)", copies)
    return {"done": True, "copies": copies}


def finish_in_background(paths: list[str]) -> None:
    """At start, when a replacement is waiting: finish() on a thread, so the start goes on."""
    from backend import machine_key

    try:
        if not machine_key.status().get("replacing"):
            return
    except machine_key.MachineKeyError:
        return
    threading.Thread(target=finish, args=(paths,), name="key-replace", daemon=True).start()
