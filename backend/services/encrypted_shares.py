"""Shared folders encrypted as a whole with gocryptfs: "Encrypted shared folder" on pools that are not
ZFS (btrfs, ext4, XFS, mergerfs/SnapRAID media pools) and on the Companion. ZFS pools use ZFS's own
encryption instead. Off unless chosen when a shared folder is made, by an administrator.

Where things are (encrypted_share_state.py): the encrypted files and the folder's key box sit in a
hidden folder beside the shared folder, <parent>/.kiboto-crypt/<name>; the readable files are mounted
at the shared folder's own path while it is unlocked. Locked, that path is an empty folder that is
root's, mode 000, and immutable where the file system allows, so nothing lands there unencrypted.

Keys: a random folder key is gocryptfs's master key. It is kept only wrapped, in the key box
(folder_keyslots), by the folder's password and by its recovery key, which is shown once. Kiboto
opens the folder with the key on stdin (crypt.mount_key through the host door on Kiboto OS); the
password inside gocryptfs's own gocryptfs.conf is a random one that is thrown away. Changing the
password re-wraps the box only.

What it is not offered with: NFS (a FUSE folder re-exported by nfsd gives stale handles), snapshots
and Windows Previous Versions (a snapshot of the place holds only the empty locked folder), and apps.
Backups copy the encrypted files with the key box, open or locked (encrypted_share_state).

An update that changes the host door's code restarts it, which ends the gocryptfs it started: the
folder is then locked. At the next start it says so ("Locked after update"), its dead mount is let
go, and Samba, backups and syncs never take its empty place for a folder whose files were deleted.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
import time
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked
from backend.services import encrypted_share_state as st

TOOL_SECS = 120  # gocryptfs -init derives a key with scrypt: a few seconds on a slow CPU
MIN_PASSWORD = 12  # the box sits beside the files, where it can be tried offline (as FEAT-13)
GUESS_LIMIT, GUESS_WINDOW = 10, 15 * 60  # wrong passwords or keys per folder, whoever asks
_ID = re.compile(r"^[a-f0-9]{16}$")
_wrong: dict[str, list[float]] = {}


class EncryptedShareError(Exception):
    """Something the person is told: `key` names the sentence for the screen."""

    def __init__(self, message: str, key: str = "failed"):
        super().__init__(message)
        self.key = key


# --- what this machine offers ----------------------------------------------------------------------
def why_not_here() -> str:
    """Why shared folders can't be encrypted with gocryptfs here; "" when they can. Beside another
    NAS system its own file server shares the folders, and would never see what Kiboto mounts."""
    from backend.hardware.pal_storage import get_storage_platform

    if not callable(getattr(get_storage_platform(), "make_share_folder", None)):
        return "not_here"
    if not shutil.which("gocryptfs") or not shutil.which("gocryptfs-xray"):
        return "no_tool"
    if not os.path.exists("/dev/fuse"):
        return "no_fuse"
    return ""


WHY_NOT = {
    "not_here": "Shared folders are encrypted this way only where Kiboto runs the storage and file sharing.",
    "no_tool": "This server can't encrypt shared folders: gocryptfs is missing here.",
    "no_fuse": "This server can't encrypt shared folders: /dev/fuse is missing here.",
}


def _on_storage(norm: str) -> str:
    """`norm` (a normalised path) when it lies inside the storage folders, where a shared folder may
    be made at all; "" for anything else, so a path from a request is never looked at outside them."""
    from backend import config

    for given in [getattr(config, "POOL_PATH", ""), *(getattr(config, "ALLOWED_BROWSE_ROOTS", None) or [])]:
        for root in {os.path.normpath(given), os.path.realpath(given)} if given else ():
            if norm.startswith(root.rstrip(os.sep) + os.sep):
                return norm
    return ""


def refuse_new(path: str, *, nfs: bool = False, timemachine: bool = False) -> None:
    """ValueError (with `key`) when a new shared folder at `path` can't be encrypted this way."""
    from backend.hardware.pal.generic_linux import fs_of

    def no(key: str, text: str) -> None:
        e = ValueError(text)
        e.key = key  # type: ignore[attr-defined]
        raise e

    why = why_not_here()
    if why:
        no(why, WHY_NOT[why])
    if nfs:
        no("no_nfs", "An encrypted shared folder on this pool is shared over SMB only: turn NFS off for it.")
    if timemachine:
        no("no_timemachine", "A Time Machine folder can't be encrypted here: Time Machine encrypts its own backups.")
    norm = _on_storage(os.path.normpath(path))  # nothing outside the storage folders is looked at
    if not norm or norm == os.sep or st.HIDDEN in norm.split(os.sep):
        no("bad_path", "Choose a folder on a pool for the encrypted shared folder.")
    parent = os.path.dirname(norm)
    if fs_of(parent) == "zfs":
        no("zfs", "On a ZFS pool, a shared folder is encrypted by ZFS itself, not here.")
    from backend import merged_folders

    if merged_folders.of(norm) is not None:
        no("merged", "A folder shown from two pools can't be encrypted.")
    from backend import encrypted_places

    if encrypted_places.inside_encrypted(norm) or encrypted_places.inside_encrypted(parent):
        no("inside", "That folder is inside an encrypted folder already.")
    if os.path.lexists(norm) and (not os.path.isdir(norm) or os.path.islink(norm) or os.listdir(norm)):
        no("not_empty", "Only a new, empty folder can be encrypted. Make a new shared folder for the files.")
    if os.path.lexists(st.cipher_root(norm)) and not _empty_place(st.cipher_root(norm)):
        no("taken", "There are encrypted files for a folder of that name here already.")


