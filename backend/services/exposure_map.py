"""3-Zone "Who Can Reach What?" Exposure Map synthesis for Security Hub (Wave 2).

Zero-wake synthesis grouping reachable apps, built-in services, and exposed ports into
3 plain-English zones:
  - internet: publicly reachable from the internet (Funnel/Tunnel/HTTPS/public apps)
  - tailnet:  reachable only by paired devices on WireGuard/Tailscale/Headscale/NetBird
  - lan:      reachable on the home LAN only
"""

from __future__ import annotations

import sqlite3
from typing import Any

from backend.ignored_errors import ignored
from backend.state import Z_STATE

_OWN_CONTAINERS = frozenset(
    {
        "kiboto",
        "kiboto-name",
        "kiboto-fan-watchdog",
        "kiboto-hw-runner",
        "kiboto-ovms",
        "kiboto-eg2",
        "kiboto-ollama",
    }
)
_INTERNAL_PROCS = frozenset({"python", "python3", "uvicorn", "gunicorn", "tailscaled", "netbird"})


def _safe(label: str, default: Any, fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, LookupError, AttributeError, sqlite3.Error):
        ignored(f"backend.services.exposure_map.{label}")
        return default


def _cached_containers() -> list[dict[str, Any]]:
    with Z_STATE.lock:
        raw = Z_STATE.cached_stats
        stats = dict(raw) if isinstance(raw, dict) else {}
    docker_block = stats.get("docker")
    if isinstance(docker_block, list):
        return [c for c in docker_block if isinstance(c, dict)]
    if isinstance(docker_block, dict) and isinstance(docker_block.get("containers"), list):
        return [c for c in docker_block["containers"] if isinstance(c, dict)]
    return []


def _is_own(name: str) -> bool:
    low = name.strip().lower().lstrip("/")
    return not low or low in _OWN_CONTAINERS or low.startswith("kiboto-")


def _container_port(c: dict[str, Any]) -> int | None:
    for key in ("web_port", "port", "public_port"):
        val = c.get(key)
        if isinstance(val, int) and val > 0:
            return val
    ports = c.get("ports")
    if isinstance(ports, list):
        for p in ports:
            if isinstance(p, dict):
                pub = p.get("public_port") or p.get("host_port") or p.get("PublicPort")
                if isinstance(pub, int) and pub > 0:
                    return pub
    return None


def _item(
    item_id: str,
    name: str,
    kind: str,
    zone: str,
    access_mode: str,
    *,
    sign_in_only: bool = False,
    can_manage_access: bool = False,
    action_target: str = "",
    detail: str = "",
    port: int | None = None,
) -> dict[str, Any]:
    return {
        "id": item_id,
        "name": name,
        "kind": kind,
        "zone": zone,
        "access_mode": access_mode,
        "sign_in_only": sign_in_only,
        "can_manage_access": can_manage_access,
        "action_target": action_target,
        "detail": detail,
        "port": port,
    }


