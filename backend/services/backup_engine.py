"""
Kiboto - Backup Engine Service
Handles generation and safe restoration of configuration archives,
plus backup 3-2-1 automated pipelines (snapshots + Rclone offsite sync)
and background scheduling.
"""

import contextlib
import errno
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import threading
import time
import uuid
import zipfile
from collections.abc import Callable, Iterator
from typing import Any, BinaryIO, Optional

from backend import legacy_names
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json, read_json_cached, resolve_within
from backend.hardware.pal_storage import PlatformCapabilityError, get_storage_platform
from backend.services import backup_reasons, headscale_state
from backend.services.rclone_engine import get_rclone_engine

# -------------------------------------------------------------------------
# Configuration backup ("app-config" export): users, settings, shares, stacks,
# remotes and VM definitions in one archive, optionally encrypted.
# -------------------------------------------------------------------------

# Top-level files never exported: histories, live state, legacy credential
# stores and the AI search index (large and rebuildable).
BACKUP_EXCLUSIONS = {
    "initial-admin-password",
    "history.db",
    "history.db-shm",
    "history.db-wal",
    "users.db-shm",
    "users.db-wal",
    "sessions.json",
    "sessions.json.bak",
    "api_tokens.json",
    "auth_lockout.json",
    "auth_lockout.json.lock",
    "reindex_progress.json",
    "metrics.db",
    "rag_index.db",
    "rag_index.db-shm",
    "rag_index.db-wal",
    "ai_conversations.db-shm",
    "ai_conversations.db-wal",
    "box_restore.json",  # where a whole-box restore stands belongs to this machine (ADR 0008)
}
SKIP_SUFFIXES = (".pyc", ".tmp", ".swp", ".png", ".bmp", ".jpg", ".py", ".lock", "-wal", "-shm")

HEAVY_BACKUP_DIRS = {
    "__pycache__",
    ".pytest_cache",
    ".git",
    "isos",
    "app_backups",
    "vm_backups",
    "trash",
    "backups",
    "catalog_cache",
    "tailscale",
    "taildrop",
    "vfs_cache",
    "cache",  # thumbnails and video previews, rebuilt by themselves (hundreds of MB)
    ".cache",  # wallpapers' resized copies, made again when shown
    "restic_cache",
    "photo_undo",  # a turned photo's original for ten minutes (photo_rotate.py): never kept in a backup
    "backup_skipped",  # what this machine's last runs left out (A11-REL-2): about this machine's uploads
    "transfer_skipped",  # what this machine's copies left out (A11-REL-2), beside its transfers
    "lxc",  # Companion's light machines: their whole disks (lxc_host), never a settings copy
    "lxc-images",  # the LXC image server's key and list, fetched again when wanted
}
# Each person's own wallpapers (wallpapers/.people/<account>/, wallpaper_choice.py) are kept on
# purpose, whatever their kind: a restore brings back a person's choice, so it brings back the
# picture too. Each person keeps at most wallpaper_choice.MAX_OWN_BYTES (checked at upload); one
# backup takes at most OWN_WALLPAPERS_MAX_BYTES / _FILES of them, so many people with full folders
# never push it past what a restore accepts (MAX_RESTORE_BYTES). They are written after everything
# else, into the room the settings leave under MAX_MEMBER_COUNT: one wallpaper too many must never
# make a backup that its restore refuses.
OWN_WALLPAPERS = os.path.join("wallpapers", ".people") + os.sep
OWN_WALLPAPER_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
OWN_WALLPAPERS_MAX_BYTES = 128 * 1024 * 1024
OWN_WALLPAPERS_MAX_FILES = 250
# downloaded again when wanted: People in photos' face model and its OpenCV (about 300 MB, face_fetch.py)
HEAVY_BACKUP_PATHS = (os.path.join("models", "faces") + os.sep,)
# VM folders hold disks; only their definitions and firmware/TPM state are exported.
VM_DIR = "vms"
VM_KEEP_SUFFIXES = (".json", ".fd", ".xml", ".conf", ".yaml", ".yml")
VM_MAX_FILE_BYTES = 16 * 1024 * 1024

MAX_RESTORE_BYTES = 256 * 1024 * 1024
MAX_MEMBER_COUNT = 1000
# A separate, bounded allowance for the app's own documents. Settings keep
# their original file limit and all contents share the same byte limit.
MAX_PAPER_COUNT = 25_000
_PAPER_TYPES = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".txt")
MANIFEST_NAME = "kiboto-backup.json"
FORMAT_VERSION = 2
ENCRYPTED_MAGIC = b"KIBOBAK2"
SETTINGS_EXT = ".kibak"

BACKUP_JOBS_FILE = os.path.join(DATA_DIR, "backup_jobs.json")
BACKUP_HISTORY_FILE = os.path.join(DATA_DIR, "backup_history.json")


# Apple's iCloud sign-in sessions (data/icloud/<person>/session, icloud_photos.py) stay on this machine:
# a backup that carried one would let whoever holds it download that person's photos (FM-13).
ICLOUD_DIR, ICLOUD_SESSION = "icloud", "session"

# Kiboto's own Headscale server (ADR 0029 H5): only its state and its sealed copy go into a backup and
# come back from one, never its live database, keys or certificate (headscale_copy makes the copy)
HEADSCALE_DIR = os.path.basename(headscale_state.HOME)


def _paper(rel: str) -> bool:
    parts = rel.split(os.sep)
    if len(parts) < 2 or parts[0] not in ("papers_inbox", "papers_filed"):
        return False
    return (
        not any(not part or part.startswith(".") for part in parts[1:])
        and (parts[0] == "papers_filed" or len(parts) == 2)
        and parts[-1].lower().endswith(_PAPER_TYPES)
    )


def _extract_document(z: zipfile.ZipFile, member: zipfile.ZipInfo, root: str) -> None:
    """As with an upload, keep the document private and stay under the data folder."""
    from backend import held_files
    from backend.fsutil import single_name

    folder, name = os.path.split(member.filename)
    fd = held_files.open_folder(root, folder, hand=lambda *_: None, mode_in=lambda _: 0o700)
    try:
        held_files.write(fd, single_name(name), z.read(member), 0o600, lambda _: None)
    finally:
        os.close(fd)


def _too_many(members: list[zipfile.ZipInfo]) -> bool:
    if len(members) <= min(MAX_MEMBER_COUNT, MAX_PAPER_COUNT):
        return False
    if len(members) > MAX_MEMBER_COUNT + MAX_PAPER_COUNT:
        return True
    documents = sum(_paper(m.filename) for m in members)
    return documents > MAX_PAPER_COUNT or len(members) - documents > MAX_MEMBER_COUNT


def _wanted(rel_path: str, size: int) -> bool:
    parts = rel_path.split(os.sep)
    name = parts[-1]
    if parts[0] == HEADSCALE_DIR and len(parts) > 1:
        return len(parts) == 2 and name in headscale_state.IN_BACKUP
    # A category is chosen by a person. It can share a name with an
    # excluded system folder. Only managed documents belong here.
    if parts[0] in ("papers_inbox", "papers_filed") and len(parts) > 1:
        return _paper(rel_path)
    if any(p in HEAVY_BACKUP_DIRS for p in parts[:-1]) or rel_path.startswith(HEAVY_BACKUP_PATHS):
        return False
    if parts[0] == ICLOUD_DIR and len(parts) > 3 and parts[2] == ICLOUD_SESSION:
        return False
    if len(parts) == 1 and name in BACKUP_EXCLUSIONS:
        return False
    if _machine_only(parts):
        return False
    if rel_path.startswith(OWN_WALLPAPERS):  # wallpapers/.people/<account>/<picture> only
        return len(parts) == 4 and not name.startswith(".") and name.lower().endswith(OWN_WALLPAPER_SUFFIXES)
    if name.endswith(SKIP_SUFFIXES) or name.startswith((".tmp-", ".DS_Store")):
        return False
    if parts[0] == VM_DIR:
        return name.endswith(VM_KEEP_SUFFIXES) and size <= VM_MAX_FILE_BYTES
    return True


LOGS_DIR = "logs"  # Kiboto's own logs (logging_config): this machine's, never in a backup


def _a_log(parts: list[str]) -> bool:
    """A log of this machine's: Kiboto's logs folder, or root's logs in the data folder (the host
    door's audit log and its rotated copies). Never in a backup, never put back by a restore: another
    machine's copy replaced root's audit log, which the door then removed as not its own."""
    from backend.services.web_user import is_roots_log

    return (parts[0] == LOGS_DIR and len(parts) > 1) or (len(parts) == 1 and is_roots_log(parts[0]))


# this machine's own marks and leftovers, never in a backup and never put back: the marks a restore
# leaves for the next start (pool_copy.ADOPT_FLAG and its .started), how far phones' calendar sync
# went (calendar_store.SYNC_MARK_NAME, A11-REL-12; contacts_store's too) and search indexes moved aside
# (db_schema: rag_index.db.unreadable-*, .newer-v*, with their -wal and -shm)
MACHINE_MARKS = (
    ".adopt-restored-pools",
    ".adopt-restored-pools.started",
    "calendar_sync.mark",
    "contacts_sync.mark",
    # A replacement machine must not start another machine's apps or inherit its UPS drill.
    "ups_stopped_apps.json",
    "ups_last_practice.json",
)
SET_ASIDE_PREFIX = "rag_index.db."


FEDERATION_DIR = "federation"  # this box's key and its links to other boxes (peer_link, ADR 0028)


def _machine_only(parts: list[str]) -> bool:
    """A log (_a_log), a restore's mark, a search index moved aside, or this box's key and links to
    other boxes (a box restored on new hardware is a new box to them): this machine's alone."""
    name = parts[0]
    if name == FEDERATION_DIR and len(parts) > 1:
        return True
    return _a_log(parts) or (len(parts) == 1 and (name in MACHINE_MARKS or name.startswith(SET_ASIDE_PREFIX)))


class _OwnWallpaperBudget:
    """How much of the people's own wallpapers one backup has taken (OWN_WALLPAPERS_MAX_*)."""

    def __init__(self) -> None:
        self.bytes = self.files = self.left_out = 0

    def take(self, rel_path: str, size: int) -> bool:
        """False for an own wallpaper past the budget (it is left out); True for anything else."""
        if not rel_path.startswith(OWN_WALLPAPERS):
            return True
        if self.files >= OWN_WALLPAPERS_MAX_FILES or self.bytes + size > OWN_WALLPAPERS_MAX_BYTES:
            self.left_out += 1
            return False
        self.bytes += size
        self.files += 1
        return True


def _snapshot_db_bytes(path: str, clear_tables: tuple = ()) -> bytes:
    """Consistent copy of a SQLite database, with some tables emptied in the copy.

    An encrypted AI database (AI-20) is copied encrypted, so the backup needs the same
    KIBOTO_DATA_KEY to restore and never holds its contents in plain text."""
    from backend import db_crypto

    if db_crypto.applies_to(path) and db_crypto.is_encrypted(path):
        with tempfile.TemporaryDirectory() as td:
            out = os.path.join(td, os.path.basename(path))
            db_crypto.copy(path, out)
            with open(out, "rb") as f:
                return f.read()
    mem = sqlite3.connect(":memory:")
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10.0) as src:
            src.backup(mem)
        for table in clear_tables:
            with contextlib.suppress(sqlite3.Error):
                mem.execute(f"DELETE FROM {table}")
        mem.commit()
        return mem.serialize()
    finally:
        mem.close()


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

    return Scrypt(salt=salt, length=32, n=2**15, r=8, p=1).derive(passphrase.encode("utf-8"))


