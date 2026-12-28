"""
Enterprise Identity, Multi-User, and RBAC Persistence Layer.

Provides high-performance SQLite-backed storage operating in Write-Ahead Logging (WAL)
mode for users, roles, sessions, scoped API tokens, and security audit logs.
Includes transparent zero-downtime migration from legacy security.json, sessions.json,
and api_tokens.json files.
"""

import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Optional

from backend import config, helper_access, legacy_names, page_key
from backend.config import DATA_DIR, logger
from backend.ignored_errors import ignored
from backend.logging_config import correlation_id_ctx
from backend.passwords import hash_password, needs_rehash, verify_password
from backend.settings import test_mode

USERS_DB_PATH = getattr(config, "USERS_DB_PATH", os.path.join(DATA_DIR, "users.db"))
_db_lock = threading.RLock()

# In-memory session cache: token_hash -> session_dict
_SESSION_CACHE: dict[str, dict[str, Any]] = {}
_SESSION_CACHE_LOCK = threading.RLock()

# In-memory API token cache: token_hash -> token_dict
_TOKEN_CACHE: dict[str, dict[str, Any]] = {}
_TOKEN_CACHE_LOCK = threading.RLock()


def get_users_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    from backend.sqlite_conn import connect

    return connect("users", db_path or getattr(config, "USERS_DB_PATH", USERS_DB_PATH))


@contextmanager
def users_db_session(db_path: str | None = None, readonly: bool = False):
    if readonly:
        from backend.sqlite_conn import pooled_readonly

        target = db_path or getattr(config, "USERS_DB_PATH", USERS_DB_PATH)
        with pooled_readonly("users", target) as conn:
            yield conn
    else:
        with _db_lock:
            conn = get_users_db_connection(db_path)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()


# ==============================================================================
# 1. Database Initialization & Schema Migration
# ==============================================================================

DEFAULT_ROLES = [
    {
        "id": "superadmin",
        "name": "SuperAdmin",
        "description": "Unrestricted access to all subsystems, hardware, security, and user management",
        "scopes": ["*"],
        "is_system": 1,
    },
    {
        "id": "storage_admin",
        "name": "StorageAdmin",
        "description": "Manage disks, pools, SMART tests, scrubs, shares, and filesystem quotas",
        "scopes": [
            "storage:*",
            "shares:*",
            "system:view",
            "hardware:read",
            "logs:read",
            # file changes in shared folders only, not sign-ins, devices or addresses (9 Dec answers);
            # an install from before gets the same through security_upgrade.run_activity_files_once
            "activity:files",
            "ai:knowledge:read",
        ],
        "is_system": 1,
    },
    {
        "id": "app_operator",
        "name": "AppOperator",
        "description": "Deploy, inspect, restart, and edit Docker containers and apps",
        "scopes": ["containers:*", "system:view", "logs:read", "ai:knowledge:read"],
        "is_system": 1,
    },
    {
        "id": "backup_operator",
        "name": "BackupOperator",
        "description": "Trigger, view, and schedule configuration and data backups",
        "scopes": ["backup:*", "storage:read", "shares:read", "system:view", "logs:read", "ai:knowledge:read"],
        "is_system": 1,
    },
    {
        "id": "share_user",
        "name": "ShareUser",
        "description": "Access permitted file shares, personal home directory, and media ingest",
        "scopes": ["shares:read", "shares:user_write", "system:view", "ai:knowledge:read"],
        "is_system": 1,
    },
    {
        "id": "guest",
        "name": "Guest",
        "description": "Read-only access to the shares granted to them; nothing else",
        "scopes": ["shares:read"],
        "is_system": 1,
    },
    {
        "id": "kid",
        "name": "Kid",
        "description": "Their own private folder and the family shares granted to them; no settings, no AI web access",
        "scopes": ["shares:read", "shares:user_write"],
        "is_system": 1,
    },
    {
        "id": "auditor",
        "name": "Auditor",
        "description": "Read-only access to system telemetry, metrics, event logs, and status",
        # B11 (SEC-30): not *:read, which also read people's chats, files and backups
        "scopes": ["system:view", "hardware:read", "logs:read", "audit:read", "storage:read"],
        "is_system": 1,
    },
    helper_access.ROLE_RECORD,  # a sign-in for a limited time (mkt-g)
]


def _create_known_devices(conn: Any) -> None:
    """The kinds of device each person has signed in from (services/known_devices.py)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS known_devices (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            device_key TEXT NOT NULL,
            label TEXT DEFAULT '',
            first_seen REAL NOT NULL,
            last_seen REAL NOT NULL,
            first_ip TEXT DEFAULT '',
            PRIMARY KEY (user_id, device_key)
        );
    """)


