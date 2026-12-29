"""The clean-up of a Kiboto OS system disk: what it would remove (look) and removing it (clean).

It takes a fixed list and nothing else: update packages Debian has installed already, old system
logs, and old versions (Kiboto releases beyond the newest three, copies of the system beyond the
five that are kept, Kiboto's own image a failed update left in Docker). People's files, apps and
settings are in none of these places. When a thing's age, version or name is not clear, it stays.

Root runs both, through the host door (system_disk.look, system_disk.clean: no arguments) or
straight from the machine's own screen (make_room, which leaves the old versions alone): nothing
here needs the web process, the database or a running Docker. Each step looks again itself under the locks it needs; no list is ever handed in.

It works on a disk with no byte free: nothing is written before something was removed (the result
goes to /run, which is memory). Sizes are what really comes free: on btrfs a file's block map says
which blocks a copy of the system shares, and those stay taken until that copy goes."""

from __future__ import annotations

import array
import contextlib
import errno
import fcntl
import json
import os
import re
import stat
import struct
import subprocess
import sys
import time
import urllib.parse
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from backend import machine_key, runtime
from backend.config import DATA_DIR, logger
from backend.services import boot_environments, docker_client, native_update, package_work, web_user
from backend.services.dir_fds import open_dir_nofollow

PACKAGES = "/var/cache/apt/archives"
DPKG_STATUS = "/var/lib/dpkg/status"
LOGS = "/var/log"
MACHINE_ID = "/etc/machine-id"
RESULT = "/run/kiboto-system-disk.json"  # root's folder, in memory: a full disk does not matter

DAY = 86400
OLD_DAYS = 30  # logs, and packages that were never installed
LOG_WEEK = 7 * DAY  # the last week of the journal always stays
LOG_ROOM = 10**9  # of the last month's journal
IMAGE_REST = DAY  # Kiboto's own image stays while an update was tried in the last day

_DEB = re.compile(r"^([a-z0-9][a-z0-9+.-]*)_([^_/]+)_([a-z0-9-]+)\.deb$")
# closed journal files only: the ones written now are system.journal and user-1000.journal
_JOURNAL = re.compile(r"^(?:system|user-\d+)@[0-9a-f-]+\.journal~?$")
_ANY_JOURNAL = re.compile(r"^(?:system|user-\d+)(?:@[0-9a-f-]+)?\.journal~?$")
_TURNED = r"\.\d+(?:\.(?:gz|xz|zst))?$"  # what logrotate puts aside: dpkg.log.1, history.log.4.gz
ROTATED = (  # folder under /var/log, and Debian's own logs in it; Kiboto's and the apps' are not here
    ("", re.compile(r"^(?:dpkg\.log|alternatives\.log|cloud-init(?:-output)?\.log|wtmp|btmp)" + _TURNED)),
    ("apt", re.compile(r"^(?:history|term)\.log" + _TURNED)),
    (
        "unattended-upgrades",
        re.compile(r"^unattended-upgrades(?:-dpkg|-shutdown)?\.log" + _TURNED),
    ),
)

ALL, SMALL = ("packages", "logs", "versions"), ("packages", "logs")

Run = Callable[..., tuple[int, str]]


def _run(cmd: list[str], timeout: float = 60) -> tuple[int, str]:
    code, out, err = machine_key.run(cmd, timeout=timeout)
    return code, out or err


# --- the disk -------------------------------------------------------------------------------------


def _pool_of(layout: dict[str, Any]) -> str:
    return str(layout.get("root_source") or "").split("/", 1)[0]


def fill(layout: dict[str, Any] | None = None, run: Run = _run) -> dict[str, Any]:
    """How full the system disk is, as `df` counts it: used against what can still be written. Plain
    used/total says 83 % for a btrfs disk with nothing left. On ZFS the root folder knows only its own
    dataset, so the pool is asked. Reads no file and wakes no other drive. {} when it can't be read."""
    info = boot_environments.detect_root_layout() if layout is None else layout
    if info.get("root_fs") == "zfs":
        code, said = run(["zfs", "list", "-Hp", "-o", "used,available", _pool_of(info)], timeout=30)
        try:
            used, free = (int(n) for n in said.split()[:2]) if code == 0 else (0, 0)
        except ValueError:
            return {}
        total = used + free
    else:
        try:
            s = os.statvfs("/")
        except OSError:
            return {}
        used, free = (s.f_blocks - s.f_bfree) * s.f_frsize, s.f_bavail * s.f_frsize
        total = s.f_blocks * s.f_frsize
    if used + free <= 0:
        return {}
    return {"total": total, "used": used, "free": free, "pct": round(100 * used / (used + free), 1)}


