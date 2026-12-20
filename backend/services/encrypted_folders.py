"""Encrypted folders inside a share (FEAT-13), with gocryptfs.

The encrypted files live in the share, in a hidden folder (".kiboto-encrypted/<name>"), so
snapshots, backups and SMB from the host only ever see encrypted names and contents. When the
folder is unlocked with its password, its readable files appear in Kiboto at
/mnt/encrypted/<name>: in Files, WebDAV and SFTP, for the people who may use the share it is in.
Locking it, or restarting Kiboto, takes them away again. Deleting a file there puts it in the
folder's own Recycle Bin, which is inside the encryption.

The password is never stored, unless "unlock when Kiboto starts" is on: then it is kept sealed
with the data key (secret_box), which is convenient and weaker, and said so. Creating a folder
shows its recovery key once; with it the files can be read even if the password is lost.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import time
from typing import Any

from backend import legacy_names
from backend.config import logger
from backend.fsutil import ENCRYPTED_HIDDEN, atomic_write_json, json_locked
from backend.services import encrypted_index as ei
from backend.services.encrypted_index import bin_for, grant_paths, plain_path

__all__ = ["bin_for", "grant_paths", "plain_path"]  # kept here too, beside the rest

HIDDEN = ENCRYPTED_HIDDEN  # in the share: the encrypted files
# Letters and digits of any language, spaces, dots, dashes and underscores; it can't start with a
# dot or a space (NUX-11: "Fotos Großeltern" and "家庭照片" are names too)
NAME_RE = re.compile(r"^[^\W_][\w .-]{0,47}$")


def clean_name(name: str) -> str:
    import unicodedata

    return unicodedata.normalize("NFC", (name or "").strip())


MASTER_KEY_RE = re.compile(r"((?:[0-9a-f]{8}-){7}[0-9a-f]{8})")
TOOL_SECS = 120  # gocryptfs derives the key with scrypt: a few seconds on a slow CPU


class EncryptedFolderError(Exception):
    """gocryptfs refused or failed; the message says why, for the person."""


def tool() -> str | None:
    return shutil.which("gocryptfs")


def _settings() -> dict[str, Any]:
    return {"folders": ei.folders()}


def cipher_path(share_path: str, name: str) -> str:
    """Where a folder's encrypted files are: inside the share, never through a link. Anyone who may
    write to the share (an NFS client can make links) could otherwise point the hidden folder
    elsewhere, and Kiboto would make or open the encrypted files there."""
    path = os.path.join(legacy_names.existing(share_path, HIDDEN, legacy_names.OLD_ENCRYPTED_HIDDEN), name)
    top = os.path.realpath(share_path)
    if os.path.realpath(path) != os.path.join(top, os.path.relpath(path, share_path)):
        raise ValueError("The share's folder for encrypted files is a link; Kiboto does not follow it.")
    return path


def rename_hidden_folders() -> int:
    """A share's hidden folder named before the rebrand takes Kiboto's name, at start and only while
    none of that share's encrypted folders is open. Returns how many were renamed."""
    renamed = 0
    mounted = _mounted()
    folders = ei.folders()
    for share in {str(f.get("share") or "") for f in folders.values()} - {""}:
        if any(plain_path(n) in mounted for n, f in folders.items() if f.get("share") == share):
            continue
        try:
            path = _share_path(share)
        except ValueError:
            continue  # the share is gone or not mounted now: next start
        old = os.path.join(path, legacy_names.OLD_ENCRYPTED_HIDDEN)
        if os.path.isdir(old) and not os.path.islink(old):
            renamed += legacy_names.moved(path, HIDDEN, legacy_names.OLD_ENCRYPTED_HIDDEN) == os.path.join(path, HIDDEN)
    return renamed


def _mounted() -> set[str]:
    """Mount points of gocryptfs folders that are open now."""
    from backend.fsutil import open_encrypted

    return open_encrypted()


def is_unlocked(name: str) -> bool:
    """Open, and answering: one whose gocryptfs ended (a restart of what started it) is listed as
    mounted still, but is not open."""
    path = plain_path(name)
    if path not in _mounted():
        return False
    try:
        os.stat(path)
    except OSError:
        return False
    return True


