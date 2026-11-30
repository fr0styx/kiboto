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

from backend.services import tailnet_ports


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
    # the portal and share links have a port of their own on the internet; Kiboto's page is never there
    apps = [
        {
            "id": "family_portal",
            "name": "Family Portal & Files",
            "port": tailnet_ports.SHARE_LINKS,
            "always_available": True,
        },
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


def _step(key: str, text: str, **params: Any) -> dict[str, Any]:
    """One step as the page translates it (t(key, text, params)), and in English for anything else."""
    return {"key": key, "text": text.format(**params), "params": params}


def _funnel_readiness() -> dict[str, Any]:
    """What only the tailnet's owner can switch on (HTTPS certificates, Funnel for this NAS)."""
    try:
        from backend.services import public_links

        return public_links.funnel_readiness()
    except (ImportError, OSError, RuntimeError, ValueError):
        return {}


def build_zero_vpn_plan(
    *,
    ts_state: dict[str, Any] | None = None,
    cloudflared_active: bool | None = None,
    apps: list[dict[str, Any]] | None = None,
    tailscale_bin: str | None = None,
    funnel: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return guided preflight & setup steps for Tailscale Funnel and Cloudflare Tunnel."""
    ts = _tailscale_state() if ts_state is None else ts_state
    ts_installed = bool(tailscale_bin or shutil.which("tailscale") or ts.get("installed"))
    ts_connected = bool(ts.get("connected") or ts.get("running") or ts.get("dns_name"))
    dns_name = str(ts.get("dns_name") or "").rstrip(".")
    cf_running = _cloudflared_running() if cloudflared_active is None else bool(cloudflared_active)
    target_apps = _family_apps() if apps is None else apps
    port = _web_port()
    public = tailnet_ports.SHARE_LINKS

    # Funnel opens a whole port: Kiboto publishes only its share links and portal port, never the
    # page it is run from (that stays in the tailnet, Serve), so the guide never names a funnel command
    paths = "|".join(p.lstrip("/") for p in tailnet_ports.PUBLIC_PATHS)
    service = f"http://<this NAS's address>:{port}"
    funnel_keys = [
        _step(
            "zvpn.ts_allow", "Allow Funnel and HTTPS certificates for this NAS once in your Tailscale admin console."
        ),
        _step(
            "zvpn.ts_portal",
            "In Kiboto, turn on the family portal or public share links (Network, Use from anywhere). Kiboto then "
            "publishes only the portal and share links, on port {port}; its own page stays private.",
            port=public,
        ),
        _step(
            "zvpn.ts_apps",
            "To put an app such as Immich or Jellyfin on the internet, choose it under Apps on the internet; "
            "visitors meet that app's own sign-in.",
        ),
    ]
    cf_keys = [
        _step("zvpn.cf_create", "Create a free Tunnel in Cloudflare Zero Trust -> Networks -> Tunnels."),
        _step("zvpn.cf_deploy", "Deploy the cloudflared app from Kiboto App Catalog with your tunnel token."),
        _step(
            "zvpn.cf_hostname",
            "Add a public hostname (e.g. home.yourdomain.com) with the path {path} and the service {service}. "
            "Never leave the path empty: that would put Kiboto's own page on the internet.",
            path=f"^/({paths})(/|$)",
            service=service,
        ),
    ]
    funnel_ready = bool((funnel if funnel is not None else _funnel_readiness()).get("ready"))

    return {
        "zero_cloud_relay": True,
        "kiboto_page_public": False,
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
                "public_url": f"https://{dns_name}:{public}{tailnet_ports.PORTAL_PATH}" if dns_name else "",
                "ready": ts_connected and bool(dns_name) and funnel_ready,
                "steps": [k["text"] for k in funnel_keys],
                "step_keys": funnel_keys,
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
                "steps": [k["text"] for k in cf_keys],
                "step_keys": cf_keys,
            },
        ],
    }
