"""The one recovery key opens every encrypted pool (A1).

An encrypted pool has its own recovery key. After a new system disk, setup looks on the pools for
the settings copy, but an encrypted pool stays locked while it looks, so the copy on it was never
found. Each encrypted pool now carries a key box that can be read while it is locked: the
machine's data key wrapped under the machine's recovery key (the same box the settings copy has),
and the pool's own key wrapped under that data key. Typing the machine's recovery key in setup (or
at Unlock) opens the data key, and the data key opens the pool's key.

The box is a user property of a ZFS pool's root dataset (org.kiboto:keybox) or a token in the LUKS2
header of each drive of a btrfs or ext4 pool. Neither the data key nor a pool's key is ever in it
unwrapped. A new recovery key rewraps the data key only: the pool part does not change.

Only a pool that already unlocks by itself (its key sealed to the machine) and is not tied to
Secure Boot (PCR 7) carries a box: the machine could open such a pool anyway, so the box weakens
nothing. A pool set to ask for its key at every start has none, and loses its box when that is
chosen. Those are also the pools a lost system disk leaves locked: their sealed key was on it.

Root's work (the host door)."""

from __future__ import annotations

import base64
import hmac
import json
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.config import logger

PROP = "org.kiboto:keybox"
TOKEN = "kiboto-keybox"
Run = Callable[..., tuple[int, str, str]]


def make(pool_key: str, data_key: str, wrapped_data: dict[str, Any]) -> str:
    """The box's text: the data key's box (under the recovery key) and the pool key under the data key."""
    box = {"v": 1, "data": wrapped_data, "pool": machine_key.wrap(pool_key, data_key)}
    return base64.b64encode(json.dumps(box, separators=(",", ":")).encode()).decode("ascii")


def _parse(text: str) -> dict[str, Any] | None:
    try:
        box = json.loads(base64.b64decode(text or "", validate=True))
    except ValueError:
        return None
    return (
        box
        if isinstance(box, dict) and isinstance(box.get("data"), dict) and isinstance(box.get("pool"), dict)
        else None
    )


def open_box(text: str, recovery_key: str) -> str:
    """The pool's key, opened with the machine's recovery key; "" when this box is not opened by it."""
    box = _parse(text)
    recovery = machine_key.tidy(recovery_key)
    if box is None or not recovery:
        return ""
    try:
        data_key = machine_key.unwrap(box["data"], recovery)
        return machine_key.unwrap(box["pool"], data_key)
    except machine_key.MachineKeyError:
        return ""


def with_new_data(text: str, wrapped_data: dict[str, Any]) -> str:
    """The same box with the data key's box as it is now (after a new recovery key)."""
    box = _parse(text)
    if box is None:
        return ""
    box["data"] = wrapped_data
    return base64.b64encode(json.dumps(box, separators=(",", ":")).encode()).decode("ascii")


# --- where a pool keeps it -------------------------------------------------------------------------
def zfs_read(pool: str, do: Run) -> str:
    code, out, _ = do(["zfs", "get", "-H", "-o", "value", PROP, pool])
    text = (out or "").strip()
    return text if code == 0 and text not in ("", "-") else ""


def zfs_write(pool: str, text: str, do: Run) -> bool:
    return do(["zfs", "set", f"{PROP}={text}", pool])[0] == 0


def luks_read(device: str, do: Run) -> str:
    code, out, _ = do(["cryptsetup", "luksDump", "--dump-json-metadata", device])
    try:
        tokens = (json.loads(out) if code == 0 else {}).get("tokens") or {}
    except ValueError:
        return ""
    for tok in tokens.values():
        if isinstance(tok, dict) and tok.get("type") == TOKEN and isinstance(tok.get("box"), str):
            return tok["box"]
    return ""


def luks_write(device: str, text: str, do: Run) -> bool:
    """Our token in the drive's LUKS2 header, in place of an older one of ours: the new one is put
    in first, and the older ones go only once it is there (OS9-STORAGE-16)."""
    code, out, _ = do(["cryptsetup", "luksDump", "--dump-json-metadata", device])
    try:
        tokens = (json.loads(out) if code == 0 else {}).get("tokens") or {}
    except ValueError:
        tokens = {}
    older = [str(t) for t, tok in tokens.items() if isinstance(tok, dict) and tok.get("type") == TOKEN]
    body = json.dumps({"type": TOKEN, "keyslots": [], "box": text})
    if do(["cryptsetup", "token", "import", "--json-file=-", device], feed=body)[0] != 0:
        return False
    for tid in filter(str.isdigit, older):
        do(["cryptsetup", "token", "remove", "--token-id", tid, device])
    return True


# --- keeping it current ----------------------------------------------------------------------------
def _machine(do: Run) -> tuple[str, dict[str, Any]]:
    """This machine's data key and its box under the recovery key ("" and {} where there is none)."""
    try:
        data_key = machine_key.key_text(do)
        text = machine_key.wrapped_text()
        machine_key.check_pair(data_key, text)  # a box the recovery key would not open is no box (OS9-STORAGE-7)
        wrapped = json.loads(text or "{}")
    except (machine_key.MachineKeyError, OSError, ValueError):
        return "", {}
    return data_key, wrapped if isinstance(wrapped, dict) else {}


