"""
Kiboto - Resilient Filesystem Transfer & Directory Merge Engine
Handles recursive directory merging, unified collision resolution (Merge, Overwrite, Skip, Keep Both),
and cross-filesystem EXDEV (Invalid cross-device link) boundary fallbacks.
"""

import asyncio
import collections
import contextlib
import errno
import os
import re
import shutil
import stat
import tarfile
import threading
import time
import uuid
import zipfile
from collections.abc import Callable
from enum import Enum, StrEnum
from typing import Any, Optional

from backend import legacy_names, owned
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, is_protected, prune_download, prune_protected, read_json
from backend.ignored_errors import ignored
from backend.services import listing_cache, photo_sidecars, recycle_bin

TRANSFERS_FILE = os.path.join(DATA_DIR, "transfers.json")  # copies and moves, kept across restarts (REL-25)


_ZIP_DIR_MODE = 0o755
_ZIP_CHUNK = 1 << 20


def _zip_parts(name: str) -> list[str]:
    """A zip entry's path as folder names, refused when it leaves the destination."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or name.startswith("/"):
        raise ValueError(f"Zip-Slip path traversal attempt detected in: {name}")
    return parts


def extract_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, dest_dir: str) -> str:
    """Writes one zip entry under dest_dir, walking its folders one at a time without following a
    link (O_NOFOLLOW from the destination's own handle): a link made in the destination after the
    check (over the network share) cannot carry the write outside it, as zf.extract could."""
    parts = _zip_parts(info.filename)
    is_dir = info.filename.endswith("/")
    folders, leaf = (parts, None) if is_dir else (parts[:-1], parts[-1])
    flags_dir = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(dest_dir, flags_dir)
    try:
        for name in folders:
            with contextlib.suppress(FileExistsError):  # a folder already there is used as it is
                os.mkdir(name, _ZIP_DIR_MODE, dir_fd=fd)
            nxt = os.open(name, flags_dir, dir_fd=fd)  # a link here raises instead of being followed
            os.close(fd)
            fd = nxt
        if leaf is None:
            return os.path.join(dest_dir, *parts)
        out = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644, dir_fd=fd)
        with os.fdopen(out, "wb") as dst, zf.open(info) as src:
            while chunk := src.read(_ZIP_CHUNK):
                dst.write(chunk)
        return os.path.join(dest_dir, *parts)
    finally:
        os.close(fd)


def _plain_size(path: str) -> int:
    """A plain file's size without following a link; 0 for a link or anything gone."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    return st.st_size if stat.S_ISREG(st.st_mode) else 0


def archive_items(sources: list[str]) -> list[tuple[str, str, int]]:
    """(path, name in the archive, size) for every file and link under the chosen items. A link is
    listed to be stored as a link: the walk never enters a linked folder, and nothing is read through
    a link (OS9-FILESMEDIA-1). Recycle Bins, app folders and unfinished uploads are left out, as in
    a download."""
    items: list[tuple[str, str, int]] = []
    for src in sources:
        if not os.path.lexists(src):
            continue
        base = os.path.basename(src.rstrip("/\\"))
        if not os.path.isdir(src) or os.path.islink(src):
            items.append((src, base, _plain_size(src)))
            continue
        for root, sub_dirs, files in os.walk(src):
            prune_download(root, sub_dirs, files)
            rel = os.path.relpath(root, src)
            prefix = base if rel == "." else os.path.join(base, rel)
            linked = [d for d in sub_dirs if os.path.islink(os.path.join(root, d))]
            for f in (*files, *linked):
                full = os.path.join(root, f)
                items.append((full, os.path.join(prefix, f), _plain_size(full)))
    return items


def _open_archive_item(path: str) -> tuple[str, Any, os.stat_result] | None:
    """("file", fd, stat) for a plain file, ("link", its target, stat) for a link, None for anything
    else (a fifo, a device, a file gone since the walk). The file is opened with O_NOFOLLOW, so a link
    swapped in after the walk is stored as a link and never read through."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        if e.errno != errno.ELOOP and not os.path.islink(path):
            raise
        try:
            return "link", os.readlink(path), os.lstat(path)
        except OSError:
            return None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        return None
    return "file", fd, st


def archive_add(archive: zipfile.ZipFile | tarfile.TarFile, path: str, arc_name: str) -> None:
    """Adds one walked item to a zip or tar being made: a file's bytes, a link as a link."""
    item = _open_archive_item(path)
    if item is None:
        return
    kind, handle, st = item
    if isinstance(archive, tarfile.TarFile):
        if kind == "link":
            ti = tarfile.TarInfo(arc_name)
            ti.type, ti.linkname, ti.mode, ti.mtime = tarfile.SYMTYPE, handle, 0o777, int(st.st_mtime)
            archive.addfile(ti)
            return
        with os.fdopen(handle, "rb") as src:
            archive.addfile(archive.gettarinfo(arcname=arc_name, fileobj=src), src)
        return
    info = zipfile.ZipInfo(arc_name, date_time=max(time.localtime(st.st_mtime)[:6], (1980, 1, 1, 0, 0, 0)))
    info.create_system = 3  # unix: the mode bits below mean what they say
    info.compress_type = zipfile.ZIP_DEFLATED
    if kind == "link":
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, handle)  # the link's own target, as unzip and tar keep links
        return
    info.external_attr = (st.st_mode & 0xFFFF) << 16
    info.file_size = st.st_size  # as ZipFile.write: zip64 only when the file needs it
    with os.fdopen(handle, "rb") as src, archive.open(info, "w") as dst:
        shutil.copyfileobj(src, dst, _ZIP_CHUNK)


class CollisionPolicy(StrEnum):
    MERGE = "merge"
    OVERWRITE = "overwrite"
    SKIP = "skip"
    KEEP_BOTH = "keep_both"


def _generate_unique_target(dst_path: str) -> str:
    """Generate a non-colliding path by appending ' (1)', ' (2)', etc. before the extension."""
    if not os.path.lexists(dst_path):
        return dst_path

    parent = os.path.dirname(dst_path)
    base = os.path.basename(dst_path)

    if os.path.isdir(dst_path):
        stem, ext = base, ""
    else:
        stem, ext = os.path.splitext(base)

    counter = 1
    while True:
        candidate_name = f"{stem} ({counter}){ext}"
        candidate_path = os.path.join(parent, candidate_name)
        if not os.path.lexists(candidate_path):
            return candidate_path
        counter += 1


def _side(path: str, st: os.stat_result | None) -> dict[str, Any]:
    """One side of a name clash, for the person to compare (FM-1)."""
    is_dir = st is not None and stat.S_ISDIR(st.st_mode)
    return {
        "path": path,
        "size": st.st_size if st is not None and not is_dir else None,
        "mtime": st.st_mtime if st is not None else None,
        "is_dir": is_dir,
    }


def copy_name(dst_path: str) -> str:
    """A free name for a copy made in the item's own folder: "name (copy).ext", then
    "name (copy 2).ext" and on (FM-1)."""
    parent, base = os.path.split(dst_path)
    stem, ext = (base, "") if os.path.isdir(dst_path) else os.path.splitext(base)
    n = 1
    while True:
        candidate = os.path.join(parent, f"{stem} (copy{'' if n == 1 else f' {n}'}){ext}")
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def same_folder_copy_names(sources: list[str], destination_dir: str, names: list[str] | None) -> list[str] | None:
    """The names a copy takes when items are copied into the folder they are in; None when none is."""
    out = list(names or [""] * len(sources))
    hit = False
    for i, src in enumerate(sources):
        target = os.path.join(destination_dir, out[i] or os.path.basename(src.rstrip("/\\")))
        if os.path.lexists(src) and os.path.realpath(target) == os.path.realpath(src):
            out[i] = os.path.basename(copy_name(target))
            hit = True
    return out if hit or names else None


def kept_both_names(
    sources: list[str], destination_dir: str, names: list[str] | None, policy: str, policies: dict[str, str] | None
) -> list[str] | None:
    """The names items kept beside a namesake land under ("Folder (1)"), chosen before the copy
    starts and saved with it, so a copy a restart stopped goes on into the same folder, not a new
    "Folder (2)" (A11-REL-11). None when no item is kept both."""
    out = list(names or [""] * len(sources))
    hit = False
    try:
        default = CollisionPolicy(policy.lower())
    except ValueError:
        return names  # said by the transfer itself
    for i, src in enumerate(sources):
        name = out[i] or os.path.basename(src.rstrip("/\\"))
        target = os.path.join(destination_dir, name)
        try:
            keep_both = item_policy(name, default, policies) == CollisionPolicy.KEEP_BOTH
        except ValueError:
            continue
        if keep_both and os.path.lexists(target) and os.path.realpath(target) != os.path.realpath(src):
            out[i] = os.path.basename(_generate_unique_target(target))
            hit = True
    return out if hit or names else None


POLICY_WORDS = {"replace": "overwrite"}  # the words the page uses for the policies


def item_policy(name: str, default: "CollisionPolicy", policies: dict[str, str] | None) -> "CollisionPolicy":
    """The policy the person chose for this one item (by its name in the destination), else the default."""
    word = (policies or {}).get(name)
    return CollisionPolicy(POLICY_WORDS.get(word, word)) if word else default