def _empty_place(root: str) -> bool:
    """An empty hidden folder for the files, which a making that failed on Kiboto OS leaves (its
    web process may empty it but not remove it): it holds nothing of anyone's, and is made again."""
    try:
        return os.path.isdir(root) and not os.path.islink(root) and not os.listdir(root)
    except OSError:
        return False


# --- the record --------------------------------------------------------------------------------------
def _save(shares: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(st.RECORD_FILE, {"version": 1, "shares": shares})


def _version() -> str:
    from backend import __version__

    return str(__version__)


def state(name: str) -> dict[str, Any] | None:
    """What the share list shows of an encrypted shared folder; None for any other."""
    r = st.record().get(name)
    if not r:
        return None
    path = str(r.get("path") or "")
    unlocked = st.is_open(path)
    return {
        "engine": "gocryptfs",
        "unlocked": unlocked,
        "reason": "" if unlocked else str(r.get("reason") or ""),
        "people": r.get("people"),
        "nfs": False,
        "snapshots": False,
        "open_at_start": bool(r.get("open_at_start")),
    }


def states() -> dict[str, dict[str, Any]]:
    return {n: s for n in st.record() if (s := state(n)) is not None}


@json_locked(lambda *a, **k: st.RECORD_FILE)
def prepare(name: str, path: str, people: list[str] | None) -> str:
    """Before the shared folder is made: its record, and its place among the encrypted ones, so
    nothing that indexes or serves files ever takes it for a plain folder (encrypted_places' rule:
    registered before the first readable file can appear). Returns its id."""
    from backend import encrypted_places

    shares = st.record()
    if name in shares:
        raise ValueError(f"There is already an encrypted shared folder called {name}.")
    folder_id = secrets.token_hex(8)
    norm = os.path.normpath(path)
    shares[name] = {"id": folder_id, "path": norm, "created": time.time(), "people": people, "making": True}
    _save(shares)
    encrypted_places.register(norm, "gocryptfs", folder_id, people)
    return folder_id


def abandon(name: str) -> None:
    """A folder whose making failed is taken off again, only while it never held a readable file;
    then the empty hidden folder for its files goes too, which only root may remove on Kiboto OS
    (tidy_place, through the host door's crypt.tidy)."""
    path = _abandoned(name)
    if path:
        tidy_place(path)


@json_locked(lambda *a, **k: st.RECORD_FILE)
def _abandoned(name: str) -> str:
    """The record of a folder whose making failed taken off; its path, or "" when nothing was."""
    from backend import encrypted_places

    shares = st.record()
    r = shares.get(name)
    if not r or not r.get("making") or st.is_open(str(r.get("path") or "")):
        return ""
    del shares[name]
    _save(shares)
    encrypted_places.unregister(str(r["path"]))
    return str(r["path"])


@json_locked(lambda *a, **k: st.RECORD_FILE)
def _update(name: str, **fields: Any) -> None:
    """Fields of a folder's record set, and those given as None taken out."""
    shares = st.record()
    if name in shares:
        shares[name].update({k: v for k, v in fields.items() if v is not None})
        for k in [k for k, v in fields.items() if v is None]:
            shares[name].pop(k, None)
        _save(shares)


# --- making one ----------------------------------------------------------------------------------------
def check_password(password: str) -> None:
    from backend.password_policy import password_problem

    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Use at least {MIN_PASSWORD} characters: a few words make a good one.")
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)


def _gocryptfs(args: list[str], feed: str, tool: str = "gocryptfs") -> tuple[int, str]:
    """gocryptfs (or gocryptfs-xray) with `feed` on stdin: secrets never on a command line. Started
    through machine_key.run, a runner ADR 0006 already counts (it feeds stdin too)."""
    from backend import machine_key

    exe = shutil.which(tool)
    if not exe:
        raise EncryptedShareError("This server has no gocryptfs, so it can't encrypt shared folders.", "no_tool")
    code, out, err = machine_key.run([exe, *args], feed + "\n", TOOL_SECS)
    return code, (out + err).strip()