def create_console_shares(conn: Any) -> None:
    """Console share links (ADR 0016, services/console_shares.py): only the token's hash is kept."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS console_shares (
            id TEXT PRIMARY KEY,
            vm_id TEXT NOT NULL,
            vm_name TEXT DEFAULT '',
            token_hash TEXT NOT NULL UNIQUE,
            mode TEXT NOT NULL,
            created_by TEXT DEFAULT '',
            created_by_name TEXT DEFAULT '',
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            max_devices INTEGER DEFAULT 1,
            device_hash TEXT DEFAULT '',
            pin_hash TEXT DEFAULT '',
            pin_fails INTEGER DEFAULT 0,
            revoked_at REAL,
            opened_at REAL,
            opened_ip TEXT DEFAULT '',
            opened_agent TEXT DEFAULT '',
            last_seen_at REAL,
            opens INTEGER DEFAULT 0
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_console_shares_vm ON console_shares(vm_id);")


def _create_device_tables(conn: Any) -> None:
    """Known sign-in devices and console share links."""
    _create_known_devices(conn)
    create_console_shares(conn)


def _create_security_log(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS security_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            actor_id TEXT,
            actor_username TEXT,
            actor_ip TEXT,
            actor_user_agent TEXT,
            status TEXT NOT NULL,
            details_json TEXT DEFAULT '{}',
            timestamp REAL NOT NULL,
            correlation_id TEXT DEFAULT ''
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_security_audit_ts ON security_audit_log(timestamp DESC);")


def _index_security_log(conn: sqlite3.Connection) -> None:
    """The Activity screen filters by person and by address (backend/services/activity_timeline.py)."""
    conn.execute("CREATE INDEX IF NOT EXISTS idx_security_audit_actor ON security_audit_log(actor_id, timestamp)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_security_audit_name ON security_audit_log(actor_username COLLATE NOCASE, timestamp)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_security_audit_ip ON security_audit_log(actor_ip, timestamp)")


def init_users_db(db_path: str | None = None) -> None:
    """Initialize SQLite tables for users, roles, sessions, API tokens, and audit logs."""
    target_path = db_path or USERS_DB_PATH
    os.makedirs(os.path.dirname(target_path), exist_ok=True)

    with users_db_session(target_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        # 1. Roles table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS roles (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                scopes_json TEXT NOT NULL,
                is_system INTEGER DEFAULT 1,
                created_at REAL NOT NULL
            );
        """)

        # 2. Users table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL COLLATE NOCASE,
                display_name TEXT NOT NULL,
                email TEXT DEFAULT '',
                password_hash TEXT NOT NULL,
                role_id TEXT NOT NULL REFERENCES roles(id),
                status TEXT DEFAULT 'active',
                must_change_password INTEGER DEFAULT 0,
                avatar_url TEXT DEFAULT '',
                home_directory TEXT DEFAULT '',
                storage_quota_bytes INTEGER DEFAULT 0,
                preferences_json TEXT DEFAULT '{}',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                last_login_at REAL,
                last_login_ip TEXT DEFAULT '',
                signin_hours_json TEXT DEFAULT '',
                password_changed_at REAL DEFAULT 0
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);")

        # 3. Sessions table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                session_id_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                username TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                last_active_at REAL NOT NULL,
                ip_address TEXT DEFAULT '',
                user_agent TEXT DEFAULT '',
                is_remembered INTEGER DEFAULT 0, locked_at REAL DEFAULT 0,
                from_box TEXT DEFAULT '', stepped_at REAL DEFAULT 0
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_expires_at ON sessions(expires_at);")
        _create_device_tables(conn)

        # 4. Scoped API tokens table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS api_tokens (
                token_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                masked_token TEXT NOT NULL,
                scopes_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                expires_at REAL,
                last_used_at REAL,
                last_used_ip TEXT DEFAULT '',
                folders_json TEXT DEFAULT '[]',
                last_client TEXT DEFAULT '',
                lifetime_days REAL DEFAULT 0
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_api_tokens_token_hash ON api_tokens(token_hash);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_api_tokens_user_id ON api_tokens(user_id);")

        # 5. Security audit log table
        _create_security_log(conn)

        # 6. Invite links (Batch 6): only a hash of each token is stored
        conn.execute("""
            CREATE TABLE IF NOT EXISTS invites (
                id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL UNIQUE,
                role_id TEXT NOT NULL,
                quota_bytes INTEGER DEFAULT 0,
                note TEXT DEFAULT '',
                max_uses INTEGER NOT NULL DEFAULT 1,
                uses INTEGER NOT NULL DEFAULT 0,
                created_by TEXT,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                shares_json TEXT DEFAULT '{}',
                signin_hours_json TEXT DEFAULT ''
            );
        """)

        # 7. Passkeys (RES-3): one row per WebAuthn credential, for the name it was made on
        conn.execute("""
            CREATE TABLE IF NOT EXISTS passkeys (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                credential_id BLOB NOT NULL UNIQUE,
                credential BLOB NOT NULL,
                rp_id TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                last_used_at REAL,
                portal_only INTEGER NOT NULL DEFAULT 0
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_passkeys_user ON passkeys(user_id)")
        # 8. helper accounts (mkt-g): when each ends, the administrator's note, who added it
        conn.execute("""
            CREATE TABLE IF NOT EXISTS helpers (
                user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                ends_at REAL NOT NULL,
                note TEXT DEFAULT '',
                made_by TEXT DEFAULT '',
                made_at REAL NOT NULL
            )
        """)

        # Columns added after the users table first shipped (MFA, IdP): see db_schema (ARC-8)
        from backend.db_schema import ensure_columns

        ensure_columns(conn, "users.db")
        _index_security_log(conn)  # after ensure_columns: an older table gains its columns first

        # Seed default roles if missing
        now = time.time()
        for r in DEFAULT_ROLES:
            conn.execute(
                """
                INSERT OR IGNORE INTO roles (id, name, description, scopes_json, is_system, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """,
                (r["id"], r["name"], r["description"], json.dumps(r["scopes"]), r["is_system"], now),
            )

    # Perform zero-downtime migration from legacy files
    migrate_legacy_data(target_path)


def _shared_default_allowed() -> bool:
    """Only the test suite may bootstrap with the published 'admin' password."""
    return test_mode() and legacy_names.getenv("KIBOTO_ALLOW_DEFAULT_PASSWORD", "1") == "1"


def _first_time_password() -> str:
    """A per-install first sign-in password instead of the shared default 'admin'.

    Saved (mode 0600) in DATA_DIR. The log names the file and never the password, so only
    someone who can read the server's data folder as root can claim a fresh install.
    """
    import secrets

    path = config.initial_password_file()
    try:
        with open(path, encoding="utf-8") as f:
            existing = f.read().strip()
    except FileNotFoundError:
        existing = ""
    from backend import first_run, runtime

    if existing:
        first_run.show(existing)
        return existing
    # on a machine of its own the person types it from the machine's screen: a code made for that
    password = first_run.new_code() if runtime.managed_host() else secrets.token_urlsafe(15)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(password + "\n")
    # SEC-35: never in the log (logs are shared, shipped and kept); read it from the file
    logger.warning(
        "First-time admin sign-in: user 'admin', with the password saved in %s (readable by root only). "
        "You will be asked to choose your own password.",
        path,
    )
    first_run.show(password)
    return password


# Called once, when the first-time password is used up. Higher layers add to it (host_basics turns
# password sign-in over SSH off), so this module never imports them.
FIRST_SIGN_IN_LISTENERS: list = []


def _forget_first_time_password() -> None:
    from backend import first_run

    path = config.initial_password_file()
    first = os.path.exists(path)  # the first sign-in: later changes of the password are not
    first_run.clear()  # the code on the machine's screen is of no use any more
    if first:
        for listener in list(FIRST_SIGN_IN_LISTENERS):
            try:
                listener()
            except OSError as e:
                logger.warning("A step after the first sign-in failed: %s", e)
    if not os.path.exists(path):
        config.clear_default_password_cache()
        return
    try:
        os.remove(path)
    except OSError as e:
        logger.warning(f"Could not remove the first-time password file: {e}")
    else:
        config.clear_default_password_cache()


def default_home(username: str) -> str:
    """Where a person's home folder is made: in the storage folder of this install, or where
    places.py says (the first pool of a machine set up for Kiboto)."""
    from backend import places

    return f"{places.homes_root()}/{username}"


def move_unused_homes(old_root: str, new_root: str, db_path: str | None = None) -> int:
    """Home folder records at old_root/<name> whose folder was never used (missing or empty) are
    moved to new_root/<name>. Returns how many."""
    moved = 0
    with users_db_session(db_path) as conn:
        for row in conn.execute("SELECT id, username, home_directory FROM users").fetchall():
            home = row["home_directory"] or ""
            if home != os.path.join(old_root, row["username"]):
                continue
            try:
                used = bool(os.listdir(home))
            except OSError:  # not made yet
                used = False
            if not used:
                new = os.path.join(new_root, row["username"])
                conn.execute("UPDATE users SET home_directory = ? WHERE id = ?", (new, row["id"]))
                moved += 1
    return moved


UNRAID_HOMES = "/mnt/user/homes/"


def _fix_unraid_homes(conn: Any) -> int:
    """The first admin was given Unraid's home folder on every install. Where the storage folder is
    elsewhere and that path does not exist, the record follows the storage folder. Returns how many."""
    if getattr(config, "POOL_PATH", "/mnt/user") == "/mnt/user":
        return 0
    fixed = 0
    rows = conn.execute(
        "SELECT id, username, home_directory FROM users WHERE home_directory LIKE ?", (UNRAID_HOMES + "%",)
    )
    for row in rows.fetchall():
        if row["home_directory"] == UNRAID_HOMES + row["username"] and not os.path.exists(row["home_directory"]):
            conn.execute("UPDATE users SET home_directory = ? WHERE id = ?", (default_home(row["username"]), row["id"]))
            fixed += 1
    if fixed:
        logger.info("[Users] %s home folder record(s) moved from Unraid's path to %s/homes", fixed, config.POOL_PATH)
    return fixed


def migrate_legacy_data(db_path: str | None = None) -> None:
    """Seamlessly migrates existing security.json, sessions.json, and api_tokens.json."""
    target_path = db_path or USERS_DB_PATH
    now = time.time()

    with users_db_session(target_path) as conn:
        _fix_unraid_homes(conn)
        user_count = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]

        admin_id = "admin-00000000-0000-0000-0000-000000000001"
        admin_username = getattr(config, "ADMIN_USERNAME", "admin") or "admin"

        if user_count == 0:
            logger.info("Migrating legacy single-user configuration into SQLite users.db...")

            password_hash = getattr(config, "STORED_PASSWORD_HASH", "")
            email = getattr(config, "ADMIN_EMAIL", "") or ""

            # Check if security.json exists on disk for freshest values
            sec_file = getattr(config, "SECURITY_FILE", os.path.join(DATA_DIR, "security.json"))
            if os.path.exists(sec_file):
                try:
                    with open(sec_file) as f:
                        data = json.load(f)
                        password_hash = data.get("password_hash") or password_hash
                        admin_username = data.get("username") or admin_username
                        email = data.get("email") or email
                except Exception as e:
                    logger.warning(f"Could not read legacy {sec_file}: {e}")

            if not password_hash:
                password_hash = hash_password("admin")
            generated = False
            if verify_password("admin", password_hash) and not _shared_default_allowed():
                password_hash = hash_password(_first_time_password())
                config.STORED_PASSWORD_HASH = password_hash
                generated = True

            # Insert primary SuperAdmin
            conn.execute(
                """
                INSERT INTO users (
                    id, username, display_name, email, password_hash, role_id, status,
                    must_change_password, home_directory, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    admin_id,
                    admin_username,
                    "Administrator",
                    email,
                    password_hash,
                    "superadmin",
                    "active",
                    1 if generated or verify_password("admin", password_hash) else 0,
                    default_home(admin_username),
                    now,
                    now,
                ),
            )

            # Legacy sessions.json is not imported: users sign in again (SEC-01).

            # Ingest legacy API tokens from api_tokens.json
            tok_file = os.path.join(DATA_DIR, "api_tokens.json")
            if os.path.exists(tok_file):
                try:
                    with open(tok_file) as f:
                        raw_tokens = json.load(f)
                    migrated_tok = 0
                    for tid, tdata in raw_tokens.items():
                        if isinstance(tdata, dict) and "hash" in tdata:
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO api_tokens (
                                    token_id, user_id, name, token_hash, masked_token,
                                    scopes_json, created_at, expires_at, last_used_at, last_used_ip
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                                (
                                    tid,
                                    admin_id,
                                    tdata.get("name", "Legacy API Token"),
                                    tdata.get("hash"),
                                    tdata.get("masked_token", "zat_..."),
                                    json.dumps(["*"]),
                                    tdata.get("created", now),
                                    None,
                                    None,
                                    "",
                                ),
                            )
                            migrated_tok += 1
                    logger.info(f"Migrated {migrated_tok} API tokens from {tok_file} with SuperAdmin scope")
                    shutil.copy2(tok_file, tok_file + ".bak")
                except Exception as e:
                    logger.warning(f"Failed to migrate legacy API tokens: {e}")

            # Log audit event
            conn.execute(
                """
                INSERT INTO security_audit_log (
                    event_type, actor_id, actor_username, actor_ip, actor_user_agent, status, details_json, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    "auth.migration.completed",
                    admin_id,
                    admin_username,
                    "127.0.0.1",
                    "system",
                    "success",
                    json.dumps({"migrated_from": ["security.json", "sessions.json", "api_tokens.json"]}),
                    now,
                ),
            )
            logger.info("Zero-downtime user store migration complete.")


# ==============================================================================
# 2. User Management Operations
# ==============================================================================


def get_user_by_id(user_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute(
            """
            SELECT u.*, r.name AS role_name, r.scopes_json
            FROM users u
            JOIN roles r ON u.role_id = r.id
            WHERE u.id = ?
        """,
            (user_id,),
        ).fetchone()
        if not row:
            return None
        res = dict(row)
        res["scopes"] = json.loads(res.pop("scopes_json", "[]"))
        res["preferences"] = json.loads(res.pop("preferences_json", "{}"))
        return res


def get_user_by_username(username: str, db_path: str | None = None) -> dict[str, Any] | None:
    if not username:
        return None
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute(
            """
            SELECT u.*, r.name AS role_name, r.scopes_json
            FROM users u
            JOIN roles r ON u.role_id = r.id
            WHERE u.username = ? COLLATE NOCASE
        """,
            (username.strip(),),
        ).fetchone()
        if not row:
            return None
        res = dict(row)
        res["scopes"] = json.loads(res.pop("scopes_json", "[]"))
        res["preferences"] = json.loads(res.pop("preferences_json", "{}"))
        return res


def get_user_by_idp(idp_type: str, idp_sub: str, db_path: str | None = None) -> dict[str, Any] | None:
    """The user linked to this identity-provider subject (M6)."""
    if not idp_sub:
        return None
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT username FROM users WHERE idp_type = ? AND idp_sub = ?", (idp_type, idp_sub)
        ).fetchone()
    return get_user_by_username(row["username"], db_path) if row else None


def set_user_idp(user_id: str, idp_type: str, idp_sub: str, db_path: str | None = None) -> None:
    with users_db_session(db_path) as conn:
        conn.execute(
            "UPDATE users SET idp_type = ?, idp_sub = ?, updated_at = ? WHERE id = ?",
            (idp_type, idp_sub, time.time(), user_id),
        )


EMAIL_TAKEN = "Another person at home uses this address."


def email_taken(email: str | None, user_id: str = "", db_path: str | None = None) -> bool:
    """`email` is the account e-mail of another active account (any case): one address names one
    person, or invitations sent to it would reach whoever set it first (A11-SEC-9)."""
    mail = str(email or "").strip().lower()
    if not mail:
        return False
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT 1 FROM users WHERE id != ? AND status = 'active' AND lower(trim(email)) = ? LIMIT 1",
            (str(user_id), mail),
        ).fetchone()
    return row is not None


def list_users(db_path: str | None = None) -> list[dict[str, Any]]:
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.display_name, u.email, u.role_id, r.name AS role_name,
                   u.status, u.must_change_password, u.avatar_url, u.home_directory,
                   u.storage_quota_bytes, u.mfa_enabled, u.idp_type, u.created_at, u.last_login_at, u.last_login_ip,
                   u.signin_hours_json,
                   CASE WHEN json_valid(u.preferences_json)
                        THEN json_extract(u.preferences_json, '$.avatar_color') END AS avatar_color,
                   (SELECT COUNT(*) FROM sessions s WHERE s.user_id = u.id AND s.expires_at > ?) AS signed_in,
                   h.ends_at AS helper_ends, h.note AS helper_note
            FROM users u
            JOIN roles r ON u.role_id = r.id
            LEFT JOIN helpers h ON h.user_id = u.id
            ORDER BY u.created_at ASC
        """,
            (time.time(),),
        ).fetchall()
        from backend.signin_hours import from_json

        res = []
        for r in rows:
            d = dict(r)
            d["mfa_enabled"] = bool(d.get("mfa_enabled", 0))
            d["avatar_color"] = d.get("avatar_color") if isinstance(d.get("avatar_color"), str) else ""
            # the edit dialog and the kids' rules show them (NUX-18)
            d["signin_hours"] = from_json(d.pop("signin_hours_json", None))
            if d["role_id"] != helper_access.ROLE:  # a helper's row says when it ends (mkt-g)
                d.pop("helper_ends", None)
                d.pop("helper_note", None)
            res.append(d)
        return res


def unsafe_username(name: str) -> bool:
    """A username that can't be a folder name: every account gets <pool>/homes/<username>, so
    ".." would make the whole pool someone's private folder."""
    name = str(name or "")
    return name.startswith(".") or any(ch in name for ch in "/\\\x00") or any(ord(ch) < 32 for ch in name)


def checked_username(username: str) -> str:
    """The username as it is kept (trimmed, lower case); SaidError when it can't be one."""
    from backend.errors import SaidError

    username_clean = username.strip().lower()
    if len(username_clean) < 2 or len(username_clean) > 32:
        raise SaidError("Username must be between 2 and 32 characters.", "username_length")
    if unsafe_username(username_clean):
        raise SaidError("A username can't start with a dot or contain slashes.", "username_unsafe")
    if machine_account(username_clean):
        raise SaidError("That name belongs to one of the machine's own accounts. Choose another.", "username_machine")
    for holds in list(_NAME_HOLDERS):
        said = holds(username_clean)
        if said:
            raise SaidError(said, "username_held")
    return username_clean


# hook(name) -> a sentence when another kind of account already has that name, else "": SFTP's
# own accounts (sftp_engine), which this module must not import. A person named like one would
# share its sign-in name, and an old SFTP account could open the new person's folder (OS10-SEC-3).
_NAME_HOLDERS: list[Any] = []


def on_name_check(hook: Any) -> None:
    if hook not in _NAME_HOLDERS:
        _NAME_HOLDERS.append(hook)


# Kiboto OS: each person is also an account of the machine (samba_host.ensure_accounts). A person
# named like one of the machine's own accounts replaced it: "sshd" stopped SSH, "backup" replaced
# Debian's, and "kibadmin" took over the SSH admin account with its sudo rule (A10).
MACHINE_NAMES = frozenset({"root", "kiboto", "kibadmin", "nobody"})
FIRST_PERSON_UID = 20000  # the numbers Kiboto gives people (services/smb_accounts.FIRST_UID)


def machine_account(name: str) -> bool:
    """Whether `name` is one of the machine's own accounts on Kiboto OS: Kiboto's, or one already
    there outside the numbers Kiboto gives people."""
    from backend import runtime

    if not runtime.managed_host():
        return False
    if name in MACHINE_NAMES:
        return True
    import pwd

    try:
        uid = pwd.getpwnam(name).pw_uid
    except KeyError:
        return False
    return not FIRST_PERSON_UID <= uid < 60000


def create_user(
    username: str,
    display_name: str,
    password: str,
    email: str = "",
    role_id: str = "share_user",
    storage_quota_bytes: int = 0,
    idp_type: str = "local",
    idp_sub: str = "",
    db_path: str | None = None,
    home_directory: str | None = None,
    must_change_password: bool = False,
    user_id: str | None = None,
    prehashed: str | None = None,
) -> dict[str, Any]:
    """`user_id` and `prehashed` (the password's hash, made once): an administrator's account is
    recorded with the root service under both before it is written here (admin_verifiers)."""
    username_clean = checked_username(username)

    now = time.time()
    user_id = user_id or str(uuid.uuid4())
    pwd_hash = prehashed or hash_password(password)

    resolved_home = home_directory or default_home(username_clean)

    with users_db_session(db_path) as conn:
        # Check role exists
        role = conn.execute("SELECT id FROM roles WHERE id = ?", (role_id,)).fetchone()
        if not role:
            role_id = "share_user"

        conn.execute(
            """
            INSERT INTO users (
                id, username, display_name, email, password_hash, role_id, status,
                must_change_password, home_directory, storage_quota_bytes,
                idp_type, idp_sub, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                user_id,
                username_clean,
                display_name.strip() or username_clean,
                email.strip(),
                pwd_hash,
                role_id,
                "active",
                1 if must_change_password else 0,
                resolved_home,
                storage_quota_bytes,
                idp_type,
                idp_sub,
                now,
                now,
            ),
        )

    ret = get_user_by_id(user_id, db_path)
    if ret is None:  # the row was written a moment ago; nothing to sync or hand back
        raise LookupError(f"user {user_id} is missing right after it was created")
    try:
        eng = _samba_engine() if role_id != helper_access.ROLE else None  # helpers never reach the shares
        if eng is not None:
            # a temporary password the person must change never opens the shares: Samba gets the
            # real one at the change (update_user_password) (OS9-FILESMEDIA-7)
            smb_password = secrets.token_urlsafe(32) if must_change_password else password
            eng.sync_samba_user(username=username_clean, password=smb_password)
    except Exception:
        ignored("backend.users_db.create_user")
    _refresh_samba_access()  # a new person is in, or out of, each share's network list at once (SET-01)
    _people_changed()  # the family sign-in for other apps follows (SET-19)
    return ret


def update_user_password(
    user_id: str,
    new_password: str,
    db_path: str | None = None,
    keep_token: str | None = None,
    revoke_tokens: bool = False,
    prehashed: str | None = None,
    same_password: bool = False,
) -> bool:
    """Sets a new password and ends the user's sessions (except `keep_token`, the caller's own).

    A new password also removes the person's phone passwords (calendar sync and music players) and music keys: their
    phones ask again, so a phone set up by whoever knew the old password stops at once (secfix1).
    `same_password` is only the same password stored with a newer hash (at sign-in): that keeps them.
    `revoke_tokens` also deletes the user's API tokens: an admin resetting someone's password
    (often after a compromise) must not leave working tokens behind (SEC-4). `prehashed` is the new
    password's hash when it was made already (the root service's copy got the same one)."""
    new_hash = prehashed or hash_password(new_password)
    now = time.time()
    keep_hash = hashlib.sha256(keep_token.encode("utf-8")).hexdigest() if keep_token else ""
    with users_db_session(db_path) as conn:
        res = conn.execute(
            """
            UPDATE users SET password_hash = ?, updated_at = ?, password_changed_at = ?, must_change_password = 0
            WHERE id = ?
        """,
            (new_hash, now, now, user_id),
        )
        conn.execute("DELETE FROM sessions WHERE user_id = ? AND session_id_hash != ?", (user_id, keep_hash))
        if revoke_tokens:
            conn.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))
        elif not same_password:
            music, keys = json.dumps([MUSIC_PHONE_SCOPE]), json.dumps([MUSIC_KEY_SCOPE])
            conn.execute(
                "DELETE FROM api_tokens WHERE user_id = ? AND scopes_json IN (?, ?, ?)",
                (user_id, PHONE_SCOPES, music, keys),
            )
    # Clear in-memory cache
    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE.clear()
    if res.rowcount > 0:
        sessions_ended(user_id)
    if revoke_tokens:
        _evict_user_caches(user_id)
    if res.rowcount > 0 and user_id == "admin-00000000-0000-0000-0000-000000000001":
        _forget_first_time_password()
    if res.rowcount > 0:
        try:
            user = get_user_by_id(user_id, db_path=db_path)
            if user:
                _sign_in_changed(user["username"])
            # a two-factor or passkey account's password never opens SMB: it has its own (SEC-28, SEC-5)
            if user and not smb_has_own_password(user, db_path=db_path):
                eng = _samba_engine()
                if eng is not None:
                    eng.sync_samba_user(username=user["username"], password=new_password)
        except Exception:
            ignored("backend.users_db.update_user_password")
    return res.rowcount > 0


def passkey_second_step(user_id: str, db_path: str | None = None) -> bool:
    """Whether the person has a passkey that works as their second step (one made for the family
    portal only does not). Read here, not in services/passkeys, which needs the WebAuthn library:
    rclone's auth proxy asks it for every SFTP and WebDAV sign-in (OS10-SEC-5)."""
    try:
        with users_db_session(db_path, readonly=True) as conn:
            row = conn.execute(
                "SELECT 1 FROM passkeys WHERE user_id = ? AND portal_only = 0 LIMIT 1", (str(user_id or ""),)
            ).fetchone()
    except sqlite3.OperationalError:  # a store made before passkeys: nobody has one
        return False
    return row is not None


