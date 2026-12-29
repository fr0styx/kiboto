"""One timeline of what Kiboto records (the Activity screen and My activity).

Four stores, read as one list, newest first: the change record (every change made through the
API, backend/services/change_record.py), the security log (users.db: sign-ins and the changes
someone wrote a line for), File activity and the event log (history.db). Each is filtered in SQL
on its own indexes and the pages are merged; the cursor is the last entry's (time, store, id), so
"Older" goes on exactly where the page ended whatever the stores hold.

What a private home folder holds is never shown here: a path inside one keeps only whose home it
is ("<homes>/sam/…"), in every store, and a search never looks inside one.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from backend import helper_access
from backend.config import logger
from backend.ignored_errors import ignored
from backend.services import change_labels

MAX_LIMIT = 200
TRIGGERS = ("person", "app", "schedule", "kiboto")
SOURCES = ("change", "security", "file", "event")
_RANK = {"change": 3, "security": 2, "file": 1, "event": 0}

# security event types -> category (first match wins; anything else is a settings change)
_SECURITY_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("signins", ("auth.%", "smb.login.%", "user.password.%", "lost_device%")),
    ("storage", ("confirm.storage.%", "storage.%", "pool.%", "snapshot%")),
    ("sharing", ("share_link%", "album_link%")),
    ("kib", ("ai.%",)),
    ("files", ("worm%", "file%")),
    ("apps", ("app%", "container%", "confirm.docker.%", "confirm.vms.%")),
    ("system", ("confirm.system.%", "confirm.updates.%", "system.%", "update%")),
)
# the event log's places (event_store.LINKS) -> category; anything else is a system event
_PLACE_CATEGORY = {
    "apps": "apps",
    "vms": "apps",
    "storage": "storage",
    "drives": "storage",
    "shares": "storage",
    "backup": "storage",
    "files": "files",
    "users": "settings",
    "settings": "settings",
    "network": "settings",
}
_SCHEDULED_KINDS = ("backup_%", "sched_%", "snapshot%", "scrub%", "smart_test%")


@dataclass
class Filters:
    since: float | None = None
    until: float | None = None
    person: str = ""  # a username
    user_id: str = ""  # My activity: this account only, whatever else is asked
    username: str = ""  # with user_id: the same account's name (File activity stores names)
    address: str = ""  # an address (or its start) or a device ("iPhone", "Firefox on Windows")
    category: str = ""
    trigger: str = ""
    q: str = ""
    sources: tuple[str, ...] = SOURCES
    homes: str = ""
    # a Storage admin (activity:files): file changes in shared folders only, never in a home folder
    shared_only: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def wanted(self, source: str) -> bool:
        if source not in self.sources:
            return False
        if source == "event" and (self.person or self.user_id or self.address):
            return False  # the event log names no one and no address
        return not (source == "file" and self.category and self.category != "files")

    def categories(self) -> tuple[str, ...]:
        """The categories the chosen Kind shows (Settings includes Storage)."""
        return change_labels.CATEGORY_GROUPS.get(self.category, (self.category,))

    def events_any_category(self) -> bool:
        """The System kind brings every system event (backups, updates, restarts), whatever place
        the event log gives it."""
        return self.category == "system"


def _like(text: str, start_only: bool = False) -> str:
    esc = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return esc + "%" if start_only else "%" + esc + "%"


def _case(column: str, table: tuple[tuple[str, tuple[str, ...]], ...], default: str) -> tuple[str, list[Any]]:
    parts, args = [], []
    for name, patterns in table:
        parts.append("WHEN " + " OR ".join(f"{column} LIKE ?" for _ in patterns) + " THEN ?")
        args += [*patterns, name]
    return f"(CASE {' '.join(parts)} ELSE ? END)", [*args, default]


def _security_category_sql() -> tuple[str, list[Any]]:
    return _case("event_type", _SECURITY_CATEGORIES, "settings")


def _event_category_sql() -> tuple[str, list[Any]]:
    from backend.event_store import LINKS

    by_cat: dict[str, list[str]] = {}
    for prefix, place in LINKS:
        cat = _PLACE_CATEGORY.get(place)
        if cat:
            by_cat.setdefault(cat, []).append(prefix + "%")
    return _case("kind", tuple((c, tuple(p)) for c, p in by_cat.items()), "system")


def _event_trigger_sql() -> tuple[str, list[Any]]:
    return _case("kind", (("schedule", _SCHEDULED_KINDS),), "kiboto")


def _device_words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", text.strip()) if w and w.lower() != "on"][:4]


def _cursor_sql(rank: int, cursor: tuple[float, int, int] | None, ts: str) -> tuple[str, list[Any]]:
    if cursor is None:
        return "", []
    cts, crank, cid = cursor
    if rank > crank:
        return f"{ts} < ?", [cts]
    if rank == crank:
        return f"({ts} < ? OR ({ts} = ? AND id < ?))", [cts, cts, cid]
    return f"{ts} <= ?", [cts]


def parse_cursor(text: str) -> tuple[float, int, int] | None:
    try:
        ts, rank, rid = str(text or "").split(":")
        return float(ts), int(rank), int(rid)
    except ValueError:
        return None


def _and_sql(terms: list[str]) -> str:
    """Join predicates as a balanced tree so many home roots stay well under SQLite's expression depth limit."""
    if len(terms) <= 2:
        return " AND ".join(terms)
    mid = len(terms) // 2
    return f"({_and_sql(terms[:mid])} AND {_and_sql(terms[mid:])})"


