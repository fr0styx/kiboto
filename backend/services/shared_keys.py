"""Drive keys in one place that every copy of the system shares (STORAGE-12).

A pool's key sealed to the machine lives in /etc/kiboto/keys/pools (pool_encryption.KEY_DIR), and
/etc is part of the system's subvolume @rootfs. Each copy of the system kept before an update
(boot_environments) is a snapshot of @rootfs, so it carried the keys of its day: after a new key
(rotate, renew, replace), starting an older copy brought the old key back, and the pool stayed
locked.

On a btrfs system disk the keys now live in a subvolume of their own, @kiboto-keys, beside @rootfs
and Docker's @docker, mounted at the same path. A snapshot of @rootfs never holds it, and every
copy mounts it, so every copy sees today's keys and a key changed in any of them is the same in all.
Nothing else changes: whatever writes or reads a key does so at the same path as before.

The move is made once, by root at start (the boot unit, before pools are unlocked), in two steps:

1. The keys are copied into @kiboto-keys, and each copy is opened and tried on its pool (a test that
   opens nothing: `zfs load-key -n`, `cryptsetup open --test-passphrase`). Only when every pool
   opens with its key from the new place are the mount lines written, into @rootfs's fstab and each
   copy's, and the new place mounted. Until then the keys stay where they were and the next start
   tries again.
2. At the next start, with the new place mounted by fstab, each key is tried once more from there;
   then the old copy under the mount, in @rootfs, is removed (the copies keep theirs, unseen under
   the mount). A mark in the new place says the move is done.

A ZFS or ext4 system disk has no copies to start from, and nothing moves there. Root's work."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from typing import Any

from backend import machine_key
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json
from backend.hardware.pal import pool_encryption
from backend.services import boot_environments

SUBVOL = "@kiboto-keys"
MOUNT_OPTS = f"subvol={SUBVOL},nodev,nosuid,noexec"
# nofail: a start never stops at the keys' mount; ordered before the unit that opens the pools
FSTAB_OPTS = MOUNT_OPTS + ",nofail,x-systemd.before=kiboto-pools.service"
FSTAB_NOTE = "# Kiboto: drive keys, the same in every copy of the system (STORAGE-12)"
DONE_MARK = ".moved"
REFUSED_NOTE = "stored-keys.json"  # in DATA_DIR/storage: the stored keys that opened nothing at this start
REPORTED = "stored-keys-reported"
Run = Callable[..., tuple[int, str, str]]


def key_dir() -> str:
    return pool_encryption.KEY_DIR


def fstab_line(uuid: str) -> str:
    return f"UUID={uuid}\t{key_dir()}\tbtrfs\t{FSTAB_OPTS}\t0\t0"


def with_keys_line(text: str, uuid: str) -> str:
    """The fstab with the keys' mount line; as it is when it has a line for that folder already."""
    for line in text.splitlines():
        fields = line.split()
        if len(fields) >= 2 and not line.lstrip().startswith("#") and fields[1] == key_dir():
            return text
    body = text if not text or text.endswith("\n") else text + "\n"
    return f"{body}{FSTAB_NOTE}\n{fstab_line(uuid)}\n"


def is_shared(mounts_text: str | None = None) -> bool:
    """Whether the keys' folder is the shared subvolume now (the mounts say so)."""
    raw = boot_environments._read_proc_mounts() if mounts_text is None else mounts_text
    for line in raw.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[1] == key_dir() and parts[2] == "btrfs":
            if boot_environments._subvol(parts[3]) == SUBVOL:
                return True
    return False


def _keyed(folder: str) -> list[str]:
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [n[: -len(".cred")] for n in names if n.endswith(".cred")]


def _unseal_at(folder: str, pool_id: str, do: Run) -> str:
    code, out, _ = do(
        [
            "systemd-creds",
            "decrypt",
            f"--name={pool_encryption.cred_name(pool_id)}",
            os.path.join(folder, f"{pool_id}.cred"),
            "-",
        ]
    )
    key = (out or "").strip()
    return key if code == 0 and len(key) >= pool_encryption.MIN_PASSPHRASE_LEN else ""