def _init_cipher(path: str, quota_bytes: int) -> bytes:
    """The hidden folder beside the shared folder, gocryptfs's files in it, and its master key."""
    from backend.hardware.pal_storage import get_storage_platform

    root = st.cipher_root(path)
    # made as a shared folder's own folder is (the door checks the place); its size limit is the
    # shared folder's, since the files really are here. The door hands it to the file server's
    # people as it makes it (give_place); without a door, a root process does that here.
    make: Any = get_storage_platform()  # Kiboto's own storage only (why_not_here)
    make.make_share_folder(root, quota_bytes)
    if os.geteuid() == 0:
        give_place(root)
    if not os.access(root, os.W_OK | os.X_OK):
        raise EncryptedShareError(
            "The folder for the encrypted files was made, but Kiboto can't write in it. Update Kiboto and try again."
        )
    data = st.cipher_dir(path)
    os.mkdir(data, 0o700)
    throwaway = secrets.token_urlsafe(32)  # gocryptfs.conf's own password: never kept, never needed
    code, out = _gocryptfs(["-init", "-q", data], throwaway)
    if code != 0:
        raise EncryptedShareError(f"The encrypted folder couldn't be made: {out[:200] or code}")
    code, out = _gocryptfs(["-dumpmasterkey", os.path.join(data, st.CONF)], throwaway, tool="gocryptfs-xray")
    raw = out.strip().lower()
    if code != 0 or not re.fullmatch(r"[0-9a-f]{64}", raw):
        raise EncryptedShareError("The encrypted folder's key couldn't be read.")
    return bytes.fromhex(raw)


def create(name: str, password: str, quota_bytes: int = 0) -> dict[str, Any]:
    """After prepare() and once the shared folder's (empty) folder is made: its encrypted files,
    its key box, and the folder opened. Returns its recovery key, shown this once."""
    from backend.services import folder_keyslots as fk

    check_password(password)
    r = st.record().get(name)
    if not r or not r.get("making"):
        raise KeyError(name)
    path, folder_id = str(r["path"]), str(r["id"])
    try:
        key = _init_cipher(path, quota_bytes)
        recovery = fk.new_recovery_key()
        box = fk.create(folder_id, key, password, recovery)
        fk.write_box(st.box_path(path), box)
    except (OSError, ValueError, RuntimeError, EncryptedShareError):
        _tidy_failed(path)
        raise
    _update(name, box=box, making=None)  # a second copy, for a key box deleted beside the files
    _protect_place(path)
    out: dict[str, Any] = {"name": name, "recovery_key": recovery, "unlocked": True}
    try:
        _open(name, path, key)
    except EncryptedShareError as e:  # it is made and locked: its recovery key must still be shown
        logger.warning("[Encrypted shares] %s was made but not opened: %s", name, e)
        out.update(unlocked=False, error=str(e))
    logger.info("[Encrypted shares] %s made", name)
    return out


_MADE_BY_INIT = {st.CONF, "gocryptfs.diriv"}


def _tidy_failed(path: str) -> None:
    """What a making that failed left beside the folder, gone when it holds nothing of anyone's:
    gocryptfs's first files and the key box (the web process's own), then the hidden folders.
    Only root removes those on Kiboto OS (they are root's, a btrfs one a subvolume): there the
    folder for the files is left empty, and the next making takes it again (refuse_new)."""
    root, data, box = st.cipher_root(path), st.cipher_dir(path), st.box_path(path)
    try:
        if os.path.isdir(data) and not os.path.islink(data):
            if not set(os.listdir(data)) <= _MADE_BY_INIT:
                logger.warning("[Encrypted shares] %s holds more than a new folder's files: left as it is", data)
                return
            shutil.rmtree(data)
        if os.path.isfile(box) and not os.path.islink(box):
            os.unlink(box)
    except OSError as e:
        logger.warning("[Encrypted shares] what a failed making left in %s stays: %s", root, e)
        return
    for folder in (root, os.path.dirname(root)):  # .kiboto-crypt only when no other folder is in it
        try:
            os.rmdir(folder)
        except OSError as e:
            logger.debug("[Encrypted shares] %s stays: %s", folder, e)
            return


def tidy_place(path: str) -> bool:
    """After a making that failed and was taken off: the hidden folder for its files, which
    _tidy_failed empties but only root may remove on Kiboto OS, removed by the host door (crypt.tidy).
    Without the door there is nothing to do (as root, _tidy_failed removed it). Logged either way;
    False when it stays."""
    if not _through_door() or not os.path.lexists(st.cipher_root(path)):
        return False
    from backend import door

    name = os.path.basename(os.path.normpath(path))
    try:
        removed = bool(door.call("crypt.tidy", path=path))
    except (door.DoorError, OSError) as e:
        logger.warning("[Encrypted shares] the hidden folder a failed making of %s left stays: %s", name, e)
        return False
    if removed:
        logger.info("[Encrypted shares] the hidden folder a failed making of %s left was removed", name)
    return removed