def settle(layout: dict[str, Any], run: Run = _run) -> None:
    """What was removed counts as free only once the file system wrote it down. This file system
    alone: a plain sync would write to, and wake, every drive."""
    fs = layout.get("root_fs")
    if fs == "btrfs":
        run(["btrfs", "filesystem", "sync", "/"], timeout=120)
    elif fs == "zfs":
        run(["zpool", "sync", _pool_of(layout)], timeout=120)
    else:
        run(["sync", "-f", "/"], timeout=120)


def _on_system_disk(path: str, layout: dict[str, Any], mounts: str | None = None) -> bool:
    """Whether `path` is on the system's own file system: a machine may keep /var or Docker's data
    elsewhere, and room there is not the system disk's (nor is its drive to be woken)."""
    path = os.path.realpath(path)
    source, best = "", ""
    for line in (boot_environments._read_proc_mounts() if mounts is None else mounts).splitlines():
        part = line.split()
        at = part[1] if len(part) > 2 else ""
        if at and len(at) >= len(best) and (path + "/").startswith(at.rstrip("/") + "/"):
            source, best = part[0], at
    if layout.get("root_fs") == "zfs":
        return source.split("/", 1)[0] == _pool_of(layout)
    return bool(source) and source == layout.get("root_source")


# --- what a file's removal really frees -----------------------------------------------------------

_FIEMAP = 0xC020660B
_SHARED, _LAST, _ENCODED = 0x2000, 0x1, 0x8


def _alone(fd: int) -> tuple[int, int, bool]:
    """The bytes of an open file that no copy of the system shares, all its bytes, and whether they
    are stored compressed (then the figures are only about right). From the file system's own block
    map; the file is not read."""
    alone = total = start = 0
    packed = False
    many = 256
    while True:
        ask = struct.pack("=QQLLLL", start, 2**64 - 1 - start, 1, 0, many, 0)  # 1: written out first
        buf = array.array("B", ask + b"\0" * (56 * many))
        fcntl.ioctl(fd, _FIEMAP, buf)
        got = struct.unpack_from("=L", buf, 20)[0]
        flags = _LAST
        for i in range(got):
            at, _where, length, _a, _b, flags = struct.unpack_from("=QQQQQL", buf, 32 + 56 * i)
            total += length
            alone += 0 if flags & _SHARED else length
            packed = packed or bool(flags & _ENCODED)
            start = at + length
        if not got or flags & _LAST:
            return alone, total, packed


@dataclass(frozen=True)
class Room:
    """What removing something frees, what of it a copy of the system still holds, and whether the
    figures are only about right."""

    free: int = 0
    held: int = 0
    about: bool = False

    def __add__(self, other: Room) -> Room:
        return Room(self.free + other.free, self.held + other.held, self.about or other.about)


