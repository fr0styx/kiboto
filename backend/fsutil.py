"""
Filesystem helpers: crash-safe JSON persistence and path containment checks.
"""

import contextlib
import errno
import functools
import glob
import json
import logging
import os
import secrets
import stat
import struct
import tempfile
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable, Iterable
from typing import Any

from backend import held_files, legacy_names

Stamp = tuple[int, int, int]
# Every save, including a one-off preview or backup manifest, updates the cache. Bound
# both the number of paths (including missing files) and the bytes of JSON on disk.
# The stamp already has that size, so no second encoding or file access is needed.
_JSON_CACHE_MAX_PATHS = 256
_JSON_CACHE_MAX_BYTES = 4 * 1024 * 1024
_JSON_CACHE: OrderedDict[str, tuple[Stamp | None, Any, float]] = OrderedDict()
_JSON_CACHE_BYTES = 0
_JSON_CACHE_LOCK = threading.Lock()


def file_stamp(path: str) -> Stamp:
    """What tells one state of a file from the next: its change time, size and file number together.
    The time alone is not enough. On Linux before 6.13 it moves only every few milliseconds, so a
    file saved twice in quick succession keeps one time, and a cache that goes by the time serves
    the older content. A file written by atomic_write_json is a new file each time, with a new
    number. Raises OSError as os.stat does."""
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size, st.st_ino


# Settings files the app writes itself: atomic_write_json refreshes the cached copy, so hot
# loops only need to look at the file now and then for edits made outside the app. On hosts
# where the data folder is a FUSE mount (Unraid's /mnt/user) every look blocks (PERF-5).
SETTINGS_RECHECK_SECS = 30.0


def clear_json_cache() -> None:
    global _JSON_CACHE_BYTES
    with _JSON_CACHE_LOCK:
        _JSON_CACHE.clear()
        _JSON_CACHE_BYTES = 0


def _forget_json(path: str) -> None:
    """Called with the cache lock held."""
    global _JSON_CACHE_BYTES
    old = _JSON_CACHE.pop(path, None)
    if old and old[0] is not None:
        _JSON_CACHE_BYTES -= old[0][1]


def _cache_json(path: str, stamp: Stamp | None, data: Any, now: float) -> None:
    global _JSON_CACHE_BYTES
    size = stamp[1] if stamp is not None else 0
    with _JSON_CACHE_LOCK:
        _forget_json(path)
        if size > _JSON_CACHE_MAX_BYTES:
            return  # never leave the previous, smaller value behind
        _JSON_CACHE[path] = (stamp, data, now)
        _JSON_CACHE_BYTES += size
        while len(_JSON_CACHE) > _JSON_CACHE_MAX_PATHS or _JSON_CACHE_BYTES > _JSON_CACHE_MAX_BYTES:
            _forget_json(next(iter(_JSON_CACHE)))


def _fsync_dir(directory: str) -> None:
    try:
        dfd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        logger.debug("fsutil: folder sync failed for %r", directory, exc_info=True)  # %r: no forged log lines
    finally:
        os.close(dfd)


def sync_new(path: str) -> None:
    """A new file on the drive before anything saved names it: its bytes, its name in its folder and
    the names of the two folders above, which may be new too. Raises when its bytes can't be written.
    ZFS makes what was synced just before a power cut again without the umask, open to everyone: the
    modes of the file and its folder are set once more, which it keeps."""
    folder = os.path.dirname(os.path.abspath(path))
    with contextlib.suppress(PermissionError):  # a folder of someone else's was there before
        os.chmod(folder, stat.S_IMODE(os.stat(folder).st_mode))
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fchmod(fd, stat.S_IMODE(os.fstat(fd).st_mode))
        os.fsync(fd)
    finally:
        os.close(fd)
    for _ in range(3):
        _fsync_dir(folder)
        folder = os.path.dirname(folder)


# Who a file this process writes belongs to: (uid, gid), or None to keep it the writer's. The host door
# sets it at its start (web_user.data_file_owner): a file root writes in Kiboto's data folder is the
# web process's, which could otherwise no longer read it (ADR 0006). None everywhere else.
NEW_FILE_OWNER: Callable[[str], tuple[int, int] | None] | None = None