_FIRST_FILES_MAX = {st.CONF: 64 * 1024, "gocryptfs.diriv": 64}  # gocryptfs -init's own small files
_NOFOLLOW_DIR = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def _tidy_place_of(path: str) -> tuple[str, str]:
    """crypt.tidy's argument checked: (the shared folder's place, its hidden folder). The place is
    checked as a new shared folder's is (a full path inside the storage roots, not Kiboto's own data
    folder, through no link) and its name as a shared folder's; the hidden folder is built from them
    and must stay inside <parent>/.kiboto-crypt."""
    from backend.fsutil import ENCRYPTED_HIDDEN_NAMES
    from backend.services.samba_engine import validate_share_path

    raw = path or ""
    plain = os.path.normpath(raw)
    if not os.path.isabs(raw) or ".." in raw.split(os.sep) or "\x00" in raw:
        raise ValueError("crypt.tidy takes an encrypted shared folder's full path")
    name = os.path.basename(plain)
    if not name or name.startswith(".") or name in ENCRYPTED_HIDDEN_NAMES or st.HIDDEN in plain.split(os.sep):
        raise ValueError("that is not a shared folder's name")
    if os.path.realpath(plain) != plain or validate_share_path(plain) != plain:
        raise ValueError("a shared folder's hidden folder is tidied only inside the storage, through no link")
    base = os.path.normpath(os.path.join(os.path.dirname(plain), st.HIDDEN))
    if validate_share_path(base) != base:  # the storage root itself has no hidden folder beside it
        raise ValueError("a shared folder's hidden folder is tidied only inside the storage, through no link")
    place = os.path.normpath(os.path.join(base, name))
    if not place.startswith(base + os.sep) or not st.is_cipher_root(place):
        raise ValueError("that is not an encrypted shared folder's hidden folder")
    return plain, place


def tidy_in_door(path: str) -> bool:
    """crypt.tidy: the hidden folder a making that failed left beside a shared folder,
    <parent>/.kiboto-crypt/<name>, removed (only it, never .kiboto-crypt or anything else) while
    - it holds nothing, or only gocryptfs's first files of that making (data/gocryptfs.conf and
      data/gocryptfs.diriv, small plain files),
    - nothing is mounted at the shared folder's place, at the hidden folder or below it, and
    - no record names an encrypted shared folder there (the web process's record and the
      encrypted places only ever make it refuse more).
    Each entry is checked, then removed one by one through folders held open with O_NOFOLLOW;
    never a tree, never through a link. False when there is nothing there; ValueError (said
    plainly) for anything else, RuntimeError when the removal itself failed."""
    import stat

    from backend import encrypted_places
    from backend.services.dir_fds import open_dir_nofollow

    plain, place = _tidy_place_of(path)
    if any(os.path.normpath(str(r.get("path") or "/")) == plain for r in st.record().values()):
        raise ValueError("an encrypted shared folder is recorded there: its hidden folder stays")
    if encrypted_places.place_of(plain, resolve=False) == plain:
        raise ValueError("an encrypted folder is registered there: its hidden folder stays")
    if st.mounted_at_or_below(plain) or st.mounted_at_or_below(place):
        raise ValueError("something is mounted there: the hidden folder stays")
    name = os.path.basename(place)
    try:
        top = open_dir_nofollow("/", os.path.dirname(place).lstrip(os.sep))
    except FileNotFoundError:
        return False
    except OSError:
        raise ValueError("the hidden folder is reached through a link or a file: it stays") from None
    try:
        try:
            seen = os.lstat(name, dir_fd=top)
        except FileNotFoundError:
            return False
        if not stat.S_ISDIR(seen.st_mode):
            raise ValueError("the hidden folder is a link or a file, not a folder: it stays")
        fd = os.open(name, _NOFOLLOW_DIR, dir_fd=top)
        try:
            now = os.fstat(fd)
            if (now.st_dev, now.st_ino) != (seen.st_dev, seen.st_ino):
                raise ValueError("the hidden folder changed while it was looked at: it stays")
            _tidy_inside(fd)
        finally:
            os.close(fd)
        try:
            os.rmdir(name, dir_fd=top)
        except OSError as e:
            raise RuntimeError(f"the hidden folder could not be removed: {e.strerror}") from None
    finally:
        os.close(top)
    logger.info("[Encrypted shares] the empty hidden folder of %s was removed", name)
    return True


