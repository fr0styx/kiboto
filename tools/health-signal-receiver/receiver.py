"""Kiboto health signal receiver (docs/HEALTH_SIGNAL.md): Python's standard library and SQLite.

Two listeners, so the dashboard is never on the public side:

  public (PORT, behind the website's reverse proxy)
    POST /v1/report   one anonymous report per install per week (schema 1 or 2)
    GET  /v1/stats    totals for the last complete week, release builds only, groups under 5 hidden
  admin (ADMIN_PORT, published only where the maintainers are, e.g. the home network)
    GET  /            the dashboard
    GET  /api/summary installs per week and what they run, for the last 26 weeks
                      (?channel=release|main|dev|all&edition=...&version=...)

Stored per report: the random install id, the ISO week and the allow-listed fields below, each
from a fixed list or a range. The sender's address and headers are never stored, and nothing is
logged per request: only a count per day of the reports taken and refused (by a fixed reason).
Rows older than 26 weeks are deleted every day. A flood of made-up installs is capped per hour.

    python receiver.py            # DATA_DIR, PORT, ADMIN_PORT from the environment
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MAX_BODY_BYTES = 4096
KEEP_WEEKS = 26
NEW_INSTALLS_PER_HOUR = 1000
PUBLIC_MIN_GROUP = 5  # a group of fewer installs is left out of the public totals
FIELDS = {
    "id": re.compile(r"^[0-9a-f]{32}$"),
    "version": re.compile(r"^[0-9A-Za-z.+-]{1,32}$"),
    "platform": re.compile(r"^[a-z0-9_]{1,24}$"),
    "arch": re.compile(r"^[A-Za-z0-9_]{1,16}$"),
    "variant": re.compile(r"^(full|core)$"),
    "drives": re.compile(r"^(0|1-2|3-4|5-8|9-16|17\+)$"),
}
EDITION = re.compile(r"^(os|companion|other)$")  # sent since 2.0.7; "unknown" before
CHANNEL = re.compile(r"^(release|main|dev)$")  # sent since schema 2; "unknown" before
AGE = re.compile(r"^(0-1w|1-4w|1-6m|6m\+)$")
FEATURES = frozenset({"containers", "backups", "ups", "lcd", "leds", "ai", "vms", "sso"})
# The usage details (schema 2, only when the install turned them on): each from a fixed list or range
DETAIL_ONE_OF = {
    "language": ("en", "de", "es", "fr", "zh"),
    "ram": ("0-4", "4-8", "8-16", "16-32", "32+"),
    "cpu_cores": ("1-2", "3-4", "5-8", "9-16", "17+"),
    "gpu": ("none", "intel", "amd", "nvidia", "other"),
    "pools": ("0", "1", "2-3", "4+"),
    "capacity": ("0-1", "1-4", "4-16", "16-64", "64+"),
    "apps": ("0", "1-5", "6-15", "16-40", "41+"),
    "ai": ("none", "ollama", "ovms", "external"),
    "users": ("1", "2-5", "6-20", "21+"),
    "secure_boot": ("on", "off", "waiting"),
}
DETAIL_SETS = {
    "pool_fs": frozenset({"zfs", "btrfs", "ext4", "xfs", "mergerfs", "unraid", "other"}),
    "shares": frozenset({"smb", "nfs", "webdav", "sftp", "iscsi"}),
}
DETAIL_BOOLS = ("npu", "encrypted", "tpm", "boot_copies")
CATALOG_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
MAX_CATALOG_IDS = 60
DETAIL_KEYS = (*DETAIL_ONE_OF, *DETAIL_SETS, *DETAIL_BOOLS, "catalog", "from_version")
BREAKDOWNS = ("version", "channel", "platform", "arch", "variant", "edition", "drives", "age")
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS reports (
  id TEXT NOT NULL, week TEXT NOT NULL, version TEXT NOT NULL, platform TEXT NOT NULL,
  arch TEXT NOT NULL, variant TEXT NOT NULL, drives TEXT NOT NULL, features TEXT NOT NULL,
  edition TEXT NOT NULL DEFAULT 'unknown', PRIMARY KEY (id, week)
);
CREATE INDEX IF NOT EXISTS idx_reports_week ON reports (week);
CREATE TABLE IF NOT EXISTS installs (id TEXT PRIMARY KEY, first_week TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS daily (
  day TEXT NOT NULL, outcome TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (day, outcome)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# Columns added after the first version: an older database gets them in place, old rows keep working
ADDED_COLUMNS = {
    "channel": "TEXT NOT NULL DEFAULT 'unknown'",
    "age": "TEXT NOT NULL DEFAULT ''",
    "schema": "INTEGER NOT NULL DEFAULT 1",
    "details": "TEXT NOT NULL DEFAULT ''",
}
REASONS = (
    "not an object",
    "unknown schema",
    "unknown field",
    "bad field",
    "not JSON",
    "too large",
    "too many new installs",
)
HERE = os.path.dirname(os.path.abspath(__file__))


def iso_week(when: dt.date) -> str:
    year, week, _ = when.isocalendar()
    return f"{year}-W{week:02d}"


def reason_of(error: str) -> str:
    """The fixed reason a refusal is counted under (never the sender's own text)."""
    if error.startswith("unknown field"):
        return "unknown field"
    if error.startswith("bad "):
        return "bad field"
    return error if error in REASONS else "bad field"


def _details(body: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    out: dict[str, Any] = {}
    for key, allowed in DETAIL_ONE_OF.items():
        if key in body:
            if body[key] not in allowed:
                return None, f"bad {key}"
            out[key] = body[key]
    for key, allowed in DETAIL_SETS.items():
        if key in body:
            value = body[key]
            if not isinstance(value, list) or len(value) > len(allowed) or not all(v in allowed for v in value):
                return None, f"bad {key}"
            out[key] = sorted(set(value))
    for key in DETAIL_BOOLS:
        if key in body:
            if not isinstance(body[key], bool):
                return None, f"bad {key}"
            out[key] = body[key]
    if "catalog" in body:
        ids = body["catalog"]
        if (
            not isinstance(ids, list)
            or len(ids) > MAX_CATALOG_IDS
            or not all(isinstance(i, str) and CATALOG_ID.match(i) for i in ids)
        ):
            return None, "bad catalog"
        out["catalog"] = sorted(set(ids))
    if "from_version" in body:
        v = body["from_version"]
        if not isinstance(v, str) or (v and not FIELDS["version"].match(v)):
            return None, "bad from_version"
        out["from_version"] = v
    return out, None


def validate(body: Any) -> tuple[dict[str, Any] | None, str | None]:
    """The report as a row, or why not. Unknown fields are refused, not stored."""
    if not isinstance(body, dict):
        return None, "not an object"
    schema = body.get("schema")
    if schema not in (1, 2) or isinstance(schema, bool):
        return None, "unknown schema"
    allowed = {*FIELDS, "schema", "features", "edition"}
    if schema == 2:
        allowed |= {"channel", "age", *DETAIL_KEYS}
    for key in body:
        if key not in allowed:
            return None, f"unknown field {key}"
    row: dict[str, Any] = {"schema": schema}
    for key, pattern in FIELDS.items():
        value = body.get(key)
        if not isinstance(value, str) or not pattern.match(value):
            return None, f"bad {key}"
        row[key] = value
    edition = body.get("edition", "unknown")
    if edition != "unknown" and (not isinstance(edition, str) or not EDITION.match(edition)):
        return None, "bad edition"
    row["edition"] = edition
    features = body.get("features", [])
    if not isinstance(features, list) or len(features) > len(FEATURES) or not all(f in FEATURES for f in features):
        return None, "bad features"
    row["features"] = ",".join(sorted(set(features)))
    row["channel"], row["age"], row["details"] = "unknown", "", ""
    if schema == 2:
        channel = body.get("channel")
        if not isinstance(channel, str) or not CHANNEL.match(channel):
            return None, "bad channel"
        age = body.get("age")
        if not isinstance(age, str) or not AGE.match(age):
            return None, "bad age"
        details, error = _details(body)
        if error or details is None:
            return None, error
        row["channel"], row["age"] = channel, age
        row["details"] = json.dumps(details, sort_keys=True, separators=(",", ":")) if details else ""
    return row, None


def _version_key(v: str) -> list[Any]:
    return [int(p) if p.isdigit() else -1 for p in re.split(r"[.+-]", v)[:3]]


def channel_matches(row_channel: str, wanted: str) -> bool:
    """release takes the reports that say nothing (versions before 2.1.2, all releases then)."""
    if wanted in ("", "all"):
        return True
    if wanted == "release":
        return row_channel in ("release", "unknown")
    return row_channel == wanted


class Store:
    """The reports database; one connection, used under a lock (a few writes a week per install)."""

    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA_SQL)
        have = {r[1] for r in self.db.execute("PRAGMA table_info(reports)").fetchall()}
        for col, decl in ADDED_COLUMNS.items():
            if col not in have:
                self.db.execute(f"ALTER TABLE reports ADD COLUMN {col} {decl}")
        # the first week each install was seen, also for the rows from before this table existed
        self.db.execute("INSERT OR IGNORE INTO installs (id, first_week) SELECT id, MIN(week) FROM reports GROUP BY id")
        self.db.commit()
        self.lock = threading.Lock()
        self._hour = 0
        self._new_this_hour = 0

    def count(self, outcome: str, today: dt.date, now: float | None = None) -> None:
        """One more report taken ("accepted") or refused (by its fixed reason) today."""
        with self.lock:
            self.db.execute(
                "INSERT INTO daily (day, outcome, n) VALUES (?, ?, 1)"
                " ON CONFLICT(day, outcome) DO UPDATE SET n = n + 1",
                (today.isoformat(), outcome),
            )
            if outcome == "accepted":
                stamp = time.strftime("%Y-%m-%d %H:00 UTC", time.gmtime(time.time() if now is None else now))
                self.db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_report', ?)", (stamp,))
            self.db.commit()

    def add(self, row: dict[str, Any], today: dt.date, now: float) -> bool:
        """False when too many new installs arrived this hour (the report is not kept)."""
        week = iso_week(today)
        with self.lock:
            known = self.db.execute("SELECT 1 FROM installs WHERE id = ? LIMIT 1", (row["id"],)).fetchone()
            hour = int(now // 3600)
            if hour != self._hour:
                self._hour, self._new_this_hour = hour, 0
            if not known:
                if self._new_this_hour >= NEW_INSTALLS_PER_HOUR:
                    return False
                self._new_this_hour += 1
                self.db.execute("INSERT OR IGNORE INTO installs (id, first_week) VALUES (?, ?)", (row["id"], week))
            self.db.execute(
                "INSERT OR REPLACE INTO reports (id, week, version, platform, arch, variant, drives, features,"
                " edition, channel, age, schema, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    week,
                    row["version"],
                    row["platform"],
                    row["arch"],
                    row["variant"],
                    row["drives"],
                    row["features"],
                    row["edition"],
                    row.get("channel", "unknown"),
                    row.get("age", ""),
                    int(row.get("schema", 1)),
                    row.get("details", ""),
                ),
            )
            self.db.commit()
        return True

    def prune(self, today: dt.date) -> int:
        oldest = iso_week(today - dt.timedelta(weeks=KEEP_WEEKS))
        with self.lock:
            cur = self.db.execute("DELETE FROM reports WHERE week < ?", (oldest,))
            self.db.execute("DELETE FROM installs WHERE id NOT IN (SELECT id FROM reports)")
            self.db.execute("DELETE FROM daily WHERE day < ?", ((today - dt.timedelta(days=60)).isoformat(),))
            self.db.commit()
            return cur.rowcount

    def _all_rows(self) -> list[dict[str, Any]]:
        self.db.row_factory = sqlite3.Row
        try:
            rows = self.db.execute("SELECT * FROM reports").fetchall()
        finally:
            self.db.row_factory = None
        return [dict(r) for r in rows]

    @staticmethod
    def _filtered(rows: list[dict[str, Any]], channel: str, edition: str, version: str) -> list[dict[str, Any]]:
        return [
            r
            for r in rows
            if channel_matches(r["channel"], channel)
            and (not edition or r["edition"] == edition)
            and (not version or r["version"] == version)
        ]

    @staticmethod
    def _totals(week: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {"week": week, "installs": len(rows)}
        for key in BREAKDOWNS:
            counts: dict[str, int] = {}
            for r in rows:
                value = r.get(key) or ("unknown" if key != "age" else "")
                if value:
                    counts[value] = counts.get(value, 0) + 1
            out[key] = dict(sorted(counts.items(), key=lambda kv: -kv[1]))
        features: dict[str, int] = {}
        for r in rows:
            for f in filter(None, r["features"].split(",")):
                features[f] = features.get(f, 0) + 1
        out["features"] = dict(sorted(features.items(), key=lambda kv: -kv[1]))
        # features come with every schema 1 report, and with schema 2 only beside the usage details
        out["features_installs"] = sum(1 for r in rows if int(r.get("schema") or 1) == 1 or r.get("details"))
        details: dict[str, dict[str, int]] = {}
        with_details = 0
        for r in rows:
            d = json.loads(r["details"]) if r.get("details") else {}
            if not d:
                continue
            with_details += 1
            for key, value in d.items():
                values = (
                    value
                    if isinstance(value, list)
                    else [("yes" if value else "no") if isinstance(value, bool) else value]
                )
                bucket = details.setdefault(key, {})
                for v in values:
                    if v != "":
                        bucket[str(v)] = bucket.get(str(v), 0) + 1
        out["details_installs"] = with_details
        out["details"] = {k: dict(sorted(v.items(), key=lambda kv: -kv[1])) for k, v in sorted(details.items())}
        return out

    def week_totals(self, week: str, channel: str = "all", edition: str = "", version: str = "") -> dict[str, Any]:
        with self.lock:
            rows = [r for r in self._all_rows() if r["week"] == week]
        return self._totals(week, self._filtered(rows, channel, edition, version))

    def public_totals(self, week: str) -> dict[str, Any]:
        """The last complete week for anyone: release builds only, no group of fewer than 5 installs."""
        totals = self.week_totals(week, channel="release")
        out: dict[str, Any] = {"week": week, "installs": totals["installs"]}
        for key in (*BREAKDOWNS, "features"):
            if key == "channel":
                continue
            counts = totals[key]
            kept = {k: v for k, v in counts.items() if v >= PUBLIC_MIN_GROUP}
            out[key] = kept
            hidden = sum(counts.values()) - sum(kept.values())
            if hidden:
                out.setdefault("hidden", {})[key] = hidden
        return out

    def summary(self, today: dt.date, channel: str = "release", edition: str = "", version: str = "") -> dict[str, Any]:
        weeks = [iso_week(today - dt.timedelta(weeks=n)) for n in range(KEEP_WEEKS - 1, -1, -1)]
        with self.lock:
            all_rows = self._all_rows()
            first_week = dict(self.db.execute("SELECT id, first_week FROM installs").fetchall())
            daily = self.db.execute(
                "SELECT day, outcome, n FROM daily WHERE day >= ? ORDER BY day",
                ((today - dt.timedelta(days=13)).isoformat(),),
            ).fetchall()
            last = self.db.execute("SELECT value FROM meta WHERE key = 'last_report'").fetchone()
        rows = self._filtered(all_rows, channel, edition, version)
        by_week: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            by_week.setdefault(r["week"], []).append(r)
        per_week = []
        previous: set[str] = set()
        for w in weeks:
            ids = {r["id"] for r in by_week.get(w, [])}
            new = sum(1 for i in ids if first_week.get(i) == w)
            kept = len(ids & previous)
            per_week.append(
                {
                    "week": w,
                    "installs": len(ids),
                    "new": new,
                    "returning": len(ids) - new,
                    "kept_from_last_week": kept,
                    "last_week": len(previous),
                }
            )
            previous = ids
        # versions per week (the 6 most reported, the rest as "other")
        top = sorted({r["version"] for r in rows}, key=_version_key, reverse=True)
        counts_all: dict[str, int] = {}
        for r in rows:
            counts_all[r["version"]] = counts_all.get(r["version"], 0) + 1
        shown_versions = sorted(counts_all, key=lambda v: -counts_all[v])[:6]
        adoption = []
        for w in weeks:
            vc: dict[str, int] = {}
            for r in by_week.get(w, []):
                v = r["version"] if r["version"] in shown_versions else "other"
                vc[v] = vc.get(v, 0) + 1
            adoption.append({"week": w, "versions": vc})
        this_week = self._totals(iso_week(today), by_week.get(iso_week(today), []))
        last_complete_week = iso_week(today - dt.timedelta(weeks=1))
        last_complete = self._totals(last_complete_week, by_week.get(last_complete_week, []))
        shown = last_complete if last_complete["installs"] else this_week
        # how far behind the newest version reported in these weeks each install of the shown week is
        order = {v: i for i, v in enumerate(top)}
        behind: dict[str, int] = {}
        for r in by_week.get(shown["week"], []):
            n = order.get(r["version"], 0)
            label = "latest" if n == 0 else ("3+" if n >= 3 else str(n))
            behind[label] = behind.get(label, 0) + 1
        health: dict[str, dict[str, int]] = {}
        for day, outcome, n in daily:
            health.setdefault(day, {})[outcome] = n
        return {
            "generated": today.isoformat(),
            "filters": {
                "channel": channel or "all",
                "edition": edition,
                "version": version,
                "channels": sorted({r["channel"] for r in all_rows}),
                "editions": sorted({r["edition"] for r in all_rows}),
                "versions": sorted({r["version"] for r in all_rows}, key=_version_key, reverse=True),
            },
            "weeks": per_week,
            "installs_ever": len({r["id"] for r in rows}),
            "this_week": this_week,
            "last_complete_week": last_complete,
            "shown_week": shown["week"],
            "adoption": {"versions": [*shown_versions, "other"], "weeks": adoption},
            "latest_version": top[0] if top else "",
            "behind_latest": behind,
            "health": {
                "days": [{"day": d, **health[d]} for d in sorted(health)],
                "last_report": last[0] if last else "",
            },
        }


def _json(handler: BaseHTTPRequestHandler, status: int, data: Any, extra: dict[str, str] | None = None) -> None:
    body = json.dumps(data).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("X-Content-Type-Options", "nosniff")
    for k, v in (extra or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body)


class _Quiet(BaseHTTPRequestHandler):
    timeout = 15  # a connection that stalls (sends a byte a minute) gives its thread back
    store: Store
    server_version = "kiboto-health"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - no request log, ever
        return


class PublicHandler(_Quiet):
    def _refuse(self, status: int, error: str) -> None:
        self.store.count(reason_of(error), dt.date.today())
        _json(self, status, {"error": error})

    def do_POST(self) -> None:
        if self.path != "/v1/report":
            return _json(self, 404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = MAX_BODY_BYTES + 1
        if length < 0 or length > MAX_BODY_BYTES:  # -1 read until the sender closed: no limit at all
            return self._refuse(413, "too large")
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except (ValueError, UnicodeDecodeError):
            return self._refuse(400, "not JSON")
        row, error = validate(body)
        if error or row is None:
            return self._refuse(400, error or "bad field")
        if not self.store.add(row, dt.date.today(), time.time()):
            return self._refuse(429, "too many new installs")
        self.store.count("accepted", dt.date.today())
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        if self.path != "/v1/stats":
            return _json(self, 404, {"error": "not found"})
        week = iso_week(dt.date.today() - dt.timedelta(weeks=1))
        _json(
            self,
            200,
            self.store.public_totals(week),
            {"Cache-Control": "public, max-age=3600", "Access-Control-Allow-Origin": "*"},
        )


def _one(query: dict[str, list[str]], key: str, pattern: str, default: str = "") -> str:
    value = (query.get(key) or [default])[0]
    return value if re.fullmatch(pattern, value) else default


class AdminHandler(_Quiet):
    def do_GET(self) -> None:
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/api/summary":
            q = urllib.parse.parse_qs(url.query)
            summary = self.store.summary(
                dt.date.today(),
                channel=_one(q, "channel", r"release|main|dev|all", "release"),
                edition=_one(q, "edition", r"os|companion|other|unknown"),
                version=_one(q, "version", r"[0-9A-Za-z.+-]{1,32}"),
            )
            return _json(self, 200, summary, {"Cache-Control": "no-store"})
        if url.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                page = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'",
            )
            self.end_headers()
            self.wfile.write(page)
            return None
        return _json(self, 404, {"error": "not found"})


def serve(data_dir: str, port: int, admin_port: int) -> None:
    store = Store(os.path.join(data_dir, "reports.db"))
    store.prune(dt.date.today())
    public = ThreadingHTTPServer(("0.0.0.0", port), type("P", (PublicHandler,), {"store": store}))
    admin = ThreadingHTTPServer(("0.0.0.0", admin_port), type("A", (AdminHandler,), {"store": store}))
    threading.Thread(target=admin.serve_forever, daemon=True, name="admin").start()

    def daily() -> None:
        while True:
            time.sleep(86400)
            store.prune(dt.date.today())

    threading.Thread(target=daily, daemon=True, name="prune").start()
    print(f"kiboto-health: public :{port}, admin :{admin_port}, data {data_dir}", flush=True)
    public.serve_forever()


if __name__ == "__main__":
    serve(
        os.environ.get("DATA_DIR", "/data"),
        int(os.environ.get("PORT", "8090")),
        int(os.environ.get("ADMIN_PORT", "8091")),
    )
