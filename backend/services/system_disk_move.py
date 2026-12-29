"""What was put on the system disk before there was a pool, moved onto a pool (APPSVM-4).

On Kiboto OS the virtual machines, installer images and apps made before the first pool stayed on the
small system disk, and the machines' folder kept every later machine there too. An administrator can
move them to a pool: nothing moves by itself.

What moves: the machines' folder (disks, snapshots, settings files; a qcow2's backing file named by
its full path is renamed in the copy's header), installer images, and each app's folder. Every path
in the machine list follows; the host door's own record of the machines' place moves with them; each
app's containers are made again with their folders at the new place.

Each machine gets a btrfs subvolume or ZFS dataset of its own on the pool, as a new one does (ADR
0015), and every copied entry keeps its source's owner, mode and ACLs: none is taken from the pool's
default ACL. An app's own Compose file (and .env) in its folder is rewritten to name the new folder;
apps made by a Compose file elsewhere are left where they are. Nothing moves while a machine runs.

One thing at a time, each step written down (JOURNAL): copy, compare every file with its source,
switch over, and only then delete the source. A move cut off by a restart is settled at the next
start, once the door has stopped a copy still under way for the web process that went (halt_here):
a step not yet switched over is rolled back (the copy deleted, the app started again as it
was), a switched one goes on to delete its source. Nothing but the system disk and the chosen pool is
read or written: other pools' drives are not woken.

Root work (copying files owned by apps' own users, the door's record) is done in the host door
(sysmove.copy, sysmove.drop, sysmove.place, sysmove.halt); each works out its folders itself from a kind, a name
and a pool that the kernel has mounted. The web user owns folders on both ways, so the door opens them
once from the top, never through a link, and works in the folders it holds (held_tree); what it makes
stays root's alone, behind a 0700 folder, until it is compared, and is handed over last."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
from collections.abc import Callable, Iterator
from typing import Any

from backend import config, door, held_subvolume
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.hardware.pal import held_places
from backend.hardware.pal.system_disk import allocated
from backend.services import dir_fds, move_made
from backend.services.held_tree import Entry, Folder, Swapped, another_place, opened, same, side_by_side

PART = ".kiboto-moving"
MARK = ".kiboto-move.json"
STAGED = "copy"  # the copy's name in its PART folder until it is put in place
NOTE_MAX = 64 << 20
COMPOSE_MAX = 4 << 20
MARGIN = 1 << 30  # room kept free on the pool beyond what moves
APP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
ISO_SOURCES = ("storage", "data")
ONLY_THESE = "Kiboto moves only machines, installer images and apps' folders."
SAME_NAME = "The pool has installer images of the same name: {}."
LINKED = "A folder on the pool on the way to that place is a link: Kiboto copies only into the pool's own folders."
NOT_HERE = "That folder is not on the system disk."
NO_COPY = "The copy is not on the pool: the source stays."
HELD_SAID = "The machine is being moved to a storage pool; start it when that is done."
UNDER_WAY = "Kiboto is moving what was on the system disk to a storage pool. Try again when that is done."
NO_APPS_POOL = "The apps' pool is not chosen or not mounted now, so no app moves."
_LOCK = threading.Lock()
_BUSY: set[str] = set()  # the job moving now


class MoveRefused(ValueError):
    """The move can't be done (or go on); the message says why."""


def under_way() -> bool:
    """A move runs now (a job, or settling one cut off by a restart): nothing new goes into what
    moves meanwhile, as it would be left behind or deleted with the source (OS10-STORAGE-1)."""
    return bool(_BUSY)


def journal_file() -> str:
    return os.path.join(config.DATA_DIR, "storage", "system_disk_move.json")


def _journal() -> dict[str, Any]:
    doc = read_json(journal_file(), {})
    return doc if isinstance(doc, dict) else {}


def _write(doc: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(journal_file()), exist_ok=True)
    atomic_write_json(journal_file(), doc)


def _mark(doc: dict[str, Any], item: dict[str, Any], state: str, **more: Any) -> None:
    item.update(state=state, **more)
    _write(doc)


# ---- where things are (both sides) ----


def _pools_here() -> list[str]:
    """The pools' folders that may be moved to: the kernel's own list inside the door, else the
    pools Kiboto knows that are mounted now."""
    if door.inside():
        from backend import door_places

        return [os.path.realpath(p) for p in door_places.live_pools()]
    from backend.hardware.pal import pool_registry

    found = []
    for row in pool_registry.load():
        mp = str(row.get("mountpoint") or "")
        if mp and not row.get("ejected") and os.path.ismount(mp):
            found.append(os.path.realpath(mp))
    return found


def _on_a_pool(path: str, pools: list[str]) -> bool:
    real = os.path.realpath(path)
    return any(real == p or real.startswith(p + "/") for p in pools)


def _pool_here(pool: str) -> str:
    """The pool's folder as the list of pools mounted here names it (never the caller's own
    string), or MoveRefused."""
    real = os.path.realpath(pool or "/")
    for p in _pools_here():
        if p == real:
            return p
    raise MoveRefused("That is not a storage pool mounted here.")


def apps_pool() -> str:
    """The pool apps keep their data on (apps_place: settled on the first pool, written down), as
    the list of pools mounted here names it; MoveRefused when there is none. Apps move only there
    (STORAGE-7): the apps' backups and the copies before updates cover that folder alone."""
    from backend.services import apps_place

    if door.inside():  # root's own record, never chosen from the web process's list
        folder, settled = apps_place.recorded(), bool(apps_place.recorded())
    else:
        folder, settled = apps_place.root()
    # the folder that holds the apps' folder: the pool's (a link at appdata itself is refused by _plain_way)
    real = os.path.realpath(os.path.dirname(folder.rstrip("/"))) if settled and folder else ""
    held = [p for p in _pools_here() if real == p or real.startswith(p + "/")]
    if not held:
        raise MoveRefused(NO_APPS_POOL)
    return max(held, key=len)


def _apps_only_there(pool: str) -> None:
    there = apps_pool()
    if pool != there:
        raise MoveRefused(
            f"Apps move only to the apps' pool ({os.path.basename(there)}), so backups and update copies cover them."
        )


def _inside(path: str, root: str) -> str:
    """`path` written plainly (no "..", no double slash) when that is inside `root`, not `root`
    itself; MoveRefused otherwise. Every folder the move reads or writes is the value this returns."""
    plain = os.path.normpath(path)
    if not plain.startswith(os.path.normpath(root) + "/"):
        raise MoveRefused(ONLY_THESE)
    return plain


def pair(kind: str, name: str, pool: str) -> tuple[str, str]:
    """(source on the system disk, place on the pool) for one thing, or MoveRefused."""
    real = _pool_here(pool)
    if kind == "vms" and name == "vms":
        base, top = config.DATA_DIR, real
        src, dst = os.path.join(base, "vms"), os.path.join(real, "vms")
    elif kind == "isos" and name in ISO_SOURCES:
        base, top = config.POOL_PATH if name == "storage" else config.DATA_DIR, real
        src, dst = os.path.join(base, "isos"), os.path.join(real, "vms", "isos")
    elif kind == "app" and APP_NAME.fullmatch(name or ""):
        _apps_only_there(real)
        # the storage folder as root set it up, and in it the apps' own folder: a link there is refused
        base, top = os.path.join(os.path.realpath(config.POOL_PATH), "appdata"), os.path.join(real, "appdata")
        src, dst = os.path.join(base, name), os.path.join(top, name)
    else:
        raise MoveRefused(ONLY_THESE)
    src, dst = _inside(src, base), _inside(dst, top)
    if _on_a_pool(src, _pools_here()) or os.path.islink(src) or (kind == "app" and os.path.islink(base)):
        raise MoveRefused(NOT_HERE)
    return _inside(os.path.realpath(src), os.path.realpath(base)), dst


