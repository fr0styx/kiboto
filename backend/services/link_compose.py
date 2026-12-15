"""A Compose file from a link, for "Add your own app" › From a link (appcv-f).

The link is fetched with the same host checks as an app added from a link to the catalog
(app_catalog.sideload_app_manifest): an http(s) address on the internet or the home network, never
the NAS itself, a link-local or a metadata address; a GitHub folder of an Umbrel or CasaOS app store
is read through template_import.fetch. Nothing is saved and nothing runs: the file comes back to the
sheet's Compose tab, where the person reads it and Check / Add and start go through the same safe
apply as a pasted file. An Unraid template or a CasaOS or Umbrel app is written out as a plain
Compose file of its main part, with what it left out listed as warnings.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from backend.services import template_import
from backend.services.template_import import TemplateError

_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def app_name(text: str) -> str:
    """A name the sheet accepts (small letters, digits, - and _), or '' when nothing fits."""
    name = re.sub(r"[^a-z0-9_-]+", "-", str(text or "").lower()).strip("-_")[:63]
    return name if _NAME.match(name) else ""


def to_compose(manifest: dict[str, Any]) -> str:
    """A converted template as a Compose file: its image, its ports at the same numbers, its folders
    under the app's own folder, its settings."""
    svc: dict[str, Any] = {"image": str(manifest["image"]), "restart": "unless-stopped"}
    ports = [f"{p}:{p}" for p in manifest.get("ports") or [] if isinstance(p, int)]
    if ports:
        svc["ports"] = ports
    volumes = [f"./{key}:{target}" for key, target in (manifest.get("volumes") or {}).items()]
    if volumes:
        svc["volumes"] = volumes
    env = {str(k): str(v) for k, v in (manifest.get("env") or {}).items()}
    if env:
        svc["environment"] = env
    name = app_name(str(manifest.get("id") or manifest.get("name") or "")) or "app"
    return yaml.safe_dump({"services": {name: svc}}, sort_keys=False, default_flow_style=False, allow_unicode=True)


def _download(url: str) -> tuple[str, dict[str, str]]:
    if template_import.is_store_folder(url):
        return template_import.fetch(url)
    if not url.startswith(("http://", "https://")):
        raise TemplateError("URL must start with http:// or https://")
    from backend.services.safe_fetch import safe_fetch

    status, _hdrs, body = safe_fetch(
        url, context="lan", headers={"User-Agent": "Kiboto/1.0"}, timeout=15, max_bytes=template_import.MAX_BYTES
    )
    if status != 200:
        raise TemplateError(f"Could not download the file (HTTP {status})")
    return body.decode("utf-8", errors="replace"), {}


def compose_from_link(url: str) -> dict[str, Any]:
    """{compose, name, kind, warnings}: the link's Compose file for review. TemplateError (a
    ValueError) says why there is none; safe_fetch's UnsafeURLError is one too."""
    text, extra = _download(str(url or "").strip())
    if not text.strip():
        raise TemplateError("The file is empty.")
    kind = template_import.detect(text, extra)
    if kind != template_import.COMPOSE:
        kind, manifest = template_import.convert(text, extra)
        return {
            "compose": to_compose(manifest),
            "name": app_name(str(manifest.get("id") or manifest.get("name") or "")),
            "kind": kind,
            "warnings": [str(f) for f in manifest.get("flags") or []],
        }
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise TemplateError(f"The file is not valid YAML: {e}") from e
    services = data.get("services") if isinstance(data, dict) else None
    if not isinstance(services, dict) or not services:
        raise TemplateError("The file has no services.")
    return {
        "compose": text,
        "name": app_name(str(data.get("name") or next(iter(services)))),
        "kind": kind,
        "warnings": [],
    }
