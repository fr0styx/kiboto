"""Kiboto's own music server, music-5: the library follows the Music folders as they change.

Three ways, quickest first (design batch M5):
1. The change watch. While the household switch is on, Kiboto holds one inotify watch (the kernel's,
   through libc by ctypes, as live_folders.py; no library) on every folder the library knows
   (music_library.kept_folders). A song copied in, removed, renamed or saved again, or a folder made,
   moved or removed, marks its folder. Once nothing has changed for DEBOUNCE_S (or MAX_DELAY_S into a
   long copy), the marked folders are scanned (music_library.scan_folders), so a new album copied over
   SMB shows up within about a minute. Folders made meanwhile are watched too. A watch lives in the
   kernel and reads nothing from a disk, so it never keeps a drive awake.
2. The walk, every hour (music_library.SCAN_EVERY_S), or every WALK_WATCHED_S while every Music folder
   is watched: one stat per known folder, and only the changed ones are listed again
   (music_library.walk).
3. The full scan, at night (FULL_AT on this NAS's clock), or when none has run for FULL_CATCHUP_S: every
   file's stat. It catches a song tagged again in place while the watch was not running.
Sleeping drives are never woken: their Music folders wait (sleep_wait.path_asleep).

Limits. Watches: at most WATCH_CAP, and never more than a quarter of what the kernel allows one user
(fs.inotify.max_user_watches), because other programs need theirs. Marked folders: at most MAX_PENDING;
past that, or when the kernel's own event queue overflows, the next round walks instead. When the
watch can't run (no inotify here, the kernel's watches used up, too many folders, a Music folder on a
network drive), the reason is kept for the settings card and the hourly walk does the work.

The watch thread scans at the lowest priority (thread_priority) and never on the event loop: routes
only read status(), and start and stop run in worker threads.
"""

from __future__ import annotations

import errno
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import timing
from backend.config import logger
from backend.services import live_folders

DEBOUNCE_S = 30.0  # quiet time after the last change before the marked folders are scanned
MAX_DELAY_S = 300.0  # while files keep coming (a long copy), they are scanned at least this often
MAX_PENDING = 2000  # marked folders kept; past that the next round walks
WATCH_CAP = 100_000  # watches at most, whatever the kernel allows
WALK_WATCHED_S = 6 * 3600.0
FULL_AT = "03:40"  # the nightly full scan, on this NAS's clock
FULL_CATCHUP_S = 3 * 86400.0  # a NAS that is off at night still gets a full scan this often
SLACK_S = 300.0  # the scheduler's hourly look comes a little early or late
READ_S = 1.0

IN_DONT_FOLLOW = 0x02000000
IN_EXCL_UNLINK = 0x04000000
MASK = (
    live_folders.IN_CREATE
    | live_folders.IN_CLOSE_WRITE
    | live_folders.IN_MOVED_FROM
    | live_folders.IN_MOVED_TO
    | live_folders.IN_DELETE
    | live_folders.IN_DELETE_SELF
    | live_folders.IN_MOVE_SELF
    | live_folders.IN_ONLYDIR
    | IN_DONT_FOLLOW
    | IN_EXCL_UNLINK
)
# the watch's own folder went or moved away: its watch is dropped (a moved folder is watched again
# where it went, when the folder it went to is scanned)
_SELF_GONE = live_folders.IN_DELETE_SELF | live_folders.IN_MOVE_SELF | live_folders.IN_UNMOUNT
_OUT_OF_WATCHES = (errno.ENOSPC, errno.EMFILE)

# why the walk does the work (the settings card words each one)
UNSUPPORTED = "unsupported"  # no inotify here
NO_WATCHES = "no_watches"  # the kernel's watches (or inotify instances) are used up
TOO_MANY = "too_many"  # more folders than Kiboto may watch
NETWORK = "network"  # a Music folder on a network drive (changes made elsewhere are never heard)
ASLEEP = "asleep"  # a Music folder's drive sleeps: watched once it is awake