def passkeys_of(user_id: str, db_path: str | None = None) -> list[dict[str, Any]]:
    """The person's passkeys, oldest first: name and whether it works only in the family portal
    (here for the console's reset command, which runs below the services)."""
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            "SELECT name, portal_only FROM passkeys WHERE user_id = ? ORDER BY created_at", (user_id,)
        ).fetchall()
    return [{"name": r["name"], "portal_only": bool(r["portal_only"])} for r in rows]


def remove_passkeys(user_id: str, db_path: str | None = None) -> int:
    """Removes all the person's passkeys; returns how many portal sessions ended with them."""
    with users_db_session(db_path) as conn:
        conn.execute("DELETE FROM passkeys WHERE user_id = ?", (user_id,))
    return sessions_ended(user_id)


def smb_has_own_password(user: dict[str, Any], db_path: str | None = None) -> bool:
    """A person whose account password must not open the shared folders: SMB can't ask for the second
    step, so with a code (SEC-28) or a passkey (OS10-SEC-5) they reach them with a password of their own."""
    return bool(user.get("mfa_enabled")) or passkey_second_step(str(user.get("id") or ""), db_path=db_path)


def _smb_password() -> str:
    """Four groups of five letters and digits, easy to type into a computer once."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(4))


def set_smb_password(user_id: str, db_path: str | None = None) -> str | None:
    """A new SMB-only password for this person, returned once (SEC-28: two-factor accounts reach
    the shares with it instead of their account password). None when Samba could not take it."""
    user = get_user_by_id(user_id, db_path=db_path)
    if not user:
        return None
    eng = _samba_engine()
    if eng is None:
        return None
    password = _smb_password()
    return password if eng.sync_samba_user(username=user["username"], password=password) else None


def seal_smb_for_two_factor(user_id: str, db_path: str | None = None) -> None:
    """After two-factor is turned on, the account password stops opening SMB (SEC-28)."""
    user = get_user_by_id(user_id, db_path=db_path)
    if not user:
        return
    try:
        eng = _samba_engine()
        if eng is not None:
            eng.sync_samba_user(username=user["username"], password=secrets.token_urlsafe(32))
    except (OSError, RuntimeError, ValueError):
        ignored("backend.users_db.seal_smb_for_two_factor")


def seal_smb_for_existing_two_factor(marker: str, db_path: str | None = None) -> int:
    """Once, on the first start of 1.12: accounts that already had two-factor (D11)."""
    if os.path.exists(marker):
        return 0
    with users_db_session(db_path) as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM users WHERE mfa_enabled = 1").fetchall()]
    for uid in ids:
        seal_smb_for_two_factor(uid, db_path=db_path)
    with open(marker, "w", encoding="utf-8") as f:
        f.write(f"{len(ids)}\n")
    return len(ids)


def seal_smb_for_existing_passkeys(marker: str, db_path: str | None = None) -> list[str]:
    """Once: people who had a passkey as their second step before it closed their shared folders to
    the account password (OS10-SEC-5), without a code (those were sealed in 1.12). Returns their names."""
    if os.path.exists(marker):
        return []
    with users_db_session(db_path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT u.id, u.username FROM users u JOIN passkeys p ON p.user_id = u.id "
            "WHERE p.portal_only = 0 AND COALESCE(u.mfa_enabled, 0) = 0"
        ).fetchall()
    for row in rows:
        seal_smb_for_two_factor(row["id"], db_path=db_path)
    with open(marker, "w", encoding="utf-8") as f:
        f.write(f"{len(rows)}\n")
    return [str(r["username"]) for r in rows]


def _evict_user_caches(user_id: str) -> None:
    """Drops one user's cached sessions and API tokens so the next request re-reads role and status."""
    with _SESSION_CACHE_LOCK:
        for k in [k for k, v in _SESSION_CACHE.items() if v.get("user_id") == user_id]:
            _SESSION_CACHE.pop(k, None)
    with _TOKEN_CACHE_LOCK:
        for k in [k for k, v in _TOKEN_CACHE.items() if v.get("user_id") == user_id]:
            _TOKEN_CACHE.pop(k, None)


def assert_remaining_superadmin_guard(
    conn: sqlite3.Connection, target_user_id: str, action: str = "disable, demote, or delete"
) -> None:
    """Ensures at least one OTHER active SuperAdmin exists before mutating or deleting target_user_id."""
    row = conn.execute("SELECT role_id, status FROM users WHERE id = ?", (target_user_id,)).fetchone()
    if row and row["role_id"] == "superadmin" and row["status"] == "active":
        other_admins = conn.execute(
            "SELECT COUNT(*) AS c FROM users WHERE role_id = 'superadmin' AND status = 'active' AND id != ?",
            (target_user_id,),
        ).fetchone()["c"]
        if other_admins < 1:
            raise ValueError(f"Cannot {action} the only active SuperAdmin.")


@contextmanager
def edit_user_preferences(user_id: str):
    """Merge partial changes against the latest row, even when independent saves overlap."""
    with users_db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT preferences_json FROM users WHERE id = ? AND status = 'active'", (user_id,)
        ).fetchone()
        if not row:
            yield None
            return
        previous = json.loads(row["preferences_json"] or "{}") or {}
        preferences = dict(previous)
        yield preferences
        if preferences != previous:
            conn.execute(
                "UPDATE users SET preferences_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(preferences), time.time(), user_id),
            )