def _tidy_inside(fd: int) -> None:
    """What the hidden folder (held open) holds: nothing, or only `data` with gocryptfs's first
    files in it. Everything is checked before the first one is removed."""
    import stat

    names = os.listdir(fd)
    if not names:
        return
    if names != [st.DATA] or not stat.S_ISDIR(os.lstat(st.DATA, dir_fd=fd).st_mode):
        raise ValueError("the hidden folder holds more than a failed making's first files: it stays")
    data = os.open(st.DATA, _NOFOLLOW_DIR, dir_fd=fd)
    try:
        inside = os.listdir(data)
        for n in inside:
            info = os.lstat(n, dir_fd=data) if n in _FIRST_FILES_MAX else None
            if info is None or not stat.S_ISREG(info.st_mode) or info.st_size > _FIRST_FILES_MAX[n]:
                raise ValueError("the hidden folder holds more than a failed making's first files: it stays")
        try:
            for n in inside:
                os.unlink(n, dir_fd=data)
        except OSError as e:
            raise RuntimeError(f"gocryptfs's first files could not be removed: {e.strerror}") from None
    finally:
        os.close(data)
    try:
        os.rmdir(st.DATA, dir_fd=fd)
    except OSError as e:
        raise RuntimeError(f"the hidden folder could not be emptied: {e.strerror}") from None


def give_place(root: str) -> bool:
    """As root (the host door's storage.share_folder, or a Companion run as root): a new encrypted
    shared folder's hidden folder for its files, <parent>/.kiboto-crypt/<name>, goes to the file
    server's people (nobody:users, 0770) as a shared folder does, so Kiboto's web process (in the
    users group) can make the encrypted files and write the key box in it. Only that exact place,
    beside a folder inside the storage and through no link: everything else in or below
    .kiboto-crypt stays refused (fsutil.encrypted_refused). False for any other folder (left as it
    is); ValueError or RuntimeError when the place is not one or could not be handed over."""
    from backend import owned
    from backend.fsutil import in_storage

    norm = os.path.normpath(root or "")
    if not st.is_cipher_root(norm):
        return False
    beside = os.path.dirname(os.path.dirname(norm))
    if in_storage(beside) != beside or os.path.realpath(norm) != norm or not os.path.isdir(norm):
        raise ValueError("an encrypted shared folder's files are kept only beside it, inside the storage")
    owned.hand_to_people(norm, "nobody", "users", 0o770)
    now = os.lstat(norm)
    if (now.st_uid, now.st_gid) != owned._ids("nobody", "users") or now.st_mode & 0o770 != 0o770:
        raise RuntimeError("the folder for the encrypted files could not be handed to the file server's people")
    return True


# --- opening and locking ---------------------------------------------------------------------------
def _through_door() -> bool:
    from backend import door

    return os.geteuid() != 0 and door.available()


def _box(name: str, path: str) -> str:
    """The key box beside the files; the copy in the record when that one is gone."""
    from backend.services import folder_keyslots as fk

    try:
        return fk.read_box(st.box_path(path))
    except OSError:
        kept = str(st.record().get(name, {}).get("box") or "")
        if not kept:
            raise EncryptedShareError("This folder's key box is missing.", "no_box") from None
        logger.warning("[Encrypted shares] %s: the key box beside the files is gone; using Kiboto's copy", name)
        return kept


def _guarded(name: str) -> None:
    now = time.time()
    recent = [t for t in _wrong.get(name, []) if now - t < GUESS_WINDOW]
    _wrong[name] = recent
    if len(recent) >= GUESS_LIMIT:
        wait = int(GUESS_WINDOW - (now - recent[0])) // 60 + 1
        raise EncryptedShareError(f"Too many wrong tries for this folder. Try again in {wait} minutes.", "rate_limited")


def _key_of(name: str, path: str, secret: str) -> bytes:
    """The folder key from its password or its recovery key; wrong ones count toward the limit."""
    from backend.services import folder_keyslots as fk

    r = st.record()[name]
    _guarded(name)
    try:
        key = fk.unwrap(_box(name, path), str(r["id"]), secret)
    except fk.WrongSecret:
        _wrong.setdefault(name, []).append(time.time())
        raise EncryptedShareError("That password or recovery key is wrong.", "wrong_secret") from None
    _wrong.pop(name, None)
    return key


def _open(name: str, path: str, key: bytes) -> None:
    from backend.services import folder_keyslots as fk

    hexkey = fk.as_gocryptfs(key)
    if _through_door():
        from backend import door

        try:
            door.call("crypt.mount_key", cipher=st.cipher_dir(path), plain=path, master_key=hexkey, read_only=False)
        except door.DoorError as e:
            raise EncryptedShareError(f"The folder couldn't be opened: {e}") from None
    else:
        mount_here(st.cipher_dir(path), path, hexkey)
    _update(name, opened_in=_version(), reason=None)
    _serve()


def unlock(name: str, secret: str) -> dict[str, Any]:
    """Opens it with its password or its recovery key."""
    r = st.record().get(name)
    if not r or r.get("making"):
        raise KeyError(name)
    path = str(r["path"])
    if not st.is_open(path):
        _clear(path)
        _open(name, path, _key_of(name, path, secret))
    return {"name": name, "unlocked": True}


