"""Network shares that reach into people's private folders (FM-25a).

An administrator opens another person's private folder in Files only after giving their own
password again. A network share whose folder is the homes folder, holds it, or lies inside one
person's folder would go around that, above all when the file server opens every file in it as
one account (SMB "force user"/"force group", or NFS clients mapped to one user): then whoever
may use the share reads everyone's private files.

So a share or export may not newly cover the homes, nor newly force one account on a folder
that covers them. The private folders Kiboto shares itself ([homes] and each person's own
versions) are written by the file server's settings, never stored as shares, and are not
judged here. Shares made before the rule are not deleted or changed: they keep being served,
show a warning with a fix on the Shares page, and are named once in the log at start.
"""

import os
from typing import Any

from backend.errors import SaidError

SMB_COVERS = (
    "This folder holds people's private folders. Choose a folder outside the homes folder: "
    "each person reaches their own private folder already."
)
SMB_FORCES = (
    "A share that holds people's private folders can't open files as one user or group: "
    "clear force user and force group."
)
NFS_COVERS = "This folder holds people's private folders. Choose a folder outside the homes folder for an NFS share."
NFS_FORCES = (
    "An NFS share that holds people's private folders must map every client to the file "
    "server's user (all_squash, 65534 and 100)."
)


def real_path(path: str) -> str:
    return os.path.realpath(str(path or "")) if str(path or "").startswith("/") else ""


def covers(path: str) -> bool:
    """Whether a share of this folder reaches into people's private folders: it is the homes
    folder, holds it, or lies inside it (one person's folder or a folder in it)."""
    from backend import places

    real = real_path(path)
    if not real:
        return False
    for root in places.homes_roots():
        root = root.rstrip("/") or "/"
        if real == root or real.startswith(root + "/"):
            return True
        if real == "/" or root.startswith(real.rstrip("/") + "/"):
            return True
    return False


def others_private(path: str, username: str) -> bool:
    """Whether a folder is, or lies in, the private folder of someone other than `username` (the
    homes folder itself is nobody's). SFTP, WebDAV and the WebDAV page hide these from an
    administrator, who opens them only in Files, after their own password (OS10-SEC-2)."""
    from backend import places

    owner = places.home_owner(real_path(path))
    return bool(owner) and owner != str(username or "").strip().lower()


# rclone's WebDAV and SFTP servers hide the homes folder inside a pool from everyone they serve (the
# filter flags of hidden_homes), and tell their auth proxy which homes folders they hide, in this variable
# of their environment: the proxy then keeps that pool in an administrator's view (admin_upstreams).
HIDDEN_ENV = "KIBOTO_HOMES_HIDDEN"


def hidden_homes(pool_path: str) -> tuple[list[str], dict[str, str]]:
    """(rclone filter flags, environment) for a WebDAV or SFTP server whose accounts are served
    folders of `pool_path`: each homes folder that lies inside a top folder of it (on Kiboto OS
    <pool>/homes) is hidden, so an administrator can be served that pool without the private
    folders in it. A homes folder that is itself a top folder is left out of the view instead, and
    one outside `pool_path` is never served from it."""
    base = os.path.realpath(pool_path) if pool_path else ""
    flags: list[str] = []
    hidden: list[str] = []
    for root in _homes_roots() if base else []:
        rel = os.path.relpath(root, base)
        if rel.startswith("..") or os.sep not in rel or any(c in root for c in "\n\r*?[]{}\\"):
            continue
        rel = rel.replace(os.sep, "/")
        flags += ["--exclude", f"/{rel}/**", "--exclude", f"/{rel}"]
        hidden.append(root)
    return flags, ({HIDDEN_ENV: "\n".join(hidden)} if hidden else {})


def _homes_roots() -> list[str]:
    from backend import places

    return [r.rstrip("/") or "/" for r in places.homes_roots()]


def hidden_below(folder: str) -> bool:
    """Whether `folder` holds homes folders only below it and the server asking (its environment,
    HIDDEN_ENV) hides every one of them: then it may be served whole. False for a homes folder
    itself, a folder inside one, or one holding a homes folder the server does not hide (it was
    moved there after the server started)."""
    real = real_path(folder).rstrip("/")
    if not real:
        return False
    hidden = set(filter(None, os.environ.get(HIDDEN_ENV, "").split("\n")))
    held = []
    for root in _homes_roots():
        if real == root or real.startswith(root + "/"):
            return False
        if root.startswith(real + "/"):
            held.append(root)
    return bool(held) and all(root in hidden for root in held)


def left_on_system_disk(path: str, pool_path: str) -> bool:
    """Whether `path` is, or lies in, a homes folder left in the storage folder on Kiboto OS's system
    disk while people's private folders are on a pool: an earlier install's, which may still hold
    old private folders. Nothing serves it to anyone."""
    from backend.hardware.pal import system_disk

    if not pool_path or not system_disk.applies():
        return False
    old = os.path.realpath(os.path.join(pool_path, "homes"))
    real = real_path(path)
    if not (real == old or real.startswith(old + "/")) or old in _homes_roots():
        return False
    return system_disk.on_it(old)


def smb_forces(share: Any) -> bool:
    """The file server opens every file of this share as one user or group."""
    return bool(
        str(getattr(share, "force_user", "") or "").strip() or str(getattr(share, "force_group", "") or "").strip()
    )


def nfs_forces(rule: Any, file_server: tuple[int, int]) -> bool:
    """NFS clients act as someone other than the file server's own user (its uid and gid given by
    nfs_engine): their own numbers (root_squash) or one chosen user, such as a folder's owner."""
    uid, gid = file_server
    return (
        str(getattr(rule, "squash", "") or "") != "all_squash"
        or int(getattr(rule, "anonuid", uid)) != uid
        or int(getattr(rule, "anongid", gid)) != gid
    )


def _judge(new: Any, before: Any, forces: Any, covers_said: tuple[str, str], forces_said: tuple[str, str]) -> None:
    if not covers(new.path):
        return
    was_covering = before is not None and covers(before.path)
    if not was_covering:
        raise SaidError(*covers_said)
    if forces(new) and not forces(before):
        raise SaidError(*forces_said)


def refuse_smb(share: Any, before: Any = None) -> None:
    """SaidError when saving this share would newly reach into people's private folders, or
    newly open them as one account. A share that already did keeps what it had (its other
    settings can still be changed, and a moved pool still moves it) until it is fixed."""
    _judge(share, before, smb_forces, (SMB_COVERS, "share_covers_homes"), (SMB_FORCES, "share_force_on_homes"))


def refuse_nfs(rule: Any, before: Any, file_server: tuple[int, int]) -> None:
    """The same for an NFS export."""

    def forces(r: Any) -> bool:
        return nfs_forces(r, file_server)

    _judge(rule, before, forces, (NFS_COVERS, "nfs_covers_homes"), (NFS_FORCES, "nfs_force_on_homes"))


def smb_exposes(share: Any) -> bool:
    """This share opens people's private folders to whoever may use it."""
    return covers(share.path) and smb_forces(share)


def nfs_exposes(rule: Any, file_server: tuple[int, int]) -> bool:
    return covers(rule.path) and nfs_forces(rule, file_server)


def refuse_new_smb(path: str) -> None:
    """For a share about to be made (before its folder is): SaidError when it would cover homes."""
    if covers(path):
        raise SaidError(SMB_COVERS, "share_covers_homes")


def refuse_new_nfs(path: str) -> None:
    if covers(path):
        raise SaidError(NFS_COVERS, "nfs_covers_homes")
