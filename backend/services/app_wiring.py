"""Apps that work together: what an app needs or works with, and connecting two installed apps.

Catalog entries carry `wires`: [{"app": catalog id, "role": "needs"|"works_with", "fills": [env
names], "gives": [...]}]. The media family (Sonarr, Radarr, Lidarr, Prowlarr, Bazarr, Seerr with
qBittorrent, Transmission, SABnzbd and Jellyfin) works together; an app's own database or cache,
installed with it, is a "needs" wire with the settings it fills (bundled: it comes with the app).

wire(app, to) connects two installed apps as far as Kiboto can: both join a Docker network of
Kiboto's made for that pair only (kiboto-link-<a>--<b>), so each reaches the other by name and no
third app reaches either through it; the address to use is worked out, and the other app's API key
is read from its own settings file where that file's format is known. What still needs the person
(pasting into the app's own settings page, a password) is returned. Nothing is sent to either app.
Kiboto's own containers (Kiboto, its remote desktop relay, its model servers) are never connected.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any

logger = logging.getLogger(__name__)

KIBOTO_LINKS = "kiboto-links"  # the one network all wired apps shared before each pair had its own
LINK_PREFIX = "kiboto-link-"
MAX_CONFIG_BYTES = 1_000_000
DOWNLOADERS = ("qbittorrent", "transmission", "sabnzbd")
_ARR_GIVES = ["address", "api_key"]
# what each app works with; only the ones in this machine's catalog are kept
_WORKS_WITH: dict[str, tuple[str, ...]] = {
    "sonarr": ("prowlarr", *DOWNLOADERS, "jellyfin", "bazarr", "seerr"),
    "radarr": ("prowlarr", *DOWNLOADERS, "jellyfin", "bazarr", "seerr"),
    "lidarr": ("prowlarr", *DOWNLOADERS, "jellyfin"),
    "readarr": ("prowlarr", *DOWNLOADERS),
    "prowlarr": ("sonarr", "radarr", "lidarr", "readarr", "flaresolverr", *DOWNLOADERS),
    "bazarr": ("sonarr", "radarr"),
    "seerr": ("jellyfin", "sonarr", "radarr"),
    "jellyseerr": ("jellyfin", "sonarr", "radarr"),
    "qbittorrent": ("sonarr", "radarr", "lidarr", "prowlarr"),
    "transmission": ("sonarr", "radarr", "lidarr", "prowlarr"),
    "sabnzbd": ("sonarr", "radarr", "lidarr", "prowlarr"),
    "jellyfin": ("seerr", "sonarr", "radarr"),
}
# where an app keeps its API key: (folder in the container, file, how to read it)
_KEY_FILES: dict[str, tuple[str, str, str]] = {
    "sonarr": ("/config", "config.xml", "xml"),
    "radarr": ("/config", "config.xml", "xml"),
    "lidarr": ("/config", "config.xml", "xml"),
    "readarr": ("/config", "config.xml", "xml"),
    "prowlarr": ("/config", "config.xml", "xml"),
    "sabnzbd": ("/config", "sabnzbd.ini", "ini"),
    "bazarr": ("/config", "config/config.yaml", "bazarr"),
}
_PASSWORD_APPS = ("qbittorrent", "transmission")
_DATABASES = {
    "postgres": "postgres",
    "mariadb": "mariadb",
    "mysql": "mariadb",
    "redis": "redis",
    "valkey": "redis",
    "mongo": "mongo",
}


def _db_kind(image: str) -> str:
    repo = str(image or "").split("@", 1)[0].rsplit("/", 1)[-1].split(":", 1)[0].lower()
    return next((kind for name, kind in _DATABASES.items() if repo.startswith(name)), "")


def _fills(env: dict[str, Any], service: str) -> list[str]:
    """The app's settings that point at its companion `service` (by name as a host)."""
    host = re.compile(rf"(^|[@/]){re.escape(service)}(:|/|$)")
    return sorted(k for k, v in (env or {}).items() if host.search(str(v)) or str(v) == service)


