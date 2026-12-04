"""Copying a failing drive of a btrfs pool on LUKS drives onto a spare (ADR 0018, "Pools on
LUKS-encrypted drives"): root's part, run in the host door inside the copy's own operations.

The spare is made a new LUKS2 container with the pool's key and opened beside the failing drive,
which stays open in its place: /dev/mapper/kb-<pool>-<n>-copy next to kb-<pool>-<n>. btrfs then
copies onto it as on an unencrypted pool (`btrfs replace start -r`).

The pool's record (storage/pools.json, what the next start opens) names the spare as `luks_copy`
before anything is written on it, and keeps the old drive in its place until the copy is verified:
a start in the middle opens both, and btrfs goes on copying. Once the copy is verified the spare
takes the old drive's place in one atomic write and the old drive is closed; a copy that stopped is
rolled back (the spare closed and wiped, the note removed). Either end is idempotent, so a stop in
between is finished at the next look.

The key is the one the machine keeps for the pool (automatic unlock): it is fed to cryptsetup on
stdin only, never logged, put in an argument or written anywhere. A pool whose key the machine does
not keep is not copied this way (`needs_key`)."""

import contextlib
import os
import time
import uuid
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.hardware.pal import drive_replace, pool_encryption, pool_keybox, pool_luks, pool_registry
from backend.hardware.pal import pool_key_rotation as rot
from backend.hardware.pal.drive_replace import ReplaceError, Run

READABLE = {"ONLINE", "DEGRADED"}
NOT_ENDED = {"ended": False, "joined": False, "old_out": False}
Refuse = Callable[[str], ReplaceError]  # refusal key -> the error with its sentence (spare_copy.refuse)


def refusal(pool: Any) -> str:
    """Why this encrypted pool is not copied to a spare now, "" when it may be: the machine keeps no
    key for it, a new key waits to be confirmed, or an earlier copy is not settled yet. Only reads."""
    if not pool_encryption.has_saved_key(pool.id):
        return "needs_key"
    if rot.read(pool_encryption.KEY_DIR, pool.id) is not None:
        return "busy_key"
    row = pool_registry.find(pool.id) or {}
    return "busy_rebuild" if row.get("luks_copy") is not None else ""


def _by_uuid(u: str) -> str:
    return os.path.join(pool_luks.BY_UUID, u)


def slot_of(pool: Any, row: dict[str, Any], member: dict[str, Any], run: Run, refuse: Refuse) -> int:
    """The failing drive's place in the record: the container whose drive has its serial, opened as
    that place and named by btrfs as the member being copied."""
    info = drive_replace.drive_info(run)
    want = str(member.get("serial") or "").upper()
    for n, u in enumerate(pool_luks.uuids(row)):
        disk = info.get(os.path.realpath(_by_uuid(u))) or {}
        if want and str(disk.get("serial") or "").upper() == want:
            if os.path.realpath(pool_luks.mapped(pool.id, n)) != os.path.realpath(str(member.get("label") or "")):
                raise refuse("no_member")
            return n
    raise refuse("no_member")


def _key(pool: Any, opens: str, run: Run, refuse: Refuse) -> str:
    """The machine's key for the pool, once it is seen to open the failing drive's container."""
    try:
        key = pool_encryption.unseal_key(pool.id, run)
    except (OSError, ValueError, RuntimeError):
        logger.warning("[SpareCopy] The saved key of %s could not be opened", pool.id)
        raise refuse("needs_key") from None
    code, _, _ = run(["cryptsetup", "open", "--test-passphrase", "--key-file=-", _by_uuid(opens)], feed=key)
    if code != 0:
        raise refuse("needs_key")
    return key


def _must(done: tuple[int, str, str], what: str) -> None:
    code, out, err = done
    if code != 0:
        raise ReplaceError("failed", f"{what}: {(err or out or 'no output').strip()[:200]}")


def start(pool: Any, member: dict[str, Any], drive: dict[str, Any], run: Run, refuse: Refuse) -> dict[str, Any]:
    """Encrypts the spare with the pool's key, opens it beside the failing drive and starts the
    copy. The record names the spare first; anything that fails after is undone. `refuse` words a
    refusal (spare_copy.refuse)."""
    why = refusal(pool)
    if why:
        raise refuse(why)
    row = pool_registry.find(pool.id) or {}
    n = slot_of(pool, row, member, run, refuse)
    old = pool_luks.uuids(row)[n]
    key = _key(pool, old, run, refuse)
    if os.path.exists(pool_luks.copy_mapped(pool.id, n)):
        raise refuse("busy_rebuild")  # a spare is open in that place already
    # "at": when, so Kiboto takes up a copy whose start's answer was lost only once this has ended
    copy = {"slot": n, "uuid": str(uuid.uuid4()), "old": old, "spare": str(drive.get("serial") or "")}
    copy["at"] = int(time.time())
    if not pool_registry.set_luks_copy(pool.id, copy):
        raise refuse("no_status")
    disk = drive_replace.by_id(drive["path"])
    try:
        _must(
            run(
                ["cryptsetup", "luksFormat", "--type", "luks2", "--batch-mode", "--uuid", copy["uuid"]]
                + ["--key-file=-", disk],
                feed=key,
            ),
            "The spare could not be encrypted",
        )
        _must(
            run(["cryptsetup", "open", "--key-file=-", disk, pool_luks.copy_name(pool.id, n)], feed=key),
            "The spare could not be opened",
        )
        _box_onto(row, disk, run)
        drive_replace.btrfs_replace(
            str(pool.mountpoint), str(member["id"]), str(member["label"]), pool_luks.copy_mapped(pool.id, n), run
        )
    except ReplaceError:
        roll_back(pool, copy, run)
        raise
    logger.info("[SpareCopy] %s: the spare %s was encrypted and opened beside drive %s", pool.id, copy["spare"], n)
    return {
        "started": True,
        "pool": pool.id,
        "old": member["label"],
        "new": pool_luks.mapped(pool.id, n),
        "copy_uuid": copy["uuid"],
    }