def _plain_way(pool: str, dst: str) -> None:
    """Every folder from the pool's top down to `dst` that is there is the pool's own folder, never a
    link (root would follow it anywhere), so what the door writes or deletes there stays on the pool.
    MoveRefused otherwise."""
    top = os.path.realpath(pool)
    rel = os.path.relpath(dst, top)
    if rel in (".", "") or rel.startswith(".."):
        raise MoveRefused(LINKED)
    here = top
    for part in rel.split(os.sep):
        here = os.path.join(here, part)
        if os.path.islink(here):
            raise MoveRefused(LINKED)
    if not os.path.realpath(dst).startswith(top + "/"):
        raise MoveRefused(LINKED)


# ---- the root side: copy, compare, delete ----

ACLS = ("system.posix_acl_access", "system.posix_acl_default")  # gitleaks:allow (attribute names, not a secret)
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", ".env")
_COPYING = threading.Lock()  # in the door: the one copy under way
_HALT = threading.Event()  # asked to stop it (sysmove.halt)
_PROCS: list[subprocess.Popen[str]] = []  # the copy programs this process started


def mark_of(dst: str) -> str:
    """The note beside a copy (never in it): {"done": false} while it is made, then {"done": true,
    "changed": [...], "seen": {...}}, the files the move changed on purpose (a disk's backing-file
    name, a Compose file's folders) and the size and time each had at the source when it was
    copied. Removed with the source."""
    from backend.fsutil import child_path

    clean = os.path.normpath(dst)
    return child_path(os.path.dirname(clean), os.path.basename(clean) + MARK)


def _note(up: Folder, name: str, done: bool, changed: list[str] | None = None, src: Folder | None = None) -> None:
    """The note of the copy `name` in the held folder `up`, written whole beside it."""
    seen = {n: _stamp(src, n) for n in changed or []} if src else {}
    doc = json.dumps({"done": done, "changed": sorted(changed or []), "seen": seen})
    _write_in(up, name + MARK, doc, 0o600)


def _write_in(folder: Folder, name: str, text: str, mode: int, owner: tuple[int, int] | None = None) -> None:
    """`name` in the held folder is a new file with `text`: made beside it under a name nothing there
    has, then put in its place, so nothing is ever written through a link."""
    tmp = f".kiboto-new-{secrets.token_hex(8)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600, dir_fd=folder.fd)
    done = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(text)
            f.flush()
            os.fchmod(f.fileno(), mode)
            if owner:
                with contextlib.suppress(PermissionError):  # not root (tests): it stays this user's
                    os.fchown(f.fileno(), *owner)
            os.fsync(f.fileno())
        os.replace(tmp, name, src_dir_fd=folder.fd, dst_dir_fd=folder.fd)
        done = True
        os.fsync(folder.fd)  # the rename itself survives a power cut
    finally:
        if not done:  # failed: the new file goes
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp, dir_fd=folder.fd)


