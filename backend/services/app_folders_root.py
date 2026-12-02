"""An app's folder the web process can't read, archived and restored by the root service (B3-8).

On Kiboto OS the web page runs as its own user. A database app's folder (owned by the database's
user, mode 0700) is not that user's to read, so app backups left it out: an update or "keep a
copy" then kept no copy of the app's data. The host door archives such a folder into a tar part,
owners and modes kept, which the backup carries inside it; a restore hands the part back to the
door, which unpacks it with the owners it had, so the database can write its files again.

Root reads files here that the web process can't, so the door only does it for an app's own folder:
inside the apps' folder (apps_place), and mounted by a container Docker knows today. The part is
written and read only in the app backups' folder."""

from __future__ import annotations

import contextlib
import os
import tarfile
from typing import Any

from backend.config import logger

PART_SUFFIX = ".root.tar"


def _apps_roots() -> list[str]:
    from backend.config import POOL_PATH
    from backend.services import apps_place

    roots = {apps_place.recorded(), apps_place.root()[0], os.path.join(POOL_PATH, "appdata")}
    return sorted({os.path.realpath(r) for r in roots if r})


def _inside(path: str, roots: list[str]) -> bool:
    return any(path.startswith(r + os.sep) for r in roots)


def _mounted_folders() -> set[str]:
    """Every folder a container Docker knows mounts: a bind's source, or a volume bound to a folder."""
    from backend.docker_client import docker_request

    st, listed = docker_request("GET", "/containers/json?all=1")
    if st != 200 or not isinstance(listed, list):
        raise RuntimeError("Docker did not list its containers.")
    out: set[str] = set()
    for c in listed:
        st, info = docker_request("GET", f"/containers/{c.get('Id')}/json")
        if st != 200 or not isinstance(info, dict):
            continue
        for m in info.get("Mounts") or []:
            src = str(m.get("Source") or "")
            if m.get("Type") == "volume" and m.get("Name"):
                vst, vol = docker_request("GET", f"/volumes/{m['Name']}")
                opts = (vol or {}).get("Options") or {} if vst == 200 and isinstance(vol, dict) else {}
                src = str(opts.get("device") or "") if "bind" in str(opts.get("o") or "") else ""
            if src:
                out.add(os.path.realpath(src))
    return out


def app_folder(folder: str, mounted: bool = True) -> str:
    """The folder, resolved, when it is an app's own: inside the apps' folder and (with `mounted`)
    mounted by a container. PermissionError otherwise."""
    real = os.path.realpath(str(folder or ""))
    if not folder or not os.path.isabs(folder) or not _inside(real, _apps_roots()):
        raise PermissionError("That is not a folder of an app.")
    if mounted and real not in _mounted_folders():
        raise PermissionError("No app keeps its data in that folder.")
    return real


def _part_path(part: str) -> str:
    """A part's path in the app backups' folder; PermissionError for anywhere else."""
    from backend.services.app_backup import get_app_backup_base_dir

    base = os.path.realpath(get_app_backup_base_dir())
    folder = os.path.realpath(os.path.dirname(str(part or "")))
    name = os.path.basename(str(part or ""))
    if not part or not name.endswith(PART_SUFFIX) or not (folder == base or folder.startswith(base + os.sep)):
        raise PermissionError("A part is kept only in the app backups' folder.")
    return os.path.join(folder, name)


def _owner_of(path: str) -> tuple[int, int]:
    st = os.stat(path)
    return st.st_uid, st.st_gid


def archive_here(folder: str, part: str) -> dict[str, Any]:
    """Root: the app's folder as a tar part (owners, modes and links kept), owned by whoever owns
    the backups' folder so the web process can put it in the backup."""
    real = app_folder(folder)
    if not os.path.isdir(real):
        raise ValueError("That app folder is not a folder.")
    path = _part_path(part)
    uid, gid = _owner_of(os.path.dirname(path))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            with tarfile.open(fileobj=f, mode="w", format=tarfile.PAX_FORMAT) as tar:
                tar.add(real, arcname=".", recursive=True)  # links stay links, never followed
            f.flush()
            os.fchown(f.fileno(), uid, gid)
    except (OSError, tarfile.TarError):
        with contextlib.suppress(OSError):
            os.remove(path)
        raise
    size = os.path.getsize(path)
    logger.info("[App Backup] %s archived by the root service (%d bytes)", real, size)
    return {"bytes": size}


