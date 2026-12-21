"""Shared folders encrypted as a whole on a ZFS pool: the ZFS engine of "Encrypted shared folder".

Each one is a ZFS dataset of its own, a direct child of its pool's top dataset, made with native
AES-256-GCM encryption and `keyformat=hex`. Its key is the folder's random 32-byte key
(folder_keyslots), which is never kept unwrapped: a box of unlock slots holds it wrapped by the
folder's password and by its recovery key. The box is a user property of the dataset itself
(org.kiboto:folderbox, beside its id in org.kiboto:folderid), so it can be read while the folder
is locked and goes wherever the dataset goes.

- Locked: the key is not loaded and the dataset is not mounted. It is made with canmount=noauto,
  so nothing mounts it at start or when its pool is unlocked; its empty folder in the pool is made
  unwritable, so nothing lands there in plain text while it is locked.
- Unlocked: the key is opened from the box with the password or the recovery key, loaded, and the
  dataset mounted at the shared folder's own path.
- A new password rewraps the box only: nothing on the drives changes, so it is instant.
- A new recovery key replaces the recovery slot; the folder key stays.

- People's own passwords ("person" slots, encrypted_share_people) are added, replaced and taken
  out by fenc.slots: a person's slot is added only with the folder's password, its recovery key or
  that person's own password as it is now; taking slots out needs no secret (it only takes ways in
  away). Each change is written only while the box is still the one the caller read.

Root's work, in the host door (ADR 0006): fenc.create, fenc.unlock, fenc.lock, fenc.password,
fenc.new_recovery, fenc.seal (open at start, sealed to the TPM: folder_seal) and fenc.slots. The door takes a
pool's name and a folder's name only; it finds the pool among the kernel's mounts inside the storage
folder, never in a list the web process writes. The key travels on stdin only, never on a command line or in the
environment, and no secret is logged."""

from __future__ import annotations

import hashlib
import os
import re
import threading
from collections.abc import Callable
from typing import Any

from backend import config, door, door_places
from backend.config import logger
from backend.hardware.pal import pool_rules
from backend.services import folder_keyslots

BOX_PROP = "org.kiboto:folderbox"
ID_PROP = "org.kiboto:folderid"
ALGO = "aes-256-gcm"
MIN_PASSWORD = 12
MAX_PASSWORD = 256
# a folder's name as a dataset's last part: no space, no leading dot or dash (never read as an option)
NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
FOLDER_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# folders Kiboto keeps on a pool for itself: never an encrypted shared folder
RESERVED = frozenset({"homes", "appdata", "apps", "vms", "isos", "domains", "system", "backups", "lost+found"})
WRONG = "That password or recovery key does not open this folder."
MOUNTINFO = "/proc/self/mountinfo"  # the kernel's list of mounts (tests point it elsewhere)
BUSY = "Something still has a file open in this folder. Close it on every computer and lock the folder again."
CHANGED = "This folder's key box was changed meanwhile, so nothing was changed. Try again."
# a person named in a slot, as accounts are named (never read as an option)
PERSON = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
# one change of a key box at a time in the door: what is read is what is replaced
_BOX_LOCK = threading.RLock()
Run = Callable[..., tuple[int, str, str]]


def run(cmd: list[str], feed: bytes | None = None) -> tuple[int, str, str]:
    """A storage tool with an optional key on stdin (as hex: keyformat=hex); (exit code, output,
    errors). Started through machine_key.run, a runner ADR 0006 already counts (it feeds stdin)."""
    from backend import machine_key

    return machine_key.run(cmd, feed.hex() + "\n" if feed is not None else None, 120)


# --- what may be named --------------------------------------------------------------------------
def check_name(name: str) -> str:
    if not NAME.match(name or "") or name.lower() in RESERVED:
        raise ValueError(
            "An encrypted folder's name uses letters, digits, '.', '-' and '_' (at most 64), and is not one "
            "of the folders Kiboto keeps on a pool for itself."
        )
    return name


def check_password(password: str) -> str:
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"An encrypted folder's password has at least {MIN_PASSWORD} characters.")
    return password


