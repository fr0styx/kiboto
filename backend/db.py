import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from itertools import groupby
from typing import Any, Optional, cast

from backend.config import DB_PATH, logger
from backend.ignored_errors import ignored

_DB_LOCK = threading.RLock()


def get_db_connection() -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    return connect("history", DB_PATH, row_factory=False)


@contextmanager
def db_session():
    """Thread-safe SQLite session context manager ensuring commit, rollback on error, and guaranteed connection closure."""
    with _DB_LOCK:
        conn = get_db_connection()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


@contextmanager
def db_read_session():
    """A connection for reads only, without the global write lock: WAL lets readers run
    alongside the writer, so history and SMART queries don't queue behind writes (ARCH-7)."""
    from backend.sqlite_conn import pooled_readonly

    with pooled_readonly("history", DB_PATH, row_factory=False) as conn:
        yield conn


_LAST_PRUNE_TS: int = 0

# the AI request log (services/ai_access.py): who asked what kind of question, never the text
AI_REQUESTS_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS ai_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER NOT NULL,
        username TEXT NOT NULL,
        role TEXT NOT NULL,
        kind TEXT NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        web INTEGER NOT NULL DEFAULT 0,
        outcome TEXT NOT NULL,
        ms INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_ai_requests_ts ON ai_requests(ts DESC)",
)

# Every change made through Kiboto's API (backend/services/change_record.py): who, when, from where,
# which route and how it ended; never a body, header or cookie. Kept a year, like the security log.
CHANGE_RECORD_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS change_record (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        user_id TEXT NOT NULL DEFAULT '',
        username TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL DEFAULT '',
        origin TEXT NOT NULL DEFAULT 'person',
        via TEXT NOT NULL DEFAULT '',
        ip TEXT NOT NULL DEFAULT '',
        device TEXT NOT NULL DEFAULT '',
        method TEXT NOT NULL,
        route TEXT NOT NULL,
        path TEXT NOT NULL DEFAULT '',
        label TEXT NOT NULL DEFAULT '',
        area TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'settings',
        status INTEGER NOT NULL DEFAULT 0,
        result TEXT NOT NULL DEFAULT '',
        cid TEXT NOT NULL DEFAULT '',
        linked TEXT NOT NULL DEFAULT '',
        details TEXT NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_change_record_ts ON change_record(ts)",
    "CREATE INDEX IF NOT EXISTS idx_change_record_user ON change_record(user_id, ts)",
    "CREATE INDEX IF NOT EXISTS idx_change_record_name ON change_record(username COLLATE NOCASE, ts)",
    "CREATE INDEX IF NOT EXISTS idx_change_record_ip ON change_record(ip, ts)",
)

# One connection kept open for the history writers (metrics, SMART): no connect and PRAGMAs
# per write, and the WAL file is not created and deleted around every row (PERF-3).
_HISTORY: dict[str, Any] = {"conn": None, "path": None, "ino": None}
_METRICS_COLS: dict[str, set[str]] = {}


def _history_conn() -> sqlite3.Connection:
    path = DB_PATH
    try:
        ino = os.stat(path).st_ino
    except OSError:
        ino = None
    h = _HISTORY
    if h["conn"] is None or h["path"] != path or h["ino"] != ino or ino is None:
        if h["conn"] is not None:
            try:
                h["conn"].close()
            except sqlite3.Error:
                logger.debug("backend.db._history_conn: close failed", exc_info=True)
        conn = get_db_connection()
        h.update(conn=conn, path=path, ino=os.stat(path).st_ino)
        return conn
    return cast(sqlite3.Connection, h["conn"])


@contextmanager
def history_session():
    """Like db_session, on the long-lived history connection."""
    with _DB_LOCK:
        conn = _history_conn()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def close_history_connection() -> None:
    with _DB_LOCK:
        if _HISTORY["conn"] is not None:
            try:
                _HISTORY["conn"].close()
            except sqlite3.Error:
                logger.debug("backend.db.close_history_connection: close failed", exc_info=True)
        _HISTORY.update(conn=None, path=None, ino=None)