MERGE_LIST_MAX = 20  # same-named files a merge replaces, named in the question
MERGE_LOOK_MAX = 5000  # entries looked at in one conflict check, over all its folders
MERGE_LOOK_S = 1.0  # and the time it may take: a huge or slow folder is not walked to the end


class MergeLook:
    """What one conflict check may still spend on finding the files merges replace: entries and
    time, shared by every clashing folder of the check, and each disk's sleep asked once."""

    def __init__(self, entries: int | None = None, seconds: float | None = None) -> None:
        self.left = MERGE_LOOK_MAX if entries is None else entries
        self.until = time.monotonic() + (MERGE_LOOK_S if seconds is None else seconds)
        self._asleep: dict[str, bool] = {}

    def spend(self) -> bool:
        """One more entry looked at; False once the entries or the time are used up."""
        self.left -= 1
        return self.left >= 0 and time.monotonic() < self.until

    def asleep(self, path: str) -> bool:
        """Whether the disk holding `path` sleeps (asked without waking it; can't tell: asleep)."""
        if path not in self._asleep:
            self._asleep[path] = _disk_asleep(path)
        return self._asleep[path]


def _disk_asleep(path: str) -> bool:
    from backend.services.rag_standby import is_backing_disk_in_standby

    try:
        return bool(is_backing_disk_in_standby(path))
    except (OSError, ValueError, KeyError):
        return True


def merge_replaces(src_dir: str, dst_dir: str, look: MergeLook | None = None) -> dict[str, Any]:
    """The files a merge of `src_dir` into `dst_dir` replaces: those with the same name and place in
    both (merge_directory_tree overwrites them). Paths are relative to the folder; at most
    MERGE_LIST_MAX are named, and `more` says some were left out or the look stopped early.

    Nothing is read in a cloud folder or another server (ADR 0021) or on a sleeping disk: the
    answer is then "may replace" (no names, `more`). Folders are read as they come, never listed
    whole, within the check's MergeLook."""
    from backend.services.remote_guard import under_remotes

    look = look or MergeLook()
    maybe = {"files": [], "more": True}
    if under_remotes(src_dir) or under_remotes(dst_dir) or look.left <= 0:
        return maybe
    # asked of the folders the clashes are in, so one check asks each disk once
    if look.asleep(os.path.dirname(os.path.normpath(src_dir))) or look.asleep(
        os.path.dirname(os.path.normpath(dst_dir))
    ):
        return maybe
    found: list[str] = []
    todo = [(src_dir, dst_dir)]
    while todo:
        here, there = todo.pop()
        if os.path.islink(there) or not os.path.isdir(there):
            continue  # a link is kept beside, not merged into; nothing is replaced inside it
        try:
            with os.scandir(here) as entries:
                for entry in entries:
                    if not look.spend():
                        return {"files": sorted(found)[:MERGE_LIST_MAX], "more": True}
                    if is_protected(entry.path):
                        continue
                    target = os.path.join(there, entry.name)
                    if entry.is_dir(follow_symlinks=False):
                        todo.append((entry.path, target))
                    elif os.path.lexists(target):
                        found.append(os.path.relpath(entry.path, src_dir))
        except OSError:
            continue
    return {"files": sorted(found)[:MERGE_LIST_MAX], "more": len(found) > MERGE_LIST_MAX}


def check_transfer_conflicts(sources: list[str], destination_dir: str) -> dict[str, Any]:
    """Pre-flight check: inspect whether any source items conflict with existing items in destination_dir.
    An item copied into its own folder clashes with nothing: it becomes "name (copy)" (FM-1)."""
    conflicts = []
    look = MergeLook()  # one budget for every clashing folder of this check

    for src in sources:
        if not os.path.lexists(src):
            continue

        item_name = os.path.basename(src.rstrip("/\\"))
        dst_target = os.path.join(destination_dir, item_name)

        if os.path.lexists(dst_target) and os.path.realpath(dst_target) != os.path.realpath(src):
            is_dir = os.path.isdir(src) and os.path.isdir(dst_target)
            src_stat = os.stat(src) if os.path.exists(src) else None
            dst_stat = os.stat(dst_target) if os.path.exists(dst_target) else None

            conflicts.append(
                {
                    "source": src,
                    "destination": dst_target,
                    "name": item_name,
                    "is_dir": is_dir,
                    "source_size": src_stat.st_size if src_stat and not is_dir else 0,
                    "dest_size": dst_stat.st_size if dst_stat and not is_dir else 0,
                    "source_mtime": src_stat.st_mtime if src_stat else 0.0,
                    "dest_mtime": dst_stat.st_mtime if dst_stat else 0.0,
                    # each side on its own, to compare (FM-1)
                    "source_info": _side(src, src_stat),
                    "dest_info": _side(dst_target, dst_stat),
                    # a merge replaces the files of the same name inside (FM-6)
                    **({"replaced": merge_replaces(src, dst_target, look)} if is_dir else {}),
                }
            )

    return {
        "has_conflict": len(conflicts) > 0,
        "conflict_count": len(conflicts),
        "conflicts": conflicts,
    }


class TransferCancelled(Exception):
    """Raised inside a transfer when the user cancels it (deliberately not an OSError)."""


class TransferProgress:
    """Progress hooks for a transfer; the base class does nothing.

    The background worker subclasses it to count bytes and files, pause and cancel.
    """

    resuming = False  # a copy run on after a restart: the files it already finished are not copied again

    def checkpoint(self) -> None:
        """Called between files and copy chunks: blocks while paused, raises TransferCancelled."""

    def current(self, path: str) -> None:
        pass

    def add_bytes(self, n: int) -> None:
        pass

    def file_done(self) -> None:
        pass

    def done_totals(self, files: int, nbytes: int) -> None:
        """Counts files and bytes as done without copying them (skipped, or renamed in one step)."""

    def skip_tree(self, path: str) -> None:
        """Counts everything under `path` as done."""


_NO_PROGRESS = TransferProgress()
_COPY_STEP = 16 * 1024 * 1024  # bytes per kernel copy call: keeps pause, cancel and progress responsive


def tree_totals(path: str) -> tuple[int, int]:
    """(files, bytes) under a path, without following symlinks."""
    if os.path.islink(path) or not os.path.isdir(path):
        try:
            return 1, (0 if os.path.islink(path) else os.path.getsize(path))
        except OSError:
            return 1, 0
    files = size = 0
    for root, _dirs, names in os.walk(path):
        prune_protected(root, _dirs)
        for name in names:
            files += 1
            full = os.path.join(root, name)
            try:
                if not os.path.islink(full):
                    size += os.path.getsize(full)
            except OSError as err:
                logger.debug(f"[FS Transfer] Cannot size {full}: {err}")
    return files, size


def _part_path(dst: str) -> str:
    """Where a file is written before it is renamed into place: hidden, next to the target."""
    return os.path.join(os.path.dirname(dst), f".{os.path.basename(dst)}.kiboto-part")


def _stage_path(dst: str) -> str:
    """Where a folder that replaces `dst` is built before the swap: hidden, next to it."""
    return os.path.join(os.path.dirname(dst), f".{os.path.basename(dst)}.kiboto-stage-{uuid.uuid4().hex[:6]}")


# fsync on FUSE and some network mounts is not supported; any other failure means the data may
# not be on the disk, so the original must stay
_NO_FSYNC = {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}


def _fsync(fd: int, what: str) -> None:
    try:
        os.fsync(fd)
    except OSError as err:
        if err.errno not in _NO_FSYNC:
            raise
        logger.debug("[FS Transfer] No fsync for %s: %s", what, err)


