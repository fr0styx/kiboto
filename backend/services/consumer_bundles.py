"""Curated 1-click consumer outcome bundles (Batch 4.1).

Turns Kiboto's 184-app Docker catalog into four clear family outcomes:
  1. Replace Google Photos (Immich + iGPU + Pocket ID SSO + mobile QR setup)
  2. Home Cinema (Jellyfin + VAAPI/QuickSync + Pocket ID SSO)
  3. Private Drive (Nextcloud + Syncthing + Pocket ID SSO)
  4. Protect Every Home PC (built-in macOS Time Machine + UrBackup for Windows/Linux)
"""

from __future__ import annotations

from typing import Any

from backend.services import app_sso

CONSUMER_BUNDLES: tuple[dict[str, Any], ...] = (
    {
        "id": "replace_google_photos",
        "title": "Replace Google Photos",
        "summary": "Automatic phone photo & video backup with on-NAS AI face/scene search and Pocket ID single sign-on.",
        "apps": ["immich"],
        "recommended_share": "Photos",
        "uses_gpu": True,
        "sso_apps": ["immich"],
        "companion_clients": [
            {"platform": "iOS & Android", "app": "Immich mobile app", "setup": "Scan the server QR code"},
        ],
    },
    {
        "id": "home_cinema",
        "title": "Home Cinema",
        "summary": "Stream movies and shows to TVs and phones with hardware transcoding and family sign-in.",
        "apps": ["jellyfin"],
        "recommended_share": "Media",
        "uses_gpu": True,
        "sso_apps": ["jellyfin"],
        "companion_clients": [
            {
                "platform": "Apple TV, Android TV, Web",
                "app": "Jellyfin / Swiftfin",
                "setup": "Sign in with your NAS URL",
            },
        ],
    },
    {
        "id": "private_drive",
        "title": "Private Drive",
        "summary": "Sync documents across laptops and phones without cloud subscriptions using Nextcloud and Syncthing.",
        "apps": ["nextcloud", "syncthing"],
        "recommended_share": "Documents",
        "uses_gpu": False,
        "sso_apps": ["nextcloud"],
        "companion_clients": [
            {
                "platform": "macOS, Windows, Linux, Mobile",
                "app": "Nextcloud Desktop & Mobile",
                "setup": "Connect via Pocket ID SSO",
            },
        ],
    },
    {
        "id": "protect_home_pcs",
        "title": "Protect Every Home PC",
        "summary": "Pair Kiboto's built-in macOS Time Machine shares with automated Windows and Linux PC backups via UrBackup.",
        "apps": ["urbackup"],
        "recommended_share": "Backups",
        "uses_gpu": False,
        "sso_apps": [],
        "includes_builtin": ["time_machine"],
        "companion_clients": [
            {"platform": "macOS", "app": "Built-in Time Machine", "setup": "Select your Kiboto Time Machine share"},
            {
                "platform": "Windows & Linux",
                "app": "UrBackup Client",
                "setup": "Auto-discovers your NAS on the home network",
            },
        ],
    },
)


def _installed_app_names() -> set[str]:
    try:
        from backend.hardware.docker_stats import read_docker_containers

        rows = read_docker_containers() or []
        return {str(r.get("name") or "").lower().lstrip("/") for r in rows if isinstance(r, dict)}
    except (ImportError, OSError, RuntimeError, ValueError):
        return set()


def _oidc_ready() -> bool:
    try:
        from backend.services import oidc

        cfg = oidc.load_config()
        return bool(isinstance(cfg, dict) and cfg.get("enabled") and cfg.get("issuer_url"))
    except (ImportError, OSError, RuntimeError, ValueError):
        return False


def list_bundles(
    *,
    installed_names: set[str] | None = None,
    oidc_ready: bool | None = None,
    base_url: str = "",
) -> list[dict[str, Any]]:
    """Return the four consumer bundles enriched with installed state and Pocket ID SSO readiness."""
    installed = _installed_app_names() if installed_names is None else {n.lower() for n in installed_names}
    sso_ready = _oidc_ready() if oidc_ready is None else bool(oidc_ready)
    out: list[dict[str, Any]] = []
    for bundle in CONSUMER_BUNDLES:
        apps_status = [
            {
                "id": app_id,
                "installed": any(app_id in name for name in installed),
                "sso": app_sso.describe_sso(app_id, base_url=base_url, provider_ready=sso_ready),
            }
            for app_id in bundle["apps"]
        ]
        all_installed = all(a["installed"] for a in apps_status)
        out.append(
            {
                **bundle,
                "apps_status": apps_status,
                "installed": all_installed,
                "sso_ready": sso_ready,
            }
        )
    return out
