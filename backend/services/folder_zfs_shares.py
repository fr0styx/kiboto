"""Shared folders encrypted as a whole on a ZFS pool, as the web process sees them.

The engine's own record (DATA_DIR/encrypted_shares_zfs.json, the web process's) says which shared
folders are encrypted datasets: {path: {pool, name, dataset, id, closing, people}}. Root's part, making,
opening and closing one, is folder_zfs in the host door.

- A folder is locked when its dataset is not mounted at its path (the kernel's mounts say so, read
  once for a whole list of shares) or while it is being locked ("closing"): Samba then serves it
  as `available = no`, NFS leaves it out, scheduled uploads and syncs skip it. Replication goes on:
  a ZFS replica of an encrypted dataset is sent raw and stays encrypted.
- Every encrypted folder is registered in encrypted_places before its first readable file can
  appear, and stays registered while locked: Photos, Videos, Kib and the indexes never read it.
- Who may open one is its own list of people (its maker and the people chosen when it was made);
  administrators not on it don't open it, in Kiboto or over SMB (decision 4).
- The routes are api/encrypted_shares.py's, shared with the gocryptfs engine: they take a shared
  folder's name, and this engine answers for the folders in its record.
- After a password that does not open it, GUESS_LIMIT wrong tries in GUESS_WINDOW hold it shut for
  everyone for a while (as FEAT-13 does)."""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable
from typing import Any

from backend import door, door_places, encrypted_places
from backend.config import logger
from backend.fsutil import locked_json
from backend.services import folder_zfs
from backend.services.encrypted_shares import EncryptedShareError
from backend.services.folder_zfs_state import ENGINE, folders, locked_test, people_in, record_path, save

GUESS_LIMIT, GUESS_WINDOW = 10, 15 * 60
_wrong: dict[str, list[float]] = {}
TOO_MANY = "Too many wrong passwords for this folder. Try again in {wait} minutes."
NOT_TOP = (
    "On a ZFS pool, an encrypted shared folder is made directly in the pool's own folder. Choose a folder there for it."
)


def _info(path: str) -> dict[str, Any]:
    info = folders().get(os.path.normpath(str(path or "")))
    if info is None:
        raise KeyError(path)
    return info


def path_of(share: str) -> str:
    """The folder of the encrypted shared folder called `share` on ZFS; "" when it is none."""
    for p, v in folders().items():
        if str(v.get("share") or v.get("name") or "") == share:
            return p
    return ""


def _named(share: str) -> str:
    path = path_of(share)
    if not path:
        raise KeyError(share)
    return path


def _set_closing(path: str, closing: bool) -> None:
    norm = os.path.normpath(path)
    with locked_json(record_path()):
        found = folders()
        if norm in found:
            found[norm] = {**found[norm], "closing": closing}
            save(found)


def sync_places() -> None:
    """encrypted_places holds exactly this engine's folders, with their people (at start; a lost or
    older register)."""
    try:
        found = folders()
        encrypted_places.sync_engine(ENGINE, {p: str(v.get("id") or "") for p, v in found.items()})
        there = encrypted_places.places()
        for p, v in found.items():
            if (there.get(p) or {}).get("people") != people_in(v):
                encrypted_places.set_people(p, people_in(v))
    except (OSError, ValueError, KeyError) as e:
        logger.warning("[Storage] The encrypted folders on ZFS were not registered again: %s", e)


def forget_person(username: str) -> list[str]:
    """A deleted account leaves every folder's list, so a new account of that name opens none. A
    list it was alone on stays empty: nobody opens that folder until an administrator chooses."""
    gone = str(username or "").lower()
    changed = []
    with locked_json(record_path()):
        found = folders()
        for p, v in found.items():
            people = people_in(v)
            if people is not None and any(x.lower() == gone for x in people):
                found[p] = {**v, "people": [x for x in people if x.lower() != gone]}
                changed.append(p)
        if changed:
            save(found)
    for p in changed:
        try:
            encrypted_places.set_people(p, people_in(found[p]))
        except (KeyError, OSError, ValueError) as e:
            logger.warning("[Storage] %s was not taken off an encrypted folder's list: %s", username, e)
    return changed


def states() -> dict[str, dict[str, Any]]:
    """{share name: what its card shows} of every encrypted shared folder on ZFS, in the same shape as
    encrypted_shares.state: open or locked, its people, and that NFS and snapshots work."""
    found = folders()
    if not found:
        return {}
    is_locked = locked_test()
    return {
        str(v.get("share") or v.get("name")): {
            "engine": ENGINE,
            "unlocked": not is_locked(p),
            "reason": "",
            "people": people_in(v),
            "nfs": True,
            "snapshots": True,
            "recovery": True,
            "open_at_start": bool(v.get("open_at_start")),
        }
        for p, v in found.items()
    }