def lock(name: str) -> dict[str, Any]:
    """Locks it: Samba stops serving it first, then it is unmounted. Something that still has a
    file open in it keeps it open, and Samba serves it again."""
    r = st.record().get(name)
    if not r or r.get("making"):
        raise KeyError(name)
    path = str(r["path"])
    if st.is_open(path):
        _update(name, locking=True)
        try:
            _serve(close_sessions=True)
            if not _unmount(path):
                time.sleep(1)  # Samba lets go of its open files a moment after it is told
                if not _unmount(path):
                    raise EncryptedShareError(
                        "Something still has a file open in it. Close it and lock the folder again.", "busy"
                    )
        finally:
            _update(name, locking=None)
            _serve()
    else:
        _clear(path)
    _update(name, opened_in=None, reason=None)
    return {"name": name, "unlocked": False}


def change_password(name: str, secret: str, new_password: str) -> dict[str, Any]:
    """A new password, given the old one or the recovery key: the key box is wrapped again, nothing
    else changes. Copies of the box made before (backups) still open with the old password."""
    from backend.services import folder_keyslots as fk

    check_password(new_password)
    r = st.record().get(name)
    if not r or r.get("making"):
        raise KeyError(name)
    path = str(r["path"])
    _guarded(name)
    try:
        box = fk.change_password(_box(name, path), str(r["id"]), secret, new_password)
    except fk.WrongSecret:
        _wrong.setdefault(name, []).append(time.time())
        raise EncryptedShareError("That password or recovery key is wrong.", "wrong_secret") from None
    _wrong.pop(name, None)
    fk.write_box(st.box_path(path), box)
    _update(name, box=box)
    logger.info("[Encrypted shares] %s has a new password", name)
    return {"name": name, "changed": True}


@json_locked(lambda *a, **k: st.RECORD_FILE)
def forget(name: str) -> bool:
    """The shared folder is deleted: only while locked. Its encrypted files and key box stay."""
    from backend import encrypted_places

    shares = st.record()
    r = shares.get(name)
    if not r:
        return False
    if st.is_open(str(r.get("path") or "")):
        raise ValueError("Lock the encrypted folder before you stop sharing it.")
    if r.get("open_at_start"):
        _unseal_quietly(str(r.get("path") or ""), str(r.get("id") or ""))
    del shares[name]
    _save(shares)
    encrypted_places.unregister(str(r["path"]))
    return True


def _unseal_quietly(path: str, folder_id: str) -> None:
    """A deleted shared folder no longer opens at start (its encrypted files stay)."""
    from backend import door

    args = {"pool_id": "", "name": "", "path": path, "folder_id": folder_id, "secret": "", "on": False}
    try:
        door.via("fenc.seal", seal_args_here, **args)
    except (ValueError, RuntimeError, OSError) as e:
        logger.warning("[Encrypted shares] %s still has a sealed key: %s", path, e)


@json_locked(lambda *a, **k: st.RECORD_FILE)
def rename(old: str, new: str) -> None:
    """The shared folder an encrypted folder is, under another name (a switch-over, folder_convert):
    its record is keyed by the shared folder's name."""
    shares = st.record()
    if old not in shares:
        raise KeyError(old)
    if new in shares:
        raise ValueError(f"There is already an encrypted shared folder called {new}.")
    shares[new] = shares.pop(old)
    _save(shares)
    _wrong.pop(old, None)


def refuse_while_open(name: str) -> None:
    r = st.record().get(name)
    if r and st.is_open(str(r.get("path") or "")):
        raise ValueError("Lock the encrypted folder before you stop sharing it.")


def _serve(close_sessions: bool = False) -> None:
    """Samba's settings again, so it serves the open folders and none that is locked or locking."""
    try:
        from backend.services.samba_engine import get_samba_engine

        eng = get_samba_engine()
        eng.generate_and_save_conf()
        eng.reload_service(close_sessions=close_sessions)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Encrypted shares] Samba was not told: %s", e)


def _unmount(path: str) -> bool:
    if _through_door():
        from backend import door

        try:
            return bool(door.call("crypt.unmount", path=path))
        except door.DoorError as e:
            logger.info("[Encrypted shares] %s stays open: %s", path, e)
            return False
    try:
        return unmount_here(path)
    except RuntimeError as e:
        logger.info("[Encrypted shares] %s stays open: %s", path, e)
        return False


def _clear(path: str) -> None:
    """A dead mount (its gocryptfs ended) let go, and the empty place closed again."""
    if st.is_dead(path) or not st.is_open(path):
        _unmount(path)


def _protect_place(path: str) -> None:
    if not _through_door():
        protect(path)  # through the door, crypt.unmount closes it