def pool_top(pool_id: str, mountinfo: str = "") -> str:
    """The folder a ZFS pool's top dataset is mounted on now, strictly inside the storage folder, as
    the kernel says; ValueError when it is not mounted there."""
    pool_rules.pool_name(pool_id)
    mountinfo = mountinfo or MOUNTINFO
    root = os.path.realpath(config.POOL_PATH).rstrip(os.sep)
    tops = set(door_places.live_pools(mountinfo))
    for mp, source in door_places.sources(mountinfo):
        if source == pool_id and mp in tops and mp.startswith(root + os.sep):
            return mp
    raise ValueError(f"The pool {pool_id} is not open here, so no encrypted folder on it can be used now.")


def place(pool_id: str, name: str, mountinfo: str = "") -> tuple[str, str]:
    """(dataset, folder) of the encrypted folder `name` on the pool `pool_id`: a direct child of the
    pool's top dataset, at the folder of that name in the pool's own folder; never where the door
    keeps people's homes, the apps or the machines."""
    check_name(name)
    top = pool_top(pool_id, mountinfo)
    path = os.path.join(top, name)
    for kind in door_places.KINDS:
        kept = door_places.recorded(kind)
        if kept and (kept == path or kept.startswith(path + os.sep)):
            raise ValueError("Kiboto keeps its own folders there, so it can't be an encrypted folder.")
    return f"{pool_id}/{name}", path


def mounted_at(dataset: str, mountinfo: str = "") -> str:
    """Where the kernel has `dataset` mounted ("" when nowhere)."""
    return next((mp for mp, source in door_places.sources(mountinfo or MOUNTINFO) if source == dataset), "")


# --- reading a folder ---------------------------------------------------------------------------
def _props(dataset: str, do: Run) -> dict[str, str]:
    """The properties this engine reads, {} when there is no such dataset."""
    names = ",".join(("encryption", "keystatus", "mounted", BOX_PROP, ID_PROP))
    code, out, _ = do(["zfs", "get", "-H", "-p", "-o", "property,value", names, dataset])
    if code != 0:
        return {}
    found = {}
    for line in out.splitlines():
        key, _, value = line.partition("\t")
        found[key.strip()] = value.strip()
    return found


def _ours(dataset: str, do: Run) -> dict[str, str]:
    """The properties of an encrypted folder Kiboto made; ValueError for anything else."""
    p = _props(dataset, do)
    if not p:
        raise LookupError(f"There is no encrypted folder {dataset.split('/', 1)[-1]} on this pool.")
    if p.get("encryption", "off") in ("", "off", "-") or p.get(BOX_PROP, "-") in ("", "-"):
        raise ValueError("That folder is not one of Kiboto's encrypted folders.")
    if p.get(ID_PROP, "-") == "-" or not FOLDER_ID.match(p.get(ID_PROP, "")):  # "-": no such property
        raise ValueError("That folder is not one of Kiboto's encrypted folders.")
    return p


def _open_key(p: dict[str, str], secret: str) -> bytes:
    try:
        return folder_keyslots.unwrap(p[BOX_PROP], p[ID_PROP], secret)
    except ValueError:  # WrongSecret, or a box that is not one: the same words
        raise ValueError(WRONG) from None


def box_digest(box: str) -> str:
    """What names a key box as it is now, for a change asked from outside (fenc.slots' box_was)."""
    return hashlib.sha256(box.encode("utf-8")).hexdigest()


def _set_box(dataset: str, box: str, do: Run, was: str) -> None:
    """The new box, written only while the dataset still holds `was` (compare and set): two changes
    at once never overwrite each other; the second is refused with CHANGED."""
    with _BOX_LOCK:
        if _props(dataset, do).get(BOX_PROP) != was:
            raise RuntimeError(CHANGED)
        code, out, err = do(["zfs", "set", f"{BOX_PROP}={box}", dataset])
    if code != 0:
        raise RuntimeError(f"The folder's key box could not be written: {(err or out)[:200]}")


