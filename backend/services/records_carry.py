"""Going back a version keeps what is true of today's disks: which shared folders are encrypted, and
where each virtual machine's disk files are.

Going back puts that day's settings in place (data_snapshot.restore_snapshot); the pools stay as they
are today. A few of those settings say what is on the pools, and that day's would be wrong today:

- KEEP: the lists of encrypted shared folders, of folders being encrypted by copying, and of disk
  jobs under way stay as they are today, whole. With that day's lists a folder encrypted since was
  taken for a plain one: its locked, empty place was shared and written to, and what was read from it
  while it was open was kept outside it.
- a shared folder that was encrypted by copying since got another folder: that day's list of shared
  folders still names the old one, which is not encrypted. It gets today's folder, unless the version
  gone back to is older than encrypted folders.
- vms.json: a machine in both lists keeps today's disk files, discs and the notes about them (_DISKS);
  everything else about it goes back. With that day's a machine whose disks were moved since did not
  find them, or started from an old copy.

- an encrypted folder that was no longer shared since (its encrypted files stay on the pool) is in that
  day's list of shared folders again, so it is on the lists of encrypted ones again too: locked, and
  opened with its password. Else its empty place would be shared as a plain folder.

Any other folder or machine that only one of the two days knows is as that day's settings have it; its
files stay. The copy that undoes going back is today's data and is put back whole (data_snapshot).

Runs as the data folder's owner, while Kiboto is stopped."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from backend.config import logger
from backend.fsutil import atomic_write_json, read_small_file
from backend.services import encrypted_share_state, release_floor

KEEP = (
    "encrypted_shares.json",
    "encrypted_shares_zfs.json",
    "encrypted_places.json",
    "folder_conversions.json",
    "vm_disk_jobs_under_way.json",
)
VMS = "vms.json"
FIRST_WITH_ENCRYPTED = (2, 1, 6)
_SHARED = ("samba/shares.json", "nfs/exports.json")  # lists of {"name", "path", ...}
_MOST = 32 << 20
# of a machine: the files its disks and discs are, what they are written as, and Kiboto's notes about them
_DISKS = (
    *("disk_path", "disk_format", "disk_base", "linked_clone", "disk_image_path", "iso_path", "driver_iso_path"),
    *("ever_started", "moved_from", "compact_kept", "place_kept", "place_link", "replaced_kept", "restore_kept"),
)
_EXTRA_DISK = ("path", "format")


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


def _extra_disks(then: list[Any], now: list[Any]) -> list[Any]:
    """That day's extra disks, each with the file it has today: known by its file, else by its name,
    else by the file's own name, which a move keeps."""
    left = [d for d in now if isinstance(d, dict)]

    def today(d: dict[str, Any]) -> dict[str, Any] | None:
        for says in (
            lambda x: str(x.get("path") or ""),
            lambda x: str(x.get("name") or ""),
            lambda x: os.path.basename(str(x.get("path") or "")),
        ):
            same = [x for x in left if says(d) and says(x) == says(d)]
            if len(same) == 1:
                left.remove(same[0])
                return same[0]
        return None

    out = []
    for d in then:
        found = today(d) if isinstance(d, dict) else None
        out.append(_as_today(d, found, _EXTRA_DISK) if found else d)
    return out


def machines(snapshot_dir: str, data_dir: str) -> list[Any] | None:
    """That day's virtual machines, each that is there today too with today's disk files; None when
    nothing changes or one of the lists can't be read (that day's then goes back as it is)."""
    then, now = _read(os.path.join(snapshot_dir, VMS)), _read(os.path.join(data_dir, VMS))
    if not isinstance(then, list) or not isinstance(now, list):
        return None
    today = {str(v["id"]): v for v in now if isinstance(v, dict) and v.get("id")}
    out: list[Any] = []
    for vm in then:
        same = today.get(str(vm.get("id") or "")) if isinstance(vm, dict) else None
        if same is None:
            out.append(vm)
            continue
        new = _as_today(vm, same, _DISKS)
        if isinstance(vm.get("secondary_disks"), list):
            new["secondary_disks"] = _extra_disks(vm["secondary_disks"], same.get("secondary_disks") or [])
        out.append(new)
    return out if out != then else None


def _encrypted(data_dir: str) -> dict[str, dict[str, Any]]:
    """{shared folder's name: how it is shared} of the ones encrypted today: its folder, and off ZFS no
    Previous Versions (encrypted_share_state.NO_SNAPSHOTS)."""
    out: dict[str, dict[str, Any]] = {}
    whole = _read(os.path.join(data_dir, "encrypted_shares.json"))
    shares = whole.get("shares") if isinstance(whole, dict) else None
    for name, r in (shares if isinstance(shares, dict) else {}).items():
        if isinstance(r, dict) and os.path.isabs(str(r.get("path") or "")):
            out[str(name)] = {"path": str(r["path"]), "previous_versions": False}
    zfs = _read(os.path.join(data_dir, "encrypted_shares_zfs.json"))
    folders = zfs.get("folders") if isinstance(zfs, dict) else None
    for path, r in (folders if isinstance(folders, dict) else {}).items():
        if isinstance(r, dict) and os.path.isabs(str(path)):
            out[str(r.get("share") or r.get("name") or "")] = {"path": str(path)}
    return out


def _table(folder: str, file: str, table: str) -> dict[str, dict[str, Any]]:
    doc = _read(os.path.join(folder, file))
    found = doc.get(table) if isinstance(doc, dict) else None
    return {str(k): v for k, v in found.items() if isinstance(v, dict)} if isinstance(found, dict) else {}


def _still_locked(path: str, engine: str) -> bool:
    """An encrypted folder that is no longer shared: nothing readable is at its place, and off ZFS its
    encrypted files are beside it. One that holds files is a plain folder today."""
    if engine == "gocryptfs" and not os.path.isfile(encrypted_share_state.box_path(path)):
        return False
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
            if {name, path} & known or r.get("making") or not os.path.isabs(path) or not _still_locked(path, engine):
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
        if more:
            atomic_write_json(os.path.join(data_dir, file), {"version": 1, table: {**today, **more}})
    logger.warning("[Snapshot] Encrypted folders shared again, locked: %s", ", ".join(sorted(paths)))


def _knows_encrypted(manifest: dict[str, Any]) -> bool:
    """The version the copy is of knows encrypted folders. An older one takes them for plain folders and
    would write into their locked, empty place: there the share keeps the folder it had."""
    said = str(manifest.get("from_release") or manifest.get("from_version") or "")
    return not re.match(r"v?\d+\.\d", said) or release_floor._parsed(said) >= FIRST_WITH_ENCRYPTED


def share_the_encrypted_ones(data_dir: str, manifest: dict[str, Any]) -> None:
    """After that day's lists of shared folders went in: one that is encrypted today points at its
    encrypted folder, not at the one it had before."""
    encrypted = _encrypted(data_dir) if _knows_encrypted(manifest) else {}
    for file in _SHARED if encrypted else ():
        path = os.path.join(data_dir, *file.split("/"))
        rows = _read(path)
        if not isinstance(rows, list):
            continue
        changed = []
        for row in rows:
            now = encrypted.get(str(row.get("name") or "")) if isinstance(row, dict) else None
            if now and os.path.normpath(str(row.get("path") or "")) != os.path.normpath(now["path"]):
                row.update({k: v for k, v in now.items() if k in row or k == "path"})
                changed.append(str(row["name"]))
        if changed:
            atomic_write_json(path, rows, indent=2)
            logger.warning("[Snapshot] Encrypted since that day, shared as they are today: %s", ", ".join(changed))
