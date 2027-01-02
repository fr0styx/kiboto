"""
Kiboto - Application & Appdata Backup Engine
Handles:
1. Auto-archiving of container config + appdata on uninstall (Feature 21a).
2. On-demand backup of any installed container (Feature 21b).
3. Per-app backup listing, restoration, downloading, and deletion (Feature 21c).
4. Safe extraction with directory traversal / tar-slip guards.
100% Hardware & OS agnostic.
"""

import contextlib
import io
import json
import os
import shutil
import tarfile
import time
import uuid
import zlib
from collections.abc import Callable
from typing import Any, Optional

from backend.config import DATA_DIR, POOL_PATH, logger
from backend.fsutil import atomic_write_json, new_file, new_folders, read_json
from backend.ignored_errors import ignored
from backend.services import backup_mounts, pool_places
from backend.services.compose_synthesizer import format_compose_yaml, synthesize_compose_spec
from backend.services.container_mutator import _docker_request

APP_BACKUPS_REGISTRY_FILE = os.path.join(DATA_DIR, "app_backups.json")

# System mount prefixes that should NEVER be archived into an appdata bundle
SYSTEM_MOUNT_PREFIXES = (
    "/var/run/docker.sock",
    "/run/docker.sock",
    "/dev",
    "/sys",
    "/proc",
    "/run",
    "/boot",
    "/etc",
    "/root",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/etc/localtime",
    "/etc/timezone",
)

# Bulk storage paths to exclude from quick app archives to prevent multi-TB archiving
BULK_STORAGE_PREFIXES = (
    "/mnt/user/media",
    "/mnt/user/downloads",
    "/mnt/user/isos",
    "/mnt/user/storage",
    "/mnt/user/movies",
    "/mnt/user/tv",
)


def _format_bytes(num_bytes: int) -> str:
    """Formats bytes into human readable format (KB, MB, GB)."""
    if num_bytes < 0:
        return "0 B"
    num_f = float(num_bytes)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if abs(num_f) < 1024.0:
            return f"{num_f:.1f} {unit}" if unit != "B" else f"{int(num_f)} B"
        num_f /= 1024.0
    return f"{num_f:.1f} PB"


class NoBackupRoom(ValueError):
    """A backup can't be written: on a managed host its folder would be on the system disk (no pool
    yet), or the pool has too little free space. Said before anything is written (OS10-APPSVM-2)."""


BACKUP_SPARE = 256 * 1024 * 1024  # left free on the pool beyond what the backup itself takes
NO_POOL_FOR_BACKUPS = "Kiboto keeps no backups on the system disk: add a storage pool first, then back up again."


def _pool_backup_base(kind: str) -> str:
    """On a managed host, the backups' folder on a pool: `<machines' folder>/.backups` for kind "vms",
    `<apps' folder>/.backups` for "appdata" (ADR 0015: on the same pool as what they copy). When that
    folder is still on the system disk (machines kept from before a pool), the first pool's. "" before
    there is a pool."""
    from backend.hardware.pal import system_disk

    if kind == "vms":
        from backend.services import vm_places

        root = vm_places.root()
    else:
        from backend.services import apps_place

        root = apps_place.root()[0]
    if root and not system_disk.on_it(root):
        return os.path.join(root, ".backups")
    pool = system_disk.first_pool()
    return os.path.join(pool, kind, ".backups") if pool else ""


def _backup_base(kind: str, old_name: str) -> str:
    """The backups' folder for `kind`: on a managed host the pool's (_pool_backup_base, made here),
    or there before a pool the data folder's, which is never written to (check_backup_room refuses
    it) but still names the folder the guards keep apps away from. Elsewhere <main storage>/<kind>/
    .backups when that folder is there and writable, else the data folder's."""
    from backend.hardware.pal import system_disk

    if system_disk.applies():
        pool = _pool_backup_base(kind)
        if not pool:
            return os.path.join(DATA_DIR, old_name)
        os.makedirs(pool, exist_ok=True)
        return pool
    top = os.path.join(POOL_PATH, kind)
    if os.path.exists(top) and os.access(top, os.W_OK):
        path = os.path.join(top, ".backups")
    else:
        path = os.path.join(DATA_DIR, old_name)
    os.makedirs(path, exist_ok=True)
    return path