def _read_in(folder: Folder, name: str, most: int = -1) -> str:
    """A plain file in the held folder, never through a link (Swapped for anything else)."""
    with os.fdopen(folder.open_file(name), encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read(most)


def _stamp(top: Folder, rel: str) -> list[int]:
    fd = dir_fds.open_dir_nofollow(top.fd, os.path.dirname(rel))
    try:
        st = os.lstat(os.path.basename(rel), dir_fd=fd)
    finally:
        os.close(fd)
    return [st.st_size, st.st_mtime_ns]


def _same_time(a: int, b: int) -> bool:
    """Two modification times (ns) are the same; a file system that keeps whole seconds only has
    the copy's (or the source's) time cut to the second."""
    second = 1_000_000_000
    return a == b or (a // second == b // second and (a % second == 0 or b % second == 0))


def changed_since_copy(kind: str, src: Folder, dst: Folder, doc: dict[str, Any] | None = None) -> str:
    """The first thing at the source that is no longer as its copy on the pool has it: missing
    from the copy, another kind, a link that points elsewhere, a file of another size or time (a
    file the move changed on purpose, as the note `doc` says: other than when it was copied). ""
    when nothing changed. Names, sizes and times only: reading every file again would take as long
    as the copy did."""
    seen = (doc or {}).get("seen")
    seen = seen if isinstance(seen, dict) else {}
    skip = _skip(kind, doc)
    with contextlib.closing(side_by_side(src, dst)) as walk:
        return next((e.rel for e in walk if _changed(e, seen, skip)), "")


def _changed(e: Entry, seen: dict[str, Any], skip: frozenset[str]) -> bool:
    """One entry of the source is no longer as its copy has it (changed_since_copy)."""
    sx, sy = e.sa, e.sb
    if sy is None or stat.S_IFMT(sx.st_mode) != stat.S_IFMT(sy.st_mode):
        return True
    if stat.S_ISLNK(sx.st_mode):
        return _points_to(e.a, e.name) != _points_to(e.b, e.name)
    if not stat.S_ISREG(sx.st_mode):
        return False
    was = seen.get(e.rel) if e.rel in skip else [sy.st_size, sy.st_mtime_ns]
    if was is None:  # changed on purpose, noted before sizes were kept: as before
        return False
    return sx.st_size != was[0] or not _same_time(sx.st_mtime_ns, int(was[1]))


def _points_to(folder: Folder, name: str) -> str:
    return os.readlink(name, dir_fd=folder.fd)


def _noted(up: Folder, name: str) -> dict[str, Any] | None:
    """The note of the copy `name` in the held folder `up`; None when there is none to read."""
    if up.lstat(name + MARK) is None:
        return None
    try:
        doc = json.loads(_read_in(up, name + MARK, NOTE_MAX))
    except ValueError:  # no JSON, or no plain file: no note of Kiboto's
        return None
    return doc if isinstance(doc, dict) else None


def _forget_note(up: Folder, name: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.remove(name + MARK, dir_fd=up.fd)


def _hash(folder: Folder, name: str) -> str:
    h = hashlib.sha256()
    with os.fdopen(folder.open_file(name), "rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            if _HALT.is_set():
                raise MoveRefused("The copy was stopped.")
            h.update(chunk)
    return h.hexdigest()


def _acl(path: str, name: str) -> bytes | None:
    """A file's ACL (raw), None when it has none or the system keeps none."""
    get = getattr(os, "getxattr", None)
    if get is None:
        return None
    try:
        return bytes(get(path, name, follow_symlinks=False))
    except OSError:
        return None


def _drop_acl(path: str, name: str) -> None:
    drop = getattr(os, "removexattr", None)
    if drop is not None:
        try:
            drop(path, name, follow_symlinks=False)
        except OSError:
            return


def _rights(path: str) -> tuple[int, int, int, tuple[bytes | None, ...]]:
    st = os.lstat(path)
    acls = () if stat.S_ISLNK(st.st_mode) else tuple(_acl(path, n) for n in ACLS)
    return stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid, acls


def unshare_acls(src: Folder, copy: Folder) -> int:
    """The copy takes no ACL from the pool: an entry made in a folder with a default ACL gets that
    ACL, and a group allowed less there (group::r-x with a mask of rw- reads as r--) kept the
    machines' user from writing its own disks. Every ACL the source entry lacks is removed from the
    copy, so each entry has its source's rights exactly (the top is the copy's own folder, made as
    the pool makes it). How many were removed."""
    done = 0
    with contextlib.closing(side_by_side(copy, src)) as walk:
        for e in walk:
            if stat.S_ISLNK(e.sa.st_mode) or e.sb is None:
                continue
            for name in ACLS:
                if _acl(e.a.at(e.name), name) is not None and _acl(e.b.at(e.name), name) is None:
                    _drop_acl(e.a.at(e.name), name)
                    done += 1
    return done


def same_tree(
    a: Folder,
    b: Folder,
    skip: frozenset[str] = frozenset(),
    only: list[str] | None = None,
    extra: bool = True,
    tops: list[str] | None = None,
) -> int:
    """Every file, folder and link of `a` (of its top entries those in `only`, when given) is in `b`,
    the same: kind, owner, mode, ACLs and contents (SHA-256; not for the files in `skip`, relative
    paths the move changed on purpose), and `b` has nothing else there (unless `extra` is off, for a
    copy an app works in already); MoveRefused otherwise. `tops` gets the folders of `b` that are
    subvolumes, datasets or mounts. The bytes compared."""

    def more(rel: str) -> None:
        raise MoveRefused(f"the copy holds something the source has not: {rel}")

    total = 0
    with contextlib.closing(side_by_side(a, b, only, more if extra else None)) as walk:
        for e in walk:
            total += _same_entry(e, skip)
            if tops is not None and e.sb is not None and another_place(e.b, e.sb):
                tops.append(e.rel)
    return total


def _same_entry(e: Entry, skip: frozenset[str]) -> int:
    """The second folder's entry is the same as the first's (same_tree); the bytes compared."""
    if e.sb is None:
        raise MoveRefused(f"{e.rel} is missing from the copy.")
    if stat.S_IFMT(e.sa.st_mode) != stat.S_IFMT(e.sb.st_mode):
        raise MoveRefused(f"{e.rel} is not the same kind of file in the copy.")
    if _rights(e.a.at(e.name)) != _rights(e.b.at(e.name)):
        raise MoveRefused(f"{e.rel} has other owners or rights in the copy.")
    if stat.S_ISLNK(e.sa.st_mode):
        if _points_to(e.a, e.name) != _points_to(e.b, e.name):
            raise MoveRefused(f"{e.rel} points elsewhere in the copy.")
    elif stat.S_ISREG(e.sa.st_mode) and e.rel not in skip:
        if e.sa.st_size != e.sb.st_size or _hash(e.a, e.name) != _hash(e.b, e.name):
            raise MoveRefused(f"{e.rel} differs in the copy.")
        return e.sa.st_size
    elif e.sa.st_rdev != e.sb.st_rdev and (stat.S_ISCHR(e.sa.st_mode) or stat.S_ISBLK(e.sa.st_mode)):
        raise MoveRefused(f"{e.rel} is another device in the copy.")
    return 0


def _only_from(a: Folder, b: Folder, tops: list[str]) -> None:
    """Everything in `b` (a copy cut off) has the same name and kind in `a`, or MoveRefused. `tops` as
    same_tree's."""
    with contextlib.closing(side_by_side(b, a)) as walk:
        for e in walk:
            if e.sb is None or stat.S_IFMT(e.sa.st_mode) != stat.S_IFMT(e.sb.st_mode):
                raise MoveRefused(f"the copy holds something the source has not: {e.rel}")
            if another_place(e.a, e.sa):
                tops.append(e.rel)


def _run(cmd: list[str], stoppable: bool = True) -> None:
    """A program the move runs; a copy (`stoppable`) is ended by halt_here, only the very process
    started here. Cleaning up after a stop is not stoppable."""
    if stoppable and _HALT.is_set():
        raise MoveRefused("The copy was stopped.")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if stoppable:
        _PROCS.append(proc)
    try:
        out, err = proc.communicate(timeout=12 * 3600)
    finally:
        if stoppable:
            _PROCS.remove(proc)
    if stoppable and _HALT.is_set():
        raise MoveRefused("The copy was stopped.")
    if proc.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {(err or out).strip()[:300]}")


def halt_here() -> dict[str, Any]:
    """The door's operation, at the web's start: a copy still under way for a web process that has
    gone is stopped (its program ended, its half copy removed), and this waits until it has. Then
    settle can roll back what it cut off. {"stopped": whether one was}."""
    if _COPYING.acquire(blocking=False):
        _COPYING.release()
        return {"stopped": False}
    _HALT.set()
    try:
        for proc in list(_PROCS):
            proc.terminate()
        if not _COPYING.acquire(timeout=600):
            raise RuntimeError("The copy under way did not stop.")
        _COPYING.release()
    finally:
        _HALT.clear()
    logger.warning("[Move] the copy under way was stopped, as its web process had gone")
    return {"stopped": True}


def _magic(copy: Folder, rel: str) -> bytes | None:
    """The first four bytes of a plain file in the copy; None for anything else, or when a link is on
    the way to it."""
    try:
        with Folder(dir_fds.open_dir_nofollow(copy.fd, os.path.dirname(rel)), copy.where) as at:
            fd = at.open_file(os.path.basename(rel))
    except (OSError, Swapped):
        return None
    with os.fdopen(fd, "rb") as f:
        return f.read(4)


def _rebase(copy: Folder, src: str, dst: str) -> list[str]:
    """A qcow2 in the copy whose header names its backing file by its full path under `src` names
    the same file under `dst` (only the header changes). The files renamed, relative to the copy."""
    from backend.services import vm_tools

    done = []
    with contextlib.closing(side_by_side(copy, copy)) as walk:
        for e in walk:
            if not stat.S_ISREG(e.sa.st_mode):
                continue  # a link copied from the source may lead anywhere
            try:
                refs = vm_tools.header_refs(e.a.at(e.name))
            except OSError:
                continue
            for kind, ref in refs:
                ref = os.path.normpath(ref)
                if kind != "backing" or not ref.startswith(src + "/"):
                    continue
                magic = _magic(copy, os.path.relpath(ref, src))
                if magic is None:
                    continue
                if any(k == "data-file" for k, _ in refs):  # qemu-img opens that file for writing too
                    raise MoveRefused(f"{e.rel} keeps its data in a file elsewhere, so Kiboto can't move it.")
                fmt = "qcow2" if magic == b"QFI\xfb" else "raw"
                _run(["qemu-img", "rebase", "-u", "-F", fmt, "-b", dst + ref[len(src) :], e.a.path(e.name)])
                done.append(e.rel)
    return done


def _rewrite_compose(copy: Folder, olds: list[str], new: str) -> list[str]:
    """An app's own Compose file (and its .env) in the copy names the new folder wherever it named
    the old one, so applying it again keeps the app where it is now. Written whole, with the
    file's owner and mode. The files changed."""
    either = "|".join(re.escape(o) for o in sorted(set(olds), key=len, reverse=True))
    pattern = re.compile(f"(?:{either})" + r"(?=[/:\s'\"]|$)", re.M)
    done = []
    for name in COMPOSE_FILES:
        st = copy.lstat(name)
        if st is None or not stat.S_ISREG(st.st_mode):
            continue
        text = _read_in(copy, name, COMPOSE_MAX + 1)
        if len(text) > COMPOSE_MAX:
            raise MoveRefused(f"{name} is too large to be a Compose file, so this app does not move.")
        changed = pattern.sub(lambda _m: new, text)
        if changed == text:
            continue
        _write_in(copy, name, changed, stat.S_IMODE(st.st_mode), (st.st_uid, st.st_gid))
        done.append(name)
    return done


def _clashes(src: Folder, dst: Folder) -> list[str]:
    return [e for e in src.names() if dst.lstat(e) is not None]


def _pal() -> Any:
    from backend.hardware.pal_storage import get_storage_platform

    return get_storage_platform()


def _make(up: Folder, name: str) -> str:
    """A folder made as Kiboto makes a share's or a new machine's: a btrfs subvolume or ZFS dataset
    where the pool allows (ADR 0015), else a plain folder. Its kind."""
    run = getattr(_pal(), "_run_cmd", None)
    if run is None:
        os.mkdir(name, 0o755, dir_fd=up.fd)
        return "folder"
    return held_places.make(run, up.fd, up.where, name)


def _roots_alone(folder: Folder) -> os.stat_result:
    """An empty folder is root's own, closed to everyone else, while Kiboto works in it: the web user
    gets it only when the copy is whole. How it was before; Swapped when something is in it."""
    was = os.fstat(folder.fd)
    if was.st_uid != os.geteuid():
        os.fchown(folder.fd, os.geteuid(), os.getegid())
    os.fchmod(folder.fd, 0o700)
    if folder.names():
        raise Swapped
    return was


def _ask(cmd: list[str]) -> tuple[int, str, str]:
    """A short storage command's answer (zfs, btrfs)."""
    run = getattr(_pal(), "_run_cmd", None)
    return run(cmd) if run else (127, "", "")


def _id_of(up: Folder, name: str) -> str:
    with up.child(name) as place:
        return held_places.id_of(_ask, place.fd, place.where)


def _must_be_free(up: Folder, name: str, plain: bool = False) -> None:
    """Nothing is at the copy's place but, at most, an empty folder (`plain`: and that no subvolume or
    dataset of somebody's, which a copy put in its place would remove)."""
    if up.lstat(name) is None:
        return
    if up.is_folder(name) and not (plain and _id_of(up, name) != move_made.PLAIN):
        with up.child(name) as there:
            if not there.names():
                return
    raise MoveRefused(f"{os.path.join(up.where, name)} is there already.")


def _drop_folder(up: Folder, name: str, place: Folder) -> None:
    """The held folder `place`, named `name` in `up`, emptied and removed. The moment its path leads
    elsewhere, nothing more goes."""
    _empty(place)
    if not place.still():
        raise Swapped
    os.rmdir(name, dir_fd=up.fd)


def _empty(place: Folder, but: dict[str, str] | None = None) -> None:
    """What the held folder holds goes; the subvolumes and datasets in `but` (name -> id) as such."""
    for entry in place.names():
        if not place.still():
            raise Swapped
        if entry in (but or {}):
            _drop_own(place, entry, (but or {})[entry])
        else:
            place.remove(entry)


def _drop_own(up: Folder, name: str, own: str, snapshots: bool = True) -> None:
    """The subvolume or dataset `name` in `up` removed, which this move made: `own` is its id. Named by
    what no other ever gets, so it need not be held (a dataset held open can't be unmounted). Without
    `snapshots`, a dataset that has some stays (RuntimeError)."""
    with up.child(name) as place:
        dataset = held_places.dataset_at(place.fd)
        if held_places.id_of(_ask, place.fd, place.where) != own:
            raise Swapped
    if dataset:
        held_places.destroy(_ask, dataset, up.fd, name, snapshots)
        if up.is_folder(name):  # the folder it was mounted on, when zfs leaves it
            os.rmdir(name, dir_fd=up.fd)
    elif not held_subvolume.delete_by_id(up.fd, own.partition(":")[2], up.where):
        raise RuntimeError(f"btrfs failed: {os.path.join(up.where, name)} could not be removed")


def _nothing_in(up: Folder, name: str) -> bool:
    with up.child(name) as place:
        return not place.names()


def _remove_place(up: Folder, name: str, place: Folder, made: move_made.Made, tops: list[str]) -> str:
    """The held copy `place`, named `name` in `up`, removed with the subvolumes and datasets the move
    made in it, by root's own record. Those in `tops` it did not make are somebody's: nothing goes then
    (MoveRefused). A place that was there before is emptied and stays, as it was. When only the empty
    place itself can't go (in use, or a dataset somebody made under it), that is said."""
    begun = [t for t in tops if made.inside.get(t) == "" and _nothing_in(place, t)]  # cut off right there
    own = {t: made.inside.get(t, "") for t in tops if t not in begun}
    for rel, number in own.items():
        if not number or os.sep in rel or _id_of(place, rel) != number:
            raise MoveRefused(f"{rel} is a storage place of its own that this move did not make")
    for rel in begun:
        _drop_own(place, rel, _id_of(place, rel), snapshots=False)
    here = held_places.id_of(_ask, place.fd, place.where)
    if made.was is not None or (here != move_made.PLAIN and here != made.place):
        _empty(place, own)
        if made.was is not None:
            with contextlib.suppress(PermissionError):  # not root (tests)
                os.fchown(place.fd, made.was[0], made.was[1])
            os.fchmod(place.fd, made.was[2])
        return ""
    if here == move_made.PLAIN:
        _empty(place, own)
        _drop_folder(up, name, place)
        return ""
    _empty(place, own)
    if not place.still():
        raise Swapped
    place.close()
    try:
        _drop_own(up, name, here)
    except RuntimeError as e:
        with contextlib.suppress(OSError, Swapped), up.child(name) as empty:
            os.fchmod(empty.fd, 0o755)  # as a new one, for the next try
        return f"The empty folder {place.where} stays: {e}"
    return ""


def _copy_into(src: Folder, up: Folder, name: str) -> None:
    """`src`'s files into the folder `name` in `up` (made already, its default ACL taken off first),
    which takes `src`'s own owner and rights; the files keep theirs."""
    for acl in ACLS:
        _drop_acl(up.at(name), acl)
    _run(["cp", "-a", "--sparse=always", "--", src.path("."), up.path(name)])


def _is_machine(src: Folder, entry: str) -> bool:
    """A machine's own folder (not the images, the shared disk bases or a hidden folder)."""
    from backend.services import vm_store

    if not src.is_folder(entry) or entry == "isos" or entry.startswith(("_", ".")):
        return False
    try:
        return bool(vm_store.checked_vm_id(entry))
    except ValueError:
        return False


def _check_mounts(parent: Folder, names: list[str]) -> None:
    """A failed or interrupted ZFS mount can leave a plain folder where the dataset will
    appear at the next boot. Never put disks under it, or accept that copy as complete."""
    fs = held_places.mount_of(parent.fd).fstype
    if not fs:
        raise MoveRefused("Kiboto could not check the mounted folder. The source stays.")
    if fs != "zfs":
        return
    above = held_places.dataset_at(parent.fd)
    if not above:
        return  # only a dataset root can have a child dataset made by this move
    code, result, _ = _ask(["zfs", "list", "-H", "-o", "name", "-t", "filesystem", "-d", "1", above])
    children = set(result.splitlines())
    if code or above not in children:
        raise MoveRefused("Kiboto could not check the ZFS folders. The source stays.")
    for name in names:
        expected = f"{above}/{name}"
        if expected not in children:
            continue
        if parent.is_folder(name):
            with parent.child(name) as child:
                if held_places.dataset_at(child.fd) == expected:
                    continue
        raise MoveRefused(f"{expected} is not mounted in its folder. The source stays.")


def _copy_machines(src: Folder, up: Folder, name: str) -> list[str]:
    """The machines' folder copied in place on the pool, each machine's folder made as a new
    machine's is (a subvolume or dataset of its own); the note beside it says it is not done until
    it is. The web user can't open it before that. The files changed (backing-file names)."""
    from backend.services import vm_places

    if (_noted(up, name) or {}).get("done") is False:  # a copy cut off before
        stays = _drop_new("vms", src, up, name)
        if isinstance(stays, str) and _noted(up, name):  # not just its empty folder
            raise MoveRefused(stays)
    _check_mounts(up, [name])
    _must_be_free(up, name)
    made, place = up.lstat(name) is None, os.path.join(up.where, name)
    record = move_made.Made(place="")
    if not made:
        with up.child(name) as there:
            st = os.fstat(there.fd)
            record.was = [st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)]
    move_made.keep(place, record)
    _note(up, name, False)
    if made:  # as a new machine's place makes it (vm_places)
        _make(up, name)
        _check_mounts(up, [name])
        record.place = _id_of(up, name)
        move_made.keep(place, record)
    with up.child(name) as dst:
        entries = src.names()
        _check_mounts(dst, entries)
        was = _roots_alone(dst)
        for entry in entries:
            if _HALT.is_set():
                raise MoveRefused("The copy was stopped.")
            if _is_machine(src, entry):
                record.inside[entry] = ""  # cut off before its id is known: gone again while it is empty
                move_made.keep(place, record)
                _make(dst, entry)
                _check_mounts(dst, [entry])
                record.inside[entry] = _id_of(dst, entry)
                move_made.keep(place, record)
                with src.child(entry) as machine:
                    _copy_into(machine, dst, entry)
            else:
                _run(["cp", "-a", "--sparse=always", "--", src.path(entry), dst.path(entry)])
        unshare_acls(src, dst)
        same_tree(src, dst)
        changed = _rebase(dst, src.where, dst.where)
        if not dst.still():
            raise Swapped
        _note(up, name, True, changed, src)
        os.fchmod(dst.fd, stat.S_IMODE(was.st_mode))
        if made or was.st_uid == os.geteuid():  # root's until now: the web user's like every new one
            vm_places._give_to_web_user(dst.fd)
        else:
            os.fchown(dst.fd, was.st_uid, was.st_gid)
    return changed


@contextlib.contextmanager
def _stage(up: Folder, name: str, src: Folder) -> Iterator[Folder]:
    """A new folder beside the copy's place that only root can open; gone afterwards, with what is
    still in it."""
    _drop_stage(up, name, src)
    part = name + PART
    if up.lstat(part) is not None:  # not one of Kiboto's: left alone
        part += "-" + secrets.token_hex(4)
    os.mkdir(part, 0o700, dir_fd=up.fd)
    with up.child(part) as stage:
        _roots_alone(stage)
        try:
            yield stage
        finally:
            with contextlib.suppress(OSError, Swapped):  # what stays goes with the next copy or rollback
                up.remove(part, stage)


def _drop_stage(up: Folder, name: str, src: Folder | None = None) -> str:
    """What a copy cut off before left beside its place goes: only a folder closed to everyone but
    root that holds nothing but what a copy puts there, never one somebody else gave its name. What
    stays is said ("" when nothing does)."""
    ours = re.compile(re.escape(name + PART) + r"(?:-[0-9a-f]{8})?")
    puts = {STAGED, *(src.names() if src else ())}
    left = []
    for part in [n for n in up.names() if ours.fullmatch(n)]:
        with contextlib.suppress(OSError, Swapped), up.child(part) as there:
            st = os.fstat(there.fd)
            if st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700 and puts.issuperset(there.names()):
                up.remove(part, there)
                continue
        left.append(os.path.join(up.where, part))
    if not left:
        return ""
    logger.warning("[Move] %s: left alone, not known to be a half copy of Kiboto's", ", ".join(left))
    return (
        f"{', '.join(left)} stays: it may be a copy cut off earlier. Look into it, and delete it if you don't need it."
    )


def _copy_folder(kind: str, src: Folder, up: Folder, name: str) -> list[str]:
    """An app's folder or the installer images copied beside their place on the pool, then put
    there (images join the ones there). The files changed (an app's Compose file)."""
    merge, place = kind == "isos" and up.is_folder(name), os.path.join(up.where, name)
    if merge:
        with up.child(name) as dst:
            _there_already(src, dst, _images_put(place))
    else:
        _must_be_free(up, name, plain=True)
    with _stage(up, name, src) as stage:
        os.mkdir(STAGED, 0o700, dir_fd=stage.fd)
        _copy_into(src, stage, STAGED)
        with stage.child(STAGED) as copy:
            unshare_acls(src, copy)
            same_tree(src, copy)
            changed = []
            if kind == "app":
                olds = [src.where, os.path.join(config.POOL_PATH, "appdata", name)]
                changed = _rewrite_compose(copy, olds, place)
            if not up.still():
                raise Swapped
            if merge:
                with up.child(name) as dst:
                    _join(copy, dst, place, lambda: _note(up, name, True, changed, src))
                return changed
            if kind == "isos":
                move_made.keep(place, move_made.Made(images=copy.names()))
            # the copy is whole: always marked finished (with what it changed, if anything), or the door
            # never lets the source go (sysmove.drop asks for the mark; DOOR-11 found in a trial), and with
            # the source's stamps of what it changed (looked over again at the drop)
            _note(up, name, True, changed, src)
            if up.lstat(name) is not None:
                os.rmdir(name, dir_fd=up.fd)
            os.rename(STAGED, name, src_dir_fd=stage.fd, dst_dir_fd=up.fd)
            if not up.still():  # put in a folder that is no longer at its place: taken out again
                up.remove(name, copy)
                _forget_note(up, name)
                raise Swapped
    return changed


def _images_put(place: str) -> list[str]:
    """The images root's record says a move put at `place`; none when it can't be read."""
    made = move_made.of(place)
    return made.images if made else []


def _join(copy: Folder, dst: Folder, place: str, note: Callable[[], None]) -> None:
    """The images copied join those in the held folder `dst`. Which ones is written down first: a cut
    in the middle leaves some there, which the next try takes as they are and a rollback removes."""
    put = _images_put(place)
    there = _there_already(copy, dst, put)
    names = copy.names()
    move_made.keep(place, move_made.Made(images=sorted({*put, *names})))
    note()
    for entry in names:
        if entry in there:
            continue
        try:
            _give(copy, entry, dst)
        except MoveRefused:  # put there a moment ago: somebody's, so a rollback leaves it
            move_made.keep(place, move_made.Made(images=sorted({*put, *names} - {entry})))
            raise


def _there_already(src: Folder, dst: Folder, put: list[str]) -> list[str]:
    """The images of `src` that a copy cut off before (root's record: `put`) left in `dst`, whole.
    MoveRefused when the pool has others of the same name."""
    names, ours = _clashes(src, dst), []
    for n in names:
        if n in put:
            with contextlib.suppress(MoveRefused):
                same_tree(src, dst, only=[n])
                ours.append(n)
    others = [n for n in names if n not in ours]
    if others:
        raise MoveRefused(SAME_NAME.format(", ".join(others)))
    return ours


def _give(stage: Folder, entry: str, dst: Folder) -> None:
    """The image `entry` in `stage` put in `dst`; MoveRefused when one of its name got there meanwhile."""
    try:
        stage.give(entry, dst)
    except OSError as e:
        if e.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR):
            raise MoveRefused(SAME_NAME.format(entry)) from None
        raise


def _bring_images(src: Folder, up: Folder, name: str, dst: Folder) -> list[str]:
    """Installer images put in the old folder after it was copied (one uploaded during the move)
    are copied to the pool now, compared, then put beside the others, so the old folder can go
    (OS10-STORAGE-10). The names brought."""
    missing = [e for e in src.names() if dst.lstat(e) is None]
    if not missing:
        return []
    if not _COPYING.acquire(blocking=False):
        raise MoveRefused("A copy is under way already.")
    try:
        with _stage(up, name, src) as stage:
            for entry in missing:
                _run(["cp", "-a", "--sparse=always", "--", src.path(entry), stage.path(entry)])
            unshare_acls(src, stage)
            same_tree(src, stage, only=missing)
            for entry in missing:
                _give(stage, entry, dst)
    finally:
        _COPYING.release()
    logger.warning(
        "[Move] %s, put in %s after it was copied, copied to %s too", ", ".join(missing), src.where, dst.where
    )
    return missing


def _holder_of(src: str) -> Folder | None:
    """The folder the source is in, held open; None when there is none."""
    try:
        return opened(os.path.dirname(src))
    except FileNotFoundError:
        return None
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):  # a link was put on the way
            raise MoveRefused(NOT_HERE) from None
        raise


def _way_in(kind: str, pool: str, dst: str, make: bool) -> Folder | None:
    """The folder on the pool the copy goes in, opened from the pool's top one folder at a time, never
    through a link, and held. One missing is made when `make`, else the answer is None."""
    try:
        here = opened(pool)
        for part in [p for p in os.path.relpath(os.path.dirname(dst), pool).split(os.sep) if p != "."]:
            with here as above:
                if above.lstat(part) is None:
                    if not make:
                        return None
                    if kind == "isos":  # the machines' folder, made as a new machine's place makes it
                        _make(above, part)
                    else:
                        os.mkdir(part, 0o755, dir_fd=above.fd)
                if kind == "isos" and make:
                    _check_mounts(above, [part])
                here = above.child(part)
        return here
    except Swapped:
        raise MoveRefused(LINKED) from None
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):
            raise MoveRefused(LINKED) from None
        raise


