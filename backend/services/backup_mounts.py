"""Docker metadata shared by the app archive, off-site inventory and database dumps."""

import os
import urllib.parse
from collections.abc import Callable
from typing import Any

from backend.docker_client import DockerUnavailable

Request = Callable[..., tuple[int, Any]]


def containers(request: Request, *, all_states: bool) -> list[dict[str, Any]] | None:
    """An empty list means Docker answered and there are no matching containers."""
    try:
        status, rows = request("GET", "/containers/json?all=1" if all_states else "/containers/json")
    except (DockerUnavailable, OSError):
        return None
    return rows if status == 200 and isinstance(rows, list) else None


def volume_folder(name: str, request: Request) -> str | None:
    """Only a local volume bound to a folder exposes a backup path. A mount's Source is
    Docker's internal mount point even when the files actually live on a pool.
    None means we couldn't inspect the volume, an empty string means it isn't a folder."""
    if not name:
        return ""
    try:
        status, volume = request("GET", f"/volumes/{urllib.parse.quote(name, safe='')}")
    except (DockerUnavailable, OSError):
        return None
    if status != 200 or not isinstance(volume, dict):
        return None
    if volume.get("Driver", "local") != "local":
        return ""
    opts = volume.get("Options")
    if not isinstance(opts, dict) or not {"bind", "rbind"}.intersection(str(opts.get("o")).split(",")):
        return ""
    path = str(opts.get("device") or "")
    return os.path.normpath(path) if os.path.isabs(path) else ""


def covered_folder(folder: str, paths: list[str]) -> bool:
    """Do not probe a volume on another drive. A symlink into a sibling folder isn't a copy."""
    for path in paths:
        if not path:
            continue
        root = os.path.normpath(path)
        if folder == root or folder.startswith(root.rstrip("/") + "/"):
            if os.path.islink(root):
                continue  # the selected root itself may also be archived as a link
            real_root, real = os.path.realpath(root), os.path.realpath(folder)
            # Restic archives symlinks themselves. An alias below a selected
            # folder is insufficient, even when its target is under that root.
            expected = os.path.normpath(os.path.join(real_root, os.path.relpath(folder, root)))
            if expected == real and (real == real_root or real.startswith(real_root.rstrip("/") + "/")):
                return True
    return False


def host_metadata(path: str) -> bool:
    return path in {"/etc/localtime", "/etc/timezone", "/var/run/docker.sock", "/run/docker.sock"}
