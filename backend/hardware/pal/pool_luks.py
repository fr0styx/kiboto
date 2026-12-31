"""LUKS2 under btrfs and ext4 pools (B16), keyed like an encrypted ZFS pool.

Each drive of the pool is a LUKS2 container opened as /dev/mapper/kb-<pool>-<n>; btrfs or ext4 is
made on those. The key is the pool's 120-bit recovery key (pool_encryption), fed on stdin without
a line end, so on any Linux `cryptsetup open /dev/sdX name` and typing the recovery key opens a
drive. With automatic unlock on, the key is sealed to the machine as for ZFS, and the drives are
opened at start before the pool is mounted. The record keeps each container's LUKS UUID, so the
drives are found again whatever their names.

While a failing drive n is copied onto a spare (ADR 0018), the record also names the spare's
container (`luks_copy`): it is opened beside the failing drive as /dev/mapper/kb-<pool>-<n>-copy,
at start and at Unlock, so btrfs finds both and goes on copying. After the copy the spare takes
place n in the list and opens as kb-<pool>-<n> from the next start; until then a place counts as
open under either name.

Everything here runs as root (the host door on Kiboto OS)."""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import shutil
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.hardware.pal import pool_rules

MAPPER_DIR = "/dev/mapper"
BY_UUID = "/dev/disk/by-uuid"
RUN_DIR = "/run/kiboto"
_UUID = re.compile(r"^[0-9a-fA-F-]{36}$")
SURVIVES_A_DRIVE = ("raid1", "raid1c3", "raid1c4", "raid10")  # as pool_registry.BTRFS_SURVIVES_A_DRIVE
Run = Callable[..., tuple[int, str, str]]


def available() -> bool:
    return bool(shutil.which("cryptsetup"))


def mapper_name(pool: str, n: int) -> str:
    pool_rules.pool_id(pool)
    return f"kb-{pool}-{int(n)}"


def mapped(pool: str, n: int) -> str:
    return os.path.join(MAPPER_DIR, mapper_name(pool, n))


def copy_name(pool: str, n: int) -> str:
    """The second mapping of place n: the spare a failing drive is copied onto (ADR 0018). It never
    meets a place's own name, which ends in its number."""
    return f"{mapper_name(pool, n)}-copy"


def copy_mapped(pool: str, n: int) -> str:
    return os.path.join(MAPPER_DIR, copy_name(pool, n))


def copy_of(row: dict[str, Any]) -> dict[str, Any] | None:
    """The spare being filled in place of one drive, as the record names it, checked (it reaches
    commands run as root); None when there is none. ValueError for one Kiboto did not write."""
    found = row.get("luks_copy")
    if found is None:
        return None
    ids = uuids(row)
    slot = found.get("slot") if isinstance(found, dict) else None
    if (
        not isinstance(slot, int)
        or isinstance(slot, bool)
        or not 0 <= slot < len(ids)
        or not isinstance(found.get("uuid"), str)
        or not _UUID.fullmatch(found["uuid"])
        or found["uuid"] in ids
    ):
        raise ValueError("The pool's record of the drive it copies is not one Kiboto wrote.")
    return found


def _slot_open(row: dict[str, Any], n: int) -> bool:
    """Place n is open: under its own name, or, once a copy took the place, under the spare's
    mapping until the next start (while the copy runs that mapping is the spare, not place n)."""
    copy = copy_of(row)
    if os.path.exists(mapped(row["name"], n)):
        return True
    return not (copy and copy["slot"] == n) and os.path.exists(copy_mapped(row["name"], n))


def uuids(row: dict[str, Any]) -> list[str]:
    """The record's LUKS UUIDs, checked (they reach commands run as root)."""
    found = row.get("luks") or []
    if not isinstance(found, list) or not all(isinstance(u, str) and _UUID.fullmatch(u) for u in found):
        raise ValueError("The pool's record of its encrypted drives is not one Kiboto wrote.")
    return found


def is_open(row: dict[str, Any]) -> bool:
    """Every drive here is open (a drive that is gone counts as neither: a mirror opens without it)."""
    away = refused(row)
    present = [n for n, u in enumerate(uuids(row)) if u not in away and os.path.exists(os.path.join(BY_UUID, u))]
    copy = copy_of(row)
    if copy and os.path.exists(os.path.join(BY_UUID, copy["uuid"])):  # a spare being filled: open too
        if not os.path.exists(copy_mapped(row["name"], copy["slot"])):
            return False
    return bool(present) and all(_slot_open(row, n) for n in present)