def _machines_folder_to_web(folder: Folder) -> None:
    """The machines' folder is the web user's once the copy of the images in it is over, however it
    went: one made for them is root's until then."""
    from backend.services import vm_places

    if os.fstat(folder.fd).st_uid == os.geteuid():
        vm_places._give_to_web_user(folder.fd)


def copy_here(kind: str, name: str, pool: str) -> dict[str, Any]:
    """The door's operation: one thing copied to the pool, compared file by file (rights too), then
    in its place there. The source is left as it is. {"bytes", "changed"}."""
    pool = _pool_here(pool)
    src, dst = pair(kind, name, pool)
    _plain_way(pool, dst)
    holder = _holder_of(src)
    with holder or contextlib.nullcontext():
        if holder is None or not holder.is_folder(os.path.basename(src)):
            raise MoveRefused("There is nothing there to move.")
        with holder.child(os.path.basename(src)) as source:
            if not _COPYING.acquire(blocking=False):
                raise MoveRefused("A copy is under way already.")
            try:
                changed = _copy_held(kind, source, pool, dst)
            finally:
                _COPYING.release()
            total = allocated(source.at())
    logger.warning("[Move] %s copied to %s and compared", src, dst)
    return {"bytes": total, "changed": changed}


def _copy_held(kind: str, source: Folder, pool: str, dst: str) -> list[str]:
    """copy_here's work, with the source held: the place's own folder held too. The files changed."""
    name = os.path.basename(dst)
    up = _way_in(kind, pool, dst, make=True)
    assert up is not None  # made when it was missing
    with up:
        if kind != "vms":
            try:
                return _copy_folder(kind, source, up, name)
            finally:
                if kind == "isos":
                    _machines_folder_to_web(up)
        made = False
        try:
            changed = _copy_machines(source, up, name)
            made = True
        finally:
            if not made and (_noted(up, name) or {}).get("done") is False:  # the half copy goes
                _drop_new("vms", source, up, name)
        return changed


