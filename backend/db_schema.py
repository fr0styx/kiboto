"""
Schema versions for Kiboto SQLite databases (OPS-03).

Each database records its schema version in `PRAGMA user_version`. On start:

- a database written by a NEWER Kiboto (higher version than this code knows)
  stops startup, because older code could corrupt it. The fix is to run the
  newer version again, or restore the pre-update snapshot in
  data/backups/pre-update/ (the updater does this automatically on rollback);
- the rebuildable search index is moved aside instead, and rebuilt;
- after the init code has created or upgraded the tables, each database is
  stamped with the version this code writes.

Changing a table (ARCH-7, ARC-8):
- Adding a column with a default: add it to the CREATE TABLE in the init code and to
  COLUMN_UPGRADES below. Older code reads such a database fine, so there is no version
  bump and an image rollback keeps working. The init code calls ensure_columns().
- Anything else (renames, new constraints, data rewrites): append a migration function to
  that database's list in MIGRATIONS. Never edit or remove one that has shipped.
  MIGRATIONS[name][i] upgrades schema v(i+1) to v(i+2); v1 is what the init code creates.
  Each migration runs in its own transaction together with the version bump, so a failed
  one changes nothing. A version bump means an older image refuses the database: rolling
  back then needs the pre-update snapshot.
No ALTER TABLE outside this module (tests/test_arc8_schema.py).
"""

import logging
import os
import time
from collections.abc import Callable

from backend import config, db_crypto
from backend.db_crypto import DataKeyError, sqlite3

logger = logging.getLogger("Kiboto")

Migration = Callable[[sqlite3.Connection], None]

# Numbered migrations per database, in order (see the module docstring)
MIGRATIONS: dict[str, list[Migration]] = {
    "users.db": [],
    "history.db": [],
    "ai_conversations.db": [],
    "rag_index.db": [],
}
REBUILDABLE = {"rag_index.db"}

