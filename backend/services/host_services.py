"""The services a machine set up for Kiboto runs: how each one is, and starting one again (Kiboto OS).

Only the services in `CORE_SERVICES`, never a name from outside, and never a stop, a disable or an
edit. How they are is read without root (`systemctl show`); starting one again goes through the host
door (ADR 0006). The root service, SSH, the firewall, the pools and Kiboto itself are not started
again here: Kiboto has its own way (POST /api/system/power).

A service that ends again and again is one that fails, though systemd never says so for one that is
to be started for ever (Kiboto's name service, every five seconds): see `state_of`.
"""

import json
import os
import re
import time
from collections.abc import Callable
from typing import Any

from backend import door, machine_key, runtime
from backend.logging_config import sanitize_string
from backend.services import screen_unit

Run = Callable[[list[str]], tuple[int, str, str]]


def _service(unit: str, label: str, category: str, restartable: bool = True) -> dict[str, Any]:
    return {"unit": f"{unit}.service", "label": label, "category": category, "restartable": restartable}


# in the page's order; the page has its own words for each (frontend/src/components/management/services-page.js)
CORE_SERVICES: dict[str, dict[str, Any]] = {
    "kiboto": _service("kiboto", "Kiboto Web App", "core", False),
    "kiboto-door": _service("kiboto-door", "Kiboto Host Door", "core", False),
    "kiboto-screen": _service("kiboto-screen", "The machine's own screen", "core"),
    "smbd": _service("smbd", "Samba File Sharing (SMB)", "shares"),
    "nmbd": _service("nmbd", "Samba Name Service (NetBIOS)", "shares"),
    "nfs-server": _service("nfs-server", "NFS File Sharing", "shares"),
    "docker": _service("docker", "Docker Engine (Apps)", "apps"),
    "kiboto-pools": _service("kiboto-pools", "Storage Pools at Start", "storage", False),
    "zfs-zed": _service("zfs-zed", "ZFS Event Daemon", "storage"),
    "smartmontools": _service("smartmontools", "Drive Health Monitor (SMART)", "storage"),
    "kiboto-name": _service("kiboto-name", "Network Discovery (mDNS)", "network"),
    "systemd-resolved": _service("systemd-resolved", "Name Lookup (DNS)", "network"),
    "kiboto-firewall": _service("kiboto-firewall", "Firewall", "network", False),
    "ssh": _service("ssh", "SSH Remote Shell", "network", False),
    "systemd-timesyncd": _service("systemd-timesyncd", "Clock Sync (NTP)", "system"),
    "unattended-upgrades": _service("unattended-upgrades", "Automatic Security Updates", "system", False),
}
# started again only while it runs: where it is off, somebody may be signed in on that console
ONLY_WHILE_IT_RUNS = ("kiboto-screen",)
SCREEN_SECS = 15.0
HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # this version of Kiboto

OFTEN, OFTEN_SECS = 3, 600  # so many starts by itself in so many seconds: it keeps stopping
_SHOW = (
    "Id,LoadState,ActiveState,SubState,UnitFileState,ActiveEnterTimestamp,StateChangeTimestamp,ConditionResult,"
    "ConditionTimestamp,NRestarts,Result"
)
_UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_.\\@-]{0,200}\.[a-z]{3,9}")
# units that run what people typed or scheduled, or a sign-in: of these the page says that one failed, nothing more
_PEOPLES = re.compile(
    r"(?:run|session|user|cron|crond|cronie|fcron|incrond?|atd|anacron|(?:serial-|container-|console-)?getty|autovt"
    r"|tmux|debug-shell|rescue|emergency|dropbear|xrdp-sesman|polkitd?|auditd)[-@.].*|sshd?@.*|.*\.(?:scope|slice)"
)


def resolve_service(service_id: str) -> tuple[str, dict[str, Any]]:
    """Resolves a service key (or .service name) strictly against `CORE_SERVICES`."""
    raw = str(service_id or "").strip().lower()
    key = raw[:-8] if raw.endswith(".service") else raw
    meta = CORE_SERVICES.get(key)
    if not meta:
        raise LookupError(f"Unknown or unmanaged system service: {service_id}")
    return key, meta


