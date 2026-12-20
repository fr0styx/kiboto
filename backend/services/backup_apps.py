"""Apps and their data in the off-site backups (ADR 0008).

"Apps and their data" is one entry of an off-site backup, next to the shared folders. On a machine
set up for Kiboto it stands for the apps' folder on the first pool (apps_place.py) and the apps'
folder of each pool an administrator picked for new apps (apps_new_place.py), named volumes
included; on a host Kiboto runs on as a container, for the folders of the apps Kiboto manages
(label com.kiboto.managed): the host's own apps are the host's to back up.

Each run also writes a list of the apps (`apps.json`) beside the settings copy: per app its folder,
the Compose file's hash, the images with the digest they ran, and the data folders it uses outside
the backed-up folders. A whole-box restore reads that list to start the apps again
(box_restore_apps.py).

For apps marked "stop while backing up", stop writers before exporting databases
(backup_hooks.py). Restart database containers before the rest of each selected app.

Which apps there are is asked of Docker, never by listing the pools, so the Backup page does not
wake a sleeping drive.
"""

import hashlib
import os
import time
import urllib.parse
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from backend import config, legacy_names
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json, resolve_within
from backend.services import backup_mounts

SETTINGS_FILE = os.path.join(DATA_DIR, "backup_apps.json")
MANIFEST = "apps.json"
MANIFEST_VERSION = 1
_PROJECT = "com.docker.compose.project"
_WORKDIR = "com.docker.compose.project.working_dir"
_SERVICE = "com.docker.compose.service"

Request = Callable[..., tuple[int, Any]]


def _docker() -> Request:
    from backend.services import docker_client

    return docker_client.request


def _root() -> str:
    from backend.services.app_catalog import default_storage_root

    return default_storage_root()


def _roots() -> list[str]:
    """Every place apps were put: Kiboto's own first, then each pool picked for new apps."""
    from backend.services.apps_new_place import app_places

    return app_places(_root())


def _managed_host() -> bool:
    from backend import runtime

    return runtime.managed_host()


def _inside(path: str, roots: list[str]) -> bool:
    p = os.path.normpath(path or "")
    return any(p == os.path.normpath(r) or p.startswith(os.path.normpath(r).rstrip("/") + "/") for r in roots if r)


def _in_storage(path: str) -> bool:
    return resolve_within(path, config.ALLOWED_BROWSE_ROOTS) is not None


def _down() -> tuple[type[Exception], ...]:
    """What a Docker that does not answer raises."""
    from backend.services import docker_client

    return (docker_client.DockerUnavailable, OSError)


def containers(request: Request | None = None) -> list[dict[str, Any]]:
    """Every container Docker knows, or [] when Docker does not answer."""
    return backup_mounts.containers(request or _docker(), all_states=True) or []


def projects(rows: list[dict[str, Any]], root: str | list[str], managed_host: bool) -> dict[str, dict[str, Any]]:
    """The apps among the containers, by Compose project: {name: {folder, containers}}. On Kiboto OS
    an app is a project whose folder is in one of the apps' folders (`root`); elsewhere a project
    Kiboto made."""
    roots = [root] if isinstance(root, str) else list(root)
    found: dict[str, dict[str, Any]] = {}
    for c in rows:
        labels = c.get("Labels") or {}
        name, folder = str(labels.get(_PROJECT) or ""), str(labels.get(_WORKDIR) or "")
        if not name or not folder:
            continue
        mine = _inside(folder, roots) if managed_host else legacy_names.is_managed(labels)
        if mine:
            found.setdefault(name, {"folder": folder, "containers": []})["containers"].append(c)
    return found


def _apps(request: Request | None = None) -> dict[str, dict[str, Any]]:
    return projects(containers(request), _roots(), _managed_host())


def _settings() -> dict[str, Any]:
    data = read_json(SETTINGS_FILE, {}) if os.path.exists(SETTINGS_FILE) else {}
    return data if isinstance(data, dict) else {}


def stop_list() -> list[str]:
    """The apps a person marked "stop while backing up" (off for every app until then)."""
    stop = _settings().get("stop")
    return sorted({str(n) for n in stop}) if isinstance(stop, list) else []


def set_stop(name: str, on: bool) -> list[str]:
    name = (name or "").strip()
    if not name or len(name) > 128 or "/" in name:
        raise ValueError("Pick an app.")
    now = set(stop_list())
    now = now | {name} if on else now - {name}
    atomic_write_json(SETTINGS_FILE, {**_settings(), "stop": sorted(now)})
    return sorted(now)