def _fsync_dir(path: str) -> None:
    """Makes a rename in `path` durable (the folder entry itself is flushed)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError as err:
        logger.debug("[FS Transfer] Cannot open %s to flush it: %s", path, err)
        return
    try:
        _fsync(fd, path)
    finally:
        os.close(fd)


NO_BIN = "There is no Recycle Bin on this drive for the item there, so it was not replaced."


class NoBinHere(OSError):
    """Replace found no Recycle Bin that takes the item it would replace: nothing is replaced (A11-REL-8)."""


def _set_aside(path: str) -> bool:
    """Moves an item being replaced to a Recycle Bin (REL-14): its share's, or a bin on the item's
    own filesystem when the share's is on another one (a dataset inside the share, A11-REL-8).
    Never deleted for good: NoBinHere when no bin takes it, and the caller replaces nothing."""
    try:
        if recycle_bin.bin_by_rename(path):
            return True
    except OSError as err:
        logger.warning(f"[FS Transfer] Could not put {path} in the Recycle Bin: {err}")
        raise NoBinHere(errno.EXDEV, NO_BIN) from err
    raise NoBinHere(errno.EXDEV, NO_BIN)


def _remove_copy(path: str) -> None:
    """Undo of a copy a restart interrupted, where its original is still at the source: the copy
    goes to a bin, or away where there is none."""
    with contextlib.suppress(NoBinHere):  # no bin: the copy is removed below (its original is still there)
        _set_aside(path)
        return
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def set_aside(path: str) -> bool:
    """An item about to be replaced goes to a Recycle Bin; NoBinHere (nothing changed) when none takes it."""
    return _set_aside(path)


def _stream_copy(src: str, dst: str, progress: TransferProgress, durable: bool = False) -> None:
    """Copies file data with the kernel's copy (reflinks on btrfs/XFS), falling back to read/write.
    durable: the data is flushed to the disk before this returns (a move deletes the original next)."""
    with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
        in_fd, out_fd = fsrc.fileno(), fdst.fileno()
        use_kernel = hasattr(os, "copy_file_range")
        while True:
            progress.checkpoint()
            if use_kernel:
                try:
                    n = os.copy_file_range(in_fd, out_fd, _COPY_STEP)
                except OSError:
                    use_kernel = False  # FUSE/rclone mounts and some kernels: copy by hand
                    continue
            else:
                buf = fsrc.read(1024 * 1024)
                n = len(buf)
                if n:
                    fdst.write(buf)
            if not n:
                break
            progress.add_bytes(n)
        if durable:
            fdst.flush()
            _fsync(fdst.fileno(), dst)


def _copy_file_resilient(src: str, dst: str, progress: TransferProgress | None = None, durable: bool = False) -> None:
    """Copies a file with its metadata. The data goes to a hidden part file that replaces `dst`
    only when complete, so a cancel, failure or crash never leaves a broken file; a file it
    replaces goes to the Recycle Bin (REL-14). durable: flushed to the disk, for a move."""
    prog = progress or _NO_PROGRESS
    if os.path.islink(src):
        if os.path.lexists(dst) and not os.path.isdir(dst):
            _set_aside(dst)
        shutil.copy2(src, dst, follow_symlinks=False)
        owned.like_folder(dst)
        return
    part = _part_path(dst)
    try:
        _stream_copy(src, part, prog, durable=durable)
        try:
            shutil.copystat(src, part)
        except OSError as err:  # FUSE/cloud remotes may not keep times or modes
            logger.debug(f"[FS Transfer] Times/mode not kept for {dst}: {err}")
        if os.path.lexists(dst) and not os.path.isdir(dst):
            _set_aside(dst)
        os.replace(part, dst)
        owned.like_folder(dst)  # a copy is the destination folder's, not root's
        if durable:
            _fsync_dir(os.path.dirname(dst) or ".")
    except BaseException:
        try:
            os.unlink(part)
        except FileNotFoundError:
            logger.debug("[FS Transfer] No part file to remove for %s", dst)
        except OSError as err:
            logger.warning(f"[FS Transfer] Could not remove unfinished {part}: {err}")
        raise


def _move_file_resilient(src: str, dst: str, progress: TransferProgress | None = None) -> None:
    """Moves a file: a rename on the same filesystem, else a copy that is flushed to the disk
    before the original is deleted (REL-14). A file it replaces goes to the Recycle Bin."""
    size = 0
    if progress is not None:
        try:
            size = 0 if os.path.islink(src) else os.path.getsize(src)
        except OSError as err:
            logger.debug(f"[FS Transfer] Cannot size {src}: {err}")
    if os.path.lexists(dst) and not os.path.isdir(dst):
        _set_aside(dst)
    try:
        os.replace(src, dst)
        if progress is not None:
            progress.add_bytes(size)
        return
    except OSError as err:
        logger.debug("[FS Transfer] Rename %s failed (%s); copying instead", src, err)
    _copy_file_resilient(src, dst, progress, durable=True)
    owned.like_source(src, dst)  # moved, not made: it keeps its owner, as on the same drive
    try:
        os.unlink(src)
    except OSError as err:
        logger.warning(f"[FS Transfer] Moved {src} but could not remove the original: {err}")


def _done_before(src: str, dst: str) -> bool:
    """`dst` is the finished copy of `src` an earlier run made: a plain file of the same size and
    time (copies keep the time; one cut off is still a part file, swept away)."""
    try:
        a, b = os.lstat(src), os.lstat(dst)
    except OSError:
        return False
    plain = stat.S_ISREG(a.st_mode) and stat.S_ISREG(b.st_mode)
    return plain and a.st_size == b.st_size and int(a.st_mtime) == int(b.st_mtime)


def _transfer_single_file(
    src: str,
    dst: str,
    action: str = "copy",
    policy: CollisionPolicy = CollisionPolicy.OVERWRITE,
    progress: TransferProgress | None = None,
    landed: list[str] | None = None,
) -> str:
    """
    Transfers a single file respecting collision policy.
    Returns: 'transferred', 'skipped', or 'renamed'; `landed` gets where the file went.
    """
    prog = progress or _NO_PROGRESS
    prog.checkpoint()
    prog.current(src)
    final_dst = dst
    if prog.resuming and action == "copy" and _done_before(src, dst):
        prog.skip_tree(src)  # copied before the restart: not again, and its copy is not binned (A11-REL-11)
        return "transferred"
    if os.path.lexists(dst):
        if policy == CollisionPolicy.SKIP:
            prog.skip_tree(src)
            return "skipped"
        elif policy == CollisionPolicy.KEEP_BOTH:
            final_dst = _generate_unique_target(dst)
        elif policy in (CollisionPolicy.OVERWRITE, CollisionPolicy.MERGE):
            final_dst = dst

    owned.make_dirs(os.path.dirname(final_dst))

    if action == "move":
        _move_file_resilient(src, final_dst, progress)
    else:
        _copy_file_resilient(src, final_dst, progress)
    prog.file_done()
    if landed is not None:
        landed.append(final_dst)

    return "renamed" if final_dst != dst else "transferred"


def merge_directory_tree(
    src_dir: str,
    dst_dir: str,
    action: str = "copy",
    policy: CollisionPolicy = CollisionPolicy.MERGE,
    stats: dict[str, Any] | None = None,
    progress: TransferProgress | None = None,
) -> dict[str, Any]:
    """
    Recursively merges src_dir into dst_dir:
    - If policy == MERGE: creates subdirectories and transfers non-conflicting child items.
    - If policy == OVERWRITE: replaces existing directory entirely.
    - If policy == SKIP: skips entire directory if destination exists.
    - If policy == KEEP_BOTH: renames target directory e.g. dst_dir (1).
    A move only removes source folders that end up empty, so skipped files stay where they were.
    """
    if stats is None:
        stats = {"transferred": 0, "skipped": 0, "merged_dirs": 0}
    prog = progress or _NO_PROGRESS
    prog.checkpoint()

    dst_exists = os.path.lexists(dst_dir)
    if dst_exists and os.path.islink(dst_dir) and policy == CollisionPolicy.MERGE:
        # a link where the folder would go (made over the network share): merging into it put
        # the folder's files wherever it points. The folder goes beside it, as with keep both.
        policy = CollisionPolicy.KEEP_BOTH

    if dst_exists:
        if policy == CollisionPolicy.SKIP:
            stats["skipped"] += 1
            prog.skip_tree(src_dir)
            return stats
        elif policy == CollisionPolicy.KEEP_BOTH:
            dst_dir = _generate_unique_target(dst_dir)
            dst_exists = False
        elif policy == CollisionPolicy.OVERWRITE:
            return _replace_tree(src_dir, dst_dir, action, stats, progress)

    # Destination directory now either does not exist or we are performing MERGE
    if not dst_exists:
        if action == "move":
            # Same filesystem: one rename moves the whole folder
            totals = tree_totals(src_dir) if progress is not None else (0, 0)
            with contextlib.suppress(OSError):
                os.rename(src_dir, dst_dir)
                stats["transferred"] += 1
                prog.current(src_dir)
                prog.done_totals(*totals)
                return stats
        owned.make_dirs(dst_dir)
    else:
        stats["merged_dirs"] += 1

    skips = stats.get("errors")  # a transfer's list: a file that fails is noted and the rest go on (jobscv-b)
    try:
        entries = [e for e in os.scandir(src_dir) if not is_protected(e.path)]
    except OSError as err:
        logger.error(f"[FS Transfer] Cannot scan directory {src_dir}: {err}")
        if isinstance(skips, list):
            skips.append({"path": src_dir, **plain_error(err)})
        return stats

    for entry in entries:
        src_child = entry.path
        dst_child = os.path.join(dst_dir, entry.name)

        if entry.is_dir(follow_symlinks=False):
            # Recurse into child directory
            merge_directory_tree(
                src_child,
                dst_child,
                action=action,
                policy=policy,
                stats=stats,
                progress=progress,
            )
            continue
        try:
            result = _transfer_single_file(src_child, dst_child, action=action, policy=policy, progress=progress)
        except OSError as err:
            if not isinstance(skips, list):
                raise
            logger.warning("[FS Transfer] Skipped %s: %s", src_child, err)
            skips.append({"path": src_child, **plain_error(err)})
            continue
        if result in ("transferred", "renamed"):
            stats["transferred"] += 1
        elif result == "skipped":
            stats["skipped"] += 1

    if not dst_exists:
        try:
            shutil.copystat(src_dir, dst_dir)  # a folder we created keeps the source's times and mode
        except OSError as err:
            logger.debug(f"[FS Transfer] Times/mode not kept for {dst_dir}: {err}")
        owned.rights_again(dst_dir)  # the source's mode came with it; the right to write is the new folder's

    # If action is move, clean up empty source directory
    if action == "move":
        try:
            os.rmdir(src_dir)
        except OSError as err:  # still holds skipped or failed items
            logger.debug(f"[FS Transfer] Kept source folder {src_dir}: {err}")

    return stats


def _replace_tree(
    src_dir: str, dst_dir: str, action: str, stats: dict[str, Any], progress: TransferProgress | None
) -> dict[str, Any]:
    """Overwrites an existing folder (REL-14): the new one is built beside it, hidden, and swapped
    in only when complete; the old one goes to the Recycle Bin. A failure or a crash before the
    swap leaves the old folder as it was. Files a failed move already took along are kept, visible,
    as "<name> (incomplete move)" next to it, so nothing is lost either way."""
    prog = progress or _NO_PROGRESS
    stage = _stage_path(dst_dir)
    if action == "move":
        totals = tree_totals(src_dir) if progress is not None else (0, 0)
        try:
            os.rename(src_dir, stage)
        except OSError as err:
            logger.debug("[FS Transfer] Rename %s failed (%s); copying instead", src_dir, err)
        else:
            try:
                _set_aside(dst_dir)
            except BaseException:
                os.rename(stage, src_dir)  # the old folder could not be moved away: undo
                raise
            os.rename(stage, dst_dir)
            stats["transferred"] += 1
            prog.current(src_dir)
            prog.done_totals(*totals)
            return stats
    try:
        merge_directory_tree(
            src_dir, stage, action=action, policy=CollisionPolicy.MERGE, stats=stats, progress=progress
        )
        _set_aside(dst_dir)  # no bin takes the old one: it stays, and the new one is not swapped in
    except BaseException:
        _drop_stage(stage, dst_dir, action)
        raise
    os.rename(stage, dst_dir)
    _fsync_dir(os.path.dirname(dst_dir) or ".")
    return stats


def _drop_stage(stage: str, dst_dir: str, action: str) -> None:
    """A replace that stopped: a copy's half-built folder goes; what a move already took is kept,
    visible, as "<name> (incomplete move)" next to the folder it was to replace."""
    if action == "move" and os.path.isdir(stage):
        keep = _generate_unique_target(f"{dst_dir} (incomplete move)")
        try:
            os.rename(stage, keep)
            logger.warning("[FS Transfer] Move into %s stopped; what was moved is in %s", dst_dir, keep)
        except OSError as err:
            logger.error(f"[FS Transfer] Move into {dst_dir} stopped; what was moved is in {stage}: {err}")
    else:
        shutil.rmtree(stage, ignore_errors=True)


def replace_with_copy(src: str, dest: str) -> None:
    """Puts a copy of `src` (a file or folder) at `dest`; what was there goes to the Recycle Bin.
    The copy is complete before the old item is moved away (snapshot restores, REL-14)."""
    if os.path.isdir(src) and not os.path.islink(src):
        stage = _stage_path(dest)
        try:
            shutil.copytree(src, stage, symlinks=True)
        except BaseException:
            shutil.rmtree(stage, ignore_errors=True)
            raise
        owned.like_source(src, stage)  # put back as it was, its owners too
        aside = not os.path.lexists(dest)
        try:
            if not aside:
                _set_aside(dest)  # no bin takes it: it stays, and the copy goes
                aside = True
        finally:
            if not aside:
                shutil.rmtree(stage, ignore_errors=True)
        os.rename(stage, dest)
        return
    if os.path.isdir(dest) and not os.path.islink(dest):
        _set_aside(dest)
    _copy_file_resilient(src, dest)
    owned.like_source(src, dest)


def _sweep_entry(dirpath: str, name: str, action: str, counts: dict[str, int]) -> bool:
    """Clears one unfinished item: a part file goes; a folder being built for an overwrite goes
    for a copy and is kept, visible, for a move (it may hold the only copy of moved files)."""
    path = os.path.join(dirpath, name)
    if (
        name.startswith(".")
        and name.endswith((".kiboto-part", legacy_names.OLD_PART_SUFFIX))
        and not os.path.isdir(path)
    ):
        os.unlink(path)
        counts["removed"] += 1
        return True
    m = re.match(rf"^\.(.+)\.(?:kiboto|{legacy_names.OLD_STAGE_NAME})-stage-[0-9a-f]{{6}}$", name)
    if m and os.path.isdir(path) and not os.path.islink(path):
        if action == "move":
            os.rename(path, _generate_unique_target(os.path.join(dirpath, f"{m.group(1)} (incomplete move)")))
            counts["kept"] += 1
        else:
            shutil.rmtree(path)
            counts["removed"] += 1
        return True
    return False


def sweep_leftovers(task: "TransferTask") -> dict[str, int]:
    """Clears what an interrupted transfer left unfinished (REL-25), only in its own targets: the
    destination folder's entries for them and the folders they became. Nothing else is read, so
    no other disk wakes."""
    counts = {"removed": 0, "kept": 0}
    names = {os.path.basename(task.target(i)) for i in range(len(task.sources))}
    try:
        entries = os.listdir(task.destination)
    except OSError as err:
        logger.info("[FS Transfer] Nothing to sweep in %s: %s", task.destination, err)
        return counts
    for entry in entries:
        if any(entry.startswith((f".{n}.kiboto-", f".{n}.{legacy_names.OLD_STAGE_NAME}-")) for n in names):
            _sweep_entry(task.destination, entry, task.action, counts)
    for n in names:
        top = os.path.join(task.destination, n)
        if not os.path.isdir(top) or os.path.islink(top):
            continue
        for dirpath, dirnames, filenames in os.walk(top):
            prune_protected(dirpath, dirnames)
            for d in list(dirnames):
                if _sweep_entry(dirpath, d, task.action, counts):
                    dirnames.remove(d)
            for f in filenames:
                _sweep_entry(dirpath, f, task.action, counts)
    if counts["removed"] or counts["kept"]:
        logger.info("[FS Transfer] Swept %s: %s unfinished, %s kept", task.id, counts["removed"], counts["kept"])
    return counts


def _same_or_inside(path: str, folder: str) -> bool:
    """True when `path` is `folder` or somewhere inside it (after resolving links)."""
    p, f = os.path.realpath(path), os.path.realpath(folder)
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


# Called with (old path, new path, owner) for each item a background move carried whole to a place
# where nothing by that name was. The layer above registers here (labels follow their files).
MOVED_HOOKS: list[Callable[[str, str, str], Any]] = []


def _tell_moved(carried: list[tuple[str, str]], owner: str) -> None:
    for old, new in carried:
        for hook in MOVED_HOOKS:
            try:
                hook(old, new, owner)
            except (OSError, ValueError, TypeError, KeyError) as err:  # the files did move
                logger.warning("[FS Transfer] A follow-up to moving %s failed: %s", old, err)


def _file_with_sidecars(
    src: str,
    dst: str,
    action: str,
    policy: CollisionPolicy,
    progress: TransferProgress | None,
    sources: list[str],
    landed_out: list[str] | None = None,
) -> str:
    """One file of the list; a photo's XMP sidecars follow it (photo_sidecars.py), unless a
    sidecar is itself one of the items being moved or copied."""
    sidecars = photo_sidecars.sidecars_of(src, sources)
    landed: list[str] = []
    existed = bool(sidecars) and os.path.lexists(dst)
    result = _transfer_single_file(src, dst, action=action, policy=policy, progress=progress, landed=landed)
    if landed and landed_out is not None:
        landed_out.extend(landed)
    if sidecars and landed:
        # the photo replaced its namesake there: that one's sidecar is replaced too
        replaced = existed and result == "transferred"
        photo_sidecars.carry(sidecars, landed[0], copy=action == "copy", replace=replaced)
    return result


# What went wrong with one item, in words without system paths: the page shows them as they are
# (the log keeps the paths and the system's own message). "[Errno 20] Not a directory: '/mnt/...'"
# reached the person.
_PLAIN = {
    errno.EACCES: ("no_permission", "Kiboto may not write there"),
    errno.EPERM: ("no_permission", "Kiboto may not write there"),
    errno.ENOSPC: ("full", "The drive is full"),
    getattr(errno, "EDQUOT", errno.ENOSPC): ("full", "The drive is full"),
    errno.EROFS: ("read_only", "The drive is read-only"),
    errno.ENOENT: ("gone", "It, or the folder it was going to, is not there any more"),
    errno.ENOTDIR: ("gone", "It, or the folder it was going to, is not there any more"),
    errno.ENAMETOOLONG: ("name_too_long", "The name is too long for that drive"),
    errno.EIO: ("drive_error", "The drive could not read or write it"),
}


def plain_error(err: BaseException) -> dict[str, str]:
    """{code, error} for an item that failed: a short code the page words in its language, and
    English words without any path."""
    if isinstance(err, NoBinHere):
        code, words = "no_bin", NO_BIN
    elif isinstance(err, OSError) and err.errno in _PLAIN:
        code, words = _PLAIN[err.errno]
    else:
        code, words = "other", "It could not be copied or moved"
    return {"code": code, "error": words}


SKIPPED_KEEP = 100  # the items a transfer could not copy or move, kept by name (Jobs' "Partly done")
# all of them, when there are more, in a file of their own: "Retry skipped" sends every one again (A11-REL-2)
SKIPPED_DIR = os.path.join(DATA_DIR, "transfer_skipped")


def _skipped_file(task_id: str) -> str:
    return os.path.join(SKIPPED_DIR, re.sub(r"[^A-Za-z0-9_.-]", "_", task_id)[:80] + ".json")


def _keep_all_skipped(task_id: str, errors: list[dict[str, Any]]) -> None:
    """Every item a transfer left out, by path and why (the code only), when Jobs lists fewer."""
    if len(errors) <= SKIPPED_KEEP:
        return
    try:
        os.makedirs(SKIPPED_DIR, mode=0o700, exist_ok=True)
        rows = [{"path": str(e.get("path") or ""), "code": str(e.get("code") or "")} for e in errors]
        atomic_write_json(_skipped_file(task_id), rows)
    except OSError as err:
        logger.warning("[TransferManager] The list of left-out items was not kept: %s", err)


def _forget_skipped(keep: set[str]) -> None:
    """The lists of transfers no longer remembered go."""
    try:
        names = os.listdir(SKIPPED_DIR)
    except OSError:
        return
    wanted = {os.path.basename(_skipped_file(i)) for i in keep}
    for name in names:
        if name.endswith(".json") and name not in wanted:
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(SKIPPED_DIR, name))


def said_error(err: BaseException) -> str:
    """A task's error as the page shows it: plain words for a file system error, else its message."""
    return plain_error(err)["error"] if isinstance(err, OSError) else str(err)