def _skip(kind: str, doc: dict[str, Any] | None) -> frozenset[str]:
    """The files a copy's note says the move changed, kept to those it can change: an app's Compose
    files at its top, a machine's disk images."""
    doc = doc or {}
    if doc.get("done") is not True:
        return frozenset()
    names = {os.path.normpath(str(n)) for n in doc.get("changed") or [] if isinstance(n, str)}
    if kind == "app":
        return frozenset(n for n in names if n in COMPOSE_FILES)
    return frozenset(n for n in names if not n.startswith(".."))


def _drop_new(kind: str, src: Folder, up: Folder, name: str) -> bool | str:
    """A copy removed (a rollback): one cut off, only when all it holds came from the source; a
    finished one, only when it is still the same as the source but for what the move changed. True
    when it went, False when there was none, or why it stays."""
    doc = _noted(up, name)
    if not up.is_folder(name):
        _forget_note(up, name)
        return False
    said = ""
    with up.child(name) as dst:
        made, tops = move_made.of(dst.where), list[str]()
        try:
            if made is None:
                raise MoveRefused("Kiboto's record of what the move made there is damaged")
            if kind == "isos":
                for entry in _put_there(src, dst, made.images):
                    dst.remove(entry)
            else:
                if doc is not None and doc.get("done") is False:
                    _only_from(src, dst, tops)
                else:  # only a copy of what is still at the source is deleted
                    same_tree(src, dst, _skip(kind, doc), tops=tops)
                if not dst.still():
                    raise Swapped
                said = _remove_place(up, name, dst, made, tops)
        except MoveRefused as e:
            said = f"The copy at {dst.where} stays: {e}"
            logger.warning("[Move] %s", said)
            return said
    _forget_note(up, name)
    move_made.keep(os.path.join(up.where, name), None)
    if said:
        logger.warning("[Move] %s", said)
    return said or True


