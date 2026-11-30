"""Kiboto health signal receiver (docs/HEALTH_SIGNAL.md): Python's standard library and SQLite.

Two listeners, so the dashboard is never on the public side:

  public (PORT, behind the website's reverse proxy)
    POST /v1/report   one anonymous report per install per week (installs opt in)
    GET  /v1/stats    totals for the last complete week, for anyone
  admin (ADMIN_PORT, published only where the maintainers are, e.g. the home network)
    GET  /            the dashboard
    GET  /api/summary installs per week and what they run, for the last 26 weeks

Stored per report: the random install id, the ISO week and the allow-listed fields below. The
sender's address and headers are never stored, and nothing is logged per request. Rows older
than 26 weeks are deleted every day. A flood of made-up installs is capped per hour.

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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

MAX_BODY_BYTES = 2048
KEEP_WEEKS = 26
NEW_INSTALLS_PER_HOUR = 1000
FIELDS = {
    "id": re.compile(r"^[0-9a-f]{32}$"),
    "version": re.compile(r"^[0-9A-Za-z.+-]{1,32}$"),
    "platform": re.compile(r"^[a-z0-9_]{1,24}$"),
    "arch": re.compile(r"^[A-Za-z0-9_]{1,16}$"),
    "variant": re.compile(r"^(full|core)$"),
    "drives": re.compile(r"^(0|1-2|3-4|5-8|9-16|17\+)$"),
}
EDITION = re.compile(r"^(os|companion|other)$")  # sent since 2.0.7; "unknown" before
FEATURES = frozenset({"containers", "backups", "ups", "lcd", "leds", "ai", "vms", "sso"})
BREAKDOWNS = ("version", "platform", "arch", "variant", "edition", "drives")
SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS reports (
  id TEXT NOT NULL, week TEXT NOT NULL, version TEXT NOT NULL, platform TEXT NOT NULL,
  arch TEXT NOT NULL, variant TEXT NOT NULL, drives TEXT NOT NULL, features TEXT NOT NULL,
  edition TEXT NOT NULL DEFAULT 'unknown', PRIMARY KEY (id, week)
);
CREATE INDEX IF NOT EXISTS idx_reports_week ON reports (week);
"""
HERE = os.path.dirname(os.path.abspath(__file__))


def iso_week(when: dt.date) -> str:
    year, week, _ = when.isocalendar()
    return f"{year}-W{week:02d}"


def validate(body: Any) -> tuple[dict[str, str] | None, str | None]:
    """The report as a row, or why not. Unknown fields are refused, not stored."""
    if not isinstance(body, dict):
        return None, "not an object"
    if body.get("schema") != 1:
        return None, "unknown schema"
    allowed = {*FIELDS, "schema", "features", "edition"}
    for key in body:
        if key not in allowed:
            return None, f"unknown field {key}"
    row: dict[str, str] = {}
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
    return row, None


class Store:
    """The reports database; one connection, used under a lock (a few writes a week per install)."""

    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA_SQL)
        self.lock = threading.Lock()
        self._hour = 0
        self._new_this_hour = 0

    def add(self, row: dict[str, str], today: dt.date, now: float) -> bool:
        """False when too many new installs arrived this hour (the report is not kept)."""
        week = iso_week(today)
        with self.lock:
            known = self.db.execute("SELECT 1 FROM reports WHERE id = ? LIMIT 1", (row["id"],)).fetchone()
            hour = int(now // 3600)
            if hour != self._hour:
                self._hour, self._new_this_hour = hour, 0
            if not known:
                if self._new_this_hour >= NEW_INSTALLS_PER_HOUR:
                    return False
                self._new_this_hour += 1
            self.db.execute(
                "INSERT OR REPLACE INTO reports (id, week, version, platform, arch, variant, drives, features, edition)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                ),
            )
            self.db.commit()
        return True

    def prune(self, today: dt.date) -> int:
        oldest = iso_week(today - dt.timedelta(weeks=KEEP_WEEKS))
        with self.lock:
            cur = self.db.execute("DELETE FROM reports WHERE week < ?", (oldest,))
            self.db.commit()
            return cur.rowcount

    def _rows(self, week: str) -> list[sqlite3.Row]:
        self.db.row_factory = sqlite3.Row
        try:
            return self.db.execute("SELECT * FROM reports WHERE week = ?", (week,)).fetchall()
        finally:
            self.db.row_factory = None

    def week_totals(self, week: str) -> dict[str, Any]:
        with self.lock:
            rows = self._rows(week)
        out: dict[str, Any] = {"week": week, "installs": len(rows)}
        for key in BREAKDOWNS:
            counts: dict[str, int] = {}
            for r in rows:
                counts[r[key]] = counts.get(r[key], 0) + 1
            out[key] = dict(sorted(counts.items(), key=lambda kv: -kv[1]))
        features: dict[str, int] = {}
        for r in rows:
            for f in filter(None, r["features"].split(",")):
                features[f] = features.get(f, 0) + 1
        out["features"] = dict(sorted(features.items(), key=lambda kv: -kv[1]))
        return out

    def summary(self, today: dt.date) -> dict[str, Any]:
        weeks = [iso_week(today - dt.timedelta(weeks=n)) for n in range(KEEP_WEEKS - 1, -1, -1)]
        with self.lock:
            counts = dict(self.db.execute("SELECT week, COUNT(*) FROM reports GROUP BY week").fetchall())
            first_seen = dict(self.db.execute("SELECT id, MIN(week) FROM reports GROUP BY id").fetchall())
        new_per_week: dict[str, int] = {}
        for week in first_seen.values():
            new_per_week[week] = new_per_week.get(week, 0) + 1
        last_complete = iso_week(today - dt.timedelta(weeks=1))
        return {
            "generated": today.isoformat(),
            "weeks": [{"week": w, "installs": counts.get(w, 0), "new": new_per_week.get(w, 0)} for w in weeks],
            "installs_ever": len(first_seen),
            "this_week": self.week_totals(iso_week(today)),
            "last_complete_week": self.week_totals(last_complete),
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
    store: Store
    server_version = "kiboto-health"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - no request log, ever
        return


class PublicHandler(_Quiet):
    def do_POST(self) -> None:
        if self.path != "/v1/report":
            return _json(self, 404, {"error": "not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = MAX_BODY_BYTES + 1
        if length > MAX_BODY_BYTES:
            return _json(self, 413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(length) or b"null")
        except (ValueError, UnicodeDecodeError):
            return _json(self, 400, {"error": "not JSON"})
        row, error = validate(body)
        if error or row is None:
            return _json(self, 400, {"error": error})
        if not self.store.add(row, dt.date.today(), time.time()):
            return _json(self, 429, {"error": "try again later"})
        self.send_response(204)
        self.end_headers()

    def do_GET(self) -> None:
        if self.path != "/v1/stats":
            return _json(self, 404, {"error": "not found"})
        week = iso_week(dt.date.today() - dt.timedelta(weeks=1))
        _json(
            self,
            200,
            self.store.week_totals(week),
            {"Cache-Control": "public, max-age=3600", "Access-Control-Allow-Origin": "*"},
        )


class AdminHandler(_Quiet):
    def do_GET(self) -> None:
        if self.path == "/api/summary":
            return _json(self, 200, self.store.summary(dt.date.today()), {"Cache-Control": "no-store"})
        if self.path in ("/", "/index.html"):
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