def _mount(dataset: str, path: str, do: Run) -> None:
    """Mounts the unlocked dataset and checks the kernel has it at the shared folder's own path."""
    if not mounted_at(dataset):
        code, out, err = do(["zfs", "mount", "-o", "nosuid,nodev", dataset])
        if code != 0:
            raise RuntimeError(f"The folder was unlocked but not opened: {(err or out)[:200]}")
    where = mounted_at(dataset)
    if where and os.path.normpath(where) != os.path.normpath(path):
        do(["zfs", "unmount", dataset])
        raise RuntimeError("The folder opened somewhere else than its shared folder, so it was closed again.")


# --- the door's operations ----------------------------------------------------------------------
def create_here(pool_id: str, name: str, folder_id: str, password: str, do: Run | None = None) -> dict[str, Any]:
    """A new encrypted folder: its key made here, the dataset made with the key on stdin, the box on
    the dataset, then opened. Returns the recovery key, shown this once."""
    do = do or run
    dataset, path = place(pool_id, name)
    if not FOLDER_ID.match(folder_id or "") or folder_id == "-":
        raise ValueError("folder_id: 1-64 letters, digits, '.', '-' or '_'")
    check_password(password)
    if _props(dataset, do):
        raise ValueError(f"The pool {pool_id} already has a folder called {name}.")
    if os.path.lexists(path) and (not os.path.isdir(path) or os.path.islink(path) or os.listdir(path)):
        raise ValueError(f"The pool {pool_id} already has a folder called {name}.")
    key = folder_keyslots.new_folder_key()
    recovery = folder_keyslots.new_recovery_key()
    box = folder_keyslots.create(folder_id, key, password, recovery)
    argv = ["zfs", "create", "-o", f"encryption={ALGO}", "-o", "keyformat=hex", "-o", "keylocation=prompt"]
    argv += ["-o", "canmount=noauto", "-o", f"{BOX_PROP}={box}", "-o", f"{ID_PROP}={folder_id}", dataset]
    code, out, err = do(argv, feed=key)
    if code != 0:
        raise RuntimeError(f"The encrypted folder could not be made: {(err or out)[:240]}")
    try:
        _mount(dataset, path, do)
    except RuntimeError:
        _undo_create(dataset, folder_id, do)
        raise
    logger.warning("[Storage] Encrypted folder %s made on pool %s", name, pool_id)
    return {"dataset": dataset, "path": path, "folder_id": folder_id, "recovery_key": recovery}


def _undo_create(dataset: str, folder_id: str, do: Run) -> None:
    """A folder that was just made and could not be opened goes again: only that one, still empty."""
    if _props(dataset, do).get(ID_PROP) == folder_id:
        do(["zfs", "unmount", dataset])
        do(["zfs", "destroy", dataset])


def unlock_here(pool_id: str, name: str, secret: str, do: Run | None = None) -> dict[str, Any]:
    """Opens the folder with its password or its recovery key."""
    do = do or run
    dataset, path = place(pool_id, name)
    p = _ours(dataset, do)
    if p.get("keystatus") != "available":
        key = _open_key(p, secret)
        code, out, err = do(["zfs", "load-key", dataset], feed=key)
        if code != 0:
            raise RuntimeError(f"The folder's key could not be loaded: {(err or out)[:200]}")
    _mount(dataset, path, do)
    return {"status": "unlocked", "path": path}


def lock_here(pool_id: str, name: str, do: Run | None = None) -> dict[str, Any]:
    """Closes the folder (refused while a file in it is open) and forgets its key; its empty folder
    in the pool is made unwritable until it opens again."""
    do = do or run
    dataset, path = place(pool_id, name)
    p = _ours(dataset, do)
    if p.get("mounted") == "yes" or mounted_at(dataset):
        code, _, err = do(["zfs", "unmount", dataset])
        if code != 0:
            logger.info("[Storage] %s was not closed: %s", dataset, err[:200])
            raise RuntimeError(BUSY)
    if p.get("keystatus") == "available":
        code, out, err = do(["zfs", "unload-key", dataset])
        if code != 0:
            raise RuntimeError(f"The folder's key could not be forgotten: {(err or out)[:200]}")
    from backend.hardware.pal import pool_registry

    pool_registry.protect_zfs_folder(path, lambda cmd: do(cmd))
    return {"status": "locked", "path": path}


