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
import errno
import os
import pwd
import secrets
import shutil
import stat
import tarfile
import threading
import time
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
    # walked from the base folder with no link followed, and the folder kept open: the path given
    # back reaches that very folder (/proc/self/fd) even if a part of it is swapped for a link
    # after this check, which would otherwise send root's read or write somewhere else
    try:
        fd = _open_dir_nofollow(base, os.path.relpath(folder, base))
    except OSError as exc:
        raise PermissionError("A part is kept only in the app backups' folder.") from exc
    _pinned.folder = _Pinned(fd)  # closed with the thread, or at this thread's next part
    return os.path.join(_fd_path(fd, folder), name)


class _Pinned:
    """An open folder that is closed when nothing holds it any more."""

    def __init__(self, fd: int) -> None:
        self.fd = fd

    def __del__(self) -> None:
        with contextlib.suppress(OSError):
            os.close(self.fd)


_pinned = threading.local()


def _owner_of(path: str) -> tuple[int, int]:
    st = os.stat(path)
    return st.st_uid, st.st_gid


def _matching_root(real: str, roots: list[str]) -> tuple[str, str]:
    """Returns (root, relative_subpath) for the longest matching apps root."""
    for root in sorted(roots, key=len, reverse=True):
        if real.startswith(root + os.sep):
            return root, os.path.relpath(real, root)
    raise PermissionError("That is not a folder of an app.")


def _open_dir_nofollow(root: str, rel: str, *, create: bool = False) -> int:
    """Opens `root/rel` component-by-component using O_DIRECTORY | O_NOFOLLOW on every segment."""
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    cur = os.open(root, flags)
    try:
        for seg in rel.split(os.sep):
            if not seg or seg == ".":
                continue
            if seg == "..":
                raise PermissionError("Parent traversal is not allowed.")
            try:
                nxt = os.open(seg, flags, dir_fd=cur)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(seg, mode=0o755, dir_fd=cur)
                nxt = os.open(seg, flags, dir_fd=cur)
            os.close(cur)
            cur = nxt
        return cur
    except (OSError, PermissionError):
        os.close(cur)
        raise


def _fallback_nonroot_ids() -> tuple[int, int]:
    """Non-root owner used whenever an archive carries uid=0 or gid=0."""
    try:
        pw = pwd.getpwnam("kiboto")
        if pw.pw_uid > 0 and pw.pw_gid > 0:
            return pw.pw_uid, pw.pw_gid
    except KeyError:
        return (65534, 65534)
    return 65534, 65534


def _safe_nonroot_ids(uid: int, gid: int) -> tuple[int, int]:
    fb_uid, fb_gid = _fallback_nonroot_ids()
    safe_uid = uid if 0 < uid <= 65534 else fb_uid
    safe_gid = gid if 0 < gid <= 65534 else fb_gid
    return safe_uid, safe_gid


def _unlink_in_dirfd(dir_fd: int, name: str) -> None:
    """Removes an existing entry inside `dir_fd` without following symlinks."""
    try:
        st = os.lstat(name, dir_fd=dir_fd)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode):
        child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
        try:
            for sub in os.listdir(child_fd):
                _unlink_in_dirfd(child_fd, sub)
        finally:
            os.close(child_fd)
        os.rmdir(name, dir_fd=dir_fd)
    else:
        os.unlink(name, dir_fd=dir_fd)