def _share_path(share: str) -> str:
    from backend.hardware.pal_storage import get_storage_platform

    path = next(
        (str(getattr(sh, "mountpoint", "") or "") for sh in get_storage_platform().list_shares() if sh.name == share),
        "",
    )
    if path and not os.path.isdir(path):
        path = ""
    if not path:
        raise ValueError(f"There is no share called {share} on this server.")
    return path


def listing() -> list[dict[str, Any]]:
    """Every encrypted folder: where it is, and whether it is open now."""
    open_now = _mounted()
    return [
        {
            "name": name,
            "share": f.get("share", ""),
            "path": plain_path(name),
            "unlocked": plain_path(name) in open_now,
            "unlock_at_start": bool(f.get("password")),
            "created": f.get("created", 0),
            "people": ei.people_of(name),
        }
        for name, f in sorted(_settings()["folders"].items())
    ]


def share_of(name: str) -> str | None:
    f = _settings()["folders"].get(name)
    return f.get("share") if f else None


def _run(args: list[str], password: str) -> tuple[int, str]:
    from backend.proc import run_bounded

    exe = tool()
    if not exe:
        raise EncryptedFolderError("This Kiboto image has no gocryptfs, so it can't open encrypted folders.")
    # the password goes in on stdin, never on the command line or on disk
    r = run_bounded([exe, *args], timeout=TOOL_SECS, input=password + "\n", capture_output=True, text=True)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _master_key(cipher: str, password: str) -> str:
    """The folder's master key, its recovery key: gocryptfs -init shows it only on a terminal
    ("suppressing master key display"), so gocryptfs-xray reads it with the password (NREL-1).
    In groups of eight, as gocryptfs -masterkey takes it."""
    from backend.proc import run_bounded

    exe = shutil.which("gocryptfs-xray")
    if not exe:
        return ""
    conf = os.path.join(cipher, "gocryptfs.conf")
    r = run_bounded(
        [exe, "-dumpmasterkey", conf], timeout=TOOL_SECS, input=password + "\n", capture_output=True, text=True
    )
    raw = (r.stdout or "").strip().lower()
    if r.returncode != 0 or not re.fullmatch(r"[0-9a-f]{64}", raw):
        logger.warning("[Encrypted folders] the recovery key couldn't be read for %s", os.path.basename(cipher))
        return ""
    return "-".join(raw[i : i + 8] for i in range(0, 64, 8))


def _through_door() -> bool:
    """Once Kiboto is not root (ADR 0006) it cannot mount: fusermount3 is set-uid and the web
    process gets no new privileges. The host door mounts and unmounts the folders then."""
    from backend import door

    return os.geteuid() != 0 and door.available()


def _mount(cipher: str, plain: str, password: str, read_only: bool = False) -> None:
    if _through_door():
        from backend import door

        try:
            door.call("crypt.mount", cipher=cipher, plain=plain, password=password, read_only=bool(read_only))
        except door.DoorError as e:
            raise EncryptedFolderError(str(e)) from None
        return
    _mount_here(cipher, plain, password, read_only)


def mount_in_door(cipher: str, plain: str, password: str, read_only: bool) -> bool:
    """The door's side (crypt.mount): an encrypted folder inside the storage folders onto Kiboto's
    own mount point for it, open to the web user (-allow_other; gocryptfs as root gives new files
    to whoever makes them)."""
    from backend.services.samba_engine import validate_share_path

    if os.path.dirname(os.path.normpath(plain)) != ei.ROOT or not os.path.basename(plain):
        raise ValueError("an encrypted folder opens only in Kiboto's own place for it")
    validate_share_path(cipher)
    if not os.path.isfile(os.path.join(cipher, "gocryptfs.conf")):
        raise ValueError("that is not an encrypted folder")
    _clear_dead(plain)
    try:
        _mount_here(cipher, plain, password, read_only, others=True)
    except EncryptedFolderError as e:
        raise RuntimeError(str(e)) from None
    return True