def _box_onto(row: dict[str, Any], disk: str, run: Run) -> None:
    """The pool's key box (A1), when its drives carry one, goes onto the spare too."""
    with contextlib.suppress(OSError, ValueError, RuntimeError):
        text = pool_keybox.from_pool(row, run)
        if text and not pool_keybox.luks_write(disk, text, run):
            logger.warning("[SpareCopy] The key box could not be written onto the spare")


def roll_back(pool: Any, copy: dict[str, Any], run: Run) -> bool:
    """The spare closed, the container Kiboto made on it wiped and the note removed: the pool goes
    on opening from the old drive. A spare that cannot be closed (btrfs still holds it) is left as it
    is, recorded, and False returned. Only the drive with that container and the spare's serial is
    wiped."""
    name = pool_luks.copy_name(pool.id, int(copy["slot"]))
    if os.path.exists(os.path.join(pool_luks.MAPPER_DIR, name)):
        code, out, err = run(["cryptsetup", "close", name])
        if code != 0:
            logger.warning("[SpareCopy] %s: the spare could not be closed yet: %s", pool.id, (err or out).strip()[:200])
            return False
    link = _by_uuid(str(copy["uuid"]))
    if os.path.exists(link):
        disk = os.path.realpath(link)
        serial = str((drive_replace.drive_info(run).get(disk) or {}).get("serial") or "")
        if serial and serial.upper() == str(copy.get("spare") or "").upper():
            if run(["wipefs", "-a", disk])[0] != 0:
                logger.warning("[SpareCopy] %s: the spare's encryption could not be wiped", pool.id)
        else:
            logger.warning("[SpareCopy] %s: the container on %s is not on the spare; left as it is", pool.id, disk)
    pool_registry.set_luks_copy(pool.id, None)
    logger.info("[SpareCopy] %s: the copy to the spare %s was rolled back", pool.id, copy.get("spare"))
    return True


def _switch(pool: Any, copy: dict[str, Any], run: Run) -> bool:
    """The spare takes the failing drive's place in the record (one atomic write), then the old
    drive's container is closed: it is left for removal."""
    if not pool_registry.switch_luks_copy(pool.id):
        logger.error("[SpareCopy] %s: the record changed since the copy started; it was not switched", pool.id)
        return False
    name = pool_luks.mapper_name(pool.id, int(copy["slot"]))
    if os.path.exists(os.path.join(pool_luks.MAPPER_DIR, name)):
        code, out, err = run(["cryptsetup", "close", name])
        if code != 0:
            logger.warning("[SpareCopy] %s: the old drive stays open until restart: %s", pool.id, (err or out)[:200])
    logger.info("[SpareCopy] %s: the spare %s took place %s of the pool", pool.id, copy.get("spare"), copy["slot"])
    return True


def finish(pool: Any, p: dict[str, Any], failing: str, spare: str, run: Run) -> dict[str, Any] | None:
    """After the copy: verified (the replace ended, the spare is a member, the failing drive is
    not) the record is switched to the spare; stopped (the spare is no member) it is rolled back.
    None when the record names no copy (nothing to settle: the plain end check answers)."""
    try:
        copy = pool_luks.copy_of(pool_registry.find(pool.id) or {})
    except ValueError:
        logger.error("[SpareCopy] %s: the record of the copy is not one Kiboto wrote; nothing done", pool.id)
        return dict(NOT_ENDED)
    if copy is None:
        return None
    if p["progress"].get("running") or p.get("why") == "no_status" or not p.get("members"):
        return dict(NOT_ENDED)  # going on, or the pool's status not read: never settled on a guess
    by_serial = {str(m.get("serial") or "").upper(): m for m in p["members"] if m.get("serial")}
    joined = (by_serial.get(spare.upper()) or {}).get("state") in READABLE
    old_in = failing.upper() in by_serial
    if joined and not old_in:
        switched = _switch(pool, copy, run)
        return {"ended": True, "joined": True, "old_out": True, "switched": switched}
    if joined:
        return dict(NOT_ENDED)  # both still there: btrfs has not let go of the old drive yet
    if not roll_back(pool, copy, run):
        return dict(NOT_ENDED)
    return {"ended": True, "joined": False, "old_out": not old_in, "rolled_back": True}