def _copy_into_dirfd(src_path: str, dir_fd: int, name: str) -> None:
    """Cross-filesystem fallback that writes `src_path` into `dir_fd/name` using O_NOFOLLOW + fchown."""
    st = os.lstat(src_path)
    uid, gid = _safe_nonroot_ids(st.st_uid, st.st_gid)
    mode = st.st_mode & 0o777
    if stat.S_ISLNK(st.st_mode):
        os.symlink(os.readlink(src_path), name, dir_fd=dir_fd)
        with contextlib.suppress(OSError):
            os.chown(name, uid, gid, dir_fd=dir_fd, follow_symlinks=False)
        return
    if stat.S_ISDIR(st.st_mode):
        os.mkdir(name, mode=0o700, dir_fd=dir_fd)
        child_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
        try:
            for sub in os.listdir(src_path):
                _copy_into_dirfd(os.path.join(src_path, sub), child_fd, sub)
            os.fchmod(child_fd, mode)
            with contextlib.suppress(PermissionError):
                os.fchown(child_fd, uid, gid)
        finally:
            os.close(child_fd)
        return
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    dst_fd = os.open(name, flags, mode, dir_fd=dir_fd)
    try:
        with open(src_path, "rb") as src_f, os.fdopen(dst_fd, "wb") as dst_f:
            dst_fd = -1
            shutil.copyfileobj(src_f, dst_f)
            dst_f.flush()
            os.fchmod(dst_f.fileno(), mode)
            with contextlib.suppress(PermissionError):
                os.fchown(dst_f.fileno(), uid, gid)
    finally:
        if dst_fd >= 0:
            os.close(dst_fd)


STAGE_PREFIX = ".kiboto-restore-"
ASIDE_PREFIX = ".kiboto-replaced-"


