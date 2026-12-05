"""A size cap for an activity table in history.db (the change record, File activity).

When the table nears its cap an alert goes out through the notification channels, and only after
that are the oldest entries dropped early; how many went is counted for the settings card.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from typing import Any

from backend.config import logger

WARN_EVERY = 86400.0
# what sending an alert may run into: it is never on the request path, so it is logged
_UNEXPECTED = (ArithmeticError, AttributeError, LookupError, OSError, RuntimeError, TypeError, ValueError)


def trim(
    conn: sqlite3.Connection,
    table: str,
    cap: int,
    state: dict[str, Any],
    now: float,
    alert: Callable[[int, bool], None],
    warn_share: float = 0.9,
) -> int:
    """Counts `table` (state["rows"]), alerts at most daily from warn_share of the cap on (before
    anything is dropped), then drops the oldest entries over the cap. Returns how many went."""
    rows = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    state["rows"] = rows
    if rows >= cap * warn_share and (not state.get("warned") or now - state["warned"] >= WARN_EVERY):
        state["warned"] = now
        alert(rows, rows > cap)
    if rows <= cap:
        return 0
    drop = rows - cap
    conn.execute(f"DELETE FROM {table} WHERE id IN (SELECT id FROM {table} ORDER BY id LIMIT ?)", (drop,))
    state["dropped_early"] = int(state.get("dropped_early") or 0) + drop
    state["rows"] = cap
    logger.warning("[Activity] %s is full: dropped its %d oldest entries early", table, drop)
    return drop


def send_alert(title: str, message: str, kind: str, params: dict[str, Any]) -> None:
    """The nearly-full alert, through the notification channels and into the event log, on a
    thread of its own: never inside the database lock, never on the request path. Its words are
    ev.<kind>.title and ev.<kind>.msg."""

    def send() -> None:
        try:
            from backend.services.notifications import send_notification

            send_notification(
                title,
                message,
                level="warning",
                event_type="system",
                dedup_key=f"activity:{kind}",
                text={
                    "title_key": f"ev.{kind}.title",
                    "msg_key": f"ev.{kind}.msg",  # gitleaks:allow (a text key)
                    "params": params,
                    "kind": kind,
                    "link": "security",
                },
            )
        except _UNEXPECTED:
            logger.warning("[Activity] The nearly-full alert could not be sent", exc_info=True)

    threading.Thread(target=send, name="activity-full", daemon=True).start()
