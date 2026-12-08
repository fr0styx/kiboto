"""Checksums, folder sizes and permissions.

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import contextlib
import hashlib
import os
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from backend.api.files.common import _contained
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError, said
from backend.fsutil import prune_protected, unfinished_upload
from backend.ignored_errors import ignored
from backend.services.path_access import check_user_path_access

router = APIRouter()


class ChecksumRequest(BaseModel):
    path: str
    algorithm: str = Field("sha256", pattern="^(sha256|sha1|md5)$")


FOLDER_SIZE_MAX_ENTRIES = 500_000
FOLDER_SIZE_MAX_SECS = 60.0


class FolderSizeRequest(BaseModel):
    path: str
    force_wake: bool = False


class LikeFolderRequest(BaseModel):
    path: str


# where owners and rights are never changed from here: the system's own folders and the apps' data
PROTECTED_PREFIXES = (
    "/boot",
    "/etc",
    "/sys",
    "/proc",
    "/dev",
    "/usr",
    "/bin",
    "/sbin",
    "/var",
    "/appdata",
    "/mnt/user/appdata",
)


def _protected(path: str) -> bool:
    normalized = os.path.abspath(path)
    return any(normalized == p or normalized.startswith(p + "/") for p in PROTECTED_PREFIXES)


class PermissionsUpdateRequest(BaseModel):
    path: str
    mode_octal: str | None = None
    owner: str | None = None
    group: str | None = None
    recursive: bool = False


_FOLDER_SIZE_CACHE: dict[str, tuple[float, float, int, int, int]] = {}
FOLDER_SIZE_CACHE_SECS = 300.0
FOLDER_SIZE_CACHE_MAX = 5000  # folders remembered; the oldest go first


# mounts that are never the same store as the folder being counted: servers on the network
_NETWORK_FS = ("nfs", "nfs4", "cifs", "smb3", "smbfs", "sshfs", "9p", "autofs", "davfs", "ceph", "glusterfs")


def _mount_table() -> dict[str, tuple[str, str]]:
    """Mount point -> (source, type), from /proc/self/mounts; empty when it can't be read."""
    out: dict[str, tuple[str, str]] = {}
    try:
        with open("/proc/self/mounts", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) > 2:
                    out[parts[1].replace("\\040", " ")] = (parts[0].replace("\\040", " "), parts[2])
    except OSError:
        logger.debug("folder sizes: mounts unreadable", exc_info=True)
    return out


def _store(entry: tuple[str, str]) -> str:
    """What holds a mount's files: its pool for ZFS, its device otherwise; "" for a network or FUSE
    mount, which is never counted as the same store as anything."""
    source, fstype = entry
    if fstype.startswith("fuse") or fstype in _NETWORK_FS:
        return ""
    return "zfs:" + source.split("/")[0] if fstype == "zfs" else source


def _dev(path: str) -> int:
    return os.lstat(path).st_dev


class _Bounds:
    """Where a size walk stops (FM-9): the cloud and server folders, and folders where another
    pool, disk, network share or FUSE mount is mounted inside the one being counted. A ZFS dataset
    of the same pool, or a btrfs subvolume, is the same store and is counted."""

    def __init__(self, top: str):
        self.top_dev = _dev(top)
        self.top = top
        self._mounts: dict[str, tuple[str, str]] | None = None
        self._top_store: str | None = None

    def _table(self) -> dict[str, tuple[str, str]]:
        if self._mounts is None:
            self._mounts = _mount_table()
            holder = max(
                (m for m in self._mounts if self.top == m or self.top.startswith(m.rstrip("/") + "/")),
                key=len,
                default="",
            )
            self._top_store = _store(self._mounts[holder]) if holder else ""
        return self._mounts

    def crosses(self, path: str) -> bool:
        from backend.services.remote_guard import under_remotes

        if under_remotes(path):
            return True
        try:
            if _dev(path) == self.top_dev:
                return False
        except OSError:
            return True
        entry = self._table().get(path)
        if entry is None:  # another device number without a mount of its own: a btrfs subvolume
            return False
        own = _store(entry)
        return not own or own != self._top_store


