"""Live folders (ADR 0019): a File Explorer window that shows a folder hears when it changes.

A window asks to follow its folder after it listed it on an awake disk. Kiboto then holds one
inotify watch on that folder (shared by every window that shows it) for as long as a window keeps
asking: each request is a lease of LEASE_SECS, renewed by the window while it stays open, so a
closed browser tab gives its watch back by itself. A change is told to the people whose windows
follow the folder, as `dir_changed` on /api/fs/transfers/stream, at most once per DEBOUNCE_SECS
(MAX_DELAY_SECS while files keep changing). Each event says whether the folder's disk is asleep
now: the window then shows "This folder changed. Refresh" rather than reading the folder again.

An inotify watch is held in the kernel and reads nothing from the disk. Watches are capped per
machine (MACHINE_CAP, lower when the kernel allows few) and per person (PERSON_CAP windows).
Outside Linux, or when inotify cannot be opened, nothing is watched and windows stay as they were.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import select
import struct
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from backend.config import logger

LEASE_SECS = 90.0  # a window renews its watch every 30 seconds
DEBOUNCE_SECS = 0.5  # quiet time after the last change before windows are told
MAX_DELAY_SECS = 2.0  # while files keep changing (a long copy), windows are told this often
MACHINE_CAP = 256  # folders watched at once on the machine
PERSON_CAP = 16  # windows one person may have follow folders at once
UNRAID_SHARES = "/mnt/user/"  # Unraid's shared folders (shfs): the mover's moves are not seen

# inotify(7)
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_MOVED_FROM = 0x00000040
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_UNMOUNT = 0x00002000
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
IN_ONLYDIR = 0x01000000
WATCH_MASK = (
    IN_ATTRIB
    | IN_CLOSE_WRITE
    | IN_MOVED_FROM
    | IN_MOVED_TO
    | IN_CREATE
    | IN_DELETE
    | IN_DELETE_SELF
    | IN_MOVE_SELF
    | IN_ONLYDIR
)
_GONE = IN_IGNORED | IN_DELETE_SELF | IN_MOVE_SELF | IN_UNMOUNT
_EVENT = struct.Struct("iIII")  # wd, mask, cookie, len (then len bytes of name)
_IN_NONBLOCK = 0o4000
_IN_CLOEXEC = 0o2000000


class WatchBackend(Protocol):
    def add(self, path: str) -> int | None: ...
    def remove(self, wd: int) -> None: ...
    def read(self, timeout: float) -> list[tuple[int, int]]: ...
    def close(self) -> None: ...


def parse_events(data: bytes) -> list[tuple[int, int]]:
    """(wd, mask) of each event in a buffer read from an inotify descriptor."""
    out = []
    pos = 0
    while pos + _EVENT.size <= len(data):
        wd, mask, _cookie, length = _EVENT.unpack_from(data, pos)
        out.append((wd, mask))
        pos += _EVENT.size + length
    return out


class Inotify:
    """The kernel's inotify through libc, without a library. Raises OSError where there is none.
    mask: the events each watch hears (music-5 asks for its own); last_errno: why the last add failed."""

    def __init__(self, mask: int = WATCH_MASK) -> None:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.inotify_init1.argtypes = [ctypes.c_int]
        libc.inotify_init1.restype = ctypes.c_int
        libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        libc.inotify_add_watch.restype = ctypes.c_int
        libc.inotify_rm_watch.argtypes = [ctypes.c_int, ctypes.c_int]
        libc.inotify_rm_watch.restype = ctypes.c_int
        fd = int(libc.inotify_init1(_IN_NONBLOCK | _IN_CLOEXEC))
        if fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1 failed")
        self._libc = libc
        self.fd = fd
        self.mask = mask
        self.last_errno = 0

    def add(self, path: str) -> int | None:
        wd = int(self._libc.inotify_add_watch(self.fd, os.fsencode(path), self.mask))
        if wd < 0:
            self.last_errno = ctypes.get_errno()
            logger.debug("live folders: no watch on %s (errno %s)", path, self.last_errno)
            return None
        return wd

    def remove(self, wd: int) -> None:
        self._libc.inotify_rm_watch(self.fd, wd)

    def read(self, timeout: float) -> list[tuple[int, int]]:
        try:
            ready, _, _ = select.select([self.fd], [], [], max(0.0, timeout))
            if not ready:
                return []
            return parse_events(os.read(self.fd, 64 * 1024))
        except (BlockingIOError, InterruptedError):
            return []

    def close(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self.fd)


def machine_cap(proc: str = "/proc/sys/fs/inotify/max_user_watches") -> int:
    """MACHINE_CAP, or a quarter of what the kernel allows when that is less (other programs,
    such as media servers and sync tools, need theirs)."""
    try:
        with open(proc, encoding="ascii") as fh:
            allowed = int(fh.read().strip() or 0)
    except (OSError, ValueError):
        return MACHINE_CAP
    return max(16, min(MACHINE_CAP, allowed // 4)) if allowed > 0 else MACHINE_CAP


def disk_asleep(path: str) -> bool:
    """Whether the folder's disk is in standby, asked without waking it."""
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(path))
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.debug("live folders: standby check failed for %s", path, exc_info=True)
        return False