def encrypt_backup(data: bytes, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, nonce = os.urandom(16), os.urandom(12)
    return ENCRYPTED_MAGIC + salt + nonce + AESGCM(_derive_key(passphrase, salt)).encrypt(nonce, data, ENCRYPTED_MAGIC)


def decrypt_backup(blob: bytes, passphrase: str) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    from backend.errors import SaidError

    # a backup made before the rebrand starts with the marker of then, which is also its AAD
    magic = next((m for m in (ENCRYPTED_MAGIC, legacy_names.OLD_ENCRYPTED_MAGIC) if blob.startswith(m)), None)
    if magic is None:
        raise SaidError("Not an encrypted Kiboto backup", "backup_not_encrypted")
    if not passphrase:
        raise SaidError("This backup is encrypted: enter its passphrase", "backup_needs_passphrase")
    head = len(magic)
    salt, nonce, ct = blob[head : head + 16], blob[head + 16 : head + 28], blob[head + 28 :]
    try:
        return AESGCM(_derive_key(passphrase, salt)).decrypt(nonce, ct, magic)
    except InvalidTag as e:
        raise SaidError("Wrong passphrase, or the backup file is damaged", "backup_wrong_passphrase") from e


# Keys that unlock what the backup holds (2FA secrets, backup passphrases, Web Push): only in an
# encrypted backup, never next to users.db in a plain zip (SEC-35)
KEY_FILES = {"secret.key", "vapid.json"}


def generate_backup_zip_stream(passphrase: str = "") -> Any:
    """Builds the configuration backup (zip, or encrypted when a passphrase is given).

    Includes users (password hashes, roles, 2FA) without sessions or API tokens,
    settings, share/NFS/SFTP/rclone configuration, compose stacks, VM definitions
    and firmware state, and, in an encrypted backup only, the install's secret key (needed to
    read encrypted 2FA secrets) and Web Push key. Excludes histories, caches, the AI search
    index, VM disks and ISOs, and always the first-run password file.
    """
    from backend import __version__

    try:
        from backend.db_schema import SCHEMA_VERSIONS
    except Exception:
        SCHEMA_VERSIONS = {}

    try:
        from backend.services import machine_settings

        machine_settings.record()  # the machine's own settings as they are now go with the copy (A2)
    except (OSError, ValueError) as e:
        logger.warning("[Backup] The machine's own settings could not be written down: %s", e)
    sealed_rclone = _seal_rclone()
    _copy_headscale()
    spool = _settings_zip(passphrase, sealed_rclone, SCHEMA_VERSIONS, __version__, ())
    if _over_restore_limits(spool):
        # what a restore refuses is no backup: the caches that come back by themselves are left out
        # first; still too large, the backup is not made and says so (A11-REL-21)
        spool.close()
        spool = _settings_zip(passphrase, sealed_rclone, SCHEMA_VERSIONS, __version__, DROPPABLE)
        logger.warning("[Backup] The settings backup leaves out %s: with them a restore would refuse it", DROPPABLE)
        if _over_restore_limits(spool):
            spool.close()
            raise BackupTooLarge(TOO_LARGE)
    spool.seek(0)
    if not passphrase:
        return spool
    data = spool.read()
    spool.close()
    out = tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024)  # noqa: SIM115
    out.write(encrypt_backup(data, passphrase))
    out.seek(0)
    return out


# A11-REL-21: a settings backup a restore would refuse (MAX_RESTORE_BYTES, MAX_MEMBER_COUNT) is never
# made quietly. These come back by themselves: which paths were opened (tiering) and uploads in progress.
DROPPABLE = ("tiering_opens.db", "uploads.db")
TOO_LARGE = (
    "The settings backup would be larger than a restore takes (256 MB, 1,000 settings or 25,000 papers), so it was not made. "
    "A conversation history or another database in the data folder has grown too large."
)


class BackupTooLarge(ValueError):
    """The settings backup would be larger than its own restore takes: it is not made (A11-REL-21)."""


def _over_restore_limits(spool: Any) -> bool:
    """Whether the zip in `spool` is more than restore_from_zip takes: its files' size or count."""
    # The encrypted reader also bounds the encoded ZIP, including directory entries.
    spool_size = spool.seek(0, os.SEEK_END)
    spool.seek(0)
    with zipfile.ZipFile(spool, "r") as z:
        members = z.infolist()
    spool.seek(0)
    return _too_many(members) or sum(m.file_size for m in members) > MAX_RESTORE_BYTES or spool_size > MAX_RESTORE_BYTES


def _settings_zip(passphrase: str, sealed_rclone: bool, schema: dict, version: str, skip: tuple[str, ...]) -> Any:
    """The settings backup's zip in a spooled file; the files named in `skip` (at the top of the
    data folder) left out."""
    spool = tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024)  # noqa: SIM115
    files: list[str] = []
    own_wallpapers = _OwnWallpaperBudget()
    wallpapers: list[tuple[str, str]] = []  # written last, into the room left (see OWN_WALLPAPERS)
    with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, names in os.walk(DATA_DIR):
            filing = os.path.relpath(root, DATA_DIR).split(os.sep, 1)[0] == "papers_filed"
            dirs[:] = [
                d for d in dirs if (filing or d not in HEAVY_BACKUP_DIRS) and not os.path.islink(os.path.join(root, d))
            ]
            for name in names:
                file_path = os.path.join(root, name)
                try:
                    st = os.lstat(file_path)
                except OSError:
                    continue
                # Ordinary files only. Not links, and not what a running service keeps beside its
                # settings: Samba has its sockets next to its list of accounts (samba/private/msg.sock),
                # and one of them made the whole backup fail.
                if not stat.S_ISREG(st.st_mode):
                    continue
                rel_path = os.path.relpath(file_path, DATA_DIR)
                size = st.st_size
                if rel_path in skip:
                    continue
                if not _wanted(rel_path, size) or not own_wallpapers.take(rel_path, size):
                    continue
                if sealed_rclone and _plain_rclone(rel_path, file_path):
                    continue  # its sealed copy beside it goes instead (FM-25b)
                if rel_path in KEY_FILES and not passphrase:
                    continue
                if rel_path.startswith(OWN_WALLPAPERS):
                    wallpapers.append((file_path, rel_path))
                    continue
                if name.endswith(".db"):
                    try:
                        clear = ("sessions", "api_tokens") if rel_path == "users.db" else ()
                        z.writestr(rel_path, _snapshot_db_bytes(file_path, clear))
                        files.append(rel_path)
                        continue
                    except Exception as e:
                        logger.debug(f"[BACKUP] Snapshot of {rel_path} fell back to a copy: {e}")
                _add_file(z, file_path, rel_path)
                files.append(rel_path)
        settings = sum(not _paper(name) for name in files)
        room = max(0, MAX_MEMBER_COUNT - settings - 1)  # the manifest is one more member
        for file_path, rel_path in wallpapers[:room]:
            _add_file(z, file_path, rel_path)
            files.append(rel_path)
        own_wallpapers.left_out += max(0, len(wallpapers) - room)
        manifest = {
            "format": FORMAT_VERSION,
            "app_version": version,
            "created_at": time.time(),
            "schema_versions": {k: v[0] for k, v in schema.items()},
            "encrypted": bool(passphrase),
            "keys_included": bool(passphrase),
            "files": files,
        }
        z.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2))
    if own_wallpapers.left_out:
        logger.warning("[Backup] %s of the people's own wallpapers did not fit in the backup", own_wallpapers.left_out)
    return spool


class UnreadableSetting(OSError):
    """A file of the data folder the settings copy could not read: never left out quietly (a restore
    would lose that setting without a word), and named, so the next case says which one."""


def _add_file(z: "zipfile.ZipFile", file_path: str, rel_path: str) -> None:
    try:
        z.write(file_path, rel_path)
    except OSError as e:
        why = e.strerror or type(e).__name__
        try:
            st = os.lstat(file_path)
            if hasattr(os, "geteuid") and st.st_uid != os.geteuid():
                why += f"; it belongs to user {st.st_uid}, and Kiboto runs as user {os.geteuid()}"
        except OSError:
            logger.debug("[BACKUP] %r is gone", rel_path)
        raise UnreadableSetting(
            e.errno, f"The settings copy could not read {rel_path} in the data folder ({why})"
        ) from e


def _seal_rclone() -> bool:
    """rclone's settings files sealed again where they changed since (a renewed sign-in), so the
    backup carries the sealed copies instead of the plain files (FM-25b). False when that failed:
    then the plain files go, as before."""
    from backend.services import rclone_conf

    try:
        rclone_conf.settle(os.path.join(DATA_DIR, "rclone"))
        return True
    except (OSError, ValueError, RuntimeError):
        logger.warning("[Backup] rclone's settings could not be sealed; the plain files go into the backup")
        return False


def _copy_headscale() -> None:
    """Kiboto's own Headscale server stopped, copied, sealed and started again when its copy is old
    (headscale_copy): the backup carries that copy. Nothing when it never ran here."""
    from backend.services import headscale_copy

    try:
        headscale_copy.keep_fresh()
    except (OSError, ValueError, RuntimeError) as e:  # the backup goes on with the copy before, if any
        logger.warning("[Backup] The remote access server's copy was not made: %s", e)


def _plain_rclone(rel_path: str, file_path: str) -> bool:
    from backend.services import rclone_conf

    return rel_path.split(os.sep)[0] == "rclone" and rclone_conf.plain_with_sealed(file_path)


def _settle_rclone(restored: list[str], data_dir: str) -> None:
    """A restored sealed copy of rclone's settings becomes the plain file rclone reads."""
    if not any(r.endswith(".conf.sealed") for r in restored):
        return
    from backend.services import rclone_conf

    try:
        rclone_conf.settle(os.path.join(data_dir, "rclone"))
    except (OSError, ValueError, RuntimeError):
        logger.warning("[BACKUP] rclone's restored settings are opened at the next start", exc_info=True)


def _headscale_restored(restored: list[str], data_dir: str) -> None:
    """A restored copy of the own Headscale server is put in place by the scheduler's next look."""
    if os.path.join(HEADSCALE_DIR, headscale_state.COPY_NAME) not in restored:
        return
    from backend.services import headscale_copy

    try:
        headscale_copy.mark_restored(data_dir)
    except OSError:
        logger.warning("[BACKUP] The remote access server's restored copy is not put in place", exc_info=True)


