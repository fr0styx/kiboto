"""The Recycle Bins: one per share (<share>/.RecycleBin) and one per storage root for items at
the top. Each holds files/ with a .trashinfo per item in info/, the layout the File Explorer lists
and restores from; Samba's recycle module puts what is deleted over SMB into files/ too (REL-15).

Deleting in the File Explorer puts items here, and so does replacing an item during a copy, a move
or a snapshot restore (REL-14): an overwrite never destroys the old version.

Auto-empty (REL-15, D9): an item goes 30 days after it was deleted, and the oldest go first when a
bin holds more than 10% of its disk. What was already in a bin when this arrived counts its 30
days from then (the grace start), and the size cap removes none of it before those 30 days end.
Bins are emptied when they are used anyway (a delete into them, the Recycle Bin opened, a
restore) and once a day by sweep(), so a bin only Windows or a Mac fills over SMB empties too; a
bin whose disk is asleep is skipped (NREL-16), so no sleeping disk is woken for it. A small index in
the data folder keeps each bin's size for the Overview.
"""

import contextlib
import errno
import os
import shutil
import stat
import threading
import time
from datetime import UTC, datetime
from typing import Any

from backend import config, owned
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json, root_for

BIN = ".RecycleBin"
KEEP_DAYS = 30  # the household rule's defaults; Files' Settings may choose others (keep_secs, share_cap)
MAX_SHARE_OF_DISK = 0.10
MIN_KEEP_SECS = 86400  # the size rule never takes what was deleted within the last day (SET-05)
SOON_DAYS = 7  # the bin says which items go within this many days
CHECK_EVERY_SECS = 3600
_LOCK = threading.Lock()


def _index_file() -> str:
    return os.path.join(config.DATA_DIR, "recycle_bins.json")


def _index() -> dict[str, Any]:
    data = read_json(_index_file(), {}) or {}
    return data if isinstance(data, dict) else {}


def _save_index(data: dict[str, Any]) -> None:
    try:
        atomic_write_json(_index_file(), data)
    except OSError as err:
        logger.warning(f"[Recycle Bin] Could not save the index: {err}")


def grace_start(now: float | None = None) -> float:
    """When auto-empty arrived here; items deleted before it count their days from then (D9)."""
    with _LOCK:
        data = _index()
        if not data.get("grace_start"):
            data["grace_start"] = now or time.time()
            _save_index(data)
        return float(data["grace_start"])


def _homes() -> str:
    from backend import places

    return os.path.realpath(places.homes_root())


def home_bins() -> list[str]:
    """Each person's own bin, in their private folder (B8): where Samba's recycle module puts what
    they delete over SMB, and what the File Explorer uses inside their folder."""
    homes = _homes()
    try:
        with os.scandir(homes) as it:
            return [
                os.path.join(e.path, BIN) for e in it if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")
            ]
    except OSError:
        return []


SHARES_SUBVOLUME = "@shares"  # btrfs pools keep shares as <pool>/@shares/<share>


def pool_tops() -> list[str]:
    """The tops of the recorded storage pools (from Kiboto's record: no drive is read). A pool's
    shares are its folders, each a filesystem of its own (a ZFS dataset or btrfs subvolume) with
    its own bin, as Samba's recycle module keeps it, not the pool's top (T20-1)."""
    from backend.hardware.pal import pool_registry

    tops = []
    for row in pool_registry.load():
        mount = str(row.get("mountpoint") or "")
        if mount.startswith("/") and not row.get("ejected"):
            tops.append(os.path.realpath(mount))
    return tops


def _share_bin(root: str, parts: list[str], tops: list[str]) -> str | None:
    """The bin of the share `parts` lies in, below the top `root`; the top's own for an item at it."""
    if parts[0] == SHARES_SUBVOLUME and root in tops:
        return os.path.join(root, SHARES_SUBVOLUME, parts[1], BIN) if len(parts) > 2 else None
    return os.path.join(root, parts[0], BIN) if len(parts) > 1 else os.path.join(root, BIN)


