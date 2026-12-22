"""What each person's app list knows of an installed app from the catalog: its logo, category and
search words (the Start menu's household apps).

An installed container carries no logo or category of its own. The catalog app whose image it runs
has both (matched by image repository, without tag or digest, like the Apps window does), and an
install writes the logo's address into the container's net.unraid.docker.icon label. The logo is
served through Kiboto (/api/apps/{name}/logo, for the people the app is shared with) from the same
cache as the catalog's logos (catalog_logos): only https addresses on its two logo hosts, raster
images up to 512 KB, fetched once. Nothing here reads the array: the catalog and the cache live in
the data folder.

Every container gets an icon where there is one to find (ui-app-icons), in this order: the
catalog app of its image; the icon its labels name (net.unraid.docker.icon, which an install writes);
a catalog logo whose name matches its image's name ("ghcr.io/immich-app/immich-server" -> immich);
one whose name matches the container's or its Compose service's name; the icon of its stack's main
container; one whose name matches the stack's. Only logos the catalog names (or a container's own
label) are ever used, so nothing here makes Kiboto ask a new address. In a stack, a database, cache
or queue is never matched by its own generic name: immich_postgres wears Immich's icon, not
Postgres's.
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
MAX_NAME = 60  # a catalog name longer than this is cut (Start shows it on one line)
_INDEX: dict[str, Any] = {}  # {"at", "by_repo": {repo: facts}, "by_name": {name: logo}}; reset per test in conftest
_DIGEST = re.compile(r"@sha256:[a-f0-9]+$")
_TAG = re.compile(r":[^/:]+$")
_HUB = re.compile(r"^(docker\.io/)?(library/)?")
_ICON_NAME = re.compile(r"/dashboard-icons/[^?#]*/([a-z0-9-]+)\.(?:png|webp|jpe?g|gif)$", re.IGNORECASE)
_REPLICA = re.compile(r"[-_]\d+$")  # Compose's "-1" after a service's container name
# words that name a part, not an app: in a stack such a part wears the stack's icon, never its own
# name's (immich_postgres is Immich's database, not the Postgres app)
SUPPORT = frozenset(
    {
        *("postgres", "postgresql", "pgvecto-rs", "pgvector", "vectorchord", "mariadb", "mysql", "mongo", "mongodb"),
        *("redis", "valkey", "keydb", "dragonfly", "memcached", "rabbitmq", "mosquitto", "elasticsearch", "opensearch"),
        *("meilisearch", "typesense", "clickhouse", "db", "database", "cache", "broker", "queue", "worker", "workers"),
        *("celery", "cron", "scheduler", "proxy", "nginx", "caddy", "backup", "ml", "machine-learning"),
    }
)
# words too common to be an app's name on their own (a name is cut to its first words: "immich-server")
COMMON = frozenset(
    {
        *("app", "apps", "web", "www", "ui", "api", "server", "srv", "service", "docker", "the", "my", "core", "main"),
        *("data", "lib", "library"),
    }
)
_ENDINGS = ("-server", "-app", "-web", "-webui", "-ui", "-frontend", "-backend", "-api", "-official", "-docker")
# publishers of many apps: their name says nothing about the app ("lscr.io/linuxserver/sonarr")
PUBLISHERS = frozenset(
    {"library", "linuxserver", "lscr", "hotio", "bitnami", "jlesage", "binhex", "ghcr", "mcr", "docker"}
)


def image_repo(image: str) -> str:
    """The image without registry default, tag or digest: "lscr.io/linuxserver/jellyfin"."""
    return _HUB.sub("", _TAG.sub("", _DIGEST.sub("", str(image or "").lower())))


def _facts(app: dict[str, Any]) -> dict[str, Any]:
    raw = app.get("tags")
    tags: list[Any] = raw if isinstance(raw, list) else []
    return {
        "name": str(app.get("name") or "").strip()[:MAX_NAME],
        "logo": str(app.get("logo") or ""),
        "category": str(app.get("category") or ""),
        "tags": [str(t) for t in tags if isinstance(t, str) and t.strip()][:MAX_TAGS],
    }


def _index() -> dict[str, dict[str, Any]]:
    """The catalog by image repository (the first app of an image wins), read again each INDEX_SECS.
    A catalog that can't be read keeps the last table."""
    _refresh()
    return _INDEX.get("by_repo") or {}


