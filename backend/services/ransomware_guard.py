"""
Ransomware guard (M4).

Watches file changes made through Kiboto (file manager, uploads, WebDAV) and,
optionally, guard files placed in each share. It reacts when it sees:

- many renames or deletes in a short time from one user or address
  (default 150 in 60 s);
- files renamed to known ransomware extensions, or ransom notes being written
  (default 10 in 60 s);
- a guard file changed or deleted (any protocol, including SMB and NFS).

Then it, in order:
1. freezes writes: the file manager, uploads and WebDAV refuse changes, Kiboto's
   own Samba shares become read-only, and the SFTP service stops;
2. snapshots every pool where Kiboto manages snapshots (Btrfs, ZFS on generic
   Linux; on Unraid, snapshots stay Unraid's job and the alert says so);
3. blocks the address the changes came from for 24 hours (M5);
4. raises a critical alert through every notification channel.

An admin lifts the freeze under Security once the source is cleaned up.
"""

import ctypes
import io
import json
import os
import re
import select
import sqlite3
import stat
import threading
import time
import zipfile
from collections import deque
from typing import Any

from backend import owned
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json

STATE_FILE = os.path.join(DATA_DIR, "ransomware_guard.json")
CANARY_NAME = "!Kiboto-guard-file.docx"


def _write_new(path: str, data: bytes) -> None:
    """A guard file made only where nothing is: never through a link of its name, which anyone who
    may write to the share could leave there (an NFS client can make links)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def _rename_old_canary(root: str, new: str) -> None:
    """The guard file placed before the rebrand takes the new name (or goes, when both are there),
    so a share never holds two."""
    from backend import legacy_names

    old = os.path.join(root, legacy_names.OLD_CANARY_NAME)
    if not os.path.exists(old):
        return
    if os.path.exists(new):
        os.remove(old)
    else:
        os.replace(old, new)


RANSOM_EXTENSIONS = {
    ".encrypted",
    ".enc",
    ".locked",
    ".lock",
    ".crypt",
    ".crypted",
    ".cry",
    ".crypz",
    ".cryp1",
    ".wncry",
    ".wnry",
    ".wcry",
    ".locky",
    ".zepto",
    ".odin",
    ".cerber",
    ".cerber3",
    ".zzzzz",
    ".micro",
    ".vvv",
    ".ecc",
    ".ezz",
    ".exx",
    ".xyz",
    ".aaa",
    ".abc",
    ".ccc",
    ".ttt",
    ".kraken",
    ".darkness",
    ".nochance",
    ".lockbit",
    ".conti",
    ".ryk",
    ".ryuk",
    ".hive",
    ".blackcat",
    ".akira",
    ".royal",
    ".basta",
    ".clop",
    ".phobos",
    ".djvu",
    ".stop",
    ".dharma",
    ".makop",
    ".medusa",
    ".rhysida",
    ".play",
    ".8base",
}
RANSOM_NOTE_RE = re.compile(
    r"(readme|read_me|how[_ -]?to|restore|recover|decrypt|help)[^/]*(files?|data|decrypt|instructions|restore|recover)[^/]*\.(txt|html?|hta|url)$"
    r"|^(_?readme_?|!!!.*|.*ransom.*|.*decrypt.*instructions.*)\.(txt|html?|hta)$",
    re.I,
)
WRITE_KINDS = {"rename", "delete", "write"}
WINDOW_S = 60


PLACE_EVERY_S = 3600  # how often shares made since get their guard file


def _fresh_install() -> bool:
    """Nobody has signed in on this data folder yet: a new install, whose guard files start on.
    An install that was in use keeps guard files off until an admin turns them on."""
    from backend import config

    try:
        return os.path.exists(config.initial_password_file()) or not os.path.exists(config.USERS_DB_PATH)
    except (OSError, AttributeError):
        return False


def _default_state() -> dict[str, Any]:
    return {
        "enabled": True,
        "canaries": True,
        "rename_delete_limit": 150,
        "suspicious_limit": 10,
        "frozen": False,
        "frozen_at": None,
        "reason": "",
        "source": {},
        "canary_files": {},
        "snapshots": [],
    }


# Linux inotify constants for sub-second canary tamper detection (Batch 2.3c).
_IN_NONBLOCK = 0o4000
_IN_CLOEXEC = 0o2000000
_IN_CANARY_MASK = 0x00000002 | 0x00000004 | 0x00000400 | 0x00000800  # MODIFY|ATTRIB|DELETE_SELF|MOVE_SELF


def _private_folders() -> list[str]:
    """Each person's private folder (B8): their SMB share is that folder alone, so a guard file at the
    top of the homes folder was never reached by what encrypts their files."""
    from backend import places

    homes = places.homes_root()
    try:
        with os.scandir(homes) as it:
            return [e.path for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")]
    except OSError:
        return []


class _CanaryInotify:
    """Zero-dependency Linux inotify watcher for placed canary files (graceful no-op elsewhere)."""

    def __init__(self) -> None:
        self._libc: Any = None
        self.fd: int = -1
        self._watches: dict[str, int] = {}
        try:
            libc = ctypes.CDLL("libc.so.6", use_errno=True)
            libc.inotify_init1.argtypes = [ctypes.c_int]
            libc.inotify_init1.restype = ctypes.c_int
            libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
            libc.inotify_add_watch.restype = ctypes.c_int
            libc.inotify_rm_watch.argtypes = [ctypes.c_int, ctypes.c_int]
            libc.inotify_rm_watch.restype = ctypes.c_int
            fd = int(libc.inotify_init1(_IN_NONBLOCK | _IN_CLOEXEC))
            if fd >= 0:
                self._libc = libc
                self.fd = fd
        except (OSError, AttributeError):
            self.fd = -1

    def sync_paths(self, paths: list[str], *, skip_path: Any = None) -> int:
        if self.fd < 0 or self._libc is None:
            return 0
        wanted = set(paths)
        for old in list(self._watches):
            if old not in wanted:
                wd = self._watches.pop(old)
                try:
                    self._libc.inotify_rm_watch(self.fd, wd)
                except OSError:
                    logger.debug("ransomware_guard: inotify_rm_watch failed", exc_info=True)
        for p in paths:
            if p in self._watches:
                continue
            if skip_path is not None and skip_path(p):
                continue
            wd = int(self._libc.inotify_add_watch(self.fd, os.fsencode(p), _IN_CANARY_MASK))
            if wd >= 0:
                self._watches[p] = wd
        return len(self._watches)

    def wait_for_event(self, timeout: float) -> bool:
        if self.fd < 0 or not self._watches:
            return False
        try:
            ready, _, _ = select.select([self.fd], [], [], max(0.0, timeout))
        except (OSError, ValueError):
            return False
        if not ready:
            return False
        try:
            data = os.read(self.fd, 4096)
            return bool(data)
        except BlockingIOError:
            return False
        except OSError:
            return False

    def close(self) -> None:
        if self.fd >= 0:
            try:
                os.close(self.fd)
            except OSError:
                logger.debug("ransomware_guard: inotify close failed", exc_info=True)
            self.fd = -1
            self._watches.clear()


class RansomwareGuard:
    def __init__(self, state_file: str = STATE_FILE, react=None):
        self.state_file = state_file
        self._lock = threading.Lock()
        self._events: dict[str, deque] = {}
        self._suspicious: dict[str, deque] = {}
        self._react = react or self._lockdown
        self._watch_mode = "poll"
        self._first_load = False
        self.state = self._load()
        if self._first_load:  # the choice for this install is written down once
            self._save()

    # --- state ---------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        st = _default_state()
        try:
            with open(self.state_file, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                st.update(saved)
        except FileNotFoundError:
            st["canaries"] = _fresh_install()
            self._first_load = True
        except (OSError, ValueError):
            logger.debug("ransomware_guard: no saved state yet", exc_info=True)
        return st

    def _save(self) -> None:
        """The guard's file is the web process's: the root service only reads it (it builds the file
        servers' settings with the freeze in them). Saved there at a fresh install's first start, it was
        root's, the web process could no longer read it, and every settings copy failed."""
        from backend import door

        if door.inside():
            logger.debug("[RansomwareGuard] The root service never writes the guard's file")
            return
        try:
            atomic_write_json(self.state_file, self.state, indent=1)
        except OSError:
            logger.warning("[RansomwareGuard] Could not save state", exc_info=True)

    def update_settings(self, **changes: Any) -> dict[str, Any]:
        with self._lock:
            for k in ("enabled", "canaries"):
                if changes.get(k) is not None:
                    self.state[k] = bool(changes[k])
            for k in ("rename_delete_limit", "suspicious_limit"):
                if changes.get(k) is not None:
                    self.state[k] = max(3, min(100000, int(changes[k])))
            self._save()
        if self.state["canaries"]:
            self.place_canaries()
        return self.status()

    def status(self) -> dict[str, Any]:
        keys = (
            "enabled",
            "canaries",
            "rename_delete_limit",
            "suspicious_limit",
            "frozen",
            "frozen_at",
            "reason",
            "source",
            "snapshots",
        )
        return {k: self.state.get(k) for k in keys} | {
            "canary_count": len(self.state.get("canary_files") or {}),
            "watch_mode": self._watch_mode,
        }

    @property
    def frozen(self) -> bool:
        return bool(self.state.get("frozen"))

    # --- detection -----------------------------------------------------
    @staticmethod
    def is_suspicious_name(path: str) -> bool:
        name = os.path.basename(str(path or "").rstrip("/"))
        ext = os.path.splitext(name)[1].lower()
        return ext in RANSOM_EXTENSIONS or bool(RANSOM_NOTE_RE.search(name))

    def observe(self, kind: str, path: str, user: str = "", ip: str = "", new_path: str = "") -> bool:
        """Records one file change. Returns True when it triggered the lockdown."""
        if kind not in WRITE_KINDS or not self.state.get("enabled", True) or self.frozen:
            return False
        now = time.time()
        actor = user or ip or "unknown"
        trigger = None
        with self._lock:
            if kind in ("rename", "delete"):
                q = self._events.setdefault(actor, deque())
                q.append(now)
                while q and now - q[0] > WINDOW_S:
                    q.popleft()
                if len(q) >= int(self.state["rename_delete_limit"]):
                    trigger = f"{len(q)} renames or deletes in {WINDOW_S} seconds"
            if self.is_suspicious_name(new_path or path):
                s = self._suspicious.setdefault(actor, deque())
                s.append(now)
                while s and now - s[0] > WINDOW_S:
                    s.popleft()
                if len(s) >= int(self.state["suspicious_limit"]):
                    trigger = f"{len(s)} files renamed to ransomware extensions or ransom notes in {WINDOW_S} seconds"
            if trigger:
                self._events.pop(actor, None)
                self._suspicious.pop(actor, None)
        if trigger:
            self._react(trigger, {"user": user, "ip": ip, "example": new_path or path})
            return True
        return False

    # --- guard files ---------------------------------------------------
    @staticmethod
    def _canary_bytes() -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(
                "[Content_Types].xml",
                '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
            )
            z.writestr(
                "_rels/.rels",
                '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
            )
            z.writestr(
                "word/document.xml",
                '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Kiboto ransomware guard file. Please leave it here: if it changes, Kiboto stops all writes to protect your files.</w:t></w:r></w:p></w:body></w:document>',
            )
        return buf.getvalue()

    @staticmethod
    def protected_roots() -> list[str]:
        roots: list[str] = []
        try:
            from backend.services.samba_engine import get_samba_engine

            roots += [s.path for s in get_samba_engine().list_shares()]
        except Exception:
            logger.debug("ransomware_guard: no Samba shares", exc_info=True)
        pool = os.environ.get("POOL_PATH", "/mnt/user")
        skip = {"appdata", "system", "domains", "isos", "docker", "libvirt"}
        try:
            roots += [
                os.path.join(pool, d)
                for d in sorted(os.listdir(pool))
                if d not in skip and not d.startswith(".") and os.path.isdir(os.path.join(pool, d))
            ]
        except OSError:
            logger.debug("ransomware_guard: pool folder unreadable", exc_info=True)
        roots += _private_folders()
        return sorted({os.path.normpath(r) for r in roots if os.path.isdir(r)})

    def place_canaries(self, roots: list[str] | None = None) -> int:
        data = self._canary_bytes()
        placed = {}
        for root in roots if roots is not None else self.protected_roots():
            entry = self._place_one(root, data)
            if entry:
                placed[os.path.join(root, CANARY_NAME)] = entry
        with self._lock:
            self.state["canary_files"] = placed
            self._save()
        return len(placed)

    def place_missing(self) -> int:
        """Guard files for shares that have none yet (made since), only where the share's drive is
        known and awake: nothing is written to, or wakes, a sleeping or unknown drive."""
        if not self.state.get("canaries") or self.frozen:
            return 0
        known = dict(self.state.get("canary_files") or {})
        roots = list(self._share_roots())
        # each person's private folder too (B3-11: they got one only when the settings were saved),
        # the homes folder read only where its drive is known to be awake
        from backend import places

        if self._known_awake(places.homes_root()):
            roots += _private_folders()
        todo = [r for r in roots if os.path.join(r, CANARY_NAME) not in known]
        todo = [r for r in todo if self._known_awake(r)]
        if not todo:
            return 0
        data = self._canary_bytes()
        added = {os.path.join(r, CANARY_NAME): e for r in todo if (e := self._place_one(r, data))}
        if added:
            with self._lock:
                self.state["canary_files"] = {**(self.state.get("canary_files") or {}), **added}
                self._save()
        return len(added)

    @staticmethod
    def _share_roots() -> list[str]:
        """The shares' folders, from Kiboto's own share list (no folder is listed on a drive)."""
        try:
            from backend.services.samba_engine import get_samba_engine

            return sorted({os.path.normpath(s.path) for s in get_samba_engine().list_shares() if s.path})
        except (ImportError, OSError, RuntimeError, ValueError, AttributeError):
            logger.debug("ransomware_guard: no Samba shares", exc_info=True)
            return []

    @staticmethod
    def _known_awake(path: str) -> bool:
        try:
            from backend.services import rag_standby

            dev = rag_standby.resolve_path_backing_dev(path)
            if not dev or dev == rag_standby.UNKNOWN_BACKING_DEV:
                return False
            return not rag_standby.is_backing_disk_in_standby(dev)
        except (ImportError, OSError, RuntimeError, ValueError):
            return False

    def _place_one(self, root: str, data: bytes) -> dict[str, int] | None:
        p = os.path.join(root, CANARY_NAME)
        try:
            _rename_old_canary(root, p)
            if not os.path.lexists(p):
                _write_new(p, data)
            if not stat.S_ISREG(os.lstat(p).st_mode):
                logger.warning("[Guard] %s is not a plain file; it is not used as a guard file", p)
                return None
            # the folder's people own it, as they would a file of theirs: on Kiboto OS it was Kiboto's
            # own user's, nothing written over SMB or NFS could change it, and the guard never fired
            owned.like_folder(p)
            st = os.lstat(p)
            return {"size": st.st_size, "mtime": st.st_mtime_ns}
        except OSError:
            logger.debug("ransomware_guard: could not place %s", p, exc_info=True)
            return None

    @staticmethod
    def _on_sleeping_disk(path: str) -> bool:
        """True only when the guard file's disk is known and asleep. Checking it then could wake
        it, and a sleeping disk is not being written to. Unknown disks are still checked (PERF-7)."""
        try:
            from backend.services import rag_standby

            dev = rag_standby.resolve_path_backing_dev(path)
            if not dev or dev == rag_standby.UNKNOWN_BACKING_DEV:
                return False  # power_state.CHECK: a disk nobody can place is looked at anyway
            return rag_standby.is_backing_disk_in_standby(dev)
        except Exception:
            return False

    def _forget(self, path: str) -> None:
        with self._lock:
            files = dict(self.state.get("canary_files") or {})
            if files.pop(path, None) is not None:
                self.state["canary_files"] = files
                self._save()
        logger.info("[Guard] %s: its folder is gone, so it is no longer watched", path)

    def check_canaries(self) -> bool:
        if not self.state.get("enabled", True) or not self.state.get("canaries") or self.frozen:
            return False
        for p, seen in list((self.state.get("canary_files") or {}).items()):
            if self._on_sleeping_disk(p):
                continue
            try:
                st = os.stat(p)
                changed = st.st_size != seen["size"] or st.st_mtime_ns != seen["mtime"]
            except FileNotFoundError:
                if not os.path.isdir(os.path.dirname(p)):
                    # its folder went with it: a pool ejected, locked or not back at the start, or a
                    # person's folder put away. A share's top folder can't be deleted over the
                    # network, so that is no attack; the whole NAS froze within 30 s (B3-6). The
                    # file is placed again when the folder is back (the hourly pass).
                    self._forget(p)
                    continue
                changed = True
            except OSError:
                continue  # unreadable for now (disk asleep, share offline): not evidence
            if changed:
                self._react("a guard file was changed or deleted", {"example": p})
                return True
        return False

    # --- response ------------------------------------------------------
    def _lockdown(self, reason: str, source: dict[str, Any]) -> None:
        logger.critical("[RansomwareGuard] %s (%s). Freezing writes.", reason, source)
        frozen_at = time.time()
        with self._lock:
            self.state.update(frozen=True, frozen_at=frozen_at, reason=reason, source=source)
            self._save()
        from backend.services import restore_pins

        restore_pins.record_freeze(frozen_at)  # the copies from before now stay, past the freeze too
        _apply_share_freeze(True)
        snaps = _snapshot_pools()
        with self._lock:
            self.state["snapshots"] = snaps
            self._save()
        if source.get("ip"):
            from backend.services import ip_block

            ip_block.block(source["ip"], f"ransomware guard: {reason}", seconds=24 * 3600)
        snap_txt = ", ".join(s["name"] for s in snaps if s.get("ok")) or "no pool here supports Kiboto snapshots"
        msg = (
            f"{reason}. Writes are frozen on Kiboto shares, the file manager and WebDAV. "
            f"Source: {source.get('user') or '-'} from {source.get('ip') or '-'}. Example: {source.get('example', '-')}. "
            f"Snapshots: {snap_txt}. Check the source computer, then lift the freeze under Security."
        )
        try:
            from backend.state import add_event, event_text

            add_event("critical", f"Ransomware guard: {reason}", msg, event_text("guard_frozen", reason=reason))
        except Exception:
            logger.debug("ransomware_guard: event log unavailable", exc_info=True)
        try:
            from backend import users_db

            users_db.log_security_event(
                "ransomware.frozen",
                "critical",
                actor_username=str(source.get("user") or "") or None,
                actor_ip=str(source.get("ip") or "") or None,
                details={
                    "reason": str(reason or ""),
                    "example": str(source.get("example") or "")[:200],
                    "snapshots": sum(1 for s in snaps if s.get("ok")),
                },
            )
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            logger.debug("ransomware_guard: security audit log unavailable", exc_info=True)
        try:
            from backend.services.notifications import send_notification
            from backend.state import event_text

            send_notification(
                "Kiboto stopped a possible ransomware attack",
                msg,
                level="critical",
                event_type="security",
                dedup_key="ransomware-guard",
                record=False,
                text=event_text("guard_frozen", reason=reason),
            )
        except Exception:
            logger.warning("[RansomwareGuard] Could not send the alert", exc_info=True)

    def unfreeze(self, by: str = "", *, actor_id: str | None = None, actor_ip: str | None = None) -> dict[str, Any]:
        with self._lock:
            self.state.update(frozen=False, reason="", source={}, frozen_at=None)
            self._save()
        from backend.services import restore_pins

        restore_pins.record_release()
        _apply_share_freeze(False)
        if self.state.get("canaries"):
            self.place_canaries()
        who = by or "an admin"
        try:
            from backend.state import add_event, event_text

            add_event("info", "Ransomware guard", f"Freeze lifted by {who}", event_text("guard_lifted", by=who))
        except Exception:
            logger.debug("ransomware_guard: event log unavailable", exc_info=True)
        try:
            from backend import users_db

            users_db.log_security_event(
                "ransomware.unfrozen",
                "success",
                actor_id=actor_id,
                actor_username=by or None,
                actor_ip=actor_ip,
                details={"by": who},
            )
        except (OSError, RuntimeError, ValueError, sqlite3.Error):
            logger.debug("ransomware_guard: security audit log unavailable", exc_info=True)
        return self.status()

    def run_forever(self, sleep=time.sleep) -> None:
        from backend.services.supervisor import beat

        watcher = _CanaryInotify() if sleep is time.sleep else None
        next_place = 0.0
        try:
            while True:
                beat("RansomwareGuard")
                if time.monotonic() >= next_place:
                    next_place = time.monotonic() + PLACE_EVERY_S
                    try:
                        self.place_missing()
                    except (OSError, RuntimeError, ValueError):
                        logger.debug("ransomware_guard: placing guard files failed", exc_info=True)
                try:
                    self.check_canaries()
                except Exception:
                    logger.debug("ransomware_guard: canary check failed", exc_info=True)
                if watcher is not None and watcher.fd >= 0 and self.state.get("canaries") and not self.frozen:
                    paths = list((self.state.get("canary_files") or {}).keys())
                    watched = watcher.sync_paths(paths, skip_path=self._on_sleeping_disk)
                    self._watch_mode = "inotify" if watched > 0 else "poll"
                    if watched > 0:
                        watcher.wait_for_event(30.0)
                        continue
                self._watch_mode = "poll"
                sleep(30)
        finally:
            if watcher is not None:
                watcher.close()


def _apply_share_freeze(frozen: bool) -> None:
    try:
        from backend.services.samba_engine import get_samba_engine

        eng = get_samba_engine()
        eng.generate_and_save_conf()
        eng.reload_service(close_sessions=frozen)
    except Exception:
        logger.debug("ransomware_guard: Samba not managed here", exc_info=True)
    try:
        from backend.services.nfs_engine import get_nfs_engine

        get_nfs_engine().apply_exports()  # exports become read-only while frozen
    except Exception:
        logger.debug("ransomware_guard: NFS not managed here", exc_info=True)
    try:
        from backend.services.webdav_engine import get_webdav_engine

        dav = get_webdav_engine()
        if dav.is_running():
            dav.restart()  # restarts read-only while frozen, writable again after
    except Exception:
        logger.debug("ransomware_guard: WebDAV not running", exc_info=True)
    _freeze_sftp(frozen)


def _freeze_sftp(frozen: bool) -> None:
    """SFTP has no read-only mode: it stops while writes are frozen, whether it is a helper container
    or (on Kiboto OS) a service of the machine, and comes back after if it was on. Its setting stays."""
    try:
        from backend.services.sftp_engine import get_sftp_engine

        eng = get_sftp_engine()
        if frozen:
            eng.pause()
        else:
            eng.resume()
    except Exception:
        logger.warning("[RansomwareGuard] SFTP could not be %s", "stopped" if frozen else "started", exc_info=True)


def frozen_on_disk(state_file: str = "") -> bool:
    """Whether writes are frozen, read from the guard's file each time: for the root service, whose
    own guard object read the file once and never saw a freeze after that (replication pruned on).
    Read safely, and never written from there."""
    from backend.fsutil import read_small_file

    raw = read_small_file(state_file or STATE_FILE)
    try:
        return bool(raw) and bool((json.loads(raw) or {}).get("frozen"))
    except (ValueError, AttributeError):
        return False


def writes_frozen() -> bool:
    """True while the guard has frozen writes on every share (M4, SEC-6). In the root service read
    from the file each time (frozen_on_disk): the web process's guard writes it."""
    from backend import door

    if door.inside():
        return frozen_on_disk()
    try:
        return get_guard().frozen
    except Exception:
        logger.debug("ransomware_guard: state unavailable", exc_info=True)
        return False


def _snapshot_made(res: dict[str, Any]) -> bool:
    return res.get("status") in ("created", "ok") or res.get("success") is True


def _take_locked(pal: Any, pool_id: str, share: str, name: str) -> dict[str, Any]:
    try:  # locked for a week, so whoever triggered the guard can't delete them (Batch 6)
        return pal.create_snapshot(pool_id, share, name, readonly=True, worm_mode="governance", retention_days=7)
    except TypeError:  # an adapter without retention locks
        return pal.create_snapshot(pool_id, share, name, readonly=True)


def _snapshot_pools() -> list[dict[str, Any]]:
    """A snapshot of every shared folder on a pool that keeps snapshots. Each share is a dataset or
    subvolume of its own, so a snapshot of the pool's top would hold none of them (and the empty
    folder name it was given was refused, every time); named like the share's own snapshots, so
    each shows in that share's list to restore from. Where the platform cannot say which pool a share
    is on, the pools are snapshotted as before."""
    out: list[dict[str, Any]] = []
    try:
        from backend.hardware.pal_storage import get_storage_platform

        pal = get_storage_platform()
        from backend.hardware.pal import truenas_api

        if pal.get_capabilities().is_observer_mode and not truenas_api.configured():
            return out
        stamp = time.strftime("%Y%m%d-%H%M%S")
        kept = {p.id: p.fs_type for p in pal.list_pools() if p.fs_type in ("btrfs", "zfs")}
        if not kept:
            return out
        where = getattr(pal, "snapshot_pool_of", None)
        shares = [s.name for s in pal.list_shares()] if callable(where) else []
        first = next(iter(kept))
        for share in shares:
            pool_id = (
                str((where(share) if callable(where) else "") or "") or first
            )  # "" is the main storage folder: the first pool
            if pool_id not in kept:
                continue  # on a pool that keeps no snapshots (ext4)
            out.append(_one(pal, pool_id, share, f"{share}@ransomware-guard-{stamp}"))
        if not shares:
            for pool_id in kept:
                out.append(_one(pal, pool_id, "", f"ransomware-guard-{stamp}"))
    except Exception:
        logger.warning("[RansomwareGuard] Snapshot step failed", exc_info=True)
    return out


def _one(pal: Any, pool_id: str, share: str, name: str) -> dict[str, Any]:
    row: dict[str, Any] = {"pool": pool_id, "share": share, "name": name}
    try:
        res = _take_locked(pal, pool_id, share, name) or {}
        row["ok"] = _snapshot_made(res)
        if not row["ok"]:
            row["error"] = str(res.get("output") or res.get("error") or res.get("message") or "not made")[:200]
    except Exception as e:
        row.update(ok=False, error=str(e)[:200])
    return row


_GUARD: RansomwareGuard | None = None


def get_guard() -> RansomwareGuard:
    global _GUARD
    if _GUARD is None:
        _GUARD = RansomwareGuard()
    return _GUARD


def guard_daemon() -> None:
    get_guard().run_forever()