def _hand_over(fd: int, path: str) -> None:
    """The new file or folder open as `fd` given to the owner NEW_FILE_OWNER names for `path`, before it
    takes the name: never by its own name, where the folder's owner could lay a link meanwhile. One that
    can't be handed over stays the writer's (said in the log)."""
    owner = NEW_FILE_OWNER(path) if NEW_FILE_OWNER else None
    if not owner:
        return
    try:
        os.fchown(fd, *owner)
    except OSError as e:
        safe_path = str(path).replace("\r", "\\r").replace("\n", "\\n")
        logger.warning("fsutil: %r stays its writer's: %s", safe_path, e)


def _umask() -> int:
    """This process's umask, read without changing it (other threads make files meanwhile). 0 where it
    can't be read: the kernel takes it off in any case."""
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as f:
            return next((int(line.split()[1], 8) for line in f if line.startswith("Umask:")), 0)
    except (OSError, ValueError, IndexError):
        return 0


def _default_acl(folder: str | int) -> bytes | None:
    """The access list `folder` hands to what is made in it; b"" without one, None when unknown."""
    if not hasattr(os, "getxattr"):
        return b""
    try:
        return os.getxattr(folder, "system.posix_acl_default")
    except OSError as e:
        return b"" if e.errno in (errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP) else None