def _by_name() -> dict[str, str]:
    """The catalog's logos by name: its icon's name in the dashboard-icons set, the app's id and its
    name ("home-assistant"). Only addresses Kiboto may fetch; the first app of a name wins."""
    _refresh()
    return _INDEX.get("by_name") or {}


def _refresh() -> None:
    if "at" in _INDEX and time.monotonic() - _INDEX["at"] < INDEX_SECS:
        return
    from backend.services.app_catalog import get_all_catalog_apps

    try:
        apps = get_all_catalog_apps()
    except (OSError, ValueError, TypeError) as e:
        logger.debug("app list: catalog not read (%s)", type(e).__name__)
        apps = None
    if apps is not None:
        by_repo: dict[str, dict[str, Any]] = {}
        by_name: dict[str, str] = {}
        for app in apps:
            if not isinstance(app, dict):
                continue
            repo = image_repo(app.get("image") or "")
            if repo and repo not in by_repo:
                by_repo[repo] = _facts(app)
            logo = str(app.get("logo") or "")
            if not _usable(logo):
                continue
            icon = _ICON_NAME.search(logo)
            for name in (icon.group(1) if icon else "", app.get("id"), app.get("name")):
                by_name.setdefault(_norm(name), logo)
        by_name.pop("", None)
        _INDEX["by_repo"], _INDEX["by_name"] = by_repo, by_name
    _INDEX["at"] = time.monotonic()


def facts(c: dict[str, Any]) -> dict[str, Any]:
    """The catalog app's name, logo address, category and search words for the app's container (""
    and [] when its image is not in the catalog)."""
    found = _index().get(image_repo(str(c.get("image") or "")))
    return {"name": "", **found} if found else {"name": "", "logo": "", "category": "", "tags": []}


def _usable(url: str) -> bool:
    """A logo address Kiboto may fetch (https, its two logo hosts, an image path); never the
    fallback an install writes for a catalog app without a logo, which points at icons that were
    never published."""
    return bool(url) and catalog_logos.allowed(url) and "/static/img/icons/" not in url


def _norm(name: Any) -> str:
    """A name as the catalog's names are compared: "Home Assistant" -> "home-assistant"."""
    out = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower())
    return out.strip("-")


def _cuts(name: str) -> list[str]:
    """A name and the shorter names it may stand for: "immich-machine-learning" -> itself,
    "immich-machine", "immich"; "-server", "-app" and the like come off first."""
    out = [name]
    for end in _ENDINGS:
        if name.endswith(end) and len(name) > len(end):
            out.append(name[: -len(end)])
    words = name.split("-")
    out += ["-".join(words[:i]) for i in range(len(words) - 1, 0, -1)]
    return [n for n in dict.fromkeys(out) if len(n) >= 3 and n not in COMMON]


def name_guesses(c: dict[str, Any], in_stack: bool) -> tuple[list[str], list[str]]:
    """The names an app may go by, best first: (from its image, from its container and service names).
    In a stack, a part named for what it is (a database, a cache) offers none of its own."""

    def keep(names: list[str]) -> list[str]:
        if not in_stack:
            return names
        return [n for n in names if n not in SUPPORT and n.split("-")[-1] not in SUPPORT]

    parts = image_repo(str(c.get("image") or "")).split("/")
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        parts = parts[1:]  # the registry
    image: list[str] = []
    if parts and parts[-1] and not parts[-1].startswith("sha256"):
        last = _norm(parts[-1])
        image += [] if in_stack and last in SUPPORT else keep(_cuts(last))
        for org in reversed(parts[:-1]):
            if _norm(org) not in PUBLISHERS:
                image += keep(_cuts(_norm(org)))
    names: list[str] = []
    for raw in (c.get("name"), c.get("service")):
        n = _norm(_REPLICA.sub("", str(raw or "").lstrip("/")))
        if n:
            names += keep(_cuts(n)) + keep([w for w in n.split("-") if len(w) >= 3 and w not in COMMON])
    label = str(c.get("logo_label") or "")
    if "/static/img/icons/" in label:  # the unpublished fallback still names the catalog app
        names.append(_norm(label.rsplit("/", 1)[-1].split(".")[0]))
    return list(dict.fromkeys(image)), list(dict.fromkeys(names))


