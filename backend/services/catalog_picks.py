"""Kiboto picks (mkt-p): a second catalog of community apps, each reviewed by hand.

The list is catalog_picks.json beside this file: apps from the Umbrel and CasaOS stores, never a
whole-store subscription. Each entry carries its review (the store definitions read, the image at
its digest, the ports, folders and user it runs as, and that it asks for no privileged mode, host
network, Docker socket, devices or extra capabilities); the apps refused are listed with why. It
ships inside Kiboto, so it is signed with Kiboto's own image and nothing is fetched to list it.

The source is off until someone turns it on (App Center › Settings). Its apps are installed like
any other source's (no host-level access is ever granted to them, app_catalog._host_access_check),
at the digest that was reviewed, and are offered the shared folders new apps are offered.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Any

SOURCE_ID = "picks"
PICKS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog_picks.json")
ICON_URL = "https://raw.githubusercontent.com/homarr-labs/dashboard-icons/main/png/{}.png"

# what an entry may never carry: these are the powers a pick is refused for
REFUSED_KEYS = ("privileged", "host_network", "network_mode", "devices", "cap_add", "sysctls", "docker_socket")
CHECKS = ("ports", "folders", "runs_as", "privileged", "host_network", "docker_socket", "devices", "cap_add")
_NONE = {"privileged": "no", "host_network": "no", "docker_socket": "no", "devices": "no", "cap_add": "none"}
_ID_RE = re.compile(r"^pick-[a-z0-9-]{1,60}$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,200}:[A-Za-z0-9._-]{1,128}$")
_PORT_RE = re.compile(r"^(\d{2,5}):(\d{2,5})$")
_OWNER_RE = re.compile(r"^\d{1,6}:\d{1,6}$")
_VOL_RE = re.compile(r"^[a-z0-9_]{1,32}$")  # a folder in the app's own folder, never a host path
_PATH_RE = re.compile(r"^/[A-Za-z0-9._/-]{1,200}$")


def problems(entry: Any) -> list[str]:
    """Why an entry may not be listed ([] when it may): its review is whole, its image is pinned to
    the digest that was reviewed, it asks for no host-level power and its folders stay its own."""
    if not isinstance(entry, dict):
        return ["not an entry"]
    out: list[str] = []
    if not _ID_RE.match(str(entry.get("id") or "")):
        out.append("id")
    if not _TAG_RE.match(str(entry.get("image") or "")) or not _DIGEST_RE.match(str(entry.get("digest") or "")):
        out.append("image")
    out += [f"refused: {k}" for k in REFUSED_KEYS if k in entry]
    if "stack_services" in entry or "command" in entry or "seed_files" in entry:
        out.append("one container only")
    ports = entry.get("ports") or []
    if not ports or not all(_PORT_RE.match(str(p)) for p in ports):
        out.append("ports")
    vols = entry.get("volumes")
    if not isinstance(vols, dict) or not all(
        _VOL_RE.match(str(k)) and _PATH_RE.match(str(v)) and ".." not in str(v) for k, v in vols.items()
    ):
        out.append("volumes")
    if "volume_owner" in entry and not _OWNER_RE.match(str(entry["volume_owner"])):
        out.append("volume_owner")
    review = entry.get("review") or {}
    checks = review.get("checks") or {}
    if not all(str(checks.get(k) or "").strip() for k in CHECKS) or any(checks.get(k) != v for k, v in _NONE.items()):
        out.append("review checks")
    sources = review.get("sources") or []
    if not sources or not all(str(s).startswith("https://github.com/") for s in sources):
        out.append("review sources")
    if review.get("image") != f"{entry.get('image')}@{entry.get('digest')}":
        out.append("review image")
    return out


@lru_cache(maxsize=1)
def _doc() -> dict[str, Any]:
    with open(PICKS_FILE, encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def apps() -> list[dict[str, Any]]:
    """The reviewed apps as catalog entries (the review stays here): an entry that fails its checks
    is left out, never listed half-checked."""
    out = []
    for entry in _doc().get("apps") or []:
        if problems(entry):
            continue
        item = {k: v for k, v in entry.items() if k not in ("review", "digest")}
        logo = str(item.get("logo") or "")
        item["logo"] = ICON_URL.format(logo) if logo and not logo.startswith("http") else logo
        item.update(source_id=SOURCE_ID, source_name="Kiboto picks", app_slug=entry["id"], type="standalone")
        out.append(item)
    return out


def digest_of(app_id: str) -> str:
    """The digest the app was reviewed at ('' for an app that is not a pick)."""
    for entry in _doc().get("apps") or []:
        if isinstance(entry, dict) and entry.get("id") == app_id and not problems(entry):
            return str(entry["digest"])
    return ""


def source() -> dict[str, Any]:
    """The source's record in the list of catalogs: off until someone turns it on."""
    return {
        "id": SOURCE_ID,
        "name": "Kiboto picks",
        "url": "builtin",
        "enabled": False,
        "type": "picks",
        "description": "Community apps Kiboto reviewed by hand before listing them; shipped inside Kiboto.",
        "item_count": len(apps()),
        "last_synced": 0,
        "status": "ok",
        "error": None,
        "reviewed": True,
    }
