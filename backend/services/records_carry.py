"""Going back a version keeps what is true of today's disks: which folders are encrypted, and where each
virtual machine's disk files are.

Going back puts that day's settings in place (data_snapshot.restore_snapshot); the pools stay as they
are today. A few of those settings say what is on the pools, and that day's would be wrong today:

- KEEP: the lists of encrypted folders, of folders being encrypted by copying, and of disk jobs under
  way stay as they are today, whole. With that day's lists a folder encrypted since was taken for a
  plain one: its locked, empty place was shared and written to, and what was read from it while it was
  open was kept outside it.
- a shared folder that was encrypted by copying since got another folder: that day's list of shared
  folders still names the old one, which is not encrypted. It gets today's folder, and never a setting
  Kiboto refuses for an encrypted one (guests, Time Machine, ...: `shared`). A version older than
  encrypted folders gets no share at an encrypted place at all.
- vms.json (`machines`): a machine in both lists keeps today's disk files, discs and the notes about
  them (_DISKS) and what became of it (_RUN); its settings go back. With that day's a machine whose disks
  were moved since did not find them, or started from an old copy. One whose memory is saved in its disk
  stays as it is today, whole: with other hardware that memory could not be loaded. A machine made since
  stays on the list: its disks are on the pool, and the base of a linked copy is removed once no machine
  on the list names it.
- an encrypted folder that was no longer shared since (its encrypted files stay on the pool) is in that
  day's list of shared folders again, so it is on the lists of encrypted ones again too: locked, and
  opened with its password. Else its empty place would be shared as a plain folder.

Any other folder that only one of the two days knows is as that day's settings have it; its files stay.
The copy that undoes going back is today's data and is put back whole (data_snapshot).

Runs as the data folder's owner, while Kiboto is stopped. A version gone back to reads today's lists: a
change of their form has to stay readable for the version before."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_json, read_small_file
from backend.services import encrypted_share_state, release_floor

KEEP = (
    "encrypted_folders.json",  # folders encrypted inside a shared one
    "encrypted_shares.json",
    "encrypted_shares_zfs.json",
    "encrypted_places.json",
    "folder_conversions.json",
    "vm_disk_jobs_under_way.json",
)
VMS = "vms.json"
FIRST_WITH_ENCRYPTED = (2, 1, 6)
SMB, NFS, SCHEDULES = "samba/shares.json", "nfs/exports.json", "snapshot_schedules.json"
_MOST = 32 << 20
# of a machine, as it is today: the files its disks and discs are, what is in them (their size, the system
# set up on them, a memory saved in them) and Kiboto's notes about them. A new field of a machine belongs
# here, in _RUN, or among its settings, which go back (tests/test_keeprec1_disks_today.py asks)
_DISKS = (
    *("disk_path", "disk_format", "disk_size_gb", "disk_base", "linked_clone", "cloned_from", "place_link"),
    *("disk_image_path", "iso_path", "driver_iso_path", "imported_from", "ever_started", "moved_from"),
    *("compact_kept", "reclaim", "place_kept", "replaced_kept", "restore_kept", "cloning", "loadvm_next_start"),
    *("save_left", "template", "template_at", "template_link", "unattend", "windows_setup_user", "cloud_init_user"),
)
# what became of it: whether it runs or starts again, and what Kiboto says about its last run
_RUN = (
    *("state", "start_again", "paused_at", "shutdown_asked_at", "shutdown_waited_seconds", "turn_off_offered"),
    *("started_with", "uptime_seconds", "last_on_at", "last_error", "save_failed", "ip_address", "vnc_port"),
    *("acceleration", "kvm_accelerated", "network_note", "network_fell_back", "more_nics_fell_back"),
    *("shares_fell_back", "usb_notes"),
)
_EXTRA_DISK = ("path", "format", "size_gb")


def kept_files(data_dir: str) -> set[str]:
    """The files of KEEP there are today (whole paths): the restore leaves them alone."""
    return {p for p in (os.path.join(data_dir, k) for k in KEEP) if os.path.isfile(p)}


def _read(path: str) -> Any:
    """None for a file that is not there or can't be read as JSON."""
    try:
        return json.loads(read_small_file(path, _MOST) or b"null")
    except (ValueError, RecursionError):
        return None