def update_user_profile(
    user_id: str,
    display_name: str | None = None,
    email: str | None = None,
    role_id: str | None = None,
    status: str | None = None,
    storage_quota_bytes: int | None = None,
    preferences: dict[str, Any] | None = None,
    db_path: str | None = None,
    signin_hours: dict[str, Any] | None | bool = False,
) -> bool:
    """signin_hours: a dict sets them, None removes them, False (the default) leaves them as they are."""
    now = time.time()
    with users_db_session(db_path) as conn:
        if status is not None and status != "active":
            assert_remaining_superadmin_guard(conn, user_id, action="disable")
        elif role_id is not None and role_id != "superadmin":
            assert_remaining_superadmin_guard(conn, user_id, action="demote")
        was = conn.execute("SELECT username, role_id FROM users WHERE id = ?", (user_id,)).fetchone()

        updates = ["updated_at = ?"]
        params: list[Any] = [now]

        if display_name is not None:
            updates.append("display_name = ?")
            params.append(display_name.strip())
        if email is not None:
            updates.append("email = ?")
            params.append(email.strip())
        if role_id is not None:
            updates.append("role_id = ?")
            params.append(role_id)
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if storage_quota_bytes is not None:
            updates.append("storage_quota_bytes = ?")
            params.append(storage_quota_bytes)
        if preferences is not None:
            updates.append("preferences_json = ?")
            params.append(json.dumps(preferences))
        if signin_hours is not False:
            updates.append("signin_hours_json = ?")
            params.append(json.dumps(signin_hours) if signin_hours else "")

        params.append(user_id)
        res = conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)
        if status is not None and status != "active":
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        changed = res.rowcount > 0
    if role_id is not None or status is not None:
        _evict_user_caches(user_id)
        if status is not None:
            _bump_people()
            _network_follows_status(user_id, status == "active")
        # their SMB access follows the new role or status (SEC-28): a restart only for a loss (ROLESMB-1)
        _refresh_samba_access(by_person=True)
    if changed and (display_name is not None or email is not None or role_id is not None):
        _people_changed()  # the family sign-in for other apps follows (SET-19)
    if changed and was and status is None and role_id is not None and role_id != was["role_id"]:
        _sign_in_changed(was["username"])  # SFTP and WebDAV serve by role: all storage, or a home folder
    return changed


def set_avatar_url(user_id: str, url: str, db_path: str | None = None) -> bool:
    """Keeps the address of the account's picture ("" for none): backend/services/avatars.py."""
    with users_db_session(db_path) as conn:
        res = conn.execute("UPDATE users SET avatar_url = ?, updated_at = ? WHERE id = ?", (url, time.time(), user_id))
    return res.rowcount > 0


def _network_follows_status(user_id: str, active: bool) -> None:
    """A person who is turned off loses their network folders and their sign-in to other apps at
    once, and gets them back when turned on again. Turning off ended only the web session: the
    private folder and open shares stayed reachable over the network, and the family sign-in
    for other apps stayed valid until someone pressed "Update people now" (SET-10)."""
    user = get_user_by_id(user_id) or {}
    name = str(user.get("username") or "")
    if not name:
        return
    _sign_in_changed(name)
    try:
        eng = _samba_engine()
        if eng is not None:
            from backend.signin_hours import network_open

            # turned on outside their sign-in hours, or before a new password: on at the next minute
            # that allows it (services/smb_hours.py)
            eng.set_account_enabled(name, active and network_open(user))
    except (OSError, ValueError, RuntimeError):
        logger.warning("[Users] could not switch the network account of %s", name, exc_info=True)

    def others() -> None:
        for hook in list(_STATUS_HOOKS):
            try:
                hook(user, active)
            except (OSError, ValueError, RuntimeError, KeyError):
                logger.warning("[Users] a service did not follow the status of %s", name, exc_info=True)

    if _STATUS_HOOKS and not test_mode():
        threading.Thread(target=others, name="StatusFollowers", daemon=True).start()


_STATUS_HOOKS: list[Any] = []


def on_status_change(hook: Any) -> None:
    """Registers hook(user, active), called after a person is turned off or on. For services
    above this module (family sign-in for other apps), which it must not import."""
    if hook not in _STATUS_HOOKS:
        _STATUS_HOOKS.append(hook)


_SECURITY_EVENT_HOOKS: list[Any] = []
_SAMBA_ENGINE_GETTER: Any = None
_SAMBA_REFRESH_HOOK: Any = None


def on_security_event(hook: Any) -> None:
    """Register hook(event_type, status, actor_username, actor_ip, details, actor_id=...) for security
    audit alerts."""
    if hook not in _SECURITY_EVENT_HOOKS:
        _SECURITY_EVENT_HOOKS.append(hook)


def register_samba_hooks(get_engine_fn: Any, refresh_access_fn: Any) -> None:
    """Register Samba account sync & share refresh callbacks so users_db stays in core."""
    global _SAMBA_ENGINE_GETTER, _SAMBA_REFRESH_HOOK
    _SAMBA_ENGINE_GETTER = get_engine_fn
    _SAMBA_REFRESH_HOOK = refresh_access_fn


def _samba_engine() -> Any:
    return _SAMBA_ENGINE_GETTER() if _SAMBA_ENGINE_GETTER is not None else None


def _refresh_samba_access(by_person: bool = False) -> None:
    """by_person: a person's role or status changed (samba_engine.refresh_access)."""
    if _SAMBA_REFRESH_HOOK is None:
        return
    if by_person:
        _SAMBA_REFRESH_HOOK(by_person=True)
    else:
        _SAMBA_REFRESH_HOOK()


_SIGN_IN_HOOKS: list[Any] = []


def on_sign_in_change(hook: Any) -> None:
    """Registers hook(username), called after a person's password, second step or status changes,
    or the person is removed: for servers that keep sign-ins of their own (rclone's SFTP and
    WebDAV), which this module must not import."""
    if hook not in _SIGN_IN_HOOKS:
        _SIGN_IN_HOOKS.append(hook)


def second_step_added(username: str) -> None:
    """A passkey that is a second step was added (OS10-SEC-5): the account password stops opening
    SFTP and WebDAV, as when two-factor is turned on (enable_user_mfa), so the servers forget the
    sign-ins they kept with it. Without this the bare password kept working there until rclone's
    cache ran out."""
    _sign_in_changed(username)


def _sign_in_changed(username: str) -> None:
    if test_mode():  # as the status hooks: the servers of the machine running the tests are left alone
        return
    for hook in list(_SIGN_IN_HOOKS):
        try:
            hook(username)
        except (OSError, ValueError, RuntimeError, KeyError):
            logger.warning("[Users] a server did not forget the sign-in of %s", username, exc_info=True)


_people_rev = 0


def people_rev() -> int:
    """Goes up whenever people or their sign-ins change; the page reloads its lists (SET-19)."""
    return _people_rev


def _bump_people() -> None:
    global _people_rev
    _people_rev += 1


_PEOPLE_HOOKS: list[Any] = []
_people_timer: threading.Timer | None = None
_people_lock = threading.Lock()
PEOPLE_SETTLE_SECS = 2.0


def on_people_change(hook: Any) -> None:
    """Registers hook(), called after people are added, renamed, given a new role or removed
    (SET-19). Changes within PEOPLE_SETTLE_SECS make one call, in the background."""
    if hook not in _PEOPLE_HOOKS:
        _PEOPLE_HOOKS.append(hook)


def _run_people_hooks() -> None:
    for hook in list(_PEOPLE_HOOKS):
        try:
            hook()
        except (OSError, ValueError, RuntimeError, KeyError):
            logger.warning("[Users] a service did not follow a change to the people", exc_info=True)


def _people_changed() -> None:
    global _people_timer
    _bump_people()
    if not _PEOPLE_HOOKS or test_mode():
        return
    with _people_lock:
        if _people_timer is not None:
            _people_timer.cancel()
        _people_timer = threading.Timer(PEOPLE_SETTLE_SECS, _run_people_hooks)
        _people_timer.daemon = True
        _people_timer.start()


def delete_user(user_id: str, db_path: str | None = None) -> bool:
    """Deletes a user. Prevents deleting the last superadmin."""
    target_user = get_user_by_id(user_id, db_path=db_path)
    with users_db_session(db_path) as conn:
        user = conn.execute("SELECT role_id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not user:
            return False
        assert_remaining_superadmin_guard(conn, user_id, action="delete")

        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.execute("DELETE FROM passkeys WHERE user_id = ?", (user_id,))  # RES-3
        with _SESSION_CACHE_LOCK:
            _SESSION_CACHE.clear()
        if target_user:
            try:
                eng = _samba_engine()
                if eng is not None:
                    eng.sync_samba_user(username=target_user["username"], delete=True)
            except Exception:
                ignored("backend.users_db.delete_user")
    _evict_user_caches(user_id)
    from backend import second_step_used

    second_step_used.note_gone(user_id)  # Kiboto OS: and out of the root service's copy (ADR 0006)
    if target_user:
        _sign_in_changed(target_user["username"])
    _refresh_samba_access()  # the network lists no longer name them (SET-01)
    _people_changed()  # the family sign-in for other apps follows (SET-19)
    return True


def disable_admin_user(admin_identifier: str = "admin", db_path: str | None = None) -> dict[str, Any]:
    """
    Safely disables the default admin account:
    1. Verifies another active SuperAdmin exists (fails fast if invariant violated).
    2. Sets status = 'disabled'.
    3. Revokes all active sessions for admin in SQLite, memory cache, and auth.py SESSIONS.
    4. Logs structured security audit event.
    """
    with users_db_session(db_path) as conn:
        admin = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE OR id = ?",
            (admin_identifier, admin_identifier),
        ).fetchone()
        if not admin:
            raise ValueError(f"Admin account '{admin_identifier}' not found.")

        admin_id = admin["id"]
        assert_remaining_superadmin_guard(conn, admin_id, action="disable")

        now = time.time()
        conn.execute("UPDATE users SET status = 'disabled', updated_at = ? WHERE id = ?", (now, admin_id))
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (admin_id,))

    _evict_user_caches(admin_id)
    _sign_in_changed(admin["username"])

    log_security_event(
        "admin.account.disabled",
        "success",
        actor_id=admin_id,
        actor_username=admin["username"],
        details={"guardrail_validated": True, "action": "disable_default_admin"},
        db_path=db_path,
    )
    return {"status": "ok", "user_id": admin_id, "username": admin["username"], "disabled": True}


def record_successful_login(user_id: str, ip: str, db_path: str | None = None) -> None:
    now = time.time()
    with users_db_session(db_path) as conn:
        conn.execute(
            """
            UPDATE users SET last_login_at = ?, last_login_ip = ? WHERE id = ?
        """,
            (now, ip, user_id),
        )


# ==============================================================================
# 3. Session Management (Hybrid Opaque Token / Cookie)
# ==============================================================================


