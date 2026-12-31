"""ZFS native pool encryption with TPM 2.0 auto-unlock and recovery keys (Kiboto OS & Linux).

Encrypted ZFS pools use OpenZFS native `encryption=aes-256-gcm` with `keyformat=passphrase` and
`keylocation=prompt`, keyed by a 120-bit recovery key (`XXXX-XXXX-XXXX-XXXX-XXXX-XXXX`). That
keeps disaster recovery self-contained with zero vendor lock-in: on a fresh system or any Linux
live USB, `zpool import <pool> && zfs load-key <pool>` unlocks the pool directly with the written
recovery key.

When auto-unlock is enabled, the recovery key is sealed to the machine via `systemd-creds encrypt`
(`--with-key=host+tpm2 --tpm2-pcrs=` when a TPM 2.0 is present, else `--with-key=host`) under
`/etc/kiboto/keys/pools/<pool_id>.cred` (root 0600, outside `DATA_DIR` so backups and snapshots
never carry it). At boot, `pools_at_boot.py` unseals the credential and feeds it to `zfs load-key`
over stdin. On Kiboto OS all key operations run inside the host door (ADR 0006)."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.config import logger
from backend.hardware.pal import pool_key_rotation as rot
from backend.hardware.pal import pool_rules

KEY_DIR = "/etc/kiboto/keys/pools"
CRED_PREFIX = "kiboto-pool-"
ENCRYPTION_ALGO = "aes-256-gcm"
MIN_PASSPHRASE_LEN = 8
Run = Callable[..., tuple[int, str, str]]


class KeyRefused(ValueError):
    """The key given does not open the pool (as opposed to a pool that is not there or not encrypted)."""


def cred_name(pool_id: str) -> str:
    pool_rules.pool_id(pool_id)
    return f"{CRED_PREFIX}{pool_id}"


def cred_path(pool_id: str) -> str:
    from backend.fsutil import resolve_within

    pool_rules.pool_id(pool_id)
    base = os.path.realpath(str(KEY_DIR))
    resolved = resolve_within(os.path.join(base, f"{pool_id}.cred"), base)
    if not resolved or not resolved.startswith(base.rstrip(os.sep) + os.sep):
        raise ValueError("Invalid pool credential path.")
    return resolved


def has_saved_key(pool_id: str) -> bool:
    try:
        return os.path.isfile(cred_path(pool_id))
    except ValueError:
        return False


def normalize_key(raw_key: str) -> str:
    """Normalizes a Kiboto recovery key (spacing/case) or validates a custom ZFS passphrase."""
    cleaned = (raw_key or "").strip()
    if not cleaned or "\n" in cleaned or "\r" in cleaned or "\x00" in cleaned:
        raise ValueError("Enter a valid recovery key or passphrase.")
    tidied = machine_key.tidy(cleaned)
    if tidied:
        return tidied
    if len(cleaned) < MIN_PASSPHRASE_LEN:
        raise ValueError(f"A pool passphrase must be at least {MIN_PASSPHRASE_LEN} characters.")
    return cleaned


def create_args() -> list[str]:
    """OpenZFS dataset properties for native AES-256-GCM encryption."""
    return [
        "-O",
        f"encryption={ENCRYPTION_ALGO}",
        "-O",
        "keyformat=passphrase",
        "-O",
        "keylocation=prompt",
    ]


def parse_zfs_props(output: str, fallback_mount: str) -> tuple[str, bool, bool]:
    """Parses `zfs get -Hp -o value mountpoint,encryption,keystatus <pool>` output.
    Accepts 1-line output (mountpoint only) cleanly for backwards-compatible callers/mocks."""
    lines = [line.strip() for line in (output or "").splitlines() if line.strip()]
    mount = lines[0] if lines and lines[0] != "none" else fallback_mount
    enc = lines[1].lower() if len(lines) >= 2 else "off"
    kstat = lines[2].lower() if len(lines) >= 3 else "-"
    encrypted = enc not in ("", "off", "-")
    locked = encrypted and kstat == "unavailable"
    return mount, encrypted, locked


def zfs_encryption_status(pool_id: str, do: Run | None = None) -> tuple[bool, bool]:
    """Returns `(encrypted, locked)` for a ZFS pool."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    code, out, err = do(["zfs", "get", "-H", "-o", "value", "encryption,keystatus", pool_id])
    if code != 0:
        raise RuntimeError(f"Could not read encryption status for pool {pool_id}: {err or out or 'zfs get failed'}")
    lines = [line.strip().lower() for line in out.splitlines() if line.strip()]
    enc = lines[0] if lines else "off"
    kstat = lines[1] if len(lines) >= 2 else "-"
    encrypted = enc not in ("", "off", "-")
    return encrypted, encrypted and kstat == "unavailable"