# Columns added after a table first shipped: (table, column, declaration). ensure_columns()
# adds the missing ones; a table that does not exist yet is skipped (its CREATE has them all).
COLUMN_UPGRADES: dict[str, list[tuple[str, str, str]]] = {
    "users.db": [
        ("passkeys", "portal_only", "INTEGER NOT NULL DEFAULT 0"),  # family portal passkeys (ADR 0007)
        ("users", "mfa_enabled", "INTEGER DEFAULT 0"),
        ("users", "mfa_secret", "TEXT DEFAULT ''"),
        ("users", "mfa_recovery_codes_json", "TEXT DEFAULT '[]'"),
        ("users", "idp_type", "TEXT DEFAULT 'local'"),
        ("users", "idp_sub", "TEXT DEFAULT ''"),
        # COMP-06: the folders a token may reach (empty: all its owner may), the AI client it was last used by
        ("api_tokens", "folders_json", "TEXT DEFAULT '[]'"),
        ("api_tokens", "last_client", "TEXT DEFAULT ''"),
        # every token has a lifetime (at most a year); in use it renews itself by it
        ("api_tokens", "lifetime_days", "REAL DEFAULT 0"),
        # COMP-13: when a family account may be signed in (backend/signin_hours.py)
        ("users", "signin_hours_json", "TEXT DEFAULT ''"),
        # when the person last chose a password (My account: "Password, changed ..."); 0 = not since then
        ("users", "password_changed_at", "REAL DEFAULT 0"),
        # SET-19: what an invite gives besides its role (Users decision 11)
        ("invites", "shares_json", "TEXT DEFAULT '{}'"),
        ("invites", "signin_hours_json", "TEXT DEFAULT ''"),
        # when the desktop was locked on this session (0: not locked); backend/session_lock.py
        ("sessions", "locked_at", "REAL DEFAULT 0"),
        # a session opened from another box of the household (ADR 0030, backend/box_session.py), and when a
        # session finished a second sign-in step (that box asks it before it counts as the step there)
        ("sessions", "from_box", "TEXT DEFAULT ''"),
        ("sessions", "stepped_at", "REAL DEFAULT 0"),
        # the request a security event came from: the Activity screen shows it once, not twice
        ("security_audit_log", "correlation_id", "TEXT DEFAULT ''"),
    ],
    "history.db": [
        ("metrics", "net_rx_bytes_sec", "REAL DEFAULT 0.0"),
        ("metrics", "net_tx_bytes_sec", "REAL DEFAULT 0.0"),
        ("metrics", "disk_read_bytes_sec", "REAL DEFAULT 0.0"),
        ("metrics", "disk_write_bytes_sec", "REAL DEFAULT 0.0"),
        ("smart_history", "power_on_hours", "INTEGER DEFAULT 0"),
        ("smart_history", "command_timeouts", "INTEGER DEFAULT 0"),
        ("smart_history", "spin_retries", "INTEGER DEFAULT 0"),
        # the drive a row came from, so its history follows it to another device name
        ("smart_history", "serial", "TEXT DEFAULT NULL"),
        # counters only some drives have (NULL where a drive has none, or the row is older):
        # ATA 187, the NVMe error log's count, a SAS drive's non-medium errors (Drive Health trends)
        ("smart_history", "reported_uncorrectable", "INTEGER DEFAULT NULL"),
        ("smart_history", "nvme_err_entries", "INTEGER DEFAULT NULL"),
        ("smart_history", "nonmedium_errors", "INTEGER DEFAULT NULL"),
        # file activity: which way a change came (SMB, WebDAV, ...), from which device, and how
        # many things a deleted folder held where the protocol tells (services/share_activity.py)
        ("file_activity", "protocol", "TEXT NOT NULL DEFAULT ''"),
        ("file_activity", "device", "TEXT NOT NULL DEFAULT ''"),
        ("file_activity", "items", "INTEGER DEFAULT NULL"),
        # the names a change recorded when it was made ("Installed Jellyfin"); older entries keep
        # their plain words (services/change_record.py detail())
        ("change_record", "details", "TEXT NOT NULL DEFAULT ''"),
    ],
    "rag_index.db": [
        ("document_chunks", "parent_chunk_id", "INTEGER DEFAULT NULL"),
        ("document_chunks", "chunk_level", "TEXT NOT NULL DEFAULT 'child'"),
        ("document_chunks", "structural_context", "TEXT NOT NULL DEFAULT ''"),
        ("document_chunks", "raw_chunk_text", "TEXT NOT NULL DEFAULT ''"),
        ("indexed_files", "embedding_model", "TEXT NOT NULL DEFAULT 'kiboto_lexical_384d'"),
        # 1 once the photo's EXIF date and position were read (AI-24); older photos get 0
        ("photo_assets", "when_where_done", "INTEGER NOT NULL DEFAULT 0"),
        # the long side of the photo's small picture once made upright at 512 px (photo_thumb);
        # NULL: an older 224 px one, made again in the background while its drive is awake
        ("photo_assets", "thumb_edge", "INTEGER DEFAULT NULL"),
        # the PDF page a passage starts on, for its citation (AI-21); 0 = not a PDF or indexed before
        ("document_chunks", "page", "INTEGER NOT NULL DEFAULT 0"),
        # the burst a camera marked the photo as part of (an iPhone's BurstUUID, a Pixel's BurstID) and 1 on
        # the shot it chose (photo_burst_ids); photos read before keep "" until Kib reads them again
        ("photo_assets", "burst_id", "TEXT NOT NULL DEFAULT ''"),
        ("photo_assets", "burst_pick", "INTEGER NOT NULL DEFAULT 0"),
    ],
    # Videos' online details (cache/videos_online/meta.db, services/video_meta.py)
    "videos_meta.db": [
        # each episode's name, air date and summary from TMDb's seasons; NULL: a show fetched before
        ("titles", "ep_info", "TEXT DEFAULT NULL"),
    ],
}


def ensure_columns(conn: sqlite3.Connection, name: str) -> list[str]:
    """Adds the columns from COLUMN_UPGRADES[name] that an existing table lacks; returns them."""
    added: list[str] = []
    for table, column, decl in COLUMN_UPGRADES.get(name, []):
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if cols and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
            added.append(f"{table}.{column}")
    if added:
        logger.info("[DB Schema] %s: added %s", name, ", ".join(added))
    return added