def create_user_session(
    user_id: str,
    username: str,
    ip: str = "",
    user_agent: str = "",
    is_remembered: bool = False,
    db_path: str | None = None,
    ttl: float | None = None,
    from_box: str = "",
    stepped_at: float = 0.0,
) -> str:
    """A new session. `ttl`: shorter than the usual (a session opened from another box, ADR 0030);
    `from_box`: the box it was opened from (box_session); `stepped_at`: when a second step was finished."""
    _bump_people()  # the devices list follows (SET-19)
    raw_token = page_key.new_token()  # its cookie works only beside the page key (ADR 0025)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    now = time.time()
    expires_at = now + (ttl if ttl else 30 * 86400 if is_remembered else config.SESSION_TTL)

    with users_db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sessions (
                session_id_hash, user_id, username, created_at, expires_at,
                last_active_at, ip_address, user_agent, is_remembered, from_box, stepped_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                token_hash,
                user_id,
                username,
                now,
                expires_at,
                now,
                ip,
                user_agent,
                1 if is_remembered else 0,
                from_box,
                float(stepped_at or 0),
            ),
        )

        u_row = conn.execute(
            """
            SELECT u.role_id, u.must_change_password, u.signin_hours_json, r.scopes_json, h.ends_at AS helper_ends
            FROM users u
            JOIN roles r ON u.role_id = r.id
            LEFT JOIN helpers h ON h.user_id = u.id
            WHERE u.id = ?
        """,
            (user_id,),
        ).fetchone()

        role_id = u_row["role_id"] if u_row else "share_user"
        scopes = json.loads(u_row["scopes_json"]) if u_row and u_row["scopes_json"] else []
        must_change = bool(u_row["must_change_password"]) if u_row else False

    # Cache in memory
    session_data = {
        "user_id": user_id,
        "username": username,
        "role_id": role_id,
        "scopes": scopes,
        "created_at": now,
        "expires_at": expires_at,
        "last_active_at": now,
        "ip_address": ip,
        "user_agent": user_agent,
        "must_change_password": must_change,
        # without it a remembered session got the short idle limit until the next restart (SEC-36)
        "is_remembered": bool(is_remembered),
        # the account's sign-in hours. A session started after the hours were saved was remembered
        # without them and never checked again: it worked past their end for up to 30 days (SET-10)
        "signin_hours": _signin_hours_of(u_row) if u_row else None,
        "locked": False,
        "helper_ends": u_row["helper_ends"] if u_row else None,
        "from_box": from_box,
        "stepped_at": float(stepped_at or 0),
    }
    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE[token_hash] = session_data

    return raw_token


def _update_session_activity_sync(token_hash: str, now: float, db_path: str | None = None) -> None:
    try:
        with users_db_session(db_path) as conn:
            conn.execute("UPDATE sessions SET last_active_at = ? WHERE session_id_hash = ?", (now, token_hash))
    except Exception as e:
        logger.debug(f"Failed to update session last_active_at: {e}")


def _idle_too_long(last_active: float, remembered: bool, now: float) -> bool:
    """A session nobody used for days ends, even before it expires (SEC-12)."""
    idle = config.REMEMBERED_SESSION_IDLE_SECS if remembered else config.SESSION_IDLE_SECS
    return bool(last_active) and now - float(last_active) > idle


def _helper_over(sess: Any, now: float) -> bool:
    """A helper's session whose end time has come: it ends on its next request (mkt-g)."""
    data = dict(sess)
    return data.get("role_id") == helper_access.ROLE and helper_access.time_over(data.get("helper_ends"), now)


def helper_ends(user_id: str, db_path: str | None = None) -> float | None:
    """When a helper account ends; None for anyone else (or a helper with no end, which never signs in)."""
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute("SELECT ends_at FROM helpers WHERE user_id = ?", (user_id,)).fetchone()
    return float(row["ends_at"]) if row else None


def set_helper(
    user_id: str, ends_at: float, note: str | None = None, made_by: str = "", db_path: str | None = None
) -> None:
    """Records (or moves) a helper account's end; its cached sessions read the new end at once."""
    with users_db_session(db_path) as conn:
        conn.execute(
            "INSERT INTO helpers (user_id, ends_at, note, made_by, made_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET ends_at = excluded.ends_at, "
            "note = CASE WHEN ? THEN excluded.note ELSE helpers.note END",
            (user_id, float(ends_at), note or "", made_by, time.time(), note is not None),
        )
    forget_cached_sessions(user_id)


def _signin_hours_of(row: Any) -> dict[str, Any] | None:
    from backend.signin_hours import from_json

    try:
        return from_json(row["signin_hours_json"])
    except (IndexError, KeyError):
        return None


def _locked_of(row: Any) -> bool:
    try:
        return bool(row["locked_at"])
    except (IndexError, KeyError):
        return False  # a sessions table from before the lock column (it is added at start)


# Sessions ended by another process (`kiboto reset-admin` at the console) are gone from the database,
# but the running service still held them in memory: that process replaces this file in the data
# folder, and the service drops every session and token it holds at its next request.
ENDED_ELSEWHERE = ".sessions-ended"
ENDED_CHECK_INTERVAL_S = 1.0
_ended_seen: tuple[int, int] = (-1, -1)
_ended_checked_at: float = -1e9
_ended_checked_path: str = ""
_ended_lock = threading.Lock()


def _ended_file() -> str:
    return os.path.join(config.DATA_DIR, ENDED_ELSEWHERE)


def note_sessions_ended() -> None:
    """Said by a process other than the service after it ended sessions or tokens in the database."""
    global _ended_checked_at
    from backend.fsutil import atomic_write_json

    atomic_write_json(_ended_file(), {"at": time.time()})  # a new file each time (os.replace)
    with _ended_lock:
        _ended_checked_at = -1e9


def _mono_now() -> float:
    return float(time.monotonic()) if hasattr(time, "monotonic") else float(time.time())


def _ended_check_fresh() -> bool:
    path = _ended_file()
    return path == _ended_checked_path and (_mono_now() - _ended_checked_at) < ENDED_CHECK_INTERVAL_S


def _drop_if_ended_elsewhere() -> None:
    global _ended_seen, _ended_checked_at, _ended_checked_path
    path = _ended_file()
    now_mono = _mono_now()
    if path == _ended_checked_path and (now_mono - _ended_checked_at) < ENDED_CHECK_INTERVAL_S:
        return
    with _ended_lock:
        now_mono = _mono_now()
        if path == _ended_checked_path and (now_mono - _ended_checked_at) < ENDED_CHECK_INTERVAL_S:
            return
        try:
            st = os.stat(path)
            stamp = (st.st_ino, st.st_mtime_ns)
        except OSError:
            stamp = (0, 0)
        _ended_checked_at = now_mono
        _ended_checked_path = path
        if stamp == _ended_seen:
            return
        with _SESSION_CACHE_LOCK:
            _SESSION_CACHE.clear()
        with _TOKEN_CACHE_LOCK:
            _TOKEN_CACHE.clear()
        _ended_seen = stamp


def get_cached_session_fast(raw_token: str, db_path: str | None = None) -> dict[str, Any] | None:
    """Zero-syscall warm `_SESSION_CACHE` hit for `auth_middleware` on the asyncio event loop.

    Returns `None` on a cache miss OR whenever the 1 s `_drop_if_ended_elsewhere()` stat check is
    due, so callers fall back to `asyncio.to_thread(get_current_session, token)` without ever
    touching disk or SQLite on the event loop.
    """
    if not raw_token or not _ended_check_fresh():
        return None
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = time.time()
    with _SESSION_CACHE_LOCK:
        s = _SESSION_CACHE.get(token_hash)
        if s is None:
            return None
        if (
            s["expires_at"] > now
            and not _idle_too_long(s.get("last_active_at", 0), s.get("is_remembered", False), now)
            and not _helper_over(s, now)
        ):
            if now - s.get("last_active_at", 0) > 60:
                s["last_active_at"] = now
                threading.Thread(
                    target=_update_session_activity_sync,
                    args=(token_hash, now, db_path),
                    daemon=True,
                ).start()
            return s
        del _SESSION_CACHE[token_hash]
        return None


def forget_cached_tokens() -> None:
    """Drops every cached API token, so the next request reads its role's scopes again."""
    with _TOKEN_CACHE_LOCK:
        _TOKEN_CACHE.clear()


def forget_cached_sessions(user_id: str) -> None:
    """Drops a person's cached sessions, so the next request reads their account again."""
    with _SESSION_CACHE_LOCK:
        for k in [k for k, v in _SESSION_CACHE.items() if v.get("user_id") == user_id]:
            _SESSION_CACHE.pop(k, None)


def validate_user_session(raw_token: str, db_path: str | None = None) -> dict[str, Any] | None:
    if not raw_token:
        return None
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = time.time()
    _drop_if_ended_elsewhere()

    # Fast in-memory check
    with _SESSION_CACHE_LOCK:
        if token_hash in _SESSION_CACHE:
            s = _SESSION_CACHE[token_hash]
            if (
                s["expires_at"] > now
                and not _idle_too_long(s.get("last_active_at", 0), s.get("is_remembered", False), now)
                and not _helper_over(s, now)
            ):
                if now - s.get("last_active_at", 0) > 60:
                    s["last_active_at"] = now
                    threading.Thread(
                        target=_update_session_activity_sync,
                        args=(token_hash, now, db_path),
                        daemon=True,
                    ).start()
                return s
            else:
                del _SESSION_CACHE[token_hash]
                return None

    # SQLite lookup
    with users_db_session(db_path) as conn:
        row = conn.execute(
            """
            SELECT s.*, u.status, u.role_id, u.must_change_password, u.signin_hours_json, r.scopes_json,
                   h.ends_at AS helper_ends
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            JOIN roles r ON u.role_id = r.id
            LEFT JOIN helpers h ON h.user_id = u.id
            WHERE s.session_id_hash = ?
        """,
            (token_hash,),
        ).fetchone()

        if not row:
            return None

        if (
            row["status"] != "active"
            or row["expires_at"] <= now
            or _idle_too_long(row["last_active_at"], bool(row["is_remembered"]), now)
            or _helper_over(row, now)
        ):
            conn.execute("DELETE FROM sessions WHERE session_id_hash = ?", (token_hash,))
            return None

        # Update last_active timestamp periodically (every 5 minutes)
        if now - row["last_active_at"] > 300:
            conn.execute("UPDATE sessions SET last_active_at = ? WHERE session_id_hash = ?", (now, token_hash))

        session_data = {
            "user_id": row["user_id"],
            "username": row["username"],
            "role_id": row["role_id"],
            "scopes": json.loads(row["scopes_json"] or "[]"),
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "last_active_at": now,
            "ip_address": row["ip_address"],
            "user_agent": row["user_agent"],
            "must_change_password": bool(row["must_change_password"]),
            "is_remembered": bool(row["is_remembered"]),
            "signin_hours": _signin_hours_of(row),
            "locked": _locked_of(row),
            "helper_ends": row["helper_ends"],
            "from_box": str(_column(row, "from_box", "") or ""),  # opened from another box (box_session)
            "stepped_at": float(_column(row, "stepped_at", 0.0) or 0),
        }

        with _SESSION_CACHE_LOCK:
            _SESSION_CACHE[token_hash] = session_data

        return session_data


def set_session_locked(raw_token: str, locked: bool, db_path: str | None = None) -> bool:
    """Locks or unlocks one session (the desktop's lock screen, backend/session_lock.py). Kept in the
    sessions table, so a restart keeps it; True when the session exists."""
    if not raw_token:
        return False
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with users_db_session(db_path) as conn:
        found = (
            conn.execute(
                "UPDATE sessions SET locked_at = ? WHERE session_id_hash = ?",
                (time.time() if locked else 0, token_hash),
            ).rowcount
            > 0
        )
    with _SESSION_CACHE_LOCK:
        cached = _SESSION_CACHE.get(token_hash)
        if cached is not None:
            cached["locked"] = locked
    if found and locked:
        _session_closed(token_hash)
    return found


def confirm_box_session(raw_token: str, db_path: str | None = None) -> bool:
    """A session opened from another box was confirmed with the password here (box_session): the mark
    goes, in the table and in memory. True when the session was so marked."""
    if not raw_token:
        return False
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with users_db_session(db_path) as conn:
        done = (
            conn.execute(
                "UPDATE sessions SET from_box = '' WHERE session_id_hash = ? AND from_box != ''", (token_hash,)
            ).rowcount
            > 0
        )
    with _SESSION_CACHE_LOCK:
        cached = _SESSION_CACHE.get(token_hash)
        if cached is not None:
            cached["from_box"] = ""
    return done