def _outside_homes(column: str, f: Filters) -> tuple[str, list[Any]]:
    """`column` holds the search words, but not only inside a home folder: a search never looks
    inside one (a match there would say such a file exists)."""
    from backend.services.file_activity import other_homes

    root = f.homes.rstrip("/") if f.homes else ""
    if not root:
        return f"({column} LIKE ? ESCAPE '\\' AND {column} NOT LIKE ? ESCAPE '\\')", [_like(f.q), "\x00"]
    # every home folder: the homes root and those kept elsewhere (FM-21)
    roots = [root, *(folder.rstrip("/") for folder, _holds in other_homes(f.homes))]
    outside = _and_sql([f"{column} NOT LIKE ? ESCAPE '\\'" for _ in roots])
    return f"({column} LIKE ? ESCAPE '\\' AND {outside})", [_like(f.q), *(_like(r + "/") for r in roots)]


def _outside_every_home(column: str, f: Filters) -> tuple[str, list[Any]]:
    """`column` is not inside any home folder (the homes root's or one kept elsewhere)."""
    from backend.services.file_activity import other_homes

    root = f.homes.rstrip("/") if f.homes else ""
    if not root:
        return "1", []
    roots = [root, *(folder.rstrip("/") for folder, _holds in other_homes(f.homes))]
    return _and_sql([f"COALESCE({column}, '') NOT LIKE ? ESCAPE '\\'" for _ in roots]), [_like(r + "/") for r in roots]


def _range(where: list[str], args: list[Any], f: Filters, ts: str) -> None:
    if f.since is not None:
        where.append(f"{ts} >= ?")
        args.append(f.since)
    if f.until is not None:
        where.append(f"{ts} < ?")
        args.append(f.until)


_OWNER = r"(?P<who>[^/\s\"',]+)"
# after a path in quotes, the closing quote is the one followed by the end of the value
_QUOTE_END = r"(?:[\s,;:)\]}]|$)"


def _mask_under(text: str, root: str, owners: bool) -> str:
    """Everything after "<root>/<name>/" (owners: root holds people's homes) or after "<root>/" (root
    is one person's home) goes: up to the quote that closes the value when the path is in quotes
    (one that ends it, not an escaped one or an apostrophe in the name), else to the end of the line."""
    if not root or root + "/" not in text:
        return text
    esc, who = re.escape(root), (_OWNER + "/" if owners else "")
    quoted = rf"(?P<q>[\"']){esc}/{who}(?:\\.|(?!(?P=q){_QUOTE_END}).)*"  # \" inside goes too
    bare = rf"{esc}/{who.replace('who', 'who2')}[^\n]*"

    def hide(m: re.Match[str]) -> str:
        name = (m.group("who") or m.group("who2")) if owners else ""
        return f"{m.group('q') or ''}{root}/{name + '/' if name else ''}…"

    return re.sub(f"{quoted}|{bare}", hide, text)


def mask_text(text: str, homes: str) -> str:
    """A path inside someone's home folder anywhere in a text, as "<homes>/<name>/…" (or "<home>/…"
    for a home kept outside the homes root). A file name can hold spaces, commas and quotes, so
    all of it goes (_mask_under)."""
    if not homes or not text:
        return text
    from backend.services.file_activity import other_homes

    out = _mask_under(text, homes.rstrip("/"), True)
    for folder, holds in other_homes(homes):
        out = _mask_under(out, folder, holds)
    return out


def _mask_value(value: Any, homes: str) -> Any:
    if isinstance(value, str):
        from backend.services.file_activity import in_private, mask_private

        if homes and value.startswith("/") and in_private(value, homes):
            return mask_private(os.path.normpath(value), homes)  # a value that is a path: the whole name goes
        return mask_text(value, homes)
    if isinstance(value, dict):
        return {k: _mask_value(v, homes) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_value(v, homes) for v in value]
    return value


# ---- the four stores


def _change_where(f: Filters) -> tuple[list[str], list[Any]]:
    where, args = ["linked = ''"], []  # a hand-written security line says it better
    _range(where, args, f, "ts")
    if f.user_id:
        where.append("user_id = ?")
        args.append(f.user_id)
    if f.person:
        where.append("username = ? COLLATE NOCASE")
        args.append(f.person)
    if f.address:
        where.append("(ip LIKE ? ESCAPE '\\' OR device LIKE ? ESCAPE '\\')")
        args += [_like(f.address, True), _like(f.address)]
    if f.category:  # by area, so older entries follow the Kind their area shows under now
        areas = change_labels.areas_in(f.category)
        where.append(f"area IN ({','.join('?' * len(areas))})" if areas else "0")
        args += areas
    if f.trigger:
        where.append("origin = ?")
        args.append(f.trigger)
    if f.q:
        q = f.q.lower()
        keys = [k for k, text in change_labels.LABELS.values() if q in text.lower()]
        areas = [a for a, (word, _c) in change_labels.AREAS.items() if q in word.lower()]
        path_sql, path_args = _outside_homes("path", f)
        ors = [
            "route LIKE ? ESCAPE '\\'",
            path_sql,
            "username LIKE ? ESCAPE '\\'",
            "via LIKE ? ESCAPE '\\'",
            "details LIKE ? ESCAPE '\\'",  # the names recorded with it: "Jellyfin", "Holiday 2026"
        ]
        args += [_like(f.q), *path_args, _like(f.q), _like(f.q), _like(f.q)]
        if keys:
            ors.append(f"label IN ({','.join('?' * len(keys))})")
            args += keys
        if areas:
            ors.append(f"(label = '' AND area IN ({','.join('?' * len(areas))}))")
            args += areas
        starts = change_labels.matching_starts(q)  # a change without a label reads as its route start's
        if starts:
            likes = [_like(s, True) for s in starts] + [_like("/api/v1" + s[4:], True) for s in starts]
            ors.append("(label = '' AND (" + " OR ".join("route LIKE ? ESCAPE '\\'" for _ in likes) + "))")
            args += likes
        where.append("(" + " OR ".join(ors) + ")")
    return where, args


