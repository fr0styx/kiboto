"""Per-person spaces and their quotas (Batch 6).

Each person gets a private folder, <pool>/homes/<username> (only they and administrators
can open it; see path_access). On Btrfs it is a subvolume with a quota group, on ZFS (when the
homes folder is a dataset) a child dataset with a refquota, and on XFS with project quotas a
project: then the limit holds over SMB, NFS and WebDAV too (FEAT-10). Elsewhere Kiboto checks
it on uploads it receives, and says so.
"""

import contextlib
import errno
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import config, owned
from backend.config import logger
from backend.fsutil import UNFINISHED_UPLOADS, atomic_write_json, json_locked, new_folders, read_json
from backend.hardware import fs_quota

_USAGE_TTL = 60.0
_usage_cache: dict[str, tuple[float, int]] = {}
_lock = threading.Lock()


def _size(n: int) -> str:
    """A size as a person reads it: 1 MB showed as \"0 GB\"."""
    for unit, step in (("GB", 1024**3), ("MB", 1024**2), ("KB", 1024)):
        if n >= step:
            value = n / step
            return f"{value:.0f} {unit}" if value >= 10 or value == int(value) else f"{value:.1f} {unit}"
    return f"{n} bytes"


class QuotaExceeded(Exception):
    def __init__(self, used: int, quota: int, incoming: int) -> None:
        super().__init__(f"This would go over your {_size(quota)} space ({_size(used)} used).")
        self.used, self.quota, self.incoming = used, quota, incoming


def _enforcement_file() -> str:
    return os.path.join(config.DATA_DIR, "quota_enforcement.json")


def enforcement(home: str) -> dict[str, Any] | None:
    """How the last limit set on a home folder is held: by the filesystem, or on uploads only."""
    return (read_json(_enforcement_file(), {}) or {}).get(home)


def homes_root() -> str:
    from backend import places

    return places.homes_root()


def home_of(username: str) -> str:
    from backend import door
    from backend.users_db import get_user_by_username

    if door.inside():  # root's own homes root and the account's name, never a folder the accounts say (ADR 0006)
        return _within(homes_root(), username.lower())

    user = get_user_by_username(username) or {}
    if user.get("home_directory"):
        return user["home_directory"]
    return _within(homes_root(), username.lower())


def _within(root: str, name: str) -> str:
    """root/name, refused when the name would lead out of root (CodeQL py/path-injection)."""
    base = os.path.normpath(root)
    path = os.path.normpath(os.path.join(base, name))
    if not path.startswith(base + os.sep):
        raise ValueError("Not a folder inside " + base)
    return path


def quota_of(username: str) -> int:
    from backend.users_db import get_user_by_username

    return int((get_user_by_username(username) or {}).get("storage_quota_bytes") or 0)


def _run(args: list[str], timeout: float) -> bool:
    """The one place this module starts a program (zfs, btrfs, umount): True when it succeeded."""
    try:
        return subprocess.run(args, capture_output=True, timeout=timeout).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _btrfs(args: list[str]) -> bool:
    return _run(["btrfs", *args], 20)


FILE_CHOICES = ("keep", "give", "delete")


def _zfs(args: list[str]) -> bool:
    return _run(["zfs", *args], 60)


def _inside_homes(path: str) -> bool:
    root = os.path.realpath(homes_root())
    real = os.path.realpath(path)
    return real != root and real.startswith(root + os.sep)


def _own_dataset(path: str) -> str | None:
    """The ZFS dataset mounted exactly at path (a home made by zfs_child_dataset), else None."""
    m = fs_quota.mount_for(path)
    if m and m.get("fstype") == "zfs" and os.path.realpath(path).rstrip("/") == (m.get("mountpoint") or "").rstrip("/"):
        return m["device"]
    return None


def _free_name(base: str) -> str:
    dest, n = base, 2
    while os.path.exists(dest):
        dest, n = f"{base}-{n}", n + 1
    return dest


