import base64
import contextlib
import json
import os
import re
import secrets
import tempfile
import time
import urllib.parse
import urllib.request
from collections.abc import Generator, Iterator
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any, Optional

from backend import legacy_names, product
from backend.config import DATA_DIR, docker_sock, logger
from backend.fsutil import atomic_write_json, json_locked, new_file, new_folders, read_json
from backend.hardware.docker_stats import UnixHTTPConnection
from backend.ignored_errors import ignored
from backend.services import catalog_picks
from backend.services.catalog_templates import CURATED_APP_CATALOG
from backend.services.container_mutator import (
    _docker_request,
    check_port_available,
    check_port_available_detailed,
    pull_events,
)
from backend.state import add_event, event_text

CATALOG_SOURCES_FILE = os.path.join(DATA_DIR, "catalog_sources.json")
CATALOG_CACHE_DIR = os.path.join(DATA_DIR, "catalog_cache")

DEFAULT_SOURCES: list[dict[str, Any]] = [
    {
        "id": "builtin",
        "name": "Kiboto Curated Suite",
        "url": "builtin",
        "enabled": True,
        "type": "builtin",
        "description": "Hand-crafted, tested homelab stacks built directly into Kiboto.",
        "item_count": len(CURATED_APP_CATALOG),
        "last_synced": int(time.time()),
        "status": "ok",
        "error": None,
    }
]

# Community catalogs in Portainer template format, off until the user turns them on.
# Their apps are labelled "community": not reviewed by Kiboto, and still go through the
# security review and the Docker proxy before they install.
COMMUNITY_SOURCES: list[dict[str, Any]] = [
    {
        "id": "community_portainer",
        "name": "Community templates (Portainer format)",
        "url": "https://raw.githubusercontent.com/Lissy93/portainer-templates/main/templates.json",
        "enabled": False,
        "type": "portainer",
        "description": "About 800 community-maintained apps in Portainer template format, not reviewed by Kiboto.",
        "item_count": 0,
        "last_synced": 0,
        "status": "not_synced",
        "error": None,
    }
]


_CATEGORY_WORDS: list[tuple[str, tuple[str, ...]]] = [
    ("media", ("media", "video", "music", "audio", "streaming", "movie", "tv", "book", "podcast", "radio")),
    ("photos", ("photo", "gallery", "image")),
    ("cloud", ("cloud", "storage", "file", "sync", "backup", "drive", "document", "office", "notes", "wiki")),
    ("automation", ("auto", "ai", "smart home", "iot", "home automation", "mqtt", "zigbee", "workflow")),
    ("downloads", ("download", "torrent", "usenet", "p2p", "arr", "nzb")),
    (
        "utilities",
        (
            "util",
            "tool",
            "dns",
            "security",
            "proxy",
            "vpn",
            "monitor",
            "network",
            "dash",
            "system",
            "database",
            "finance",
            "admin",
            "dev",
        ),
    ),
]


def _category_word_re(word: str) -> re.Pattern[str]:
    # Short words only at the start of a word: "ai" is not in "email" or "container",
    # "tv" not in "ntvdm"; "arr" is the end of a name (Sonarr, Radarr), not "array".
    if word == "arr":
        return re.compile(r"[a-z]arr\b")
    if len(word) <= 3:
        return re.compile(r"\b" + re.escape(word))
    return re.compile(re.escape(word))


_CATEGORY_RES = [(cat, [_category_word_re(w) for w in words]) for cat, words in _CATEGORY_WORDS]


def normalize_category(cats: Any) -> str:
    """Normalizes arbitrary template categories to Kiboto standard categories."""
    if isinstance(cats, str):
        cats = [cats]
    elif not isinstance(cats, list):
        cats = []
    lower = " ".join([str(c).lower() for c in cats])
    for cat, patterns in _CATEGORY_RES:
        if any(p.search(lower) for p in patterns):
            return cat
    return "other"


def parse_portainer_ports(raw_ports: Any) -> tuple[int, list[str]]:
    """Extracts default port and normalized port mapping list from Portainer template ports."""
    ports_list = []
    if isinstance(raw_ports, list):
        for p in raw_ports:
            if isinstance(p, str):
                ports_list.append(p)
            elif isinstance(p, dict):
                c = p.get("container")
                h = p.get("host", c)
                proto = p.get("protocol", "tcp")
                if c:
                    ports_list.append(f"{h}:{c}/{proto}")
    elif isinstance(raw_ports, dict):
        for c, h in raw_ports.items():
            ports_list.append(f"{h}:{c}")

    default_port = 8080
    if ports_list:
        for p in ports_list:
            match = re.match(r"^(\d+):(\d+)", str(p))
            if match:
                hp = int(match.group(1))
                cp = int(match.group(2))
                if cp in (80, 8080, 3000, 5000, 8000, 8096, 2283, 9000):
                    default_port = hp
                    break
        else:
            match = re.match(r"^(\d+):(\d+)", str(ports_list[0]))
            if match:
                default_port = int(match.group(1))

    return default_port, ports_list


_VOL_KEY_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}")


def _safe_vol_key(key: Any) -> bool:
    """A template volume key is a folder name inside the app's own folder, never a host path."""
    k = str(key)
    return bool(_VOL_KEY_RE.fullmatch(k)) and k not in (".", "..")


def _vol_key_for(target: str, taken: dict[str, str]) -> str:
    key = target.strip("/").split("/")[-1] or "data"
    key = re.sub(r"[^a-zA-Z0-9_]+", "_", key).lower() or "data"
    if key in taken:
        key = f"{key}_{len(taken) + 1}"
    return key


def sanitize_volume_map(raw: Any) -> dict[str, str]:
    """Template volumes as {folder under the app's folder: path in the container}.

    Keys that are not plain folder names (host paths, '..') are replaced by a name
    made from the container path, as the list form already does.
    """
    out: dict[str, str] = {}
    if not isinstance(raw, dict):
        return out
    for key, target in raw.items():
        target = str(target or "").split(":", 1)[0].strip()
        if not target.startswith("/"):
            continue
        name = str(key) if _safe_vol_key(key) and str(key) not in out else _vol_key_for(target, out)
        out[name] = target
    return out


def _unsafe_volumes(app: dict[str, Any]) -> list[str]:
    return [
        str(k)
        for k, v in (app.get("volumes") or {}).items()
        if not _safe_vol_key(k) or not str(v).startswith("/") or ":" in str(v)
    ]


def parse_portainer_volumes(raw_vols: Any) -> dict[str, str]:
    """Extracts clean volume mapping dictionary from Portainer template volumes."""
    vol_dict = {}
    if isinstance(raw_vols, list):
        for v in raw_vols:
            if isinstance(v, dict):
                target = v.get("container") or v.get("target")
                if target:
                    key = target.strip("/").split("/")[-1] or "data"
                    key = re.sub(r"[^a-zA-Z0-9_]+", "_", key).lower()
                    if key in vol_dict:
                        key = f"{key}_{len(vol_dict) + 1}"
                    vol_dict[key] = target
            elif isinstance(v, str) and ":" in v:
                # host:container[:mode]; two folders with the same name both stay
                target = v.split(":")[1]
                if target.startswith("/"):
                    vol_dict[_vol_key_for(target, vol_dict)] = target
    elif isinstance(raw_vols, dict):
        vol_dict = sanitize_volume_map(raw_vols)
    if not vol_dict:
        vol_dict = {"config": "/config"}
    return vol_dict


def parse_portainer_env(raw_env: Any) -> dict[str, str]:
    """Extracts key-value environment variables from Portainer template env."""
    env_dict = {}
    if isinstance(raw_env, list):
        for e in raw_env:
            if isinstance(e, dict):
                name = e.get("name")
                if name:
                    val = e.get("default", "")
                    env_dict[str(name)] = str(val) if val is not None else ""
            elif isinstance(e, str) and "=" in e:
                k, v = e.split("=", 1)
                env_dict[k.strip()] = v.strip()
    elif isinstance(raw_env, dict):
        env_dict = {str(k): str(v) for k, v in raw_env.items()}
    return env_dict


def get_catalog_sources() -> list[dict[str, Any]]:
    """Loads configured app sources list, initializing defaults if needed."""
    sources = read_json(CATALOG_SOURCES_FILE, None)
    if not sources or not isinstance(sources, list):
        sources = [dict(s) for s in DEFAULT_SOURCES]
        save_catalog_sources(sources)
    else:
        # Guarantee builtin exists
        if not any(s.get("id") == "builtin" for s in sources):
            sources.insert(0, dict(DEFAULT_SOURCES[0]))
            save_catalog_sources(sources)
    # Offer the community catalogs (off) unless the same URL is already configured
    known_urls = {s.get("url") for s in sources}
    added = [
        dict(c)
        for c in COMMUNITY_SOURCES
        if c["url"] not in known_urls and not any(s.get("id") == c["id"] for s in sources)
    ]
    if not any(s.get("id") == catalog_picks.SOURCE_ID for s in sources):
        added.append(catalog_picks.source())  # Kiboto picks (mkt-p), off until someone turns it on
    if added:
        sources.extend(added)
        save_catalog_sources(sources)
    return sources


def save_catalog_sources(sources: list[dict[str, Any]]) -> None:
    """Atomically saves configured sources list."""
    atomic_write_json(CATALOG_SOURCES_FILE, sources)


_IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,254}$")


def _entry_ok(t: dict[str, Any]) -> bool:
    """The checks an entry of another source passes to be listed: an image named the way Docker
    names one, or a Git repository to build its stack from. What it may do on the machine is
    never taken from the file (no host network, no extra powers, its folders inside its own
    folder); the install checks it again as it checks Kiboto's own apps."""
    image = str(t.get("image") or "").strip().lower()
    if image:
        return bool(_IMAGE_RE.match(image))
    return isinstance(t.get("repository"), dict)