def summary(request: Request | None = None) -> dict[str, Any]:
    """For the Backup page: the apps there are and which stop while backing up. Asks only Docker."""
    names = sorted(_apps(request))
    return {"count": len(names), "names": names, "stop": [n for n in stop_list() if n in names]}


def folders(request: Request | None = None) -> list[str]:
    """The folders "Apps and their data" stands for on this machine, as they are now."""
    if _managed_host():  # each place apps were put that is here now (a pool that is away has none)
        return [r for r in _roots() if os.path.isdir(r) and _in_storage(r)]
    out = {a["folder"] for a in _apps(request).values()}
    return sorted(p for p in out if os.path.isdir(p) and _in_storage(p))


def paths_for(repo: dict[str, Any], request: Request | None = None) -> list[str]:
    """What one run of a backup copies: its folders, and the apps' folders when it holds the apps."""
    paths = list(repo.get("paths") or [])
    if repo.get("apps"):
        paths += [p for p in folders(request) if not _inside(p, paths)]
    return paths


# ---- the list of apps that rides along with the settings copy ----


def _compose_hash(folder: str) -> str:
    from backend.services.apps_back import compose_file

    path = compose_file(folder)
    if not path:
        return ""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _digest(request: Request, image_id: str, image: str) -> str:
    """The registry digest the container's image came with, or '' for an image built here."""
    from backend.services.image_ref import name_and_tag, split_ref

    if not image_id:
        return ""
    try:
        status, info = request("GET", f"/images/{urllib.parse.quote(image_id, safe=':')}/json")
    except _down():
        return ""
    if status != 200 or not isinstance(info, dict):
        return ""
    want = split_ref(name_and_tag(image))[:2]
    for ref in info.get("RepoDigests") or []:
        name, _, digest = str(ref).partition("@")
        if split_ref(name)[:2] == want and digest:
            return digest
    return ""


def _mounts(
    rows: list[dict[str, Any]], backed_up: list[str], request: Request | None = None
) -> tuple[list[str], list[str], list[str]]:
    """Data folders, folders outside the copy, and named volumes we cannot count as covered."""
    used: set[str] = set()
    outside: set[str] = set()
    volumes: set[str] = set()
    for c in rows:
        for m in c.get("Mounts") or []:
            if m.get("Type") == "volume":
                name = str(m.get("Name") or "")
                folder = backup_mounts.volume_folder(name, request or _docker())
                if folder and backup_mounts.covered_folder(folder, backed_up) and _in_storage(folder):
                    used.add(folder)
                else:
                    volumes.add(name)
            elif m.get("Type") == "bind":
                source = str(m.get("Source") or "")
                if backup_mounts.host_metadata(source):
                    continue
                folder = os.path.normpath(source) if os.path.isabs(source) else ""
                managed = bool(folder and _inside(folder, config.ALLOWED_BROWSE_ROOTS) and _in_storage(folder))
                if managed:
                    used.add(folder)
                if managed and backup_mounts.covered_folder(folder, backed_up):
                    continue
                if managed or m.get("RW") is not False:
                    outside.add(folder or str(m.get("Destination") or "?"))
    return sorted(used), sorted(outside), sorted(volumes - {""})


def _entry(name: str, app: dict[str, Any], backed_up: list[str], request: Request) -> dict[str, Any]:
    rows = app["containers"]
    images, ids_seen = [], set()
    for c in sorted(rows, key=lambda c: str((c.get("Labels") or {}).get(_SERVICE) or "")):
        image = str(c.get("Image") or "")
        if not image or image.startswith("sha256:") or (image, c.get("ImageID")) in ids_seen:
            continue
        ids_seen.add((image, c.get("ImageID")))
        service = str((c.get("Labels") or {}).get(_SERVICE) or "")
        images.append({"service": service, "image": image, "digest": _digest(request, str(c.get("ImageID")), image)})
    used, outside, volumes = _mounts(rows, backed_up, request)
    try:
        compose_hash = _compose_hash(app["folder"])
    except OSError:
        compose_hash = ""
    return {
        "name": name,
        "folder": app["folder"],
        "in_copy": backup_mounts.covered_folder(app["folder"], backed_up),
        "compose_sha256": compose_hash,
        "images": images,
        "folders": used,
        "outside": outside,
        "volumes": volumes,
        "stop_for_backup": name in stop_list(),
    }