def bin_for(path: str) -> str | None:
    """The Recycle Bin for `path`: its share's, or the root's for an item at the top; inside a
    person's private folder, that folder's own (B8: a bin shared by every home sat beside them).
    None outside the storage roots or inside a bin already."""
    real = os.path.realpath(path)
    from backend.services import encrypted_index

    if encrypted_index.in_views(real):
        return encrypted_index.bin_for(real)  # inside the folder, so it stays encrypted (FEAT-13)
    homes = _homes()
    if real.startswith(homes + "/"):
        parts = real[len(homes) :].strip("/").split("/")
        if len(parts) > 1:
            return None if BIN in parts else os.path.join(homes, parts[0], BIN)
    tops = pool_tops()
    root = root_for(real, config.ALLOWED_BROWSE_ROOTS)
    # a pool inside a browse root (/mnt/<pool>) is a top of its own: its folders are the shares
    root = (root_for(real, tops) or root) if root else None
    rel = real[len(root) :].strip("/") if root else ""
    if not root or not rel or BIN in rel.split("/"):
        return None
    return _share_bin(root, rel.split("/"), tops)


def same_disk_bin(path: str) -> str | None:
    """A bin at the top of the filesystem `path` is on, for when its share's bin is on another one:
    a delete is then a rename there, never a copy across disks (NREL-13)."""
    real = os.path.realpath(path)
    try:
        dev = os.lstat(real).st_dev
        top = os.path.dirname(real)
        while top not in ("", os.sep) and os.stat(os.path.dirname(top)).st_dev == dev:
            top = os.path.dirname(top)
    except OSError:
        return None
    if top in ("", os.sep) or os.stat(top).st_dev != dev:
        return None
    return os.path.join(top, BIN)


def bin_by_rename(path: str, original: str | None = None, by: str = "") -> str | None:
    """Moves `path` into its share's bin, or, when that bin is on another filesystem (a dataset,
    subvolume or mount inside the share), into a bin at the top of the path's own: always a rename,
    never a copy across disks (NREL-13, A11-REL-8). Its id in that bin, or None when neither can
    take it. Only for a path in the storage (one with a share's bin)."""
    share = bin_for(path)
    if not share:
        return None
    name = move_to_bin(path, share, original, True, None, by)
    other = None if name else same_disk_bin(path)
    if other and other != share:
        name = move_to_bin(path, other, original, True, None, by)
    return name


def plain_bin(recycle_dir: str) -> bool:
    """The bin, and its files and info folders where they are there, reached through no link. The
    bin sits in its share, where anyone who may write there could leave a link of its name (an NFS
    client can make links): Kiboto would then move deleted items, and empty old ones, wherever it
    led."""
    if any(
        os.path.islink(p) for p in (recycle_dir, os.path.join(recycle_dir, "files"), os.path.join(recycle_dir, "info"))
    ):
        return False
    top = os.path.dirname(recycle_dir.rstrip("/"))
    return os.path.realpath(recycle_dir) == os.path.join(
        os.path.realpath(top), os.path.basename(recycle_dir.rstrip("/"))
    )


def _refuse_linked(recycle_dir: str) -> None:
    if not plain_bin(recycle_dir):
        raise OSError(errno.ELOOP, "The Recycle Bin folder is a link; Kiboto does not follow it", recycle_dir)


def _pool_share_tops() -> list[str]:
    """Where shares' bins are looked for besides the browse roots: each pool's top, and a btrfs
    pool's @shares folder (T20-1)."""
    tops = pool_tops()
    return tops + [os.path.join(t, SHARES_SUBVOLUME) for t in tops]


def all_bins() -> list[str]:
    """Every bin that exists: each root's, each share's, and those the index knows. Where a disk
    sleeps nothing is looked at: only the bins the index already knows are named there (NREL-16)."""
    known = list(_index().get("bins") or {})
    found: list[str] = []

    def add(c: str) -> None:
        if c in found:
            return
        if asleep(c):
            if c in known:
                found.append(c)
        elif os.path.isdir(c) and plain_bin(c):
            found.append(c)

    for root in [*config.ALLOWED_BROWSE_ROOTS, *_pool_share_tops()]:
        candidates = [os.path.join(root, BIN)]
        if not asleep(candidates[0]):
            try:
                with os.scandir(root) as it:
                    candidates += [
                        os.path.join(e.path, BIN)
                        for e in it
                        if e.is_dir(follow_symlinks=False) and not e.name.startswith(".")
                    ]
            except OSError:
                logger.debug(f"[Recycle Bin] {root} unreadable", exc_info=True)
        for c in candidates:
            add(c)
    from backend import places

    if not asleep(os.path.join(places.homes_root(), BIN)):
        for c in home_bins():
            add(c)
    for c in known:
        add(c)
    return found