def _details(text: str) -> dict[str, Any]:
    try:
        held = json.loads(text or "{}")
    except ValueError:
        return {}
    return {k: v for k, v in held.items() if k in change_labels_detail_keys()} if isinstance(held, dict) else {}


def change_labels_detail_keys() -> frozenset[str]:
    from backend.services.change_record import DETAIL_KEYS

    return DETAIL_KEYS


def _change_words(label: str, route: str, area: str, result: str, details: dict[str, Any]) -> tuple[str, str]:
    """(key, English) of a change: what a refused one tried, the names recorded with it, its own
    label, or its route start's words; older entries read the same way."""
    base = label or change_labels.subject_of(route)
    tried = change_labels.refused_key(base) if result == "refused" else ""
    if tried:
        return tried, change_labels.english(tried, area)
    key, text = change_labels.detailed(label, details)
    if key:
        return key, text
    return base, change_labels.english(base, area)


def _change_row(r: sqlite3.Row | tuple, homes: str) -> dict[str, Any]:
    (rid, ts, uid, user, role, origin, via, ip, device, method, route, path, label, area, _category) = r[:15]
    status, result, cid = r[15:18]
    details = _details(r[18] if len(r) > 18 else "")
    kind, text = _change_words(label, route, area, result, details)
    return {
        "key": f"c:{rid}",
        "source": "change",
        "id": rid,
        "ts": ts,
        "person": user,
        "user_id": uid,
        "address": ip,
        "device": device,
        "category": change_labels.category_of(area),  # read now: an older entry follows its area
        "trigger": origin,
        "via": via,
        "kind": kind,
        "helper": role == helper_access.ROLE,  # marked in Activity (mkt-g)
        "label": label or change_labels.subject_of(route),
        "area": area,
        "result": result,
        "text": text,
        "details": details,
        "fields": {
            "method": method,
            "route": route,
            "path": mask_text(path, homes),
            "status": status,
            "role": role,
            "correlation_id": cid,
        },
    }


_CHANGE_COLS = (
    "id, ts, user_id, username, role, origin, via, ip, device, method, route, path, label, area, category,"
    " status, result, cid, details"
)


def _changes(f: Filters, cursor: Any, limit: int) -> list[dict[str, Any]]:
    from backend.db import db_read_session

    where, args = _change_where(f)
    c_sql, c_args = _cursor_sql(_RANK["change"], cursor, "ts")
    if c_sql:
        where.append(c_sql)
        args += c_args
    sql = f"SELECT {_CHANGE_COLS} FROM change_record WHERE {' AND '.join(where)} ORDER BY ts DESC, id DESC LIMIT ?"
    with db_read_session() as conn:
        return [_change_row(r, f.homes) for r in conn.execute(sql, [*args, limit]).fetchall()]


def _security_where(f: Filters) -> tuple[list[str], list[Any]]:
    where: list[str] = []
    args: list[Any] = []
    _range(where, args, f, "timestamp")
    if f.user_id:
        where.append("actor_id = ?")
        args.append(f.user_id)
    if f.person:
        where.append("actor_username = ? COLLATE NOCASE")
        args.append(f.person)
    if f.address:
        words = _device_words(f.address)
        dev = " AND ".join("actor_user_agent LIKE ? ESCAPE '\\'" for _ in words) or "0"
        where.append(f"(actor_ip LIKE ? ESCAPE '\\' OR ({dev}))")
        args += [_like(f.address, True), *[_like(w) for w in words]]
    if f.category:
        cat, cat_args = _security_category_sql()
        cats = f.categories()
        where.append(f"{cat} IN ({','.join('?' * len(cats))})")
        args += [*cat_args, *cats]
    if f.trigger:
        where.append("(CASE WHEN COALESCE(actor_username, '') IN ('', 'system') THEN 'kiboto' ELSE 'person' END) = ?")
        args.append(f.trigger)
    if f.q:
        details_sql, details_args = _outside_homes("details_json", f)
        where.append(f"(event_type LIKE ? ESCAPE '\\' OR actor_username LIKE ? ESCAPE '\\' OR {details_sql})")
        args += [_like(f.q), _like(f.q), *details_args]
    return where, args


def _security_category(event_type: str) -> str:
    for name, patterns in _SECURITY_CATEGORIES:
        for p in patterns:
            if (p.endswith("%") and event_type.startswith(p[:-1])) or event_type == p:
                return name
    return "settings"


