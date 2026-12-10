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
and a pool that the kernel has mounted."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
from typing import Any

from backend import config, door
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.hardware.pal.system_disk import allocated

PART = ".kiboto-moving"
MARK = ".kiboto-move.json"
MARGIN = 1 << 30  # room kept free on the pool beyond what moves
APP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
ISO_SOURCES = ("storage", "data")
ONLY_THESE = "Kiboto moves only machines, installer images and apps' folders."
LINKED = "A folder on the pool on the way to that place is a link: Kiboto copies only into the pool's own folders."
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
        base, top = os.path.realpath(os.path.join(config.POOL_PATH, "appdata")), os.path.join(real, "appdata")
        src, dst = os.path.join(base, name), os.path.join(top, name)
    else:
        raise MoveRefused(ONLY_THESE)
    src, dst = _inside(src, base), _inside(dst, top)
    if _on_a_pool(src, _pools_here()) or os.path.islink(src):
        raise MoveRefused("That folder is not on the system disk.")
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


def _note(dst: str, done: bool, changed: list[str] | None = None, src: str = "") -> None:
    seen = {n: _stamp(os.path.join(src, n)) for n in changed or []} if src else {}
    atomic_write_json(mark_of(dst), {"done": done, "changed": sorted(changed or []), "seen": seen})


def _stamp(path: str) -> list[int]:
    st = os.lstat(path)
    return [st.st_size, st.st_mtime_ns]


