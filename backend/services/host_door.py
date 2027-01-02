"""The host door (ADR 0006): a root service that changes the machine for Kiboto's web process.

It listens on a Unix socket (door.SOCK) and takes connections from root and the `kiboto` user
only (checked with SO_PEERCRED). Each request names one operation from OPERATIONS with its
arguments; anything else is refused: an unknown operation, a missing, extra or wrongly typed
argument. There is no shell and no free-form command: each operation is a function of Kiboto's
own that checks what it is given, as the API does. Every call is written to door-audit.log in
the data folder.

Run by kiboto-door.service on a machine Kiboto runs: `python -m backend.services.host_door`.
Until the web process gives up root (ADR 0006, the last step) it is used where it runs, and the
callers do the work themselves where it does not."""

from __future__ import annotations

import contextlib
import grp
import json
import os
import pwd
import re
import select
import socket
import sqlite3
import stat
import struct
import subprocess
import syslog
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend import door
from backend.config import DATA_DIR, logger
from backend.hardware.pal.base import PlatformCapabilityError, PoolUsedElsewhere

AUDIT = os.path.join(DATA_DIR, "door-audit.log")
AUDIT_MAX_BYTES = 5 * 1024 * 1024
AUDIT_BACKUPS = 2
MAX_REQUEST = 64 * 1024
MAX_CONCURRENT_REQUESTS = 32
MAX_NESTING_DEPTH = 8
MAX_COLLECTION_ITEMS = 4096
USER = "kiboto"  # the user the web process will run as
_AUDIT_LOCK = threading.RLock()
_UNEXPECTED_ERRORS = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    BufferError,
    EOFError,
    ImportError,
    MemoryError,
    NameError,
    ReferenceError,
    StopIteration,
    SyntaxError,
    SystemError,
    re.error,
    struct.error,
)


@dataclass(frozen=True)
class Operation:
    run: Callable[..., Any]
    args: dict[str, tuple[type, ...]]  # every argument, required, with the types it may have
    max_len: int = 256  # for text arguments
    # how many calls of an operation that waits long may run at once (0: only the door's own limit),
    # so calls of one operation can never take every one of the door's places
    at_once: int = 0
    # a long operation the caller may stop: it is given `gone`, which says whether the caller has
    # closed its connection (its Cancel), and ends its own program then
    watches: bool = False
    gate: threading.BoundedSemaphore | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.at_once:
            object.__setattr__(self, "gate", threading.BoundedSemaphore(self.at_once))


def _host_service_restart(service_id: str) -> dict[str, Any]:
    from backend.services import host_services

    return host_services.restart_service_here(service_id)


def _host_kernel_diag(include_warnings: bool, limit: int) -> dict[str, Any]:
    from backend.services import host_kernel_diag

    return host_kernel_diag.collect_here(include_warnings=bool(include_warnings), limit=int(limit))


def _host_power_profile_set(profile: str) -> dict[str, Any]:
    from backend.services import host_power_profile

    return host_power_profile.set_profile_here(profile)


def _host_ntp_set(servers: list[str]) -> dict[str, Any]:
    from backend.services import host_ntp

    return host_ntp.set_servers_here(list(servers))