def _blocks(raw: str) -> dict[str, dict[str, str]]:
    """`systemctl show` of several units: one block of NAME=value lines each, by the unit's name."""
    by_unit: dict[str, dict[str, str]] = {}
    for block in re.split(r"\n\s*\n", raw or ""):
        info = dict(line.strip().split("=", 1) for line in block.splitlines() if "=" in line)
        if info.get("Id"):
            by_unit[info["Id"]] = info
    return by_unit


def _seconds(stamp: str | None) -> int:
    """systemd's time as --timestamp=unix writes it ("@1766000000"); 0 for none."""
    text = (stamp or "").lstrip("@")
    return int(text) if text.isdigit() else 0


def state_of(info: dict[str, str], now: float) -> str:
    """One word for the page. "often" is a service that runs now and was started again just before:
    whether that happens again and again stands in the log only (services_page.py looks there)."""
    active, sub = info.get("ActiveState", ""), info.get("SubState", "")
    if active == "failed":
        return "failed"
    if sub.startswith("auto-restart"):
        return "stopping"
    if active in ("active", "activating", "reloading"):
        again = int(info.get("NRestarts") or 0) if (info.get("NRestarts") or "0").isdigit() else 0
        if again >= OFTEN and now - _seconds(info.get("ActiveEnterTimestamp")) < OFTEN_SECS:
            return "often"
        return "starting" if active == "activating" else "running"
    if info.get("ConditionResult") == "no" and _seconds(info.get("ConditionTimestamp")):
        return "not_needed"  # systemd looked and found nothing for it to do
    return "stopped" if info.get("UnitFileState") == "enabled" else "off"


def parse_systemctl_show(raw: str, now: float | None = None) -> list[dict[str, Any]]:
    """Parses multi-unit `systemctl show` output into structured service status rows."""
    now = time.time() if now is None else now
    by_unit = _blocks(raw)
    rows: list[dict[str, Any]] = []
    for key, meta in CORE_SERVICES.items():
        info = by_unit.get(meta["unit"])
        if not info or info.get("LoadState") == "not-found":
            continue
        state = state_of(info, now)
        idle = state in ("off", "not_needed") or (key in ONLY_WHILE_IT_RUNS and state in ("stopped", "failed"))
        rows.append(
            {
                "id": key,
                "unit": meta["unit"],
                "label": meta["label"],
                "category": meta["category"],
                "state": state,
                "active_state": info.get("ActiveState", "unknown"),
                "sub_state": info.get("SubState", ""),
                "enabled": info.get("UnitFileState", ""),
                "since": _seconds(info.get("ActiveEnterTimestamp")) if info.get("ActiveState") == "active" else 0,
                "changed": _seconds(info.get("StateChangeTimestamp")),
                "restarts": int(info["NRestarts"]) if (info.get("NRestarts") or "").isdigit() else 0,
                "restartable": bool(meta["restartable"]) and not idle,
            }
        )
    return rows


def is_peoples(unit: str) -> bool:
    """Whether the unit runs what people do: its log and its description may hold what they typed."""
    return _PEOPLES.fullmatch(unit) is not None


def _made_from_files(units: list[str], do: Run) -> set[str]:
    """Those of the units that come from a file. The others were made while the machine runs (systemd-run, under any
    name, also Kiboto's own for a kept terminal session): their description is the command somebody gave. Of one
    that is gone by now systemd says "not-found", and that nobody made it: it does not count either."""
    if not units:
        return set()
    _code, out, _err = do(["systemctl", "show", "--property=Id,Transient,LoadState", "--", *units])
    made = {"Transient": "no", "LoadState": "loaded"}
    return {unit for unit, info in _blocks(out).items() if made.items() <= info.items()}


def with_a_log(units: list[str], do: Run) -> set[str]:
    """Those of the units whose log and description may be shown: they do not run what people typed or scheduled."""
    return {unit for unit in _made_from_files(units, do) if not is_peoples(unit)}