def _luks_row(pool_id: str) -> dict[str, Any] | None:
    """The record of a btrfs or ext4 pool on encrypted drives (B16), else None."""
    from backend.hardware.pal import pool_registry

    row = pool_registry.find(pool_id)
    return row if row and row.get("luks") else None


def encryption_status(pool_id: str, do: Run | None = None) -> tuple[bool, bool]:
    """(encrypted, locked) for a ZFS pool or one on LUKS drives: locked until opened and mounted."""
    row = _luks_row(pool_id)
    if row is None:
        return zfs_encryption_status(pool_id, do=do)
    from backend.hardware.pal import pool_luks

    return True, not (pool_luks.is_open(row) and os.path.ismount(row["mountpoint"]))


def _keep_box(pool_id: str, key: str, do: Run, force: bool = False) -> bool:
    """The pool's key box (A1) as its unlock setting says: with this key for a pool that unlocks by
    itself and is not tied to PCR 7 (made when missing, another install's or holding another key,
    renewed with `force` after a rotation); none for a pool that asks for its key at every start.
    False when a box that should hold this key could not be written (said as box_failed)."""
    from backend.hardware.pal import pool_keybox, pool_registry

    row = pool_registry.find(pool_id) or {"name": pool_id, "fs_type": "zfs"}
    try:
        if not has_saved_key(pool_id) or has_pcr7_lock(pool_id):
            pool_keybox.remove(row, do)
        elif force or not pool_keybox.is_current(pool_keybox.from_pool(row, do), do, key):
            if not pool_keybox.store(row, key, do) and machine_key.active():  # elsewhere no data key: no box
                logger.warning("[Storage] The key box of %s was not written", pool_id)
                return False
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Storage] The key box of %s was not kept up: %s", pool_id, e)
        return False
    return True


def _box_after_unlock(pool_id: str, key: str, do: Run) -> bool:
    """An unlock renews the box of a pool that unlocks by itself, and never takes a box away. On a
    machine after a new system disk no key is sealed yet, and the unlock with the machine's recovery
    key (as the guide says) removed the very box that had opened it (A3); only turning automatic
    unlock off, or the PCR 7 lock, takes it away."""
    return _keep_box(pool_id, key, do) is not False if has_saved_key(pool_id) else True


def _key_from_box(pool_id: str, typed: str, do: Run) -> str:
    """The pool's key, when what was typed is the machine's recovery key rather than the pool's (A1)."""
    from backend.hardware.pal import pool_keybox, pool_registry

    row = pool_registry.find(pool_id) or {"name": pool_id, "fs_type": "zfs"}
    return pool_keybox.open_box(pool_keybox.from_pool(row, do), typed)


def _luks_unlock(row: dict[str, Any], key: str, do: Run) -> None:
    """Opens the pool's drives with the key, then mounts it as at start."""
    from backend.hardware.pal import pool_luks, pool_registry

    do(["udevadm", "settle", "--timeout=10"])  # at start the drives' /dev/disk/by-uuid links may still come
    try:
        pool_luks.open_all(row, key, do)
    except ValueError as e:
        raise KeyRefused(str(e)) from e
    why = pool_registry.bring_back(row, lambda cmd: do(cmd))
    if why:
        raise RuntimeError(f"Pool {row['name']} was unlocked but not mounted: {why[:200]}")


def _pcr7_marker_path(pool_id: str) -> str:
    return cred_path(pool_id) + ".pcr7"


def has_pcr7_lock(pool_id: str) -> bool:
    try:
        return os.path.isfile(_pcr7_marker_path(pool_id))
    except ValueError:
        return False