def _collect_builtin_items(
    exp: dict[str, Any], via: list[str], known_ports: set[int]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    internet: list[dict[str, Any]] = []
    tailnet: list[dict[str, Any]] = []
    lan: list[dict[str, Any]] = []

    if exp.get("share_links"):
        internet.append(
            _item(
                "kiboto:share_links",
                "Share links",
                "service",
                "internet",
                "public",
                action_target="settings:public-links",
                detail="Public file & folder share links",
            )
        )
    if exp.get("family_portal"):
        internet.append(
            _item(
                "kiboto:family_portal",
                "Family Portal",
                "service",
                "internet",
                "public",
                sign_in_only=True,
                action_target="settings:family-portal",
                detail="Protected by Kiboto sign-in",
            )
        )
    if exp.get("watch_together"):
        internet.append(
            _item(
                "kiboto:watch_together",
                "Watch Together",
                "service",
                "internet",
                "public",
                action_target="settings:network",
                detail="Guest watch-together invite link",
            )
        )
    if exp.get("own_server"):
        internet.append(
            _item(
                "kiboto:headscale",
                "Private VPN Server (Headscale)",
                "service",
                "internet",
                "public",
                sign_in_only=True,
                action_target="settings:remote-access",
                detail="Sign-in relay for paired devices (443 / 3478)",
                port=443,
            )
        )
    for unexpected_port in exp.get("unexpected") or []:
        if isinstance(unexpected_port, int):
            known_ports.add(unexpected_port)
            internet.append(
                _item(
                    f"funnel:port:{unexpected_port}",
                    f"Unlisted Funnel port {unexpected_port}",
                    "unexpected",
                    "internet",
                    "public",
                    action_target="settings:network",
                    detail="Published outside Kiboto app access",
                    port=unexpected_port,
                )
            )

    if via:
        via_label = ", ".join(v.capitalize() for v in via)
        tailnet.append(
            _item(
                "kiboto:web:vpn",
                "Kiboto Web UI",
                "service",
                "tailnet",
                "private",
                sign_in_only=True,
                action_target="settings:remote-access",
                detail=f"Paired devices via {via_label}",
            )
        )
    lan.append(
        _item(
            "kiboto:web:lan",
            "Kiboto Web UI",
            "service",
            "lan",
            "home",
            sign_in_only=True,
            action_target="settings:network",
            detail="Local network sign-in",
        )
    )
    return internet, tailnet, lan


def _place_apps(
    records: dict[str, dict[str, Any]],
    ctrs: list[dict[str, Any]],
    vpn_active: bool,
    known_ports: set[int],
    zones: dict[str, list[dict[str, Any]]],
) -> None:
    ctr_by_low: dict[str, dict[str, Any]] = {}
    for c in ctrs:
        cname = str(c.get("name") or "").strip().lstrip("/")
        if cname and not _is_own(cname):
            ctr_by_low[cname.lower()] = c

    seen: set[str] = set()
    for raw_name, rec in sorted(records.items(), key=lambda kv: str(kv[0]).lower()):
        if not isinstance(rec, dict) or _is_own(raw_name):
            continue
        low = raw_name.strip().lower()
        seen.add(low)
        ctr = ctr_by_low.get(low)
        port = _container_port(ctr) if ctr else None
        if isinstance(rec.get("funnel_port"), int) and rec["funnel_port"] > 0:
            known_ports.add(int(rec["funnel_port"]))
        if port:
            known_ports.add(port)
        mode = str(rec.get("mode") or "home").strip().lower()
        sign_in_only = bool(rec.get("sign_in_only")) or mode == "public"
        if mode == "public":
            zone, detail = "internet", ("Kiboto sign-in required" if sign_in_only else "Direct public access")
        elif mode == "private" and vpn_active:
            zone, detail = "tailnet", "Paired VPN devices only"
        else:
            zone, detail = "lan", "Home network only"
        zones[zone].append(
            _item(
                f"app:{raw_name}",
                raw_name,
                "app",
                zone,
                mode if mode in ("public", "private", "home") else "home",
                sign_in_only=sign_in_only,
                can_manage_access=True,
                action_target=f"app-access:{raw_name}",
                detail=detail,
                port=port,
            )
        )

    for low, ctr in sorted(ctr_by_low.items()):
        if low in seen:
            continue
        state = str(ctr.get("state") or ctr.get("status") or "").lower()
        if state and "running" not in state and state != "up":
            continue
        cname = str(ctr.get("name") or "").strip().lstrip("/")
        img = str(ctr.get("image") or "").lower()
        if "cloudflared" in low or "cloudflared" in img:
            zones["internet"].append(
                _item(
                    f"tunnel:{cname}",
                    cname,
                    "service",
                    "internet",
                    "public",
                    can_manage_access=False,
                    action_target="settings:network",
                    detail="Cloudflare Tunnel active",
                    port=None,
                )
            )
            continue
        port = _container_port(ctr)
        if port:
            known_ports.add(port)
        zones["lan"].append(
            _item(
                f"app:{cname}",
                cname,
                "app",
                "lan",
                "home",
                can_manage_access=True,
                action_target=f"app-access:{cname}",
                detail=f"Port {port}" if port else "Home network only",
                port=port,
            )
        )


def _append_lan_ports(ports_data: dict[str, Any], known_ports: set[int], lan: list[dict[str, Any]]) -> None:
    for p in list(ports_data.get("ports") or [])[:40]:
        if not isinstance(p, dict) or p.get("exposure") != "all_interfaces":
            continue
        pnum = p.get("port")
        if not isinstance(pnum, int) or pnum in known_ports:
            continue
        proc = str(p.get("process") or p.get("service") or "").strip()
        if not proc or proc.lower() in _INTERNAL_PROCS:
            continue
        known_ports.add(pnum)
        lan.append(
            _item(
                f"port:{pnum}",
                f"{proc} (:{pnum})",
                "port",
                "lan",
                "home",
                action_target="tab:network",
                detail=str(p.get("protocol") or "tcp").upper(),
                port=pnum,
            )
        )


def synthesize(
    *,
    exposure_summary: dict[str, Any] | None = None,
    access_records: dict[str, dict[str, Any]] | None = None,
    containers: list[dict[str, Any]] | None = None,
    ports_info: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure 3-zone synthesis from pre-fetched snapshots (tested directly without host I/O)."""
    exp = exposure_summary if isinstance(exposure_summary, dict) else {}
    records = access_records if isinstance(access_records, dict) else {}
    ctrs = containers if isinstance(containers, list) else []
    ports_data = ports_info if isinstance(ports_info, dict) else {}

    via = [str(v) for v in (exp.get("via") or []) if v]
    vpn_active = bool(via)
    known_ports: set[int] = set()

    internet, tailnet, lan = _collect_builtin_items(exp, via, known_ports)
    zones = {"internet": internet, "tailnet": tailnet, "lan": lan}
    _place_apps(records, ctrs, vpn_active, known_ports, zones)
    _append_lan_ports(ports_data, known_ports, lan)

    return {
        "vpn_active": vpn_active,
        "vpn_providers": via,
        "counts": {k: len(v) for k, v in zones.items()},
        "zones": zones,
    }


def collect(ports_info: dict[str, Any] | None = None) -> dict[str, Any]:
    """Collects live 3-zone exposure map without waking any sleeping drives."""
    from backend.services import app_access_store, exposure, listening_ports

    exp = _safe("exposure.summary", {}, exposure.summary)
    records = _safe("app_access_store.records", {}, app_access_store.records)
    ctrs = _cached_containers()
    ports = ports_info if ports_info is not None else _safe("listening_ports", {}, listening_ports.list_ports)
    return synthesize(
        exposure_summary=exp,
        access_records=records,
        containers=ctrs,
        ports_info=ports,
    )