def manifest(backed_up: list[str], request: Request | None = None) -> dict[str, Any]:
    """The list of apps for one backup run. Never raises: a run whose list could not be made still
    stores the settings, with an empty list and the reason."""
    request = request or _docker()
    out: dict[str, Any] = {"version": MANIFEST_VERSION, "made": time.time(), "edition": "", "apps": []}
    try:
        out["edition"] = "os" if _managed_host() else "companion"
        out["folder"] = _root()
        out["places"] = _roots()
        rows = backup_mounts.containers(request, all_states=True)
        if rows is None:
            out["error"] = "Docker did not list its containers."
            return out
        found = projects(rows, out["places"], _managed_host())
        out["apps"] = [_entry(n, found[n], backed_up, request) for n in sorted(found)]
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[Backup] The list of apps for this backup could not be made: %s", e)
        out["error"] = str(e)[:300]
    return out


def write_manifest(folder: str, data: dict[str, Any]) -> None:
    atomic_write_json(os.path.join(folder, MANIFEST), data)


def outside_lines(data: dict[str, Any]) -> list[dict[str, Any]]:
    """What the Backup page names as not in this copy: per app, its folders and volumes outside."""
    out = []
    for app in data.get("apps") or []:
        if not app.get("in_copy"):
            continue  # the whole app is out: "Apps and their data" is off for this backup
        if app.get("outside") or app.get("volumes"):
            out.append({"app": app["name"], "folders": app.get("outside") or [], "volumes": app.get("volumes") or []})
    return out


# ---- "stop while backing up" ----


class StopError(RuntimeError):
    """A requested consistent copy could not start."""


def _post(request: Request, path: str) -> int:
    try:
        status, _ = request("POST", path, timeout=120)
    except _down() as e:
        logger.warning("[Backup] Docker did not answer %s: %s", path, e)
        return 0
    return status


def _tell_not_started(name: str) -> None:
    """An app stopped for the copy that did not start again is an alert, not only a log line."""
    from backend.services.notifications import alert_text, send_notification

    try:
        send_notification(
            title=f"{name} did not start after the backup",
            message="It was stopped for its backup and could not start again. Start it under Apps.",
            level="error",
            event_type="container",
            dedup_key=f"backup_start_{name}",
            text=alert_text("app_backup_start", name=name),
        )
    except (OSError, ValueError, RuntimeError):
        logger.warning("[Backup] could not tell that %s did not start", name, exc_info=True)


def _stop_order(paths: list[str], request: Request) -> list[tuple[bool, str, str]]:
    from backend.services.backup_hooks import database_kind

    wanted = set(stop_list())
    if not wanted:
        return []
    rows = backup_mounts.containers(request, all_states=True)
    if rows is None:
        raise StopError("Unable to check which apps to stop. Check Apps and retry the backup.")
    plan = []
    for name, app in projects(rows, _roots(), _managed_host()).items():
        if name not in wanted or not _inside(app["folder"], paths):
            continue
        if not backup_mounts.covered_folder(app["folder"], paths):
            raise StopError("An app folder is linked. Select the original folder and retry the backup.")
        for c in app["containers"]:
            state = str(c.get("State") or "").lower()
            if state == "restarting":
                raise StopError("An app is restarting. Wait for it to finish and retry the backup.")
            if state == "running":
                plan.append((database_kind(c) is not None, name, str(c["Id"])))
    return sorted(plan)


@contextmanager
def stopped_for_backup(
    paths: list[str], request: Request | None = None, *, export: Callable[[], None] | None = None
) -> Iterator[list[str]]:
    """For opt-in apps, stop writers before export and restart database containers first."""
    from backend.services.backup_hooks import COPY_LOCK

    # The per-repository lock does not protect a single app copied to two
    # destinations. Inventory must see the state after the previous restart.
    with COPY_LOCK, _paused(paths, request or _docker(), export) as stopped:
        yield stopped


@contextmanager
def _paused(paths: list[str], request: Request, export: Callable[[], None] | None) -> Iterator[list[str]]:
    plan = _stop_order(paths, request)
    stopped: list[tuple[str, str]] = []
    try:
        for databases in (False, True):
            if databases and export:
                export()
            for is_db, name, cid in plan:
                if is_db != databases:
                    continue
                status = _post(request, f"/containers/{cid}/stop?t=60")
                if status == 204:
                    stopped.append((name, cid))
                elif status != 304:  # another operator already stopped it
                    raise StopError("An app could not be stopped. Check Apps and retry the backup.")
        yield sorted({name for name, _ in stopped})
    finally:
        failed = {
            name for name, cid in reversed(stopped) if _post(request, f"/containers/{cid}/start") not in (204, 304)
        }
        for name in sorted(failed):
            logger.error("[Backup] %s did not start again after the backup; start it under Apps", name)
            _tell_not_started(name)