def _put_there(src: Folder, dst: Folder, put: list[str]) -> list[str]:
    """The images the move put in `dst` (root's record: `put`), each still the source's; Swapped when
    the folder is no longer at its place."""
    names = [n for n in put if src.lstat(n) is not None and dst.lstat(n) is not None]
    same_tree(src, dst, only=names)
    if not dst.still():
        raise Swapped
    return names


def drop_here(kind: str, name: str, pool: str, which: str) -> bool | str:
    """The door's operation. "old": the source, once its copy is in place on the pool. "new": the
    copy (a rollback), only while the source is there and the copy is the source's. True when removed,
    False when there was nothing to, or a sentence for the job when something stays on the pool."""
    if which == "old":
        return _drop_old(kind, name, pool)
    pool = _pool_here(pool)
    src, dst = pair(kind, name, pool)
    try:
        _plain_way(pool, dst)
        up = _way_in(kind, pool, dst, make=False)
    except MoveRefused:
        # a copy is never made through a link, and nothing is deleted through one: a rollback
        # leaves it all as it is
        logger.warning("[Move] nothing removed at %s: a folder on the way there is a link", dst)
        return False
    if up is None:
        return False
    with up:
        holder = _holder_of(src)
        with holder or contextlib.nullcontext():
            if which != "new" or holder is None or not holder.is_folder(os.path.basename(src)):
                return _drop_stage(up, os.path.basename(dst)) or False
            with holder.child(os.path.basename(src)) as source:
                half = _drop_stage(up, os.path.basename(dst), source)
                gone = _drop_new(kind, source, up, os.path.basename(dst))
        return " ".join(s for s in (gone if isinstance(gone, str) else "", half) if s) or gone


def drop_compared(kind: str, name: str, pool: str) -> bool | str:
    """drop_here's "old" for the host door: the copy must also be marked finished and be the source's,
    compared file by file now, in the very folders the source is then deleted from."""
    return _drop_old(kind, name, pool, compare=True)


def _drop_old(kind: str, name: str, pool: str, compare: bool = False) -> bool | str:
    pool = _pool_here(pool)
    src, dst = pair(kind, name, pool)
    if compare and os.path.isdir(src) and os.path.isdir(dst):
        if os.path.realpath(dst) != os.path.normpath(dst) or os.path.samefile(src, dst):
            raise MoveRefused("The copy is not a folder of its own on the pool: the source stays.")
    _plain_way(pool, dst)
    up = _way_in(kind, pool, dst, make=False)
    if up is None:
        raise MoveRefused(NO_COPY)
    base = os.path.basename(dst)
    with up:
        holder, doc = _holder_of(src), _noted(up, base)
        with holder or contextlib.nullcontext():
            there = holder is not None and holder.is_folder(os.path.basename(src))
            if compare and there and up.is_folder(base) and (doc or {}).get("done") is not True:
                raise MoveRefused("The copy is not marked finished: the source stays.")
            if not up.is_folder(base) or (doc or {}).get("done") is False:
                raise MoveRefused(NO_COPY)
            if holder is None or not there:
                _forget_note(up, base)
                move_made.keep(dst, None)
                return _drop_stage(up, base) or False
            with holder.child(os.path.basename(src)) as source, up.child(base) as copy:
                if same(os.fstat(source.fd), os.fstat(copy.fd)):
                    raise MoveRefused("The copy is not a folder of its own on the pool: the source stays.")
                if kind == "vms":
                    _check_mounts(up, [base])
                    _check_mounts(copy, source.names())
                if compare:
                    # MoveRefused unless it is the source's, whole; an app may have written more there since
                    same_tree(source, copy, _skip(kind, doc), extra=False)
                half = _drop_stage(up, base, source)
                _whole_on_the_pool(kind, source, up, copy, doc)
                _drop_folder(holder, os.path.basename(src), source)
        _forget_note(up, base)
        move_made.keep(dst, None)
        return half or True


def _whole_on_the_pool(kind: str, source: Folder, up: Folder, copy: Folder, doc: dict[str, Any] | None) -> None:
    """Right before the source goes: images put there since are brought to the pool too, nothing at the
    source changed since it was copied, and the copy is still at its place. MoveRefused otherwise."""
    if kind == "isos":
        _bring_images(source, up, os.path.basename(copy.where), copy)
        for entry in source.names():  # each image is on the pool before any goes
            if copy.lstat(entry) is None:
                raise MoveRefused(f"{entry} is not on the pool: the source stays.")
    changed = changed_since_copy(kind, source, copy, doc)
    if changed:  # written after it was compared (a machine made or changed meanwhile)
        logger.warning("[Move] %s stays: %s changed there after it was copied to %s", source.where, changed, copy.where)
        raise MoveRefused(f"{changed} changed after it was copied: the source stays.")
    if not copy.still():
        raise Swapped