def create_events_table(conn: sqlite3.Connection) -> None:
    """The event log's entries, kept 90 days (SET-13, backend/event_store.py)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY,
            ts INTEGER NOT NULL,
            last_ts INTEGER NOT NULL,
            level TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            message TEXT NOT NULL DEFAULT '',
            details TEXT NOT NULL DEFAULT '',
            count INTEGER NOT NULL DEFAULT 1
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_events_last_ts ON events(last_ts)")


def _create_activity_tables(conn: sqlite3.Connection) -> None:
    """The event log and the change record (backend/event_store.py, backend/services/change_record.py)."""
    create_events_table(conn)
    for sql in CHANGE_RECORD_SCHEMA:
        conn.execute(sql)


def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    try:
        with db_session() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS metrics (
                    ts INTEGER PRIMARY KEY,
                    cpu_temp REAL,
                    cpu_util REAL,
                    mem_pct REAL,
                    disks_json TEXT,
                    fans_json TEXT,
                    net_rx_bytes_sec REAL DEFAULT 0.0,
                    net_tx_bytes_sec REAL DEFAULT 0.0,
                    disk_read_bytes_sec REAL DEFAULT 0.0,
                    disk_write_bytes_sec REAL DEFAULT 0.0
                )
            """)
            conn.execute("DROP INDEX IF EXISTS idx_metrics_ts")
            # the backend's own memory every 10 minutes (services/memory_watch.py)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_samples (
                    ts INTEGER PRIMARY KEY,
                    pid INTEGER,
                    uptime_s INTEGER,
                    rss_kb INTEGER,
                    anon_kb INTEGER,
                    file_kb INTEGER,
                    threads INTEGER
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS copy_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER,
                    source TEXT,
                    dest TEXT,
                    files_count INTEGER,
                    total_bytes INTEGER,
                    status TEXT,
                    checksum_verified INTEGER DEFAULT 0,
                    duration_sec REAL DEFAULT 0.0,
                    error TEXT DEFAULT ''
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_copy_history_ts ON copy_history(ts DESC)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS smart_history (
                    ts INTEGER NOT NULL,
                    dev TEXT NOT NULL,
                    temp REAL,
                    reallocated_sectors INTEGER DEFAULT 0,
                    pending_sectors INTEGER DEFAULT 0,
                    offline_uncorrectable INTEGER DEFAULT 0,
                    crc_errors INTEGER DEFAULT 0,
                    nvme_pct_used INTEGER DEFAULT 0,
                    nvme_media_errors INTEGER DEFAULT 0,
                    power_on_hours INTEGER DEFAULT 0,
                    command_timeouts INTEGER DEFAULT 0,
                    spin_retries INTEGER DEFAULT 0,
                    reported_uncorrectable INTEGER, nvme_err_entries INTEGER, nonmedium_errors INTEGER,
                    PRIMARY KEY (ts, dev)
                )
            """)
            # columns added after these tables first shipped (metrics rates, power-on hours): ARC-8
            from backend.db_schema import ensure_columns

            ensure_columns(conn, "history.db")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_smart_history_dev_ts ON smart_history(dev, ts DESC)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_smart_history_serial ON smart_history(serial, ts DESC)")
            # one row per drive per day (UTC) for the 1-year charts: kept DAILY_KEEP_DAYS, from the
            # samples smart_history stores (no extra reading of any drive)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS smart_daily (
                    day INTEGER NOT NULL,
                    dev TEXT NOT NULL,
                    temp_min REAL,
                    temp_max REAL,
                    wear INTEGER,
                    written_tb REAL,
                    PRIMARY KEY (day, dev)
                )
            """)
            # every S.M.A.R.T. value of a drive over time, by serial (Drive Health: "Every value")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS smart_attributes (
                    ts INTEGER NOT NULL,
                    serial TEXT NOT NULL,
                    attr TEXT NOT NULL,
                    name TEXT,
                    value INTEGER,
                    worst INTEGER,
                    thresh INTEGER,
                    raw INTEGER,
                    PRIMARY KEY (serial, attr, ts)
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS ups_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_sec REAL DEFAULT 0.0,
                    start_battery_pct REAL,
                    end_battery_pct REAL,
                    min_line_volts REAL,
                    max_load_pct REAL,
                    action_taken TEXT DEFAULT '',
                    details TEXT DEFAULT ''
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_ups_events_ts ON ups_events(ts DESC)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS smart_test_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts INTEGER NOT NULL,
                    dev TEXT NOT NULL,
                    model TEXT DEFAULT '',
                    serial TEXT DEFAULT '',
                    is_nvme INTEGER NOT NULL DEFAULT 0,
                    test_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    passed INTEGER NOT NULL DEFAULT 1,
                    duration_sec REAL DEFAULT 0.0,
                    power_on_hours INTEGER DEFAULT 0,
                    temp_start REAL,
                    temp_end REAL,
                    lba_first_error TEXT DEFAULT '-',
                    summary TEXT DEFAULT '',
                    recommendation TEXT DEFAULT '',
                    report_markdown TEXT DEFAULT '',
                    raw_details_json TEXT DEFAULT ''
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_smart_test_history_dev_ts ON smart_test_history(dev, ts DESC)")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS app_config (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            _create_file_activity(conn)
            _create_activity_tables(conn)
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")


