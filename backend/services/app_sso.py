"""Generic OpenID Connect / Pocket ID SSO registry for consumer NAS apps (Batch 4.1).

Builds on backend.services.immich_sso so Pocket ID and other OIDC providers can
auto-configure redirect URIs and display guided SSO status across Immich, Jellyfin,
and Nextcloud from one source of truth.
"""

from __future__ import annotations

from typing import Any

# Per-app OIDC callback templates; `{base}` is replaced with the app's reachable URL (no trailing slash).
APP_SSO_SPECS: dict[str, dict[str, Any]] = {
    "immich": {
        "name": "Immich",
        "auto_configure": True,
        "redirect_templates": [
            "app.immich:///oauth-callback",
            "{base}/auth/login",
            "{base}/user-settings",
        ],
        "scopes": ["openid", "email", "profile"],
    },
    "jellyfin": {
        "name": "Jellyfin",
        "auto_configure": True,
        "redirect_templates": [
            "{base}/sso/OID/redirect/kiboto",
            "{base}/sso/OID/r/kiboto",
        ],
        "scopes": ["openid", "email", "profile"],
    },
    "nextcloud": {
        "name": "Nextcloud",
        "auto_configure": True,
        "redirect_templates": [
            "{base}/apps/user_oidc/code",
            "{base}/index.php/apps/user_oidc/code",
        ],
        "scopes": ["openid", "email", "profile"],
    },
}


def supports_sso(app_id: str) -> bool:
    return (app_id or "").strip().lower() in APP_SSO_SPECS


def redirect_uris(app_id: str, base_url: str) -> list[str]:
    """Return the exact OIDC redirect URIs to register for `app_id` at `base_url`."""
    spec = APP_SSO_SPECS.get((app_id or "").strip().lower())
    if not spec:
        return []
    clean = (base_url or "").strip().rstrip("/")
    out: list[str] = []
    for tpl in spec["redirect_templates"]:
        if "{base}" in tpl:
            if clean:
                out.append(tpl.format(base=clean))
        else:
            out.append(tpl)
    return out


def describe_sso(app_id: str, base_url: str = "", provider_ready: bool = False) -> dict[str, Any]:
    """Structured SSO readiness & redirect URI metadata for one catalog app."""
    key = (app_id or "").strip().lower()
    spec = APP_SSO_SPECS.get(key)
    if not spec:
        return {"supported": False, "auto_configure": False, "provider_ready": False, "redirect_uris": []}
    return {
        "supported": True,
        "app_id": key,
        "name": spec["name"],
        "auto_configure": bool(spec["auto_configure"]),
        "provider_ready": bool(provider_ready),
        "scopes": list(spec["scopes"]),
        "redirect_uris": redirect_uris(key, base_url),
    }