def pools(mountinfo: str = "") -> list[dict[str, str]]:
    """The ZFS pools open here, where an encrypted shared folder can be made: [{"name", "path"}]."""
    mountinfo = mountinfo or folder_zfs.MOUNTINFO
    tops = set(door_places.live_pools(mountinfo))
    out = []
    for mp, src in door_places.sources(mountinfo):
        if mp in tops and src and "/" not in src and not src.startswith("-"):
            try:
                if folder_zfs.pool_top(src, mountinfo) == mp:
                    out.append({"name": src, "path": mp})
            except ValueError:
                continue
    return sorted(out, key=lambda p: p["name"])


def pool_for(path: str) -> str:
    """The ZFS pool a new shared folder at `path` is made in as an encrypted dataset of its own: the
    pool whose own folder holds it. "" when the folder is not on ZFS (the gocryptfs engine's then);
    ValueError when it is on ZFS but deeper inside a pool."""
    from backend.hardware.pal.generic_linux import fs_of

    norm = os.path.normpath(str(path or ""))
    parent = os.path.dirname(norm)
    for p in pools():
        if p["path"] == parent:
            return p["name"]
    if os.path.isabs(norm) and fs_of(parent) == "zfs":
        raise ValueError(NOT_TOP)
    return ""


# --- what a person does -------------------------------------------------------------------------
def make(pool: str, name: str, password: str, people: list[str] | None) -> dict[str, Any]:
    """A new encrypted folder `name` in the ZFS pool `pool`'s own folder, for the shared folder of the
    same name, open to `people` (its maker and those chosen): registered before its first file can
    appear, then made by the host door. {"path", "recovery_key"}."""
    folder_zfs.check_name(name)
    folder_zfs.check_password(password)
    if pool not in {p["name"] for p in pools()}:
        raise ValueError(NOT_TOP)
    path = os.path.normpath(os.path.join(folder_zfs.pool_top(pool), name))
    if path in folders() or path_of(name):
        raise ValueError(f"There is already an encrypted shared folder called {name}.")
    folder_id = "fz-" + secrets.token_hex(8)
    encrypted_places.register(path, ENGINE, folder_id, people=people)
    info = {
        "pool": pool,
        "name": name,
        "share": name,
        "dataset": f"{pool}/{name}",
        "id": folder_id,
        "closing": False,
        "people": people,
    }
    with locked_json(record_path()):
        found = folders()
        found[path] = {**info, "made": time.time()}
        save(found)
    try:
        done = folder_zfs.create(pool, name, folder_id, password)
    except door.DoorLost:
        raise  # it may still be made: it stays registered, so nothing indexes it meanwhile
    except (ValueError, RuntimeError, OSError, LookupError):
        _forget(path)
        raise
    logger.info("[Storage] Encrypted folder %s made on %s", name, pool)
    return {"path": path, "recovery_key": done.get("recovery_key", "")}


def _forget(path: str) -> None:
    """A folder that was never made: off the record and the register again."""
    with locked_json(record_path()):
        found = folders()
        if found.pop(path, None) is not None:
            save(found)
    encrypted_places.unregister(path)


def _guarded(path: str) -> None:
    now = time.time()
    recent = [t for t in _wrong.get(path, []) if now - t < GUESS_WINDOW]
    _wrong[path] = recent
    if len(recent) >= GUESS_LIMIT:
        wait = int(GUESS_WINDOW - (now - recent[0])) // 60 + 1
        raise EncryptedShareError(TOO_MANY.format(wait=wait), "rate_limited")


def _door_said(e: Exception) -> EncryptedShareError:
    """The host door's refusal as the routes say it."""
    text = str(e)
    if text == folder_zfs.WRONG:
        return EncryptedShareError(text, "wrong_secret")
    if text == folder_zfs.BUSY:
        return EncryptedShareError(text, "busy")
    return EncryptedShareError(text, "failed")