def _create_file_activity(conn: sqlite3.Connection) -> None:
    """Who did what to which file, kept 90 days (FEAT-12, backend/services/file_activity.py)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS file_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            username TEXT NOT NULL DEFAULT '',
            ip TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            path TEXT NOT NULL,
            target TEXT NOT NULL DEFAULT '',
            detail TEXT NOT NULL DEFAULT '',
            via TEXT NOT NULL DEFAULT '',
            protocol TEXT NOT NULL DEFAULT '',
            device TEXT NOT NULL DEFAULT '',
            items INTEGER DEFAULT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_file_activity_ts ON file_activity(ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_file_activity_user ON file_activity(username, id)")
    # one person's own entries, newest first, whatever case the name was written in (Files' Recent
    # list, the export): without it each look walked the whole log (A11-PERF-16)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_file_activity_user_lower ON file_activity(lower(username), id)")


def get_app_config_value(key: str, default: Any = None) -> Any:
    """Retrieves a persistent configuration object from the SQLite database."""
    try:
        with db_session() as conn:
            cur = conn.execute("SELECT value_json FROM app_config WHERE key = ?", (key,))
            row = cur.fetchone()
            if row and row[0]:
                return json.loads(row[0])
    except Exception as e:
        logger.debug("[DB] Error getting app_config for %s: %s", key, e)
    return default


def set_app_config_value(key: str, val: Any) -> None:
    """Persists a configuration object to the SQLite database with atomic transaction."""
    try:
        val_str = json.dumps(val)
        now = time.time()
        with db_session() as conn:
            conn.execute(
                """INSERT INTO app_config (key, value_json, updated_at)
                   VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at""",
                (key, val_str, now),
            )
    except Exception as e:
        logger.warning(f"[DB] Error saving app_config for {key}: {e}")


def _compact_disks_for_history(disks: list) -> list[dict[str, Any]]:
    """Projects full drive telemetry dicts down to the three chart fields (`name`, `temp`, `standby`)."""
    out: list[dict[str, Any]] = []
    for d in disks or []:
        if not isinstance(d, dict) or not d.get("name"):
            continue
        out.append({"name": d["name"], "temp": d.get("temp"), "standby": bool(d.get("standby"))})
    return out


def log_metrics(
    ts: int,
    cpu_temp: float,
    cpu_util: float,
    mem_pct: float,
    disks: list,
    fans: list,
    net_rx_bytes_sec: float = 0.0,
    net_tx_bytes_sec: float = 0.0,
    disk_read_bytes_sec: float = 0.0,
    disk_write_bytes_sec: float = 0.0,
):
    try:
        disks_payload = json.dumps(_compact_disks_for_history(disks), separators=(",", ":"))
        fans_payload = json.dumps(fans, separators=(",", ":"))
        with history_session() as conn:
            cols = _METRICS_COLS.get(DB_PATH)
            if cols is None:
                cols = _METRICS_COLS[DB_PATH] = {
                    row[1] for row in conn.execute("PRAGMA table_info(metrics)").fetchall()
                }
            if "net_rx_bytes_sec" in cols:
                conn.execute(
                    """INSERT INTO metrics
                       (ts, cpu_temp, cpu_util, mem_pct, disks_json, fans_json, net_rx_bytes_sec, net_tx_bytes_sec, disk_read_bytes_sec, disk_write_bytes_sec)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        ts,
                        cpu_temp,
                        cpu_util,
                        mem_pct,
                        disks_payload,
                        fans_payload,
                        float(net_rx_bytes_sec or 0.0),
                        float(net_tx_bytes_sec or 0.0),
                        float(disk_read_bytes_sec or 0.0),
                        float(disk_write_bytes_sec or 0.0),
                    ),
                )
            else:
                conn.execute(
                    "INSERT INTO metrics (ts, cpu_temp, cpu_util, mem_pct, disks_json, fans_json) VALUES (?, ?, ?, ?, ?, ?)",
                    (ts, cpu_temp, cpu_util, mem_pct, disks_payload, fans_payload),
                )
            # Prune records older than 30 days (2,592,000 seconds) periodically (hourly)
            global _LAST_PRUNE_TS
            if ts - _LAST_PRUNE_TS >= 3600:
                conn.execute("DELETE FROM metrics WHERE ts < ?", (ts - 2592000,))
                _LAST_PRUNE_TS = ts
    except Exception as db_e:
        logger.info(f"[Kiboto] DB Log Error: {db_e}")


# What each range of the history chart covers: (seconds back, seconds per point; 0 = every sample)
_HISTORY_RANGES = {
    "1h": (3600, 0),
    "6h": (21600, 0),
    "24h": (86400, 0),
    "7d": (86400 * 7, 1800),
    "30d": (86400 * 30, 7200),
}
_HISTORY_NUMBERS = ("cpu_temp", "cpu_util", "mem_pct", "net_rx", "net_tx", "disk_read", "disk_write")


def stored_readings(column: str, since: int) -> list[tuple[int, Any]]:
    """(ts, value) of each stored reading since a moment, oldest first; the value of disks_json is the list of the
    drives. None when they cannot be read."""
    if column not in ("cpu_temp", "cpu_util", "mem_pct", "disks_json"):
        return []
    try:
        with db_read_session() as conn:
            sql = f"SELECT ts, {column} FROM metrics WHERE ts >= ? ORDER BY ts ASC"  # noqa: S608 - from the list above
            rows = conn.execute(sql, (since,)).fetchall()
    except (sqlite3.Error, OSError):
        logger.debug("[DB] the stored readings could not be read", exc_info=True)
        return []
    return [(ts, _json_list(value) if column == "disks_json" else value) for ts, value in rows]


def _json_list(text: Any) -> list:
    if not text:
        return []
    try:
        value = json.loads(text)
    except ValueError:
        return []
    return value if isinstance(value, list) else []


def _mean(values: list, digits: int = 1) -> float | None:
    return round(sum(values) / len(values), digits) if values else None


