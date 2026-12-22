"""Off-site "Replace this app" on Kiboto OS (feat-offsite-replace, door3-1).

On Companion the web process is root: an app's folder is replaced from an off-site version by
box_restore_swap (restored whole into a stage inside the folder, the folder's entries swapped for
the stage's, what was there kept). On Kiboto OS the web process is Kiboto's own user and an app's
files belong to whoever its containers run as, so it could neither make the stage in the folder nor
move the app's own entries. There the work is split:

- the web process makes an empty stage right beside the app's folder, in the apps' folder
  (`.kiboto-app-replace-<12 hex>`, its own), and has the existing root operation `offsite.restore`
  put the version's copy of the folder into it, keeping every file's owner and mode (restic writes
  `<stage>/<the folder's path>`); it stops the app's containers itself, as on Companion;
- the root operation `apps.replace_folder` (this module's replace_here) then swaps: what the app's
  folder holds goes into a hidden kept folder inside it (`.kiboto.before-restore-<time>`, Storage's
  kept copies, deletable there through `kept_copies.delete`), the copy's entries take their places,
  and the stage is removed. With swap off it only removes a stage (a restore that failed or was
  stopped).

What the door checks itself, never trusting the web process (ADR 0006): the folder is exactly
`<apps' folder>/<name>` for an apps' folder from the door's own record (apps_place.roots inside the
door), a plain name not starting with a dot, no link, not Kiboto's own install or data folder; the
stage is exactly `<that apps' folder>/.kiboto-app-replace-<12 hex>`. Every step works on folders
held open with O_NOFOLLOW (renameat between held folders, the stage removed through its folder's
fd), so a folder renamed or swapped for a link after the check is refused, never followed. Kiboto's
own entries in the folder (kiboto_entries) are never swapped. Nothing is deleted but the stage.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import time
from typing import Any

from backend.config import logger
from backend.services.dir_fds import current_entries, open_dir_nofollow

STAGE_PREFIX = ".kiboto-app-replace-"
STAGE_RE = re.compile(r"^\.kiboto-app-replace-[0-9a-f]{12}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
KEPT_INFIX = ".before-restore-"  # box_restore_swap's: Storage's kept copies know the name
_DIR = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)


def _apps_root_of(folder: str) -> tuple[str, str]:
    """(the apps' folder, the app's folder's name) for exactly <apps' folder>/<name>, or PermissionError."""
    from backend.services import apps_place

    text = str(folder or "")
    if not os.path.isabs(text) or "\0" in text or os.path.normpath(text) != text.rstrip(os.sep):
        raise PermissionError("That is not an app's own folder.")
    parent, name = os.path.split(os.path.normpath(text))
    if not NAME_RE.match(name):
        raise PermissionError("That is not an app's own folder.")
    root = next((r for r in apps_place.roots() if os.path.realpath(parent) == r and parent == r), "")
    if not root:
        raise PermissionError("Only an app's own folder, right inside the apps' folder, is replaced.")
    return root, name


def _stage_name(stage: str, root: str) -> str:
    parent, name = os.path.split(os.path.normpath(str(stage or "")))
    if parent != root or not STAGE_RE.match(name):
        raise PermissionError("That is not a stage of an app's restore.")
    return name


def checked(folder: str, stage: str) -> tuple[str, str, str]:
    """(apps' folder, app folder's name, stage's name) after the door's own checks."""
    from backend.fsutil import is_protected
    from backend.services.box_restore_swap import kiboto_entries

    root, name = _apps_root_of(folder)
    real = os.path.join(root, name)
    if is_protected(real):
        raise PermissionError("Kiboto itself keeps that folder; it is not replaced.")
    kiboto_entries(real)  # RuntimeError when the folder lies inside Kiboto's own data
    return root, name, _stage_name(stage, root)


def _open_at(dir_fd: int, name: str) -> int:
    """A folder inside a held folder, never through a link."""
    fd = os.open(name, _DIR, dir_fd=dir_fd)
    if not stat.S_ISDIR(os.fstat(fd).st_mode):
        os.close(fd)
        raise PermissionError(f"{name} is not a folder.")
    return fd


def _kept(folder_fd: int) -> tuple[str, int]:
    """A new hidden folder inside the app's folder for what it held: (its name, held open)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(100):
        name = f".kiboto{KEPT_INFIX}{stamp}" + (f"-{n}" if n else "")
        try:
            os.mkdir(name, 0o700, dir_fd=folder_fd)
        except FileExistsError:
            continue
        return name, _open_at(folder_fd, name)
    raise FileExistsError("No free name for the copy of the folder as it was before.")


def _swap(folder_fd: int, copy_fd: int, skip: tuple[str, ...]) -> tuple[str, int]:
    """The copy's entries take the places of the folder's entries of the same names (those the
    backup holds); what was there goes into a kept folder. Undone on a failure. (kept name, moved)."""
    held = sorted(e for e in current_entries(copy_fd) if e not in skip)
    live = [e for e in current_entries(folder_fd) if e in held]
    kept, kept_fd = _kept(folder_fd) if live else ("", -1)
    held = [e for e in held if e != kept]  # a kept folder of the same name in the backup stays in it
    moved: list[str] = []
    placed: list[str] = []
    try:
        for e in live:
            os.rename(e, e, src_dir_fd=folder_fd, dst_dir_fd=kept_fd)
            moved.append(e)
        for e in held:
            os.rename(e, e, src_dir_fd=copy_fd, dst_dir_fd=folder_fd)
            placed.append(e)
    except OSError:
        for e in placed:
            with contextlib.suppress(OSError):
                os.rename(e, e, src_dir_fd=folder_fd, dst_dir_fd=copy_fd)
        for e in moved:
            with contextlib.suppress(OSError):
                os.rename(e, e, src_dir_fd=kept_fd, dst_dir_fd=folder_fd)
        if kept:
            with contextlib.suppress(OSError):
                os.rmdir(kept, dir_fd=folder_fd)  # only when empty again
        raise
    finally:
        if kept_fd >= 0:
            os.close(kept_fd)
    return kept, len(placed)


def _copy_in_stage(stage_fd: int, folder: str) -> int:
    """The version's copy of the folder inside the stage (restic writes the whole path), held open."""
    return open_dir_nofollow(stage_fd, folder.lstrip(os.sep))


def _drop_stage(root_fd: int, name: str) -> None:
    """The stage and what is left in it, through the apps' folder's fd (shutil.rmtree with dir_fd
    never follows a link); a name that is not a folder is left alone."""
    try:
        st = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if stat.S_ISDIR(st.st_mode) and shutil.rmtree.avoids_symlink_attacks:
        shutil.rmtree(name, dir_fd=root_fd)


def replace_here(folder: str, stage: str, swap: bool) -> dict[str, Any]:
    """The root service's operation apps.replace_folder: with `swap`, the app's folder's entries
    replaced by the stage's copy of them (kept inside it), then the stage removed; without, the
    stage removed only. {"kept": the kept folder's path or "", "moved": entries put in place}."""
    from backend.services.box_restore_swap import kiboto_entries

    root, name, stage_name = checked(folder, stage)
    real = os.path.join(root, name)
    root_fd = open_dir_nofollow(root, "")
    try:
        out: dict[str, Any] = {"kept": "", "moved": 0}
        try:
            if swap:
                folder_fd = _open_at(root_fd, name)
                stage_fd = -1
                try:
                    stage_fd = _open_at(root_fd, stage_name)
                    try:
                        copy_fd = _copy_in_stage(stage_fd, real)
                    except OSError as e:
                        said = "The backup's copy of the app's folder is not there; nothing was replaced."
                        raise RuntimeError(said) from e
                    try:
                        kept, moved = _swap(folder_fd, copy_fd, kiboto_entries(real))
                    finally:
                        os.close(copy_fd)
                finally:
                    os.close(folder_fd)
                    if stage_fd >= 0:
                        os.close(stage_fd)
                out = {"kept": os.path.join(real, kept) if kept else "", "moved": moved}
        finally:
            _drop_stage(root_fd, stage_name)
    finally:
        os.close(root_fd)
    if swap:
        logger.warning("[App restore] %s replaced from a backup; what it held is kept in %s", real, out["kept"] or "-")
    return out


# --- the web process's side ---------------------------------------------------------------------
OLD_STAGE_SECS = 12 * 3600  # a stage this old is one a restart cut off (a restore runs 6 hours at most)


def plain_app_folder(folder: str) -> bool:
    """The app's folder is <apps' folder>/<name>, as the root service will check it again."""
    try:
        _apps_root_of(folder)
    except PermissionError:
        return False
    return True


def replace(folder: str, stage: str, swap: bool) -> dict[str, Any]:
    """replace_here in the root service (only where it runs: Kiboto OS)."""
    from backend import door

    try:
        return door.call("apps.replace_folder", folder=folder, stage=stage, swap=swap, timeout=3600)
    except door.DoorError as e:
        raise e.as_error() from None


def drop_stage(folder: str, stage: str) -> None:
    """A stage that was not swapped in, removed by the root service (restic made its files as their
    owners); logged, never raised: the restore's own error is the one to tell."""
    try:
        replace(folder, stage, False)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[App restore] the stage %s could not be removed: %s", stage, e)


def drop_old_stages(folder: str, now: float | None = None) -> list[str]:
    """Stages a restart cut off, left in the apps' folder beside `folder` (older than OLD_STAGE_SECS,
    so never one another app's restore uses now), removed. The stages removed."""
    root = os.path.dirname(os.path.normpath(folder))
    now = time.time() if now is None else now
    old = []
    try:
        with os.scandir(root) as it:
            for entry in it:
                if STAGE_RE.match(entry.name) and entry.is_dir(follow_symlinks=False):
                    if now - entry.stat(follow_symlinks=False).st_mtime > OLD_STAGE_SECS:
                        old.append(entry.path)
    except OSError:
        return []
    for path in old:
        drop_stage(folder, path)
    return old