def settled_mode(folder: str | int, mode: int) -> int:
    """The mode something made in `folder` with `mode` ends up with: the umask, or the folder's
    default access list, already taken off. Asked for from the start, because ZFS notes a new file or
    folder with the mode it was asked for, and makes it again with that one after a power cut
    (OpenZFS issue 19958, in every release up to 2.4.5). A mode set afterwards is kept only when the
    same file is synced or renamed after it. Never more than `mode`, and the kernel still takes off
    what it takes off: nothing gets wider by it."""
    raw = _default_acl(folder)
    if raw is None:
        return mode
    if not raw:
        return mode & ~_umask()
    perms = {}
    for tag, perm, _who in struct.iter_unpack("<HHI", raw[4 : 4 + (len(raw) - 4) // 8 * 8]):
        perms.setdefault(tag, perm & 7)  # 1 the owner, 4 the group, 0x10 the mask, 0x20 everyone else
    if not {1, 4, 0x20} <= perms.keys():
        return mode
    return mode & (0o7000 | perms[1] << 6 | perms.get(0x10, perms[4]) << 3 | perms[0x20])


def new_file(path: str, flags: int) -> int:
    """For open(..., opener=new_file): a file that takes its mode from the umask or its folder's
    access list, as open() alone makes it, with the mode settled from the start (settled_mode)."""
    return os.open(path, flags, settled_mode(os.path.dirname(path) or ".", 0o666))


def new_folders(path: str, mode: int = 0o777) -> None:
    """os.makedirs(path, mode, exist_ok=True), each folder's mode settled from the start (settled_mode)."""
    above, name = os.path.split(path.rstrip("/") or "/")
    if above and not os.path.exists(above):
        new_folders(above)
    if name == os.curdir:
        return
    try:
        os.mkdir(path, settled_mode(above or ".", mode))
    except OSError:
        if not os.path.isdir(path):
            raise


def make_dirs(path: str, mode: int = 0o777) -> None:
    """new_folders(path), each folder it made given to the owner NEW_FILE_OWNER names
    (the host door: the web user's, in its data folder). Samba's folder made by the door at a fresh
    install's first start was root's, and the restore applied at the next start could not write it."""
    held = _web_users(path)
    if held:
        os.close(held_files.open_folder(held[0], held[1], _given(held[0]), lambda fd: settled_mode(fd, mode)))
        return
    made, top = [], os.path.abspath(path)
    while not os.path.isdir(top):
        made.append(top)
        parent = os.path.dirname(top)
        if parent == top:
            break
        top = parent
    new_folders(path, mode)
    for folder in reversed(made) if NEW_FILE_OWNER else ():
        try:
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError as e:
            logger.warning("fsutil: a new folder stays its writer's: %s", e.strerror)
            continue
        try:
            _hand_over(fd, folder)
        finally:
            os.close(fd)


def _web_users(path: str) -> tuple[str, str] | None:
    """(the data folder, the way from there to `path`) when the host door writes in it for the web user, who
    can lay a link anywhere in it at any moment (held_files). None everywhere else."""
    if NEW_FILE_OWNER is None:
        return None
    from backend import config

    rest = held_files.rest_of(path, config.DATA_DIR)
    return (config.DATA_DIR, rest) if rest else None


def _given(top: str) -> held_files.Hand:
    """For held_files: each file and folder made in `top` goes to the owner NEW_FILE_OWNER names for it."""
    return lambda fd, way: _hand_over(fd, os.path.join(top, way))


def _write_held(top: str, rel: str, raw: bytes, mode: int, hand: held_files.Hand, heal: bool = False) -> Stamp:
    """`raw` as the file `rel` in `top`, each folder on the way held open. `heal`: the file's folder is handed
    over too when an earlier version left it root's."""
    folder, name = os.path.split(rel)
    made_parent = False

    def give_new(fd: int, way: str) -> None:
        nonlocal made_parent
        hand(fd, way)
        if way == folder:
            made_parent = True

    dfd = held_files.open_folder(top, folder, give_new, lambda fd: settled_mode(fd, 0o777))
    try:
        if heal and folder and not made_parent and os.fstat(dfd).st_uid == 0:
            hand(dfd, folder)
        st = held_files.write(dfd, name, raw, mode, lambda fd: hand(fd, rel))
    finally:
        os.close(dfd)
    return st.st_mtime_ns, st.st_size, st.st_ino


def _write_json_held(
    path: str, way: tuple[str, str], data: Any, indent: int | None, hand: held_files.Hand, heal: bool = False
) -> None:
    raw = json.dumps(data, indent=indent).encode()
    with locked_json(path):
        _cache_json(path, _write_held(*way, raw, 0o600, hand, heal), data, time.time())


def others_folder(folder: str) -> tuple[int, int] | None:
    """The owner of a folder that is not root's, when this process is root; None otherwise: there is nobody
    to hand anything to then, and nobody else who could change what is in it."""
    if os.geteuid() != 0:
        return None
    try:
        st = os.stat(folder)
    except OSError:
        return None
    return None if st.st_uid == 0 else (st.st_uid, st.st_gid)


def write_data_json(data_dir: str, rel: str, data: Any, indent: int | None = None) -> None:
    """atomic_write_json for root's own programs (at the start of the machine, at an update) as well as the
    host door and the web process: a file in Kiboto's data folder that whoever owns the folder reads. Root
    writes it in folders held open and hands it, and what it had to make, to that owner."""
    owner = others_folder(data_dir)
    if owner is None:
        atomic_write_json(os.path.join(data_dir, rel), data, indent=indent)
        return
    uid, gid = owner

    def hand(fd: int, way: str) -> None:
        try:
            os.fchown(fd, uid, gid)
        except OSError as e:
            logger.warning("fsutil: %r could not be given to the data folder's owner: %s", way, e)

    _write_json_held(os.path.join(data_dir, rel), (data_dir, rel), data, indent, hand, heal=True)


def read_data_file(data_dir: str, rel: str, limit: int) -> bytes:
    """A plain file in Kiboto's data folder, never a link. When root reads it there while the folder is
    somebody else's, no link anywhere on the way is followed either. OSError when it can't be opened, ValueError when it is no plain file or over `limit`;
    a pipe in its place holds nobody up."""
    if others_folder(data_dir) is None:
        flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC
        return held_files.read_open(os.open(os.path.join(data_dir, rel), flags), limit)
    folder, name = os.path.split(rel)
    dfd = held_files.open_folder(data_dir, folder)
    try:
        return held_files.read(dfd, name, limit)
    finally:
        os.close(dfd)


def atomic_write_json(path: str, data: Any, indent: int | None = None) -> None:
    """Write JSON to `path` atomically (temp file + fsync + os.replace).

    A crash or power loss mid-write leaves either the old file or the new
    file intact — never a truncated/corrupt one. The file is readable by its
    owner only (0600), which suits settings that hold secrets.
    """
    if os.path.abspath(path) in _UNREADABLE and os.path.exists(path):
        try:
            with open(path) as f:
                f.read(1)
            _UNREADABLE.discard(os.path.abspath(path))
        except OSError as e:
            # its settings are still in there: never replace a file just because it couldn't be read
            raise OSError(f"{os.path.basename(path)} could not be read, so it was not overwritten: {e}") from e
    held = _web_users(path)
    if held:
        _write_json_held(path, held, data, indent, _given(held[0]))
        return
    directory = os.path.dirname(os.path.abspath(path)) or "."
    make_dirs(directory)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent)
            f.flush()
            _hand_over(f.fileno(), path)
            os.fsync(f.fileno())
        # Publish the new file and its cached value together. Only this path waits on I/O.
        with locked_json(path):
            os.replace(tmp_path, path)
            _fsync_dir(directory)  # the rename itself survives a power cut (NARC-7)
            try:
                _cache_json(path, file_stamp(path), data, time.time())
            except OSError:
                with _JSON_CACHE_LOCK:
                    _forget_json(path)  # read from the file next time
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_path)
        raise