def opens(pool_id: str, key: str, do: Run) -> str:
    """ "" when `key` opens the pool (tried without opening anything), else why not."""
    from backend.hardware.pal import pool_luks, pool_registry

    row = pool_registry.find(pool_id)
    if row is not None and row.get("luks"):
        try:
            return "" if pool_luks.check_key(row, key, do) else "the key does not open its drives"
        except (OSError, IndexError, KeyError):
            return "its drives are not here"
    try:
        encrypted, locked = pool_encryption.zfs_encryption_status(pool_id, do=do)
    except (ValueError, RuntimeError):
        return "the pool is not here"
    if not encrypted:
        return "the pool is not encrypted"
    if not locked:
        return "the pool is open already, so its key can't be tried"
    code, out, err = do(["zfs", "load-key", "-n", pool_id], feed=key + "\n")
    return "" if code == 0 else ((err or out or "zfs load-key -n failed").strip()[:200] or "refused")


def _copy_in(src: str, dst: str) -> None:
    """The keys' folder as it is, into the new place: each file whole, synced, root's only."""
    os.chmod(dst, 0o700)
    names = {n for n in os.listdir(src) if os.path.isfile(os.path.join(src, n)) and not n.endswith(".part")}
    for name in names:
        with open(os.path.join(src, name), "rb") as f:
            data = f.read()
        part = os.path.join(dst, name + ".part")
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, os.path.join(dst, name))
    for name in os.listdir(dst):  # half-written files an earlier try left; a key is never removed here
        if name.endswith(".part") and name[: -len(".part")] not in names:
            with contextlib.suppress(OSError):
                os.remove(os.path.join(dst, name))
    pool_encryption._fsync_path(dst)


def _recorded(pool_id: str) -> bool:
    """A pool Kiboto has (not ejected): only its key must prove itself. A key left from a pool that
    is gone is moved with the rest but holds nothing up."""
    from backend.hardware.pal import pool_registry

    row = pool_registry.find(pool_id)
    return row is not None and not row.get("ejected")


def _prove(new: str, old: str | None, do: Run) -> dict[str, str]:
    """Each pool whose key in `new` does not open it (and the same key as in `old`, when given)."""
    waiting = {}
    for pool_id in filter(_recorded, _keyed(old if old is not None else new)):
        key = _unseal_at(new, pool_id, do)
        if not key:
            waiting[pool_id] = "its key could not be opened in the new place"
        elif old is not None and key != _unseal_at(old, pool_id, do):
            waiting[pool_id] = "its key in the new place is not the one it had"
        else:
            why = opens(pool_id, key, do)
            if why:
                waiting[pool_id] = why
    return waiting


def _write_fstab(path: str, uuid: str) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return False
    new = with_keys_line(text, uuid)
    if new != text:
        boot_environments._write(path, new)
    return True


def move(do: Run | None = None, layout: dict[str, Any] | None = None, top: str = "") -> dict[str, Any]:
    """The one-time move, a step at each start until done (see the module's words). Never raises:
    the pools are opened after it either way."""
    try:
        return _move(do or machine_key.run, layout, top or boot_environments.TOP)
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Keys] The drive keys were not moved to the shared place: %s", e)
        return {"status": "error", "error": str(e)}


def _move(do: Run, layout: dict[str, Any] | None, top: str) -> dict[str, Any]:
    layout = layout if layout is not None else boot_environments.detect_root_layout()
    root_subvol = str(layout.get("root_subvol") or "")
    if layout.get("root_fs") != "btrfs" or not root_subvol:
        return {"status": "not_needed"}
    shared = is_shared()
    if shared and os.path.exists(os.path.join(key_dir(), DONE_MARK)):
        return {"status": "done"}
    if not shared and layout.get("started_from_copy"):
        return {"status": "not_needed"}  # moved from the current system, never from a copy
    source = str(layout.get("root_source") or "")
    with boot_environments._acquire_top_lock():
        os.makedirs(top, mode=0o700, exist_ok=True)
        code, _, err = do(["mount", "-o", "subvolid=5", source, top])
        if code != 0:
            raise RuntimeError(f"the system disk's top level could not be mounted: {err or code}")
        try:
            return _finish(do, top, root_subvol) if shared else _first_step(do, top, root_subvol, source)
        finally:
            do(["umount", top])


