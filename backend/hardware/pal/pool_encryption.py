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
from backend.hardware.pal import pool_rules

KEY_DIR = "/etc/kiboto/keys/pools"
CRED_PREFIX = "kiboto-pool-"
ENCRYPTION_ALGO = "aes-256-gcm"
MIN_PASSPHRASE_LEN = 8
Run = Callable[..., tuple[int, str, str]]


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


def _keep_box(pool_id: str, key: str, do: Run, force: bool = False) -> None:
    """The pool's key box (A1) as its unlock setting says: with this key for a pool that unlocks by
    itself and is not tied to PCR 7 (made when missing or another install's, renewed with `force`
    after a rotation); none for a pool that asks for its key at every start."""
    from backend.hardware.pal import pool_keybox, pool_registry

    row = pool_registry.find(pool_id) or {"name": pool_id, "fs_type": "zfs"}
    try:
        if not has_saved_key(pool_id) or has_pcr7_lock(pool_id):
            pool_keybox.remove(row, do)
        elif force or not pool_keybox.is_current(pool_keybox.from_pool(row, do), do):
            pool_keybox.store(row, key, do)
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Storage] The key box of %s was not kept up: %s", pool_id, e)


def _box_after_unlock(pool_id: str, key: str, do: Run) -> None:
    """An unlock renews the box of a pool that unlocks by itself, and never takes a box away. On a
    machine after a new system disk no key is sealed yet, and the unlock with the machine's recovery
    key (as the guide says) removed the very box that had opened it (A3); only turning automatic
    unlock off, or the PCR 7 lock, takes it away."""
    if has_saved_key(pool_id):
        _keep_box(pool_id, key, do)


def _key_from_box(pool_id: str, typed: str, do: Run) -> str:
    """The pool's key, when what was typed is the machine's recovery key rather than the pool's (A1)."""
    from backend.hardware.pal import pool_keybox, pool_registry

    row = pool_registry.find(pool_id) or {"name": pool_id, "fs_type": "zfs"}
    return pool_keybox.open_box(pool_keybox.from_pool(row, do), typed)


def _luks_unlock(row: dict[str, Any], key: str, do: Run) -> None:
    """Opens the pool's drives with the key, then mounts it as at start."""
    from backend.hardware.pal import pool_luks, pool_registry

    do(["udevadm", "settle", "--timeout=10"])  # at start the drives' /dev/disk/by-uuid links may still come
    pool_luks.open_all(row, key, do)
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
    if old_id == new_id or not has_saved_key(old_id):
        return False
    key = unseal_key(old_id, do=do)
    seal_key(new_id, key, do=do, strict_pcr7=has_pcr7_lock(old_id))
    forget_key(old_id)
    return True


