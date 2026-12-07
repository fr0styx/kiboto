"""Previous versions of a file (missing feature 7): the copies kept in snapshots.

Two sources, whichever the file lives on:
  - ZFS: every dataset shows its snapshots under <mountpoint>/.zfs/snapshot/<name>/ (TrueNAS,
    Unraid ZFS pools, any Linux ZFS), found by walking up from the file;
  - btrfs: the share snapshots Kiboto takes itself (snapshot_service, "<share>@auto-...").

Only versions that differ from the file today (and from each other) are listed."""

import os
import shutil
import tempfile
import threading
import time
from typing import Any

from backend import owned
from backend.config import logger
from backend.fsutil import resolve_within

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


def _candidates(real: str) -> list[dict[str, Any]]:
    found = []
    for c in _zfs_candidates(real) + _btrfs_candidates(real):
        joined = os.path.normpath(os.path.join(os.path.realpath(c["root"]), c["rel"]))
        target = resolve_within(joined, c["root"])
        # a link anywhere in the copy (the file or a folder above it) could lead to another share's
        # file in the same snapshot: only the very path counts (FM-15)
        if target is None or target != joined or not os.path.isfile(target):
            continue
        st = os.stat(target)
        found.append({**c, "path": target, "size": st.st_size, "mtime": st.st_mtime})
    found.sort(key=lambda c: c["created"], reverse=True)
    return found


def list_versions(path: str) -> list[dict[str, Any]]:
    """The file's earlier versions, newest first: id, label, created, size, mtime."""
    real = os.path.realpath(path)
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


def version_path(path: str, version_id: str) -> str:
    """Where one version's bytes are (looked up again, never taken from the request)."""
    real = os.path.realpath(path)
    for c in _candidates(real):
        if c["id"] == version_id:
            return c["path"]
    raise FileNotFoundError("That version isn't there any more.")


def restore_version(path: str, version_id: str, overwrite: bool = False, binned: list[str] | None = None) -> str:
    """Copies a version back: beside the file as "<name> (version YYYY-MM-DD HHMM)", or over it.
    Over it, the file as it is now goes to the Recycle Bin first, where its disk has one, and its
    name there is added to `binned` (SET-05: "Replace current" overwrote it with no copy)."""
    from backend.services import recycle_bin
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS

    src = version_path(path, version_id)
    # the file itself, resolved: a symlink in a share must not lead the copy outside the shares
    real = resolve_within(path, ALLOWED_BROWSE_ROOTS)
    if real is None:
        raise PermissionError("That file leads outside the shared folders.")
    folder = os.path.dirname(real)
    try:
        before: os.stat_result | None = os.lstat(real)  # whose the file is now: the version kept is root's
    except OSError:
        before = None
    if overwrite:
        fd, tmp = tempfile.mkstemp(prefix=".kiboto-restore-", dir=folder)
        os.close(fd)
        try:
            shutil.copy2(src, tmp)
            owned.like_before(tmp, before)
            recycle_dir = recycle_bin.bin_for(real) or recycle_bin.same_disk_bin(real)
            if recycle_dir and os.path.lexists(real) and not os.path.islink(real):
                kept = recycle_bin.move_to_bin(real, recycle_dir, real, True)
                if kept and binned is not None:
                    binned.append(kept)
            os.replace(tmp, real)  # one step: the file is never half-written
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return real
    stem, ext = os.path.splitext(os.path.basename(real))
    stamp = time.strftime("%Y-%m-%d %H%M", time.localtime(os.stat(src).st_mtime))
    dest = os.path.join(folder, f"{stem} (version {stamp}){ext}")
    n = 2
    while os.path.lexists(dest):
        dest = os.path.join(folder, f"{stem} (version {stamp}) {n}{ext}")
        n += 1
    shutil.copy2(src, dest)
    owned.like_before(dest, before)
    return dest