def _as_today(then: dict[str, Any], now: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    out = {k: v for k, v in then.items() if k not in fields}
    return {**out, **{k: now[k] for k in fields if k in now}}


def _place(path: Any) -> str:
    """A folder's or file's path as text to compare; "" for what is none."""
    path = str(path or "")
    return os.path.normpath(path) if os.path.isabs(path) and "\0" not in path else ""


def _extra_disks(then: list[Any], now: Any, main: Any) -> list[Any]:
    """That day's extra disks, each with the file it has today: all are looked for by their file first,
    then by their name, then by the file's own name, which a move keeps. No file is there twice."""
    left = [d for d in now if isinstance(d, dict)] if isinstance(now, list) else []
    wanted = {i: d for i, d in enumerate(then) if isinstance(d, dict)}
    found: dict[int, dict[str, Any]] = {}
    for says in (
        lambda x: str(x.get("path") or ""),
        lambda x: str(x.get("name") or ""),
        lambda x: os.path.basename(str(x.get("path") or "")),
    ):
        for i, d in list(wanted.items()):
            same = [x for x in left if says(d) and says(x) == says(d)]
            if len(same) == 1 and sum(says(x) == says(d) for x in wanted.values()) == 1:
                found[i] = same[0]
                left = [x for x in left if x is not same[0]]
        wanted = {i: d for i, d in wanted.items() if i not in found}
    used = {_place(x.get("path")) for x in found.values()} | {_place(main)}
    return [
        _as_today(d, found[i], _EXTRA_DISK) if i in found else d
        for i, d in enumerate(then)
        if i in found or not isinstance(d, dict) or not _place(d.get("path")) or _place(d["path"]) not in used
    ]


def machines(snapshot_dir: str, data_dir: str) -> list[Any] | None:
    """That day's virtual machines, each that is there today too with today's disk files, and the ones
    made since; None when nothing changes or today's list can't be read (that day's goes back as it is)."""
    then, now = _read(os.path.join(snapshot_dir, VMS)), _read(os.path.join(data_dir, VMS))
    if not isinstance(now, list):
        return None
    today = {str(v["id"]): v for v in now if isinstance(v, dict) and v.get("id")}
    out: list[Any] = []
    for vm in then if isinstance(then, list) else []:
        same = today.pop(str(vm.get("id") or ""), None) if isinstance(vm, dict) else None
        if not isinstance(vm, dict):
            out.append(vm)
        elif same is None:  # it is gone: nothing of a run of that day, and no memory loaded into its disk
            gone = {k: v for k, v in vm.items() if k not in (*_RUN, "loadvm_next_start", "save_left")}
            out.append({**gone, **({"state": "stopped"} if "state" in vm else {})})
        elif same.get("loadvm_next_start"):
            out.append(same)
        else:
            new = _as_today(vm, same, (*_DISKS, *_RUN))
            if isinstance(vm.get("secondary_disks"), list):
                disks = _extra_disks(vm["secondary_disks"], same.get("secondary_disks"), new.get("disk_path"))
                new["secondary_disks"] = disks
            out.append(new)
    out += today.values()
    return out if out != then else None


def _encrypted(data_dir: str) -> dict[str, tuple[str, str]]:
    """{its folder: (the shared folder's name, "gocryptfs" or "zfs")} of the shared folders encrypted as
    a whole, by the lists in this data folder or copy of one."""
    whole = _table(data_dir, "encrypted_shares.json", "shares")
    out = {_place(r.get("path")): (name, "gocryptfs") for name, r in whole.items()}
    zfs = _table(data_dir, "encrypted_shares_zfs.json", "folders")
    out |= {_place(p): (str(r.get("share") or r.get("name") or ""), "zfs") for p, r in zfs.items()}
    out.pop("", None)
    return out


def _table(folder: str, file: str, table: str) -> dict[str, dict[str, Any]]:
    doc = _read(os.path.join(folder, file))
    found = doc.get(table) if isinstance(doc, dict) else None
    return {str(k): v for k, v in found.items() if isinstance(v, dict)} if isinstance(found, dict) else {}


def _pool_away(path: str) -> bool:
    """The folder that holds this one is not there, or holds nothing: the place of a pool that is away."""
    try:
        with os.scandir(os.path.dirname(path)) as entries:
            return next(entries, None) is None
    except OSError:
        return True


def _still_locked(path: str, engine: str) -> bool:
    """An encrypted folder that is no longer shared: nothing readable is at its place, and off ZFS its
    encrypted files are beside it. One that holds files is a plain folder today."""
    if engine == "gocryptfs" and not os.path.isfile(encrypted_share_state.box_path(path)):
        return _pool_away(path)
    try:
        with os.scandir(path) as entries:
            return next(entries, None) is None
    except (FileNotFoundError, PermissionError):  # its pool is away, or the locked place is closed
        return True
    except OSError:
        return False


def back_on_the_lists(snapshot_dir: str, data_dir: str) -> None:
    """Before that day's shared folders go in: its encrypted folders that no list of today knows go onto
    today's lists again. Asked twice (going back was cut off), the second time changes nothing."""
    then, now = (
        {
            "gocryptfs": _table(d, "encrypted_shares.json", "shares"),
            "zfs": _table(d, "encrypted_shares_zfs.json", "folders"),
        }
        for d in (snapshot_dir, data_dir)
    )

    def named(engine: str, key: str, r: dict[str, Any]) -> tuple[str, str]:
        name, path = (key, r.get("path")) if engine == "gocryptfs" else (r.get("share") or r.get("name"), key)
        return str(name or ""), os.path.normpath(str(path or ""))

    known = {n for engine, rows in now.items() for key, r in rows.items() for n in named(engine, key, r)}
    new: dict[str, dict[str, Any]] = {"gocryptfs": {}, "zfs": {}}
    paths = set()
    for engine, rows in then.items():
        for key, r in rows.items():
            name, path = named(engine, key, r)
            if {name, path} & known or r.get("making") or not _place(path) or not _still_locked(path, engine):
                continue
            # its key for opening at start was taken away when it was no longer shared
            new[engine][key] = {k: v for k, v in r.items() if k not in ("open_at_start", "opened_in", "closing")}
            known |= {name, path}
            paths.add(path)
    if not paths:
        return
    places = _table(snapshot_dir, "encrypted_places.json", "places")
    for file, table, today, more in (
        (
            "encrypted_places.json",
            "places",
            _table(data_dir, "encrypted_places.json", "places"),
            {p: v for p, v in places.items() if os.path.normpath(p) in paths},
        ),
        ("encrypted_shares.json", "shares", now["gocryptfs"], new["gocryptfs"]),
        ("encrypted_shares_zfs.json", "folders", now["zfs"], new["zfs"]),
    ):
        path = os.path.join(data_dir, file)
        if more and os.path.lexists(path) and not isinstance(_read(path), dict):
            logger.error("[Snapshot] %s can't be read, and is left as it is", file)
        elif more:
            atomic_write_json(path, {"version": 1, table: {**today, **more}})
    logger.warning("[Snapshot] Encrypted folders shared again, locked: %s", ", ".join(sorted(paths)))


def _knows_encrypted(manifest: dict[str, Any]) -> bool:
    """The version the copy is of knows encrypted folders. An older one takes them for plain folders and
    would write into their locked, empty place: there the share keeps the folder it had."""
    said = str(manifest.get("from_release") or manifest.get("from_version") or "")
    return not re.match(r"v?\d+\.\d", said) or release_floor._parsed(said) >= FIRST_WITH_ENCRYPTED


def shared(snapshot_dir: str, data_dir: str, manifest: dict[str, Any]) -> dict[str, Any]:
    """{file: what goes in it} of that day's lists of shared folders and snapshot schedules, where a folder
    is encrypted today. Asked after back_on_the_lists; what it says can go in before or after the rest, and
    asked again with it in place it says the same (going back that was cut off is done again).

    - SMB: the share is at today's folder, without what an encrypted folder is refused (folder_convert.check):
      guests, Time Machine, and off ZFS Previous Versions.
    - NFS asks for no password: who may mount a folder encrypted since is what it is today, or nobody. Off
      ZFS an encrypted folder is never shared over NFS.
    - a snapshot schedule off ZFS would keep only the locked, empty place.
    - a version older than encrypted folders would write into the locked, empty place: no share is there."""
    today = _encrypted(data_dir)
    if not today:
        return {}
    knows, then = _knows_encrypted(manifest), _encrypted(snapshot_dir)
    places = {name: path for path, (name, _engine) in today.items() if name}

    def at(row: dict[str, Any]) -> str:
        """The encrypted folder this row shares: by its folder, else by its name."""
        path = _place(row.get("path"))
        return path if path in today else places.get(str(row.get("name") or ""), "") if knows else ""

    def exported(name: str, path: str) -> dict[str, Any] | None:
        rows = _read(os.path.join(data_dir, NFS))
        rows = [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []
        by_path = [r for r in rows if _place(r.get("path")) == path]
        return next(iter([*by_path, *(r for r in rows if r.get("name") == name)]), None)

    def new(file: str, row: Any) -> Any:
        if not isinstance(row, dict):
            return row
        folder = _place(row.get("path"))
        if any(folder.startswith(path + os.sep) for path in today):
            return None  # nothing inside an encrypted folder is shared by itself
        path = at(row)
        if not path:
            return row
        zfs = today[path][1] == "zfs"
        if not knows or (file == NFS and not zfs):
            return None
        if file == NFS and path not in then:
            row = exported(str(row.get("name") or ""), path)
            return row and {**row, "path": path}
        no = {"guest_ok": False, "timemachine": False, **({} if zfs else {"previous_versions": False})}
        return {**row, **{k: v for k, v in no.items() if k in row}, "path": path}

    out: dict[str, Any] = {}
    for file in (SMB, NFS):
        rows = _read(os.path.join(snapshot_dir, file))
        if isinstance(rows, list):
            now = [r for r in (new(file, row) for row in rows) if r is not None]
            if now != rows:
                out[file] = now
    doc = _read(os.path.join(snapshot_dir, SCHEDULES))
    kept = doc.get("schedules") if isinstance(doc, dict) else None
    if isinstance(kept, dict):
        off = {name for name, engine in today.values() if engine == "gocryptfs"} if knows else set()
        if off & set(kept):
            out[SCHEDULES] = {**doc, "schedules": {k: v for k, v in kept.items() if k not in off}}
    if out:
        logger.warning("[Snapshot] Encrypted folders stay as they are today in %s", ", ".join(out))
    return out
