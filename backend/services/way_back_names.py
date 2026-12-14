"""The name an update gives the old container it keeps as the way back: "<name>.backup.<unix seconds>"
(container_mutator.recreate_container). Its own module so the update check and the way back can both
ask without importing each other."""

from __future__ import annotations

import re

KEPT = re.compile(r"^(?P<base>.+)\.backup\.(?P<ts>\d{9,11})$")


def is_kept_copy(name: str) -> bool:
    """A container an update kept as the way back (stopped, renamed). It is never an app of its own:
    no update check, no Update all (an update of one tried to take its app's ports, 13 Dec)."""
    return bool(KEPT.match(str(name or "").lstrip("/")))