def _own(c: dict[str, Any], in_stack: bool) -> str:
    """The container's own icon (the first four steps): "" when nothing names one."""
    for url in (facts(c)["logo"], str(c.get("logo_label") or "")):
        if _usable(url):
            return url
    known = _by_name()
    for guesses in name_guesses(c, in_stack):
        hit = next((known[n] for n in guesses if n in known), "")
        if hit:
            return hit
    return ""


def _has_page(c: dict[str, Any]) -> bool:
    return bool(c.get("webui_url") or c.get("primary_port") or any(p.get("public_port") for p in c.get("ports") or []))


def primary(members: list[dict[str, Any]], stack: str) -> dict[str, Any] | None:
    """A stack's main container: the one running the catalog app's own image, else one with a web
    page or a published port, else the one named like the stack. Ties go to the one named like the
    stack, then by name."""
    key = _norm(stack)

    def named(c: dict[str, Any]) -> bool:
        names = {_norm(_REPLICA.sub("", str(c.get(k) or ""))) for k in ("name", "service")}
        return bool(names & {key, f"{key}-server", f"{key}-app", f"{key}-web"})

    ranked = sorted(members, key=lambda c: (not named(c), str(c.get("name") or "")))
    for test in (lambda c: bool(_index().get(image_repo(str(c.get("image") or "")))), _has_page, named):
        hit = next((c for c in ranked if test(c)), None)
        if hit:
            return hit
    return None


def source(c: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> str:
    """The logo address Kiboto may fetch for the app (see the module's note for the order); "" when
    none is found and the page shows its letter. `rows`: every container, for a stack's main one."""
    stack = str(c.get("stack") or "")
    own = _own(c, bool(stack))
    if own or not stack:
        return own
    members = [r for r in rows or [] if str(r.get("stack") or "") == stack] or [c]
    main = primary(members, stack)
    if main is not None and main is not c:
        own = _own(main, True)
    if not own:
        known = _by_name()
        own = next((known[n] for n in _cuts(_norm(stack)) if n in known), "")
    return own


def logo_url(c: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> str:
    """The address the person's page loads the logo from, or "" when the app has none. The version
    follows the source, so a new logo is not hidden behind the browser's cached one."""
    src = source(c, rows)
    if not src:
        return ""
    v = hashlib.sha256(src.encode()).hexdigest()[:10]
    return f"/api/apps/{urllib.parse.quote(str(c.get('name') or ''), safe='')}/logo?v={v}"


def logo(c: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> tuple[bytes, str] | None:
    """The logo's bytes and media type (from the cache, fetched the first time), or None."""
    src = source(c, rows)
    return catalog_logos.logo(src) if src else None


def annotate(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The containers with the address the Apps window loads each one's icon from ("logo": Kiboto's
    copy of the catalog's logo, /api/docker/catalog/logo); copies, the list given is not changed."""
    out = []
    for c in rows or []:
        src = source(c, rows) if isinstance(c, dict) else ""
        out.append({**c, "logo": f"/api/docker/catalog/logo?url={urllib.parse.quote(src, safe='')}"} if src else c)
    return out


def labelled(url: str, rows: list[dict[str, Any]] | None = None) -> str | None:
    """Kiboto's own copy of a logo address one of the containers' labels names (the Apps window shows
    an icon an install wrote), or None: like catalog_logos.from_catalog, never the caller's string."""
    if rows is None:
        from backend.services import app_access

        rows = app_access.containers()
    return next((own for c in rows if (own := str(c.get("logo_label") or "")) == url and _usable(own)), None)