class Sizes:
    """Works out Room for files of the system disk."""

    def __init__(self, layout: dict[str, Any], run: Run = _run) -> None:
        self.fs = str(layout.get("root_fs") or "")
        self._run = run
        self._newest: dict[int, float] = {}  # ZFS: a dataset's newest snapshot, by its device number

    def of(self, name: str, folder: int, st: os.stat_result) -> Room:
        size = st.st_blocks * 512
        if st.st_nlink > 1:
            return Room(0, size, True)  # another name keeps it
        if self.fs == "btrfs":
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
            except OSError:
                return Room(0, size, True)
            try:
                alone, total, packed = _alone(fd)
            except OSError:
                return Room(0, size, True)
            finally:
                os.close(fd)
            return Room(alone, total - alone, packed)
        if self.fs == "zfs":  # no block map there: a file older than the newest snapshot is held by it
            held = st.st_ctime <= self._newest_snapshot(folder, st.st_dev)
            return Room(0, size, True) if held else Room(size, 0, True)
        return Room(size)

    def _newest_snapshot(self, folder: int, dev: int) -> float:
        if dev not in self._newest:
            at = 0.0
            code, dataset = self._run(["zfs", "list", "-H", "-o", "name", _path_of(folder)], timeout=30)
            if code == 0 and dataset.strip():
                cmd = ["zfs", "list", "-Hp", "-t", "snapshot", "-o", "creation", "-S", "creation", dataset.strip()]
                code, said = self._run(cmd, timeout=60)
                first = said.split()[:1]
                at = float(first[0]) if code == 0 and first and first[0].isdigit() else 0.0
            self._newest[dev] = at
        return self._newest[dev]

    def tree(self, path: str) -> Room:
        """A whole folder that goes: an old release, a Python environment no version uses."""
        room = Room()
        for _top, _dirs, files, folder in os.fwalk(path, follow_symlinks=False):
            for name in files:
                with contextlib.suppress(OSError):
                    st = os.stat(name, dir_fd=folder, follow_symlinks=False)
                    if stat.S_ISREG(st.st_mode):
                        room += self.of(name, folder, st)
        return room


def _path_of(folder: int) -> str:
    try:
        return os.readlink(f"/proc/self/fd/{folder}")
    except OSError:
        return "/"


@dataclass
class Found:
    """A file that goes, in a folder held open."""

    folder: int
    name: str
    st: os.stat_result  # as it was listed
    room: Room
    first: float = 0.0
    last: float = 0.0

    def remove(self) -> bool:
        try:
            now = os.stat(self.name, dir_fd=self.folder, follow_symlinks=False)
            if (now.st_dev, now.st_ino) != (self.st.st_dev, self.st.st_ino):
                logger.info("[System disk] %s stays: it is another file by now", self.name)  # logs turned over
                return False
            os.unlink(self.name, dir_fd=self.folder)
        except OSError as e:
            logger.info("[System disk] %s stays: %s", self.name, e)
            return False
        return True


@contextlib.contextmanager
def _folder(path: str, layout: dict[str, Any]) -> Iterator[int | None]:
    """The folder held open, reached without following a link; None when it is not there or not on
    the system disk."""
    try:
        fd = open_dir_nofollow("/", path.strip("/"))
    except OSError:
        yield None
        return
    try:
        yield fd if _on_system_disk(path, layout) else None
    finally:
        os.close(fd)


