"""Folder listings (local and remote), the browsable roots and new folders.

Part of backend/api/fs.py, split out by ARC-5."""

import asyncio
import contextlib
import copy
import errno
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request

import backend.config as config
from backend import owned, places
from backend.api.files.common import _contained
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import logger
from backend.errors import ApiError, said
from backend.fsutil import is_protected, resolve_within, root_for
from backend.ignored_errors import ignored
from backend.models.schemas import MkdirRequest
from backend.services import remote_meta
from backend.services.path_access import ALLOWED_BROWSE_ROOTS, _is_files_admin, check_user_path_access
from backend.services.standby_paths import (
    asleep_by_words,
    disk_standby,
    folder_asleep,
    raise_drive_asleep,
)

_disk_standby = disk_standby

FLASH_CONFIG = "/boot/config"  # Unraid's flash drive keeps its settings here

router = APIRouter()


def _scan_remote_dir_isolated(real: str, dirs_only: bool) -> list[dict[str, Any]]:
    """Scans a remote FUSE directory in an isolated subprocess with a 2.5s SIGKILL timeout.
    Prevents stalled Rclone/WebDAV mounts from hanging the Python asyncio threadpool or workers.
    """
    cmd = [
        sys.executable,
        "-c",
        (
            "import os, sys, json\n"
            "path = sys.argv[1]\n"
            "dirs_only = sys.argv[2] == '1'\n"
            "out = []\n"
            "try:\n"
            "    with os.scandir(path) as it:\n"
            "        for e in it:\n"
            "            try:\n"
            "                is_dir = e.is_dir(follow_symlinks=False)\n"
            "                if dirs_only and not is_dir:\n"
            "                    continue\n"
            "                sz = e.stat(follow_symlinks=False).st_size if not is_dir else 0\n"
            "                out.append({'name': e.name, 'path': e.path, 'is_dir': is_dir, 'size': sz})\n"
            "            except (OSError, PermissionError):\n"
            "                pass\n"
            "except Exception as err:\n"
            "    sys.stderr.write(str(err))\n"
            "    sys.exit(2)\n"
            "print(json.dumps(out))\n"
        ),
        real,
        "1" if dirs_only else "0",
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        stdout, stderr = proc.communicate(timeout=2.5)
        if proc.returncode == 0 and stdout:
            return json.loads(stdout.strip())
        elif proc.returncode == 2:
            detail = stderr.strip() if stderr else "Unable to read remote directory."
            raise HTTPException(status_code=500, detail=f"Remote directory error: {detail}")
        return []
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        logger.warning(f"[FUSE] Remote scandir timed out after 2.5s for {real}")
        raise HTTPException(
            status_code=504,
            detail={
                "code": "FUSE_TIMEOUT",
                "path": real,
                "message": "Remote storage mount timed out after 2.5s. Storage endpoint may be unreachable.",
            },
        ) from None


def _bin_view(real: str, principal: AuthenticatedPrincipal | None) -> dict[str, Any]:
    """A Recycle Bin opened in the File Explorer shows every bin's items this person may open,
    newest first: each share has its own bin, and the sidebar's is only the top one (REL-15)."""
    from backend.api.files.trash import bin_listing

    out = []
    listing = bin_listing(principal) if principal else {"items": [], "asleep": []}
    for item in listing["items"]:
        out.append(
            {
                "name": item["name"],
                "path": item["path"],
                "is_dir": item["is_dir"],
                "size": item["size"],
                "mtime": float(item["deleted_at"]),
                "deleted_at": int(item["deleted_at"]),  # the Deleted column sorts by it (filesui-b)
                "mode": "0755" if item["is_dir"] else "0644",
                "is_symlink": False,
                "ext": "" if item["is_dir"] else os.path.splitext(item["name"])[1].lower(),
                "trash_id": item["id"],
                "original_path": item["original_path"] or "",
                "leaves_at": item.get("leaves_at", 0),
            }
        )
    return {
        "current": real,
        "roots": list(ALLOWED_BROWSE_ROOTS),
        "dirs": out,
        "recycle_bin": True,
        "bins_asleep": len(listing.get("asleep") or []),
        "leaving_soon": listing.get("leaving_soon", 0),
        "bin_rules": listing.get("rules") or {},
    }


def _handle_browse_logic(path: str, dirs_only: bool, principal: AuthenticatedPrincipal | None = None):
    real = _contained(path or ALLOWED_BROWSE_ROOTS[0])
    if os.path.basename(real.rstrip("/")) == ".RecycleBin" and not dirs_only:
        return _bin_view(real, principal)
    result = _handle_browse_logic_unfiltered(path, dirs_only, principal)
    if principal is not None and isinstance(result, dict):  # others' own cloud accounts: never listed (ADR 0021)
        from backend.services.remote_meta import others_personal

        result["dirs"] = [
            e for e in result.get("dirs", []) if not others_personal(e.get("path", ""), principal.username or "")
        ]
    if principal is None or _is_files_admin(principal) or not isinstance(result, dict):
        return result
    from backend.services.share_access import level_for

    username = principal.username or ""
    result["dirs"] = [
        e for e in result.get("dirs", []) if e.get("name") == ".." or level_for(username, e.get("path", "")) != "none"
    ]
    return result


browse_folder = _handle_browse_logic  # the family portal lists folders the same way


def _browse_remote_entries(
    real: str,
    dirs_only: bool,
    is_homes_dir: bool,
    is_admin: bool,
    principal: AuthenticatedPrincipal | None,
) -> list[dict[str, Any]]:
    """Read, filter, and normalize entries from an isolated FUSE remote mount."""
    remote_entries = _scan_remote_dir_isolated(real, dirs_only)
    remote_entries.sort(key=lambda x: x["name"])
    items: list[dict[str, Any]] = []
    for item in remote_entries:
        if is_protected(str(item.get("path") or "")):
            continue
        if is_homes_dir and not is_admin and principal:
            if item["name"].lower() != (principal.username or "").lower():
                continue
        item.setdefault("mtime", 0.0)
        item.setdefault("mode", "0755" if item.get("is_dir") else "0644")
        item.setdefault("is_symlink", False)
        if "ext" not in item:
            item["ext"] = os.path.splitext(item["name"])[1].lower() if not item.get("is_dir") else ""
        items.append(item)
    return items


def _scan_local_dir_entries(
    real: str,
    is_homes_dir: bool,
    is_admin: bool,
    principal: AuthenticatedPrincipal | None,
) -> tuple[bool, list[Any]]:
    """Scan local directory via scandir (with listdir fallback), auto-provisioning user home if needed."""
    try:
        with os.scandir(real) as it:
            scanned_entries: list[Any] = list(it)
        use_scandir = True
    except (TypeError, AttributeError, OSError):
        try:
            scanned_entries = os.listdir(real)
            use_scandir = False
        except PermissionError:
            raise HTTPException(status_code=403, detail="Permission denied.") from None
        except OSError as e:
            logger.warning("[BROWSE] listdir failed for %s: %s", real, e)
            raise HTTPException(status_code=500, detail="Unable to read directory.") from e

    if is_homes_dir and not is_admin and principal and principal.username:
        user_home_name = principal.username.lower()
        user_home_path = os.path.join(real, user_home_name)
        if not os.path.exists(user_home_path):
            try:
                # made as every home is (its own dataset or subvolume, its owner and quota), never a
                # plain folder of Kiboto's
                from backend.services import user_spaces
                from backend.users_db import get_user_by_username

                person = get_user_by_username(principal.username) or {}
                user_spaces.ensure_home(principal.username, int(person.get("storage_quota_bytes") or 0))
                if use_scandir:
                    with os.scandir(real) as it:
                        scanned_entries = list(it)
                elif user_home_name not in scanned_entries:
                    scanned_entries.append(user_home_name)
            except (OSError, RuntimeError) as e:  # RuntimeError: the host door refused it
                logger.warning(f"[BROWSE] Failed to auto-provision home directory {user_home_path}: {e}")

    filtered = [
        e
        for e in scanned_entries
        if (e.name if use_scandir else str(e)) != ".RecycleBin"
        and not is_protected(os.path.join(real, e.name if use_scandir else str(e)))
    ]
    return use_scandir, filtered


def _handle_browse_logic_unfiltered(path: str, dirs_only: bool, principal: AuthenticatedPrincipal | None = None):
    real = _contained(path or ALLOWED_BROWSE_ROOTS[0])
    if not os.path.isdir(real):
        raise HTTPException(status_code=400, detail="Not a directory.")
    out = []
    root = root_for(real, ALLOWED_BROWSE_ROOTS)
    if root and real != root:
        parent_dir = os.path.dirname(real)
        parent_mtime = 0.0
        with contextlib.suppress(OSError):
            parent_mtime = os.path.getmtime(parent_dir)
        out.append(
            {
                "name": "..",
                "path": parent_dir,
                "is_dir": True,
                "size": 0,
                "mtime": parent_mtime,
                "mode": "0755",
                "is_symlink": False,
                "ext": "",
            }
        )

    is_admin = not principal or (
        principal.role_id in ("superadmin", "storage_admin")
        or principal.has_scope("shares:manage")
        or principal.has_scope("*")
    )
    is_homes_dir = places.home_owner(real) == ""  # only the real homes folders (OS9-FILESMEDIA-5)

    # FUSE Isolation for remote mounts under /mnt/remotes/*
    if real.startswith("/mnt/remotes/") and real != "/mnt/remotes":
        out.extend(_browse_remote_entries(real, dirs_only, is_homes_dir, is_admin, principal))
        return _remote_listing(real, out)

    use_scandir, scanned_entries = _scan_local_dir_entries(real, is_homes_dir, is_admin, principal)
    if use_scandir:
        scanned_entries.sort(key=lambda x: x.name.lower())
        for entry in scanned_entries:
            e = entry.name
            if is_homes_dir and not is_admin and principal:
                if e.lower() != (principal.username or "").lower():
                    continue
            full = entry.path
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                if dirs_only and not is_dir:
                    continue
                is_symlink = entry.is_symlink()
                if is_symlink and resolve_within(full, ALLOWED_BROWSE_ROOTS) is None:
                    continue
                st = entry.stat(follow_symlinks=False)
                sz = st.st_size if not is_dir and not is_symlink else 0
                mtime = st.st_mtime
                mode = f"{stat.S_IMODE(st.st_mode):04o}" if hasattr(stat, "S_IMODE") else "0644"
            except (OSError, PermissionError):
                is_dir = real == "/mnt/remotes"
                is_symlink = False
                sz = 0
                mtime = 0.0
                mode = "0755" if real == "/mnt/remotes" else "0644"
            ext = os.path.splitext(e)[1].lower() if not is_dir else ""
            out.append(
                {
                    "name": e,
                    "path": full,
                    "is_dir": is_dir,
                    "size": sz,
                    "mtime": mtime,
                    "mode": mode,
                    "is_symlink": is_symlink,
                    "ext": ext,
                }
            )
    else:
        for e in sorted(scanned_entries):
            if is_homes_dir and not is_admin and principal:
                if e.lower() != (principal.username or "").lower():
                    continue
            full = os.path.join(real, e)
            is_dir = os.path.isdir(full)
            if dirs_only and not is_dir:
                continue
            is_symlink = os.path.islink(full)
            if is_symlink and resolve_within(full, ALLOWED_BROWSE_ROOTS) is None:
                continue
            sz = 0
            mtime = 0.0
            mode = "0755" if is_dir else "0644"
            with contextlib.suppress(OSError):
                st = os.stat(full, follow_symlinks=False)
                if not is_dir and not is_symlink:
                    sz = st.st_size
                mtime = st.st_mtime
                mode = f"{stat.S_IMODE(st.st_mode):04o}"
            ext = os.path.splitext(e)[1].lower() if not is_dir else ""
            out.append(
                {
                    "name": e,
                    "path": full,
                    "is_dir": is_dir,
                    "size": sz,
                    "mtime": mtime,
                    "mode": mode,
                    "is_symlink": is_symlink,
                    "ext": ext,
                }
            )

    if real == "/mnt/remotes":
        try:
            from backend.services.rclone_engine import get_rclone_engine

            engine = get_rclone_engine()
            existing_names = {x["name"] for x in out}
            for r in engine.list_remotes():
                if r.get("is_mounted") and r.get("name") not in existing_names:
                    r_path = r.get("mount_path") or os.path.join(real, r["name"])
                    out.append(
                        {
                            "name": r["name"],
                            "path": r_path,
                            "is_dir": True,
                            "size": 0,
                            "mtime": time.time(),
                            "mode": "0755",
                            "is_symlink": False,
                            "ext": "",
                        }
                    )
        except Exception:
            ignored("backend.api.fs._handle_browse_logic_unfiltered")

    out = _without_people(real, out)
    return _listing(principal, real, out, {e.name if use_scandir else str(e) for e in scanned_entries})


def _listing(principal: AuthenticatedPrincipal | None, real: str, out: list[Any], names: set[str]) -> dict[str, Any]:
    """A folder as the page gets it. Labels of things deleted outside the File Explorer (over SMB, by
    an app) go with this listing, and the page is told how many (`labels_gone`)."""
    from backend.api.files import labels

    listing: dict[str, Any] = {"current": real, "roots": list(ALLOWED_BROWSE_ROOTS), "dirs": out}
    part = whole_folder(real)
    if part:
        listing["whole_folder"] = part
    if principal is not None and own_folder(principal, real):
        listing["own_folder"] = True  # the page offers this person their folder's earlier versions (E3)
    gone = labels.gone_from(principal, real, names)
    if gone:
        listing["labels_gone"] = gone
    return listing


# the folders of /mnt that are not one drive's part of the shared folders
_NOT_A_PART = frozenset({"user", "user0", "remotes", "disks", "addons", "rootshare", "storage"})
UNRAID_SHARES = "/mnt/user"


def own_folder(principal: Any, real: str) -> bool:
    """Whether this folder is the person's own private folder (its top), whose snapshots they may
    browse themselves (E3)."""
    from backend import places
    from backend.services.snapshot_service import HOMES, own_share

    share = own_share(principal)
    root = places.recorded("homes")
    if not share or not root:
        return False
    return os.path.normpath(real) == os.path.join(os.path.normpath(root), share[len(HOMES) + 1 :])


def whole_folder(real: str) -> dict[str, str] | None:
    """On Unraid a pool's or an array disk's folder (/mnt/<pool>/<share>/...) holds only the files
    kept on that drive; the shared folder (/mnt/user/<share>/...) has them all. A folder opened
    through the pool showed a few of its files, or none, with nothing to say why. The listing
    names the whole folder and the drive. Only the shared folder's top is looked at: Unraid knows
    its shares without a disk, while a deeper look could wake one."""
    parts = real.strip("/").split("/")
    if len(parts) < 3 or parts[0] != "mnt" or parts[1] in _NOT_A_PART:
        return None
    from backend.hardware.pal.base import PlatformType
    from backend.hardware.pal_storage import get_storage_platform

    if get_storage_platform().get_platform_type() != PlatformType.UNRAID:
        return None
    if not os.path.isdir(os.path.join(UNRAID_SHARES, parts[2])):
        return None
    return {"path": os.path.join(UNRAID_SHARES, *parts[2:]), "on": parts[1]}


WRITE_SCOPES = ("shares:manage", "shares:user_write", "storage:write", "storage:admin")
SortBy = Literal["name", "size", "mtime", "kind", "type"]  # "type" is the page's older word for kind
_DIGITS = re.compile(r"(\d+)")


def _natural(name: str) -> tuple:
    """ "file 2" before "file 10", letters without case, as the page sorts names."""
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t.casefold()) for t in _DIGITS.split(name) if t)