def wires_for(app: dict[str, Any], catalog_ids: set[str]) -> list[dict[str, Any]]:
    """The `wires` of one catalog entry."""
    out: list[dict[str, Any]] = []
    for svc, spec in (app.get("stack_services") or {}).items():
        kind = _db_kind(str(spec.get("image") or "") if isinstance(spec, dict) else "")
        if kind:
            out.append({"app": kind, "role": "needs", "fills": _fills(app.get("env") or {}, svc), "bundled": True})
    for other in _WORKS_WITH.get(str(app.get("id") or ""), ()):
        if other in catalog_ids:
            gives = list(_ARR_GIVES) if other in _KEY_FILES else ["address"]
            out.append({"app": other, "role": "works_with", "fills": [], "gives": gives})
    return out


def with_wires(apps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = {str(a.get("id") or "") for a in apps}
    return [{**app, "wires": wires_for(app, ids)} for app in apps]


# --- connecting two installed apps -----------------------------------------------------------------


def _docker(method: str, path: str, body: Any = None) -> tuple[int, Any]:
    from backend.services.container_mutator import docker_request

    return docker_request(method, path, body=body) if body is not None else docker_request(method, path)


def _container_of(app: str) -> dict[str, Any]:
    """The main container of an app: the one by that name, else the first of that Compose project."""
    st, listed = _docker("GET", "/containers/json?all=1")
    if st != 200 or not isinstance(listed, list):
        raise RuntimeError("Docker did not answer.")
    by_project = []
    for c in listed:
        names = [str(n).lstrip("/") for n in c.get("Names") or []]
        if app in names:
            return c
        if ((c.get("Labels") or {}).get("com.docker.compose.project")) == app:
            by_project.append(c)
    main = [c for c in by_project if not _db_kind(str(c.get("Image") or ""))]
    if main or by_project:
        return (main or by_project)[0]
    raise ValueError(f"No app named '{app}'.")


def catalog_id_of(image: str, catalog: list[dict[str, Any]]) -> str:
    """The catalog entry an installed image came from, by its repository ("" when none)."""
    from backend.services.image_ref import split_ref

    where = split_ref(image)[:2] if image else None
    for entry in catalog:
        if entry.get("image") and split_ref(str(entry["image"]))[:2] == where:
            return str(entry.get("id") or "")
    return ""


def container_port(entry: dict[str, Any], info: dict[str, Any]) -> int | None:
    """The port the app answers on inside its container."""
    default = entry.get("default_port")
    for p in entry.get("ports") or []:
        host, _, inner = str(p).partition(":")
        if inner and host == str(default):
            return int(inner.split("/", 1)[0])
    if isinstance(default, int):
        return default
    exposed = sorted((info.get("Config") or {}).get("ExposedPorts") or {})
    tcp = [int(p.split("/")[0]) for p in exposed if p.endswith("/tcp") and p.split("/")[0].isdigit()]
    return tcp[0] if tcp else None


def _config_folder(info: dict[str, Any], inside: str) -> str:
    for m in info.get("Mounts") or []:
        if m.get("Destination") == inside and m.get("Source"):
            return str(m["Source"])
    return ""


def read_api_key(catalog_id: str, info: dict[str, Any]) -> str:
    """The app's API key from its own settings file, when Kiboto knows where and how ("" if not)."""
    from backend.fsutil import resolve_within

    spec = _KEY_FILES.get(catalog_id)
    folder = _config_folder(info, spec[0]) if spec else ""
    path = resolve_within(os.path.join(folder, spec[1]), folder) if spec and folder else None
    if not spec or not path or not os.path.isfile(path) or os.path.getsize(path) > MAX_CONFIG_BYTES:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError as e:
        logger.info("[Apps] The settings of %s could not be read: %s", catalog_id, e)
        return ""
    return parse_api_key(spec[2], text)


def parse_api_key(kind: str, text: str) -> str:
    patterns = {
        "xml": r"<ApiKey>\s*([A-Za-z0-9]{16,64})\s*</ApiKey>",
        "ini": r"(?m)^\s*api_key\s*=\s*([A-Za-z0-9]{16,64})\s*$",
        "bazarr": r"(?ms)^auth:\s*$.*?^\s+apikey:\s*['\"]?([A-Za-z0-9]{16,64})",
    }
    m = re.search(patterns.get(kind, r"$^"), text)
    return m.group(1) if m else ""


class OwnPart(ValueError):
    """One of the two is Kiboto's own container (HTTP 403)."""


def _names_of(c: dict[str, Any]) -> list[str]:
    return [str(n).lstrip("/") for n in c.get("Names") or []]


def is_kiboto_own(c: dict[str, Any]) -> bool:
    """Kiboto itself or a container Kiboto runs for itself (kiboto-guacd, an RDP relay without a
    password of its own; the model servers; ClamAV): never wired to an app."""
    from backend import legacy_names, product

    labels = c.get("Labels") or {}
    if labels.get("managed-by") == product.CONTAINER:
        return True
    return any(legacy_names.is_app_container(n) or n.lower().startswith("kiboto") for n in _names_of(c))


def pair_network(a: str, b: str) -> str:
    """The network of exactly these two apps, the same whichever was wired to which."""
    import hashlib

    x, y = sorted((a, b))
    name = f"{LINK_PREFIX}{x}--{y}"
    if len(name) <= 63:
        return name
    return LINK_PREFIX + hashlib.sha256(f"{x}\0{y}".encode()).hexdigest()[:20]


def _join_links(mine: dict[str, Any], theirs: dict[str, Any]) -> str:
    """Both apps on a network of their own (made once); "" for an app on the host's network."""
    from backend import product

    if any(((c.get("HostConfig") or {}).get("NetworkMode")) == "host" for c in (mine, theirs)):
        return ""
    net = pair_network((_names_of(mine) or [str(mine.get("Id"))])[0], (_names_of(theirs) or [str(theirs.get("Id"))])[0])
    st, _ = _docker("GET", f"/networks/{net}")
    if st == 404:
        from backend.services.docker_range import with_range

        _docker(
            "POST",
            "/networks/create",
            with_range({"Name": net, "Driver": "bridge", "Labels": product.managed_labels()}, _docker),
        )
    for c in (mine, theirs):
        nets = ((c.get("NetworkSettings") or {}).get("Networks")) or {}
        if net not in nets:
            st, body = _docker("POST", f"/networks/{net}/connect", {"Container": c.get("Id")})
            if st not in (200, 204):
                raise RuntimeError(f"Could not join the apps' network: {body}")
    return net


def _mask(key: str) -> str:
    return f"{key[:4]}{'•' * 8}" if key else ""


def wire(app: str, to: str, show_key: bool = False) -> dict[str, Any]:
    """Connects `app` to `to` as far as Kiboto can; returns what was filled and what still needs
    the person."""
    from backend.services.app_catalog import get_all_catalog_apps

    if app == to:
        raise ValueError("An app can't be connected to itself.")
    mine, theirs = _container_of(app), _container_of(to)
    if is_kiboto_own(mine) or is_kiboto_own(theirs):
        raise OwnPart("Kiboto's own parts can't be connected to an app.")
    catalog = get_all_catalog_apps()
    to_id = catalog_id_of(str(theirs.get("Image") or ""), catalog)
    entry = next((e for e in catalog if e.get("id") == to_id), {})
    network = _join_links(mine, theirs)
    linked = bool(network)
    name = str((theirs.get("Names") or ["/" + to])[0]).lstrip("/")
    port = container_port(entry, theirs) if entry else None
    filled: list[dict[str, Any]] = [{"key": "network", "value": network}] if linked else []
    needs: list[dict[str, Any]] = []
    if linked and port:
        filled.append({"key": "address", "value": f"http://{name}:{port}"})
    else:
        needs.append(_need("address", to))
    key = read_api_key(to_id, theirs) if to_id else ""
    if key:
        filled.append({"key": "api_key", "value": key if show_key else _mask(key), "masked": not show_key})
    elif to_id in _PASSWORD_APPS:
        needs.append(_need("password", to))
    elif to_id not in ("flaresolverr",):
        needs.append(_need("api_key", to))
    needs.append(_need("paste", to, app))
    return {
        "app": app,
        "to": to,
        "to_catalog_id": to_id or None,
        "linked": linked,
        "filled": filled,
        "needs_user": needs,
    }


def _need(key: str, to: str, app: str = "") -> dict[str, Any]:
    return {"key": key, "text_key": f"apc.wire.need_{key}", "params": {"app": app, "to": to}}