def _walk_size(target: str) -> tuple[int, int, int, bool]:
    """(bytes, files, folders, capped) under a folder; a walk over millions of files stops and
    says "at least" (PERF-25). It stays on the folder's own store (_Bounds)."""
    total_sz = f_count = d_count = 0
    deadline = time.monotonic() + FOLDER_SIZE_MAX_SECS
    bounds = _Bounds(target)
    for root, dirs, files in os.walk(target):
        prune_protected(root, dirs)
        # an upload still arriving is not part of the folder yet (FM-16)
        dirs[:] = [d for d in dirs if not bounds.crosses(os.path.join(root, d)) and not unfinished_upload(d)]
        d_count += len(dirs)
        for f in (n for n in files if not unfinished_upload(n)):
            f_path = os.path.join(root, f)
            with contextlib.suppress(OSError):
                if not os.path.islink(f_path):
                    total_sz += os.path.getsize(f_path)
                f_count += 1
        if f_count + d_count >= FOLDER_SIZE_MAX_ENTRIES or time.monotonic() > deadline:
            return total_sz, f_count, d_count, True
    return total_sz, f_count, d_count, False


_REMEMBER_LOCK = threading.Lock()  # the background counts write while requests read


def _remember_size(target: str, entry: tuple, kept: dict | None = None) -> None:
    """Keeps a count (in `kept`, the sizes by default), the oldest going past FOLDER_SIZE_CACHE_MAX."""
    kept = _FOLDER_SIZE_CACHE if kept is None else kept
    with _REMEMBER_LOCK:
        kept.pop(target, None)
        kept[target] = entry
        while len(kept) > FOLDER_SIZE_CACHE_MAX:
            kept.pop(next(iter(kept)), None)