def _plain_files(folder: int, wanted: Callable[[str], bool]) -> Iterator[tuple[str, os.stat_result]]:
    for name in sorted(os.listdir(folder)):
        if not wanted(name):
            continue
        try:
            st = os.stat(name, dir_fd=folder, follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            yield name, st


# --- downloaded update packages -------------------------------------------------------------------


def _installed(path: str = "") -> dict[tuple[str, str], tuple[str, str]]:
    """{(package, architecture): (version, state)} from dpkg's own list."""
    out: dict[tuple[str, str], tuple[str, str]] = {}
    with open(path or DPKG_STATUS, encoding="utf-8", errors="replace") as f:
        for block in f.read().split("\n\n"):
            row = dict(re.findall(r"^(Package|Status|Version|Architecture): (.*)$", block, re.M))
            if "Package" in row and "Architecture" in row:
                state = row.get("Status", "").split()[-1:] or [""]
                out[(row["Package"], row["Architecture"])] = (row.get("Version", ""), state[0])
    return out


def _package_goes(name: str, st: os.stat_result, installed: dict[Any, Any], now: float, run: Run) -> bool:
    """Whether a downloaded package is done with: this version or a newer one is installed, or it was
    never installed and came over a month ago. One newer than what is installed waits for its update,
    and one dpkg is half way through stays."""
    m = _DEB.match(name)
    if not m:
        return False
    version = urllib.parse.unquote(m.group(2))  # apt writes an epoch's colon as %3a
    have, state = installed.get((m.group(1), m.group(3)), ("", "not-installed"))
    if state == "installed" and have:
        return have == version or run(["dpkg", "--compare-versions", version, "lt", have], timeout=20)[0] == 0
    if state not in ("not-installed", "config-files"):
        return False
    return now - st.st_ctime > OLD_DAYS * DAY  # ctime: apt gives the file the server's own date


@contextlib.contextmanager
def _packages(layout: dict[str, Any], sizes: Sizes, now: float, run: Run) -> Iterator[list[Found]]:
    found: list[Found] = []
    try:
        installed = _installed()
    except OSError:
        yield found
        return
    with _folder(PACKAGES, layout) as main, _folder(PACKAGES + "/partial", layout) as part:
        for folder in (main, part):
            if folder is None:
                continue
            for name, st in _plain_files(folder, lambda n: n.endswith(".deb")):
                if _package_goes(name, st, installed, now, run):
                    found.append(Found(folder, name, st, sizes.of(name, folder, st)))
        yield found


# fcntl's struct flock on 64-bit Linux. An "open file description" lock, not a plain one: a plain one
# is dropped as soon as any thread of this process closes the same file (package_work asks often).
_FLOCK = "hhqqi4x"


@contextlib.contextmanager
def _held(path: str) -> Iterator[bool]:
    """Holds a lock of apt's or dpkg's, without waiting. False when someone else has it; a lock file
    that is not there is nobody's."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        yield True
        return
    except OSError:
        yield False
        return
    try:
        try:
            if sys.platform == "linux":
                fcntl.fcntl(fd, fcntl.F_OFD_SETLK, struct.pack(_FLOCK, fcntl.F_WRLCK, 0, 0, 0, 0))
            else:
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


# --- old system logs ------------------------------------------------------------------------------


def _journal_span(folder: int, name: str, st: os.stat_result) -> tuple[float, float]:
    """When a journal file's first and last entries were written, from its header. The last is never
    taken as earlier than the file itself was changed, so a damaged header keeps a file, not the
    other way round."""
    first = last = 0.0
    with contextlib.suppress(OSError):  # an unreadable file: its own time counts
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
        try:
            head = os.pread(fd, 200, 0)
        finally:
            os.close(fd)
        if len(head) == 200 and head[:8] == b"LPKSHHRH":
            first, last = (n / 1e6 for n in struct.unpack_from("<QQ", head, 184))
    return first or st.st_mtime, max(last, st.st_mtime)


def _started_at() -> float:
    try:
        with open("/proc/stat", encoding="ascii", errors="replace") as f:
            m = re.search(r"^btime (\d+)$", f.read(), re.M)
    except OSError:
        return 0.0
    return float(m.group(1)) if m else 0.0


def _old_journal(folder: int, sizes: Sizes, now: float, started: float) -> list[Found]:
    """Closed journal files whose last entry is over a month old; then the oldest until the journal
    takes no more than LOG_ROOM. Never one with an entry of the last week or of this start."""
    closed: list[tuple[float, float, str, os.stat_result]] = []
    taken = 0
    for name, st in _plain_files(folder, lambda n: bool(_ANY_JOURNAL.match(n))):
        taken += st.st_blocks * 512
        if _JOURNAL.match(name):
            first, last = _journal_span(folder, name, st)
            if last < now - LOG_WEEK and last < (started or 0):
                closed.append((last, first, name, st))
    out = []
    for last, first, name, st in sorted(closed, key=lambda c: c[0]):
        if last >= now - OLD_DAYS * DAY and taken <= LOG_ROOM:
            break
        taken -= st.st_blocks * 512
        out.append(Found(folder, name, st, sizes.of(name, folder, st), first, last))
    return out


@contextlib.contextmanager
def _logs(layout: dict[str, Any], sizes: Sizes, now: float) -> Iterator[list[Found]]:
    found: list[Found] = []
    with contextlib.ExitStack() as held:
        try:
            with open(MACHINE_ID, encoding="ascii") as f:
                machine = f.read().strip()
        except (OSError, ValueError):
            machine = ""
        if re.fullmatch(r"[0-9a-f]{32}", machine):
            journal = held.enter_context(_folder(f"{LOGS}/journal/{machine}", layout))
            if journal is not None:
                found += _old_journal(journal, sizes, now, _started_at())
        for sub, names in ROTATED:
            folder = held.enter_context(_folder(f"{LOGS}/{sub}", layout))
            if folder is None:
                continue
            for name, st in _plain_files(folder, lambda n, names=names: bool(names.match(n))):
                if now - st.st_mtime > OLD_DAYS * DAY:
                    found.append(Found(folder, name, st, sizes.of(name, folder, st), st.st_mtime, st.st_mtime))
        yield found


# --- old versions ---------------------------------------------------------------------------------


def _old_releases(layout: dict[str, Any], prefix: str) -> list[str]:
    """Kiboto versions beyond the ones to go back to, the Python environments only they used, and
    what an interrupted update or removal left in the download folder."""
    if not _on_system_disk(prefix, layout):
        return []
    releases = native_update.releases_to_prune(prefix)
    venvs = native_update.venvs_to_prune(prefix, without=releases)
    return [*native_update.left_aside(prefix), *releases, *venvs]


def _touched(path: str) -> float:
    try:
        return os.stat(path, follow_symlinks=False).st_mtime
    except OSError:
        return 0.0


def _last_update(prefix: str, data_dir: str) -> float:
    """When an update last ran or was tried. clean() reads it before it takes the update's lock, since
    taking that makes the lock's file on a machine that never had an update."""
    return max(
        _touched(os.path.join(prefix, native_update.LOCK)), _touched(os.path.join(data_dir, "update_result.json"))
    )


def _old_images(layout: dict[str, Any], tried: float, now: float) -> list[dict[str, Any]]:
    """Kiboto's own images an update that failed left in Docker, once no update was tried for a day.
    One a container uses stays, and so does one whose arrival is not known or less than a day ago (an
    update may be about to use it)."""
    if now - tried < IMAGE_REST:
        return []
    try:
        code, info = docker_client.request("GET", "/info")
        root = str(info.get("DockerRootDir") or "") if code == 200 and isinstance(info, dict) else ""
        if not root or not _on_system_disk(root, layout):
            return []
        code, boxes = docker_client.request("GET", "/containers/json?all=1")
        if code != 200 or not isinstance(boxes, list):
            return []
    except docker_client.DockerError:
        return []
    used = {str(b.get("ImageID") or "") for b in boxes}
    return [
        i
        for i in native_update.own_images()
        if i["id"] not in used and 0 < _image_came(root, i["id"]) < now - IMAGE_REST
    ]


def _image_came(root: str, image_id: str) -> float:
    """When Docker wrote this image down, from its own record of it (either of its two stores); 0 when
    not found."""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        return 0.0
    name = image_id.removeprefix("sha256:")
    return max(
        _touched(os.path.join(root, "image/overlay2/imagedb/content/sha256", name)),
        _touched(os.path.join(root, "containerd/daemon/io.containerd.content.v1.content/blobs/sha256", name)),
    )


# --- looking and cleaning -------------------------------------------------------------------------


def waits_for(layout: dict[str, Any], prefix: str, run: Run, locked: bool = False) -> str:
    """Why nothing at all is removed now, or "": this start is from a copy of the system or one is to
    become the main system (or the disk can't be read to know that), an update runs, or the install
    medium's packages are still in use.
    `locked`: the caller holds Kiboto's update lock itself."""
    if layout.get("started_from_copy"):
        return "copy"
    try:
        if boot_environments.chosen_main_on(layout):
            return "promote"
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("[System disk] the copies of the system could not be looked at, nothing is removed: %s", e)
        return "disk"
    if os.path.lexists(boot_environments.OFFLINE_CACHE_DIR):
        return "offline"
    if not locked and package_work.update_running(prefix):
        return "kiboto"
    return "debian" if package_work.debian_at_work(run) else ""


def _item(kind: str, found: list[Found], **more: Any) -> dict[str, Any]:
    room = sum((f.room for f in found), Room())
    return {"id": kind, "count": len(found), "bytes": room.free, "held": room.held, "about": room.about, **more}


def _span(found: list[Found]) -> dict[str, int]:
    return {
        "from": int(min((f.first for f in found), default=0)),
        "to": int(max((f.last for f in found), default=0)),
    }


def look(
    layout: dict[str, Any] | None = None,
    run: Run = _run,
    prefix: str = "",
    data_dir: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Root: what clean() would remove now and what that frees. Removes nothing."""
    if os.geteuid() != 0:  # some of these folders are root's: half a list would promise too little
        raise PermissionError("the system disk is looked at by the root service")
    info = boot_environments.detect_root_layout() if layout is None else layout
    prefix, data_dir = prefix or native_update.PREFIX, data_dir or DATA_DIR
    at = time.time() if now is None else now
    sizes = Sizes(info, run)
    with _packages(info, sizes, at, run) as packages, _logs(info, sizes, at) as logs:
        items = [_item("packages", packages), _item("logs", logs, **_span(logs))]
    releases = _old_releases(info, prefix)
    room = sum((_room_of(sizes, p) for p in releases), Room())
    images = _old_images(info, _last_update(prefix, data_dir), at)
    copies = boot_environments.copies_to_clean(info)
    items.append(
        {
            "id": "versions",
            "count": len(releases) + len(images) + len(copies),
            "bytes": room.free + sum(i["size"] for i in images),
            "held": room.held,
            "about": room.about or bool(images),
            "copies": len(copies),  # what a copy holds is known only once it is gone
        }
    )
    return {
        "disk": fill(info, run),
        "waits": waits_for(info, prefix, run),
        "items": items,
        "bytes": sum(i["bytes"] for i in items),
        "about": any(i["about"] for i in items),
    }


def _room_of(sizes: Sizes, path: str) -> Room:
    if os.path.isdir(path) and not os.path.islink(path):
        return sizes.tree(path)
    try:
        folder = os.open(os.path.dirname(path), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return Room()
    try:
        name = os.path.basename(path)
        return sizes.of(name, folder, os.stat(name, dir_fd=folder, follow_symlinks=False))
    except OSError:
        return Room()
    finally:
        os.close(folder)


def _remove(found: list[Found]) -> list[Found]:
    return [f for f in found if f.remove()]


def _clean_packages(layout: dict[str, Any], sizes: Sizes, now: float, run: Run) -> dict[str, Any]:
    with _held(package_work.DPKG_FRONTEND) as dpkg, _held(PACKAGES + "/lock") as apt:
        if not dpkg or not apt:
            return _item("packages", [])
        with _packages(layout, sizes, now, run) as found:
            return _item("packages", _remove(found))


def _clean_logs(layout: dict[str, Any], sizes: Sizes, now: float) -> dict[str, Any]:
    with _logs(layout, sizes, now) as found:
        gone = _remove(found)
        return _item("logs", gone, **_span(gone))


def _clean_versions(
    layout: dict[str, Any], sizes: Sizes, prefix: str, data_dir: str, now: float, tried: float, run: Run
) -> dict[str, Any]:
    room, count = Room(), 0
    venvs = os.path.join(prefix, "venvs")
    for path in _old_releases(layout, prefix):
        if os.path.dirname(path) == venvs and path not in native_update.venvs_to_prune(prefix):
            continue  # its version could not be removed and needs it
        frees = _room_of(sizes, path)
        if native_update.remove_whole(path, prefix):
            room, count = room + frees, count + 1
    # the room these two free is known only by looking at the disk before and after
    settle(layout, run)
    before = fill(layout, run).get("free", 0)
    images = {i["id"] for i in _old_images(layout, tried, now)}
    count += len(native_update.forget_images(only=images)) if images else 0
    copies = 0
    if not package_work.debian_at_work(run):
        for name in boot_environments.copies_to_clean(layout):
            copies += boot_environments.delete_extra(name, layout, data_dir=data_dir)
    more = 0
    if images or copies:
        settle(layout, run)
        more = max(0, fill(layout, run).get("free", 0) - before)
    return {
        "id": "versions",
        "count": count + copies,
        "bytes": room.free + more,
        "held": room.held,
        "about": room.about or bool(more),
        "copies": copies,
    }


def _no_room_for_a_lock(prefix: str) -> bool:
    """A machine that never had an update has no lock file yet, and a full disk may not take one."""
    try:
        os.close(native_update._open_lock(prefix))
    except native_update.UpdateFailed as e:
        return isinstance(e.__cause__, OSError) and e.__cause__.errno in (errno.ENOSPC, errno.EDQUOT)
    return False


def make_room(**where: Any) -> dict[str, Any]:
    """Root, asked at the machine's own screen: as clean(), but update packages and old logs alone."""
    return clean(**where, steps=SMALL)


def clean(
    layout: dict[str, Any] | None = None,
    run: Run = _run,
    prefix: str = "",
    data_dir: str = "",
    now: float | None = None,
    steps: tuple[str, ...] = ALL,
) -> dict[str, Any]:
    """Root: removes what look() lists and says what came free. Kiboto's update lock is held for the
    whole of it, so no update starts meanwhile; packages first, since they need nothing and give room
    to the rest, copies of the system last."""
    if not runtime.managed_host():
        raise ValueError("Only a machine Kiboto runs itself has its system disk cleaned up.")
    if os.geteuid() != 0:
        raise PermissionError("the system disk is cleaned up by the root service")
    info = boot_environments.detect_root_layout() if layout is None else layout
    prefix, data_dir = prefix or native_update.PREFIX, data_dir or DATA_DIR
    at = time.time() if now is None else now
    tried = _last_update(prefix, data_dir)
    # without a lock no update can begin either; only the old versions need more than that
    free = "versions" not in steps and _no_room_for_a_lock(prefix)
    try:
        with contextlib.nullcontext() if free else native_update._update_lock(prefix):
            waits = waits_for(info, prefix, run, locked=not free)
            if waits:
                return {"waits": waits}
            return _clean(info, run, prefix, data_dir, at, tried, steps)
    except native_update.UpdateFailed:  # one runs, or its lock can't be had
        return {"waits": "kiboto"}


def _clean(
    layout: dict[str, Any], run: Run, prefix: str, data_dir: str, now: float, tried: float, wanted: tuple[str, ...]
) -> dict[str, Any]:
    settle(layout, run)
    before = fill(layout, run)
    sizes = Sizes(layout, run)
    items = []
    steps: tuple[tuple[str, Callable[[], dict[str, Any]]], ...] = (
        ("packages", lambda: _clean_packages(layout, sizes, now, run)),
        ("logs", lambda: _clean_logs(layout, sizes, now)),
        ("versions", lambda: _clean_versions(layout, sizes, prefix, data_dir, now, tried, run)),
    )
    for name, step in steps:
        if name not in wanted:
            continue
        try:
            items.append(step())
        except (OSError, ValueError, subprocess.SubprocessError) as e:  # the others go on
            logger.warning("[System disk] the clean-up of %s stopped: %s", name, e)
    settle(layout, run)
    after = fill(layout, run)
    freed = max(0, after.get("free", 0) - before.get("free", 0))
    said = sum(i["bytes"] for i in items)
    result = {
        "waits": "",
        "at": int(now),
        "items": items,
        "bytes": freed,
        "about": abs(freed - said) > max(said, freed) / 10,  # something else wrote or removed meanwhile
        "before": before.get("pct", 0),
        "after": after.get("pct", 0),
        "disk": after,
    }
    _note(result)
    logger.info("[System disk] %d MB came free (%s %% full now)", freed // 10**6, result["after"])
    return result


def _note(result: dict[str, Any]) -> None:
    """The result where the web process can read it even when the disk stays full: root's file, for its
    group alone."""
    part = RESULT + ".part"
    group = web_user._web_gid()
    try:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            if group:
                os.fchown(fd, -1, group)
                os.fchmod(fd, 0o640)
            else:
                logger.warning("[System disk] the result stays root's alone: there is no group %s", web_user.USER)
            json.dump(result, f)
        os.replace(part, RESULT)
    except OSError as e:
        logger.warning("[System disk] the result was not noted: %s", e)


def last_result() -> dict[str, Any]:
    """What the last clean-up since this start did ({} when there was none)."""
    try:
        with open(RESULT, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def main(argv: list[str]) -> int:
    """For Help and repair (help_guard.make_room): what came of it, on standard output."""
    if argv[1:] != ["room"]:
        return 2
    try:
        said = make_room()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        logger.error("[System disk] no room was made: %s", e)
        return 1
    try:
        print(json.dumps(said), flush=True)
    except BrokenPipeError:  # the menu that asked has ended meanwhile, and would have written it down
        logger.warning("[System disk] Room was made for Help and repair, which has ended: %s", json.dumps(said))
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # else Python tries again at its end
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