def watch_cap(proc: str = "/proc/sys/fs/inotify/max_user_watches") -> int:
    """How many folders Kiboto may watch: a quarter of what the kernel allows, at most WATCH_CAP."""
    try:
        with open(proc, encoding="ascii") as fh:
            allowed = int(fh.read().strip() or 0)
    except (OSError, ValueError):
        return WATCH_CAP
    return min(WATCH_CAP, allowed // 4) if allowed > 0 else WATCH_CAP


def network_folder(path: str) -> bool:
    """Whether the folder is on a network drive (NFS, SMB, sshfs...), read from the mount table."""
    from backend.hardware import blockdev

    try:
        mount = blockdev.mount_for(path)
    except (OSError, ValueError):
        return False
    return bool(mount) and str(mount.get("fstype") or "") in blockdev.NETWORK_FS


def _inotify() -> live_folders.WatchBackend:
    return live_folders.Inotify(MASK)


def _scan(folders: list[str]) -> dict[str, Any]:
    from backend.services import music_library

    return music_library.scan_folders(folders)


def _walk() -> dict[str, Any]:
    from backend.services import music_library

    return music_library.walk()


def _asleep(path: str) -> bool:
    from backend.services import sleep_wait

    return sleep_wait.path_asleep(path)


class MusicWatch:
    """One watch per known folder of the Music folders; changes marked per folder, scanned in batches."""

    def __init__(
        self,
        backend_factory: Callable[[], live_folders.WatchBackend] = _inotify,
        scan: Callable[[list[str]], dict[str, Any]] = _scan,
        walk: Callable[[], dict[str, Any]] = _walk,
        asleep: Callable[[str], bool] = _asleep,
        clock: Callable[[], float] = time.monotonic,
        threaded: bool = True,
        cap: int | None = None,
    ) -> None:
        self._factory = backend_factory
        self._scan = scan
        self._walk = walk
        self._asleep = asleep
        self._clock = clock
        self._threaded = threaded
        self._cap = cap
        self._lock = threading.RLock()
        self._backend: live_folders.WatchBackend | None = None
        self._wd: dict[str, int] = {}  # folder -> watch
        self._path_of: dict[int, str] = {}
        self._pending: set[str] = set()
        self._roots: list[str] = []  # the Music folders watched
        self._overflow = False  # too much to keep folder by folder: the next round walks
        self._first = 0.0  # when the first and the last change of the batch came (clock)
        self._last = 0.0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.state = "off"  # off | watching | walk
        self.reason = ""  # why it walks (or why some Music folders are not watched)
        self.unwatched: list[str] = []  # names of Music folders not watched now
        self.wanted = 0  # folders it would watch, when that is more than it may
        self.changed_at: float | None = None  # when a change it saw was last brought in (time.time)

    # --- start and stop ---------------------------------------------------------------------------

    def cap(self) -> int:
        return self._cap if self._cap is not None else watch_cap()

    def start(self, roots: list[tuple[str, str]], kept: dict[str, list[str]]) -> dict[str, Any]:
        """Watches every known folder of the Music folders that are local and awake, in place of what it
        watched; the state afterwards. roots: [(name, path)]; kept: {root: its known folders}."""
        want: list[str] = []
        unwatched: list[str] = []
        reasons: list[str] = []
        watched: list[str] = []
        for name, root in roots:
            if network_folder(root):
                unwatched.append(name)
                reasons.append(NETWORK)
            elif self._asleep(root):  # adding watches would read the drive: what is watched stays
                unwatched.append(name)
                reasons.append(ASLEEP)
                with self._lock:
                    want += [p for p in self._wd if p == root or p.startswith(root.rstrip("/") + "/")]
            else:
                want += kept.get(root) or [root]
                watched.append(root)
        with self._lock:
            if not roots:
                self._close("off", "")
                return self.status()
            cap = self.cap()
            if len(want) > cap:
                self.wanted = len(want)
                self._close("walk", TOO_MANY)
                return self.status()
            if want and self._open() is None:
                return self.status()
            keep = set(want)
            for path in [p for p in self._wd if p not in keep]:
                self._unwatch(path)
            for path in want:
                if path not in self._wd and self._add(path) == NO_WATCHES:
                    return self.status()
            self.unwatched = unwatched
            self._roots = watched
            self.wanted = 0
            self.state = "watching" if self._wd else "walk"
            self.reason = reasons[0] if reasons else ""
            if self._wd:
                self._ensure_thread()
            return self.status()

    def stop(self) -> None:
        """Stops watching (the household switch was turned off)."""
        with self._lock:
            self._close("off", "")
            self.unwatched = []

    def everywhere(self) -> bool:
        """Whether every Music folder is watched now (then the walk runs only every WALK_WATCHED_S)."""
        with self._lock:
            return self.state == "watching" and not self.unwatched

    def _open(self) -> live_folders.WatchBackend | None:
        if self._backend is None:
            try:
                self._backend = self._factory()
            except (OSError, AttributeError) as exc:
                no_more = isinstance(exc, OSError) and exc.errno in _OUT_OF_WATCHES
                logger.info("[Music] folders are not watched here (%s): the hourly walk looks for changes", exc)
                self._close("walk", NO_WATCHES if no_more else UNSUPPORTED)
        return self._backend

    def _add(self, path: str) -> str:
        """Watches one folder: "" (watched, or gone meanwhile), or NO_WATCHES (then nothing is watched)."""
        backend = self._backend
        if backend is None:
            return UNSUPPORTED
        wd = backend.add(path)
        if wd is not None:
            self._wd[path] = wd
            self._path_of[wd] = path
            return ""
        if int(getattr(backend, "last_errno", 0) or 0) in _OUT_OF_WATCHES:
            logger.warning("[Music] the kernel has no folder watches left: the hourly walk looks for changes")
            self._close("walk", NO_WATCHES)
            return NO_WATCHES
        return ""

    def _unwatch(self, path: str) -> None:
        wd = self._wd.pop(path, None)
        if wd is None:
            return
        self._path_of.pop(wd, None)
        if self._backend is not None:
            try:
                self._backend.remove(wd)
            except OSError:
                logger.debug("[Music] removing the watch on %s failed", path, exc_info=True)

    def _close(self, state: str, reason: str) -> None:
        """Every watch goes (the thread closes its inotify when it ends; else it is closed here)."""
        self._stop.set()
        backend, self._backend = self._backend, None
        self._wd.clear()
        self._path_of.clear()
        self._pending.clear()
        self._overflow = False
        self.state, self.reason = state, reason
        if backend is not None and not (self._thread is not None and self._thread.is_alive()):
            backend.close()

    def _ensure_thread(self) -> None:
        if not self._threaded or self._backend is None:
            return
        if self._thread is not None and self._thread.is_alive() and not self._stop.is_set():
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._run, args=(self._backend, self._stop), name="music-watch", daemon=True
        )
        self._thread.start()

    # --- changes ----------------------------------------------------------------------------------

    def take(self, events: list[tuple[int, int]]) -> None:
        """Marks the folders that changed; an overflow of the kernel's queue marks everything."""
        with self._lock:
            now = self._clock()
            for wd, mask in events:
                if mask & live_folders.IN_Q_OVERFLOW:
                    self._mark_all(now)
                    continue
                path = self._path_of.get(wd)
                if path is None:
                    continue
                self._mark(path, now)
                if mask & live_folders.IN_IGNORED:  # the kernel dropped it
                    self._wd.pop(path, None)
                    self._path_of.pop(wd, None)
                elif mask & _SELF_GONE:
                    self._unwatch(path)

    def _mark(self, path: str, now: float) -> None:
        if not self._pending and not self._overflow:
            self._first = now
        self._last = now
        if self._overflow:
            return
        self._pending.add(path)
        if len(self._pending) > MAX_PENDING:
            self._mark_all(now)

    def _mark_all(self, now: float) -> None:
        if not self._pending and not self._overflow:
            self._first = now
        self._last = now
        self._pending.clear()
        self._overflow = True

    def flush(self) -> dict[str, Any] | None:
        """Scans the marked folders once they have been quiet long enough (or waited too long), or
        walks after an overflow; the scan's answer, or None when nothing was due."""
        with self._lock:
            if not self._pending and not self._overflow:
                return None
            now = self._clock()
            if now - self._last < DEBOUNCE_S and now - self._first < MAX_DELAY_S:
                return None
            folders, overflow = sorted(self._pending), self._overflow
            self._pending, self._overflow = set(), False
        result = self._walk() if overflow else self._scan(folders)
        if result.get("busy"):  # a full scan runs: these wait for the next quiet moment
            with self._lock:
                if overflow:
                    self._mark_all(self._clock())
                for path in folders:
                    self._mark(path, self._clock())
            return result
        self._after(result)
        return result

    def _after(self, result: dict[str, Any]) -> None:
        """Watches the folders a scan found (a new album's folder); one that changed before its watch
        was in place is marked, so nothing copied meanwhile is missed."""
        if result.get("changed"):
            self.changed_at = time.time()
        found = result.get("dirs") or {}
        with self._lock:
            if self.state != "watching" or self._backend is None:
                return
            new = [p for p in found if p not in self._wd and not self._skipped(p)]
            if len(self._wd) + len(new) > self.cap():
                self.wanted = len(self._wd) + len(new)
                self._close("walk", TOO_MANY)
                return
            for path in new:
                if self._add(path) == NO_WATCHES:
                    return
                try:
                    if os.stat(path, follow_symlinks=False).st_mtime_ns != found[path]:
                        self._mark(path, self._clock())
                except OSError:  # gone meanwhile: the folder above it was changed and is marked
                    continue

    def _skipped(self, path: str) -> bool:
        """A folder of a Music folder that is not watched (network, asleep) stays unwatched."""
        return not any(path == r or path.startswith(r.rstrip("/") + "/") for r in self._roots)

    def pump(self, timeout: float = READ_S) -> None:
        """One round of the reader: events, then a due scan."""
        backend = self._backend
        if backend is not None:
            try:
                events = backend.read(timeout)
            except (OSError, ValueError):
                events = []
            if events:
                self.take(events)
        self.flush()

    def _run(self, backend: live_folders.WatchBackend, stop: threading.Event) -> None:
        from backend.services.thread_priority import lower_this_thread

        lower_this_thread(19)
        try:
            while not stop.is_set():
                try:
                    events = backend.read(READ_S)
                except (OSError, ValueError):
                    events = []
                if stop.is_set():
                    break
                if events:
                    self.take(events)
                try:
                    self.flush()
                except (sqlite3.Error, OSError, ValueError, RuntimeError):
                    logger.warning("[Music] scanning the folders that changed failed", exc_info=True)
        finally:
            backend.close()

    # --- for the settings card --------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self.state,
                "reason": self.reason,
                "folders": len(self._wd),
                "cap": self.cap() if self.reason == TOO_MANY else 0,
                "wanted": self.wanted,
                "unwatched": list(self.unwatched),
                "pending": len(self._pending) + (1 if self._overflow else 0),
                "changed_at": self.changed_at,
            }