def password_here(pool_id: str, name: str, secret: str, new_password: str, do: Run | None = None) -> dict[str, Any]:
    """A new password, given the old one or the recovery key: the box is rewrapped, nothing else."""
    do = do or run
    check_password(new_password)
    dataset, _path = place(pool_id, name)
    p = _ours(dataset, do)
    try:
        box = folder_keyslots.change_password(p[BOX_PROP], p[ID_PROP], secret, new_password)
    except ValueError:
        raise ValueError(WRONG) from None
    _set_box(dataset, box, do, p[BOX_PROP])
    return {"status": "changed"}


def new_recovery_here(pool_id: str, name: str, secret: str, do: Run | None = None) -> dict[str, Any]:
    """A new recovery key, given the password or the old recovery key; the old one stops working."""
    do = do or run
    dataset, _path = place(pool_id, name)
    p = _ours(dataset, do)
    try:
        box, recovery = folder_keyslots.new_recovery(p[BOX_PROP], p[ID_PROP], secret)
    except ValueError:
        raise ValueError(WRONG) from None
    _set_box(dataset, box, do, p[BOX_PROP])
    return {"status": "renewed", "recovery_key": recovery}


def seal_here(pool_id: str, name: str, secret: str, on: bool, do: Run | None = None) -> dict[str, Any]:
    """Open at start (folder_seal): on, a secret sealed to this machine's TPM and a "tpm" slot in the
    box that opens the folder's key with it, given the password or the recovery key; off, both gone
    (no secret needed). Through fenc.seal only."""
    from backend.services import folder_seal

    do = do or run
    dataset, _path = place(pool_id, name)
    p = _ours(dataset, do)
    folder_id, box = p[ID_PROP], p[BOX_PROP]
    if not on:
        folder_seal.forget(folder_id)
        if folder_keyslots.has_slot(box, folder_seal.SLOT):
            _set_box(dataset, folder_keyslots.drop_slot(box, folder_seal.SLOT), do, box)
        return {"open_at_start": False}
    sealed = folder_seal.new_secret()
    try:  # the password or the recovery key, checked before anything is sealed
        new_box = folder_keyslots.add_slot(box, folder_id, secret, folder_seal.SLOT, sealed)
    except ValueError:  # WrongSecret, or a box that is not one: the same words
        raise ValueError(WRONG) from None
    folder_seal.seal_secret(folder_id, {"engine": "zfs", "pool": pool_id, "name": name}, sealed)
    try:
        _set_box(dataset, new_box, do, box)
    except RuntimeError:
        folder_seal.forget(folder_id)
        raise
    logger.warning("[Storage] Encrypted folder %s on %s opens by itself at start", name, pool_id)
    return {"open_at_start": True}


def _named_people(people: list[Any]) -> list[str]:
    """fenc.slots' people: 1 to MAX_SLOTS account names, each once (as folder_keyslots counts them)."""
    if not isinstance(people, list) or not 1 <= len(people) <= folder_keyslots.MAX_SLOTS:
        raise ValueError(f"people: 1 to {folder_keyslots.MAX_SLOTS} names")
    named: list[str] = []
    for p in people:
        if not isinstance(p, str) or not PERSON.match(p):
            raise ValueError("people: account names only")
        if p.lower() not in {n.lower() for n in named}:
            named.append(p)
    return named


def _person_slot_set(box: str, folder_id: str, person: str, secret: str, new_password: str) -> str:
    """The box with `person`'s own slot added or replaced, proved by the folder's password, its
    recovery key or that person's own password as it is now; ValueError(WRONG) for any other secret
    (someone else's own password, a sealed one)."""
    check_password(new_password)
    try:
        _key, used = folder_keyslots.unwrap_slot(box, folder_id, secret)
    except ValueError:  # WrongSecret, or a box that is not one: the same words
        raise ValueError(WRONG) from None
    if used not in ("password", "recovery", f"person:{person.lower()}"):
        raise ValueError(WRONG)
    return folder_keyslots.add_slot(box, folder_id, secret, "person", new_password, person=person)