def _same_time(a: int, b: int) -> bool:
    """Two modification times (ns) are the same; a file system that keeps whole seconds only has
    the copy's (or the source's) time cut to the second."""
    second = 1_000_000_000
    return a == b or (a // second == b // second and (a % second == 0 or b % second == 0))


def changed_since_copy(kind: str, src: str, dst: str) -> str:
    """The first thing at the source that is no longer as its copy on the pool has it: missing
    from the copy, another kind, a link that points elsewhere, a file of another size or time (a
    file the move changed on purpose: other than when it was copied). "" when nothing changed.
    Names, sizes and times only: reading every file again would take as long as the copy did."""
    seen = (_noted(dst) or {}).get("seen")
    seen = seen if isinstance(seen, dict) else {}
    skip = _skip(kind, dst)
    for top, dirs, files in os.walk(src):
        rel = os.path.relpath(top, src)
        for entry in dirs + files:
            name = os.path.normpath(os.path.join(rel, entry))
            x, y = os.path.join(top, entry), os.path.join(dst, name)
            sx = os.lstat(x)
            try:
                sy = os.lstat(y)
            except OSError:
                return name
            if stat.S_IFMT(sx.st_mode) != stat.S_IFMT(sy.st_mode):
                return name
            if stat.S_ISLNK(sx.st_mode) and os.readlink(x) != os.readlink(y):
                return name
            if not stat.S_ISREG(sx.st_mode):
                continue
            was = seen.get(name) if name in skip else [sy.st_size, sy.st_mtime_ns]
            if was is None:  # changed on purpose, noted before sizes were kept: as before
                continue
            if sx.st_size != was[0] or not _same_time(sx.st_mtime_ns, int(was[1])):
                return name
    return ""


def _noted(dst: str) -> dict[str, Any] | None:
    doc = read_json(mark_of(dst), None)
    return doc if isinstance(doc, dict) else None


def _hash(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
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


def unshare_acls(src: str, copy: str) -> int:
    """The copy takes no ACL from the pool: an entry made in a folder with a default ACL gets that
    ACL, and a group allowed less there (group::r-x with a mask of rw- reads as r--) kept the
    machines' user from writing its own disks. Every ACL the source entry lacks is removed from the
    copy, so each entry has its source's rights exactly. How many were removed."""
    done = 0
    for top, dirs, files in os.walk(copy):
        rel = os.path.relpath(top, copy)
        for entry in dirs + files:  # the top is the copy's own folder, made as the pool makes it
            y = os.path.normpath(os.path.join(top, entry))
            x = os.path.normpath(os.path.join(src, rel, entry))
            if os.path.islink(y) or not os.path.lexists(x):
                continue
            for name in ACLS:
                if _acl(y, name) is not None and _acl(x, name) is None:
                    _drop_acl(y, name)
                    done += 1
    return done


def same_tree(a: str, b: str, skip: frozenset[str] = frozenset()) -> int:
    """Every file, folder and link of `a` is in `b`, the same: kind, owner, mode, ACLs and contents
    (SHA-256; not for the files in `skip`, relative paths the move changed on purpose); MoveRefused
    otherwise. The bytes compared."""
    total = 0
    for top, dirs, files in os.walk(a):
        rel = os.path.relpath(top, a)
        for entry in dirs + files:
            name = os.path.normpath(os.path.join(rel, entry))
            total += _same_entry(name, os.path.join(top, entry), os.path.join(b, name), skip)
    return total


def _same_entry(name: str, x: str, y: str, skip: frozenset[str] = frozenset()) -> int:
    """`y` is the same as `x` (same_tree, for one entry, not inside a folder); the bytes compared."""
    sx = os.lstat(x)
    try:
        sy = os.lstat(y)
    except OSError:
        raise MoveRefused(f"{name} is missing from the copy.") from None
    if (sx.st_mode & 0o170000) != (sy.st_mode & 0o170000):
        raise MoveRefused(f"{name} is not the same kind of file in the copy.")
    if _rights(x) != _rights(y):
        raise MoveRefused(f"{name} has other owners or rights in the copy.")
    if os.path.islink(x):
        if os.readlink(x) != os.readlink(y):
            raise MoveRefused(f"{name} points elsewhere in the copy.")
    elif os.path.isfile(x) and name not in skip:
        if sx.st_size != sy.st_size or _hash(x) != _hash(y):
            raise MoveRefused(f"{name} differs in the copy.")
        return sx.st_size
    return 0


def _only_from(a: str, b: str) -> bool:
    """Everything in `b` (a copy cut off) has the same name and kind in `a`: nothing else is in it."""
    for top, dirs, files in os.walk(b):
        rel = os.path.relpath(top, b)
        for entry in dirs + files:
            x, y = os.path.join(a, rel, entry), os.path.join(top, entry)
            if not os.path.lexists(x) or (os.lstat(x).st_mode & 0o170000) != (os.lstat(y).st_mode & 0o170000):
                return False
    return True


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


def _magic(path: str) -> bytes | None:
    """A regular file's first four bytes, opened without following a link; None for anything else."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    try:
        return os.read(fd, 4) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    finally:
        os.close(fd)


def _rebase(copy: str, src: str, dst: str) -> list[str]:
    """A qcow2 in the copy whose header names its backing file by its full path under `src` names
    the same file under `dst` (only the header changes). The files renamed, relative to the copy."""
    from backend.services import vm_tools

    done = []
    for top, _dirs, files in os.walk(copy):
        for f in files:
            path = os.path.join(top, f)
            if os.path.islink(path) or not os.path.isfile(path):
                continue  # a link copied from the source may lead anywhere
            try:
                refs = vm_tools.header_refs(path)
            except OSError:
                continue
            for kind, ref in refs:
                if kind != "backing" or not os.path.isabs(ref):
                    continue
                ref = os.path.normpath(ref)
                if not ref.startswith(src + "/"):
                    continue
                there = os.path.normpath(os.path.join(copy, os.path.relpath(ref, src)))
                if not there.startswith(copy + "/") or os.path.realpath(there) != there:
                    continue  # outside the copy, or reached through a link
                magic = _magic(there)
                if magic is None:
                    continue
                fmt = "qcow2" if magic == b"QFI\xfb" else "raw"
                _run(["qemu-img", "rebase", "-u", "-F", fmt, "-b", dst + ref[len(src) :], path])
                done.append(os.path.relpath(path, copy))
    return done


def _replace_text(path: str, text: str) -> None:
    """`path` written whole with `text`, keeping its owner and mode. The new text goes into a file
    made new beside it (never one of the names the copied folder may hold, which could be a link
    to a file elsewhere), then takes the old one's place."""
    st = os.lstat(path)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".kiboto-compose-")
    done = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as f:
            f.write(text)
            os.fchmod(f.fileno(), stat.S_IMODE(st.st_mode))
            with contextlib.suppress(PermissionError):
                os.fchown(f.fileno(), st.st_uid, st.st_gid)
        os.replace(tmp, path)
        done = True
    finally:
        if not done:  # failed: the new file goes
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)