def _check_archive_schema(z: "zipfile.ZipFile", names: set) -> None:
    """Refuses a backup whose databases come from a newer Kiboto than this one."""
    try:
        from backend.db_schema import SCHEMA_VERSIONS
    except Exception:
        return
    for name, (known, _rebuildable) in SCHEMA_VERSIONS.items():
        if name not in names:
            continue
        with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
            tmp.write(z.read(name))
            tmp.flush()
            from backend import db_crypto

            try:
                if db_crypto.applies_to(name) and db_crypto.is_encrypted(tmp.name):
                    if not db_crypto.enabled():
                        raise ValueError(
                            f"The backup's {name} is encrypted; set the KIBOTO_DATA_KEY it was made with first"
                        )
                    conn = db_crypto.connect_encrypted(tmp.name)
                else:
                    conn = sqlite3.connect(f"file:{tmp.name}?mode=ro", uri=True)
                found = int(conn.execute("PRAGMA user_version").fetchone()[0])
                conn.close()
            except db_crypto.errors() + (db_crypto.DataKeyError,):
                raise ValueError(
                    f"{name} in the backup is not a valid database, or was encrypted with another key"
                ) from None
        if found > known:
            raise ValueError(f"The backup's {name} comes from a newer Kiboto (schema v{found}); update first")


STAGED_RESTORE_DIR = ".restore-staged"
STAGED_MANIFEST = "staged.json"


def _clear_sessions_and_tokens(users_db: str) -> None:
    """Sessions and API tokens from the backup's users DB (older exports kept them) must not come back."""
    from backend.users_db import _SESSION_CACHE, _SESSION_CACHE_LOCK, _TOKEN_CACHE, _TOKEN_CACHE_LOCK

    with sqlite3.connect(users_db, timeout=15.0) as conn:
        for table in ("sessions", "api_tokens"):
            try:
                conn.execute(f"DELETE FROM {table}")
            except sqlite3.Error:
                logger.debug(f"[BACKUP] no {table} table to clear", exc_info=True)
    with _SESSION_CACHE_LOCK:
        _SESSION_CACHE.clear()
    with _TOKEN_CACHE_LOCK:
        _TOKEN_CACHE.clear()


def staged_restore_info(data_dir: str) -> dict[str, Any]:
    """Whether a settings backup is checked and waiting for the next start, since when, and how
    many files it replaces (SET-06). It waited with no sign of it, possibly for weeks. `error`: why
    the last start could not apply it."""
    staged = os.path.join(data_dir, STAGED_RESTORE_DIR)
    manifest = os.path.join(staged, STAGED_MANIFEST)
    files = read_json(manifest, None)
    if not os.path.isdir(staged) or not isinstance(files, list):
        return {"staged": False}
    try:
        at = os.path.getmtime(manifest)
    except OSError:
        at = 0.0
    failed = read_json(os.path.join(staged, STAGED_FAILED), None)
    out = {"staged": True, "at": at, "files": len(files)}
    if isinstance(failed, dict) and failed.get("error"):
        out["error"] = str(failed["error"])
    return out


def discard_staged_restore(data_dir: str) -> bool:
    """Drops a waiting settings backup: nothing of it is applied. True when there was one."""
    staged = os.path.join(data_dir, STAGED_RESTORE_DIR)
    if not os.path.isdir(staged):
        return False
    shutil.rmtree(staged, ignore_errors=True)
    logger.warning("[BACKUP] A staged settings restore was discarded")
    return not os.path.isdir(staged)


def _restored_key_in_use(data_dir: str) -> None:
    """The restored secret.key read in place of the one read at start (config.reload_secret_key), when
    it went into this process's own data folder (not another install's, such as a takeover's copy)."""
    from backend import config

    if os.path.realpath(data_dir) != os.path.realpath(os.path.dirname(config.SECRET_KEY_FILE)):
        return
    try:
        if config.reload_secret_key():
            logger.warning("[BACKUP] The restored secret key is in use now; a sign-in halfway through starts again")
    except RuntimeError as e:  # the next start says the same and stops: nothing is sealed with a key read wrong
        logger.error("[BACKUP] The restored secret key could not be read: %s", e)


STAGED_FAILED = ".kiboto-failed.json"  # in the staged folder: why the last start could not apply it
_KEPT = ".kiboto-before"  # in the staged folder: the files a restore replaces, until it is all in place
_ROOTS_OWN = (("samba", "private"),)  # Kiboto OS: Samba's private folder is root's (web_user.SAMBA_PRIVATE)


class RestoreBusy(RuntimeError):
    """Another settings restore is being checked, or one waits for the next start: two at once
    wrote into the same staged folder. Answered 409 restore_busy."""


BUSY = "Another settings restore is under way or waits for the next start. Apply or discard it first."
_RESTORING = threading.Lock()  # one settings restore at a time in this process


def claim_restore(data_dir: str = "") -> Callable[[], None]:
    """Taken before a settings restore asks for anything (the root service's permit included) and
    held while it is checked and staged; returns what gives it back. RestoreBusy when another one
    is under way, or one already waits in the staged folder (Discard or Restart now first)."""
    if not _RESTORING.acquire(blocking=False):
        raise RestoreBusy(BUSY)
    if os.path.isdir(os.path.join(data_dir or DATA_DIR, STAGED_RESTORE_DIR)):
        _RESTORING.release()
        raise RestoreBusy(BUSY)
    return _RESTORING.release


@contextlib.contextmanager
def one_restore(data_dir: str = "") -> Iterator[None]:
    """claim_restore for a with block."""
    release = claim_restore(data_dir)
    try:
        yield
    finally:
        release()


class RestoreNotApplied(RuntimeError):
    """A staged settings restore that was not applied: nothing of it is in place, it still waits, and
    the next start tries again. The message names the file that stopped it."""


def _restore_plan(staged: str, data_dir: str, files: list[Any]) -> tuple[list[tuple[str, str, str]], list[str]]:
    """(rel, staged file, place) for each staged file, and what is left out: root's own folders on
    Kiboto OS (Samba's accounts come back at each person's sign-in there), this machine's logs (a
    backup made before they were left out holds them), a name that leaves the data folder or the
    staged folder's own bookkeeping."""
    from backend import runtime

    plan, left = [], []
    for rel in files:
        rel = str(rel)
        parts = os.path.normpath(rel).split(os.sep)
        src, dst = os.path.join(staged, rel), os.path.join(data_dir, rel)
        if (
            os.path.isabs(rel)
            or ".." in parts
            or parts[0] in (_KEPT, STAGED_FAILED, STAGED_MANIFEST)
            or _machine_only(parts)
            or runtime.managed_host()
            and any(tuple(parts[: len(r)]) == r for r in _ROOTS_OWN)
        ):
            left.append(rel)
        elif os.path.isfile(src):
            plan.append((rel, src, dst))
    return plan, left


def _blocked(dst: str) -> str:
    """Why `dst` can't be put in place by this process ('' when it can): its folder (or the nearest
    one that exists) must be writable, and a folder must not stand where the file goes."""
    if os.path.isdir(dst) and not os.path.islink(dst):
        return "a folder is in its place"
    folder = os.path.dirname(dst)
    while folder and not os.path.isdir(folder):
        folder = os.path.dirname(folder)
    if not os.access(folder or ".", os.W_OK | os.X_OK):
        try:
            owner = f" (it belongs to user {os.stat(folder).st_uid})"
        except OSError:
            owner = ""
        return f"Kiboto may not write in {folder}{owner}"
    return ""


def _sides(path: str) -> list[str]:
    return [path + suffix for suffix in ("-wal", "-shm") if path.endswith(".db") and os.path.lexists(path + suffix)]