def mask_security_details(rows: list[dict[str, Any]], homes: str) -> list[dict[str, Any]]:
    """Security log rows (query_security_audit_logs) with paths inside home folders masked in their
    details, as Activity shows them: the older /api/auth/audit routes returned them as stored."""
    return [{**r, "details": _mask_value(r.get("details"), homes)} for r in rows]


def _security_row(r: Any, homes: str) -> dict[str, Any]:
    from backend.services.known_devices import describe

    d = dict(r)
    try:
        details = json.loads(d.get("details_json") or "{}")
    except ValueError:
        details = {"unreadable": True}
    status = str(d.get("status") or "")
    user = str(d.get("actor_username") or "")
    return {
        "key": f"s:{d['id']}",
        "source": "security",
        "id": d["id"],
        "ts": d["timestamp"],
        "person": user,
        "user_id": d.get("actor_id") or "",
        "address": d.get("actor_ip") or "",
        "device": describe(str(d.get("actor_user_agent") or "")),
        "category": _security_category(str(d["event_type"])),
        "trigger": "kiboto" if user in ("", "system") else "person",
        "via": "",
        "kind": d["event_type"],
        "result": "ok" if status == "success" else ("refused" if status in ("failure", "blocked") else "warning"),
        "text": f"{d['event_type']} ({user or 'Kiboto'})",
        "helper": isinstance(details, dict) and details.get("helper") is True,  # mkt-g
        "details": _mask_value(details, homes),
        "fields": {"status": status, "correlation_id": d.get("correlation_id") or ""},
    }


def _security(f: Filters, cursor: Any, limit: int) -> list[dict[str, Any]]:
    from backend.users_db import users_db_session

    where, args = _security_where(f)
    c_sql, c_args = _cursor_sql(_RANK["security"], cursor, "timestamp")
    if c_sql:
        where.append(c_sql)
        args += c_args
    sql = "SELECT * FROM security_audit_log"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY timestamp DESC, id DESC LIMIT ?"
    with users_db_session(readonly=True) as conn:
        return [_security_row(r, f.homes) for r in conn.execute(sql, [*args, limit]).fetchall()]


def _file_columns(conn: sqlite3.Connection) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(file_activity)").fetchall()}


def _file_where(f: Filters, cols: set[str]) -> tuple[list[str], list[Any]]:
    where: list[str] = []
    args: list[Any] = []
    _range(where, args, f, "ts")
    if f.shared_only:
        for column in ("path", "target"):
            sql, more = _outside_every_home(column, f)
            where.append(sql)
            args += more
    if f.user_id:
        where.append("username = ? COLLATE NOCASE")
        args.append(f.username or "\x00")  # an account without a name has no file entries
    if f.person:
        where.append("username = ? COLLATE NOCASE")
        args.append(f.person)
    if f.address:
        dev = " OR device LIKE ? ESCAPE '\\'" if "device" in cols else ""
        where.append(f"(ip LIKE ? ESCAPE '\\'{dev})")
        args += [_like(f.address, True)] + ([_like(f.address)] if dev else [])
    if f.trigger:
        where.append("(CASE WHEN via LIKE '%token%' THEN 'app' WHEN username = '' THEN 'kiboto' ELSE 'person' END) = ?")
        args.append(f.trigger)
    if f.q:
        # never inside any home folder, the homes root's or one kept elsewhere (FM-21)
        in_path, path_args = _outside_homes("path", f)
        in_target, target_args = _outside_homes("target", f)
        where.append(f"({in_path} OR {in_target} OR username LIKE ? ESCAPE '\\')")
        args += [*path_args, *target_args, _like(f.q)]
    return where, args


def _file_row(d: dict[str, Any], homes: str) -> dict[str, Any]:
    from backend.services.file_activity import in_private, mask_home

    def hide(p: str) -> str:
        return mask_home(p, homes) if homes else p

    user = str(d.get("username") or "")
    via = str(d.get("via") or "")
    # an entry written before OS9-UI-13 kept a new name given inside a home folder in its detail
    sides = (str(d.get("path") or ""), str(d.get("target") or ""))
    private = bool(homes) and any(in_private(p, homes) for p in sides if p)
    return {
        "key": f"f:{d['id']}",
        "source": "file",
        "id": d["id"],
        "ts": d["ts"],
        "person": user,
        "user_id": "",
        "address": d.get("ip") or "",
        "device": str(d.get("device") or ""),
        "category": "files",
        "trigger": "app" if "token" in via else ("person" if user else "kiboto"),
        "via": via,
        "kind": d["action"],
        "result": "ok",
        "text": f"{d['action']} {hide(str(d.get('path') or ''))}".strip(),
        "fields": {
            "path": hide(str(d.get("path") or "")),
            "target": hide(str(d.get("target") or "")),
            "detail": "" if private else (d.get("detail") or ""),
            "protocol": d.get("protocol") or "",
            # how many things a deleted folder held, where the protocol told (None: one file)
            "items": d.get("items"),
        },
    }


def _file_kept_since() -> float:
    """The oldest time a file row is shown or counted: the log's keep time (FM-21, T20-4)."""
    import time

    from backend.services import file_activity

    return time.time() - file_activity.keep_days() * 86400