def store(row: dict[str, Any], pool_key: str, do: Run) -> bool:
    """Puts a box with the pool's key on the pool. False when this machine has no data key yet."""
    data_key, wrapped = _machine(do)
    if not data_key or not wrapped:
        return False
    text = make(pool_key, data_key, wrapped)
    if row.get("luks"):
        from backend.hardware.pal import pool_luks

        devs = pool_luks.devices(row)
        wrote = [luks_write(dev, text, do) for dev in devs]  # every drive is tried, also after one fails
        return bool(devs) and all(wrote)
    return zfs_write(str(row["name"]), text, do)


def refresh(rows: list[dict[str, Any]], do: Run, asleep: Callable[[dict[str, Any]], bool] | None = None) -> list[str]:
    """Rewraps the data key in every encrypted pool's box (a new recovery key); the pools done. A
    box of another install is left alone (its pool part does not open with this data key), and so
    is a pool whose drives sleep."""
    data_key, wrapped = _machine(do)
    if not wrapped:
        return []
    done = []
    for row in rows:
        if row.get("ejected") or (asleep is not None and asleep(row)):
            continue
        try:
            if row.get("luks"):
                from backend.hardware.pal import pool_luks

                devs = pool_luks.devices(row)
                old = next((t for t in (luks_read(d, do) for d in devs) if t), "")
                new = with_new_data(old, wrapped) if old and _opens(old, data_key) else ""
                if new and new != old and all(luks_write(d, new, do) for d in devs):
                    done.append(row["name"])
            elif row.get("fs_type") == "zfs":
                old = zfs_read(str(row["name"]), do)
                new = with_new_data(old, wrapped) if old and _opens(old, data_key) else ""
                if new and new != old and zfs_write(str(row["name"]), new, do):
                    done.append(row["name"])
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("[Storage] The key box of %s was not renewed: %s", row.get("name"), e)
    return done


def to_new_key(rows: list[dict[str, Any]], old_data_key: str, do: Run) -> dict[str, str]:
    """After the data key was replaced (E1): each encrypted pool's box, its pool key opened with the
    old data key and wrapped again under the new one. Says per pool: 'done', 'none' (no box of this
    install), or why not."""
    out: dict[str, str] = {}
    for row in rows:
        if row.get("ejected"):
            continue
        name = str(row.get("name") or "")
        try:
            box = _parse(from_pool(row, do))
            if box is None:
                out[name] = "none"
                continue
            try:
                pool_key = machine_key.unwrap(box["pool"], old_data_key)
            except machine_key.MachineKeyError:
                out[name] = "none"  # a box of another install: left as it is
                continue
            out[name] = "done" if store(row, pool_key, do) else "not written"
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("[Storage] The key box of %s was not moved to the new key: %s", name, e)
            out[name] = str(e)[:200]
    return out


def remove(row: dict[str, Any], do: Run) -> None:
    """Takes the box off the pool (it now asks for its key at every start, or is tied to PCR 7)."""
    if row.get("luks"):
        from backend.hardware.pal import pool_luks

        for dev in pool_luks.devices(row):
            code, out, _ = do(["cryptsetup", "luksDump", "--dump-json-metadata", dev])
            try:
                tokens = (json.loads(out) if code == 0 else {}).get("tokens") or {}
            except ValueError:
                tokens = {}
            for tid, tok in tokens.items():
                if isinstance(tok, dict) and tok.get("type") == TOKEN and str(tid).isdigit():
                    do(["cryptsetup", "token", "remove", "--token-id", str(tid), dev])
    elif zfs_read(str(row["name"]), do):
        do(["zfs", "inherit", PROP, str(row["name"])])


def is_current(text: str, do: Run, pool_key: str = "") -> bool:
    """The box's pool part opens with this machine's data key (it is this install's box), and holds
    `pool_key` when one is given (a box from before a rotation holds the old key, OS9-STORAGE-16)."""
    box = _parse(text)
    data_key, _ = _machine(do)
    if box is None or not data_key:
        return False
    try:
        inside = machine_key.unwrap(box["pool"], data_key)
    except machine_key.MachineKeyError:
        return False
    return not pool_key or hmac.compare_digest(inside, pool_key)


def _opens(text: str, data_key: str) -> bool:
    box = _parse(text)
    try:
        return box is not None and bool(machine_key.unwrap(box["pool"], data_key))
    except machine_key.MachineKeyError:
        return False


def from_pool(row: dict[str, Any], do: Run) -> str:
    """The box a recorded pool carries ("" when none)."""
    if row.get("luks"):
        from backend.hardware.pal import pool_luks

        return next((t for t in (luks_read(d, do) for d in pool_luks.devices(row)) if t), "")
    return zfs_read(str(row["name"]), do)
