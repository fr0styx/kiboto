"""Whether this machine can restart by itself at night, and whether now is a good moment (Kiboto OS).

Two questions, each answered with a reason or None. A reason is {"code": ..., and what the page needs
to say it}: `never` is about the machine (a passphrase nobody would type, a copy that is chosen for the
next start), `work` about this moment (a backup, a drive check, updates being installed).

Both fail towards "no restart": what cannot be read counts as work, or as storage that may stay locked.
"""

from __future__ import annotations

import fnmatch
import os
import re
import sqlite3
import subprocess
from collections.abc import Callable
from typing import Any

from backend.config import logger

Reason = dict[str, Any]
CANNOT_LOOK = (
    *(OSError, ValueError, RuntimeError, LookupError, TypeError, AttributeError, ArithmeticError, ImportError),
    *(sqlite3.Error, subprocess.SubprocessError),
)
# jobs that go on by themselves after a restart: the queue of thumbnails is kept on disk, and an index
# run that was cut off is taken up again at the start. A run waiting for its drives has not begun.
GOES_ON = ("thumbs", "aiindex", "wait")

SYS_BLOCK = "/sys/class/block"
SYS_BTRFS = "/sys/fs/btrfs"
CRYPTTAB = "/etc/crypttab"
KEYS_IN_IMAGE = "/etc/cryptsetup-initramfs/conf-hook"  # KEYFILE_PATTERN: the key files Debian's start-up image takes


# --- the system disk ----------------------------------------------------------------------------


def _read(*parts: str) -> str:
    """ "" for a file that is not there. One that can't be read is an error: it may say that a person is needed."""
    try:
        with open(os.path.join(*parts), encoding="utf-8", errors="replace") as f:
            return f.read(65536)
    except (FileNotFoundError, NotADirectoryError):
        return ""


def _names(*parts: str) -> list[str]:
    try:
        return sorted(os.listdir(os.path.join(*parts)))
    except (FileNotFoundError, NotADirectoryError):
        return []


def _below(source: str) -> list[str]:
    """Every block device the system's file system lies on, by its kernel name: the one it is mounted
    from, the others of a btrfs mirror, and what each of them is made of."""
    first = os.path.basename(os.path.realpath(source))
    todo = [first]
    for fs in _names(SYS_BTRFS):
        devices = _names(SYS_BTRFS, fs, "devices")
        if first in devices:
            todo += devices
    seen: list[str] = []
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.append(name)
        todo += _names(SYS_BLOCK, name, "slaves")
    return seen


def _opens_alone(key: str) -> bool:
    """crypttab proves that the start needs nobody: a key file Debian's start-up image takes along. A disk
    sealed to the TPM proves nothing: it can ask for a PIN as well (crypttab need not say so), and a
    changed start-up image can close it. Kiboto never seals the system disk itself."""
    if not key.startswith("/") or key.startswith("/dev/"):
        return False
    found = re.search(r"""^\s*KEYFILE_PATTERN=["']?([^"'\n]+)""", _read(KEYS_IN_IMAGE), re.M)
    return bool(found) and any(fnmatch.fnmatch(key, p) for p in str(found and found.group(1)).split(":"))


def asks_passphrase(source: str = "", root_fs: str = "") -> bool:
    """Whether this machine waits for a passphrase at its screen when it starts. An encrypted disk counts as
    asking unless crypttab proves otherwise. `encrypted_root` of the boot copies is no answer: it is
    true for every /dev/mapper disk, plain LVM too."""
    if not source:
        from backend.services import boot_environments

        layout = boot_environments.detect_root_layout()
        source, root_fs = str(layout["root_source"]), str(layout["root_fs"])
    if root_fs == "zfs":
        from backend.services import host_basics

        code, said = host_basics.run(["zfs", "get", "-H", "-o", "value", "encryption", source])
        return code != 0 or said.strip() != "off"
    locked = set()
    for name in _below(source):
        if _read(SYS_BLOCK, name, "dm", "uuid").startswith("CRYPT-"):
            locked.add(_read(SYS_BLOCK, name, "dm", "name").strip() or name)
    for line in _read(CRYPTTAB).splitlines():
        part = line.split()
        if len(part) < 2 or part[0].startswith("#"):
            continue
        key, options = part[2] if len(part) > 2 else "none", (part[3] if len(part) > 3 else "").split(",")
        if _opens_alone(key):
            locked.discard(part[0])
        elif key in ("none", "-") and "noauto" not in options:
            locked.add(part[0])  # not the system's own disk, but the start asks for it all the same
    return bool(locked)


def _tpm_opens() -> bool:
    """Whether the TPM is meant to open every disk the start would else ask for (crypttab)."""
    rows = [line.split() + ["", "", ""] for line in _read(CRYPTTAB).splitlines()]
    asked = [
        r[3]
        for r in rows
        if r[1]
        and not r[0].startswith("#")
        and "noauto" not in r[3].split(",")
        and not r[2].startswith("/dev/")
        and not _opens_alone(r[2])
    ]
    return bool(asked) and all("tpm2-device=" in options for options in asked)