@router.post(
    "/fs/checksum",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
async def fs_checksum(
    req: ChecksumRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    await asyncio.to_thread(check_user_path_access, req.path, principal)
    target = _contained(req.path, must_exist=True)
    if os.path.isdir(target):
        raise HTTPException(status_code=400, detail="Cannot compute checksum of a directory")

    algo = req.algorithm.lower()
    h = hashlib.new(algo)
    file_size = os.path.getsize(target)

    def _calc_hash():
        with open(target, "rb") as f:
            while chunk := f.read(256 * 1024):
                h.update(chunk)
        return h.hexdigest()

    digest = await asyncio.to_thread(_calc_hash)
    return {
        "status": "ok",
        "path": req.path,
        "algorithm": algo,
        "checksum": digest,
        "size": file_size,
    }


@router.post(
    "/fs/folder-size",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
async def fs_folder_size(
    req: FolderSizeRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    await asyncio.to_thread(check_user_path_access, req.path, principal)
    from backend.services.remote_guard import under_remotes

    if under_remotes(req.path):  # never walked (ADR 0021): a cloud would be listed whole, file by file
        raise HTTPException(status_code=400, detail="Folder sizes are not counted in cloud folders.")
    target = _contained(req.path, must_exist=True)
    if not os.path.isdir(target):
        raise HTTPException(status_code=400, detail="Path is not a directory")

    is_standby = False
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        is_standby = is_backing_disk_in_standby(target)
    except Exception:
        ignored("backend.api.fs.fs_folder_size")
    if is_standby and req.force_wake:  # waking the drive to count is the person's call
        from backend.confirmations import confirm_or_raise

        confirm_or_raise(request, principal, "disk.wake", req.path)
    if is_standby and not req.force_wake:
        return {
            "status": "standby",
            "path": req.path,
            "size": None,
            "files_count": None,
            "dirs_count": None,
            "is_standby": True,
            "cached": False,
            "message": "Drive is in standby mode. Size calculation deferred to prevent spinup.",
        }

    now = time.time()
    try:
        cur_mtime = os.path.getmtime(target)
    except OSError:
        cur_mtime = 0.0

    cached = _FOLDER_SIZE_CACHE.get(target)
    if cached and (now - cached[0]) < FOLDER_SIZE_CACHE_SECS and cached[1] == cur_mtime:
        return {
            "status": "ok",
            "path": req.path,
            "size": cached[2],
            "files_count": cached[3],
            "dirs_count": cached[4],
            "is_standby": False,
            "cached": True,
        }

    total_sz, f_count, d_count, capped = await asyncio.to_thread(_walk_size, target)
    if not capped:
        _remember_size(target, (now, cur_mtime, total_sz, f_count, d_count))

    return {
        "status": "ok",
        "path": req.path,
        "size": total_sz,
        "files_count": f_count,
        "dirs_count": d_count,
        "is_standby": False,
        "cached": False,
        "at_least": capped,
    }


# --- folder sizes for the rows in view (FM-1) ------------------------------------------------------
# The File Explorer asks for the folders it shows. A size known (and the folder unchanged) is
# answered at once; one on a sleeping disk is "asleep" and never counted (nothing here wakes a
# disk); the rest are counted in the background and answered "pending" until they are done.
FOLDER_SIZES_MAX = 200
_SIZE_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="folder-sizes")
_SIZE_PENDING: set[str] = set()
_SIZE_LOCK = threading.Lock()
_SIZE_QUEUE_MAX = 400
_TOO_BIG: dict[str, tuple[float, float, int, int]] = {}  # target -> (at, mtime, bytes so far, items so far)


class FolderSizesRequest(BaseModel):
    paths: list[str] = Field(..., max_length=FOLDER_SIZES_MAX)


def _size_answer(state: str, nbytes: int | None = None, items: int | None = None) -> dict:
    return {"bytes": nbytes, "items": items, "state": state}


def _standby(target: str) -> bool:
    from backend.services.rag_standby import is_backing_disk_in_standby

    try:
        return bool(is_backing_disk_in_standby(target))
    except (OSError, ValueError, KeyError):
        return True  # can't tell: not counted rather than woken


def _count_in_background(target: str) -> None:
    try:
        if _standby(target):
            return  # it went to sleep while waiting: asked again later
        mtime = os.path.getmtime(target)
        nbytes, files, dirs, capped = _walk_size(target)
        if capped:
            _remember_size(target, (time.time(), mtime, nbytes, files + dirs), _TOO_BIG)
        else:
            _remember_size(target, (time.time(), mtime, nbytes, files, dirs))
    except OSError as e:
        logger.debug("[FolderSizes] %s not counted: %s", target, e)
    finally:
        with _SIZE_LOCK:
            _SIZE_PENDING.discard(target)


def _queue_count(target: str) -> None:
    with _SIZE_LOCK:
        if target in _SIZE_PENDING or len(_SIZE_PENDING) >= _SIZE_QUEUE_MAX:
            return  # counting already, or the queue is full: asked again in a few seconds
        _SIZE_PENDING.add(target)
    _SIZE_POOL.submit(_count_in_background, target)


def _known_size(target: str) -> dict | None:
    """A size counted before, while the folder is unchanged (FOLDER_SIZE_CACHE_SECS at most)."""
    now = time.time()
    mtime = os.path.getmtime(target)
    hit = _FOLDER_SIZE_CACHE.get(target)
    if hit and now - hit[0] < FOLDER_SIZE_CACHE_SECS and hit[1] == mtime:
        return _size_answer("ok", hit[2], hit[3] + hit[4])
    big = _TOO_BIG.get(target)
    if big and now - big[0] < FOLDER_SIZE_CACHE_SECS and big[1] == mtime:
        return _size_answer("too_big", big[2], big[3])  # at least this much
    return None


def _one_size(raw: str, principal: AuthenticatedPrincipal) -> dict:
    from backend.services.remote_guard import under_remotes

    if under_remotes(raw):  # the remotes folder or a cloud folder is never walked to count it (ADR 0021)
        return _size_answer("too_big")
    from backend.api.files.browse import asleep_by_words

    if asleep_by_words(raw):  # from the path's words: resolving its links would read the sleeping disk
        return _size_answer("asleep")
    try:
        target = _contained(raw, must_exist=False)
    except HTTPException:
        return _size_answer("denied")
    if _standby(target):  # each folder on its own: the folders of one share can be on different disks
        return _size_answer("asleep")
    try:
        check_user_path_access(raw, principal)
        if not os.path.isdir(target):
            return _size_answer("denied")
        known = _known_size(target)
    except (HTTPException, OSError):
        return _size_answer("denied")
    if known is not None:
        return known
    _queue_count(target)
    return _size_answer("pending")


@router.post(
    "/fs/folder-sizes",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
def fs_folder_sizes(req: FolderSizesRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Sizes of up to 200 folders, for the rows in view (FM-1). Each answers `state`: ok (bytes,
    items), pending (being counted: ask again in a few seconds), asleep (its disk sleeps; never
    woken to count), too_big (counting stopped: bytes and items are at least this) or denied."""
    return {"sizes": {raw: _one_size(raw, principal) for raw in dict.fromkeys(req.paths)}}


@router.get(
    "/fs/permissions",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))],
)
def fs_get_permissions(
    path: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    check_user_path_access(path, principal, allow_list=True)
    target = _contained(path, must_exist=True)
    st = os.stat(target, follow_symlinks=False)
    mode_int = st.st_mode
    octal_str = f"{stat.S_IMODE(mode_int):04o}"
    human_mode = stat.filemode(mode_int)

    owner_name = str(st.st_uid)
    group_name = str(st.st_gid)
    try:
        import pwd

        owner_name = pwd.getpwuid(st.st_uid).pw_name
    except Exception:
        ignored("backend.api.fs.fs_get_permissions")
    try:
        import grp

        group_name = grp.getgrgid(st.st_gid).gr_name
    except Exception:
        ignored("backend.api.fs.fs_get_permissions")

    return {
        "status": "ok",
        "path": path,
        "mode_octal": octal_str,
        "mode_human": human_mode,
        "owner": owner_name,
        "group": group_name,
        "uid": st.st_uid,
        "gid": st.st_gid,
        "is_dir": stat.S_ISDIR(mode_int),
    }


def _set_rights(path: str, mode: int | None, uid: int, gid: int) -> bool:
    """Gives one item the mode and owner asked for; False when the system refused. What already is
    so is not touched (the page always sends the owner and group it loaded). A link is never
    followed: it could point anywhere, Kiboto's own settings included."""
    try:
        st = os.lstat(path)
        if mode is not None and not stat.S_ISLNK(st.st_mode) and stat.S_IMODE(st.st_mode) != mode:
            os.chmod(path, mode)
        if (uid != -1 and uid != st.st_uid) or (gid != -1 and gid != st.st_gid):
            os.lchown(path, uid, gid)
    except OSError as e:
        logger.warning(f"[FS Permissions] Could not chmod/chown {path}: {e}")
        return False
    return True


@router.put(
    "/fs/permissions",
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def fs_update_permissions(
    req: PermissionsUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    await asyncio.to_thread(check_user_path_access, req.path, principal, write=True)
    target = _contained(req.path, must_exist=True)

    # Guard against modifying sensitive system directories and appdata root
    if _protected(target):
        raise HTTPException(
            status_code=403,
            detail="Modifying permissions on protected system roots or /appdata is forbidden",
        )

    mode_int = None
    if req.mode_octal:
        try:
            mode_int = int(req.mode_octal, 8)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid octal mode string") from None
        if not 0 <= mode_int <= 0o7777:
            raise HTTPException(status_code=400, detail="A mode has at most four octal digits (0000-7777)")

    uid = -1
    gid = -1
    if req.owner:
        try:
            import pwd

            uid = pwd.getpwnam(req.owner).pw_uid if not req.owner.isdigit() else int(req.owner)
        except Exception:
            raise HTTPException(status_code=400, detail=f"User {req.owner} not found") from None
    if req.group:
        try:
            import grp

            gid = grp.getgrnam(req.group).gr_gid if not req.group.isdigit() else int(req.group)
        except Exception:
            raise HTTPException(status_code=400, detail=f"Group {req.group} not found") from None

    if not await asyncio.to_thread(_may_change_inside, target, req.recursive):
        raise HTTPException(
            status_code=403, detail="Everything inside is changed only in a shared folder or a folder in one."
        )

    def _apply_permissions() -> tuple[int, list[str]]:
        paths_to_update = [target]
        if req.recursive and os.path.isdir(target):
            for root, dirs, files in os.walk(target):
                prune_protected(root, dirs)
                for d in dirs:
                    paths_to_update.append(os.path.join(root, d))
                for f in files:
                    paths_to_update.append(os.path.join(root, f))
        return len(paths_to_update), [p for p in paths_to_update if not _set_rights(p, mode_int, uid, gid)]

    total, failed = await asyncio.to_thread(_apply_permissions)
    if failed:  # never "updated" when nothing or not all changed (FM-11)
        more = f" and {len(failed) - 1} more of the {total} items" if len(failed) > 1 else ""
        name = os.path.basename(failed[0]) or failed[0]
        raise ApiError(
            403,
            f"The rights of {name}{more} could not be changed: they belong "
            "to an account Kiboto may not change them for.",
            error="rights_not_changed",
            text=said("rights_not_changed", name=name, failed=len(failed), total=total),
            extra={"failed": len(failed), "total": total},
        )
    return {"status": "ok", "path": req.path, "recursive": req.recursive}


@router.post(
    "/fs/permissions/like-folder",
    dependencies=[Depends(require_scope("shares:manage", "storage:admin"))],
)
async def fs_like_folder(
    req: LikeFolderRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Hands what still belongs to the system inside a folder to the folder's people: each such
    file and folder gets the owner and group of the folder it is in, and its right to write.
    What belongs to anyone else is not touched. Returns how many items were looked at ("seen")
    and how many were handed over ("given")."""
    await asyncio.to_thread(check_user_path_access, req.path, principal, write=True)
    target = _contained(req.path, must_exist=True)
    counts = await asyncio.to_thread(_hand_folder_back, target)
    return {"status": "ok", "path": req.path, **counts}


def _in_a_shared_folder(target: str) -> bool:
    """Whether `target` is one of the household's shared folders or inside one (other apps'
    settings, docker.img and VM disks lie beside them, and stay the system's)."""
    from backend.services.shared_folders import in_a_shared_folder

    return in_a_shared_folder(target)


def _may_change_inside(target: str, recursive: bool) -> bool:
    """A change to everything inside a folder walks it: only in a shared folder (see above)."""
    return not recursive or os.path.islink(target) or not os.path.isdir(target) or _in_a_shared_folder(target)


def _hand_folder_back(target: str) -> dict[str, int]:
    """The work of fs_like_folder, off the event loop: a folder that is not protected, walked."""
    from backend import owned

    if _protected(target):
        raise HTTPException(
            status_code=403,
            detail="Modifying permissions on protected system roots or /appdata is forbidden",
        )
    if not os.path.isdir(target) or os.path.islink(target):
        raise HTTPException(status_code=400, detail="This is done for a folder.")
    if not _in_a_shared_folder(target):
        raise HTTPException(status_code=403, detail="This is done for a shared folder or a folder in one.")
    return owned.give_back(target, prune_protected)