def execute_transfer(
    sources: list[str],
    destination_dir: str,
    action: str = "copy",
    policy: str = "merge",
    progress: TransferProgress | None = None,
    target_names: list[str] | None = None,
    carried: list[tuple[str, str]] | None = None,
    policies: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Main transfer entry point.
    Processes a list of source paths (files or directories) into destination_dir.
    `target_names` (same length as `sources`) gives each item a new name, e.g. for duplicates.
    `carried` collects (old, new) for each item a move took whole to a name that was free: a merge
    into a folder already there, or a file kept under another name, is not listed.
    `policies` gives one item (by its name in the destination) its own policy (FM-1).
    """
    collision_policy = CollisionPolicy(policy.lower())
    from backend.services import remote_transfer

    if remote_transfer.applies(sources, destination_dir):  # a cloud end: rclone copies it (ADR 0021)
        return remote_transfer.transfer(
            sources,
            destination_dir,
            action,
            collision_policy.value,
            progress or _NO_PROGRESS,
            target_names,
            {k: item_policy(k, collision_policy, policies).value for k in policies or {}},
        )
    with contextlib.suppress(OSError):
        owned.make_dirs(destination_dir)

    summary: dict[str, Any] = {
        "transferred": 0,
        "skipped": 0,
        "merged_dirs": 0,
        "errors": [],
        "destinations": {},
    }

    for i, src in enumerate(sources):
        if not os.path.lexists(src):
            summary["errors"].append({"path": src, "code": "gone", "error": "It is not there any more"})
            continue

        item_name = (target_names[i] if target_names else "") or os.path.basename(src.rstrip("/\\"))
        dst_target = os.path.join(destination_dir, item_name)

        if os.path.isdir(src) and not os.path.islink(src) and _same_or_inside(destination_dir, src):
            summary["errors"].append({"path": src, "code": "into_itself", "error": "A folder cannot go into itself"})
            continue
        if os.path.realpath(dst_target) == os.path.realpath(src):
            if action == "move":
                summary["skipped"] += 1  # already there
                if progress is not None:
                    progress.skip_tree(src)
                continue
            dst_target = copy_name(dst_target)  # a copy in its own folder: "name (copy)" (FM-1)
        item_pol = item_policy(item_name, collision_policy, policies)

        fresh = action == "move" and carried is not None and not os.path.lexists(dst_target)
        try:
            if os.path.isdir(src) and not os.path.islink(src):
                merge_directory_tree(
                    src,
                    dst_target,
                    action=action,
                    policy=item_pol,
                    stats=summary,
                    progress=progress,
                )
                summary["destinations"][src] = dst_target
            else:
                landed: list[str] = []
                result = _file_with_sidecars(src, dst_target, action, item_pol, progress, sources, landed_out=landed)
                if result in ("transferred", "renamed"):
                    summary["transferred"] += 1
                    summary["destinations"][src] = landed[0] if landed else dst_target
                elif result == "skipped":
                    summary["skipped"] += 1
        except TransferCancelled:
            raise
        except Exception as err:
            logger.error("[FS Transfer] Failed to transfer %s -> %s: %s", src, dst_target, err)
            summary["errors"].append({"path": src, **plain_error(err)})
        else:
            if fresh and carried is not None and not os.path.lexists(src) and os.path.lexists(dst_target):
                carried.append((src, dst_target))

    return {
        "status": "ok" if not summary["errors"] else "partial",
        "action": action,
        "policy": collision_policy.value,
        **summary,
    }


class TransferTaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"  # Kiboto stopped while it ran: resume, undo or dismiss (REL-25)


_ENDED = (TransferTaskStatus.COMPLETED, TransferTaskStatus.FAILED, TransferTaskStatus.CANCELLED)


class SpeedTracker:
    """Sliding-window byte velocity calculator with smoothed moving average."""

    def __init__(self, window_seconds: float = 3.0):
        self.window_seconds = window_seconds
        self.samples: collections.deque[tuple[float, int]] = collections.deque()

    def update(self, current_bytes: int) -> float:
        now = time.time()
        self.samples.append((now, current_bytes))
        while self.samples and (now - self.samples[0][0]) > self.window_seconds:
            self.samples.popleft()
        if len(self.samples) < 2:
            return 0.0
        dt = self.samples[-1][0] - self.samples[0][0]
        db = self.samples[-1][1] - self.samples[0][1]
        if dt <= 0.05:
            return 0.0
        return max(0.0, db / dt)


class TransferTask:
    """Represents an active or historical background filesystem transfer/archive operation."""

    def __init__(
        self,
        task_id: str,
        action: str,
        sources: list[str],
        destination: str,
        collision_policy: str = "merge",
    ):
        self.id = task_id
        self.action = action
        self.sources = sources
        self.destination = destination
        self.collision_policy = collision_policy
        self.owner = ""  # username that started it; empty = system / admin
        self.status = TransferTaskStatus.PENDING
        self.total_bytes = 0
        self.processed_bytes = 0
        self.total_files = 0
        self.processed_files = 0
        self.current_file = ""
        self.speed_bps = 0.0
        self.eta_seconds: float | None = None
        self.percent = 0.0
        self.error: str | None = None
        self.created_at = time.time()
        self.started_at: float | None = None
        self.completed_at: float | None = None
        self.kind = action  # "duplicate" for copies made next to the original
        self.target_names: list[str] = []
        self.existed: list[bool] = []  # per source: its target was already there (REL-25 undo)
        self.resuming = False  # run on after a restart: finished files are not copied again (A11-REL-11)
        self.policies: dict[str, str] = {}  # per item name: its own collision policy (FM-1)
        self.result: dict[str, Any] | None = None

        self._pause_event = threading.Event()
        self._pause_event.set()  # set = running, clear = paused
        self._cancel_event = threading.Event()  # set = cancelled
        self._last_notify_ts = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "owner": self.owner,
            "action": self.action,
            "sources": self.sources,
            "destination": self.destination,
            "collision_policy": self.collision_policy,
            "status": self.status.value,
            "total_bytes": self.total_bytes,
            "processed_bytes": self.processed_bytes,
            "total_files": self.total_files,
            "processed_files": self.processed_files,
            "current_file": self.current_file,
            "speed_bps": round(self.speed_bps, 1),
            "eta_seconds": round(self.eta_seconds, 1) if self.eta_seconds is not None else None,
            "percent": round(self.percent, 1),
            "error": self.error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "kind": self.kind,
            "result": self.result,
            "can_undo": self.status == TransferTaskStatus.INTERRUPTED and not all(self.existed or [True]),
            "dirs": self.dirs(),
        }

    def dirs(self) -> list[str]:
        """The folders this task changes, so the windows showing them load again (FM-1)."""
        moved = {os.path.dirname(s.rstrip("/\\")) for s in self.sources} if self.action == "move" else set()
        return sorted({self.destination, *moved} - {""})

    def record(self) -> dict[str, Any]:
        """What is saved across a restart."""
        return {
            **self.to_dict(),
            "target_names": self.target_names,
            "existed": self.existed,
            "policies": self.policies,
        }

    @classmethod
    def from_record(cls, rec: dict[str, Any]) -> "TransferTask":
        task = cls(
            str(rec["id"]),
            str(rec.get("action") or "copy"),
            [str(s) for s in rec.get("sources") or []],
            str(rec.get("destination") or ""),
            str(rec.get("collision_policy") or "merge"),
        )
        task.owner = str(rec.get("owner") or "")
        task.kind = str(rec.get("kind") or task.action)
        try:
            task.status = TransferTaskStatus(str(rec.get("status")))
        except ValueError:
            task.status = TransferTaskStatus.FAILED
        for key in ("total_bytes", "processed_bytes", "total_files", "processed_files"):
            setattr(task, key, int(rec.get(key) or 0))
        task.percent = float(rec.get("percent") or 0)
        task.error = rec.get("error")
        task.created_at = float(rec.get("created_at") or time.time())
        task.started_at = rec.get("started_at")
        task.completed_at = rec.get("completed_at")
        task.result = rec.get("result")
        task.target_names = [str(n) for n in rec.get("target_names") or []]
        task.existed = [bool(x) for x in rec.get("existed") or []]
        task.policies = {str(k): str(v) for k, v in (rec.get("policies") or {}).items()}
        return task

    def target(self, i: int) -> str:
        names = self.target_names
        name = (names[i] if i < len(names) else "") or os.path.basename(self.sources[i].rstrip("/\\"))
        return os.path.join(self.destination, name)


class _TaskProgress(TransferProgress):
    """Feeds a transfer's progress into its task: counts, speed, time left, pause and cancel."""

    def __init__(self, manager: "TransferTaskManager", task: TransferTask) -> None:
        self.manager = manager
        self.task = task
        self.speed = SpeedTracker()
        self.roots = [os.path.dirname(s.rstrip("/\\")) for s in task.sources]
        self.resuming = task.resuming

    def checkpoint(self) -> None:
        task = self.task
        if task._cancel_event.is_set():
            raise TransferCancelled()
        while not task._pause_event.is_set():
            if task._cancel_event.is_set():
                raise TransferCancelled()
            time.sleep(0.2)

    def current(self, path: str) -> None:
        for root in self.roots:
            if root and path.startswith(root + os.sep):
                path = path[len(root) + 1 :]
                break
        self.task.current_file = path
        self._maybe_notify()

    def add_bytes(self, n: int) -> None:
        self.task.processed_bytes += n
        self._maybe_notify()

    def file_done(self) -> None:
        self.task.processed_files += 1
        self._maybe_notify()

    def done_totals(self, files: int, nbytes: int) -> None:
        self.task.processed_files += files
        self.task.processed_bytes += nbytes
        self._maybe_notify()

    def skip_tree(self, path: str) -> None:
        self.done_totals(*tree_totals(path))

    def _maybe_notify(self) -> None:
        task = self.task
        # Kept current on every step: pause and cancel report the task without waiting for a tick
        if task.total_bytes:
            task.percent = min(99.9, task.processed_bytes / task.total_bytes * 100)
        elif task.total_files:
            task.percent = min(99.9, task.processed_files / task.total_files * 100)
        now = time.time()
        if now - task._last_notify_ts < 0.25:
            return
        task._last_notify_ts = now
        task.speed_bps = self.speed.update(task.processed_bytes)
        left = max(0, task.total_bytes - task.processed_bytes)
        task.eta_seconds = (left / task.speed_bps) if task.speed_bps > 1024 else None
        self.manager._notify_update(task)


class TransferTaskManager:
    """
    Central orchestration engine for async filesystem operations, background transfers,
    and archive creation/extraction with real-time SSE telemetry.
    """

    def __init__(self):
        self._tasks: dict[str, TransferTask] = {}
        self._history: collections.deque[TransferTask] = collections.deque(maxlen=100)
        self._lock = threading.Lock()
        self._save_lock = threading.Lock()
        self._listeners: set[tuple[asyncio.Queue, asyncio.AbstractEventLoop]] = set()

    # --- kept across restarts (REL-25) ---------------------------------------------------
    def _persist(self) -> None:
        """Saves the copies and moves (running and recent), so a restart can't lose them."""
        with self._lock:
            tasks = [*self._history, *self._tasks.values()]
        records = [t.record() for t in tasks if t.action in ("copy", "move")][-100:]
        with self._save_lock:
            try:
                atomic_write_json(TRANSFERS_FILE, {"tasks": records})
            except OSError as err:
                logger.warning("[TransferManager] Could not save the transfers: %s", err)
            _forget_skipped({str(r.get("id")) for r in records})

    def load_interrupted(self) -> int:
        """At start: the saved transfers come back; those that were running show as interrupted."""
        data = read_json(TRANSFERS_FILE, {}) or {}
        count = 0
        with self._lock:
            known = {t.id for t in self._history} | set(self._tasks)
            for rec in (data.get("tasks") if isinstance(data, dict) else None) or []:
                try:
                    task = TransferTask.from_record(rec)
                except (KeyError, TypeError, ValueError) as err:
                    logger.warning("[TransferManager] Skipped a saved transfer: %s", err)
                    continue
                if task.id in known:
                    continue
                if task.status in (TransferTaskStatus.PENDING, TransferTaskStatus.RUNNING, TransferTaskStatus.PAUSED):
                    task.status = TransferTaskStatus.INTERRUPTED
                    task.error = "Kiboto restarted during this transfer"
                    task.completed_at = time.time()
                    count += 1
                self._history.append(task)
        if count:
            logger.warning("[TransferManager] %s transfer(s) were interrupted by the restart", count)
            self._persist()
        return count

    def _interrupted(self, task_id: str) -> TransferTask | None:
        with self._lock:
            return next(
                (t for t in self._history if t.id == task_id and t.status == TransferTaskStatus.INTERRUPTED), None
            )

    def interrupted_task(self, task_id: str) -> TransferTask | None:
        """The transfer a restart stopped, if this is one."""
        return self._interrupted(task_id)

    def _forget(self, task: TransferTask) -> None:
        with self._lock:
            if task in self._history:
                self._history.remove(task)
        self._persist()

    def resume_interrupted(self, task_id: str) -> TransferTask | None:
        """Runs an interrupted transfer again with the same choices, into the same places: a file
        a copy finished is not copied again, an item it made is merged into, never kept beside or
        skipped (A11-REL-11); what a move already took is no longer at the source."""
        task = self._interrupted(task_id)
        if task is None:
            return None
        sweep_leftovers(task)
        left = [i for i, s in enumerate(task.sources) if os.path.lexists(s)]
        self._forget(task)
        if not left:  # a move that had already finished every item
            task.status, task.error, task.percent = TransferTaskStatus.COMPLETED, None, 100.0
            with self._lock:
                self._history.append(task)
            self._persist()
            self._notify_update(task)
            return task
        policies = dict(task.policies)
        made = [i < len(task.existed) and not task.existed[i] for i in left]
        for i, ours in zip(left, made, strict=True):
            if ours and os.path.lexists(task.target(i)):
                policies[os.path.basename(task.target(i))] = "merge"  # the part this transfer made
        again = self.submit_transfer(
            [task.sources[i] for i in left],
            task.destination,
            task.action,
            task.collision_policy,
            owner=task.owner,
            target_names=[os.path.basename(task.target(i)) for i in left] if task.target_names else None,
            kind=task.kind,
            policies=policies,
            resuming=True,
        )
        again.existed = [not ours for ours in made]  # an undo still knows which it made
        self._persist()
        return again

    def undo_interrupted(self, task_id: str) -> dict[str, Any] | None:
        """Undoes an interrupted transfer: copies go to the Recycle Bin, moved items go back.
        Items merged into a folder that was already there stay (what was there before is unknown)."""
        task = self._interrupted(task_id)
        if task is None:
            return None
        sweep_leftovers(task)
        binned, kept, back = 0, [], {}
        for i, src in enumerate(task.sources):
            target = task.target(i)
            if i >= len(task.existed) or task.existed[i]:
                kept.append(os.path.basename(target))
                continue
            if not os.path.lexists(target):
                continue
            if task.action == "move":
                back.setdefault(os.path.dirname(src.rstrip("/\\")), []).append(
                    (target, os.path.basename(src.rstrip("/\\")))
                )
            elif recycle_bin.move_to_bin(target):
                binned += 1
            elif os.path.lexists(src):
                _remove_copy(target)  # no bin here: the copy goes, the original is still there
                binned += 1
            else:
                kept.append(os.path.basename(target))
        moves = [
            self.submit_transfer(
                [t for t, _ in items],
                parent,
                "move",
                "merge",
                owner=task.owner,
                target_names=[n for _, n in items],
                kind="move",
            ).id
            for parent, items in back.items()
        ]
        self._forget(task)
        return {"status": "ok", "binned": binned, "kept": kept, "tasks": moves}

    def dismiss_interrupted(self, task_id: str) -> dict[str, int] | None:
        """Forgets an interrupted transfer after clearing its unfinished files."""
        task = self._interrupted(task_id)
        if task is None:
            return None
        swept = sweep_leftovers(task)
        self._forget(task)
        return swept

    def register_listener(self, queue: asyncio.Queue, loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._listeners.add((queue, loop))

    def unregister_listener(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._listeners = {(q, loop_inst) for (q, loop_inst) in self._listeners if q is not queue}

    def _notify_update(self, task: TransferTask) -> None:
        if task.status in _ENDED:
            listing_cache.invalidate(task.dirs())  # the windows load these folders again (FM-1)
        self._send({"event": "task_update", "task": task.to_dict()})

    def notify_dirs(self, dirs: list[str], owner: str) -> None:
        """Tells the person's File Explorer windows which folders a change touched (FM-1)."""
        self._send({"event": "fs_change", "dirs": list(dirs), "owner": owner})

    def notify_live(self, dirs: list[str], people: list[str], asleep: bool) -> None:
        """A folder that windows follow changed (live folders, ADR 0019): only those people hear it."""
        self._send({"event": "dir_changed", "dirs": list(dirs), "asleep": bool(asleep), "to": list(people)})

    def _send(self, payload: dict[str, Any]) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for q, loop in listeners:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(q.put_nowait, payload)
            except Exception:
                ignored("backend.services.fs_transfer.TransferTaskManager._notify_update")

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task:
                return task.to_dict()
            for t in self._history:
                if t.id == task_id:
                    return t.to_dict()
        return None

    def owner_of(self, task_id: str) -> str | None:
        with self._lock:
            task = self._tasks.get(task_id) or next((t for t in self._history if t.id == task_id), None)
        return None if task is None else (task.owner or "")

    def skipped_of(self, task_id: str, everyone: bool = False) -> list[dict[str, Any]]:
        """The items a finished transfer could not copy or move (jobscv-b), each with where it was
        going: `to` (the folder) and `name`, so "Retry skipped" sends exactly those there again.
        The first SKIPPED_KEEP, or with everyone=True every one of them (A11-REL-2)."""
        with self._lock:
            task = self._tasks.get(task_id) or next((t for t in self._history if t.id == task_id), None)
        if task is None or not task.result:
            return []
        errors = task.result.get("errors") or []
        if everyone and int(task.result.get("failed") or 0) > len(errors):
            kept = read_json(_skipped_file(task_id), None)
            errors = [e for e in kept if isinstance(e, dict)] if isinstance(kept, list) else errors
        out = []
        for err in errors:
            path = str(err.get("path") or "")
            for i, src in enumerate(task.sources):
                top = src.rstrip("/\\")
                if path == top or path.startswith(top + os.sep):
                    target = task.target(i) + path[len(top) :]
                    out.append(
                        {
                            "path": path,
                            "to": os.path.dirname(target),
                            "name": os.path.basename(target),
                            "code": str(err.get("code") or "other"),
                            "error": str(err.get("error") or ""),
                        }
                    )
                    break
        return out

    def list_tasks(self, owner: str | None = None) -> list[dict[str, Any]]:
        """All tasks, or only those started by `owner` when given."""
        with self._lock:
            active = [t.to_dict() for t in self._tasks.values() if owner is None or t.owner == owner]
            historical = [
                t.to_dict() for t in self._history if t.id not in self._tasks and (owner is None or t.owner == owner)
            ]
        # Sort newest first
        return sorted(active + historical, key=lambda x: x["created_at"], reverse=True)

    def pause_task(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
        if task and task.status == TransferTaskStatus.RUNNING:
            task._pause_event.clear()
            task.status = TransferTaskStatus.PAUSED
            self._notify_update(task)
            self._persist()
            return True
        return False

    def resume_task(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
        if task and task.status == TransferTaskStatus.PAUSED:
            task._pause_event.set()
            task.status = TransferTaskStatus.RUNNING
            self._notify_update(task)
            self._persist()
            return True
        return False

    def cancel_task(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
        if task and task.status in (TransferTaskStatus.PENDING, TransferTaskStatus.RUNNING, TransferTaskStatus.PAUSED):
            task._cancel_event.set()
            task._pause_event.set()  # Unblock if waiting on pause
            task.status = TransferTaskStatus.CANCELLED
            task.completed_at = time.time()
            self._notify_update(task)
            self._persist()
            return True
        return False

    def clear_completed_tasks(self, owner: str | None = None) -> int:
        """Moves finished, failed and cancelled tasks to history: everyone's, or only those
        started by `owner` when given (a person clears their own list, not the household's)."""
        with self._lock:
            to_remove = [
                tid
                for tid, t in self._tasks.items()
                if t.status in (TransferTaskStatus.COMPLETED, TransferTaskStatus.FAILED, TransferTaskStatus.CANCELLED)
                and (owner is None or t.owner == owner)
            ]
            for tid in to_remove:
                t = self._tasks.pop(tid)
                self._history.append(t)
        self._persist()
        return len(to_remove)

    def submit_transfer(
        self,
        sources: list[str],
        destination_dir: str,
        action: str = "copy",
        collision_policy: str = "merge",
        owner: str = "",
        target_names: list[str] | None = None,
        kind: str = "",
        policies: dict[str, str] | None = None,
        resuming: bool = False,
    ) -> TransferTask:
        task_id = str(uuid.uuid4())
        if action == "copy":  # into the items' own folder: named as copies before it starts (FM-1)
            target_names = same_folder_copy_names(sources, destination_dir, target_names)
        from backend.services.remote_guard import is_remote

        if not is_remote(destination_dir):
            target_names = kept_both_names(sources, destination_dir, target_names, collision_policy, policies)
        task = TransferTask(
            task_id=task_id,
            action=action,
            sources=sources,
            destination=destination_dir,
            collision_policy=collision_policy,
        )
        task.owner = (owner or "").lower()
        task.target_names = list(target_names or [])
        task.kind = kind or action
        task.policies = dict(policies or {})
        task.existed = [os.path.lexists(task.target(i)) for i in range(len(sources))]
        task.resuming = resuming
        with self._lock:
            self._tasks[task_id] = task
        self._persist()

        worker = threading.Thread(
            target=self._worker_transfer,
            args=(task,),
            name=f"transfer-worker-{task_id[:8]}",
            daemon=True,
        )
        worker.start()
        self._notify_update(task)
        return task

    def submit_archive_create(
        self,
        sources: list[str],
        destination_dir: str,
        archive_name: str,
        fmt: str = "zip",
        owner: str = "",
    ) -> TransferTask:
        task_id = str(uuid.uuid4())
        task = TransferTask(
            task_id=task_id,
            action="archive_create",
            sources=sources,
            destination=destination_dir,
            collision_policy="overwrite",
        )
        task.owner = (owner or "").lower()
        with self._lock:
            self._tasks[task_id] = task

        worker = threading.Thread(
            target=self._worker_archive_create,
            args=(task, archive_name, fmt),
            name=f"archive-create-{task_id[:8]}",
            daemon=True,
        )
        worker.start()
        self._notify_update(task)
        return task

    def submit_archive_extract(
        self,
        archive_path: str,
        destination_dir: str,
        owner: str = "",
    ) -> TransferTask:
        task_id = str(uuid.uuid4())
        task = TransferTask(
            task_id=task_id,
            action="archive_extract",
            sources=[archive_path],
            destination=destination_dir,
            collision_policy="merge",
        )
        task.owner = (owner or "").lower()
        with self._lock:
            self._tasks[task_id] = task

        worker = threading.Thread(
            target=self._worker_archive_extract,
            args=(task, archive_path),
            name=f"archive-extract-{task_id[:8]}",
            daemon=True,
        )
        worker.start()
        self._notify_update(task)
        return task

    def submit_work(
        self,
        action: str,
        sources: list[str],
        destination: str,
        owner: str,
        totals: tuple[int, int],
        work: Callable[[TransferTask, TransferProgress], None],
        name: str = "",
    ) -> TransferTask:
        """Runs `work(task, progress)` as a background task with the usual progress, pause and
        cancel (copying files out of a disc image, ADR 0022)."""
        task = TransferTask(task_id=str(uuid.uuid4()), action=action, sources=sources, destination=destination)
        task.owner = (owner or "").lower()
        task.total_files, task.total_bytes = totals
        with self._lock:
            self._tasks[task.id] = task
        threading.Thread(
            target=self._worker_custom, args=(task, work), name=name or f"task-{task.id[:8]}", daemon=True
        ).start()
        self._notify_update(task)
        return task

    def _worker_custom(self, task: TransferTask, work: Callable[[TransferTask, TransferProgress], None]) -> None:
        task.started_at = time.time()
        task.status = TransferTaskStatus.RUNNING
        self._notify_update(task)
        try:
            work(task, _TaskProgress(self, task))
            task.status, task.percent, task.speed_bps, task.eta_seconds = TransferTaskStatus.COMPLETED, 100.0, 0.0, 0.0
        except TransferCancelled:
            task.status = TransferTaskStatus.CANCELLED
        except (OSError, ValueError, RuntimeError) as e:
            logger.error("[TransferManager] %s failed: %s", task.action, e)
            task.status, task.error = TransferTaskStatus.FAILED, said_error(e)
        finally:
            task.completed_at = time.time()
            self._notify_update(task)
            with self._lock:
                if task.id in self._tasks:
                    self._history.append(self._tasks.pop(task.id))

    # -------------------------------------------------------------------------
    # Worker Implementations
    # -------------------------------------------------------------------------

    def _worker_transfer(self, task: TransferTask) -> None:
        task.started_at = time.time()
        task.status = TransferTaskStatus.RUNNING
        task.current_file = "Counting files…"
        self._notify_update(task)
        progress = _TaskProgress(self, task)

        try:
            # 1. Count what will be copied, so the bar and the time left mean something
            from backend.services.remote_guard import is_remote

            for src in task.sources:
                progress.checkpoint()
                if not is_remote(src) and os.path.lexists(src):  # a remote is never walked to count
                    files, size = tree_totals(src)
                    task.total_files += files
                    task.total_bytes += size
            self._notify_update(task)

            # 2. Copy or move with the same rules as the direct transfer
            carried: list[tuple[str, str]] = []
            res = execute_transfer(
                task.sources,
                task.destination,
                task.action,
                task.collision_policy,
                progress=progress,
                target_names=task.target_names or None,
                carried=carried,
                policies=task.policies,
            )
            _tell_moved(carried, task.owner)
            task.result = {k: res.get(k) for k in ("transferred", "skipped", "merged_dirs")}
            errors = res.get("errors") or []
            _keep_all_skipped(task.id, errors)
            task.result["errors"] = errors[:SKIPPED_KEEP]
            task.result["failed"] = len(errors)
            task.processed_files = task.total_files
            task.processed_bytes = task.total_bytes
            task.percent = 100.0
            if errors and not res.get("transferred") and not res.get("skipped"):
                task.status = TransferTaskStatus.FAILED
                task.error = errors[0].get("error") or "Transfer failed"
            else:
                task.status = TransferTaskStatus.COMPLETED
                if errors:
                    task.error = f"{len(errors)} item(s) failed: {errors[0].get('error')}"
        except TransferCancelled:
            task.status = TransferTaskStatus.CANCELLED
        except Exception as e:
            logger.error(f"[TransferManager] Worker error for task {task.id}: {e}")
            task.status = TransferTaskStatus.FAILED
            task.error = said_error(e)
        finally:
            task.speed_bps = 0.0
            task.eta_seconds = 0.0 if task.status == TransferTaskStatus.COMPLETED else None
            task.current_file = ""
            task.completed_at = time.time()
            self._notify_update(task)
            with self._lock:
                if task.id in self._tasks:
                    self._history.append(self._tasks.pop(task.id))
            self._persist()

    def _worker_archive_create(self, task: TransferTask, archive_name: str, fmt: str) -> None:
        speed_tracker = SpeedTracker()
        task.started_at = time.time()
        task.status = TransferTaskStatus.RUNNING
        self._notify_update(task)

        file_list = archive_items(task.sources)
        task.total_files = len(file_list)
        task.total_bytes = sum(f[2] for f in file_list)
        out_path = os.path.join(task.destination, archive_name)
        owned.make_dirs(task.destination)

        try:
            archive: zipfile.ZipFile | tarfile.TarFile
            if fmt == "zip" or archive_name.endswith(".zip"):
                archive = zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED)
            else:  # tar (.tar.gz / .tar)
                mode = "w:gz" if archive_name.endswith(".gz") or fmt == "tar.gz" else "w"
                archive = tarfile.open(out_path, mode)  # noqa: SIM115 - closed by the with below
            with archive:
                for full_p, arc_name, f_size in file_list:
                    if task._cancel_event.is_set():
                        raise InterruptedError("Cancelled")
                    while not task._pause_event.is_set():
                        if task._cancel_event.is_set():
                            raise InterruptedError("Cancelled")
                        time.sleep(0.2)

                    task.current_file = arc_name
                    archive_add(archive, full_p, arc_name)
                    task.processed_files += 1
                    task.processed_bytes += f_size
                    now = time.time()
                    if now - task._last_notify_ts >= 0.25:
                        task.speed_bps = speed_tracker.update(task.processed_bytes)
                        rem = max(0, task.total_bytes - task.processed_bytes)
                        task.eta_seconds = (rem / task.speed_bps) if task.speed_bps > 1024 else None
                        task.percent = min(100.0, (task.processed_bytes / max(1, task.total_bytes)) * 100)
                        task._last_notify_ts = now
                        self._notify_update(task)

            owned.like_folder(out_path)
            task.status = TransferTaskStatus.COMPLETED
            task.percent = 100.0
            task.speed_bps = 0.0
            task.eta_seconds = 0.0
        except InterruptedError:
            task.status = TransferTaskStatus.CANCELLED
            if os.path.exists(out_path):
                with contextlib.suppress(OSError):
                    os.unlink(out_path)
        except Exception as e:
            logger.error(f"[TransferManager] Archive create error: {e}")
            task.status = TransferTaskStatus.FAILED
            task.error = said_error(e)
            if os.path.exists(out_path):
                with contextlib.suppress(OSError):
                    os.unlink(out_path)
        finally:
            task.completed_at = time.time()
            self._notify_update(task)
            with self._lock:
                if task.id in self._tasks:
                    self._history.append(self._tasks.pop(task.id))

    def _worker_archive_extract(self, task: TransferTask, archive_path: str) -> None:
        speed_tracker = SpeedTracker()
        task.started_at = time.time()
        task.status = TransferTaskStatus.RUNNING
        self._notify_update(task)

        try:
            archive_size = os.path.getsize(archive_path)
            dest_dir = os.path.abspath(task.destination)
            owned.make_dirs(dest_dir)
            seen_to: set[str] = set()  # folders the archive made, already given to the destination's people

            if zipfile.is_zipfile(archive_path):
                with zipfile.ZipFile(archive_path, "r") as zf:
                    infolist = zf.infolist()
                    # 1. 3-Tier Zip-Bomb and safety checks
                    if len(infolist) > 100_000:
                        raise ValueError("Archive exceeds maximum entry limit (100,000 files)")
                    total_uncompressed = sum(info.file_size for info in infolist)
                    if total_uncompressed > 50 * 1024 * 1024 * 1024:
                        raise ValueError("Archive exceeds maximum extraction limit (50 GB)")
                    if archive_size > 0 and (total_uncompressed / archive_size) > 100:
                        raise ValueError("Archive exceeds safe compression ratio (> 100:1 potential zip bomb)")

                    # 2. Zip-Slip Path Traversal defense. Real paths: a link already in the
                    # destination (made over the network share) would carry an entry under its
                    # name to wherever it points; zipfile follows it.
                    real_dest = os.path.realpath(dest_dir)
                    for info in infolist:
                        target = os.path.realpath(os.path.join(dest_dir, info.filename))
                        if os.path.commonpath([real_dest, target]) != real_dest:
                            raise ValueError(f"Zip-Slip path traversal attempt detected in: {info.filename}")

                    task.total_files = len(infolist)
                    task.total_bytes = total_uncompressed

                    for info in infolist:
                        if task._cancel_event.is_set():
                            raise InterruptedError("Cancelled")
                        while not task._pause_event.is_set():
                            if task._cancel_event.is_set():
                                raise InterruptedError("Cancelled")
                            time.sleep(0.2)

                        task.current_file = info.filename
                        owned.below(dest_dir, extract_member(zf, info, dest_dir), seen_to)
                        task.processed_files += 1
                        task.processed_bytes += info.file_size
                        now = time.time()
                        if now - task._last_notify_ts >= 0.25:
                            task.speed_bps = speed_tracker.update(task.processed_bytes)
                            rem = max(0, task.total_bytes - task.processed_bytes)
                            task.eta_seconds = (rem / task.speed_bps) if task.speed_bps > 1024 else None
                            task.percent = min(100.0, (task.processed_bytes / max(1, task.total_bytes)) * 100)
                            task._last_notify_ts = now
                            self._notify_update(task)
            else:
                # Tar extraction
                with tarfile.open(archive_path, "r:*") as tf:
                    members = tf.getmembers()
                    if len(members) > 100_000:
                        raise ValueError("Archive exceeds maximum entry limit (100,000 files)")
                    total_uncompressed = sum(m.size for m in members)
                    if total_uncompressed > 50 * 1024 * 1024 * 1024:
                        raise ValueError("Archive exceeds maximum extraction limit (50 GB)")
                    if archive_size > 0 and (total_uncompressed / archive_size) > 100:
                        raise ValueError("Archive exceeds safe compression ratio (> 100:1)")

                    # Check every member before writing anything (SEC-03): no paths,
                    # links or link targets outside dest_dir, no device files.
                    for m in members:
                        target = os.path.abspath(os.path.join(dest_dir, m.name))
                        if os.path.commonpath([dest_dir, target]) != dest_dir:
                            raise ValueError(f"Tar-Slip path traversal attempt detected in: {m.name}")
                        if m.isdev():
                            raise ValueError(f"Device files are not allowed in archives: {m.name}")
                        if m.issym() or m.islnk():
                            if os.path.isabs(m.linkname):
                                raise ValueError(f"Absolute link target not allowed: {m.name}")
                            # A link may point only down into its own folder: one that climbs
                            # (../..) would point anywhere once its folder is moved (OS9-FILESMEDIA-1).
                            base = os.path.dirname(target) if m.issym() else dest_dir
                            link_target = os.path.abspath(os.path.join(base, m.linkname))
                            if os.path.commonpath([base, link_target]) != base:
                                raise ValueError(f"Link pointing out of its own folder: {m.name}")

                    task.total_files = len(members)
                    task.total_bytes = total_uncompressed

                    for m in members:
                        if task._cancel_event.is_set():
                            raise InterruptedError("Cancelled")
                        while not task._pause_event.is_set():
                            if task._cancel_event.is_set():
                                raise InterruptedError("Cancelled")
                            time.sleep(0.2)

                        task.current_file = m.name
                        # "data" filter: re-checks links at write time, drops setuid bits.
                        tf.extract(m, dest_dir, filter="data")
                        owned.below(dest_dir, os.path.join(dest_dir, m.name), seen_to)
                        task.processed_files += 1
                        task.processed_bytes += m.size
                        now = time.time()
                        if now - task._last_notify_ts >= 0.25:
                            task.speed_bps = speed_tracker.update(task.processed_bytes)
                            rem = max(0, task.total_bytes - task.processed_bytes)
                            task.eta_seconds = (rem / task.speed_bps) if task.speed_bps > 1024 else None
                            task.percent = min(100.0, (task.processed_bytes / max(1, task.total_bytes)) * 100)
                            task._last_notify_ts = now
                            self._notify_update(task)

            task.status = TransferTaskStatus.COMPLETED
            task.percent = 100.0
            task.speed_bps = 0.0
            task.eta_seconds = 0.0
        except InterruptedError:
            task.status = TransferTaskStatus.CANCELLED
        except Exception as e:
            logger.error("[TransferManager] Archive extract error: %s", e)
            task.status = TransferTaskStatus.FAILED
            task.error = said_error(e)
        finally:
            task.completed_at = time.time()
            self._notify_update(task)
            with self._lock:
                if task.id in self._tasks:
                    self._history.append(self._tasks.pop(task.id))


# Global singleton instance
transfer_manager = TransferTaskManager()