def key_status_here(pool_id: str) -> dict[str, Any]:
    pool_rules.pool_id(pool_id)
    return {
        "pool_id": pool_id,
        "auto_unlock": has_saved_key(pool_id),
        "strict_pcr7": has_pcr7_lock(pool_id),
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
    row = _luks_row(pool_id)
    if row is not None:
        _luks_unlock(row, key, do)
        sealed = seal_key(pool_id, key, do=do) if remember and not use_saved else ""
        _box_after_unlock(pool_id, key, do)
        return {"status": "unlocked", "pool_id": pool_id, "auto_unlock": has_saved_key(pool_id), "sealed_to": sealed}
    code, out, err = do(["zfs", "load-key", pool_id], feed=key + "\n")
    if code != 0:
        msg = (err or out or "zfs load-key failed").strip()
        if "incorrect key" in msg.lower():
            raise ValueError("That recovery key did not unlock this pool.")
        raise RuntimeError(f"Pool {pool_id} could not be unlocked: {msg[:240]}")
    _mount_zfs_pool_datasets(pool_id, do)
    sealed_to = ""
    if remember and not use_saved:
        sealed_to = seal_key(pool_id, key, do=do)
    _box_after_unlock(pool_id, key, do)
    return {
        "status": "unlocked",
        "pool_id": pool_id,
        "auto_unlock": has_saved_key(pool_id),
        "sealed_to": sealed_to,
    }


def _mount_zfs_pool_datasets(pool_id: str, do: Run) -> None:
    """Mounts only unmounted canmount=on datasets belonging to `pool_id` (never touches other pools)."""
    l_code, l_out, l_err = do(["zfs", "list", "-H", "-o", "name,mounted,canmount", "-r", pool_id])
    if l_code != 0:
        m_code, m_out, m_err = do(["zfs", "mount", pool_id])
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
            m_code, m_out, m_err = do(["zfs", "mount", ds_name])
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
        from backend.hardware.pal import pool_luks, pool_registry

        u_code, u_out, u_err = do(["umount", row["mountpoint"]])
        if u_code != 0:
            raise RuntimeError(
                f"Pool {pool_id} could not be unmounted (files or apps may still be using it): {(u_err or u_out)[:200]}"
            )
        pool_registry.protect(row["mountpoint"], lambda cmd: do(cmd))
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
    return {"status": "locked", "pool_id": pool_id}


def rotate_key_here(pool_id: str, do: Run | None = None, current_key: str = "") -> dict[str, Any]:
    """Generates a new 120-bit recovery key, applies `zfs change-key` (or changes every LUKS drive's
    key), and updates TPM auto-unlock."""
    pool_rules.pool_id(pool_id)
    do = do or machine_key.run
    encrypted, locked = encryption_status(pool_id, do=do)
    if not encrypted:
        raise ValueError(f"Pool {pool_id} is not encrypted.")
    if locked:
        raise ValueError(f"Unlock pool {pool_id} before rotating its recovery key.")
    new_key = machine_key.new_recovery_key()
    row = _luks_row(pool_id)
    if row is not None:
        from backend.hardware.pal import pool_luks

        had_saved = has_saved_key(pool_id)
        if had_saved:
            old_key = unseal_key(pool_id, do=do)
        elif current_key.strip():
            old_key = normalize_key(current_key)
        else:
            raise ValueError("Turn on automatic unlock first: the drives take a new key only with the current one.")
        # the new key is added and sealed before the old one goes: a stop half-way leaves the old one
        # opening the drives (and sealed), never a key nobody was shown
        pool_luks.change_key(row, old_key, new_key, do, remove_old=False)
        sealed_to = ""
        if had_saved:
            try:
                sealed_to = seal_key(pool_id, new_key, do=do, strict_pcr7=has_pcr7_lock(pool_id))
            except (RuntimeError, ValueError, OSError):
                pool_luks.remove_key(row, new_key, do)  # nobody was shown it: the old key stays the one
                raise
        pool_luks.remove_key(row, old_key, do)
        _keep_box(pool_id, new_key, do, force=True)
        return {
            "status": "rotated",
            "pool_id": pool_id,
            "recovery_key": new_key,
            "auto_unlock": bool(sealed_to),
            "sealed_to": sealed_to,
        }
    code, out, err = do(
        ["zfs", "change-key", "-o", "keyformat=passphrase", "-o", "keylocation=prompt", pool_id],
        feed=f"{new_key}\n{new_key}\n",
    )
    if code != 0:
        raise RuntimeError(f"Could not rotate recovery key for pool {pool_id}: {(err or out)[:240]}")
    # the pool takes only the new key from here on: it is answered whatever happens next (B3-2).
    # The sealed copy, if it cannot be renewed, is the old key and opens nothing: it goes, with its
    # PCR 7 mark, and the key box follows what is left (none for a pool that asks at each start)
    sealed_to, failed = "", False
    if has_saved_key(pool_id):
        try:
            sealed_to = seal_key(pool_id, new_key, do=do, strict_pcr7=has_pcr7_lock(pool_id))
        except (RuntimeError, ValueError, OSError) as e:
            logger.warning("[Storage] %s: the new key could not be sealed: %s", pool_id, e)
            failed = True
            forget_key(pool_id)
    _keep_box(pool_id, new_key, do, force=True)
    answer = {
        "status": "rotated",
        "pool_id": pool_id,
        "recovery_key": new_key,
        "auto_unlock": bool(sealed_to),
        "sealed_to": sealed_to,
    }
    if failed:
        answer["auto_unlock_failed"] = True
    return answer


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
        return "locked (auto-unlock off)"
    try:
        unlock_pool_here(pool_id, use_saved=True, do=do)
        return ""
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
