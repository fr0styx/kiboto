"""Previous versions of a file (missing feature 7): the copies kept in snapshots.

Two sources, whichever the file lives on:
  - ZFS: every dataset shows its snapshots under <mountpoint>/.zfs/snapshot/<name>/ (TrueNAS,
    Unraid ZFS pools, any Linux ZFS), found by walking up from the file;
  - btrfs: the share snapshots Kiboto takes itself (snapshot_service, "<share>@auto-...").

Only versions that differ from the file today (and from each other) are listed. A folder's earlier
versions are the snapshots that hold it (D6): each is restored as a copy beside it, or in its place."""

import hashlib
import os
import shutil
import stat
import tempfile
import threading
import time
from typing import Any

from backend import owned
from backend.config import logger
from backend.fsutil import move_dir_to_free_name, move_to_free_name, resolve_within

MAX_VERSIONS = 200
_MAX_WALK = 32


def _zfs_candidates(real: str) -> list[dict[str, Any]]:
    d = os.path.dirname(real)
    for _ in range(_MAX_WALK):
        snapdir = os.path.join(d, ".zfs", "snapshot")
        if os.path.isdir(snapdir):
            rel = os.path.relpath(real, d)
            out = []
            try:
                names = os.listdir(snapdir)
            except OSError:
                return []
            for name in names:
                root = os.path.join(snapdir, name)
                try:
                    created = os.stat(root).st_mtime  # a snapshot's root carries its creation time
                except OSError:
                    continue
                out.append({"id": f"zfs:{name}", "label": name, "root": root, "rel": rel, "created": created})
            return out
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return []


def _share_of(real: str, shares: dict[str, str]) -> str:
    """The share (or a person's private folder, "homes.<folder>") the file is in; "" for none."""
    from backend import places
    from backend.services.snapshot_service import HOMES

    found = max(
        (n for n, mp in shares.items() if real.startswith(mp.rstrip("/") + "/")),
        key=lambda n: len(shares[n]),
        default="",
    )
    homes = os.path.realpath(places.recorded("homes") or "/nonexistent")
    if real.startswith(homes + "/") and len(homes) >= len(shares.get(found, "")):
        return f"{HOMES}.{real[len(homes) + 1 :].split('/', 1)[0]}"
    return found


def _btrfs_candidates(real: str) -> list[dict[str, Any]]:
    """The file's share's snapshots, on the pool that share is on (not always the first). The
    shares are read once, not once per snapshot: each read asks every share's quota."""
    try:
        from backend.services import snapshot_service as snaps

        pal = snaps._pal()
        shares = {
            str(sh.name): os.path.realpath(str(sh.mountpoint))
            for sh in pal.list_shares()
            if getattr(sh, "mountpoint", "")
        }
        pool_id = snaps._pool_of(_share_of(real, shares), pal)
        listed = pal.list_snapshots(pool_id)
    except Exception:
        logger.debug("file_versions: no btrfs snapshots", exc_info=True)
        return []
    lives: dict[str, str] = {}
    out = []
    for snap in listed or []:
        name, path = snap.get("name") or "", snap.get("path") or ""
        if not name or not path:
            continue
        owner = name.split("@", 1)[0] if "@" in name else ""
        if owner not in lives:
            try:
                lives[owner] = shares.get(owner) or os.path.realpath(snaps._live_root(name, pal, pool_id))
            except Exception:  # noqa: BLE001 - a snapshot whose share is gone has no versions here
                lives[owner] = ""
        live = lives[owner]
        if not live or not real.startswith(live.rstrip("/") + "/"):
            continue
        out.append(
            {
                "id": f"btrfs:{name}",
                "label": name,
                "root": os.path.realpath(path),
                "rel": os.path.relpath(real, live),
                "created": float(snap.get("created_at") or 0),
            }
        )
    return out


def _candidates(real: str, folder: bool = False) -> list[dict[str, Any]]:
    found = []
    for c in _zfs_candidates(real) + _btrfs_candidates(real):
        joined = os.path.normpath(os.path.join(os.path.realpath(c["root"]), c["rel"]))
        target = resolve_within(joined, c["root"])
        # a link anywhere in the copy (the file or a folder above it) could lead to another share's
        # file in the same snapshot: only the very path counts (FM-15)
        if target is None or target != joined or not (os.path.isdir(target) if folder else os.path.isfile(target)):
            continue
        st = os.stat(target)
        found.append({**c, "path": target, "size": st.st_size, "mtime": st.st_mtime})
    found.sort(key=lambda c: c["created"], reverse=True)
    return found


def copies(path: str) -> list[dict[str, Any]]:
    """Every kept copy of the file, newest first, whatever it holds (a damaged file's own blocks
    included): id, label, created, size, mtime, rel and path. A file put back after damage
    (damaged_files) tries them one by one, so a copy that reads back whole is found."""
    return [dict(c) for c in _candidates(os.path.realpath(path))]