def seal_key(pool_id: str, key: str, do: Run | None = None, *, strict_pcr7: bool = False) -> str:
    """Seals a pool's recovery key to this machine via systemd-creds; returns 'chip+pcr7', 'chip', or 'disk'."""
    do = do or machine_key.run
    target = cred_path(pool_id)
    os.makedirs(KEY_DIR, mode=0o700, exist_ok=True)
    chip = machine_key.has_chip(do)
    if strict_pcr7 and not chip:
        raise ValueError("Strict Secure Boot Lock (PCR 7) requires a hardware TPM 2.0 chip.")
    pcr_arg = "--tpm2-pcrs=7" if strict_pcr7 else "--tpm2-pcrs="
    how = ["--with-key=host+tpm2", pcr_arg] if chip else ["--with-key=host"]
    part = target + ".part"
    code, _, said = do(["systemd-creds", "encrypt", f"--name={cred_name(pool_id)}", *how, "-", part], feed=key)
    if code != 0 or not os.path.exists(part):
        with contextlib.suppress(OSError):
            os.remove(part)
        raise RuntimeError(f"The pool key could not be sealed to this machine: {said or 'systemd-creds failed'}")
    os.chmod(part, 0o600)
    _fsync_path(part)  # the sealed key is on the disk before it replaces the old one
    marker = _pcr7_marker_path(pool_id)
    # the mark is written before the sealed key takes its place: a failed mark leaves the old
    # sealed key as it was, never a new one that opens nothing yet
    try:
        if strict_pcr7:
            with open(marker, "w", encoding="utf-8") as mf:
                mf.write("7\n")
                mf.flush()
                os.fsync(mf.fileno())
            os.chmod(marker, 0o600)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(part)
        raise
    os.replace(part, target)
    _fsync_path(os.path.dirname(target))  # and the rename too: a power cut after this never brings the old key back
    if strict_pcr7:
        return "chip+pcr7"
    with contextlib.suppress(OSError):
        os.remove(marker)
    return "chip" if chip else "disk"


def _fsync_path(path: str) -> None:
    """A file's data, or a folder's entries, written to the disk."""
    flags = os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) if os.path.isdir(path) else 0)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def unseal_key(pool_id: str, do: Run | None = None) -> str:
    """Unseals a pool's saved key from systemd-creds."""
    do = do or machine_key.run
    target = cred_path(pool_id)
    if not os.path.isfile(target):
        raise ValueError(f"No saved auto-unlock key exists for pool {pool_id}.")
    code, out, said = do(["systemd-creds", "decrypt", f"--name={cred_name(pool_id)}", target, "-"])
    key = out.strip()
    if code != 0 or len(key) < MIN_PASSPHRASE_LEN:
        if code != 0 and machine_key.chip_waits(said):
            raise RuntimeError(machine_key.CHIP_WAITS)
        raise RuntimeError(f"The saved key for pool {pool_id} could not be opened: {said or 'systemd-creds failed'}")
    return key


def forget_key(pool_id: str) -> bool:
    """Removes a pool's saved auto-unlock credential if present."""
    try:
        target = cred_path(pool_id)
    except ValueError:
        return False
    if not os.path.lexists(target):
        return False
    with contextlib.suppress(OSError):
        os.remove(_pcr7_marker_path(pool_id))
    with contextlib.suppress(OSError):
        os.remove(target)
        return True
    return False


def move_key(old_id: str, new_id: str, do: Run | None = None) -> bool:
    """Re-seals a saved auto-unlock credential under `new_id` after a pool rename."""
    if old_id == new_id:
        return False
    rot.move(KEY_DIR, old_id, new_id)
    if not has_saved_key(old_id):
        return False
    key = unseal_key(old_id, do=do)
    seal_key(new_id, key, do=do, strict_pcr7=has_pcr7_lock(old_id))
    forget_key(old_id)
    return True


def key_status_here(pool_id: str) -> dict[str, Any]:
    """Auto-unlock, the PCR 7 lock, and a new key waiting to be confirmed (rotation: None without
    one; an unconfirmed one past its time is undone here, pool_key_rotation)."""
    pool_rules.pool_id(pool_id)
    waiting = _settle_new_key(pool_id, machine_key.run, look=True)
    return {
        "pool_id": pool_id,
        "auto_unlock": has_saved_key(pool_id),
        "strict_pcr7": has_pcr7_lock(pool_id),
        "rotation": rot.public(waiting) if waiting else None,
    }


