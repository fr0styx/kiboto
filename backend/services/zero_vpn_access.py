"""Zero-VPN family remote access planning & preflight (Batch 4.2).

Guides non-technical households through two zero-port-forwarding, zero-Kiboto-cloud
options so family members can open Family Portal, Immich, and Jellyfin from any
browser without installing a VPN client:
  1. Tailscale Funnel (instant HTTPS over the user's own Tailscale account)
  2. Cloudflare Tunnel (cloudflared connector to the user's own domain)
"""

from __future__ import annotations

import shutil
from typing import Any


def _tailscale_state() -> dict[str, Any]:
    try:
        from backend.hardware.net import tailscale

        info = tailscale.container_info()
        return {"installed": tailscale.installed(), **(info if isinstance(info, dict) else {})}
    except (ImportError, OSError, RuntimeError, ValueError):
        return {}


def _cloudflared_running() -> bool:
    try:
        from backend.hardware.docker_stats import read_docker_containers

        for row in read_docker_containers() or []:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or "").lower()
            img = str(row.get("image") or "").lower()
            if ("cloudflared" in name or "cloudflared" in img) and str(row.get("state") or "").lower() == "running":
                return True
    except (ImportError, OSError, RuntimeError, ValueError):
        return False
    return False


def _web_port() -> int:
    from backend.config import SETTINGS

    return int(getattr(SETTINGS, "port", 8082) or 8082)


def _family_apps() -> list[dict[str, Any]]:
    apps = [
        {"id": "family_portal", "name": "Family Portal & Files", "port": _web_port(), "always_available": True},
    ]
    try:
        from backend.services import remote_access

        for app in remote_access.web_apps() or []:
            if isinstance(app, dict) and app.get("port"):
                apps.append(
                    {
                        "id": str(app.get("id") or app.get("name") or "app"),
                        "name": str(app.get("name") or app.get("id") or "App"),
                        "port": int(app["port"]),
                        "always_available": False,
                    }
                )
    except (ImportError, OSError, RuntimeError, ValueError, TypeError):
        return apps
    return apps


def build_zero_vpn_plan(
    *,
    ts_state: dict[str, Any] | None = None,
    cloudflared_active: bool | None = None,
    apps: list[dict[str, Any]] | None = None,
    tailscale_bin: str | None = None,
) -> dict[str, Any]:
    """Return guided preflight & setup steps for Tailscale Funnel and Cloudflare Tunnel."""
    ts = _tailscale_state() if ts_state is None else ts_state
    ts_installed = bool(tailscale_bin or shutil.which("tailscale") or ts.get("installed"))
    ts_connected = bool(ts.get("connected") or ts.get("running") or ts.get("dns_name"))
    dns_name = str(ts.get("dns_name") or "").rstrip(".")
    cf_running = _cloudflared_running() if cloudflared_active is None else bool(cloudflared_active)
    target_apps = _family_apps() if apps is None else apps
    port = _web_port()

    funnel_steps = [
        "Enable MagicDNS and HTTPS certificates once in your Tailscale admin console.",
        "Enable Funnel in your Tailscale ACL policy for this NAS node.",
        f"Run `tailscale funnel --bg {port}` to publish Family Portal over HTTPS{f' at https://{dns_name}' if dns_name else ''}.",
    ]
    cf_steps = [
        "Create a free Tunnel in Cloudflare Zero Trust -> Networks -> Tunnels.",
        "Deploy the cloudflared app from Kiboto App Catalog with your tunnel token.",
        f"Point your chosen hostname (e.g. home.yourdomain.com) to this NAS's address on port {port}.",
    ]

    return {
        "zero_cloud_relay": True,
        "recommended": "tailscale_funnel" if ts_connected else "cloudflare_tunnel",
        "apps": target_apps,
        "providers": [
            {
                "id": "tailscale_funnel",
                "name": "Tailscale Funnel",
                "requires_domain": False,
                "requires_client_vpn": False,
                "installed": ts_installed,
                "connected": ts_connected,
                "public_url": f"https://{dns_name}" if dns_name else "",
                "ready": ts_connected and bool(dns_name),
                "steps": funnel_steps,
            },
            {
                "id": "cloudflare_tunnel",
                "name": "Cloudflare Tunnel",
                "requires_domain": True,
                "requires_client_vpn": False,
                "installed": cf_running,
                "connected": cf_running,
                "public_url": "",
                "ready": cf_running,
                "steps": cf_steps,
            },
        ],
    }