def _mount_here(cipher: str, plain: str, password: str, read_only: bool = False, others: bool = False) -> None:
    os.makedirs(plain, exist_ok=True)
    # no -nosyslog: the mount runs on in the background, and with it the background process would
    # keep our output pipes open, so this call would wait out its time limit (NREL-4)
    flags = ["-q", *(["-ro"] if read_only else []), *(["-allow_other"] if others else [])]
    code, out = _run([*flags, cipher, plain], password)
    if code == 12:
        raise EncryptedFolderError("That password is wrong.")
    if code != 0:
        raise EncryptedFolderError(f"The folder couldn't be opened: {out.strip()[:200] or code}")


def tidy_key(typed: str) -> str:
    """A recovery key as gocryptfs takes it (eight groups of eight hex digits); "" when what was
    typed can't be one. Spaces, dashes and capitals as written down are fine."""
    raw = re.sub(r"[\s-]+", "", typed or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", raw):
        return ""
    return "-".join(raw[i : i + 8] for i in range(0, 64, 8))


def _mount_key(cipher: str, plain: str, master_key: str, read_only: bool = False) -> None:
    """Opens a folder with its recovery key (gocryptfs -masterkey, read from stdin)."""
    if _through_door():
        from backend import door

        try:
            door.call("crypt.mount_key", cipher=cipher, plain=plain, master_key=master_key, read_only=bool(read_only))
        except door.DoorError as e:
            raise EncryptedFolderError(str(e)) from None
        return
    _mount_key_here(cipher, plain, master_key, read_only)


def _own_place(cipher: str, plain: str) -> None:
    """The door's checks for a mount: Kiboto's own mount point for these folders, and an encrypted
    folder's files inside the storage, reached without a link."""
    from backend.services.samba_engine import validate_share_path

    if os.path.dirname(os.path.normpath(plain)) != ei.ROOT or not os.path.basename(plain) or ".." in plain.split("/"):
        raise ValueError("an encrypted folder opens only in Kiboto's own place for it")
    if os.path.realpath(cipher) != os.path.normpath(cipher):
        raise ValueError("an encrypted folder's files are not reached through a link")
    validate_share_path(cipher)
    if not os.path.isfile(os.path.join(cipher, "gocryptfs.conf")) or os.path.islink(
        os.path.join(cipher, "gocryptfs.conf")
    ):
        raise ValueError("that is not an encrypted folder")


def mount_key_in_door(cipher: str, plain: str, master_key: str, read_only: bool) -> bool:
    """The door's side (crypt.mount_key): as mount_in_door, with the recovery key. A shared folder
    encrypted as a whole opens with its key too (encrypted_shares, which checks it by its shape)."""
    from backend.services import encrypted_shares

    if encrypted_shares.is_whole_share(plain):
        return encrypted_shares.mount_in_door(cipher, plain, master_key, read_only)
    _own_place(cipher, plain)
    if not tidy_key(master_key):
        raise ValueError("that is not a recovery key")
    _clear_dead(plain)
    try:
        _mount_key_here(cipher, plain, tidy_key(master_key), read_only, others=True)
    except EncryptedFolderError as e:
        raise RuntimeError(str(e)) from None
    return True


WRONG_KEY = "That recovery key is wrong."
EMPTY_KEY = "This folder has no files yet, so its recovery key can't be checked. Open it with its password."


def _key_opens(cipher: str, master_key: str) -> bool:
    """Whether the key is this folder's. gocryptfs takes any key with -masterkey and only reading
    tells: a wrong one decrypts no name and no file. Read-only, in a place of its own, let go after.
    EncryptedFolderError when there is nothing to read yet."""
    import tempfile

    names = [n for n in os.listdir(cipher) if n not in ("gocryptfs.conf", "gocryptfs.diriv")]
    if not names:
        raise EncryptedFolderError(EMPTY_KEY)
    probe = tempfile.mkdtemp(prefix="kiboto-key-check-")
    try:
        code, _out = _run(["-q", "-ro", "-masterkey=stdin", cipher, probe], master_key)
        if code != 0:
            return False
        try:
            return _reads(probe)
        finally:
            _unmount_here(probe)
    finally:
        with contextlib.suppress(OSError):  # still mounted: left for the next start
            os.rmdir(probe)


def _reads(plain: str) -> bool:
    """Names came out, and the first file with content reads (each file is checked with the key)."""
    try:
        entries = list(os.scandir(plain))
    except OSError:
        return False
    if not entries:
        return False
    for e in entries:
        try:
            if not e.is_file(follow_symlinks=False) or e.stat(follow_symlinks=False).st_size == 0:
                continue
            with open(e.path, "rb") as f:
                f.read(1)
        except OSError:
            return False
        break
    return True


def _unmount_here(path: str, fallback: bool = True) -> bool:
    """A folder this process mounted closed: FUSE's own way, then (with `fallback`) umount, root's."""
    from backend.proc import run_bounded

    for cmd in (["fusermount3", "-u", path], ["umount", path])[: 2 if fallback else 1]:
        if run_bounded(cmd, timeout=30, capture_output=True, text=True).returncode == 0:
            return True
    return False


def _mount_key_here(cipher: str, plain: str, master_key: str, read_only: bool = False, others: bool = False) -> None:
    if not _key_opens(cipher, master_key):
        raise EncryptedFolderError(WRONG_KEY)
    os.makedirs(plain, exist_ok=True)
    flags = ["-q", "-masterkey=stdin", *(["-ro"] if read_only else []), *(["-allow_other"] if others else [])]
    code, out = _run([*flags, cipher, plain], master_key)
    if code != 0:
        raise EncryptedFolderError(f"The folder couldn't be opened: {out.strip()[:200] or code}")


def _passwd(cipher: str, secret: str, new_password: str, with_key: bool) -> None:
    """A new password for the folder (gocryptfs -passwd), given the old one or the recovery key."""
    if _through_door():
        from backend import door

        try:
            door.call("crypt.passwd", cipher=cipher, secret=secret, new_password=new_password, with_key=bool(with_key))
        except door.DoorError as e:
            raise EncryptedFolderError(str(e)) from None
        return
    _passwd_here(cipher, secret, new_password, with_key)


def passwd_in_door(cipher: str, secret: str, new_password: str, with_key: bool) -> bool:
    """The door's side (crypt.passwd): only an encrypted folder's own files in the storage, never
    through a link; the old password or the recovery key, checked before anything changes."""
    from backend.services.samba_engine import validate_share_path

    if os.path.realpath(cipher) != os.path.normpath(cipher):
        raise ValueError("an encrypted folder's files are not reached through a link")
    validate_share_path(cipher)
    if not os.path.isfile(os.path.join(cipher, "gocryptfs.conf")) or os.path.islink(
        os.path.join(cipher, "gocryptfs.conf")
    ):
        raise ValueError("that is not an encrypted folder")
    _check_password(new_password)
    if with_key and not tidy_key(secret):
        raise ValueError("that is not a recovery key")
    try:
        _passwd_here(cipher, tidy_key(secret) if with_key else secret, new_password, with_key)
    except EncryptedFolderError as e:
        raise RuntimeError(str(e)) from None
    return True


def _passwd_here(cipher: str, secret: str, new_password: str, with_key: bool) -> None:
    # gocryptfs takes any key with -masterkey: a wrong one would lock the files away for good
    if with_key and not _key_opens(cipher, secret):
        raise EncryptedFolderError(WRONG_KEY)
    # both on stdin, a line each: the old password (or the key), then the new one
    flags = ["-q", "-passwd", *(["-masterkey=stdin"] if with_key else [])]
    code, out = _run([*flags, cipher], f"{secret}\n{new_password}")
    if code == 12:
        raise EncryptedFolderError("That password is wrong.")
    if code != 0:
        raise EncryptedFolderError(f"The password couldn't be changed: {out.strip()[:200] or code}")


MIN_PASSWORD = 12  # its encrypted files sit in the share, where they can be tried offline (NSEC-4)


def _check_password(password: str) -> None:
    from backend.password_policy import password_problem

    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Use at least {MIN_PASSWORD} characters: a few words make a good one.")
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)