# Holders and waiters keep the lock alive. One-off paths disappear with their last user.
_JSON_LOCKS: weakref.WeakValueDictionary[str, threading.RLock] = weakref.WeakValueDictionary()
_JSON_LOCKS_GUARD = threading.Lock()


@contextlib.contextmanager
def locked_json(path: str):
    """Hold this file's lock for a read-modify-write, so two writers can't undo each other (ARC-2).

    Re-entrant: a locked function may call another that locks the same file."""
    key = os.path.abspath(path)
    with _JSON_LOCKS_GUARD:
        lock = _JSON_LOCKS.setdefault(key, threading.RLock())
    with lock:
        yield


def json_locked(path_of):
    """Decorator: holds the lock of the file `path_of(*args, **kwargs)` names for the whole call.
    `path_of` runs at call time, so a path a test or a setting changes is honoured."""

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            with locked_json(path_of(*args, **kwargs)):
                return fn(*args, **kwargs)

        return wrapper

    return deco


def atomic_write_text(path: str, text: str, mode: int = 0o600) -> None:
    """Write text to `path` atomically (temp file + fsync + os.replace): a crash mid-write leaves
    the old file or the new one, never half of it (REL-22)."""
    held = _web_users(path)
    if held:
        _write_held(*held, text.encode(), mode, _given(held[0]))
        return
    directory = os.path.dirname(os.path.abspath(path)) or "."
    make_dirs(directory)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fchmod(f.fileno(), mode)
            _hand_over(f.fileno(), path)
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


def read_small_file(path: str, limit: int = 1 << 20) -> bytes | None:
    """A small plain file's bytes, read the way root reads a file another user could swap: never
    through a link, never blocking on a FIFO, nothing but a regular file, at most `limit` bytes
    (a link to /dev/zero read forever). None when it is not such a file."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, limit + 1)
        return data if len(data) <= limit else None
    except OSError:
        return None
    finally:
        os.close(fd)


def first_bytes(path: str, count: int) -> bytes | None:
    """The first bytes of a plain file of any size, read as read_small_file reads; None for anything else."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        return os.read(fd, count) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    except OSError:
        return None
    finally:
        os.close(fd)


READ_JSON_MAX = 32 * 1024 * 1024


def read_json(path: str, default: Any = None) -> Any:
    """Read JSON from `path`, returning `default` if it is missing.

    A file that exists but isn't valid JSON is renamed to `<name>.corrupt-<time>` first, so the
    next save can't overwrite what might still be recovered from it (REL-2), and the newest good
    copy from the data snapshots is put back when there is one (REL-21).

    A file that exists but can't be opened (permissions, an I/O error) is not "corrupt" and is
    not moved: it is reported, `default` is returned, and atomic_write_json refuses to replace
    it until it can be read again, so a passing problem never costs the settings (REL-21).

    In the host door (root) a file is read as one another user could swap (read_small_file): never
    through a link, never a pipe, at most READ_JSON_MAX bytes; anything else reads as `default`, and
    nothing is moved or put back."""
    from backend import door

    if door.inside():
        raw = read_small_file(path, READ_JSON_MAX)
        try:
            return json.loads(raw) if raw is not None else default
        except ValueError:
            return default
    try:
        with open(path) as f:
            data = json.load(f)
    except FileNotFoundError:
        return default
    except OSError as e:
        _mark_unreadable(path, e)
        return default
    except (json.JSONDecodeError, UnicodeDecodeError):
        quarantine_corrupt(path)
        if _restore(path):
            try:
                with open(path) as f:
                    return json.load(f)
            except (OSError, ValueError):
                return default
        return default
    _UNREADABLE.discard(os.path.abspath(path))
    return data