def unlock_pool_here(
    pool_id: str,
    recovery_key: str = "",
    remember: bool = False,
    use_saved: bool = False,
    do: Run | None = None,
) -> dict[str, Any]:
    """Loads a ZFS pool's encryption key (or opens a LUKS pool's drives), mounts it, and optionally
    seals the key for boot."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    encrypted, locked = encryption_status(pool_id, do=do)
    if not encrypted:
        raise ValueError(f"Pool {pool_id} is not encrypted.")
    if not locked:
        return {"status": "already_unlocked", "pool_id": pool_id, "auto_unlock": has_saved_key(pool_id)}
    key = unseal_key(pool_id, do=do) if use_saved else normalize_key(recovery_key)
    if not use_saved:
        key = _key_from_box(pool_id, key, do) or key  # the machine's recovery key opens it as well (A1)
    strict = has_pcr7_lock(pool_id)  # Remember keeps the PCR 7 lock, and so no key box (OS9-STORAGE-8)
    row = _luks_row(pool_id)
    if row is not None:
        _luks_unlock(row, key, do)
        sealed = seal_key(pool_id, key, do=do, strict_pcr7=strict) if remember and not use_saved else ""
        boxed = _box_after_unlock(pool_id, key, do)
        answer = {"status": "unlocked", "pool_id": pool_id, "auto_unlock": has_saved_key(pool_id), "sealed_to": sealed}
        return answer if boxed else {**answer, "box_failed": True}
    code, out, err = do(["zfs", "load-key", pool_id], feed=key + "\n")
    if code != 0:
        msg = (err or out or "zfs load-key failed").strip()
        if "incorrect key" in msg.lower():
            raise KeyRefused("That recovery key did not unlock this pool.")
        raise RuntimeError(f"Pool {pool_id} could not be unlocked: {msg[:240]}")
    _mount_zfs_pool_datasets(pool_id, do)
    sealed_to = ""
    if remember and not use_saved:
        sealed_to = seal_key(pool_id, key, do=do, strict_pcr7=strict)
    boxed = _box_after_unlock(pool_id, key, do)
    answer = {"status": "unlocked", "pool_id": pool_id, "auto_unlock": has_saved_key(pool_id), "sealed_to": sealed_to}
    return answer if boxed else {**answer, "box_failed": True}


def _mount_zfs_pool_datasets(pool_id: str, do: Run) -> None:
    """Mounts only unmounted canmount=on datasets belonging to `pool_id` (never touches other pools)."""
    l_code, l_out, l_err = do(["zfs", "list", "-H", "-o", "name,mounted,canmount", "-r", pool_id])
    if l_code != 0:
        m_code, m_out, m_err = do(["zfs", "mount", "-o", "nosuid,nodev", pool_id])
        if m_code != 0:
            logger.warning("[Storage] zfs mount %s after unlock: %s", pool_id, (m_err or m_out or l_err)[:200])
        return
    for line in (l_out or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        ds_name, mounted, canmount = parts[0].strip(), parts[1].strip(), parts[2].strip()
        if (
            ds_name
            and (ds_name == pool_id or ds_name.startswith(pool_id + "/"))
            and mounted != "yes"
            and canmount == "on"
        ):
            m_code, m_out, m_err = do(["zfs", "mount", "-o", "nosuid,nodev", ds_name])  # DOOR-19
            if m_code != 0:
                logger.warning("[Storage] zfs mount %s after unlock: %s", ds_name, (m_err or m_out)[:200])


def lock_pool_here(pool_id: str, do: Run | None = None) -> dict[str, Any]:
    """Unmounts an encrypted pool and unloads its key from memory (ZFS), or closes its drives (LUKS)."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    encrypted, locked = encryption_status(pool_id, do=do)
    if not encrypted:
        raise ValueError(f"Pool {pool_id} is not encrypted.")
    if locked:
        return {"status": "already_locked", "pool_id": pool_id}
    row = _luks_row(pool_id)
    if row is not None:
        from backend.hardware.pal import pool_live, pool_luks, pool_registry

        mp = pool_live.checked(pool_id, row["fs_type"], row.get("mountpoint") or "", str(row.get("uuid") or ""), do)
        if not mp:  # in the host door: not mounted inside the storage folder as this pool
            raise RuntimeError(f"Pool {pool_id} is not mounted where Kiboto keeps it, so it was not locked.")
        u_code, u_out, u_err = do(["umount", "--", mp])
        if u_code != 0:
            raise RuntimeError(
                f"Pool {pool_id} could not be unmounted (files or apps may still be using it): {(u_err or u_out)[:200]}"
            )
        pool_registry.protect(mp, lambda cmd: do(cmd))
        pool_luks.close_all(row, do)
        return {"status": "locked", "pool_id": pool_id}
    u_code, u_out, u_err = do(["zfs", "unmount", pool_id])
    if u_code != 0:
        raise RuntimeError(
            f"Pool {pool_id} could not be unmounted (files or apps may still be using it): {(u_err or u_out)[:200]}"
        )
    k_code, k_out, k_err = do(["zfs", "unload-key", pool_id])
    if k_code != 0:
        raise RuntimeError(f"Pool {pool_id} key could not be unloaded: {(k_err or k_out)[:200]}")
    from backend.hardware.pal import pool_registry

    # its empty folder unwritable now, as at start, eject and export: else an app writes onto the system disk
    pool_registry.protect_zfs(pool_registry.find(pool_id), lambda cmd: do(cmd))
    return {"status": "locked", "pool_id": pool_id}