def slots_here(
    pool_id: str,
    name: str,
    folder_id: str,
    action: str,
    people: list[Any],
    secret: str,
    new_password: str,
    box_was: str,
    do: Run | None = None,
) -> dict[str, Any]:
    """fenc.slots: people's own passwords in the folder's key box. "set": one person's slot added or
    replaced, given a secret that may (see _person_slot_set); "remove": these people's slots taken out,
    with no secret (it only takes ways in away; the web process decides who may ask). The box must
    be this folder's (`folder_id`) and still the one the caller read (`box_was`, its digest); every
    other slot stays as it was. Returns who has an own password now (names only)."""
    do = do or run
    named = _named_people(people)
    if not DIGEST.match(box_was or ""):
        raise ValueError("box_was: the digest of the key box the change was asked for")
    if action not in ("set", "remove"):
        raise ValueError("action: set or remove")
    if action == "set" and (len(named) != 1 or not secret):
        raise ValueError("set: one person, with a secret")
    if action == "remove" and (secret or new_password):
        raise ValueError("remove: no secret")
    dataset, _path = place(pool_id, name)
    with _BOX_LOCK:
        p = _ours(dataset, do)
        box = p[BOX_PROP]
        if p[ID_PROP] != folder_id:
            raise ValueError("That folder's key box belongs to another folder.")
        if box_digest(box) != box_was:
            raise RuntimeError(CHANGED)
        if action == "set":
            new_box = _person_slot_set(box, folder_id, named[0], secret, new_password)
        else:
            new_box = folder_keyslots.forget_people(box, named)
        if new_box != box:
            _set_box(dataset, new_box, do, box)
    held = [s["person"] for s in folder_keyslots.slots(new_box) if s["kind"] == "person"]
    logger.info("[Storage] Own passwords of %s on %s: %s (%s)", name, pool_id, action, ", ".join(named))
    return {"people": held, "changed": new_box != box}


# --- asked from the web process -----------------------------------------------------------------
def create(pool_id: str, name: str, folder_id: str, password: str) -> dict[str, Any]:
    return door.via("fenc.create", create_here, pool_id=pool_id, name=name, folder_id=folder_id, password=password)


def unlock(pool_id: str, name: str, secret: str) -> dict[str, Any]:
    return door.via("fenc.unlock", unlock_here, pool_id=pool_id, name=name, secret=secret)


def lock(pool_id: str, name: str) -> dict[str, Any]:
    return door.via("fenc.lock", lock_here, pool_id=pool_id, name=name)


def change_password(pool_id: str, name: str, secret: str, new_password: str) -> dict[str, Any]:
    return door.via(
        "fenc.password", password_here, pool_id=pool_id, name=name, secret=secret, new_password=new_password
    )


def new_recovery(pool_id: str, name: str, secret: str) -> dict[str, Any]:
    return door.via("fenc.new_recovery", new_recovery_here, pool_id=pool_id, name=name, secret=secret)


def seal_args_here(pool_id: str, name: str, path: str, folder_id: str, secret: str, on: bool) -> dict[str, Any]:
    """fenc.seal's arguments for a folder on ZFS: its pool and its name, nothing else."""
    if path or folder_id:
        raise ValueError("a folder on ZFS is named by its pool and its name only")
    return seal_here(pool_id, name, secret, on)


def seal(pool_id: str, name: str, secret: str, on: bool) -> dict[str, Any]:
    args = {"pool_id": pool_id, "name": name, "path": "", "folder_id": "", "secret": secret, "on": bool(on)}
    return door.via("fenc.seal", seal_args_here, **args)


def slots(
    pool_id: str,
    name: str,
    folder_id: str,
    action: str,
    people: list[str],
    secret: str,
    new_password: str,
    box_was: str,
) -> dict[str, Any]:
    args = {"pool_id": pool_id, "name": name, "folder_id": folder_id, "action": action, "people": list(people)}
    args |= {"secret": secret, "new_password": new_password, "box_was": box_was}
    return door.via("fenc.slots", slots_here, **args)