def end_locked_session(raw_token: str, user_id: str, db_path: str | None = None) -> bool:
    """Ends one session that is locked and belongs to user_id (a passkey unlock made a new session to
    replace it, backend/api/desktop_lock.py); True when it was ended. An unlocked session, or one
    of someone else, is left as it is."""
    if not raw_token or not user_id:
        return False
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with users_db_session(db_path) as conn:
        ended = (
            conn.execute(
                "DELETE FROM sessions WHERE session_id_hash = ? AND user_id = ? AND locked_at > 0",
                (token_hash, user_id),
            ).rowcount
            > 0
        )
    if ended:
        _bump_people()  # the devices list follows (SET-19)
        with _SESSION_CACHE_LOCK:
            _SESSION_CACHE.pop(token_hash, None)
        _session_closed(token_hash)
    return ended


def session_locked(raw_token: str) -> bool:
    """Whether a session is locked, from the in-memory sessions only: cheap enough for every chunk of a
    live stream. A session not held in memory is read again (locked or not) at its next request."""
    if not raw_token:
        return False
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with _SESSION_CACHE_LOCK:
        cached = _SESSION_CACHE.get(token_hash)
        return bool(cached and cached.get("locked"))


def cached_session_state(raw_token: str) -> str:
    """'locked' or 'open' for a session held in memory; '' when it isn't (signed out, ended, or not
    read since this process started): an open websocket then reads it again (OS9-UI-2)."""
    if not raw_token:
        return ""
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with _SESSION_CACHE_LOCK:
        cached = _SESSION_CACHE.get(token_hash)
        return "" if cached is None else ("locked" if cached.get("locked") else "open")


def revoke_user_session(raw_token: str, db_path: str | None = None) -> None:
    _bump_people()  # the devices list follows (SET-19)
    if not raw_token:
        return
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE.pop(token_hash, None)
    with users_db_session(db_path) as conn:
        conn.execute("DELETE FROM sessions WHERE session_id_hash = ?", (token_hash,))
    _session_closed(token_hash)
    session_ended([token_hash])


def revoke_session_by_hash(session_id_hash_prefix: str, user_id: str, db_path: str | None = None) -> bool:
    """Revokes a session by hash prefix and immediately purges it from in-memory cache."""
    _bump_people()  # the devices list follows (SET-19)
    with users_db_session(db_path) as conn:
        args = (f"{session_id_hash_prefix}%", user_id)
        ended = [
            r[0]
            for r in conn.execute(
                "SELECT session_id_hash FROM sessions WHERE session_id_hash LIKE ? AND user_id = ?", args
            ).fetchall()
        ]
        res = conn.execute("DELETE FROM sessions WHERE session_id_hash LIKE ? AND user_id = ?", args)
        deleted = res.rowcount > 0
    with _SESSION_CACHE_LOCK:
        to_del = [
            k for k, v in _SESSION_CACHE.items() if k.startswith(session_id_hash_prefix) and v.get("user_id") == user_id
        ]
        for k in to_del:
            _SESSION_CACHE.pop(k, None)
    if deleted:
        _session_closed(session_id_hash_prefix)
    session_ended(ended)
    return deleted


def revoke_all_sessions_for_user(user_id: str, except_token: str | None = None, db_path: str | None = None) -> int:
    """Ends the person's sessions (all but except_token's); returns how many sessions kept elsewhere
    (the family portal's) ended with them."""
    _bump_people()  # the devices list follows (SET-19)
    except_hash = hashlib.sha256(except_token.encode("utf-8")).hexdigest() if except_token else ""
    with users_db_session(db_path) as conn:
        if except_hash:
            conn.execute("DELETE FROM sessions WHERE user_id = ? AND session_id_hash != ?", (user_id, except_hash))
        else:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE.clear()
    return sessions_ended(user_id)


# hook(user_id), called when a person's sessions are ended (sign out everywhere, a lost device, a
# new password): for sessions kept elsewhere, such as the family portal's, which this module must
# not import. Those kept reading the person's files after "sign out everywhere" (OS10-SEC-7).
_SESSIONS_ENDED_HOOKS: list[Any] = []
_SESSION_CLOSED_HOOKS: list[Any] = []


def on_sessions_ended(hook: Any) -> None:
    if hook not in _SESSIONS_ENDED_HOOKS:
        _SESSIONS_ENDED_HOOKS.append(hook)


def on_session_closed(hook: Any) -> None:
    if hook not in _SESSION_CLOSED_HOOKS:
        _SESSION_CLOSED_HOOKS.append(hook)


def _session_closed(session_hash_prefix: str) -> None:
    if not session_hash_prefix:
        return
    for hook in list(_SESSION_CLOSED_HOOKS):
        try:
            hook(session_hash_prefix)
        except (OSError, ValueError, RuntimeError, KeyError):
            logger.warning("[Users] session-closed hook failed", exc_info=True)


def sessions_ended(user_id: str) -> int:
    """Tells the hooks; returns how many sessions they ended (a hook may return its count)."""
    ended = 0
    for hook in list(_SESSIONS_ENDED_HOOKS):
        try:
            got = hook(user_id)
            ended += got if isinstance(got, int) and not isinstance(got, bool) else 0
        except (OSError, ValueError, RuntimeError, KeyError):
            logger.warning("[Users] sessions kept elsewhere for %s were not ended", user_id, exc_info=True)
    return ended


# hook(session hashes), called when single sessions end by a sign out (Sign out on this device,
# "Not you?", a device signed out from the devices list): header sign-ins made with one of them end
# too (sso_provider.signed_out), which this module must not import.
_SESSION_ENDED_HOOKS: list[Any] = []


def on_session_ended(hook: Any) -> None:
    if hook not in _SESSION_ENDED_HOOKS:
        _SESSION_ENDED_HOOKS.append(hook)


def session_ended(session_hashes: list[str]) -> None:
    for hook in list(_SESSION_ENDED_HOOKS) if session_hashes else []:
        try:
            hook(list(session_hashes))
        except (OSError, ValueError, RuntimeError, KeyError, sqlite3.Error):
            logger.warning("[Users] sign-ins made with an ended session were not ended", exc_info=True)


def list_user_sessions(user_id: str, db_path: str | None = None) -> list[dict[str, Any]]:
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            """
            SELECT session_id_hash, created_at, expires_at, last_active_at, ip_address, user_agent, is_remembered
            FROM sessions
            WHERE user_id = ? AND expires_at > ?
            ORDER BY last_active_at DESC
        """,
            (user_id, now := time.time()),
        ).fetchall()
        # a session left unused past its idle time is refused on its next use (SEC-12): it is not
        # "signed in now", though its row waits for the sweep (actui-b)
        return [dict(r) for r in rows if not _idle_too_long(r["last_active_at"] or 0, bool(r["is_remembered"]), now)]


def list_all_active_sessions(limit: int = 50, db_path: str | None = None) -> list[dict[str, Any]]:
    """List active sessions across all active accounts with masked 12-char id prefixes only.

    Never returns raw tokens or full session hashes.
    """
    cap = max(1, min(200, int(limit)))
    now = time.time()
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            """
            SELECT s.session_id_hash, s.user_id, s.username, u.role_id,
                   s.created_at, s.expires_at, s.last_active_at,
                   s.ip_address, s.user_agent, s.is_remembered
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            WHERE s.expires_at > ? AND COALESCE(u.status, 'active') = 'active'
            ORDER BY s.last_active_at DESC
            LIMIT ?
        """,
            (now, cap * 2),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        if _idle_too_long(r["last_active_at"] or 0, bool(r["is_remembered"]), now):
            continue
        out.append(
            {
                "id": str(r["session_id_hash"])[:12],
                "user_id": str(r["user_id"]),
                "username": str(r["username"]),
                "role_id": str(r["role_id"] or "share_user"),
                "created_at": float(r["created_at"] or 0.0),
                "expires_at": float(r["expires_at"] or 0.0),
                "last_active_at": float(r["last_active_at"] or 0.0),
                "ip_address": str(r["ip_address"] or ""),
                "user_agent": str(r["user_agent"] or ""),
                "is_remembered": bool(r["is_remembered"]),
            }
        )
        if len(out) >= cap:
            break
    return out


def find_session_by_prefix(session_id_prefix: str, db_path: str | None = None) -> dict[str, Any] | None:
    """Find an active session by its 12-character hex id prefix (returns safe metadata only)."""
    prefix = str(session_id_prefix or "").strip().lower()
    if len(prefix) < 12 or any(ch not in "0123456789abcdef" for ch in prefix):
        return None
    now = time.time()
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute(
            """
            SELECT s.session_id_hash, s.user_id, s.username, u.role_id,
                   s.created_at, s.expires_at, s.last_active_at,
                   s.ip_address, s.user_agent, s.is_remembered
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            WHERE s.session_id_hash LIKE ? AND s.expires_at > ?
            LIMIT 1
        """,
            (f"{prefix}%", now),
        ).fetchone()
    if not row or _idle_too_long(row["last_active_at"] or 0, bool(row["is_remembered"]), now):
        return None
    return {
        "id": str(row["session_id_hash"])[:12],
        "user_id": str(row["user_id"]),
        "username": str(row["username"]),
        "role_id": str(row["role_id"] or "share_user"),
        "created_at": float(row["created_at"] or 0.0),
        "expires_at": float(row["expires_at"] or 0.0),
        "last_active_at": float(row["last_active_at"] or 0.0),
        "ip_address": str(row["ip_address"] or ""),
        "user_agent": str(row["user_agent"] or ""),
        "is_remembered": bool(row["is_remembered"]),
    }


def revoke_session_by_prefix(session_id_prefix: str, db_path: str | None = None) -> bool:
    """Revoke any active session matching the 12-char hex prefix and purge it from cache."""
    prefix = str(session_id_prefix or "").strip().lower()
    if len(prefix) < 12 or any(ch not in "0123456789abcdef" for ch in prefix):
        return False
    _bump_people()
    with users_db_session(db_path) as conn:
        ended = [
            r[0]
            for r in conn.execute(
                "SELECT session_id_hash FROM sessions WHERE session_id_hash LIKE ?", (f"{prefix}%",)
            ).fetchall()
        ]
        res = conn.execute("DELETE FROM sessions WHERE session_id_hash LIKE ?", (f"{prefix}%",))
        deleted = res.rowcount > 0
    with _SESSION_CACHE_LOCK:
        for k in [k for k in _SESSION_CACHE if k.startswith(prefix)]:
            _SESSION_CACHE.pop(k, None)
    if deleted:
        _session_closed(prefix)
    session_ended(ended)
    return deleted


# ==============================================================================
# 4. Scoped API Token Operations
# ==============================================================================


# Token lifetimes: every token ends, at most a year after it was made (or last renewed)
TOKEN_MAX_DAYS = 365
# a phone password's scopes as stored: calendar sync only (services/calendar_devices.py, ADR 0026)
PHONE_SCOPE = "calendar:dav"
PHONE_SCOPES = json.dumps([PHONE_SCOPE])
# a music player's phone password: Kiboto's own music server only (services/music_phones.py, mkt-s)
MUSIC_PHONE_SCOPE = "music:subsonic"
# a music player's key (OpenSubsonic apiKeyAuthentication, music-6): the same server only
MUSIC_KEY_SCOPE = "music:apikey"
TOKEN_DEFAULT_DAYS = 90
_DAY = 86400.0


def token_lifetime_days(expires_in_days: int | None) -> int:
    """The lifetime of a new token: the default when none is chosen, never "for ever"."""
    days = TOKEN_DEFAULT_DAYS if expires_in_days is None else int(expires_in_days)
    if not 1 <= days <= TOKEN_MAX_DAYS:
        raise ValueError(f"A token lasts from 1 to {TOKEN_MAX_DAYS} days.")
    return days