def _move_restore_file(source: str, dest: str, root: str) -> None:
    """Use held folders for papers on both the forward move and any rollback."""
    from backend import held_files
    from backend.fsutil import make_dirs, single_name

    src_rel, dst_rel = (os.path.relpath(path, root) for path in (source, dest))
    if not (_paper(src_rel) or _paper(dst_rel)):
        make_dirs(os.path.dirname(dest))
        os.replace(source, dest)
        return
    folder, leaf = os.path.split(src_rel)
    out, name = os.path.split(dst_rel)
    src_fd = held_files.open_folder(root, folder)
    try:
        info = os.stat(single_name(leaf), dir_fd=src_fd, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError(errno.EINVAL, "Invalid paper file")
        dest_fd = held_files.open_folder(root, out, hand=lambda *_: None, mode_in=lambda _: 0o700)
        try:
            os.replace(single_name(leaf), single_name(name), src_dir_fd=src_fd, dst_dir_fd=dest_fd)
        finally:
            os.close(dest_fd)
    finally:
        os.close(src_fd)


def _move_all(plan: list[tuple[str, str, str]], staged: str) -> list[str]:
    """Each staged file into its place, what it replaces kept aside first (a database with its -wal
    and -shm); on any failure every file goes back where it was, and RestoreNotApplied names it."""
    root = os.path.dirname(staged)
    done: list[tuple[str, str, list[tuple[str, str]]]] = []  # (src, dst, [(kept, original)])
    kept_root = os.path.join(staged, _KEPT)
    for rel, src, dst in plan:
        kept: list[tuple[str, str]] = []
        try:
            if _private_setting(rel):
                # A backup queued by an earlier version can still have wider permissions.
                fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                        raise OSError(errno.EINVAL, "Invalid staged key file")
                    os.fchmod(fd, 0o600)
                finally:
                    os.close(fd)
            for original in ([dst] if os.path.lexists(dst) else []) + _sides(dst):
                aside = os.path.join(kept_root, os.path.relpath(original, os.path.dirname(dst)) + "." + str(len(done)))
                _move_restore_file(original, aside, root)
                kept.append((aside, original))
            _move_restore_file(src, dst, root)
            done.append((src, dst, kept))
        except OSError as e:
            done.append(("", "", kept))  # what was set aside for this file goes back too
            _put_back(done, root)
            raise RestoreNotApplied(f"{rel} could not be put in place ({e.strerror or e})") from e
    return [rel for rel, _src, _dst in plan]


def _put_back(done: list[tuple[str, str, list[tuple[str, str]]]], root: str) -> None:
    for src, dst, kept in reversed(done):
        try:
            if src:
                _move_restore_file(dst, src, root)  # back into the staged folder: the next start tries again
            for aside, original in kept:
                _move_restore_file(aside, original, root)
        except OSError:
            logger.error("[BACKUP] %r could not be put back after a failed restore", dst, exc_info=True)


def _restore_failed(staged: str, why: str) -> None:
    """Said everywhere: the journal, the event log, and the Backup card (staged_restore_info)."""
    logger.error("[BACKUP] The staged settings restore was NOT applied: %s. It is tried again at the next start.", why)
    try:
        atomic_write_json(os.path.join(staged, STAGED_FAILED), {"at": time.time(), "error": why[:500]})
    except OSError:
        logger.debug("[BACKUP] the failure note was not written", exc_info=True)
    try:
        from backend.state import add_event, event_text

        add_event(
            "error",
            "Settings restore not applied",
            f"The settings backup could not be applied: {why}. Nothing of it is in place; it is tried again at the next start.",
            event_text("backup_settings_not_applied", why=why[:300]),
        )
    except (ImportError, OSError, RuntimeError, ValueError):  # the journal line above still says it
        logger.debug("[BACKUP] could not record the failed restore", exc_info=True)


def _door_prepares(data_dir: str) -> None:
    """Kiboto OS: the host door gives the web user back the folders of the data folder a restore
    writes into that root made (Samba's folder at a fresh install's first start), before it is applied."""
    from backend import config, door

    if os.path.realpath(data_dir) != os.path.realpath(config.DATA_DIR) or not door.available():
        return
    try:
        given = (door.call("restore.prepare") or {}).get("given") or []
    except (OSError, door.DoorError) as e:  # a door of the version before: the checks below say what stops
        logger.warning("[BACKUP] The host door did not prepare the data folder for the restore: %s", e)
        return
    if given:
        logger.warning("[BACKUP] The host door gave back: %s", ", ".join(map(str, given[:10])))


def apply_staged_restore(data_dir: str) -> list[str]:
    """Moves a staged settings restore into place. Run at start, before any database is opened (REL-3).
    All of it or nothing: every place is checked first, and a file that can't be moved puts back the
    ones moved before it. A restore not applied raises RestoreNotApplied, said in the journal, the
    event log and the Backup card, and waits for the next start."""
    staged = os.path.join(data_dir, STAGED_RESTORE_DIR)
    manifest = os.path.join(staged, STAGED_MANIFEST)
    files = read_json(manifest, None)
    if not os.path.isdir(staged):
        return []
    if not isinstance(files, list):
        shutil.rmtree(staged, ignore_errors=True)  # an interrupted staging: nothing to apply
        return []
    _door_prepares(data_dir)
    plan, left = _restore_plan(staged, data_dir, files)
    if left:
        logger.warning("[BACKUP] Left out of the restore (root's own or not Kiboto's): %s", ", ".join(left[:10]))
    stops = [f"{rel}: {why}" for rel, _src, dst in plan if (why := _blocked(dst))]
    if stops:
        _restore_failed(staged, "; ".join(stops[:3]))
        raise RestoreNotApplied(stops[0])
    try:
        moved = _move_all(plan, staged)
    except RestoreNotApplied as e:
        _restore_failed(staged, str(e))
        raise
    if "users.db" in moved:
        try:
            _clear_sessions_and_tokens(os.path.join(data_dir, "users.db"))
        except Exception as e:
            logger.warning(f"[BACKUP] Could not reset sessions after restore: {e}")
    shutil.rmtree(staged, ignore_errors=True)
    if "secret.key" in moved:
        _restored_key_in_use(data_dir)
    _settle_rclone(moved, data_dir)
    _headscale_restored(moved, data_dir)
    logger.warning("[BACKUP] Applied a staged settings restore: %s file(s)", len(moved))
    if moved:
        from backend.services import moved_in

        try:
            moved_in.mark(data_dir)  # Kiboto OS: shares from another install are fitted to its pools
        except OSError as e:
            logger.warning("[BACKUP] The shares will not be fitted to this machine's pools: %s", e)
    try:
        from backend.state import add_event, event_text

        add_event(
            "success",
            "Settings restored",
            f"The settings backup was applied ({len(moved)} files).",
            event_text("backup_settings_restored", n=len(moved)),
        )
    except Exception:
        logger.debug("[BACKUP] could not record the restore event", exc_info=True)
    return moved


def _private_setting(name: str) -> bool:
    from backend.services.data_permissions import SECRET_FILES

    return name in KEY_FILES or name in SECRET_FILES


def _extract_setting(z: zipfile.ZipFile, member: zipfile.ZipInfo, folder: str) -> None:
    """Create sensitive settings privately, even before startup hardening runs."""
    if not _private_setting(member.filename):
        z.extract(member, folder)
        return
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as dest, z.open(member) as src:
            shutil.copyfileobj(src, dest)
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(tmp, os.path.join(folder, os.path.basename(member.filename)))
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def restore_backup_archive(
    archive_file: BinaryIO, passphrase: str = "", snapshot: bool = True, staged: bool = False, replace: bool = False
) -> dict[str, Any]:
    """Validates and restores a configuration backup into DATA_DIR.

    Rejects zip-slip paths, symlinks, oversized archives and databases from a
    newer version; restores only what an export can contain; saves the current
    data to data/backups/pre-update/ first; and ends every session afterwards.

    `staged` extracts into data/.restore-staged; the next start swaps it in before any database
    is opened, so a restore never writes over files the running app has open (REL-3). The folder is
    made anew: RestoreBusy when one is there already, unless `replace` (a takeover's own copy).
    """
    target_dir = os.path.abspath(DATA_DIR)
    os.makedirs(target_dir, exist_ok=True)

    head = archive_file.read(len(ENCRYPTED_MAGIC))
    archive_file.seek(0)
    if head in (ENCRYPTED_MAGIC, legacy_names.OLD_ENCRYPTED_MAGIC):
        blob = archive_file.read(MAX_RESTORE_BYTES + 1024)
        archive_file = io.BytesIO(decrypt_backup(blob, passphrase))

    with zipfile.ZipFile(archive_file, "r") as z:
        members = z.infolist()
        if _too_many(members):
            raise ValueError(
                f"Backup archive exceeds maximum allowable file count ({MAX_MEMBER_COUNT} settings or {MAX_PAPER_COUNT} papers)"
            )

        total_size = 0
        selected = []
        for member in members:
            if (member.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f"Symlinks are forbidden in backup archive: {member.filename}")
            total_size += member.file_size
            if total_size > MAX_RESTORE_BYTES:
                raise ValueError("Backup archive exceeds maximum allowable uncompressed size (256MB)")
            extracted_path = os.path.abspath(os.path.join(target_dir, member.filename))
            if not extracted_path.startswith(target_dir + os.sep) and extracted_path != target_dir:
                raise ValueError(f"Illegal path in archive: {member.filename}")
            rel = os.path.relpath(extracted_path, target_dir)
            if member.is_dir() or member.filename in (MANIFEST_NAME, legacy_names.OLD_MANIFEST_NAME):
                continue
            if member.filename != rel:
                raise ValueError("Archive entries must use their canonical relative name")
            if _wanted(rel, member.file_size):
                selected.append(member)

        _check_archive_schema(z, {m.filename for m in selected})

        if staged and not replace and os.path.isdir(os.path.join(target_dir, STAGED_RESTORE_DIR)):
            raise RestoreBusy(BUSY)  # before the snapshot below
        snapshot_path = None
        if snapshot:
            try:
                from backend.services.data_snapshot import take_snapshot

                snapshot_path = take_snapshot(target_dir, label="pre-restore", extra={"kind": "restore"})
            except Exception as e:
                raise ValueError(f"Could not save the current data before restoring: {e}") from e

        if staged:
            stage_dir = os.path.join(target_dir, STAGED_RESTORE_DIR)
            if replace:
                shutil.rmtree(stage_dir, ignore_errors=True)
            try:
                os.mkdir(stage_dir, 0o700)  # one staging at a time, also between processes
            except FileExistsError:
                raise RestoreBusy(BUSY) from None
            done = False
            try:
                for member in selected:
                    if _paper(member.filename):
                        _extract_document(z, member, stage_dir)
                    else:
                        _extract_setting(z, member, stage_dir)
                atomic_write_json(os.path.join(stage_dir, STAGED_MANIFEST), [m.filename for m in selected])
                done = True
            finally:
                if not done:
                    shutil.rmtree(stage_dir, ignore_errors=True)  # nothing half staged is left to apply
            logger.info("[BACKUP] Staged %s file(s); they are applied at the next start.", len(selected))
            return {"restored": len(selected), "snapshot": snapshot_path, "staged": True}

        for member in selected:
            dst = os.path.join(target_dir, member.filename)
            for suffix in ("-wal", "-shm"):
                if member.filename.endswith(".db") and os.path.exists(dst + suffix):
                    os.remove(dst + suffix)
            if _paper(member.filename):
                _extract_document(z, member, target_dir)
            else:
                _extract_setting(z, member, target_dir)

    if any(m.filename == "users.db" for m in selected):
        try:
            _clear_sessions_and_tokens(os.path.join(target_dir, "users.db"))
        except Exception as e:
            logger.warning(f"[BACKUP] Could not reset sessions after restore: {e}")

    _settle_rclone([m.filename for m in selected], target_dir)
    logger.info("[BACKUP] Restored %s file(s) from a configuration backup.", len(selected))
    return {"restored": len(selected), "snapshot": snapshot_path}


# =========================================================================
# backup Orchestrator: Jobs, Snapshots & 3-2-1 Cloud Sync
# =========================================================================


def get_backup_jobs() -> list[dict[str, Any]]:
    """Retrieves all scheduled backup jobs."""
    raw = read_json(BACKUP_JOBS_FILE, default=[])
    if isinstance(raw, list):
        return raw
    return []


def checked_subvolume(value: Any) -> str:
    """A backup source: empty (the whole pool) or a relative folder path inside the pool."""
    raw = str(value or "").strip()
    parts = [x for x in raw.split("/") if x]
    if raw.startswith("/") or "\\" in raw or any(x in (".", "..") for x in parts):
        from backend.errors import SaidError

        raise SaidError("The backup source must be a folder inside the pool.", "backup_source_outside")
    return "/".join(parts)


CONFIG_EXPORT_PREFIX = "kiboto_backup_"
MIN_PASSPHRASE = 8


def _settings_job_checks(job_data: dict[str, Any], password: str) -> None:
    """A Kiboto-settings backup is always encrypted and goes to a pool folder or an rclone remote (OPS-8)."""
    from backend import config
    from backend.errors import SaidError

    if len(password) < MIN_PASSPHRASE:
        raise SaidError(
            f"A settings backup needs a passphrase of at least {MIN_PASSPHRASE} characters.",
            "backup_passphrase_short",
            n=MIN_PASSPHRASE,
        )
    dest = job_data.get("destination_type")
    if dest == "local_folder":
        if not resolve_within(str(job_data.get("local_path") or ""), config.ALLOWED_BROWSE_ROOTS):
            raise SaidError("The destination folder must be inside the storage folders.", "backup_dest_outside")
    elif dest == "remote":
        if not str(job_data.get("remote_name") or "").strip():
            raise SaidError("Choose an rclone remote for the settings backup.", "backup_choose_remote")
    else:
        raise SaidError(
            "A settings backup goes to a folder in the pool or to an rclone remote.", "backup_settings_where"
        )


# A mirror deletes at the destination what is gone at the source. More deletions than this in one
# run (a stopped array, a renamed top folder, ransomware) stop the run instead (REL-1).
MAX_DELETE_PER_RUN = 1000
SYNC_POLL_SECONDS = 5.0
SYNC_MAX_WAIT_SECONDS = 48 * 3600

_RUNNING_JOBS: set[str] = set()
_RUNNING_LOCK = threading.Lock()


def _seal_passphrase(value: str) -> str:
    """Passphrases are stored encrypted with the install's secret key (SEC-5 follow-up)."""
    from backend import secret_box

    if not value or secret_box.is_sealed(value):
        return value
    return secret_box.seal(value)


def job_passphrase(job: dict[str, Any]) -> str:
    """The job's passphrase in clear text, for the moment it is used."""
    from backend import secret_box

    return secret_box.unseal(str(job.get("encryption_password") or ""))


@json_locked(lambda *a, **k: BACKUP_JOBS_FILE)
def _update_job_status(job_id: str, **fields: Any) -> None:
    """Writes status fields onto the job as it is now, so edits made during a run are kept (ARC-1)."""
    jobs = get_backup_jobs()
    for j in jobs:
        if j.get("id") == job_id:
            j.update(fields)
            atomic_write_json(BACKUP_JOBS_FILE, jobs)
            return


def _source_is_empty(path: str) -> bool:
    try:
        with os.scandir(path) as it:
            return next(it, None) is None
    except OSError:
        return True


VERSIONS_DIR = ".kiboto-versions"  # files a copy replaced, by run, at the destination (REL-9)
NO_NEW_COPY_JOBS = (
    "Folders now go to the cloud as an off-site backup (Backup, Off-site): it keeps versions and is "
    "encrypted. Copy jobs you already have keep running, and each can be moved there with one click."
)


def _copy_flags(versions: str) -> list[str]:
    """rclone flags of a copy run: what it replaces goes to `versions`, and the versions folders
    (also one named before the rebrand) and Recycle Bins are never copied over."""
    return [
        "--max-delete",
        str(MAX_DELETE_PER_RUN),
        "--backup-dir",
        versions,
        "--exclude",
        f"/{VERSIONS_DIR}/**",
        "--exclude",
        f"/{legacy_names.OLD_VERSIONS_DIR}/**",
        "--exclude",
        ".RecycleBin/**",
    ]


def _versions_of(dest: str) -> str:
    return f"{dest}{VERSIONS_DIR}" if dest.endswith(":") else f"{dest.rstrip('/')}/{VERSIONS_DIR}"


def _prune_versions(rclone: Any, dest: str, keep: int) -> list[str]:
    """Keeps the folders of replaced files of the newest `keep` runs; returns the ones removed."""
    root = _versions_of(dest)
    try:
        runs = sorted(rclone.list_dirs(root))
        old = runs[: max(0, len(runs) - max(1, keep))]
        for name in old:
            rclone.purge(f"{root}/{name}")
        return old
    except Exception as e:  # the backup itself is done: old versions go next time
        logger.warning("[HYPER-BACKUP] Could not prune old versions at %s: %s", root, e)
        return []


def _writes_frozen() -> bool:
    try:
        from backend.services.ransomware_guard import get_guard

        return get_guard().frozen
    except Exception:
        logger.debug("backup_engine: ransomware guard unreadable", exc_info=True)
        return False


def _wait_for_sync(rclone: Any, sync_id: str) -> dict[str, Any]:
    """Waits for the upload to finish and returns its final state. Time it spends paused (Jobs'
    Pause) does not count towards the 48 hours."""
    deadline = time.time() + SYNC_MAX_WAIT_SECONDS
    while time.time() < deadline + float((rclone.get_sync_job(sync_id) or {}).get("paused_s") or 0):
        state = rclone.get_sync_job(sync_id) or {}
        if state.get("status") not in ("running", "paused"):
            return state
        time.sleep(SYNC_POLL_SECONDS)
    return {"status": "error", "error": "The upload did not finish within 48 hours."}


class PartlyDone(ValueError):
    """An upload that copied the rest but not these files (jobscv-b): `skipped` [{path, error}], `n` in all,
    `paths` every one of them (A11-REL-2)."""

    def __init__(self, message: str, skipped: list[dict[str, str]], n: int, paths: list[str] | None = None) -> None:
        super().__init__(message)
        self.skipped, self.n = skipped, n
        self.paths = list(paths) if paths is not None else [str(r.get("path") or "") for r in skipped]


def pause_run(job_id: str, on: bool) -> bool:
    """Holds a running backup's upload where it is, or lets it go on (Jobs' Pause, jobscv-b). The
    upload's process is stopped and continued by the system, never ended: nothing starts over."""
    job = next((j for j in get_backup_jobs() if j.get("id") == job_id), None)
    if not job or job.get("last_status") != "running" or not job.get("run_sync"):
        return False
    if not get_rclone_engine().pause_sync(str(job["run_sync"]), on):
        return False
    _update_job_status(job_id, paused=bool(on))
    return True


@json_locked(lambda *a, **k: BACKUP_JOBS_FILE)
def save_backup_job(job_data: dict[str, Any]) -> dict[str, Any]:
    """Creates or updates a scheduled backup job."""
    kind = "config" if job_data.get("kind") == "config" else "data"
    if kind == "data":
        job_data = {**job_data, "source_subvolume": checked_subvolume(job_data.get("source_subvolume", ""))}
    else:
        job_data = {**job_data, "source_subvolume": ""}
    jobs = get_backup_jobs()
    job_id = job_data.get("id") or str(uuid.uuid4())[:8]
    now = time.time()
    existing = next((j for j in jobs if j.get("id") == job_id), {})
    # Editing a job without retyping its passphrase keeps the stored one
    password = str(job_data.get("encryption_password") or existing.get("encryption_password") or "")
    if kind == "config":
        from backend import secret_box

        _settings_job_checks(job_data, secret_box.unseal(password))

    normalized: dict[str, Any] = {
        "id": job_id,
        "name": job_data.get("name", "Untitled Backup Task").strip() or "Untitled Backup Task",
        "source_pool": job_data.get("source_pool", "default"),
        "source_subvolume": job_data.get("source_subvolume", "").strip(),
        "destination_type": job_data.get("destination_type", "remote"),  # "remote" or "local_snapshot"
        "remote_name": job_data.get("remote_name", "").strip(),
        "remote_path": job_data.get("remote_path", "").strip(),
        "schedule": job_data.get("schedule", "daily"),  # "hourly", "daily", "weekly", "manual"
        "retention_count": max(1, int(job_data.get("retention_count", 7))),
        "kind": kind,  # "data" (a pool folder) or "config" (Kiboto settings, OPS-8)
        "local_path": str(job_data.get("local_path") or "").strip(),
        "encrypted": bool(job_data.get("encrypted", False)) or kind == "config",
        "encryption_password": _seal_passphrase(password),
        "encryption_enabled": bool(job_data.get("encryption_enabled", False)),
        "encryption_mode": str(job_data.get("encryption_mode", "none")),  # "none", "rclone_crypt", "aes256"
        "bandwidth_limit_kbps": int(job_data.get("bandwidth_limit_kbps", 0)),
        "enabled": bool(job_data.get("enabled", True)),
        "last_run_at": job_data.get("last_run_at"),
        "last_status": job_data.get("last_status", "idle"),
        "last_error": job_data.get("last_error"),
        "created_at": job_data.get("created_at", now),
        "updated_at": now,
    }

    # Find existing index
    idx = next((i for i, j in enumerate(jobs) if j.get("id") == job_id), None)
    if idx is not None:
        normalized["created_at"] = jobs[idx].get("created_at", now)
        jobs[idx] = normalized
    else:
        jobs.append(normalized)

    atomic_write_json(BACKUP_JOBS_FILE, jobs)
    logger.info("[HYPER-BACKUP] Saved job %s ('%s')", job_id, normalized["name"])
    return normalized


@json_locked(lambda *a, **k: BACKUP_JOBS_FILE)
def delete_backup_job(job_id: str) -> bool:
    """Deletes a scheduled backup job."""
    jobs = get_backup_jobs()
    filtered = [j for j in jobs if j.get("id") != job_id]
    if len(filtered) != len(jobs):
        atomic_write_json(BACKUP_JOBS_FILE, filtered)
        _forget_skipped(job_id)
        logger.info("[HYPER-BACKUP] Deleted job %s", job_id)
        return True
    return False


def get_backup_history(limit: int = 50) -> list[dict[str, Any]]:
    """Retrieves recent backup run history."""
    history = read_json(BACKUP_HISTORY_FILE, default=[])
    if not isinstance(history, list):
        return []
    history.sort(key=lambda x: x.get("started_at", 0), reverse=True)
    return history[:limit]


@json_locked(lambda *a, **k: BACKUP_HISTORY_FILE)
def record_backup_history(record: dict[str, Any]) -> None:
    """Appends an execution record to the history log."""
    history = read_json(BACKUP_HISTORY_FILE, default=[])
    if not isinstance(history, list):
        history = []
    history.insert(0, record)
    history = history[:150]  # Cap at recent 150 entries
    atomic_write_json(BACKUP_HISTORY_FILE, history)


JOB_TAG = "@backup-"  # a job's snapshot is "<folder>@backup-YYYYMMDD-HHMMSS"
MANUAL_TAG = "@manual-"  # one taken by hand without a name is "<folder>@manual-YYYYMMDD-HHMMSS"


def job_snapshot_name(subvol: str, tag: str = JOB_TAG) -> str:
    """A snapshot name the rest of Kiboto understands (SET-06): the folder, "@", what made it and
    when. With the folder before "@" the safe rollback applies and a restore lands in the share;
    the old "<folder>_<time>" names got neither."""
    return f"{subvol}{tag}{time.strftime('%Y%m%d-%H%M%S')}"


def made_by_a_job(name: str, subvol: str) -> bool:
    """True for a snapshot a backup job of `subvol` made: the new name, or the old one, which is
    exactly the folder, "_" and a time. Pruning went by the prefix "<folder>_", which also took
    snapshots made by hand and those of other shares ("photos_old_...")."""
    if name.startswith(f"{subvol}{JOB_TAG}"):
        return True
    return bool(re.fullmatch(re.escape(subvol) + r"_\d{8}_\d{6}", name))


_JOB_STAMP = re.compile(r"(\d{8})[-_](\d{6})$")


def _job_snapshot_age(snap: dict[str, Any]) -> str:
    """The time in a job snapshot's own name ("…@backup-YYYYMMDD-HHMMSS", or "…_YYYYMMDD_HHMMSS"
    before), which sorts oldest first. created_at was not it: a folder's time on some adapters, a
    string on others, and a mix of the two stopped every prune."""
    m = _JOB_STAMP.search(str(snap.get("name") or ""))
    return m.group(1) + m.group(2) if m else ""


def _job_snapshot_time(name: str) -> float | None:
    """When a job's snapshot was made, from its name (local time, as job_snapshot_name writes it)."""
    m = _JOB_STAMP.search(name)
    if not m:
        return None
    try:
        return time.mktime(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"))
    except ValueError:
        return None


def prune_job_snapshots(pool_id: str, subvol_name: str, retention_count: int) -> list[str]:
    """Enforces rotation policy by deleting oldest snapshots exceeding retention_count."""
    if retention_count <= 0 or not subvol_name:
        return []
    from backend.services import restore_pins

    pal = get_storage_platform()
    pruned: list[str] = []
    try:
        snapshots = pal.list_snapshots(pool_id)
        # only what a job of this folder made: never a hand-made snapshot or another share's
        matching = [s for s in snapshots if made_by_a_job(s.get("name", ""), subvol_name)]
        matching.sort(key=_job_snapshot_age)  # oldest first, by the time in the name

        if len(matching) > retention_count:
            excess = len(matching) - retention_count
            # the newest copy from before a suspected attack stays kept a while after the freeze
            # is lifted, as it does for shares and replicas (restore_pins, storage re-audit ST-8)
            pinned = restore_pins.kept_before([str(s.get("name") or "") for s in matching], _job_snapshot_time)
            for to_delete in matching[:excess]:
                snap_name = to_delete.get("name")
                if snap_name in pinned:
                    logger.info("[HYPER-BACKUP] Keeping %s: the newest from before a freeze", snap_name)
                    continue
                if snap_name:
                    logger.info("[HYPER-BACKUP] Pruning excess snapshot: %s", snap_name)
                    try:
                        res = pal.delete_snapshot(pool_id, snap_name)
                    except PlatformCapabilityError as e:  # locked until a date: kept, the others still go
                        logger.info("[HYPER-BACKUP] %s was kept: %s", snap_name, e)
                        continue
                    if isinstance(res, dict) and (res.get("status") == "error" or res.get("success") is False):
                        logger.info("[HYPER-BACKUP] %s was not deleted: %s", snap_name, res.get("message") or "")
                        continue
                    pruned.append(snap_name)
    except Exception as e:
        logger.warning(f"[HYPER-BACKUP] Snapshot pruning error: {e}")
    return pruned


def _job_snapshot(
    pal: Any, pool_id: str, subvol: str, snap_name: str, snapshot_only: bool
) -> tuple[str, dict[str, Any] | None]:
    """Takes a job's snapshot and reads the answer (SET-06). The storage layer answers "error"
    instead of raising, and nobody read it: a job that only makes snapshots ended "Done" with no
    snapshot made (a mistyped folder, a share that is a plain folder, missing tools, a host that
    keeps its own snapshots). Such a job now fails. A job that also copies to a cloud goes on
    with the live folder, and its history says the snapshot was skipped."""
    why = ""
    try:
        res = pal.create_snapshot(pool_id=pool_id, subvol_name=subvol, snapshot_name=snap_name, readonly=True)
    except PlatformCapabilityError as pce:
        res, why = None, str(pce)
    if res is not None and (res.get("status") in ("created", "ok") or res.get("success") is True):
        logger.info("[HYPER-BACKUP] Created atomic snapshot: %s", snap_name)
        return snap_name, res
    if res is not None:
        why = str(res.get("output") or res.get("error") or "the storage did not make it").strip()[:300]
    if snapshot_only:
        raise ValueError(f"No snapshot of {subvol} was made: {why}. Nothing was backed up.")
    logger.info("[HYPER-BACKUP] No snapshot of %s (%s); copying the folder as it is.", subvol, why)
    return f"skipped ({why})", None


def _export_settings(job: dict[str, Any], retention: int) -> str:
    """Writes an encrypted Kiboto settings backup to the job's folder or remote; returns where (OPS-8)."""
    from backend import config

    password = job_passphrase(job)
    if len(password) < MIN_PASSPHRASE:
        raise ValueError("This settings backup has no passphrase; edit the job and set one.")
    ts = time.strftime("%Y%m%d_%H%M%S")
    name = f"{CONFIG_EXPORT_PREFIX}{ts}{SETTINGS_EXT}"
    stream = generate_backup_zip_stream(passphrase=password)
    try:
        data = stream.read()
    finally:
        stream.close()
    if job.get("destination_type") == "local_folder":
        folder = resolve_within(str(job.get("local_path") or ""), config.ALLOWED_BROWSE_ROOTS)
        if not folder:
            raise ValueError("The destination folder must be inside the storage folders.")
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, name)
        tmp = os.path.join(folder, f".{name}.tmp")
        if os.path.islink(dest) or os.path.islink(tmp):
            raise OSError(errno.ELOOP, "The backup destination is a link; Kiboto does not follow it", dest)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
        # the files a job made before the rebrand count too, oldest first, so they go by the same rule
        ours = sorted(
            (n for n in os.listdir(folder) if n.startswith(CONFIG_EXPORT_PREFIX) and n.endswith(SETTINGS_EXT)),
            key=lambda n: n[len(CONFIG_EXPORT_PREFIX) :],
        )
        ours = sorted(n for n in os.listdir(folder) if legacy_names.is_old_settings_export(n)) + ours
        for old in ours[: -max(1, int(retention))]:
            old_path = os.path.join(folder, old)
            if not os.path.islink(old_path):
                os.remove(old_path)
        return os.path.join(folder, name)
    remote = str(job.get("remote_name") or "").strip()
    if not remote:
        raise ValueError("Choose an rclone remote or a folder for the settings backup.")
    outbox = os.path.join(DATA_DIR, "backups", "config-outbox")  # not part of backups or snapshots
    run_dir = os.path.join(outbox, ts)
    os.makedirs(run_dir, mode=0o700, exist_ok=True)
    with open(os.path.join(run_dir, name), "wb") as f:
        f.write(data)
    for old in sorted(os.listdir(outbox))[:-2]:  # the copy runs in the background: keep the last two
        shutil.rmtree(os.path.join(outbox, old), ignore_errors=True)
    remote_path = str(job.get("remote_path") or "").strip()
    rclone = get_rclone_engine()
    sync = rclone.start_sync_job(src=run_dir, dst=f"{remote}:{remote_path}", action="copy")
    final = _wait_for_sync(rclone, str(sync.get("id")))  # a success only once it is there (REL-9)
    if final.get("status") != "success":
        raise ValueError(f"The settings backup did not reach {remote}: {final.get('error') or 'the upload failed'}")
    return f"{remote}:{remote_path.rstrip('/')}/{name}"


def execute_backup_job(job_id: str) -> dict[str, Any]:
    """Executes a backup pipeline: atomic snapshot + Rclone offsite sync + retention pruning.

    One run per job at a time: a second start while it runs is refused (ARC-1)."""
    jobs = get_backup_jobs()
    job = next((j for j in jobs if j.get("id") == job_id), None)
    if not job:
        raise ValueError(f"Job with ID '{job_id}' not found.")
    with _RUNNING_LOCK:
        if job_id in _RUNNING_JOBS:
            raise ValueError("This backup is already running.")
        _RUNNING_JOBS.add(job_id)
    try:
        return _execute_backup_job(job)
    finally:
        with _RUNNING_LOCK:
            _RUNNING_JOBS.discard(job_id)


def is_job_running(job_id: str) -> bool:
    with _RUNNING_LOCK:
        return job_id in _RUNNING_JOBS


def _dump_databases(pal: Any, pool_id: str, subvol: str) -> list[dict[str, Any]]:
    """Database dumps for the folder a copy job reads (REL-20); a failure never stops the job."""
    try:
        from backend.services import backup_hooks

        pool_path = pal.get_pool_path(pool_id)
        paths = [os.path.join(pool_path, "@shares", subvol), os.path.join(pool_path, subvol)] if subvol else [pool_path]
        return backup_hooks.run_dumps([p for p in paths if os.path.isdir(p)])
    except Exception as e:
        logger.warning("[HYPER-BACKUP] Database dumps skipped: %s", e)
        return []


def _backup_notice(
    job: dict, job_id: str, pool_id: Any, dest: str = "", snapshot: str | None = "", error: str = ""
) -> dict:
    """The alert for a finished or failed backup job, with its message keys so it is written in
    the household's language (NUX-3). A failure carries its reason (backup_reasons) and the advice
    that fits it, so the Notification Center offers the button that fixes it (jobscv-b)."""
    from backend.services.notifications import alert_text

    name = job.get("name", job_id)
    if error:
        reason = backup_reasons.reason_of(error)
        advice = backup_reasons.ADVICE.get(reason, "")
        # the reason rides with the alert's words; the page gives the advice in the reader's language
        text = alert_text("backup_failed", name=name, error=error, job_id=job_id, reason=reason)
        return {
            "type": "backup",
            "title": f"Backup failed: {name}",
            "message": f"Backup job '{name}' failed: {error}" + (f" {advice}" if advice else ""),
            "level": "error",
            "meta": {"job_id": job_id, "error": error, "pool": pool_id, "reason": reason},
            # the job's id lets the Notification Center offer "Try again"
            "text": text,
        }
    return {
        "type": "backup",
        "title": f"Backup succeeded: {name}",
        "message": f"Backup job '{name}' completed successfully{dest}."
        + (f" Snapshot: {snapshot}" if snapshot else ""),
        "level": "info",
        "meta": {"job_id": job_id, "snapshot": snapshot, "pool": pool_id},
        "text": alert_text("backup_ok", name=name),
    }


def _encrypted_source(pal: Any, pool_id: str, subvol: str) -> str:
    """The encrypted files of a shared folder encrypted with gocryptfs, when that is the job's
    source; "" for any other."""
    from backend.services.encrypted_share_state import backup_source

    if not subvol:
        return ""
    pool_path = pal.get_pool_path(pool_id)
    for cand in (os.path.join(pool_path, "@shares", subvol), os.path.join(pool_path, subvol)):
        found = backup_source(cand)
        if found:
            return found
    return ""


SOURCE_MOVED = (
    "The backup source folder was moved, replaced or made a link (or a folder above it was), so nothing "
    "was copied. Put the folder back or choose it again."
)


def _held_source(pal: Any, pool_id: str, subvol: str) -> str:
    """The live folder a backup to the cloud copies or snapshots, checked from the pool's top down one
    folder at a time without following a link, at its very path (held_folder): someone who may write
    in a shared folder could have put a link where a folder of the source was, and the backup would
    have sent Kiboto's data or a private folder to the cloud. "" when it is not there (the run's own
    checks say so); ValueError(SOURCE_MOVED) for a link on the way."""
    if not subvol:
        return ""
    from backend.services import held_folder

    pool_path = pal.get_pool_path(pool_id)
    parts = subvol.split("/")
    for rel in (["@shares", *parts], parts):
        if not os.path.lexists(os.path.join(pool_path, *rel)):
            continue
        try:
            fd, where = held_folder.hold(pool_path, rel, shared=False)
        except held_folder.NotHeld:
            raise ValueError(SOURCE_MOVED) from None
        os.close(fd)
        return where
    return ""


def _resolve_backup_source_dir(pal: Any, pool_id: str, subvol: str, snap_result: Any) -> str:
    """Resolve and validate the backup source directory, preferring an atomic read-only snapshot."""
    source_dir = None
    if snap_result and isinstance(snap_result, dict):
        source_dir = snap_result.get("snapshot") or snap_result.get("snapshot_path") or snap_result.get("path")
    if not source_dir or not os.path.exists(source_dir):
        pool_path = pal.get_pool_path(pool_id)
        source_dir = os.path.join(pool_path, "@shares", subvol) if subvol else pool_path
        if not os.path.exists(source_dir):
            source_dir = os.path.join(pool_path, subvol) if subvol else pool_path
        source_dir = _held_source(pal, pool_id, subvol) or source_dir  # the live folder: only the path checked
        from backend.fsutil import resolve_within

        if resolve_within(source_dir, [pool_path]) is None:
            raise ValueError("The backup source is outside the pool.")
    if _source_is_empty(source_dir):
        raise ValueError(
            "The backup source is empty or not mounted (is the array started?). Nothing was changed at the destination."
        )
    return source_dir


def _sync_backup_to_remote(
    *,
    job: dict[str, Any],
    job_id: str,
    pal: Any,
    pool_id: str,
    subvol: str,
    snap_result: Any,
    remote_name: str,
    remote_path: str,
    retention: int,
    history_record: dict[str, Any],
    files: str | None = None,
) -> str:
    """Copy a validated backup source to a configured rclone remote with optional crypt overlay.
    `files`: a list file of the paths below the source to copy, and only those (Retry skipped)."""
    source_dir = _resolve_backup_source_dir(pal, pool_id, subvol, snap_result)
    dest_target = f"{remote_name}:{remote_path}"
    rclone = get_rclone_engine()

    if job.get("encrypted") and job.get("encryption_password"):
        crypt_remote_name = f"crypt_{job_id[:8]}"
        try:
            rclone.create_crypt_remote(
                name=crypt_remote_name,
                base_remote_path=dest_target,
                password=job_passphrase(job),
            )
        except Exception as crypt_err:
            raise ValueError(
                f"Encryption for this backup could not be set up ({crypt_err}). "
                "Nothing was uploaded and the existing backup is unchanged."
            ) from crypt_err
        dest_target = f"{crypt_remote_name}:"
        logger.info(f"[HYPER-BACKUP] Initialized client-side encrypted crypt overlay: {dest_target}")

    versions = f"{_versions_of(dest_target)}/{time.strftime('%Y%m%d-%H%M%S')}"
    flags = _copy_flags(versions)
    if files is not None:  # Retry skipped: only these files, named below the folder (jobscv-b)
        flags += ["--files-from-raw", files]
    sync_job = rclone.start_sync_job(src=source_dir, dst=dest_target, action="copy", extra_flags=flags)
    history_record["rclone_job_id"] = sync_job.get("id")
    _update_job_status(job_id, run_sync=sync_job.get("id"), paused=False)  # Jobs' Pause finds the upload
    logger.info("[HYPER-BACKUP] Dispatched Rclone offsite sync to %s (Job: %s)", dest_target, sync_job.get("id"))
    final = _wait_for_sync(rclone, str(sync_job.get("id")))
    if final.get("status") != "success":
        detail = str(final.get("error") or "the upload failed")
        log_text = " ".join(str(e.get("message", "")) for e in final.get("transfer_log") or []).lower()
        if "max" in log_text and "delete" in log_text:
            detail = (
                f"more than {MAX_DELETE_PER_RUN} files would have been deleted from the backup; "
                "the run stopped to protect it. Check the source folder."
            )
        elif final.get("failed_files") and int(final.get("files_transferred") or 0) > 0:
            skipped, n = backup_reasons.skipped_files(final["failed_files"])
            paths = backup_reasons.skipped_paths(final["failed_files"])
            raise PartlyDone(f"Upload to {dest_target} left out {n} file(s): {detail}", skipped, n, paths)
        raise ValueError(f"Upload to {dest_target} did not finish: {detail}")
    if files is None:
        history_record["pruned_versions"] = _prune_versions(rclone, dest_target, retention)
    return dest_target


def _skip_reason(job: dict[str, Any], pool_id: str, subvol: str) -> str:
    """Why this run copies nothing ("" when it goes ahead): writes frozen by the ransomware guard,
    or an upload of an encrypted shared folder that is locked (its folder is empty while locked, and
    a copy of nothing must never stand for the folder)."""
    if job.get("kind") == "config":
        return ""
    if _writes_frozen():
        return (
            "Skipped: the ransomware guard froze writes, so nothing was copied and the backup keeps "
            "the files from before. Unfreeze in Security once the shares are checked."
        )
    if job.get("destination_type", "remote") == "remote" and subvol and _locked_source(pool_id, subvol):
        return (
            f"Skipped: the encrypted folder {subvol} is locked, so nothing was copied and the backup keeps "
            "the files from before. Unlock it in Shared folders and the next run copies it."
        )
    return ""


def _locked_source(pool_id: str, subvol: str) -> bool:
    from backend.services import folder_zfs_state

    is_locked = folder_zfs_state.locked_test()
    try:
        top = get_storage_platform().get_pool_path(pool_id)
    except (OSError, ValueError, RuntimeError, LookupError):
        return False
    return any(is_locked(os.path.join(top, *part, subvol)) for part in ((), ("@shares",)))


def _execute_backup_job(job: dict[str, Any]) -> dict[str, Any]:
    job_id = str(job.get("id"))

    start_time = time.time()
    subvol = checked_subvolume(job.get("source_subvolume", ""))
    pool_id = job.get("source_pool", "default")
    dest_type = job.get("destination_type", "remote")
    remote_name = job.get("remote_name", "").strip()
    remote_path = job.get("remote_path", "").strip()
    retention = job.get("retention_count", 7)

    # Update job state to running; the start counts as the run for the schedule (ARC-1)
    job["last_status"] = "running"
    _update_job_status(job_id, last_status="running", last_started_at=start_time)

    history_record: dict[str, Any] = {
        "id": str(uuid.uuid4())[:8],
        "job_id": job_id,
        "job_name": job.get("name", "Unnamed Job"),
        "started_at": start_time,
        "completed_at": None,
        "status": "running",
        "snapshot_name": None,
        "pruned_snapshots": [],
        "rclone_job_id": None,
        "error": None,
    }

    why = _skip_reason(job, pool_id, subvol)
    if why:
        _update_job_status(job_id, last_status="skipped", last_error=why)
        history_record.update(completed_at=time.time(), status="skipped", error=why)
        record_backup_history(history_record)
        logger.warning("[HYPER-BACKUP] %s: %s", job.get("name", job_id), why)
        return history_record

    pal = get_storage_platform()
    snap_result = None
    snap_name = None
    dest_target = ""
    encrypted = _encrypted_source(pal, pool_id, subvol) if job.get("kind") != "config" else ""
    if encrypted and dest_type != "remote":
        why = (
            "Skipped: this folder is an encrypted shared folder, which has no snapshots. Back it up to "
            "another place instead: its encrypted files are copied."
        )
        _update_job_status(job_id, last_status="skipped", last_error=why)
        history_record.update(completed_at=time.time(), status="skipped", error=why)
        record_backup_history(history_record)
        return history_record

    try:
        if job.get("kind") == "config":
            history_record["snapshot_name"] = dest_target = _export_settings(job, retention)
        else:
            if dest_type == "remote" and remote_name and not encrypted:
                _held_source(pal, pool_id, subvol)  # before a snapshot or dump: no link on the way
            # Step 0: databases in the source write a dump first, so the snapshot holds one (REL-20)
            history_record["dumps"] = _dump_databases(pal, pool_id, subvol)
            # Step 1: Create atomic local filesystem snapshot
            if encrypted:  # its encrypted files and key box, open or locked; a snapshot would be of its empty place
                snap_result = {"path": encrypted}
            elif subvol:
                snap_name = job_snapshot_name(subvol)
                history_record["snapshot_name"], snap_result = _job_snapshot(
                    pal, pool_id, subvol, snap_name, snapshot_only=dest_type != "remote"
                )

                # Prune older snapshots
                pruned = prune_job_snapshots(pool_id, subvol, retention)
                history_record["pruned_snapshots"] = pruned

            # Step 2: Trigger Rclone offsite sync if configured
            if dest_type == "remote" and remote_name:
                dest_target = _sync_backup_to_remote(
                    job=job,
                    job_id=job_id,
                    pal=pal,
                    pool_id=pool_id,
                    subvol=subvol,
                    snap_result=snap_result,
                    remote_name=remote_name,
                    remote_path=remote_path,
                    retention=int(retention),
                    history_record=history_record,
                )

        # Mark job run success
        job["last_run_at"] = time.time()
        job["last_status"] = "success"
        job["last_error"] = None
        _forget_skipped(job_id)  # nothing is left out any more
        _update_job_status(
            job_id,
            last_run_at=job["last_run_at"],
            last_success_at=job["last_run_at"],
            last_status="success",
            last_error=None,
            **_RUN_CLEARED,
        )

        history_record["completed_at"] = time.time()
        history_record["status"] = "success"
        record_backup_history(history_record)

        # The log always gets its entry; the alert goes out when the job asks for one (SET-13)
        try:
            from backend.services.notifications import send_notification

            dest_desc = f" -> {dest_target}" if (dest_type == "remote" and remote_name) else ""
            notice = _backup_notice(job, job_id, pool_id, dest=dest_desc, snapshot=snap_name)
            send_notification({**notice, "deliver": bool(job.get("notify", True))})
        except Exception as notify_err:
            logger.debug(f"[HYPER-BACKUP] Notification dispatch error: {notify_err}")

        return history_record

    except Exception as e:
        logger.error("[HYPER-BACKUP] Execution error on job %s: %s", job_id, e)
        return _record_failure(job, job_id, pool_id, e, history_record)


# what a run that ended leaves behind of the upload it ran and of its last failure
_RUN_CLEARED: dict[str, Any] = {
    "run_sync": None,
    "paused": False,
    "last_reason": "",
    "last_skipped": [],
    "last_skipped_n": 0,
    "last_skipped_sum": "",
}

# every file a run left out, one per line, beside the jobs (A11-REL-2): Jobs keeps only the first
# SKIPPED_KEEP by name, and a retry of those alone called a backup good with the rest still missing.
# Kept out of the settings backup (HEAVY_BACKUP_DIRS): it is about this machine's last run.
SKIPPED_DIR = os.path.join(DATA_DIR, "backup_skipped")
RETRY_CHUNK = 5000  # files per upload of a retry, so a long list is copied (and shown) a part at a time


def _skipped_path(job_id: str) -> str:
    return os.path.join(SKIPPED_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", job_id)[:80] + ".txt")


def _list_sum(paths: list[str]) -> str:
    return hashlib.sha256("\n".join(paths).encode("utf-8")).hexdigest()[:16]


def _keep_skipped(job_id: str, paths: list[str]) -> dict[str, Any]:
    """Writes the whole list of a run's left-out files; returns its fields for the job (the sum
    names this list, so a retry never trusts one written for another run)."""
    from backend.fsutil import atomic_write_text

    try:
        os.makedirs(SKIPPED_DIR, mode=0o700, exist_ok=True)
        atomic_write_text(_skipped_path(job_id), "".join(f"{p}\n" for p in paths))
    except OSError as e:
        logger.warning("[HYPER-BACKUP] The list of left-out files of %s was not kept: %s", job_id, e)
        return {"last_skipped_sum": ""}
    return {"last_skipped_sum": _list_sum(paths)}


def _forget_skipped(job_id: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(_skipped_path(job_id))


def _all_skipped(job: dict[str, Any]) -> list[str] | None:
    """Every file the last run left out; None when only part of the list is known (a list from
    before A11-REL-2, or one that does not match the run)."""
    shown = [str(f.get("path") or "") for f in job.get("last_skipped") or [] if f.get("path")]
    n = int(job.get("last_skipped_n") or len(shown))
    try:
        with open(_skipped_path(str(job.get("id"))), encoding="utf-8") as f:
            paths = [line for line in f.read().split("\n") if line]
    except OSError:
        paths = []
    if paths and len(paths) == n and job.get("last_skipped_sum") == _list_sum(paths):
        return paths
    return shown if shown and len(shown) >= n else None


def _record_failure(
    job: dict[str, Any], job_id: str, pool_id: Any, e: Exception, history_record: dict[str, Any]
) -> dict[str, Any]:
    """A run that failed: its error, its reason code and, for an upload that left files out, those
    files (Jobs shows it as Partly done with Retry skipped); then the alert."""
    job["last_run_at"] = time.time()
    job["last_status"] = "error"
    job["last_error"] = str(e)
    skipped = e.skipped if isinstance(e, PartlyDone) else []
    kept = _keep_skipped(job_id, e.paths) if isinstance(e, PartlyDone) else {}
    if not kept:
        _forget_skipped(job_id)
    _update_job_status(
        job_id,
        last_run_at=job["last_run_at"],
        last_status="error",
        last_error=str(e),
        **{
            **_RUN_CLEARED,
            "last_reason": backup_reasons.reason_of(str(e)),
            "last_skipped": skipped,
            "last_skipped_n": e.n if isinstance(e, PartlyDone) else 0,
            **kept,
        },
    )

    history_record["completed_at"] = time.time()
    history_record["status"] = "error"
    history_record["error"] = str(e)
    record_backup_history(history_record)

    try:
        from backend.services.notifications import send_notification

        notice = _backup_notice(job, job_id, pool_id, error=str(e))
        send_notification({**notice, "deliver": bool(job.get("notify", True))})
    except Exception as notify_err:
        logger.debug(f"[HYPER-BACKUP] Failure notification dispatch error: {notify_err}")

    return history_record


def retry_skipped(job_id: str, jobs: Any, owner: str | None = None) -> str:
    """Retry skipped (jobscv-b): copies the files the last run left out, from the folder as it is
    now, to the same place, as a job of its own in `jobs` (the Jobs list, passed in: the Jobs
    service already reads backups). Every one of them, a chunk at a time; when only part of the
    list is known, the whole folder is copied again instead (only what is missing goes). The
    backup is good again only when none is left out (A11-REL-2). Returns the job's id; ValueError
    when there is nothing to retry or the backup runs."""
    job = next((j for j in get_backup_jobs() if j.get("id") == job_id), None)
    left = bool((job or {}).get("last_skipped")) or int((job or {}).get("last_skipped_n") or 0) > 0
    if not job or not left or job.get("destination_type", "remote") != "remote" or not job.get("remote_name"):
        raise ValueError("This backup has no left-out files to copy again.")
    with _RUNNING_LOCK:
        if job_id in _RUNNING_JOBS:
            raise ValueError("This backup is already running.")
        _RUNNING_JOBS.add(job_id)
    name = str(job.get("name") or job_id)
    reg = jobs.register(
        "backup",
        f"Copy the left-out files of “{name}” again",
        owner=owner,
        title_id="jobs.w.backup_retry",
        title_params={"name": name},
    )
    threading.Thread(
        target=_retry_run, args=(job, _all_skipped(job), reg.id, jobs), daemon=True, name=f"BackupRetry-{job_id}"
    ).start()
    return reg.id


def _retry_upload(job: dict[str, Any], paths: list[str] | None) -> None:
    """One upload of the retry: `paths` only, or the whole folder (None)."""
    listing = None
    try:
        if paths is not None:
            fd, listing = tempfile.mkstemp(prefix="kiboto-retry-", suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("".join(f"{p}\n" for p in paths))
        _sync_backup_to_remote(
            job=job,
            job_id=str(job.get("id")),
            pal=get_storage_platform(),
            pool_id=job.get("source_pool", "default"),
            subvol=checked_subvolume(job.get("source_subvolume", "")),
            snap_result=None,
            remote_name=str(job.get("remote_name") or "").strip(),
            remote_path=str(job.get("remote_path") or "").strip(),
            retention=int(job.get("retention_count", 7)),
            history_record={},
            files=listing,
        )
    finally:
        if listing:
            with contextlib.suppress(OSError):
                os.unlink(listing)


def _retry_chunks(
    job: dict[str, Any], paths: list[str] | None, reg_id: str, jobs: Any
) -> tuple[list[str], list[dict[str, str]], str]:
    """Copies `paths` a chunk at a time (all of the folder when None). Returns the files still left
    out, their rows (with why) and the last error. An upload that fails before any chunk went
    raises; a later one leaves its chunk and the ones after it listed."""
    left: list[str] = []
    rows: list[dict[str, str]] = []
    why = ""
    chunks: list[list[str] | None] = (
        [None] if paths is None else [paths[i : i + RETRY_CHUNK] for i in range(0, len(paths), RETRY_CHUNK)]
    )
    for n, chunk in enumerate(chunks):
        try:
            _retry_upload(job, chunk)
        except PartlyDone as e:
            left, rows, why = left + e.paths, rows + e.skipped, str(e)
        except (OSError, ValueError, RuntimeError, PlatformCapabilityError) as e:
            if n == 0:
                raise
            rest = [p for c in chunks[n:] for p in c or []]
            left, why = left + rest, str(e)
            rows += [{"path": p, "error": "It was not copied yet"} for p in rest]
            break
        jobs.update(reg_id, percent=round(100.0 * (n + 1) / len(chunks), 1))
    return left, rows, why


def _retry_run(job: dict[str, Any], paths: list[str] | None, reg_id: str, jobs: Any) -> None:
    job_id = str(job.get("id"))
    said = False
    try:
        left, rows, why = _retry_chunks(job, paths, reg_id, jobs)
        if left:  # still left out: the backup stays amber, with the list of what is
            kept = _keep_skipped(job_id, left)
            _update_job_status(
                job_id,
                run_sync=None,
                paused=False,
                last_reason=backup_reasons.reason_of(why),
                last_skipped=rows[: backup_reasons.SKIPPED_KEEP],
                last_skipped_n=len(left),
                **kept,
            )
            jobs.finish(reg_id, "error", f"{len(left)} file(s) are still left out.")
        else:
            now = time.time()  # a new run: the partly done one stays in the history as it was
            _forget_skipped(job_id)
            _update_job_status(
                job_id, last_status="success", last_error=None, last_run_at=now, last_success_at=now, **_RUN_CLEARED
            )
            jobs.finish(reg_id, "done")
        said = True
    except (OSError, ValueError, RuntimeError, PlatformCapabilityError) as e:
        # the retry says why; the files stay listed (the ones still left out)
        logger.warning("[HYPER-BACKUP] Retry of the left-out files of %s failed: %s", job_id, e)
        more = {"last_skipped": e.skipped, "last_skipped_n": e.n} if isinstance(e, PartlyDone) else {}
        if isinstance(e, PartlyDone):
            more.update(_keep_skipped(job_id, e.paths))
        _update_job_status(job_id, run_sync=None, paused=False, last_reason=backup_reasons.reason_of(str(e)), **more)
        jobs.finish(reg_id, "error", str(e))
        said = True
    finally:
        if not said:  # anything else: the job still ends, and the backup can run again
            jobs.finish(reg_id, "error", "The retry stopped.")
        with _RUNNING_LOCK:
            _RUNNING_JOBS.discard(job_id)


# =========================================================================
# Background Scheduler Daemon
# =========================================================================

_SCHEDULER_RUNNING = False
# set to stop the scheduler at once; it otherwise wakes once a minute, not every second (PERF-21)
_SCHEDULER_WAKE = threading.Event()
SCHEDULER_TICK_SECS = 60.0
_SCHEDULER_THREAD: threading.Thread | None = None

SCHEDULE_INTERVALS = {
    "hourly": 3600,
    "daily": 86400,
    "weekly": 604800,
}


def _held_for_sleep(job: dict[str, Any], interval: int, now: float) -> bool:
    """A due job whose drives sleep waits (it stays due, and starts at the first minute they are
    awake), unless it has had no good run for too long (sleep_wait)."""
    from backend.services import sleep_wait

    if job.get("kind") == "config":  # reads the system disk; writes a folder only when it is local
        local = job.get("destination_type") == "local_folder"
        paths = [str(job.get("local_path") or "")] if local else []
    else:  # the pool's own snapshot, and a copy read from it
        paths = [sleep_wait.pool_path(str(job.get("source_pool") or "default"))]
    key = f"backup:{job.get('id')}"
    return sleep_wait.hold(key, paths, job.get("last_success_at"), job.get("created_at"), interval, now)


def _backup_scheduler_loop() -> None:
    """Checks every 60s for due backup jobs and launches them asynchronously."""
    logger.info("[HYPER-BACKUP] Scheduler daemon started.")
    while _SCHEDULER_RUNNING:
        try:
            # read-only here, so the cached copy (re-read when the file changes; PERF-21)
            raw_jobs = read_json_cached(BACKUP_JOBS_FILE, [], max_age=SCHEDULER_TICK_SECS)
            jobs = raw_jobs if isinstance(raw_jobs, list) else []
            now = time.time()
            for job in jobs:
                if not job.get("enabled", True):
                    continue
                sched = job.get("schedule", "manual")
                interval = SCHEDULE_INTERVALS.get(sched)
                if not interval:
                    continue  # manual or unsupported schedule
                if is_job_running(str(job.get("id"))):
                    continue  # still running: never start it twice (ARC-1)
                last_run = max(job.get("last_run_at") or 0, job.get("last_started_at") or 0)
                if now - last_run >= interval and not _held_for_sleep(job, interval, now):
                    logger.info(f"[HYPER-BACKUP] Job '{job.get('name')}' is due (schedule: {sched}). Executing...")
                    # Run in separate thread to prevent scheduler loop blocking
                    threading.Thread(
                        target=execute_backup_job,
                        args=(job["id"],),
                        daemon=True,
                        name=f"BackupJob-{job['id']}",
                    ).start()
        except Exception as e:
            logger.error(f"[HYPER-BACKUP] Scheduler iteration error: {e}")

        from backend.services.supervisor import beat

        beat("BackupScheduler")
        # one wait a minute; stop_backup_scheduler sets the event to end it at once (PERF-21)
        if _SCHEDULER_WAKE.wait(SCHEDULER_TICK_SECS):
            _SCHEDULER_WAKE.clear()

    logger.info("[HYPER-BACKUP] Scheduler daemon stopped.")


@json_locked(lambda *a, **k: BACKUP_JOBS_FILE)
def mark_interrupted_jobs() -> list[str]:
    """At start: a backup still marked running was cut off by the restart (REL-18). It says so
    instead of looking busy forever, and runs again at its next time."""
    jobs = get_backup_jobs()
    cut = []
    for j in jobs:
        if j.get("last_status") == "running":
            j["last_status"] = "interrupted"
            j["last_error"] = "Kiboto restarted while this backup was running; it runs again at its next time."
            cut.append(str(j.get("id")))
    if cut:
        atomic_write_json(BACKUP_JOBS_FILE, jobs)
        logger.warning("[HYPER-BACKUP] Marked interrupted at start: %s", ", ".join(cut))
    return cut


def backup_scheduler_daemon() -> None:
    """The scheduler loop for the supervisor: restarted if it crashes (ARC-10)."""
    global _SCHEDULER_RUNNING
    _SCHEDULER_RUNNING = True
    _backup_scheduler_loop()


def stop_backup_scheduler() -> None:
    """Stops the background backup scheduler daemon."""
    global _SCHEDULER_RUNNING
    _SCHEDULER_RUNNING = False
    _SCHEDULER_WAKE.set()