# Called with (path) after a damaged file was set aside: put a good copy back, True if done.
# backend.services.data_health adds the snapshot restore at start (fsutil can't import it).
RESTORERS: list = []
# Called with (path, error) when a settings file exists but can't be opened.
UNREADABLE_LISTENERS: list = []
_UNREADABLE: set[str] = set()


def _shown(path: str) -> str:
    """A settings file's name for the log: no line breaks, so it can't forge a log line."""
    return os.path.basename(path).replace("\r", "?").replace("\n", "?")


def _restore(path: str) -> bool:
    for restorer in list(RESTORERS):
        try:
            if restorer(path):
                return True
        except Exception:
            logger.warning("[fsutil] could not restore %s", _shown(path), exc_info=True)
    return False


def _mark_unreadable(path: str, error: OSError) -> None:
    key = os.path.abspath(path)
    first = key not in _UNREADABLE
    _UNREADABLE.add(key)
    if not first:
        return
    logger.error("[fsutil] %s exists but could not be opened: %s", _shown(path), str(error).replace("\n", " "))
    for listener in list(UNREADABLE_LISTENERS):
        try:
            listener(path, str(error))
        except Exception:
            logger.debug("fsutil: could not record the unreadable-file event", exc_info=True)


# Called with (path, dest) when a damaged settings file is set aside. backend.state adds the
# event; fsutil sits below it and must not import it (ARC-6).
CORRUPT_LISTENERS: list = []


def quarantine_corrupt(path: str) -> str | None:
    """Moves an unreadable settings file aside and records it; returns the new name."""
    dest = f"{path}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        os.replace(path, dest)
    except OSError:
        logger.warning("[fsutil] %s is unreadable and could not be moved aside", _shown(path), exc_info=True)
        return None
    logger.error("[fsutil] %s was not valid JSON; kept as %s", _shown(path), _shown(dest))
    for listener in list(CORRUPT_LISTENERS):
        try:
            listener(path, dest)
        except Exception:
            logger.debug("fsutil: could not record the damaged-file event", exc_info=True)
    return dest


def read_json_cached(path: str, default: Any = None, max_age: float = 3.0) -> Any:
    """Read JSON from `path` with in-memory caching to eliminate redundant disk I/O on hot loops."""
    with locked_json(path):
        now = time.time()
        with _JSON_CACHE_LOCK:
            cached = _JSON_CACHE.get(path)
            if cached:
                _JSON_CACHE.move_to_end(path)
        if cached and 0 <= now - cached[2] < max_age:  # below 0: the clock was set back, so look again
            return default if cached[0] is None else cached[1]
        try:
            stamp = file_stamp(path)
            data = cached[1] if cached and stamp == cached[0] else read_json(path, default)
        except FileNotFoundError:
            # Optional settings are often absent: remember it to avoid repeated stats (PERF-22).
            _cache_json(path, None, None, now)
            return default
        except (OSError, json.JSONDecodeError):
            return default
        _cache_json(path, stamp, data, now)
        return data


# --- The app's own folders (SEC-3) -------------------------------------------------------
# The data folder holds users.db, secret.key and backup credentials. On many hosts it is also
# visible inside a browse root (Unraid: /mnt/user/appdata/kiboto/data), under another
# path than DATA_DIR. A marker file with a random id finds those aliases without guessing.

logger = logging.getLogger("Kiboto")

DATA_MARKER = ".kiboto-data-id"
_PROTECTED: list[str] | None = None
_PROTECTED_LOCK = threading.Lock()