def _rename(src: str, dest: str) -> None:
    dataset = _own_dataset(src)
    if dataset:  # renaming the dataset keeps it mounted, under the new name
        if not _zfs(["rename", dataset, f"{dataset.rsplit('/', 1)[0]}/{os.path.basename(dest)}"]):
            raise OSError(f"Could not rename {src}")
        return
    os.rename(src, dest)


def _remove(path: str) -> None:
    dataset = _own_dataset(path)
    if dataset:
        if not _zfs(["destroy", "-r", dataset]):
            raise OSError(f"Could not delete {path}")
    elif not _btrfs(["subvolume", "delete", path]):
        shutil.rmtree(path)


def _default_home(username: str, home: str | None) -> bool:
    """The folder is the usual one under the homes folder: the only one the door retires."""
    try:
        usual = _within(homes_root(), username.lower())
    except ValueError:
        return False
    return home is None or os.path.normpath(home) == usual


def homes_link_refusal(username: str, home: str | None = None) -> str:
    """Kiboto OS: the link in place of the homes folder or of the person's usual folder in it, or "".
    The root service refuses such a link (never follows it) and so can't reach the folder: this is asked
    before anything changes: an account is never deleted with its folder left behind, nor a limit
    stored that no folder gets. A folder chosen by hand is not the root service's (`home`)."""
    if not _through_door() or not _default_home(username, home):
        return ""
    root = os.path.normpath(homes_root())
    try:
        mine = _within(root, username.lower())
    except ValueError:
        return ""
    return next((p for p in (root, mine) if os.path.islink(p)), "")