def _first_step(do: Run, top: str, root_subvol: str, source: str) -> dict[str, Any]:
    new = os.path.join(top, SUBVOL)
    fstab = boot_environments._read_first(os.path.join(top, root_subvol, "etc", "fstab"))
    if os.path.exists(os.path.join(new, DONE_MARK)) or mount_missing(fstab, ""):
        # an earlier start moved the keys (and may have finished): the place did not mount at this start
        # (a broken fstab line, a failed mount). Nothing is copied over it from the system's own folder,
        # which is empty or older, and it is not mounted here, so the boot step says it is missing.
        logger.warning("[Keys] The shared place of the drive keys is not mounted; its keys are left as they are")
        return {"status": "place_missing"}
    if not os.path.isdir(new):
        code, _, err = do(["btrfs", "subvolume", "create", new])
        if code != 0:
            raise RuntimeError(f"the keys' subvolume could not be made: {err or code}")
    os.makedirs(key_dir(), mode=0o700, exist_ok=True)
    _copy_in(key_dir(), new)
    waiting = _prove(new, key_dir(), do)
    if waiting:
        for pool_id, why in waiting.items():
            logger.warning("[Keys] %s: its key stays where it was for now: %s", pool_id, why)
        return {"status": "waiting", "waiting": waiting}
    code, uuid, _ = do(["blkid", "-s", "UUID", "-o", "value", source])
    uuid = (uuid or "").strip()
    if code != 0 or not uuid:
        raise RuntimeError("the system disk's UUID could not be read")
    if not _write_fstab(os.path.join(top, root_subvol, "etc", "fstab"), uuid):
        raise RuntimeError("the system's fstab could not be read")
    copies = []
    for name in sorted(os.listdir(top)):
        if name.startswith("@" + boot_environments.BOOT_ENV_PREFIX) or name == boot_environments.STAGED:
            os.makedirs(os.path.join(top, name, key_dir().lstrip("/")), mode=0o700, exist_ok=True)
            if _write_fstab(os.path.join(top, name, "etc", "fstab"), uuid):
                copies.append(name)
    code, _, err = do(["mount", "-o", MOUNT_OPTS, source, key_dir()])
    if code != 0:
        raise RuntimeError(f"the keys' subvolume could not be mounted: {err or code}")
    logger.info("[Keys] The drive keys are in the shared place now; %d copies of the system use it", len(copies))
    return {"status": "shared", "copies": copies}


def _finish(do: Run, top: str, root_subvol: str) -> dict[str, Any]:
    old = os.path.join(top, root_subvol, key_dir().lstrip("/"))
    if _keyed(old):
        waiting = _prove(key_dir(), None, do)
        if waiting:
            for pool_id, why in waiting.items():
                logger.warning("[Keys] %s: the old copy of the keys is kept for now: %s", pool_id, why)
            return {"status": "waiting", "waiting": waiting}
        for name in os.listdir(old):
            with contextlib.suppress(OSError):
                os.remove(os.path.join(old, name))
    with open(os.path.join(key_dir(), DONE_MARK), "w", encoding="utf-8") as f:
        f.write("1\n")
    logger.info("[Keys] The move of the drive keys is done; the old copy is removed")
    return {"status": "finished"}


def mount_missing(fstab_text: str | None = None, mounts_text: str | None = None) -> bool:
    """fstab names the shared place but it is not mounted: every key is missing at this start."""
    if fstab_text is None:
        fstab_text = boot_environments._read_first("/etc/fstab")
    named = any(
        len(f := line.split()) >= 2 and not line.lstrip().startswith("#") and f[1] == key_dir()
        for line in fstab_text.splitlines()
    )
    return named and not is_shared(mounts_text)


# --- (c) a stored key that does not open its pool, said at start -----------------------------------
def _euid() -> int:
    return os.geteuid() if hasattr(os, "geteuid") else -1


def _data_owner(data_dir: str) -> tuple[int, int] | None:
    """(uid, gid) of the data folder's owner; None when root owns it or it can't be read."""
    try:
        st = os.stat(data_dir)
    except OSError:
        return None
    return None if st.st_uid == 0 else (st.st_uid, st.st_gid)


def _boot_id() -> str:
    """This start of the machine (the kernel's own id, new at every boot); "" where there is none."""
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return ""


