"""Core systemd service health, safe restart, and journal log viewer for Kiboto OS.

Inspects a fixed allowlist of core NAS systemd units via `systemctl show`, reads recent
`journalctl` lines, and restarts safe allowlisted services through the host door (ADR 0006).
Never accepts arbitrary unit names and never restarts `kiboto-door`, `kiboto`, or `ssh` here.
"""

from collections.abc import Callable
from typing import Any

from backend import door, machine_key, runtime
from backend.logging_config import sanitize_string

Run = Callable[[list[str]], tuple[int, str, str]]

CORE_SERVICES: dict[str, dict[str, Any]] = {
    "kiboto": {"unit": "kiboto.service", "label": "Kiboto Web App", "category": "core", "restartable": False},
    "kiboto-door": {
        "unit": "kiboto-door.service",
        "label": "Kiboto Host Door",
        "category": "core",
        "restartable": False,
    },
    "kiboto-name": {
        "unit": "kiboto-name.service",
        "label": "Network Discovery (mDNS)",
        "category": "network",
        "restartable": True,
    },
    "smbd": {"unit": "smbd.service", "label": "Samba File Sharing (SMB)", "category": "shares", "restartable": True},
    "nfs-server": {
        "unit": "nfs-server.service",
        "label": "NFS File Sharing",
        "category": "shares",
        "restartable": True,
    },
    "docker": {"unit": "docker.service", "label": "Docker Engine (Apps)", "category": "apps", "restartable": True},
    "libvirtd": {
        "unit": "libvirtd.service",
        "label": "Virtual Machines (libvirt)",
        "category": "vms",
        "restartable": True,
    },
    "zfs-zed": {"unit": "zfs-zed.service", "label": "ZFS Event Daemon", "category": "storage", "restartable": True},
    "smartmontools": {
        "unit": "smartmontools.service",
        "label": "Drive Health Monitor (SMART)",
        "category": "storage",
        "restartable": True,
    },
    "systemd-timesyncd": {
        "unit": "systemd-timesyncd.service",
        "label": "Clock Sync (NTP)",
        "category": "system",
        "restartable": True,
    },
    "unattended-upgrades": {
        "unit": "unattended-upgrades.service",
        "label": "Automatic Security Updates",
        "category": "system",
        "restartable": False,
    },
    "ssh": {"unit": "ssh.service", "label": "SSH Remote Shell", "category": "system", "restartable": False},
}

_SHOW_PROPS = "Id,LoadState,ActiveState,SubState,UnitFileState,ActiveEnterTimestamp"


def resolve_service(service_id: str) -> tuple[str, dict[str, Any]]:
    """Resolves a service key (or .service name) strictly against `CORE_SERVICES`."""
    raw = str(service_id or "").strip().lower()
    key = raw[:-8] if raw.endswith(".service") else raw
    meta = CORE_SERVICES.get(key)
    if not meta:
        raise LookupError(f"Unknown or unmanaged system service: {service_id}")
    return key, meta


def parse_systemctl_show(raw: str) -> list[dict[str, Any]]:
    """Parses multi-unit `systemctl show` output into structured service status rows."""
    by_unit: dict[str, dict[str, str]] = {}
    current: dict[str, str] = {}
    for line in (raw or "").splitlines():
        if not line.strip():
            if current.get("Id"):
                by_unit[current["Id"]] = current
            current = {}
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            current[k.strip()] = v.strip()
    if current.get("Id"):
        by_unit[current["Id"]] = current

    rows: list[dict[str, Any]] = []
    for key, meta in CORE_SERVICES.items():
        info = by_unit.get(meta["unit"])
        if not info or info.get("LoadState") == "not-found":
            continue
        rows.append(
            {
                "id": key,
                "unit": meta["unit"],
                "label": meta["label"],
                "category": meta["category"],
                "active_state": info.get("ActiveState", "unknown"),
                "sub_state": info.get("SubState", ""),
                "enabled": info.get("UnitFileState", ""),
                "since": info.get("ActiveEnterTimestamp", ""),
                "restartable": bool(meta["restartable"]),
            }
        )
    return rows


def list_services_here(do: Run | None = None) -> dict[str, Any]:
    """Reads live status of installed core NAS systemd units."""
    do = do or machine_key.run
    units = [meta["unit"] for meta in CORE_SERVICES.values()]
    code, out, err = do(["systemctl", "show", *units, f"--property={_SHOW_PROPS}", "--no-pager"])
    if code != 0 and not out.strip():
        raise RuntimeError((err or out or "systemctl show failed").strip())
    services = parse_systemctl_show(out)
    failed = sum(1 for s in services if s["active_state"] == "failed")
    active = sum(1 for s in services if s["active_state"] == "active")
    return {
        "managed": True,
        "total_count": len(services),
        "active_count": active,
        "failed_count": failed,
        "services": services,
    }


def service_logs_here(service_id: str, lines: int = 80, do: Run | None = None) -> dict[str, Any]:
    """Reads the last `lines` (1..200) journal entries for an allowlisted systemd service."""
    key, meta = resolve_service(service_id)
    cap = max(1, min(200, int(lines)))
    do = do or machine_key.run
    code, out, err = do(["journalctl", "-u", meta["unit"], "-n", str(cap), "--no-pager", "-o", "short-iso"])
    if code != 0:
        raise RuntimeError(sanitize_string((err or out or f"journalctl failed for {meta['unit']}").strip()))
    # before they leave the root service, and all at once: a key runs over several lines
    log_lines = [ln for ln in sanitize_string(out).splitlines() if ln.strip()]
    return {
        "id": key,
        "unit": meta["unit"],
        "label": meta["label"],
        "line_count": len(log_lines),
        "lines": log_lines,
    }


def restart_service_here(service_id: str, do: Run | None = None) -> dict[str, Any]:
    """Restarts a safe allowlisted systemd service and returns refreshed service statuses."""
    key, meta = resolve_service(service_id)
    if not meta["restartable"]:
        raise ValueError(f"Service {meta['label']} cannot be restarted from this screen.")
    do = do or machine_key.run
    code, out, err = do(["systemctl", "restart", meta["unit"]])
    if code != 0:
        raise RuntimeError((err or out or f"systemctl restart {meta['unit']} failed").strip())
    updated = list_services_here(do=do)
    return {"status": "restarted", "service_id": key, **updated}


def list_services() -> dict[str, Any]:
    if not runtime.managed_host():
        return {"managed": False, "total_count": 0, "active_count": 0, "failed_count": 0, "services": []}
    return list_services_here()


def service_logs(service_id: str, lines: int = 80) -> dict[str, Any]:
    key, _ = resolve_service(service_id)
    cap = max(1, min(200, int(lines)))
    return door.via("host.service_logs", service_logs_here, service_id=key, lines=cap)


def restart_service(service_id: str) -> dict[str, Any]:
    key, meta = resolve_service(service_id)
    if not meta["restartable"]:
        raise ValueError(f"Service {meta['label']} cannot be restarted from this screen.")
    return door.via("host.restart_service", restart_service_here, service_id=key)