def place_here(pool: str) -> str:
    """The door's operation: its own record of the machines' place is the pool's vms folder."""
    pool = _pool_here(pool)
    src, dst = pair("vms", "vms", pool)
    _plain_way(pool, dst)
    top = opened(pool)
    with top:
        _check_mounts(top, ["vms"])
        if not top.is_folder("vms"):
            raise MoveRefused("The machines are not on the pool yet.")
        # A machine's own dataset may have gone away since copy_here, even when
        # the parent is mounted. Check before either record points at the copy.
        holder = _holder_of(src)
        if holder is not None:
            with holder:
                if holder.is_folder("vms"):
                    with holder.child("vms") as source, top.child("vms") as copy:
                        _check_mounts(copy, source.names())
    if door.inside():
        from backend import door_places

        door_places.set_place("vms", dst)
    return dst


# ---- the web side: what would move, and the move itself ----


def _forms(name: str, src: str) -> list[str]:
    """An app folder's path as Docker may hold it: the real one, and the one under the main storage
    folder when that is reached through a link."""
    return sorted({src, os.path.join(config.POOL_PATH, "appdata", name)})


def _under(path: str, olds: list[str]) -> bool:
    return any(path == o or path.startswith(o + "/") for o in olds)


def _containers_using(src: str | list[str]) -> list[dict[str, Any]]:
    from backend.docker_client import docker_request

    olds = [src] if isinstance(src, str) else list(src)
    try:
        status, found = docker_request("GET", "/containers/json?all=true", timeout=10)
    except RuntimeError:  # the socket is not there
        status, found = 0, None
    if status != 200 or not isinstance(found, list):
        raise MoveRefused("Docker did not answer: apps can't be moved now.")
    return [
        {"name": str((c.get("Names") or ["/?"])[0]).lstrip("/"), "running": c.get("State") == "running", **c}
        for c in found
        if any(_under(str(m.get("Source") or ""), olds) for m in c.get("Mounts") or [])
    ]


def _app_problem(containers: list[dict[str, Any]]) -> str:
    for c in containers:
        if (c.get("Labels") or {}).get("com.docker.compose.project.working_dir"):
            return "It was made from a Compose file: move its folder in that file."
    return ""


def _running_machines() -> list[str]:
    from backend.services import vm_qemu

    return [str(v.get("name") or v.get("id")) for v in vm_qemu.load_vms() if vm_qemu.is_machine_running(str(v["id"]))]


def plan(pool: str) -> dict[str, Any]:
    """What would move to `pool` (a pool's folder), how much room it needs and whether it fits.
    Each item: kind, name, bytes, and "problem" when it can't move now."""
    from backend.hardware.pal import system_disk

    if not system_disk.applies():
        raise MoveRefused("Only on a machine set up for Kiboto.")
    real = _pool_here(pool)
    items: list[dict[str, Any]] = []
    vms = os.path.join(config.DATA_DIR, "vms")
    if system_disk.machines_in(vms) and os.path.isdir(vms):
        running = _running_machines()
        problem = f"Shut these machines down first: {', '.join(running)}." if running else ""
        items.append({"kind": "vms", "name": "vms", "bytes": allocated(vms), "problem": problem, "running": running})
    for name in ISO_SOURCES:
        try:
            src, _dst = pair("isos", name, real)
        except MoveRefused:
            continue
        if os.path.isdir(src) and os.listdir(src):
            items.append({"kind": "isos", "name": name, "bytes": allocated(src), "problem": ""})
    items += _app_items(real)
    to_apps = [i for i in items if i["kind"] == "app" and not i["problem"] and i["pool"] != real]
    there = to_apps[0]["pool"] if to_apps else ""
    needed = sum(i["bytes"] for i in items if not i["problem"] and i not in to_apps)
    free = shutil.disk_usage(real).free
    fits = needed + MARGIN <= free
    out = {"pool": real, "items": items, "needed_bytes": needed, "free_bytes": free}
    if there:  # the apps go to the apps' pool, which needs the room for them (STORAGE-7)
        apps_needed, apps_free = sum(i["bytes"] for i in to_apps), shutil.disk_usage(there).free
        fits = fits and apps_needed + MARGIN <= apps_free
        out.update(apps_pool=there, apps_needed_bytes=apps_needed, apps_free_bytes=apps_free)
    return {**out, "fits": fits}


def _app_items(real: str) -> list[dict[str, Any]]:
    """Each app's folder on the system disk, with the pool it goes to: always the apps' pool, whatever
    pool was chosen (STORAGE-7)."""
    apps = os.path.join(config.POOL_PATH, "appdata")
    if not os.path.isdir(apps) or _on_a_pool(apps, _pools_here()):
        return []
    try:
        there, unset = apps_pool(), ""
    except MoveRefused as e:
        there, unset = real, str(e)
    items = []
    for name in sorted(os.listdir(apps)):
        src = os.path.join(apps, name)
        if APP_NAME.fullmatch(name) and os.path.isdir(src) and not os.path.islink(src):
            try:
                if not unset:
                    pair("app", name, there)  # refused here, before anything stops for it
                problem = unset or _app_problem(_containers_using(_forms(name, os.path.realpath(src))))
            except MoveRefused as e:
                problem = str(e)
            items.append({"kind": "app", "name": name, "bytes": allocated(src), "problem": problem, "pool": there})
    return items


def _rewrite(value: Any, old: str, new: str) -> Any:
    if isinstance(value, str) and (value == old or value.startswith(old + "/")):
        return new + value[len(old) :]
    if isinstance(value, list):
        return [_rewrite(v, old, new) for v in value]
    if isinstance(value, dict):
        return {k: _rewrite(v, old, new) for k, v in value.items()}
    return value


def rewrite_machines(old: str, new: str) -> None:
    """Every path in the machine list under `old` names the same file under `new`."""
    from backend.services import vm_qemu, vm_store

    with vm_qemu.VMS_LOCK, locked_json(vm_store.VMS_CONFIG_FILE):
        vms = read_json(vm_store.VMS_CONFIG_FILE, default=None) or []
        atomic_write_json(vm_store.VMS_CONFIG_FILE, _rewrite(vms, old, new))


def _rewrite_any(value: str, olds: list[str], new: str) -> str:
    for old in olds:
        value = _rewrite(value, old, new)
    return value


def _binds(inspect: dict[str, Any], olds: list[str], new: str) -> list[str]:
    binds = (inspect.get("HostConfig") or {}).get("Binds") or []
    return [_rewrite_any(b.split(":", 1)[0], olds, new) + (":" + b.split(":", 1)[1] if ":" in b else "") for b in binds]


def _remake(cid: str, olds: list[str], new: str, run: bool) -> None:
    """The container made again with its folders under `new`; left stopped unless `run`."""
    from backend.docker_client import docker_request
    from backend.services.compose_synthesizer import fetch_container_raw_inspect
    from backend.services.container_mutator import recreate_container

    inspect = fetch_container_raw_inspect(cid)
    if any(
        m.get("Type") == "bind" and _under(str(m.get("Source") or ""), olds)
        for m in (inspect.get("HostConfig") or {}).get("Mounts") or []
    ):
        raise MoveRefused("Its folders are mounted in a way Kiboto can't change.")
    res = recreate_container(cid=cid, binds=_binds(inspect, olds, new), grace_period_seconds=3.0, starting_ok=True)
    if not run:
        docker_request("POST", f"/containers/{res.get('target_name') or cid}/stop?t=10", timeout=30)


def _stop(cid: str) -> None:
    from backend.docker_client import docker_request

    docker_request("POST", f"/containers/{cid}/stop?t=20", timeout=60)


def _start(cid: str) -> None:
    from backend.docker_client import docker_request

    docker_request("POST", f"/containers/{cid}/start", timeout=60)


def _via(op: str, here: Any, **args: Any) -> Any:
    return door.via(op, here, **args)


def _drop(item: dict[str, Any], pool: str, which: str) -> None:
    """The door removes the source or the copy; what it says stays on the pool goes into the job's problems."""
    said = _via("sysmove.drop", drop_here, kind=item["kind"], name=item["name"], pool=pool, which=which)
    if isinstance(said, str):
        item.setdefault("left", []).append(said)