def create_scoped_api_token(
    user_id: str,
    name: str,
    scopes: list[str] | None = None,
    expires_in_days: int | None = None,
    db_path: str | None = None,
    folders: list[str] | None = None,
) -> tuple[str, dict[str, Any]]:
    """A new token, shown once. Its lifetime is `expires_in_days` (TOKEN_DEFAULT_DAYS when None, at
    most TOKEN_MAX_DAYS): unused, it ends then; in use, it renews itself (renew_token_if_due), so
    nothing that uses it breaks."""
    raw_token = "zat_" + secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    masked = raw_token[:8] + "..." + raw_token[-4:]
    token_id = str(uuid.uuid4())
    now = time.time()
    days = token_lifetime_days(expires_in_days)
    expires_at = now + days * _DAY

    # A token says what it may do; it never silently becomes "everything" (SEC-4)
    granted_scopes = [s for s in (scopes or []) if isinstance(s, str) and s.strip()]
    if not granted_scopes:
        raise ValueError("Choose what the token may do (at least one scope).")
    allowed = normalize_token_folders(folders)

    with users_db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO api_tokens (
                token_id, user_id, name, token_hash, masked_token, scopes_json,
                created_at, expires_at, folders_json, lifetime_days
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                token_id,
                user_id,
                name.strip(),
                token_hash,
                masked,
                json.dumps(granted_scopes),
                now,
                expires_at,
                json.dumps(allowed),
                days,
            ),
        )

    token_meta = {
        "token_id": token_id,
        "name": name,
        "masked_token": masked,
        "scopes": granted_scopes,
        "folders": allowed,
        "created_at": now,
        "expires_at": expires_at,
        "lifetime_days": days,
    }
    return raw_token, token_meta


_TOKEN_RENEWED: dict[str, float] = {}


def renew_token_if_due(tok: dict[str, Any], db_path: str | None = None, now: float | None = None) -> bool:
    """A token in use: when less than half its lifetime is left, its end moves to a full lifetime
    from now (never past TOKEN_MAX_DAYS), so nothing that uses it breaks; an unused one still ends at
    its date. Written at most once a day per token, never on every request. Returns whether it renewed."""
    if not tok.get("expires_at"):
        return False
    now = time.time() if now is None else now
    days = min(float(tok.get("lifetime_days") or TOKEN_DEFAULT_DAYS), TOKEN_MAX_DAYS)
    token_id = str(tok.get("token_id") or "")
    if float(tok["expires_at"]) - now >= days * _DAY / 2:
        return False
    with _TOKEN_CACHE_LOCK:
        if now - _TOKEN_RENEWED.get(token_id, 0.0) < _DAY:
            return False
        _TOKEN_RENEWED[token_id] = now
    new_end = now + days * _DAY
    try:
        with users_db_session(db_path) as conn:
            conn.execute("UPDATE api_tokens SET expires_at = ? WHERE token_id = ?", (new_end, token_id))
    except sqlite3.Error:  # renewing never blocks the request it came with
        ignored("backend.users_db.renew_token_if_due")
        return False
    tok["expires_at"] = new_end  # the cached copy too
    return True


def end_forever_tokens(db_path: str | None = None, now: float | None = None) -> int:
    """Tokens made before every token had an end get one, a year (TOKEN_MAX_DAYS) from now, and a
    year's lifetime to renew by while in use. Returns how many."""
    now = time.time() if now is None else now
    with users_db_session(db_path) as conn:
        res = conn.execute(
            "UPDATE api_tokens SET expires_at = ?, lifetime_days = ? WHERE expires_at IS NULL OR expires_at <= 0",
            (now + TOKEN_MAX_DAYS * _DAY, TOKEN_MAX_DAYS),
        )
        count = res.rowcount or 0
    if count:
        with _TOKEN_CACHE_LOCK:
            _TOKEN_CACHE.clear()
    return count


MAX_TOKEN_FOLDERS = 20


def normalize_token_folders(folders: list[str] | None) -> list[str]:
    """A token's folder allow-list (COMP-06): absolute, normalised, no duplicates or nested repeats."""
    out: list[str] = []
    for raw in folders or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        p = raw.strip().replace("\\", "/")
        if not p.startswith("/") or ".." in p.split("/"):
            raise ValueError(f"Folders are absolute paths on the NAS, such as /mnt/user/Documents ({raw!r}).")
        p = os.path.normpath(p)
        if p == "/":
            raise ValueError("Leave the folder list empty to allow every folder the account may open.")
        out.append(p)
    out = sorted(set(out))
    # /a/b is already covered by /a
    out = [p for p in out if not any(p != q and p.startswith(q + "/") for q in out)]
    if len(out) > MAX_TOKEN_FOLDERS:
        raise ValueError(f"A token can be limited to at most {MAX_TOKEN_FOLDERS} folders.")
    return out


_TOKEN_USE: dict[str, float] = {}
_TOKEN_USE_EVERY = 60.0


def note_token_use(token_id: str, ip: str = "", client: str = "", db_path: str | None = None) -> bool:
    """Records when, from where and (for MCP) by which client a token was used; at most once a
    minute per token unless the client changes. Returns whether it wrote."""
    if not token_id:
        return False
    now = time.time()
    with _TOKEN_CACHE_LOCK:
        last = _TOKEN_USE.get(token_id, 0.0)
        if not client and now - last < _TOKEN_USE_EVERY:
            return False
        _TOKEN_USE[token_id] = now
    sets, args = ["last_used_at = ?", "last_used_ip = ?"], [now, (ip or "")[:64]]
    if client:
        sets.append("last_client = ?")
        args.append(client[:120])
    try:
        with users_db_session(db_path) as conn:
            conn.execute(f"UPDATE api_tokens SET {', '.join(sets)} WHERE token_id = ?", (*args, token_id))
    except sqlite3.Error:  # recording use never blocks the request it came with
        ignored("backend.users_db.note_token_use")
        return False
    return True


def cap_token_scopes(token_scopes: list[str], role_scopes: list[str]) -> list[str]:
    """What a token may do today: its own scopes, but never more than its owner's current role (SEC-4)."""
    from backend.auth import has_scope

    if not role_scopes:
        return []
    if "*" in token_scopes:
        return list(role_scopes)
    return [s for s in token_scopes if has_scope(role_scopes, s)]


def validate_scoped_api_token(raw_token: str, db_path: str | None = None) -> dict[str, Any] | None:
    if not raw_token or not raw_token.startswith("zat_"):
        return None
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = time.time()
    _drop_if_ended_elsewhere()

    with _TOKEN_CACHE_LOCK:
        if token_hash in _TOKEN_CACHE:
            t = _TOKEN_CACHE[token_hash]
            if not t.get("expires_at") or t["expires_at"] > now:
                return t
            else:
                del _TOKEN_CACHE[token_hash]
                return None

    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute(
            """
            SELECT t.*, u.username, u.status, u.role_id, u.signin_hours_json, r.scopes_json AS role_scopes_json
            FROM api_tokens t
            JOIN users u ON t.user_id = u.id
            LEFT JOIN roles r ON u.role_id = r.id
            WHERE t.token_hash = ?
        """,
            (token_hash,),
        ).fetchone()

        if not row or row["status"] != "active":
            return None

        if row["expires_at"] and row["expires_at"] <= now:
            return None
        scopes = cap_token_scopes(json.loads(row["scopes_json"] or "[]"), json.loads(row["role_scopes_json"] or "[]"))
        if not scopes:
            # nothing its owner's role still allows: the token signs in to nothing, not to every
            # route that only asks for a sign-in
            return None

        token_data = {
            "token_id": row["token_id"],
            "user_id": row["user_id"],
            "username": row["username"],
            "role_id": row["role_id"],
            "scopes": scopes,
            "name": row["name"],
            "expires_at": row["expires_at"],
            "lifetime_days": _lifetime_of(row),
            "folders": _folders_of(row),
            "signin_hours": _signin_hours_of(row),  # the account's sign-in hours apply to its tokens (NSEC-7)
            "is_api_token": True,
        }

        with _TOKEN_CACHE_LOCK:
            _TOKEN_CACHE[token_hash] = token_data

        return token_data


def _column(row: Any, name: str, default: Any) -> Any:
    try:
        return row[name]
    except (IndexError, KeyError):
        return default


def _lifetime_of(row: Any) -> float:
    """A token's lifetime in days: as kept, or (a token made with an end before lifetimes were kept)
    from its end and when it was made, never more than TOKEN_MAX_DAYS."""
    days = float(_column(row, "lifetime_days", 0) or 0)
    if not days and row["expires_at"] and row["created_at"]:
        days = (float(row["expires_at"]) - float(row["created_at"])) / _DAY
    return min(max(days, 1.0), TOKEN_MAX_DAYS) if days else TOKEN_DEFAULT_DAYS


def _folders_of(row: Any) -> list[str]:
    try:
        value = json.loads(row["folders_json"] or "[]")
    except (IndexError, KeyError, ValueError, TypeError):
        return []
    return [p for p in value if isinstance(p, str)] if isinstance(value, list) else []


def list_user_api_tokens(user_id: str, db_path: str | None = None) -> list[dict[str, Any]]:
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            """
            SELECT token_id, name, masked_token, scopes_json, created_at, expires_at, last_used_at, last_used_ip,
                   folders_json, last_client
            FROM api_tokens
            WHERE user_id = ?
            ORDER BY created_at DESC
        """,
            (user_id,),
        ).fetchall()

        res = []
        for r in rows:
            d = dict(r)
            d["scopes"] = json.loads(d.pop("scopes_json", "[]"))
            d["folders"] = _folders_of(r)
            d.pop("folders_json", None)
            res.append(d)
        return res


def revoke_api_token(token_id: str, user_id: str | None = None, db_path: str | None = None) -> bool:
    with users_db_session(db_path) as conn:
        if token_id.startswith("zat_"):
            token_hash = hashlib.sha256(token_id.encode("utf-8")).hexdigest()
            if user_id:
                res = conn.execute("DELETE FROM api_tokens WHERE token_hash = ? AND user_id = ?", (token_hash, user_id))
            else:
                res = conn.execute("DELETE FROM api_tokens WHERE token_hash = ?", (token_hash,))
        else:
            if user_id:
                res = conn.execute("DELETE FROM api_tokens WHERE token_id = ? AND user_id = ?", (token_id, user_id))
            else:
                res = conn.execute("DELETE FROM api_tokens WHERE token_id = ?", (token_id,))
        with _TOKEN_CACHE_LOCK:
            _TOKEN_CACHE.clear()
        return res.rowcount > 0


revoke_scoped_api_token = revoke_api_token


def token_names(token_ids: list[str], db_path: str | None = None) -> dict[str, str]:
    """token id -> the name its owner gave it (the Activity screen says which token made a change)."""
    ids = [str(t) for t in token_ids if t][:500]
    if not ids:
        return {}
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            f"SELECT token_id, name FROM api_tokens WHERE token_id IN ({','.join('?' * len(ids))})", ids
        ).fetchall()
    return {r["token_id"]: r["name"] for r in rows}


# ==============================================================================
# 5. Security Audit Logging
# ==============================================================================


_AUDIT_PRUNED = {"at": 0.0}


def _prune_security_log(conn: sqlite3.Connection, now: float) -> None:
    """Drops events older than the household's keep time (Activity's Settings, else
    KIBOTO_AUDIT_RETENTION_DAYS), at most once an hour (SEC-32)."""
    from backend import activity_options

    days = activity_options.signins_days()
    if days <= 0 or now - _AUDIT_PRUNED["at"] < 3600:
        return
    conn.execute("DELETE FROM security_audit_log WHERE timestamp < ?", (now - days * 86400,))
    _AUDIT_PRUNED["at"] = now