@json_locked(lambda *a, **k: ei.SETTINGS_FILE)
def create(share: str, name: str, password: str, unlock_at_start: bool = False, owner: str = "") -> dict[str, Any]:
    """Makes an encrypted folder in a share and opens it. Returns its recovery key, shown once.
    Only its maker may open it at first (NSEC-5); set_people() adds others."""
    from backend import secret_box

    name = clean_name(name)
    if not NAME_RE.match(name):
        raise ValueError("Use a name of up to 48 letters, digits, spaces, dots, dashes or underscores.")
    _check_password(password)
    s = _settings()
    if name in s["folders"]:
        raise ValueError(f"There is already an encrypted folder called {name}.")
    cipher = cipher_path(_share_path(share), name)
    if os.path.exists(cipher) and os.listdir(cipher):
        raise ValueError(f"{share} already has encrypted files for {name}; add it back instead.")
    os.makedirs(cipher, exist_ok=True)
    code, out = _run(["-init", cipher], password)  # not -q: it prints the master key
    if code != 0:
        raise EncryptedFolderError(f"The folder couldn't be made: {out.strip()[:200] or code}")
    key = MASTER_KEY_RE.search(re.sub(r"\s+", "", out))  # printed only on a terminal: see _master_key
    s["folders"][name] = {
        "share": share,
        "created": time.time(),
        "password": secret_box.seal(password) if unlock_at_start else "",
    }
    if owner:
        s["folders"][name]["people"] = [owner]
    atomic_write_json(ei.SETTINGS_FILE, s)
    _mount(cipher, plain_path(name), password)
    logger.info("[Encrypted folders] %s made in %s", name, share)
    recovery = key.group(1) if key else _master_key(cipher, password)
    return {"name": name, "path": plain_path(name), "recovery_key": recovery}


