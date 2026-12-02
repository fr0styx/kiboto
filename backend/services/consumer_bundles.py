"""Curated 1-click consumer outcome bundles (Batch 4.1).

Turns Kiboto's 184-app Docker catalog into four clear family outcomes:
  1. Replace Google Photos (Immich + iGPU + Pocket ID SSO + mobile QR setup)
  2. Home Cinema (Jellyfin + VAAPI/QuickSync + Pocket ID SSO)
  3. Private Drive (Nextcloud + Syncthing + Pocket ID SSO)
  4. Protect Every Home PC (built-in macOS Time Machine + UrBackup for Windows/Linux)
"""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.config import logger
from backend.services import app_sso

_PENDING_SSO_LOCK = threading.Lock()
_PENDING_SSO_ENV: dict[str, tuple[float, dict[str, str]]] = {}
_PENDING_SSO_TTL_S = 1800.0


def _store_pending_sso_env(app_id: str, env_map: dict[str, str]) -> None:
    if not app_id or not env_map:
        return
    key = app_id.strip().lower()
    with _PENDING_SSO_LOCK:
        _PENDING_SSO_ENV[key] = (time.monotonic() + _PENDING_SSO_TTL_S, dict(env_map))


def consume_pending_sso_env(app_id: str) -> dict[str, str]:
    """Pop and return server-side OIDC env vars prepared for `app_id` (never round-tripped through browser)."""
    key = (app_id or "").strip().lower()
    if not key:
        return {}
    now = time.monotonic()
    with _PENDING_SSO_LOCK:
        entry = _PENDING_SSO_ENV.pop(key, None)
    if not entry:
        return {}
    exp, env_map = entry
    return dict(env_map) if exp >= now else {}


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
        if isinstance(cfg, dict) and cfg.get("enabled") and (cfg.get("issuer") or cfg.get("issuer_url")):
            return True
    except (ImportError, OSError, RuntimeError, ValueError):
        logger.debug("consumer_bundles: oidc config unavailable", exc_info=True)
    try:
        from backend.services import family_signin

        st = family_signin.status()
        if isinstance(st, dict) and st.get("enabled") and st.get("running"):
            return True
    except (ImportError, OSError, RuntimeError, ValueError):
        return False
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


def _ensure_recommended_share(share_name: str, pool_root: str = "") -> tuple[str, bool]:
    """Create the bundle's recommended share directory inside the configured pool root if missing."""
    import os

    from backend.fsutil import resolve_within

    clean = str(share_name or "").strip()
    if not clean or "/" in clean or "\\" in clean or clean in (".", ".."):
        return "", False
    root = pool_root
    if not root:
        # Prefer first existing storage pool mount on multi-pool hosts before POOL_PATH fallback
        for candidate in ("/mnt/storage",):
            if os.path.isdir(candidate):
                try:
                    subs = [
                        os.path.join(candidate, d)
                        for d in sorted(os.listdir(candidate))
                        if not d.startswith(".") and os.path.isdir(os.path.join(candidate, d))
                    ]
                    if subs:
                        root = subs[0]
                        break
                except OSError:
                    logger.debug("consumer_bundles: could not scan %s", candidate, exc_info=True)
    if not root:
        try:
            from backend.config import POOL_PATH

            root = str(POOL_PATH or "").strip()
        except (ImportError, AttributeError):
            root = ""
    if not root or not os.path.isdir(root):
        return "", False
    try:
        target = resolve_within(os.path.join(root, clean), root)
        if not target:
            return "", False
        if os.path.isdir(target):
            return target, False
        os.makedirs(target, exist_ok=True)
        return target, True
    except (OSError, ValueError):
        return "", False


def prepare_bundle(
    bundle_id: str,
    *,
    actor: str = "",
    admin_email: str = "",
    installed_names: set[str] | None = None,
    pool_root: str = "",
    wire_sso: bool = True,
) -> dict[str, Any]:
    """Prepare an outcome bundle end-to-end: create recommended folder, compute full app queue, and pre-wire OIDC."""
    key = str(bundle_id or "").strip().lower()
    bundle = next((b for b in CONSUMER_BUNDLES if b["id"] == key), None)
    if not bundle:
        raise ValueError(f"Unknown starter pack: {bundle_id}")

    installed = _installed_app_names() if installed_names is None else {n.lower() for n in installed_names}
    all_apps = list(bundle["apps"])
    missing_apps = [app_id for app_id in all_apps if not any(app_id in name for name in installed)]

    share_name = str(bundle.get("recommended_share") or "")
    share_path, share_created = _ensure_recommended_share(share_name, pool_root=pool_root)

    sso_wired: list[str] = []
    if wire_sso and bundle.get("sso_apps"):
        try:
            from backend.services import family_signin, oidc

            fs_cfg = family_signin.status() if hasattr(family_signin, "status") else {}
            oidc_cfg = oidc.load_config() if hasattr(oidc, "load_config") else {}
            for sso_app in bundle["sso_apps"]:
                creds: dict[str, Any] = {}
                if isinstance(fs_cfg, dict) and fs_cfg.get("enabled") and fs_cfg.get("running"):
                    try:
                        creds = family_signin.connect_app(sso_app, actor=actor) or {}
                    except (OSError, RuntimeError, ValueError):
                        creds = {}
                issuer = str(creds.get("issuer") or oidc_cfg.get("issuer") or oidc_cfg.get("issuer_url") or "")
                cid = str(creds.get("client_id") or oidc_cfg.get("client_id") or "")
                csec = str(creds.get("client_secret") or oidc_cfg.get("client_secret") or "")
                env_map = app_sso.build_oidc_env(sso_app, issuer=issuer, client_id=cid, client_secret=csec)
                if env_map:
                    _store_pending_sso_env(sso_app, env_map)
                    sso_wired.append(sso_app)
        except (ImportError, OSError, RuntimeError, ValueError):
            logger.debug("consumer_bundles: sso pre-wiring skipped", exc_info=True)

    return {
        "ok": True,
        "bundle_id": bundle["id"],
        "title": bundle["title"],
        "recommended_share": share_name,
        "share_path": share_path,
        "share_created": share_created,
        "apps": all_apps,
        "missing_apps": missing_apps,
        "sso_wired": sso_wired,
        "sso_server_staged": bool(sso_wired),
        "admin_email_present": bool(admin_email and "@" in admin_email),
    }