def _files(f: Filters, cursor: Any, limit: int) -> list[dict[str, Any]]:
    from backend.db import db_read_session
    from backend.services import file_activity

    file_activity.prune_if_due()
    with db_read_session() as conn:
        cols = _file_columns(conn)
        if not cols:
            return []
        where, args = _file_where(f, cols)
        where.append("ts >= ?")  # never older than the log keeps rows, pruned or not yet (FM-21)
        args.append(_file_kept_since())
        c_sql, c_args = _cursor_sql(_RANK["file"], cursor, "ts")
        if c_sql:
            where.append(c_sql)
            args += c_args
        picked = [c for c in ("id", "ts", "username", "ip", "action", "path", "target", "detail", "via") if c in cols]
        picked += [c for c in ("protocol", "device", "items") if c in cols]
        sql = f"SELECT {', '.join(picked)} FROM file_activity"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        rows = conn.execute(sql, [*args, limit]).fetchall()
    return [_file_row(dict(zip(picked, r, strict=True)), f.homes) for r in rows]


def _event_where(f: Filters) -> tuple[list[str], list[Any]]:
    where: list[str] = []
    args: list[Any] = []
    _range(where, args, f, "last_ts")
    if f.category and not f.events_any_category():
        cat, cat_args = _event_category_sql()
        cats = f.categories()
        where.append(f"{cat} IN ({','.join('?' * len(cats))})")
        args += [*cat_args, *cats]
    if f.trigger:
        if f.trigger in ("person", "app"):
            where.append("0")
        else:
            trig, t_args = _event_trigger_sql()
            where.append(f"{trig} = ?")
            args += [*t_args, f.trigger]
    if f.q:
        title_sql, title_args = _outside_homes("title", f)
        message_sql, message_args = _outside_homes("message", f)
        where.append(f"({title_sql} OR {message_sql})")
        args += [*title_args, *message_args]
    return where, args


def _event_category(kind: str, link: str) -> str:
    from backend.event_store import link_of

    return _PLACE_CATEGORY.get(link or link_of(kind), "system")


def _event_row(r: tuple, homes: str) -> dict[str, Any]:
    from backend.event_store import entry

    e = entry(r[:10])
    kind = str(e.get("kind") or "")
    scheduled = any(kind.startswith(p.rstrip("%")) for p in _SCHEDULED_KINDS)
    level = str(e.get("level") or "info")
    return {
        "key": f"e:{e['id']}",
        "source": "event",
        "id": e["id"],
        "ts": e.get("last_ts") or e["ts"],
        "person": "",
        "user_id": "",
        "address": "",
        "device": "",
        "category": _event_category(kind, str(e.get("link") or "")),
        "trigger": "schedule" if scheduled else "kiboto",
        "via": "",
        "kind": kind,
        "result": "failed" if level in ("error", "critical") else ("warning" if level == "warning" else "ok"),
        "text": mask_text(f"{e.get('title') or ''}: {e.get('message') or ''}".strip(": "), homes),
        "event": _mask_value(e, homes),
        "fields": {"level": level, "count": e.get("count", 1)},
    }


def _events(f: Filters, cursor: Any, limit: int) -> list[dict[str, Any]]:
    from backend.db import db_read_session
    from backend.event_store import COLUMNS

    where, args = _event_where(f)
    c_sql, c_args = _cursor_sql(_RANK["event"], cursor, "last_ts")
    if c_sql:
        where.append(c_sql)
        args += c_args
    sql = f"SELECT {COLUMNS} FROM events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY last_ts DESC, id DESC LIMIT ?"
    with db_read_session() as conn:
        return [_event_row(r, f.homes) for r in conn.execute(sql, [*args, limit]).fetchall()]


_READERS = {"change": _changes, "security": _security, "file": _files, "event": _events}


def _flush_pending(f: Filters) -> None:
    """What is still on its way to the stores is written first, so the newest change shows."""
    from backend.services import change_record

    try:
        change_record.flush()
        if f.wanted("event"):
            from backend.state import flush_events

            flush_events()
    except (sqlite3.Error, OSError, RuntimeError):
        logger.debug("[Activity] pending entries could not be written before a read", exc_info=True)