def is_folder(path: str) -> bool:
    """Whether the item asked about is a folder today (a link is never one)."""
    return os.path.isdir(path) and not os.path.islink(path)


def public_id(version_id: str) -> str:
    """A version's id without the snapshot's name in it, for people who are not administrators of
    files: what is answered is the snapshot's time, never what the snapshots are called (D6)."""
    return "v-" + hashlib.sha256(version_id.encode("utf-8", "replace")).hexdigest()[:20]


def list_versions(path: str) -> list[dict[str, Any]]:
    """The file's earlier versions, newest first: id, label, created, size, mtime. For a folder,
    every snapshot that holds it (its own times say nothing of the files in it changing)."""
    real = os.path.realpath(path)
    if is_folder(real):
        return [
            {"id": c["id"], "label": c["label"], "created": c["created"], "size": 0, "mtime": c["mtime"]}
            for c in _candidates(real, folder=True)[:MAX_VERSIONS]
        ]
    try:
        cur = os.stat(real)
        current = (cur.st_size, int(cur.st_mtime))
    except OSError:
        current = None  # deleted today: every kept copy is a version
    out: list[dict[str, Any]] = []
    seen = {current} if current else set()
    for c in _candidates(real):
        key = (c["size"], int(c["mtime"]))
        if key in seen:
            continue
        seen.add(key)
        out.append({k: c[k] for k in ("id", "label", "created", "size", "mtime")})
        if len(out) >= MAX_VERSIONS:
            break
    return out


AVAILABLE_SECS = 120.0
AVAILABLE_KEPT = 2000
_AVAILABLE: dict[str, tuple[float, int]] = {}  # real path -> (when looked, how many versions)
_AVAILABLE_LOCK = threading.Lock()


def count_versions(path: str) -> int:
    """How many earlier versions the file has, remembered for a couple of minutes per file, so
    the File Explorer can ask on every right-click (FM-1). The caller checks the disk is awake."""
    real = os.path.realpath(path)
    now = time.monotonic()
    hit = _AVAILABLE.get(real)
    if hit and now - hit[0] < AVAILABLE_SECS:
        return hit[1]
    count = len(list_versions(real))
    with _AVAILABLE_LOCK:
        _AVAILABLE.pop(real, None)
        _AVAILABLE[real] = (now, count)
        while len(_AVAILABLE) > AVAILABLE_KEPT:
            _AVAILABLE.pop(next(iter(_AVAILABLE)), None)
    return count


def version_path(path: str, version_id: str, folder: bool = False) -> str:
    """Where one version's bytes are (looked up again, never taken from the request); the id as
    listed to an administrator or to anyone else (public_id)."""
    return _find(path, version_id, folder)["path"]


def _find(path: str, version_id: str, folder: bool) -> dict[str, Any]:
    for c in _candidates(os.path.realpath(path), folder=folder):
        if version_id in (c["id"], public_id(c["id"])):
            return c
    raise FileNotFoundError("That version isn't there any more.")


def version_size(src: str) -> int:
    """The bytes a restore of this version writes: the file, or every file in the folder."""
    if not is_folder(src):
        return os.lstat(src).st_size
    total = 0
    for at, _dirs, files in os.walk(src):
        for name in files:
            try:
                total += os.lstat(os.path.join(at, name)).st_size
            except OSError:
                continue
    return total


def restore_version(
    path: str,
    version_id: str,
    overwrite: bool = False,
    binned: list[str] | None = None,
    beside: str = "",
    *,
    expected_inode: int | None = None,
) -> str:
    """Copies a version back: beside the file as "<name> (version YYYY-MM-DD HHMM)" (or as
    `beside`, the name a caller chose), or over it.
    Over it, the file as it is now goes to the Recycle Bin first, where its disk has one, and its
    name there is added to `binned` (SET-05: "Replace current" overwrote it with no copy). A folder
    comes back the same way, as it was in the snapshot (D6). A copy never lands on anything: its
    name is claimed when it is complete (fsutil.move_to_free_name)."""
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS

    # the item itself, resolved: a symlink in a share must not lead the copy outside the shares
    real = resolve_within(path, ALLOWED_BROWSE_ROOTS)
    if real is None:
        raise PermissionError("That file leads outside the shared folders.")
    if is_folder(real):
        if expected_inode is not None:
            raise OSError("The damaged file was replaced by a folder.")
        return _restore_folder(real, _find(path, version_id, True), overwrite, binned)
    src = version_path(path, version_id)
    folder = os.path.dirname(real)
    try:
        before: os.stat_result | None = os.lstat(real)  # whose the file is now: the version kept is root's
    except OSError:
        before = None
    fd, tmp = tempfile.mkstemp(prefix=".kiboto-restore-", dir=folder)
    os.close(fd)
    try:
        try:
            _copy_file(src, tmp)
        except PermissionError:  # only its owner may read it: said without the snapshot's path (T37)
            raise PermissionError(f"{os.path.basename(real)} can't be read by Kiboto in that version.") from None
        stem, ext = os.path.splitext(os.path.basename(real))
        name = beside or f"{stem} (version {_stamp(os.stat(src).st_mtime)}){ext}"
        return put_in_place(tmp, real, overwrite, binned, name, before, expected_inode=expected_inode)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def put_in_place(
    tmp: str,
    real: str,
    overwrite: bool,
    binned: list[str] | None,
    name: str,
    before: os.stat_result | None = None,
    *,
    expected_inode: int | None = None,
) -> str:
    """A finished copy `tmp` (in the item's folder) becomes the item: over it, the item as it is
    now going to the Recycle Bin first (nothing is replaced where no bin takes it), or beside it
    as `name` under a free name. `before`: whose the item was, which the copy is given."""
    owned.like_before(tmp, before)
    if overwrite:
        if expected_inode is not None and os.lstat(real).st_ino != expected_inode:
            raise OSError("The damaged file has changed since the check.")
        _bin_current(real, binned)
        os.replace(tmp, real)  # one step: the file is never half-written
        return real
    dest = move_to_free_name(tmp, os.path.dirname(real), name)
    if dest is None:
        raise FileExistsError("Too many copies of that version are here already.")
    return dest