def devices(row: dict[str, Any]) -> list[str]:
    """The drives that hold the pool's containers now, found by their LUKS UUIDs (never by the names
    the record kept, which may belong to other drives today)."""
    return [os.path.realpath(os.path.join(BY_UUID, u)) for u in uuids(row) if os.path.exists(os.path.join(BY_UUID, u))]


def _fail(what: str, code: int, out: str, err: str) -> None:
    if code != 0:
        raise RuntimeError(f"{what} failed ({code}): {(err or out or 'no output')[:300]}")


def format_drives(pool: str, disks: list[str], key: str, do: Run) -> tuple[list[str], list[str]]:
    """Makes each drive a LUKS2 container keyed by `key` and opens it. Returns the opened devices
    and their LUKS UUIDs. A failure closes what was opened."""
    if not available():
        raise ValueError("cryptsetup is not installed, so this pool can't be encrypted here.")
    devices, ids = [], []
    try:
        for n, disk in enumerate(disks):
            _fail(
                "cryptsetup luksFormat",
                *do(["cryptsetup", "luksFormat", "--type", "luks2", "--batch-mode", "--key-file=-", disk], feed=key),
            )
            code, out, err = do(["cryptsetup", "luksUUID", disk])
            _fail("cryptsetup luksUUID", code, out, err)
            ids.append(out.strip())
            _fail("cryptsetup open", *do(["cryptsetup", "open", "--key-file=-", disk, mapper_name(pool, n)], feed=key))
            devices.append(mapped(pool, n))
    except (RuntimeError, ValueError):
        for n in range(len(devices)):
            do(["cryptsetup", "close", mapper_name(pool, n)])
        raise
    return devices, ids


def check_key(row: dict[str, Any], key: str, do: Run) -> bool:
    """Whether `key` opens the pool's first currently present drive (nothing is opened)."""
    present, _, spare = _present_targets(row)
    targets = [*present, *([spare] if spare else [])]
    if not targets:
        return False
    code, _, _ = do(
        ["cryptsetup", "open", "--test-passphrase", "--key-file=-", os.path.join(BY_UUID, targets[0])], feed=key
    )
    return code == 0


def _refused_path(pool: str) -> str:
    pool_rules.pool_id(pool)
    return os.path.join(RUN_DIR, f"kb-{pool}.refused")


def refused(row: dict[str, Any]) -> set[str]:
    """The drives that refused the key at this start (open_all), counted as gone until a restart."""
    try:
        with open(_refused_path(row["name"]), encoding="utf-8") as f:
            return {u for u in f.read().split() if _UUID.fullmatch(u)}
    except (OSError, ValueError):
        return set()


def _note_refused(row: dict[str, Any], ids: list[str]) -> None:
    path = _refused_path(row["name"])
    if not ids:
        with contextlib.suppress(OSError):
            os.remove(path)
        return
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(ids) + "\n")


def _may_skip(row: dict[str, Any], away: int, opened: int) -> bool:
    """A mirror opens without one drive: also without one that refuses the key (a drive replaced
    while a new key waited kept the old one, OS9-STORAGE-3), so the pool mounts degraded."""
    return row.get("fs_type") == "btrfs" and row.get("profile") in SURVIVES_A_DRIVE and away <= 1 and opened > 0


def open_all(row: dict[str, Any], key: str, do: Run) -> list[str]:
    """Opens each drive that is here and not open yet; a drive that is gone is left out, so a mirror
    still opens without it, and so is one drive of a mirror that refuses the key (returned, and
    counted as gone until a restart). Raises ValueError for a key that does not fit."""
    ids = uuids(row)
    present, opened, said_no = 0, 0, []
    for n, u in enumerate(ids):
        if not os.path.exists(os.path.join(BY_UUID, u)):
            continue
        present += 1
        try:
            if not _slot_open(row, n):
                _open_one(u, mapper_name(row["name"], n), key, do)
            opened += 1
        except ValueError:
            said_no.append(u)
    if not present:
        raise RuntimeError("None of the pool's drives is here.")
    if said_no and not _may_skip(row, len(ids) - present + len(said_no), opened):
        raise ValueError("That recovery key did not unlock this pool.")
    _note_refused(row, said_no)
    if said_no:
        logger.warning("[Storage] Pool %s: a drive refused the key, so the pool opens without it", row["name"])
    copy = copy_of(row)  # a spare being filled: btrfs needs it to mount and to go on copying
    if copy and os.path.exists(os.path.join(BY_UUID, copy["uuid"])):
        if not os.path.exists(copy_mapped(row["name"], copy["slot"])):
            _open_one(copy["uuid"], copy_name(row["name"], copy["slot"]), key, do)
    return said_no