# --- two-step key rotation (3 Dec): the note and the drive work are in pool_key_rotation --------
def _new_key_note(pool_id: str) -> dict[str, Any] | None:
    return rot.read(KEY_DIR, pool_id)


def _save_note(pool_id: str, rec: dict[str, Any]) -> None:
    rot.write(KEY_DIR, pool_id, rec)


def _undo_new_key(pool_id: str, rec: dict[str, Any], do: Run) -> None:
    """The new key stops working; the old one stays. Only a start that confirm has not begun."""
    if rec.get("state", "pending") != "pending":
        raise ValueError("The new key is already being put in place; confirm it again to finish.")
    row = _luks_row(pool_id) if rec.get("kind") == "luks" else None
    if row is not None:
        rot.remove_new_slots(row, rec, unseal_key(pool_id, do=do) if has_saved_key(pool_id) else "", do)
    rot.drop(KEY_DIR, pool_id)


def _settle_new_key(pool_id: str, do: Run, look: bool = False) -> dict[str, Any] | None:
    """The waiting new key, after one past its time is undone (None then). For a look at the pool
    (look=True) a LUKS pool whose drives sleep is left for later and a failed undo is only logged:
    either way the new key counts as gone. A person's action raises instead, so a new start never
    replaces a note whose key is still on the drives."""
    rec = _new_key_note(pool_id)
    if rec is None or not rot.expired(rec):
        return rec
    row = _luks_row(pool_id) if rec.get("kind") == "luks" else None
    if row is not None and look and rot.drives_asleep(row):
        return None  # never woken for it
    try:
        _undo_new_key(pool_id, rec, do)
    except (RuntimeError, ValueError, OSError) as e:
        logger.warning("[Storage] %s: the unconfirmed new key could not be removed yet: %s", pool_id, e)
        if look:
            return None
        raise RuntimeError(f"The new key that was not confirmed in time could not be removed yet: {e}") from None
    logger.warning("[Storage] %s: the new recovery key was not confirmed in time; the old one stays", pool_id)
    return None


def _old_luks_key(pool_id: str, current_key: str, do: Run) -> str:
    if has_saved_key(pool_id):
        return unseal_key(pool_id, do=do)
    if current_key.strip():
        return normalize_key(current_key)
    raise ValueError("Turn on automatic unlock first: the drives take a new key only with the current one.")