def pseudonymise_security_log(user_id: str, db_path: str | None = None) -> int:
    """Replaces a person's name, id, address and browser in the security log with a pseudonym
    (SEC-32): the events stay, so the log still adds up, but no longer say who."""
    if not user_id:
        return 0
    alias = "erased-" + hashlib.sha256(str(user_id).encode()).hexdigest()[:10]
    with users_db_session(db_path) as conn:
        cur = conn.execute(
            "UPDATE security_audit_log SET actor_id = ?, actor_username = ?, actor_ip = '', actor_user_agent = '' "
            "WHERE actor_id = ?",
            (alias, alias, user_id),
        )
        return max(0, cur.rowcount or 0)


def log_security_event(
    event_type: str,
    status: str,
    actor_id: str | None = None,
    actor_username: str | None = None,
    actor_ip: str | None = None,
    actor_user_agent: str | None = None,
    details: dict[str, Any] | None = None,
    db_path: str | None = None,
) -> None:
    now = time.time()
    try:
        with users_db_session(db_path) as conn:
            conn.execute(
                """
                INSERT INTO security_audit_log (
                    event_type, actor_id, actor_username, actor_ip, actor_user_agent, status, details_json, timestamp,
                    correlation_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    event_type,
                    actor_id,
                    actor_username,
                    actor_ip or "",
                    actor_user_agent or "",
                    status,
                    json.dumps(details or {}),
                    now,
                    correlation_id_ctx.get(),  # the request's id: the Activity screen shows it once, not twice
                ),
            )
            _prune_security_log(conn, now)
        for hook in list(_SECURITY_EVENT_HOOKS):
            try:
                hook(event_type, status, actor_username, actor_ip, details, actor_id=actor_id)
            except Exception:
                ignored("backend.users_db.log_security_event")
    except Exception as e:
        logger.error(f"Failed to record security audit event: {e}")


def query_security_audit_logs(limit: int = 100, offset: int = 0, db_path: str | None = None) -> list[dict[str, Any]]:
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            """
            SELECT * FROM security_audit_log
            ORDER BY timestamp DESC
            LIMIT ? OFFSET ?
        """,
            (limit, offset),
        ).fetchall()
        res = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d.pop("details_json", "{}"))
            res.append(d)
        return res


# ==============================================================================
# 6. Multi-Factor Authentication (MFA / 2FA) Operations
# ==============================================================================


def get_user_mfa(user_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute(
            "SELECT id, username, mfa_enabled, mfa_secret, mfa_recovery_codes_json FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            return None
        rec_codes = json.loads(row["mfa_recovery_codes_json"] or "[]")
        from backend.secret_box import SecretBoxError, unseal

        try:
            mfa_secret = unseal(row["mfa_secret"] or "")
        except SecretBoxError as e:
            logger.error("[Users] Two-factor secret for '%s' is unreadable: %s", row["username"], e)
            mfa_secret = ""
        return {
            "user_id": row["id"],
            "username": row["username"],
            "mfa_enabled": bool(row["mfa_enabled"]),
            "mfa_secret": mfa_secret,
            "recovery_codes_count": len(rec_codes),
        }


def _seal_secret(secret: str) -> str:
    from backend.secret_box import seal

    return seal(secret)


def enable_user_mfa(
    user_id: str,
    secret: str,
    recovery_code_hashes: list[str],
    db_path: str | None = None,
) -> bool:
    with users_db_session(db_path) as conn:
        res = conn.execute(
            """
            UPDATE users
            SET mfa_enabled = 1, mfa_secret = ?, mfa_recovery_codes_json = ?, updated_at = ?
            WHERE id = ?
        """,
            (_seal_secret(secret.strip()), json.dumps(recovery_code_hashes), time.time(), user_id),
        )
        changed = res.rowcount > 0
    if changed:  # a two-factor account's password no longer opens SFTP or WebDAV
        _sign_in_changed(str((get_user_by_id(user_id, db_path=db_path) or {}).get("username") or ""))
    return changed


def disable_user_mfa(user_id: str, db_path: str | None = None) -> bool:
    with users_db_session(db_path) as conn:
        res = conn.execute(
            """
            UPDATE users
            SET mfa_enabled = 0, mfa_secret = '', mfa_recovery_codes_json = '[]', updated_at = ?
            WHERE id = ?
        """,
            (time.time(), user_id),
        )
        return res.rowcount > 0


def consume_user_recovery_code(
    user_id: str,
    candidate_code: str,
    db_path: str | None = None,
) -> bool:
    from backend.totp import verify_and_consume_recovery_code

    with users_db_session(db_path) as conn:
        row = conn.execute(
            "SELECT mfa_recovery_codes_json FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            return False
        stored_hashes = json.loads(row["mfa_recovery_codes_json"] or "[]")
        ok, updated = verify_and_consume_recovery_code(stored_hashes, candidate_code)
        if ok:
            conn.execute(
                "UPDATE users SET mfa_recovery_codes_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(updated), time.time(), user_id),
            )
    if ok:  # used up for the root service too (OS9-DOOR-25), once the database has it
        from backend import second_step_used

        second_step_used.note_used(user_id, candidate_code)
    return bool(ok)


# ---------------------------------------------------------------------------
# Roles and invite links (Batch 6)
# ---------------------------------------------------------------------------
def get_role(role_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute("SELECT id, name, description, scopes_json FROM roles WHERE id = ?", (role_id,)).fetchone()
    return dict(row) if row else None


def list_roles(db_path: str | None = None) -> list[dict[str, Any]]:
    """Every role: Kiboto's own (seeded on every start, so a fresh install has them) first, then the
    household's custom ones."""
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            "SELECT id, name, description, scopes_json, is_system FROM roles ORDER BY is_system DESC, name"
        ).fetchall()
    out = []
    for rid, name, description, scopes_json, is_system in rows:
        try:
            scopes = json.loads(scopes_json or "[]")
        except ValueError:
            scopes = []
        out.append(
            {
                "id": str(rid),
                "name": str(name or rid),
                "description": str(description or ""),
                "scopes": [s for s in scopes if isinstance(s, str)] if isinstance(scopes, list) else [],
                "is_system": bool(is_system),
            }
        )
    return out


def _invite_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_invite(
    role_id: str,
    days: int,
    max_uses: int,
    note: str,
    created_by: str,
    quota_bytes: int = 0,
    db_path: str | None = None,
    shares: dict[str, str] | None = None,
    signin_hours: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """shares: {share name: "read" or "write"}; signin_hours as backend/signin_hours.py keeps them
    (SET-19: the invite gives them with the role)."""
    import secrets as _secrets

    token = _secrets.token_urlsafe(24)
    now = time.time()
    inv = {
        "id": str(uuid.uuid4())[:8],
        "role_id": role_id,
        "quota_bytes": int(quota_bytes or 0),
        "note": note[:120],
        "max_uses": max(1, int(max_uses)),
        "uses": 0,
        "created_by": created_by,
        "created_at": now,
        "expires_at": now + max(1, int(days)) * 86400,
        "shares": dict(shares or {}),
        "signin_hours": signin_hours or None,
    }
    with users_db_session(db_path) as conn:
        conn.execute(
            "INSERT INTO invites (id, token_hash, role_id, quota_bytes, note, max_uses, uses, created_by, created_at, expires_at,"
            " shares_json, signin_hours_json) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)",
            (
                inv["id"],
                _invite_hash(token),
                role_id,
                inv["quota_bytes"],
                inv["note"],
                inv["max_uses"],
                created_by,
                now,
                inv["expires_at"],
                json.dumps(inv["shares"]),
                json.dumps(signin_hours) if signin_hours else "",
            ),
        )
    return token, inv


def invite_extras(row: dict[str, Any]) -> dict[str, Any]:
    """An invite row's folders and hours, read back (anything unreadable counts as none)."""
    try:
        shares = json.loads(row.get("shares_json") or "{}")
    except (TypeError, ValueError):
        shares = {}
    try:
        hours = json.loads(row.get("signin_hours_json") or "null")
    except (TypeError, ValueError):
        hours = None
    return {
        "shares": shares if isinstance(shares, dict) else {},
        "signin_hours": hours if isinstance(hours, dict) else None,
    }


def list_invites(db_path: str | None = None) -> list[dict[str, Any]]:
    with users_db_session(db_path, readonly=True) as conn:
        rows = conn.execute(
            "SELECT id, role_id, quota_bytes, note, max_uses, uses, created_by, created_at, expires_at, shares_json,"
            " signin_hours_json FROM invites ORDER BY created_at DESC"
        ).fetchall()
    now = time.time()
    out = []
    for r in rows:
        row = dict(r)
        extras = invite_extras(row)
        row.pop("shares_json", None)
        row.pop("signin_hours_json", None)
        out.append(row | extras | {"active": r["uses"] < r["max_uses"] and r["expires_at"] > now})
    return out


def lookup_invite(token: str, db_path: str | None = None) -> dict[str, Any] | None:
    """The invite for a token while it can still be used, else None."""
    if not token or len(token) > 100:
        return None
    with users_db_session(db_path, readonly=True) as conn:
        row = conn.execute("SELECT * FROM invites WHERE token_hash = ?", (_invite_hash(token),)).fetchone()
    if not row or row["uses"] >= row["max_uses"] or row["expires_at"] <= time.time():
        return None
    return dict(row)


def accept_invite(
    token: str, username: str, display_name: str, password: str, db_path: str | None = None
) -> dict[str, Any]:
    """Creates the account an invite allows and counts the use. LookupError when the invite is
    gone; ValueError for a taken or invalid username."""
    inv = lookup_invite(token, db_path)
    if not inv:
        raise LookupError("invite")
    checked_username(username)  # before the use is counted: a single-use invite stays usable
    if get_user_by_username(username, db_path=db_path):
        raise ValueError("That username is taken.")
    with users_db_session(db_path) as conn:
        cur = conn.execute(
            "UPDATE invites SET uses = uses + 1 WHERE id = ? AND uses < max_uses AND expires_at > ?",
            (inv["id"], time.time()),
        )
        if cur.rowcount != 1:
            raise LookupError("invite")
    made = False
    try:
        user = create_user(
            username=username,
            display_name=display_name,
            password=password,
            role_id=inv["role_id"],
            storage_quota_bytes=int(inv.get("quota_bytes") or 0),
            db_path=db_path,
        )
        made = True
    finally:
        if not made:  # no account came of it (the name was taken a moment before, say): the use is given back
            with users_db_session(db_path) as conn:
                conn.execute("UPDATE invites SET uses = uses - 1 WHERE id = ? AND uses > 0", (inv["id"],))
    log_security_event(
        "user.created_by_invite",
        "success",
        actor_username=username,
        details={"invite": inv["id"], "role": inv["role_id"]},
        db_path=db_path,
    )
    return user


def delete_invite(invite_id: str, db_path: str | None = None) -> bool:
    with users_db_session(db_path) as conn:
        return conn.execute("DELETE FROM invites WHERE id = ?", (invite_id,)).rowcount == 1


def retire_weak_hashes(db_path: str | None = None) -> int:
    """Accounts still on an unsalted SHA-256 hash get it wrapped in Argon2id and are asked to
    choose a new password at their next sign-in (ARC-9). Directory accounts are left alone.
    Returns how many accounts changed."""
    from backend.passwords import is_unsalted_sha256, wrap_unsalted_sha256

    changed = 0
    with users_db_session(db_path) as conn:
        rows = conn.execute("SELECT id, username, password_hash, idp_type FROM users").fetchall()
        for row in rows:
            if (row["idp_type"] or "local") != "local" or not is_unsalted_sha256(row["password_hash"] or ""):
                continue
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 1, updated_at = ? WHERE id = ?",
                (wrap_unsalted_sha256(row["password_hash"]), time.time(), row["id"]),
            )
            changed += 1
    if changed:
        logger.warning(
            "[Auth] %s account(s) still had an unsalted SHA-256 password hash; it is now wrapped in Argon2id and they will be asked to choose a new password at their next sign-in.",
            changed,
        )
    return changed