def _history_sample(row: Any) -> dict[str, Any]:
    """One stored sample as the chart reads it. A sleeping drive is stored with the last
    temperature it had; that is not a measurement, so it carries no value here (SET-13: the
    chart drew a flat line and a number for a drive that was asleep)."""
    drives = []
    for d in _json_list(row["disks_json"]):
        if not isinstance(d, dict) or not d.get("name"):
            continue
        asleep = bool(d.get("standby"))
        temp = d.get("temp")
        measured = isinstance(temp, (int, float)) and not isinstance(temp, bool) and not asleep
        drives.append({"name": d["name"], "temp": temp if measured else None, "standby": asleep})
    sample: dict[str, Any] = {"ts": row["ts"]}
    for key in _HISTORY_NUMBERS:
        sample[key] = round(row[key], 1) if row[key] else 0
    sample["disks"] = drives
    sample["fans"] = [
        f if isinstance(f, (int, float)) and not isinstance(f, bool) else None for f in _json_list(row["fans_json"])
    ]
    return sample


def _history_point(ts: int, samples: list[dict[str, Any]]) -> dict[str, Any]:
    """The average of one period's samples: each drive over the samples in which it was awake
    (asleep in all of them: no value), each fan over the samples that have a reading. The 7 and
    30 day views averaged the processor and memory and took one arbitrary sample's drives and fans."""
    point: dict[str, Any] = {"ts": ts}
    for key in _HISTORY_NUMBERS:
        point[key] = _mean([s[key] for s in samples]) or 0
    temps: dict[str, list] = {}
    for s in samples:
        for d in s["disks"]:
            seen = temps.setdefault(d["name"], [])
            if d["temp"] is not None:
                seen.append(d["temp"])
    point["disks"] = [{"name": name, "temp": _mean(seen), "standby": not seen} for name, seen in temps.items()]
    fans = []
    for i in range(max((len(s["fans"]) for s in samples), default=0)):
        speed = _mean([s["fans"][i] for s in samples if i < len(s["fans"]) and s["fans"][i] is not None], 0)
        fans.append(None if speed is None else int(speed))
    point["fans"] = fans
    point["samples"] = len(samples)
    return point


def query_history(range_str: str = "24h"):
    """The history chart's points, oldest first: every sample for a day or less, averages per
    half hour for 7 days and per two hours for 30 days."""
    span, period = _HISTORY_RANGES.get(range_str, _HISTORY_RANGES["24h"])
    cutoff = int(time.time()) - span
    with db_read_session() as conn:
        conn.row_factory = sqlite3.Row
        cols = {row[1] for row in conn.execute("PRAGMA table_info(metrics)").fetchall()}
        rates = (
            "net_rx_bytes_sec AS net_rx, net_tx_bytes_sec AS net_tx, "
            "disk_read_bytes_sec AS disk_read, disk_write_bytes_sec AS disk_write"
            if "net_rx_bytes_sec" in cols
            else "0.0 AS net_rx, 0.0 AS net_tx, 0.0 AS disk_read, 0.0 AS disk_write"
        )
        rows = conn.execute(
            "SELECT ts, cpu_temp, cpu_util, mem_pct, disks_json, fans_json, " + rates + " FROM metrics"
            " WHERE ts > ? ORDER BY ts ASC",
            (cutoff,),
        )
        samples = (_history_sample(row) for row in rows)
        if not period:
            return list(samples)
        # SQL already orders the rows. Keep only one period of decoded drives and fans.
        periods = groupby(samples, key=lambda sample: sample["ts"] // period * period)
        return [_history_point(ts, list(group)) for ts, group in periods]


def log_copy_event(
    ts: int,
    source: str,
    dest: str,
    files_count: int,
    total_bytes: int,
    status: str,
    checksum_verified: bool = False,
    duration_sec: float = 0.0,
    error: str = "",
):
    try:
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO copy_history (ts, source, dest, files_count, total_bytes, status, checksum_verified, duration_sec, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    source,
                    dest,
                    files_count,
                    total_bytes,
                    status,
                    1 if checksum_verified else 0,
                    round(duration_sec, 2),
                    str(error or ""),
                ),
            )
            # Prune old records past 500 entries
            conn.execute(
                """
                DELETE FROM copy_history WHERE id NOT IN (
                    SELECT id FROM copy_history ORDER BY ts DESC LIMIT 500
                )
                """
            )
    except Exception as db_e:
        logger.info(f"[Kiboto] DB Copy Log Error: {db_e}")