def _stamp(when: float) -> str:
    return time.strftime("%Y-%m-%d %H%M", time.localtime(when))


NO_BIN = "There is no Recycle Bin on this drive for the item as it is now, so it was not replaced. Restore it beside it instead."


def _bin_current(real: str, binned: list[str] | None) -> None:
    """The item as it is now goes to a Recycle Bin on its disk: its share's, or one at the top of its
    own filesystem. Where none takes it, nothing is replaced (FileExistsError): Replace never
    deletes for good (A11-REL-8)."""
    from backend.services import recycle_bin

    if not os.path.lexists(real) or os.path.islink(real):
        return
    kept = recycle_bin.bin_by_rename(real, real)
    if not kept and not recycle_bin.bin_for(real) and (other := recycle_bin.same_disk_bin(real)):
        kept = recycle_bin.move_to_bin(real, other, real, True)
    if not kept:
        raise FileExistsError(NO_BIN)
    if binned is not None:
        binned.append(kept)


_SET_ID = stat.S_ISUID | stat.S_ISGID


def _copy_file(src: str, dst: str) -> None:
    shutil.copyfile(src, dst, follow_symlinks=False)
    had = os.stat(src)
    os.chmod(dst, stat.S_IMODE(had.st_mode) & ~_SET_ID)
    os.utime(dst, ns=(had.st_atime_ns, had.st_mtime_ns))


def _copy_tree(src: str, dst: str) -> None:
    """A folder copied whole, links as links, without set-id bits: the web process may not set them
    (RestrictSUIDSGID), and owned.like_source gives a folder its set-group-id back as root. A file
    Kiboto cannot read stops the copy with PermissionError, said in plain words by the caller."""
    os.mkdir(dst, 0o700)
    with os.scandir(src) as entries:
        for e in entries:
            to = os.path.join(dst, e.name)
            if e.is_symlink():
                os.symlink(os.readlink(e.path), to)
            elif e.is_dir(follow_symlinks=False):
                _copy_tree(e.path, to)
            elif e.is_file(follow_symlinks=False):
                _copy_file(e.path, to)
            # sockets, fifos and devices are not copied back
    had = os.stat(src)
    os.chmod(dst, stat.S_IMODE(had.st_mode) & ~_SET_ID)
    os.utime(dst, ns=(had.st_atime_ns, had.st_mtime_ns))


def _restore_folder(real: str, version: dict[str, Any], overwrite: bool, binned: list[str] | None) -> str:
    """A folder as it was in the snapshot, whole, with its owners as they were (owned.like_source):
    built in a hidden folder beside it, then put in its place (the folder as it is now goes to the
    Recycle Bin) or beside it under a free name."""
    src, parent = version["path"], os.path.dirname(real)
    stage = tempfile.mkdtemp(prefix=".kiboto-restore-", dir=parent)
    built = os.path.join(stage, "copy")
    try:
        try:
            _copy_tree(src, built)
        except PermissionError as e:  # a file only its owner may read (T37): said, never a 500
            what = os.path.basename(str(e.filename or "")) or "Something in it"
            raise PermissionError(f"{what} can't be read by Kiboto, so the folder was not restored.") from None
        if overwrite:
            _bin_current(real, binned)  # or nothing is replaced
            os.rename(built, real)
            dest: str | None = real
        else:
            name = f"{os.path.basename(real)} (version {_stamp(version['created'])})"  # the snapshot's time
            dest = move_dir_to_free_name(built, parent, name)
            if dest is None:
                raise FileExistsError("Too many copies of that version are here already.")
        owned.like_source(src, dest)
        return dest
    finally:
        shutil.rmtree(stage, ignore_errors=True)
