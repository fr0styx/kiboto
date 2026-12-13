"""Every change made through Kiboto's API, recorded by itself (Activity log).

The security log has the sign-ins and the changes someone wrote a line for; most settings changes
had none. A middleware (ChangeRecorder) now notes every POST, PUT, PATCH and DELETE that reaches a
route with a signed-in person, token or Kiboto itself behind it: when, who, from which address and
device, the route (its template and the path without the query string), plain words for it
(backend/services/change_labels.py) and how it ended. Never a body, a header, a cookie or a token:
a path part named like a secret is replaced by "…", and a path that holds a file path is kept as
its template only, so no file name from a private home folder lands here.

Writing never slows or fails a request: the middleware only appends to a queue, a background thread
writes it to history.db (the app-data disk; nothing here wakes a storage drive) in batches, and an
error is counted (backend.ignored_errors). Entries are kept as long as the security log (a year by
default). The table has a size cap: when it nears the cap an alert goes out through the
notification channels, and only after that are the oldest entries dropped early.
"""

from __future__ import annotations

import collections
import contextvars
import json
import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from backend.config import logger
from backend.ignored_errors import ignored
from backend.services import change_labels, table_cap

METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
MAX_ROWS = 1_000_000  # about 300 MB of history.db at the most
WARN_SHARE = 0.9  # the alert goes out here, before anything is dropped
QUEUE_MAX = 5000
BATCH = 500
FLUSH_EVERY = 2.0
_PRUNE_EVERY = 3600.0
_SECRET_PART = re.compile(r"token|secret|key|code|ticket|password|passphrase|hash|invite", re.I)
# what recording may run into: it never fails a request, so these are caught, counted and logged
_UNEXPECTED = (
    ArithmeticError,
    AttributeError,
    LookupError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
    sqlite3.Error,
)
_COLUMNS = (
    "ts, user_id, username, role, origin, via, ip, device, method, route, path, label, area, category,"
    " status, result, cid, linked, details"
)
# what a route may name about its change (detail()): names and numbers only, never a path
DETAIL_KEYS = frozenset({"name", "app", "count", "place", "ends", "with"})
_DETAIL_MAX = 120

_queue: collections.deque[tuple[Any, ...]] = collections.deque()
_wake = threading.Event()
_flush_lock = threading.Lock()
_start_lock = threading.Lock()
_state: dict[str, Any] = {
    "thread": None,
    "table_in": "",
    "pruned": 0.0,
    "warned": 0.0,
    "lost": 0,
    "dropped_early": 0,
    "rows": 0,
}

# the security events written while this request runs (users_db.log_security_event), with the
# account each names: its change record points at the ones naming the same person, and the
# Activity screen shows the hand-written line once, not twice
_REQUEST_EVENTS: contextvars.ContextVar[list[tuple[str, str]] | None] = contextvars.ContextVar(
    "kiboto_change_events", default=None
)
# what the route named about its change (detail()): "Installed Jellyfin" rather than "Installed an app"
_REQUEST_DETAILS: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "kiboto_change_details", default=None
)


# what a route says when this request changed nothing after all (unchanged()): no record
_UNCHANGED = "~unchanged"


def unchanged() -> None:
    """Called by a route that the desktop sends by itself and that found nothing to do (the server
    already has a time zone): the request is not recorded as anyone's change."""
    seen = _REQUEST_EVENTS.get()
    if seen is not None and (_UNCHANGED, "") not in seen:
        seen.append((_UNCHANGED, ""))


def retention_days() -> int:
    """The household's choice in Activity's Settings, else KIBOTO_AUDIT_RETENTION_DAYS; 0 = for ever."""
    from backend import activity_options

    return activity_options.signins_days()


def _security_event_seen(event_type: str, status: str, *_args: Any, actor_id: str | None = None) -> None:
    seen = _REQUEST_EVENTS.get()
    if seen is not None and len(seen) < 20:
        seen.append((str(event_type), str(actor_id or "")))


def detail(**names: Any) -> None:
    """Called by a route to name what it changed, for the entry's words ("Installed Jellyfin"):
    names and counts only (DETAIL_KEYS), never a full path, and nothing from a private home folder
    (the route leaves it out). Outside a recorded request it does nothing."""
    held = _REQUEST_DETAILS.get()
    if held is None:
        return
    for k, v in names.items():
        if k not in DETAIL_KEYS or v is None or v == "":
            continue
        held[k] = v if isinstance(v, int | float) and not isinstance(v, bool) else str(v)[:_DETAIL_MAX]