def _sort_key(sort: str):
    if sort == "size":
        return lambda e: (e.get("size") or 0, _natural(e.get("name") or ""))
    if sort == "mtime":
        return lambda e: (e.get("mtime") or 0, _natural(e.get("name") or ""))
    if sort in ("kind", "type"):
        return lambda e: ((e.get("ext") or "").lower(), _natural(e.get("name") or ""))
    return lambda e: _natural(e.get("name") or "")


def shaped(result: dict[str, Any], sort: str | None, order: str, hidden: str | None) -> dict[str, Any]:
    """A listing as the File Explorer pages through it (FM-1): a folder's size is null (unknown, not
    0), hidden items (a leading dot) left out when hidden=0 and counted, and the rest sorted on
    the server, folders first, ".." always on top."""
    entries = result.get("dirs") or []
    up = [e for e in entries if e.get("name") == ".."]
    rest = [e for e in entries if e.get("name") != ".."]
    for e in entries:
        if e.get("is_dir") and "trash_id" not in e:
            e["size"] = None
    out = dict(result)
    if hidden == "0":
        shown = [e for e in rest if not str(e.get("name") or "").startswith(".")]
        out["hidden_count"] = len(rest) - len(shown)
        rest = shown
    if sort:
        desc, key = order == "desc", _sort_key(sort)
        folders = sorted((e for e in rest if e.get("is_dir")), key=key, reverse=desc)
        rest = folders + sorted((e for e in rest if not e.get("is_dir")), key=key, reverse=desc)
    out["dirs"] = up + rest
    return out