def asleep(recycle_dir: str) -> bool:
    """True when the disk holding this bin is asleep: it is then neither listed nor emptied, since
    reading it would wake the disk (NREL-16). On a union share any sleeping disk under it counts."""
    try:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(os.path.dirname(recycle_dir)))
    except (ImportError, OSError, ValueError):
        logger.debug("[Recycle Bin] standby check for %s failed", recycle_dir, exc_info=True)
        return False


def known_items(recycle_dir: str) -> int:
    """How many items this bin held when it was last read (from the index: no disk is read)."""
    return int(((_index().get("bins") or {}).get(recycle_dir) or {}).get("items") or 0)


def _slot(files_dir: str, base_name: str, now: float) -> str:
    ts = int(now)
    name, n = f"{ts}_{base_name}", 1
    while os.path.lexists(os.path.join(files_dir, name)):  # two items of one name in one second
        n += 1
        name = f"{ts}-{n}_{base_name}"
    return name


def _size(path: str) -> int:
    if not os.path.isdir(path) or os.path.islink(path):
        try:
            return os.lstat(path).st_size
        except OSError:
            return 0
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                continue
    return total


def _deleted_at(recycle_dir: str, name: str, path: str) -> float:
    info = os.path.join(recycle_dir, "info", f"{name}.trashinfo")
    if os.path.exists(info):
        try:
            with open(info, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("DeletionDate="):
                        stamp = line.split("=", 1)[1].strip().replace("Z", "+00:00")
                        return datetime.fromisoformat(stamp).timestamp()
        except (OSError, ValueError):
            logger.debug(f"[Recycle Bin] {info} unreadable", exc_info=True)
    head = name.split("_", 1)[0].split("-", 1)[0]
    if head.isdigit() and len(head) >= 9:
        return float(head)
    try:
        return os.lstat(path).st_mtime  # Samba's recycle sets it to the deletion time
    except OSError:
        return time.time()


def _folder_id(path: str) -> tuple[int, int] | None:
    """(device, inode) of a folder as it is now, without following a link."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def item_version(st: os.stat_result) -> str:
    """A network client can reuse a stored name, size and mtime for a different file."""
    return f"bin-{st.st_dev:x}-{st.st_ino:x}-{st.st_ctime_ns:x}-{st.st_mtime_ns:x}"


def items(recycle_dir: str) -> list[dict[str, Any]]:
    """What a bin holds: name, path, when it was deleted, size. Nothing for a bin reached through a link.
    Each item keeps which folder it was found in, so _remove() works on that same folder only."""
    out = []
    if not plain_bin(recycle_dir):
        return out
    for folder in (os.path.join(recycle_dir, "files"), recycle_dir):
        folder_id = _folder_id(folder)
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith(".") or (folder == recycle_dir and e.name in ("files", "info")):
                continue
            try:
                version = item_version(e.stat(follow_symlinks=False))
            except OSError:
                continue  # restored or purged since scandir
            out.append(
                {
                    "version": version,
                    "name": e.name,
                    "path": e.path,
                    "deleted_at": _deleted_at(recycle_dir, e.name, e.path),
                    "size": _size(e.path),
                    "folder_id": folder_id,
                }
            )
    return out


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _open_bin_folder(recycle_dir: str, sub: str = "") -> int:
    """A handle on the bin (or its files/info folder), opened one step at a time without following a
    link: a folder swapped for a link after the bin was checked fails to open (OS9-FILESMEDIA-6)."""
    fd = os.open(recycle_dir, _DIR_FLAGS)
    if not sub:
        return fd
    try:
        return os.open(sub, _DIR_FLAGS, dir_fd=fd)
    finally:
        os.close(fd)


def _remove(recycle_dir: str, item: dict[str, Any]) -> None:
    """Removes one item for good, by name inside the very folder items() found it in: a link or another
    folder put in its place since then is refused, and nothing is followed below it."""
    folder = os.path.dirname(item["path"])
    fd = _open_bin_folder(recycle_dir, "files" if folder != recycle_dir.rstrip("/") else "")
    try:
        st = os.fstat(fd)
        if item.get("folder_id") is not None and tuple(item["folder_id"]) != (st.st_dev, st.st_ino):
            raise OSError(errno.ELOOP, "The Recycle Bin folder changed while it was emptied", folder)
        name = item["name"]
        st = os.lstat(name, dir_fd=fd)
        if stat.S_ISDIR(st.st_mode):
            shutil.rmtree(name, dir_fd=fd)  # works on handles, never follows a link inside
        else:
            os.unlink(name, dir_fd=fd)
    finally:
        os.close(fd)
    try:
        info_fd = _open_bin_folder(recycle_dir, "info")
    except OSError:
        return  # no notes folder (deleted over SMB), or one that is a link: left alone
    try:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(f"{item['name']}.trashinfo", dir_fd=info_fd)
    finally:
        os.close(info_fd)


def clear_notes(recycle_dir: str) -> None:
    """Removes every note left in the bin's info folder (of items already gone), through a handle on
    that folder: an info folder that is a link is left alone."""
    try:
        fd = _open_bin_folder(recycle_dir, "info")
    except OSError:
        return
    try:
        for name in os.listdir(fd):
            with contextlib.suppress(IsADirectoryError, PermissionError, FileNotFoundError):
                os.unlink(name, dir_fd=fd)
    finally:
        os.close(fd)


def keep_secs() -> int:
    """How long a bin keeps an item: the household rule in Files' Settings (filesui-c)."""
    from backend.services import files_settings

    try:
        return files_settings.keep_days() * 86400
    except (OSError, ValueError):
        return KEEP_DAYS * 86400


def share_cap(recycle_dir: str) -> int:
    """How many bytes this bin may hold: the household rule's share of its drive."""
    from backend.services import files_settings

    try:
        share = files_settings.max_share()
    except (OSError, ValueError):
        share = MAX_SHARE_OF_DISK
    return int(_disk_bytes(recycle_dir) * share)


def leaving(recycle_dir: str, held: list[dict[str, Any]], now: float | None = None) -> dict[str, float]:
    """When each item of a bin goes for good, as far as it can be known now: the household rule's
    days (30 unless Files' Settings says otherwise) after it was deleted, or sooner where the bin is over its share of the disk (the oldest first, and never
    before an item is a day old). The same two rules auto_empty() applies."""
    now = now or time.time()
    start, keep = grace_start(now), keep_secs()
    out = {i["name"]: max(i["deleted_at"], start) + keep for i in held}
    total, cap = sum(i["size"] for i in held), share_cap(recycle_dir)
    in_grace = now - start <= keep
    for i in sorted(held, key=lambda x: x["deleted_at"]):
        if not cap or total <= cap:
            break
        if in_grace and i["deleted_at"] < start:
            continue
        out[i["name"]] = min(out[i["name"]], max(now, i["deleted_at"] + MIN_KEEP_SECS))
        total -= i["size"]
    return out


def _goes_now(held: list[dict[str, Any]], now: float, start: float, keep: float, cap: int) -> list[dict[str, Any]]:
    """The items auto_empty() takes at its next look under these rules: past `keep`, then the oldest
    while the bin is over `cap` (never one deleted less than a day ago, nor one from before the
    upgrade while its grace lasts)."""
    going = [i for i in held if now - max(i["deleted_at"], start) > keep]
    gone = {id(i) for i in going}
    left = [i for i in held if id(i) not in gone]
    total, in_grace = sum(i["size"] for i in left), now - start <= keep
    for i in sorted(left, key=lambda x: x["deleted_at"]):
        if not cap or total <= cap:
            break
        if (in_grace and i["deleted_at"] < start) or now - i["deleted_at"] < MIN_KEEP_SECS:
            continue
        going.append(i)
        total -= i["size"]
    return going


def leaving_under(keep_days: int, max_percent: int, now: float | None = None) -> dict[str, int]:
    """What would leave the bins for good at their next look with these rules (A11-REL-20), so
    Files' Settings says so before a lower one is saved: items and bytes, from the bins whose
    drives are awake. A sleeping drive is not read (`asleep`: how many bins were not counted)."""
    now = now or time.time()
    start = grace_start(now)
    bins = set(_index().get("bins") or {})
    if not asleep(os.path.join(_homes(), BIN)):
        bins.update(home_bins())
    out = {"items": 0, "bytes": 0, "asleep": 0}
    for recycle_dir in sorted(bins):
        if asleep(recycle_dir):
            out["asleep"] += 1
            continue
        if not os.path.isdir(recycle_dir) or not plain_bin(recycle_dir):
            continue
        cap = int(_disk_bytes(recycle_dir) * max_percent / 100)
        going = _goes_now(items(recycle_dir), now, start, keep_days * 86400, cap)
        out["items"] += len(going)
        out["bytes"] += sum(int(i["size"]) for i in going)
    return out


def too_large_for_bin(path: str, recycle_dir: str, budget_secs: float = 3.0) -> bool:
    """True when `path` alone is more than the bin may hold: it would stay a day and then go at
    the next check. A folder is measured only as far as needed and for at most `budget_secs`;
    when that is not enough to know, the answer is no and the delete goes ahead as before."""
    cap = share_cap(recycle_dir)
    if not cap:
        return False
    if not os.path.isdir(path) or os.path.islink(path):
        try:
            return os.lstat(path).st_size > cap
        except OSError:
            return False
    total, deadline = 0, time.monotonic() + budget_secs
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                continue
            if total > cap:
                return True
        if time.monotonic() > deadline:
            return False
    return False


def _disk_bytes(recycle_dir: str) -> int:
    try:
        st = os.statvfs(recycle_dir)
        return st.f_blocks * st.f_frsize
    except OSError:
        return 0


def ask_empty(recycle_dir: str, when: float) -> None:
    """Remembers that Empty was pressed while this bin's drive slept (A11-QA-3): the drive is not
    woken for it, and the first time it is awake (the bin listed, the daily pass) what the bin held
    at `when` goes. A later Empty moves the mark on, never back."""
    with _LOCK:
        data = _index()
        entry = data.setdefault("bins", {}).setdefault(recycle_dir, {})
        entry["empty_asked"] = max(float(entry.get("empty_asked") or 0), when)
        _save_index(data)


def _empty_asked(recycle_dir: str, held: list[dict[str, Any]], asked: float) -> tuple[int, bool]:
    """Carries out an Empty pressed while the drive slept: every item deleted before it was pressed
    goes; what was deleted since stays. A note's time has whole seconds, so an item from the very
    second Empty was pressed stays too (the safe side). Returns how many went and whether any could
    not go."""
    removed, failed = 0, False
    for i in held:
        if i["deleted_at"] >= int(asked):
            continue
        try:
            _remove(recycle_dir, i)
            removed += 1
            i["gone"] = True
        except OSError as err:
            failed = True
            logger.warning("[Recycle Bin] Could not remove %s: %s", i["path"], err)
    return removed, failed


def auto_empty(recycle_dir: str, now: float | None = None, force: bool = False) -> int:
    """Removes what this bin should no longer keep; returns how many items went. Checked at most
    once an hour per bin, and only because the bin is in use anyway; at once when an Empty pressed
    while its drive slept waits (ask_empty)."""
    now = now or time.time()
    start = grace_start(now)
    with _LOCK:
        data = _index()
        bins = data.setdefault("bins", {})
        entry = bins.get(recycle_dir) or {}
        asked = float(entry.get("empty_asked") or 0)
        if not force and not asked and now - float(entry.get("checked") or 0) < CHECK_EVERY_SECS:
            return 0
    if not force and asleep(recycle_dir):
        return 0  # checked again next time it is used, once its disk is awake
    keep = keep_secs()
    held = items(recycle_dir)
    removed, failed = _empty_asked(recycle_dir, held, asked) if asked else (0, False)
    held = [i for i in held if not i.get("gone")]
    for i in held:
        i["counts_from"] = max(i["deleted_at"], start)
    for i in sorted(held, key=lambda x: x["counts_from"]):
        if now - i["counts_from"] > keep:
            try:
                _remove(recycle_dir, i)
                removed += 1
                i["gone"] = True
            except OSError as err:
                logger.warning(f"[Recycle Bin] Could not remove {i['path']}: {err}")
    left = [i for i in held if not i.get("gone")]
    total, cap = sum(i["size"] for i in left), share_cap(recycle_dir)
    in_grace = now - start <= keep
    for i in sorted(left, key=lambda x: x["deleted_at"]):
        if not cap or total <= cap:
            break
        if in_grace and i["deleted_at"] < start:
            continue  # D9: what was there at the upgrade stays its 30 days
        if now - i["deleted_at"] < MIN_KEEP_SECS:
            # A folder larger than the bin's share used to go at the bin's next check, which could
            # be the delete itself or the moment the bin was opened to restore it. It stays a day.
            continue
        try:
            _remove(recycle_dir, i)
            removed += 1
            total -= i["size"]
        except OSError as err:
            logger.warning(f"[Recycle Bin] Could not remove {i['path']}: {err}")
    with _LOCK:
        data = _index()
        bins = data.setdefault("bins", {})
        # an Empty asked meanwhile, or one that could not finish, waits for the next time
        later = float((bins.get(recycle_dir) or {}).get("empty_asked") or 0)
        bins[recycle_dir] = {
            "bytes": total,
            "items": len([i for i in left if os.path.lexists(i["path"])]),
            "checked": now,
        }
        if later > asked or (failed and asked):
            bins[recycle_dir]["empty_asked"] = later
        _save_index(data)
    if removed:
        logger.info("[Recycle Bin] Emptied %s item(s) from %s", removed, recycle_dir)
    return removed


def sweep(share_folders: list[str] | None = None) -> int:
    """The daily pass (E5): every bin the index knows and each share's own bin, emptied as when it
    is used. Whether its disk is asleep is asked before anything on it is read, so a sleeping disk
    is never woken; it is emptied on a later day. Not while the ransomware guard has frozen writes:
    what was deleted in an attack may be the only good copy. Returns how many items went."""
    from backend.services.ransomware_guard import frozen_on_disk

    if frozen_on_disk():
        logger.warning("[Recycle Bin] writes are frozen: the bins are not emptied")
        return 0
    bins = set(_index().get("bins") or {})
    bins.update(os.path.join(folder, BIN) for folder in share_folders or [] if folder)
    # what people delete over SMB in their own folders (B8); the homes folder is listed only once its
    # drive is known not to sleep, as the bins above are (B3-13: it was read first)
    if not asleep(os.path.join(_homes(), BIN)):
        bins.update(home_bins())
    removed = 0
    for recycle_dir in sorted(bins):
        if asleep(recycle_dir):
            continue
        try:
            if os.path.isdir(recycle_dir) and plain_bin(recycle_dir):
                removed += auto_empty(recycle_dir)
        except OSError:
            logger.debug("[Recycle Bin] sweep of %s failed", recycle_dir, exc_info=True)
    return removed


def item_id(recycle_dir: str, name: str) -> str:
    """How the File Explorer names an item: "<share>::<name>" in a share's bin, the name in a
    root's bin (as before per-share bins)."""
    parent = os.path.dirname(recycle_dir)
    if parent in [os.path.realpath(r) for r in config.ALLOWED_BROWSE_ROOTS] or parent in config.ALLOWED_BROWSE_ROOTS:
        return name
    return f"{os.path.basename(parent)}::{name}"


def locate(ident: str, expected_path: str | None = None) -> tuple[str, str] | None:
    """Return only an unambiguous match. Different roots can have shares with the same name."""
    share, _, name = ident.rpartition("::")
    if not name or "/" in name or name in (".", ".."):
        return None
    match = None
    for b in all_bins():
        if share and os.path.basename(os.path.dirname(b)) != share:
            continue
        if not share and item_id(b, name) != name:
            continue
        if asleep(b):
            continue  # its items are not listed, and looking for one would wake the drive (NREL-16)
        in_files = os.path.lexists(os.path.join(b, "files", name))
        loose = name not in ("files", "info") and os.path.lexists(os.path.join(b, name))
        if in_files or loose:
            # Only compare with paths derived from known bins. Never access a caller-supplied path.
            path = os.path.join(b, "files", name) if in_files else os.path.join(b, name)
            if expected_path is not None and expected_path != path:
                continue
            if match is not None or (in_files and loose):
                return None  # never guess which copy to restore or permanently remove
            match = b, name
    return match


BY_LINE = "X-Kiboto-DeletedBy="  # who deleted it: Kiboto's own line in the note (bincv-a)


def note_of(recycle_dir: str, name: str) -> tuple[str, str]:
    """(where the item was, who deleted it) from its note; ("", "") for an item with no note, as one
    deleted over the network (Samba's recycle module writes none) has."""
    info = os.path.join(recycle_dir, "info", f"{name}.trashinfo")
    path, by = "", ""
    try:
        with open(info, encoding="utf-8") as f:
            for line in f:
                if line.startswith("Path="):
                    path = line.split("=", 1)[1].strip()
                elif line.startswith(BY_LINE):
                    by = line[len(BY_LINE) :].strip()
    except OSError:
        return "", ""
    return path, by


def original_path(recycle_dir: str, name: str) -> str:
    return note_of(recycle_dir, name)[0]


def total_bytes() -> int:
    """What every bin held when it was last used (from the index: no disk is read)."""
    return sum(int(b.get("bytes") or 0) for b in (_index().get("bins") or {}).values())


def move_to_bin(
    path: str,
    recycle_dir: str | None = None,
    original: str | None = None,
    rename_only: bool = False,
    name: str | None = None,
    by: str = "",
) -> str | None:
    """Moves `path` into a Recycle Bin and returns its id there. None when there is no bin for it,
    or (rename_only) when it is on another filesystem than the bin and would have to be copied.
    `name` asks for that entry name (a photo's sidecar beside its photo); None when it is taken.
    `by` is the account that deleted it, kept in the note for the bin's "Deleted by"."""
    recycle_dir = recycle_dir or bin_for(path)
    if not recycle_dir:
        return None
    files_dir, info_dir = os.path.join(recycle_dir, "files"), os.path.join(recycle_dir, "info")
    _refuse_linked(recycle_dir)
    owned.make_dirs(files_dir)  # like the shared folder: the file server puts what it deletes there too
    owned.make_dirs(info_dir)
    if name is not None and (os.sep in name or os.path.lexists(os.path.join(files_dir, name))):
        return None
    name = name or _slot(files_dir, os.path.basename(path.rstrip("/")), time.time())
    info = os.path.join(info_dir, f"{name}.trashinfo")
    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        # only Kiboto reads it: it names the deleted item and where it was (a person's private file
        # too), so it is not left for every account on the machine to read
        fd = os.open(info, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            who = "".join(c for c in by if c.isprintable())  # one line: an account name only
            f.write(f"[Trash Info]\nPath={original or path}\nDeletionDate={stamp}\n")
            if who:
                f.write(f"{BY_LINE}{who}\n")
    except OSError as err:
        logger.warning(f"[Recycle Bin] Could not write {info}: {err}")
    dest = os.path.join(files_dir, name)
    try:
        _refuse_linked(recycle_dir)  # once more, now that its folders are there
        if rename_only:
            os.rename(path, dest)
        else:
            shutil.move(path, dest)
    except OSError:
        if os.path.exists(info):
            os.unlink(info)
        if rename_only and os.path.lexists(path):
            logger.info("[Recycle Bin] %s is on another filesystem than %s", path, recycle_dir)
            return None
        raise
    try:
        auto_empty(recycle_dir)
    except Exception:
        logger.debug("[Recycle Bin] auto-empty skipped", exc_info=True)
    return name