def query_copy_history(limit: int = 50):
    try:
        with db_session() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT id, ts, source, dest, files_count, total_bytes, status, checksum_verified, duration_sec, error
                FROM copy_history
                ORDER BY ts DESC
                LIMIT ?
                """,
                (max(1, min(200, limit)),),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "ts": r["ts"],
                    "source": r["source"],
                    "dest": r["dest"],
                    "files_count": r["files_count"],
                    "total_bytes": r["total_bytes"],
                    "status": r["status"],
                    "checksum_verified": bool(r["checksum_verified"]),
                    "duration_sec": r["duration_sec"],
                    "error": r["error"],
                }
                for r in rows
            ]
    except Exception as db_e:
        logger.info(f"[Kiboto] DB Query Copy History Error: {db_e}")
        return []


SMART_HISTORY_EVERY_SECS = 600  # a row at least this often while nothing changes
SMART_HISTORY_TEMP_STEP = 3.0  # a temperature move this large (°C) is stored at once
_SMART_STORED: dict[tuple[str, str], tuple[int, tuple, float | None]] = {}
_SMART_PRUNED: dict[str, int] = {}
_SERIAL_AT: dict[tuple[str, str], str] = {}  # (db, dev) -> the serial its rows belong to
PARKED = "~"  # rows of a drive that left its device name wait under "~<serial>" until it is seen again
NO_SERIAL = ("", "unknown", "n/a", "none", "0")


def _newest_serial(conn: sqlite3.Connection, dev: str) -> str | None:
    row = conn.execute(
        "SELECT serial FROM smart_history WHERE dev = ? AND serial IS NOT NULL AND serial != '' "
        "ORDER BY ts DESC LIMIT 1",
        (dev,),
    ).fetchone()
    return row[0] if row else None


def _move_rows(conn: sqlite3.Connection, src: str, dst: str) -> None:
    conn.execute("UPDATE OR REPLACE smart_history SET dev = ? WHERE dev = ?", (dst, src))
    conn.execute("UPDATE OR REPLACE smart_daily SET dev = ? WHERE dev = ?", (dst, src))
    for d in (src, dst):
        _SMART_STORED.pop((DB_PATH, d), None)
        _SERIAL_AT.pop((DB_PATH, d), None)


def follow_drive(conn: sqlite3.Connection, dev: str, serial: str) -> None:
    """Keeps a drive's history with the drive, not its device name: device names (sdb, sdc) can
    change at a reboot or when drives are added. When `dev` now holds another drive, the rows
    there are set aside under the old drive's serial, and this drive's own rows (set aside
    earlier, or still under the name it had before) come to `dev`."""
    key = (DB_PATH, dev)
    if _SERIAL_AT.get(key) == serial:
        return
    before = _newest_serial(conn, dev)
    if before and before != serial:
        _move_rows(conn, dev, PARKED + before)
    if before != serial:
        row = conn.execute(
            "SELECT dev FROM smart_history WHERE serial = ? AND dev != ? ORDER BY ts DESC LIMIT 1", (serial, dev)
        ).fetchone()
        if row and (row[0].startswith(PARKED) or _newest_serial(conn, row[0]) == serial):
            _move_rows(conn, row[0], dev)
    _SERIAL_AT[key] = serial


def _smart_counters(metrics: dict) -> tuple:
    return tuple(
        int(metrics.get(k, 0) or 0)
        for k in (
            "realloc",
            "pending",
            "offline",
            "crc",
            "nvme_used",
            "nvme_media_err",
            "timeouts",
            "spin_retries",
            "reported_uncorrect",
            "nvme_err_entries",
            "nonmedium",
        )
    )


def _smart_row_due(conn: sqlite3.Connection, ts: int, dev: str, temp: float | None, counters: tuple) -> bool:
    """A SMART sample is stored when a counter changes, the temperature moves, or every 10 minutes (PERF-3)."""
    key = (DB_PATH, dev)
    last = _SMART_STORED.get(key)
    if last is None:
        row = conn.execute(
            "SELECT ts, reallocated_sectors, pending_sectors, offline_uncorrectable, crc_errors, nvme_pct_used, "
            "nvme_media_errors, command_timeouts, spin_retries, reported_uncorrectable, nvme_err_entries, "
            "nonmedium_errors, temp FROM smart_history WHERE dev = ? ORDER BY ts DESC LIMIT 1",
            (dev,),
        ).fetchone()
        if row is None:
            return True
        last = (row[0], tuple(int(v or 0) for v in row[1:12]), row[12])
        _SMART_STORED[key] = last
    last_ts, last_counters, last_temp = last
    if counters != last_counters:
        return True
    if temp is not None and (last_temp is None or abs(temp - last_temp) >= SMART_HISTORY_TEMP_STEP):
        return True
    return ts - last_ts >= SMART_HISTORY_EVERY_SECS or ts < last_ts


DAILY_KEEP_DAYS = 400  # the daily summary (smart_daily) is kept this long: a year's charts and some room
_DAILY_UPSERT = """
    INSERT INTO smart_daily (day, dev, temp_min, temp_max, wear, written_tb) VALUES (?, ?, ?, ?, ?, ?)
    ON CONFLICT(day, dev) DO UPDATE SET
        temp_min = MIN(COALESCE(temp_min, excluded.temp_min), COALESCE(excluded.temp_min, temp_min)),
        temp_max = MAX(COALESCE(temp_max, excluded.temp_max), COALESCE(excluded.temp_max, temp_max)),
        wear = MAX(COALESCE(wear, excluded.wear), COALESCE(excluded.wear, wear)),
        written_tb = MAX(COALESCE(written_tb, excluded.written_tb), COALESCE(excluded.written_tb, written_tb))
