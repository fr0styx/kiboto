"""What each person's app list knows of an installed app from the catalog: its logo, category and
search words (the Start menu's household apps).

An installed container carries no logo or category of its own. The catalog app whose image it runs
has both (matched by image repository, without tag or digest, like the Apps window does), and an
install writes the logo's address into the container's net.unraid.docker.icon label. The logo is
served through Kiboto (/api/apps/{name}/logo, for the people the app is shared with) from the same
cache as the catalog's logos (catalog_logos): only https addresses on its two logo hosts, raster
images up to 512 KB, fetched once. Nothing here reads the array: the catalog and the cache live in
the data folder.
"""

from __future__ import annotations

import hashlib
import re
import time
import urllib.parse
from typing import Any

from backend.config import logger
from backend.services import catalog_logos

INDEX_SECS = 60.0  # how long the catalog's image -> facts table is kept
MAX_TAGS = 12
_INDEX: dict[str, Any] = {}  # {"at": monotonic time, "by_repo": {repo: facts}}; reset per test in conftest
_DIGEST = re.compile(r"@sha256:[a-f0-9]+$")
_TAG = re.compile(r":[^/:]+$")
_HUB = re.compile(r"^(docker\.io/)?(library/)?")


def image_repo(image: str) -> str:
    """The image without registry default, tag or digest: "lscr.io/linuxserver/jellyfin"."""
    return _HUB.sub("", _TAG.sub("", _DIGEST.sub("", str(image or "").lower())))


def _facts(app: dict[str, Any]) -> dict[str, Any]:
    raw = app.get("tags")
    tags: list[Any] = raw if isinstance(raw, list) else []
    return {
        "logo": str(app.get("logo") or ""),
        "category": str(app.get("category") or ""),
        "tags": [str(t) for t in tags if isinstance(t, str) and t.strip()][:MAX_TAGS],
    }


def _index() -> dict[str, dict[str, Any]]:
    """The catalog by image repository (the first app of an image wins), read again each INDEX_SECS.
    A catalog that can't be read keeps the last table."""
    if "at" in _INDEX and time.monotonic() - _INDEX["at"] < INDEX_SECS:
        return _INDEX.get("by_repo") or {}
    from backend.services.app_catalog import get_all_catalog_apps

    try:
        apps = get_all_catalog_apps()
    except (OSError, ValueError, TypeError) as e:
        logger.debug("app list: catalog not read (%s)", type(e).__name__)
        apps = None
    if apps is not None:
        by_repo: dict[str, dict[str, Any]] = {}
        for app in apps:
            repo = image_repo(app.get("image") or "") if isinstance(app, dict) else ""
            if repo and repo not in by_repo:
                by_repo[repo] = _facts(app)
        _INDEX["by_repo"] = by_repo
    _INDEX["at"] = time.monotonic()
    return _INDEX.get("by_repo") or {}


def facts(c: dict[str, Any]) -> dict[str, Any]:
    """The catalog's logo address, category and search words for the app's container ("" and []
    when its image is not in the catalog)."""
    return _index().get(image_repo(str(c.get("image") or ""))) or {"logo": "", "category": "", "tags": []}


def source(c: dict[str, Any]) -> str:
    """The logo address Kiboto may fetch for the app: the catalog's for its image, else the one its
    install wrote into the container's label. Only an address catalog_logos allows (https, its two
    logo hosts, an image path); never one a request names. The fallback an install writes for a
    catalog app without a logo points at icons that were never published, so it is left out."""
    for url in (facts(c)["logo"], str(c.get("logo_label") or "")):
        if url and catalog_logos.allowed(url) and "/static/img/icons/" not in url:
            return url
    return ""


def logo_url(c: dict[str, Any]) -> str:
    """The address the person's page loads the logo from, or "" when the app has none. The version
    follows the source, so a new logo is not hidden behind the browser's cached one."""
    src = source(c)
    if not src:
        return ""
    v = hashlib.sha256(src.encode()).hexdigest()[:10]
    return f"/api/apps/{urllib.parse.quote(str(c.get('name') or ''), safe='')}/logo?v={v}"


def logo(c: dict[str, Any]) -> tuple[bytes, str] | None:
    """The logo's bytes and media type (from the cache, fetched the first time), or None."""
    src = source(c)
    return catalog_logos.logo(src) if src else None