def _details_json(held: dict[str, Any] | None) -> str:
    return json.dumps(held, ensure_ascii=False, sort_keys=True) if held else ""


def file_seen(action: str, user_id: str) -> None:
    """Called when this request wrote a File activity entry (file_activity.record): that entry names
    the file, so the change ("Changed files") is hidden behind it, as behind a security line."""
    seen = _REQUEST_EVENTS.get()
    if seen is not None and len(seen) < 20:
        seen.append((f"file.{action}", str(user_id or "")))


def begin() -> contextvars.Token:
    """Called by the middleware before the route runs."""
    return _REQUEST_EVENTS.set([])


def end(token: contextvars.Token) -> list[tuple[str, str]]:
    seen = _REQUEST_EVENTS.get() or []
    _REQUEST_EVENTS.reset(token)
    return seen


def _origin(sess: dict[str, Any]) -> str:
    if sess.get("is_system"):
        return "kiboto"
    if sess.get("is_api_token"):
        return "app"
    return "person"


def _concrete(route: str, path: str) -> str:
    """The path as it was asked for, with secret-looking parts as "…"; the template alone for a
    route that takes a file path (it could name a file in someone's home folder)."""
    if ":path}" in route:
        return change_labels.route_key(route)
    t_parts, p_parts = route.split("/"), path.split("/")
    if len(t_parts) != len(p_parts):
        return change_labels.route_key(route)
    out = []
    for t, p in zip(t_parts, p_parts, strict=True):
        out.append("…" if t.startswith("{") and _SECRET_PART.search(t) else p[:120])
    return change_labels.route_key("/".join(out))


def _linked(events: list[tuple[str, str]] | None, user_id: str) -> str:
    """The security events that stand for this change: only those naming the same person, so a
    change is hidden behind a line that shows in their own My activity, never behind one that
    names no one (or someone else)."""
    return ",".join(t for t, by in events or [] if user_id and by == user_id)[:200]


def note(
    scope: dict[str, Any],
    status: int,
    events: list[tuple[str, str]] | None = None,
    details: dict[str, Any] | None = None,
) -> bool:
    """Queues one change after its response went out. Returns whether it was queued; never raises."""
    try:
        method = scope.get("method", "")
        if method not in METHODS or (_UNCHANGED, "") in (events or []):
            return False
        path = str(scope.get("path") or "")
        if not path.startswith(("/api/", "/redfish")):
            return False
        sess = (scope.get("state") or {}).get("session")
        if not isinstance(sess, dict) or not sess:
            return False  # not signed in: sign-in attempts have the security log
        from backend.request_metrics import route_template

        route = route_template(scope)
        if route == "unmatched" or "{unmatched_path" in route or change_labels.skipped(method, route):
            return False
        from backend.auth import CLIENT_IP_CTX
        from backend.logging_config import correlation_id_ctx

        ua = ""
        for k, v in scope.get("headers") or []:
            if k == b"user-agent":
                ua = v.decode("latin-1")[:300]
                break
        scopes = sess.get("scopes") or []
        if len(_queue) >= QUEUE_MAX:
            _state["lost"] += 1  # shown on the settings card; the request goes on
            return False
        _queue.append(
            (
                time.time(),
                str(sess.get("user_id") or ""),
                str(sess.get("username") or ""),
                "admin" if "*" in scopes else str(sess.get("role_id") or ""),
                _origin(sess),
                str(sess.get("token_id") or "") if sess.get("is_api_token") else "",
                CLIENT_IP_CTX.get()[:64],
                ua,
                method,
                change_labels.route_key(route),
                _concrete(route, path),
                int(status),
                correlation_id_ctx.get()[:64],
                _linked(events, str(sess.get("user_id") or "")),
                _details_json(details),
            )
        )
        _ensure_writer()
        if len(_queue) >= BATCH:
            _wake.set()
        return True
    except _UNEXPECTED:
        ignored("backend.services.change_record.note")
        return False


def _ensure_writer() -> None:
    t = _state["thread"]
    if t is not None and t.is_alive():
        return
    with _start_lock:
        t = _state["thread"]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_writer, name="change-record", daemon=True)
            _state["thread"] = t
            t.start()


def _writer() -> None:
    while True:
        _wake.wait(FLUSH_EVERY)
        _wake.clear()
        try:
            while flush() >= BATCH:
                pass
        except _UNEXPECTED:
            ignored("backend.services.change_record._writer")


def _result(status: int) -> str:
    if status < 400:
        return "ok"
    return "refused" if status < 500 else "failed"


