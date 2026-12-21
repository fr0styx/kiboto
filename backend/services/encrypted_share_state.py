"""What the rest of Kiboto asks about shared folders encrypted as a whole with gocryptfs (the engine
for pools that are not ZFS: services/encrypted_shares.py), without importing that engine.

A shared folder at <parent>/<name> that is encrypted keeps, beside it:
  <parent>/.kiboto-crypt/<name>/data        its encrypted files (gocryptfs)
  <parent>/.kiboto-crypt/<name>/folder.box  its key box (folder_keyslots): password and recovery-key slots
and shows its readable files at <parent>/<name> only while it is unlocked. Locked, that path is an
empty folder nobody may write to.

The answers here come from the folder's shape on disk and from the kernel's list of mounts, so the
host door can ask them too without trusting a file the web process writes. The web process's own
record (DATA_DIR/encrypted_shares.json) only ever makes them stricter (a folder being locked).

Asked by: Samba (a locked folder is not served), NFS (never exported), snapshots (none of the empty
place), backups (the encrypted files are copied, never the readable ones) and syncs and restores
(nothing written into, or read from, a locked folder's empty place).
"""

from __future__ import annotations

import os
import re
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import ENCRYPTED_HIDDEN_NAMES, ENCRYPTED_SHARES_HIDDEN, read_json

# beside the shared folder, in its parent, never inside a share's own tree; one of fsutil's
# ENCRYPTED_HIDDEN_NAMES, so SMB, Files, rclone serves and snapshot rollbacks leave it alone
HIDDEN = ENCRYPTED_SHARES_HIDDEN
DATA = "data"
BOX = "folder.box"
CONF = "gocryptfs.conf"
FS_TYPE = "fuse.gocryptfs"
RECORD_FILE = os.path.join(DATA_DIR, "encrypted_shares.json")
MOUNTINFO = "/proc/self/mountinfo"

_OCTAL = re.compile(r"\\([0-7]{3})")


def cipher_root(path: str) -> str:
    """The hidden folder of a shared folder's encrypted files and key box."""
    path = os.path.normpath(path)
    return os.path.join(os.path.dirname(path), HIDDEN, os.path.basename(path))


def cipher_dir(path: str) -> str:
    return os.path.join(cipher_root(path), DATA)


def box_path(path: str) -> str:
    return os.path.join(cipher_root(path), BOX)


def is_cipher_root(path: str) -> bool:
    """Whether `path` has the shape of a shared folder's hidden folder of encrypted files,
    <parent>/.kiboto-crypt/<name>, and no other hidden encrypted name on the way. By its words
    only, for the host door too."""
    norm = os.path.normpath(path or "")
    parts = norm.split(os.sep)
    if not os.path.isabs(norm) or ".." in (path or "").split(os.sep) or len(parts) < 4 or parts[-2] != HIDDEN:
        return False
    return parts[-1] not in ENCRYPTED_HIDDEN_NAMES and not set(ENCRYPTED_HIDDEN_NAMES) & set(parts[:-2])


def record() -> dict[str, dict[str, Any]]:
    """{share name: {"id", "path", ...}} of the shared folders encrypted with gocryptfs."""
    data = read_json(RECORD_FILE, {})
    shares = data.get("shares") if isinstance(data, dict) else None
    return {str(k): v for k, v in shares.items() if isinstance(v, dict)} if isinstance(shares, dict) else {}


def name_at(path: str) -> str:
    """The recorded encrypted shared folder at exactly this path; "" when none."""
    norm = os.path.normpath(path or "/")
    return next((n for n, r in record().items() if os.path.normpath(str(r.get("path") or "")) == norm), "")


def holder_of(path: str) -> str:
    """The recorded encrypted shared folder at or above `path` (its path); "" when none. By the
    path's words only: it never wakes a drive."""
    norm = os.path.normpath(path or "/")
    for r in record().values():
        top = os.path.normpath(str(r.get("path") or ""))
        if top != "." and (norm == top or norm.startswith(top.rstrip("/") + "/")):
            return top
    return ""


def is_whole_share(path: str) -> bool:
    """Whether the folder at `path` is a shared folder encrypted as a whole: its encrypted files
    are beside it. By the shape on disk, for the host door too."""
    if not path or not os.path.isabs(path):
        return False
    conf = os.path.join(cipher_dir(path), CONF)
    return os.path.isfile(conf) and not os.path.islink(conf)


def _unescape(field: str) -> str:
    return _OCTAL.sub(lambda m: chr(int(m.group(1), 8)), field)