def _copy(doc: dict[str, Any], item: dict[str, Any], **args: Any) -> None:
    """The door copies one item, written down first: a rollback asks the door to remove a copy
    only when one was asked for."""
    item["copying"] = True
    _write(doc)
    _via("sysmove.copy", copy_here, **args)


def _move_vms(doc: dict[str, Any], item: dict[str, Any]) -> None:
    from backend import places
    from backend.services import vm_qemu, vm_store

    pool = doc["pool"]
    ids = [str(v["id"]) for v in vm_qemu.load_vms()]
    held = [i for i in ids if i not in vm_store.MOVING]
    for i in held:  # none starts while its files move
        vm_store.MOVING.add(i)
        vm_store.HELD_SAID[i] = HELD_SAID
    try:
        if _running_machines():
            raise MoveRefused("A machine was started: shut it down and move again.")
        src, dst = pair("vms", "vms", pool)
        if item["state"] == "planned":
            _copy(doc, item, kind="vms", name="vms", pool=pool)
            _mark(doc, item, "copied")
        _via("sysmove.place", place_here, pool=pool)
        places.record("vms", dst)
        rewrite_machines(src, dst)
        _mark(doc, item, "switched")
        _drop(item, pool, "old")
        _mark(doc, item, "done")
    finally:
        for i in held:
            vm_store.MOVING.discard(i)
            vm_store.HELD_SAID.pop(i, None)


def _move_isos(doc: dict[str, Any], item: dict[str, Any]) -> None:
    src, dst = pair("isos", item["name"], doc["pool"])
    if item["state"] == "planned":
        _copy(doc, item, kind="isos", name=item["name"], pool=doc["pool"])
        _mark(doc, item, "copied")
    rewrite_machines(src, dst)
    _mark(doc, item, "switched")
    _drop(item, doc["pool"], "old")
    _mark(doc, item, "done")


def _move_app(doc: dict[str, Any], item: dict[str, Any]) -> None:
    pool, name = item.get("pool") or doc["pool"], item["name"]
    src, dst = pair("app", name, pool)
    olds = _forms(name, src)
    if item["state"] == "planned":
        using = _containers_using(olds)
        problem = _app_problem(using)
        if problem:
            raise MoveRefused(problem)
        names = [c["name"] for c in using]
        running = [c["name"] for c in using if c["running"]]
        _mark(doc, item, "stopped", containers=names, running=running, remade=[])
        for cname in running:
            _stop(cname)
    if item["state"] == "stopped":
        _copy(doc, item, kind="app", name=name, pool=pool)
        _mark(doc, item, "copied")
    for cname in item.get("containers") or []:
        if cname not in item["remade"]:
            _remake(cname, olds, dst, run=cname in (item.get("running") or []))
            item["remade"].append(cname)
            _write(doc)
    _mark(doc, item, "switched")
    still = [c["name"] for c in _containers_using(olds)]
    if still:  # the source is deleted only once nothing uses it; tried again at the next start
        raise MoveRefused(f"{', '.join(still)} still uses the old folder, so it stays for now.")
    _drop(item, pool, "old")
    _mark(doc, item, "done")


def _roll_back(doc: dict[str, Any], item: dict[str, Any]) -> None:
    """A step not switched over goes back to how it was: the copy deleted, an app's containers
    pointed back at the source and started as they were. An item no copy was asked for has
    nothing on the pool, so it needs nothing of the door."""
    pool = item.get("pool") or doc["pool"]  # an app's: the apps' pool
    try:
        src, dst = pair(item["kind"], item["name"], pool)
    except MoveRefused:
        return  # the pool is not here: the source never stopped being the place
    if item["kind"] == "app":
        running = item.get("running") or []
        back = [c["name"] for c in _containers_using(dst)] if item.get("remade") else []
        for cname in back:
            _remake(cname, [dst], src, run=cname in running)
        for cname in running:
            if cname not in back:
                _start(cname)
    if item.get("copying") is not False:  # a journal from before this says nothing: maybe asked
        _drop(item, pool, "new")
    _mark(doc, item, "rolled_back")


STEPS = {"vms": _move_vms, "isos": _move_isos, "app": _move_app}


def _go(doc: dict[str, Any], job_id: str = "") -> list[str]:
    """Each item to its end; one that fails is rolled back and the rest go on. The problems."""
    from backend.services.jobs import job_manager

    problems: list[str] = []
    todo = [i for i in doc["items"] if i["state"] not in ("done", "rolled_back")]
    for n, item in enumerate(todo):
        if job_id:
            job_manager.update(job_id, percent=round(100 * n / max(1, len(todo))), detail=item["name"])
        try:
            STEPS[item["kind"]](doc, item)
        except (OSError, RuntimeError, ValueError) as e:  # a DoorError is a RuntimeError
            logger.warning("[Move] %s %s did not move: %s", item["kind"], item["name"], e)
            problems.append(f"{item['name']}: {e}")
            if item["state"] != "switched":
                try:
                    _roll_back(doc, item)
                except (OSError, RuntimeError, ValueError) as e2:
                    logger.error("[Move] %s could not be rolled back: %s", item["name"], e2)
    problems += [f"{i['name']}: {said}" for i in doc["items"] for said in i.get("left") or []]
    if all(i["state"] in ("done", "rolled_back") for i in doc["items"]):
        os.remove(journal_file())
    return problems


def start(pool: str, owner: str | None = None) -> dict[str, Any]:
    """An administrator's move of everything movable to `pool`, as a job; {"job_id", "plan"}."""
    from backend.services.jobs import job_manager

    with _LOCK:
        if _BUSY:
            raise MoveRefused("A move is under way already.")
        if os.path.exists(journal_file()):  # one cut off before: finished or rolled back first
            settle()
        if os.path.exists(journal_file()):
            raise MoveRefused("A move cut off before could not be finished or rolled back yet; the log says why.")
        p = plan(pool)
        machines = next((i for i in p["items"] if i["kind"] == "vms" and i["problem"]), None)
        if machines:  # nothing moves while a machine runs, not even the apps
            raise MoveRefused(machines["problem"])
        if not p["fits"]:
            raise MoveRefused("The pool has not enough free space for what would move.")
        items = [
            {
                "kind": i["kind"],
                "name": i["name"],
                "state": "planned",
                "copying": False,
                **({"pool": i["pool"]} if i.get("pool") else {}),
            }
            for i in p["items"]
            if not i["problem"]
        ]
        if not items:
            raise MoveRefused("Nothing can move now.")
        doc = {"pool": p["pool"], "items": items}
        _write(doc)
    job = job_manager.register(
        "system_disk_move", "Move from the system disk to a pool", owner=owner, title_id="jobs.t.sysmove"
    )

    def run() -> None:
        _BUSY.add(job.id)
        try:
            problems = _go(doc, job.id)
        finally:
            _BUSY.discard(job.id)
        job_manager.finish(job.id, "error" if problems else "done", "; ".join(problems) or None)

    threading.Thread(target=run, daemon=True, name="system-disk-move").start()
    return {"job_id": job.id, "plan": p}


def settle() -> list[str]:
    """At start: a move cut off by a restart is finished (steps switched over) or rolled back
    (the rest). The problems; nothing when there was no move."""
    doc = _journal()
    if not doc.get("items"):
        return []
    _BUSY.add("settle")
    try:
        return _settle(doc)
    finally:
        _BUSY.discard("settle")


def _settle(doc: dict[str, Any]) -> list[str]:
    try:  # the door may still be copying for the web process that went: stopped first
        if (_via("sysmove.halt", halt_here) or {}).get("stopped"):
            logger.warning("[Move] the copy cut off by the restart was stopped; rolling back")
    except (OSError, RuntimeError, ValueError) as e:
        logger.error("[Move] the copy under way could not be stopped, so nothing is rolled back now: %s", e)
        return [str(e)]
    for item in doc["items"]:
        if item.get("state") not in ("done", "rolled_back", "switched"):
            try:
                _roll_back(doc, item)
            except (OSError, RuntimeError, ValueError) as e:
                logger.error("[Move] %s could not be rolled back at start: %s", item.get("name"), e)
    return _go(doc)
