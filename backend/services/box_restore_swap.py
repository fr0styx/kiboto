"""The apps' folders of a whole-box restore, replaced rather than overlaid (storage re-audit ST-5).

restic's `--overwrite always` replaces the files a snapshot holds but leaves every other file where
it is. An app that started too early (installed again from the catalog, or brought up by its restart
policy) has written fresh files by then: a database's `-wal` and `-shm` beside the restored
`app.db`, which SQLite replays onto it at the next open. So such a folder is restored whole into a
hidden stage inside it first; then the containers that work in the entries the backup holds (the apps
of the backup) are stopped, and the stage's entries take the place of those entries (folder_swap),
what was there kept in a hidden folder inside it and listed in Storage's kept copies. Apps the backup
does not hold, installed since, keep their folders and keep running (R5-SECSTORE-4); an app that
binds the whole apps' folder (or a folder above it) with write access is stopped for the swap only
and started again right after. Nothing is
deleted. A folder already replaced is noted in the
restore's flag, so a files step that stopped half way and runs again does not replace it twice.
"""

from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import box_restore_flag as flag
from backend.services.box_restore_guard import recovery_step

STAGE_PREFIX = ".kiboto-box-restore-"
KEPT_INFIX = ".before-restore-"
COMPOSE_DIR_LABEL = "com.docker.compose.project.working_dir"


def _inside(path: str, folder: str) -> bool:
    p, f = os.path.normpath(path or ""), os.path.normpath(folder).rstrip("/")
    return bool(path) and (p == f or p.startswith(f + "/"))


def replaced() -> list[str]:
    """The apps' folders this restore has already replaced."""
    return [str(p) for p in flag.read().get("apps_replaced") or []]


def _note_replaced(path: str) -> None:
    data = flag.read()
    if data:
        flag.write({**data, "apps_replaced": sorted({*replaced(), path})})


def _containers() -> list[dict[str, Any]]:
    """The running containers, from Docker; none when Docker does not answer (nothing runs then)."""
    from backend import docker_client

    try:
        status, listed = docker_client.request("GET", "/containers/json")
    except docker_client.DockerUnavailable:
        return []
    return [c for c in listed if isinstance(c, dict)] if status == 200 and isinstance(listed, list) else []


def stop_apps_in(path: str) -> list[str]:
    """Stops every running container whose Compose folder or a bound folder is inside `path`, but
    Kiboto's own. Returns their names. They stay stopped: the restore's apps step starts them."""
    from backend import docker_client
    from backend.services.docker_cleanup import is_self_container

    stopped = []
    for c in _containers():
        cid = str(c.get("Id") or "")
        name = str((c.get("Names") or [""])[0]).lstrip("/")
        if not cid or is_self_container(cid, name):
            continue
        places = [str((c.get("Labels") or {}).get(COMPOSE_DIR_LABEL) or "")]
        places += [str(m.get("Source") or "") for m in c.get("Mounts") or [] if isinstance(m, dict)]
        if not any(_inside(p, path) for p in places if p):
            continue
        try:
            status, _ = docker_client.request("POST", f"/containers/{cid}/stop?t=30", timeout=60)
        except docker_client.DockerUnavailable:
            continue
        if status in (204, 304):
            stopped.append(name or cid[:12])
        elif status != 404:  # 404: it went away by itself
            raise RuntimeError(f"The app {name or cid[:12]} could not be stopped ({status}); nothing was replaced.")
    if stopped:
        logger.warning("[Restore] Stopped before replacing %s: %s", path, ", ".join(stopped))
    return stopped


def _writes_above(c: dict[str, Any], path: str) -> bool:
    """A writable bind of `path` itself or of a folder that holds it (all of appdata, a whole pool):
    such an app writes into every entry being swapped."""
    for m in c.get("Mounts") or []:
        if not isinstance(m, dict) or m.get("RW") is False:
            continue
        src = str(m.get("Source") or "")
        if src and _inside(path, src):
            return True
    return False


def stop_apps_above(path: str) -> list[tuple[str, str]]:
    """Stops every running container, but Kiboto's own, that binds `path` or a folder holding it
    with write access, for the swap only: [(id, name)] to start again after it (start_again). A
    read-only bind is left running: it writes nothing into the entries."""
    from backend import docker_client
    from backend.services.docker_cleanup import is_self_container

    stopped: list[tuple[str, str]] = []
    for c in _containers():
        cid = str(c.get("Id") or "")
        name = str((c.get("Names") or [""])[0]).lstrip("/")
        if not cid or is_self_container(cid, name) or not _writes_above(c, path):
            continue
        try:
            status, _ = docker_client.request("POST", f"/containers/{cid}/stop?t=30", timeout=60)
        except docker_client.DockerUnavailable:
            continue
        if status in (204, 304):
            stopped.append((cid, name or cid[:12]))
        elif status != 404:
            start_again(stopped)
            raise RuntimeError(f"The app {name or cid[:12]} could not be stopped ({status}); nothing was replaced.")
    if stopped:
        logger.warning("[Restore] Stopped while %s is replaced: %s", path, ", ".join(n for _, n in stopped))
    return stopped