def _versions() -> dict[str, tuple[int, bool]]:
    return {name: (1 + len(steps), name in REBUILDABLE) for name, steps in MIGRATIONS.items()}


# name -> (schema version this code writes, can it be rebuilt from scratch?)
SCHEMA_VERSIONS: dict[str, tuple[int, bool]] = _versions()


class NewerDatabaseError(RuntimeError):
    pass


def _path(name: str, data_dir: str) -> str:
    if name == "users.db":
        return getattr(config, "USERS_DB_PATH", "") or os.path.join(data_dir, name)
    if name == "history.db":
        return getattr(config, "DB_PATH", "") or os.path.join(data_dir, name)
    return os.path.join(data_dir, name)


def read_version(path: str) -> int:
    conn = db_crypto.connect(path, readonly=True, timeout=15.0)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _set_aside(path: str, why: str) -> str:
    """A rebuildable database moved aside with its -wal and -shm; the next open makes it anew."""
    aside = f"{path}.{why}-{int(time.time())}"
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.replace(path + suffix, aside + suffix)
    return aside


def check_versions(data_dir: str = "") -> list[str]:
    """Raises NewerDatabaseError for a newer non-rebuildable database. Returns moved-aside paths."""
    base = data_dir or config.DATA_DIR
    moved: list[str] = []
    for name, (known, rebuildable) in SCHEMA_VERSIONS.items():
        path = _path(name, base)
        if not os.path.exists(path):
            continue
        try:
            found = read_version(path)
        except (sqlite3.Error, DataKeyError) as e:
            logger.warning(f"[DB Schema] Could not read the schema version of {name}: {e}")
            continue
        if found <= known:
            continue
        if rebuildable:
            aside = _set_aside(path, f"newer-v{found}")
            logger.warning(
                "[DB Schema] %s is schema v%s (this version knows v%s); moved aside to rebuild", name, found, known
            )
            moved.append(aside)
            continue
        raise NewerDatabaseError(
            f"{name} was written by a newer Kiboto (schema v{found}, this version supports v{known}). "
            "Start the newer version again, or restore the matching snapshot from data/backups/pre-update/."
        )
    return moved


def migrate(name: str, path: str) -> int:
    """Brings one database to the version this code writes; returns that version."""
    steps = MIGRATIONS.get(name, [])
    conn = db_crypto.connect(path, timeout=15.0)
    try:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:  # just created by the init code, which writes v1
            conn.execute("PRAGMA user_version = 1")
            conn.commit()
            version = 1
        for index in range(version - 1, len(steps)):
            target = index + 2
            try:
                conn.execute("BEGIN IMMEDIATE")
                steps[index](conn)
                conn.execute(f"PRAGMA user_version = {target}")
                conn.commit()
            except Exception:
                conn.rollback()
                logger.critical("[DB Schema] Migration of %s to v%s failed; it stays at v%s", name, target, target - 1)
                raise
            logger.info("[DB Schema] %s migrated to schema v%s", name, target)
            version = target
        return version
    finally:
        conn.close()


def stamp_versions(data_dir: str = "") -> None:
    """Runs pending migrations and records the schema version in every existing database."""
    base = data_dir or config.DATA_DIR
    for name in SCHEMA_VERSIONS:
        path = _path(name, base)
        if not os.path.exists(path):
            continue
        try:
            migrate(name, path)
        except DataKeyError as e:
            # an encrypted AI database without its key: the AI features wait for the key
            logger.warning("[DB Schema] Could not open %s to migrate it: %s", name, e)
        except sqlite3.Error as e:
            if name in REBUILDABLE:  # the search index under a key replaced by a restore: built again
                _set_aside(path, "unreadable")
                logger.warning("[DB Schema] %s could not be opened (%s); moved aside to rebuild", name, e)
                continue
            # ARC-30: never run on a half-migrated database; the migration rolled back, so
            # starting the previous version (or restoring the pre-update snapshot) is safe
            raise RuntimeError(
                f"The {name} database could not be updated to this version ({e}). Kiboto stops "
                "instead of running on an old layout: revert the update in the container settings, "
                "or restore the data folder from the snapshot taken before it."
            ) from e
