"""Brings Kiboto's pools back at boot, before Docker and the file servers start (the unit
kiboto-pools.service): `python -m backend.services.pools_at_boot`. Debian imports a ZFS pool by itself;
nothing else mounts a btrfs or ext4 pool. Exit code 1 when a pool could not be brought back, its
automatic unlock failed, or the drive keys' shared place did not mount, so the unit shows as failed;
Kiboto itself still starts and lists that pool as missing."""

import subprocess
import sys

from backend.hardware.pal import pool_registry

# What bringing pools back runs, as root: nothing else, whatever a record says. The program that
# runs is this table's own name, never the caller's string.
# mokutil and modprobe: a Secure Boot key enrolled at the screen, then ZFS loads (services/secure_boot.py)
# zfs: the snapshots' marks from before the rebrand take Kiboto's (legacy_names.adopt_zfs_marks)
_PROGRAMS = {
    name: name
    for name in ("zpool", "zfs", "mount", "findmnt", "btrfs", "chattr", "blkid", "lsblk", "mokutil", "modprobe")
}


def _run(cmd: list[str]) -> tuple[int, str, str]:
    program = _PROGRAMS.get(cmd[0]) if cmd else None
    if program is None:
        return 126, "", "not a program for bringing pools back"
    try:
        res = subprocess.run([program, *cmd[1:]], capture_output=True, text=True, timeout=120)
    except FileNotFoundError:
        return 127, "", f"Command not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", "Command timed out"
    return res.returncode, res.stdout.strip(), res.stderr.strip()


def bring_back() -> dict[str, str]:
    """bring_back_all as root, in this process: the boot unit, or the host door when Kiboto starts
    (the web user cannot import a pool or mount it; found by the OS audit's drill, where after a
    restore from the pools none came back)."""
    if not pool_registry.load():
        return {}
    return pool_registry.bring_back_all(_run)


def adopt_zfs_marks() -> int:
    """ZFS snapshots marked before the rebrand take Kiboto's marks (as root; nothing without ZFS)."""
    import shutil

    from backend import legacy_names
    from backend.hardware.pal.generic_linux import ZFS_HOLD_TAG, ZFS_NAME_PROP

    if not shutil.which("zfs"):
        return 0
    return legacy_names.adopt_zfs_marks(_run, ZFS_NAME_PROP, ZFS_HOLD_TAG)


def _unlock_failed(opened: str | None) -> str:
    """Why automatic unlock failed at this start ("" when it worked, or is off for this pool)."""
    from backend.hardware.pal import pool_encryption

    return "" if not opened or opened == pool_encryption.AUTO_UNLOCK_OFF else opened


def _said(why: str, opened: str | None) -> str:
    failed = _unlock_failed(opened)
    if failed:  # a ZFS pool imported but still locked is no pool that is there (OS9-STORAGE-23)
        failed = f"still locked: automatic unlock failed: {failed}"
    if not why:
        return f"there, but {failed}" if failed else "there"
    if why == pool_registry.LUKS_LOCKED:
        return "there (opened with its key)" if opened == "" else f"{why}: {failed or 'waits for its key'}"
    return "NOT there: " + why


def _keys_said() -> str:
    """The drive keys' move to the place every copy of the system shares, a step at each start,
    and a shared place that fstab names but that did not mount."""
    from backend.services import shared_keys

    moved = shared_keys.move()
    status = moved.get("status", "")
    said = {
        "not_needed": "kept in the system (no copies to start from)",
        "done": "in the shared place",
        "shared": "moved to the shared place; the old copy goes at the next start",
        "finished": "in the shared place; the old copy is removed",
        "place_missing": "left as they are in the shared place, nothing copied over them",
    }.get(status)
    if said is None:
        why = moved.get("error") or "; ".join(f"{p}: {w}" for p, w in (moved.get("waiting") or {}).items())
        said = f"NOT moved yet, they stay where they were ({why})"
    if shared_keys.mount_missing():
        said += ". The shared place is NOT mounted: no pool is opened by its stored key at this start"
    return said


def _note_refused(opened: dict[str, str], place_missing: bool = False) -> None:
    """The pools whose stored key opened nothing, and a keys' place that did not mount, for Kiboto
    to say when it starts."""
    import time

    from backend import config
    from backend.hardware.pal import pool_encryption
    from backend.services import shared_keys

    refused = {p: why for p, why in opened.items() if why == pool_encryption.STORED_KEY_REFUSED}
    try:
        shared_keys.note_refused(config.DATA_DIR, refused, time.time(), place_missing)
    except OSError as e:
        print(f"The pools whose stored key opened nothing could not be noted: {e}")


def main() -> int:
    from backend.services import secure_boot

    # a Secure Boot key enrolled at the screen just now: ZFS loads for the pools that come back next
    secure_boot.settle(lambda cmd: (lambda r: (r[0], f"{r[1]}\n{r[2]}"))(_run(cmd)))
    done = pool_registry.bring_back_all(_run)
    from backend.hardware.pal import pool_encryption

    print(f"Drive keys: {_keys_said()}")  # before the pools are opened with them (STORAGE-12)
    from backend.services import shared_keys

    # fstab names the keys' shared place but it did not mount: every pool comes up as if its
    # auto-unlock were off. A failure of the unit, a line in Kiboto's activity and a notification
    place_missing = shared_keys.mount_missing()
    opened = pool_encryption.unlock_all_at_boot() or {}
    _note_refused(opened, place_missing)
    adopt_zfs_marks()
    from backend.services import web_user

    web_user.let_into_pools()  # a pool made or imported since Kiboto took its own user, too
    # a machine updated in place from before 2.1.2: its VM and script users, the VMs' pool now back
    try:
        print(web_user.ensure_sandbox_users(pools_up=True))
    except (OSError, ValueError) as e:  # never keeps the pools' step from ending well
        print(f"VM and script users: not set up ({e})")
    for name, why in done.items():  # after the unlock: a locked pool it opened is there
        print(f"{name}: {_said(why, opened.get(name))}")
    from backend.services import folder_open_at_start

    folders = folder_open_at_start.open_all()  # encrypted shared folders set to open at start (fconv)
    for fid, why in folders.items():
        print(f"Encrypted folder {fid}: {why or 'opened'}")
    # a pool on LUKS drives waiting for its key is not a failure (unlock_all_at_boot opened those it
    # could); an automatic unlock that failed is, so the unit does not show success
    away = any(why and why != pool_registry.LUKS_LOCKED for why in done.values())
    failed = away or place_missing or any(_unlock_failed(v) for v in opened.values())
    return 1 if failed or any(folders.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