def start_again(stopped: list[tuple[str, str]]) -> list[str]:
    """Starts the containers stop_apps_above stopped; the names of those that started."""
    from backend import docker_client

    started = []
    for cid, name in stopped:
        try:
            status, _ = docker_client.request("POST", f"/containers/{cid}/start", timeout=60)
        except docker_client.DockerUnavailable:
            status = 0
        if status in (204, 304):
            started.append(name)
        else:
            logger.warning("[Restore] %s did not start again after the swap (%s)", name, status)
    return started


def _drop_old_stages(path: str) -> None:
    """Stages a restore that stopped half way left in the folder: never swapped in, so only ever an
    unfinished copy of the backup."""
    for name in os.listdir(path):
        full = os.path.join(path, name)
        if name.startswith(STAGE_PREFIX) and os.path.isdir(full) and not os.path.islink(full):
            shutil.rmtree(full, ignore_errors=True)


def kiboto_entries(path: str) -> tuple[str, ...]:
    """The entries of `path` that are or hold Kiboto's own data or install folder (Companion keeps
    them in the apps' folder): never swapped, whatever the backup holds for them. RuntimeError when
    `path` itself is inside them."""
    from backend import config
    from backend.fsutil import protected_dirs

    real = os.path.realpath(path).rstrip("/")
    out = set()
    for g in {os.path.realpath(config.DATA_DIR), *protected_dirs()}:
        if real == g or real.startswith(g.rstrip("/") + "/"):
            raise RuntimeError(f"{path} holds Kiboto's own data; it is not replaced by a restore.")
        if g.startswith(real + "/"):
            out.add(g[len(real) + 1 :].split("/")[0])
    return tuple(sorted(out))


def replace_folder(path: str, restore_into: Callable[[str], Any], origin: str = "box_restore") -> dict[str, Any]:
    """`restore_into(stage)` puts the backup's copy of `path` into a hidden stage inside it; then
    the apps working in the entries the stage holds stop and those entries take their places (by
    renames, what was there kept in a hidden folder inside `path`, never beside it, where it would
    be a new top-level share on Unraid). Every other entry, and Kiboto's own folders, stay as they
    are. A failure before the swap leaves the folder as it was. `origin`: how Storage's kept copies
    name the copy kept (one app's restore: "app_restore"). {kept, stopped, restarted}."""
    # The whole-server job already owns the reservation across all folders.
    # An independent app must not swap its folder while that job is running.
    if origin == "app_restore":
        with recovery_step():
            return _replace_folder(path, restore_into, origin)
    return _replace_folder(path, restore_into, origin)


def _replace_folder(path: str, restore_into: Callable[[str], Any], origin: str) -> dict[str, Any]:
    from backend.services import folder_swap, kept_copies

    os.makedirs(path, exist_ok=True)
    own = kiboto_entries(path)
    _drop_old_stages(path)
    stage = os.path.join(path, STAGE_PREFIX + uuid.uuid4().hex[:12])
    os.mkdir(stage, 0o700)
    try:
        restore_into(stage)
        for name in own:  # the backup's copy of Kiboto's own data: the settings restore's to bring back
            if os.path.lexists(os.path.join(stage, name)):
                shutil.rmtree(os.path.join(stage, name), ignore_errors=True)
        held = tuple(sorted(e for e in os.listdir(stage) if e not in own))
        stopped = [name for e in held for name in stop_apps_in(os.path.join(path, e))]
        above = stop_apps_above(path)  # the apps' folder as a whole: back right after the swap
        try:
            kept = folder_swap.swap_entries(stage, path, KEPT_INFIX, skip=own, only=held, inside=True)
        finally:
            restarted = start_again(above)
    finally:
        shutil.rmtree(stage, ignore_errors=True)  # empty once swapped in; an unfinished copy otherwise
    if origin == "box_restore":
        _note_replaced(path)
    if kept:
        logger.warning("[Restore] What %s held before the restore is kept in %s", path, kept)
        kept_copies.note(kept, origin, os.path.basename(path.rstrip("/")) or path)
    return {"kept": kept, "stopped": stopped, "restarted": restarted}


def with_target(args: list[str], target: str) -> list[str]:
    """restic restore's arguments with another --target (the stage)."""
    out = list(args)
    out[out.index("--target") + 1] = target
    return out