def _open_one(uuid: str, name: str, key: str, do: Run) -> None:
    code, out, err = do(["cryptsetup", "open", "--key-file=-", os.path.join(BY_UUID, uuid), name], feed=key)
    if code == 2 or "No key available" in (err or out):
        raise ValueError("That recovery key did not unlock this pool.")
    _fail("cryptsetup open", code, out, err)


def close_all(row: dict[str, Any], do: Run) -> None:
    for n in range(len(uuids(row))):
        for name in (mapper_name(row["name"], n), copy_name(row["name"], n)):
            if os.path.exists(os.path.join(MAPPER_DIR, name)):
                _fail("cryptsetup close", *do(["cryptsetup", "close", name]))


def _present_targets(row: dict[str, Any]) -> tuple[list[str], list[str], str | None]:
    """Splits a pool's LUKS member UUIDs into (present, missing) plus any present active spare
    (`luks_copy`) UUID so degraded mirrors and in-progress replacements rotate cleanly."""
    present: list[str] = []
    missing: list[str] = []
    for u in uuids(row):
        if os.path.exists(os.path.join(BY_UUID, u)):
            present.append(u)
        else:
            missing.append(u)
    copy = copy_of(row)
    spare_uuid: str | None = None
    if copy and os.path.exists(os.path.join(BY_UUID, copy["uuid"])):
        spare_uuid = str(copy["uuid"])
    return present, missing, spare_uuid


def remove_key(row: dict[str, Any], old: str, do: Run) -> None:
    """Takes `old` off every currently present drive (and active spare); run only once the new
    key is added and kept. Missing drives in a degraded mirror are skipped with a warning."""
    present, missing, spare = _present_targets(row)
    targets = [*present, *([spare] if spare else [])]
    if not targets:
        raise RuntimeError("None of the pool's drives is here.")
    for u in targets:
        dev = os.path.join(BY_UUID, u)
        _fail("cryptsetup luksRemoveKey", *do(["cryptsetup", "luksRemoveKey", "--key-file=-", dev], feed=old))
    if missing:
        logger.warning(
            "[Storage] Pool %s: skipped removing old key on %d missing drive(s): %s",
            row.get("name", ""),
            len(missing),
            ", ".join(missing),
        )


def change_key(row: dict[str, Any], old: str, new: str, do: Run, remove_old: bool = True) -> dict[str, Any]:
    """Rotates `old` -> `new` across every currently present member drive plus any active
    `luks_copy` spare container. Missing drives on a degraded mirror are skipped and reported
    rather than aborting the whole rotation. The new key is added to all present targets before
    removing the old key, and rolled back on partial failure."""
    present, missing, spare = _present_targets(row)
    targets = [*present, *([spare] if spare else [])]
    if not targets:
        raise RuntimeError("None of the pool's drives is here.")
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    path = os.path.join(RUN_DIR, f"newkey-{secrets.token_hex(8)}")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new)
        added: list[str] = []
        try:
            for u in targets:
                dev = os.path.join(BY_UUID, u)
                _fail("cryptsetup luksAddKey", *do(["cryptsetup", "luksAddKey", "--key-file=-", dev, path], feed=old))
                added.append(dev)
        except (RuntimeError, ValueError, OSError):
            for done_dev in added:
                with contextlib.suppress(RuntimeError, OSError):
                    do(["cryptsetup", "luksRemoveKey", "--key-file=-", done_dev], feed=new)
            raise
        if remove_old:
            for dev in added:
                _fail("cryptsetup luksRemoveKey", *do(["cryptsetup", "luksRemoveKey", "--key-file=-", dev], feed=old))
        if missing:
            logger.warning(
                "[Storage] Pool %s: rotated key on %d present drive(s); skipped %d missing drive(s): %s",
                row.get("name", ""),
                len(targets),
                len(missing),
                ", ".join(missing),
            )
        return {
            "updated": list(targets),
            "skipped": list(missing),
            "spare_updated": spare is not None,
        }
    finally:
        with contextlib.suppress(OSError):
            os.remove(path)