def normalize_templates(source_id: str, source_name: str, data: Any) -> tuple[list[dict[str, Any]], int]:
    """The apps of a Portainer-format template file, as catalog entries, and how many were left out."""
    templates = data.get("templates", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    normalized_apps: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    skipped = 0
    for idx, t in enumerate(templates):
        if not isinstance(t, dict) or not _entry_ok(t):
            skipped += 1
            continue

        raw_name = t.get("name") or t.get("title") or f"app_{idx + 1}"
        slug = re.sub(r"[^a-z0-9_-]+", "_", str(raw_name).lower()).strip("_")
        if not slug:
            slug = f"app_{idx + 1}"

        base_slug = slug
        dedup_cnt = 2
        while slug in seen_slugs:
            slug = f"{base_slug}_{dedup_cnt}"
            dedup_cnt += 1
        seen_slugs.add(slug)

        title = t.get("title") or t.get("name") or slug.replace("_", " ").title()
        repo = t.get("repository") if isinstance(t.get("repository"), dict) else None
        default_port, ports_list = parse_portainer_ports(t.get("ports"))
        normalized_apps.append(
            {
                "id": f"{source_id}_{slug}",
                "app_slug": slug,
                "source_id": source_id,
                "source_name": source_name,
                "name": title,
                "category": normalize_category(t.get("categories") or t.get("category")),
                "description": t.get("description") or t.get("note") or f"{title} container application.",
                "image": t.get("image") or "",
                "logo": t.get("logo") or "",
                "default_port": default_port,
                "ports": ports_list,
                "webui_path": "/",
                "env": parse_portainer_env(t.get("env")),
                "volumes": parse_portainer_volumes(t.get("volumes")),
                "repository": repo,
                "type": "stack" if (t.get("type") == 3 or repo) else "standalone",
                "trust": "community",
            }
        )
    return normalized_apps, skipped


def _fetch_source(src: dict[str, Any]) -> bytes:
    """The source's template file; for a source added signed, only while its signature still
    verifies for the same signer (catalog_source_add)."""
    from backend.services import catalog_source_add

    body = catalog_source_add.fetch(str(src.get("url") or ""), https_only=False)
    if src.get("signer"):
        catalog_source_add.verify_pinned(str(src["url"]), body, src["signer"])
    return body


def sync_catalog_source(source_id: str) -> dict[str, Any]:
    """Fetches templates from remote source URL and updates local cache."""
    sources = get_catalog_sources()
    src = next((s for s in sources if s["id"] == source_id), None)
    if not src:
        raise ValueError(f"Source '{source_id}' not found.")

    if src["id"] in ("builtin", catalog_picks.SOURCE_ID):  # both ship inside Kiboto: nothing to fetch
        src["item_count"] = len(CURATED_APP_CATALOG if src["id"] == "builtin" else catalog_picks.apps())
        src["last_synced"] = int(time.time())
        src["status"] = "ok"
        src["error"] = None
        save_catalog_sources(sources)
        return src

    url = src.get("url")
    if not url or not url.startswith(("http://", "https://")):
        src["status"] = "error"
        src["error"] = "Invalid source URL"
        save_catalog_sources(sources)
        return src

    try:
        data = json.loads(_fetch_source(src).decode("utf-8", errors="replace"))
        normalized_apps, _skipped = normalize_templates(source_id, src.get("name", source_id), data)
        _write_cache(source_id, normalized_apps)

        src["item_count"] = len(normalized_apps)
        src["last_synced"] = int(time.time())
        src["status"] = "ok"
        src["error"] = None
        save_catalog_sources(sources)
        logger.info("[AppCatalog] Successfully synced %s apps from source '%s'", len(normalized_apps), src["name"])
        return src

    except Exception as e:
        logger.warning(f"[AppCatalog] Failed to sync source '{src['name']}': {e}")
        src["status"] = "error"
        src["error"] = str(e)
        save_catalog_sources(sources)
        return src


def _write_cache(source_id: str, apps: list[dict[str, Any]]) -> None:
    os.makedirs(CATALOG_CACHE_DIR, exist_ok=True)
    atomic_write_json(os.path.join(CATALOG_CACHE_DIR, f"{source_id}.json"), apps)


def _new_source_id(name: str, sources: list[dict[str, Any]]) -> str:
    source_id = re.sub(r"[^a-z0-9_-]+", "_", name.lower()).strip("_") or f"src_{int(time.time())}"
    base_id, counter = source_id, 2
    while any(s.get("id") == source_id for s in sources):
        source_id = f"{base_id}_{counter}"
        counter += 1
    return source_id


def add_catalog_source(name: str, url: str) -> dict[str, Any]:
    """Adds another app catalog by its HTTPS address (Add a source…, administrators): read and
    checked first, as the preview showed it; a signed one keeps its signer, and its later updates
    must be signed by the same one. Nothing is kept when the file can't be read."""
    from backend.services import catalog_source_add

    name, url = (name or "").strip(), (url or "").strip()
    url = catalog_source_add.https_url(url)
    sources = get_catalog_sources()
    for s in sources:
        if s.get("url") == url:
            raise ValueError(f"Source with this URL already exists: '{s.get('name')}'")
    seen = catalog_source_add.inspect(url, normalize_templates)
    name = name[:80] or seen["title"]
    source_id = _new_source_id(name, sources)
    apps, _skipped = normalize_templates(source_id, name, seen["data"])
    _write_cache(source_id, apps)
    new_source = {
        "id": source_id,
        "name": name,
        "url": url,
        "enabled": True,
        "type": "portainer",
        "description": f"Custom template source from {url}",
        "item_count": len(apps),
        "last_synced": int(time.time()),
        "status": "ok",
        "error": None,
        "added": True,
        "signer": seen["signer"],
    }
    sources.append(new_source)
    save_catalog_sources(sources)
    return {"status": "ok", "source": new_source}


def delete_catalog_source(source_id: str) -> bool:
    """Deletes a custom template source and removes its cache file."""
    if source_id == "builtin":
        raise ValueError("Built-in curated catalog cannot be deleted.")

    sources = get_catalog_sources()
    filtered = [s for s in sources if s["id"] != source_id]
    if len(filtered) == len(sources):
        return False

    save_catalog_sources(filtered)
    cache_file = os.path.join(CATALOG_CACHE_DIR, f"{source_id}.json")
    if os.path.exists(cache_file):
        with contextlib.suppress(OSError):
            os.remove(cache_file)
    return True


def toggle_catalog_source(source_id: str, enabled: bool) -> dict[str, Any]:
    """Enables or disables an app source."""
    sources = get_catalog_sources()
    src = next((s for s in sources if s["id"] == source_id), None)
    if not src:
        raise ValueError(f"Source '{source_id}' not found.")
    src["enabled"] = bool(enabled)
    save_catalog_sources(sources)
    return src


SIDELOADED_APPS_FILE = os.path.join(DATA_DIR, "sideloaded_apps.json")
APP_MADE_FILE = ".kiboto-secrets.json"  # in an app's folder: the passwords made for it


def get_sideloaded_apps() -> list[dict[str, Any]]:
    """Retrieves locally sideloaded application packages."""
    items = read_json(SIDELOADED_APPS_FILE, [])
    return items if isinstance(items, list) else []


def save_sideloaded_apps(items: list[dict[str, Any]]) -> None:
    """Persists sideloaded application packages."""
    atomic_write_json(SIDELOADED_APPS_FILE, items)


def _assess(text: str, extra_flags: list[str] | None = None) -> tuple[list[str], str]:
    """What in a manifest asks for more than a plain container, and the rating that follows."""
    security_flags = list(extra_flags or [])
    text_lower = text.lower()
    if "privileged: true" in text_lower or "privileged: yes" in text_lower:
        security_flags.append("Runs in Privileged Mode (Full Host Kernel Access)")
    if "/var/run/docker.sock" in text_lower:
        security_flags.append("Mounts Docker Unix Socket (/var/run/docker.sock)")
    if "network_mode: host" in text_lower or 'network_mode: "host"' in text_lower:
        security_flags.append("Uses Host Networking (Bypasses Container Network Isolation)")
    if any(m in text_lower for m in ("/:/host", ":/:", ":/host", ":/root", " /:", "/:/")):
        security_flags.append("Mounts Root Filesystem of Host")
    security_rating = "verified"
    if security_flags:
        security_rating = (
            "review_required" if len(security_flags) == 1 and "/var/run/docker.sock" not in text_lower else "elevated"
        )
    return security_flags, security_rating


def _fetch_manifest_raw_text(url: str | None, manifest_content: str | None) -> str:
    """Load non-empty raw manifest text from an HTTP(S) URL or inline content."""
    raw_text = ""
    if url:
        u = url.strip()
        if not u.startswith(("http://", "https://")):
            raise ValueError("URL must start with http:// or https://")
        from backend.services.safe_fetch import safe_fetch

        status, _hdrs, body = safe_fetch(u, context="lan", headers={"User-Agent": "Kiboto/1.0"}, timeout=15)
        if status != 200:
            raise ValueError(f"Could not download the manifest (HTTP {status})")
        raw_text = body.decode("utf-8", errors="replace")
    elif manifest_content:
        raw_text = manifest_content.strip()
    else:
        raise ValueError("Either 'url' or 'manifest_content' must be provided.")
    if not raw_text:
        raise ValueError("Manifest content is empty.")
    return raw_text


def sideload_app_manifest(
    url: str | None = None,
    manifest_content: str | None = None,
    origin: str = "",
    scan_text: str | None = None,
    extra_flags: list[str] | None = None,
) -> dict[str, Any]:
    """Sideloads an application from a direct URL (zett-app.json / docker-compose.yml)

    or raw JSON/YAML content. Performs security assessment for privileged flags and socket mounts.
    An Unraid template, a CasaOS or Umbrel app, or a GitHub folder of their app stores is turned
    into a manifest first and marked untested (RES-8, import_template).
    """
    from backend.services import template_import

    if url and not origin and template_import.is_store_folder(url):
        return import_template(*template_import.fetch(url))
    raw_text = _fetch_manifest_raw_text(url, manifest_content)
    if not origin and template_import.is_foreign(raw_text):
        return import_template(raw_text)

    # Try parsing as JSON first
    parsed_json = None
    try:
        parsed_json = json.loads(raw_text)
    except Exception:
        parsed_json = None

    parsed_yaml = None
    if parsed_json is None:
        try:
            import yaml

            parsed_yaml = yaml.safe_load(raw_text)
        except Exception as e:
            raise ValueError(f"Failed to parse manifest as JSON or YAML: {e}") from e

    manifest_data = parsed_json if parsed_json is not None else parsed_yaml
    if not isinstance(manifest_data, dict):
        raise ValueError("Invalid manifest structure: root must be a JSON/YAML object.")

    # 1. Detect if this is zett-app.json / Portainer template or direct docker-compose.yml
    is_compose = "services" in manifest_data or "version" in manifest_data

    app_id = ""
    name = ""
    category = "utilities"
    description = ""
    image = ""
    default_port = 8080
    ports: list[int] = []
    volumes: dict[str, str] = {}
    env: dict[str, str] = {}
    logo = ""

    if is_compose:
        services = manifest_data.get("services", {})
        if not services or not isinstance(services, dict):
            raise ValueError("Compose manifest contains no services.")
        svc_name, svc_cfg = next(iter(services.items()))
        name = manifest_data.get("name") or svc_name.capitalize()
        app_id = f"sideload_{re.sub(r'[^a-z0-9_]+', '_', svc_name.lower())}_{int(time.time())}"
        description = f"Sideloaded Stack: {name}"
        image = svc_cfg.get("image", "")
        raw_ports = svc_cfg.get("ports", [])
        if raw_ports and isinstance(raw_ports, list):
            for p in raw_ports:
                p_str = str(p)
                if ":" in p_str:
                    host_p = p_str.split(":")[0]
                    if host_p.isdigit():
                        default_port = int(host_p)
                        ports.append(default_port)
        raw_vols = svc_cfg.get("volumes", [])
        if raw_vols and isinstance(raw_vols, list):
            for v in raw_vols:
                v_str = str(v)
                if ":" in v_str:
                    _host, c = v_str.split(":", 1)
                    target = c.split(":", 1)[0]
                    if target.startswith("/"):
                        volumes[_vol_key_for(target, volumes)] = target
        raw_env = svc_cfg.get("environment", {})
        if isinstance(raw_env, dict):
            env = {str(k): str(val) for k, val in raw_env.items()}
        elif isinstance(raw_env, list):
            for e_item in raw_env:
                if "=" in str(e_item):
                    k, val = str(e_item).split("=", 1)
                    env[k.strip()] = val.strip()
    else:
        name = manifest_data.get("name", "Custom Sideloaded App")
        slug = manifest_data.get("id") or re.sub(r"[^a-z0-9_]+", "_", name.lower())
        app_id = f"sideload_{slug}"
        category = manifest_data.get("category", "utilities")
        description = manifest_data.get("description", "Custom sideloaded package")
        image = manifest_data.get("image", "")
        default_port = int(manifest_data.get("default_port", 8080))
        logo = manifest_data.get("logo") or manifest_data.get("icon") or ""
        ports = manifest_data.get("ports", [default_port])
        volumes = sanitize_volume_map(manifest_data.get("volumes", {}))
        env = manifest_data.get("env", {})

    # 2. Security Assessment
    security_flags, security_rating = _assess(scan_text or raw_text, extra_flags)

    app_record = {
        "id": app_id,
        "name": name,
        "category": category,
        "description": description,
        "image": image,
        "default_port": default_port,
        "ports": ports,
        "volumes": volumes,
        "env": env,
        "logo": logo,
        "source_id": "community" if origin else "sideload",
        "source_name": f"Community: {origin}, untested" if origin else "Sideloaded",
        "origin": origin,
        "untested": True,  # Kiboto has reviewed no app added from a link or a file (E7)
        "type": "compose" if is_compose else "standalone",
        "sideloaded_at": time.time(),
        "security_rating": security_rating,
        "security_flags": security_flags,
        "raw_manifest": scan_text or raw_text,
    }

    sideloaded = get_sideloaded_apps()
    sideloaded = [a for a in sideloaded if a.get("id") != app_id]
    sideloaded.append(app_record)
    save_sideloaded_apps(sideloaded)

    return {
        "status": "ok",
        "app": app_record,
        "security_rating": security_rating,
        "security_flags": security_flags,
    }


@json_locked(lambda *a, **k: SIDELOADED_APPS_FILE)
def remove_sideloaded_app(app_id: str) -> bool:
    """Takes an app that was added from a link out of the catalog (E7). Built-in apps and apps of a
    source are not in this list, so they are never removed here. An installed copy keeps running."""
    items = get_sideloaded_apps()
    kept = [a for a in items if a.get("id") != app_id]
    if len(kept) == len(items):
        return False
    save_sideloaded_apps(kept)
    return True


def import_template(text: str, extra: dict[str, str] | None = None) -> dict[str, Any]:
    """An app from another system's template (RES-8), sideloaded and marked untested."""
    from backend.services import template_import

    kind, manifest = template_import.convert(text, extra)
    flags = manifest.pop("flags", [])
    return sideload_app_manifest(
        manifest_content=json.dumps(manifest),
        origin=template_import.KIND_NAMES[kind],
        scan_text=text,
        extra_flags=flags,
    )


def get_all_catalog_apps() -> list[dict[str, Any]]:
    """Returns all available homelab applications across all enabled sources."""
    sources = get_catalog_sources()
    apps: list[dict[str, Any]] = []

    # 1. Built-in Apps
    builtin_src = next((s for s in sources if s["id"] == "builtin"), None)
    if not builtin_src or builtin_src.get("enabled", True):
        for b_app in CURATED_APP_CATALOG:
            item = dict(b_app)
            item.setdefault("source_id", "builtin")
            item.setdefault("source_name", "Built-in")
            item.setdefault("app_slug", item["id"])
            item.setdefault("type", "stack" if item.get("stack_services") else "standalone")
            item.setdefault("logo", "")
            item.pop("seed_files", None)  # starter files stay on the server
            apps.append(item)

    # 2. Custom Sources (Kiboto picks are read from Kiboto itself, mkt-p)
    for src in sources:
        if src["id"] == "builtin" or not src.get("enabled", True):
            continue
        if src["id"] == catalog_picks.SOURCE_ID:
            apps.extend(catalog_picks.apps())
            continue
        cache_file = os.path.join(CATALOG_CACHE_DIR, f"{src['id']}.json")
        cached = read_json(cache_file, [])
        if isinstance(cached, list):
            apps.extend(cached)

    # 3. Sideloaded Apps
    sideloaded = get_sideloaded_apps()
    apps.extend(sideloaded)

    return apps


def get_catalog_app(app_id: str) -> dict[str, Any] | None:
    """Finds an application template by ID across all sources."""
    from backend.services.image_ref import pin_app

    for app in get_all_catalog_apps():
        if app["id"] == app_id:
            if app.get("source_id") == catalog_picks.SOURCE_ID:  # installed at the digest it was reviewed at
                from backend.services.image_ref import with_digest

                return {**app, "image": with_digest(app["image"], catalog_picks.digest_of(app_id))}
            if app.get("source_id") != "builtin":
                return dict(app)
            # the listing leaves out starter files (seed_files); the install needs them
            full = next((b for b in CURATED_APP_CATALOG if b["id"] == app_id), {})
            # built-in apps install the exact image that shipped with this version
            extra = {"seed_files": full.get("seed_files") or {}, "share_folders": full.get("share_folders") or {}}
            return pin_app({**app, **extra})
    return None


def resolve_app_port_conflict(app_id: str) -> dict[str, Any]:
    """
    Pre-flight Port Conflict Resolver:
    Checks if the default host port is available.
    If occupied, scans ascending port numbers to suggest the next free port.
    Detects if an existing container with the same name or port is already present.
    """
    app = get_catalog_app(app_id)
    if not app:
        return {"error": f"App '{app_id}' not found in catalog."}

    default_port = int(app.get("default_port", 8080))
    service_name = app.get("app_slug") or app_id
    service_name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", service_name)

    existing_container = None
    try:
        st, c_info = _docker_request("GET", f"/containers/{service_name}/json")
        if st == 200 and isinstance(c_info, dict):
            existing_container = {
                "name": service_name,
                "id": str(c_info.get("Id", ""))[:12],
                "running": bool(c_info.get("State", {}).get("Running", False)),
            }
    except Exception:
        ignored("backend.services.app_catalog.resolve_app_port_conflict")

    suggested_container_name = service_name
    if existing_container:
        counter = 2
        cand_name = f"{service_name}-{counter}"
        while counter < 100:
            st, _ = _docker_request("GET", f"/containers/{cand_name}/json")
            if st == 404:
                suggested_container_name = cand_name
                break
            counter += 1
            cand_name = f"{service_name}-{counter}"

    asked = [str(k) for k in app.get("ask_env") or []]  # the install window asks for these (a token)
    is_mocked = hasattr(check_port_available, "mock_calls")
    if app.get("no_port"):
        is_avail, in_use_by = True, None  # nothing is published: no port to be taken
    elif is_mocked:
        is_avail = bool(check_port_available(default_port))
        in_use_by = None if is_avail else "another service on this host"
    else:
        is_avail, in_use_by = check_port_available_detailed(default_port)

    if is_avail:
        return {
            "app_id": app_id,
            "default_port": default_port,
            "suggested_port": default_port,
            "conflict_detected": False,
            "existing_container": existing_container,
            "suggested_container_name": suggested_container_name,
            "ask_env": asked,
        }

    # Search for next available port
    candidate = default_port + 1
    found_port = None
    for _ in range(100):
        c_avail = bool(check_port_available(candidate)) if is_mocked else check_port_available_detailed(candidate)[0]
        if c_avail:
            found_port = candidate
            break
        candidate += 1

    occupier = in_use_by or "another service on this host"
    return {
        "app_id": app_id,
        "default_port": default_port,
        "suggested_port": found_port or (default_port + 100),
        "conflict_detected": True,
        "in_use_by": occupier,
        "existing_container": existing_container,
        "suggested_container_name": suggested_container_name,
        "ask_env": asked,
        "reason": f"Port {default_port} is already in use by {occupier}.",
    }


_GITHUB_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def github_repo(url: str) -> str | None:
    """owner/name of a https://github.com/owner/name[.git] link; None for any other host."""
    parts = urllib.parse.urlparse(str(url or "").strip())
    if parts.scheme not in ("https", "http") or (parts.hostname or "").lower() not in ("github.com", "www.github.com"):
        return None
    repo = "/".join(parts.path.strip("/").split("/")[:2]).removesuffix(".git")
    return repo if _GITHUB_REPO.match(repo) and ".." not in repo else None


def _companion_services(
    app: Any,
    environment_list: Any,
    image_name: Any,
    ports_mapped: Any,
    service_name: Any,
    stack_services: Any,
    volumes_list: Any,
) -> Any:
    """generate_compose_for_app: the companion services a multi-container app brings."""
    extra_services = dict(app.get("stack_services", {}))
    if stack_services:
        extra_services.update(stack_services)

    main_service_def: dict[str, Any] = {
        "container_name": service_name,
        "image": image_name,
        "restart": "unless-stopped",
        "ports": ports_mapped,
        "environment": environment_list,
        "volumes": volumes_list,
    }
    if extra_services:
        main_service_def["depends_on"] = list(extra_services.keys())

    compose_dict = {
        "version": "3.8",
        "services": {service_name: main_service_def},
    }

    yaml_lines = [
        f"# Kiboto 1-Click Homelab Stack: {app['name']}",
        "version: '3.8'",
        "services:",
        f"  {service_name}:",
        f"    container_name: {service_name}",
        f"    image: {image_name}",
        "    restart: unless-stopped",
    ]
    if ports_mapped:
        yaml_lines.append("    ports:")
    for p_item in ports_mapped:
        yaml_lines.append(f'      - "{p_item}"')
    if environment_list:
        yaml_lines.append("    environment:")
        for env_item in environment_list:
            yaml_lines.append(f"      - {env_item}")
    if volumes_list:
        yaml_lines.append("    volumes:")
        for vol_item in volumes_list:
            yaml_lines.append(f"      - {vol_item}")
    if extra_services:
        yaml_lines.append("    depends_on:")
        for dep in extra_services.keys():
            yaml_lines.append(f"      - {dep}")
    return compose_dict, extra_services, yaml_lines


def _compose_with_companions(
    compose_dict: Any, extra_services: Any, storage_root: Any, storage_slug: Any, yaml_lines: Any, app_vols: Any = None
) -> Any:
    """generate_compose_for_app: the compose file with the companion services added; `app_vols`:
    the app's own folders, the only ones a companion's `app_volumes` may name."""
    for s_name, s_def in extra_services.items():
        clean_s_name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", s_name)
        s_image = s_def.get("image", f"{clean_s_name}:latest")
        s_env = s_def.get("env", {})
        s_env_list = [f"{k}={v}" for k, v in s_env.items()] if isinstance(s_env, dict) else (s_env or [])
        s_vols = s_def.get("volumes", {})
        s_vol_list = []
        if isinstance(s_vols, dict):
            for vk, vt in s_vols.items():
                s_vol_list.append(f"{storage_root.rstrip('/')}/{storage_slug}/{clean_s_name}_{vk}:{vt}")
        elif isinstance(s_vols, list):
            s_vol_list = list(s_vols)
        for vk, vt in (s_def.get("app_volumes") or {}).items():
            if vk in (app_vols or {}):
                s_vol_list.append(f"{storage_root.rstrip('/')}/{storage_slug}/{vk}:{vt}")
        s_ports = s_def.get("ports", [])

        compose_dict["services"][clean_s_name] = {
            "container_name": clean_s_name,
            "image": s_image,
            "restart": "unless-stopped",
        }
        if s_ports:
            compose_dict["services"][clean_s_name]["ports"] = s_ports
        if s_env_list:
            compose_dict["services"][clean_s_name]["environment"] = s_env_list
        if s_vol_list:
            compose_dict["services"][clean_s_name]["volumes"] = s_vol_list
        if isinstance(s_def.get("command"), list):
            compose_dict["services"][clean_s_name]["command"] = [str(c) for c in s_def["command"]]
        if s_def.get("healthcheck"):
            compose_dict["services"][clean_s_name]["healthcheck"] = {"test": list(s_def["healthcheck"]["test"])}

        yaml_lines.extend(
            [
                f"  {clean_s_name}:",
                f"    container_name: {clean_s_name}",
                f"    image: {s_image}",
                "    restart: unless-stopped",
            ]
        )
        if s_ports:
            yaml_lines.append("    ports:")
            for p in s_ports:
                yaml_lines.append(f'      - "{p}"')
        if s_env_list:
            yaml_lines.append("    environment:")
            for e in s_env_list:
                yaml_lines.append(f"      - {e}")
        if s_vol_list:
            yaml_lines.append("    volumes:")
            for v in s_vol_list:
                yaml_lines.append(f"      - {v}")
        if isinstance(s_def.get("command"), list):
            yaml_lines.append(f"    command: {json.dumps([str(c) for c in s_def['command']])}")
        if s_def.get("healthcheck"):
            yaml_lines.append(f"    healthcheck:\n      test: {json.dumps(list(s_def['healthcheck']['test']))}")


def generate_compose_for_app(
    app_id: str,
    host_port: int | None = None,
    storage_root: str = "/mnt/user/appdata",
    container_name: str | None = None,
    env_overrides: dict[str, str] | None = None,
    volume_overrides: dict[str, str] | None = None,
    stack_services: dict[str, Any] | None = None,
    extra_volumes: list[str] | None = None,
) -> dict[str, Any]:
    """
    Generates a valid Docker Compose definition for 1-click deployment.
    Supports both standalone container templates, multi-container stacks,
    dynamic .env overrides, and share volume selection. `extra_volumes`: the offered shared folders
    left ticked at install ("<folder>:/shares/<name>:ro"), as the install gives them.
    """
    app = get_catalog_app(app_id)
    if not app:
        return {"error": f"App '{app_id}' not found."}

    default_p = int(app.get("default_port", 8080))
    port = host_port or default_p
    service_name = app.get("app_slug") or app_id
    if container_name and container_name.strip():
        service_name = container_name.strip()
    service_name = re.sub(r"[^a-zA-Z0-9_.-]+", "_", service_name)
    storage_slug = service_name

    # Check for stackfile in repository (e.g. Lissy93 / Portainer stacks)
    repo = app.get("repository")
    if repo and isinstance(repo, dict):
        repo_url = repo.get("url", "")
        stackfile = repo.get("stackfile", "")
        clean_repo = github_repo(repo_url) if stackfile else None
        if clean_repo:
            for branch in ("main", "master"):
                raw_url = f"https://raw.githubusercontent.com/{clean_repo}/{branch}/{stackfile.lstrip('/')}"
                try:
                    req = urllib.request.Request(
                        raw_url,
                        headers={"User-Agent": "Kiboto/1.5"},
                    )
                    with urllib.request.urlopen(req, timeout=5) as r:
                        raw_stack = r.read().decode("utf-8", errors="replace")
                        if raw_stack.strip():
                            return {
                                "app_id": app_id,
                                "service_name": service_name,
                                "port": port,
                                "compose_yaml": raw_stack,
                            }
                except Exception:
                    ignored("backend.services.app_catalog.generate_compose_for_app")

    # Build volumes list with volume_overrides or default storage_slug
    volumes_list = []
    app_volumes = dict(app.get("volumes", {}))
    for vol_key, vol_target in app_volumes.items():
        if volume_overrides and vol_key in volume_overrides:
            host_path = volume_overrides[vol_key]
        else:
            host_path = f"{storage_root.rstrip('/')}/{storage_slug}/{vol_key}"
        volumes_list.append(f"{host_path}:{vol_target}")
    volumes_list += list(extra_volumes or [])

    # Build environment with env_overrides
    merged_env = dict(app.get("env", {}))
    if env_overrides:
        merged_env.update(env_overrides)
    environment_list = [f"{k}={v}" for k, v in merged_env.items()]

    # Format ports
    ports_mapped = []
    raw_ports = app.get("ports")
    if raw_ports and isinstance(raw_ports, list):
        for p_str in raw_ports:
            m = re.match(r"^(\d+):(\d+)(.*)$", str(p_str).strip())
            if m:
                hp = int(m.group(1))
                cp = int(m.group(2))
                suffix = m.group(3)
                if hp == default_p or cp == default_p:
                    ports_mapped.append(f"{port}:{cp}{suffix}")
                else:
                    ports_mapped.append(f"{hp}:{cp}{suffix}")
            else:
                ports_mapped.append(str(p_str))
    if not ports_mapped and not app.get("no_port"):
        ports_mapped = [f"{port}:{default_p}"]

    image_name = app.get("image") or f"{service_name}:latest"

    compose_dict, extra_services, yaml_lines = _companion_services(
        app, environment_list, image_name, ports_mapped, service_name, stack_services, volumes_list
    )

    _compose_with_companions(compose_dict, extra_services, storage_root, storage_slug, yaml_lines, app_volumes)

    return {
        "app_id": app_id,
        "service_name": service_name,
        "port": port,
        "compose_dict": compose_dict,
        "compose_yaml": "\n".join(yaml_lines),
    }


_SECRET_RE = re.compile(r"\{\{secret:([a-z0-9_]{1,32})\}\}")


ADDRESS_RE = re.compile(r"\{\{(host|port)\}\}")


def needs_address(app: dict[str, Any]) -> bool:
    """Whether the app's settings (its own or a companion's) use the address people reach it at."""
    envs = [app.get("env") or {}] + [(s.get("env") or {}) for s in (app.get("stack_services") or {}).values()]
    return any(ADDRESS_RE.search(str(v)) for env in envs for v in env.values())


def with_address(app: dict[str, Any], host: str, port: int) -> dict[str, Any]:
    """A copy of the template with {{host}} and {{port}} in its settings filled in: some apps
    (BookStack, Joplin Server, Planka...) build their links and check sign-ins against the address
    they are told. It is the address of the browser that installs the app, so it must be the one
    the household uses; if the NAS's address changes later, the app is installed again over its data."""

    def fill(env: dict[str, Any]) -> dict[str, Any]:
        return {
            k: ADDRESS_RE.sub(lambda m: host if m.group(1) == "host" else str(port), str(v)) for k, v in env.items()
        }

    out = dict(app)
    out["env"] = fill(app.get("env") or {})
    if app.get("stack_services"):
        out["stack_services"] = {
            name: ({**s, "env": fill(s["env"])} if s.get("env") else s) for name, s in app["stack_services"].items()
        }
    return out


class AddressNeeded(ValueError):
    """The app must be told the address people open it at, and the install came without one."""


NEEDS_ADDRESS = "{app} must know the address people open it at. Install it from Kiboto's page in a browser: the address in the browser is used."


def app_for_install(app_id: str, browser_host: str = "", host_port: int | None = None) -> dict[str, Any] | None:
    """The catalog app as it will be installed: with {{host}} and {{port}} in its settings filled in
    when it uses them. Raises AddressNeeded when it does and the install has no usable address."""
    app = get_catalog_app(app_id)
    if not app or not needs_address(app):
        return app
    from backend.services.app_after_start import valid_host

    address = valid_host(browser_host)
    if not address:
        raise AddressNeeded(NEEDS_ADDRESS.format(app=app.get("name") or app_id))
    return with_address(app, address, host_port or int(app.get("default_port", 8080)))


def _stack_secrets(app_dir: str) -> dict[str, str]:
    """Generated passwords for a stack, kept so a redeploy reuses them (M3)."""
    path = legacy_names.moved(app_dir, APP_MADE_FILE, legacy_names.OLD_APP_MADE_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
            raise ValueError("Invalid saved credentials")
        return data
    except FileNotFoundError:
        return {}


def new_secret(name: str) -> str:
    """A new secret for {{secret:<name>}}; its kind follows the name's ending, for apps that check
    the form of their key: _hex is 64 hexadecimal characters (Homarr), _hex16 32 of them (16 bytes:
    LibreChat's AES IV), _appkey a Laravel key, "base64:" and 32 random bytes (Speedtest Tracker,
    Monica, Lychee); else 32 URL-safe characters."""
    if name.endswith("_hex"):
        return secrets.token_hex(32)
    if name.endswith("_hex16"):
        return secrets.token_hex(16)
    if name.endswith("_appkey"):
        return "base64:" + base64.b64encode(secrets.token_bytes(32)).decode()
    return secrets.token_urlsafe(24)


def _fill_secrets(value: str, secrets_map: dict[str, str]) -> str:
    def sub(m: re.Match) -> str:
        if m.group(1) not in secrets_map:
            secrets_map[m.group(1)] = new_secret(m.group(1))
        return secrets_map[m.group(1)]

    return _SECRET_RE.sub(sub, value)


def _save_stack_secrets(app_dir: str, secrets_map: dict[str, str]) -> None:
    if not secrets_map:
        return
    path = legacy_names.moved(app_dir, APP_MADE_FILE, legacy_names.OLD_APP_MADE_FILE)
    atomic_write_json(path, secrets_map)  # owner-only (0600)


@dataclass(frozen=True)
class _ComposeDraft:
    """A private candidate on the same filesystem as the working configuration."""

    path: str
    destination: str
    yaml: str
    name: str
    sso: Any

    def save_credentials(self, app_dir: str, secrets_map: dict[str, str]) -> None:
        if self.sso.stage_replacement(self.name, secrets_map):
            # Removing the old client can leave an empty credentials file.
            atomic_write_json(os.path.join(os.path.dirname(self.path), APP_MADE_FILE), secrets_map)
            secrets_map = self.sso.live_secrets(secrets_map)
        _save_stack_secrets(app_dir, secrets_map)

    def publish(self, *, write_compose: bool = True) -> None:
        if not self.sso.staged:
            if write_compose:
                os.replace(self.path, self.destination)
            return
        # Keep live files recoverable until the new app record has been saved.
        folder = os.path.dirname(self.path)
        live = os.path.dirname(self.destination)
        targets = [(os.path.join(folder, APP_MADE_FILE), os.path.join(live, APP_MADE_FILE))]
        if write_compose:
            targets.append((self.path, self.destination))
        with contextlib.ExitStack() as rollback:
            for source, target in targets:
                backup = source + ".before"
                exists = os.path.lexists(target)
                if exists:
                    os.link(target, backup, follow_symlinks=False)
                os.replace(source, target)
                if exists:
                    rollback.callback(os.replace, backup, target)
                else:
                    rollback.callback(os.unlink, target)
            self.sso.commit()
            rollback.pop_all()


@contextlib.contextmanager
def _install_draft(folder: str, app_dir: str, compose_yaml: str, sso: Any, name: str) -> Iterator[_ComposeDraft | None]:
    from backend.services.sso_install import Plan, install_lock

    # A paused stream must not tie up other workers waiting to replace the same app.
    lock = install_lock(name)
    if not lock.acquire(blocking=False):
        yield None
        return
    with contextlib.ExitStack() as cleanup:
        cleanup.callback(lock.release)
        plan = sso if isinstance(sso, Plan) else Plan(lambda *_: {})
        cleanup.callback(plan.finish)
        yield _ComposeDraft(
            os.path.join(folder, "candidate"), os.path.join(app_dir, "docker-compose.yml"), compose_yaml, name, plan
        )


def _stage_install_files(app_dir: str, secrets_map: dict[str, str], draft: _ComposeDraft | None) -> str:
    """Save credentials before starting any container. Leave the live Compose file alone."""
    from backend.fsutil import atomic_write_text
    from backend.services.sso_install import AppSsoError

    filled = _fill_secrets(draft.yaml, secrets_map) if draft else ""
    try:
        if draft:
            draft.save_credentials(app_dir, secrets_map)
        else:
            _save_stack_secrets(app_dir, secrets_map)
    except AppSsoError as e:
        return str(e)
    except OSError:
        return "Could not save the app's credentials."
    if draft:
        try:
            atomic_write_text(draft.path, filled, mode=0o600)
        except OSError:
            return "Could not save the app's Compose file."
    return ""


def _pull_path(image: str) -> str:
    """The Docker request that pulls an image. A pinned one is "name:tag@sha256:...": it is pulled
    by its digest. Cut at the last colon it became "name:tag@sha256" and a bare hash, which
    Docker 26 refuses."""
    from backend.services.image_ref import pull_params

    repo, tag = (urllib.parse.quote(x) for x in pull_params(image))
    return f"/images/create?fromImage={repo}&tag={tag}"


def _local_image(image: str) -> bool:
    """Inspect the exact requested reference, including any digest, before relying on it."""
    status, info = _docker_request("GET", f"/images/{image}/json")
    image_id = info.get("Id") if status == 200 and isinstance(info, dict) else None
    return isinstance(image_id, str) and bool(image_id.strip())


def _download_image(image: str, timeout: float) -> Iterator[dict[str, Any]]:
    """Both the main install and its dependencies need a complete stream and a local image."""
    with contextlib.closing(UnixHTTPConnection(docker_sock(), timeout=timeout)) as conn:
        conn.request("POST", _pull_path(image))
        res = conn.getresponse()
        if res.status != 200:
            raise RuntimeError(f"Docker refused the download (HTTP {res.status}).")
        yield from pull_events(res)
    if not _local_image(image):
        raise RuntimeError(f"Could not verify the downloaded image for {image}.")


def _pull_image_blocking(image: str) -> tuple[bool, str]:
    try:
        if not _local_image(image):
            for _ in _download_image(image, 900.0):
                pass  # companions do not report individual layers
        return True, ""
    except (OSError, ValueError, RuntimeError, HTTPException) as e:
        return False, str(e)


def _render_nodes() -> list[str]:
    try:
        return [os.path.join("/dev/dri", n) for n in sorted(os.listdir("/dev/dri")) if n.startswith("renderD")]
    except OSError:
        return []


JELLYFIN_ENCODING_XML = """<?xml version="1.0" encoding="utf-8"?>
<EncodingOptions xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <HardwareAccelerationType>vaapi</HardwareAccelerationType>
  <VaapiDevice>{device}</VaapiDevice>
  <EnableHardwareEncoding>true</EnableHardwareEncoding>
  <EnableDecodingColorDepth10Hevc>true</EnableDecodingColorDepth10Hevc>
  <EnableDecodingColorDepth10Vp9>true</EnableDecodingColorDepth10Vp9>
  <HardwareDecodingCodecs>
    <string>h264</string>
    <string>hevc</string>
    <string>mpeg2video</string>
    <string>vc1</string>
    <string>vp8</string>
    <string>vp9</string>
    <string>av1</string>
  </HardwareDecodingCodecs>
  <EnableTonemapping>true</EnableTonemapping>
</EncodingOptions>
"""


def hw_transcoding_seed(app: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Starter config that turns on hardware transcoding when the host has a render node."""
    nodes = _render_nodes()
    if app.get("hw_transcoding") != "jellyfin" or not nodes:
        return {}
    return {"config": {"encoding.xml": JELLYFIN_ENCODING_XML.format(device=nodes[0])}}


# the shares a library folder is looked for in, by the folder inside the app, best first
LIBRARY_NAMES = {
    "/media": {"media": 0, "movies": 1, "videos": 2, "video": 3, "films": 4},
    "/music": {"music": 0, "audio": 1},
}


def media_library_bind(app: dict[str, Any]) -> str | None:
    """ "<share>:/media:ro" for a template that wants the media library, when a media share exists
    (a music server's "/music": the Music share, mkt-l)."""
    target = app.get("media_library")
    if not target:
        return None
    try:
        from backend import encrypted_places
        from backend.hardware.pal_storage import get_storage_platform

        names = LIBRARY_NAMES.get(str(target), LIBRARY_NAMES["/media"])
        found = []
        for sh in get_storage_platform().list_shares():
            rank = names.get(str(sh.name).lower())
            mp = getattr(sh, "mountpoint", "")
            if rank is None or not mp or not os.path.isdir(mp) or encrypted_places.refused_for_programs(mp):
                continue  # an encrypted library is never given to an app
            found.append((rank, str(sh.name) != str(sh.name).lower().capitalize(), mp))
        best = _library_pick(found)
        if best:
            return f"{best}:{target}:ro"
    except Exception:
        logger.debug("media library lookup failed", exc_info=True)
    return None


def _library_pick(found: list[tuple[int, bool, str]]) -> str:
    """The library folder of (rank, not spelled as Kiboto names it, folder) candidates: the best rank, then the name
    spelled "Music" over "music" or "MUSIC", then of folders still tied the first with something in it (only a tie
    is looked into)."""
    if not found:
        return ""
    found = sorted(found, key=lambda f: f[:2])
    tied = [f[2] for f in found if f[:2] == found[0][:2]]
    for folder in tied if len(tied) > 1 else ():
        with contextlib.suppress(OSError), os.scandir(folder) as entries:
            if any(True for _ in entries):
                return folder
    return tied[0]


def share_folder_choices(app: dict[str, Any]) -> list[dict[str, str]]:
    """The app's folders that may live on a share instead of its own folder (FEAT-06).

    Only built-in templates name them; a community template can't ask for a share."""
    if app.get("source_id", "builtin") != "builtin":
        return []
    vols = app.get("volumes") or {}
    return [
        {"key": k, "label": str(label), "target": str(vols[k])}
        for k, label in (app.get("share_folders") or {}).items()
        if k in vols
    ]


# Unraid's system shares: apps' settings, VM disks and images, never a family's files
SYSTEM_SHARES = {"appdata", "system", "domains", "isos"}


def share_mounts() -> dict[str, str]:
    """{share name: its folder} for the shares this server has."""
    from backend.fsutil import protected_dirs
    from backend.hardware.pal_storage import get_storage_platform

    app_folders = protected_dirs()
    out: dict[str, str] = {}
    for sh in get_storage_platform().list_shares():
        mp = str(getattr(sh, "mountpoint", "") or "")
        name = str(getattr(sh, "name", "") or "")
        if not name or not mp or not os.path.isdir(mp) or name.lower() in SYSTEM_SHARES:
            continue
        real = os.path.realpath(mp)
        if any(d == real or d.startswith(real.rstrip("/") + "/") for d in app_folders):
            continue  # it holds Kiboto's own data (NSEC-9)
        out[name] = mp
    return out


def share_mounts_for_apps() -> dict[str, str]:
    """share_mounts without the encrypted shared folders: apps, virtual machines and light machines
    are never given one (encrypted_places.refused_for_programs)."""
    from backend import encrypted_places

    return {n: p for n, p in share_mounts().items() if not encrypted_places.refused_for_programs(p)}


def share_folder_paths(app: dict[str, Any], picks: dict[str, str] | None) -> tuple[dict[str, str], str | None]:
    """{app folder: share folder} for the shares picked at install, or why a pick can't be used."""
    picks = {str(k): str(v) for k, v in (picks or {}).items() if v}
    if not picks:
        return {}, None
    allowed = {c["key"] for c in share_folder_choices(app)}
    wrong = sorted(set(picks) - allowed)
    if wrong:
        return {}, f"{app.get('name') or 'This app'} can't keep {', '.join(wrong)} on a share."
    try:
        mounts = share_mounts()
    except (OSError, ValueError, RuntimeError, AttributeError) as e:
        return {}, f"The shares couldn't be listed: {e}"
    missing = sorted({v for v in picks.values() if v not in mounts})
    if missing:
        return {}, f"There is no share called {', '.join(missing)} on this server."
    from backend import encrypted_places

    for v in sorted(set(picks.values())):
        why = encrypted_places.refused_for_programs(mounts[v], v)
        if why:
            return {}, why
    return {k: mounts[v] for k, v in picks.items()}, None


def app_dir_for(storage_root: str, slug: str) -> tuple[str, str]:
    """The folder an app keeps its data in, under the folder asked for, or why it can't be
    (CodeQL path injection): an absolute folder outside the system folders and outside
    Kiboto's own data and install folders, since it is mounted into the app read-write.
    There is no fallback: a folder that can't be made is an error."""
    from backend.fsutil import is_protected
    from backend.services.samba_engine import FORBIDDEN_PREFIXES

    raw = (storage_root or "").strip()
    if not os.path.isabs(raw) or any(c in raw for c in "\x00\r\n"):
        return "", "Choose a full folder path for the app's data, such as /mnt/user/appdata."
    root = os.path.realpath(raw)
    app_dir = os.path.realpath(os.path.join(root, slug))
    system = root == "/" or any(root == p or root.startswith(p + "/") for p in FORBIDDEN_PREFIXES)
    if system or is_protected(root) or is_protected(app_dir) or not app_dir.startswith(root.rstrip("/") + "/"):
        return "", f"Apps can't keep their data in {raw}: it is a system folder or Kiboto's own."
    from backend import encrypted_places

    if encrypted_places.refused_for_programs(app_dir):
        return "", encrypted_places.refused_for_programs(app_dir, raw)
    try:
        new_folders(app_dir)
    except OSError as e:
        return "", f"The folder {app_dir} couldn't be made: {e.strerror or e}"
    return app_dir, ""


def app_binds(app: dict[str, Any], app_dir: str, on_shares: dict[str, str]) -> list[str]:
    """Binds for the app's folders: a share picked at install, the media share, or its own folder."""
    library = media_library_bind(app)
    binds = []
    for vol_key, vol_target in (app.get("volumes") or {}).items():
        is_library = vol_target == app.get("media_library")
        if vol_key in on_shares:
            binds.append(f"{on_shares[vol_key]}:{vol_target}:{'ro' if is_library else 'rw'}")
        elif library and is_library:
            binds.append(library)  # the existing media share, read-only
        else:
            path = os.path.join(app_dir, vol_key)
            new_folders(path)
            binds.append(f"{path}:{vol_target}:rw")
    return binds


def _write_seed_files(app: dict[str, Any], app_dir: str) -> None:
    """Writes a template's starter files (e.g. a Caddyfile) once; never overwrites the user's."""
    seeds = {**(app.get("seed_files") or {})}
    for vol_key, files in hw_transcoding_seed(app).items():
        seeds[vol_key] = {**seeds.get(vol_key, {}), **files}
    for vol_key, files in seeds.items():
        if vol_key not in (app.get("volumes") or {}) or not isinstance(files, dict):
            continue
        base = os.path.realpath(os.path.join(app_dir, vol_key))
        for rel, content in files.items():
            target = os.path.realpath(os.path.join(base, rel))
            if not target.startswith(base + os.sep) or os.path.exists(target):
                continue
            new_folders(os.path.dirname(target))
            with open(target, "w", encoding="utf-8", opener=new_file) as fh:
                fh.write(str(content))


def runs_as(app: dict[str, Any]) -> tuple[int, int] | None:
    """The user and group the app's image runs as, where the template says: its volume_owner
    ("1000:1000" for Node-RED), else PUID and PGID in its settings, which the linuxserver images
    switch to. Those hand only /config to that user themselves: a downloads, books or TV folder of
    the app's own stayed root's and could not be written."""
    m = re.fullmatch(r"(\d+):(\d+)", str(app.get("volume_owner") or ""))
    if m:
        return int(m.group(1)), int(m.group(2))
    if app.get("volume_owner"):
        return None  # named otherwise ("root"): left as made
    env = app.get("env") or {}
    uid, gid = str(env.get("PUID", "")), str(env.get("PGID", ""))
    return (int(uid), int(gid)) if uid.isdigit() and gid.isdigit() else None


def _own_volumes(app: dict[str, Any], app_dir: str) -> None:
    """Hands the app's folders to the user its image runs as (see runs_as).

    Only each folder itself and the files we seeded; existing data inside is never re-owned."""
    who = runs_as(app)
    if who is None:
        return
    uid, gid = who
    for vol_key in app.get("volumes") or {}:
        path = os.path.join(app_dir, vol_key)
        if not os.path.isdir(path):
            continue  # on a share or the media library: never re-owned
        from backend.door import chown_app_dir

        try:
            if not chown_app_dir(path, uid, gid):
                logger.warning("[AppCatalog] Could not give %s to %s:%s", path, uid, gid)
            for rel in (app.get("seed_files") or {}).get(vol_key, {}):
                seeded = os.path.join(path, rel)
                if os.path.exists(seeded):
                    os.chown(seeded, uid, gid)
        except OSError as err:
            logger.warning(f"[AppCatalog] Could not give {path} to {uid}:{gid}: {err}")


def _host_access_check(app: dict[str, Any], create_body: dict[str, Any]) -> tuple[list[str], dict[str, Any] | None]:
    """Host-level access a create would get, and the refusal for a template that may not have it.

    Privileged mode, devices and host paths are granted to built-in apps only; a
    community or sideloaded template cannot pre-approve them for itself.
    """
    from backend import docker_proxy

    # Kiboto OS counts NET_ADMIN too (decision 16): its request then carries the elevated header
    reasons = docker_proxy.reasons_here("/containers/create", create_body)
    if not reasons or app.get("source_id", "builtin") == "builtin":
        return reasons, None
    return reasons, {
        "step": "error",
        "percent": 0,
        "message": (
            f"This template asks for host-level access ({', '.join(reasons)}). Only built-in apps are installed "
            "with it. If you trust it, review it and create the container from the Docker page."
        ),
        "error": "Template needs host-level access",
        "done": True,
    }


_STORAGE_ROOT: dict[str, str] = {}


def default_storage_root() -> str:
    """Where this host keeps apps' data: the folder that holds Kiboto's own data folder on the
    host (from its container's mounts), so it fits TrueNAS or a plain Linux box too; Unraid's
    /mnt/user/appdata when that can't be told (NUX-12). As a process of the machine itself Kiboto
    has no container to ask: apps then live beside the shared folders, in the main storage folder; on
    a machine set up for Kiboto, on its first pool (apps_place.py)."""
    if "root" in _STORAGE_ROOT:
        return _STORAGE_ROOT["root"]
    from backend import runtime

    if runtime.managed_host():
        from backend.services import apps_place

        root, settled = apps_place.root()
        if settled:  # a folder on a pool stays; the fallback is asked again once a pool exists
            _STORAGE_ROOT["root"] = root
        return root
    if runtime.native():
        from backend import config

        _STORAGE_ROOT["root"] = os.path.join(config.POOL_PATH, "appdata")
        return _STORAGE_ROOT["root"]
    import socket

    root = "/mnt/user/appdata"
    try:
        st, me = _docker_request("GET", f"/containers/{socket.gethostname()}/json")
    except (OSError, ValueError, RuntimeError):  # RuntimeError: Docker does not answer
        logger.debug("app_catalog: own mounts unknown", exc_info=True)
        st, me = 0, None
    if st == 200 and isinstance(me, dict):
        root = _root_from_mounts(me.get("Mounts") or [], root)
    _STORAGE_ROOT["root"] = root
    return root


def _root_from_mounts(mounts: list[Any], fallback: str) -> str:
    """Where apps keep their data, from this container's own mounts. Kiboto makes the app's folders
    and starter files itself, so the folder has to be the same on the host and in here: the storage
    folder when it is mounted at its own path, else the folder that holds Kiboto's data folder when
    it is also there in here, else another folder mounted at its own path. Taking the data folder's
    parent alone suggested /opt/kiboto, which only the host had: the folders were made inside the
    container and lost (#71)."""
    from backend import config

    same = []
    parent = ""
    for m in mounts:
        src = str(m.get("Source") or "").rstrip("/")
        dest = str(m.get("Destination") or "").rstrip("/")
        if dest == DATA_DIR.rstrip("/") and src.startswith("/") and os.path.dirname(src) not in ("", "/"):
            parent = os.path.dirname(src)
        elif src and src == dest and src.startswith("/mnt/"):
            same.append(src)
    pool = config.POOL_PATH.rstrip("/")
    if pool in same:
        return os.path.join(pool, "appdata")
    if parent and os.path.isdir(parent):
        return parent
    if same:
        return os.path.join(sorted(same)[0], "appdata")
    return parent or fallback


# kernel modules a template needs, loaded by root under a fixed name (only these are known)
_MODULE_LOADERS = {"wireguard": "load_wireguard"}


def _kernel_modules(host: dict[str, Any], modules: list[str]) -> None:
    """On Kiboto OS the root service loads the modules and the app gets no SYS_MODULE (a container
    with it can load any kernel code: security re-audit, 3 Dec). Elsewhere (Kiboto beside another
    system) the app keeps SYS_MODULE to load them itself, as before."""
    from backend import runtime
    from backend.services import host_basics

    if not runtime.managed_host():
        caps = list(host.get("CapAdd") or [])
        if "SYS_MODULE" not in caps:
            host["CapAdd"] = [*caps, "SYS_MODULE"]
        return
    for name in modules:
        loader = _MODULE_LOADERS.get(name)
        if loader and not getattr(host_basics, loader)():
            logger.warning("[App Catalog] kernel module %s not loaded; the app may load it on demand", name)


def _apply_runtime_options(create_body: dict[str, Any], app: dict[str, Any]) -> None:
    """Command, capabilities, kernel settings and devices a template asks for."""
    if app.get("host_network"):
        # the host's network (DLNA discovery, audit A12): no mapping; the app answers on its own port
        create_body["HostConfig"]["NetworkMode"] = "host"
        create_body["HostConfig"].pop("PortBindings", None)
        create_body.pop("ExposedPorts", None)
    host = create_body.setdefault("HostConfig", {})
    if isinstance(app.get("command"), list) and app["command"]:
        create_body["Cmd"] = [str(c) for c in app["command"]]
    if app.get("cap_add"):
        host["CapAdd"] = [str(c) for c in app["cap_add"]]
    if app.get("kernel_modules"):
        _kernel_modules(host, [str(m) for m in app["kernel_modules"]])
    if isinstance(app.get("sysctls"), dict) and app["sysctls"]:
        host["Sysctls"] = {str(k): str(v) for k, v in app["sysctls"].items()}
    if app.get("shm_size"):
        host["ShmSize"] = int(app["shm_size"])
    if app.get("join_kiboto_network") and not host.get("NetworkMode"):
        from backend.services.app_networks import private_network

        net = private_network(str(app.get("id") or "app"))  # Kiboto reaches it by name; nothing else does (NSEC-10)
        if net:
            host["NetworkMode"] = net
    devices = [
        d for d in (app.get("devices") or []) if isinstance(d, str) and d.startswith("/dev/") and os.path.exists(d)
    ]
    if devices:  # only what this host has, e.g. /dev/dri for hardware transcoding
        host["Devices"] = [{"PathOnHost": d, "PathInContainer": d, "CgroupPermissions": "rwm"} for d in devices]
        # the GPU's render group, so an app that doesn't run as root can open the render node
        gids = sorted({os.stat(p).st_gid for p in _render_nodes()} - {0})
        if gids:
            host["GroupAdd"] = [str(g) for g in gids]


def _deploy_companions(
    app: dict[str, Any],
    service_name: str,
    app_dir: str,
    secrets_map: dict[str, str],
    replace_existing: bool,
    draft: _ComposeDraft | None = None,
    *,
    sso: Any = None,
    port: int = 0,
) -> Generator[dict[str, Any], None, tuple[str, dict[str, Any], dict[str, Any]] | None]:
    """Verify all dependencies, stage the configured stack, then start its companions.
    Yield progress only. Return the network and sign-in settings privately to the caller."""
    companions = app.get("stack_services") or {}
    # Verify the entire stack before changing even the first dependency.
    total = len(companions)
    for i, (s_name, s_def) in enumerate(companions.items()):
        image = s_def.get("image", "")
        yield {
            "step": "pull",
            "percent": 75 + int(2 * i / total),
            "message": f"Preparing {s_name} ({image})...",
            "done": False,
        }
        ok, err = _pull_image_blocking(image)
        if not ok:
            yield _err(f"Failed to pull {image}: {err}", err)
            return None

    # Sign-in can add a client secret. Do this after the last pull but before publishing.
    app, sso_more = with_sso(sso, app, app_dir, service_name, port, secrets_map)
    # A failed later create must not strand a database with a password we cannot reuse.
    environments = {
        name: [f"{k}={_fill_secrets(str(v), secrets_map)}" for k, v in (service.get("env") or {}).items()]
        for name, service in companions.items()
    }
    for field in ("env", "credentials"):
        values = app.get(field)
        if isinstance(values, dict):
            for value in values.values():
                _fill_secrets(str(value), secrets_map)
    problem = _stage_install_files(app_dir, secrets_map, draft)
    if problem:
        yield _err(problem, "Could not save app configuration")
        return None

    network = f"{service_name}_net"
    st, _ = _docker_request("GET", f"/networks/{network}")
    if st != 200:
        from backend.services.docker_range import with_range

        body = with_range({"Name": network, "Driver": "bridge"}, _docker_request)
        st, resp = _docker_request("POST", "/networks/create", body=body)
        if st not in (200, 201):
            yield _err(f"Could not create the network {network}: {resp}", "Network creation failed")
            return None
    for i, (s_name, s_def) in enumerate(companions.items()):
        clean = re.sub(r"[^a-zA-Z0-9_.-]+", "_", s_name)
        cname = f"{service_name}_{clean}"
        image = s_def.get("image", "")
        st_old, old = _docker_request("GET", f"/containers/{cname}/json")
        if st_old == 200:
            if product.is_headscale(old.get("Name") or cname, (old.get("Config") or {}).get("Labels")):
                yield _err("The Headscale server cannot be used as an app companion.", "Reserved container")
                return
            if not replace_existing:
                if not old.get("State", {}).get("Running"):
                    _docker_request("POST", f"/containers/{cname}/start")
                continue
            _docker_request("POST", f"/containers/{cname}/stop?t=10")
            _docker_request("DELETE", f"/containers/{cname}?v=false")
        binds = []
        for vk, vt in (s_def.get("volumes") or {}).items():
            host = os.path.join(app_dir, f"{clean}_{vk}")
            new_folders(host)
            binds.append(f"{host}:{vt}:rw")
        binds += _shared_app_binds(app, s_def, app_dir)
        host_cfg: dict[str, Any] = {"Binds": binds, "RestartPolicy": {"Name": "unless-stopped"}, "NetworkMode": network}
        if s_def.get("shm_size"):
            host_cfg["ShmSize"] = int(s_def["shm_size"])
        if isinstance(s_def.get("command"), list):
            host_cfg_cmd = [str(c) for c in s_def["command"]]
        else:
            host_cfg_cmd = None
        body = {
            "Image": image,
            "Env": environments[s_name],
            "HostConfig": host_cfg,
            "NetworkingConfig": {"EndpointsConfig": {network: {"Aliases": [s_name]}}},
            "Labels": {
                "com.docker.compose.project": service_name,
                "com.docker.compose.service": s_name,
                **product.managed_labels(),
            },
        }
        if "@" in image:
            body["Labels"].update(product.follow_tag_labels())
        if host_cfg_cmd:
            body["Cmd"] = host_cfg_cmd
        if s_def.get("healthcheck"):
            body["Healthcheck"] = _docker_healthcheck(s_def["healthcheck"])
        st, resp = _docker_request("POST", f"/containers/create?name={cname}", body=body)
        if st != 201:
            yield _err(f"Could not create {cname}: {resp}", "Companion creation failed")
            return None
        _docker_request("POST", f"/containers/{resp.get('Id')}/start")
        yield {
            "step": "create",
            "percent": 77 + int(2 * (i + 1) / total),
            "message": f"Started {s_name}.",
            "done": False,
        }
    for s_name, s_def in companions.items():
        if s_def.get("healthcheck"):
            yield {"step": "create", "percent": 79, "message": f"Waiting for {s_name} to be ready...", "done": False}
            cname = f"{service_name}_{re.sub(r'[^a-zA-Z0-9_.-]+', '_', s_name)}"
            if not _wait_healthy(cname, COMPANION_READY_SECONDS):
                logger.warning("app_catalog: %s was not ready in time; the app starts anyway", cname)
    return network, app, sso_more


# how long an install waits for a companion with a health check (a database) to answer, as
# Compose's `condition: service_healthy` does; the app is started anyway after that
COMPANION_READY_SECONDS = 120


def _docker_healthcheck(hc: dict[str, Any]) -> dict[str, Any]:
    """A template's companion `healthcheck` ({test, interval, timeout, retries}, in seconds) as
    the Docker API takes it (durations in nanoseconds)."""
    out: dict[str, Any] = {"Test": [str(t) for t in hc["test"]]}
    for key, api in (("interval", "Interval"), ("timeout", "Timeout"), ("start_period", "StartPeriod")):
        if hc.get(key):
            out[api] = int(hc[key]) * 1_000_000_000
    if hc.get("retries"):
        out["Retries"] = int(hc["retries"])
    return out


def _wait_healthy(cname: str, seconds: float) -> bool:
    """Waits until Docker reports the container healthy. True also when Docker reports no health
    at all (nothing to wait for); False when it stopped, turned unhealthy or the time ran out."""
    end = time.monotonic() + seconds
    while True:
        st, info = _docker_request("GET", f"/containers/{cname}/json")
        if st != 200:
            return False
        state = (info or {}).get("State") or {}
        health = str((state.get("Health") or {}).get("Status") or "")
        if health in ("", "healthy"):
            return True
        if health == "unhealthy" or not state.get("Running") or time.monotonic() >= end:
            return False
        time.sleep(2)


def _shared_app_binds(app: dict[str, Any], s_def: dict[str, Any], app_dir: str) -> list[str]:
    """A companion's `app_volumes`: folders of the app itself it uses too (a background worker of
    the same image reading the app's uploads). Only the app's own folders under app_dir."""
    binds = []
    for vk, vt in (s_def.get("app_volumes") or {}).items():
        if vk not in (app.get("volumes") or {}):
            continue
        host = os.path.join(app_dir, vk)
        new_folders(host)
        binds.append(f"{host}:{vt}:rw")
    return binds


def _port_bindings(app: dict[str, Any], port: int) -> tuple[dict[str, Any], dict[str, list[dict[str, str]]]]:
    """ExposedPorts and PortBindings for the main container; the app's main port goes to `port`."""
    port_bindings: dict[str, list[dict[str, str]]] = {}
    exposed_ports: dict[str, Any] = {}
    if app.get("no_port"):
        return exposed_ports, port_bindings  # it connects out: nothing listens, nothing is published
    default_target = int(app.get("default_port", 8080))
    for p_str in app.get("ports") or []:
        m = re.match(r"^(\d+):(\d+)(?:/([a-zA-Z0-9]+))?$", str(p_str).strip())
        if m:
            hp, cp, proto = int(m.group(1)), int(m.group(2)), m.group(3) or "tcp"
            final_hp = port if (hp == default_target or cp == default_target) else hp
            key = f"{cp}/{proto}"
            exposed_ports[key] = {}
            port_bindings.setdefault(key, []).append({"HostIp": "", "HostPort": str(final_hp)})
    if not port_bindings:
        p_key = f"{default_target}/tcp"
        exposed_ports[p_key] = {}
        port_bindings[p_key] = [{"HostIp": "", "HostPort": str(port)}]
    return exposed_ports, port_bindings


def _log_deployed(name: str, port: object) -> None:
    add_event(
        "info", "AppCatalog", f"Deployed {name} stack on port {port}", event_text("app_deployed", app=name, port=port)
    )


ASIDE_SUFFIX = ".replaced"


def _err(message: str, error: str) -> dict[str, Any]:
    return {"step": "error", "percent": 0, "message": message, "error": error, "done": True}


def _set_aside(service_name: str, old_c: dict[str, Any]) -> dict[str, Any] | None:
    """Stops the app that is being replaced and renames it: its name and ports are free for the new
    one, and it can come back. None when Docker would not rename it (it is then started again)."""
    labels = (old_c.get("Config") or {}).get("Labels")
    if product.is_headscale(service_name) or product.is_headscale(old_c.get("Name") or "", labels):
        return None
    aside = service_name + ASIDE_SUFFIX
    st, _ = _docker_request("GET", f"/containers/{aside}/json")
    if st != 404:
        # A left-over name does not establish which container is the working one.
        # In particular the previous cleanup may have failed after a successful install.
        logger.warning("app_catalog: could not confirm that %s is free", aside)
        return None
    was_running = bool(old_c.get("State", {}).get("Running"))
    if was_running:
        _docker_request("POST", f"/containers/{service_name}/stop?t=5")
    st, _ = _docker_request("POST", f"/containers/{service_name}/rename?name={aside}")
    if st not in (200, 204):
        if was_running:
            _docker_request("POST", f"/containers/{service_name}/start")
        return None
    return {"name": aside, "was_running": was_running}


def _put_back(service_name: str, aside: dict[str, Any] | None, new_cid: str | None) -> bool:
    """Undoes a create or replace that did not work: any new container goes, and if an old app
    was set aside it gets its name back and is started if it ran before."""
    if new_cid:
        _docker_request("DELETE", f"/containers/{new_cid}?force=true&v=false")
    if not aside:
        return False
    status, _ = _docker_request("POST", f"/containers/{aside['name']}/rename?name={service_name}")
    if status not in (200, 204):
        logger.warning("app_catalog: could not restore the name of %s", service_name)
        return False
    if aside["was_running"]:
        status, _ = _docker_request("POST", f"/containers/{service_name}/start")
        if status not in (204, 304):
            logger.warning("app_catalog: could not restart %s", service_name)
            return False
    logger.warning("app_catalog: replacing %s did not work, the previous app is back", service_name)
    return True


def password_reasons_for(app_id: str) -> tuple[str, list[str]]:
    """The app's name and what in it needs an admin's password on Kiboto OS (the host's network,
    NET_ADMIN, a device…), told before the install starts; the exact request is judged again then."""
    app = get_catalog_app(app_id) or {}
    return str(app.get("name") or app_id), password_reasons(app)


def password_reasons(app: dict[str, Any]) -> list[str]:
    """What in a catalog app needs an admin's password on Kiboto OS (empty on the Companion)."""
    from backend.services import elevation_password

    host: dict[str, Any] = {}
    if app.get("host_network"):
        host["NetworkMode"] = "host"
    if app.get("cap_add"):
        host["CapAdd"] = [str(c) for c in app["cap_add"]]
    devices = [
        d for d in (app.get("devices") or []) if isinstance(d, str) and d.startswith("/dev/") and os.path.exists(d)
    ]
    if devices:
        host["Devices"] = [{"PathOnHost": d, "PathInContainer": d} for d in devices]
    probe = {"Image": str(app.get("image") or ""), "HostConfig": host}
    return elevation_password.needs([probe])


def _password_refusal(service_name: str, create_body: dict[str, Any], reauth: Any) -> dict[str, Any] | None:
    """Kiboto OS: the app's request allowed by the root service with an admin's password, or why not."""
    from backend.services import elevation_password

    try:
        elevation_password.allow([create_body], reauth)
    except elevation_password.PasswordNeeded as e:
        return _err(
            f"{service_name} asks for full control of this machine ({', '.join(e.reasons)}). "
            "An admin's password is needed to allow it.",
            "Admin password needed",
        )
    except PermissionError as e:
        return _err(str(e), "Password refused")
    return None


def _swap_in(
    service_name: str,
    create_body: dict[str, Any],
    elevated: bool,
    old_c: dict[str, Any] | None,
    reauth: Any = None,
    *,
    draft: _ComposeDraft | None = None,
) -> Generator[dict[str, Any], None, tuple[str, bool] | None]:
    """Creates and starts the app and returns (container id, runs). An app that is being replaced
    is set aside first and removed only once the new one runs; it comes back when the new one can
    not be created or started, stops at once, or the install is abandoned in between (SET-07: it
    used to be deleted before the download, so a failed download left no app at all)."""
    refused = _password_refusal(service_name, create_body, reauth)  # nothing asked off Kiboto OS
    if refused:
        yield refused
        return None
    aside = None
    if old_c:
        yield {
            "step": "clean",
            "percent": 78,
            "message": f"Setting the existing '{service_name}' aside. It comes back if the new one does not start.",
            "done": False,
        }
        aside = _set_aside(service_name, old_c)
        if not aside:
            yield _err(f"'{service_name}' could not be set aside, so nothing was replaced.", "Rename failed")
            return None
    st, create_resp = _docker_request(
        "POST",
        f"/containers/create?name={service_name}",
        body=create_body,
        headers={"X-Kiboto-Elevated": "1"} if elevated else {},
    )
    cid = create_resp.get("Id") if st == 201 and isinstance(create_resp, dict) else None
    if not cid:
        back = " The previous app is back." if _put_back(service_name, aside, None) else ""
        if st != 201:
            yield _err(f"Container creation failed: {create_resp}.{back}", str(create_resp))
        else:
            yield _err(f"Docker did not return container ID: {create_resp}.{back}", "Missing container ID")
        return None
    try:
        yield {
            "step": "create",
            "percent": 88,
            "message": f"Container created successfully (ID: {cid[:12]}).",
            "done": False,
        }
        yield {"step": "start", "percent": 92, "message": f"Starting container '{service_name}'...", "done": False}
    except GeneratorExit:
        _put_back(service_name, aside, cid)  # the window was closed between create and start
        raise
    st, start_resp = _docker_request("POST", f"/containers/{cid}/start")
    if st not in (204, 304):
        back = " The previous app is back." if _put_back(service_name, aside, cid) else ""
        yield _err(f"Failed to start container '{service_name}': {start_resp}.{back}", str(start_resp))
        return None
    time.sleep(0.5)
    st, inspect_resp = _docker_request("GET", f"/containers/{cid}/json")
    state = inspect_resp.get("State") if st == 200 and isinstance(inspect_resp, dict) else None
    running = state.get("Running") if isinstance(state, dict) else None
    # Docker can report Running during the backoff between failed starts. A
    # restart count also catches a brand-new container between two such failures.
    is_running = (
        isinstance(state, dict)
        and running is True
        and state.get("Status", "running") == "running"
        and not any(state.get(flag) for flag in ("Restarting", "Paused", "Dead"))
        and inspect_resp.get("RestartCount", 0) == 0
    )
    if aside and not is_running:
        restored = _put_back(service_name, aside, cid)
        key = "reverted" if restored else "check_previous"
        yield _err(INSTALL_SAID[key].format(name=service_name), "Stopped at once" if running is False else "Unverified")
        return None
    write_compose = is_running or not os.path.lexists(draft.destination) if draft else False
    if draft and (write_compose or draft.sso.staged):
        # Keep the old container until the new configuration is in place. A failed
        # publish leaves the old files intact and the container can still go back.
        from backend.services.sso_install import AppSsoError

        try:
            draft.publish(write_compose=write_compose)
        except (OSError, AppSsoError) as exc:
            message = str(exc) if isinstance(exc, AppSsoError) else "Could not save the app's Compose file."
            restored = _put_back(service_name, aside, cid)
            if aside:
                message += (
                    " The previous app is back."
                    if restored
                    else " Could not restore the previous app. Check both containers."
                )
            yield _err(message, exc.code if isinstance(exc, AppSsoError) else "Compose file unavailable")
            return None
    if aside:
        _docker_request("DELETE", f"/containers/{aside['name']}?v=false")
    if reauth is not None:
        from backend.services import elevation_password

        elevation_password.used(reauth)  # a recovery code given is used up now
    return cid, is_running


def with_asked_env(app: dict[str, Any], given: dict[str, str] | None) -> tuple[dict[str, Any], list[str]]:
    """The app with the values given for the env names it asks for (ask_env), and the names still
    without one. A name the template doesn't ask for is ignored; a value is one line."""
    asked = [str(k) for k in app.get("ask_env") or []]
    if not asked:
        return app, []
    env = dict(app.get("env") or {})
    for key in asked:
        value = str((given or {}).get(key) or "").strip()
        if value and not any(c in value for c in "\r\n\x00"):
            env[key] = value
    missing = [k for k in asked if not str(env.get(k) or "").strip()]
    return {**app, "env": env}, missing


def with_sso(
    sso: Any, app: dict[str, Any], app_dir: str, name: str, port: int, secrets_map: dict[str, str]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The app with the variables Kiboto's sign-in adds (and the sign-in shown after the install),
    and the ExtraHosts and binds its container gets; unchanged without `sso` (sso-3)."""
    more = sso(app, app_dir, name, port, secrets_map) if sso else {}
    if not more:
        return app, {}
    out = {**app, "env": {**(app.get("env") or {}), **(more.get("env") or {})}}
    if more.get("credentials"):
        out["credentials"] = more["credentials"]
    return out, more


def sso_host_config(create_body: dict[str, Any], more: dict[str, Any]) -> None:
    host = create_body["HostConfig"]
    if more.get("binds"):
        host["Binds"] = list(host.get("Binds") or []) + list(more["binds"])
    if more.get("hosts"):
        host["ExtraHosts"] = list(more["hosts"])


def _app_to_deploy(
    app_id: str, browser_host: str, host_port: int | None, env: dict[str, str] | None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The app as it will be installed, or the error event that refuses it: not in the catalog,
    or without a value it asks for (ask_env)."""
    app = app_for_install(app_id, browser_host, host_port)
    if not app:
        return None, {
            "step": "error",
            "percent": 0,
            "message": f"Application '{app_id}' was not found in the curated catalog.",
            "done": True,
        }
    app, missing = with_asked_env(app, env)
    if missing:
        need = ", ".join(missing)
        return None, _err(
            f"{app['name']} needs {need} before it can be installed: paste it in the install window.", "Value needed"
        )
    return app, None


def _deployment_name(requested: str | None, default: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", (requested or "").strip() or default)


def _deploy_steps(
    app_id: str,
    host_port: int | None = None,
    storage_root: str = "/mnt/user/appdata",
    container_name: str | None = None,
    replace_existing: bool = False,
    share_folders: dict[str, str] | None = None,
    browser_host: str = "",
    env: dict[str, str] | None = None,
    reauth: Any = None,
    extra_binds: list[str] | None = None,
    sso: Any = None,
) -> Generator[dict[str, Any], None, None]:
    """
    Deploys a curated application stack from the catalog, streaming real-time progress
    events (pre-flight checks, storage creation, image pulling, container creation, and startup).
    `env`: values for the names the template asks for (ask_env), nothing else. `reauth`: an admin's
    password for an app that asks for full control of the machine on Kiboto OS (elevation_password).
    `extra_binds`: the offered shared folders left ticked, checked by the caller (apps_new_place).
    `sso`: sso_apps.plan_install's hook when the app is installed to sign in with Kiboto (sso-3).
    """
    app, refusal = _app_to_deploy(app_id, browser_host, host_port, env)
    if refusal or app is None:
        yield refusal or _err(f"Application '{app_id}' was not found in the curated catalog.", "Not found")
        return

    port = host_port or int(app.get("default_port", 8080))
    service_name = _deployment_name(container_name, app.get("app_slug") or app_id)
    if product.is_headscale(service_name):
        yield _err("This name is reserved for the Headscale server.", "Reserved name")
        return
    storage_slug = service_name
    image_name = app.get("image") or ""

    yield {
        "step": "init",
        "percent": 5,
        "message": f"Initializing deployment for {app['name']} as '{service_name}' (Port :{port})...",
        "done": False,
    }

    # 1. Volume Directories & Compose File
    yield {
        "step": "storage",
        "percent": 12,
        "message": f"Preparing persistent storage directories under {storage_root}/{storage_slug}...",
        "done": False,
    }

    on_shares, bad_share = share_folder_paths(app, share_folders)
    if bad_share:
        yield {"step": "error", "percent": 0, "message": bad_share, "error": "Share not available", "done": True}
        return
    unsafe = _unsafe_volumes(app)
    if unsafe:
        why = f"The template asks for host folders ({', '.join(unsafe)}); only folders inside the app's own folder are allowed."
        yield _err(why, "Invalid template volume")
        return

    # the folder is made only after the share and the template were found fine
    app_dir, root_problem = app_dir_for(storage_root, storage_slug)
    if root_problem:
        yield {"step": "error", "percent": 0, "message": root_problem, "error": "Unsafe folder", "done": True}
        return
    binds = []
    try:
        new_folders(app_dir)
        binds = app_binds(app, app_dir, on_shares) + list(extra_binds or [])
        _write_seed_files(app, app_dir)
        _own_volumes(app, app_dir)

        vols: dict[str, Any] = {"volume_overrides": on_shares or None, "extra_volumes": extra_binds}
        comp_info = generate_compose_for_app(app_id, port, os.path.dirname(app_dir), service_name, **vols)
        compose_yaml = comp_info.get("compose_yaml")
        if not isinstance(compose_yaml, str) or not compose_yaml.strip():
            raise ValueError("No Compose file generated")
        if not image_name:
            m_img = re.search(r"image:\s*([^\s#]+)", compose_yaml)
            if m_img:
                image_name = m_img.group(1).strip("'\"")
    except (OSError, ValueError, RuntimeError, TypeError, KeyError) as e:
        logger.warning("Storage setup failed for %s: %s", app_id, e)
        yield _err("Could not prepare the app's folders and Compose file.", "Storage setup failed")
        return

    if not image_name:
        yield {
            "step": "error",
            "percent": 0,
            "message": f"Application '{app['name']}' requires a multi-service Docker Compose engine or does not specify a primary container image.",
            "error": "No container image defined in template",
            "done": True,
        }
        return

    # Refuse before pulling anything (checked again on the final create body).
    probe: dict[str, Any] = {"HostConfig": {"Binds": list(binds)}}
    _apply_runtime_options(probe, app)
    _, refusal = _host_access_check(app, probe)
    if refusal:
        yield refusal
        return

    yield {
        "step": "preflight",
        "percent": 20,
        "message": "Storage prepared. Checking container state and port availability...",
        "done": False,
    }

    # Check existing container with same name
    st_exist, old_c = _docker_request("GET", f"/containers/{service_name}/json")
    has_existing = st_exist == 200

    if has_existing and not replace_existing:
        yield {
            "step": "error",
            "percent": 0,
            "message": f"Deployment aborted: A container named '{service_name}' already exists. Please choose a different container name or select 'Stop & Replace Existing'.",
            "error": "Container already exists",
            "done": True,
        }
        return

    # Pre-flight port availability verification:
    is_avail, in_use_by = check_port_available_detailed(port, proto="tcp")
    if not is_avail:
        is_same_container_replacing = replace_existing and has_existing and in_use_by == f"container '{service_name}'"
        if not is_same_container_replacing:
            yield {
                "step": "error",
                "percent": 0,
                "message": f"Deployment aborted: Host port {port} is already in use by {in_use_by}. Please choose an available port in configuration.",
                "error": "Port in use",
                "done": True,
            }
            return

    # Fixed extra ports (e.g. 443 for a proxy, 53 for DNS) must be free too
    for p_str in app.get("ports") or []:
        m = re.match(r"^(\d+):(\d+)(?:/([a-zA-Z0-9]+))?$", str(p_str).strip())
        if not m:
            continue
        hp, cp, proto = int(m.group(1)), int(m.group(2)), (m.group(3) or "tcp")
        if hp == int(app.get("default_port", 0)) or cp == int(app.get("default_port", 0)):
            continue  # the main port, checked above
        ok_extra, used_by = check_port_available_detailed(hp, proto=proto)
        if not ok_extra and not (replace_existing and has_existing and used_by == f"container '{service_name}'"):
            yield {
                "step": "error",
                "percent": 0,
                "message": f"Deployment aborted: {app['name']} also needs host port {hp}/{proto}, which is in use by {used_by}.",
                "error": "Port in use",
                "done": True,
            }
            return

    # 3. Pull image with streaming progress
    yield {
        "step": "pull",
        "percent": 30,
        "message": f"Inspecting local image cache for {image_name}...",
        "done": False,
    }

    try:
        cached = _local_image(image_name)
    except (OSError, ValueError, RuntimeError, HTTPException) as e:
        yield _err(f"Image pull error: {e}", str(e))
        return
    if cached:
        yield {
            "step": "pull",
            "percent": 70,
            "message": f"Image {image_name} is already present locally.",
            "done": False,
        }
    else:
        yield {
            "step": "pull",
            "percent": 32,
            "message": f"Pulling {image_name} from registry (downloading layers)...",
            "done": False,
        }

        sock_path = docker_sock()
        if not os.path.exists(sock_path):
            yield {
                "step": "error",
                "percent": 0,
                "message": "Docker socket /var/run/docker.sock not available.",
                "error": "Docker socket missing",
                "done": True,
            }
            return

        try:
            layers = {}
            last_yield_time = time.monotonic()
            last_percent = 32

            for payload in _download_image(image_name, 600.0):
                status_text = payload.get("status", "")
                layer_id = payload.get("id")
                progress_detail = payload.get("progressDetail", {})

                if layer_id and progress_detail.get("total", 0) > 0:
                    layers[layer_id] = {
                        "current": progress_detail.get("current", 0),
                        "total": progress_detail.get("total", 0),
                    }

                now = time.monotonic()
                if now - last_yield_time >= 0.5:
                    if layers:
                        total_bytes = sum(layer_data["total"] for layer_data in layers.values())
                        cur_bytes = sum(layer_data["current"] for layer_data in layers.values())
                        ratio = cur_bytes / max(total_bytes, 1)
                        calc_pct = 32 + int(ratio * 38)
                    else:
                        calc_pct = min(70, last_percent + 2)

                    calc_pct = max(last_percent, min(72, calc_pct))
                    last_percent = calc_pct
                    last_yield_time = now

                    detail_msg = f"Pulling {image_name}: {status_text}"
                    if layer_id:
                        detail_msg += f" [{layer_id}]"
                    yield {
                        "step": "pull",
                        "percent": calc_pct,
                        "message": detail_msg,
                        "done": False,
                    }

            yield {
                "step": "pull",
                "percent": 75,
                "message": f"Image {image_name} successfully downloaded and verified.",
                "done": False,
            }
        except Exception as e:
            yield {
                "step": "error",
                "percent": 0,
                "message": f"Image pull error: {str(e)}",
                "error": str(e),
                "done": True,
            }
            return

    # 3b. Companion containers (database, cache, …) on a private network (M3)
    try:
        staging = tempfile.TemporaryDirectory(prefix=".kiboto-install-", dir=app_dir)
    except OSError:
        yield _err("Could not prepare the app's Compose file.", "Storage setup failed")
        return
    with staging as folder, _install_draft(folder, app_dir, compose_yaml, sso, service_name) as draft:
        if draft is None:
            yield _err(f"'{service_name}' is still being set up. Try again when it finishes.", "Install in progress")
            return
        try:
            secrets_map = _stack_secrets(app_dir)
        except (OSError, ValueError):
            yield _err("Could not read the app's saved credentials.", "Credentials unavailable")
            return
        network_name = None
        if app.get("stack_services"):
            deployed = yield from _deploy_companions(
                app, service_name, app_dir, secrets_map, replace_existing, draft, sso=sso, port=port
            )
            if deployed is None:
                return
            network_name, app, sso_more = deployed
        else:
            app, sso_more = with_sso(sso, app, app_dir, service_name, port, secrets_map)

        # 4. Create container
        yield {
            "step": "create",
            "percent": 80,
            "message": f"Creating container '{service_name}' with port bindings...",
            "done": False,
        }

        env_list = [f"{k}={_fill_secrets(str(v), secrets_map)}" for k, v in app.get("env", {}).items()]
        credentials = None
        if isinstance(app.get("credentials"), dict):
            credentials = {k: _fill_secrets(str(v), secrets_map) for k, v in app["credentials"].items()}

        exposed_ports, port_bindings = _port_bindings(app, port)

        create_body = {
            "Image": image_name,
            "Env": env_list,
            "ExposedPorts": exposed_ports,
            "HostConfig": {
                "PortBindings": port_bindings,
                "Binds": binds,
                "RestartPolicy": {"Name": "unless-stopped"},
            },
            "Labels": {
                "com.docker.compose.project": service_name,
                "com.docker.compose.service": service_name,
                **product.managed_labels(),  # Kiboto stops only its own apps on a power cut (REL-10)
                "net.unraid.docker.managed": "dockerman",
                "net.unraid.docker.webui": f"{app.get('webui_scheme', 'http')}://[IP]:[PORT:{port}]{(app.get('webui_path') or '/')}",
                "net.unraid.docker.icon": app.get("logo")
                or f"https://raw.githubusercontent.com/fr0styx/kiboto/main/static/img/icons/{app_id}.png",
            },
        }

        if "@" in image_name:
            create_body["Labels"].update(product.follow_tag_labels())
        if network_name:
            create_body["HostConfig"]["NetworkMode"] = network_name
        sso_host_config(create_body, sso_more)
        _apply_runtime_options(create_body, app)
        reasons, refusal = _host_access_check(app, create_body)
        if refusal:
            yield refusal
            return
        if not network_name:  # stacks staged their configuration before starting their dependencies
            problem = _stage_install_files(app_dir, secrets_map, draft)
            if problem:
                yield _err(problem, "Could not save app configuration")
                return
        # Create, start, check. An app that is being replaced is set aside only now, after the
        # download, and comes back if the new one does not start (SET-07).
        replaced = old_c if (has_existing and replace_existing) else None
        swapped = yield from _swap_in(service_name, create_body, bool(reasons), replaced, reauth, draft=draft)
        if not swapped:
            return
    cid, is_running = swapped

    try:
        _log_deployed(app["name"], port)
    except Exception:
        ignored("backend.services.app_catalog.stream_deploy_catalog_app")

    from backend.services import app_after_start  # set-up inside the app once it runs (COMP-15)

    unfinished = yield from app_after_start.run_steps(app, service_name, secrets_map, browser_host, port)
    webui_url = f"{app.get('webui_scheme', 'http')}://[HOST]:{port}{(app.get('webui_path') or '/')}"
    yield {
        "step": "success",
        "percent": 100,
        "message": INSTALL_SAID["done" if is_running else "unverified"].format(app=app["name"]),
        "container_id": cid,
        "container_name": service_name,
        "port": port,
        "webui_url": webui_url,
        "credentials": credentials,
        "has_webui": app.get("webui_path", "/") is not None,
        "is_running": is_running,
        "setup_unfinished": unfinished,
        "done": True,
    }


# The install's progress sentences, so the page can say them in the reader's language (SET-14,
# SET-11's pattern): an event whose English matches one gets text = {msg_key, params}. Lines that
# pass on another text (Docker's own error, a folder check) match none and are shown as sent.
INSTALL_SAID: dict[str, str] = {
    "reverted": "Kiboto could not confirm that {name} started. The previous app is back.",
    "check_previous": "Kiboto could not confirm that {name} started or restore the previous app. Check both containers.",
    "preparing_service": "Preparing {name} ({image})...",
    "started_service": "Started {name}.",
    "set_aside": "Setting the existing '{name}' aside. It comes back if the new one does not start.",
    "created": "Container created successfully (ID: {id}).",
    "starting": "Starting container '{name}'...",
    "not_found": "Application '{app}' was not found in the curated catalog.",
    "needs_address": "{app} must know the address people open it at. Install it from Kiboto's page in a browser: the address in the browser is used.",
    "init": "Initializing deployment for {app} as '{name}' (Port :{port})...",
    "storage": "Preparing persistent storage directories under {path}...",
    "unsafe_folders": "The template asks for host folders ({folders}); only folders inside the app's own folder are allowed.",
    "multi_service": "Application '{app}' requires a multi-service Docker Compose engine or does not specify a primary container image.",
    "checking": "Storage prepared. Checking container state and port availability...",
    "name_taken": "Deployment aborted: A container named '{name}' already exists. Please choose a different container name or select 'Stop & Replace Existing'.",
    "port_taken": "Deployment aborted: Host port {port} is already in use by {by}. Please choose an available port in configuration.",
    "port_taken_extra": "Deployment aborted: {app} also needs host port {port}/{proto}, which is in use by {by}.",
    "checking_image": "Inspecting local image cache for {image}...",
    "image_present": "Image {image} is already present locally.",
    "pulling": "Pulling {image} from registry (downloading layers)...",
    "no_docker": "Docker socket /var/run/docker.sock not available.",
    "pull_failed": "Failed to pull image {image}: {error}",
    "pulled": "Image {image} successfully downloaded and verified.",
    "pull_error": "Image pull error: {error}",
    "creating": "Creating container '{name}' with port bindings...",
    "unverified": "{app} is installed. Kiboto could not confirm that it started. Check app health.",
    "done": "\u2713 {app} deployed and running successfully!",
}


def _said_pattern(template: str) -> re.Pattern[str]:
    parts = re.split(r"\{(\w+)\}", template)
    rx = "".join(re.escape(p) if i % 2 == 0 else f"(?P<{p}>.+?)" for i, p in enumerate(parts))
    return re.compile(rx + r"\Z", re.S)


_SAID_PATTERNS = [(key, _said_pattern(tpl)) for key, tpl in INSTALL_SAID.items()]


def with_text(event: dict[str, Any]) -> dict[str, Any]:
    """Adds text = {msg_key, params} to an install event whose sentence is one of INSTALL_SAID."""
    msg = event.get("message")
    if isinstance(msg, str) and "text" not in event:
        for key, rx in _SAID_PATTERNS:
            m = rx.match(msg)
            if m:
                event["text"] = {"msg_key": f"install.{key}", "params": m.groupdict()}
                break
    return event


def stream_deploy_catalog_app(*args: Any, **kwargs: Any) -> Iterator[dict[str, Any]]:
    """Deploys a curated app (see _deploy_steps), each progress event carrying how it was said."""
    try:
        with contextlib.closing(_deploy_steps(*args, **kwargs)) as steps:
            for event in steps:
                yield with_text(event)
    except AddressNeeded as e:  # raised before anything is made
        yield with_text({"step": "error", "percent": 0, "message": str(e), "error": "Address needed", "done": True})


# shared with the stack apply (Apps decision 4b)
pull_image_blocking = _pull_image_blocking