def _nearest_folder(path: str) -> str:
    path = os.path.abspath(path)
    while not os.path.isdir(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    return path


def check_backup_room(base: str, need: int = 0) -> None:
    """NoBackupRoom when a backup of about `need` bytes can't be written in `base`: on a managed host
    a folder on the system disk (SQLite, the journal, apt and boot copies share it, and it dies with
    the backups on it), or anywhere too little free space, with how much is missing."""
    from backend.hardware.pal import system_disk

    if system_disk.on_it(base):
        raise NoBackupRoom(NO_POOL_FOR_BACKUPS)
    if need <= 0:
        return
    free = shutil.disk_usage(_nearest_folder(base)).free
    want = int(need) + BACKUP_SPARE
    if free < want:
        missing = max(1, -(-(want - free) // 1024**3))
        raise NoBackupRoom(
            f"Not enough free space for this backup: about {_format_bytes(want)} is needed and "
            f"{_format_bytes(free)} is free, so {missing} GB more is needed. Make room on the pool, then try again."
        )


def get_app_backup_base_dir() -> str:
    """The root directory where application archives are stored (_backup_base)."""
    return _backup_base("appdata", "app_backups")


def get_app_backup_dir(app_name: str, need: int = 0) -> str:
    """The folder for one application's archives, once check_backup_room allows `need` bytes there."""
    clean_name = (app_name or "unknown").strip().lstrip("/").replace(" ", "_")
    base = get_app_backup_base_dir()
    check_backup_room(base, need)
    app_dir = os.path.join(base, clean_name)
    os.makedirs(app_dir, exist_ok=True)
    return app_dir


def folders_bytes(folders: list[str]) -> int:
    """What a list of folders (or files) takes on disk: the most an archive of them writes."""
    from backend.hardware.pal import system_disk

    total = 0
    for f in folders:
        try:
            total += system_disk.allocated(f) if os.path.isdir(f) else os.lstat(f).st_blocks * 512
        except OSError:
            continue
    return total


def get_app_backups_registry() -> list[dict[str, Any]]:
    """Retrieves all registered application backups."""
    data = read_json(APP_BACKUPS_REGISTRY_FILE, default=[])
    if isinstance(data, list):
        return data
    return []


def save_app_backup_record(record: dict[str, Any]) -> None:
    """Adds or updates an application backup record in the persistent ledger."""
    registry = get_app_backups_registry()
    idx = next((i for i, r in enumerate(registry) if r.get("id") == record.get("id")), None)
    if idx is not None:
        registry[idx] = record
    else:
        registry.insert(0, record)
    atomic_write_json(APP_BACKUPS_REGISTRY_FILE, registry)


def remove_app_backup_record(backup_id: str) -> None:
    """Removes a backup record from the registry."""
    registry = get_app_backups_registry()
    filtered = [r for r in registry if r.get("id") != backup_id]
    if len(filtered) != len(registry):
        atomic_write_json(APP_BACKUPS_REGISTRY_FILE, filtered)


FORBIDDEN_RESTORE_PREFIXES = (
    "/etc",
    "/root",
    "/usr",
    "/bin",
    "/sbin",
    "/boot",
    "/sys",
    "/proc",
    "/dev",
    "/run",
    "/var/run",
    "/lib",
    "/lib64",
)


def is_safe_restore_target_path(target_path: str) -> bool:
    """
    Validates that a restore target path does not target sensitive host system directories.
    Strictly forbids /etc, /root, /usr, /bin, /boot, /sys, /proc, /dev, etc.
    """
    if not target_path or not isinstance(target_path, str):
        return False
    norm = os.path.abspath(os.path.normpath(target_path.strip()))
    if norm in ("/", ""):
        return False
    real_norm = os.path.realpath(norm)
    for p in FORBIDDEN_RESTORE_PREFIXES:
        if norm == p or norm.startswith(p + "/") or real_norm == p or real_norm.startswith(p + "/"):
            return False
    for p in SYSTEM_MOUNT_PREFIXES:
        if norm == p or norm.startswith(p + "/") or real_norm == p or real_norm.startswith(p + "/"):
            return False
    return True


# Unraid's cache pool, array disks and named pools (/mnt/cache, /mnt/disk1, /mnt/<pool>) and Kiboto
# OS's pools each keep their apps' data in their own `appdata`
MNT = "/mnt"
COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
COMPOSE_WORKING_DIR = "com.docker.compose.project.working_dir"


def restore_roots() -> list[str]:
    """The fixed apps' folders, resolved: the apps' folders of this machine (apps_place, the root
    service's rule too), the folder apps are made in here (default_storage_root) and each storage
    folder's "appdata". Each pool's or disk's "appdata" under /mnt counts too (_pool_appdata),
    matched by its path alone so no sleeping disk is looked at (R5-SECSTORE-1)."""
    from backend import config
    from backend.services import apps_place
    from backend.services.app_catalog import default_storage_root

    roots = set(apps_place.roots())
    try:
        roots.add(os.path.realpath(default_storage_root()))
    except (OSError, RuntimeError, ValueError):
        logger.debug("[App Backup] the apps' folder here is not known", exc_info=True)
    for r in getattr(config, "ALLOWED_BROWSE_ROOTS", None) or []:
        roots.add(os.path.realpath(os.path.join(r, "appdata")))
    return sorted(r for r in roots if r and r != os.sep)


def _holds(outer: str, inner: str) -> bool:
    return inner == outer or inner.startswith(outer.rstrip(os.sep) + os.sep)


def _pool_appdata(real: str) -> str:
    """/mnt/<pool or disk>/appdata when `real` is that folder or inside it, else ""."""
    rel = os.path.relpath(real, MNT) if _holds(MNT, real) else ""
    parts = rel.split(os.sep) if rel and rel != "." else []
    return os.path.join(MNT, parts[0], "appdata") if len(parts) >= 2 and parts[1] == "appdata" else ""


def _share_roots() -> list[str]:
    """The configured shares' folders, resolved ([] when the storage does not answer)."""
    from backend.services.app_catalog import share_mounts

    try:
        return sorted({os.path.realpath(mp) for mp in share_mounts().values() if mp})
    except (OSError, RuntimeError, ValueError, AttributeError):
        logger.debug("[App Backup] the shares could not be listed", exc_info=True)
        return []


def _homes() -> str:
    from backend import places

    try:
        return os.path.realpath(places.homes_root())
    except (OSError, ValueError):
        return ""


def working_dirs(inspects: list[dict[str, Any]]) -> list[str]:
    """Each part's Compose folder, as its labels name it."""
    found = []
    for info in inspects if isinstance(inspects, list) else []:
        labels = ((info.get("Config") or {}).get("Labels") or {}) if isinstance(info, dict) else {}
        wd = str(labels.get(COMPOSE_WORKING_DIR) or "") if isinstance(labels, dict) else ""
        if wd.startswith("/") and wd not in found:
            found.append(wd)
    return found


class AppFolders:
    """One rule for an app's own folders, the same for a backup, the copy before an update and a
    restore (R5-SECSTORE-1, R5-APPSVM-1): the fixed apps' folders (restore_roots, /mnt/*/appdata)
    and each part's Compose folder, unless that folder is a pool, a storage folder, a share, a
    person's folder or holds one. A shared folder is a configured share or a person's folder (or a
    folder that holds the apps' folders or a share, such as a whole pool), never "anything else
    on the storage"."""

    def __init__(self, compose_dirs: list[str] | tuple[str, ...] = ()) -> None:
        from backend import config

        self.fixed = restore_roots()
        self.shares = _share_roots()
        self.homes = _homes()
        self.browse = [os.path.realpath(r) for r in getattr(config, "ALLOWED_BROWSE_ROOTS", None) or []]
        self.broad = {os.path.realpath(POOL_PATH), os.sep, *self.browse}
        self.compose = sorted({c for c in (self._compose_dir(wd) for wd in compose_dirs) if c})

    def _broad(self, real: str) -> bool:
        """A pool, a disk or a storage folder itself, or a folder that holds the apps' folders or a share."""
        return (
            real in self.broad
            or os.path.dirname(real) == MNT
            or any(_holds(real, r) for r in (*self.fixed, *self.shares))
            or bool(self.homes and _holds(real, self.homes))
        )

    def _compose_dir(self, wd: str) -> str:
        """The Compose folder, resolved, when it may count as one app's own; "" otherwise. One that
        is there must hold a Compose file; one that is gone must be on the storage."""
        real = os.path.realpath(wd) if isinstance(wd, str) and wd.startswith("/") else ""
        if not real or not is_safe_restore_target_path(real) or self._broad(real):
            return ""
        if self.homes and _holds(self.homes, real):
            return ""  # a person's folder is never an app's
        if os.path.isdir(real):
            return real if any(os.path.isfile(os.path.join(real, n)) for n in COMPOSE_FILES) else ""
        return real if not os.path.lexists(real) and any(_holds(b, real) for b in self.browse) else ""

    def roots(self) -> list[str]:
        return sorted({*self.fixed, *self.compose})

    def root_of(self, real: str) -> str:
        """The app's own folder that holds `real` (resolved), or ""."""
        if self.homes and _holds(self.homes, real):
            return ""
        for r in sorted(self.roots(), key=len, reverse=True):
            if _holds(r, real):
                return r
        return _pool_appdata(real)

    def fixed_root(self, real: str) -> bool:
        """`real` is one of the fixed apps' folders itself (every app's, never replaced whole)."""
        return real in self.fixed or real == _pool_appdata(real)

    def shared(self, real: str) -> bool:
        """A configured share, a person's folder or a pool's top, and none of the app's own."""
        if self.root_of(real):
            return False
        if self.homes and _holds(self.homes, real):
            return True
        return any(_holds(s, real) for s in self.shares) or self._broad(real)


def is_shared_folder(src: str, compose_dirs: list[str] | tuple[str, ...] = ()) -> bool:
    """A share (or a person's folder, or a pool's top) an app reads but does not own (ST-6)."""
    return AppFolders(compose_dirs).shared(os.path.realpath(src))


def restore_target(src: str, compose_dirs: list[str] | tuple[str, ...] = ()) -> tuple[str, str]:
    """(the resolved folder, "") when an app restore may replace what `src` holds, else ("", why).
    Only a folder of the app's own (AppFolders, with the Compose folders the backup recorded):
    never a fixed apps' folder itself, a share, a person's folder or a pool, never Kiboto's own
    data or a folder that holds it, never the app backups' folder (storage re-audit ST-1)."""
    from backend import config
    from backend.fsutil import protected_dirs

    if not src or not os.path.isabs(src) or not is_safe_restore_target_path(src):
        return "", "system_folder"
    data = os.path.realpath(getattr(config, "DATA_DIR", "") or os.sep)
    guarded = [data, *protected_dirs(), os.path.realpath(get_app_backup_base_dir())]
    real = os.path.realpath(src)
    if any(_holds(real, g) or _holds(g, real) for g in guarded if g and g != os.sep):
        return "", "kiboto_data"
    rules = AppFolders(compose_dirs)
    if not rules.root_of(real) or rules.fixed_root(real):
        return "", "shared_folder" if rules.shared(real) else "outside_apps_folder"
    return real, ""


def is_safe_tar_member(member: tarfile.TarInfo, target_dir: str) -> bool:
    """Guards against Tar-Slip directory traversal vulnerabilities."""
    target_abs = os.path.abspath(target_dir)
    extracted_abs = os.path.abspath(os.path.join(target_dir, member.name))
    if not (extracted_abs == target_abs or extracted_abs.startswith(target_abs + os.sep)):
        return False
    if member.isdev():
        return False
    if member.issym() or member.islnk():
        if os.path.isabs(member.linkname):
            return False
        # Symlinks resolve from their own folder, hard links from the archive root.
        base = os.path.dirname(extracted_abs) if member.issym() else target_abs
        link_abs = os.path.abspath(os.path.join(base, member.linkname))
        if not (link_abs == target_abs or link_abs.startswith(target_abs + os.sep)):
            return False
    return True


# What Kiboto paused for a backup: a restart in the middle must not leave the family's app or
# VM frozen (NREL-17)
def _paused_file() -> str:
    from backend.config import DATA_DIR

    return os.path.join(DATA_DIR, "paused_for_backup.json")


def _mark_paused(kind: str, ident: str) -> bool:
    from backend.fsutil import atomic_write_json, locked_json, read_json

    try:
        with locked_json(_paused_file()):
            data = read_json(_paused_file(), {}) or {}
            data[kind] = sorted({*data.get(kind, []), ident})
            atomic_write_json(_paused_file(), data)
    except OSError:
        logger.warning("[App Backup] could not record a pause", exc_info=True)
    return True


def _unmark_paused(kind: str, ident: str) -> None:
    from backend.fsutil import atomic_write_json, locked_json, read_json

    try:
        with locked_json(_paused_file()):
            data = read_json(_paused_file(), {}) or {}
            if ident in data.get(kind, []):
                data[kind] = [x for x in data[kind] if x != ident]
                atomic_write_json(_paused_file(), data)
    except OSError:
        logger.warning("[App Backup] could not clear a pause", exc_info=True)


def _unpause_container(cid: str) -> None:
    _docker_request("POST", f"/containers/{cid}/unpause")
    _unmark_paused("containers", cid)


def resume_left_paused() -> list[str]:
    """At start: unpauses the containers and resumes the VMs a backup paused when Kiboto stopped
    in the middle of it (NREL-17)."""
    from backend.fsutil import read_json

    data = read_json(_paused_file(), {}) or {}
    done = []
    for cid in list(data.get("containers", [])):
        try:
            _unpause_container(cid)
            done.append(cid)
        except (OSError, RuntimeError, ValueError):
            logger.warning("[App Backup] could not unpause %s", cid, exc_info=True)
    for vm_id in list(data.get("vms", [])):
        try:
            _resume_vm(vm_id)
            done.append(vm_id)
        except (OSError, RuntimeError, ValueError):
            logger.warning("[App Backup] could not resume %s", vm_id, exc_info=True)
    if done:
        logger.warning("[App Backup] resumed what a backup had paused before the restart: %s", ", ".join(done))
    return done


def volume_folder(name: str) -> str:
    """The folder a named volume keeps its files in, when it is one of an app's own (C2: a local
    volume bound to a folder); "" for a volume of Docker's own."""
    return backup_mounts.volume_folder(name, _docker_request) or ""


# a folder an update's copy leaves as it is: a shared folder (or one inside it) an app only uses
KEPT_AS_IS = "kept_as_is"
# gzip's fastest level for an app's archive: still a .tar.gz every restore reads ("r:gz"), written
# several times faster than Python's default level 9 for a few percent more space. The copy before
# an update runs while the household waits, with the app paused
ARCHIVE_LEVEL = 1


class _Counted:
    """A file being archived that tells how many bytes were read from it."""

    def __init__(self, f: Any, tell: Callable[[int], object]) -> None:
        self._f, self._tell = f, tell

    def read(self, n: int = -1) -> bytes:
        got = self._f.read(n)
        self._tell(len(got))
        return got


class _CountingTar(tarfile.TarFile):
    """An archive that tells `counted` the bytes of each file as they are written (an update's copy
    says how far it is)."""

    counted: Callable[[int], object] | None = None

    def addfile(self, tarinfo: tarfile.TarInfo, fileobj: Any = None, **kw: Any) -> None:
        if fileobj is not None and self.counted is not None:
            fileobj = _Counted(fileobj, self.counted)
        super().addfile(tarinfo, fileobj, **kw)


def _open_archive(path: str, counted: Callable[[int], object] | None = None) -> tarfile.TarFile:
    tar = _CountingTar.open(path, "w:gz", compresslevel=ARCHIVE_LEVEL)
    tar.counted = counted
    return tar


def data_roots(inspects: list[dict[str, Any]]) -> list[str]:
    """Where apps keep their own data, as real paths (AppFolders): the fixed apps' folders and each
    part's Compose folder that is not a pool, a share or a person's folder."""
    return AppFolders(working_dirs(inspects)).roots()


def _door_takes(real: str) -> bool:
    """The root service archives only a folder inside the apps' folders of this machine
    (app_folders_root.app_folder); asking it for any other would fail the whole backup."""
    from backend.services import apps_place

    return any(real.startswith(r.rstrip(os.sep) + os.sep) for r in apps_place.roots())


def _sort_mounts(
    inspects: list[dict[str, Any]],
    folder_of: Callable[[str], str] | None = None,
    before_update: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The folders worth keeping of one or more containers (each once), and those left out with why.
    A named volume whose files are in a folder of the app's counts as that folder (C2). A shared
    folder (AppFolders.shared: a configured share, a person's folder, a pool's top) is left out:
    backed up with the shares, and before an update (`before_update`) left as it is (KEPT_AS_IS).
    The same rule decides what a restore may put back, so all three agree (R5-SECSTORE-1)."""
    appdata_mounts: list[dict[str, Any]] = []
    skipped_mounts: list[dict[str, Any]] = []
    seen: set[str] = set()
    folder_of = folder_of or volume_folder
    rules = AppFolders(working_dirs(inspects))
    for inspect_data in inspects:
        for m in inspect_data.get("Mounts", []) or []:
            src = m.get("Source", "")
            dst = m.get("Destination", "")
            if m.get("Type", "") == "volume":
                src = folder_of(str(m.get("Name") or ""))
                if not src:
                    continue  # Docker's own volume: not a folder a backup can read
            elif m.get("Type", "") != "bind":
                continue
            if not src or src in seen:
                continue
            seen.add(src)
            if any(src == p or src.startswith(p + "/") for p in SYSTEM_MOUNT_PREFIXES):
                continue
            real = os.path.realpath(src)
            if any(src == p or src.startswith(p + "/") for p in BULK_STORAGE_PREFIXES):
                skipped_mounts.append({"source": src, "destination": dst, "reason": "bulk_media_excluded"})
            elif rules.shared(real):
                # a share (Media, Photos) the app reads: backed up with the shares, never copied
                # before an update or swapped back by an app restore over what the family added
                # since (storage re-audit ST-6, AV-1)
                why = KEPT_AS_IS if before_update else "shared_folder"
                skipped_mounts.append({"source": src, "destination": dst, "reason": why})
            elif os.path.exists(src) and _root_reads() and _door_takes(real):
                # Kiboto OS: the root service archives every folder of the app's own, owners and
                # modes kept (B3-8). Not only one whose top the web user can't read: a readable
                # folder can hold files it can't (Grafana's 0640 database, MariaDB's 0660 files),
                # and a folder this process archived came back with every file its own
                appdata_mounts.append(
                    {
                        "source": src,
                        "destination": dst,
                        "rw": m.get("RW", True),
                        "archive_prefix": f"data/mount_{len(appdata_mounts)}",
                        "root": True,
                    }
                )
            elif os.path.exists(src) and not _readable(src):
                # without the root service it is named as left out, rather than the whole backup
                # failing with a half-written file
                skipped_mounts.append({"source": src, "destination": dst, "reason": "not_readable_here"})
            elif os.path.exists(src):
                appdata_mounts.append(
                    {
                        "source": src,
                        "destination": dst,
                        "rw": m.get("RW", True),
                        "archive_prefix": f"data/mount_{len(appdata_mounts)}",
                    }
                )
            else:
                skipped_mounts.append({"source": src, "destination": dst, "reason": "host_path_not_found"})
    return appdata_mounts, skipped_mounts


def app_folders(inspects: list[dict[str, Any]]) -> list[str]:
    """The app's own folders a backup keeps (the same choice as a backup makes), for a snapshot."""
    kept, _ = _sort_mounts(inspects)
    return [str(m["source"]) for m in kept]


def guard_folders(inspects: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]]]:
    """The folders kept before an update (the apps' folder, the Compose folder, named volumes'
    folders) and those left as they are, with why: a shared folder an app only uses is never
    snapshotted, copied or put back by an update."""
    kept, skipped = _sort_mounts(inspects, before_update=True)
    return [str(m["source"]) for m in kept], skipped


def _readable(src: str) -> bool:
    return os.access(src, os.R_OK | (os.X_OK if os.path.isdir(src) else 0))


def _root_reads() -> bool:
    """Whether the root service is there to archive a folder this process can't read (B3-8)."""
    from backend import door, runtime

    return runtime.without_root() and door.available()


def _add_mounts(tar: tarfile.TarFile, mounts: list[dict[str, Any]], backup_dir: str, backup_id: str) -> None:
    """Each kept folder into the archive under its prefix. One this process can't read comes from
    the root service as a tar part with its owners (data/mount_N.root.tar), unpacked by it again at
    a restore (app_folders_root)."""
    from backend import door

    for idx, m in enumerate(mounts):
        prefix = m["archive_prefix"]
        src = m["source"]
        if m.get("root"):
            part = os.path.join(backup_dir, f".{backup_id}.mount_{idx}.root.tar")
            try:
                door.call("apps.archive_folder", folder=src, part=part)
                tar.add(part, arcname=f"{prefix}.root.tar")
            except door.DoorError as e:
                raise OSError(f"The root service did not archive {src}: {e}") from None
            finally:
                with contextlib.suppress(OSError):
                    os.remove(part)
        elif os.path.isdir(src):
            tar.add(src, arcname=prefix, recursive=True)
        elif os.path.isfile(src):
            tar.add(src, arcname=f"{prefix}/{os.path.basename(src)}")


def _restore_root_part(tar: tarfile.TarFile, prefix: str, target: str, backup_dir: str) -> str | None:
    """A folder archived by the root service, unpacked by it into `target` with its owners. None
    when the archive has no such part, else where what the folder held before is kept ("" when it
    was empty)."""
    try:
        member = tar.getmember(f"{prefix}.root.tar")
    except KeyError:
        return None
    src = tar.extractfile(member)
    if src is None:
        return None
    return _door_unpack(lambda f: shutil.copyfileobj(src, f), target, backup_dir)


def _restore_as_root(tar: tarfile.TarFile, prefix: str, target: str, backup_dir: str) -> str | None:
    """A folder this process archived (a backup made before every app folder went through the
    root service), unpacked by the root service with the owners and modes the archive recorded,
    not all given to Kiboto's own user. None when the archive has nothing under `prefix`."""
    import copy

    base = prefix.rstrip("/")
    members = [m for m in tar.getmembers() if m.name == base or m.name.startswith(base + "/")]
    if not members:
        return None

    def write(f: Any) -> None:
        with tarfile.open(fileobj=f, mode="w", format=tarfile.PAX_FORMAT) as part:
            for m in members:
                one = copy.copy(m)
                one.name = "." + m.name[len(base) :]
                if m.islnk() and m.linkname.startswith(base + "/"):
                    one.linkname = "." + m.linkname[len(base) :]
                part.addfile(one, tar.extractfile(m) if m.isfile() else None)

    return _door_unpack(write, target, backup_dir)


def _door_unpack(write: Callable[[Any], None], target: str, backup_dir: str) -> str:
    """A tar part written by `write`, unpacked into `target` by the root service, owners kept.
    Returns where what the folder held before is kept ("" when it was empty)."""
    from backend import door

    part = os.path.join(backup_dir, f".restore-{uuid.uuid4().hex[:8]}.root.tar")
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            write(f)
        res = door.call("apps.restore_folder", part=part, target=target)
    except door.DoorError as e:
        raise OSError(f"The root service did not restore {target}: {e}") from None
    finally:
        with contextlib.suppress(OSError):
            os.remove(part)
    return str((res or {}).get("kept") or "") if isinstance(res, dict) else ""


def unpack_as_root(tar: tarfile.TarFile, mount: dict[str, Any], target: str, backup_dir: str) -> bool:
    """One folder of an app's archive unpacked into `target` by the root service, owners kept, where
    that is how it must come back: a part the root service archived (B3-8), or on Kiboto OS any folder
    inside the apps' folders. False when this process unpacks it itself. An app restored as a copy
    (app_restore_one) puts its folders into its own new folder this way."""
    prefix = str(mount.get("archive_prefix") or "").rstrip("/")
    if mount.get("root") and _restore_root_part(tar, prefix, target, backup_dir) is not None:
        return True
    if _root_reads() and _door_takes(os.path.realpath(target)):
        return _restore_as_root(tar, prefix, target, backup_dir) is not None
    return False


def _check_whole(tar: tarfile.TarFile) -> None:
    """Every file in the archive read to its end before anything is changed: a damaged archive
    (cut short, bad blocks) raises here, with the app and its folders untouched."""
    try:
        for member in tar.getmembers():
            if member.isfile():
                f = tar.extractfile(member)
                while f is not None and f.read(1 << 20):
                    pass
    except (tarfile.TarError, EOFError, zlib.error, OSError) as e:
        raise ValueError(f"The backup archive is damaged ({e}); nothing was changed.") from None


KEPT_INFIX = ".before-restore-"
STAGE_PREFIX = ".kiboto-restore-"


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def _pin(real: str) -> tuple[int, int]:
    """(its parent's fd, its fd) for a resolved folder, walked from / with no link followed: a
    part of the path swapped for a link after restore_target checked it fails here, and every
    later step works through these fds, so nothing is written elsewhere (R5-SECSTORE-11)."""
    from backend.services.dir_fds import open_dir_nofollow

    if os.path.realpath(real) != real:
        raise PermissionError(f"{real} changed while it was restored")
    parent_fd = open_dir_nofollow(os.sep, os.path.dirname(real).lstrip(os.sep))
    try:
        return parent_fd, os.open(os.path.basename(real), _DIR_FLAGS, dir_fd=parent_fd)
    except OSError:
        os.close(parent_fd)
        raise


def _kept_dir(parent_fd: int, dir_fd: int, src: str) -> tuple[int, str, str]:
    """A new 0700 folder for what `src` held: beside it on the same filesystem (<src>.before-
    restore-<time>), else inside it, hidden. Returns (the fd that holds it, its name, its path)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if os.fstat(parent_fd).st_dev == os.fstat(dir_fd).st_dev:
        holder, base, where = parent_fd, f"{os.path.basename(src)}{KEPT_INFIX}{stamp}", os.path.dirname(src)
    else:
        holder, base, where = dir_fd, f".kiboto{KEPT_INFIX}{stamp}", src
    for n in range(100):
        name = base if not n else f"{base}-{n}"
        try:
            os.mkdir(name, 0o700, dir_fd=holder)
        except FileExistsError:
            continue
        return holder, name, os.path.join(where, name)
    raise FileExistsError("No free name for the copy of the folder as it was before.")


def _swap_pinned(parent_fd: int, dir_fd: int, stage_fd: int, stage_name: str, src: str) -> str:
    """What the folder holds moves into a kept folder, then what was unpacked takes its place, all
    by renames through the pinned fds: the folder itself stays and nothing is deleted; on a failure
    everything goes back. Returns the kept folder ("" when the folder was empty)."""
    from backend.services.dir_fds import current_entries

    live = [e for e in current_entries(dir_fd) if e != stage_name]
    holder, kept_name, kept = _kept_dir(parent_fd, dir_fd, src) if live else (-1, "", "")
    live = [e for e in live if not (holder == dir_fd and e == kept_name)]
    kept_fd = os.open(kept_name, _DIR_FLAGS, dir_fd=holder) if kept else -1
    moved: list[str] = []
    placed: list[str] = []
    try:
        for e in live:
            os.rename(e, e, src_dir_fd=dir_fd, dst_dir_fd=kept_fd)
            moved.append(e)
        for e in current_entries(stage_fd):
            os.rename(e, e, src_dir_fd=stage_fd, dst_dir_fd=dir_fd)
            placed.append(e)
    except OSError:
        for e in placed:
            with contextlib.suppress(OSError):
                os.rename(e, e, src_dir_fd=dir_fd, dst_dir_fd=stage_fd)
        for e in moved:
            with contextlib.suppress(OSError):
                os.rename(e, e, src_dir_fd=kept_fd, dst_dir_fd=dir_fd)
        with contextlib.suppress(OSError):
            if kept:
                os.rmdir(kept_name, dir_fd=holder)  # only when empty again
        raise
    finally:
        if kept_fd >= 0:
            os.close(kept_fd)
    return kept


def _restore_mount(tar: tarfile.TarFile, arc_prefix: str, src: str) -> str:
    """One folder of the app put back from the archive: unpacked whole into a folder inside it
    first, then swapped in (_swap_pinned), all through fds pinned once (_pin). Returns where what
    it held before is kept."""
    import copy

    from backend.services.dir_fds import drop_stage, fd_path

    prefix_with_slash = arc_prefix if arc_prefix.endswith("/") else (arc_prefix + "/")
    parent_fd, dir_fd = _pin(src)
    stage_name, stage_fd = STAGE_PREFIX + uuid.uuid4().hex[:12], -1
    try:
        os.mkdir(stage_name, 0o700, dir_fd=dir_fd)
        stage_fd = os.open(stage_name, _DIR_FLAGS, dir_fd=dir_fd)
        stage = fd_path(stage_fd, os.path.join(src, stage_name))
        members = []
        for member in tar.getmembers():
            if member.name.startswith(prefix_with_slash):
                rel = member.name[len(prefix_with_slash) :]
                if not rel:
                    continue
                m_copy = copy.copy(member)
                m_copy.name = rel
                if is_safe_tar_member(m_copy, stage):
                    members.append(m_copy)
        # Safe extraction (Python 3.12+; never fall back to unfiltered extraction, SEC-03)
        tar.extractall(stage, members=members, filter="data")
        return _swap_pinned(parent_fd, dir_fd, stage_fd, stage_name, src)
    finally:
        if stage_fd >= 0:
            drop_stage(dir_fd, stage_name, stage_fd)
        os.close(dir_fd)
        os.close(parent_fd)


def _drop_partial(path: str) -> None:
    """An archive that could not be finished is not left behind as if it were a backup."""
    with contextlib.suppress(OSError):
        os.remove(path)


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mtime = int(time.time())
    tar.addfile(info, io.BytesIO(data))


def _stack_compose(details: dict[str, Any], inspects: list[dict[str, Any]]) -> str:
    """The app's own Compose file when it has one on disk, otherwise one rebuilt from its containers."""
    if details.get("has_real_file") and details.get("compose_yaml"):
        return str(details["compose_yaml"])
    import yaml

    services: dict[str, Any] = {}
    for info in inspects:
        try:
            name, spec = synthesize_compose_spec(info, mask_secrets=False)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            logger.warning("[App Backup] Could not rebuild the settings of %s: %s", info.get("Name"), e)
            continue
        services[name] = spec
    return yaml.safe_dump({"services": services}, sort_keys=False)


def compose_of(inspects: list[dict[str, Any]]) -> str:
    """A Compose file rebuilt from an app's containers: every folder in it is a full path, and
    nothing depends on a file the box keeps elsewhere (a second NAS is told this, ha_apps)."""
    return _stack_compose({}, inspects)


def _refuse_headscale(ref: str = "", info: dict[str, Any] | None = None) -> None:
    from backend import product

    name = str(info.get("Name") or "") if isinstance(info, dict) else ""
    cfg = info.get("Config") if isinstance(info, dict) else None
    labels = cfg.get("Labels") if isinstance(cfg, dict) else None
    if product.is_headscale(ref) or product.is_headscale(name, labels):
        raise ValueError("Manage the Headscale server in remote access settings.")


def _refuse_headscale_archive(manifest: dict[str, Any], tar: tarfile.TarFile) -> None:
    names = [manifest.get("app_name"), manifest.get("stack"), manifest.get("container_name")]
    containers = manifest.get("containers")
    if isinstance(containers, list):
        names.extend(containers)
    for n in names:
        if isinstance(n, str) and n:
            _refuse_headscale(n)
    with contextlib.suppress(KeyError):
        inspect_file = tar.extractfile("container_inspect.json")
        if inspect_file:
            raw = json.loads(inspect_file.read().decode("utf-8"))
            for item in raw if isinstance(raw, list) else [raw]:
                if isinstance(item, dict):
                    _refuse_headscale("", item)


def _part_named(info: dict[str, Any], names: set[str]) -> bool:
    return str(info.get("Name", "")).lstrip("/") in names or str(info.get("Id") or "") in names


def create_stack_backup(
    stack: str,
    reason: str = "on-demand",
    data_only: bool = False,
    only: list[str] | None = None,
    progress: Callable[[int], object] | None = None,
) -> dict[str, Any]:
    """One archive for a whole app of several containers (Apps decision 2): its Compose file and
    the folders of all its parts. Running parts are paused while their folders are read. With
    data_only (the copy before an update) shared folders are left out (guard_folders). With `only`
    (the parts an update touches, app_data_guard.every_part) just those parts' folders are kept,
    paused and put back by a restore; the Compose file is still the whole app's. `progress` is told
    the bytes of the folders as they are written."""
    from backend.services.docker_stacks import app_details

    _refuse_headscale(stack)
    details = app_details(stack)
    every = []
    for c in details.get("containers") or []:
        st, info = _docker_request("GET", f"/containers/{c.get('id')}/json")
        if st == 200 and isinstance(info, dict):
            every.append(info)
    for info in every:
        _refuse_headscale("", info)
    inspects = [i for i in every if _part_named(i, set(only))] if only else every
    if not inspects:
        raise ValueError(f"No app named '{stack}'.")
    compose_yaml = _stack_compose(details, every)
    appdata_mounts, skipped_mounts = _sort_mounts(inspects, before_update=data_only)
    names = [str(i.get("Name", "")).lstrip("/") for i in inspects]
    need = folders_bytes([str(m.get("source") or "") for m in appdata_mounts])
    backup_dir = get_app_backup_dir(stack, need)  # refused before anything is written (OS10-APPSVM-2)
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_id = f"abk_{stack}_{uuid.uuid4().hex[:8]}"
    archive_filename = f"{stack}_{reason}_{ts}.tar.gz"
    archive_filepath = os.path.join(backup_dir, archive_filename)
    manifest: dict[str, Any] = {
        "backup_id": backup_id,
        "app_name": stack,
        "stack": stack,
        "containers": names,
        "container_name": "",
        "working_dir": details.get("working_dir") or "",
        "compose_dirs": working_dirs(inspects),  # a restore puts these folders' data back too
        "image": ", ".join(str((i.get("Config") or {}).get("Image") or "") for i in inspects),
        "reason": reason,
        "created_at": time.time(),
        "created_at_iso": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mounts": appdata_mounts,
        "skipped_mounts": skipped_mounts,
        "has_compose": True,
    }
    paused: list[str] = []
    try:
        for info in inspects:
            if (info.get("State") or {}).get("Running"):
                st, _ = _docker_request("POST", f"/containers/{info.get('Id')}/pause")
                if st in (200, 204) and _mark_paused("containers", str(info.get("Id"))):
                    paused.append(str(info.get("Id")))
        with _open_archive(archive_filepath, progress) as tar:
            _add_bytes(tar, "manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
            _add_bytes(tar, "docker-compose.yml", compose_yaml.encode("utf-8"))
            _add_bytes(tar, "container_inspect.json", json.dumps(inspects, indent=2).encode("utf-8"))
            _add_mounts(tar, appdata_mounts, backup_dir, backup_id)
    except (OSError, tarfile.TarError, ValueError):
        _drop_partial(archive_filepath)
        raise
    finally:
        for cid in paused:
            _unpause_container(cid)
    size_bytes = os.path.getsize(archive_filepath)
    record: dict[str, Any] = {
        "id": backup_id,
        "app_name": stack,
        "stack": stack,
        "containers": names,
        "container_name": names[0] if len(names) == 1 else "",
        "container_id": "",
        "reason": reason,
        "filename": archive_filename,
        "filepath": archive_filepath,
        "size_bytes": size_bytes,
        "size_human": _format_bytes(size_bytes),
        "created_at": manifest["created_at"],
        "created_at_iso": manifest["created_at_iso"],
        "image": manifest["image"],
        "mounts_count": len(appdata_mounts),
        "mounts": appdata_mounts,
        "skipped_mounts": skipped_mounts,
        # the folders left out, and why, said to the person beside "backed up"
        "skipped": skipped_mounts,
        "compose_dirs": manifest["compose_dirs"],  # a restore trusts these, never the archive's own
    }
    save_app_backup_record(record)
    logger.info("[App Backup] Archived the whole app '%s' (%d parts): %s", stack, len(names), archive_filename)
    return record


def create_app_backup(
    container_id_or_name: str,
    reason: str = "on-demand",
    custom_name: str | None = None,
    data_only: bool = False,
    progress: Callable[[int], object] | None = None,
) -> dict[str, Any]:
    """
    Creates a full backup archive of an installed container application:
    1. Inspects container to extract ports, env vars, mounts, and image.
    2. Synthesizes a standalone docker-compose.yml.
    3. Bundles appdata host bind mounts into a compressed .tar.gz archive.
    4. Writes a manifest with restore instructions and mount mappings.
    5. Preserves the archive in the backup library.
    """
    _refuse_headscale(container_id_or_name)
    status, inspect_data = _docker_request("GET", f"/containers/{container_id_or_name}/json")
    if status != 200 or not isinstance(inspect_data, dict) or not inspect_data:
        raise ValueError(f"Container '{container_id_or_name}' not found on Docker daemon.")
    _refuse_headscale(container_id_or_name, inspect_data)

    cid = inspect_data.get("Id", "")
    raw_name = inspect_data.get("Name", "").lstrip("/")
    cname = custom_name or raw_name or "container"
    config = inspect_data.get("Config", {})
    image = config.get("Image", "")
    state = inspect_data.get("State", {})
    is_running = state.get("Running", False)

    # 1. Synthesize docker-compose.yml with complete settings
    try:
        srv_name, spec = synthesize_compose_spec(inspect_data, mask_secrets=False)
        compose_yaml = format_compose_yaml(srv_name, spec)
    except Exception as e:
        logger.warning(f"[App Backup] Could not synthesize compose spec for '{cname}': {e}")
        compose_yaml = (
            f"# Kiboto Compose Export for {cname}\nversion: '3.8'\nservices:\n  {cname}:\n    image: {image}\n"
        )

    # 2. Identify bind mounts to back up
    # before an update (data_only) a shared folder is left as it is
    appdata_mounts, skipped_mounts = _sort_mounts([inspect_data], before_update=data_only)

    need = folders_bytes([str(m.get("source") or "") for m in appdata_mounts])
    backup_dir = get_app_backup_dir(cname, need)  # refused before anything is written (OS10-APPSVM-2)
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_id = f"abk_{cname}_{uuid.uuid4().hex[:8]}"
    archive_filename = f"{cname}_{reason}_{ts}.tar.gz"
    archive_filepath = os.path.join(backup_dir, archive_filename)

    manifest: dict[str, Any] = {
        "backup_id": backup_id,
        "app_name": cname,
        "container_name": raw_name,
        "container_id": cid[:12],
        "image": image,
        "reason": reason,
        "created_at": time.time(),
        "created_at_iso": time.strftime("%Y-%m-%d %H:%M:%S"),
        "compose_dirs": working_dirs([inspect_data]),  # a restore puts these folders' data back too
        "mounts": appdata_mounts,
        "skipped_mounts": skipped_mounts,
        "has_compose": bool(compose_yaml),
    }

    # 3. Pause container if currently running to ensure filesystem consistency
    was_paused = False
    if is_running:
        try:
            p_status, _ = _docker_request("POST", f"/containers/{cid}/pause")
            if p_status in (200, 204):
                was_paused = _mark_paused("containers", cid)
                logger.info("[App Backup] Paused container '%s' for consistent backup.", cname)
        except Exception as e:
            logger.warning(f"[App Backup] Could not pause container '{cname}' (continuing live): {e}")

    try:
        with _open_archive(archive_filepath, progress) as tar:
            # Add manifest.json
            manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
            tinfo = tarfile.TarInfo(name="manifest.json")
            tinfo.size = len(manifest_bytes)
            tinfo.mtime = int(time.time())
            tar.addfile(tinfo, io_bytes := __import__("io").BytesIO(manifest_bytes))

            # Add docker-compose.yml
            compose_bytes = compose_yaml.encode("utf-8")
            cinfo = tarfile.TarInfo(name="docker-compose.yml")
            cinfo.size = len(compose_bytes)
            cinfo.mtime = int(time.time())
            tar.addfile(cinfo, __import__("io").BytesIO(compose_bytes))

            # Add raw container inspect json
            inspect_bytes = json.dumps(inspect_data, indent=2).encode("utf-8")
            iinfo = tarfile.TarInfo(name="container_inspect.json")
            iinfo.size = len(inspect_bytes)
            iinfo.mtime = int(time.time())
            tar.addfile(iinfo, __import__("io").BytesIO(inspect_bytes))

            # the folders of the app, one subfolder each in the archive: data/mount_0, data/mount_1...
            for idx, m in enumerate(appdata_mounts):
                m["archive_prefix"] = f"data/mount_{idx}"
            _add_mounts(tar, appdata_mounts, backup_dir, backup_id)
    except (OSError, tarfile.TarError, ValueError):
        _drop_partial(archive_filepath)
        if was_paused:  # the container runs on, as the finally below does after a finished archive
            with contextlib.suppress(Exception):
                _unpause_container(cid)
        raise
    try:
        size_bytes = os.path.getsize(archive_filepath)
        size_human = _format_bytes(size_bytes)

        record: dict[str, Any] = {
            "id": backup_id,
            "app_name": cname,
            "container_name": raw_name,
            "container_id": cid[:12],
            "reason": reason,
            "filename": archive_filename,
            "filepath": archive_filepath,
            "size_bytes": size_bytes,
            "size_human": size_human,
            "created_at": manifest["created_at"],
            "created_at_iso": manifest["created_at_iso"],
            "image": image,
            "mounts_count": len(appdata_mounts),
            "mounts": appdata_mounts,
            "skipped_mounts": skipped_mounts,
            "skipped": skipped_mounts,  # the folders left out, and why
            "compose_dirs": manifest["compose_dirs"],  # a restore trusts these, never the archive's own
        }

        save_app_backup_record(record)
        logger.info("[App Backup] Successfully created archive for '%s': %s (%s)", cname, archive_filename, size_human)
        return record

    finally:
        if was_paused:
            try:
                _unpause_container(cid)
                logger.info("[App Backup] Resumed container '%s' after backup.", cname)
            except Exception as e:
                logger.error(f"[App Backup] Failed to unpause container '{cname}': {e}")


def list_app_backups(app_name: str | None = None) -> list[dict[str, Any]]:
    """
    Returns a sorted list of application backups. A record whose file is not there right now is
    marked "missing" and kept (SET-06): reading the list used to drop it and save the shorter
    list, so opening the page while the pool was not mounted erased the list for good.
    """
    records = get_app_backups_registry()
    valid_records: list[dict[str, Any]] = []

    for r in records:
        fpath = r.get("filepath", "")
        r = dict(r)
        if fpath and os.path.exists(fpath):
            r["size_bytes"] = os.path.getsize(fpath)
            r["size_human"] = _format_bytes(r["size_bytes"])
            r["missing"] = False
        else:
            r["missing"] = True
        valid_records.append(r)

    if app_name:
        target_name = app_name.strip().lstrip("/").lower()
        return [r for r in valid_records if r.get("app_name", "").lower() == target_name]

    return valid_records


def get_app_backup_path(backup_id: str) -> str | None:
    """Resolves the absolute filepath for a given backup ID."""
    records = get_app_backups_registry()
    for r in records:
        if r.get("id") == backup_id:
            path = r.get("filepath")
            if path and os.path.exists(path):
                return path
    return None


def delete_app_backup(backup_id: str) -> bool:
    """Deletes an application backup archive from disk and removes it from the ledger."""
    records = get_app_backups_registry()
    target = next((r for r in records if r.get("id") == backup_id), None)
    if not target:
        return False

    fpath = target.get("filepath", "")
    if fpath and os.path.exists(fpath):
        try:
            os.remove(fpath)
            logger.info("[App Backup] Removed backup file: %s", fpath)
        except Exception as e:
            logger.warning(f"[App Backup] Error removing file {fpath}: {e}")

    remove_app_backup_record(backup_id)
    return True


def _hold_app(name: str) -> dict[str, Any]:
    """Before its folders are written: whether the app still exists, and if it runs, it is
    stopped. The archive was unpacked over the live folders of a running app (SET-14)."""
    if not name:
        return {"exists": False, "was_running": False}
    _refuse_headscale(name)
    status, info = _docker_request("GET", f"/containers/{name}/json")
    if status != 200 or not isinstance(info, dict):
        return {"exists": False, "was_running": False}
    _refuse_headscale(name, info)
    running = bool((info.get("State") or {}).get("Running"))
    if running:
        status, _ = _docker_request("POST", f"/containers/{name}/stop?t=10", timeout=30.0)
        if status not in (200, 204, 304):  # never unpack under an app that still runs
            raise RuntimeError(f"The app {name} could not be stopped, so nothing was restored.")
    return {"exists": True, "was_running": running}


def _release_app(name: str, held: dict[str, Any]) -> str:
    """After the folders are written: what became of the app."""
    if not held.get("exists"):
        return "files_only"  # the app itself is gone: its folders are back, it must be installed again
    if not held.get("was_running"):
        return "stopped_kept"
    status, _ = _docker_request("POST", f"/containers/{name}/start", timeout=30.0)
    return "running_again" if status in (200, 204, 304) else "start_failed"


def _release_safely(name: str, held: dict[str, Any]) -> str:
    """_release_app that never raises (it runs in a finally, after a restore that may have failed)."""
    try:
        return _release_app(name, held)
    except RuntimeError as e:  # Docker went away meanwhile
        logger.warning("[App Backup] %s could not be started again: %s", name, e)
        return "start_failed"


def _combined(outcomes: list[str]) -> str:
    """What became of an app of several parts: gone (files_only), some gone (parts_missing), or the
    worst of the rest."""
    if not outcomes or all(o == "files_only" for o in outcomes):
        return "files_only"
    if "files_only" in outcomes:
        return "parts_missing"
    for worst in ("start_failed", "running_again"):
        if worst in outcomes:
            return worst
    return "stopped_kept"


def _bring_back(app_name: str, compose_yaml: str, base: str) -> tuple[str, str]:
    """The app was removed: its saved Compose file starts it again through the safe apply, which
    takes everything back if a container does not come up (Apps 7). A file that asks for
    host-level access is never started without a person confirming it."""
    from backend.services import compose_apply
    from backend.services.app_catalog import pull_image_blocking
    from backend.services.docker_stacks import elevated_reasons_for

    try:
        built = compose_apply.build(compose_yaml, None, app_name, base)
        if compose_apply.plan(built, [], elevated_reasons_for)["elevated"]:
            return "needs_review", "The saved file asks for host-level access."
        res = compose_apply.apply_built(
            built,
            [],
            compose_apply.Docker(_docker_request, pull_image_blocking),
            False,
            elevated_reasons=elevated_reasons_for,
        )
    except (compose_apply.ComposeError, OSError, ValueError, KeyError, TypeError, RuntimeError) as e:
        return "bring_back_failed", f"{e}"
    if res.get("ok"):
        return "brought_back", ""
    return "bring_back_failed", str(res.get("error") or "")


def _app_name(manifest: dict[str, Any]) -> str:
    """The app's own name from the archive, as one folder name (its Compose file is kept under it):
    its stack's or its container's, never the name a backup was given (custom_name, which is also
    its app_name), so a restore never makes an app or a stack folder under that name."""
    name = str(manifest.get("stack") or manifest.get("container_name") or manifest.get("app_name") or "app").strip()
    return name if name and "/" not in name and "\x00" not in name and name not in (".", "..") else "app"


def _backup_record(backup_id: str) -> dict[str, Any]:
    return next((r for r in get_app_backups_registry() if r.get("id") == backup_id), None) or {}


def compose_dirs_of(record: dict[str, Any]) -> list[str]:
    """The app's Compose folders, never from the archive itself (it sits on the storage, and a
    changed one could name a share's subfolder as a Compose folder and widen what a restore
    replaces): as recorded beside the backup in Kiboto's own list when it was made, or for a backup
    from before that, the Compose folders of the backup's containers as they are on the machine now."""
    if isinstance(record.get("compose_dirs"), list):
        found = [str(d) for d in record["compose_dirs"] if isinstance(d, str)]
    else:
        names = [str(n) for n in (record.get("containers") or [record.get("container_name") or ""]) if n]
        inspects = []
        for n in names:
            status, info = _docker_request("GET", f"/containers/{n.lstrip('/')}/json")
            if status == 200 and isinstance(info, dict):
                inspects.append(info)
        found = working_dirs(inspects)
    return sorted({d for d in found if d.startswith("/")})


def _make_target(src: str) -> None:
    """The checked folder made where missing, walked from / with no link followed: a part of the
    path swapped for a link after restore_target checked it fails here (OSError), and nothing is
    made elsewhere."""
    from backend.services.dir_fds import open_dir_nofollow

    os.close(open_dir_nofollow(os.sep, src.lstrip(os.sep), create=True))


def _pool_away(manifest: dict[str, Any]) -> str:
    """Why the app's folders can't be put back now: one is on a pool picked for apps that is not
    here (apps_new_place.away_reason). "" when every pool they are on is here."""
    from backend.services.apps_new_place import away_reason

    mounts = manifest.get("mounts")
    folders = [str(m.get("source") or "") for m in mounts if isinstance(m, dict)] if isinstance(mounts, list) else []
    folders.append(str(manifest.get("working_dir") or ""))
    return next((why for why in map(away_reason, filter(None, folders)) if why), "")


def _put_back(
    tar: tarfile.TarFile,
    manifest: dict[str, Any],
    filepath: str,
    restored: list[str],
    kept_before: list[str],
    refused: list[dict],
    compose: list[str],
) -> None:
    """Each folder of the archive put back where the app had it, adding to the folders restored,
    where what they held before is kept, and the folders refused with why (as it goes, so a stop
    half-way still names what is kept). A folder that is not one of the app's own is refused,
    whatever the archive's manifest says (restore_target, ST-1); `compose` is the app's Compose
    folders (compose_dirs_of)."""
    mounts = manifest.get("mounts")
    for m in mounts if isinstance(mounts, list) else []:
        if not isinstance(m, dict) or not m.get("source") or not m.get("archive_prefix"):
            continue
        arc_prefix = str(m["archive_prefix"])
        src, why = restore_target(str(m["source"]), compose)
        if why:
            logger.warning("[App Backup] Not restoring into %s: %s", m["source"], why)
            refused.append({"source": str(m["source"]), "reason": why})
            continue
        _make_target(src)
        kept = (
            _restore_root_part(tar, arc_prefix.rstrip("/"), src, os.path.dirname(filepath)) if m.get("root") else None
        )  # unpacked by the root service, owners kept (B3-8)
        if kept is None and _root_reads() and _door_takes(os.path.realpath(src)):
            kept = _restore_as_root(tar, arc_prefix, src, os.path.dirname(filepath))
        if kept is None:
            kept = _restore_mount(tar, arc_prefix, src)
        restored.append(src)
        if kept:
            kept_before.append(kept)


def _note_kept(paths: list[str], app_name: str) -> None:
    """Each folder's contents from before the restore, listed in Storage's kept copies (ST-11)."""
    from backend.services import kept_copies

    for path in paths:
        kept_copies.note(path, "app_restore", app_name)


def restore_app_backup(backup_id: str, recreate_container: bool = True) -> dict[str, Any]:
    """
    Restores application data and configuration from a .tar.gz archive.
    1. Validates archive integrity and Tar-Slip safety.
    2. Extracts appdata files back into their original host source directories.
    3. Stops the app's containers first and starts them again after (also when it fails); a removed
       app is brought back from its saved Compose file when recreate_container is set.
    """
    filepath = get_app_backup_path(backup_id)
    if not filepath:
        raise ValueError(f"Backup archive with ID '{backup_id}' not found.")

    manifest: dict[str, Any] = {}
    compose_yaml = None
    extracted_mounts: list[str] = []
    kept_before: list[str] = []  # what each folder held before, kept (never deleted by a restore)
    refused: list[dict] = []
    held: dict[str, dict[str, Any]] = {}
    released: list[str] = []

    try:
        tar = tarfile.open(filepath, "r:gz")  # noqa: SIM115 - closed in the finally below, after the swap
    except (tarfile.TarError, EOFError, zlib.error, OSError) as e:
        raise ValueError(f"The backup archive is damaged ({e}); nothing was changed.") from None
    try:
        _check_whole(tar)  # a damaged archive stops here, before anything is read from it or changed
        # Extract and parse manifest
        with contextlib.suppress(KeyError):
            manifest_file = tar.extractfile("manifest.json")
            if manifest_file:
                manifest = json.loads(manifest_file.read().decode("utf-8"))

        with contextlib.suppress(KeyError):
            compose_file = tar.extractfile("docker-compose.yml")
            if compose_file:
                compose_yaml = compose_file.read().decode("utf-8")

        if not manifest or not isinstance(manifest, dict):
            raise ValueError("Corrupt backup archive: Missing manifest.json.")
        _refuse_headscale_archive(manifest, tar)
        away = _pool_away(manifest)
        if away:  # put back only where the app had it: never onto the empty folder of a pool that is away
            raise ValueError(away)
        names = [str(n) for n in (manifest.get("containers") or [manifest.get("container_name") or ""]) if n]
        for n in names:  # always stopped first, also when the containers are not recreated after
            held[n] = _hold_app(n)

        compose = compose_dirs_of(_backup_record(backup_id))
        _put_back(tar, manifest, filepath, extracted_mounts, kept_before, refused, compose)
    finally:
        tar.close()
        if held:  # the app runs again whatever happened above
            released = [_release_safely(n, h) for n, h in held.items()]
        if kept_before:
            logger.warning(
                "[App Backup] what the folders held before the restore is kept in %s", ", ".join(kept_before)
            )
            _note_kept(kept_before, _app_name(manifest))

    app_name = _app_name(manifest)
    logger.info("[App Backup] Restored data for '%s' from backup '%s'.", app_name, backup_id)

    # A removed app comes back from its saved Compose file through the safe apply (Apps 7); the
    # file is also kept where it can be started by hand.
    compose_path = ""
    if compose_yaml:
        from backend.config import DATA_DIR

        stack_dir = os.path.join(DATA_DIR, "stacks", app_name)
        new_folders(stack_dir)
        compose_path = os.path.join(stack_dir, "docker-compose.yml")
        with open(compose_path, "w", encoding="utf-8", opener=new_file) as f:
            f.write(compose_yaml)
    outcome = _combined(released)
    detail = ""
    if outcome == "files_only" and recreate_container and compose_yaml:
        base = str(manifest.get("working_dir") or "") or os.path.dirname(compose_path)
        outcome, detail = _bring_back(str(manifest.get("stack") or app_name), compose_yaml, base)

    return {
        "success": True,
        "backup_id": backup_id,
        "app_name": app_name,
        "restored_mounts": extracted_mounts,
        "kept_before": kept_before,
        "refused_mounts": refused,  # folders outside the apps' folders, not put back (ST-1)
        "has_compose": bool(compose_yaml),
        "recreate_requested": recreate_container,
        "recreated": outcome == "brought_back",
        # running_again, stopped_kept, start_failed, files_only, brought_back, needs_review, bring_back_failed
        "outcome": outcome,
        "detail": detail,
        "compose_path": compose_path,
        "message": f"Restored {len(extracted_mounts)} folder(s) for '{app_name}' ({outcome})."
        + (f" What they held before is kept in {', '.join(kept_before)}." if kept_before else "")
        + (f" Not put back (outside the apps' folders): {', '.join(r['source'] for r in refused)}." if refused else ""),
    }


# =========================================================================
# Virtual Machine Backups & Hyper-Backup Integration
# =========================================================================


def get_vm_backup_base_dir() -> str:
    """The root directory where VM disk and config archives are stored (_backup_base)."""
    return _backup_base("vms", "vm_backups")


def get_vm_backup_dir(vm_name: str, need: int = 0) -> str:
    """The folder for one machine's backups, once check_backup_room allows `need` bytes there."""
    clean_name = (vm_name or "unknown_vm").strip().replace(" ", "_")
    base = get_vm_backup_base_dir()
    check_backup_room(base, need)
    d = os.path.join(base, clean_name)
    os.makedirs(d, exist_ok=True)
    return d


_CANT_PAUSE = "The VM is running and could not be paused for a consistent copy: shut it down, then back it up."


def _pause_vm(vm_id: str) -> str:
    """Pauses a running VM so its disks hold still while they are copied; QEMU finishes the writes
    in flight first. Returns "stopped", "paused" (by its owner, it stays so) or "paused_for_backup".
    A VM that can't be paused is not copied."""
    from backend.services import vm_qemu

    if not vm_qemu._is_qemu_process_alive(vm_id):
        return "stopped"
    try:
        status = vm_qemu._qmp_command(vm_id, "query-status", timeout=10)
        if not (status.get("return") or {}).get("running", True):
            return "paused"
        res = vm_qemu._qmp_command(vm_id, "stop", timeout=30)
    except Exception as e:
        raise RuntimeError(_CANT_PAUSE) from e
    if "error" in res:
        raise RuntimeError(_CANT_PAUSE)
    logger.info("[VM Backup] Paused %s while its disks are copied", vm_id)
    _mark_paused("vms", vm_id)
    return "paused_for_backup"


def _resume_vm(vm_id: str) -> None:
    from backend.services import vm_qemu

    res = vm_qemu._qmp_command(vm_id, "cont", timeout=30)
    _unmark_paused("vms", vm_id)
    if "error" in res:
        logger.error("[VM Backup] %s could not be resumed after the backup: %s", vm_id, res["error"])
    else:
        logger.info("[VM Backup] Resumed %s", vm_id)


def create_vm_backup(
    vm_id: str,
    reason: str = "on-demand",
    custom_name: str | None = None,
    data_only: bool = False,
    progress: Callable[[int], object] | None = None,
) -> dict[str, Any]:
    """
    Creates a full backup archive of a Virtual Machine:
    1. Loads VM config from vms.json.
    2. Identifies vm_dir and primary/secondary virtual disk files.
    3. Archives configuration and disk images into a compressed tar.gz archive.
    4. Registers record in persistent backup ledger.
    """
    vms_file = os.path.join(DATA_DIR, "vms.json")
    vms_list = read_json(vms_file, default=[])
    target_vm = next((v for v in vms_list if v.get("id") == vm_id), None)
    if not target_vm:
        raise ValueError(f"Virtual Machine with ID '{vm_id}' not found.")

    raw_name = target_vm.get("name", "vm")
    vname = custom_name or raw_name
    vm_dir = target_vm.get("vm_dir") or os.path.join(pool_places.vms_root(DATA_DIR), vm_id)

    backup_dir = get_vm_backup_dir(vname, folders_bytes([vm_dir]))
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_id = f"vbk_{vname}_{uuid.uuid4().hex[:8]}"
    archive_filename = f"{vname}_{reason}_{ts}.tar.gz"
    archive_filepath = os.path.join(backup_dir, archive_filename)

    state = _pause_vm(vm_id)  # a running VM is paused while its disks are copied (REL-20)
    manifest: dict[str, Any] = {
        "consistency": "stopped" if state == "stopped" else "paused",
        "backup_id": backup_id,
        "type": "vm",
        "app_name": vname,
        "vm_id": vm_id,
        "vm_name": raw_name,
        "reason": reason,
        "created_at": time.time(),
        "created_at_iso": time.strftime("%Y-%m-%d %H:%M:%S"),
        "vm_config": target_vm,
        "vm_dir": vm_dir,
    }

    try:
        with tarfile.open(archive_filepath, "w:gz") as tar:
            # 1. Add manifest.json
            manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
            ti = tarfile.TarInfo("manifest.json")
            ti.size = len(manifest_bytes)
            ti.mtime = int(time.time())
            tar.addfile(ti, io.BytesIO(manifest_bytes))

            # 2. Add vm_config.json
            cfg_bytes = json.dumps(target_vm, indent=2).encode("utf-8")
            ti_cfg = tarfile.TarInfo("vm_config.json")
            ti_cfg.size = len(cfg_bytes)
            ti_cfg.mtime = int(time.time())
            tar.addfile(ti_cfg, io.BytesIO(cfg_bytes))

            # 3. Add VM directory files (skip live sockets and pid files)
            if os.path.exists(vm_dir):
                for root, _, files in os.walk(vm_dir):
                    for file in files:
                        if file.endswith((".pid", ".sock", ".log")):
                            continue
                        full_path = os.path.join(root, file)
                        rel_path = os.path.relpath(full_path, vm_dir)
                        arcname = f"vm_data/{rel_path}"
                        tar.add(full_path, arcname=arcname, recursive=False)

        size_bytes = os.path.getsize(archive_filepath)
        record: dict[str, Any] = {
            "id": backup_id,
            "type": "vm",
            "app_name": vname,
            "vm_id": vm_id,
            "vm_name": raw_name,
            "reason": reason,
            "filename": archive_filename,
            "filepath": archive_filepath,
            "size_bytes": size_bytes,
            "size_formatted": _format_bytes(size_bytes),
            "created_at": time.time(),
            "created_at_iso": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        save_app_backup_record(record)
        logger.info("[VM Backup] Created VM backup '%s' (%s) for %s", backup_id, record["size_formatted"], vname)
        return record
    except Exception as e:
        if os.path.exists(archive_filepath):
            try:
                os.remove(archive_filepath)
            except Exception:
                ignored("backend.services.app_backup.create_vm_backup")
        logger.error("[VM Backup] Failed to create backup for %s: %s", vname, e)
        raise
    finally:
        if state == "paused_for_backup":
            _resume_vm(vm_id)


def list_vm_backups(vm_id_or_name: str | None = None) -> list[dict[str, Any]]:
    """Lists saved VM archives, optionally filtered by VM ID or name."""
    registry = get_app_backups_registry()
    vm_records = [r for r in registry if r.get("type") == "vm"]
    if vm_id_or_name:
        needle = vm_id_or_name.strip().lower()
        vm_records = [
            r
            for r in vm_records
            if needle in (r.get("vm_id") or "").lower()
            or needle in (r.get("vm_name") or "").lower()
            or needle in (r.get("app_name") or "").lower()
        ]
    return vm_records


def _checked_vm_restore(vm_config: dict[str, Any], record: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    """The VM id, folder and settings a restore may write. The archive is data, not instructions:
    the folder is always the VM's own one under DATA_DIR/vms, and the settings get the same
    checks as creating a VM."""
    from fastapi import HTTPException

    from backend.services import vm_store

    vm_id = str(record.get("vm_id") or vm_config.get("id") or "")
    if vm_config.get("id") and record.get("vm_id") and vm_config.get("id") != record.get("vm_id"):
        raise ValueError("This backup archive belongs to a different VM.")
    if not vm_store._VM_ID_RE.fullmatch(vm_id):
        raise ValueError("The backup has an invalid VM id.")
    vm_dir = os.path.join(pool_places.vms_root(DATA_DIR), vm_id)
    cfg = dict(vm_config)
    if cfg:
        cfg["id"] = vm_id
        if "vm_dir" in cfg:
            cfg["vm_dir"] = vm_dir
        problem = vm_store._primary_disk_problem(cfg, cfg.get("disk_path") or os.path.join(vm_dir, "disk.qcow2"))
        if problem:
            raise ValueError(f"Backup settings refused: {problem}")
        try:
            vm_store._validate_vm_inputs(cfg.get("secondary_disks"), cfg.get("iso_path"), cfg.get("host_shares"))
        except HTTPException as e:
            raise ValueError(f"Backup settings refused: {e.detail}") from e
    return vm_id, vm_dir, cfg


def _inside(path: str, folder: str) -> bool:
    real, root = os.path.realpath(path), os.path.realpath(folder)
    return real.startswith(root.rstrip(os.sep) + os.sep)


class VmIsRunning(Exception):
    """A backup is not restored over a machine that runs or is paused (SET-14, VMs 13)."""


def _copy_member(tar: tarfile.TarFile, member: tarfile.TarInfo, dest_path: str) -> None:
    """Writes one archive file in pieces into a temporary file, then puts it in place: a disk image
    was read into memory whole, and a failure left a half-written disk behind (SET-14, VMs 13)."""
    src = tar.extractfile(member)
    if src is None:
        return
    tmp = f"{dest_path}.restoring"
    try:
        with open(tmp, "wb") as out_f:
            shutil.copyfileobj(src, out_f, 4 * 1024 * 1024)
        os.replace(tmp, dest_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def restore_vm_backup(backup_id: str) -> dict[str, Any]:
    """
    Restores a VM configuration and disk files from a backup archive.
    """
    registry = get_app_backups_registry()
    record = next((r for r in registry if r.get("id") == backup_id and r.get("type") == "vm"), None)
    if not record:
        raise ValueError(f"VM backup record '{backup_id}' not found.")

    filepath = record.get("filepath", "")
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Backup archive file '{filepath}' no longer exists on host disk.")

    with tarfile.open(filepath, "r:gz") as tar:
        manifest_member = next((m for m in tar.getmembers() if m.name == "manifest.json"), None)
        if not manifest_member:
            raise ValueError("Invalid VM backup archive: manifest.json missing.")
        f = tar.extractfile(manifest_member)
        manifest = json.loads(f.read().decode("utf-8")) if f else {}

        vm_id, vm_dir, vm_config = _checked_vm_restore(manifest.get("vm_config") or {}, record)
        from backend.services.vm_qemu import is_machine_running

        if is_machine_running(vm_id):
            raise VmIsRunning(vm_id)
        os.makedirs(vm_dir, exist_ok=True)

        for member in tar.getmembers():
            if not is_safe_tar_member(member, vm_dir):
                logger.warning(f"[VM Restore] Skipping unsafe tar member: {member.name}")
                continue
            if member.name.startswith("vm_data/"):
                sub_name = member.name[len("vm_data/") :]
                dest_path = os.path.join(vm_dir, sub_name)
                # Check the path actually written, not the member name.
                if not member.isfile() or not _inside(dest_path, vm_dir):
                    if member.isfile():
                        logger.warning("[VM Restore] Skipping file outside the VM folder: %s", member.name)
                    continue
                os.makedirs(os.path.dirname(dest_path), exist_ok=True)
                _copy_member(tar, member, dest_path)

    # Ensure VM is in vms.json
    if vm_config:
        vms_file = os.path.join(DATA_DIR, "vms.json")
        vms_list = read_json(vms_file, default=[])
        idx = next((i for i, v in enumerate(vms_list) if v.get("id") == vm_id), None)
        if idx is not None:
            vms_list[idx] = vm_config
        else:
            vms_list.append(vm_config)
        atomic_write_json(vms_file, vms_list)

    return {
        "success": True,
        "backup_id": backup_id,
        "vm_id": vm_id,
        "vm_name": record.get("vm_name"),
        "message": f"Successfully restored VM '{record.get('vm_name')}' from backup.",
    }


def delete_vm_backup(backup_id: str) -> bool:
    """Deletes a VM backup archive from disk and updates registry."""
    record = next((r for r in get_app_backups_registry() if r.get("id") == backup_id and r.get("type") == "vm"), None)
    if not record:
        return False
    filepath = record.get("filepath", "")
    if filepath and os.path.exists(filepath):
        try:
            os.remove(filepath)
        except Exception as e:
            logger.warning(f"[VM Backup] Could not delete archive file {filepath}: {e}")
    remove_app_backup_record(backup_id)
    return True
