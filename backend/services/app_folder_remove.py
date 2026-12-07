"""An app removed without a copy takes its own folder with it (whole_app.remove_app): only
<apps folder>/<app>, through the root service where the web process has no root, never through a
link, never a folder a container still mounts or Kiboto's own data folder. Kept below app_folders_root
and whole_app, which both use it, so neither imports the other."""

from __future__ import annotations

import os
import secrets
import shutil
import stat
from typing import Any

from backend.config import logger
from backend.services.dir_fds import open_dir_nofollow


def apps_roots() -> list[str]:
    from backend.services import apps_place

    return apps_place.roots()


def mounted_folders() -> set[str]:
    """Every folder a container Docker knows mounts: a bind's source, or a volume bound to a folder."""
    from backend.docker_client import docker_request

    st, listed = docker_request("GET", "/containers/json?all=1")
    if st != 200 or not isinstance(listed, list):
        raise RuntimeError("Docker did not list its containers.")
    out: set[str] = set()
    for c in listed:
        st, info = docker_request("GET", f"/containers/{c.get('Id')}/json")
        if st != 200 or not isinstance(info, dict):
            continue
        for m in info.get("Mounts") or []:
            src = str(m.get("Source") or "")
            if m.get("Type") == "volume" and m.get("Name"):
                vst, vol = docker_request("GET", f"/volumes/{m['Name']}")
                opts = (vol or {}).get("Options") or {} if vst == 200 and isinstance(vol, dict) else {}
                src = str(opts.get("device") or "") if "bind" in str(opts.get("o") or "") else ""
            if src:
                out.add(os.path.realpath(src))
    return out


def remove_here(folder: str) -> dict[str, Any]:
    """Root (or the web process where it has root): removes an app's own folder, exactly
    <apps folder>/<app>, when its app was removed without a copy. Never a link (the folder or
    anything in it is not followed), never Kiboto's own data folder, never a folder a container
    Docker knows still mounts. The folder is first moved to a hidden free name beside it (claimed
    atomically), so what is removed is the folder that was checked."""
    from backend.fsutil import is_protected

    name = os.path.basename(os.path.normpath(str(folder or "")))
    parent = os.path.dirname(os.path.normpath(str(folder or "")))
    roots = apps_roots()
    if not os.path.isabs(str(folder or "")) or name in ("", ".", "..") or name.startswith("."):
        raise PermissionError("That is not a folder of an app.")
    root = next((r for r in roots if os.path.realpath(parent) == r), "")
    if not root:
        raise PermissionError("Only an app's own folder, right inside the apps' folder, is removed.")
    real = os.path.join(root, name)
    if is_protected(real) or any(m == real or m.startswith(real + os.sep) for m in mounted_folders()):
        raise PermissionError("Another app or Kiboto itself keeps data in that folder.")
    root_fd = open_dir_nofollow(root, "", create=False)
    try:
        st = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
        if not stat.S_ISDIR(st.st_mode):
            raise PermissionError("That is not a folder of an app.")
        claim = f".{name}.removing-{secrets.token_hex(4)}"
        os.rename(name, claim, src_dir_fd=root_fd, dst_dir_fd=root_fd)
        moved = os.stat(claim, dir_fd=root_fd, follow_symlinks=False)
        if (moved.st_dev, moved.st_ino) != (st.st_dev, st.st_ino) or not stat.S_ISDIR(moved.st_mode):
            os.rename(claim, name, src_dir_fd=root_fd, dst_dir_fd=root_fd)  # swapped meanwhile: put back
            raise PermissionError("The folder changed while it was being removed; it is left as it is.")
        shutil.rmtree(claim, dir_fd=root_fd)  # works on fds and never follows a link inside
    finally:
        os.close(root_fd)
    logger.info("[Apps] Removed the app folder %s", real)
    return {"removed": real}


def remove(folder: str) -> dict[str, Any]:
    """remove_here through the root service where the web process has no root."""
    from backend import door

    return door.via("apps.remove_folder", remove_here, folder=folder)