def _keep_owner(member: tarfile.TarInfo, dest: str) -> tarfile.TarInfo:
    """The 'data' filter (no devices, nothing outside the folder, no links out of it; it raises
    for those), with the member's owner and mode kept: the database's files are its own again,
    and its folder stays 0700 (the filter gives folders the default mode, 0755, and PostgreSQL
    refuses a data folder others can read). setuid, setgid and sticky bits are never put back."""
    safe = tarfile.data_filter(member, dest)
    mode = member.mode & 0o777 if (member.isdir() or member.isreg()) else safe.mode
    return safe.replace(uid=member.uid, gid=member.gid, uname="", gname="", mode=mode, deep=False)


def restore_here(part: str, target: str) -> dict[str, Any]:
    """Root: a part unpacked into the app's folder with the owners it had. Extracts into a
    root-owned 0700 staging sibling before moving into the O_NOFOLLOW-verified target folder."""
    import secrets
    import shutil

    path = _part_path(part)
    real = app_folder(target, mounted=False)
    os.makedirs(real, exist_ok=True)
    # Pin destination directory with O_DIRECTORY | O_NOFOLLOW to prevent symlink swaps.
    dir_fd = os.open(real, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
    staging = os.path.join(os.path.dirname(real), f".kiboto-restore-{secrets.token_hex(6)}")
    os.makedirs(staging, mode=0o700, exist_ok=False)
    count = 0
    try:
        with tarfile.open(path, mode="r:") as tar:
            members = tar.getmembers()
            tar.extraction_filter = _keep_owner
            tar.extractall(staging, members=members, numeric_owner=True)
            count = len(members)
        st_stage = os.stat(staging)
        for entry in os.listdir(staging):
            src_item = os.path.join(staging, entry)
            dst_item = os.path.join(real, entry)
            if os.path.lexists(dst_item):
                if os.path.isdir(dst_item) and not os.path.islink(dst_item):
                    shutil.rmtree(dst_item)
                else:
                    os.unlink(dst_item)
            shutil.move(src_item, dst_item)
        os.fchmod(dir_fd, st_stage.st_mode & 0o777)
        os.fchown(dir_fd, st_stage.st_uid, st_stage.st_gid)
    finally:
        os.close(dir_fd)
        shutil.rmtree(staging, ignore_errors=True)
    logger.info("[App Backup] %s restored by the root service (%d entries)", real, count)
    return {"entries": count}


def chown_app_dir_here(target: str, uid: int, gid: int) -> dict[str, Any]:
    """Root: safely changes ownership of an app data folder (inside apps_place or DATA_DIR/pocket-id)
    using O_DIRECTORY | O_NOFOLLOW + fchown. Rejects root UID/GID (<= 0)."""
    from backend.config import DATA_DIR

    uid_i, gid_i = int(uid), int(gid)
    if uid_i <= 0 or gid_i <= 0 or uid_i > 65534 or gid_i > 65534:
        raise ValueError("Only non-root container UIDs and GIDs are allowed.")
    pocket_dir = os.path.realpath(os.path.join(DATA_DIR, "pocket-id"))
    cand = os.path.realpath(str(target or ""))
    if cand == pocket_dir:
        real = cand
    else:
        real = app_folder(target, mounted=False)
    os.makedirs(real, exist_ok=True)
    fd = os.open(real, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0))
    try:
        os.fchown(fd, uid_i, gid_i)
    finally:
        os.close(fd)
    return {"path": real, "uid": uid_i, "gid": gid_i}