def _rewrite_compose(copy: str, olds: list[str], new: str) -> list[str]:
    """An app's own Compose file (and its .env) in the copy names the new folder wherever it named
    the old one, so applying it again keeps the app where it is now. Written whole, with the
    file's owner and mode. The files changed."""
    either = "|".join(re.escape(o) for o in sorted(set(olds), key=len, reverse=True))
    pattern = re.compile(f"(?:{either})" + r"(?=[/:\s'\"]|$)", re.M)
    done = []
    for name in COMPOSE_FILES:
        path = os.path.join(copy, name)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            text = f.read()
        changed = pattern.sub(lambda _m: new, text)
        if changed == text:
            continue
        _replace_text(path, changed)
        done.append(name)
    return done


def _clashes(src: str, dst: str) -> list[str]:
    try:
        return sorted(e for e in os.listdir(src) if os.path.lexists(os.path.join(dst, e)))
    except OSError:
        return []


def _pal() -> Any:
    from backend.hardware.pal_storage import get_storage_platform

    return get_storage_platform()


def _make(path: str) -> str:
    """A folder made as Kiboto makes a share's or a new machine's: a btrfs subvolume or ZFS dataset
    where the pool allows (ADR 0015), else a plain folder. Its kind."""
    make = getattr(_pal(), "_make_share_dir", None)
    if make is None:
        os.mkdir(path, 0o755)
        return "folder"
    return str(make(path))


def _vms_top(dst: str) -> None:
    """The machines' folder on the pool, made as a new machine's place makes it (vm_places)."""
    from backend.services import vm_places

    if not os.path.isdir(dst):
        _make(dst)
        vm_places._give_to_web_user(dst)


def _remove_place(path: str) -> None:
    """A copy removed, with the subvolumes or datasets made in it."""
    from backend.hardware.pal.generic_linux import zfs_dataset_at
    from backend.services import vm_places

    if not os.path.isdir(path):
        return
    if vm_places.kind(path) == "dataset":
        _run(["zfs", "destroy", "-r", "--", zfs_dataset_at(path)], stoppable=False)
        return
    for entry in os.listdir(path):
        inner = os.path.join(path, entry)
        if not os.path.islink(inner) and vm_places.kind(inner) == "subvolume":
            _run(["btrfs", "subvolume", "delete", "--", inner], stoppable=False)
    if vm_places.kind(path) == "subvolume":
        _run(["btrfs", "subvolume", "delete", "--", path], stoppable=False)
    else:
        shutil.rmtree(path)


def _copy_into(src: str, dst: str) -> None:
    """`src`'s files into the folder `dst` (made already, its default ACL taken off first), which
    takes `src`'s own owner and rights; the files keep theirs."""
    for name in ACLS:
        _drop_acl(dst, name)
    _run(["cp", "-a", "--sparse=always", "--", os.path.join(src, "."), dst])


def _copy_machines(src: str, dst: str) -> list[str]:
    """The machines' folder copied in place on the pool, each machine's folder made as a new
    machine's is (a subvolume or dataset of its own); the note beside it says it is not done until
    it is. The files changed (backing-file names)."""
    from backend.services import vm_store

    if os.path.lexists(dst) and (_noted(dst) or {}).get("done") is False:
        _drop_new("vms", src, dst)  # a copy cut off before
    if os.path.lexists(dst) and (not os.path.isdir(dst) or os.listdir(dst)):
        raise MoveRefused(f"{dst} is there already.")
    _vms_top(dst)
    _note(dst, False)
    for entry in sorted(os.listdir(src)):
        if _HALT.is_set():
            raise MoveRefused("The copy was stopped.")
        x, y = os.path.join(src, entry), os.path.join(dst, entry)
        try:  # a machine's own folder (not the images, the shared disk bases or a hidden folder)
            machine = (
                os.path.isdir(x)
                and not os.path.islink(x)
                and entry != "isos"
                and not entry.startswith(("_", "."))
                and bool(vm_store.checked_vm_id(entry))
            )
        except ValueError:
            machine = False
        if machine:
            _make(y)
            _copy_into(x, y)
        else:
            _run(["cp", "-a", "--sparse=always", "--", x, y])
    unshare_acls(src, dst)
    same_tree(src, dst)
    return _rebase(dst, src, dst)