"""


def _num_or_none(v: Any) -> float | None:
    try:
        return None if v is None or isinstance(v, bool) else float(v)
    except (TypeError, ValueError):
        return None


def _note_daily(conn: sqlite3.Connection, ts: int, dev: str, temp: float | None, metrics: dict) -> None:
    """Folds a stored sample into its day's row: the lowest and highest temperature, an NVMe drive's
    wear (% used) and the terabytes written so far."""
    used = _num_or_none(metrics.get("nvme_used"))
    t = round(temp, 1) if temp is not None else None
    conn.execute(
        _DAILY_UPSERT,
        (ts // 86400, dev, t, t, None if used is None else int(used), _num_or_none(metrics.get("tbw_tb"))),
    )


def note_daily_wear(ts: int, serial: str, used_pct: int) -> None:
    """A SATA SSD's wear (% used, from its life-left value) into its day's row, found by its serial."""
    serial = str(serial or "").strip()
    if not serial:
        return
    try:
        with history_session() as conn:
            row = conn.execute(
                "SELECT dev FROM smart_history WHERE serial = ? ORDER BY ts DESC LIMIT 1", (serial,)
            ).fetchone()
            if row:
                conn.execute(_DAILY_UPSERT, (ts // 86400, row[0], None, None, int(used_pct), None))
    except sqlite3.Error:
        logger.info("backend.db.note_daily_wear: not stored for %s", serial, exc_info=True)


def get_smart_daily(dev: str, days: int = 365) -> list[dict]:
    """A drive's daily summary over `days` days, oldest first: {ts (the day's noon, UTC), temp_min,
    temp_max, wear, written_tb}. From stored rows only."""
    since = (int(time.time()) - days * 86400) // 86400
    try:
        with history_session() as c:
            rows = c.execute(
                "SELECT day, temp_min, temp_max, wear, written_tb FROM smart_daily "
                "WHERE dev = ? AND day >= ? ORDER BY day ASC",
                (dev, since),
            ).fetchall()
    except sqlite3.Error:
        logger.debug("backend.db.get_smart_daily: none for %s", dev, exc_info=True)
        return []
    return [
        {"ts": day * 86400 + 43200, "temp_min": lo, "temp_max": hi, "wear": wear, "written_tb": tb}
        for day, lo, hi, wear, tb in rows
    ]


def log_smart_metrics(ts: int, dev: str, temp: float | None, metrics: dict, power_on_hours: int = 0, serial: str = ""):
    """Stores a SMART sample when it adds something (see _smart_row_due); prunes rows older than 90 days hourly.
    With the drive's serial (given, or in metrics), its history follows it to another device name."""
    poh = power_on_hours or metrics.get("power_on_hours", 0) or 0
    serial = str(serial or metrics.get("serial") or "").strip()[:64]
    serial = "" if serial.lower() in NO_SERIAL else serial
    counters = _smart_counters(metrics)
    try:
        with history_session() as conn:
            if serial:
                follow_drive(conn, dev, serial)
            if not _smart_row_due(conn, ts, dev, temp, counters):
                return
            conn.execute(
                """
                INSERT OR REPLACE INTO smart_history (
                    ts, dev, temp, reallocated_sectors, pending_sectors,
                    offline_uncorrectable, crc_errors, nvme_pct_used, nvme_media_errors, power_on_hours,
                    command_timeouts, spin_retries, serial, reported_uncorrectable, nvme_err_entries, nonmedium_errors
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    dev,
                    round(temp, 1) if temp is not None else None,
                    metrics.get("realloc", 0) or 0,
                    metrics.get("pending", 0) or 0,
                    metrics.get("offline", 0) or 0,
                    metrics.get("crc", 0) or 0,
                    metrics.get("nvme_used", 0) or 0,
                    metrics.get("nvme_media_err", 0) or 0,
                    int(poh) if str(poh).isdigit() else 0,
                    metrics.get("timeouts", 0) or 0,
                    metrics.get("spin_retries", 0) or 0,
                    serial or None,
                    # only some kinds of drive have these: None (not 0) for the others
                    _int_or_none(metrics.get("reported_uncorrect")),
                    _int_or_none(metrics.get("nvme_err_entries")),
                    _int_or_none(metrics.get("nonmedium")),
                ),
            )
            _SMART_STORED[(DB_PATH, dev)] = (ts, counters, round(temp, 1) if temp is not None else None)
            _note_daily(conn, ts, dev, temp, metrics)
            if ts - _SMART_PRUNED.get(DB_PATH, 0) >= 3600:  # rows older than 90 days, hourly
                conn.execute("DELETE FROM smart_history WHERE ts < ?", (ts - 7776000,))
                conn.execute("DELETE FROM smart_daily WHERE day < ?", (ts // 86400 - DAILY_KEEP_DAYS,))
                _SMART_PRUNED[DB_PATH] = ts
    except Exception as db_e:
        logger.info(f"[Kiboto] DB Log SMART History Error: {db_e}")


def log_smart_test_result(
    dev: str,
    test_type: str,
    status: str,
    passed: bool,
    duration_sec: float = 0.0,
    power_on_hours: int = 0,
    temp_start: float | None = None,
    temp_end: float | None = None,
    lba_first_error: str = "-",
    model: str = "",
    serial: str = "",
    is_nvme: bool = False,
    summary: str = "",
    recommendation: str = "",
    report_markdown: str = "",
    raw_details: dict | None = None,
) -> int:
    """Logs a completed, failed, or aborted S.M.A.R.T. self-test into the persistent SQLite WAL database."""
    ts = int(time.time())
    raw_json = json.dumps(raw_details) if raw_details else ""
    try:
        with db_session() as conn:
            cur = conn.execute(
                """
                INSERT INTO smart_test_history
                (ts, dev, model, serial, is_nvme, test_type, status, passed, duration_sec, power_on_hours, temp_start, temp_end, lba_first_error, summary, recommendation, report_markdown, raw_details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    dev,
                    model,
                    serial,
                    1 if is_nvme else 0,
                    test_type,
                    status,
                    1 if passed else 0,
                    float(duration_sec),
                    int(power_on_hours),
                    temp_start,
                    temp_end,
                    lba_first_error,
                    summary,
                    recommendation,
                    report_markdown,
                    raw_json,
                ),
            )
            return cur.lastrowid or 0
    except Exception as e:
        logger.error(f"[Kiboto] Failed to log smart test result for {dev}: {e}")
        return 0


