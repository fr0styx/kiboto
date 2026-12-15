"""Before a catalog app is installed: what would stop it, said before anything is pulled.

Port in use (its web port, its other ports), CPU architecture (the image is not built for this
machine), disk (too little free where it keeps its data), memory (less free than it needs) and a
name another app already has. Each problem is {kind, text_key, params} for the page; a check that
can't find out (Docker or the registry not answering) reports nothing rather than guessing.
"""

from __future__ import annotations

import logging
import os
import platform
import shutil
from typing import Any

logger = logging.getLogger(__name__)

MIN_FREE_BYTES = 2 * 1024**3  # an image and the first data need room
DEFAULT_MIN_RAM_MB = 256
# apps that need far more memory than most (their own documentation's minimum)
MIN_RAM_MB: dict[str, int] = {
    "immich": 4096,
    "nextcloud": 1024,
    "office-suite": 2048,
    "frigate": 2048,
    "ollama": 4096,
    "ai-pack": 8192,
    "open-webui": 1024,
    "photoprism": 2048,
    "paperless-ngx": 1024,
    "gitea": 512,
    "forgejo": 512,
    "homeassistant": 1024,
    "minecraft": 2048,
    "languagetool": 1024,
}
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64", "armv7l": "arm"}


def _problem(kind: str, **params: Any) -> dict[str, Any]:
    return {"kind": kind, "text_key": f"apc.pre.{kind}", "params": params}


def host_ports(app: dict[str, Any], form: dict[str, Any]) -> list[tuple[int, str]]:
    """(port, protocol) the install would publish on this machine."""
    if app.get("host_network") or app.get("no_port"):
        return [(int(app["default_port"]), "tcp")] if app.get("host_network") and app.get("default_port") else []
    out: list[tuple[int, str]] = []
    web = form.get("host_port") or app.get("default_port")
    if isinstance(web, int):
        out.append((web, "tcp"))
    for p in app.get("ports") or []:
        host, _, rest = str(p).partition(":")
        proto = rest.split("/", 1)[1] if "/" in rest else "tcp"
        if host.isdigit() and int(host) != app.get("default_port"):
            out.append((int(host), proto))
    return list(dict.fromkeys(out))


def check_ports(app: dict[str, Any], form: dict[str, Any]) -> list[dict[str, Any]]:
    from backend.services.container_mutator import check_port_available_detailed

    found = []
    for port, proto in host_ports(app, form):
        free, by = check_port_available_detailed(port, proto)
        if not free:
            found.append(_problem("port_in_use", port=port, proto=proto, by=by or ""))
    return found


def machine_arch() -> str:
    return _ARCH.get(platform.machine().lower(), platform.machine().lower())


def check_arch(image: str) -> list[dict[str, Any]]:
    """The image's platforms from Docker (it asks the registry); nothing when it can't tell."""
    from backend.services.container_mutator import docker_request
    from backend.services.image_ref import name_and_tag

    ref = name_and_tag(image)
    if not ref:
        return []
    st, dist = docker_request("GET", f"/distribution/{ref}/json", timeout=6.0)
    platforms = (dist or {}).get("Platforms") if st == 200 and isinstance(dist, dict) else None
    archs = {str(p.get("architecture") or "") for p in platforms or [] if isinstance(p, dict)}
    archs.discard("")
    archs.discard("unknown")
    here = machine_arch()
    if archs and here not in archs:
        return [_problem("arch", machine=here, image_archs=", ".join(sorted(archs)))]
    return []


def check_disk(storage_root: str) -> list[dict[str, Any]]:
    """Free space where the app keeps its data (the nearest folder that exists)."""
    path = storage_root or "/"
    while path and not os.path.exists(path):
        path = os.path.dirname(path.rstrip("/")) or "/"
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        return []
    if free < MIN_FREE_BYTES:
        return [_problem("disk", free_bytes=free, need_bytes=MIN_FREE_BYTES, path=storage_root)]
    return []


def available_ram_mb() -> int | None:
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def check_memory(app: dict[str, Any]) -> list[dict[str, Any]]:
    need = int(app.get("min_ram_mb") or MIN_RAM_MB.get(str(app.get("id") or ""), DEFAULT_MIN_RAM_MB))
    have = available_ram_mb()
    if have is not None and have < need:
        return [_problem("memory", free_mb=have, need_mb=need)]
    return []


def check_name(name: str) -> list[dict[str, Any]]:
    """Another container (or app) already has this name."""
    from backend.services.container_mutator import docker_request

    if not name:
        return []
    st, listed = docker_request("GET", "/containers/json?all=1")
    if st != 200 or not isinstance(listed, list):
        return []
    for c in listed:
        names = {str(n).lstrip("/") for n in c.get("Names") or []}
        project = (c.get("Labels") or {}).get("com.docker.compose.project")
        if name in names or name == project:
            return [_problem("name_taken", name=name)]
    return []


def precheck(app_id: str, form: dict[str, Any]) -> dict[str, Any]:
    """{"ok", "problems"} for installing catalog app `app_id` with the install form's values."""
    from backend.services.app_catalog import get_catalog_app
    from backend.services.apps_new_place import for_new_apps

    app = get_catalog_app(app_id)
    if not app:
        raise LookupError(f"No catalog app '{app_id}'.")
    name = str(form.get("container_name") or app.get("app_slug") or app_id)
    problems = [
        *check_name(name),
        *check_ports(app, form),
        *check_arch(str(app.get("image") or "")),
        *check_disk(str(form.get("storage_root") or "") or for_new_apps()),
        *check_memory(app),
    ]
    return {"ok": not problems, "problems": problems}