def _copy_folder(kind: str, name: str, src: str, dst: str) -> list[str]:
    """An app's folder or the installer images copied beside their place on the pool, then put
    there (images join the ones there). The files changed (an app's Compose file)."""
    merge = kind == "isos" and os.path.isdir(dst)
    if merge and _clashes(src, dst):
        raise MoveRefused(f"The pool has installer images of the same name: {', '.join(_clashes(src, dst))}.")
    if not merge and os.path.lexists(dst) and (not os.path.isdir(dst) or os.listdir(dst)):
        raise MoveRefused(f"{dst} is there already.")
    part = dst + PART
    shutil.rmtree(part, ignore_errors=True)  # a copy cut off before
    if kind == "isos":
        _vms_top(os.path.dirname(dst))
    else:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.mkdir(part, 0o700)
    made = False
    try:
        _copy_into(src, part)
        unshare_acls(src, part)
        same_tree(src, part)
        changed = []
        if kind == "app":
            olds = [src, os.path.join(config.POOL_PATH, "appdata", name)]
            changed = _rewrite_compose(part, olds, dst)
        made = True
    finally:
        if not made:  # stopped or failed: the half copy goes
            shutil.rmtree(part, ignore_errors=True)
    # the copy is whole: always marked finished (with what it changed, if anything), or the door
    # never lets the source go (sysmove.drop asks for the mark; DOOR-11 found in a trial)
    _note(dst, True, changed, src)  # with the source's stamps of what it changed (looked over again at the drop)
    if merge:
        for entry in os.listdir(part):
            os.rename(os.path.join(part, entry), os.path.join(dst, entry))
        os.rmdir(part)
        return changed
    if os.path.isdir(dst):
        os.rmdir(dst)
    os.rename(part, dst)
    return changed


def _bring_images(src: str, dst: str) -> list[str]:
    """Installer images put in the old folder after it was copied (one uploaded during the move)
    are copied to the pool now, compared, then put beside the others, so the old folder can go
    (OS10-STORAGE-10). The names brought."""
    missing = sorted(e for e in os.listdir(src) if not os.path.lexists(os.path.join(dst, e)))
    if not missing:
        return []
    if not _COPYING.acquire(blocking=False):
        raise MoveRefused("A copy is under way already.")
    part = dst + PART
    try:
        shutil.rmtree(part, ignore_errors=True)
        os.mkdir(part, 0o700)
        made = False
        try:
            for entry in missing:
                _run(["cp", "-a", "--sparse=always", "--", os.path.join(src, entry), os.path.join(part, entry)])
            unshare_acls(src, part)
            for entry in missing:
                x, y = os.path.join(src, entry), os.path.join(part, entry)
                _same_entry(entry, x, y)
                if os.path.isdir(y) and not os.path.islink(y):
                    same_tree(x, y)
            made = True
        finally:
            if not made:  # stopped or failed: the half copy goes
                shutil.rmtree(part, ignore_errors=True)
        for entry in missing:
            os.rename(os.path.join(part, entry), os.path.join(dst, entry))
        os.rmdir(part)
    finally:
        _COPYING.release()
    logger.warning("[Move] %s, put in %s after it was copied, copied to %s too", ", ".join(missing), src, dst)
    return missing


def copy_here(kind: str, name: str, pool: str) -> dict[str, Any]:
    """The door's operation: one thing copied to the pool, compared file by file (rights too), then
    in its place there. The source is left as it is. {"bytes", "changed"}."""
    pool = _pool_here(pool)
    src, dst = pair(kind, name, pool)
    _plain_way(pool, dst)
    if not os.path.isdir(src):
        raise MoveRefused("There is nothing there to move.")
    if not _COPYING.acquire(blocking=False):
        raise MoveRefused("A copy is under way already.")
    try:
        if kind == "vms":
            changed: list[str] = []
            made = False
            try:
                changed = _copy_machines(src, dst)
                made = True
            finally:
                if not made and (_noted(dst) or {}).get("done") is False:  # the half copy goes
                    _drop_new("vms", src, dst)
            _note(dst, True, changed, src)
        else:
            changed = _copy_folder(kind, name, src, dst)
    finally:
        _COPYING.release()
    total = allocated(src)
    logger.warning("[Move] %s copied to %s and compared", src, dst)
    return {"bytes": total, "changed": changed}