def move_to_free_name(src: str, folder: str, name: str, tries: int = 10000) -> str | None:
    """Moves the finished file `src` into `folder` as `name`, or "name (2)", "name (3)"... and
    returns where it went; None when all `tries` names are taken. Each name is claimed with an
    empty file made with O_EXCL before the file is moved onto it, so two files of one name
    arriving together never land on each other (both saw the name free, and the second replaced
    the first)."""
    stem, ext = os.path.splitext(name)
    for n in range(1, tries + 1):
        candidate = os.path.join(folder, name if n == 1 else f"{stem} ({n}){ext}")
        try:
            os.close(os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            continue
        try:
            os.replace(src, candidate)
        except OSError:
            os.unlink(candidate)  # the claim, never someone's file
            raise
        return candidate
    return None


def move_dir_to_free_name(src: str, folder: str, name: str, tries: int = 10000) -> str | None:
    """move_to_free_name for a finished folder: each name is claimed with an empty folder made by
    mkdir (which fails when the name is taken), then `src` is renamed onto it, so two copies of one
    name never land in each other. None when all `tries` names are taken."""
    for n in range(1, tries + 1):
        candidate = os.path.join(folder, name if n == 1 else f"{name} ({n})")
        try:
            os.mkdir(candidate, 0o700)
        except FileExistsError:
            continue
        try:
            os.replace(src, candidate)  # onto the empty folder just claimed
        except OSError:
            os.rmdir(candidate)  # the claim, never someone's folder
            raise
        return candidate
    return None


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def data_id(data_dir: str) -> str:
    """The data folder's own mark (made on first use): which install a folder belongs to."""
    return _data_marker(data_dir)


def _data_marker(data_dir: str) -> str:
    marker = legacy_names.moved(data_dir, DATA_MARKER, legacy_names.OLD_DATA_MARKER)
    try:
        with open(marker, encoding="utf-8") as f:
            value = f.read().strip()
        if value:
            return value
    except OSError:
        logger.debug("fsutil: no data marker yet", exc_info=True)
    value = secrets.token_hex(16)
    try:
        os.makedirs(data_dir, exist_ok=True)
        with open(marker, "w", encoding="utf-8") as f:
            f.write(value)
        return value
    except OSError:
        return ""


def _discover_protected() -> list[str]:
    import backend.config as config

    data_dir = getattr(config, "DATA_DIR", "") or ""
    if not data_dir:
        return []
    data_real = os.path.realpath(data_dir)
    found = {data_real}
    marker_id = _data_marker(data_real)
    roots = [os.path.realpath(r) for r in (getattr(config, "ALLOWED_BROWSE_ROOTS", None) or [])]
    candidates = [c for c in legacy_names.getenv("KIBOTO_DATA_HOST_PATHS", "").split(os.pathsep) if c]
    for root in roots:
        # appdata folders sit on fast storage; the share roots themselves are never listed,
        # so finding the alias doesn't wake sleeping disks
        candidates += glob.glob(os.path.join(root, "appdata", "*", "data"))
        candidates += glob.glob(os.path.join(root, "appdata", "*", "*", "data"))
        if os.path.basename(root) == "appdata":
            candidates += glob.glob(os.path.join(root, "*", "data"))
    if marker_id:
        for cand in candidates:
            try:
                with open(os.path.join(cand, DATA_MARKER), encoding="utf-8") as f:
                    if f.read().strip() == marker_id:
                        found.add(os.path.realpath(cand))
            except OSError:
                continue
    # the install folder next to the data folder (compose file, .env with secrets)
    for folder in list(found):
        parent = os.path.dirname(folder)
        if parent in ("", os.sep) or parent in roots or os.path.basename(parent) == "appdata":
            continue
        if any(os.path.exists(os.path.join(parent, n)) for n in ("docker-compose.yml", "compose.yaml", ".env")):
            found.add(parent)
    return sorted(found)


def protected_dirs() -> list[str]:
    """Canonical folders no file feature may reach: the data folder, its aliases, the install folder."""
    global _PROTECTED
    if _PROTECTED is None:
        with _PROTECTED_LOCK:
            if _PROTECTED is None:
                _PROTECTED = _discover_protected()
    return _PROTECTED


def reset_protected_dirs() -> None:
    """Forget the discovered folders (settings or tests changed DATA_DIR or the browse roots)."""
    global _PROTECTED
    with _PROTECTED_LOCK:
        _PROTECTED = None


def is_protected(path: str) -> bool:
    """True if `path` (canonical, as from resolve_within or a walk under one) is an app folder.
    String comparison only: cheap enough for every entry of a folder walk."""
    if not path:
        return False
    p = path.rstrip(os.sep) or os.sep
    return any(_inside(p, d) for d in protected_dirs())


# the part files and chunk folders of uploads still arriving (.kb-upload-: send-me-files links)
UNFINISHED_UPLOADS = (".kiboto_tmp_", ".kiboto_staging_", ".kb-upload-")


def unfinished_upload(name: str) -> bool:
    """An upload's part file or chunk folder: never counted in a folder's size or items (FM-16)."""
    return name.startswith(UNFINISHED_UPLOADS)


def left_out_of_downloads(name: str) -> bool:
    """A name a folder download never carries (SET-01): the folder's Recycle Bin, which the file list
    does not show either, and uploads that are not finished."""
    return name == ".RecycleBin" or unfinished_upload(name)


def prune_download(dirpath: str, dirnames: list[str], filenames: list[str]) -> None:
    """For os.walk over a folder that is handed out: app folders, Recycle Bins and unfinished
    uploads are dropped in place."""
    prune_protected(dirpath, dirnames)
    dirnames[:] = [n for n in dirnames if not left_out_of_downloads(n)]
    filenames[:] = [n for n in filenames if not left_out_of_downloads(n)]


def prune_protected(dirpath: str, dirnames: list[str]) -> None:
    """For os.walk: drop app folders from `dirnames` in place so the walk never enters them."""
    dirnames[:] = [n for n in dirnames if not is_protected(os.path.join(dirpath, n))]


def protected_rclone_excludes(base: str, also: Iterable[str] = ()) -> list[str]:
    """rclone filter flags hiding the app folders that lie under `base` (an rclone serve root), and
    the folders in `also` (the shared folders encrypted as a whole: encrypted_places.roots())."""
    base_real = os.path.realpath(base) if base else ""
    # the encrypted files of encrypted folders, wherever they are (NSEC-5)
    flags: list[str] = [x for n in ENCRYPTED_HIDDEN_NAMES for x in ("--exclude", f"**/{n}/**", "--exclude", f"**/{n}")]
    # and their readable files: one serve answers everyone, so a folder's own list of people can't
    # hold there; they open in Files only
    for d in (*protected_dirs(), ENCRYPTED_ROOT, *(a.rstrip(os.sep) for a in also if a.strip(os.sep))):
        if base_real and _inside(d, base_real) and d != base_real:
            rel = os.path.relpath(d, base_real).replace(os.sep, "/")
            flags += ["--exclude", f"/{rel}/**", "--exclude", f"/{rel}"]
    return flags


def safe_serve_root(path: str, pool_path: str) -> str | None:
    """The canonical folder WebDAV/SFTP may serve as an account's root, or None (SEC-20).

    It must lie inside the browse roots, must not be an app folder, and must not contain
    one: rclone's excludes for the app folders are written for the pool root only, so the
    pool root itself is the one root allowed to contain them."""
    import backend.config as config

    if not path:
        return None
    roots = [*(getattr(config, "ALLOWED_BROWSE_ROOTS", None) or []), *([pool_path] if pool_path else [])]
    real = resolve_within(path, roots)
    if real is None:
        return None
    pool_real = os.path.realpath(pool_path) if pool_path else ""
    if real != pool_real and any(_inside(d, real) for d in protected_dirs()):
        return None
    return real


ENCRYPTED_ROOT = "/mnt/encrypted"  # open encrypted folders (FEAT-13), inside the container only
ENCRYPTED_HIDDEN = ".kiboto-encrypted"  # their encrypted files, in a share
# the encrypted files and key boxes of shared folders encrypted as a whole, beside them
ENCRYPTED_SHARES_HIDDEN = ".kiboto-crypt"
# the same, in a share whose folder was not renamed yet: refused and left out alike
ENCRYPTED_HIDDEN_NAMES = (ENCRYPTED_HIDDEN, legacy_names.OLD_ENCRYPTED_HIDDEN, ENCRYPTED_SHARES_HIDDEN)


def open_encrypted() -> set[str]:
    """Mount points of the encrypted folders that are open now."""
    out: set[str] = set()
    try:
        with open("/proc/self/mounts", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) > 2 and parts[2].startswith("fuse.gocryptfs"):
                    out.add(parts[1].replace("\\040", " "))
    except OSError:
        logger.debug("fsutil: mounts unreadable", exc_info=True)
    return out


def encrypted_refused(real: str) -> bool:
    """The encrypted files themselves, and anything under /mnt/encrypted that isn't inside an open
    folder, are never reached through a path: a write there would land unencrypted in the
    container, and lost at the next update (NREL-2, NREL-3)."""
    if set(ENCRYPTED_HIDDEN_NAMES) & set(real.split(os.sep)):
        return True
    if real.startswith(ENCRYPTED_ROOT + os.sep):
        top = os.path.join(ENCRYPTED_ROOT, real[len(ENCRYPTED_ROOT) + 1 :].split(os.sep)[0])
        return top not in open_encrypted()
    return False


def is_encrypted_mount(real: str) -> bool:
    """An open encrypted folder itself: it is locked or taken off, never deleted or moved."""
    return (
        bool(real)
        and os.path.dirname(real.rstrip(os.sep)) == ENCRYPTED_ROOT
        and real.rstrip(os.sep) in open_encrypted()
    )


def in_storage(path: str) -> str | None:
    """The real path of `path` when it is inside the storage folders (the pool and the browse
    roots) and is not Kiboto's own data; None otherwise. For root's checks on paths named in files
    the web process writes (the host door)."""
    from backend import config

    roots = [
        r for r in [getattr(config, "POOL_PATH", "") or "", *(getattr(config, "ALLOWED_BROWSE_ROOTS", []) or [])] if r
    ]
    inside = resolve_within(path, roots)
    return inside if inside and inside != os.sep and not is_protected(inside) else None


def resolve_within(path: str, roots: Iterable[str] | str) -> str | None:
    """Return the canonical (symlink-resolved) path if it lies inside one of
    `roots`, otherwise None. Defeats `..` segments and symlink escapes.

    The app's own folders are refused unless the caller passed a root inside them (SEC-3)."""
    if not path or not roots:
        return None
    if isinstance(roots, (str, bytes)):
        roots = [roots]
    real = os.path.realpath(path)
    for root in roots:
        real_root = os.path.realpath(root)
        if real == real_root:
            return real_root
        # a separate prefix check on the resolved path, the shape code scanners recognise as a guard
        if not real.startswith(real_root.rstrip(os.sep) + os.sep):
            continue
        if any(_inside(real, d) and not _inside(real_root, d) for d in protected_dirs()):
            return None
        if encrypted_refused(real):
            return None
        return real
    return None


def single_name(name: str) -> str:
    """`name` when it is one file or folder name; ValueError for a /, '.', '..' or an empty name,
    which would put a snapshot or subvolume somewhere other than its own folder."""
    if not name or "/" in name or "\x00" in name or name in (".", ".."):
        raise ValueError("Use a single name, without / and not . or ..")
    return name


def no_link_below(root: str, path: str) -> bool:
    """True when `path` lies inside `root` and no path component below `root` (including `path`
    itself) is a symbolic link."""
    real_root = os.path.realpath(root)
    rel = os.path.relpath(os.path.normpath(path), os.path.normpath(root))
    if rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
        return False
    cur = real_root
    if rel != ".":
        for part in rel.split(os.sep):
            cur = os.path.join(cur, part)
            if os.path.islink(cur):
                return False
    return _inside(os.path.realpath(cur), real_root)


def held_path(fd: int, fallback: str) -> str:
    """A path to the folder held by `fd` for a program this process starts: /proc/<our pid>/fd/<fd>,
    which no rename moves (a program's own /proc/self is not ours); `fallback` where there is no /proc."""
    proc = f"/proc/{os.getpid()}/fd/{fd}"
    return proc if os.path.isdir(proc) else fallback


def child_path(parent: str, name: str) -> str:
    """parent/name for a single name (see single_name); never a path outside `parent`."""
    single_name(name)
    base = os.path.normpath(parent)
    path = os.path.normpath(os.path.join(base, name))
    if not path.startswith(base.rstrip(os.sep) + os.sep):
        raise ValueError("Use a single name, without / and not . or ..")
    return path


def root_for(path: str, roots: Iterable[str] | str) -> str | None:
    """Return the canonical root that contains `path` (already canonical): the most specific one,
    so a file on /mnt/disks/<usb> belongs to /mnt/disks, not to /mnt (NREL-13)."""
    if not path or not roots:
        return None
    if isinstance(roots, (str, bytes)):
        roots = [roots]
    best: str | None = None
    for root in roots:
        real_root = os.path.realpath(root)
        if path == real_root or path.startswith(real_root.rstrip(os.sep) + os.sep):
            if best is None or len(real_root) > len(best):
                best = real_root
    return best