def rotate_key_here(pool_id: str, do: Run | None = None, current_key: str = "") -> dict[str, Any]:
    """Step 1 of a key rotation: a new 120-bit recovery key, shown once, that works beside the old
    one until it is confirmed (confirm_key_here) within a day. A LUKS pool's drives get it as an
    extra key slot (they take it only with the current key); a ZFS pool changes nothing yet."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    encrypted, locked = encryption_status(pool_id, do=do)
    if not encrypted:
        raise ValueError(f"Pool {pool_id} is not encrypted.")
    if locked:
        raise ValueError(f"Unlock pool {pool_id} before rotating its recovery key.")
    if _settle_new_key(pool_id, do) is not None:
        raise ValueError("A new recovery key is waiting to be confirmed. Confirm it or cancel it first.")
    row = _luks_row(pool_id)
    if row is not None and row.get("luks_copy") is not None:
        from backend.hardware.pal import pool_luks

        copy = pool_luks.copy_of(row)
        if not copy or not os.path.exists(os.path.join(pool_luks.BY_UUID, copy["uuid"])):
            raise ValueError("A drive of this pool is being copied to a spare. Change its key once that has finished.")
    if row is not None and rot.replacing(row, do):
        raise ValueError("A drive of this pool is being replaced. Change its key once the rebuild has finished.")
    new_key = machine_key.new_recovery_key()
    rec = rot.new_note(pool_id, new_key, "luks" if row is not None else "zfs")
    if row is not None:
        rec["slots"] = rot.add_luks_key(row, _old_luks_key(pool_id, current_key, do), new_key, do)
    try:
        _save_note(pool_id, rec)
    except OSError:
        if row is not None:
            from backend.hardware.pal import pool_luks

            pool_luks.remove_key(row, new_key, do)  # nobody was shown it
        raise
    logger.warning("[Storage] %s: a new recovery key waits to be confirmed", pool_id)
    return {"status": "pending", "pool_id": pool_id, "recovery_key": new_key, **rot.public(rec)}


def _begin_confirm(pool_id: str, rec: dict[str, Any], new_key: str, do: Run) -> str:
    """The note says confirm has begun (nothing undoes the new key from here), then the new key is
    sealed for automatic unlock when that is on. A seal that fails puts the note back as it was."""
    rec["state"] = "confirming"
    _save_note(pool_id, rec)
    if not has_saved_key(pool_id):
        return ""
    try:
        return seal_key(pool_id, new_key, do=do, strict_pcr7=has_pcr7_lock(pool_id))
    except (RuntimeError, ValueError, OSError):
        rec["state"] = "pending"
        with contextlib.suppress(OSError):
            _save_note(pool_id, rec)
        raise


def _confirm_luks(pool_id: str, row: dict[str, Any], rec: dict[str, Any], new_key: str, do: Run) -> str:
    from backend.hardware.pal import pool_luks

    if not pool_luks.check_key(row, new_key, do):
        raise RuntimeError("The new key does not open the drives, so the old key was kept.")
    sealed_to = _begin_confirm(pool_id, rec, new_key, do)
    rot.remove_old_slots(row, rec, new_key, do, lambda: _save_note(pool_id, rec))
    return sealed_to


def _confirm_zfs(pool_id: str, rec: dict[str, Any], new_key: str, do: Run) -> tuple[str, bool]:
    """The pool takes the confirmed key. The sealed copy, if it cannot be renewed, is the old key
    and opens nothing: it goes, with its PCR 7 mark (B3-2). Returns (sealed_to, seal failed)."""
    rec["state"] = "confirming"
    _save_note(pool_id, rec)
    code, out, err = do(
        ["zfs", "change-key", "-o", "keyformat=passphrase", "-o", "keylocation=prompt", pool_id],
        feed=f"{new_key}\n{new_key}\n",
    )
    if code != 0:
        rec["state"] = "pending"
        with contextlib.suppress(OSError):
            _save_note(pool_id, rec)
        raise RuntimeError(f"Could not rotate recovery key for pool {pool_id}: {(err or out)[:240]}")
    if not has_saved_key(pool_id):
        return "", False
    try:
        return seal_key(pool_id, new_key, do=do, strict_pcr7=has_pcr7_lock(pool_id)), False
    except (RuntimeError, ValueError, OSError) as e:
        logger.warning("[Storage] %s: the new key could not be sealed: %s", pool_id, e)
        forget_key(pool_id)
        return "", True


def confirm_key_here(pool_id: str, recovery_key: str, do: Run | None = None) -> dict[str, Any]:
    """Step 2: the new key typed back (which shows it was written down right); the old key stops
    working, and automatic unlock and the key box take the new one."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    rec = _settle_new_key(pool_id, do)
    if rec is None:
        raise FileNotFoundError(
            "No new recovery key is waiting: it was confirmed, cancelled, or not confirmed in time."
        )
    try:
        new_key = normalize_key(recovery_key)
    except ValueError:
        new_key = ""
    if not rot.matches(rec, new_key):
        raise ValueError("That is not the new recovery key. Check what you wrote down and type it again.")
    row = _luks_row(pool_id)
    if row is not None:
        sealed_to, failed = _confirm_luks(pool_id, row, rec, new_key, do), False
    else:
        sealed_to, failed = _confirm_zfs(pool_id, rec, new_key, do)
    boxed = _keep_box(pool_id, new_key, do, force=True) is not False
    rot.drop(KEY_DIR, pool_id)
    logger.warning("[Storage] %s: the new recovery key is confirmed; the old one no longer works", pool_id)
    answer = {"status": "rotated", "pool_id": pool_id, "auto_unlock": bool(sealed_to), "sealed_to": sealed_to}
    if failed:
        answer["auto_unlock_failed"] = True
    if not boxed:  # the machine's recovery key would not open the pool now (OS9-STORAGE-16)
        answer["box_failed"] = True
    return answer