def _token_names(items: list[tuple[Any, ...]]) -> dict[str, str]:
    ids = sorted({i[5] for i in items if i[5]})
    if not ids:
        return {}
    try:
        from backend.users_db import token_names

        return token_names(ids)
    except (sqlite3.Error, OSError):
        logger.debug("[Activity] token names unreadable; the entry says API token", exc_info=True)
        return {}


def _rows(items: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    from backend.services.known_devices import describe

    names = _token_names(items)
    rows = []
    for item in items:
        ts, uid, user, role, origin, token_id, ip, ua, method, route, path, status, cid, linked = item[:14]
        details = item[14] if len(item) > 14 else ""  # what the route named (detail())
        label, area, category = change_labels.describe(method, route)
        via = names.get(token_id, "API token") if token_id else ""
        rows.append(
            (ts, uid, user, role, origin, via, ip, describe(ua)[:80], method, route, path)
            + (label, area, category, status, _result(status), cid, linked, details)
        )
    return rows


@contextmanager
def _open() -> Iterator[sqlite3.Connection]:
    from backend import db

    with db.history_session() as conn:
        if _state["table_in"] != db.DB_PATH:
            for sql in db.CHANGE_RECORD_SCHEMA:
                conn.execute(sql)
            from backend.db_schema import ensure_columns

            ensure_columns(conn, "history.db")  # an older table gains `details` (ARC-8)
            _state["table_in"] = db.DB_PATH
        yield conn


def flush() -> int:
    """Writes what is queued (at most a batch); returns how many entries were written."""
    with _flush_lock:
        items = []
        while _queue and len(items) < BATCH:
            items.append(_queue.popleft())
        if not items:
            return 0
        try:
            rows = _rows(items)
            now = time.time()
            with _open() as conn:
                conn.executemany(
                    f"INSERT INTO change_record ({_COLUMNS}) VALUES ({', '.join('?' * 19)})",
                    rows,
                )
                _housekeep(conn, now)
        except (sqlite3.Error, OSError, ValueError):
            _state["lost"] += len(items)
            ignored("backend.services.change_record.flush")
            return 0
        return len(rows)


def _housekeep(conn: sqlite3.Connection, now: float) -> None:
    """At most hourly: entries past the retention go; then the size cap (alert first, then drop)."""
    if now - _state["pruned"] < _PRUNE_EVERY:
        return
    _state["pruned"] = now
    days = retention_days()
    if days > 0:
        conn.execute("DELETE FROM change_record WHERE ts < ?", (now - days * 86400,))
    table_cap.trim(conn, "change_record", MAX_ROWS, _state, now, _alert_nearly_full, WARN_SHARE)


def _alert_nearly_full(rows: int, dropping: bool) -> None:
    table_cap.send_alert(
        "Kiboto: the activity record is nearly full",
        f"{rows} of {MAX_ROWS} entries. The oldest are dropped early once it is full; "
        "a syslog server keeps a copy of everything.",
        "activity_full",
        {"rows": rows, "cap": MAX_ROWS},
    )


def status() -> dict[str, Any]:
    return {
        "queued": len(_queue),
        "lost": _state["lost"],
        "rows": _state["rows"],
        "cap": MAX_ROWS,
        "dropped_early": _state["dropped_early"],
        "retention_days": retention_days(),
    }


def forget_user(user_id: str, alias: str) -> int:
    """Erase: their changes stay, so the record still adds up, but under a pseudonym and without
    their address or device (SEC-32)."""
    if not user_id:
        return 0
    flush()
    with _open() as conn:
        cur = conn.execute(
            "UPDATE change_record SET user_id = ?, username = ?, ip = '', device = '' WHERE user_id = ?",
            (alias, alias, user_id),
        )
        return max(0, cur.rowcount or 0)


def _reset_for_tests() -> None:
    _queue.clear()
    _state.update(table_in="", pruned=0.0, warned=0.0, lost=0, dropped_early=0, rows=0)


class ChangeRecorder:
    """The middleware: notes every change (POST, PUT, PATCH, DELETE) that reached a route, after
    its response started. It sits inner to the sign-in check, so who made it is known. A read
    passes straight through; a change costs a queue append."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope.get("method") not in METHODS:
            await self.app(scope, receive, send)
            return
        status = [500]
        token = begin()
        held: dict[str, Any] = {}
        details_token = _REQUEST_DETAILS.set(held)

        async def send_noting_status(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status[0] = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_noting_status)
        finally:
            _REQUEST_DETAILS.reset(details_token)
            note(scope, status[0], end(token), held)


from backend import users_db as _users_db_for_record  # noqa: E402

_users_db_for_record.on_security_event(_security_event_seen)