def note_refused(data_dir: str, refused: dict[str, str], at: float, place_missing: bool = False) -> None:
    """Root at boot: the pools whose stored key opened nothing, and whether the shared place of the
    keys did not mount (so no stored key was there at all), for Kiboto to say. The note goes to
    whoever owns the data folder (owner-only, 0600), so the web process under its own user reads it."""
    folder = os.path.join(data_dir, "storage")
    note = os.path.join(folder, REFUSED_NOTE)
    if not refused and not place_missing and not os.path.exists(note):
        return
    os.makedirs(folder, exist_ok=True)
    doc: dict[str, Any] = {"at": at, "boot": _boot_id(), "refused": refused}
    if place_missing:
        doc["place_missing"] = True
    atomic_write_json(note, doc)
    _to_the_data_owner(data_dir, (folder, note))


def _to_the_data_owner(data_dir: str, paths: tuple[str, ...]) -> None:
    """Root's note belongs to the data folder's owner, as the pool record does (pool_registry): as
    root's own file the web process, once it runs as its own user, could not read it, and no event or
    notification followed a stored key that opened nothing. Nothing changes where root owns the folder
    (the web process is root too); never through a link."""
    owner = _data_owner(data_dir) if _euid() == 0 else None
    if owner is None:
        return
    for path in paths:
        try:
            os.chown(path, owner[0], owner[1], follow_symlinks=False)
        except OSError as e:
            logger.warning("[Keys] %s could not be given to the data folder's owner: %s", path, e)


def report_refused(data_dir: str) -> list[str]:
    """Kiboto at start: an event and a notification, once per start of the machine, for each pool
    whose stored key did not open it, and one when the keys' shared place did not mount. Returns
    those pools."""
    note = read_json(os.path.join(data_dir, "storage", REFUSED_NOTE), {}) or {}
    note = note if isinstance(note, dict) else {}
    got = note.get("refused")
    refused: dict[str, Any] = got if isinstance(got, dict) else {}
    place_missing = note.get("place_missing") is True
    if not refused and not place_missing:
        return []
    # said once per start of the machine: Kiboto restarted alone starts the boot step again, which
    # notes the same refusal anew, and that must not say it twice
    boot = str(note.get("boot") or "")
    at = f"{boot}:{','.join(sorted(str(p) for p in refused))}" if boot else str(note.get("at") or "")
    at += ":keys" if place_missing else ""
    seen = os.path.join(data_dir, "storage", REPORTED)
    with contextlib.suppress(OSError), open(seen, encoding="utf-8") as f:
        if f.read().strip() == at:
            return []
    from backend.state import add_event, event_text

    if place_missing:
        _say_place_missing(at)
    pools = sorted(str(p) for p in refused)
    for pool in pools:
        title = "Stored key did not open a pool"
        message = (
            f"The key stored on this machine did not open pool {pool}, so it stayed locked. Its key was "
            "changed, perhaps from another copy of the system. Unlock it with its recovery key."
        )
        add_event("error", title, message, event_text("pool_not_opened", pool=pool))
        try:
            from backend.services.notifications import send_notification

            send_notification(
                title,
                message,
                level="warning",
                event_type="storage",
                dedup_key=f"stored-key-{pool}-{at}",
                record=False,
                entry={"level": "error", "details": event_text("pool_not_opened", pool=pool)},
                text=event_text("pool_not_opened", pool=pool),
            )
        except (OSError, RuntimeError, ValueError, TypeError) as e:  # a failing channel never stops the start
            logger.warning("[Keys] Could not send the notification for pool %s: %s", pool, e)
    with contextlib.suppress(OSError), open(seen, "w", encoding="utf-8") as f:
        f.write(at)
    return pools


def _say_place_missing(at: str) -> None:
    """The keys' shared place did not mount at this start: one event and one notification."""
    from backend.state import add_event, event_text

    title = "Stored drive keys not found"
    message = (
        "The place on the system disk that holds this machine's stored drive keys did not mount at this "
        "start, so no encrypted pool was opened by its stored key. Unlock each pool with its recovery "
        "key, and restart the machine to bring the stored keys back."
    )
    add_event("error", title, message, event_text("pool_not_opened_keys"))
    try:
        from backend.services.notifications import send_notification

        send_notification(
            title,
            message,
            level="warning",
            event_type="storage",
            dedup_key=f"stored-keys-place-{at}",
            record=False,
            entry={"level": "error", "message": message, "details": event_text("pool_not_opened_keys")},
            text=event_text("pool_not_opened_keys"),
        )
    except (OSError, RuntimeError, ValueError, TypeError) as e:  # a failing channel never stops the start
        logger.warning("[Keys] Could not send the notification for the stored keys' place: %s", e)