@json_locked(lambda *a, **k: ei.SETTINGS_FILE)
def adopt(share: str, name: str, password: str) -> dict[str, Any]:
    """Adds back an encrypted folder whose files are in a share (after a reinstall or a restore)."""
    name = clean_name(name)
    if not NAME_RE.match(name):
        raise ValueError("That isn't an encrypted folder's name.")
    s = _settings()
    if name in s["folders"]:
        raise ValueError(f"There is already an encrypted folder called {name}.")
    cipher = cipher_path(_share_path(share), name)
    if not os.path.isfile(os.path.join(cipher, "gocryptfs.conf")):
        raise ValueError(f"{share} has no encrypted folder called {name}.")
    _mount(cipher, plain_path(name), password)  # the password is checked by opening it
    s["folders"][name] = {"share": share, "created": time.time(), "password": ""}
    atomic_write_json(ei.SETTINGS_FILE, s)
    return {"name": name, "path": plain_path(name)}


# After this many wrong passwords for one folder in GUESS_WINDOW, it can't be opened for a while,
# whoever asks (NSEC-4)
GUESS_LIMIT, GUESS_WINDOW = 10, 15 * 60
_wrong: dict[str, list[float]] = {}


def _guarded(name: str) -> None:
    now = time.time()
    recent = [t for t in _wrong.get(name, []) if now - t < GUESS_WINDOW]
    _wrong[name] = recent
    if len(recent) >= GUESS_LIMIT:
        wait = int(GUESS_WINDOW - (now - recent[0])) // 60 + 1
        raise EncryptedFolderError(f"Too many wrong passwords for this folder. Try again in {wait} minutes.")


def unlock(name: str, password: str) -> dict[str, Any]:
    f = _settings()["folders"].get(name)
    if not f:
        raise KeyError(name)
    if not is_unlocked(name):
        _guarded(name)
        try:
            _mount(cipher_path(_share_path(f["share"]), name), plain_path(name), password)
        except EncryptedFolderError as e:
            if "wrong" in str(e):
                _wrong.setdefault(name, []).append(time.time())
            raise
        _wrong.pop(name, None)
    return {"name": name, "unlocked": True}


def unlock_with_key(name: str, recovery_key: str) -> dict[str, Any]:
    """Opens a folder with its recovery key, for a forgotten password. Wrong keys count toward the
    folder's guess limit, as wrong passwords do."""
    f = _settings()["folders"].get(name)
    if not f:
        raise KeyError(name)
    key = tidy_key(recovery_key)
    if not key:
        raise ValueError("A recovery key is 64 letters a-f and digits, in eight groups.")
    if not is_unlocked(name):
        _guarded(name)
        try:
            _mount_key(cipher_path(_share_path(f["share"]), name), plain_path(name), key)
        except EncryptedFolderError as e:
            if "is wrong" in str(e):
                _wrong.setdefault(name, []).append(time.time())
            raise
        _wrong.pop(name, None)
    return {"name": name, "unlocked": True}


