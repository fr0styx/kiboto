"""NTP clock synchronization status and custom NTP server configuration on Kiboto OS.

Reads live `systemd-timesyncd` telemetry (`timedatectl show` + `timedatectl timesync-status`)
and configured custom servers from `/etc/systemd/timesyncd.conf.d/kiboto.conf`, and updates
custom NTP servers atomically through the host door (`host.set_ntp_servers`).
"""

import contextlib
import ipaddress
import os
import re
from collections.abc import Callable
from typing import Any

from backend import door, machine_key, runtime
from backend.config import logger
from backend.fsutil import atomic_write_text, resolve_within

Run = Callable[[list[str]], tuple[int, str, str]]

TIMESYNCD_DIR = "/etc/systemd/timesyncd.conf.d"
DROPIN_NAME = "kiboto.conf"
MAX_SERVERS = 6
_HOST_RE = re.compile(
    r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$"
)


def _is_valid_server(token: str) -> bool:
    if not token or len(token) > 253 or token.startswith("-"):
        return False
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(token)
        return True
    return bool(_HOST_RE.fullmatch(token))


def validate_ntp_servers(servers: list[str]) -> list[str]:
    """Validates and deduplicates a list of custom NTP server hostnames or IPs."""
    if not isinstance(servers, list):
        raise ValueError("NTP servers must be provided as a list.")
    cleaned: list[str] = []
    for raw in servers:
        if not isinstance(raw, str):
            raise ValueError("Each NTP server must be a hostname or IP address.")
        tok = raw.strip()
        if not tok:
            continue
        if not _is_valid_server(tok):
            raise ValueError(f"Invalid NTP server address: {tok}")
        if tok not in cleaned:
            cleaned.append(tok)
    if len(cleaned) > MAX_SERVERS:
        raise ValueError(f"At most {MAX_SERVERS} NTP servers may be configured.")
    return cleaned


def _dropin_path(conf_dir: str = TIMESYNCD_DIR) -> str:
    base = os.path.realpath(conf_dir)
    resolved = resolve_within(os.path.join(base, DROPIN_NAME), base)
    if not resolved or not resolved.startswith(base.rstrip(os.sep) + os.sep):
        raise ValueError("Invalid timesyncd configuration path.")
    return resolved


def read_custom_servers(conf_dir: str = TIMESYNCD_DIR) -> list[str]:
    """Reads Kiboto-managed custom NTP servers from the timesyncd drop-in file."""
    path = _dropin_path(conf_dir)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("NTP="):
            raw_list = stripped.split("=", 1)[1].split()
            return [s for s in raw_list if _is_valid_server(s)]
    return []


def parse_timesync_status(text: str) -> dict[str, Any]:
    """Parses `timedatectl timesync-status` key-value lines into structured fields."""
    fields: dict[str, str] = {}
    for line in (text or "").splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        fields[k.strip().lower()] = v.strip()

    server_raw = fields.get("server", "")
    server_ip = ""
    server_name = ""
    if server_raw:
        m = re.match(r"^([^\s(]+)\s*\(([^)]+)\)$", server_raw)
        if m:
            server_ip, server_name = m.group(1).strip(), m.group(2).strip()
        else:
            server_ip = server_raw
            server_name = server_raw

    stratum: int | None = None
    if fields.get("stratum", "").isdigit():
        stratum = int(fields["stratum"])

    return {
        "server": server_name or server_ip,
        "server_ip": server_ip,
        "stratum": stratum,
        "offset": fields.get("offset", ""),
        "jitter": fields.get("jitter", ""),
        "poll_interval": fields.get("poll interval", ""),
    }


def status_here(do: Run | None = None, conf_dir: str = TIMESYNCD_DIR) -> dict[str, Any]:
    """Returns live NTP synchronization status and configured custom NTP servers."""
    do = do or machine_key.run
    code, out, _ = do(["timedatectl", "show", "-p", "CanNTP", "-p", "NTP", "-p", "NTPSynchronized"])
    told = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln) if code == 0 else {}

    code2, ts_out, _ = do(["timedatectl", "timesync-status"])
    details = parse_timesync_status(ts_out if code2 == 0 else "")

    return {
        "managed": True,
        "can": told.get("CanNTP") == "yes",
        "automatic": told.get("NTP") == "yes",
        "in_step": told.get("NTPSynchronized") == "yes",
        "servers": read_custom_servers(conf_dir),
        **details,
    }


def _friendly_timesyncd_error(raw: str) -> str:
    """Maps raw systemd-timesyncd restart stderr to a plain-English operational error."""
    low = (raw or "").lower()
    if any(k in low for k in ("not found", "no such file", "could not be found")):
        return "The clock synchronization service is not installed on this machine; restart failed."
    if any(k in low for k in ("permission denied", "access denied", "not permitted")):
        return "Permission was denied while restarting the clock synchronization service; restart failed."
    if any(k in low for k in ("connect to bus", "not been booted with systemd", "system bus")):
        return "The system service manager is unavailable; clock synchronization service restart failed."
    if any(k in low for k in ("busy", "in use")):
        return "The clock synchronization service is busy right now; restart failed."
    return "The clock synchronization service restart failed. Check the system logs for details."


def set_servers_here(
    servers: list[str],
    do: Run | None = None,
    conf_dir: str = TIMESYNCD_DIR,
) -> dict[str, Any]:
    """Writes or clears Kiboto's timesyncd custom NTP servers drop-in and reloads timesyncd."""
    cleaned = validate_ntp_servers(servers)
    os.makedirs(conf_dir, mode=0o755, exist_ok=True)
    path = _dropin_path(conf_dir)

    if not cleaned:
        if os.path.exists(path):
            os.remove(path)
    else:
        body = f"# Written by Kiboto. Custom NTP servers for clock synchronization.\n[Time]\nNTP={' '.join(cleaned)}\n"
        atomic_write_text(path, body, mode=0o644)

    do = do or machine_key.run
    code, out, err = do(["systemctl", "restart", "systemd-timesyncd"])
    if code != 0:
        raw = (err or out or "").strip()
        logger.warning("[NTP] systemctl restart systemd-timesyncd failed (rc=%d): %s", code, raw)
        raise RuntimeError(_friendly_timesyncd_error(raw))

    return status_here(do=do, conf_dir=conf_dir)


def status() -> dict[str, Any]:
    """Reads live NTP sync details; returns `managed=False` on non-managed container hosts."""
    if not runtime.managed_host():
        return {"managed": False}
    return status_here()


def set_servers(servers: list[str]) -> dict[str, Any]:
    """Updates custom NTP servers via the host door on Kiboto OS."""
    cleaned = validate_ntp_servers(servers)
    return door.via("host.set_ntp_servers", set_servers_here, servers=cleaned)
