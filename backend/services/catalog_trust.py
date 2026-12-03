"""What the catalog says about where an app comes from and what it may do, before it is installed.

`trust` on every catalog entry: curated (Kiboto's own list, each one installed and tried before it
was added) or community (a source someone added, a sideloaded file); whether its image is signed
(None: not known here); the version this catalog installs and, when the last update check found
one, the newest upstream; and a plain list of the powers over the machine it asks for.

Only what is on this machine is read: the catalog, its pinned digests and the last update check.
No network call is made while the catalog is listed.
"""

from __future__ import annotations

from typing import Any

PRIVILEGE_KEYS = ("docker_socket", "privileged", "host_network", "net_admin", "devices", "host_paths")


def _volume_texts(app: dict[str, Any]) -> list[str]:
    vols = app.get("volumes") or {}
    items = list(vols.items()) if isinstance(vols, dict) else [(v, v) for v in vols if isinstance(v, str)]
    texts = [f"{k}:{v}" for k, v in items]
    for svc in (app.get("stack_services") or {}).values():
        if isinstance(svc, dict):
            texts.extend(_volume_texts(svc))
    return texts


def _caps(app: dict[str, Any]) -> set[str]:
    caps = {str(c).upper() for c in app.get("cap_add") or []}
    for svc in (app.get("stack_services") or {}).values():
        if isinstance(svc, dict):
            caps |= {str(c).upper() for c in svc.get("cap_add") or []}
    return caps


def privileges(app: dict[str, Any]) -> list[dict[str, str]]:
    """The powers over the machine an app asks for, in a fixed order: [{key, text_key}]."""
    vols = _volume_texts(app)
    caps = _caps(app)
    found = {
        "docker_socket": any("docker.sock" in v for v in vols),
        "privileged": bool(app.get("privileged")) or "SYS_ADMIN" in caps or "ALL" in caps,
        "host_network": bool(app.get("host_network")) or app.get("network_mode") == "host",
        "net_admin": bool({"NET_ADMIN", "NET_RAW"} & caps),
        "devices": bool(app.get("devices")),
        # a folder of the machine itself, not one under the app's own folder
        "host_paths": any(v.split(":", 1)[0].startswith("/") and "docker.sock" not in v for v in vols),
    }
    return [{"key": k, "text_key": f"apc.trust.{k}"} for k in PRIVILEGE_KEYS if found[k]]


def _tag(image: str) -> str:
    from backend.services.image_ref import split_ref

    return split_ref(image)[2] if image else ""


def catalog_version(app: dict[str, Any]) -> str:
    """The tag this catalog installs, with the short digest it is pinned to when it ships one."""
    from backend.services.image_ref import pinned, split_ref

    image = str(app.get("image") or "")
    tag = _tag(image)
    digest = split_ref(pinned(image))[3] if app.get("source_id") == "builtin" and image else ""
    return f"{tag}@{digest.split(':', 1)[-1][:12]}" if digest else tag


def upstream_versions(update_status: dict[str, Any] | None) -> dict[str, str]:
    """From the last update check, by image without tag: the newest version found upstream (its
    tag when it moves to another, else the short digest)."""
    from backend.services.image_ref import name_and_tag

    out: dict[str, str] = {}
    for e in ((update_status or {}).get("containers") or {}).values():
        if not isinstance(e, dict) or not e.get("has_update"):
            continue
        image = name_and_tag(str(e.get("image") or ""))
        info = e.get("update") or {}
        newest = info.get("to_version") or str(info.get("to_digest") or e.get("remote_digest") or "")
        if image and newest:
            out[image.rsplit(":", 1)[0]] = newest.split(":", 1)[-1][:12] if newest.startswith("sha256:") else newest
    return out


def trust_of(app: dict[str, Any], upstream: dict[str, str] | None = None) -> dict[str, Any]:
    from backend.services.image_ref import name_and_tag

    image = name_and_tag(str(app.get("image") or ""))
    repo = image.rsplit(":", 1)[0] if ":" in image.rsplit("/", 1)[-1] else image
    return {
        "source": "curated" if app.get("source_id") == "builtin" else "community",
        "signed": None,  # no signature is checked for catalog images yet: not known
        "catalog_version": catalog_version(app),
        "upstream_version": (upstream or {}).get(repo),
        "privileges": privileges(app),
    }


def with_trust(apps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each entry with its `trust` (a community source's old "trust": "community" becomes the record)."""
    from backend.services.docker_updates import get_cached_update_status

    upstream = upstream_versions(get_cached_update_status())
    return [{**app, "trust": trust_of(app, upstream)} for app in apps]