def can_write(path: str, principal: AuthenticatedPrincipal | None) -> bool:
    """Whether this person may change things in this folder: a right to write and the folder's level."""
    if principal is None or not any(principal.has_scope(s) for s in WRITE_SCOPES):
        return False
    try:
        check_user_path_access(path, principal, write=True)
    except HTTPException:
        return False
    return True


def locked_encrypted(path: str) -> bool:
    """Whether `path` is in an encrypted shared folder that is locked now (on ZFS or not): its place
    is empty and nobody may write there, so Files says it is locked, not an empty folder to fill.
    From the records and the kernel's mounts: it touches no drive."""
    from backend.services import encrypted_share_state, folder_zfs_state

    return bool(encrypted_share_state.locked_place(path)) or folder_zfs_state.locked(path)


def cached_listing(path: str, dirs_only: bool, principal: AuthenticatedPrincipal | None, view: tuple) -> dict:
    """The shaped listing, read from the disk once per (person, folder, change time, sort, hidden)
    and kept for its next pages (FM-1); `view` is (sort, order, hidden, fresh)."""
    from backend.services import listing_cache

    sort, order, hidden, fresh = view
    real = _contained(path or ALLOWED_BROWSE_ROOTS[0])
    if os.path.basename(real.rstrip("/")) == ".RecycleBin" and not dirs_only:
        return shaped(_bin_view(real, principal), sort, order, hidden)  # many bins: never kept
    try:
        mtime_ns = os.stat(real).st_mtime_ns
    except OSError:
        mtime_ns = -1
    who = (getattr(principal, "username", "") or "", getattr(principal, "role_id", "") or "")
    key = (*who, real, dirs_only, sort or "", order, hidden or "")
    hit = None if fresh else listing_cache.get(key, mtime_ns)
    if hit is not None:
        return {k: v for k, v in hit.items() if k != "labels_gone"}  # told once, with the first read
    result = shaped(_handle_browse_logic(path, dirs_only, principal), sort, order, hidden)
    listing_cache.put(key, mtime_ns, result)
    return result