def _skip(kind: str, dst: str) -> frozenset[str]:
    """The files the note says the move changed, kept to those it can change: an app's Compose
    files at its top, a machine's disk images."""
    doc = _noted(dst) or {}
    if doc.get("done") is not True:
        return frozenset()
    names = {os.path.normpath(str(n)) for n in doc.get("changed") or [] if isinstance(n, str)}
    if kind == "app":
        return frozenset(n for n in names if n in COMPOSE_FILES)
    return frozenset(n for n in names if not n.startswith(".."))


def _drop_new(kind: str, src: str, dst: str) -> bool:
    """A copy removed (a rollback): one cut off, only when all it holds came from the source; a
    finished one, only when it is still the same as the source but for what the move changed."""
    doc = _noted(dst)
    if not os.path.isdir(dst):
        with contextlib.suppress(FileNotFoundError):
            os.remove(mark_of(dst))
        return False
    try:
        if doc is not None and doc.get("done") is False:
            if not _only_from(src, dst):
                raise MoveRefused("it holds files the source does not")
        else:
            same_tree(src, dst, _skip(kind, dst))  # only a copy of what is still at the source is deleted
    except MoveRefused as e:
        logger.warning("[Move] %s stays: it is not a copy of %s (%s)", dst, src, e)
        return False
    if kind == "isos":
        for entry in os.listdir(src):
            os.remove(os.path.join(dst, entry))
    else:
        _remove_place(dst)
    with contextlib.suppress(FileNotFoundError):
        os.remove(mark_of(dst))
    return True


def drop_here(kind: str, name: str, pool: str, which: str) -> bool:
    """The door's operation. "old": the source, once its copy is in place on the pool. "new": the
    copy (a rollback), only while the source is there and the copy is the source's. True when removed."""
    pool = _pool_here(pool)
    src, dst = pair(kind, name, pool)
    try:
        _plain_way(pool, dst)
    except MoveRefused:
        if which != "new":
            raise
        # a copy is never made through a link, and nothing is deleted through one: a rollback
        # leaves it all as it is
        logger.warning("[Move] nothing removed at %s: a folder on the way there is a link", dst)
        return False
    shutil.rmtree(dst + PART, ignore_errors=True)
    if which == "old":
        if not os.path.isdir(dst) or (_noted(dst) or {}).get("done") is False:
            raise MoveRefused("The copy is not on the pool: the source stays.")
        if not os.path.isdir(src):
            with contextlib.suppress(FileNotFoundError):
                os.remove(mark_of(dst))
            return False
        if kind == "isos":
            _bring_images(src, dst)
            for entry in os.listdir(src):  # each image is on the pool before any goes
                if not os.path.lexists(os.path.join(dst, entry)):
                    raise MoveRefused(f"{entry} is not on the pool: the source stays.")
        changed = changed_since_copy(kind, src, dst)
        if changed:  # written after it was compared (a machine made or changed meanwhile)
            logger.warning("[Move] %s stays: %s changed there after it was copied to %s", src, changed, dst)
            raise MoveRefused(f"{changed} changed after it was copied: the source stays.")
        shutil.rmtree(src)
        with contextlib.suppress(FileNotFoundError):
            os.remove(mark_of(dst))
        return True
    if which != "new" or not os.path.isdir(src):
        return False
    return _drop_new(kind, src, dst)


def place_here(pool: str) -> str:
    """The door's operation: its own record of the machines' place is the pool's vms folder."""
    pool = _pool_here(pool)
    _src, dst = pair("vms", "vms", pool)
    _plain_way(pool, dst)
    if not os.path.isdir(dst):
        raise MoveRefused("The machines are not on the pool yet.")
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
        _via("sysmove.drop", drop_here, kind="vms", name="vms", pool=pool, which="old")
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
    _via("sysmove.drop", drop_here, kind="isos", name=item["name"], pool=doc["pool"], which="old")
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
    _via("sysmove.drop", drop_here, kind="app", name=name, pool=pool, which="old")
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
        _via("sysmove.drop", drop_here, kind=item["kind"], name=item["name"], pool=pool, which="new")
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