# --- at start ------------------------------------------------------------------------------------------
def at_start() -> int:
    """Kiboto started: every encrypted shared folder is registered as one, and each that was open and
    is not now (an update restarted the host door, or the machine restarted) is let go and says so.
    Returns how many are locked now."""
    from backend import encrypted_places

    shares = st.record()
    encrypted_places.sync_engine("gocryptfs", {str(r["path"]): str(r["id"]) for r in shares.values() if r.get("path")})
    locked = 0
    for name, r in shares.items():
        path = str(r.get("path") or "")
        if not path or r.get("making") or st.is_open(path):
            continue
        locked += 1
        _clear(path)
        was = r.get("opened_in")
        if was:
            _update(name, opened_in=None, reason="update" if str(was) != _version() else "restart")
            logger.warning("[Encrypted shares] %s is locked: it was open before Kiboto restarted", name)
    if locked:
        _serve()
    return locked


# --- the work as root: here, or in the host door ---------------------------------------------------------
def pair_checked(cipher: str, plain: str) -> tuple[str, str]:
    """For the host door: an encrypted shared folder's files and its readable place, from their shape
    alone (no file the web process writes): <parent>/.kiboto-crypt/<name>/data and <parent>/<name>,
    inside the storage roots, off the system disk, through no link, and gocryptfs's own files there."""
    from backend.services.samba_engine import validate_share_path

    plain, cipher = os.path.normpath(plain or ""), os.path.normpath(cipher or "")
    if not os.path.isabs(plain) or ".." in plain.split(os.sep) or cipher != st.cipher_dir(plain):
        raise ValueError("an encrypted shared folder opens only at its own place")
    if os.path.basename(plain) in ("", st.HIDDEN):
        raise ValueError("an encrypted shared folder opens only at its own place")
    for p in (plain, cipher):
        if os.path.realpath(p) != p:
            raise ValueError("an encrypted shared folder is not reached through a link")
        validate_share_path(p)
    from backend.hardware.pal_storage import get_storage_platform

    off_system = getattr(get_storage_platform(), "_not_on_the_system_disk", None)
    if off_system:
        off_system(plain)
    if not st.is_whole_share(plain):
        raise ValueError("that is not an encrypted shared folder")
    return cipher, plain


def is_whole_share(path: str) -> bool:
    return st.is_whole_share(os.path.normpath(path or "/"))


def mount_in_door(cipher: str, plain: str, master_key: str, read_only: bool) -> bool:
    """crypt.mount_key for an encrypted shared folder: onto its own empty place only, so no folder
    with files in it is ever hidden under a mount."""
    cipher, plain = pair_checked(cipher, plain)
    try:
        mount_here(cipher, plain, master_key, read_only)
    except EncryptedShareError as e:
        raise RuntimeError(str(e)) from None
    return True


def unmount_in_door(path: str) -> bool:
    """crypt.unmount for an encrypted shared folder: unmounted (refused while busy), and its empty
    place closed."""
    pair_checked(st.cipher_dir(path), path)
    return unmount_here(os.path.normpath(path))


_HEX_KEY = re.compile(r"^(?:[0-9a-f]{8}-){7}[0-9a-f]{8}$")


def _tool(*cmd: str) -> bool:
    """umount or chattr, as root (in the door, or in a Companion that runs as root); True when it
    worked. Started through host_basics.run, the door's own runner (ADR 0006)."""
    from backend.services import host_basics

    return host_basics.run(list(cmd), 30)[0] == 0


def mount_here(cipher: str, plain: str, master_key: str, read_only: bool = False) -> None:
    if not _HEX_KEY.match(master_key or ""):
        raise EncryptedShareError("That is not a folder key.")
    if st.is_dead(plain):
        _tool("umount", "-l", plain)
    if st.is_open(plain):
        return
    if not os.path.isdir(plain) or os.path.islink(plain) or os.listdir(plain):
        raise EncryptedShareError("The folder's place is not empty, so it is not opened over it.", "not_empty")
    flags = ["-q", "-masterkey=stdin", "-allow_other", *(["-ro"] if read_only else [])]
    code, out = _gocryptfs([*flags, cipher, plain], master_key)
    if code != 0 or not st.is_open(plain):
        raise EncryptedShareError(f"The folder couldn't be opened: {out[:200] or code}")


def unmount_here(path: str) -> bool:
    """Unmounted, a dead mount let go, and the empty place closed. RuntimeError while busy."""
    if st.is_dead(path):
        _tool("umount", "-l", path)
    elif st.is_open(path) and not _tool("umount", path):
        raise RuntimeError("Something still has a file open in it.")
    if st.mount_type(path) == st.FS_TYPE:
        raise RuntimeError("Something still has a file open in it.")
    protect(path)
    return True