@json_locked(lambda *a, **k: ei.SETTINGS_FILE)
def change_password(name: str, secret: str, new_password: str, with_key: bool = False) -> dict[str, Any]:
    """A new password, given the old one or (with_key) the recovery key. The old password still
    opens copies of the folder made before (snapshots and backups hold its old key file). A kept
    password for "open when Kiboto starts" becomes the new one."""
    from backend import secret_box

    s = _settings()
    f = s["folders"].get(name)
    if not f:
        raise KeyError(name)
    _check_password(new_password)
    if with_key and not tidy_key(secret):
        raise ValueError("A recovery key is 64 letters a-f and digits, in eight groups.")
    _guarded(name)
    try:
        _passwd(
            cipher_path(_share_path(f["share"]), name), tidy_key(secret) if with_key else secret, new_password, with_key
        )
    except EncryptedFolderError as e:
        if "is wrong" in str(e):
            _wrong.setdefault(name, []).append(time.time())
        raise
    _wrong.pop(name, None)
    if f.get("password"):
        f["password"] = secret_box.seal(new_password)
        atomic_write_json(ei.SETTINGS_FILE, s)
    logger.info("[Encrypted folders] %s has a new password", name)
    return {"name": name, "changed": True}


def lock(name: str) -> dict[str, Any]:
    from backend.proc import run_bounded

    if name not in _settings()["folders"]:
        raise KeyError(name)
    if is_unlocked(name) and not _unmount(plain_path(name)):
        raise EncryptedFolderError("Something still has a file open in it. Close it and lock the folder again.")
    _drop_mount_point(name)
    return {"name": name, "unlocked": False}


def _unmount(path: str) -> bool:
    """The folder at `path` closed: by the door when Kiboto is not root (it also removes the empty
    mount point, which is root's), else here."""
    if _through_door():
        from backend import door

        try:
            return bool(door.call("crypt.unmount", path=path))
        except door.DoorError as e:
            logger.info("[Encrypted folders] %s stays open: %s", path, e)
            return False
    return _unmount_here(path, fallback=False)


def _clear_dead(plain: str) -> None:
    """A mount point left by a gocryptfs that ended answers "not connected": it is let go first."""
    from backend.fsutil import open_encrypted
    from backend.proc import run_bounded

    if plain not in open_encrypted():
        return
    try:
        os.stat(plain)
    except OSError:
        run_bounded(["umount", "-l", plain], timeout=30, capture_output=True, text=True)


def unmount_in_door(path: str) -> bool:
    """The door's side (crypt.unmount): only one of Kiboto's own mount points for these folders,
    or a shared folder encrypted as a whole (encrypted_shares, which checks it by its shape)."""
    from backend.fsutil import open_encrypted
    from backend.proc import run_bounded
    from backend.services import encrypted_shares

    if encrypted_shares.is_whole_share(path):
        return encrypted_shares.unmount_in_door(path)
    if os.path.dirname(os.path.normpath(path)) != ei.ROOT or not os.path.basename(path):
        raise ValueError("only an encrypted folder's own mount point")
    if path in open_encrypted():
        if run_bounded(["umount", path], timeout=30, capture_output=True, text=True).returncode != 0:
            raise RuntimeError("Something still has a file open in it.")
    try:
        os.rmdir(path)
    except OSError:
        logger.debug("encrypted_folders: %s left", path, exc_info=True)
    return True


def _drop_mount_point(name: str) -> None:
    """No folder is left where a locked one was, so nothing can be written there (NREL-3)."""
    try:
        os.rmdir(plain_path(name))
    except OSError:
        logger.debug("encrypted_folders: %s mount point not removed", name, exc_info=True)