def get_latest_smart_test_result(dev: str, conn: sqlite3.Connection | None = None) -> dict | None:
    """Returns the most recent self-test record for a specific drive."""

    def _query(c: sqlite3.Connection):
        c.row_factory = sqlite3.Row
        row = c.execute(
            "SELECT * FROM smart_test_history WHERE dev = ? ORDER BY ts DESC LIMIT 1",
            (dev,),
        ).fetchone()
        if not row:
            return None
        res = dict(row)
        res["passed"] = bool(res["passed"])
        res["is_nvme"] = bool(res["is_nvme"])
        return res

    try:
        if conn is not None:
            return _query(conn)
        with db_session() as c:
            return _query(c)
    except Exception as e:
        logger.error("[Kiboto] Failed to get latest smart test result for %s: %s", dev, e)
        return None


def get_smart_test_history(dev: str | None = None, limit: int = 20) -> list[dict]:
    """Returns historical self-test runs across all drives or filtered by dev node."""
    try:
        with db_session() as conn:
            conn.row_factory = sqlite3.Row
            if dev:
                rows = conn.execute(
                    "SELECT * FROM smart_test_history WHERE dev = ? ORDER BY ts DESC LIMIT ?",
                    (dev, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM smart_test_history ORDER BY ts DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            out = []
            for r in rows:
                item = dict(r)
                item["passed"] = bool(item["passed"])
                item["is_nvme"] = bool(item["is_nvme"])
                out.append(item)
            return out
    except Exception as e:
        logger.error(f"[Kiboto] Failed to query smart test history: {e}")
        return []


ATTR_EVERY_SECS = 6 * 3600  # every value of a drive is stored this often, or at once when one moves
ATTR_KEEP_SECS = 90 * 86400
_ATTRS_STORED: dict[tuple[str, str], tuple[int, tuple]] = {}  # (db, serial) -> (ts, raws)


def _int_or_none(v: Any) -> int | None:
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


def log_smart_attributes(ts: int, serial: str, rows: list[dict]) -> bool:
    """Stores every value of a drive (rows of attr, name, value, worst, thresh, raw) when one of
    the raw values moved or ATTR_EVERY_SECS passed; True when it was stored."""
    serial = str(serial or "").strip()
    if not serial or not rows:
        return False
    raws = tuple(sorted((str(r.get("attr")), _int_or_none(r.get("raw"))) for r in rows))
    key = (DB_PATH, serial)
    last = _ATTRS_STORED.get(key)
    if last and last[1] == raws and ts - last[0] < ATTR_EVERY_SECS and ts >= last[0]:
        return False
    try:
        with history_session() as conn:
            if last is None:
                row = conn.execute("SELECT MAX(ts) FROM smart_attributes WHERE serial = ?", (serial,)).fetchone()
                if row and row[0] and ts - row[0] < ATTR_EVERY_SECS:
                    stored = conn.execute(
                        "SELECT attr, raw FROM smart_attributes WHERE serial = ? AND ts = ?", (serial, row[0])
                    ).fetchall()
                    if tuple(sorted((str(a), _int_or_none(r)) for a, r in stored)) == raws:
                        _ATTRS_STORED[key] = (row[0], raws)
                        return False
            conn.executemany(
                "INSERT OR REPLACE INTO smart_attributes (ts, serial, attr, name, value, worst, thresh, raw) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        ts,
                        serial,
                        str(r.get("attr")),
                        str(r.get("name") or "")[:64],
                        _int_or_none(r.get("value")),
                        _int_or_none(r.get("worst")),
                        _int_or_none(r.get("thresh")),
                        _int_or_none(r.get("raw")),
                    )
                    for r in rows
                ],
            )
            conn.execute("DELETE FROM smart_attributes WHERE serial = ? AND ts < ?", (serial, ts - ATTR_KEEP_SECS))
    except sqlite3.Error:
        logger.info("backend.db.log_smart_attributes: not stored for %s", serial, exc_info=True)
        return False
    _ATTRS_STORED[key] = (ts, raws)
    left = _life_left(rows)
    if left is not None:
        note_daily_wear(ts, serial, 100 - left)
    return True