def _place_into_dirfd(src_path: str, dir_fd: int, name: str) -> None:
    """Moves `src_path` into `dir_fd/name`. An entry already there is first renamed aside and only
    removed once the new one is in place; if the move fails it is put back. Across filesystems the
    new entry is copied under a temporary name first, so a failed copy never costs the old one."""
    aside = ""
    try:
        os.lstat(name, dir_fd=dir_fd)
        aside = ASIDE_PREFIX + secrets.token_hex(8)
        os.rename(name, aside, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except FileNotFoundError:
        aside = ""
    placed = False
    try:
        try:
            os.rename(src_path, name, dst_dir_fd=dir_fd)
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            tmp = STAGE_PREFIX + "copy-" + secrets.token_hex(8)
            copied = False
            try:
                _copy_into_dirfd(src_path, dir_fd, tmp)
                copied = True
            finally:
                if not copied:
                    with contextlib.suppress(OSError):
                        _unlink_in_dirfd(dir_fd, tmp)
            os.rename(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        placed = True
    finally:
        if aside and not placed:
            with contextlib.suppress(OSError):
                os.rename(aside, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    if aside:
        _unlink_in_dirfd(dir_fd, aside)


KEPT_INFIX = ".before-restore-"


def _undo_dir(dir_fd: int, real: str, root: str, rel: str) -> tuple[int, int, str, str]:
    """The folder that keeps what the app's folder held before a restore: beside it when that is
    the same filesystem (the app never sees it), else inside it, hidden. Returns (the parent's fd or
    -1, its fd, its name, its path)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    parent_fd = _open_dir_nofollow(root, os.path.dirname(rel))
    if os.fstat(parent_fd).st_dev == os.fstat(dir_fd).st_dev:
        holder, name, where = parent_fd, f"{os.path.basename(real)}{KEPT_INFIX}{stamp}", os.path.dirname(real)
    else:
        os.close(parent_fd)
        parent_fd = -1
        holder, name, where = dir_fd, f".kiboto{KEPT_INFIX}{stamp}", real
    for n in range(100):
        cand = name if not n else f"{name}-{n}"
        try:
            os.mkdir(cand, mode=0o700, dir_fd=holder)
        except FileExistsError:
            continue
        fd = os.open(cand, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=holder)
        st = os.fstat(dir_fd)
        with contextlib.suppress(PermissionError):
            os.fchown(fd, *_safe_nonroot_ids(st.st_uid, st.st_gid))  # Kiboto can remove it later
        return parent_fd, fd, cand, os.path.join(where, cand)
    if parent_fd >= 0:
        os.close(parent_fd)
    raise FileExistsError("No free name for the copy of the app's folder before the restore.")


def _swap_entries(dir_fd: int, stage_fd: int, stage_name: str, real: str, root: str, rel: str) -> str:
    """What the folder holds goes into a kept folder, then what was unpacked takes its place: the
    folder itself stays (a container's bind keeps pointing at it), its contents are the backup's,
    and nothing that was there is deleted. On a failure everything goes back. Returns the kept
    folder's path ("" when the folder was empty)."""
    live = [e for e in os.listdir(dir_fd) if e != stage_name]
    parent_fd = undo_fd = -1
    kept, moved, placed = "", [], []
    try:
        if live:
            parent_fd, undo_fd, undo_name, kept = _undo_dir(dir_fd, real, root, rel)
            live = [e for e in live if e != undo_name]
        try:
            for e in live:
                os.rename(e, e, src_dir_fd=dir_fd, dst_dir_fd=undo_fd)
                moved.append(e)
            for e in os.listdir(stage_fd):
                os.rename(e, e, src_dir_fd=stage_fd, dst_dir_fd=dir_fd)
                placed.append(e)
        except OSError:
            for e in placed:
                with contextlib.suppress(OSError):
                    os.rename(e, e, src_dir_fd=dir_fd, dst_dir_fd=stage_fd)
            for e in moved:
                with contextlib.suppress(OSError):
                    os.rename(e, e, src_dir_fd=undo_fd, dst_dir_fd=dir_fd)
            raise
    finally:
        for fd in (undo_fd, parent_fd):
            if fd >= 0:
                os.close(fd)
    return kept


def _stage_in(dir_fd: int) -> tuple[str, int]:
    """A root-only 0700 folder inside the target folder itself (the same filesystem, so entries
    are renamed into place, never copied through RAM or /run), pinned by its fd."""
    name = STAGE_PREFIX + secrets.token_hex(8)
    os.mkdir(name, mode=0o700, dir_fd=dir_fd)
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
    os.fchmod(fd, 0o700)
    return name, fd


def _fd_path(fd: int, fallback: str) -> str:
    """A path that reaches the folder pinned by `fd` whatever is renamed meanwhile (Linux's
    /proc/self/fd); `fallback` where there is no /proc (tests on other systems)."""
    proc = f"/proc/self/fd/{fd}"
    return proc if os.path.isdir(proc) else fallback


def _drop_stage(dir_fd: int, name: str, fd: int) -> None:
    """Empties the staging folder through its fd and removes it, if the name is still that folder."""
    with contextlib.suppress(OSError):
        for sub in os.listdir(fd):
            _unlink_in_dirfd(fd, sub)
    try:
        same = os.lstat(name, dir_fd=dir_fd).st_ino == os.fstat(fd).st_ino
    except OSError:
        same = False
    os.close(fd)
    if same:
        with contextlib.suppress(OSError):
            os.rmdir(name, dir_fd=dir_fd)


def _add_dirfd_to_tar(tar: tarfile.TarFile, dir_fd: int, arcname: str) -> None:
    """Adds a directory pinned by dir_fd to tar without following symlinks."""
    st = os.fstat(dir_fd)
    dti = tarfile.TarInfo(arcname)
    dti.type = tarfile.DIRTYPE
    dti.mode = st.st_mode & 0o7777
    dti.uid = st.st_uid
    dti.gid = st.st_gid
    dti.mtime = int(st.st_mtime)
    tar.addfile(dti)
    for name in sorted(os.listdir(dir_fd)):
        child_arc = f"{arcname}/{name}"
        cst = os.lstat(name, dir_fd=dir_fd)
        if stat.S_ISLNK(cst.st_mode):
            ti = tarfile.TarInfo(child_arc)
            ti.type = tarfile.SYMTYPE
            ti.linkname = os.readlink(name, dir_fd=dir_fd)
            ti.mode = cst.st_mode & 0o7777
            ti.uid = cst.st_uid
            ti.gid = cst.st_gid
            ti.mtime = int(cst.st_mtime)
            tar.addfile(ti)
        elif stat.S_ISDIR(cst.st_mode):
            sub_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
            try:
                _add_dirfd_to_tar(tar, sub_fd, child_arc)
            finally:
                os.close(sub_fd)
        elif stat.S_ISREG(cst.st_mode):
            file_fd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dir_fd)
            with os.fdopen(file_fd, "rb") as fp:
                fst = os.fstat(fp.fileno())
                ti = tarfile.TarInfo(child_arc)
                ti.type = tarfile.REGTYPE
                ti.size = fst.st_size
                ti.mode = fst.st_mode & 0o7777
                ti.uid = fst.st_uid
                ti.gid = fst.st_gid
                ti.mtime = int(fst.st_mtime)
                tar.addfile(ti, fp)


def archive_here(folder: str, part: str) -> dict[str, Any]:
    """Root: the app's folder as a tar part (owners, modes and links kept), owned by whoever owns
    the backups' folder so the web process can put it in the backup."""
    real = app_folder(folder)
    try:
        root, rel = _matching_root(real, _apps_roots())
    except PermissionError:
        root, rel = os.path.dirname(real), os.path.basename(real)
    try:
        src_fd = _open_dir_nofollow(root, rel, create=False)
    except NotADirectoryError as exc:
        raise ValueError("That app folder is not a folder.") from exc
    except FileNotFoundError as exc:
        raise ValueError("That app folder is not a folder.") from exc
    try:
        path = _part_path(part)
        uid, gid = _owner_of(os.path.dirname(path))
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                with tarfile.open(fileobj=f, mode="w", format=tarfile.PAX_FORMAT) as tar:
                    _add_dirfd_to_tar(tar, src_fd, ".")
                f.flush()
                os.fchown(f.fileno(), uid, gid)
        except (OSError, tarfile.TarError):
            with contextlib.suppress(OSError):
                os.remove(path)
            raise
    finally:
        os.close(src_fd)
    size = os.path.getsize(path)
    logger.info("[App Backup] %s archived by the root service (%d bytes)", real, size)
    return {"bytes": size}


def _keep_owner(member: tarfile.TarInfo, dest: str) -> tarfile.TarInfo:
    """The 'data' filter (no devices, nothing outside the folder, no links out of it; it raises
    for those), with non-root owner and mode kept: database files keep their non-root UID/GID
    and 0700 mode, while uid=0/gid=0 and setuid/setgid/sticky bits are never restored."""
    safe = tarfile.data_filter(member, dest)
    mode = member.mode & 0o777 if (member.isdir() or member.isreg()) else safe.mode
    uid, gid = _safe_nonroot_ids(int(member.uid), int(member.gid))
    return safe.replace(uid=uid, gid=gid, uname="", gname="", mode=mode, deep=False)


def restore_here(part: str, target: str) -> dict[str, Any]:
    """Root: a part unpacked into the app's folder with non-root owners kept. It is extracted into
    a root-only 0700 folder inside the target (same filesystem, pinned by its fd); only once all of
    it is out, what the folder held moves into a kept folder beside it and the unpacked entries are
    renamed into place through the target's fd (_swap_entries). The archive's own top folder gives
    the target its mode and (non-root) owner. Returns the kept folder as "kept"."""
    path = _part_path(part)
    real = app_folder(target, mounted=False)
    root, rel = _matching_root(real, _apps_roots())
    # Open the tar archive without following symlinks and require a regular file.
    part_fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        st_part = os.fstat(part_fd)
        if not stat.S_ISREG(st_part.st_mode):
            raise PermissionError("Archive part must be a regular file.")
        # Walk every component under apps_root with O_DIRECTORY | O_NOFOLLOW.
        dir_fd = _open_dir_nofollow(root, rel, create=True)
        stage_name, stage_fd = "", -1
        count, kept = 0, ""
        try:
            stage_name, stage_fd = _stage_in(dir_fd)
            staging = _fd_path(stage_fd, os.path.join(real, stage_name))
            top: tarfile.TarInfo | None = None
            with os.fdopen(part_fd, "rb") as pf:
                part_fd = -1
                with tarfile.open(fileobj=pf, mode="r:") as tar:
                    members = tar.getmembers()
                    count = len(members)
                    inner = []
                    for m in members:
                        if m.name.strip("./") or m.name.startswith(".."):
                            inner.append(m)
                        elif m.isdir():
                            top = m  # the staging folder stays root's; its attributes go to the target
                    tar.extraction_filter = _keep_owner
                    tar.extractall(staging, members=inner, numeric_owner=True)
            # unpacked whole first: a damaged archive stops above with the folder untouched
            kept = _swap_entries(dir_fd, stage_fd, stage_name, real, root, rel)
            if top is not None:
                os.fchmod(dir_fd, top.mode & 0o777)
                safe_uid, safe_gid = _safe_nonroot_ids(int(top.uid), int(top.gid))
                with contextlib.suppress(PermissionError):
                    os.fchown(dir_fd, safe_uid, safe_gid)
        finally:
            if stage_fd >= 0:
                _drop_stage(dir_fd, stage_name, stage_fd)
            os.close(dir_fd)
    finally:
        if part_fd >= 0:
            os.close(part_fd)
    logger.info("[App Backup] %s restored by the root service (%d entries); before: %s", real, count, kept or "-")
    return {"entries": count, "kept": kept}


def _web_ids() -> set[int]:
    """The web process's own user and group: never handed a folder by root."""
    from backend.services import web_user

    try:
        pw = pwd.getpwnam(web_user.USER)
    except KeyError:
        return set()
    return {pw.pw_uid, pw.pw_gid}


def chown_app_dir_here(target: str, uid: int, gid: int) -> dict[str, Any]:
    """Root: hands an app's own folder to the user its container runs as, component by component
    (O_DIRECTORY | O_NOFOLLOW) and with fchown, only the folder itself, never what is inside.

    Only these folders: Pocket ID's (DATA_DIR/pocket-id, to the user Pocket ID runs as), or a
    volume folder of an app, exactly <apps folder>/<app>/<volume>. Never to root (uid 0) or the web
    process's user, and only a folder that is still root's or the web process's (one an install has
    just made): a folder already another user's (a database's) is not taken from it."""
    from backend.config import DATA_DIR
    from backend.services import family_signin

    uid_i, gid_i = int(uid), int(gid)
    if not 0 < uid_i <= 65534 or not 0 <= gid_i <= 65534:
        raise ValueError("Only non-root container UIDs are allowed.")
    web = _web_ids()
    if uid_i in web or (gid_i and gid_i in web):
        raise PermissionError("A folder is never handed to Kiboto's own user.")
    data_root = os.path.realpath(DATA_DIR)
    pocket_dir = os.path.realpath(os.path.join(data_root, "pocket-id"))
    cand = os.path.realpath(str(target or ""))
    if cand == pocket_dir:
        if (uid_i, gid_i) != (family_signin.RUNS_AS, family_signin.RUNS_AS):
            raise PermissionError("Pocket ID's folder goes only to the user Pocket ID runs as.")
        real, root, rel = cand, data_root, "pocket-id"
    else:
        real = app_folder(target, mounted=False)
        root, rel = _matching_root(real, _apps_roots())
        if len([p for p in rel.split(os.sep) if p]) != 2:
            raise PermissionError("Only an app's own volume folder (<app>/<folder>) is handed to it.")
    fd = _open_dir_nofollow(root, rel, create=False)
    try:
        st = os.fstat(fd)
        if (st.st_uid, st.st_gid) == (uid_i, gid_i):
            return {"path": real, "uid": uid_i, "gid": gid_i}  # already the app's
        if st.st_uid != 0 and st.st_uid not in web:
            raise PermissionError("That folder already belongs to another user; it is left as it is.")
        os.fchown(fd, uid_i, gid_i)
    finally:
        os.close(fd)
    return {"path": real, "uid": uid_i, "gid": gid_i}