@json_locked(lambda *a, **k: ei.SETTINGS_FILE)
def set_unlock_at_start(name: str, password: str | None) -> dict[str, Any]:
    """With a password: keep it sealed and open the folder when Kiboto starts. None: forget it."""
    from backend import secret_box

    s = _settings()
    f = s["folders"].get(name)
    if not f:
        raise KeyError(name)
    if password is not None:
        if is_unlocked(name):
            # check it: opening the same encrypted files a second time, read-only, says yes or no
            probe = os.path.join(ei.ROOT, f".check-{name}")
            try:
                _mount(cipher_path(_share_path(f["share"]), name), probe, password, read_only=True)
            finally:
                lock_path(probe)
        else:
            unlock(name, password)
    f["password"] = secret_box.seal(password) if password is not None else ""
    atomic_write_json(ei.SETTINGS_FILE, s)
    return {"name": name, "unlock_at_start": password is not None}


@json_locked(lambda *a, **k: ei.SETTINGS_FILE)
def set_people(name: str, people: list[str] | None) -> dict[str, Any]:
    """Who may open a folder (NSEC-5): these accounts, or None for everyone who may use its share."""
    from backend.users_db import list_users

    s = _settings()
    if name not in s["folders"]:
        raise KeyError(name)
    if people is None:
        s["folders"][name].pop("people", None)
    else:
        known = {str(u.get("username") or "").lower(): str(u.get("username")) for u in list_users()}
        chosen = []
        for p in people:
            found = known.get(str(p).strip().lower())
            if not found:
                raise ValueError(f"There is no account called {p}.")
            if found not in chosen:
                chosen.append(found)
        if not chosen:
            raise ValueError("Choose at least one person, or let everyone who may use the share open it.")
        s["folders"][name]["people"] = chosen
    atomic_write_json(ei.SETTINGS_FILE, s)
    return {"name": name, "people": ei.people_of(name)}


@json_locked(lambda *a, **k: ei.SETTINGS_FILE)
def forget_person(username: str) -> list[str]:
    """A deleted account leaves every folder's list of people (NSEC-5), so a new account with the
    same name can't open them. A list it was alone on stays, empty: nobody may open that folder
    until an administrator chooses again (never "everyone who may use the share"). Returns the
    folders whose lists changed."""
    name = (username or "").strip().lower()
    s = _settings()
    changed = []
    for folder, f in s["folders"].items():
        people = f.get("people")
        if name and isinstance(people, list) and any(str(p).lower() == name for p in people):
            f["people"] = [p for p in people if str(p).lower() != name]
            changed.append(folder)
    if changed:
        atomic_write_json(ei.SETTINGS_FILE, s)
    return changed


def lock_path(path: str) -> None:
    _unmount(path)
    try:
        os.rmdir(path)
    except OSError:
        logger.debug("encrypted_folders: %s left behind", path, exc_info=True)


@json_locked(lambda *a, **k: ei.SETTINGS_FILE)
def forget(name: str) -> dict[str, Any]:
    """Takes a locked folder off Kiboto. Its encrypted files stay in the share; adding it back
    with its password opens them again."""
    s = _settings()
    if name not in s["folders"]:
        raise KeyError(name)
    if is_unlocked(name):
        raise ValueError("Lock the folder first.")
    del s["folders"][name]
    atomic_write_json(ei.SETTINGS_FILE, s)
    try:
        os.rmdir(plain_path(name))
    except OSError:
        logger.debug("encrypted_folders: empty mount point %s left", name, exc_info=True)
    return {"name": name, "forgotten": True}


def unlock_at_start() -> int:
    """At startup: opens the folders whose password is kept. Returns how many opened."""
    from backend import secret_box

    opened = 0
    for name, f in _settings()["folders"].items():
        if not is_unlocked(name):
            _drop_mount_point(name)  # an empty folder left from before a restart
        if not f.get("password") or is_unlocked(name):
            continue
        try:
            unlock(name, secret_box.unseal(f["password"]))
            opened += 1
        except (OSError, ValueError, KeyError, EncryptedFolderError) as e:
            logger.warning("[Encrypted folders] %s didn't open at start: %s", name, e)
    return opened


def reseal() -> int:
    """Seals the kept passwords again with a new data key (services/key_rotation.py)."""
    from backend import secret_box

    s = _settings()
    n = 0
    for f in s["folders"].values():
        if secret_box.is_sealed(f.get("password") or ""):
            f["password"] = secret_box.seal(secret_box.unseal(f["password"]))
            n += 1
    if n:
        atomic_write_json(ei.SETTINGS_FILE, s)
    return n