def protect(path: str) -> bool:
    """The empty place of a locked folder: root's, mode 000, immutable where the file system allows,
    so nothing can be written there unencrypted, by Samba or by anything running as root. A place
    with something in it is left as it is. True when closed."""
    from backend.services.dir_fds import open_dir_nofollow

    if os.geteuid() != 0 or st.mount_type(path):
        return False
    try:
        fd = open_dir_nofollow(os.sep, os.path.normpath(path))
    except OSError:
        return False
    try:
        if os.listdir(fd):
            logger.warning("[Encrypted shares] %s is locked but not empty: left as it is", path)
            return False
        was = os.fstat(fd)
        if (was.st_uid, was.st_gid, was.st_mode & 0o7777) != (0, 0, 0):
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0)
    except OSError as e:  # an immutable place can't be changed: it was closed before
        logger.debug("[Encrypted shares] %s not changed: %s", path, e)
    finally:
        os.close(fd)
    if shutil.which("chattr"):
        _tool("chattr", "+i", path)
    return True


# --- open at start (folder_seal): the folder key sealed to this machine's TPM ----------------------
SEAL_WRONG = "That password or recovery key is wrong."


def seal_in_door(path: str, folder_id: str, secret: str, on: bool) -> dict[str, Any]:
    """fenc.seal for a folder of this engine, as root: on, given its password or recovery key, a
    secret sealed to the TPM and the folder's key box with a "tpm" slot for it, which comes back for
    the web process to keep (the box is its file); off, the sealed secret gone. The folder is found
    by its shape on disk (pair_checked), the box read beside its files."""
    from backend.services import folder_keyslots as fk
    from backend.services import folder_seal

    _cipher, plain = pair_checked(st.cipher_dir(path), path)
    if not _ID.match(folder_id or ""):
        raise ValueError("that is not an encrypted shared folder's id")
    if not on:
        folder_seal.forget(folder_id)
        return {"open_at_start": False}
    try:
        box = fk.read_box(st.box_path(plain))
    except OSError:
        raise ValueError("This folder's key box is missing.") from None
    sealed = folder_seal.new_secret()
    try:  # its password or recovery key, checked before anything is sealed
        new_box = fk.add_slot(box, folder_id, secret, folder_seal.SLOT, sealed)
    except ValueError:
        raise ValueError(SEAL_WRONG) from None
    folder_seal.seal_secret(folder_id, {"engine": "gocryptfs", "path": plain}, sealed)
    return {"open_at_start": True, "box": new_box}


def seal_args_here(pool_id: str, name: str, path: str, folder_id: str, secret: str, on: bool) -> dict[str, Any]:
    """fenc.seal's arguments, where this process does the work itself (a Companion run as root)."""
    if pool_id or name:
        raise ValueError("a folder of this kind is named by its place")
    return seal_in_door(path, folder_id, secret, on)


def open_sealed_here(path: str, folder_id: str, secret: str) -> None:
    """At start, as root: the folder opened with the secret sealed to the TPM. Its key box is read
    beside its files; it opens nothing unless it has the "tpm" slot that secret opens."""
    from backend.services import folder_keyslots as fk

    cipher, plain = pair_checked(st.cipher_dir(path), path)
    key = fk.unwrap(fk.read_box(st.box_path(plain)), folder_id, secret)
    mount_here(cipher, plain, fk.as_gocryptfs(key))


def set_open_at_start(name: str, secret: str, on: bool) -> dict[str, Any]:
    """Open at start on (with the password or the recovery key) or off, for one folder."""
    from backend import door
    from backend.services import folder_keyslots as fk
    from backend.services import folder_seal

    r = st.record().get(name)
    if not r or r.get("making"):
        raise KeyError(name)
    if not folder_seal.offered():
        raise EncryptedShareError(folder_seal.NOT_HERE, "not_here")
    path, folder_id = str(r["path"]), str(r["id"])
    args = {"pool_id": "", "name": "", "path": path, "folder_id": folder_id, "secret": secret if on else ""}
    if on:
        _guarded(name)
    try:
        done = door.via("fenc.seal", seal_args_here, **args, on=bool(on))
    except ValueError as e:
        if on and str(e) == SEAL_WRONG:
            _wrong.setdefault(name, []).append(time.time())
            raise EncryptedShareError(SEAL_WRONG, "wrong_secret") from None
        raise EncryptedShareError(str(e), "not_sealed") from None
    except (RuntimeError, OSError) as e:
        raise EncryptedShareError(str(e), "not_sealed") from None
    if on:
        _wrong.pop(name, None)
        box = str((done or {}).get("box") or "")
        if not box:
            raise EncryptedShareError(folder_seal.NOT_SEALED, "not_sealed")
    else:
        box = fk.drop_slot(_box(name, path), folder_seal.SLOT)
    fk.write_box(st.box_path(path), box)
    _update(name, box=box, open_at_start=True if on else None)
    logger.info("[Encrypted shares] %s opens by itself at start: %s", name, "on" if on else "off")
    return {"name": name, "open_at_start": bool(on)}