def _others(do: Run) -> tuple[list[dict[str, Any]], int]:
    """Units of the system that have failed and are not in the list, and how many of its services run. `closed`: the
    unit runs what people typed or scheduled, so neither its log nor its description may be shown."""
    ours = {meta["unit"] for meta in CORE_SERVICES.values()}
    code, out, _err = do(["systemctl", "list-units", "--no-pager", "--output=json"])
    try:
        units = json.loads(out) if code == 0 else []
    except ValueError:
        units = []
    failed, running = [], 0
    for unit in units if isinstance(units, list) else []:
        name = str(unit.get("unit") or "") if isinstance(unit, dict) else ""
        if name in ours or not _UNIT.fullmatch(name):
            continue
        if unit.get("active") == "failed":
            failed.append(
                {"id": name, "unit": name, "description": str(unit.get("description") or ""), "state": "failed"}
            )
        elif name.endswith(".service") and unit.get("sub") == "running":
            running += 1
    failed = failed[:20]
    open_ones = with_a_log([row["id"] for row in failed], do)
    for row in failed:
        row["closed"] = row["id"] not in open_ones
        row["description"] = "" if row["closed"] else sanitize_string(row["description"])[:200]
    return failed, running


def failed_with_a_log(do: Run) -> list[str]:
    """The units off the list that have failed right now and whose log may be shown."""
    return [row["id"] for row in _others(do)[0] if not row["closed"]]


def list_services_here(do: Run | None = None) -> dict[str, Any]:
    """Reads live status of installed core NAS systemd units."""
    do = do or machine_key.run
    units = [meta["unit"] for meta in CORE_SERVICES.values()]
    code, out, err = do(["systemctl", "show", *units, f"--property={_SHOW}", "--timestamp=unix", "--no-pager"])
    if code != 0 and not out.strip():
        raise RuntimeError((err or out or "systemctl show failed").strip())
    services = parse_systemctl_show(out)
    others, running = _others(do)
    return {
        "managed": True,
        "total_count": len(services),
        "active_count": sum(1 for s in services if s["active_state"] == "active"),
        "failed_count": sum(1 for s in services if s["state"] in ("failed", "stopping")) + len(others),
        "services": services,
        "others": others,
        "others_running": running,
    }


def _screen_again(do: Run) -> None:
    """The machine's own screen. When it ends, systemd puts the login prompt in its place, also in the middle of a
    `systemctl restart`: so it is stopped, and Kiboto's start script, which never takes the console from
    somebody who signs in there, brings it back."""

    def runs() -> bool:
        return do(["systemctl", "is-active", "--quiet", screen_unit.UNIT])[0] == 0

    if not runs():
        raise RuntimeError("The machine's own screen does not run, so it was not started.")
    do(["systemctl", "stop", screen_unit.UNIT])
    do(["/bin/sh", os.path.join(HERE, "packaging", screen_unit.START)])
    until = time.monotonic() + SCREEN_SECS
    while not runs():
        if time.monotonic() > until:
            raise RuntimeError("The machine's own screen did not come back.")
        time.sleep(0.25)


def restart_service_here(service_id: str, do: Run | None = None) -> dict[str, Any]:
    """Restarts a safe allowlisted systemd service and returns refreshed service statuses."""
    key, meta = resolve_service(service_id)
    if not meta["restartable"]:
        raise ValueError(f"Service {meta['label']} cannot be restarted from this screen.")
    do = do or machine_key.run
    if key in ONLY_WHILE_IT_RUNS:
        _screen_again(do)
    else:
        code, out, err = do(["systemctl", "restart", meta["unit"]])
        if code != 0:
            raise RuntimeError((err or out or f"systemctl restart {meta['unit']} failed").strip())
    updated = list_services_here(do=do)
    return {"status": "restarted", "service_id": key, **updated}


def list_services() -> dict[str, Any]:
    if not runtime.managed_host():
        return {"managed": False, "total_count": 0, "active_count": 0, "failed_count": 0, "services": []}
    return list_services_here()


def restart_service(service_id: str) -> dict[str, Any]:
    key, meta = resolve_service(service_id)
    if not meta["restartable"]:
        raise ValueError(f"Service {meta['label']} cannot be restarted from this screen.")
    return door.via("host.restart_service", restart_service_here, service_id=key)
