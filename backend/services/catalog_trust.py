"""What the catalog says about where an app comes from and what it may do, before it is installed.

`trust` on every catalog entry: curated (Kiboto's own list, each one installed and tried before it
was added), picks (a Kiboto pick: a community app reviewed by hand, catalog_picks) or community
(a source someone added, a sideloaded file); whether its image is signed
(True or False only from a signature check of the exact digest it installs, kept by
catalog_signature; None: not checked) and whether its maker signs at all (`signer`); the version this catalog installs and, when the last update check found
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


_MODES = (("pid", "PidMode"), ("ipc", "IpcMode"), ("userns_mode", "UsernsMode"), ("uts", "UTSMode"))


def _create_body(entry: dict[str, Any]) -> dict[str, Any]:
    """A container create request for a catalog entry (or one of its services), in the shape the
    elevation check reads (docker_proxy.elevated_reasons)."""
    hc: dict[str, Any] = {"Privileged": bool(entry.get("privileged"))}
    caps = [str(c) for c in entry.get("cap_add") or []]
    if entry.get("kernel_modules"):
        caps.append("SYS_MODULE")  # beside another system the app loads them itself
    hc["CapAdd"] = caps
    hc["NetworkMode"] = "host" if entry.get("host_network") else str(entry.get("network_mode") or "")
    for key, mode in _MODES:
        hc[mode] = str(entry.get(key) or entry.get(f"{key}_mode") or "")
    hc["CgroupnsMode"] = str(entry.get("cgroupns") or entry.get("cgroup") or "")
    hc["SecurityOpt"] = [str(o) for o in entry.get("security_opt") or []]
    hc["Devices"] = [str(d) for d in entry.get("devices") or [] if isinstance(d, str)]
    hc["DeviceCgroupRules"] = list(entry.get("device_cgroup_rules") or [])
    # folders stay with the checks in privileges(): judging a bind reads the path on disk, and listing
    # the catalog must not touch (or wake) a pool
    return {"HostConfig": hc}


def _key_of(reason: str) -> str:
    """Which line of the install page an elevation reason belongs to."""
    if reason == "NetworkMode=host":
        return "host_network"
    if reason.startswith(("bind ", "mount ")):
        return "docker_socket" if reason.endswith(("docker.sock", "containerd.sock", "podman.sock")) else "host_paths"
    if reason.startswith("device ") or reason == "device cgroup rules":
        return "devices"
    if reason == "cap NET_ADMIN":
        return "net_admin"
    return "privileged"  # host namespaces, kernel capabilities, unconfined profiles, cgroups


def _elevated_keys(app: dict[str, Any]) -> set[str]:
    """What the elevation check at apply would ask about, for the app and its companions: the
    page never says less than the check that runs when it is installed."""
    from backend import docker_proxy

    entries = [app, *[s for s in (app.get("stack_services") or {}).values() if isinstance(s, dict)]]
    keys: set[str] = set()
    for entry in entries:
        keys |= {_key_of(r) for r in docker_proxy.elevated_reasons("/containers/create", _create_body(entry))}
    return keys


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
    derived = _elevated_keys(app)
    return [{"key": k, "text_key": f"apc.trust.{k}"} for k in PRIVILEGE_KEYS if found[k] or k in derived]


def _tag(image: str) -> str:
    from backend.services.image_ref import split_ref

    return split_ref(image)[2] if image else ""


def catalog_version(app: dict[str, Any]) -> str:
    """The tag this catalog installs, with the short digest it is pinned to when it ships one."""
    from backend.services.image_ref import pinned, split_ref

    image = str(app.get("image") or "")
    tag = _tag(image)
    digest = split_ref(pinned(image))[3] if app.get("source_id") == "builtin" and image else ""
    if app.get("source_id") == "picks" and image:  # a Kiboto pick: the digest it was reviewed at
        from backend.services import catalog_picks

        digest = catalog_picks.digest_of(str(app.get("id") or ""))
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
    from backend.services import catalog_signature

    kept = catalog_signature.cached(app)  # a check somebody ran for this digest; never a network call
    return {
        "source": {"builtin": "curated", "picks": "picks"}.get(str(app.get("source_id")), "community"),
        "signed": kept["signed"] if kept else None,
        "signature": kept["state"] if kept else None,  # verified, not_signed, mismatch: what the check said
        "signature_digest": (kept.get("digest") or None) if kept else None,  # the image that check was of
        "signer": catalog_signature.signer_of(app) is not None,
        "catalog_version": catalog_version(app),
        "upstream_version": (upstream or {}).get(repo),
        "privileges": privileges(app),
    }


def with_trust(apps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each entry with its `trust` (a community source's old "trust": "community" becomes the record)."""
    from backend.services.docker_updates import get_cached_update_status

    upstream = upstream_versions(get_cached_update_status())
    return [{**app, "trust": trust_of(app, upstream)} for app in apps]