def passphrase() -> Reason | None:
    """The reason when this machine asks at its start. "tpm": a disk it opens itself, so it only may."""
    if not asks_passphrase():
        return None
    return {"code": "passphrase", "tpm": True} if _tpm_opens() else {"code": "passphrase"}


# --- pools and folders ----------------------------------------------------------------------------


def _stays_locked() -> Reason | None:
    """A pool or an encrypted folder that is open now and would wait for a person after the restart. One
    that is locked already loses nothing."""
    from backend.hardware.pal import pool_encryption
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import encrypted_folders, encrypted_shares, folder_zfs_shares

    for pool in get_storage_platform().list_pools():
        if pool.encrypted and not pool.locked and not pool.auto_unlock:
            if not pool_encryption.key_status(pool.id).get("auto_unlock"):
                return {"code": "pool", "name": pool.name}
    for row in encrypted_folders.listing():
        if row["unlocked"] and not row["unlock_at_start"]:
            return {"code": "folder", "name": row["name"]}
    for shares in (encrypted_shares.states(), folder_zfs_shares.states()):
        for name, row in shares.items():
            if row.get("unlocked") and not row.get("open_at_start"):
                return {"code": "folder", "name": name}
    return None


def _the_start_is_spoken_for() -> Reason | None:
    """What the next start is, or needs, that a person has to be there for."""
    from backend import config
    from backend.services import boot_environments, host_power, host_set, secure_boot, security_updates

    if not host_power.can("reboot")["ok"]:
        return {"code": "no_command"}
    if boot_environments.running_from_copy():
        return {"code": "copy_now"}
    if boot_environments.noted_once(config.DATA_DIR) or boot_environments.noted_promote(config.DATA_DIR):
        return {"code": "copy_next"}
    moved = host_set.last_result() or {}
    no_zfs = moved.get("result") == "zfs_missing" and float(moved.get("at") or 0) > boot_environments._booted_at()
    if no_zfs or os.path.exists(security_updates.FLAG):
        return {"code": "zfs"}  # a restart into the new kernel comes up without pools, or does not start it
    if secure_boot.status() == "waiting":
        return {"code": "secure_boot"}
    return passphrase()


def never() -> Reason | None:
    """Why this machine cannot restart by itself at night, or None when it can."""
    try:
        return _the_start_is_spoken_for() or _stays_locked()
    except CANNOT_LOOK as e:
        logger.warning("[Night restart] Whether this machine starts without anyone could not be read: %s", e)
        return {"code": "unsure"}


# --- work ------------------------------------------------------------------------------------------


def _counts(job: Any) -> bool:
    kind = str(job.id).split(":", 1)[0]
    # a paused pool check keeps its place on the drives themselves, and goes on from there
    return kind not in GOES_ON and not (kind == "storage" and job.status == "paused")


def _job() -> Reason | None:
    # each adds its own rows to the job manager's sources when it is imported
    from backend.services import jobs_more, jobs_waits, thumb_prefetch  # noqa: F401
    from backend.services.jobs import job_manager

    job = next((j for j in job_manager.under_way() if _counts(j)), None)
    if not job and jobs_more._POOL_CHECKS.get("unread"):
        raise RuntimeError("a pool did not say whether it is checked or rebuilt")
    return job and {"code": "job", "name": job.title, "title_id": job.title_id, "title_params": job.title_params}


def _asked(cmd: list[str], timeout: float = 20) -> tuple[int, str]:
    from backend.services import host_basics

    code, said = host_basics.run(cmd, timeout=timeout)
    if code == 127:  # it did not run: "no answer" is not "nothing is installed"
        raise RuntimeError(said)
    return code, said


def _packages() -> Reason | None:
    from backend.services import package_work

    if package_work.update_at_work():
        return {"code": "kiboto"}
    return {"code": "debian"} if package_work.debian_at_work(_asked) else None


def _drives() -> Reason | None:
    from backend.services import drive_burn_in, drive_check, system_disk_move

    if drive_check.active() or drive_burn_in.running_count():
        return {"code": "drive_check"}
    return {"code": "move"} if system_disk_move.under_way() else None


def _own() -> Reason | None:
    from backend.services import night_own_work

    return night_own_work.look()


LOOKS: tuple[Callable[[], Reason | None], ...] = (_packages, _drives, _job, _own)


def work() -> Reason | None:
    """What is at work now that a restart would cut off, or None."""
    try:
        return next((why for look in LOOKS if (why := look())), None)
    except CANNOT_LOOK as e:
        logger.warning("[Night restart] What runs now could not be read, so it counts as work: %s", e)
        return {"code": "unread"}