def _host(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import host_basics

        return getattr(host_basics, name)(**kw)

    return run


def _net(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.hardware.net import managed

        return getattr(managed, name)(**kw)

    return run


def _samba(name: str) -> Callable[..., Any]:
    """samba_host's own function, after the account numbers are checked to be Kiboto's: a number
    below its range (0 is root) would make a system account of someone."""

    def run(**kw: Any) -> Any:
        from backend.services import samba_host, smb_accounts

        numbers = list((kw.get("numbers") or {}).values()) + ([kw["number"]] if "number" in kw else [])
        for n in numbers:
            if type(n) is not int or not smb_accounts.FIRST_UID <= n < LAST_UID:
                raise ValueError("account numbers come from Kiboto's own range")
        if "name" in kw:
            _a_persons_account(kw["name"], may_be_new=name == "set_password")
        return getattr(samba_host, name)(**kw)

    return run


def _a_persons_account(name: str, may_be_new: bool) -> None:
    """A file server account the door changes or removes is a person's: the machine's account of
    that name has a number in Kiboto's range, and it is never root, the web process's user or the
    administrators' sign-in account. Only a password may be set for a name with no account yet
    (samba_host makes it with a number checked above)."""
    from backend.services import smb_accounts, ssh_admin

    names = {name, name.lower()}
    if names & {"root", USER, ssh_admin.USER}:
        raise ValueError("only a person's own account on the file server")
    found = False
    for n in names:
        try:
            uid = pwd.getpwnam(n).pw_uid
        except KeyError:
            continue
        found = True
        if not smb_accounts.FIRST_UID <= uid < LAST_UID:
            raise ValueError("only a person's own account on the file server")
    if not found and not may_be_new:
        raise ValueError("there is no person's account by that name")


def _samba_sessions_list() -> dict[str, Any]:
    from backend.services import smb_sessions

    return smb_sessions.list_sessions_here()


def _samba_sessions_disconnect(pid: int) -> dict[str, Any]:
    from backend.services import smb_sessions

    return smb_sessions.disconnect_session_here(int(pid))


def _samba_point_here() -> bool:
    from backend.services import samba_host
    from backend.services.samba_engine import SAMBA_CONF_FILE

    return samba_host.point_samba_here(SAMBA_CONF_FILE)  # the door's own path, not one it was sent


def _network_listening_ports() -> dict[str, Any]:
    from backend.services import listening_ports

    return listening_ports.list_ports_here()


def _nfs_sessions() -> dict[str, Any]:
    from backend.services import nfs_sessions

    return nfs_sessions.list_sessions_here()


def _nfs_apply() -> bool:
    from backend.services import nfs_engine

    return nfs_engine.NfsEngine().apply_exports(inside_storage_only=True)  # the saved rules, read again


def _storage(name: str, check: Callable[[dict[str, Any]], None] | None = None) -> Callable[..., Any]:
    """The storage adapter's own method, for a pool named by its name (pool_rules), after `check`
    has looked at the rest. The adapter keeps every snapshot and subvolume name to one folder
    name (fsutil.child_path) and the pool's folder to its storage roots (get_pool_path)."""

    def run(**kw: Any) -> Any:
        from backend.hardware.pal import pool_rules
        from backend.hardware.pal_storage import get_storage_platform

        if "pool_id" in kw:
            pool_rules.pool_id(kw["pool_id"])
        if check is not None:
            check(kw)
        return getattr(get_storage_platform(), name)(**kw)

    return run


def _a_whole_drive(kw: dict[str, Any]) -> None:
    """A device path as lsblk names a drive; drive_replace.erase checks that nothing uses it."""
    if not re.fullmatch(r"/dev/[A-Za-z0-9][A-Za-z0-9_./-]{0,120}", kw["path"]) or ".." in kw["path"]:
        raise ValueError("a drive's path under /dev")


def _a_kernel_name(kw: dict[str, Any]) -> None:
    """A drive's name as the kernel lists it (sdc, nvme0n1): drive_out checks the pool's member sits on it."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}", kw["dev"]):
        raise ValueError("a drive's kernel name")


def _let_in_after(op: Callable[..., Any]) -> Callable[..., Any]:
    """A pool made or imported: Kiboto's own user is let into it then, as into the pools there when
    it took that user (web_user.let_into_pools), or it could not make the pool's Recycle Bin. The
    places the door has not recorded yet (homes, apps, machines) go on it (door_places). Only the
    pool this operation mounted, found among the kernel's mounts inside the storage root, and only
    when the operation went well: never a folder the web process's pool list names."""

    def run(**kw: Any) -> Any:
        from backend import door_places

        before = set(door_places.live_pools())
        done = op(**kw)
        if isinstance(done, dict) and done.get("status") == "error":
            return done  # nothing came up: no one is let in anywhere
        new = sorted(set(door_places.live_pools()) - before)  # mounted by this operation, as the kernel says
        if new:
            from backend.services import web_user

            web_user.let_into_pools(new)
            door_places.fill_from_pool(new[0])
        return done

    return run


def _places_after(op: Callable[..., Any]) -> Callable[..., Any]:
    """A pool erased: the places in the door's own record that named it are cleared at once
    (places_gone), so nothing of root's is made where the pool was; the next pool gets them."""

    def run(**kw: Any) -> Any:
        done = op(**kw)
        from backend.services import places_gone

        places_gone.repair("erase")
        return done

    return run


def _new_pool(kw: dict[str, Any]) -> None:
    """A new pool: its name and kind, a mount point inside the pool root, and drives that are
    whole, unmounted and in no pool or array (disk_safety). Whether a drive's old data may be
    erased is the person's answer, asked by the page with their password; the door still never
    formats a drive that is in use, the system disk among them."""
    from backend import config
    from backend.hardware.disk_safety import check_disks
    from backend.hardware.pal import pool_rules
    from backend.hardware.pal_storage import get_storage_platform

    pool_rules.new_pool_name(kw["name"])
    if kw["fs_type"].lower() not in pool_rules.KINDS_MADE:
        raise ValueError("Kiboto makes ZFS, btrfs and ext4 pools.")
    # ZFS encrypts natively, btrfs and ext4 on LUKS (B16): the adapter makes either
    kw["mountpoint"] = pool_rules.new_pool_mount(kw["mountpoint"])
    # mounted only on a folder the door makes directly in the storage root (OS9-DOOR-22)
    kw["mountpoint"] = pool_rules.door_mount_target(kw["mountpoint"] or os.path.join(config.POOL_PATH, kw["name"]))
    disks = kw["disks"]
    if not disks or len(disks) > 64 or not all(type(d) is str and 0 < len(d) <= 256 for d in disks):
        raise ValueError("disks: one to 64 drive names")
    resolve = getattr(get_storage_platform(), "_resolve_disk_path", None)
    problems = check_disks([resolve(d) if resolve else d for d in disks], allow_erase=True)
    if problems:
        raise ValueError(
            "These disks can't be formatted: " + "; ".join(f"{p['disk']}: {p['reason']}" for p in problems)
        )
    kw["profile"] = pool_rules.pool_layout(kw["fs_type"], kw["profile"], len(disks))


def _imported(kw: dict[str, Any]) -> None:
    from backend import config
    from backend.hardware.pal import pool_rules

    pool_rules.pool_name(kw["pool_id"])
    guid_ok = (
        re.fullmatch(r"[0-9]{0,24}", kw["guid"])
        if kw["fs_type"] == "zfs"
        else re.fullmatch(r"(?:[0-9A-Fa-f][0-9A-Fa-f-]{7,39})?", kw["guid"])
    )
    if not re.fullmatch(r"[a-z0-9]{1,16}", kw["fs_type"]) or not guid_ok:
        raise ValueError("fs_type and guid are as the pool list shows them")
    kw["target_mount"] = pool_rules.import_mount(kw["target_mount"])
    if kw["fs_type"] != "zfs":  # ZFS mounts where its pool says; the others on a folder the door makes
        kw["target_mount"] = pool_rules.door_mount_target(
            kw["target_mount"] or os.path.join(config.POOL_PATH, kw["pool_id"])
        )


def _share_folder(kw: dict[str, Any]) -> None:
    """A shared folder's folder: inside the storage roots and not Kiboto's own data folder
    (validate_share_path), not on the system disk of a machine Kiboto runs, with a size limit
    that is a number of bytes."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services.samba_engine import validate_share_path

    path = validate_share_path(kw["path"])
    off_system = getattr(get_storage_platform(), "_not_on_the_system_disk", None)
    kw["path"] = off_system(path) if off_system else path
    if not 0 <= kw["quota_bytes"] < 1 << 60:
        raise ValueError("quota_bytes must be a size in bytes")


def _share_folder_made(**kw: Any) -> Any:
    """storage.share_folder: the folder made (_share_folder checks it); when it is the hidden folder
    of an encrypted shared folder's files, <parent>/.kiboto-crypt/<name>, it is handed to the file
    server's people as it is made, the one place there the web process may write
    (encrypted_shares.give_place, which checks that shape again)."""
    from backend.services import encrypted_shares

    checked = dict(kw)
    _share_folder(checked)  # its real path, inside the storage and off the system disk
    made = _storage("make_share_folder")(**checked)
    encrypted_shares.give_place(checked["path"])
    return made


def _self_test(dev_name: str, action: str) -> tuple[int, str, str]:
    """A self-test of a drive: the name must be a block device's (sda, nvme0n1), not a path."""
    import stat

    from backend.hardware import disks

    if not re.match(r"^[a-z][a-z0-9]{1,15}$", dev_name):
        raise ValueError("dev_name must be a drive's name")
    real = os.path.realpath(disks._resolve_dev_path(dev_name))
    try:
        is_block = stat.S_ISBLK(os.stat(real).st_mode)
    except OSError:
        is_block = False
    if not is_block:
        raise ValueError(f"{dev_name} is not a drive here")
    return disks.self_test(dev_name, action)


def _write_span(dev: str, start: int, length: int, phase: str, confirm: str) -> dict[str, Any]:
    """One span of a new-drive check's write pass: only a drive that may be erased (Kiboto OS, in no
    pool, empty, not the system's), only with its serial number, re-checked for every span."""
    from backend.services import drive_write_pass

    return drive_write_pass.span(dev, start, length, phase, confirm)


def _may_erase(dev: str, confirm: str) -> str:
    """Whether a new-drive check may erase this drive now (probing it for signatures is root's)."""
    from backend.services import drive_write_pass

    return drive_write_pass.check(dev, confirm)


def _sleep_after(minutes: int) -> list[dict[str, Any]]:
    from backend.hardware import drive_sleep

    return drive_sleep.apply(minutes)


def _disks_detach(dev: str, serial: str) -> dict[str, Any]:
    """Flush, spin down (HDD), and unregister a SCSI/SATA drive via sysfs device/delete."""
    from backend.hardware.pal import drive_hotswap

    try:
        return drive_hotswap.detach_here(dev, serial)
    except drive_hotswap.HotswapError as e:
        return {"detached": False, "key": e.key, "error": e.reason}


def _disks_rescan() -> dict[str, Any]:
    """Zero-wake SCSI/SATA/SAS bus rescan for newly inserted drives."""
    from backend.hardware.pal import drive_hotswap

    try:
        return drive_hotswap.rescan_here()
    except drive_hotswap.HotswapError as e:
        return {"ok": False, "key": e.key, "error": e.reason}


def _bundle_instead(image: str, version: str) -> Any:
    """The release's native bundle in place of its image (ADR 0027 option 3), the door's own find:
    only when the image was not downloaded (the page skips that download for a release that has a
    bundle), for a release version, on a machine the bundle is for, and only a bundle whose
    checksums are signed by Kiboto's build service for exactly that release (native_bundle.published
    refuses anything else). None: the image is checked and installed as before."""
    import httpx

    from backend.services import docker_client, image_signature, native_bundle

    image_signature.must_be_an_image_name(image)
    name = image.split("@", 1)[0]
    head, _, last = name.rpartition("/")
    repo = f"{head}/{last.split(':', 1)[0]}" if head else last.split(":", 1)[0]
    if repo not in image_signature.IMAGE_REPOS:  # someone else's image: its own check refuses it
        return None
    if not native_bundle.tag_of(version) or not native_bundle.fits_this_machine():
        return None
    try:
        if image_signature.local_digests(image):
            return None  # downloaded: installed from the image, as before
    except (docker_client.DockerError, OSError):
        return None  # Docker does not answer: the image's own check says so
    try:
        return native_bundle.published(version)
    except httpx.HTTPError as e:
        raise RuntimeError(f"the native bundle of {version} could not be looked up ({e})") from None


def _update_start(image: str, version: str, user_id: str, password: str) -> str:
    """An update, after the door's own check of the image's signature; the data folder and port
    are the door's. A version older than the running one only with an administrator's password,
    checked here against root's own copy (OS10-DOOR-7): the image's own code says its version."""
    from backend import config
    from backend.services import image_signature, native_update, release_floor

    if version and not re.match(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,39}$", version):
        raise ValueError("version must be a version's name")
    older_ok = release_floor.AdminWord(user_id, password)  # checked only for an older version
    found = _bundle_instead(image, version)
    if found is not None:  # the release's native bundle, signed for that release: the image is not used
        return native_update.start(image, version, config.DATA_DIR, config.PORT, older_ok=older_ok, bundle=found)
    digest = image_signature.install_allowed(image)
    # unpacked by the digest that was checked: a tag can point elsewhere a moment later (A14)
    return native_update.start(
        image,
        version,
        config.DATA_DIR,
        config.PORT,
        unpack=image_signature.pinned_ref(image, digest),
        older_ok=older_ok,
    )


def _update_back(snapshot_id: str, user_id: str, password: str) -> None:
    """Back to a kept release; one older than the release floor only with an administrator's password."""
    from backend import config
    from backend.services import native_update, release_floor

    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$", snapshot_id):
        raise ValueError("snapshot_id must be a saved version's id")
    older_ok = release_floor.AdminWord(user_id, password)
    native_update.start_back(snapshot_id, config.DATA_DIR, config.PORT, older_ok=older_ok)


def _usb(name: str) -> Callable[..., Any]:
    """usb_mount's own: it opens only a USB disk it lists itself, and ejects only a folder of
    /mnt/disks with a disk mounted on it."""

    def run(**kw: Any) -> Any:
        from backend.hardware import usb_mount

        return getattr(usb_mount, name)(**kw)

    return run


def _home(username: str, quota_bytes: int, only_limit: bool = False) -> dict[str, Any]:
    from backend.services import user_spaces

    return user_spaces.home_in_door(username, quota_bytes, only_limit)


def _retire_home(username: str, files: str, give_to: str, aside: bool) -> dict[str, Any]:
    from backend.services import user_spaces

    return user_spaces.retire_in_door(username, files, give_to, aside)


def _share_compression(name: str, value: str) -> Any:
    """A share's compression, set as root for a share named by its name: its folder is looked up
    here, never taken from the caller, and checked as any share's folder (inside the storage folders,
    not Kiboto's own; the share list is the web process's file); set_value checks the value
    against its filesystem."""
    from backend.hardware import share_compression
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services.samba_engine import validate_share_path

    path = next(
        (str(sh.mountpoint) for sh in get_storage_platform().list_shares() if sh.name == name and sh.mountpoint), ""
    )
    if not path:
        raise share_compression.CompressionError(f"No share named {name}")
    path = validate_share_path(path)  # ValueError: not a folder a share may have

    def asleep(folder: str) -> bool:
        from backend.services.rag_standby import is_backing_disk_in_standby

        return bool(is_backing_disk_in_standby(folder))

    return share_compression.set_value(path, value, asleep=asleep)


def _zfs_history(pool_id: str, limit: int) -> Any:
    """A ZFS pool's command history and recent events, read as root for a checked pool name."""
    from backend.hardware.pal import pool_rules, zfs_history

    pool_rules.pool_id(pool_id)
    return zfs_history.get_history_here(pool_id, limit=int(limit))


def _cards(name: str) -> Callable[..., Any]:
    """The front card reader's root work (copy_engine): unmount a slot by its name, or reset and rescan."""

    def run(**kw: Any) -> Any:
        from backend.services import copy_engine

        return getattr(copy_engine, name)(**kw)

    return run


def _crypt_mount(cipher: str, plain: str, password: str, read_only: bool) -> bool:
    from backend.services import encrypted_folders

    return encrypted_folders.mount_in_door(cipher, plain, password, read_only)


def _crypt_mount_key(cipher: str, plain: str, master_key: str, read_only: bool) -> bool:
    from backend.services import encrypted_folders

    return encrypted_folders.mount_key_in_door(cipher, plain, master_key, read_only)


def _crypt_passwd(cipher: str, secret: str, new_password: str, with_key: bool) -> bool:
    from backend.services import encrypted_folders

    return encrypted_folders.passwd_in_door(cipher, secret, new_password, with_key)


def _crypt_unmount(path: str) -> bool:
    from backend.services import encrypted_folders

    return encrypted_folders.unmount_in_door(path)


def _crypt_tidy(path: str) -> bool:
    from backend.services import encrypted_shares

    return encrypted_shares.tidy_in_door(path)


def _fenc(name: str) -> Callable[..., Any]:
    """An encrypted shared folder's root work on a ZFS pool (folder_zfs): it checks the pool and the
    folder's name against the kernel's mounts itself; secrets come only as arguments, never logged."""

    def run(**kw: Any) -> Any:
        from backend.services import folder_zfs

        return getattr(folder_zfs, name)(**kw)

    return run


def _fenc_seal(**kw: Any) -> Any:
    """Open at start for an encrypted shared folder of either engine (folder_seal): the secret it seals
    is made and kept here, never returned."""
    if kw.get("path"):
        from backend.services import encrypted_shares

        return encrypted_shares.seal_args_here(**kw)
    from backend.services import folder_zfs

    return folder_zfs.seal_args_here(**kw)


def _pools_bring_back() -> dict[str, str]:
    from backend.services import pools_at_boot

    return pools_at_boot.bring_back()


def _restart_kiboto(delay: int) -> bool:
    from backend.services import host_basics

    return host_basics.restart_here(delay)


def _pools_look(recovery_key: str = "") -> list[dict[str, Any]]:
    from backend.services import pool_copy

    return pool_copy.look_in_door(USER, recovery_key)


def _keybox_refresh() -> list[str]:
    """Every encrypted pool's key box with the data key as wrapped now (a new recovery key, A1)."""
    from backend import machine_key
    from backend.hardware.pal import pool_keybox, pool_registry
    from backend.services import pool_copy

    return pool_keybox.refresh(pool_registry.load(), machine_key.run, asleep=pool_copy.asleep)


def _card(device: str, offset: int) -> str:
    from backend.services import copy_engine

    return copy_engine.card_in_door(device, offset)


def _uncard() -> bool:
    from backend.services import copy_engine

    return copy_engine.uncard_in_door()


def _cloud_mount(name: str, remote_path: str, vfs_cache: str, read_only: bool) -> dict[str, Any]:
    """A cloud drive of Kiboto's own list as a folder under /mnt/remotes (rclone mount)."""
    from backend.services import rclone_engine

    rclone_engine.check_remote_name(name)
    if vfs_cache not in rclone_engine.VFS_CACHE_MODES or remote_path.startswith("-") or "\n" in remote_path:
        raise ValueError("a cache mode rclone knows, and a path in the drive")
    return rclone_engine.get_rclone_engine().mount_remote(name, remote_path, vfs_cache, read_only)


def _cloud_unmount(name: str) -> dict[str, Any]:
    from backend.services import rclone_engine

    return rclone_engine.get_rclone_engine().unmount_remote(name)


def _cloud_mount_person(
    owner: str, user_id: str, name: str, remote_path: str, vfs_cache: str, read_only: bool
) -> dict[str, Any]:
    """A person's own cloud account (ADR 0021) as a folder under /mnt/remotes/people/<owner>, from
    their own settings file, readable by Kiboto alone. The file is named by the account id the web
    process sent (remote_meta.person_key checks it): the door never opens the accounts database,
    which is the web process's (R5-SECSTORE-5, ADR 0006)."""
    from backend.services import rclone_engine

    rclone_engine.check_remote_name(name)
    if vfs_cache not in rclone_engine.VFS_CACHE_MODES or remote_path.startswith("-") or "\n" in remote_path:
        raise ValueError("a cache mode rclone knows, and a path in the drive")
    engine = rclone_engine.person_engine(owner, user_id)
    return engine.mount_remote(name, remote_path, vfs_cache, read_only)


def _cloud_unmount_person(owner: str, user_id: str, name: str) -> dict[str, Any]:
    from backend.services import rclone_engine

    rclone_engine.check_remote_name(name)
    return rclone_engine.person_engine(owner, user_id).unmount_remote(name)


def _nfs_mount(name: str, server: str, export: str, read_only: bool) -> dict[str, Any]:
    """Another machine's NFS share on the home network as /mnt/remotes/<name> (ADR 0021, F12): soft,
    nosuid, nodev, noexec; nfs_client checks the server, the path and the name."""
    from backend.config import RCLONE_CONFIG_FILE
    from backend.services import nfs_client, remote_guard

    if name in remote_guard.conf_sections(RCLONE_CONFIG_FILE):
        raise ValueError("a cloud drive has this name")
    return nfs_client.mount_here(name, server, export, read_only)


def _nfs_unmount(name: str) -> dict[str, Any]:
    from backend.services import nfs_client

    return nfs_client.unmount_here(name)


def _power(action: str) -> dict[str, Any]:
    from backend.services import host_power

    if action not in ("reboot", "shutdown"):
        raise ValueError("action is reboot or shutdown")
    return host_power.run(action)  # the door's own list of commands, never one it was sent


def _off_past_updates(why: str) -> dict[str, Any]:
    """A power-off that does not wait for updates, for a UPS battery nearly empty or drives too hot.
    Only the reason comes in, one of the two; the command is host_power's own, and it is used only
    while apt is what refuses the normal way."""
    from backend.services import host_power

    return host_power.off_past_updates(why)


def _wake(epoch: int) -> bool:
    from backend.services import power_schedule

    return power_schedule.wake_at(epoch)  # the machine's own clock file; only the time is sent


def _names() -> dict[str, Any]:
    from backend.services import nas_name

    return nas_name.ensure_here()  # from the saved setting; nothing the caller sent


def _apps_hosts() -> bool:
    from backend.services import app_hosts

    return app_hosts.sync()  # the block from Docker's own list; nothing the caller sent


def _firstrun(name: str) -> Callable[[], Any]:
    """The first-time code's notice on the machine's screen and SSH greeting: written from the code
    file the door reads itself, or removed. No argument: nothing else can be put in /etc."""

    def run() -> Any:
        from backend import first_run
        from backend.services import console_screen

        if name == "notice":
            first_run.refresh_here()
        else:
            first_run.clear_here()
        return console_screen.refresh_here()  # the code box while it waits, else the everyday banner

    return run


def _console_refresh() -> bool:
    """The console's banner as it is now (pools, updates, SSH): no argument, root composes it."""
    from backend.services import console_screen

    return console_screen.refresh_here()


def _packages(name: str) -> Callable[[], Any]:
    def run() -> Any:
        from backend.services import host_set, native_update

        if name == "add_missing":
            current = os.path.join(native_update.PREFIX, "current")
            native_update.keep_debian(current)  # at every start, before anything is installed
            from backend.services import security_updates, udev_rules

            try:
                security_updates.keep_current(current)
            except OSError as e:
                logger.warning("[Door] Debian's security fixes could not be set up: %s", e)
            try:
                udev_rules.keep_current(current)
            except OSError as e:
                logger.warning("[Door] the udev rules could not be written: %s", e)
            from backend.services import boot_look

            try:
                boot_look.keep_current(current)
            except OSError as e:
                logger.warning("[Door] Kiboto's start-up look could not be put in place: %s", e)
            from backend.services import screen_unit

            try:
                screen_unit.keep_current(current)
            except OSError as e:
                logger.warning("[Door] the machine's own screen could not be put in place: %s", e)
            from backend.services import boot_environments, boot_pictures

            try:
                boot_environments.keep_hooks(native_update.PREFIX, DATA_DIR)
            except OSError as e:
                logger.warning("[Door] the hook that keeps copies of the system could not be written: %s", e)
            try:
                boot_environments.refresh_list(DATA_DIR)  # after "Make permanent" the list is the copy's own
            except (OSError, ValueError) as e:
                logger.warning("[Door] the list of copies of the system could not be read again: %s", e)
            boot_pictures.refresh_apart()  # this version and the newest copy, on the boot menu
            from backend.services import system_disk_home

            try:
                system_disk_home.at_start()  # nothing without a second system disk or a move
            except (OSError, ValueError, RuntimeError) as e:
                logger.warning("[Door] the second system disk could not be looked after: %s", e)
            return native_update.add_missing_tools(current)
        if name == "security":
            from backend.services import security_updates

            return security_updates.apply_here()  # the Updates card's switch, put in place now (B6d)
        return host_set.check() if name == "check" else host_set.start()

    return run


def _nvidia(on: bool) -> bool:
    """NVIDIA's own driver on or off (Settings › Hardware & power › Graphics). Only on/off comes in:
    the packages and the package source are nvidia_driver's own fixed lists, never the caller's."""
    from backend.services import nvidia_driver

    return nvidia_driver._start_here(on)


def _zfs_add() -> str:
    """ZFS added on Kiboto OS when it is first needed (ADR 0027): no argument comes in. The packages
    are zfs_add's own fixed list; the door checks itself that this is Kiboto OS, that no Kiboto update
    and no other package work runs, and starts the unit only when ZFS is not there yet."""
    from backend.services import zfs_add

    return zfs_add._start_here()


def _term(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import term_tmux

        return getattr(term_tmux, name)(**kw)

    return run


def _sftp(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import sftp_engine

        return getattr(sftp_engine, name)(**kw)

    return run


def _iscsi(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import iscsi_target

        return getattr(iscsi_target, name)(**kw)

    return run


def _replication_key() -> Any:
    from backend.services import replication_engine

    return replication_engine.key_here()


def _forget_replication_host(host: str, port: int) -> Any:
    from backend.services import replication_engine

    return replication_engine.forget_host_here(host, port)


def _replicate(job: dict[str, Any]) -> Any:
    from backend.services import replication_engine

    return replication_engine.run_here(job)


def _button_wait(seconds: int) -> Any:
    from backend.services import button_listener

    return button_listener.wait_here(seconds)


def _merge(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import tier_merge

        return getattr(tier_merge, name)(**kw)

    return run


def _media_pool(name: str) -> Callable[..., Any]:
    """Media pools (mkt-v): snapraid_pool_door checks every argument against the machine's own drive
    list and the door's own record of its media pools."""

    def run(**kw: Any) -> Any:
        from backend.services import snapraid_pool_door

        return getattr(snapraid_pool_door, name)(**kw)

    return run


def _tier_move(**kw: Any) -> Any:
    from backend.services import tiering

    return tiering.move_here(**kw)


def _offsite_read(repo_id: str) -> Any:
    """restic for one off-site backup, with the right to read every file of its folders, which must
    be in the storage folder (offsite_reader checks)."""
    from backend.services import offsite_backup

    return offsite_backup.read_here(repo_id)


def _offsite_restore(**kw: Any) -> Any:
    """A restore from an off-site backup that keeps owners, into a folder on the storage only."""
    from backend.services import offsite_backup

    return offsite_backup.restore_here(**kw)


def _snapshots(name: str) -> Callable[..., Any]:
    """snapshot_service's own function: a snapshot's folder listed, a file restored from it, a share
    rolled back to it or a share made snapshot-ready, as root (people's private folders belong to
    their own accounts); shares and snapshots are looked up by name, the paths stay inside the
    snapshot and its share (resolve_within)."""

    def run(**kw: Any) -> Any:
        from backend.services import snapshot_held, snapshot_service

        with snapshot_held.in_door():  # roots only inside pools mounted now; read and written through held folders
            return getattr(snapshot_service, name)(**kw)

    return run


def _offsite_stop(repo_id: str) -> Any:
    from backend.services import offsite_reader

    return offsite_reader.stop_here(repo_id)


def _scripts_run(script_id: str) -> Any:
    """Runs one saved administrator script in a transient systemd service as kiboto:users."""
    from backend.services import user_scripts

    return user_scripts.run_in_door(script_id)


def _scripts_stop(script_id: str) -> Any:
    from backend.services import user_scripts

    return user_scripts.stop_in_door(script_id)


def _opens_watch(folders: list[Any]) -> Any:
    from backend.services import open_watch

    return open_watch.watch_here(folders)


def _key(name: str) -> Callable[..., Any]:
    """machine_key's own function: the data key's folder (/etc/kiboto/keys) and the security chip
    are root's. "keys.text" hands the key to the web process, which encrypts with it."""

    def run(**kw: Any) -> Any:
        from backend import machine_key

        if not machine_key.active():
            raise ValueError("this machine keeps no data key of its own")
        return getattr(machine_key, name)(**kw)

    return run


def _key_by_admin(name: str) -> Callable[..., Any]:
    """A change of the recovery key (keys.renew, keys.adopt, keys.replace) only with an
    administrator's password, checked here against root's own copy (admin_verifiers), never on
    the web process's word. The machine's screen says it changed (console_screen)."""

    def run(user_id: str, password: str, **kw: Any) -> Any:
        from backend import machine_key
        from backend.services import admin_verifiers, console_screen

        admin_verifiers.check_admin_here(user_id, password)  # PermissionError: nothing changes
        done = _replace_key() if name == "replace" else _key(name)(**kw, user_id=user_id, password=password)
        if name == "adopt":  # a found settings copy comes back: its administrators may replace root's copies
            from backend.services import restore_permit

            restore_permit.grant_here(user_id)
        machine_key.note_recovery_changed()
        try:
            console_screen.refresh_here()
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("[Door] The console could not say the recovery key changed: %s", e)
        return done

    return run


def _docker_elevation_ticket(method: str, path: str, body_sha256: str, body_b64: str = "") -> dict[str, Any]:
    import base64
    import hashlib

    from backend import docker_proxy

    if not body_b64:  # judged by what it is, never by a hash alone
        raise ValueError("Docker elevation ticket denied: the request's body is needed to judge it.")
    try:
        raw = base64.b64decode(body_b64.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise ValueError("Invalid encoded Docker payload.") from exc
    if hashlib.sha256(raw).hexdigest() != body_sha256:
        raise ValueError("Docker payload digest mismatch.")
    ok, why, needs = docker_proxy.judge_elevation(method, path, raw)
    if not ok:
        raise ValueError(f"Docker elevation ticket denied: {why}")
    if needs:  # the host's root: only for exactly this request, allowed with an admin's password
        from backend.services import elevation_grants

        who = elevation_grants.use(body_sha256)
        if not who:
            raise ValueError(
                "Docker elevation ticket denied: it would be the host's root or its whole network ("
                + ", ".join(needs)[:300]
                + "); an admin's password is needed to allow it."
            )
        logger.warning("[Door] Full control signed for one request (%s), allowed by %s", ", ".join(needs)[:200], who)
    # bound to what the proxy verifies: no API version, the query kept (docker_proxy.ticket_target)
    return {
        "ticket": docker_proxy.mint_elevation_ticket(method, docker_proxy.ticket_target(path), body_sha256=body_sha256)
    }


def _elevation_grant(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import elevation_grants

        return getattr(elevation_grants, name)(**kw)

    return run


def _admin_verifier(**kw: Any) -> Any:
    """Decision 14: the root service's own copy of the administrators' password hashes; each change
    is checked there (an old password, an administrator's password, or the very first one)."""
    from backend.services import admin_verifiers

    return admin_verifiers.record_here(**kw)


def _second_step(**kw: Any) -> Any:
    """OS9-DOOR-25: the root service's own copy of each person's second sign-in step, which the
    password-gated operations check; each change is checked there (admin_second_steps)."""
    from backend.services import admin_second_steps

    return admin_second_steps.record_here(**kw)


def _admin_verifiers_at_start() -> None:
    """A machine from before the copies: filled from the accounts database once (trust on first use);
    after a restore an administrator allowed, again from the restored one (restore_permit)."""
    from backend import config
    from backend.services import admin_second_steps, admin_verifiers, restore_permit

    if not admin_verifiers.applies():  # Kiboto OS only: elsewhere no root service keeps the copy
        return
    for name, copy in (("administrators' password", admin_verifiers), ("second sign-in steps'", admin_second_steps)):
        try:
            copy.seed_once_here()
        except (OSError, ValueError, RuntimeError) as e:  # tried again at the next start
            logger.warning("[Door] The %s copy was not filled: %s", name, e)
    try:  # a restore an administrator allowed, applied while the door was not running
        restore_permit.at_start_here(config.DATA_DIR)
    except (OSError, ValueError, RuntimeError) as e:  # tried again at the next start
        logger.warning("[Door] The restored administrators were not checked: %s", e)
    try:  # deleted accounts' second steps, secrets and all, out of root's copy (a deletion missed)
        admin_second_steps.tidy_here()
    except (OSError, ValueError, RuntimeError) as e:  # tried again at the next start
        logger.warning("[Door] Deleted accounts' second sign-in steps were not tidied: %s", e)


def _places_at_start() -> None:
    """The door's own record of the homes, apps and machines places, taken once from the web
    process's choices on a machine from before it (door_places), and the places it still misses
    while pools are mounted taken again (a whole-box restore after the door's first start); a
    failure is tried at the next start."""
    from backend import door_places, runtime

    if not runtime.native():  # the door runs on the machine itself, never in a container
        return
    try:
        if door_places.adopt_at_start() is None:
            door_places.adopt_missing()
    except (OSError, ValueError) as e:
        logger.warning("[Door] The door's record of the homes, apps and machines places was not made: %s", e)
    from backend.services import places_gone

    try:  # a place on a pool erased earlier is chosen again on the next pool
        places_gone.repair()
    except (OSError, ValueError) as e:
        logger.warning("[Door] Places on a pool that is gone were not checked: %s", e)


def _restore_applied() -> dict[str, Any]:
    """The web process applied a staged settings restore (a whole-box restore): the door reads the
    restored secret key, as the web process did (the door opens backup passwords sealed with it),
    fills its copies of the administrators from the restored accounts when an administrator it knows
    allowed that restore (restore_permit: never on the web process's word alone), and the places its
    record misses are taken from the restored files, as at a start (door_places.adopt_missing, with
    the door's own checks: nothing the web process sends names a place; only on the machine itself)."""
    from backend import config, door_places, runtime
    from backend.services import restore_permit

    try:
        key = config.reload_secret_key()
    except RuntimeError as e:  # the door keeps the key it had
        logger.warning("[Door] The restored secret key could not be read: %s", e)
        key = False
    admins = restore_permit.use_here()["admins"]
    if not runtime.native():
        return {"places": [], "key": key, "admins": admins}
    return {"places": sorted(door_places.adopt_missing()), "key": key, "admins": admins}


def _restore_prepare() -> dict[str, Any]:
    """Before the web process applies a staged settings restore: what root made in the data folder
    that the restore writes into is given back to the web user (web_user.keep_roots_own, and the
    folders on the way to each staged file, read here from the staged list: folders inside the data
    folder only, never through a link)."""
    from backend import config
    from backend.fsutil import read_small_file
    from backend.services import web_user
    from backend.services.backup_engine import STAGED_MANIFEST, STAGED_RESTORE_DIR

    given = web_user.keep_roots_own(config.DATA_DIR)
    raw = read_small_file(os.path.join(config.DATA_DIR, STAGED_RESTORE_DIR, STAGED_MANIFEST), 4 << 20)
    try:
        rels = json.loads(raw) if raw else []
    except ValueError:
        rels = []
    if isinstance(rels, list):
        given += web_user.restore_folders_to_web(config.DATA_DIR, [r for r in rels if isinstance(r, str)])
    return {"given": given}


def _restore_permit(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import restore_permit

        return getattr(restore_permit, name)(**kw)

    return run


def _worm_at_start() -> None:
    """The door's own record of locked snapshots, taken once from the lock files beside the
    snapshots on a machine from before it (worm_locks); a failure is tried at the next start."""
    from backend import door_places, runtime
    from backend.hardware.pal import worm_locks

    if not runtime.native():
        return
    try:
        from backend.hardware.pal import generic_linux
        from backend.hardware.pal_storage import get_storage_platform

        platform = get_storage_platform()
        run = getattr(platform, "_run_cmd", None)  # the platform starts btrfs and zfs, not this module
        tops = door_places.live_pools()
        generic = isinstance(platform, generic_linux.GenericLinuxStorageAdapter)
        zfs = generic_linux.zfs_names_by_folder(platform, tops) if generic else None  # their guids
        worm_locks.adopt_at_start(tops, run=run, zfs=zfs)
    except (OSError, ValueError) as e:
        logger.warning("[Door] The door's record of locked snapshots was not made: %s", e)


def _kept_copies(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import kept_copies

        return getattr(kept_copies, name)(**kw)

    return run


def _app_folders(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import app_folders_root

        return getattr(app_folders_root, name)(**kw)

    return run


def _replace_app_folder(folder: str, stage: str, swap: bool) -> Any:
    """An app's folder replaced by an off-site version's copy that offsite.restore put in a stage
    beside it (feat-offsite-replace): only <apps folder>/<name> and that stage, both checked and held
    open there (app_replace_door); what the folder held is kept inside it, only the stage is removed."""
    from backend.services import app_replace_door

    return app_replace_door.replace_here(folder, stage, swap)


def _remove_app_folder(**kw: Any) -> Any:
    from backend.services import app_folder_remove

    return app_folder_remove.remove_here(**kw)


def _replace_key() -> dict[str, Any]:
    """E1: a new data key and recovery key, and every encrypted pool's key box moved to the new key."""
    from backend import machine_key
    from backend.hardware.pal import pool_keybox, pool_registry

    if not machine_key.active():
        raise ValueError("this machine keeps no data key of its own")
    return machine_key._replace_here(
        machine_key.run, boxes=lambda old, do: pool_keybox.to_new_key(pool_registry.load(), old, do)
    )


def _dmesg(max_lines: int) -> dict[str, Any]:
    """The kernel's own log for the diagnostics, which Debian gives to root only (dmesg_restrict)."""
    from backend.hardware import kernel_telemetry

    return kernel_telemetry.dmesg_here(max(1, min(int(max_lines), 1000)))


def _is_board_handback(hw: str, channel: str, is_enable: bool, value: int) -> bool:
    """True when restoring a remembered board mode or fixed speed from fan_modes.json during hand-back."""
    from backend.fsutil import read_json
    from backend.hardware import fan_board

    saved = read_json(fan_board.modes_file(), {})
    if not isinstance(saved, dict):
        return False
    entry = saved.get(fan_board._key(hw, channel))
    if not isinstance(entry, dict):
        return False
    saved_enable = str(entry.get("enable") or "")
    saved_pwm = str(entry.get("pwm") or "")
    if is_enable:
        return saved_enable.isdigit() and int(saved_enable) >= 1 and int(saved_enable) == value
    return saved_enable == "1" and saved_pwm.isdigit() and int(saved_pwm) == value


def _fan_file(path: str, value: int) -> bool:
    """A fan's speed or mode: only a pwm file of a hwmon device, with a value such a file takes."""
    from backend.config import FAN_MIN_PWM, HOST_SYS
    from backend.hardware import fan_board, fans

    base = re.escape((HOST_SYS or "/sys").rstrip("/"))
    if not re.fullmatch(base + r"/class/hwmon/hwmon\d{1,3}/pwm\d{1,2}(_enable)?", path) or not 0 <= value <= 255:
        raise ValueError("only a fan's pwm file, with a value from 0 to 255")
    hw = os.path.dirname(path)
    fname = os.path.basename(path)
    is_enable = fname.endswith("_enable")
    channel = fname[:-7] if is_enable else fname
    # CPU fan (pwm3) floor is enforced unconditionally across every board regardless of fan_state.json
    if fname == "pwm3" and value < FAN_MIN_PWM:
        raise ValueError(f"CPU fan (pwm3) PWM must be at least {FAN_MIN_PWM}")
    if fname == "pwm3_enable" and value < 1:
        raise ValueError("CPU fan (pwm3) enable must be at least 1")
    driven = fan_board.driven(fans.known_board(hw))
    if driven is not None and channel not in driven:
        if not _is_board_handback(hw, channel, is_enable, value):
            raise ValueError(f"fan channel {channel} is not driven on this board")
    return bool(fans._write_sysfs(path, value))


def _fan_register(channel: int, pwm_val: int) -> bool:
    """A fan of the embedded controller on the boards that have one (fans.ZettlabMmioFanController)."""
    from backend.config import FAN_MIN_PWM
    from backend.hardware import fans

    if channel not in (1, 2, 3) or not 0 <= pwm_val <= 255:
        raise ValueError("channel 1 to 3, a value from 0 to 255")
    if channel == 3 and 0 < pwm_val < FAN_MIN_PWM:
        raise ValueError(f"CPU fan (channel 3) PWM must be 0 (firmware auto) or at least {FAN_MIN_PWM}")
    mmio = fans.get_mmio_fan_controller()
    if mmio is None:
        raise ValueError("this machine has no such fan controller")
    return bool(mmio.write_pwm(channel, pwm_val))


def _in_storage(path: str, *, leaf: bool = True) -> str:
    """The resolved `path` when it is inside the storage folders and not Kiboto's own
    (validate_share_path); the caller acts on this, never on the path it was sent. For a `leaf` its
    folder is resolved, so a link at the end is not followed (owners are set with lchown). A `..`
    is refused: resolved before or after a link in front of it, it names two different folders."""
    from backend.services.samba_engine import validate_share_path

    if not os.path.isabs(path or "") or "\x00" in path or ".." in path.split("/"):
        raise ValueError("an absolute path inside the storage folders, with no '..' in it")
    if not leaf:
        return validate_share_path(path)
    folder, name = os.path.split(os.path.normpath(path))
    if not name:
        raise ValueError("a file or folder inside the storage folders")
    return os.path.join(validate_share_path(folder), name)


def _no_root(*ids: int) -> None:
    if any(type(i) is not int or i <= 0 for i in ids):
        raise ValueError("files go to a person or the file server, never to root")


def _a_files_owner(uid: int, gid: int) -> bool:
    """Who hand_back may give a file back to: a person (Kiboto's numbers) or the file server's
    nobody, with a person's group, users, nobody's or the web process's group; never root or another
    of the machine's own accounts. False for the web process's own user: what it made stays as it is."""
    from backend.services import smb_accounts

    _no_root(uid, gid)

    def ids(name: str) -> tuple[int | None, int | None]:
        try:
            p = pwd.getpwnam(name)
        except KeyError:
            return None, None
        return p.pw_uid, p.pw_gid

    (web_uid, web_gid), (nobody_uid, nobody_gid) = ids(USER), ids("nobody")
    people = range(smb_accounts.FIRST_UID, LAST_UID)
    if gid not in people and gid not in {smb_accounts.GROUP_ID, nobody_gid, web_gid}:
        raise ValueError("files go back to a person's group or the file server's")
    if uid == web_uid:
        return False
    if uid not in people and uid != nobody_uid:
        raise ValueError("files go back to a person or the file server, never to a system account")
    return True


def _kibotos_own(path: str) -> os.stat_result:
    """What hand_back and like_source change: a file Kiboto made a moment ago (root's or the web
    process's), as it is now. The change is then made only if the same file is still there."""
    from backend import owned

    st = os.lstat(path)
    if st.st_uid not in owned._ours():
        raise ValueError("only a file Kiboto made is handed on")
    return st


def _files(name: str) -> Callable[..., Any]:
    """owned.py's own function for files and folders in the storage folders (ADR 0006 step 8): the
    door hands what the web process made to the folder's people."""

    def run(**kw: Any) -> Any:
        from backend import owned
        from backend.fsutil import prune_protected

        for key in ("path", "dst", "src"):
            if key in kw:
                kw[key] = _in_storage(kw[key])
        for key in ("folder", "top"):
            if key in kw:
                kw[key] = _in_storage(kw[key], leaf=False)
        if name == "to_people":
            _no_root(*owned._ids(kw["user"], kw["group"]))
        if name in ("to_people", "to_person") and kw["mode"] & ~0o777:
            raise ValueError("a folder's rights, without set-id bits")
        if name == "to_person":
            from backend.services import smb_accounts

            if not smb_accounts.FIRST_UID <= kw["uid"] < LAST_UID:
                raise ValueError("account numbers come from Kiboto's own range")
            _no_root(kw["gid"])
        if name == "hand_back":
            if not _a_files_owner(kw["uid"], kw["gid"]):
                return None  # the web process's own file stays its own
            return owned._hand(kw["path"], kw["uid"], kw["gid"], _kibotos_own(kw["path"]))
        if name == "like_source":
            return owned.like_source(kw["src"], kw["dst"], expect=_kibotos_own(kw["dst"]))
        if name == "give_back":
            return owned.give_back(kw["top"], prune_protected)
        return getattr(owned, name)(**kw)

    return run


def _smartctl(args: list[Any], limit: float) -> dict[str, Any]:
    from backend.hardware import smart_read

    return smart_read.read_in_door(args, limit)


_TAP = re.compile(r"kbt[0-9a-f]{8}")


def _tap_owner() -> str:
    """The account a machine's tap device belongs to: the one QEMU runs as in the machine's own
    unit (vm_unit.machine_user: kiboto-vm when that account is there), else the web user. Taps
    come from the door only where machines run in their own units (Kiboto OS); QEMU as kiboto-vm
    could not open a tap of the web user's ("could not configure /dev/net/tun") and fell back to
    NAT. Never a name the caller gives: one of the two accounts."""
    from backend.services import vm_unit

    owner = vm_unit.machine_user()
    owner = USER if owner == "root" else owner
    if owner not in (USER, vm_unit.VM_USER):
        raise ValueError("a tap device belongs to Kiboto's user or the machines' user")
    return owner


def _friendly_ip_error(raw: str) -> str:
    """Maps raw `ip` stderr text to a plain-English operational message."""
    low = (raw or "").lower()
    if any(k in low for k in ("cannot find device", "does not exist", "no such device")):
        return "The virtual machine network device or bridge could not be found."
    if any(k in low for k in ("device or resource busy", "busy", "file exists", "in use")):
        return "The virtual machine network device is busy or already in use."
    if any(k in low for k in ("operation not permitted", "permission denied")):
        return "Permission was denied while configuring the virtual machine network device."
    return "Could not configure the virtual machine network device. Check the system logs for details."


def _tap_uid(name: str, net: str = "/sys/class/net") -> int:
    """Who the tap device `name` belongs to (-1: nobody, or not readable)."""
    try:
        with open(f"{net}/{name}/owner", encoding="ascii") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return -1


def _vm_tap(name: str, bridge: str) -> bool:
    """A virtual machine's tap device on a bridge, owned by the account QEMU runs as (_tap_owner;
    vm_qemu.tap_name): only a name of that form, only on a bridge that is there. A tap left with
    another owner (made for the web user before) is made again."""
    from backend.proc import run_bounded

    if not _TAP.fullmatch(name) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", bridge):
        raise ValueError("a machine's tap device on a bridge")
    if not os.path.isdir(f"/sys/class/net/{bridge}/bridge"):
        raise ValueError(f"{bridge} is not a bridge here")
    from backend.services.vm_net import is_container_bridge

    if is_container_bridge(bridge):  # a container network, not the home network
        raise ValueError(f"{bridge} is a container network")
    owner = _tap_owner()
    there = os.path.exists(f"/sys/class/net/{name}")
    stale = there and _tap_uid(name) != pwd.getpwnam(owner).pw_uid
    steps = [["link", "del", "dev", name]] if stale else []
    if stale or not there:
        steps.append(["tuntap", "add", "dev", name, "mode", "tap", "user", owner])
    steps += [["link", "set", "dev", name, "master", bridge], ["link", "set", "dev", name, "up"]]
    for step in steps:
        r = run_bounded(["ip", *step], timeout=15, capture_output=True, text=True)
        if r.returncode != 0:
            raw = (r.stderr or r.stdout or "").strip()
            logger.warning("[Door] ip %s failed for tap %s on %s: %s", " ".join(step[:2]), name, bridge, raw)
            raise RuntimeError(_friendly_ip_error(raw))
    _forwarding()
    return True


def _vm_tap_at(name: str, bridge: str, index: int, vlan: int) -> bool:
    """A machine's network adapter `index` (0 to 3) as a tap device on a bridge of Kiboto's list
    (vm_net.bridges_in: never a container network or a VLAN bridge Kiboto made), with VLAN `vlan`
    (0: none, else 1 to 4094; vm_tap). Added beside vm.tap, which older Kibotos still call."""
    from backend.services import vm_net, vm_tap

    if type(index) is not int or not 0 <= index < vm_tap.MAX_ADAPTERS:
        raise ValueError("a machine has network adapters 0 to 3")
    vm_tap.checked_vlan(vlan)
    if not vm_tap.name_fits(name, index) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", bridge):
        raise ValueError("a machine's tap device on a bridge")
    if bridge not in vm_net.bridges_in(vm_net.OWN_NET_DIR) or not os.path.isdir(f"/sys/class/net/{bridge}/bridge"):
        raise ValueError(f"{bridge} is not a bridge a machine may join here")
    vm_tap.make(name, bridge, vlan, _tap_owner())
    _forwarding()
    return True


def _vm_tap_remove(name: str) -> bool:
    """The tap goes, and a VLAN bridge it leaves empty (vm_tap.remove)."""
    from backend.services import vm_tap

    if not vm_tap.TAP.fullmatch(name):
        raise ValueError("a machine's tap device")
    vm_tap.remove(name)
    _forwarding()
    return True


def _forwarding(also: tuple[str, ...] = ()) -> None:
    """Kiboto's lines in Docker's forwarding chain follow the bridges machines are on now
    (machine_forwarding: same-bridge frames, light machines out); a failure is only logged."""
    from backend.services import machine_forwarding

    machine_forwarding.keep(also)


def _light_terminal(name: str, *, connection: socket.socket) -> None:
    from backend.services import lxc_terminal

    lxc_terminal.serve_here(name, connection)


def _light_desktop(name: str, step: str, user: str, secret: str) -> dict[str, Any]:
    """Add a desktop / Remove the desktop in a light machine, one step: fixed programs inside it only (lxc_desktop
    checks the step, the machine and the user again); the password comes only in `secret` and never leaves."""
    from backend.services import lxc_desktop

    return lxc_desktop.step_here(name, step, user, secret)


def _lxc(name: str) -> Callable[..., Any]:
    """Light machines (LXC containers): lxc_host's own root step. lxc_host checks every argument
    again (lxc_rules: names, choices, folders; the config is written only from its own list of
    keys) and reads paths only from root's own records, never from the web process's files."""

    def run(**kw: Any) -> Any:
        from backend.services import lxc_host

        out = getattr(lxc_host, name)(**kw)
        if name in ("start_here", "stop_here", "delete_here"):  # its end joins or leaves a bridge
            link = str(out.get("link") or "") if name == "start_here" and isinstance(out, dict) else ""
            _forwarding((link,) if link else ())
        return out

    return run


def _netboot(name: str) -> Callable[..., Any]:
    """Install on a PC over the network (ADR 0032): netboot_host's own root step. It checks every
    argument again (the port and address are the machine's own home port's, the PCs are network card
    addresses, at most four) and writes dnsmasq's settings only from them; the packages are its own
    fixed list."""

    def run(**kw: Any) -> Any:
        from backend.services import netboot_host

        return getattr(netboot_host, name)(**kw)

    return run


def _btrfs_maint(name: str) -> Callable[..., Any]:
    """btrfs_maintenance's own root operation for a checked Btrfs pool id."""

    def run(**kw: Any) -> Any:
        from backend.hardware.pal import btrfs_maintenance, pool_rules

        pool_rules.pool_id(kw["pool_id"])
        return getattr(btrfs_maintenance, name)(**kw)

    return run


def _address_short(on: bool) -> bool:
    """Kiboto at this machine's name without a number: the one rule, on or off. The service file is this
    version's own (short_address.SOURCE, root's), so no address, port or rule comes with the request."""
    from backend.services import short_address

    return short_address.set_here(on)


def _block_topology(**kw: Any) -> Any:
    """Read-only lsblk partition & block topology tree via host door."""
    from backend.hardware import block_topology

    return block_topology.get_topology_here(include_virtual=bool(kw.get("include_virtual", False)))


def _machine_boot_profile(**kw: Any) -> Any:
    """Read-only systemd boot time and slow-unit startup profiler via host door."""
    from backend.services import host_boot

    return host_boot.get_boot_profile_here(limit=int(kw.get("limit", 30)))


def _machine_failed_units(**kw: Any) -> Any:
    """Read-only systemd failed units and current-boot error journal via host door."""
    from backend.services import host_failed_units

    return host_failed_units.get_failed_units_here(limit=int(kw.get("limit", 40)))


def _machine_log_read(**asked: Any) -> Any:
    """One look at the journal: a service from the list, a level, two times and a word (journal_log.py)."""
    from backend.services import journal_log

    return journal_log.read_here(**asked)


def _machine_logins(**kw: Any) -> Any:
    """Read-only active host sessions and recent SSH authentication audit via host door."""
    from backend.services import host_logins

    return host_logins.get_logins_here(limit=int(kw.get("limit", 40)))


def _machine_timers() -> Any:
    """Read-only systemd timer schedule listing on Kiboto OS."""
    from backend.services import host_timers

    return host_timers.list_timers_here()


def _btrfs_subvols(**kw: Any) -> Any:
    """Read-only Btrfs subvolume and snapshot listing for a checked Btrfs pool id."""
    from backend.hardware.pal import btrfs_subvolumes, pool_rules

    pool_rules.pool_id(kw["pool_id"])
    return btrfs_subvolumes.list_subvolumes_here(kw["pool_id"])


def _btrfs_compsize(pool_id: str, gone: Callable[[], bool]) -> Any:
    """What compression saves on a Btrfs pool (later-compression): compsize over the pool's own mount
    point, looked up here from the id (never a path from the caller); only the totals go back."""
    from backend.hardware.pal import btrfs_compsize, pool_rules

    pool_rules.pool_id(pool_id)
    return btrfs_compsize.measure_here(pool_id, gone)


def _btrfs_inode_paths(pool_id: str, root: int, inode: int) -> Any:
    """The paths of one damaged file of a Btrfs pool, from its subvolume id and inode number
    (feat-btrfs-path): read only; the pool and the subvolume are looked up here, never sent."""
    from backend.hardware.pal import btrfs_subvolumes

    return btrfs_subvolumes.inode_paths_here(pool_id, root, inode)


def _zfs_props(name: str) -> Callable[..., Any]:
    """zfs_properties' own root operation for a checked ZFS pool name."""

    def run(**kw: Any) -> Any:
        from backend.hardware.pal import pool_rules, zfs_properties

        pool_rules.pool_id(kw["pool_id"])
        return getattr(zfs_properties, name)(**kw)

    return run


def _zfs_snaps(name: str) -> Callable[..., Any]:
    """zfs_snapshots' own root operation for a checked ZFS pool name."""

    def run(**kw: Any) -> Any:
        from backend.hardware.pal import pool_rules, zfs_snapshots

        pool_rules.pool_id(kw["pool_id"])
        return getattr(zfs_snapshots, name)(**kw)

    return run


def _zfs_datasets(name: str) -> Callable[..., Any]:
    """zfs_datasets' own root operation for a checked ZFS pool name."""

    def run(**kw: Any) -> Any:
        from backend.hardware.pal import pool_rules, zfs_datasets

        pool_rules.pool_id(kw["pool_id"])
        return getattr(zfs_datasets, name)(**kw)

    return run


def _zfs_arc_set(max_bytes: int) -> dict[str, Any]:
    from backend.hardware.pal import zfs_arc

    return zfs_arc.set_arc_max_here(int(max_bytes))


def _zfs_aux(name: str) -> Callable[..., Any]:
    """zfs_aux's own root operation for a checked ZFS pool name."""

    def run(**kw: Any) -> Any:
        from backend.hardware.pal import pool_rules, zfs_aux

        pool_rules.pool_id(kw["pool_id"])
        return getattr(zfs_aux, name)(**kw)

    return run


def _pool_enc(name: str) -> Callable[..., Any]:
    """pool_encryption's own root operation for a checked ZFS pool name."""

    def run(**kw: Any) -> Any:
        from backend.hardware.pal import pool_encryption, pool_rules

        pool_rules.pool_id(kw["pool_id"])
        return getattr(pool_encryption, name)(**kw)

    return run


def _renamed(kw: dict[str, Any]) -> None:
    from backend.hardware.pal import pool_rules

    pool_rules.pool_name(kw["new_name"])


def _firewall_apply(st: dict[str, Any]) -> None:
    from backend.services import firewall

    # only the settings the page offers, whatever was sent, and that the owner has just named the home networks
    firewall.apply({**firewall.cleaned(st), **({"answered": True} if st.get("answered") is True else {})})
    _forwarding()  # Docker's chain beside it (machine_forwarding)


def _firewall(name: str) -> Callable[..., Any]:
    """Turning the firewall on as a trial (firewall.try_on cleans what was sent), keeping it,
    turning it off again, and how long is left."""

    def run(**kw: Any) -> Any:
        from backend.services import firewall

        return getattr(firewall, name)(**kw)

    return run


LOADED = door.version()  # the code this door started with; Kiboto compares the files of now with it
TEXT, ON, MAYBE_TEXT, MAP, NUMBER, LIST = (str,), (bool,), (str, type(None)), (dict,), (int,), (list,)
LAST_UID = 60000  # Kiboto's account numbers: smb_accounts.FIRST_UID up to here


def _boot_start_once(name: str, user_id: str, password: str) -> dict[str, Any]:
    """A copy holding a Kiboto older than the release floor only with an administrator's password."""
    from backend.services import boot_environments, release_floor

    older_ok = release_floor.AdminWord(user_id, password)
    return boot_environments.start_once(name, data_dir=DATA_DIR, older_ok=older_ok)


def _boot_cancel_once() -> dict[str, Any]:
    from backend.services import boot_environments

    return boot_environments.cancel_once(data_dir=DATA_DIR)


def _boot_clear_trial() -> dict[str, Any]:
    from backend.services import boot_environments

    return boot_environments.clear_boot_trial(data_dir=DATA_DIR)


def _boot_delete_copy(name: str) -> dict[str, Any]:
    from backend.services import boot_environments

    return boot_environments.delete_copy(name, data_dir=DATA_DIR)


def _boot_promote_copy(name: str, user_id: str, password: str) -> dict[str, Any]:
    from backend.services import boot_environments, release_floor

    older_ok = release_floor.AdminWord(user_id, password)
    return boot_environments.promote_copy(name, data_dir=DATA_DIR, older_ok=older_ok)


def _system_disk(step: str) -> Callable[..., Any]:
    """The system disk's clean-up (system_disk_clean): look at what would go, or remove it."""

    def run() -> dict[str, Any]:
        from backend.services import system_disk_clean

        return system_disk_clean.look() if step == "look" else system_disk_clean.clean()

    return run


def _measure_system_disk() -> dict[str, int]:
    from backend.services import system_disk_measure

    return system_disk_measure.measure_here()


def _sys_disks(name: str) -> Callable[..., Any]:
    """Two system disks (system_disk_pair), or moving to another (system_disk_home). The caller names a disk by its serial number; which disks
    may be erased, and the administrator's password, are checked there."""

    def run(**kw: Any) -> dict[str, Any]:
        from backend.services import system_disk_home, system_disk_pair

        own = system_disk_home if name in ("move_here", "stop_here") else system_disk_pair
        return getattr(own, name)(**kw)

    return run


def _reset(name: str) -> Callable[..., Any]:
    """Reset, "Settings to new" (system_reset). The caller hands on a password. What goes is a fixed list there."""

    def run(**kw: Any) -> Any:
        from backend.services import system_reset

        return getattr(system_reset, name)(**kw)

    return run


def watch_move_at_start() -> None:
    """Arm the one-boot trial from the root service even if the web process cannot start."""
    from backend import runtime
    from backend.services import system_disk_home, system_disk_start

    if not runtime.managed_host():
        return
    try:
        if (system_disk_start.state().get("moved") or {}).get("trying"):
            system_disk_home.at_start()
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Door] the move trial could not be started: %s", e)


def reset_at_start() -> None:
    """The first start with new settings: is it well? Then what went is deleted, else it all comes back."""
    import subprocess

    from backend import runtime
    from backend.services import system_reset

    if not runtime.managed_host():
        return
    if system_reset.state().get("phase") not in ("trying", "clearing"):
        return

    def settle() -> None:
        try:
            system_reset.clear_until_done()
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):  # retry at the next start
            logger.exception("[Door] the reset could not be finished")

    threading.Thread(target=settle, daemon=True, name="settings-reset").start()


def _boot_bring_back(name: str) -> dict[str, Any]:
    """The private folders a copy still holds go back into the running system (no rollback)."""
    from backend.services import boot_environments

    return boot_environments.bring_back_folders(name, data_dir=DATA_DIR)


def _boot_promote_preview(name: str) -> dict[str, Any]:
    """Reads only: what "Make permanent" of this copy would put back and keep (OSIMAGE-2)."""
    from backend.services import boot_environments

    return boot_environments.promote_preview(name, data_dir=DATA_DIR)


def _debian_updates() -> bool:
    """Debian's point releases, on a click (A10): a unit of its own installs them."""
    from backend.services import debian_updates

    return debian_updates._start_here()


def _vm_run_unit(vm_id: str, argv: list[Any], tpm: bool, cpus: str) -> int:
    """The machine's log in its own folder at the door's machines place (door_places). A folder that
    is not there (a record that names no place yet) gives a start error that says so: its unit's
    shell could not open the log and ended at once."""
    from backend.services import vm_store, vm_unit

    log = vm_store.vm_file(vm_id, "swtpm.log" if tpm else "qemu.log")
    if not os.path.isdir(os.path.dirname(log)):
        raise ValueError(
            f"The machine's folder {os.path.dirname(log)} is not there: the root service does not know "
            "where the machines are kept. Restart the machine, or make or take in its pool again."
        )
    return vm_unit.start_here(vm_id, [str(a) for a in argv], log, tpm=bool(tpm), cpus=str(cpus))


def _vm_tpm_share(vm_id: str) -> int:
    """The machine's vTPM state readable for Kiboto (a clone, a backup); the folder is the door's."""
    from backend.services import vm_store, vm_unit

    return vm_unit.share_tpm_state_here(vm_store.vm_file(vm_id, "tpm"))


def _vm_virtiofs_start(vm_id: str, path: str, index: int, read_only: bool) -> int:
    """One of a machine's folders over virtiofs (vfs-1): virtiofsd in a unit of its own as the machines'
    user, only for a folder that is its own real path inside the storage folders (vm_virtiofs.checked_folder)."""
    from backend.services import vm_virtiofs

    return vm_virtiofs.start_here(vm_id, path, index, bool(read_only))


def _vm_release_devices(keep: list[Any], drop: list[Any]) -> dict[str, list[str]]:
    """USB devices a machine no longer holds, taken back from the machines' user (OS9-APPSVM-8)."""
    from backend.services import vm_passthrough

    return vm_passthrough.release_here([str(k) for k in keep], [str(d) for d in drop])


def _vm_end_unit(vm_id: str, force: bool) -> bool:
    from backend.services import vm_unit

    return vm_unit.end_here(vm_id, bool(force))


def _vm_end_run(
    vm_id: str, force: bool, pid: int, start_ticks: int, deadline_ns: int, gone: Callable[[], bool]
) -> bool:
    from backend.services import vm_unit

    return vm_unit.end_run_here(vm_id, force, pid, start_ticks, deadline_ns, gone)


def _vm_forget_unit(vm_id: str) -> bool:
    """A deleted machine's failed units cleared (vmfixh); unit_of refuses anything but a machine id."""
    from backend.services import vm_unit

    return vm_unit.forget_here(vm_id)


def _vm_grant_devices(usb: list[Any], pci: list[Any]) -> dict[str, list[str]]:
    """A machine's USB and PCI devices for Kiboto's user, before it starts (A6)."""
    from backend.services import vm_passthrough

    return vm_passthrough.grant_here([str(u) for u in usb], [str(p) for p in pci])


def _vm_pci(name: str) -> Callable[..., Any]:
    """The passthrough page's root work (ADR 0013), each with the admin's password checked there."""

    def run(**kw: Any) -> Any:
        from backend.services import vm_pci

        return getattr(vm_pci, name)(**kw)

    return run


def _vm_gpu_rom(vm_id: str, slot: str, user_id: str, password: str, code: str) -> dict[str, Any]:
    """A card's vBIOS for its machine (vm_gpu), with the admin's password checked there."""
    from backend.services import vm_gpu

    return vm_gpu.read_rom_with_password(vm_id=vm_id, slot=slot, user_id=user_id, password=password, code=code)


def _ssh_admin(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import ssh_admin

        return getattr(ssh_admin, name)(**kw)

    return run


def _replication(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import replication_engine

        return getattr(replication_engine, name)(**kw)

    return run


def _remotes(name: str) -> Callable[..., Any]:
    def run(**kw: Any) -> Any:
        from backend.services import replication_remotes

        return getattr(replication_remotes, name)(**kw)

    return run


def _sysmove(name: str) -> Callable[..., Any]:
    """system_disk_move's own function: what stayed on the system disk moved to a pool (APPSVM-4);
    the folders are worked out there from a kind, a name and a pool the kernel has mounted."""

    def run(**kw: Any) -> Any:
        from backend.services import system_disk_move

        return getattr(system_disk_move, name)(**kw)

    return run


def _sysmove_drop(kind: str, name: str, pool: str, which: str) -> Any:
    """sysmove.drop (OS10-DOOR-11). Before the source on the system disk is deleted ("old"), its copy
    on the pool must be marked finished and be the source's, compared file by file now: the mark and
    the copy sit in a pool's top folder, which the web process may write, so neither a missing mark
    nor a folder made there by hand lets root delete the source. A copy reached through a link (or
    one that is the source itself) is refused. Checked and deleted in the same folders, held open."""
    from backend.services import system_disk_move as sdm

    if which == "old":
        return sdm.drop_compared(kind=kind, name=name, pool=pool)
    return sdm.drop_here(kind=kind, name=name, pool=pool, which=which)


def _vm_place(name: str) -> Callable[..., Any]:
    """vm_places' own function: a machine's folder as a dataset or subvolume of its own (ADR 0015);
    names are checked there and looked up under the machines' folder."""

    def run(**kw: Any) -> Any:
        from backend.services import vm_places

        return getattr(vm_places, name)(**kw)

    return run


OPERATIONS: dict[str, Operation] = {
    "door.ping": Operation(lambda: "pong", {}),
    "door.version": Operation(lambda: LOADED, {}),
    "host.set_name": Operation(_host("set_host_name"), {"name": TEXT}, max_len=63),
    "host.set_time_zone": Operation(_host("set_time_zone"), {"zone": TEXT}, max_len=64),
    "host.set_clock_automatic": Operation(_host("set_clock_automatic"), {"on": ON}),
    "host.set_ntp_servers": Operation(_host_ntp_set, {"servers": LIST}, max_len=256),
    "host.restart_service": Operation(_host_service_restart, {"service_id": TEXT}, max_len=64),
    "host.set_power_profile": Operation(_host_power_profile_set, {"profile": TEXT}, max_len=32),
    "host.kernel_diag": Operation(_host_kernel_diag, {"include_warnings": ON, "limit": NUMBER}, max_len=64),
    "host.set_ssh": Operation(_host("set_ssh"), {"on": ON}),
    # the WireGuard module for a WireGuard app (a fixed name, nothing to choose): the app never
    # gets SYS_MODULE on Kiboto OS
    "host.load_wireguard": Operation(_host("load_wireguard"), {}),
    "host.ssh_passwords": Operation(_host("set_ssh_passwords"), {"on": ON}),
    # an administrator's SSH keys, on an account of their own (A9): ssh_admin checks every key
    "host.ssh_admin_status": Operation(_ssh_admin("status_here"), {}),
    # the root service checks the password itself and gives a ticket for one change (E5)
    "host.ssh_admin_ticket": Operation(
        _ssh_admin("ticket_here"), {"user_id": TEXT, "password": TEXT, "code": TEXT}, max_len=256
    ),
    "host.ssh_admin_keys_ticket": Operation(
        _ssh_admin("set_keys_with_ticket_here"), {"lines": LIST, "ticket": TEXT, "user_id": TEXT}
    ),
    # the network's settings, each tried with the machine's own way back (hardware/net/managed.py,
    # which checks every value); the trial's state is in the data folder, where the page reads it
    "network.try_address": Operation(_net("start_trial"), {"changes": MAP}),
    "network.try_bridge": Operation(_net("start_bridge_trial"), {"on": ON, "port": TEXT, "now": MAP}, max_len=32),
    "network.try_vlan": Operation(
        _net("start_vlan_trial"), {"parent": TEXT, "vlan_id": NUMBER, "now": MAP}, max_len=32
    ),
    "network.remove_vlan": Operation(_net("start_vlan_removal"), {"name": TEXT}, max_len=32),
    "network.try_mtu": Operation(_net("start_mtu_trial"), {"port": TEXT, "mtu": NUMBER, "now": MAP}, max_len=32),
    "network.try_bond": Operation(
        _net("start_bond_trial"), {"members": LIST, "mode": TEXT, "miimon": NUMBER, "now": MAP}, max_len=32
    ),
    "network.remove_bond": Operation(_net("start_bond_removal"), {}),
    # a settings copy's network files after a restore (A2): start_files_trial checks every name and text
    "network.try_files": Operation(_net("start_files_trial"), {"files": MAP}),
    "network.set_wol": Operation(_net("set_wake_on_lan"), {"port": TEXT, "on": ON}, max_len=32),
    "network.keep": Operation(_net("keep"), {"key": MAYBE_TEXT}, max_len=128),
    "network.go_back": Operation(_net("go_back"), {"key": MAYBE_TEXT}, max_len=128),
    "network.settle": Operation(_net("settle"), {}),
    "network.trial_status": Operation(_net("trial_status"), {}),
    "network.ensure_fallback": Operation(_net("ensure_fallback"), {}),
    "network.listening_ports": Operation(_network_listening_ports, {}, max_len=64),
    "firewall.apply": Operation(_firewall_apply, {"st": MAP}),
    "firewall.try_on": Operation(_firewall("try_on"), {"st": MAP}),
    "firewall.keep": Operation(_firewall("keep_trial"), {}),
    "firewall.back": Operation(_firewall("back_from_trial"), {}),
    "firewall.trial": Operation(_firewall("trial_status"), {}),
    "address.short": Operation(_address_short, {"on": ON}, at_once=1),
    # accounts and file servers (samba_host checks the names; the door checks the numbers)
    "samba.point_here": Operation(_samba_point_here, {}),
    "samba.reload": Operation(_samba("reload"), {"changed": (dict, type(None)), "numbers": MAP}),
    "samba.set_password": Operation(
        _samba("set_password"), {"name": TEXT, "number": NUMBER, "password": TEXT}, max_len=128
    ),
    "samba.remove": Operation(_samba("remove"), {"name": TEXT}, max_len=64),
    "samba.sessions": Operation(_samba_sessions_list, {}, max_len=64),
    "samba.disconnect_session": Operation(_samba_sessions_disconnect, {"pid": NUMBER}, max_len=64),
    "samba.set_enabled": Operation(_samba("set_enabled"), {"name": TEXT, "enabled": ON}, max_len=64),
    "nfs.apply": Operation(_nfs_apply, {}),
    "nfs.sessions": Operation(_nfs_sessions, {}, max_len=64),
    # storage (ADR 0006 step 4)
    "storage.create_snapshot": Operation(
        _storage("create_snapshot"),
        {
            "pool_id": TEXT,
            "subvol_name": TEXT,
            "snapshot_name": TEXT,
            "readonly": ON,
            "worm_mode": MAYBE_TEXT,
            "retention_days": (int, type(None)),
        },
        max_len=128,
    ),
    "storage.delete_snapshot": Operation(
        _storage("delete_snapshot"),
        {"pool_id": TEXT, "snapshot_name": TEXT, "break_glass": ON, "reason": TEXT},
        max_len=512,
    ),
    "storage.scrub": Operation(_storage("trigger_scrub"), {"pool_id": TEXT, "action": TEXT}, max_len=128),
    "storage.create_pool": Operation(
        _let_in_after(_storage("create_pool", _new_pool)),
        {
            "name": TEXT,
            "fs_type": TEXT,
            "profile": TEXT,
            "disks": LIST,
            "mountpoint": TEXT,
            "encrypt": ON,
            "auto_unlock": ON,
        },
        max_len=256,
    ),
    "storage.unlock_pool": Operation(
        _let_in_after(_pool_enc("unlock_pool_here")),
        {"pool_id": TEXT, "recovery_key": TEXT, "remember": ON, "use_saved": ON},
        max_len=256,
    ),
    "storage.lock_pool": Operation(_pool_enc("lock_pool_here"), {"pool_id": TEXT}, max_len=128),
    "storage.rotate_pool_key": Operation(
        _pool_enc("rotate_key_here"), {"pool_id": TEXT, "current_key": MAYBE_TEXT}, max_len=256
    ),
    "storage.confirm_pool_key": Operation(
        _pool_enc("confirm_key_here"), {"pool_id": TEXT, "recovery_key": TEXT}, max_len=256
    ),
    "storage.cancel_pool_key": Operation(_pool_enc("cancel_key_here"), {"pool_id": TEXT}, max_len=128),
    "storage.pool_auto_unlock": Operation(
        _pool_enc("set_auto_unlock_here"),
        {
            "pool_id": TEXT,
            "enabled": ON,
            "recovery_key": TEXT,
            "strict_pcr7": ON,
            "recovery_key_confirmed": ON,
        },
        max_len=256,
    ),
    "storage.pool_key_status": Operation(_pool_enc("key_status_here"), {"pool_id": TEXT}, max_len=128),
    "storage.aux_plan": Operation(_zfs_aux("plan_here"), {"pool_id": TEXT}, max_len=128),
    "storage.aux_add": Operation(_zfs_aux("add_here"), {"pool_id": TEXT, "role": TEXT, "drives": LIST}, max_len=256),
    "storage.aux_remove": Operation(_zfs_aux("remove_here"), {"pool_id": TEXT, "device": TEXT}, max_len=256),
    "storage.set_zfs_arc_max": Operation(_zfs_arc_set, {"max_bytes": NUMBER}),
    "storage.zfs_props_set": Operation(
        _zfs_props("set_properties_here"),
        {
            "pool_id": TEXT,
            "autotrim": TEXT,
            "autoexpand": TEXT,
            "compression": TEXT,
            "atime": TEXT,
            "recordsize": TEXT,
        },
        max_len=128,
    ),
    "shares.set_compression": Operation(_share_compression, {"name": TEXT, "value": TEXT}, max_len=256),
    "storage.zfs_history": Operation(_zfs_history, {"pool_id": TEXT, "limit": NUMBER}, max_len=128),
    "cards.eject": Operation(_cards("unmount_slot_here"), {"slot": TEXT}, max_len=8),
    "cards.rescan": Operation(_cards("rescan_reader_here"), {"usb_reset": ON}),
    "storage.zfs_trim": Operation(_zfs_props("trim_pool_here"), {"pool_id": TEXT, "action": TEXT}, max_len=128),
    "storage.zfs_snapshot_hold": Operation(
        _zfs_snaps("set_hold_here"),
        {"pool_id": TEXT, "snapshot": TEXT, "hold": ON},
        max_len=350,
    ),
    "storage.zfs_snapshot_destroy": Operation(
        _zfs_snaps("destroy_snapshot_here"),
        {"pool_id": TEXT, "snapshot": TEXT},
        max_len=350,
    ),
    "storage.zfs_dataset_quota": Operation(
        _zfs_datasets("set_quota_here"),
        {"pool_id": TEXT, "dataset": TEXT, "quota_bytes": NUMBER},
        max_len=256,
    ),
    "storage.btrfs_status": Operation(_btrfs_maint("status_here"), {"pool_id": TEXT}, max_len=128),
    "storage.btrfs_subvolumes": Operation(_btrfs_subvols, {"pool_id": TEXT}, max_len=128),
    # a damaged file's names from what a kernel read error gives: its subvolume id and inode number
    "storage.btrfs_inode_paths": Operation(
        _btrfs_inode_paths, {"pool_id": TEXT, "root": NUMBER, "inode": NUMBER}, max_len=128
    ),
    # what compression saves on a Btrfs pool: reads every file, so only when an administrator asks;
    # two pools at most at once, and Cancel (the caller closing the connection) ends it
    "storage.btrfs_compsize": Operation(_btrfs_compsize, {"pool_id": TEXT}, max_len=128, at_once=2, watches=True),
    "machine.timers": Operation(_machine_timers, {}, max_len=64),
    "machine.logins": Operation(_machine_logins, {"limit": NUMBER}, max_len=64),
    "machine.boot_profile": Operation(_machine_boot_profile, {"limit": NUMBER}, max_len=64),
    "machine.failed_units": Operation(_machine_failed_units, {"limit": NUMBER}, max_len=64, at_once=2),
    # the journal, read only: 200 rows, about 3 seconds and 512 kB a look; the word is never in a command, and
    # every row leaves without the secrets in it
    "machine.log_read": Operation(
        _machine_log_read,
        {"service": TEXT, "level": TEXT, "since": NUMBER, "before": NUMBER, "skip": NUMBER, "find": TEXT},
        max_len=220,
        at_once=2,
    ),
    "storage.block_topology": Operation(_block_topology, {"include_virtual": ON}, max_len=64),
    "storage.btrfs_balance_start": Operation(
        _btrfs_maint("start_balance_here"),
        {"pool_id": TEXT, "dusage": NUMBER, "musage": NUMBER, "full": ON},
        max_len=128,
    ),
    "storage.btrfs_balance_cancel": Operation(_btrfs_maint("cancel_balance_here"), {"pool_id": TEXT}, max_len=128),
    "storage.import_pool": Operation(
        _let_in_after(_storage("import_pool", _imported)),
        {"pool_id": TEXT, "fs_type": TEXT, "target_mount": MAYBE_TEXT, "force": ON, "guid": TEXT},
        max_len=256,
    ),
    "storage.rename_pool": Operation(
        _storage("rename_pool", _renamed), {"pool_id": TEXT, "new_name": TEXT}, max_len=128
    ),
    "storage.export_pool": Operation(
        _storage("export_pool"), {"pool_id": TEXT, "force": ON, "pids": LIST}, max_len=128
    ),
    "storage.destroy_pool": Operation(_storage("destroy_pool"), {"pool_id": TEXT}, max_len=128),
    "storage.erase_pool": Operation(_places_after(_storage("erase_pool")), {"pool_id": TEXT}, max_len=128),
    "storage.allow_changes": Operation(_storage("allow_changes"), {"pool_id": TEXT, "rewrite": ON}, max_len=128),
    "storage.replace_plan": Operation(_storage("replace_plan"), {"pool_id": TEXT}, max_len=128),
    # which drives "Delete and erase drives" would erase: their labels are root's to read
    "storage.erase_plan": Operation(_storage("erase_plan"), {"pool_id": TEXT}, max_len=128),
    "storage.scrub_result": Operation(_storage("scrub_result_of"), {"pool_id": TEXT}, max_len=128),
    "storage.discover_pools": Operation(_storage("discover_external_pools"), {}),
    "diagnostics.dmesg": Operation(_dmesg, {"max_lines": NUMBER}),
    "storage.replace_drive": Operation(
        _storage("replace_drive"), {"pool_id": TEXT, "old": TEXT, "new": TEXT}, max_len=256
    ),
    # B3-10: an encrypted mirror's dead drive, with the pool's recovery key the person typed
    "storage.replace_drive_key": Operation(
        _storage("replace_drive"), {"pool_id": TEXT, "old": TEXT, "new": TEXT, "key": TEXT}, max_len=256
    ),
    # the replacement guide: a pool's drive (by serial) out of use before the pull, or back in use
    "storage.drive_use": Operation(_storage("drive_use"), {"pool_id": TEXT, "serial": TEXT, "out": ON}, max_len=256),
    # the same, the member checked to sit on the drive the page chose (A11-SEC-3); the op above stays for
    # an older web process during an update, and refuses a serial two drives share
    "storage.drive_use_on": Operation(
        _storage("drive_use", _a_kernel_name), {"pool_id": TEXT, "serial": TEXT, "dev": TEXT, "out": ON}, max_len=256
    ),
    # ADR 0018: a failing drive copied onto a spare while it still reads, both named by serial
    "storage.spare_plan": Operation(_storage("spare_plan"), {"pool_id": TEXT}, max_len=128),
    "storage.copy_to_spare": Operation(
        _storage("copy_to_spare"), {"pool_id": TEXT, "failing": TEXT, "spare": TEXT}, max_len=128
    ),
    "storage.finish_spare_copy": Operation(
        _storage("finish_spare_copy"), {"pool_id": TEXT, "failing": TEXT, "spare": TEXT}, max_len=128
    ),
    "storage.erase_drive": Operation(
        _storage("erase_drive", _a_whole_drive), {"path": TEXT, "confirm": TEXT}, max_len=256
    ),
    "storage.grow_plan": Operation(_storage("grow_plan"), {"pool_id": TEXT}, max_len=128),
    "storage.grow_pool": Operation(
        _storage("grow_pool"), {"pool_id": TEXT, "way": TEXT, "to": TEXT, "drives": LIST}, max_len=256
    ),
    # the data key (ADR 0006 step 6)
    "keys.text": Operation(_key("key_text"), {}),
    "keys.wanted": Operation(_key("wanted"), {}),
    "keys.ensure": Operation(_key("ensure"), {}),
    "keys.status": Operation(_key("status"), {}),
    "keys.to_write_down": Operation(_key("recovery_key_to_write_down"), {}),
    "keys.written_down": Operation(_key("written_down"), {}),
    "keys.unlock": Operation(_key("unlock"), {"typed": TEXT}, max_len=64),
    "keys.adopt": Operation(
        _key_by_admin("adopt"),
        {"data_key": TEXT, "box": MAP, "user_id": TEXT, "password": TEXT},
        max_len=256,
    ),
    "keys.renew": Operation(_key_by_admin("renew_recovery_key"), {"user_id": TEXT, "password": TEXT}, max_len=256),
    # E1: a new data key everywhere; the one before is handed over only while a replacement finishes
    "keys.replace": Operation(_key_by_admin("replace"), {"user_id": TEXT, "password": TEXT}, max_len=256),
    # B3-8: an app's folder the web process can't read (a database's), archived and restored with
    # its owners; only an app's own folder, and parts only in the app backups' folder
    "apps.archive_folder": Operation(_app_folders("archive_here"), {"folder": TEXT, "part": TEXT}, max_len=4096),
    "apps.restore_folder": Operation(_app_folders("restore_here"), {"part": TEXT, "target": TEXT}, max_len=4096),
    # off-site "Replace this app": a version's copy swapped into <apps folder>/<app> from its stage
    "apps.replace_folder": Operation(_replace_app_folder, {"folder": TEXT, "stage": TEXT, "swap": ON}, max_len=4096),
    # an app removed without a copy: its own folder goes too (only <apps folder>/<app>, no link)
    "apps.remove_folder": Operation(_remove_app_folder, {"folder": TEXT}, max_len=4096),
    "apps.chown_app_dir": Operation(
        _app_folders("chown_app_dir_here"), {"target": TEXT, "uid": NUMBER, "gid": NUMBER}, max_len=4096
    ),
    # a person's own app asking for full control: an admin's password, checked here, allows exactly
    # those requests once (services/elevation_grants)
    "docker.elevation_grant": Operation(
        _elevation_grant("grant_here"),
        {"user_id": TEXT, "password": TEXT, "code": MAYBE_TEXT, "digests": LIST},
        max_len=4096,
    ),
    # the administrators' password hashes docker.elevation_grant and host.ssh_admin_ticket check (root's own)
    "accounts.admin_verifier": Operation(
        _admin_verifier,
        {
            "change": TEXT,
            "user_id": TEXT,
            "username": TEXT,
            "verifier": TEXT,
            "actor_id": TEXT,
            "password": TEXT,
        },
        max_len=512,
    ),
    # the second sign-in steps those operations check (root's own; admin_second_steps)
    "accounts.second_step": Operation(
        _second_step,
        {
            "change": TEXT,
            "user_id": TEXT,
            "secret": TEXT,
            "codes": LIST,
            "code": TEXT,
            "current_code": TEXT,
            "password": TEXT,
            "actor_id": TEXT,
        },
        max_len=512,
    ),
    "docker.elevation_ticket": Operation(
        _docker_elevation_ticket,
        {"method": TEXT, "path": TEXT, "body_sha256": TEXT, "body_b64": MAYBE_TEXT},
        max_len=65536,
    ),
    "keys.previous": Operation(_key("previous_text"), {}),
    "keys.drop_previous": Operation(_key("drop_previous"), {}),
    "keys.wrapped": Operation(_key("wrapped_text"), {}),
    # people's files (ADR 0006 step 8)
    "files.like_folder": Operation(_files("like_folder"), {"path": TEXT}, max_len=4096),
    "files.rights_again": Operation(_files("rights_again"), {"path": TEXT}, max_len=4096),
    "files.like_source": Operation(_files("like_source"), {"src": TEXT, "dst": TEXT}, max_len=4096),
    "files.hand_back": Operation(_files("hand_back"), {"path": TEXT, "uid": NUMBER, "gid": NUMBER}, max_len=4096),
    "files.give_back": Operation(_files("give_back"), {"top": TEXT}, max_len=4096),
    "files.to_people": Operation(
        _files("to_people"), {"folder": TEXT, "user": TEXT, "group": TEXT, "mode": NUMBER}, max_len=4096
    ),
    "files.to_person": Operation(
        _files("to_person"), {"folder": TEXT, "uid": NUMBER, "gid": NUMBER, "mode": NUMBER}, max_len=4096
    ),
    # fans (ADR 0006 step 6)
    "fans.sysfs": Operation(_fan_file, {"path": TEXT, "value": NUMBER}, max_len=128),
    "fans.ec_pwm": Operation(_fan_register, {"channel": NUMBER, "pwm_val": NUMBER}),
    # updates and packages (ADR 0006 step 5)
    # an older version only with an administrator's password, checked here (OS10-DOOR-7)
    "update.start": Operation(
        _update_start, {"image": TEXT, "version": TEXT, "user_id": TEXT, "password": TEXT}, max_len=320
    ),
    "update.back": Operation(
        _update_back, {"snapshot_id": TEXT, "user_id": TEXT, "password": TEXT}, max_len=256, at_once=1
    ),
    "packages.add_missing": Operation(_packages("add_missing"), {}),
    "sftp.start": Operation(_sftp("start_unit_here"), {"port": NUMBER}),
    "sftp.stop": Operation(_sftp("stop_unit_here"), {}),
    # kept terminal sessions (term-3): tmux in a service of its own as Kiboto's user, fixed command, no arguments
    "terminal.keep_start": Operation(_term("keep_start_here"), {}),
    "terminal.keep_stop": Operation(_term("keep_stop_here"), {}),
    "iscsi.apply": Operation(_iscsi("apply_here"), {"disks": LIST}, max_len=4096),
    "iscsi.make_file": Operation(
        _iscsi("make_file_here"), {"path": TEXT, "size_gb": NUMBER, "fresh": ON}, max_len=4096
    ),
    "iscsi.remove_file": Operation(_iscsi("remove_file_here"), {"path": TEXT}, max_len=4096),
    "replication.run": Operation(_replicate, {"job": MAP}, max_len=512),
    "replication.key": Operation(_replication_key, {}),
    "replication.copies": Operation(_replication("copies_here"), {"job": MAP}, max_len=512),
    "replication.bring_back": Operation(
        _replication("bring_back_here"), {"job": MAP, "snapshot": TEXT, "remote_id": TEXT}, max_len=512
    ),
    # OS10-DOOR-5: the machines a copy comes back from, written only with an administrator's password
    "replication.remotes": Operation(_remotes("list_here"), {}),
    "replication.remote_save": Operation(
        _remotes("save_here"),
        {"host": TEXT, "user": TEXT, "port": NUMBER, "fingerprint": TEXT, "user_id": TEXT, "password": TEXT},
        max_len=256,
    ),
    "replication.forget_host": Operation(_forget_replication_host, {"host": TEXT, "port": NUMBER}, max_len=256),
    # ADR 0015: a machine's copy opened for a test start or a restore, closed again, checked over SSH
    "replication.open_copy": Operation(_replication("open_copy_here"), {"job": MAP, "snapshot": TEXT}, max_len=512),
    "replication.close_copy": Operation(_replication("close_copy_here"), {"job": MAP}, max_len=512),
    "replication.check_copy": Operation(_replication("check_copy_here"), {"job": MAP, "snapshot": TEXT}, max_len=512),
    "button.wait": Operation(_button_wait, {"seconds": NUMBER}, at_once=2),  # one more across a restart
    # media pools (mkt-v): drives of any size with a SnapRAID safety copy, joined by mergerfs. create
    # formats only whole drives the machine lists now and nothing uses (never the system disk); run
    # starts one SnapRAID run of a pool the door made; replace puts a new drive in a failed one's place;
    # remove takes a pool apart and never formats or deletes a file (mkt-v2); fs is ext4 or xfs (mkt-v2)
    "media_pool.create": Operation(
        _media_pool("create_here"), {"name": TEXT, "data": LIST, "parity": LIST, "fs": TEXT}, max_len=32, at_once=1
    ),
    "media_pool.run": Operation(
        _media_pool("run_here"), {"name": TEXT, "action": TEXT, "disk": TEXT, "force": ON}, max_len=32
    ),
    "media_pool.replace": Operation(
        _media_pool("replace_here"), {"name": TEXT, "slot": TEXT, "disk": TEXT}, max_len=32, at_once=1
    ),
    "media_pool.remove": Operation(_media_pool("remove_here"), {"name": TEXT}, max_len=32, at_once=1),
    "merge.add": Operation(
        _merge("add_here"),
        {"name": TEXT, "path": TEXT, "slow_mount": TEXT, "slow_pool": TEXT},
        max_len=4096,
        at_once=1,
    ),
    "merge.remove": Operation(_merge("remove_here"), {"path": TEXT}, max_len=4096),
    "merge.ensure": Operation(_merge("ensure_here"), {}),
    "tier.move": Operation(
        _tier_move, {"fast": TEXT, "slow": TEXT, "keep_free": NUMBER, "files": LIST}, max_len=4096, at_once=2
    ),
    "opens.watch": Operation(_opens_watch, {"folders": LIST}, max_len=4096),
    "offsite.read": Operation(_offsite_read, {"repo_id": TEXT}, max_len=64),
    "offsite.stop_read": Operation(_offsite_stop, {"repo_id": TEXT}, max_len=64),
    "scripts.run": Operation(_scripts_run, {"script_id": TEXT}, max_len=32),
    "scripts.stop": Operation(_scripts_stop, {"script_id": TEXT}, max_len=32),
    "snapshots.list": Operation(_snapshots("listing_here"), {"name": TEXT, "rel": TEXT, "pool_id": TEXT}, max_len=8192),
    "snapshots.restore": Operation(
        _snapshots("restore_here"), {"name": TEXT, "rel": TEXT, "overwrite": ON, "pool_id": TEXT}, max_len=8192
    ),
    "snapshots.rollback": Operation(
        _snapshots("rollback_here"), {"name": TEXT, "pool_id": TEXT, "safety": TEXT}, max_len=512
    ),
    "snapshots.convert": Operation(_snapshots("convert_here"), {"share": TEXT}, max_len=256),
    "offsite.restore": Operation(
        _offsite_restore, {"repo_id": TEXT, "snapshot_id": TEXT, "path": TEXT, "target": TEXT}, max_len=8192
    ),
    "hosts.apps": Operation(_apps_hosts, {}),
    "names.ensure": Operation(_names, {}),
    "power.run": Operation(_power, {"action": TEXT}, max_len=16),
    "power.off_past_updates": Operation(_off_past_updates, {"why": TEXT}, max_len=16),
    "power.wake": Operation(_wake, {"epoch": NUMBER}),
    "cloud.mount": Operation(
        _cloud_mount, {"name": TEXT, "remote_path": TEXT, "vfs_cache": TEXT, "read_only": ON}, max_len=1024
    ),
    "cloud.unmount": Operation(_cloud_unmount, {"name": TEXT}, max_len=128),
    # ADR 0021: a person's own cloud account, and other machines' NFS shares (Kiboto OS)
    "cloud.mount_person": Operation(
        _cloud_mount_person,
        {"owner": TEXT, "user_id": TEXT, "name": TEXT, "remote_path": TEXT, "vfs_cache": TEXT, "read_only": ON},
        max_len=1024,
    ),
    "cloud.unmount_person": Operation(
        _cloud_unmount_person, {"owner": TEXT, "user_id": TEXT, "name": TEXT}, max_len=128
    ),
    # a copy a restore or a rollback kept, counted and deleted as root (R5-SECSTORE-10)
    "kept_copies.count": Operation(_kept_copies("_door_count"), {"path": TEXT}, max_len=4096),
    "kept_copies.delete": Operation(_kept_copies("_door_delete"), {"path": TEXT}, max_len=4096),
    "remote.nfs_mount": Operation(
        _nfs_mount, {"name": TEXT, "server": TEXT, "export": TEXT, "read_only": ON}, max_len=1024
    ),
    "remote.nfs_unmount": Operation(_nfs_unmount, {"name": TEXT}, max_len=128),
    "copy.mount": Operation(_card, {"device": TEXT, "offset": (int,)}, max_len=128),
    "copy.unmount": Operation(_uncard, {}),
    "pools.look": Operation(_pools_look, {}),
    # the same look with the recovery key, opening encrypted pools by their key boxes (A1): an
    # operation of its own, so a page of the version before still finds pools.look as it was
    "pools.look_with_key": Operation(_pools_look, {"recovery_key": TEXT}, max_len=64),
    "pools.keybox_refresh": Operation(_keybox_refresh, {}),
    "pools.bring_back": Operation(_pools_bring_back, {}),
    "kiboto.restart": Operation(_restart_kiboto, {"delay": (int,)}),
    "crypt.mount": Operation(
        _crypt_mount, {"cipher": TEXT, "plain": TEXT, "password": TEXT, "read_only": ON}, max_len=4096
    ),
    "crypt.unmount": Operation(_crypt_unmount, {"path": TEXT}, max_len=4096),
    # an encrypted folder opened with its recovery key, and its password changed (with the old one
    # or the key): the key and passwords go to gocryptfs on stdin only, never on its command line
    "crypt.mount_key": Operation(
        _crypt_mount_key, {"cipher": TEXT, "plain": TEXT, "master_key": TEXT, "read_only": ON}, max_len=4096, at_once=2
    ),
    "crypt.passwd": Operation(
        _crypt_passwd, {"cipher": TEXT, "secret": TEXT, "new_password": TEXT, "with_key": ON}, max_len=4096, at_once=2
    ),
    # an encrypted shared folder whose making failed: only its empty hidden folder for the files,
    # <parent>/.kiboto-crypt/<name>, found from the shared folder's path (owner, 21 Dec)
    "crypt.tidy": Operation(_crypt_tidy, {"path": TEXT}, max_len=4096),
    # a shared folder encrypted as a whole on a ZFS pool (owner decision 1, 20 Dec): its own dataset,
    # named by its pool and its folder's name only; the folder key goes to zfs on stdin
    "fenc.create": Operation(
        _fenc("create_here"), {"pool_id": TEXT, "name": TEXT, "folder_id": TEXT, "password": TEXT}, max_len=256
    ),
    "fenc.unlock": Operation(_fenc("unlock_here"), {"pool_id": TEXT, "name": TEXT, "secret": TEXT}, max_len=256),
    "fenc.lock": Operation(_fenc("lock_here"), {"pool_id": TEXT, "name": TEXT}, max_len=256),
    "fenc.password": Operation(
        _fenc("password_here"), {"pool_id": TEXT, "name": TEXT, "secret": TEXT, "new_password": TEXT}, max_len=256
    ),
    "fenc.new_recovery": Operation(
        _fenc("new_recovery_here"), {"pool_id": TEXT, "name": TEXT, "secret": TEXT}, max_len=256
    ),
    # open at start, sealed to the TPM: refused until it is built (batch 4 of the feature)
    # open at start, both engines (folder_seal): a ZFS folder by pool_id + name, a gocryptfs one by path + folder_id
    "fenc.seal": Operation(
        _fenc_seal,
        {"pool_id": TEXT, "name": TEXT, "path": TEXT, "folder_id": TEXT, "secret": TEXT, "on": ON},
        max_len=4096,
        at_once=2,
    ),
    # people's own passwords in a ZFS folder's key box (owner, 21 Dec): one person's slot set with the
    # folder's password, its recovery key or their own, or people's slots taken out (no secret); the
    # box is rewritten only while it is still the one the caller read (box_was, its digest)
    "fenc.slots": Operation(
        _fenc("slots_here"),
        {
            "pool_id": TEXT,
            "name": TEXT,
            "folder_id": TEXT,
            "action": TEXT,
            "people": LIST,
            "secret": TEXT,
            "new_password": TEXT,
            "box_was": TEXT,
        },
        max_len=256,
        at_once=2,
    ),
    "files.home": Operation(_home, {"username": TEXT, "quota_bytes": NUMBER, "only_limit": ON}, max_len=64),
    "files.retire_home": Operation(
        _retire_home, {"username": TEXT, "files": TEXT, "give_to": TEXT, "aside": ON}, max_len=64
    ),
    "usb.open": Operation(_usb("open_disk"), {"device": TEXT}, max_len=128),
    "usb.eject": Operation(_usb("eject"), {"path": TEXT}, max_len=4096),
    "vm.tap": Operation(_vm_tap, {"name": TEXT, "bridge": TEXT}, max_len=32),
    "vm.tap_remove": Operation(_vm_tap_remove, {"name": TEXT}, max_len=32),
    "vm.tap_at": Operation(_vm_tap_at, {"name": TEXT, "bridge": TEXT, "index": NUMBER, "vlan": NUMBER}, max_len=32),
    # A15: a machine (or its vTPM) in a unit of its own, as Kiboto's user; the log path is the door's
    # (cpus: "0,1,...,127" for a machine kept to many cores; the id is checked against _ID there)
    "restore.applied": Operation(_restore_applied, {}, max_len=64),
    # a settings restore an administrator allows with their own password (checked against root's copy)
    "restore.permit": Operation(_restore_permit("allow_here"), {"user_id": TEXT, "password": TEXT}, max_len=256),
    "restore.permit_drop": Operation(_restore_permit("drop_here"), {}, max_len=64),
    # before a staged restore is applied: root's folders in the data folder on its way go to the web user
    "restore.prepare": Operation(_restore_prepare, {}, max_len=64),
    "vm.run_unit": Operation(_vm_run_unit, {"vm_id": TEXT, "argv": LIST, "tpm": ON, "cpus": TEXT}, max_len=1024),
    "vm.tpm_share": Operation(_vm_tpm_share, {"vm_id": TEXT}, max_len=64),
    # a machine's shared folder over virtiofs: its id, the folder's real path and its number (vfs-1)
    "vm.virtiofs_start": Operation(
        _vm_virtiofs_start, {"vm_id": TEXT, "path": TEXT, "index": NUMBER, "read_only": ON}, max_len=4096
    ),
    "vm.release_devices": Operation(_vm_release_devices, {"keep": LIST, "drop": LIST}, max_len=64),
    "vm.end_unit": Operation(_vm_end_unit, {"vm_id": TEXT, "force": ON}, max_len=64),
    "vm.end_run": Operation(
        _vm_end_run,
        {"vm_id": TEXT, "force": ON, "pid": NUMBER, "start_ticks": NUMBER, "deadline_ns": NUMBER},
        max_len=64,
        watches=True,
    ),
    "vm.forget_unit": Operation(_vm_forget_unit, {"vm_id": TEXT}, max_len=64),
    "vm.grant_devices": Operation(_vm_grant_devices, {"usb": LIST, "pci": LIST}, max_len=64),
    # the IOMMU flags and cards kept from the start (ADR 0013): fixed files, the admin's password
    "vm.iommu_flags": Operation(
        _vm_pci("iommu_with_password"), {"on": ON, "user_id": TEXT, "password": TEXT, "code": TEXT}, max_len=256
    ),
    "vm.reserve_pci": Operation(
        _vm_pci("reserve_with_password"),
        {"slot": TEXT, "on": ON, "user_id": TEXT, "password": TEXT, "code": TEXT},
        max_len=256,
    ),
    # a graphics card's vBIOS read from sysfs into its machine's folder (ADR 0013, vm_gpu): only a card
    # the machine has, display-class, one the PCI page lets machines have, on vfio-pci, machine off
    "vm.read_rom": Operation(
        _vm_gpu_rom, {"vm_id": TEXT, "slot": TEXT, "user_id": TEXT, "password": TEXT, "code": TEXT}, max_len=256
    ),
    "vm.place_make": Operation(_vm_place("make_here"), {"vm_id": TEXT}, max_len=64),
    "vm.place_convert": Operation(_vm_place("convert_here"), {"vm_id": TEXT}, max_len=64),
    "vm.place_drop": Operation(_vm_place("drop_here"), {"name": TEXT}, max_len=128),
    # the machines' folder, a plain folder on ZFS, made a dataset while every machine is off
    "vm.place_top": Operation(_vm_place("top_here"), {}, at_once=1),
    # a linked copy made by the storage: a ZFS snapshot and clone, or a btrfs snapshot (ADR 0015)
    "vm.place_link": Operation(_vm_place("link_here"), {"vm_id": TEXT, "new_id": TEXT}, max_len=64),
    "sysmove.copy": Operation(
        _sysmove("copy_here"), {"kind": TEXT, "name": TEXT, "pool": TEXT}, max_len=1024, at_once=1
    ),
    "sysmove.drop": Operation(
        _sysmove_drop, {"kind": TEXT, "name": TEXT, "pool": TEXT, "which": TEXT}, max_len=1024, at_once=1
    ),
    "sysmove.place": Operation(_sysmove("place_here"), {"pool": TEXT}, max_len=1024),
    "sysmove.halt": Operation(_sysmove("halt_here"), {}, at_once=1),
    "firstrun.notice": Operation(_firstrun("notice"), {}),
    "firstrun.clear": Operation(_firstrun("clear"), {}),
    "console.refresh": Operation(_console_refresh, {}),
    "packages.check": Operation(_packages("check"), {}),
    "packages.host_set": Operation(_packages("host_set"), {}),
    "packages.security": Operation(_packages("security"), {}),
    "packages.debian_updates": Operation(_debian_updates, {}),
    "packages.nvidia": Operation(_nvidia, {"on": ON}),
    "packages.zfs": Operation(_zfs_add, {}, at_once=1),
    "disks.smartctl": Operation(_smartctl, {"args": LIST, "limit": (int, float)}, max_len=64),
    "smart.self_test": Operation(_self_test, {"dev_name": TEXT, "action": TEXT}, max_len=32),
    # the new-drive check's write pass: drive_write_pass.span checks the drive again every time
    "drive_check.may_erase": Operation(_may_erase, {"dev": TEXT, "confirm": TEXT}, max_len=128),
    "drive_check.write_span": Operation(
        _write_span, {"dev": TEXT, "start": NUMBER, "length": NUMBER, "phase": TEXT, "confirm": TEXT}, max_len=128
    ),
    "drives.sleep_after": Operation(_sleep_after, {"minutes": NUMBER}),
    "disks.detach": Operation(_disks_detach, {"dev": TEXT, "serial": TEXT}, max_len=128),
    "disks.rescan": Operation(_disks_rescan, {}),
    "storage.share_limit": Operation(
        _storage("set_share_limit", _share_folder), {"path": TEXT, "quota_bytes": NUMBER}, max_len=4096
    ),
    "storage.share_folder": Operation(_share_folder_made, {"path": TEXT, "quota_bytes": NUMBER}, max_len=4096),
    # "Start from this copy once" (A4): the choice is written for GRUB, nothing restarts here
    "boot.start_once": Operation(_boot_start_once, {"name": TEXT, "user_id": TEXT, "password": TEXT}, max_len=256),
    "boot.cancel_once": Operation(_boot_cancel_once, {}),
    "boot.clear_trial": Operation(_boot_clear_trial, {}),
    "boot.promote_copy": Operation(_boot_promote_copy, {"name": TEXT, "user_id": TEXT, "password": TEXT}, max_len=256),
    "boot.promote_preview": Operation(_boot_promote_preview, {"name": TEXT}, max_len=96),
    "boot.delete_copy": Operation(_boot_delete_copy, {"name": TEXT}, max_len=96),
    "boot.bring_back": Operation(_boot_bring_back, {"name": TEXT}, max_len=96),
    # the system disk's clean-up takes no argument: what goes is a fixed list, worked out here
    "system_disk.look": Operation(_system_disk("look"), {}, at_once=2),
    "system_disk.clean": Operation(_system_disk("clean"), {}, at_once=1),
    # a second system disk: look, erase one disk and copy the system to it (an administrator's password,
    # checked here), take one of two that work away and empty it (the same password), go on with the disk
    # that works, and keep both the same
    "sysdisks.look": Operation(_sys_disks("look_here"), {}, at_once=2),
    "sysdisks.add": Operation(
        _sys_disks("add_here"),
        {"disk": TEXT, "seen": TEXT, "user_id": TEXT, "password": TEXT},
        max_len=256,
        at_once=1,
    ),
    "sysdisks.remove": Operation(
        _sys_disks("remove_here"), {"disk": TEXT, "user_id": TEXT, "password": TEXT}, max_len=256, at_once=1
    ),
    "sysdisks.leave": Operation(_sys_disks("leave_here"), {}, at_once=1),
    "sysdisks.check": Operation(_sys_disks("check_here"), {}, at_once=1),
    # moving to another disk: erase the chosen disk and copy Kiboto to it (the same password), and stop
    # before the restart, which empties the new disk again
    "sysdisks.move": Operation(
        _sys_disks("move_here"),
        {"disk": TEXT, "seen": TEXT, "user_id": TEXT, "password": TEXT},
        max_len=256,
        at_once=1,
    ),
    # reads only: how much a move would copy, for the question before it
    "sysdisks.measure": Operation(_measure_system_disk, {}, at_once=1),
    "sysdisks.stop": Operation(
        _sys_disks("stop_here"), {"disk": TEXT, "user_id": TEXT, "password": TEXT}, max_len=256, at_once=1
    ),
    # reset, "Settings to new": what goes (reads only), do it at the next start (an administrator's
    # password, checked here), or take that back
    "sysreset.look": Operation(_reset("look_here"), {}, at_once=1),
    "sysreset.ask": Operation(
        _reset("ask_here"), {"user_id": TEXT, "password": TEXT, "seen": TEXT}, max_len=256, at_once=1
    ),
    "sysreset.cancel": Operation(_reset("cancel_here"), {}, at_once=1),
    # light machines (LXC containers, administrators only in the web process): made from the signed
    # image list, unprivileged, in units of their own
    "lxc.create": Operation(_lxc("create_here"), {"spec": MAP, "pool": TEXT, "serial": TEXT}, max_len=1024, at_once=2),
    "lxc.configure": Operation(_lxc("configure_here"), {"name": TEXT, "changes": MAP}, max_len=64),
    # Privileged or a device given: only with an administrator's password, checked here (ADR 0006)
    "lxc.configure_admin": Operation(
        _lxc("configure_admin_here"), {"name": TEXT, "changes": MAP, "user_id": TEXT, "password": TEXT}, max_len=256
    ),
    "lxc.start": Operation(_lxc("start_here"), {"name": TEXT}, max_len=64, at_once=4),
    "lxc.stop": Operation(_lxc("stop_here"), {"name": TEXT, "force": ON}, max_len=64, at_once=4),
    "lxc.delete": Operation(_lxc("delete_here"), {"name": TEXT, "keep_disk": ON}, max_len=64, at_once=2),
    "lxc.terminal": Operation(_light_terminal, {"name": TEXT}, max_len=40, at_once=4),
    "lxc.list": Operation(_lxc("list_here"), {}, at_once=4),
    # a desktop inside a light machine (lxc_desktop; administrators only, only when pressed): one fixed step
    "lxc.desktop": Operation(
        _light_desktop, {"name": TEXT, "step": TEXT, "user": TEXT, "secret": TEXT}, max_len=128, at_once=2
    ),
    # install on a PC over the network (ADR 0032; administrators only in the web process, off by default)
    "packages.netboot": Operation(_netboot("packages_here"), {}, at_once=1),
    "netboot.apply": Operation(
        _netboot("apply_here"),
        {"interface": TEXT, "network": TEXT, "http": TEXT, "machines": LIST, "look": ON},
        max_len=32,
        at_once=1,
    ),
    "netboot.status": Operation(_netboot("status_here"), {}, at_once=2),
}


def _check_nested(value: Any, name: str, depth: int = 0) -> None:
    """Rejects null bytes, excessive nesting, and oversized collections inside LIST/MAP arguments."""
    if depth > MAX_NESTING_DEPTH:
        raise ValueError(f"{name} is nested too deeply")
    if type(value) is str:
        if "\x00" in value:
            raise ValueError(f"{name} contains a null byte")
        return
    if type(value) is list:
        if len(value) > MAX_COLLECTION_ITEMS:
            raise ValueError(f"{name} has too many items")
        for item in value:
            _check_nested(item, name, depth + 1)
        return
    if type(value) is dict:
        if len(value) > MAX_COLLECTION_ITEMS:
            raise ValueError(f"{name} has too many items")
        for k, v in value.items():
            if type(k) is not str or "\x00" in k:
                raise ValueError(f"{name} has an invalid key")
            _check_nested(v, name, depth + 1)


def _checked(request: Any) -> tuple[Operation, dict[str, Any]]:
    """The operation and its arguments, or ValueError saying what is wrong with the request."""
    if not isinstance(request, dict) or not isinstance(request.get("op"), str):
        raise ValueError("not a request")
    op = OPERATIONS.get(request["op"])
    if op is None:
        raise ValueError(f"no such operation: {request['op'][:60]}")
    args = request.get("args") or {}
    if not isinstance(args, dict) or set(args) != set(op.args):
        raise ValueError(f"{request['op']} takes {', '.join(sorted(op.args)) or 'nothing'}")
    for name, kinds in op.args.items():
        value = args[name]
        if type(value) not in kinds:  # bool is not int, int is not bool
            raise ValueError(f"{name} must be {' or '.join(k.__name__ for k in kinds)}")
        if type(value) is str and (len(value) > op.max_len or "\x00" in value):
            raise ValueError(f"{name} is too long")
        if type(value) in (list, dict):
            _check_nested(value, name)
    return op, args


def handle(request: Any, uid: int, *, connection: socket.socket | None = None) -> dict[str, Any]:
    """One request from a caller with this uid, answered as {"ok", "result"} or {"ok", "error"}."""
    name = str(request.get("op"))[:60] if isinstance(request, dict) else "?"
    try:
        op, args = _checked(request)
    except ValueError as e:
        _audit(uid, name, "refused", str(e))
        return {"ok": False, "error": str(e)}
    if op.gate is not None and not op.gate.acquire(blocking=False):
        _audit(uid, name, "refused", "busy")
        return {
            "ok": False,
            "error": f"{name} is running as often as it may at once: try again later",
            "kind": "runtime",
        }
    try:
        if name == "lxc.terminal":
            # Only a checked local peer can receive the PTY. Never accept a socket or fd from JSON.
            if connection is None:
                raise ValueError("Missing terminal connection")
            op.run(connection=connection, **args)
            result = None
        elif op.watches:
            result = op.run(gone=_gone(connection), **args)
        else:
            result = op.run(**args)
    except (
        OSError,
        ValueError,
        RuntimeError,
        TypeError,
        LookupError,
        PlatformCapabilityError,
        subprocess.SubprocessError,
        sqlite3.Error,
    ) as e:  # told
        logger.warning("[Door] %s failed: %s", name, e)
        _audit(uid, name, "failed", str(e))
        kind = _kind(e)
        return {"ok": False, "error": str(e), "kind": kind, "text": getattr(e, "text", None)}
    except _UNEXPECTED_ERRORS as e:
        logger.exception("[Door] %s failed unexpectedly", name)
        _audit(uid, name, "failed", type(e).__name__)
        return {"ok": False, "error": "internal door error", "kind": "runtime", "text": None}
    finally:
        if op.gate is not None:
            op.gate.release()
    _audit(uid, name, "done", "")
    return {"ok": True, "result": result}


def _gone(conn: socket.socket | None) -> Callable[[], bool]:
    """Whether the caller of a watching operation has closed its connection: after its one request
    line it sends nothing more, so the connection turning readable with no data left means it left."""

    def gone() -> bool:
        if conn is None:
            return False
        try:
            looking = select.poll()  # poll, not select: a door with many connections has high fd numbers
            looking.register(conn, select.POLLIN | select.POLLHUP | select.POLLERR)
            return bool(looking.poll(0)) and conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
        except BlockingIOError:
            return False
        except OSError:
            return True  # reset, or closed under us: the caller is gone either way

    return gone


def _kind(e: Exception) -> str:
    """What the caller raises again on its side (door.DoorError.as_error, and the storage
    adapter's own kinds in generic_linux._through_door)."""
    if isinstance(e, ValueError):
        return "value"
    if isinstance(e, FileNotFoundError):
        return "not_found"
    if isinstance(e, PermissionError):
        return "permission"
    if isinstance(e, PoolUsedElsewhere):
        return "used_elsewhere"
    if isinstance(e, LookupError):
        return "lookup"
    if isinstance(e, (RuntimeError, subprocess.SubprocessError, sqlite3.Error)):
        return "runtime"
    return "capability" if isinstance(e, PlatformCapabilityError) else "other"


def _rotate_audit(path: str, max_bytes: int = AUDIT_MAX_BYTES, backups: int = AUDIT_BACKUPS) -> bool:
    """Rotates door-audit.log when it reaches max_bytes (symlink-safe via lstat)."""
    with _AUDIT_LOCK:
        try:
            st = os.lstat(path)
        except OSError:
            return False
        if not stat.S_ISREG(st.st_mode) or st.st_size < max_bytes:
            return False
        for idx in range(backups, 0, -1):
            src = path if idx == 1 else f"{path}.{idx - 1}"
            dst = f"{path}.{idx}"
            try:
                if os.path.lexists(src):
                    os.replace(src, dst)
            except OSError:
                return False
        return True


def _audit(uid: int, op: str, outcome: str, why: str) -> None:
    line = json.dumps({"at": round(time.time()), "uid": uid, "op": op, "outcome": outcome, "why": why[:200]})
    try:
        with _AUDIT_LOCK:
            _rotate_audit(AUDIT)
            with os.fdopen(_audit_file(AUDIT), "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError as e:
        # a full disk must not stop what makes room on it: the line goes to the system's journal
        logger.warning("[Door] the audit line was not written: %s", e)
        with contextlib.suppress(OSError):
            syslog.syslog(syslog.LOG_AUTHPRIV | syslog.LOG_WARNING, f"kiboto-door audit {line}")


def _audit_file(path: str) -> int:
    """The log, opened for appending. It is in the data folder, which the web process owns: a link
    put in its place, or a file that is not root's own, is moved aside and a new log begun, so root
    never writes through a link or into a file someone else chose."""
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    for attempt in (0, 1):
        try:
            fd = os.open(path, flags, 0o640)
        except OSError:
            if attempt:
                raise
            os.unlink(path)  # a link: taken away (the name, not what it points at)
            continue
        st = os.fstat(fd)
        if st.st_uid == os.geteuid() and st.st_nlink == 1 and stat.S_ISREG(st.st_mode):
            # root's own file, readable by the folder's group (the web process's, which shows it)
            os.fchown(fd, -1, os.stat(os.path.dirname(path) or ".").st_gid)
            os.fchmod(fd, 0o640)
            return fd
        os.close(fd)
        if attempt:
            raise OSError(f"{path} is not a file of this service's own")
        os.unlink(path)
    raise OSError(f"{path} could not be opened")


def allowed_uids() -> set[int]:
    """Root, and the user the web process runs as once it has one."""
    uids = {0}
    try:
        uids.add(pwd.getpwnam(USER).pw_uid)
    except KeyError:
        logger.debug("[Door] no %s user yet: root only", USER)
    return uids


def peer_uid(conn: socket.socket) -> int:
    creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII"))
    _pid, uid, _gid = struct.unpack("iII", creds)
    return uid


def _serve_one(conn: socket.socket, uids: set[int]) -> None:
    with conn:
        uid = peer_uid(conn)
        if uid not in uids:
            uids = allowed_uids()  # the web user may have been made since the door started
        if uid not in uids:
            _audit(uid, "?", "refused", "not an allowed user")
            conn.sendall(b'{"ok": false, "error": "not allowed"}\n')
            return
        conn.settimeout(30)
        data = b""
        while not data.endswith(b"\n") and len(data) <= MAX_REQUEST:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
        try:
            request = json.loads(data) if len(data) <= MAX_REQUEST else None
        except ValueError:
            request = None
        if isinstance(request, dict) and request.get("op") == "lxc.terminal":
            reply = handle(request, uid, connection=conn)
            if reply["ok"]:
                return  # the sole reply was the descriptor, and the caller has now closed the connection
        elif isinstance(request, dict) and getattr(OPERATIONS.get(str(request.get("op"))), "watches", False):
            reply = handle(request, uid, connection=conn)  # it looks whether its caller went away (Cancel)
        else:
            reply = handle(request, uid)
        answer = json.dumps(reply, default=str).encode() + b"\n"
        try:
            conn.sendall(answer)
        except (BrokenPipeError, ConnectionResetError):  # the caller went away (a restart) meanwhile
            name = str(request.get("op"))[:60] if isinstance(request, dict) else "?"
            logger.warning("[Door] %s finished after its caller had gone; the answer was not sent", name)


def _ensure_socket_dir(parent: str) -> None:
    """Ensures the socket's parent directory exists with 0750 root:kiboto permissions (skips shared dirs)."""
    if not parent:
        return
    os.makedirs(parent, mode=0o750, exist_ok=True)
    norm = os.path.normpath(parent)
    if norm in ("/", "/tmp", "/var/tmp", "/run"):
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(norm, flags)
    except OSError:
        logger.debug("[Door] socket parent directory unchanged: %s", norm)
        return
    try:
        if os.fstat(fd).st_mode & stat.S_ISVTX:
            return
        try:
            gid: int | None = grp.getgrnam(USER).gr_gid
        except KeyError:
            gid = None
        if gid is not None:
            with contextlib.suppress(PermissionError, OSError):
                os.fchown(fd, 0, gid)
        with contextlib.suppress(PermissionError, OSError):
            os.fchmod(fd, 0o750)
    finally:
        os.close(fd)


def listen(path: str = door.SOCK) -> socket.socket:
    """The listening socket: only its owner and the web process's group may connect."""
    _ensure_socket_dir(os.path.dirname(path))
    if os.path.exists(path):
        os.remove(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old_umask = os.umask(0o117)
    try:
        server.bind(path)
    finally:
        os.umask(old_umask)
    try:
        os.lchown(path, 0, grp.getgrnam(USER).gr_gid)
    except (KeyError, PermissionError):
        logger.debug("[Door] the socket stays root's alone")
    os.chmod(path, 0o660)
    server.listen(16)
    return server


def _serve_bounded(conn: socket.socket, uids: set[int], sem: threading.BoundedSemaphore) -> None:
    try:
        _serve_one(conn, uids)
    finally:
        sem.release()


def serve(path: str = door.SOCK, rounds: int | None = None, *, server: socket.socket | None = None) -> None:
    """Answers requests until stopped; `rounds` ends it after that many connections (tests)."""
    server = server if server is not None else listen(path)
    uids = allowed_uids()
    sem = threading.BoundedSemaphore(MAX_CONCURRENT_REQUESTS)
    logger.info("[Door] open on %s for uids %s", path, sorted(uids))
    with server:
        while rounds is None or rounds > 0:
            conn, _ = server.accept()
            sem.acquire()
            try:
                threading.Thread(target=_serve_bounded, args=(conn, uids, sem), daemon=True).start()
            except (RuntimeError, OSError):
                sem.release()
                conn.close()
                raise
            rounds = None if rounds is None else rounds - 1


def _give_to_web_group(path: str, wait: float = 5.0) -> bool:
    """The proxy's socket, once it is there, in the web user's group: it may connect, others not."""
    end = time.monotonic() + wait
    while not os.path.exists(path):
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    try:
        os.lchown(path, -1, grp.getgrnam(USER).gr_gid)
    except (KeyError, OSError):  # no such user yet: root alone, which the web process still is
        return False
    return True


def keep_docker_proxy(path: str = door.DOCKER_SOCK, rounds: int | None = None) -> None:
    """Runs the Docker allow-list proxy (backend.docker_proxy) as a child of the door, started again
    when it stops (ADR 0006 step 7): the Docker socket is root's, so the proxy is too. Its socket is
    in the door's own run folder, which a restart of Kiboto does not remove; the web process's
    group may use it."""
    import sys

    env = {**os.environ, "KIBOTO_DOCKER_PROXY_SOCK": path}
    wait = 1.0
    while rounds is None or rounds > 0:
        started = time.monotonic()
        proc = subprocess.Popen([sys.executable, "-m", "backend.docker_proxy"], env=env)
        _give_to_web_group(path)
        code = proc.wait()  # runs until stopped
        logger.warning("[Door] the Docker proxy stopped (%s); starting it again", code)
        wait = 1.0 if time.monotonic() - started > 60 else min(wait * 2, 30.0)
        time.sleep(wait)
        rounds = None if rounds is None else rounds - 1


def fan_watchdog(watch: Callable[..., Any] | None = None) -> bool:
    """Kiboto OS: the fan watchdog beside the app runs here. When the web process controlled the
    fans and its heartbeat stops without a release, the fans go to their safe state (firmware
    control, or a fixed safe speed). Only on a box with a fan controller Kiboto can drive; it
    never touches fans the app did not take. Returns whether it watches."""
    from backend import fan_watchdog as fw
    from backend.services.fan_heartbeat import heartbeat_path

    if fw.controller() == "none":
        return False
    (watch or fw.watch)(heartbeat_path(), log=lambda m: logger.warning("%s", m))
    return True


def _record_home_networks() -> None:
    """The first start of a machine from the install image: its own networks are home too
    (firewall.record_home_networks). A failure here never keeps the firewall from loading."""
    from backend.services import firewall

    try:
        kept = firewall.record_home_networks()
    except OSError as e:
        logger.warning("[Door] This machine's own networks were not recorded as home: %s", e)
        return
    if kept:
        logger.warning("[Door] The firewall takes this machine's own networks as home too: %s", ", ".join(kept))


def firewall_at_start(sleep=time.sleep, settle: float = 60.0) -> bool:
    """The firewall that is on is loaded as soon as the door runs (A7): the web process loaded it
    only once it had started, so after a restart, or for good while it could not start, the machine
    was open. Only the page's own settings are used (firewall.cleaned). Again a minute later, when
    the home network's IPv6 prefix is known, so home devices are not taken for outside ones.
    Returns whether it loaded."""
    from backend.services import firewall

    _record_home_networks()
    try:
        st = firewall.state()
        if not st["enabled"] or not firewall.capability()[0]:
            return False
        firewall.apply(firewall.cleaned(st))
        sleep(settle)
        firewall.keep_current()
        return True
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Door] The firewall was not loaded at start: %s", e)
        return False


def short_address_at_start() -> bool:
    """Where the short address is on, its rule is there: loaded again when someone's own firewall took
    it away, with this version's text. It never switches it on (short_address.keep_here)."""
    from backend.services import short_address

    try:
        return short_address.keep_here()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Door] The short address was not checked at start: %s", e)
        return False


def settle_at_start() -> list[str]:
    """What a restart cut short, before the door serves: an update or going back the machine
    stopped in the middle of (handed to a helper that finishes it or goes back), and a trial of
    network settings or of the firewall whose timer the restart lost. The web process settled the
    network trial only once it had started, late or never. Returns what was settled."""
    from backend.hardware.net import managed
    from backend.services import firewall, native_update, nfs_engine

    done = []
    for name, step in (
        ("update", native_update.after_cut_off),
        ("network trial", managed.settle),
        ("firewall trial", firewall.settle_trial),
        ("NFS exports", nfs_engine.serve_safe_at_start),  # an old line that gives clients root
    ):
        try:
            if step():
                done.append(name)
        except (OSError, RuntimeError, ValueError) as e:  # UpdateFailed is a RuntimeError
            logger.warning("[Door] The %s was not settled at start: %s", name, e)
    return done


def data_files_to_web_user() -> bool:
    """What the door writes in the data folder (fsutil's atomic writes) is the web process's from now
    on, when the web process runs as its own user: a file root made there (the ransomware guard's
    state at a fresh install's first start) could no longer be read by it. True when set."""
    from backend import fsutil
    from backend.services import web_user

    if not web_user.is_on():
        return False
    fsutil.NEW_FILE_OWNER = web_user.data_file_owner
    return True


def roots_own_at_start() -> list[str]:
    """Samba's private folder (root's, 0700, or smbd does not start) and root's logs, given back to
    root before the door serves: updates before this handed them to the web user (web_user.keep_roots_own)."""
    from backend.services import web_user

    try:
        return web_user.keep_roots_own(DATA_DIR)
    except OSError as e:
        logger.warning("[Door] Root's files in the data folder were not checked: %s", e)
        return []


def samba_private_at_start() -> bool:
    """Kiboto OS: Samba's accounts and secrets moved once out of the data folder into a folder of
    root's alone (samba_host.move_private_once), before the door serves."""
    from backend.services import samba_host

    if not samba_host.active():
        return False
    try:
        return samba_host.move_private_once(os.path.join(DATA_DIR, "samba"))
    except OSError as e:
        logger.warning("[Door] Samba's accounts stay in the data folder for now: %s", e)
        return False


def people_accounts_at_start() -> list[str]:
    """Kiboto OS: machine accounts Kiboto made for people who were deleted while the root service
    missed it (down, or stopped half-way) go out of Samba and off the machine before the door serves;
    only those in Kiboto's own record (machine_accounts), never one made by hand. The people come
    from the accounts database, read as its owner; when it can't be read nothing is removed."""
    from backend.services import admin_second_steps, samba_host

    if not samba_host.active():
        return []
    try:
        return samba_host.tidy_accounts_here(admin_second_steps.names_in_database())
    except (OSError, RuntimeError, ValueError) as e:  # tried again at the next start
        logger.warning("[Door] Deleted people's machine accounts were not checked: %s", e)
        return []


def samba_logs_at_start() -> bool:
    """Kiboto OS: Kiboto's log folder for what smbd writes for it, and smbd's settings moved there
    once from Samba's own folder, which the web process can't read (samba_host.move_logs_once).
    Before the door serves, so the web process never tells smbd to write into a missing folder."""
    from backend.services import samba_host
    from backend.services.samba_engine import SAMBA_CONF_FILE

    if not samba_host.active():
        return False
    try:
        return samba_host.move_logs_once(SAMBA_CONF_FILE)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Door] The file server's logs were not moved to Kiboto's folder: %s", e)
        return False


def watch_unfinished_updates(every: float = 60.0, rounds: int = 0) -> None:
    """A switch whose helper was killed (SIGKILL, the OOM killer) left Kiboto stopped until the
    door's next start: the lock free and switching.json still there. after_cut_off refuses while a
    helper holds the lock or is on its way, so asking it every minute is safe; it reads one file on
    the system disk when there is nothing to do. The first round also prepares the version kept to go
    back to, by then out of the way of the start. `rounds` ends it (tests); 0 watches for ever."""
    from backend.services import native_update

    done = 0
    while not rounds or done < rounds:
        time.sleep(every)
        done += 1
        try:
            native_update.after_cut_off()
            if done == 1:
                native_update.prepare_kept()
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[Door] An unfinished update could not be handed to a helper: %s", e)


def main() -> int:
    os.environ[door.IN_DOOR] = "1"  # an operation run here does not ask the door again
    from backend import state
    from backend.services import alert_choices

    state.place_events(alert_choices.place_of)  # an entry written here goes where the household wants it too
    try:
        from backend.services import web_user

        web_user.ensure_ptrace_scope(do=web_user.run)
        web_user.ensure_elevation_marker()  # machines updated in place from before 2.1.2 too
    except (OSError, ImportError):
        logger.debug("[Door] ptrace_scope setup skipped", exc_info=True)
    data_files_to_web_user()
    roots_own_at_start()
    _admin_verifiers_at_start()
    _places_at_start()
    _worm_at_start()
    settle_at_start()
    watch_move_at_start()
    reset_at_start()
    samba_private_at_start()
    samba_logs_at_start()
    people_accounts_at_start()
    # Bind the listening socket before launching daemon threads so os.umask(0o117) runs single-threaded
    prebound = listen() if serve is _REAL_SERVE else None
    threading.Thread(target=firewall_at_start, name="Firewall", daemon=True).start()
    threading.Thread(target=short_address_at_start, name="ShortAddress", daemon=True).start()
    from backend.services import machine_forwarding

    threading.Thread(target=machine_forwarding.watch, name="MachineForwarding", daemon=True).start()
    from backend.config import RAW_DOCKER_SOCK

    if os.path.exists(RAW_DOCKER_SOCK):
        threading.Thread(target=keep_docker_proxy, name="DockerProxy", daemon=True).start()
    threading.Thread(target=fan_watchdog, name="FanWatchdog", daemon=True).start()
    threading.Thread(target=watch_unfinished_updates, name="UpdateWatch", daemon=True).start()
    if prebound is not None:
        serve(server=prebound)
    else:
        serve()
    return 0


_REAL_SERVE = serve


if __name__ == "__main__":
    raise SystemExit(main())