WATCH = MusicWatch()
_NIGHT = {"day": ""}  # the night whose full scan was done


def night(now: float) -> bool:
    """Whether the nightly full scan is due now and not yet done (cheap: the clock only)."""
    day = timing.day_of(FULL_AT, now)
    return bool(day) and _NIGHT["day"] != day


def look(now: float | None = None) -> str:
    """The scheduler's round while the switch is on: the full scan at night (or when none ran for
    FULL_CATCHUP_S, or never), else the walk when it is due; then the watch started or brought in line
    with the folders the library knows. What ran: "full", "walk" or ""."""
    from backend.services import music_library

    now = time.time() if now is None else now
    done = music_library.summary()
    full_at = done["scanned_at"]
    ran = ""
    if night(now) or full_at is None or now - full_at >= FULL_CATCHUP_S:
        _NIGHT["day"] = timing.day_of(FULL_AT, now) or _NIGHT["day"]
        music_library.scan(now)
        ran = "full"
    elif not WATCH.everywhere() or now - max(done["walked_at"] or 0.0, full_at) >= WALK_WATCHED_S - SLACK_S:
        music_library.walk(now)  # the scheduler asks hourly; while everything is watched, less often
        ran = "walk"
    WATCH.start(music_library.music_roots(), music_library.kept_folders())
    return ran


def scan_and_watch() -> None:
    """The household switch turned on, or an administrator's "Look for new music": a full scan, then the
    watch."""
    from backend.services import music_library

    music_library.scan()
    WATCH.start(music_library.music_roots(), music_library.kept_folders())


def folders_changed(new: list[str] | tuple[str, ...] = ()) -> None:
    """music-6: a folder was added to or removed from the library (or a person's own Music folder turned
    on or off): its songs taken out or the new folder scanned, then the watch brought in line."""
    from backend.services import music_library

    music_library.sync_roots(new)
    WATCH.start(music_library.music_roots(), music_library.kept_folders())


def stop() -> None:
    WATCH.stop()


def status() -> dict[str, Any]:
    """The watch and the walk, for the settings card (administrators)."""
    return WATCH.status()