def retire_home(
    username: str,
    files: str,
    give_to: str = "",
    home: str | None = None,
    let_go: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """What happens to a removed person's folder (Users decision 7): "keep" renames it to
    <name>-former-<date>, so the name starts empty if it is used again; "give" moves what is in it
    into the other person's folder as "From <name>"; "delete" removes it. Nothing outside the homes
    folder is moved or deleted.

    A folder still in use (STORAGE-2: an SMB or SFTP session of theirs holds it, and a ZFS dataset
    can't be renamed or destroyed while it is mounted busy) is let go first: their SMB sessions are
    ended and the SFTP and WebDAV servers start again (`let_go`, given by the caller: the session
    services sit above this module, person_sessions.let_go), then it is tried once more. Still
    busy, it is set aside under a name no person has (set_aside): a new person with the same name
    always gets a fresh, empty folder. Raises OSError when the folder can't be handled at all."""
    if files not in FILE_CHOICES:
        raise ValueError(f"files must be one of {', '.join(FILE_CHOICES)}")
    by_door = _through_door() and _default_home(username, home)  # root renames or removes it (ADR 0006)
    try:
        return _retire_once(username, files, give_to, home, by_door, aside=False)
    except OSError as e:
        if not _maybe_in_use(e):  # a link in the folder's place, or nothing there: never tried again
            raise
        logger.info("[Spaces] the folder of %s is in use (%s): ending their sessions, then again", username, e)
    if let_go is not None:
        let_go(username)
    return _retire_once(username, files, give_to, home, by_door, aside=True)


def _retire_once(
    username: str, files: str, give_to: str, home: str | None, by_door: bool, aside: bool
) -> dict[str, Any]:
    if not by_door:
        return _retire_here(username, files, give_to, home, aside)
    from backend import door

    try:
        return dict(door.call("files.retire_home", username=username, files=files, give_to=give_to or "", aside=aside))
    except door.DoorLost:
        raise
    except door.DoorError as e:  # a refusal stays one; a failure there is a folder not handled
        if e.kind in ("value", "permission", "not_found"):
            raise e.as_error() from None
        raise OSError(str(e)) from None


def _maybe_in_use(e: OSError) -> bool:
    """A failure a session holding the folder could explain; not a link refused in the folder's place
    (PermissionError, or ELOOP from opening it without following links) nor a folder not found."""
    if isinstance(e, (PermissionError, FileNotFoundError)) or e.errno == errno.ELOOP:
        return False
    return "symbolic link" not in str(e)


def _retire_here(username: str, files: str, give_to: str, home: str | None, aside: bool) -> dict[str, Any]:
    """One try, in this process; with `aside`, a folder that still can't be handled is set aside."""
    home = home or home_of(username)
    if not os.path.isdir(home):
        return _with_snapshots({"files": "none"}, os.path.basename(username).lower(), files)
    if not _inside_homes(home):
        return {"files": "kept", "where": home}  # a folder chosen by hand stays where it is
    try:
        return _handle(username, files, give_to, home)
    except OSError:
        if not aside or not os.path.isdir(home):
            raise
        logger.warning("[Spaces] the folder of %s is still in use: set aside", username, exc_info=True)
    dest = set_aside(username, home, files)
    done = {"files": "kept" if files == "keep" else "set_aside", "where": dest, "busy": True}
    return _with_snapshots(done, os.path.basename(home), files, os.path.basename(dest))


def _handle(username: str, files: str, give_to: str, home: str) -> dict[str, Any]:
    if files == "delete":
        _remove(home)
        return _with_snapshots({"files": "deleted"}, os.path.basename(home), files)
    if files == "give":
        dest = _free_name(_within(ensure_home(give_to)["home"], f"From {os.path.basename(username)}"))
        os.makedirs(dest)
        for entry in os.listdir(home):
            shutil.move(os.path.join(home, entry), dest)
        _remove(home)  # empty now
        return _with_snapshots({"files": "given", "to": give_to, "where": dest}, os.path.basename(home), files)
    dest = _former(username)
    _rename(home, dest)
    return _with_snapshots({"files": "kept", "where": dest}, os.path.basename(home), files, os.path.basename(dest))


def _retired(username: str) -> str:
    """homes/.retired-<name>-<date>: a name no person can have (a person's name never starts with a
    dot), so no new person is ever given it."""
    return _free_name(
        _within(homes_root(), f".retired-{os.path.basename(username).lower()}-{time.strftime('%Y-%m-%d')}")
    )


def _cmd(args: list[str]) -> bool:
    return _run(args, 60)


def set_aside(username: str, home: str, files: str = "delete") -> str:
    """A removed person's folder that is still in use, renamed out of the way: to the kept folder's
    name for "keep", else to .retired-<name>-<date>. Only its old owner's number can open it (closed
    to the group too), a number never given again (smb_accounts). A busy ZFS dataset is renamed
    without unmounting (zfs rename -u), then taken off its old place lazily (what has it open keeps
    reading it, nothing new finds it there) and mounted at its new one. Raises OSError when it
    could not be moved, and PermissionError for a link in the folder's place (never followed).
    Kiboto OS does this in the root service, by name in the homes folder held open (door_homes)."""
    if os.path.islink(home) or os.path.islink(os.path.dirname(home)):
        raise PermissionError(f"{home} is a link, not a folder: it was not set aside")
    dest = _former(username) if files == "keep" else _retired(username)
    dataset = _own_dataset(home)
    if not dataset:
        os.rename(home, dest)  # a busy folder or btrfs subvolume can still be renamed
    else:
        new = f"{dataset.rsplit('/', 1)[0]}/{os.path.basename(dest)}"
        if not _zfs(["rename", dataset, new]):
            if not _zfs(["rename", "-u", dataset, new]):
                raise OSError(f"Could not set {home} aside")
            if not _cmd(["umount", "-l", home]):
                raise OSError(f"{home} is still mounted after being set aside")
            with contextlib.suppress(OSError):
                os.rmdir(home)  # the empty folder it was mounted on
            if not _zfs(["mount", new]):
                logger.warning("[Spaces] %s mounts at %s when the pool is next opened", new, dest)
    with contextlib.suppress(OSError):
        os.chmod(dest, 0o700)
    return dest


def _former(username: str) -> str:
    return _free_name(_within(homes_root(), f"{os.path.basename(username).lower()}-former-{time.strftime('%Y-%m-%d')}"))


def _with_snapshots(done: dict[str, Any], person: str, files: str, new: str = "") -> dict[str, Any]:
    """The removed person's private-folder snapshots (STORAGE-1): deleted with their files on
    "delete" and "give", renamed with the kept folder on "keep" (a folder already gone keeps them
    under the name it would have had). Either way a new person with the same name never sees them
    in Previous versions. The count joins the answer when there were any."""
    from backend.services import homes_versions

    try:
        if files != "keep":
            count = homes_versions.drop_person_snapshots(person)
        elif homes_versions.person_snapshots(person):
            count = homes_versions.rename_person_snapshots(person, new or os.path.basename(_former(person)))
        else:
            count = 0
    except (OSError, RuntimeError, ValueError):
        logger.warning("[Spaces] the snapshots of a removed person's folder were not handled", exc_info=True)
        count = 0
    return {**done, "snapshots": count} if count else done


def _serves_files() -> bool:
    """Whether Kiboto's own file server serves the private folders (not Unraid's or another host's)."""
    from backend.hardware.pal_storage import get_storage_platform

    try:
        plat = get_storage_platform()
        if not hasattr(plat, "get_capabilities"):
            return False
        return bool(plat.get_capabilities().can_manage_shares)
    except (OSError, RuntimeError, ValueError):
        return False


def _through_door() -> bool:
    """Once Kiboto is not root (ADR 0006), the host door makes a home (a dataset needs root) and
    sets its limit; the record of the limit stays the web process's (_record)."""
    from backend import door

    return os.geteuid() != 0 and door.available()


class HomeWaits(OSError):
    """On a managed host before any pool: the person's folder is made on the first pool, never on
    the system disk (system_disk.home_place). An OSError, so every caller that handles a folder it
    could not make handles this too."""

    def __init__(self, home: str) -> None:
        from backend.hardware.pal import system_disk

        super().__init__(system_disk.HOME_WAITS[0])
        self.home = home
        self.text = {"msg_key": f"srv.{system_disk.HOME_WAITS[1]}", "params": {}}


def _refuse_on_system_disk(home: str) -> None:
    from backend.hardware.pal import system_disk

    if system_disk.home_place(home) == "waits":
        raise HomeWaits(home)


def ensure_home(username: str, quota_bytes: int = 0) -> dict[str, Any]:
    """Creates the person's folder (a Btrfs subvolume when the pool is Btrfs) and applies the quota.
    Raises HomeWaits on a managed host that has no pool yet."""
    _refuse_on_system_disk(home_of(username))
    if _through_door():
        from backend import door

        got = door.call("files.home", username=username, quota_bytes=int(quota_bytes or 0), only_limit=False)
        held = _noted(got["home"], got.get("quota"), quota_bytes)
        return {"home": got["home"], "subvolume": got["subvolume"], "fs_quota": held}
    home, created = make_home(username)
    held = apply_fs_quota(home, quota_bytes) if quota_bytes else False
    return {"home": home, "subvolume": created, "fs_quota": held}


def _kiboto_into(folder: str) -> None:
    owned.grant_web_user(folder)


def make_home(username: str) -> tuple[str, bool]:
    """The person's folder, made when it is not there; (where, whether a subvolume or dataset)."""
    from backend import door

    home = home_of(username)
    if door.inside():  # root works in the homes folder held open, never by a path (door_homes)
        return _make_in_door(username, home)
    created = False
    if os.path.isdir(home) and _left_by_another(username, home):
        # a removed person's folder that could not be moved then (STORAGE-2): moved now, or no folder
        logger.warning("[Spaces] %s still held a removed person's files: set aside", home)
        set_aside(username, home)
    if not os.path.isdir(home):
        _refuse_on_system_disk(home)  # the door's side asks too
        homes = os.path.dirname(home)
        if not os.path.isdir(homes):
            # a dataset of its own on a ZFS pool: each home under it can then be one, with its own limit
            if fs_quota.zfs_child_dataset(os.path.dirname(homes), os.path.basename(homes)):
                _kiboto_into(homes)  # a new dataset takes no access list from the pool's folder
        new_folders(homes)
        created = _btrfs(["subvolume", "create", home]) or False
        if not created:  # a ZFS dataset of its own when the homes folder is one (FEAT-10)
            created = bool(fs_quota.zfs_child_dataset(os.path.dirname(home), os.path.basename(home)))
        if not created:
            new_folders(home, 0o700)  # the person's alone from the start
        else:
            _kiboto_into(home)  # a dataset or subvolume of its own: nothing inherited from homes
        try:
            os.chmod(home, 0o770)
        except OSError:
            logger.debug("user_spaces: chmod failed", exc_info=True)
        if _serves_files():  # on Kiboto's own file server each person has their own account
            from backend.services import smb_accounts

            owned.to_person(home, smb_accounts.uid_of(username))
    return home, bool(created)


def _make_in_door(username: str, home: str) -> tuple[str, bool]:
    from backend.services import door_homes

    if door_homes.exists(username):
        if not _another_kiboto_number(username, door_homes.owner(username)):
            return home, False
        # a removed person's folder that could not be moved then (STORAGE-2): moved now, by name in the
        # homes folder held open, or no folder for the new person
        logger.warning("[Spaces] %s still held a removed person's files: set aside", home)
        door_homes.set_aside(username)
    _refuse_on_system_disk(home)
    home, created = door_homes.make(username)
    if _serves_files():  # on Kiboto's own file server each person has their own account
        from backend.services import smb_accounts

        owned.to_person(home, smb_accounts.uid_of(username))  # never through a link on the way
    return home, created


def _another_kiboto_number(username: str, owner: int | None) -> bool:
    """The folder's owner is another of Kiboto's account numbers: a person removed before, whose folder
    stayed (Kiboto's own file server only, where each person has a number never given again)."""
    if owner is None or not _serves_files():
        return False
    from backend.services import smb_accounts

    return smb_accounts.FIRST_UID <= owner < smb_accounts.LAST_UID and owner != smb_accounts.uid_of(username)


def _left_by_another(username: str, home: str) -> bool:
    """The usual folder of this name belongs to another of Kiboto's account numbers (_another_kiboto_number)."""
    if not _default_home(username, home):
        return False
    try:
        return _another_kiboto_number(username, os.lstat(home).st_uid)
    except OSError:
        return False


def apply_fs_quota(home: str, quota_bytes: int) -> bool:
    """The filesystem's own limit on the home (btrfs, ZFS or XFS); True when it holds there."""
    return _noted(home, fs_quota.apply(home, quota_bytes), quota_bytes)


def _noted(home: str, result: dict[str, Any] | None, quota_bytes: int) -> bool:
    if result is None:
        return False
    _record(home, {**result, "quota_bytes": int(quota_bytes or 0)})
    if not result["enforced"] and quota_bytes:
        logger.info("[Spaces] %s: limit checked on uploads only (%s)", home, result["reason"])
    return bool(result["enforced"])


@json_locked(lambda *a, **k: _enforcement_file())
def _record(home: str, result: dict[str, Any]) -> None:
    saved = read_json(_enforcement_file(), {}) or {}
    saved[home] = result
    atomic_write_json(_enforcement_file(), saved)


@json_locked(lambda *a, **k: _enforcement_file())
def forget_enforcement(home: str) -> bool:
    """A removed person's home folder leaves the record of how its limit was held. True when it
    was there."""
    saved = read_json(_enforcement_file(), {}) or {}
    if not isinstance(saved, dict) or home not in saved:
        return False
    saved.pop(home)
    atomic_write_json(_enforcement_file(), saved)
    return True


def set_quota(username: str, quota_bytes: int) -> bool:
    """A changed limit reaches the filesystem too, not only the account (FEAT-10)."""
    home = home_of(username)
    if not os.path.isdir(home):
        from backend.hardware.pal import system_disk

        if system_disk.home_place(home) == "waits":
            return False  # the account keeps the limit: the folder made on the first pool gets it
        return bool(ensure_home(username, quota_bytes)["fs_quota"])
    if _through_door():
        from backend import door

        got = door.call("files.home", username=username, quota_bytes=int(quota_bytes or 0), only_limit=True)
        return _noted(got["home"], got.get("quota"), quota_bytes)
    return apply_fs_quota(home, quota_bytes)


def retire_in_door(username: str, files: str, give_to: str = "", aside: bool = False) -> dict[str, Any]:
    """The door's side (files.retire_home): a removed person's folder kept, given or deleted, one
    try; with `aside` (the web process has ended their sessions already) a folder still in use is
    set aside. The person must already be removed, the folder is the usual one under the homes
    folder (never a path the web process sends), and a folder is given only to a person who has an
    account here."""
    import re

    from backend.users_db import get_user_by_username

    name = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")
    if not name.fullmatch(username or ""):
        raise ValueError("files.retire_home is for a person's own folder")
    if get_user_by_username(username):
        raise ValueError("only the folder of a person who was removed is retired")
    if files not in FILE_CHOICES:
        raise ValueError(f"files must be one of {', '.join(FILE_CHOICES)}")
    if files == "give" and not (name.fullmatch(give_to or "") and get_user_by_username(give_to)):
        raise ValueError("a folder is given to a person who has an account here")
    from backend.services import door_homes

    # by name in the homes folder held open; with `aside` a folder still in use is set aside there
    done, new = door_homes.retire(username, files, give_to, aside=bool(aside))
    return _with_snapshots(done, username.lower(), files, new)


def home_in_door(username: str, quota_bytes: int, only_limit: bool = False) -> dict[str, Any]:
    """The door's side (files.home): the home of a person who is there, made unless `only_limit`,
    and its limit set; the result, not the record, goes back."""
    import re

    from backend.users_db import get_user_by_username

    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", username or "") or not get_user_by_username(username):
        raise ValueError("files.home is for a person who has an account here")
    if not 0 <= quota_bytes < 1 << 60:
        raise ValueError("quota_bytes must be a size in bytes")
    from backend.services import door_homes

    fresh = not only_limit and not door_homes.exists(username)
    home, created = (home_of(username), False) if only_limit else make_home(username)
    quota = None
    # a new home always gets its limit, 0 too: a ZFS limit kept for an account number reused is cleared
    if quota_bytes or only_limit or fresh:
        with door_homes.held_home(username) as at:  # the folder held open, never a link put in its place
            quota = fs_quota.apply(at, quota_bytes)
    return {"home": home, "subvolume": created, "quota": quota}


def usage(username: str, fresh: bool = False) -> int:
    """Bytes used in the person's home (cached for a minute)."""
    home = home_of(username)
    now = time.time()
    with _lock:
        hit = _usage_cache.get(home)
        if hit and not fresh and now - hit[0] < _USAGE_TTL:
            return hit[1]
    total = 0
    for root, dirs, files in os.walk(home):
        # an upload still arriving counts by the size it holds (hold_upload), not by what is written
        dirs[:] = [d for d in dirs if not d.startswith(_ARRIVING)]
        for name in files:
            if name.startswith(_ARRIVING):
                continue
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                continue
    with _lock:
        _usage_cache[home] = (now, total)
    return total


# Uploads arriving into a home: Kiboto's part files and chunk folders, and the bytes each upload
# holds until it lands. Several uploads at once each saw the room on disk at their start, and
# together went over the quota.
_ARRIVING = UNFINISHED_UPLOADS  # .kb-upload-: send-me-files links
_held: dict[str, dict[str, int]] = {}


def release_upload(username: str, key: str) -> None:
    """The upload `key` landed, failed or expired: what it held is free again."""
    with _lock:
        mine = _held.get((username or "").lower(), {})
        mine.pop(key, None)
        if not mine:
            _held.pop((username or "").lower(), None)


def keep_hold(username: str, key: str, incoming: int) -> None:
    """Holds `incoming` bytes for the upload `key` without asking again: an upload kept across a
    restart holds its size as it did before (ADR 0023)."""
    if not username or not key:
        return
    with _lock:
        _held.setdefault(username.lower(), {})[key] = max(0, int(incoming))


def check_upload(username: str, target_path: str, incoming: int, key: str = "") -> int | None:
    """Raises QuotaExceeded when an upload into the person's own home would exceed the quota,
    counting what their other uploads still arriving hold. With `key`, the upload holds
    `incoming` bytes until release_upload(key). Returns the bytes still allowed (None when no
    quota applies to this target)."""
    quota = quota_of(username)
    if not quota or not username:
        return None
    home = os.path.realpath(home_of(username))
    real = os.path.realpath(target_path)
    if not (real == home or real.startswith(home.rstrip(os.sep) + os.sep)):
        return None
    used = usage(username, fresh=True)
    who = username.lower()
    with _lock:
        others = sum(n for k, n in _held.get(who, {}).items() if k != key)
        if used + others + max(0, incoming) > quota:
            raise QuotaExceeded(used + others, quota, incoming)
        if key:
            _held.setdefault(who, {})[key] = max(0, incoming)
    return quota - used - others


def summary(username: str) -> dict[str, Any]:
    quota = quota_of(username)
    home = home_of(username)
    return {"home": home, "used_bytes": usage(username), "quota_bytes": quota, "enforcement": enforcement(home)}


# E10: a person whose space is nearly full hears it before an upload is refused. Once a day the
# scheduler looks; a crossing is told once and told again only after the use fell back below
# NEAR_FULL_AGAIN. A home on a sleeping disk is skipped (it would wake), and looked at another day.
NEAR_FULL = 0.9
NEAR_FULL_AGAIN = 0.85


def _warned_file() -> str:
    return os.path.join(config.DATA_DIR, "quota_warned.json")


def _home_asleep(home: str) -> bool:
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(home))
    except (ImportError, OSError, ValueError):
        return True  # can't tell: leave the disk alone