def page(f: Filters, limit: int = 100, cursor: str = "") -> dict[str, Any]:
    """Newest first: {"items": [...], "next": cursor of the next page or None}."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    after = parse_cursor(cursor) if cursor else None
    _flush_pending(f)
    merged: list[dict[str, Any]] = []
    for source, read in _READERS.items():
        if not f.wanted(source):
            continue
        try:
            merged += read(f, after, limit)
        except sqlite3.Error:
            ignored(f"backend.services.activity_timeline.{source}")  # a store not made yet, or unreadable
    merged.sort(key=lambda r: (r["ts"], _RANK[r["source"]], r["id"]), reverse=True)
    items = merged[:limit]
    nxt = None
    if len(items) == limit:
        last = items[-1]
        nxt = f"{last['ts']!r}:{_RANK[last['source']]}:{last['id']}"
    return {"items": items, "next": nxt}


def oldest(user_id: str, username: str) -> float | None:
    """When the person's oldest kept entry is from (My activity's "Oldest entry"), or None."""
    from backend.db import db_read_session
    from backend.users_db import users_db_session

    found: list[float] = []
    try:
        with db_read_session() as conn:
            found.append(conn.execute("SELECT MIN(ts) FROM change_record WHERE user_id = ?", (user_id,)).fetchone()[0])
            if _file_columns(conn):
                found.append(
                    conn.execute(
                        "SELECT MIN(ts) FROM file_activity WHERE username = ? COLLATE NOCASE AND ts >= ?",
                        (username, _file_kept_since()),
                    ).fetchone()[0]
                )
        with users_db_session(readonly=True) as conn:
            found.append(
                conn.execute("SELECT MIN(timestamp) FROM security_audit_log WHERE actor_id = ?", (user_id,)).fetchone()[
                    0
                ]
            )
    except sqlite3.Error as e:  # a table not made yet: the footer leaves the oldest date out
        logger.warning("[Activity] The oldest entry could not be read: %s", e)
    stamps = [float(x) for x in found if x is not None]
    return min(stamps) if stamps else None


def everything(f: Filters, max_rows: int) -> list[dict[str, Any]]:
    """Every entry the filters leave, newest first, up to max_rows (exports)."""
    out: list[dict[str, Any]] = []
    cursor = ""
    while len(out) < max_rows:
        got = page(f, limit=min(MAX_LIMIT, max_rows - len(out)), cursor=cursor)
        out += got["items"]
        if not got["next"] or not got["items"]:
            break
        cursor = got["next"]
    return out


_GROUP_COLS = {
    "person": {"change": "username", "security": "actor_username", "file": "username"},
    "address": {"change": "ip", "security": "actor_ip", "file": "ip"},
}


def groups(f: Filters, by: str, limit: int = 50) -> list[dict[str, Any]]:
    """How many entries each person (or address) has under the filters, the most first."""
    from backend.db import db_read_session
    from backend.users_db import users_db_session

    cols = _GROUP_COLS[by]
    counts: dict[str, dict[str, Any]] = {}

    def add(rows: list[tuple]) -> None:
        for key, n, last in rows:
            k = str(key or "")
            g = counts.setdefault(k.lower(), {"key": k, "count": 0, "last": 0.0})
            g["count"] += int(n)
            g["last"] = max(g["last"], float(last or 0))

    plans: list[tuple[str, str, str, Any]] = []
    if f.wanted("change"):
        plans.append(("change", "change_record", "ts", _change_where(f)))
    if f.wanted("security"):
        plans.append(("security", "security_audit_log", "timestamp", _security_where(f)))
    for source, table, ts, (where, args) in plans:
        col = cols[source]
        sql = f"SELECT {col}, COUNT(*), MAX({ts}) FROM {table}"
        sql += (" WHERE " + " AND ".join(where) if where else "") + f" GROUP BY {col} COLLATE NOCASE"
        try:
            if source == "security":
                with users_db_session(readonly=True) as conn:
                    add(conn.execute(sql, args).fetchall())
            else:
                with db_read_session() as conn:
                    add(conn.execute(sql, args).fetchall())
        except sqlite3.Error:
            ignored(f"backend.services.activity_timeline.groups.{source}")
    if f.wanted("file"):
        try:
            with db_read_session() as conn:
                fcols = _file_columns(conn)
                if fcols:
                    where, args = _file_where(f, fcols)
                    where.append("ts >= ?")  # counted as the list shows them: within the keep time
                    args.append(_file_kept_since())
                    col = cols["file"]
                    sql = f"SELECT {col}, COUNT(*), MAX(ts) FROM file_activity"
                    sql += (" WHERE " + " AND ".join(where) if where else "") + f" GROUP BY {col} COLLATE NOCASE"
                    add(conn.execute(sql, args).fetchall())
        except sqlite3.Error:
            logger.debug("[Activity] file activity could not be grouped", exc_info=True)
    return sorted(counts.values(), key=lambda g: (-g["count"], -g["last"]))[:limit]


FAILED_SIGNINS = (
    "auth.login.failure",
    "auth.mfa.failure",
    "auth.passkey.failure",
    "smb.login.failure",
)
NEW_DEVICE = "auth.login.new_device"
# "Many files at once": one person deleted at least this many files within one clock hour (a deleted
# folder counts what it held, where the protocol told). The list's "Many at once" tag and the
# "Many files deleted at once" alert use the same figure (activity-rows.js MANY_AT_ONCE).
MANY_AT_ONCE = 20
DELETES = ("delete", "delete_permanent")
_HOUR = 3600


def _deleted_sql(cols: set[str]) -> str:
    """How many files a file row stands for when it is a delete: what a folder held, else one."""
    return "MAX(COALESCE(items, 1), 1)" if "items" in cols else "1"


def _many_at_once(conn: sqlite3.Connection, f: Filters, cols: set[str]) -> int:
    """How many times one person deleted MANY_AT_ONCE files or more within one clock hour."""
    where, args = _file_where(f, cols)
    where += ["ts >= ?", f"action IN ({','.join('?' * len(DELETES))})", "username != ''"]
    args += [_file_kept_since(), *DELETES]
    row = conn.execute(
        f"SELECT COUNT(*) FROM (SELECT 1 FROM file_activity WHERE {' AND '.join(where)}"
        f" GROUP BY username COLLATE NOCASE, CAST(ts / {_HOUR} AS INTEGER)"
        f" HAVING SUM({_deleted_sql(cols)}) >= ?)",
        [*args, MANY_AT_ONCE],
    ).fetchone()
    return int(row[0] or 0)


def deleted_in_hour(person: str, ts: float, upto_id: int | None = None) -> int:
    """How many files `person` deleted in the clock hour `ts` falls in (the alert's count), in the
    rows up to `upto_id` when given (what the watcher had read by then)."""
    from backend.db import db_read_session

    start = float(int(ts // _HOUR) * _HOUR)
    try:
        with db_read_session() as conn:
            cols = _file_columns(conn)
            if not cols:
                return 0
            row = conn.execute(
                f"SELECT SUM({_deleted_sql(cols)}) FROM file_activity WHERE username = ? COLLATE NOCASE"
                f" AND action IN ({','.join('?' * len(DELETES))}) AND ts >= ? AND ts < ? AND id <= ?",
                [person, *DELETES, start, start + _HOUR, upto_id if upto_id is not None else 2**62],
            ).fetchone()
    except sqlite3.Error:  # no file log yet: nothing deleted to count
        logger.debug("[Activity] deletes in an hour could not be counted", exc_info=True)
        return 0
    return int(row[0] or 0)


def summary(f: Filters) -> dict[str, int]:
    """Counts for the "This week" card under the same filters: entries by category, plus failed
    sign-ins, sign-ins from a new device and how many times one person deleted many files at once
    (MANY_AT_ONCE in an hour). Counted in SQL, nothing listed."""
    from backend.db import db_read_session
    from backend.users_db import users_db_session

    out = {c: 0 for c in change_labels.CATEGORIES}
    out.update(failed_signins=0, new_devices=0, many_at_once=0)

    def add(rows: list[tuple]) -> None:
        for cat, n in rows:
            if cat in out:
                out[cat] += int(n)

    try:
        if f.wanted("change"):
            where, args = _change_where(f)
            with db_read_session() as conn:
                by_area = conn.execute(
                    f"SELECT area, COUNT(*) FROM change_record WHERE {' AND '.join(where)} GROUP BY 1", args
                ).fetchall()
                add([(change_labels.category_of(str(a)), n) for a, n in by_area])
        if f.wanted("security"):
            where, args = _security_where(f)
            cat, cat_args = _security_category_sql()
            marks = ",".join("?" * len(FAILED_SIGNINS))
            cond = " WHERE " + " AND ".join(where) if where else ""
            with users_db_session(readonly=True) as conn:
                add(
                    conn.execute(
                        f"SELECT {cat}, COUNT(*) FROM security_audit_log{cond} GROUP BY 1", [*cat_args, *args]
                    ).fetchall()
                )
                bad, new = conn.execute(
                    f"SELECT SUM(event_type IN ({marks})), SUM(event_type = ?) FROM security_audit_log{cond}",
                    [*FAILED_SIGNINS, NEW_DEVICE, *args],
                ).fetchone()
            out["failed_signins"], out["new_devices"] = int(bad or 0), int(new or 0)
        if f.wanted("file"):
            with db_read_session() as conn:
                cols = _file_columns(conn)
                if cols:
                    where, args = _file_where(f, cols)
                    where.append("ts >= ?")
                    args.append(_file_kept_since())
                    out["files"] += int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM file_activity WHERE {' AND '.join(where)}", args
                        ).fetchone()[0]
                    )
                    out["many_at_once"] = _many_at_once(conn, f, cols)
        if f.wanted("event"):
            where, args = _event_where(f)
            cond = " WHERE " + " AND ".join(where) if where else ""
            with db_read_session() as conn:
                out["system"] += int(conn.execute(f"SELECT COUNT(*) FROM events{cond}", args).fetchone()[0])
    except sqlite3.Error:
        ignored("backend.services.activity_timeline.summary")  # a store not made yet: what was counted stays
    return out


def attention(user_id: str, now: float, days: int = 14) -> dict[str, Any]:
    """What in a person's own record needs a look: sign-ins from a device the account had not
    used before (the last `days`), and three or more wrong passwords in the last 7 days. Each has
    a key, so "This was me" can put it away for good."""
    from backend.services.known_devices import describe, outside_home
    from backend.users_db import users_db_session

    out: dict[str, Any] = {"new_devices": [], "wrong_passwords": None}
    if not user_id:
        return out
    marks = ",".join("?" * len(FAILED_SIGNINS))
    cols = "id, timestamp, actor_ip, actor_user_agent"
    try:
        with users_db_session(readonly=True) as conn:
            new = conn.execute(
                f"SELECT {cols}, details_json FROM security_audit_log WHERE actor_id = ? AND event_type = ? "
                "AND timestamp >= ? ORDER BY id DESC LIMIT 5",
                (user_id, NEW_DEVICE, now - days * 86400),
            ).fetchall()
            bad = conn.execute(
                f"SELECT {cols} FROM security_audit_log WHERE actor_id = ? AND event_type IN ({marks}) "
                "AND timestamp >= ? ORDER BY id DESC LIMIT 200",
                (user_id, *FAILED_SIGNINS, now - 7 * 86400),
            ).fetchall()
            live = [
                str(r[0])
                for r in conn.execute(
                    "SELECT session_id_hash FROM sessions WHERE user_id = ? AND expires_at > ?", (user_id, now)
                )
            ]
    except sqlite3.Error as e:  # the security log not made yet: nothing needs a look
        logger.warning("[Activity] Needs a look could not read the security log: %s", e)
        return out
    for rid, ts, ip, ua, details in new:
        try:
            said = json.loads(details or "{}") or {}
        except ValueError:
            said = {}
        ip = str(ip or "")
        # the session that sign-in made, while it is still signed in: "Sign out this device" ends
        # that one session and no other ('' for an older record or one already signed out)
        part = str(said.get("session") or "")
        session = next((h for h in live if part and h.startswith(part)), "")
        out["new_devices"].append(
            {
                "key": f"s:{rid}",
                "ts": ts,
                "device": str(said.get("device") or "") or describe(str(ua or "")),
                "address": ip,
                "outside": bool(said["outside"]) if "outside" in said else outside_home(ip),
                "session": session,
            }
        )
    if len(bad) >= 3:
        rid, ts, ip, ua = bad[0]
        ip = str(ip or "")
        out["wrong_passwords"] = {
            "key": f"w:{rid}",
            "count": len(bad),
            "ts": ts,
            "device": describe(str(ua or "")),
            "address": ip,
            "outside": outside_home(ip),
        }
    return out


def without_addresses(found: dict[str, Any]) -> dict[str, Any]:
    """attention() for a kid, whose list names no address (9 Dec answers)."""
    for item in [*found["new_devices"], *([found["wrong_passwords"]] if found["wrong_passwords"] else [])]:
        item["address"] = ""
    return found


def attention_left(user: dict[str, Any], now: float) -> dict[str, Any]:
    """What of attention() an account has not marked "This was me", on whichever device: the bell counts it."""
    found = attention(str(user.get("id") or ""), now)
    if user.get("role_id") == "kid":
        without_addresses(found)
    activity = (user.get("preferences") or {}).get("activity")
    ok = set((activity if isinstance(activity, dict) else {}).get("ok") or [])
    wrong = found["wrong_passwords"]
    return {
        "new_devices": [d for d in found["new_devices"] if d["key"] not in ok],
        "wrong_passwords": wrong if wrong and wrong["key"] not in ok else None,
    }


# ---- what is new since the last look (syslog forwarding and alerts, backend/services/activity_watch.py)

_NEWER = {
    "change": (
        "change_record",
        f"SELECT {_CHANGE_COLS} FROM change_record WHERE id > ? AND linked = '' ORDER BY id LIMIT ?",
    ),
    "security": ("security_audit_log", "SELECT * FROM security_audit_log WHERE id > ? ORDER BY id LIMIT ?"),
    "event": (
        "events",
        "SELECT id, ts, last_ts, level, kind, link, title, message, details, count FROM events WHERE id > ? ORDER BY id LIMIT ?",
    ),
}


def _max_id(conn: Any, table: str) -> int:
    try:
        return int(conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0])
    except sqlite3.Error:
        return 0


def newest_ids() -> dict[str, int]:
    from backend.db import db_read_session
    from backend.users_db import users_db_session

    with db_read_session() as conn:
        out = {
            s: _max_id(conn, t)
            for s, t in (("change", "change_record"), ("file", "file_activity"), ("event", "events"))
        }
    with users_db_session(readonly=True) as conn:
        out["security"] = _max_id(conn, "security_audit_log")
    return out


def newer(last: dict[str, int], limit: int, homes: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Entries with an id past `last` in each store, oldest first, and the new high marks."""
    from backend.db import db_read_session
    from backend.users_db import users_db_session

    rows: list[dict[str, Any]] = []
    marks = dict(last)
    _flush_pending(Filters(sources=("change", "event")))
    builders = {"change": _change_row, "security": _security_row, "event": _event_row}
    for source, (_table, sql) in _NEWER.items():
        try:
            if source == "security":
                with users_db_session(readonly=True) as conn:
                    got = conn.execute(sql, (marks.get(source, 0), limit)).fetchall()
            else:
                with db_read_session() as conn:
                    got = conn.execute(sql, (marks.get(source, 0), limit)).fetchall()
        except sqlite3.Error:
            ignored(f"backend.services.activity_timeline.newer.{source}")
            continue
        for r in got:
            row = builders[source](r, homes)
            rows.append(row)
            marks[source] = max(marks.get(source, 0), int(row["id"]))
    try:
        with db_read_session() as conn:
            cols = _file_columns(conn)
            if cols:
                picked = [
                    c
                    for c in (
                        "id",
                        "ts",
                        "username",
                        "ip",
                        "action",
                        "path",
                        "target",
                        "detail",
                        "via",
                        "protocol",
                        "device",
                        "items",
                    )
                    if c in cols
                ]
                got = conn.execute(
                    f"SELECT {', '.join(picked)} FROM file_activity WHERE id > ? ORDER BY id LIMIT ?",
                    (marks.get("file", 0), limit),
                ).fetchall()
                for r in got:
                    row = _file_row(dict(zip(picked, r, strict=True)), homes)
                    rows.append(row)
                    marks["file"] = max(marks.get("file", 0), int(row["id"]))
    except sqlite3.Error:
        logger.debug("[Activity] new file activity could not be read", exc_info=True)
    rows.sort(key=lambda r: r["ts"])
    return rows, marks