def mount_type(path: str) -> str:
    """The type of what is mounted at exactly `path` now (the last mount there), "" for nothing."""
    norm = os.path.normpath(path)
    found = ""
    try:
        with open(MOUNTINFO, encoding="utf-8", errors="replace") as f:
            for line in f:
                left, _, right = line.partition(" - ")
                fields, kind = left.split(), right.split()
                if len(fields) >= 5 and kind and _unescape(fields[4]) == norm:
                    found = kind[0]
    except OSError:
        logger.debug("[Encrypted shares] the mounts could not be read", exc_info=True)
    return found


def mounted_at_or_below(path: str) -> bool:
    """Anything mounted at `path` or below it now. A mount table that cannot be read counts as
    mounted: whoever asks is about to remove something."""
    top = os.path.normpath(path)
    try:
        with open(MOUNTINFO, encoding="utf-8", errors="replace") as f:
            for line in f:
                fields = line.partition(" - ")[0].split()
                if len(fields) >= 5:
                    point = _unescape(fields[4])
                    if point == top or point.startswith(top.rstrip("/") + "/"):
                        return True
    except OSError:
        logger.debug("[Encrypted shares] the mounts could not be read", exc_info=True)
        return True
    return False


def is_open(path: str) -> bool:
    """The folder's readable files are mounted at its path and answer. A gocryptfs that ended (a
    restart of the host door) leaves its mount listed, and every look at it fails: not open."""
    if mount_type(path) != FS_TYPE:
        return False
    try:
        os.stat(path)
    except OSError:
        return False
    return True


def is_dead(path: str) -> bool:
    """A gocryptfs mount is listed at `path` and does not answer."""
    if mount_type(path) != FS_TYPE:
        return False
    try:
        os.stat(path)
    except OSError:
        return True
    return False


def _locking(path: str) -> bool:
    name = name_at(path)
    return bool(name and record()[name].get("locking"))


def samba_hold(path: str) -> bool:
    """Samba must not serve this folder: it is encrypted and not open, or being locked."""
    return is_whole_share(path) and (not is_open(path) or _locking(path))


def locked_place(path: str) -> str:
    """The encrypted shared folder holding `path` when it is not open now ("" otherwise): nothing may
    be written into its empty place, nor read from it as if it held the files."""
    top = holder_of(path)
    if top and not is_open(top):
        return top
    return ""


LOCKED = "{folder} is an encrypted folder and is locked now. Unlock it first."


def refuse_locked(path: str) -> None:
    """ValueError when `path` is inside a locked encrypted shared folder."""
    top = locked_place(path)
    if top:
        raise ValueError(LOCKED.format(folder=os.path.basename(top)))


def backup_source(path: str) -> str:
    """What a backup of `path` copies when it is inside an encrypted shared folder: its encrypted
    files and key box, open or locked, never the readable files; "" for any other folder."""
    top = holder_of(path)
    return cipher_root(top) if top else ""


def backup_paths(paths: list[str]) -> list[str]:
    """Backup sources with each encrypted shared folder (or a folder inside one) as its encrypted
    files, once."""
    out: list[str] = []
    for p in paths:
        q = backup_source(p) or p
        if q not in out:
            out.append(q)
    return out


def inside_paths(paths: list[str]) -> list[str]:
    """The encrypted shared folders inside these backup sources: left out of the copy, since their
    encrypted files beside them are copied instead."""
    out: list[str] = []
    for r in record().values():
        top = os.path.normpath(str(r.get("path") or ""))
        if top != "." and any(top.startswith(os.path.normpath(p).rstrip("/") + "/") for p in paths):
            out.append(top)
    return sorted(set(out))


NO_SNAPSHOTS = (
    "{folder} is encrypted on a pool that is not ZFS: snapshots of it would hold only its empty, "
    "locked place, so it has none, and no Previous Versions."
)
NO_NFS = "{folder} is encrypted on a pool that is not ZFS: it is shared over SMB only, never over NFS."


def refuse_snapshots(share: str) -> None:
    """ValueError for a snapshot schedule of an encrypted shared folder of this engine."""
    if share in record():
        raise ValueError(NO_SNAPSHOTS.format(folder=share))


def refuse_nfs(path: str) -> None:
    """ValueError for an NFS export of, or inside, an encrypted shared folder of this engine."""
    if is_whole_share(path) or holder_of(path):
        raise ValueError(NO_NFS.format(folder=os.path.basename(os.path.normpath(path))))