def _tell_near_full(name: str, used: int, quota: int, role: str) -> None:
    from backend import i18n
    from backend.services.notifications import alert_text, person_language, send_notification

    pct = min(100, round(100 * used / quota))
    params = {"name": name, "pct": pct, "used": _size(used), "quota": _size(quota)}
    send_notification(
        title=f"{name}'s space is {pct}% full",
        message=f"{name} has used {_size(used)} of {_size(quota)}. Give more space in People, or ask them to tidy up.",
        level="warning",
        event_type="storage",
        dedup_key=f"quota:{name.lower()}",
        text=alert_text("quota_near", **params),
    )
    if role in ("superadmin", "admin"):
        return  # an administrator has the alert above
    lang = person_language(name)  # theirs, else the household's (OS10-UI-8)
    try:
        from backend.services import web_push

        web_push.notify(
            i18n.text("alert.quota_mine.title", "Your space is {pct}% full", params, lang),
            i18n.text(
                "alert.quota_mine.msg",
                "You have used {used} of {quota}. Delete what you no longer need, or ask an administrator for more space.",
                params,
                lang,
            ),
            level="warning",
            users=[name],
            kind="files",
        )
    except (ImportError, OSError, ValueError):
        logger.debug("[Spaces] push to %s failed", name, exc_info=True)


@json_locked(lambda *a, **k: _warned_file())
def warn_near_full(people: list[dict[str, Any]] | None = None) -> list[str]:
    """Tells each person at NEAR_FULL of their quota, and the administrators (E10). Returns who was
    told now."""
    from backend.users_db import list_users

    warned = read_json(_warned_file(), {}) or {}
    before = dict(warned)
    told = []
    for person in people if people is not None else list_users():
        name = str(person.get("username") or "")
        quota = int(person.get("storage_quota_bytes") or 0)
        if not name or not quota or person.get("status", "active") != "active":
            warned.pop(name, None)
            continue
        try:
            home = home_of(name)
        except ValueError:
            continue
        if _home_asleep(home) or not os.path.isdir(home):
            continue
        used = usage(name)
        if used >= quota * NEAR_FULL and name not in warned:
            _tell_near_full(name, used, quota, str(person.get("role_id") or ""))
            warned[name] = time.time()
            told.append(name)
        elif used < quota * NEAR_FULL_AGAIN:
            warned.pop(name, None)
    if warned != before:
        atomic_write_json(_warned_file(), warned)
    return told