def _with_secret(path: str, fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """`fn` asks the door with a secret the person typed: wrong ones are counted."""
    _guarded(path)
    try:
        done = fn()
    except ValueError as e:
        if str(e) == folder_zfs.WRONG:
            _wrong.setdefault(path, []).append(time.time())
            raise _door_said(e) from None
        raise
    except (RuntimeError, LookupError) as e:
        raise _door_said(e) from None
    _wrong.pop(path, None)
    return done


def unlock(share: str, secret: str) -> dict[str, Any]:
    norm = _named(share)
    info = _info(norm)
    done = _with_secret(norm, lambda: folder_zfs.unlock(info["pool"], info["name"], secret))
    _set_closing(norm, False)
    _serve_again(norm)
    return {**done, "name": share, "unlocked": True}


def lock(share: str) -> dict[str, Any]:
    """Samba and NFS stop serving it first (and Samba closes it), then the door closes it."""
    return lock_path(_named(share)) | {"name": share, "unlocked": False}


def lock_path(norm: str) -> dict[str, Any]:
    info = _info(norm)
    _set_closing(norm, True)
    _serve_again(norm)
    try:
        try:
            done = folder_zfs.lock(info["pool"], info["name"])
        except RuntimeError as e:
            if str(e) != folder_zfs.BUSY:
                raise
            time.sleep(2)  # Samba lets go of a closed share a moment later
            done = folder_zfs.lock(info["pool"], info["name"])
    except (ValueError, RuntimeError, OSError, LookupError) as e:
        _set_closing(norm, False)
        _serve_again(norm)
        raise _door_said(e) from None
    _set_closing(norm, False)  # not mounted now: locked by itself
    return {**done, "path": norm}


def change_password(share: str, secret: str, new_password: str) -> dict[str, Any]:
    norm = _named(share)
    info = _info(norm)
    folder_zfs.check_password(new_password)
    done = _with_secret(norm, lambda: folder_zfs.change_password(info["pool"], info["name"], secret, new_password))
    return {**done, "name": share, "changed": True}


def new_recovery(share: str, secret: str) -> dict[str, Any]:
    norm = _named(share)
    info = _info(norm)
    done = _with_secret(norm, lambda: folder_zfs.new_recovery(info["pool"], info["name"], secret))
    return {**done, "name": share}


def set_open_at_start(share: str, secret: str, on: bool) -> dict[str, Any]:
    """Open at start on (with the password or the recovery key) or off (folder_seal)."""
    from backend.services import folder_seal

    norm = _named(share)
    info = _info(norm)
    if not folder_seal.offered():
        raise EncryptedShareError(folder_seal.NOT_HERE, "not_here")
    if on:
        _with_secret(norm, lambda: folder_zfs.seal(info["pool"], info["name"], secret, True))
    else:
        try:
            folder_zfs.seal(info["pool"], info["name"], "", False)
        except (ValueError, RuntimeError, OSError, LookupError) as e:
            raise _door_said(e) from None
    with locked_json(record_path()):
        found = folders()
        if norm in found:
            found[norm] = {k: v for k, v in found[norm].items() if k != "open_at_start"}
            if on:
                found[norm]["open_at_start"] = True
            save(found)
    return {"name": share, "open_at_start": bool(on)}


def rename_share(old: str, new: str) -> None:
    """The shared folder an encrypted folder is, under another name (a switch-over, folder_convert)."""
    if path_of(new):
        raise ValueError(f"There is already an encrypted shared folder called {new}.")
    norm = _named(old)
    with locked_json(record_path()):
        found = folders()
        found[norm] = {**found[norm], "share": new}
        save(found)
    _wrong.pop(norm, None)


def refuse_while_open(share: str) -> None:
    path = path_of(share)
    if path and not locked_test()(path):
        raise ValueError("Lock the encrypted folder before you stop sharing it.")


def forget(share: str) -> bool:
    """The shared folder is deleted (only while locked): off the record and the register. Its dataset,
    encrypted, stays in the pool with its key box."""
    path = path_of(share)
    if not path:
        return False
    info = folders().get(path) or {}
    if info.get("open_at_start"):  # a deleted shared folder no longer opens at start
        try:
            folder_zfs.seal(str(info.get("pool") or ""), str(info.get("name") or ""), "", False)
        except (ValueError, RuntimeError, OSError, LookupError) as e:
            logger.warning("[Storage] %s still has a sealed key: %s", share, e)
    _forget(path)
    return True


def _serve_again(path: str) -> None:
    """Samba and NFS written again for the folder's new state (never stops the lock or unlock)."""
    from backend.services.samba_engine import refresh_access

    refresh_access()
    try:
        from backend.services.nfs_engine import get_nfs_engine

        engine = get_nfs_engine()
        if any(os.path.normpath(r.path) == path for r in engine.list_exports()):
            engine.apply_exports()
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Storage] NFS was not told about %s: %s", path, e)