def tell_windows(dirs: list[str], people: list[str], asleep: bool) -> None:
    """Sends `dir_changed` to these people's File Explorer windows. On an awake disk the server's
    kept listing goes first, so the windows' reload reads the folder as it is now."""
    from backend.services import listing_cache
    from backend.services.fs_transfer import transfer_manager

    if not asleep:
        listing_cache.invalidate(dirs)
    transfer_manager.notify_live(dirs, people, asleep)


def note_for(path: str) -> str | None:
    """A note the window shows beside the switch: on Unraid's shared folders, files the mover
    moves between the cache and the array (and changes made on a disk's own folder) are not seen."""
    return "unraid_mover" if (path.rstrip("/") + "/").startswith(UNRAID_SHARES) else None


class LiveFolders:
    """Leases (person, window) -> folder, one watch per folder, debounced change events."""

    def __init__(
        self,
        backend_factory: Callable[[], WatchBackend] = Inotify,
        emit: Callable[[list[str], list[str], bool], None] = tell_windows,
        asleep: Callable[[str], bool] = disk_asleep,
        clock: Callable[[], float] = time.monotonic,
        threaded: bool = True,
    ) -> None:
        self._factory = backend_factory
        self._emit = emit
        self._asleep = asleep
        self._clock = clock
        self._threaded = threaded
        self._lock = threading.RLock()
        self._backend: WatchBackend | None = None
        self._unsupported = False
        self._subs: dict[tuple[str, str], tuple[str, float]] = {}  # (person, window) -> (folder, until)
        self._wd: dict[str, int] = {}  # folder -> watch
        self._path_of: dict[int, str] = {}
        self._pending: dict[str, tuple[float, float]] = {}  # folder -> (first change, last change)
        self._thread: threading.Thread | None = None
        self.cap = machine_cap()

    # --- leases ---------------------------------------------------------------------------

    def watch(self, person: str, window: str, path: str) -> dict[str, Any]:
        """Follows `path` for this window (in place of what it followed); renews the lease."""
        person = (person or "").lower()
        with self._lock:
            now = self._clock()
            self._expire(now)
            key = (person, window)
            mine = sum(1 for (p, w) in self._subs if p == person and w != window)
            if key not in self._subs and mine >= PERSON_CAP:
                return {"live": False, "reason": "person_cap"}
            if path not in self._wd:
                refused = self._add_watch(path)
                if refused:
                    return {"live": False, "reason": refused}
            old = self._subs.get(key)
            self._subs[key] = (path, now + LEASE_SECS)
            if old and old[0] != path:
                self._drop_if_unused(old[0])
            self._ensure_thread()
        return {"live": True, "reason": None, "note": note_for(path), "lease": LEASE_SECS}

    def unwatch(self, person: str, window: str) -> bool:
        with self._lock:
            old = self._subs.pop(((person or "").lower(), window), None)
            if old:
                self._drop_if_unused(old[0])
            return old is not None

    def status(self, person: str) -> dict[str, Any]:
        person = (person or "").lower()
        with self._lock:
            self._expire(self._clock())
            return {
                "supported": not self._unsupported,
                "watches": len(self._wd),
                "cap": self.cap,
                "per_person": PERSON_CAP,
                "mine": sum(1 for (p, _w) in self._subs if p == person),
                "lease": LEASE_SECS,
            }

    def _add_watch(self, path: str) -> str | None:
        """Starts watching; the reason when it can't."""
        if len(self._wd) >= self.cap:
            return "machine_cap"
        backend = self._open()
        if backend is None:
            return "unsupported"
        wd = backend.add(path)
        if wd is None:
            return "failed"
        self._wd[path] = wd
        self._path_of[wd] = path
        return None

    def _open(self) -> WatchBackend | None:
        if self._backend is None and not self._unsupported:
            try:
                self._backend = self._factory()
            except (OSError, AttributeError) as exc:
                logger.info("live folders: inotify is not available here (%s)", exc)
                self._unsupported = True
        return self._backend

    def _drop_if_unused(self, path: str) -> None:
        if any(p == path for (p, _until) in self._subs.values()):
            return
        wd = self._wd.pop(path, None)
        self._pending.pop(path, None)
        if wd is None:
            return
        self._path_of.pop(wd, None)
        if self._backend is not None:
            try:
                self._backend.remove(wd)
            except OSError:
                logger.debug("live folders: removing the watch on %s failed", path, exc_info=True)

    def _expire(self, now: float) -> None:
        gone = [k for k, (_p, until) in self._subs.items() if until <= now]
        for key in gone:
            path = self._subs.pop(key)[0]
            self._drop_if_unused(path)

    # --- events ---------------------------------------------------------------------------

    def take(self, events: list[tuple[int, int]]) -> None:
        """Notes the folders that changed (wd -1 with an overflow: every folder may have)."""
        with self._lock:
            now = self._clock()
            for wd, mask in events:
                if mask & IN_Q_OVERFLOW:
                    for path in self._wd:
                        self._note(path, now)
                    continue
                path = self._path_of.get(wd)
                if path is None:
                    continue
                self._note(path, now)
                if mask & IN_IGNORED:  # the kernel dropped it (folder deleted or unmounted)
                    self._wd.pop(path, None)
                    self._path_of.pop(wd, None)
                elif mask & _GONE:
                    self._drop_watch_only(path)

    def _drop_watch_only(self, path: str) -> None:
        wd = self._wd.pop(path, None)
        if wd is not None:
            self._path_of.pop(wd, None)
            if self._backend is not None:
                with contextlib.suppress(OSError):
                    self._backend.remove(wd)

    def _note(self, path: str, now: float) -> None:
        first = self._pending.get(path, (now, now))[0]
        self._pending[path] = (first, now)

    def flush(self) -> list[str]:
        """Tells the windows about folders that have been quiet long enough (or waited too long)."""
        with self._lock:
            now = self._clock()
            due = [
                p
                for p, (first, last) in self._pending.items()
                if now - last >= DEBOUNCE_SECS or now - first >= MAX_DELAY_SECS
            ]
            sends = []
            for path in due:
                self._pending.pop(path, None)
                people = sorted({p for (p, _w), (f, _u) in self._subs.items() if f == path})
                if people:
                    sends.append((path, people))
        for path, people in sends:  # outside the lock: the standby check and the queue
            try:
                self._emit([path], people, self._asleep(path))
            except (RuntimeError, OSError, ValueError):
                logger.debug("live folders: telling the windows failed", exc_info=True)
        return [p for p, _ in sends]

    def pump(self, timeout: float = 0.25) -> bool:
        """One round of the reader: events, due flushes, expired leases. False once idle."""
        backend = self._backend
        if backend is not None and self._wd:
            try:
                self.take(backend.read(timeout))
            except OSError:
                logger.debug("live folders: reading events failed", exc_info=True)
        self.flush()
        with self._lock:
            self._expire(self._clock())
            if self._wd or self._pending:
                return True
            if self._backend is not None:
                self._backend.close()
                self._backend = None
            return False

    def _ensure_thread(self) -> None:
        if not self._threaded or (self._thread is not None and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self._run, name="live-folders", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            if not self.pump():
                with self._lock:
                    if not self._wd and not self._pending:
                        self._thread = None
                        return
            if not self._wd:
                time.sleep(0.25)


LIVE = LiveFolders()
