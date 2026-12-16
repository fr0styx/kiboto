"""Who may change which folder just changed (mkt-r): a share's access list, a group's members, a
person's role or status. Services that keep a copy of people's rights somewhere else (desktop sync's
computers in Syncthing) register here; the places that change rights call changed().

Changes within SETTLE_S make one call, in the background. Nothing runs under tests (as the people
hooks in users_db): the services of the machine running them are left alone."""

from __future__ import annotations

import threading
from typing import Any

from backend.config import logger
from backend.settings import test_mode

SETTLE_S = 5.0
_HOOKS: list[Any] = []
_lock = threading.Lock()
_timer: dict[str, threading.Timer | None] = {"t": None}


def on_change(hook: Any) -> None:
    """Registers hook(), called a little after people's rights changed."""
    if hook not in _HOOKS:
        _HOOKS.append(hook)


def _run() -> None:
    with _lock:
        _timer["t"] = None
    for hook in list(_HOOKS):
        try:
            hook()
        except (OSError, ValueError, RuntimeError, KeyError):
            logger.warning("[Rights] a service did not follow a change to people's rights", exc_info=True)


def changed() -> None:
    """People's rights changed: the registered services follow in SETTLE_S, once."""
    if not _HOOKS or test_mode():
        return
    with _lock:
        old = _timer["t"]
        if old is not None:
            old.cancel()
        timer = threading.Timer(SETTLE_S, _run)
        timer.daemon = True
        _timer["t"] = timer
        timer.start()


def status_changed(_user: Any = None, _active: Any = None) -> None:
    """users_db.on_status_change's form: a person turned off or on."""
    changed()
