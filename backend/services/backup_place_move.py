"""One-time move of VM backups and app archives off the system disk (OS10-APPSVM-2).

Before, a managed host (Kiboto OS) wrote them in the data folder (`vm_backups`, `app_backups`), on
the system disk, because the pool folders the old code looked for are never made there. Backups go
to a pool now (app_backup._pool_backup_base); what was written before is moved there once, as soon
as there is a pool: each backup is copied under a temporary name, put in place in one rename, its
record pointed at the new place, and only then removed from the system disk. One that does not fit
on the pool stays where it is and is tried again at the next start.
"""

import os
import shutil
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json

MOVING = ".moving"  # a backup being copied to the pool, before its one rename into place
KINDS = (("vms", "vm_backups"), ("appdata", "app_backups"))


def _entries(old: str) -> list[tuple[str, str]]:
    """(the app's or machine's folder name, the backup's name) of every backup under `old`."""
    found = []
    for group in sorted(os.listdir(old)):
        folder = os.path.join(old, group)
        if os.path.isdir(folder) and not os.path.islink(folder):
            found += [(group, n) for n in sorted(os.listdir(folder)) if not n.endswith(MOVING)]
    return found


def _copy(src: str, dest: str) -> None:
    """src copied to dest through a temporary name: dest is there whole or not at all."""
    tmp = dest + MOVING
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    elif os.path.lexists(tmp):
        os.remove(tmp)
    if os.path.isdir(src):
        shutil.copytree(src, tmp, symlinks=True)
    else:
        shutil.copy2(src, tmp)
    os.rename(tmp, dest)


def _repoint(moves: dict[str, str]) -> None:
    """The records of moved backups name their new place."""
    from backend.services import app_backup

    if not moves:
        return
    with locked_json(app_backup.APP_BACKUPS_REGISTRY_FILE):
        registry = app_backup.get_app_backups_registry()
        changed = False
        for r in registry:
            new = moves.get(os.path.realpath(str(r.get("filepath") or "")))
            if new:
                r["filepath"], changed = new, True
        if changed:
            atomic_write_json(app_backup.APP_BACKUPS_REGISTRY_FILE, registry)


def _remove(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def _move_one(src: str, dest: str) -> bool:
    """One backup moved (copy, record, remove); False when it does not fit on the pool."""
    from backend.services import app_backup

    if not os.path.lexists(dest):  # there already: a move cut off after its rename
        try:
            app_backup.check_backup_room(os.path.dirname(dest), app_backup.folders_bytes([src]))
        except app_backup.NoBackupRoom as e:
            logger.warning("[Backups] %s stays on the system disk for now: %s", src, e)
            return False
        _copy(src, dest)
    _repoint({os.path.realpath(src): dest})
    _remove(src)
    return True


def _move_kind(kind: str, old_name: str) -> list[str]:
    from backend.services import app_backup

    old = os.path.join(DATA_DIR, old_name)
    if not os.path.isdir(old):
        return []
    new = app_backup._pool_backup_base(kind)
    if not new:
        return []
    moved = []
    for group, name in _entries(old):
        os.makedirs(os.path.join(new, group), exist_ok=True)
        if _move_one(os.path.join(old, group, name), os.path.join(new, group, name)):
            moved.append(os.path.join(new, group, name))
    for group in os.listdir(old):  # the emptied folders go; one with a backup that did not fit stays
        folder = os.path.join(old, group)
        if os.path.isdir(folder) and not os.listdir(folder):
            os.rmdir(folder)
    return moved


def move_off_system_disk() -> list[str]:
    """Moves the backups written on a managed host's system disk to the pool; the new paths. Nothing
    elsewhere than a managed host, or before there is a pool."""
    from backend.hardware.pal import system_disk

    if not system_disk.applies() or not system_disk.first_pool():
        return []
    moved: list[str] = []
    for kind, old_name in KINDS:
        try:
            moved += _move_kind(kind, old_name)
        except OSError as e:
            logger.error("[Backups] Could not move the %s off the system disk: %s", old_name, e)
    if moved:
        logger.warning("[Backups] Moved %d backup(s) off the system disk to the pool", len(moved))
    return moved


def start_in_background() -> Any:
    """At start: the move runs in its own thread (a machine's backup can be many GB)."""
    import threading

    t = threading.Thread(target=move_off_system_disk, daemon=True, name="backup-place-move")
    t.start()
    return t
