"""The note and the drive work behind a two-step recovery key rotation (pool_encryption does the steps).

Step 1 makes a new key and shows it once while the old key keeps working; step 2 takes the new key
typed back, and only then does the old key go; a start not confirmed within PENDING_SECS is undone.
For a pool on LUKS drives the new key sits in an extra key slot of every drive meanwhile; ZFS, which
has one wrapping key, changes nothing until the confirm.

The note (beside the sealed keys, root's own, 0600) keeps the time, a salted SHA-256 of the new key
to check what is typed back, and for LUKS which slot holds which key on each drive. The key itself
is never stored. state is "pending" until confirm begins removing old slots, then "confirming":
from then on nothing undoes the new key (a drive that has only it would open with none), and a stop
half-way is finished by confirming again."""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from collections.abc import Callable
from typing import Any

from backend.hardware.pal import pool_luks, pool_rules

PENDING_SECS = 24 * 3600
_SLOT = re.compile(r"Key slot (\d+) unlocked")
Run = Callable[..., tuple[int, str, str]]


def pending_path(key_dir: str, pool_id: str) -> str:
    from backend.fsutil import child_path

    pool_rules.pool_id(pool_id)
    return child_path(os.path.realpath(str(key_dir)), f"{pool_id}.rotation.json")


def read(key_dir: str, pool_id: str) -> dict[str, Any] | None:
    try:
        with open(pending_path(key_dir, pool_id), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) and isinstance(rec.get("started_at"), (int, float)) else None


def write(key_dir: str, pool_id: str, rec: dict[str, Any]) -> None:
    from backend.fsutil import atomic_write_json

    os.makedirs(key_dir, mode=0o700, exist_ok=True)
    atomic_write_json(pending_path(key_dir, pool_id), rec)


def drop(key_dir: str, pool_id: str) -> None:
    with contextlib.suppress(OSError):
        os.remove(pending_path(key_dir, pool_id))


def move(key_dir: str, old_id: str, new_id: str) -> None:
    """A renamed pool keeps its waiting new key."""
    with contextlib.suppress(OSError, ValueError):
        if os.path.isfile(pending_path(key_dir, old_id)):
            os.replace(pending_path(key_dir, old_id), pending_path(key_dir, new_id))


def _digest(key: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{key}".encode()).hexdigest()


def new_note(pool_id: str, key: str, kind: str) -> dict[str, Any]:
    salt = secrets.token_hex(16)
    return {
        "pool_id": pool_id,
        "kind": kind,
        "started_at": time.time(),
        "salt": salt,
        "check": _digest(key, salt),
        "state": "pending",
    }


def matches(rec: dict[str, Any], key: str) -> bool:
    """Whether `key` is the new key the note was made for."""
    return bool(key) and hmac.compare_digest(_digest(key, str(rec.get("salt") or "")), str(rec.get("check") or ""))


def expires_at(rec: dict[str, Any]) -> float:
    return float(rec["started_at"]) + PENDING_SECS


def expired(rec: dict[str, Any], now: float | None = None) -> bool:
    """Past its time and not yet being confirmed (one being confirmed is never undone)."""
    return rec.get("state", "pending") == "pending" and (now or time.time()) >= expires_at(rec)


def public(rec: dict[str, Any]) -> dict[str, Any]:
    """What the page is told of a waiting new key."""
    return {"started_at": float(rec["started_at"]), "expires_at": expires_at(rec), "state": rec.get("state", "pending")}


def replacing(row: dict[str, Any], do: Run) -> bool:
    """A drive of this btrfs pool is being rebuilt onto a new one: the new drive is not in a note
    made now, so the key waits until the rebuild has finished (OS9-STORAGE-3)."""
    if row.get("fs_type") != "btrfs":
        return False
    code, out, _ = do(["btrfs", "replace", "status", "-1", str(row.get("mountpoint") or "")])
    return code == 0 and bool(re.search(r"\d+(?:\.\d+)?% done", out)) and "finished" not in out.lower()


def _devices(row: dict[str, Any]) -> dict[str, str]:
    present, _, spare = pool_luks._present_targets(row)
    targets = [*present, *([spare] if spare else [])]
    return {u: os.path.join(pool_luks.BY_UUID, u) for u in targets}


def _slot_of(dev: str, key: str, do: Run) -> int | None:
    """The key slot `key` opens on a drive (nothing is opened)."""
    code, out, err = do(["cryptsetup", "open", "--test-passphrase", "--verbose", "--key-file=-", dev], feed=key)
    found = _SLOT.search(f"{out}\n{err}") if code == 0 else None
    return int(found.group(1)) if found else None


def add_luks_key(row: dict[str, Any], old: str, new: str, do: Run) -> dict[str, dict[str, int]]:
    """The new key added to every drive beside the old one; returns each drive's two slots. When
    the slots can't be told apart the new key is taken off again and nothing has changed."""
    if not pool_luks.check_key(row, old, do):
        raise ValueError("That recovery key did not unlock this pool.")
    pool_luks.change_key(row, old, new, do, remove_old=False)
    slots: dict[str, dict[str, int]] = {}
    for u, dev in _devices(row).items():
        n, o = _slot_of(dev, new, do), _slot_of(dev, old, do)
        if n is None or o is None or n == o:
            pool_luks.remove_key(row, new, do)
            raise RuntimeError("The drives' key slots could not be told apart, so nothing was changed.")
        slots[u] = {"new": n, "old": o}
    return slots


def remove_old_slots(row: dict[str, Any], rec: dict[str, Any], new: str, do: Run, save: Callable[[], None]) -> None:
    """Each drive's old key slot goes. cryptsetup first asks for a key that opens another slot: the
    new key, so the last key that opens a drive is never the one taken off. Each drive done is noted
    (save), so confirming again after a stop goes on where it stopped."""
    devices = _devices(row)
    cleared = list(rec.get("cleared") or [])
    for u, slots in (rec.get("slots") or {}).items():
        if u in cleared or u not in devices:
            continue
        code, out, err = do(
            ["cryptsetup", "luksKillSlot", "--key-file=-", devices[u], str(int(slots["old"]))], feed=new
        )
        pool_luks._fail("cryptsetup luksKillSlot", code, out, err)
        cleared.append(u)
        rec["cleared"] = cleared
        save()


def remove_new_slots(row: dict[str, Any], rec: dict[str, Any], old: str, do: Run) -> None:
    """Each drive's new key slot goes. With the old key at hand cryptsetup checks it still opens
    another slot; without it (no automatic unlock) the slot noted at the start goes in batch mode."""
    devices = _devices(row)
    for u, slots in (rec.get("slots") or {}).items():
        if u not in devices or int(slots["new"]) == int(slots["old"]):
            continue
        slot = str(int(slots["new"]))
        if old:
            code, out, err = do(["cryptsetup", "luksKillSlot", "--key-file=-", devices[u], slot], feed=old)
        else:
            code, out, err = do(["cryptsetup", "-q", "luksKillSlot", devices[u], slot])
        pool_luks._fail("cryptsetup luksKillSlot", code, out, err)


def drives_asleep(row: dict[str, Any]) -> bool:
    """Whether a drive of a LUKS pool is known to sleep (asked without waking it)."""
    from backend.hardware import power_state

    return any(power_state.probe(dev) == power_state.STANDBY for dev in pool_luks.devices(row))