WEAR_ATTRS = ("231", "233", "177")  # a SATA SSD's life left (%), the first one it has


def _life_left(rows: list[dict]) -> int | None:
    by_attr = {str(r.get("attr")): _int_or_none(r.get("value")) for r in rows}
    for aid in WEAR_ATTRS:
        v = by_attr.get(aid)
        if v is not None and 0 <= v <= 100:
            return v
    return None


def get_smart_attribute_history(serial: str, days: int = 30) -> dict[str, dict]:
    """Every stored value of a drive over `days` days: attr -> {name, value, worst, thresh, raw,
    points: [(ts, raw)], values: [(ts, value)]}, the newest reading first in each."""
    since = int(time.time()) - days * 86400
    out: dict[str, dict] = {}
    try:
        with history_session() as c:
            rows = c.execute(
                "SELECT ts, attr, name, value, worst, thresh, raw FROM smart_attributes "
                "WHERE serial = ? AND ts >= ? ORDER BY ts ASC",
                (str(serial or "").strip(), since),
            ).fetchall()
    except sqlite3.Error:
        logger.debug("backend.db.get_smart_attribute_history: none for %s", serial, exc_info=True)
        return {}
    for ts, attr, name, value, worst, thresh, raw in rows:
        a = out.setdefault(attr, {"points": [], "values": []})
        a.update(name=name, value=value, worst=worst, thresh=thresh, raw=raw, ts=ts)
        if raw is not None:
            a["points"].append((ts, raw))
        if value is not None:
            a["values"].append((ts, value))
    return out


def get_smart_history_samples(dev: str, days: int = 45, bucket_secs: int = 21600) -> list[dict]:
    """A drive's stored counters over `days` days, one sample per `bucket_secs` (the highest value of
    each counter in it: they only grow), plus the newest row. For Drive Health's trends."""
    since = int(time.time()) - days * 86400
    try:
        with history_session() as c:
            c.row_factory = sqlite3.Row
            rows = c.execute(
                """SELECT MAX(ts) AS ts, ROUND(AVG(temp), 1) AS temp,
                          MAX(reallocated_sectors) AS reallocated_sectors, MAX(pending_sectors) AS pending_sectors,
                          MAX(offline_uncorrectable) AS offline_uncorrectable, MAX(crc_errors) AS crc_errors,
                          MAX(nvme_pct_used) AS nvme_pct_used, MAX(nvme_media_errors) AS nvme_media_errors,
                          MAX(power_on_hours) AS power_on_hours, MAX(command_timeouts) AS command_timeouts,
                          MAX(spin_retries) AS spin_retries, MAX(reported_uncorrectable) AS reported_uncorrectable,
                          MAX(nvme_err_entries) AS nvme_err_entries, MAX(nonmedium_errors) AS nonmedium_errors
                   FROM smart_history WHERE dev = ? AND ts >= ? GROUP BY ts / ? ORDER BY ts ASC""",
                (dev, since, bucket_secs),
            ).fetchall()
            out = [dict(r) for r in rows]
            last = c.execute("SELECT * FROM smart_history WHERE dev = ? ORDER BY ts DESC LIMIT 1", (dev,)).fetchone()
            if last is not None and (not out or out[-1]["ts"] != last["ts"]):
                out.append(dict(last))
            return out
    except sqlite3.Error:
        logger.debug("backend.db.get_smart_history_samples: no history for %s", dev, exc_info=True)
        return []


def log_ups_event(
    event_type: str,
    status: str = "COMPLETED",
    duration_sec: float = 0.0,
    start_battery_pct: float | None = None,
    end_battery_pct: float | None = None,
    min_line_volts: float | None = None,
    max_load_pct: float | None = None,
    action_taken: str = "",
    details: str = "",
    ts: int | None = None,
) -> int:
    now_ts = int(time.time()) if ts is None else ts
    try:
        with db_session() as conn:
            cur = conn.execute(
                """
                INSERT INTO ups_events (
                    ts, event_type, status, duration_sec, start_battery_pct,
                    end_battery_pct, min_line_volts, max_load_pct, action_taken, details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now_ts,
                    event_type,
                    status,
                    duration_sec,
                    start_battery_pct,
                    end_battery_pct,
                    min_line_volts,
                    max_load_pct,
                    action_taken,
                    details,
                ),
            )
            return cur.lastrowid or 0
    except Exception as e:
        logger.error(f"[UPS DB] Failed to log UPS event: {e}")
        return 0


def query_ups_events(limit: int = 50) -> list[dict]:
    out = []
    try:
        with db_session() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT id, ts, event_type, status, duration_sec, start_battery_pct,
                       end_battery_pct, min_line_volts, max_load_pct, action_taken, details
                FROM ups_events
                ORDER BY ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            for r in rows:
                out.append(dict(r))
    except Exception as e:
        logger.debug(f"[UPS DB] Failed to query UPS events: {e}")
    return out