@router.get("/browse", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))])
async def browse(
    request: Request,
    path: str = "",
    dirs_only: str = "0",
    limit: int | None = None,
    offset: int = 0,
    sort: SortBy | None = None,
    order: Literal["asc", "desc"] = "asc",
    hidden: Literal["0", "1"] | None = None,
    fresh: str = "0",
    no_wake: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """A folder's entries. With `limit`, one page of them and the `total` (PERF-25); without it,
    all of them as before. A folder on a sleeping disk is listed only once the person confirms
    waking it (428 confirmation_required, action folder.wake): listing it would spin it up.

    FM-1: the folder is read once and its pages served from memory while it is unchanged (a
    short while at most; `fresh=1` reads it again), sorted here with `sort` and `order` (folders
    first), hidden items left out with `hidden=0` (`hidden_count` says how many); `can_write` says
    whether the person may change things in it, and a folder's `size` is null (unknown). In a locked
    encrypted shared folder `locked` is true and `can_write` false: its empty place is not a folder."""
    # asked before the access check: it resolves the folder's links, which reads the sleeping disk
    if no_wake:
        if await asyncio.to_thread(asleep_by_words, path or ALLOWED_BROWSE_ROOTS[0]):
            raise_drive_asleep(path)
        if await asyncio.to_thread(folder_asleep, path):
            raise_drive_asleep(path)
    elif await asyncio.to_thread(folder_asleep, path):
        from backend.confirmations import confirm_or_raise

        confirm_or_raise(request, principal, "folder.wake", path)
    await asyncio.to_thread(own_home_made, path, principal)
    await asyncio.to_thread(check_user_path_access, path, principal, allow_list=True)
    view = (sort, order, hidden, fresh == "1")
    result = await asyncio.to_thread(cached_listing, path, dirs_only == "1", principal, view)
    here = str(result.get("current") or path)
    locked = await asyncio.to_thread(locked_encrypted, here)
    writable = False if locked else await asyncio.to_thread(can_write, here, principal)
    result = {**result, "can_write": writable, **({"locked": True} if locked else {})}
    if limit is not None and isinstance(result.get("dirs"), list):
        entries = result["dirs"]
        start = max(0, offset)
        result = {
            **result,
            "dirs": entries[start : start + max(1, min(limit, 5000))],
            "total": len(entries),
            "offset": start,
        }
    return result


def _own_pools() -> list[dict] | None:
    """Where Kiboto manages the pools (Kiboto OS): each one it made or took in, where it is mounted.
    None elsewhere. The list was guessed from the folders in /mnt, Unraid's way, which left Kiboto
    OS's own pools out and called any folder there a pool."""
    from backend import runtime

    if not runtime.managed_host():
        return None
    from backend.hardware.pal import pool_registry

    rows = [r for r in pool_registry.load() if r.get("mountpoint") and not r.get("ejected")]
    return [
        {
            "name": str(r.get("name") or os.path.basename(r["mountpoint"])),
            "path": r["mountpoint"],
            "available": True,  # by the record (not ejected): looking would touch, and wake, every pool
        }
        for r in rows
    ]


def _home_place(principal: AuthenticatedPrincipal | None) -> dict[str, Any] | None:
    """The person's own folder ("My files"), told from their account and the homes folder's words: the
    path is not resolved (that reads every folder on the way). None outside the browsable folders."""
    if not principal or not principal.username:
        return None
    from backend.users_db import get_user_by_username

    try:
        rec = get_user_by_username(principal.username) or {}
    except OSError as e:  # the account store could not be read: the default place in the homes folder
        logger.warning("[FS_ROOTS] the account of %r could not be read: %s", principal.username, e)
        rec = {}
    home = os.path.normpath(str(rec.get("home_directory") or os.path.join(places.homes_root(), principal.username)))
    if not any(home.startswith(os.path.normpath(str(r)).rstrip("/") + "/") for r in ALLOWED_BROWSE_ROOTS):
        return None
    return {"name": os.path.basename(home), "path": home}


def own_home_made(path: str, principal: AuthenticatedPrincipal | None) -> None:
    """A person opening their own folder ("My files") that is not there yet gets it made, as every home
    is (its own dataset or subvolume, owner and quota). An administrator set up with the machine is made
    by no person creation and no first pool, so their My files opened on "not there any more" with New
    folder greyed out. Only the person's own folder, only when it is missing; never another's."""
    place = _home_place(principal)
    if not place or not principal or os.path.normpath(str(path or "")) != place["path"]:
        return
    from backend.services import user_spaces

    if os.path.lexists(place["path"]) or os.path.normpath(user_spaces.home_of(principal.username)) != place["path"]:
        return
    from backend.users_db import get_user_by_username

    try:
        person = get_user_by_username(principal.username) or {}
        user_spaces.ensure_home(principal.username, int(person.get("storage_quota_bytes") or 0))
    except (OSError, RuntimeError) as e:  # HomeWaits (no pool yet) is an OSError; RuntimeError: the door refused
        logger.warning("[BROWSE] the own folder of %r could not be made: %s", principal.username, e)


def _with_space(place: dict[str, Any]) -> dict[str, Any]:
    """A place with `asleep` (its drive reports standby; nothing is woken to tell) and `space`, its free
    and total bytes from now or from the last reading while it was awake (None: never read)."""
    from backend.services import place_space

    asleep = asleep_by_words(place["path"])
    return {**place, "asleep": asleep, "space": place_space.reading(place["path"], asleep)}


def for_person(res: dict[str, Any], principal: AuthenticatedPrincipal | None) -> dict[str, Any]:
    """The roots as this person's Files shows them (filesui-a): their own folder, the shared folders
    opened to them by name, free space and sleep marks on every local place, and no place their role
    may not open (App data and the boot drive are for files administrators)."""
    admin = _is_files_admin(principal)
    home = _home_place(principal)
    res["home"] = _with_space(home) if home else None
    res["array"] = _with_space(res["array"]) if res.get("array") else None
    res["pools"] = [_with_space(p) for p in res.get("pools") or []]
    res["special"] = [s for s in res.get("special") or [] if admin or s.get("icon") != "box"]
    res["system"] = [s for s in res.get("system") or [] if s.get("accessible")]
    if not admin:
        res["roots"] = [r for r in res.get("roots") or [] if os.path.normpath(str(r)) != "/boot"]
    res["shared"] = []
    if principal and principal.username and not admin:
        from backend.services import share_access

        res["shared"] = share_access.shared_with(principal.username)
    res["household"] = [_with_space(sh) for sh in _household(principal, admin)]
    return res


def _household(principal: AuthenticatedPrincipal | None, admin: bool) -> list[dict[str, Any]]:
    """The shared folders this person may open, each with their level (filescv-a: Files' sidebar lists
    them by name under Storage). From the settings and the known shares only, as "Who can open"
    reads them: no disk is looked at; the free space comes from the caller's non-waking reading."""
    if not principal or not principal.username:
        return []
    from backend.services import share_access

    try:
        shares = share_access.known_shares()
        if admin:
            levels = {sh["name"]: "write" for sh in shares}
        else:
            from backend.users_db import get_user_by_username

            user = get_user_by_username(principal.username) or {"username": principal.username}
            levels = share_access.levels_for_person(user, shares, share_access.load_config())
    except (OSError, ValueError) as e:
        logger.warning("[FS_ROOTS] the shared folders could not be read: %s", e)
        return []
    homes = os.path.normpath(places.homes_root())
    out = []
    for sh in shares:
        level = levels.get(sh["name"], "none")
        path = os.path.normpath(str(sh.get("path") or ""))
        # everyone's own folders are not a household folder, and a share outside Files' folders can't be opened
        # by the words only: resolving a shared folder's path reads it, and on Unraid that wakes its disk
        inside = any(path.startswith(os.path.normpath(str(r)).rstrip("/") + "/") for r in ALLOWED_BROWSE_ROOTS)
        if level not in ("read", "write") or path == homes or not inside:
            continue
        out.append({"name": sh["name"], "path": path, "level": level})
    return sorted(out, key=lambda x: x["name"].lower())


ROOTS_SKELETON_TTL_S = 5.0
_ROOTS_CACHE_LOCK = threading.Lock()
_ROOTS_SKELETON_CACHE: dict[str, Any] = {"at": -1e9, "key": None, "data": None}


def clear_roots_cache() -> None:
    """Clears the cached `/api/fs/roots` skeleton so the next call re-probes mounts."""
    with _ROOTS_CACHE_LOCK:
        _ROOTS_SKELETON_CACHE.update(at=-1e9, key=None, data=None)


def _known_share_paths() -> set[str]:
    from backend.services import share_access

    try:
        return {os.path.normpath(str(sh.get("path") or "")) for sh in share_access.known_shares() if sh.get("path")}
    except (OSError, ValueError):
        return set()


def _special_folder_present(name: str, path: str, known_paths: set[str]) -> bool:
    """Checks whether a special folder exists WITHOUT waking sleeping Unraid array disks."""
    if name == "Recycle Bin":
        return True
    norm = os.path.normpath(path)
    if norm in known_paths:
        return True
    if asleep_by_words(norm):
        return False  # sleeping drive: never stat /mnt/user/*
    return os.path.exists(norm)


def _gather_roots_skeleton() -> dict[str, Any]:
    cache_key = (tuple(ALLOWED_BROWSE_ROOTS), FLASH_CONFIG)
    now = time.monotonic()
    with _ROOTS_CACHE_LOCK:
        if (
            _ROOTS_SKELETON_CACHE["data"] is not None
            and _ROOTS_SKELETON_CACHE["key"] == cache_key
            and (now - float(_ROOTS_SKELETON_CACHE["at"])) < ROOTS_SKELETON_TTL_S
        ):
            return copy.deepcopy(_ROOTS_SKELETON_CACHE["data"])

    skel: dict[str, Any] = {
        "status": "ok",
        "roots": list(ALLOWED_BROWSE_ROOTS),
        "array": None,
        "pools": [],
        "remotes": [],
        "system": [],
        "special": [],
    }

    # 1. Main Array / Pool
    if os.path.exists("/mnt/user"):
        skel["array"] = {"name": "User Array", "path": "/mnt/user", "available": True}
    elif os.path.exists("/mnt/storage"):
        skel["array"] = {"name": "Storage Pool", "path": "/mnt/storage", "available": True}
    elif ALLOWED_BROWSE_ROOTS:
        skel["array"] = {"name": "Main Pool", "path": ALLOWED_BROWSE_ROOTS[0], "available": True}

    # 2. Additional Pools / Disks
    managed = _own_pools()
    pool_candidates = [
        ("Cache Pool", "/mnt/cache"),
        ("Fast Pool", "/mnt/fast"),
        ("SSD Pool", "/mnt/ssd"),
    ]
    for name, p in [] if managed is not None else pool_candidates:
        if os.path.exists(p):
            skel["pools"].append({"name": name, "path": p, "available": True})
    skel["pools"] += managed or []

    # Disks under /mnt/disks (Unassigned Devices)
    if os.path.isdir("/mnt/disks"):
        with contextlib.suppress(OSError):
            for entry in sorted(os.listdir("/mnt/disks")):
                dp = os.path.join("/mnt/disks", entry)
                if os.path.isdir(dp) and not entry.startswith("."):
                    skel["pools"].append({"name": entry, "path": dp, "available": True})

    # Custom Pools under /mnt (e.g. pool1, pool2, nvme): Unraid's way; Kiboto's own pools are listed above
    if managed is None and os.path.isdir("/mnt"):
        with contextlib.suppress(OSError):
            known_subdirs = {"user", "storage", "remotes", "disks", "cache", "fast", "ssd"}
            for entry in sorted(os.listdir("/mnt")):
                if entry.lower() not in known_subdirs and not entry.startswith("."):
                    p = os.path.join("/mnt", entry)
                    if os.path.isdir(p):
                        skel["pools"].append({"name": entry, "path": p, "available": True})

    # 4. System (/boot) - Unraid's flash drive (it keeps /boot/config)
    if "/boot" in ALLOWED_BROWSE_ROOTS and os.path.isdir(FLASH_CONFIG):
        skel["system"].append(
            {
                "name": "Flash Boot (/boot)",
                "path": "/boot",
                "admin_only": True,
                "accessible": False,
            }
        )

    # 5. Special Folders (Downloads, Media, Appdata, Recycle Bin) — spindown-safe!
    base_arr = skel["array"]["path"] if skel["array"] else "/mnt/user"
    known_paths = _known_share_paths()
    special_candidates = [
        ("Downloads", os.path.join(base_arr, "downloads"), "downloads"),
        ("Media", os.path.join(base_arr, "media"), "media"),
        ("Appdata", os.path.join(base_arr, "appdata"), "box"),
        ("Recycle Bin", os.path.join(base_arr, ".RecycleBin"), "trash"),
    ]
    for name, p, icon in special_candidates:
        if _special_folder_present(name, p, known_paths):
            skel["special"].append({"name": name, "path": p, "icon": icon, "available": True})

    with _ROOTS_CACHE_LOCK:
        _ROOTS_SKELETON_CACHE.update(at=time.monotonic(), key=cache_key, data=copy.deepcopy(skel))
    return skel


@router.get("/fs/roots", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:view"))])
async def fs_roots(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The places Files lists: the main pool, other pools and disks, cloud folders, the person's own
    folder (`home`), the shared folders opened to them by name (`shared`), and on each local place its
    free space from the last reading and whether its drive sleeps (never woken to tell). A place the
    person's role may not open is left out. Reads only mounts and folder names; never smartctl.
    """

    def _gather_roots():
        res = _gather_roots_skeleton()

        # 3. Cloud Remotes & Connected Drives (per-person sidebar state)
        configured_remotes = {}
        try:
            from backend.services.rclone_engine import get_rclone_engine

            engine = get_rclone_engine()
            for r in engine.list_remotes():
                configured_remotes[r["name"]] = r
        except Exception as e:
            logger.debug(f"[FS_ROOTS] rclone list_remotes failed: {e}")

        remotes_dir = getattr(config, "REMOTES_PATH", "/mnt/remotes")
        if os.path.isdir(remotes_dir):
            with contextlib.suppress(OSError):
                for entry in sorted(os.listdir(remotes_dir)):
                    if entry.startswith("."):
                        continue
                    rp = os.path.join(remotes_dir, entry)
                    conf = configured_remotes.get(entry, {})
                    res["remotes"].append(
                        {
                            "name": entry,
                            "path": rp,
                            "type": conf.get("type", "cloud"),
                            "available": os.path.exists(rp),
                            "is_mounted": True,
                        }
                    )

        for r_name, r_conf in configured_remotes.items():
            if not any(r["name"] == r_name for r in res["remotes"]):
                m_path = r_conf.get("mount_path") or os.path.join(remotes_dir, r_name)
                is_mounted = bool(r_conf.get("is_mounted"))
                if is_mounted or os.path.exists(m_path):
                    res["remotes"].append(
                        {
                            "name": r_name,
                            "path": m_path,
                            "type": r_conf.get("type", "cloud"),
                            "available": os.path.exists(m_path),
                            "is_mounted": is_mounted,
                        }
                    )

        res["remotes"] = _cloud_sidebar(principal, res["remotes"])  # per person, with state (ADR 0021)

        is_admin = bool(
            principal
            and (
                principal.role_id in ("superadmin", "storage_admin")
                or principal.has_scope("storage:admin")
                or principal.has_scope("*")
            )
        )
        for sys_entry in res["system"]:
            sys_entry["accessible"] = is_admin

        return res

    return await asyncio.to_thread(lambda: for_person(_gather_roots(), principal))


def _remote_listing(real: str, out: list[dict[str, Any]]) -> dict[str, Any]:
    """A listing inside a cloud folder or server: its use noted (it stays mounted), and what it is,
    so the page can say where deletes go (ADR 0021)."""
    from backend.services import remote_guard

    remote_guard.touch(real)
    listing = {"current": real, "roots": list(ALLOWED_BROWSE_ROOTS), "dirs": out}
    remote = remote_guard.describe(real)
    return {**listing, "remote": remote} if remote else listing


def _without_people(real: str, out: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """People's own cloud accounts are reached from the sidebar only, never from /mnt/remotes."""
    if real in ("/mnt/remotes", remote_meta.remotes_root()):
        return [e for e in out if e.get("name") != "people"]
    return out


def _cloud_sidebar(principal: AuthenticatedPrincipal | None, listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cloud folders and servers this person may open, as the sidebar shows them; the remotes
    listed before when that can't be read (a broken records file)."""
    if principal is None:
        return listed
    from backend.services import cloud_folders

    try:
        return cloud_folders.sidebar(principal, listed, _is_files_admin(principal))
    except (OSError, ValueError) as e:
        logger.warning("[FS_ROOTS] cloud folders not listed: %s", e)
        return listed if _is_files_admin(principal) else []


def _do_mkdir(path: str):
    path = str(path or "").strip()
    parent = _contained(os.path.dirname(path.rstrip("/")) or "/", must_exist=True)
    name = os.path.basename(path.rstrip("/"))
    if not name or name in (".", "..") or "/" in name:
        raise HTTPException(status_code=400, detail="Invalid folder name")
    target = os.path.join(parent, name)
    if resolve_within(target, ALLOWED_BROWSE_ROOTS) is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed folders.")
    try:
        owned.make_dirs(target)  # like the folder it is made in, so its people can put files in it
    except OSError as e:
        logger.warning(f"[MKDIR] Failed to create {target}: {e}")
        if isinstance(e, PermissionError) or e.errno in (errno.EPERM, errno.EACCES, errno.EROFS):
            # a locked (immutable) or read-only parent, or no right to write there: said, not a 500
            raise ApiError(
                403,
                f"Kiboto may not write in {parent}: it is locked or read-only.",
                "folder_not_writable",
                text=said("fm_mkdir_not_writable", parent=parent),
            ) from e
        raise HTTPException(status_code=500, detail="Unable to create folder.") from e
    return {"status": "ok", "path": target}


@router.post(
    "/mkdir",
    dependencies=[Depends(require_scope("shares:manage", "shares:user_write", "storage:write", "storage:admin"))],
)
def mkdir(req: MkdirRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    check_user_path_access(req.path, principal, write=True)
    res = _do_mkdir(req.path)
    from backend.api.files.common import record_activity

    record_activity("mkdir", res.get("path") or req.path, principal)
    from backend.api.files.common import changed, parent_of

    return {**res, "dirs": changed([parent_of(res.get("path") or req.path)], principal)}