def cancel_key_here(pool_id: str, do: Run | None = None) -> dict[str, Any]:
    """The waiting new key is dropped now; the old one stays the pool's key."""
    pool_rules.pool_id(pool_id)
    rec = _new_key_note(pool_id)
    if rec is not None:
        _undo_new_key(pool_id, rec, do or machine_key.run)
        logger.warning("[Storage] %s: the new recovery key was cancelled; the old one still works", pool_id)
    return {"status": "cancelled", "pool_id": pool_id}


def _refuse_unconfirmed(pool_id: str, key: str) -> None:
    """A new key not confirmed yet is never sealed for automatic unlock: undone, it would open nothing."""
    rec = _new_key_note(pool_id)
    if rec and rec.get("state", "pending") == "pending" and rot.matches(rec, key):
        raise ValueError("Confirm the new recovery key first; until then the old key is the one to use.")


def set_auto_unlock_here(
    pool_id: str,
    enabled: bool,
    recovery_key: str = "",
    do: Run | None = None,
    strict_pcr7: bool = False,
    recovery_key_confirmed: bool = False,
) -> dict[str, Any]:
    """Turns TPM/machine auto-unlock on or off for an encrypted pool."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    encrypted, locked = encryption_status(pool_id, do=do)
    if not encrypted:
        raise ValueError(f"Pool {pool_id} is not encrypted.")
    if not enabled:
        forget_key(pool_id)
        _keep_box(pool_id, "", do)  # asks for its key at every start now: no box (A1)
        return {"pool_id": pool_id, "auto_unlock": False, "sealed_to": "", "strict_pcr7": False}
    if strict_pcr7 and not recovery_key_confirmed:
        raise ValueError(
            "Confirm that you have backed up the recovery key offline before enabling Strict Secure Boot Lock (PCR 7)."
        )
    if has_saved_key(pool_id) and not recovery_key.strip():
        if bool(strict_pcr7) == has_pcr7_lock(pool_id):
            return {"pool_id": pool_id, "auto_unlock": True, "sealed_to": "", "strict_pcr7": has_pcr7_lock(pool_id)}
        key = unseal_key(pool_id, do=do)
        sealed_to = seal_key(pool_id, key, do=do, strict_pcr7=bool(strict_pcr7))
        _keep_box(pool_id, key, do)
        return {"pool_id": pool_id, "auto_unlock": True, "sealed_to": sealed_to, "strict_pcr7": bool(strict_pcr7)}
    key = normalize_key(recovery_key)
    # the machine's recovery key, typed as the guide says, stands for the pool's own (A3): sealed as
    # it was typed, it opened nothing at the next start
    key = _key_from_box(pool_id, key, do) or key
    _refuse_unconfirmed(pool_id, key)
    luks = _luks_row(pool_id)
    if luks is not None and not locked:
        from backend.hardware.pal import pool_luks

        if not pool_luks.check_key(luks, key, do):  # never seal a key that would not open the drives
            raise ValueError("That recovery key did not unlock this pool.")
    elif not locked:
        # ZFS checks a key without loading it, also while it is loaded: never seal one it refuses
        code, _out, _err = do(["zfs", "load-key", "-n", pool_id], feed=key + "\n")
        if code != 0:
            raise ValueError("That recovery key did not unlock this pool.")
    if locked:
        res = unlock_pool_here(pool_id, recovery_key=key, remember=True, use_saved=False, do=do)
        if strict_pcr7:
            sealed_to = seal_key(pool_id, key, do=do, strict_pcr7=True)
            _keep_box(pool_id, key, do)  # tied to PCR 7 now: the box goes
            res = {**res, "sealed_to": sealed_to, "strict_pcr7": True}
        return res
    sealed_to = seal_key(pool_id, key, do=do, strict_pcr7=bool(strict_pcr7))
    _keep_box(pool_id, key, do)
    return {"pool_id": pool_id, "auto_unlock": True, "sealed_to": sealed_to, "strict_pcr7": bool(strict_pcr7)}


AUTO_UNLOCK_OFF = "locked (auto-unlock off)"  # unlock_at_boot: the pool asks for its key, as chosen
# unlock_at_boot: the key sealed to this machine is not the pool's key now (STORAGE-12 c)
STORED_KEY_REFUSED = (
    "the key stored on this machine does not open it: its key was changed, perhaps from another copy of "
    "the system. Unlock it with its recovery key"
)


def unlock_at_boot(pool_id: str, do: Run | None = None) -> str:
    """Attempts to unlock one encrypted ZFS pool at boot using its sealed credential.
    Returns '' when unlocked or not encrypted, or a short reason when still locked."""
    do = do or machine_key.run
    try:
        encrypted, locked = encryption_status(pool_id, do=do)
    except (ValueError, RuntimeError) as e:
        return str(e)
    if not encrypted or not locked:
        return ""
    if not has_saved_key(pool_id):
        return AUTO_UNLOCK_OFF
    try:
        unlock_pool_here(pool_id, use_saved=True, do=do)
        return ""
    except KeyRefused:
        logger.error("[Storage] Pool %s stayed locked at boot: %s", pool_id, STORED_KEY_REFUSED)
        return STORED_KEY_REFUSED
    except (ValueError, RuntimeError) as e:
        logger.warning("[Storage] Pool %s stayed locked at boot: %s", pool_id, e)
        return str(e)


def unlock_all_at_boot(rows: list[dict[str, Any]] | None = None, do: Run | None = None) -> dict[str, str]:
    """Unlocks every recorded ZFS pool that has a sealed auto-unlock credential at boot."""
    from backend.hardware.pal import pool_registry

    out: dict[str, str] = {}
    for row in rows if rows is not None else pool_registry.load():
        if row.get("ejected") or (row.get("fs_type") != "zfs" and not row.get("luks")):
            continue
        name = str(row.get("name") or "")
        if name:
            out[name] = unlock_at_boot(name, do=do)
    return out


# --- door-routed client functions --------------------------------------------------------------
def key_status(pool_id: str) -> dict[str, Any]:
    return door.via("storage.pool_key_status", key_status_here, pool_id=pool_id)


def unlock_pool(
    pool_id: str, recovery_key: str = "", remember: bool = False, use_saved: bool = False
) -> dict[str, Any]:
    return door.via(
        "storage.unlock_pool",
        unlock_pool_here,
        pool_id=pool_id,
        recovery_key=recovery_key,
        remember=bool(remember),
        use_saved=bool(use_saved),
    )


def lock_pool(pool_id: str) -> dict[str, Any]:
    return door.via("storage.lock_pool", lock_pool_here, pool_id=pool_id)


def rotate_key(pool_id: str, *, current_key: str = "") -> dict[str, Any]:
    return door.via("storage.rotate_pool_key", rotate_key_here, pool_id=pool_id, current_key=current_key)


def confirm_key(pool_id: str, recovery_key: str) -> dict[str, Any]:
    return door.via("storage.confirm_pool_key", confirm_key_here, pool_id=pool_id, recovery_key=recovery_key)


def cancel_key(pool_id: str) -> dict[str, Any]:
    return door.via("storage.cancel_pool_key", cancel_key_here, pool_id=pool_id)


def set_auto_unlock(
    pool_id: str,
    enabled: bool,
    recovery_key: str = "",
    *,
    strict_pcr7: bool = False,
    recovery_key_confirmed: bool = False,
) -> dict[str, Any]:
    return door.via(
        "storage.pool_auto_unlock",
        set_auto_unlock_here,
        pool_id=pool_id,
        enabled=bool(enabled),
        recovery_key=recovery_key,
        strict_pcr7=bool(strict_pcr7),
        recovery_key_confirmed=bool(recovery_key_confirmed),
    )
